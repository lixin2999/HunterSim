"""V3.11.0 统一时钟契约专项单测（HunterSim Step A）。

覆盖：
- ClockHook：三参新签名直传 / 单参旧签名回退 / sim_time=None 回退 /
  TypeError 降级缓存；
- EdgeLinkRuntime：控制帧 sim_ts/step_id 解析与透传、boot/ego_state 信封
  仿真时钟打标（修复 envelope sim_ts 恒 0.0）、run_id/calib_version/seed
  会话透传、sim-time 滞后看门狗（触发/恢复/旧版车端兼容/0 关闭）；
- BuiltinScenario：control_driver 三参广播与 step_id 派生；
- SceneRunnerService：clock_hook 参数、pose_driver ClockHook 包装、sim_clock 缓存；
- executor：评估输入按 sim_time 排序去重、样本打标；
- VILSyncService：sim_time 首帧锚定对齐（墙钟仅诊断）；
- InstanceStore：run_id/seed/calib_version/phase/case_key 新列迁移与往返。

用桩件隔离 Kafka/CARLA，时钟完全可控，不启动消费线程。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud import edge_link as edge_link_module
from hunter_sim.cloud.edge_link import EdgeControl, EdgeLinkRuntime
from hunter_sim.common.clock import ClockHook
from hunter_sim.common.models import EdgeLinkSettings, HunterSimSettings, KafkaSettings
from hunter_sim.engine.carla_mailbox import reset_mailboxes
from hunter_sim.platform_adapter.executor import _RunContext, _ordered_samples
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.scene_runner.builtin_scenario import BuiltinScenario
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig, SpawnPoint
from hunter_sim.scene_runner.scene_runner_service import SceneRunnerService
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from hunter_sim.vil_mapper.data_health_monitor import DataHealthStatus
from hunter_sim.vil_mapper.telemetry_buffer import TelemetryBuffer, TelemetryFrame
from hunter_sim.vil_mapper.vil_sync_service import VILSyncService
from tests.mocks.carla_mocks import (
    MockLocation,
    MockRotation,
    MockTransform,
    MockVector3D,
    MockVehicle,
)

_EPOCH_BASE = 1_760_000_000.0


# ─── 桩件 ────────────────────────────────────────────────────────────────────


class _Clock:
    """可控墙钟（替换 edge_link 模块的 time，不污染全局）。"""

    def __init__(self, start: float = _EPOCH_BASE) -> None:
        self.now = start

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        return None

    def advance(self, delta: float) -> None:
        self.now += delta


class _Producer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes]] = []

    def send(self, topic: str, key: Any = None, value: bytes = b"") -> None:
        self.sent.append((topic, value))

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None


class _Ego:
    """最小自车真值桩（ego_state 读取路径）。"""

    def get_transform(self) -> Any:
        return SimpleNamespace(
            location=SimpleNamespace(x=1.0, y=2.0, z=0.5),
            rotation=SimpleNamespace(yaw=0.0, pitch=0.0, roll=0.0),
        )

    def get_velocity(self) -> Any:
        return SimpleNamespace(x=1.0, y=0.0, z=0.0)

    def get_angular_velocity(self) -> Any:
        return SimpleNamespace(x=0.0, y=0.0, z=0.0)


def _settings(**edge_overrides: Any) -> HunterSimSettings:
    return HunterSimSettings(
        env="dev",
        kafka=KafkaSettings(
            bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT"
        ),
        edge_link=EdgeLinkSettings(enabled=True, **edge_overrides),
    )


def _make_link(
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
    *,
    ego: Any = None,
    run_id: str = "",
    calib_version: str = "",
    seed: Optional[int] = None,
    **edge_overrides: Any,
) -> tuple[EdgeLinkRuntime, _Producer]:
    monkeypatch.setattr(edge_link_module, "time", clock)
    prod = _Producer()
    runner = None if ego is None else SimpleNamespace(ego_vehicle=ego)
    link = EdgeLinkRuntime(
        _settings(**edge_overrides),
        sim_id="sim-clock-1",
        runner_provider=lambda: runner,
        scene_id="scene-clock",
        map_id="Town03",
        producer_factory=lambda: prod,
        consumer_factory=lambda _topics: SimpleNamespace(poll=lambda _timeout: {}),
        run_id=run_id,
        calib_version=calib_version,
        seed=seed,
    )
    link._producer = prod  # noqa: SLF001  桩件注入，跳过 start() 的线程启动
    return link, prod


def _control_frame(
    seq: int,
    *,
    sim_ts: Optional[float] = None,
    step_id: Optional[int] = None,
    linear_x: float = 1.5,
) -> bytes:
    frame: dict[str, Any] = {
        "linear_x": linear_x,
        "angular_z": 0.0,
        "seq": seq,
        "wall_ts_ns": seq,
    }
    if sim_ts is not None:
        frame["sim_ts"] = sim_ts
    if step_id is not None:
        frame["step_id"] = step_id
    return json.dumps(frame).encode("utf-8")


def _envelopes(producer: _Producer, stream: str) -> list[dict[str, Any]]:
    return [
        json.loads(value.decode("utf-8"))
        for _topic, value in producer.sent
        if json.loads(value.decode("utf-8")).get("stream") == stream
    ]


# ─── ClockHook 签名兼容 ──────────────────────────────────────────────────────


class TestClockHook:
    def test_three_arg_callback_receives_clock(self) -> None:
        calls: list[tuple[float, Optional[float], Optional[int]]] = []

        def hook(delta: float, sim_time: float, step_id: int) -> float:
            calls.append((delta, sim_time, step_id))
            return delta

        wrapped = ClockHook(hook)
        assert wrapped(0.02, 1.0, 50) == 0.02
        assert calls == [(0.02, 1.0, 50)]

    def test_legacy_single_arg_callback_falls_back(self) -> None:
        calls: list[float] = []
        wrapped = ClockHook(lambda delta: calls.append(delta))
        wrapped(0.02, 1.0, 50)
        assert calls == [0.02]

    def test_none_sim_time_uses_single_arg(self) -> None:
        calls: list[tuple[Any, ...]] = []
        wrapped = ClockHook(lambda *args: calls.append(args))
        wrapped(0.02)
        assert calls == [(0.02,)]

    def test_var_positional_callback_receives_clock(self) -> None:
        calls: list[tuple[Any, ...]] = []
        wrapped = ClockHook(lambda *args: calls.append(args))
        wrapped(0.02, 1.0, 50)
        assert calls == [(0.02, 1.0, 50)]

    def test_type_error_degrades_and_caches(self) -> None:
        calls: list[tuple[Any, ...]] = []
        first = True

        def hook(*args: Any) -> None:
            nonlocal first
            calls.append(args)
            if first:
                first = False
                raise TypeError("signature mismatch")

        wrapped = ClockHook(hook)
        wrapped(0.02, 1.0, 50)  # 三参抛 TypeError → 降级单参重试
        wrapped(0.02, 2.0, 100)  # 已缓存降级：不再尝试三参
        assert calls == [(0.02, 1.0, 50), (0.02,), (0.02,)]


# ─── EdgeLink 时钟契约 ───────────────────────────────────────────────────────


class TestEdgeLinkClock:
    def test_control_frame_clock_parsed_and_returned(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link._handle_control(_control_frame(1, sim_ts=10.0, step_id=500))  # noqa: SLF001
        control = link.step(0.02, sim_time=10.02, step_id=501)
        assert isinstance(control, EdgeControl)
        assert control.stale is False
        assert control.sim_ts == 10.0
        assert control.step_id == 500
        assert link.stats["control_sim_ts"] == 10.0
        assert link.stats["sim_time"] == 10.02

    def test_boot_envelope_carries_clock_and_session_meta(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, prod = _make_link(
            clock,
            monkeypatch,
            ego=_Ego(),
            run_id="run-42",
            calib_version="cal-7",
            seed=20261023,
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        boots = [
            env
            for env in _envelopes(prod, "session")
            if env["meta"].get("phase") == "boot"
        ]
        assert len(boots) == 1
        meta = boots[0]["meta"]
        assert boots[0]["sim_ts"] == 0.02
        assert meta["sim_ts"] == 0.02
        assert meta["step_id"] == 1
        assert meta["run_id"] == "run-42"
        assert meta["calib_version"] == "cal-7"
        assert meta["seed"] == 20261023

    def test_ego_state_envelope_sim_ts_tracks_clock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, prod = _make_link(clock, monkeypatch, ego=_Ego(), run_id="run-42")
        link.step(0.02, sim_time=3.5, step_id=175)
        states = _envelopes(prod, "ego_state")
        assert states, "ego_state 帧应随 step 馈送"
        assert states[-1]["sim_ts"] == 3.5
        assert states[-1]["meta"]["step_id"] == 175
        assert states[-1]["meta"]["run_id"] == "run-42"
        payload = json.loads(
            __import__("base64").b64decode(states[-1]["payload_b64"]).decode("utf-8")
        )
        assert payload["sim_ts"] == 3.5
        assert payload["step_id"] == 175

    def test_legacy_control_without_sim_ts_keeps_wall_watchdog(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link._handle_control(_control_frame(1))  # noqa: SLF001  旧版车端无 sim_ts
        control = link.step(0.02, sim_time=100.0, step_id=5000)
        assert control is not None and control.stale is False
        assert control.sim_ts is None


class TestSimLagWatchdog:
    def test_sim_lag_trips_stale_and_paused_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), sim_lag_timeout_ms=1000,
            sim_lag_confirm_s=0.0,  # V3.12.9：本用例固定旧「超限即判」行为
        )
        link._handle_control(_control_frame(1, sim_ts=10.0, step_id=500))  # noqa: SLF001
        # 墙钟几乎未动（age 远小于 watchdog_ms），但仿真时钟已滞后 1.5s
        clock.advance(0.05)
        control = link.step(0.02, sim_time=11.5, step_id=575)
        assert control is not None and control.stale is True
        assert link.status_override() == ("PAUSED", "edge_control_sim_stale")
        assert link.stats["sim_lag_tripped"] is True

    def test_sim_lag_recovers_with_fresh_control(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), sim_lag_timeout_ms=1000,
            sim_lag_confirm_s=0.0,  # V3.12.9：本用例固定旧「超限即判」行为
        )
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        clock.advance(0.05)
        assert link.step(0.02, sim_time=11.5, step_id=575).stale is True  # type: ignore[union-attr]
        link._handle_control(_control_frame(2, sim_ts=11.5))  # noqa: SLF001
        control = link.step(0.02, sim_time=11.52, step_id=576)
        assert control is not None and control.stale is False
        assert link.status_override() is None

    def test_sim_lag_disabled_by_zero(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), sim_lag_timeout_ms=0
        )
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        clock.advance(0.05)
        control = link.step(0.02, sim_time=99.0, step_id=4950)
        assert control is not None and control.stale is False

    def test_wall_watchdog_reason_unchanged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        clock.advance(1.0)  # 墙钟断流超 watchdog_ms=500
        control = link.step(0.02, sim_time=10.02, step_id=501)
        assert control is not None and control.stale is True
        assert link.status_override() == ("PAUSED", "edge_control_watchdog")


# ─── BuiltinScenario 控制时钟广播 ────────────────────────────────────────────

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-clock",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
    },
    "traffic_participants": [],
}


def _make_scenario(control_driver: Any) -> BuiltinScenario:
    config = SceneConfig(**_BASE_CONFIG)
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        control_driver=control_driver,
    )


def _attached(scenario: BuiltinScenario) -> BuiltinScenario:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(0.0, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=0.0)
    )
    scenario._ego = ego  # noqa: SLF001
    scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
    return scenario


class TestScenarioControlClock:
    def test_three_arg_driver_receives_clock(self) -> None:
        calls: list[tuple[Any, ...]] = []

        def driver(delta: float, sim_time: float, step_id: int) -> Any:
            calls.append((delta, sim_time, step_id))
            return SimpleNamespace(linear_x=0.0, angular_z=0.0, stale=True)

        scenario = _attached(_make_scenario(driver))
        scenario._apply_edge_control(0.02, 1.0, 50)  # noqa: SLF001
        assert calls == [(0.02, 1.0, 50)]

    def test_step_id_derived_from_sim_time(self) -> None:
        calls: list[tuple[Any, ...]] = []

        def driver(delta: float, sim_time: float, step_id: int) -> Any:
            calls.append((delta, sim_time, step_id))
            return SimpleNamespace(linear_x=0.0, angular_z=0.0, stale=True)

        scenario = _attached(_make_scenario(driver))
        scenario._apply_edge_control(0.02, 1.0)  # noqa: SLF001  step_id 缺省派生
        assert calls == [(0.02, 1.0, 50)]

    def test_legacy_single_arg_driver_still_works(self) -> None:
        calls: list[float] = []
        scenario = _attached(
            _make_scenario(lambda delta: calls.append(delta) or SimpleNamespace(
                linear_x=0.0, angular_z=0.0, stale=True
            ))
        )
        scenario._apply_edge_control(0.02, 1.0, 50)  # noqa: SLF001
        assert calls == [0.02]

    def test_tick_broadcasts_timestamp(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[Any, ...]] = []

        def driver(delta: float, sim_time: float, step_id: int) -> Any:
            calls.append((delta, sim_time, step_id))
            return SimpleNamespace(linear_x=0.0, angular_z=0.0, stale=True)

        scenario = _attached(_make_scenario(driver))
        monkeypatch.setattr(scenario, "_advance_scripted_walkers", lambda _dt: None)
        monkeypatch.setattr(scenario, "_update_traveled_distance", lambda _dt: None)
        monkeypatch.setattr(scenario, "_warn_ego_speed_stuck", lambda: None)
        monkeypatch.setattr(scenario, "_reapply_post_spawn_controls_once", lambda: None)
        scenario.tick(None, 2.0, 0.02)
        # V3.12.1（M3）：tick 内权威 step_id = round(timestamp/delta) + 1
        # （与 runner 后置 _step_id = tick_count 对齐，传感器帧同步透传）
        assert calls == [(0.02, 2.0, 101)]


# ─── SceneRunnerService 时钟装配 ─────────────────────────────────────────────


@pytest.fixture()
def _clean_mailboxes() -> Any:
    reset_mailboxes()
    yield
    reset_mailboxes()


@pytest.mark.usefixtures("_clean_mailboxes")
class TestRunnerClockWiring:
    def test_pose_driver_wrapped_with_clock(self) -> None:
        calls: list[tuple[Any, ...]] = []

        def pose(delta: float, sim_time: float, step_id: int) -> None:
            calls.append((delta, sim_time, step_id))

        runner = SceneRunnerService(world=SimpleNamespace(), pose_driver=pose)
        assert isinstance(runner._pose_driver, ClockHook)  # noqa: SLF001
        runner._pose_driver(0.02, 1.0, 50)  # noqa: SLF001
        assert calls == [(0.02, 1.0, 50)]
        assert runner.sim_clock == (0.0, 0)

    def test_legacy_pose_driver_falls_back(self) -> None:
        calls: list[float] = []
        runner = SceneRunnerService(
            world=SimpleNamespace(), pose_driver=lambda delta: calls.append(delta)
        )
        runner._pose_driver(0.02, 1.0, 50)  # noqa: SLF001
        assert calls == [0.02]

    def test_clock_hook_accepted(self) -> None:
        broadcasts: list[tuple[float, int]] = []
        runner = SceneRunnerService(
            world=SimpleNamespace(),
            clock_hook=lambda sim_time, step_id: broadcasts.append((sim_time, step_id)),
        )
        assert runner._clock_hook is not None  # noqa: SLF001


# ─── executor 评估输入排序去重与样本打标 ─────────────────────────────────────


class TestOrderedSamples:
    def test_sorts_and_dedups_by_sim_time(self) -> None:
        samples = [
            {"sim_time": 0.2, "vehicle_speed": 2.0},
            {"sim_time": 0.1, "vehicle_speed": 1.0},
            {"sim_time": 0.1, "vehicle_speed": 1.5},
        ]
        ordered = _ordered_samples(samples)
        assert [s["sim_time"] for s in ordered] == [0.1, 0.2]
        assert ordered[0]["vehicle_speed"] == 1.5  # 同时刻保留最后一条

    def test_legacy_samples_fallback_to_time_stamp(self) -> None:
        samples = [{"time_stamp": 0.3}, {"time_stamp": 0.1}]
        ordered = _ordered_samples(samples)
        assert [s["time_stamp"] for s in ordered] == [0.1, 0.3]

    def test_invalid_timestamp_skipped(self) -> None:
        assert _ordered_samples([{"sim_time": "abc"}, {}]) == []


class TestSampleStamping:
    def test_add_sample_stamps_clock_and_run(self) -> None:
        record = InstanceRecord(
            instance_id="inst-1", sim_id="sim-1", scene_id="scene-1", run_id="run-9"
        )
        context = _RunContext(record=record, scene=SceneConfig(**_BASE_CONFIG))
        context.add_sample({"velocity": 1.0, "sim_time": 0.5, "step_id": 25}, 0.5)
        assert len(context.samples) == 1
        sample = context.samples[0]
        assert sample["sim_time"] == 0.5
        assert sample["step_id"] == 25
        assert sample["run_id"] == "run-9"


# ─── VIL sim_time 首帧锚定 ───────────────────────────────────────────────────


class _RecordingAligner:
    def __init__(self) -> None:
        self.calls: list[tuple[float, bool]] = []

    def next(self, now: float, compensate_clock: bool = True) -> None:
        self.calls.append((now, compensate_clock))
        return None

    def reset(self) -> None:
        return None


class _FakeHealth:
    def __init__(self) -> None:
        self.status = DataHealthStatus.OK

    @property
    def current_status(self) -> DataHealthStatus:
        return self.status

    def check(self) -> Any:
        return SimpleNamespace(status=self.status)


def _vil_frame(ts: float) -> TelemetryFrame:
    from hunter_sim.common.models import Transform, VehicleState

    return TelemetryFrame(
        vehicle_id="veh-1",
        timestamp=ts,
        receive_time=ts,
        vehicle_state=VehicleState(
            time_stamp=ts,
            transform=Transform(x=0.0, y=0.0, z=0.0),
            velocity=(0.0, 0.0, 0.0),
            vehicle_speed=0.0,
        ),
    )


def _vil_service(
    buffer: TelemetryBuffer, aligner: _RecordingAligner
) -> VILSyncService:
    from hunter_sim.common.models import VILSettings

    return VILSyncService(
        settings=VILSettings(),
        buffer=buffer,
        coord_transformer=SimpleNamespace(  # type: ignore[arg-type]
            odom_to_carla=lambda **_kw: (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        ),
        extrapolator=SimpleNamespace(),  # type: ignore[arg-type]
        health_monitor=_FakeHealth(),  # type: ignore[arg-type]
        vehicle_actor=SimpleNamespace(),  # type: ignore[arg-type]
        world=SimpleNamespace(tick=lambda: 1),  # type: ignore[arg-type]
        aligner=aligner,  # type: ignore[arg-type]
    )


class TestVilSimAnchor:
    def test_first_frame_anchors_sim_to_frame_clock(self) -> None:
        buffer = TelemetryBuffer()
        buffer.push(_vil_frame(1000.0))
        aligner = _RecordingAligner()
        svc = _vil_service(buffer, aligner)
        svc.apply_once(sim_time=2.0)
        assert svc._sim_anchor == pytest.approx(998.0)  # noqa: SLF001
        assert aligner.calls[0][0] == pytest.approx(1000.0)
        assert aligner.calls[0][1] is False  # 已锚定，禁止双重补偿
        assert svc.stats.wall_sim_skew_ms is not None

    def test_anchor_stable_across_ticks(self) -> None:
        buffer = TelemetryBuffer()
        buffer.push(_vil_frame(1000.0))
        aligner = _RecordingAligner()
        svc = _vil_service(buffer, aligner)
        svc.apply_once(sim_time=2.0)
        buffer.push(_vil_frame(1000.1))
        svc.apply_once(sim_time=2.1)
        assert aligner.calls[1][0] == pytest.approx(1000.1)

    def test_empty_buffer_falls_back_to_wall_clock(self) -> None:
        aligner = _RecordingAligner()
        svc = _vil_service(TelemetryBuffer(), aligner)
        svc.apply_once(sim_time=2.0)
        assert svc._sim_anchor is None  # noqa: SLF001
        assert aligner.calls[0][1] is True  # 墙钟路径保留自动补偿

    def test_no_sim_time_keeps_legacy_path(self) -> None:
        buffer = TelemetryBuffer()
        buffer.push(_vil_frame(1000.0))
        aligner = _RecordingAligner()
        svc = _vil_service(buffer, aligner)
        svc.apply_once()
        assert svc._sim_anchor is None  # noqa: SLF001
        assert aligner.calls[0][1] is True


# ─── InstanceStore 新列迁移与往返 ────────────────────────────────────────────


class TestStoreClockColumns:
    def test_roundtrip_new_fields(self, tmp_path: Path) -> None:
        store = InstanceStore(str(tmp_path / "instances.db")).connect()
        record = InstanceRecord(
            instance_id="inst-1",
            sim_id="sim-1",
            scene_id="scene-1",
            run_id="run-7",
            seed=12345,
            calib_version="cal-3",
            phase="RUNNING",
            case_key="case-a",
        )
        store.insert(record)
        loaded = store.get("inst-1")
        assert loaded is not None
        assert loaded.run_id == "run-7"
        assert loaded.seed == 12345
        assert loaded.calib_version == "cal-3"
        assert loaded.phase == "RUNNING"
        assert loaded.case_key == "case-a"
        store.patch("inst-1", phase="CLEANUP", seed=None)
        loaded = store.get("inst-1")
        assert loaded is not None and loaded.phase == "CLEANUP" and loaded.seed is None
        store.close()

    def test_old_db_migrated_in_place(self, tmp_path: Path) -> None:
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE instances (
                instance_id TEXT PRIMARY KEY,
                sim_id TEXT NOT NULL,
                scene_id TEXT NOT NULL,
                scene_name TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'sil',
                vehicle_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                carla_status TEXT NOT NULL DEFAULT 'CREATED',
                message TEXT,
                progress_percent REAL NOT NULL DEFAULT 0,
                current_time_s REAL NOT NULL DEFAULT 0,
                total_time_s REAL NOT NULL DEFAULT 0,
                actors_count INTEGER NOT NULL DEFAULT 0,
                collisions INTEGER NOT NULL DEFAULT 0,
                lane_invasions INTEGER NOT NULL DEFAULT 0,
                ego_state TEXT NOT NULL DEFAULT '{}',
                scene_config TEXT NOT NULL DEFAULT '{}',
                vil_config TEXT,
                result TEXT,
                revision INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                started_at REAL,
                finished_at REAL,
                watchdog_deadline REAL NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            "INSERT INTO instances (instance_id, sim_id, scene_id, created_at, updated_at)"
            " VALUES ('old-1', 'sim-old', 'scene-old', 1.0, 1.0)"
        )
        conn.commit()
        conn.close()

        store = InstanceStore(str(db_path)).connect()
        loaded = store.get("old-1")
        assert loaded is not None
        assert loaded.run_id == "" and loaded.seed is None and loaded.phase == ""
        store.close()
