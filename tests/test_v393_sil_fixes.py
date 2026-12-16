"""V3.9.3 真 SIL 缺陷修复回归单测。

覆盖（跨仓配套 HunterEdge V0.3.9 常驻待命）：
- 控制源唯一性：control_driver 非空时自车不被 TM 接管（_configure_ego_motion /
  _reapply_post_spawn_controls_once），场景 brake/speed_change 事件不接管纵向；
- 卡滞告警期望速度取车端 /cmd_vel，看门狗 stale 期间不计入卡滞；
- 起步转向分母取目标速度与当前速度较大者（保留停车 0.5 下限）；
- EdgeLink 锁外 Kafka 发送：producer.send 执行期间 _lock 不得被持有；
- 控制消费低延迟参数（fetch_max_wait_ms / fetch_min_bytes / max_poll_records）；
- 评估期望速度支持 success_criteria.desired_speed_ms 显式覆盖 + 缺省 WARN。
"""
from __future__ import annotations

import json
import logging
import math
import threading
from types import SimpleNamespace
from typing import Any, Optional
from unittest import mock

import pytest

from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.common.models import EdgeLinkSettings, HunterSimSettings, KafkaSettings
from hunter_sim.platform_adapter.executor import SimulationExecutor, _RunContext
from hunter_sim.scene_runner.builtin_scenario import (
    _EGO_BRAKE_HOLD,
    _EGO_LANE_MAX_STEER_RAD,
    _EGO_LANE_WHEELBASE_M,
    BuiltinScenario,
)
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig, SpawnPoint
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import (
    MockLocation,
    MockRotation,
    MockTransform,
    MockVector3D,
    MockVehicle,
)


def _make_scenario(
    overrides: Optional[dict[str, Any]] = None,
    *,
    control_driver: Any = None,
) -> BuiltinScenario:
    config: dict[str, Any] = {
        "scene_id": "scene-v393-edge",
        "map_id": "Town03",
        "duration_seconds": 30.0,
        "ego_vehicle": {
            "vehicle_blueprint": "hunter_se",
            "spawn_point": {"x": 0.0, "y": 0.0},
            "autopilot": True,
            "initial_speed_ms": 3.0,
        },
        "traffic_participants": [],
    }
    config.update(overrides or {})
    scene = SceneConfig(**config)
    return BuiltinScenario(
        scene,
        SceneStateManager(scene.scene_id),
        EventDetector(scene.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        control_driver=control_driver,
    )


def _ego(speed: float = 0.0) -> MockVehicle:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=0.0)
    )
    return ego


# ─── 控制源唯一性（真 SIL 只能由车端 /cmd_vel 驱动自车）────────────────────


class TestEdgeControlSoleAuthority:
    def test_configure_ego_motion_releases_tm_for_edge_driver(self, caplog) -> None:
        """_spawn_ego 打开的 TM autopilot 必须先解除，否则覆盖 apply_control。"""
        scenario = _make_scenario(control_driver=lambda _dt: None)
        scenario._traffic_manager = mock.Mock()  # noqa: SLF001
        ego = _ego()
        ego._autopilot = True  # noqa: SLF001
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        with caplog.at_level(logging.INFO):
            scenario._configure_ego_motion(SimpleNamespace())  # noqa: SLF001
        assert ego._autopilot is False  # noqa: SLF001
        assert scenario._ego_deterministic is False  # noqa: SLF001
        assert scenario._ego_manual_speed == 0.0  # noqa: SLF001
        assert not scenario._traffic_manager.set_desired_speed.called  # noqa: SLF001
        assert "ego_drive_mode=external_edge_control" in caplog.text

    def test_post_spawn_reapply_keeps_ego_under_edge_driver(self) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: None)
        ego = _ego()
        ego._autopilot = False  # noqa: SLF001
        scenario._ego = ego  # noqa: SLF001
        scenario._reapply_post_spawn_controls_once()  # noqa: SLF001
        assert ego._autopilot is False  # noqa: SLF001
        assert scenario._post_tick_done is True  # noqa: SLF001

    def test_post_spawn_reapply_still_restores_tm_without_edge_driver(self) -> None:
        scenario = _make_scenario()
        scenario._traffic_manager = mock.Mock()  # noqa: SLF001
        ego = _ego()
        scenario._ego = ego  # noqa: SLF001
        scenario._reapply_post_spawn_controls_once()  # noqa: SLF001
        assert ego._autopilot is True  # noqa: SLF001

    def test_scene_event_brake_deferred_to_edge_control(self, caplog) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        scenario._ego = _ego()  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        fired = SimpleNamespace(
            event_id="ev-brake", action_type="brake", action_parameters={}
        )
        with caplog.at_level(logging.INFO):
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001
        assert scenario._ego_event_brake_ms is None  # noqa: SLF001
        assert "scene_event_action deferred_to_edge_control" in caplog.text
        assert "scene_event_action ego_brake" not in caplog.text

    def test_scene_event_speed_change_does_not_override_edge_control(
        self, caplog
    ) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        ego = mock.Mock()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        fired = SimpleNamespace(
            event_id="ev-speed",
            action_type="speed_change",
            action_parameters={"speed": 2.0},
        )
        with caplog.at_level(logging.INFO):
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001
        ego.set_desired_speed.assert_not_called()
        assert scenario._ego_manual_speed == 3.0  # noqa: SLF001
        assert "scene_event_action deferred_to_edge_control" in caplog.text
        assert "target=2.0" in caplog.text
        assert "scene_event_action ego_speed_change" not in caplog.text


# ─── 卡滞告警口径（SIL 期望速度 = 车端 /cmd_vel）─────────────────────────────


class TestStuckWarningUsesEdgeCommand:
    def test_desired_speed_follows_edge_cmd_vel(self, caplog) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        scenario._ego = _ego(0.0)  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._elapsed = 20.0  # noqa: SLF001
        scenario._slow_since_s = 1.0  # noqa: SLF001
        scenario._edge_last_linear_x = 1.2  # noqa: SLF001
        scenario._edge_watchdog_stale = False  # noqa: SLF001
        with caplog.at_level(logging.WARNING):
            scenario._warn_ego_speed_stuck()  # noqa: SLF001
        assert "ego_speed_stuck: desired=1.2 m/s" in caplog.text
        assert "control_source=edge_link" in caplog.text

    def test_watchdog_stale_resets_timer_silently(self, caplog) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        scenario._ego = _ego(0.0)  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._elapsed = 20.0  # noqa: SLF001
        scenario._slow_since_s = 1.0  # noqa: SLF001
        scenario._edge_last_linear_x = 1.2  # noqa: SLF001
        scenario._edge_watchdog_stale = True  # noqa: SLF001
        with caplog.at_level(logging.WARNING):
            scenario._warn_ego_speed_stuck()  # noqa: SLF001
        assert "ego_speed_stuck" not in caplog.text
        assert scenario._slow_since_s == 0.0  # noqa: SLF001


# ─── 起步转向分母（避免静止满舵）────────────────────────────────────────────


class TestEdgeSteerDenominator:
    def test_starting_uses_target_speed_as_denominator(self) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        _t, _b, steer = scenario._edge_twist_to_control(2.0, 0.1, 0.0)  # noqa: SLF001
        expected = (
            -math.atan(_EGO_LANE_WHEELBASE_M * 0.1 / 2.0) / _EGO_LANE_MAX_STEER_RAD
        )
        assert steer == pytest.approx(expected)
        assert steer > -0.5  # 旧分母 0.5 会放大到约 -0.75

    def test_zero_target_keeps_floor_and_full_lock(self) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        throttle, brake, steer = scenario._edge_twist_to_control(0.0, 0.5, 0.0)  # noqa: SLF001
        assert throttle == 0.0 and brake == _EGO_BRAKE_HOLD
        assert steer == pytest.approx(-1.0)


# ─── EdgeLink 锁外 Kafka I/O / 低延迟控制消费 ────────────────────────────────


def _settings(**overrides: Any) -> HunterSimSettings:
    return HunterSimSettings(
        env="dev",
        kafka=KafkaSettings(
            bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT"
        ),
        edge_link=EdgeLinkSettings(enabled=True, **overrides),
    )


class _LockProbeProducer:
    """记录每次 send 时从另一线程探测 _lock 是否空闲。"""

    def __init__(self) -> None:
        self.link: Optional[EdgeLinkRuntime] = None
        self.sent: list[tuple[str, bytes]] = []
        self.lock_free: list[bool] = []
        self.flushed = False
        self.closed = False

    def send(self, topic: str, key: Any = None, value: bytes = b"") -> None:
        self.sent.append((topic, value))
        link = self.link
        if link is None:
            return
        acquired: list[bool] = []

        def _probe() -> None:
            got = link._lock.acquire(timeout=0.15)  # noqa: SLF001
            if got:
                link._lock.release()  # noqa: SLF001
            acquired.append(got)

        worker = threading.Thread(target=_probe, daemon=True)
        worker.start()
        worker.join(timeout=1.0)
        self.lock_free.append(bool(acquired) and all(acquired))

    def flush(self) -> None:
        self.flushed = True

    def close(self) -> None:
        self.closed = True


def _fake_ego() -> Any:
    transform = SimpleNamespace(
        location=SimpleNamespace(x=1.0, y=2.0, z=0.0),
        rotation=SimpleNamespace(yaw=0.0, pitch=0.0, roll=0.0),
    )
    return SimpleNamespace(
        get_transform=lambda: transform,
        get_velocity=lambda: SimpleNamespace(x=1.2, y=0.0, z=0.0),
        get_angular_velocity=lambda: SimpleNamespace(x=0.0, y=0.0, z=0.0),
    )


def _make_link(producer: Any, ego: Any = None, **overrides: Any) -> EdgeLinkRuntime:
    runner = SimpleNamespace(ego_vehicle=ego)
    link = EdgeLinkRuntime(
        _settings(**overrides),
        sim_id="sim-v393-lock",
        runner_provider=lambda: runner,
        scene_id="scene-v393",
        map_id="Town03",
        producer_factory=lambda: producer,
        consumer_factory=lambda _topics: SimpleNamespace(
            poll=lambda _timeout: {}, close=lambda: None
        ),
    )
    link._producer = producer  # noqa: SLF001  桩件注入，跳过 start() 的线程启动
    return link


def test_step_sends_session_and_ego_state_without_holding_lock() -> None:
    producer = _LockProbeProducer()
    link = _make_link(producer, ego=_fake_ego())
    producer.link = link
    control = link.step(0.016)
    assert control is not None and control.stale is True
    frames = [json.loads(value.decode("utf-8")) for _topic, value in producer.sent]
    phases = [
        frame["meta"].get("phase")
        for frame in frames
        if frame["stream"] == "session"
    ]
    assert phases == ["boot"]
    assert any(frame["stream"] == "ego_state" for frame in frames)
    assert len(producer.lock_free) == len(producer.sent) >= 2
    assert all(producer.lock_free), "Kafka send 期间不得持有 _lock"


def test_stop_sends_session_stop_lock_free_with_captured_producer() -> None:
    producer = _LockProbeProducer()
    link = _make_link(producer, ego=_fake_ego())
    producer.link = link
    link.step(0.016)
    link.stop()
    frames = [json.loads(value.decode("utf-8")) for _topic, value in producer.sent]
    stop_frames = [
        frame
        for frame in frames
        if frame["stream"] == "session" and frame["meta"].get("phase") == "stop"
    ]
    assert stop_frames
    assert link._producer is None  # noqa: SLF001
    assert all(producer.lock_free)
    assert producer.flushed and producer.closed


def test_control_consumer_prefers_low_latency_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _StubConsumer:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("kafka.KafkaConsumer", _StubConsumer)
    link = _make_link(_LockProbeProducer())
    link._build_consumer()  # noqa: SLF001
    assert captured["fetch_max_wait_ms"] == 50
    assert captured["fetch_min_bytes"] == 1
    assert captured["max_poll_records"] == 100


# ─── 评估期望速度口径（success_criteria.desired_speed_ms）────────────────────


class _StubEvaluator:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    def evaluate_scene(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return SimpleNamespace(passed=True, to_dict=lambda: {})


def _run_eval(criteria: Optional[dict[str, Any]], edge_link: Any) -> Any:
    executor = SimulationExecutor.__new__(SimulationExecutor)
    executor._evaluator = _StubEvaluator()  # noqa: SLF001
    scene = SceneConfig(
        scene_id="scene-eval",
        map_id="Town03",
        duration_seconds=30.0,
        ego_vehicle={"spawn_point": {"x": 0.0, "y": 0.0}, "initial_speed_ms": 3.0},
        extra_params={"success_criteria": criteria or {}},
    )
    context = _RunContext(
        record=None,
        scene=scene,
        runner=SimpleNamespace(detected_events=[], min_distance_samples=[]),
        edge_link=edge_link,
        samples=[],
    )
    executor._evaluate(context, completed=True)  # noqa: SLF001
    return executor._evaluator.kwargs  # noqa: SLF001


def test_eval_warns_and_uses_initial_speed_when_sil_criteria_missing(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        kwargs = _run_eval({}, SimpleNamespace(stats={"control_received": 42}))
    assert kwargs["desired_speed_ms"] == pytest.approx(3.0)
    assert kwargs["speed_limit_ms"] == pytest.approx(3.0)
    assert kwargs["edge_control_frames"] == 42
    assert "edge_eval_desired_speed" in caplog.text


def test_eval_explicit_desired_speed_aligns_with_edge_cruise(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        kwargs = _run_eval(
            {"desired_speed_ms": 1.2, "max_speed_deviation": 1.15},
            SimpleNamespace(stats={"control_received": 42}),
        )
    assert kwargs["desired_speed_ms"] == pytest.approx(1.2)
    assert kwargs["speed_limit_ms"] == pytest.approx(1.2)
    assert kwargs["max_speed_deviation_ms"] == pytest.approx(1.15)
    assert "edge_eval_desired_speed" not in caplog.text


def test_eval_target_speed_alias_and_nonpositive_fallback(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        kwargs = _run_eval(
            {"target_speed_ms": 1.5},
            SimpleNamespace(stats={"control_received": 5}),
        )
    assert kwargs["desired_speed_ms"] == pytest.approx(1.5)
    assert "edge_eval_desired_speed" not in caplog.text
    # 显式下发非法值（0/负数/非数字）→ 保持场景 initial_speed_ms，不误判 10 m/s
    for bad in (0, -1.0, "abc"):
        kwargs = _run_eval(
            {"desired_speed_ms": bad},
            SimpleNamespace(stats={"control_received": 5}),
        )
        assert kwargs["desired_speed_ms"] == pytest.approx(3.0)
