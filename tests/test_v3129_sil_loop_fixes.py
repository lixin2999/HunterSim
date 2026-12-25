"""V3.12.9 真 SIL 现场复测（2026-12-24 六条反馈）专项单测。

覆盖本轮仿真侧四处修复：

- ``EdgeLinkSettings.sim_lag_confirm_s``（默认 1.0s）：车端控制帧 ``sim_ts``
  由消费线程透传最近消费到的上行 ``sim_ts``，消费峰谷/网络抖动会让它周期性
  落到 1000ms 阈值边缐；旧实现首判即判 ``stale``（现场整轮 148 次
  ``active->sim_lag``，仿真端逐次强刹 → 车辆「走一步停一步」）。新实现要求
  超限连续持续 ``sim_lag_confirm_s`` 墙钟秒才判 stale，超限回落后重新计时。
- 纵向速度反馈低通（``_EDGE_SPEED_FEEDBACK_ALPHA``）：CARLA 投影速度逐 tick
  噪声大（实测 0.24~1.17m/s），不滤波会让 P 环误差逐拍翻转。
- 纵向油门/刹车互斥：EMA 低通让两通道同时残留正值，CARLA 中任何 ``brake>0``
  都压制油门，形成周期性蠕动；目标为制动时清油门残留、目标为驱动时清刹车残留。
- ``EventDetector`` 场景事件单次锁存：命中即入 ``_scene_triggered``，条件回落
  不再重新武装（绕圈反复穿越触发区只会触发 1 次），``reset()`` 才重新武装。

用桩件隔离 Kafka/CARLA，不启动线程。
"""

from __future__ import annotations

import json
import types
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud import edge_link as edge_link_module
from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.common.models import EdgeLinkSettings, HunterSimSettings, KafkaSettings
from hunter_sim.scene_runner.builtin_scenario import (
    _EDGE_SPEED_FEEDBACK_ALPHA,
    BuiltinScenario,
)
from hunter_sim.scene_runner.event_detector import EventDetector, TriggerMetrics
from hunter_sim.scene_runner.scene_config import (
    SceneConfig,
    SceneEventDefinition,
    SceneEventTrigger,
    SceneEventType,
    SpawnPoint,
    TriggerType,
)
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import (
    MockLocation,
    MockRotation,
    MockTransform,
    MockVector3D,
    MockVehicle,
)

# ─── 桩件（与 test_v3110_clock_contract 同口径）──────────────────────────────


class _Clock:
    def __init__(self, start: float = 1_760_000_000.0) -> None:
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
    def get_transform(self) -> Any:
        return SimpleNamespace(
            location=SimpleNamespace(x=0.0, y=0.0, z=0.5),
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
    clock: _Clock, monkeypatch: pytest.MonkeyPatch, **edge_overrides: Any
) -> EdgeLinkRuntime:
    monkeypatch.setattr(edge_link_module, "time", clock)
    prod = _Producer()
    runner = SimpleNamespace(ego_vehicle=_Ego())
    link = EdgeLinkRuntime(
        _settings(**edge_overrides),
        sim_id="sim-v3129",
        runner_provider=lambda: runner,
        scene_id="scene-v3129",
        map_id="Town03",
        producer_factory=lambda: prod,
        consumer_factory=lambda _topics: SimpleNamespace(poll=lambda _timeout: {}),
    )
    link._producer = prod  # noqa: SLF001  桩件注入，跳过 start() 线程
    return link


def _control_frame(seq: int, sim_ts: float) -> bytes:
    frame = {
        "linear_x": 1.0,
        "angular_z": 0.0,
        "seq": seq,
        "wall_ts_ns": seq,
        "sim_ts": sim_ts,
        "step_id": seq * 50,
    }
    return json.dumps(frame).encode("utf-8")


class TestSimLagConfirm:
    def test_default_confirm_is_one_second(self) -> None:
        """默认值 1.0s（字段默认，不受环境变量影响）。"""
        assert EdgeLinkSettings.model_fields["sim_lag_confirm_s"].default == 1.0

    def test_brief_overrun_does_not_trip_stale(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """短暂超限（< confirm）不得立即判 stale，也不计入质量标记。"""
        clock = _Clock()
        link = _make_link(clock, monkeypatch, sim_lag_timeout_ms=1000)
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        clock.advance(0.05)
        control = link.step(0.02, sim_time=11.5, step_id=575)
        assert control is not None and control.stale is False
        assert link.status_override() is None
        assert link.stats["sim_lag_tripped"] is False

    def test_persistent_overrun_trips_after_confirm(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """超限连续持续 ≥ confirm 后判 stale 并进入 PAUSED。"""
        clock = _Clock()
        link = _make_link(clock, monkeypatch, sim_lag_timeout_ms=1000)
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        first_stale_at: Optional[float] = None
        seq = 2
        for k in range(1, 16):
            clock.advance(0.1)
            # 每拍喂新控制帧（sim_ts 仍滞后）：墙钟看门狗不触发，只测 sim_lag
            link._handle_control(_control_frame(seq, sim_ts=10.0))  # noqa: SLF001
            seq += 1
            control = link.step(0.02, sim_time=11.5, step_id=575 + k)
            if control is not None and control.stale:
                first_stale_at = k * 0.1
                break
        assert first_stale_at is not None
        assert first_stale_at >= 1.0 - 1e-6
        assert link.status_override() == ("PAUSED", "edge_control_sim_stale")
        assert link.stats["sim_lag_tripped"] is True

    def test_clearing_overrun_resets_confirm_timer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """超限回落后计时器复位：新的短超限不得借用上次已累积的时长。"""
        clock = _Clock()
        link = _make_link(clock, monkeypatch, sim_lag_timeout_ms=1000)
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001

        clock.advance(0.1)
        link._handle_control(_control_frame(2, sim_ts=10.0))  # noqa: SLF001
        assert link.step(0.02, sim_time=11.5, step_id=575).stale is False  # type: ignore[union-attr]

        # 回落（sim_ts 跟进）：计时复位
        clock.advance(0.1)
        link._handle_control(_control_frame(3, sim_ts=11.5))  # noqa: SLF001
        assert link.step(0.02, sim_time=11.5, step_id=576).stale is False  # type: ignore[union-attr]

        # 再次超限但仅 0.6s：未达 confirm，仍不 stale
        clock.advance(0.6)
        link._handle_control(_control_frame(4, sim_ts=11.5))  # noqa: SLF001
        assert link.step(0.02, sim_time=13.0, step_id=580).stale is False  # type: ignore[union-attr]
        clock.advance(0.6)
        link._handle_control(_control_frame(5, sim_ts=11.5))  # noqa: SLF001
        assert link.step(0.02, sim_time=13.0, step_id=581).stale is False  # type: ignore[union-attr]

        # 累计超限 1.2s ≥ confirm → stale
        clock.advance(0.6)
        link._handle_control(_control_frame(6, sim_ts=11.5))  # noqa: SLF001
        control = link.step(0.02, sim_time=13.0, step_id=582)
        assert control is not None and control.stale is True

    def test_confirm_zero_restores_immediate_behavior(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``sim_lag_confirm_s=0`` 回到旧行为（超限即判 stale）。"""
        clock = _Clock()
        link = _make_link(
            clock, monkeypatch, sim_lag_timeout_ms=1000, sim_lag_confirm_s=0.0
        )
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        clock.advance(0.05)
        control = link.step(0.02, sim_time=11.5, step_id=575)
        assert control is not None and control.stale is True


# ─── 仿真侧纵向控制 ─────────────────────────────────────────────────────────

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-v3129-sil",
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


def _attach_ego(scenario: BuiltinScenario, speed: float) -> MockVehicle:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=0.0)
    )
    scenario._ego = ego  # noqa: SLF001
    scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
    return ego


def _cmd(linear_x: float) -> Any:
    return types.SimpleNamespace(
        linear_x=linear_x, angular_z=0.0, stale=False, fatal=False, reason=""
    )


class TestEdgeLongitudinalControl:
    def test_speed_feedback_is_low_passed(self) -> None:
        """反馈值经一阶低通后再喂给控制律（P 环不再吃逐 tick 噪声）。"""
        scenario = _make_scenario(lambda _dt: _cmd(1.0))
        ego = _attach_ego(scenario, speed=1.0)
        seen: list[float] = []

        def fake_twist(linear_x: float, angular_z: float, feedback: float) -> Any:
            seen.append(feedback)
            return 0.2, 0.0, 0.0

        scenario._edge_twist_to_control = fake_twist  # type: ignore[method-assign]  # noqa: SLF001
        scenario._apply_edge_control(0.02)  # noqa: SLF001  首拍：滤波初始化=实测 1.0
        ego._velocity = MockVector3D(0.4, 0.0, 0.0)  # noqa: SLF001  第二拍实测跌到 0.4
        scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert seen[0] == pytest.approx(1.0)
        expected = 1.0 + _EDGE_SPEED_FEEDBACK_ALPHA * (0.4 - 1.0)
        assert seen[1] == pytest.approx(expected)
        assert seen[1] > 0.4  # 低通：不会一步跳到瞬时值

    def test_stale_resets_speed_feedback_to_measured(self) -> None:
        """看门狗刹停期间滤波状态跟踪实测，恢复时不被旧值拖回。"""
        state = {"stale": False}

        def driver(_dt: float) -> Any:
            return types.SimpleNamespace(
                linear_x=1.0, angular_z=0.0, stale=state["stale"], fatal=False, reason=""
            )

        scenario = _make_scenario(driver)
        ego = _attach_ego(scenario, speed=1.0)
        scenario._apply_edge_control(0.02)  # noqa: SLF001  滤波=1.0
        state["stale"] = True
        ego._velocity = MockVector3D(0.3, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_edge_control(0.02)  # noqa: SLF001  刹停：滤波跟踪 0.3
        assert scenario._edge_speed_filt == pytest.approx(0.3)  # noqa: SLF001

    def test_throttle_and_brake_are_mutually_exclusive(self) -> None:
        """EMA 低通后油门/刹车互斥：目标制动清油门残留，目标驱动清刹车残留。"""
        targets = [(0.5, 0.0, 0.0), (0.5, 0.0, 0.0), (0.0, 0.6, 0.0), (0.4, 0.0, 0.0)]
        calls = {"i": 0}

        scenario = _make_scenario(lambda _dt: _cmd(1.0))
        _attach_ego(scenario, speed=1.0)

        def fake_twist(_linear_x: float, _angular_z: float, _feedback: float) -> Any:
            idx = min(calls["i"], len(targets) - 1)
            calls["i"] += 1
            return targets[idx]

        scenario._edge_twist_to_control = fake_twist  # type: ignore[method-assign]  # noqa: SLF001
        scenario._apply_edge_control(0.02)  # noqa: SLF001  tick1：驱动
        scenario._apply_edge_control(0.02)  # noqa: SLF001  tick2：驱动
        assert scenario._ego_ctrl_throttle > 0.0  # noqa: SLF001
        assert scenario._ego_ctrl_brake == 0.0  # noqa: SLF001

        scenario._apply_edge_control(0.02)  # noqa: SLF001  tick3：目标制动
        assert scenario._ego_ctrl_brake > 0.0  # noqa: SLF001
        assert scenario._ego_ctrl_throttle == 0.0  # noqa: SLF001  油门残留被清

        scenario._apply_edge_control(0.02)  # noqa: SLF001  tick4：目标驱动
        assert scenario._ego_ctrl_throttle > 0.0  # noqa: SLF001
        assert scenario._ego_ctrl_brake == 0.0  # noqa: SLF001  刹车残留被清


# ─── 场景事件单次锁存 ───────────────────────────────────────────────────────


def _distance_definition(event_id: str) -> SceneEventDefinition:
    return SceneEventDefinition(
        event_id=event_id,
        event_type=SceneEventType.CUSTOM,
        trigger=SceneEventTrigger(
            trigger_type=TriggerType.DISTANCE,
            value=10.0,
            comparator="<",  # type: ignore[arg-type]
            source_condition_type=TriggerType.DISTANCE.value,
        ),
        is_runtime_evaluable=True,
    )


class TestSceneTriggerSingleShot:
    def test_condition_clear_does_not_rearm(self) -> None:
        """条件回落再命中：场景事件只报一次（旧边沿 latch 会反复触发）。"""
        det = EventDetector([_distance_definition("ped_cross")])
        near = TriggerMetrics(relative_distance_m={"euclidean": 5.0})
        far = TriggerMetrics(relative_distance_m={"euclidean": 50.0})

        fired = det.update_scene_triggers(1.0, near)
        assert len(fired) == 1
        assert len(det.detected_events) == 1

        assert det.update_scene_triggers(2.0, far) == []
        fired = det.update_scene_triggers(3.0, near)
        assert fired == []
        assert len(det.detected_events) == 1

    def test_reset_rearms_single_shot(self) -> None:
        """reset() 清空锁存（场景重启后可再次触发）。"""
        det = EventDetector([_distance_definition("ped_cross")])
        near = TriggerMetrics(relative_distance_m={"euclidean": 5.0})
        det.update_scene_triggers(1.0, near)
        det.reset()
        det.update_scene_triggers(2.0, near)
        assert len(det.detected_events) == 1

    def test_independent_events_each_fire_once(self) -> None:
        """不同 event_id 各自独立锁存。"""
        det = EventDetector(
            [_distance_definition("e1"), _distance_definition("e2")]
        )
        near = TriggerMetrics(relative_distance_m={"euclidean": 5.0})
        assert len(det.update_scene_triggers(1.0, near)) == 2
        assert det.update_scene_triggers(2.0, near) == []
