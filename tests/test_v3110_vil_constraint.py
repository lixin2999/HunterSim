"""V3.11.0 VIL 双向闭环专项单测（HunterSim Step C）。

覆盖：
- VILConstraintPublisher：约束评估规则（TTC/THW/危险区优先级）、
  sim_time 限频与 seq 单调、契约字段完整性、时钟未知/未启动不发布、
  start 快速失败、stop 幂等；
- vil_state_parser：safety 段归一化与 calib_version 透传（旧版兼容）；
- BuiltinScenario.vil_constraint_snapshot：度量导出与危险区中心；
- VILRuntime：constraint_enabled 默认关、vil_config 覆盖、step 随 tick
  发布、stats 新键（constraints_published/active_level/vehicle_safety）。

用桩件隔离 Kafka/CARLA，不启动真实消费线程。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud.vil_state_parser import parse_vil_state
from hunter_sim.common.exceptions import KafkaConnectionError
from hunter_sim.common.models import HunterSimSettings, KafkaSettings, VILSettings
from hunter_sim.platform_adapter import vil as vil_module
from hunter_sim.platform_adapter.vil import VILRuntime
from hunter_sim.scene_runner.builtin_scenario import BuiltinScenario
from hunter_sim.scene_runner.event_detector import EventDetector, TriggerMetrics
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from hunter_sim.vil_mapper.vil_constraint_publisher import VILConstraintPublisher
from tests.mocks.carla_mocks import MockLocation, MockTransform, MockWorld

_SIM_ID = "sim-c-1"
_VEHICLE_ID = "HUNTER-001"

_REQUIRED_KEYS = {
    "schema_version",
    "sim_id",
    "vehicle_id",
    "seq",
    "sim_ts",
    "step_id",
    "constraint_type",
    "level",
    "issued_at",
    "ttl_ms",
}


class _Producer:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[tuple[str, bytes, bytes]] = []
        self.flushed = 0
        self.closed = 0
        self._fail = fail

    def send(self, topic: str, key: bytes = b"", value: bytes = b"") -> None:
        if self._fail:
            raise RuntimeError("broker down")
        self.sent.append((topic, key, value))

    def flush(self, timeout: float = 0.0) -> None:
        self.flushed += 1

    def close(self, timeout: float = 0.0) -> None:
        self.closed += 1


def _kafka() -> KafkaSettings:
    return KafkaSettings(bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT")


def _publisher(
    producer: _Producer,
    *,
    hz: float = 10.0,
    ttl_ms: int = 1000,
    calib_version: str = "cal-1",
    run_id: str = "run-1",
) -> VILConstraintPublisher:
    pub = VILConstraintPublisher(
        _kafka(),
        sim_id=_SIM_ID,
        vehicle_id=_VEHICLE_ID,
        hz=hz,
        ttl_ms=ttl_ms,
        calib_version=calib_version,
        run_id=run_id,
        producer_factory=lambda: producer,
    )
    pub.start()
    return pub


def _messages(producer: _Producer) -> list[dict[str, Any]]:
    return [json.loads(value.decode("utf-8")) for _t, _k, value in producer.sent]


# ─── 约束评估规则 ────────────────────────────────────────────────────────────


class TestConstraintRules:
    def test_no_risk_publishes_nothing(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        assert pub.maybe_publish(1.0, 50, {"ttc_s": 10.0, "thw_s": 5.0}) is None
        assert prod.sent == []
        assert pub.stats["active_level"] is None

    def test_ttc_warn_speed_limit(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        msg = pub.maybe_publish(1.0, 50, {"ttc_s": 2.5})
        assert msg is not None
        assert msg["constraint_type"] == "speed_limit"
        assert msg["level"] == "warn"
        assert msg["speed_limit_ms"] == pytest.approx(0.5)

    def test_ttc_stop_speed_limit_zero(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        msg = pub.maybe_publish(1.0, 50, {"ttc_s": 1.0})
        assert msg is not None
        assert msg["level"] == "stop"
        assert msg["speed_limit_ms"] == 0.0

    def test_thw_warn(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        msg = pub.maybe_publish(1.0, 50, {"thw_s": 0.6})
        assert msg is not None and msg["level"] == "warn"

    def test_danger_zone_priority_over_ttc(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        msg = pub.maybe_publish(
            1.0,
            50,
            {"ttc_s": 1.0, "danger_zone": {"x": 10.0, "y": 2.0, "level": "stop"}},
        )
        assert msg is not None
        assert msg["constraint_type"] == "danger_zone"
        assert msg["zone"] == {
            "x": 10.0,
            "y": 2.0,
            "radius_m": 3.0,
            "frame": "carla",
        }
        assert msg["level"] == "stop"

    def test_invalid_zone_falls_back_to_ttc(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        msg = pub.maybe_publish(1.0, 50, {"ttc_s": 2.5, "danger_zone": {"x": "bad"}})
        assert msg is not None and msg["constraint_type"] == "speed_limit"

    def test_risk_cleared_resets_active_level(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        pub.maybe_publish(1.0, 50, {"ttc_s": 1.0})
        assert pub.stats["active_level"] == "stop"
        pub.maybe_publish(2.0, 100, {"ttc_s": 20.0})
        assert pub.stats["active_level"] is None


# ─── 限频 / 序号 / 契约字段 ──────────────────────────────────────────────────


class TestPublishContract:
    def test_rate_limited_by_sim_time(self) -> None:
        prod = _Producer()
        pub = _publisher(prod, hz=10.0)
        assert pub.maybe_publish(1.0, 50, {"ttc_s": 1.0}) is not None
        assert pub.maybe_publish(1.05, 52, {"ttc_s": 1.0}) is None  # 未到 0.1s 栅格
        assert pub.maybe_publish(1.1, 55, {"ttc_s": 1.0}) is not None
        assert len(prod.sent) == 2

    def test_seq_monotonic_and_key_is_sim_id(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        pub.maybe_publish(1.0, 50, {"ttc_s": 1.0})
        pub.maybe_publish(2.0, 100, {"ttc_s": 1.0})
        msgs = _messages(prod)
        assert [m["seq"] for m in msgs] == [0, 1]
        assert all(key == _SIM_ID.encode("utf-8") for _t, key, _v in prod.sent)
        assert all(topic == f"carla.{_SIM_ID}.vil_constraint" for topic, _k, _v in prod.sent)

    def test_message_matches_contract_fields(self) -> None:
        prod = _Producer()
        pub = _publisher(prod, ttl_ms=800)
        msg = pub.maybe_publish(3.5, 175, {"ttc_s": 2.0})
        assert msg is not None
        assert _REQUIRED_KEYS <= set(msg)
        assert msg["schema_version"] == "1.0.0"
        assert msg["sim_id"] == _SIM_ID
        assert msg["vehicle_id"] == _VEHICLE_ID
        assert msg["sim_ts"] == 3.5
        assert msg["step_id"] == 175
        assert msg["calib_version"] == "cal-1"
        assert msg["run_id"] == "run-1"
        assert msg["ttl_ms"] == 800
        assert msg["level"] in {"info", "warn", "stop"}
        assert isinstance(msg["issued_at"], float)
        # speed_limit 必带 speed_limit_ms，且不带 zone（additionalProperties=false）
        assert "speed_limit_ms" in msg and "zone" not in msg

    def test_unknown_clock_not_published(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        assert pub.maybe_publish(None, None, {"ttc_s": 1.0}) is None
        assert prod.sent == []

    def test_not_started_not_published(self) -> None:
        pub = VILConstraintPublisher(
            _kafka(), sim_id=_SIM_ID, vehicle_id=_VEHICLE_ID
        )
        assert pub.maybe_publish(1.0, 50, {"ttc_s": 1.0}) is None

    def test_send_failure_does_not_raise(self) -> None:
        pub = _publisher(_Producer(fail=True))
        assert pub.maybe_publish(1.0, 50, {"ttc_s": 1.0}) is None
        assert pub.stats["constraints_published"] == 0

    def test_start_fail_fast_on_producer_error(self) -> None:
        def _boom() -> Any:
            raise RuntimeError("no broker")

        pub = VILConstraintPublisher(
            _kafka(),
            sim_id=_SIM_ID,
            vehicle_id=_VEHICLE_ID,
            producer_factory=_boom,
        )
        with pytest.raises(KafkaConnectionError):
            pub.start()

    def test_start_requires_sim_id(self) -> None:
        pub = VILConstraintPublisher(_kafka(), sim_id="", vehicle_id=_VEHICLE_ID)
        with pytest.raises(KafkaConnectionError):
            pub.start()

    def test_stop_flushes_and_closes(self) -> None:
        prod = _Producer()
        pub = _publisher(prod)
        pub.stop()
        pub.stop()  # 幂等
        assert prod.flushed == 1 and prod.closed == 1


# ─── 上行 safety / calib_version 解析 ────────────────────────────────────────


def _vil_state_payload(**extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "sim_id": _SIM_ID,
        "source_timestamp": 1000.0,
        "pose": {"x": 1.0, "y": 2.0, "z": 0.0, "yaw": 0.0},
        "twist": {"linear": [1.0, 0.0, 0.0], "angular": [0.0, 0.0, 0.0]},
    }
    payload.update(extra)
    return payload


class TestUplinkSafetyParsing:
    def test_safety_section_normalized(self) -> None:
        frame = parse_vil_state(
            _vil_state_payload(
                safety={
                    "state": "VIRTUAL_SLOWDOWN",
                    "virtual_constraint_active": True,
                    "estop": False,
                    "intervention": "true",
                    "source_timestamp": 999.5,
                    "unknown_key": "drop-me",
                }
            ),
            vehicle_id=_VEHICLE_ID,
        )
        assert frame.safety == {
            "state": "VIRTUAL_SLOWDOWN",
            "virtual_constraint_active": True,
            "estop": False,
            "intervention": True,
            "source_timestamp": 999.5,
        }

    def test_missing_safety_keeps_none(self) -> None:
        frame = parse_vil_state(_vil_state_payload(), vehicle_id=_VEHICLE_ID)
        assert frame.safety is None

    def test_calib_version_passthrough(self) -> None:
        frame = parse_vil_state(
            _vil_state_payload(
                calibration={"calibration_id": "cal-1", "calib_version": "cal-v9"}
            ),
            vehicle_id=_VEHICLE_ID,
        )
        assert frame.calibration is not None
        assert frame.calibration["calib_version"] == "cal-v9"

    def test_legacy_calibration_defaults_empty_version(self) -> None:
        frame = parse_vil_state(
            _vil_state_payload(calibration={"calibration_id": "cal-1"}),
            vehicle_id=_VEHICLE_ID,
        )
        assert frame.calibration is not None
        assert frame.calibration["calib_version"] == ""


# ─── BuiltinScenario 约束快照 ────────────────────────────────────────────────

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-c",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
    },
    "traffic_participants": [
        {
            "participant_id": "car-1",
            "actor_type": "vehicle",
            "blueprint": "vehicle.tesla.model3",
            "spawn_point": {"x": 8.0, "y": 0.0},
            "behavior": "constant_speed",
        }
    ],
}


def _scenario() -> BuiltinScenario:
    config = SceneConfig(**_BASE_CONFIG)
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
    )


class TestScenarioSnapshot:
    def test_empty_before_first_tick(self) -> None:
        assert _scenario().vil_constraint_snapshot() == {}

    def test_exports_ttc_thw(self) -> None:
        scenario = _scenario()
        scenario._last_trigger_metrics = TriggerMetrics(  # noqa: SLF001
            time_to_collision_s=4.0, time_headway_s=2.0, speed_ms=3.0
        )
        snapshot = scenario.vil_constraint_snapshot()
        assert snapshot["ttc_s"] == 4.0
        assert snapshot["thw_s"] == 2.0
        assert "danger_zone" not in snapshot

    def test_low_ttc_exports_zone_at_nearest_participant(self) -> None:
        scenario = _scenario()
        scenario.setup(MockWorld())
        scenario._last_trigger_metrics = TriggerMetrics(  # noqa: SLF001
            time_to_collision_s=1.0
        )
        snapshot = scenario.vil_constraint_snapshot()
        zone = snapshot.get("danger_zone")
        assert zone is not None
        assert zone["x"] == pytest.approx(8.0)
        assert zone["level"] == "stop"
        assert zone["radius_m"] == 3.0

    def test_setup_resets_cached_metrics(self) -> None:
        scenario = _scenario()
        world = MockWorld()
        scenario.setup(world)
        scenario._last_trigger_metrics = TriggerMetrics(  # noqa: SLF001
            time_to_collision_s=1.0
        )
        scenario.setup(world)
        assert scenario.vil_constraint_snapshot() == {}


# ─── VILRuntime 装配 ─────────────────────────────────────────────────────────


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


def _settings() -> HunterSimSettings:
    return HunterSimSettings(env="dev", kafka=_kafka(), vil=VILSettings())


def _runtime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    vil_config: Optional[dict[str, Any]] = None,
    producer: Optional[_Producer] = None,
    snapshot: Optional[dict[str, Any]] = None,
) -> VILRuntime:
    monkeypatch.setattr(vil_module, "VILDataConsumer", _FakeConsumer)
    runner = SimpleNamespace(vil_constraint_snapshot=snapshot or {})
    return VILRuntime(
        _settings(),
        sim_id=_SIM_ID,
        vehicle_id=_VEHICLE_ID,
        vil_config=vil_config,
        runner_provider=lambda: runner,
        calib_version="cal-9",
        run_id="run-9",
        constraint_producer_factory=(
            (lambda: producer) if producer is not None else None
        ),
    )


class TestVilRuntimeConstraint:
    def test_disabled_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(monkeypatch)
        runtime.start()
        assert runtime._publisher is None  # noqa: SLF001
        assert runtime.stats["constraints_published"] == 0
        assert runtime.stats["active_level"] is None
        runtime.stop()

    def test_vil_config_enables_publisher(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prod = _Producer()
        runtime = _runtime(
            monkeypatch,
            vil_config={"constraint_enabled": True, "constraint_ttl_ms": 500},
            producer=prod,
            snapshot={"ttc_s": 1.0},
        )
        runtime.start()
        assert runtime._publisher is not None  # noqa: SLF001
        runtime.step(0.02, sim_time=1.0, step_id=50)
        msgs = _messages(prod)
        assert len(msgs) == 1
        assert msgs[0]["ttl_ms"] == 500
        assert msgs[0]["calib_version"] == "cal-9"
        assert msgs[0]["run_id"] == "run-9"
        assert runtime.stats["constraints_published"] == 1
        assert runtime.stats["active_level"] == "stop"
        runtime.stop()
        assert prod.closed == 1

    def test_step_without_clock_does_not_publish(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prod = _Producer()
        runtime = _runtime(
            monkeypatch,
            vil_config={"constraint_enabled": True},
            producer=prod,
            snapshot={"ttc_s": 1.0},
        )
        runtime.start()
        runtime.step(0.02)  # 旧单参调用：时钟未知 → 不发布
        assert prod.sent == []
        runtime.stop()

    def test_stats_expose_vehicle_safety(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runtime = _runtime(monkeypatch)
        runtime.start()
        assert runtime.stats["vehicle_safety"] is None
        assert runtime.stats["vehicle_calib_version"] == ""
        runtime.stop()
