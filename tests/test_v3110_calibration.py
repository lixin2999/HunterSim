"""V3.11.0 标定版本阻断校验专项单测（HunterSim Step D）。

覆盖：
- ensure_calib_version：匹配放行 / 不匹配阻断 / 任一侧空兼容放行；
- CalibrationParams.calib_version 与 CalibrationManager 持久化往返（旧文件兼容）；
- map_calibration 透传平台 calib_version；
- VILRuntime.start / EdgeLinkRuntime.start 不匹配阻断（不建立任何连接）；
- executor 捕获 CalibrationMismatchError → 实例 FAILED（calibration_mismatch 前缀）。

用桩件隔离 Kafka/CARLA，不启动真实消费线程。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.common.exceptions import CalibrationMismatchError
from hunter_sim.common.models import HunterSimSettings, KafkaSettings, SceneStatus, VILSettings
from hunter_sim.engine.coordinate_converter import CalibrationParams
from hunter_sim.platform_adapter import executor as executor_module
from hunter_sim.platform_adapter import vil as vil_module
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.executor import SimulationExecutor
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.platform_adapter.scene_mapper import map_calibration
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.platform_adapter.vil import VILRuntime
from hunter_sim.scene_runner.scene_state_manager import SceneStateSnapshot
from hunter_sim.vil_mapper.calibration_manager import CalibrationManager, ensure_calib_version

_SIM_ID = "sim-d-1"
_VEHICLE_ID = "HUNTER-001"


def _kafka() -> KafkaSettings:
    return KafkaSettings(bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT")


def _settings() -> HunterSimSettings:
    return HunterSimSettings(env="dev", kafka=_kafka(), vil=VILSettings())


def _vil_config(calib_version: str) -> dict[str, Any]:
    return {
        "calibration": {
            "map_x": 0.0,
            "map_y": 0.0,
            "map_heading": 0.0,
            "odom_x": 0.0,
            "odom_y": 0.0,
            "odom_heading": 0.0,
            "calib_version": calib_version,
        }
    }


# ─── ensure_calib_version 判定 ───────────────────────────────────────────────


class TestEnsureCalibVersion:
    def test_match_passes(self) -> None:
        ensure_calib_version("cal-1", "cal-1", session="s1")

    def test_mismatch_raises_with_context(self) -> None:
        with pytest.raises(CalibrationMismatchError) as excinfo:
            ensure_calib_version("cal-B", "cal-A", session="vil sim_id=sim-d-1")
        exc = excinfo.value
        assert exc.expected == "cal-B"
        assert exc.actual == "cal-A"
        assert exc.session == "vil sim_id=sim-d-1"
        assert exc.module == "vil_mapper"
        assert exc.operation == "calibration_check"
        text = str(exc)
        assert "calib_version mismatch" in text
        assert "cal-B" in text and "cal-A" in text

    def test_empty_expected_passes(self) -> None:
        ensure_calib_version("", "cal-A")

    def test_empty_actual_passes(self) -> None:
        ensure_calib_version("cal-B", "")

    def test_both_empty_passes(self) -> None:
        ensure_calib_version("", "")


# ─── CalibrationParams / CalibrationManager ─────────────────────────────────


class TestCalibrationVersionPersistence:
    def test_default_version_empty(self) -> None:
        assert CalibrationParams().calib_version == ""

    def test_save_load_roundtrip_keeps_version(self, tmp_path: Path) -> None:
        path = tmp_path / "calib.json"
        manager = CalibrationManager(path)
        manager.save(CalibrationParams(x0=1.0, y0=2.0, calib_version="cal-7"))
        reloaded = CalibrationManager(path).load()
        assert reloaded.calib_version == "cal-7"
        assert reloaded.x0 == pytest.approx(1.0)

    def test_legacy_file_without_version_loads(self, tmp_path: Path) -> None:
        path = tmp_path / "legacy.json"
        path.write_text(
            json.dumps({"x0": 3.0, "y0": 4.0, "yaw0": 0.0, "z_source": "map"}),
            encoding="utf-8",
        )
        params = CalibrationManager(path).load()
        assert params.calib_version == ""
        assert params.x0 == pytest.approx(3.0)


class TestMapCalibrationVersion:
    def test_passthrough_version(self) -> None:
        params = map_calibration(_vil_config("cal-3"))
        assert params is not None
        assert params.calib_version == "cal-3"

    def test_missing_version_defaults_empty(self) -> None:
        config = _vil_config("cal-3")
        del config["calibration"]["calib_version"]
        params = map_calibration(config)
        assert params is not None
        assert params.calib_version == ""

    def test_no_calibration_returns_none(self) -> None:
        assert map_calibration({"target_hz": 10.0}) is None


# ─── VILRuntime.start 阻断 ───────────────────────────────────────────────────


class _FakeConsumer:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.started = 0
        self.stopped = 0

    def start(self) -> None:
        self.started += 1

    def stop(self, timeout_s: float = 3.0) -> None:
        self.stopped += 1

    def reset_ordering_guard(self) -> None:
        return None


def _vil_runtime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    platform_version: str,
    session_version: Optional[str],
) -> VILRuntime:
    monkeypatch.setattr(vil_module, "VILDataConsumer", _FakeConsumer)
    vil_config = _vil_config(session_version) if session_version is not None else None
    return VILRuntime(
        _settings(),
        sim_id=_SIM_ID,
        vehicle_id=_VEHICLE_ID,
        vil_config=vil_config,
        runner_provider=lambda: SimpleNamespace(),
        calib_version=platform_version,
    )


class TestVilRuntimeCalibGate:
    def test_mismatch_blocks_before_consumer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runtime = _vil_runtime(
            monkeypatch, platform_version="cal-B", session_version="cal-A"
        )
        with pytest.raises(CalibrationMismatchError):
            runtime.start()
        assert runtime._consumer is None  # noqa: SLF001  未建立任何连接
        assert runtime._publisher is None  # noqa: SLF001

    def test_match_starts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _vil_runtime(
            monkeypatch, platform_version="cal-A", session_version="cal-A"
        )
        runtime.start()
        assert runtime._consumer is not None  # noqa: SLF001
        runtime.stop()

    def test_empty_platform_version_passes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runtime = _vil_runtime(
            monkeypatch, platform_version="", session_version="cal-A"
        )
        runtime.start()
        runtime.stop()

    def test_empty_session_version_passes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runtime = _vil_runtime(
            monkeypatch, platform_version="cal-B", session_version=None
        )
        runtime.start()
        runtime.stop()


# ─── EdgeLinkRuntime.start 阻断 ──────────────────────────────────────────────


class _Producer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes]] = []
        self.closed = False

    def send(self, topic: str, key: bytes = b"", value: bytes = b"") -> None:
        self.sent.append((topic, value))

    def flush(self, timeout: float = 0.0) -> None:
        return None

    def close(self, timeout: float = 0.0) -> None:
        self.closed = True


class _Consumer:
    def __init__(self) -> None:
        self._gate = threading.Event()
        self.closed = False

    def poll(self, timeout_ms: int = 0) -> dict[str, Any]:
        self._gate.wait(0.05)
        return {}

    def close(self) -> None:
        self.closed = True
        self._gate.set()


def _edge_link(
    *,
    platform_version: str,
    edge_config: Optional[dict[str, Any]],
) -> tuple[EdgeLinkRuntime, _Producer, _Consumer]:
    prod = _Producer()
    cons = _Consumer()
    link = EdgeLinkRuntime(
        _settings(),
        sim_id=_SIM_ID,
        runner_provider=lambda: None,
        scene_id="scene-d",
        map_id="Town03",
        edge_config=edge_config,
        producer_factory=lambda: prod,
        consumer_factory=lambda _topics: cons,
        calib_version=platform_version,
    )
    return link, prod, cons


class TestEdgeLinkCalibGate:
    def test_mismatch_blocks_before_producer(self) -> None:
        link, prod, _cons = _edge_link(
            platform_version="cal-B", edge_config={"calib_version": "cal-A"}
        )
        with pytest.raises(CalibrationMismatchError):
            link.start()
        assert link._producer is None  # noqa: SLF001  未建立任何连接
        assert prod.closed is False

    def test_match_starts_and_stops(self) -> None:
        link, prod, cons = _edge_link(
            platform_version="cal-A", edge_config={"calib_version": "cal-A"}
        )
        link.start()
        try:
            assert link._producer is prod  # noqa: SLF001
        finally:
            link.stop()
        assert prod.closed is True
        assert cons.closed is True

    def test_session_without_version_passes(self) -> None:
        link, _prod, _cons = _edge_link(platform_version="cal-B", edge_config=None)
        link.start()
        link.stop()

    def test_empty_platform_version_passes(self) -> None:
        link, _prod, _cons = _edge_link(
            platform_version="", edge_config={"calib_version": "cal-A"}
        )
        link.start()
        link.stop()


# ─── executor 失败落库 ───────────────────────────────────────────────────────


class _BoomVIL:
    """假 VIL 运行时：start 即抛标定版本不一致。"""

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.stopped = 0

    def step(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def status_override(self) -> None:
        return None

    def start(self) -> None:
        raise CalibrationMismatchError("cal-B", "cal-A", session=f"vil sim_id={_SIM_ID}")

    def stop(self, timeout_s: float = 3.0) -> None:
        self.stopped += 1


class _FakeRunner:
    def __init__(self) -> None:
        self.is_running = False
        self.on_state_change: Any = None
        self.hooks: dict[str, Any] = {}
        self.detected_events: list[Any] = []

    def load_scene(self, scene: Any, **_kwargs: Any) -> None:
        return None

    def start(self) -> None:
        self.is_running = True

    def stop(self, timeout_s: float = 0.0) -> None:
        self.is_running = False

    def pause(self) -> None:
        return None

    def resume(self) -> None:
        return None

    def get_state_snapshot(self) -> SceneStateSnapshot:
        return SceneStateSnapshot(
            scene_id="scene-1", status=SceneStatus.COMPLETED, progress=0.0
        )

    def get_ego_state(self) -> dict[str, Any]:
        return {"x": 1.0, "y": 2.0, "yaw": 0.0, "velocity": 0.0}

    def actor_states(self) -> list[dict[str, Any]]:
        return []


class _FakePlane:
    def __init__(self, runner: _FakeRunner) -> None:
        self.runner = runner
        self.released: list[str] = []

    def ensure_runner(
        self,
        instance: Any,
        *,
        on_state_change: Any = None,
        on_event: Any = None,
        runner_hooks: Optional[dict[str, Any]] = None,
    ) -> _FakeRunner:
        self.runner.on_state_change = on_state_change
        self.runner.hooks = runner_hooks or {}
        return self.runner

    def get_runner(self, instance_id: str) -> _FakeRunner:
        return self.runner

    def release(self, instance_id: str) -> None:
        self.released.append(instance_id)

    def release_all(self) -> None:
        return None

    def producer_for_sim_id(self, sim_id: str) -> None:
        return None


class TestExecutorCalibFailure:
    def test_mismatch_marks_failed_with_prefix(
        self,
        test_settings: HunterSimSettings,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(executor_module, "VILRuntime", _BoomVIL)
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        plane = _FakePlane(_FakeRunner())
        executor = SimulationExecutor(
            test_settings,
            AdapterSettings(
                db_path=str(tmp_path / "adapter.db"),
                artifacts_dir=str(tmp_path / "artifacts"),
                record_enabled=False,
            ),
            store,
            plane,
        )
        record = InstanceRecord(
            instance_id="inst-cal-1",
            sim_id=_SIM_ID,
            scene_id="scene-1",
            scene_name="标定阻断",
            mode="vil",
            vehicle_id=_VEHICLE_ID,
            calib_version="cal-B",
            scene_config={
                "map": {
                    "map_id": "Town03",
                    "spawn_point": {"x": 1.0, "y": 2.0, "z": 0.0, "yaw": 0.0},
                },
                "duration": 30.0,
                "ego_vehicle": {"model": "hunter_se"},
                "actors": [],
            },
            total_time_s=30.0,
            actors_count=1,
        )
        store.insert(record)
        executor.start()
        try:
            executor.submit(record)
            deadline = time.time() + 5.0
            final: Optional[InstanceRecord] = None
            while time.time() < deadline:
                final = store.get(record.instance_id)
                if final is not None and final.status in {"succeeded", "failed", "canceled"}:
                    break
                time.sleep(0.02)
            assert final is not None
            assert final.status == "failed"
            assert final.carla_status == "FAILED"
            assert final.message.startswith("calibration_mismatch")
            assert "cal-B" in final.message and "cal-A" in final.message
        finally:
            executor.stop()
            store.close()
