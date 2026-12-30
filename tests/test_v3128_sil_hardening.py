"""V3.12.8 真 SIL 加固专项单测。

覆盖本轮异常分析报告 §6 的修复点：
- 版本单一事实源：``app_version()`` 与 ``/viz/api/status.version`` 与 ``pyproject.toml`` 一致（当前 3.12.13），
  且 status 骨架含 ``platform.sim_data`` 零值字段；
- 日志按 run 隔离：启动时归档旧日志、空文件/不存在不归档、只保留
  ``backup_count`` 份归档；
- SimDataProducer 失败可观测：同步失败首条必报 + 10s 汇总抑制、异步 errback
  计数、缓冲溢出计数，``stats()`` 暴露各失败面；
- executor/service ``sim_data`` 状态：无上下文/无 producer 时 enabled=False，
  有 producer 时透传计数并补 enabled=True（不得伪装已接入）；
- 评估 SIL 完成度判据：偏道、物理卡滞、低速卡滞、路线未推进、终航点未到达；
- 资产缺失显式降级 WARNING：ego 蓝图回退、动物参与者的 walker 降级。

用桩件隔离 Kafka/CARLA，不启动消费线程。
"""

from __future__ import annotations

import logging
import os
import time
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from hunter_sim.cloud.sim_data_producer import SimDataProducer
from hunter_sim.common.models import CloudSettings, HunterSimSettings
from hunter_sim.common.utils import _isolate_previous_log_file
from hunter_sim.common.version import app_version
from hunter_sim.eval_service.evaluation_engine import EvaluationEngine
from hunter_sim.platform_adapter.app import create_app
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.executor import SimulationExecutor, _RunContext
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.platform_adapter.service import AdapterService
from hunter_sim.scene_runner.builtin_scenario import BuiltinScenario
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import MockLocation, MockTransform, MockWorld

_SIM_ID = "sim-v3128"
_LOGGER = "hunter_sim.cloud.sim_data_producer"


# ─── 版本单一事实源与 /viz/api/status 骨架 ───────────────────────────────────


class TestVersionSingleSource:
    def test_app_version_matches_expected_release(self) -> None:
        assert app_version() == "3.12.13"

    def test_viz_status_exposes_version_and_sim_data_skeleton(self) -> None:
        """服务替身缺 runtime_status 时，骨架仍给出当前发布版本与 sim_data 零值。"""
        with TestClient(create_app(service=SimpleNamespace())) as client:
            body = client.get("/viz/api/status").json()
        assert body["version"] == "3.12.13"
        assert body["platform"]["sim_data"] == {
            "enabled": False,
            "send_errors": 0,
            "async_errors": 0,
            "buffer_dropped": 0,
            "buffer_size": 0,
        }


# ─── 日志按 run 隔离 ─────────────────────────────────────────────────────────


def _touch(path: Any, content: str, mtime: Optional[float] = None) -> None:
    path.write_text(content, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _base_stamp(year: int, month: int, day: int) -> float:
    return time.mktime((year, month, day, 12, 0, 0, 0, 0, -1))


class TestLogIsolation:
    def test_archives_non_empty_log_with_mtime_suffix(self, tmp_path: Any) -> None:
        log = tmp_path / "huntersim.log"
        _touch(log, "old run\n", _base_stamp(2026, 1, 2))

        archived = _isolate_previous_log_file(str(log), 5)

        assert archived is not None
        assert not log.exists()
        assert os.path.basename(archived) == "huntersim-20260102-120000.log"
        assert (tmp_path / "huntersim-20260102-120000.log").read_text(
            encoding="utf-8"
        ) == "old run\n"

    def test_empty_or_missing_log_is_not_archived(self, tmp_path: Any) -> None:
        log = tmp_path / "empty.log"
        _touch(log, "")
        assert _isolate_previous_log_file(str(log), 5) is None
        assert log.exists() and log.stat().st_size == 0
        assert _isolate_previous_log_file(str(tmp_path / "missing.log"), 5) is None
        assert _isolate_previous_log_file("", 5) is None

    def test_keeps_only_recent_backup_count_archives(self, tmp_path: Any) -> None:
        for day in (1, 2, 3):
            stamp = time.strftime(
                "%Y%m%d-%H%M%S", time.localtime(_base_stamp(2026, 1, day))
            )
            _touch(tmp_path / f"huntersim-{stamp}.log", f"run {day}\n")
        current = tmp_path / "huntersim.log"
        _touch(current, "current run\n", _base_stamp(2026, 1, 4))

        archived = _isolate_previous_log_file(str(current), 2)

        assert archived is not None
        archives = sorted(p.name for p in tmp_path.glob("huntersim-*.log"))
        assert archives == [
            "huntersim-20260103-120000.log",
            "huntersim-20260104-120000.log",
        ]


# ─── SimDataProducer 失败可观测 ──────────────────────────────────────────────


def _producer_settings() -> CloudSettings:
    return CloudSettings(
        enabled=True,
        kafka_bootstrap="fake:9092",
        sensor_data_topic_template="carla.{sim_id}.sensor_data",
        sensor_data_dlq_template="carla.{sim_id}.sensor_data.dlq",
    )


class _SyncFailProducer:
    def __init__(self) -> None:
        self.send_calls = 0

    def send(self, topic: str, key: bytes = b"", value: bytes = b"") -> Any:
        self.send_calls += 1
        raise RuntimeError("broker down")

    def flush(self, *args: Any, **kwargs: Any) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeFuture:
    def __init__(self) -> None:
        self.errback: Optional[Any] = None

    def add_errback(self, callback: Any) -> None:
        self.errback = callback


class _AsyncFutureProducer:
    def __init__(self) -> None:
        self.futures: list[_FakeFuture] = []

    def send(self, topic: str, key: bytes = b"", value: bytes = b"") -> _FakeFuture:
        future = _FakeFuture()
        self.futures.append(future)
        return future

    def flush(self, *args: Any, **kwargs: Any) -> None:
        pass

    def close(self) -> None:
        pass


class TestSimDataProducerObservability:
    def test_sync_failure_logs_first_and_throttles_then_stats(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        producer = SimDataProducer(
            _producer_settings(),
            sim_id=_SIM_ID,
            producer_factory=lambda _s, _sim: _SyncFailProducer(),
        )
        assert producer.connect() is True

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            for i in range(4):
                assert producer.publish_telemetry({"seq": i}) is False

        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 1  # 首条必报，其余 3 条被 10s 窗口抑制
        assert "失败（topic=" in warnings[0].getMessage()
        stats = producer.stats()
        assert stats["send_errors"] == 4
        assert stats["buffer_size"] == 4
        assert stats["async_errors"] == 0
        assert stats["buffer_dropped"] == 0

    def test_async_errback_counts_and_rebuffers(self) -> None:
        fake = _AsyncFutureProducer()
        producer = SimDataProducer(
            _producer_settings(),
            sim_id=_SIM_ID,
            producer_factory=lambda _s, _sim: fake,
        )
        assert producer.connect() is True

        assert producer.publish_telemetry({"seq": 1}) is True
        assert len(fake.futures) == 1 and callable(fake.futures[0].errback)
        fake.futures[0].errback(RuntimeError("delivery timeout"))

        stats = producer.stats()
        assert stats["send_errors"] == 0
        assert stats["async_errors"] == 1
        assert stats["buffer_size"] == 1

    def test_buffer_overflow_is_counted_in_stats(self) -> None:
        producer = SimDataProducer(_producer_settings(), sim_id=_SIM_ID)

        for i in range(2001):
            producer._buffer_message("carla.x.sensor_data", b"k", f"{i}".encode())  # noqa: SLF001

        stats = producer.stats()
        assert stats["buffer_dropped"] == 1
        assert stats["buffer_size"] == 2000


# ─── executor / service sim_data 状态 ────────────────────────────────────────


class _StubPlane:
    def __init__(self, producer: Any) -> None:
        self._producer = producer

    def producer_for_sim_id(self, sim_id: str) -> Any:
        return self._producer if sim_id == _SIM_ID else None


class _StubProducer:
    def __init__(self, stats: Any) -> None:
        self._stats = stats

    def stats(self) -> Any:
        return self._stats


def _record() -> InstanceRecord:
    return InstanceRecord(
        instance_id="inst-v3128",
        sim_id=_SIM_ID,
        scene_id="scene-v3128",
        scene_name="V3.12.8 测试场景",
    )


class TestSimDataStatus:
    def test_executor_without_context_or_producer_returns_disabled(self) -> None:
        settings = HunterSimSettings()
        adapter = AdapterSettings(db_path="unused.db", artifacts_dir="unused")
        executor = SimulationExecutor(settings, adapter, None, _StubPlane(None))  # type: ignore[arg-type]

        assert executor.sim_data_status("missing")["enabled"] is False
        executor._contexts["inst-v3128"] = _RunContext(  # noqa: SLF001
            record=_record(), scene=None  # type: ignore[arg-type]
        )
        status = executor.sim_data_status("inst-v3128")
        assert status["enabled"] is False
        assert status["send_errors"] == 0

    def test_executor_with_producer_defaults_enabled_true(self) -> None:
        settings = HunterSimSettings()
        adapter = AdapterSettings(db_path="unused.db", artifacts_dir="unused")
        producer = _StubProducer(
            {"sim_id": _SIM_ID, "available": True, "send_errors": 3, "buffer_size": 2}
        )
        executor = SimulationExecutor(settings, adapter, None, _StubPlane(producer))  # type: ignore[arg-type]
        executor._contexts["inst-v3128"] = _RunContext(  # noqa: SLF001
            record=_record(), scene=None  # type: ignore[arg-type]
        )

        status = executor.sim_data_status("inst-v3128")

        assert status["enabled"] is True
        assert status["send_errors"] == 3
        assert status["buffer_size"] == 2

    def test_service_preserves_explicit_enabled_false(self) -> None:
        """执行器明确 enabled=False 时不得伪装已接入（原无条件置 True 的回归）。"""
        service = AdapterService(
            HunterSimSettings(),
            AdapterSettings(db_path="unused.db", artifacts_dir="unused"),
            None,  # type: ignore[arg-type]
            SimpleNamespace(sim_data_status=lambda _id: {"enabled": False, "send_errors": 0}),
        )

        status = service.sim_data("inst-1")

        assert status["enabled"] is False

    def test_service_runtime_status_exposes_sim_data(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        from hunter_sim.platform_adapter.store import InstanceStore

        monkeypatch.setattr(
            "hunter_sim.platform_adapter.service._tcp_open", lambda _h, _p: True
        )
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        try:
            record = _record()
            store.insert(record)
            store.patch(record.instance_id, status="running", carla_status="RUNNING")
            executor = SimpleNamespace(
                sim_data_status=lambda _id: {
                    "enabled": True,
                    "send_errors": 5,
                    "async_errors": 1,
                    "buffer_dropped": 2,
                    "buffer_size": 7,
                }
            )
            service = AdapterService(
                HunterSimSettings(),
                AdapterSettings(db_path="unused.db", artifacts_dir="unused"),
                store,
                executor,
            )

            status = service.runtime_status()

            assert status["platform"]["sim_data"]["enabled"] is True
            assert status["platform"]["sim_data"]["send_errors"] == 5
            assert status["platform"]["sim_data"]["buffer_size"] == 7
        finally:
            store.close()


# ─── 评估 SIL 完成度判据 ─────────────────────────────────────────────────────


def _sil_states(speed: float = 5.0) -> list[dict[str, Any]]:
    return [
        {
            "sim_time": i * 0.1,
            "time_stamp": i * 0.1,
            "x": i * 0.5,
            "y": 0.0,
            "vehicle_speed": speed,
            "acceleration": (0.0, 0.0, 0.0),
            "steering": 0.0,
        }
        for i in range(12)
    ]


def _evaluate_sil(sil: Optional[dict[str, Any]]) -> Any:
    return EvaluationEngine().evaluate_scene(
        scene_id="scene-v3128",
        vehicle_states=_sil_states(),
        events=[],
        collision_events=[],
        ttc_samples=[5.0],
        min_distances=[10.0],
        scene_duration_s=1.2,
        desired_speed_ms=5.0,
        edge_control_frames=10,
        sil_completion=sil,
    )


class TestSilCompletionCriteria:
    def test_healthy_completion_passes(self) -> None:
        result = _evaluate_sil(
            {
                "waypoint_total": 10,
                "route_length_m": 100.0,
                "progress_m": 95.0,
                "final_waypoint_distance_m": 2.0,
                "lane_offset_max_m": 0.4,
                "physical_stuck_events": 0,
                "speed_stuck_events": 0,
            }
        )

        assert result.passed is True
        assert result.success_criteria["sil_completion_ok"] is True
        assert result.success_criteria["sil_completion_reasons"] == []

    def test_lane_departure_reason(self) -> None:
        result = _evaluate_sil({"lane_offset_max_m": 3.0})

        assert result.passed is False
        assert "sil_lane_departure" in result.success_criteria["sil_completion_reasons"]

    def test_physical_and_speed_stuck_reasons(self) -> None:
        result = _evaluate_sil(
            {"physical_stuck_events": 1, "speed_stuck_events": 2}
        )

        reasons = result.success_criteria["sil_completion_reasons"]
        assert result.passed is False
        assert "sil_physical_stuck" in reasons
        assert "sil_speed_stuck" in reasons

    def test_route_not_progressed_reason(self) -> None:
        result = _evaluate_sil(
            {
                "waypoint_total": 10,
                "route_length_m": 100.0,
                "progress_m": 1.0,
                "final_waypoint_distance_m": 2.0,
            }
        )

        assert result.passed is False
        assert "sil_route_not_progressed" in result.success_criteria["sil_completion_reasons"]

    def test_waypoints_not_completed_reason(self) -> None:
        # 路程够短（40m ≤ 5m/s × 1.2s × 0.8 = 4.8m? 不成立）改用更长时长场景
        engine = EvaluationEngine()
        result = engine.evaluate_scene(
            scene_id="scene-v3128",
            vehicle_states=_sil_states(),
            events=[],
            collision_events=[],
            ttc_samples=[5.0],
            min_distances=[10.0],
            scene_duration_s=20.0,
            desired_speed_ms=5.0,
            edge_control_frames=10,
            sil_completion={
                "waypoint_total": 10,
                "route_length_m": 40.0,
                "progress_m": 35.0,
                "final_waypoint_distance_m": 20.0,
                "completed_route": False,
            },
        )

        assert result.passed is False
        assert "sil_waypoints_not_completed" in result.success_criteria[
            "sil_completion_reasons"
        ]

    def test_no_sil_completion_keeps_legacy_behavior(self) -> None:
        result = _evaluate_sil(None)

        assert result.success_criteria["sil_completion"] is None
        assert result.success_criteria["sil_completion_ok"] is True


# ─── 资产缺失显式降级 WARNING ────────────────────────────────────────────────


_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-v3128",
    "map_id": "Town06",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": True,
        "initial_speed_ms": 1.2,
    },
    "traffic_participants": [],
}


def _scenario(overrides: Optional[dict[str, Any]] = None) -> BuiltinScenario:
    config = SceneConfig(**{**_BASE_CONFIG, **(overrides or {})})
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
    )


class TestAssetDegradationWarnings:
    def test_ego_blueprint_fallback_logs_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        world = MockWorld()
        library = world.get_blueprint_library()
        library._blueprints = [  # noqa: SLF001
            bp for bp in library._blueprints if not bp.id.startswith("vehicle.hunter_se")  # noqa: SLF001
        ]

        with caplog.at_level(logging.WARNING):
            _scenario().setup(world)

        text = caplog.text
        assert "ego_blueprint_degraded" in text
        assert "vehicle.tesla.model3" in text

    def test_animal_participant_degrades_to_walker_with_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        scenario = _scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "dog-1",
                        "actor_type": "walker",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 12.0, "y": 0.0},
                        "behavior": "static",
                        "speed_ms": 3.0,
                        "animal_kind": "dog",
                    }
                ]
            }
        )

        with caplog.at_level(logging.WARNING):
            scenario.setup(MockWorld())

        text = caplog.text
        assert "participant_asset_degraded" in text
        assert "animal_kind=dog" in text
        assert "速度=3.00 m/s" in text
