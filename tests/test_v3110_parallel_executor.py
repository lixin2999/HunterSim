"""V3.11.0 多引擎并行执行器专项单测（HunterSim Step F）。

覆盖：
- worker 池规模（EXECUTION_MAX_WORKERS，缺省=端点数）与启停；
- 出队选点（地图亲和）与 _plane_instance 端点透传；
- 双端点并行（含同场景不同 case_key）；
- 引擎全忙指数退避重排队（而非 EngineUnavailable 失败）/ 重试耗尽 / 租用竞态；
- 运行中周期续租与看门狗 stale 租约回收（幂等清理）；
- 显式 phase 状态机（PREPARING/RUNNING/PAUSED/DEGRADED/CLEANUP/ERROR）；
- service.create 幂等合并（同 scene_id+case_key+配置合并，不同 run 并行）。

用桩件隔离 CARLA/Kafka，不启动真实引擎。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from hunter_sim.common.models import (
    ExecutionSettings,
    HunterSimSettings,
    KafkaSettings,
    SceneStatus,
)
from hunter_sim.execution.engine_pool import EngineEndpoint, EnginePool
from hunter_sim.execution.plane import ExecutionUnavailable
from hunter_sim.platform_adapter import executor as executor_module
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.executor import (
    SimulationExecutor,
    _is_busy_error,
    _phase_of,
    _requested_map_id,
)
from hunter_sim.platform_adapter.models import CreateInstanceRequest, InstanceRecord
from hunter_sim.platform_adapter.service import AdapterService
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.scene_runner.scene_state_manager import SceneStateSnapshot

_TERMINAL = {"succeeded", "failed", "canceled"}


def _settings(endpoints: str = "", max_workers: int = 0) -> HunterSimSettings:
    return HunterSimSettings(
        env="dev",
        kafka=KafkaSettings(bootstrap_servers="localhost:9092"),
        execution=ExecutionSettings(engine_endpoints=endpoints, max_workers=max_workers),
    )


def _adapter(tmp_path: Path) -> AdapterSettings:
    return AdapterSettings(
        db_path=str(tmp_path / "adapter.db"),
        artifacts_dir=str(tmp_path / "artifacts"),
        record_enabled=False,
    )


def _record(
    instance_id: str,
    scene_id: str = "scene-1",
    case_key: str = "",
    map_id: str = "Town03",
) -> InstanceRecord:
    return InstanceRecord(
        instance_id=instance_id,
        sim_id=f"sim-{instance_id}",
        scene_id=scene_id,
        scene_name="并行测试",
        mode="sil",
        vehicle_id="",
        scene_config={
            "map": {
                "map_id": map_id,
                "spawn_point": {"x": 1.0, "y": 2.0, "z": 0.0, "yaw": 0.0},
            },
            "duration": 30.0,
            "ego_vehicle": {"model": "hunter_se"},
            "actors": [],
        },
        total_time_s=30.0,
        actors_count=1,
        case_key=case_key,
    )


def _wait(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class _ControlledRunner:
    """可控运行器：start 后存活直到 finish()/stop()；快照随状态切换。"""

    def __init__(
        self,
        scene_id: str = "scene-1",
        load_delay_s: float = 0.0,
        fail: bool = False,
    ) -> None:
        self.scene_id = scene_id
        self.load_delay_s = load_delay_s
        self.fail = fail
        self.is_running = False
        self.finished = False
        self.paused = False
        self.detected_events: list[Any] = []
        self.on_state_change: Any = None
        self.hooks: dict[str, Any] = {}

    def load_scene(self, scene: Any, **_kwargs: Any) -> None:
        if self.load_delay_s > 0:
            time.sleep(self.load_delay_s)

    def start(self) -> None:
        self.is_running = True

    def stop(self, timeout_s: float = 0.0) -> None:
        self.is_running = False
        self.finished = True

    def finish(self) -> None:
        self.is_running = False
        self.finished = True

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def get_state_snapshot(self) -> SceneStateSnapshot:
        if self.fail:
            status = SceneStatus.FAILED
        elif self.finished:
            status = SceneStatus.COMPLETED
        elif self.paused:
            status = SceneStatus.PAUSED
        else:
            status = SceneStatus.RUNNING
        return SceneStateSnapshot(
            scene_id=self.scene_id,
            status=status,
            elapsed_seconds=1.0,
            progress=1.0 if self.finished else 0.5,
            error_message="boom" if self.fail else "",
        )

    def get_ego_state(self) -> dict[str, Any]:
        return {"x": 1.0, "y": 2.0, "yaw": 0.0, "velocity": 0.0}

    def actor_states(self) -> list[dict[str, Any]]:
        return []


class _PoolPlane:
    """执行平面替身：租约走真实 EnginePool，运行器按实例注入。"""

    def __init__(
        self,
        pool: EnginePool,
        runners: Optional[dict[str, _ControlledRunner]] = None,
        busy_once: Optional[set[str]] = None,
    ) -> None:
        self.pool = pool
        self.runners: dict[str, _ControlledRunner] = dict(runners or {})
        self.busy_once: set[str] = set(busy_once or [])
        self.assembled: list[tuple[str, str]] = []
        self.released: list[str] = []
        self.heartbeats: list[str] = []
        self.forced: list[str] = []

    def ensure_runner(
        self,
        instance: Any,
        *,
        on_state_change: Any = None,
        on_event: Any = None,
        runner_hooks: Optional[dict[str, Any]] = None,
    ) -> _ControlledRunner:
        iid = instance.sim_instance_id
        if iid in self.busy_once:
            self.busy_once.discard(iid)
            raise ExecutionUnavailable(
                f"CARLA engine '{instance.carla_host}:{instance.carla_rpc_port}' "
                "is occupied by instance 'other' (one engine can host one scene at a time)"
            )
        endpoint = EngineEndpoint(
            host=instance.carla_host,
            rpc_port=instance.carla_rpc_port,
            stream_port=instance.carla_stream_port,
            tm_port=instance.carla_tm_port,
        )
        self.pool.acquire(iid, endpoint, instance.map_id)
        runner = self.runners.get(iid) or _ControlledRunner(scene_id=instance.scene_id)
        self.runners[iid] = runner
        runner.on_state_change = on_state_change
        runner.hooks = runner_hooks or {}
        self.assembled.append((iid, endpoint.key))
        return runner

    def get_runner(self, instance_id: str) -> Optional[_ControlledRunner]:
        return self.runners.get(instance_id)

    def release(self, instance_id: str) -> bool:
        self.released.append(instance_id)
        return self.pool.release(instance_id)

    def release_all(self) -> None:
        for iid in list(self.runners):
            self.release(iid)

    def producer_for_sim_id(self, sim_id: str) -> None:
        return None

    def heartbeat(self, instance_id: str) -> bool:
        self.heartbeats.append(instance_id)
        return self.pool.renew(instance_id)

    def stale_instance_ids(self) -> list[str]:
        return [lease.instance_id for lease in self.pool.stale_leases()]

    def force_release(self, instance_id: str) -> bool:
        self.forced.append(instance_id)
        return self.pool.release(instance_id)


def _endpoints(count: int) -> list[EngineEndpoint]:
    # 端口与测试用 spec 字符串（2000/3000/...）保持一致，避免候选与库存错位
    return [
        EngineEndpoint(host="127.0.0.1", rpc_port=2000 + i * 1000, stream_port=2001 + i * 1000)
        for i in range(count)
    ]


def _executor(
    tmp_path: Path,
    plane: _PoolPlane,
    endpoints: str = "",
    max_workers: int = 0,
) -> tuple[SimulationExecutor, InstanceStore]:
    store = InstanceStore(str(tmp_path / "adapter.db")).connect()
    executor = SimulationExecutor(
        _settings(endpoints, max_workers), _adapter(tmp_path), store, plane
    )
    return executor, store


# ─── worker 池规模与启停 ─────────────────────────────────────────────────────


class TestWorkerPool:
    def test_default_workers_equal_endpoint_count(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(2))
        executor, store = _executor(
            tmp_path, _PoolPlane(pool), endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        try:
            assert executor._max_workers == 2  # noqa: SLF001
        finally:
            store.close()

    def test_explicit_max_workers_overrides(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(2))
        executor, store = _executor(
            tmp_path,
            _PoolPlane(pool),
            endpoints="127.0.0.1:2000,127.0.0.1:3000",
            max_workers=3,
        )
        try:
            assert executor._max_workers == 3  # noqa: SLF001
        finally:
            store.close()

    def test_single_engine_defaults_to_one_worker(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(1))
        executor, store = _executor(tmp_path, _PoolPlane(pool))
        try:
            assert executor._max_workers == 1  # noqa: SLF001
        finally:
            store.close()

    def test_start_spawns_pool_and_stop_joins(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(2))
        executor, store = _executor(
            tmp_path, _PoolPlane(pool), endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        try:
            executor.start()
            workers = executor._workers  # noqa: SLF001
            assert len(workers) == 2
            assert all(worker.is_alive() for worker in workers)
            assert {worker.name for worker in workers} == {
                "CarlaAdapterWorker-0",
                "CarlaAdapterWorker-1",
            }
            executor.start()  # 幂等：不重复建线程
            assert len(executor._workers) == 2  # noqa: SLF001
        finally:
            executor.stop()
            store.close()
        assert all(not worker.is_alive() for worker in workers)


# ─── 选点与端点透传 ──────────────────────────────────────────────────────────


class TestEndpointSelection:
    def test_pick_prefers_map_affinity(self, tmp_path: Path) -> None:
        endpoints = _endpoints(2)
        pool = EnginePool(endpoints)
        pool.note_loaded_map(endpoints[1].key, "Town05")
        executor, store = _executor(
            tmp_path, _PoolPlane(pool), endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        try:
            picked = executor._pick_endpoint(_record("inst-a", map_id="Town05"))  # noqa: SLF001
            assert picked is not None and picked.key == endpoints[1].key
        finally:
            store.close()

    def test_pick_none_when_all_busy(self, tmp_path: Path) -> None:
        endpoints = _endpoints(1)
        pool = EnginePool(endpoints)
        pool.acquire("holder", endpoints[0], "Town03")
        executor, store = _executor(tmp_path, _PoolPlane(pool))
        try:
            assert executor._pick_endpoint(_record("inst-b")) is None  # noqa: SLF001
        finally:
            store.close()

    def test_plane_instance_uses_assigned_endpoint(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(2))
        executor, store = _executor(
            tmp_path, _PoolPlane(pool), endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        try:
            record = _record("inst-c")
            endpoint = _endpoints(2)[1]
            executor._assigned_endpoints[record.instance_id] = endpoint  # noqa: SLF001
            scene = type("Scene", (), {"map_id": "Town03"})()
            view = executor._plane_instance(record, scene)  # noqa: SLF001
            assert view.carla_rpc_port == endpoint.rpc_port
            assert view.carla_stream_port == endpoint.stream_port
            # 未选点时回退全局 CARLA 配置
            view_default = executor._plane_instance(_record("inst-d"), scene)  # noqa: SLF001
            assert view_default.carla_rpc_port == 2000
        finally:
            store.close()

    def test_requested_map_id_helper(self) -> None:
        assert _requested_map_id(_record("inst-e", map_id="Town07")) == "Town07"
        record = _record("inst-f")
        record.scene_config = {}
        assert _requested_map_id(record) == ""

    def test_busy_error_classification(self) -> None:
        assert _is_busy_error(RuntimeError("engine 'x' is occupied by instance 'y'"))
        assert _is_busy_error(RuntimeError("Instance 'a' already holds engine 'b'"))
        assert not _is_busy_error(RuntimeError("No CARLA client available for engine 'x'"))


# ─── 双端点并行 ──────────────────────────────────────────────────────────────


class TestParallelExecution:
    def test_two_instances_run_on_distinct_endpoints(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(2))
        plane = _PoolPlane(pool)
        executor, store = _executor(
            tmp_path, plane, endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        try:
            record_a = _record("inst-p1", scene_id="scene-a")
            record_b = _record("inst-p2", scene_id="scene-b")
            store.insert(record_a)
            store.insert(record_b)
            executor.start()
            executor.submit(record_a)
            executor.submit(record_b)
            assert _wait(
                lambda: pool.active_count == 2
                and all(
                    (store.get(iid) or record_a).status == "running"
                    for iid in ("inst-p1", "inst-p2")
                )
            ), "两实例应同时在两个端点运行"
            keys = {key for _iid, key in plane.assembled}
            assert len(keys) == 2
            for runner in plane.runners.values():
                runner.finish()
            assert _wait(
                lambda: all(
                    (store.get(iid) or record_a).status == "succeeded"
                    for iid in ("inst-p1", "inst-p2")
                )
            )
            assert _wait(
                lambda: all(
                    (store.get(iid) or record_a).phase == "CLEANUP"
                    for iid in ("inst-p1", "inst-p2")
                )
            ), "终态收尾后 phase 应落 CLEANUP"
            assert pool.active_count == 0
        finally:
            executor.stop()
            store.close()

    def test_same_scene_different_case_key_parallel(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(2))
        plane = _PoolPlane(pool)
        executor, store = _executor(
            tmp_path, plane, endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        try:
            record_a = _record("inst-k1", scene_id="scene-shared", case_key="case-a")
            record_b = _record("inst-k2", scene_id="scene-shared", case_key="case-b")
            store.insert(record_a)
            store.insert(record_b)
            executor.start()
            executor.submit(record_a)
            executor.submit(record_b)
            # V3.12.13：等待两个运行器都已注册并进入 running，再调用 finish()；
            # 只在 pool.active_count==2 时 finish 可能早于 ensure_runner 注册/start
            # （finish 后被 start 重置为存活），导致偶发 5s 超时。
            assert _wait(
                lambda: pool.active_count == 2
                and len(plane.runners) == 2
                and all(
                    (store.get(iid) or record_a).status == "running"
                    for iid in ("inst-k1", "inst-k2")
                )
            ), "同场景不同用例应并行"
            for runner in plane.runners.values():
                runner.finish()
            assert _wait(
                lambda: all(
                    (store.get(iid) or record_a).status == "succeeded"
                    for iid in ("inst-k1", "inst-k2")
                )
            )
        finally:
            executor.stop()
            store.close()


# ─── 引擎全忙重排队 ──────────────────────────────────────────────────────────


class TestBusyRequeue:
    def test_busy_requeues_then_runs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(executor_module, "_REQUEUE_BASE_DELAY_S", 0.05)
        pool = EnginePool(_endpoints(1))
        plane = _PoolPlane(pool)
        # 单端点双 worker：第二个 worker 出队时才会观察到「全忙」并重排队
        executor, store = _executor(tmp_path, plane, max_workers=2)
        try:
            record_a = _record("inst-q1", scene_id="scene-a")
            record_b = _record("inst-q2", scene_id="scene-b")
            store.insert(record_a)
            store.insert(record_b)
            executor.start()
            executor.submit(record_a)
            assert _wait(lambda: pool.active_count == 1)
            executor.submit(record_b)
            assert _wait(
                lambda: (store.get("inst-q2") or record_b).carla_status == "QUEUED"
            ), "全忙时应重排队而非失败"
            queued = store.get("inst-q2")
            assert queued is not None
            assert queued.status == "pending"
            assert "engine busy" in (queued.message or "")
            plane.runners["inst-q1"].finish()
            assert _wait(
                lambda: (store.get("inst-q2") or record_b).status == "running",
                timeout=8.0,
            ), "端点释放后重排队实例应自动运行"
            plane.runners["inst-q2"].finish()
            assert _wait(
                lambda: (store.get("inst-q2") or record_b).status == "succeeded"
            )
        finally:
            executor.stop()
            store.close()

    def test_requeue_exhaustion_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(executor_module, "_REQUEUE_BASE_DELAY_S", 0.01)
        monkeypatch.setattr(executor_module, "_REQUEUE_MAX_DELAY_S", 0.02)
        monkeypatch.setattr(executor_module, "_MAX_REQUEUE_ATTEMPTS", 2)
        pool = EnginePool(_endpoints(1))
        plane = _PoolPlane(pool)
        executor, store = _executor(tmp_path, plane, max_workers=2)
        try:
            record_a = _record("inst-x1", scene_id="scene-a")
            record_b = _record("inst-x2", scene_id="scene-b")
            store.insert(record_a)
            store.insert(record_b)
            executor.start()
            executor.submit(record_a)
            assert _wait(lambda: pool.active_count == 1)
            executor.submit(record_b)
            assert _wait(
                lambda: (store.get("inst-x2") or record_b).status == "failed"
            ), "重试耗尽应落 FAILED"
            final = store.get("inst-x2")
            assert final is not None
            assert final.message == "execution_unavailable:engine_busy_timeout"
            assert final.phase == "ERROR"
            plane.runners["inst-x1"].finish()
            assert _wait(
                lambda: (store.get("inst-x1") or record_a).status == "succeeded"
            )
        finally:
            executor.stop()
            store.close()

    def test_acquire_race_requeues_instead_of_failing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(executor_module, "_REQUEUE_BASE_DELAY_S", 0.05)
        pool = EnginePool(_endpoints(1))
        plane = _PoolPlane(pool, busy_once={"inst-r1"})
        executor, store = _executor(tmp_path, plane)
        requeued: list[str] = []
        original_requeue = executor._requeue  # noqa: SLF001

        def _spy_requeue(record: InstanceRecord) -> bool:
            requeued.append(record.instance_id)
            return original_requeue(record)

        executor._requeue = _spy_requeue  # type: ignore[method-assign]  # noqa: SLF001
        try:
            record = _record("inst-r1")
            store.insert(record)
            executor.start()
            executor.submit(record)
            assert _wait(
                lambda: pool.active_count == 1
                and "inst-r1" in plane.runners
                and (store.get("inst-r1") or record).status == "running"
            ), "占用竞态应退避后重新装配"
            plane.runners["inst-r1"].finish()
            assert _wait(
                lambda: (store.get("inst-r1") or record).status == "succeeded"
            ), "选点与租用间的占用竞态应退避重排队后成功"
            assert requeued == ["inst-r1"], "占用竞态应触发一次退避重排队"
            assert len(plane.assembled) == 1
        finally:
            executor.stop()
            store.close()


# ─── 租约续租与 stale 回收 ───────────────────────────────────────────────────


class TestLeaseLifecycle:
    def test_running_renews_lease(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(1), lease_ttl_seconds=60.0)
        plane = _PoolPlane(pool)
        executor, store = _executor(tmp_path, plane)
        try:
            record = _record("inst-h1")
            store.insert(record)
            executor.start()
            executor.submit(record)
            assert _wait(lambda: pool.active_count == 1)
            assert _wait(lambda: len(plane.heartbeats) >= 2), "运行中应周期续租"
            assert "inst-h1" in plane.heartbeats
            lease = pool.get("inst-h1")
            assert lease is not None
            assert time.time() - lease.last_renew_at < 5.0
            plane.runners["inst-h1"].finish()
            assert _wait(lambda: (store.get("inst-h1") or record).status == "succeeded")
        finally:
            executor.stop()
            store.close()

    def test_watchdog_reclaims_stale_lease(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(1), lease_ttl_seconds=0.2)
        plane = _PoolPlane(pool)
        executor, store = _executor(tmp_path, plane)
        try:
            record = _record("inst-z1")
            record.status = "running"
            store.insert(record)
            # 僵尸持有者：租约存在但心跳早已过期（无存活运行器续租）
            lease = pool.acquire("inst-z1", _endpoints(1)[0], "Town03")
            lease.renew(now=time.time() - 10.0)
            executor.start()
            assert _wait(
                lambda: (store.get("inst-z1") or record).status == "failed"
            ), "看门狗应回收 stale 租约并落 FAILED"
            final = store.get("inst-z1")
            assert final is not None
            assert final.message == "lease_expired"
            assert final.phase == "ERROR"
            assert pool.get("inst-z1") is None
            assert "inst-z1" in plane.forced
            # 幂等：再跑一轮回收不重复落库/不抛异常
            executor._reclaim_stale_leases()  # noqa: SLF001
        finally:
            executor.stop()
            store.close()


# ─── 显式 phase 状态机 ───────────────────────────────────────────────────────


class TestPhaseStateMachine:
    def test_phase_flow_preparing_running_paused_cleanup(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(1))
        runner = _ControlledRunner(load_delay_s=0.3)
        plane = _PoolPlane(pool, runners={"inst-f1": runner})
        executor, store = _executor(tmp_path, plane)
        try:
            record = _record("inst-f1")
            store.insert(record)
            executor.start()
            executor.submit(record)
            assert _wait(
                lambda: (store.get("inst-f1") or record).phase == "PREPARING"
            ), "load_scene 期间应为 PREPARING"
            assert _wait(
                lambda: (store.get("inst-f1") or record).phase == "RUNNING"
            )
            executor.pause("inst-f1")
            paused = store.get("inst-f1")
            assert paused is not None and paused.phase == "PAUSED"
            executor.resume("inst-f1")
            resumed = store.get("inst-f1")
            assert resumed is not None and resumed.phase == "RUNNING"
            runner.finish()
            assert _wait(
                lambda: (store.get("inst-f1") or record).status == "succeeded"
            )
            assert _wait(
                lambda: (store.get("inst-f1") or record).phase == "CLEANUP"
            ), "终态收尾后 phase 应落 CLEANUP"
        finally:
            executor.stop()
            store.close()

    def test_failed_instance_phase_error(self, tmp_path: Path) -> None:
        pool = EnginePool(_endpoints(1))
        runner = _ControlledRunner(fail=True)
        plane = _PoolPlane(pool, runners={"inst-f2": runner})
        executor, store = _executor(tmp_path, plane)
        try:
            record = _record("inst-f2")
            store.insert(record)
            executor.start()
            executor.submit(record)
            assert _wait(lambda: pool.active_count == 1)
            runner.finish()
            assert _wait(
                lambda: (store.get("inst-f2") or record).status == "failed"
            )
            final = store.get("inst-f2")
            assert final is not None and final.phase == "ERROR"
        finally:
            executor.stop()
            store.close()

    def test_phase_of_helper(self) -> None:
        assert _phase_of("PAUSED", "") == "PAUSED"
        assert _phase_of("FAILED", "") == "ERROR"
        assert _phase_of("RUNNING", "") == "RUNNING"
        assert _phase_of("RUNNING", "DEGRADED") == "DEGRADED"


# ─── service.create 幂等合并 ─────────────────────────────────────────────────


class TestServiceCoalesce:
    def _service(
        self, tmp_path: Path
    ) -> tuple[AdapterService, InstanceStore, SimulationExecutor]:
        pool = EnginePool(_endpoints(2))
        plane = _PoolPlane(pool)
        executor, store = _executor(
            tmp_path, plane, endpoints="127.0.0.1:2000,127.0.0.1:3000"
        )
        service = AdapterService(_settings(), _adapter(tmp_path), store, executor)
        return service, store, executor

    def test_same_scene_case_config_coalesces(self, tmp_path: Path) -> None:
        service, store, executor = self._service(tmp_path)
        try:
            request = CreateInstanceRequest(
                scene_id="scene-1", scene_config={"duration": 30.0}, case_key="case-a"
            )
            first = service.create(request)
            second = service.create(request)
            assert first.instance_id == second.instance_id
        finally:
            executor.stop()
            store.close()

    def test_different_case_key_creates_new_instance(self, tmp_path: Path) -> None:
        service, store, executor = self._service(tmp_path)
        try:
            first = service.create(
                CreateInstanceRequest(
                    scene_id="scene-1", scene_config={"duration": 30.0}, case_key="case-a"
                )
            )
            second = service.create(
                CreateInstanceRequest(
                    scene_id="scene-1", scene_config={"duration": 30.0}, case_key="case-b"
                )
            )
            assert first.instance_id != second.instance_id
        finally:
            executor.stop()
            store.close()

    def test_different_config_creates_new_instance(self, tmp_path: Path) -> None:
        service, store, executor = self._service(tmp_path)
        try:
            first = service.create(
                CreateInstanceRequest(scene_id="scene-1", scene_config={"duration": 30.0})
            )
            second = service.create(
                CreateInstanceRequest(scene_id="scene-1", scene_config={"duration": 60.0})
            )
            assert first.instance_id != second.instance_id
        finally:
            executor.stop()
            store.close()

    def test_same_sim_id_still_idempotent(self, tmp_path: Path) -> None:
        service, store, executor = self._service(tmp_path)
        try:
            first = service.create(
                CreateInstanceRequest(
                    scene_id="scene-1", sim_id="sim-fixed", scene_config={"duration": 30.0}
                )
            )
            second = service.create(
                CreateInstanceRequest(
                    scene_id="scene-2", sim_id="sim-fixed", scene_config={"duration": 60.0}
                )
            )
            assert first.instance_id == second.instance_id
        finally:
            executor.stop()
            store.close()
