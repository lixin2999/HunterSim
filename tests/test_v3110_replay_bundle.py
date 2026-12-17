"""V3.11.0 Step G：自包含回放包测试。

覆盖：时钟三元组采样与截断、manifest 完整性（run_id/配置快照/calib_version/
seed/引擎端点/版本四元组/mcap 引用）、成功路径随 artifacts 上传与节点回传引用、
失败留证据路径（upload_on_failure）合并回放包。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.common.models import HunterSimSettings, SceneStatus
from hunter_sim.platform_adapter import executor as executor_module
from hunter_sim.platform_adapter.artifacts import ArtifactManager
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.executor import SimulationExecutor, _RunContext
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.platform_adapter.replay_bundle import (
    MAX_CLOCK_TICKS,
    ClockTick,
    ReplayBundleBuilder,
)
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateSnapshot
from hunter_sim.sensor_sim.mcap_recorder import RecordStats

TERMINAL = {"succeeded", "failed", "canceled"}


def _scene_config() -> dict[str, Any]:
    return {
        "map": {
            "map_id": "Town03",
            "spawn_point": {"x": 1.0, "y": 2.0, "z": 0.0, "yaw": 0.0},
        },
        "duration": 30.0,
        "ego_vehicle": {"model": "hunter_se"},
    }


def _scene(scene_id: str = "scene-1") -> SceneConfig:
    return SceneConfig(
        scene_id=scene_id,
        map_id="Town03",
        duration_seconds=30.0,
        ego_vehicle={"spawn_point": {"x": 0.0, "y": 0.0}},
    )


def _snapshot(status: SceneStatus) -> SceneStateSnapshot:
    return SceneStateSnapshot(
        scene_id="scene-1",
        status=status,
        elapsed_seconds=30.0,
        progress=1.0 if status is SceneStatus.COMPLETED else 0.4,
    )


class _BlockingRunner:
    """假运行器：start 后阻塞等待 finish（给测试注入 clock_hook 采样的窗口）。"""

    def __init__(self, snapshot: SceneStateSnapshot) -> None:
        self.snapshot = snapshot
        self.scene: Any = None
        self.started = False
        self.is_running = False
        self.detected_events: list[Any] = []
        self.hooks: dict[str, Any] = {}
        self._gate = threading.Event()

    def load_scene(self, scene: Any, **_kwargs: Any) -> None:
        self.scene = scene

    def start(self) -> None:
        self.started = True
        self.is_running = True
        self._gate.wait(5.0)

    def finish(self) -> None:
        self.is_running = False
        self._gate.set()

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def stop(self, timeout_s: float = 0.0) -> None:
        self.finish()

    def get_state_snapshot(self) -> SceneStateSnapshot:
        return self.snapshot

    def get_ego_state(self) -> dict[str, Any]:
        return {"x": 1.0, "y": 2.0, "yaw": 0.0, "velocity": 3.0}

    def actor_states(self) -> list[dict[str, Any]]:
        return []


class _Plane:
    """假执行平面（记录 hooks；无 producer/心跳）。"""

    def __init__(self, runner: _BlockingRunner) -> None:
        self.runner = runner
        self.ensure_calls: list[tuple[Any, dict[str, Any], Any]] = []
        self.released: list[str] = []

    def ensure_runner(
        self,
        instance: Any,
        *,
        on_state_change: Any = None,
        on_event: Any = None,
        runner_hooks: Optional[dict[str, Any]] = None,
    ) -> _BlockingRunner:
        self.ensure_calls.append((instance, runner_hooks or {}, on_state_change))
        self.runner.hooks = runner_hooks or {}
        return self.runner

    def get_runner(self, instance_id: str) -> _BlockingRunner:
        return self.runner

    def release(self, instance_id: str) -> None:
        self.released.append(instance_id)

    def release_all(self) -> None:
        pass

    def producer_for_sim_id(self, sim_id: str) -> None:
        return None


class _ResultProducer:
    """假节点结果生产者（只记录回传消息）。"""

    available = True

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def publish(self, message: dict[str, Any]) -> bool:
        self.messages.append(message)
        return True


def _adapter(tmp_path: Path, *, upload_on_failure: bool = False) -> AdapterSettings:
    return AdapterSettings(
        db_path=str(tmp_path / "adapter.db"),
        artifacts_dir=str(tmp_path / "artifacts"),
        watchdog_factor=3.0,
        watchdog_grace_seconds=120.0,
        record_enabled=False,
        upload_on_failure=upload_on_failure,
    )


def _record(store: InstanceStore, **overrides: Any) -> InstanceRecord:
    payload: dict[str, Any] = {
        "instance_id": "inst-1",
        "sim_id": "sim-42",
        "scene_id": "scene-1",
        "mode": "sil",
        "scene_config": _scene_config(),
        "total_time_s": 30.0,
        "run_id": "run-7",
        "seed": 1234,
        "calib_version": "calib-v3",
        "case_key": "case-a",
    }
    payload.update(overrides)
    record = InstanceRecord(**payload)
    store.insert(record)
    return record


def _wait_terminal(store: InstanceStore, instance_id: str, timeout: float = 5.0) -> InstanceRecord:
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = store.get(instance_id)
        if record is not None and record.status in TERMINAL:
            return record
        time.sleep(0.02)
    raise AssertionError(f"instance did not finish: {store.get(instance_id)}")


def _wait_until(predicate: Any, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _read_json(directory: Path, name: str) -> dict[str, Any]:
    return json.loads((directory / name).read_text(encoding="utf-8"))


def _read_jsonl(directory: Path, name: str) -> list[dict[str, Any]]:
    text = (directory / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


class TestClockTick:
    def test_to_row_rounds(self) -> None:
        tick = ClockTick(0.0500001, 3, 1700000000.1234567)
        row = tick.to_row()
        assert row == {"sim_time": 0.05, "step_id": 3, "wall_ts": 1700000000.123457}

    def test_add_clock_tick_cap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(executor_module, "MAX_CLOCK_TICKS", 3)
        record = InstanceRecord(instance_id="i", sim_id="s", scene_id="sc")
        context = _RunContext(record=record, scene=_scene("sc"))
        for step in range(5):
            context.add_clock_tick(step * 0.05, step + 1)
        assert len(context.clock_ticks) == 3
        assert [tick.step_id for tick in context.clock_ticks] == [1, 2, 3]
        assert all(tick.wall_ts > 0 for tick in context.clock_ticks)

    def test_default_cap_constant(self) -> None:
        assert MAX_CLOCK_TICKS >= 100_000


class TestReplayBundleBuilder:
    def _manager(self, tmp_path: Path, settings: HunterSimSettings) -> ArtifactManager:
        return ArtifactManager(
            settings.cloud,
            artifacts_dir=str(tmp_path / "artifacts"),
            bucket="hunter-raw-data",
            sim_id="sim-42",
            scene_id="scene-1",
        )

    def test_manifest_complete(
        self, tmp_path: Path, test_settings: HunterSimSettings
    ) -> None:
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        try:
            record = _record(store)
            manager = self._manager(tmp_path, test_settings)
            builder = ReplayBundleBuilder(test_settings, _adapter(tmp_path))
            ticks = [ClockTick(0.05, 1, 1700000000.0), ClockTick(0.10, 2, 1700000000.05)]
            stats = RecordStats(
                start_time=1700000000.0,
                end_time=1700000030.0,
                frame_count=120,
                topics=("/camera", "/lidar"),
                size_bytes=4096,
                path=str(tmp_path / "rec.mcap"),
            )
            endpoint = SimpleNamespace(
                host="127.0.0.1", rpc_port=2000, stream_port=2001, tm_port=8000
            )
            artifacts = builder.build(
                manager,
                record=record,
                scene=_scene(),
                clock_ticks=ticks,
                evaluation={
                    "passed": True,
                    "verdict": "PASSED",
                    "invalid_reasons": [],
                    "data_quality": {"control_frames": 3},
                },
                record_stats=stats,
                endpoint=endpoint,
            )
            assert [item.name for item in artifacts] == [
                "replay_manifest.json",
                "clock_log.jsonl",
            ]
            manifest = _read_json(manager.directory, "replay_manifest.json")
            assert manifest["run_id"] == "run-7"
            assert manifest["instance_id"] == "inst-1"
            assert manifest["sim_id"] == "sim-42"
            assert manifest["case_key"] == "case-a"
            assert manifest["seed"] == 1234
            assert manifest["calib_version"] == "calib-v3"
            assert manifest["config_snapshot"] == _scene_config()
            assert manifest["engine_endpoint"] == {
                "host": "127.0.0.1",
                "rpc_port": 2000,
                "stream_port": 2001,
                "tm_port": 8000,
            }
            versions = manifest["versions"]
            assert set(versions) == {"hunter_sim", "carla", "sim_contract", "vil_constraint"}
            assert versions["hunter_sim"]
            assert versions["sim_contract"] == "1.1.0"
            assert versions["vil_constraint"] == "1.0.0"
            assert manifest["recording"]["local_path"] == str(tmp_path / "rec.mcap")
            assert manifest["recording"]["frame_count"] == 120
            assert manifest["recording"]["topics"] == ["/camera", "/lidar"]
            assert manifest["clock"]["tick_count"] == 2
            assert manifest["clock"]["first_sim_time"] == 0.05
            assert manifest["clock"]["last_sim_time"] == 0.10
            assert manifest["clock"]["truncated"] is False
            assert manifest["evaluation_passed"] is True
            # V3.12.0：三态判定与数据质量摘要写入回放清单
            assert manifest["verdict"] == "PASSED"
            assert manifest["invalid_reasons"] == []
            assert manifest["data_quality"] == {"control_frames": 3}
            rows = _read_jsonl(manager.directory, "clock_log.jsonl")
            assert [row["step_id"] for row in rows] == [1, 2]
            assert all("wall_ts" in row and "sim_time" in row for row in rows)
        finally:
            store.close()

    def test_manifest_minimal(
        self, tmp_path: Path, test_settings: HunterSimSettings
    ) -> None:
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        try:
            record = _record(store, run_id="", seed=None, calib_version="", case_key="")
            manager = self._manager(tmp_path, test_settings)
            builder = ReplayBundleBuilder(test_settings, _adapter(tmp_path))
            builder.build(
                manager,
                record=record,
                scene=_scene(),
                clock_ticks=[],
                evaluation=None,
                record_stats=None,
                endpoint=None,
            )
            manifest = _read_json(manager.directory, "replay_manifest.json")
            assert manifest["run_id"] is None
            assert manifest["seed"] is None
            assert manifest["calib_version"] is None
            assert manifest["case_key"] is None
            assert manifest["engine_endpoint"] is None
            assert manifest["recording"] is None
            assert manifest["clock"]["tick_count"] == 0
            assert manifest["evaluation_passed"] is None
            # V3.12.0：失败路径无评估时三态相关字段降级为空值
            assert manifest["verdict"] is None
            assert manifest["invalid_reasons"] == []
            assert manifest["data_quality"] == {}
            assert _read_jsonl(manager.directory, "clock_log.jsonl") == []
        finally:
            store.close()


class TestExecutorReplayIntegration:
    def _executor(
        self,
        test_settings: HunterSimSettings,
        tmp_path: Path,
        store: InstanceStore,
        plane: _Plane,
        *,
        upload_on_failure: bool = False,
    ) -> SimulationExecutor:
        return SimulationExecutor(test_settings, _adapter(tmp_path, upload_on_failure=upload_on_failure), store, plane)

    def test_success_bundle_end_to_end(
        self, test_settings: HunterSimSettings, tmp_path: Path
    ) -> None:
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        runner = _BlockingRunner(_snapshot(SceneStatus.COMPLETED))
        plane = _Plane(runner)
        executor = self._executor(test_settings, tmp_path, store, plane)
        try:
            record = _record(store)
            executor.start()
            executor.submit(record)
            assert _wait_until(lambda: runner.started)
            hooks = plane.ensure_calls[0][1]
            # 无 ROS 桥接也必须装配 clock_hook（回放包时钟采样不依赖 ROS）
            assert "clock_hook" in hooks
            hooks["clock_hook"](0.05, 1)
            hooks["clock_hook"](0.10, 2)
            runner.finish()
            final = _wait_terminal(store, record.instance_id)
            assert final.status == "succeeded"
            assert final.result is not None
            names = [item["name"] for item in final.result["artifacts"]]
            assert names[-2:] == ["replay_manifest.json", "clock_log.jsonl"]
            assert final.result["replay_manifest"].endswith("/replay_manifest.json")

            directory = tmp_path / "artifacts" / "sim-42" / "scene-1"
            manifest = _read_json(directory, "replay_manifest.json")
            assert manifest["run_id"] == "run-7"
            assert manifest["seed"] == 1234
            assert manifest["calib_version"] == "calib-v3"
            assert manifest["config_snapshot"] == _scene_config()
            assert manifest["clock"]["tick_count"] == 2
            assert manifest["evaluation_passed"] is True
            rows = _read_jsonl(directory, "clock_log.jsonl")
            assert [(row["sim_time"], row["step_id"]) for row in rows] == [(0.05, 1), (0.1, 2)]
            assert all(row["wall_ts"] > 0 for row in rows)
        finally:
            executor.stop()
            store.close()

    def test_failure_bundle_evidence_when_upload_on_failure(
        self, test_settings: HunterSimSettings, tmp_path: Path
    ) -> None:
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        runner = _BlockingRunner(_snapshot(SceneStatus.FAILED))
        plane = _Plane(runner)
        executor = self._executor(
            test_settings, tmp_path, store, plane, upload_on_failure=True
        )
        try:
            record = _record(store)
            executor.start()
            executor.submit(record)
            assert _wait_until(lambda: runner.started)
            runner.hooks["clock_hook"](0.05, 1)
            runner.finish()
            final = _wait_terminal(store, record.instance_id)
            assert final.status == "failed"
            # 证据合并在终态落库后异步执行，轮询等待 replay 引用出现
            assert _wait_until(
                lambda: (
                    (store.get(record.instance_id) or record).result is not None
                    and "replay_manifest"
                    in ((store.get(record.instance_id) or record).result or {})
                )
            )
            final = store.get(record.instance_id)
            assert final is not None and final.result is not None
            assert final.result["success"] is False
            names = [item["name"] for item in final.result["artifacts"]]
            assert "replay_manifest.json" in names
            assert "clock_log.jsonl" in names
            assert final.result["replay_manifest"].endswith("/replay_manifest.json")
            directory = tmp_path / "artifacts" / "sim-42" / "scene-1"
            manifest = _read_json(directory, "replay_manifest.json")
            assert manifest["clock"]["tick_count"] == 1
            assert manifest["evaluation_passed"] is False
        finally:
            executor.stop()
            store.close()

    def test_failure_default_keeps_no_bundle(
        self, test_settings: HunterSimSettings, tmp_path: Path
    ) -> None:
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        runner = _BlockingRunner(_snapshot(SceneStatus.FAILED))
        plane = _Plane(runner)
        executor = self._executor(test_settings, tmp_path, store, plane)
        try:
            record = _record(store)
            executor.start()
            executor.submit(record)
            assert _wait_until(lambda: runner.started)
            runner.finish()
            final = _wait_terminal(store, record.instance_id)
            assert final.status == "failed"
            # 默认失败路径不留回放包（存量行为不变；result 仅含终态快照）
            assert "replay_manifest" not in (final.result or {})
            names = [item["name"] for item in (final.result or {}).get("artifacts", [])]
            assert "replay_manifest.json" not in names
            directory = tmp_path / "artifacts" / "sim-42" / "scene-1"
            assert not (directory / "replay_manifest.json").exists()
        finally:
            executor.stop()
            store.close()

    def test_node_result_references_replay(
        self, test_settings: HunterSimSettings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        runner = _BlockingRunner(_snapshot(SceneStatus.COMPLETED))
        plane = _Plane(runner)
        executor = self._executor(test_settings, tmp_path, store, plane)
        producer = _ResultProducer()
        monkeypatch.setattr(executor, "_result_producer_for", lambda: producer)
        try:
            record = _record(store)
            executor.start()
            executor.submit(record)
            assert _wait_until(lambda: runner.started)
            runner.finish()
            _wait_terminal(store, record.instance_id)
            assert _wait_until(lambda: bool(producer.messages))
            message = producer.messages[-1]
            names = [item["name"] for item in message["artifacts"]]
            assert "replay_manifest.json" in names
            assert "clock_log.jsonl" in names
        finally:
            executor.stop()
            store.close()
