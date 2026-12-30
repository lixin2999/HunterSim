"""V3.12.12 真 SIL 现场复测（2026-12-29）横穿参与者放行专项单测。

现场复现：

- run-1 ``pedestrian_crossing`` 场景 5 个行人全部在 setup 时立即起步，没有
  等待场景预设事件 ``ev-1``（``distance < 15``）；
- run-2 ``animal_crossing`` 场景 ``ev-1`` 在自车距动物 39m 时已触发
  （``relative_distance longitudinal < 39``），但 ``animal-1`` 仍按旧版自车
  到达启发式等待，直到自车贴到约 0.5m 才以 4.5m/s 窜出，最终碰撞。

本版让脚本化横穿参与者的等待/放行复用场景预设触发语义：

- 参与者自身 ``behavior_trigger`` 优先；
- 否则取场景事件中的距离逼近类触发（``distance <`` / ``<=``，含
  ``relative_distance longitudinal``），其次其它距离/可评估事件；
- 命中前保持出生点，命中同一 tick 即以场景速度横穿/窜入；无触发条件时
  保持旧版行为（普通横穿立即走、``sudden_cross`` 走自车接近动态兜底）。

V3.12.13 现场复核：``sudden_cross`` / 动物参与者忽略场景事件远距离放行条件
（如 ``longitudinal < 39``），改由自车动态接近阈值触发窜入（事件仍独立记录
``trigger_reached``）；普通 ``cross`` 保持上面的场景预设触发等待语义。

用桩件隔离 CARLA/Kafka，不启动线程。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.scene_runner.builtin_scenario import (
    BuiltinScenario,
    _SUDDEN_CROSS_DASH_SPEED_MS,
    _SUDDEN_CROSS_TRIGGER_M,
)
from hunter_sim.scene_runner.event_detector import (
    EventDetector,
    TriggerMetrics,
    trigger_matches,
)
from hunter_sim.scene_runner.scene_config import (
    SceneConfig,
    SceneEventDefinition,
    SceneEventTrigger,
    SceneEventType,
    SpawnPoint,
    TrafficParticipantConfig,
    TriggerType,
)
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import (
    MockLocation,
    MockRotation,
    MockTransform,
    MockVector3D,
    MockVehicle,
    MockWalker,
)

_CARLA_STUB = SimpleNamespace(
    Transform=MockTransform,
    Location=MockLocation,
    Rotation=MockRotation,
)


def _distance_event(
    event_id: str,
    value: float,
    *,
    relation: str = "",
    comparator: str = "<",
    trigger_type: TriggerType = TriggerType.DISTANCE,
) -> SceneEventDefinition:
    return SceneEventDefinition(
        event_id=event_id,
        event_type=SceneEventType.CUSTOM,
        trigger=SceneEventTrigger(
            trigger_type=trigger_type,
            value=value,
            comparator=comparator,  # type: ignore[arg-type]
            relation=relation,  # type: ignore[arg-type]
        ),
    )


def _participant(
    participant_id: str = "walker-1",
    *,
    behavior: str = "pedestrian_cross",
    source_behavior_type: str = "",
    behavior_trigger: Optional[SceneEventTrigger] = None,
    spawn: tuple[float, float] = (20.0, 0.0),
    speed: float = 1.2,
) -> TrafficParticipantConfig:
    from hunter_sim.scene_runner.scene_config import ScenarioBehaviorType

    return TrafficParticipantConfig(
        participant_id=participant_id,
        actor_type="walker",
        blueprint="walker.pedestrian.0001",
        spawn_point=SpawnPoint(x=spawn[0], y=spawn[1], z=0.5),
        behavior=ScenarioBehaviorType(behavior),
        speed_ms=speed,
        behavior_trigger=behavior_trigger,
        source_behavior_type=source_behavior_type,
    )


def _make_scenario(
    *,
    events: Optional[list[SceneEventDefinition]] = None,
    extra_params: Optional[dict[str, Any]] = None,
) -> BuiltinScenario:
    config = SceneConfig(
        scene_id="scene-v31212",
        map_id="Town06",
        duration_seconds=60.0,
        ego_vehicle={
            "vehicle_blueprint": "hunter_se",
            "spawn_point": {"x": 0.0, "y": 0.0},
            "autopilot": False,
        },
        traffic_participants=[],
        scene_events=events or [],
        extra_params=extra_params or {},
    )
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
    )


def _attach_ego(
    scenario: BuiltinScenario,
    *,
    x: float = 0.0,
    y: float = 0.0,
    speed: float = 1.0,
) -> MockVehicle:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(x, y, 0.5), MockRotation(yaw=0.0)
    )
    scenario._ego = ego  # noqa: SLF001
    scenario._ego_spawn = SpawnPoint(x=x, y=y, z=0.5, yaw_deg=0.0)  # noqa: SLF001
    return ego


def _register_walker(
    scenario: BuiltinScenario,
    participant: TrafficParticipantConfig,
    *,
    destination: tuple[float, float, float] = (20.0, 12.0, 0.5),
) -> MockWalker:
    actor = MockWalker("walker.pedestrian.0001")
    actor._transform = MockTransform(  # noqa: SLF001
        MockLocation(
            participant.spawn_point.x,
            participant.spawn_point.y,
            participant.spawn_point.z or 0.5,
        ),
        MockRotation(yaw=0.0),
    )
    dest = SimpleNamespace(x=destination[0], y=destination[1], z=destination[2])
    scenario._register_scripted_walker(  # noqa: SLF001
        actor,
        participant.spawn_point,
        dest,
        participant.speed_ms,
        participant,
        _CARLA_STUB,
    )
    scenario._actors.append(actor)  # noqa: SLF001
    return actor


class TestTriggerMatches:
    def test_longitudinal_relation_matches_event_detector_value(self) -> None:
        trigger = SceneEventTrigger(
            trigger_type=TriggerType.DISTANCE,
            value=39.0,
            comparator="<",
            relation="longitudinal",
        )
        metrics = TriggerMetrics(relative_distance_m={"longitudinal": 38.97})
        assert trigger_matches(trigger, metrics) is True
        assert trigger_matches(trigger, TriggerMetrics(relative_distance_m={})) is None

    def test_reverse_comparator_not_hit(self) -> None:
        trigger = SceneEventTrigger(
            trigger_type=TriggerType.DISTANCE,
            value=15.0,
            comparator="<",
        )
        metrics = TriggerMetrics(relative_distance_m={"euclidean": 20.0})
        assert trigger_matches(trigger, metrics) is False


class TestReleaseTriggerSelection:
    def test_participant_behavior_trigger_has_priority(self) -> None:
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        participant = _participant(
            behavior_trigger=SceneEventTrigger(
                trigger_type=TriggerType.TIME, value=2.0, comparator=">"
            )
        )
        trigger, source = scenario._select_walker_release_trigger(participant)  # noqa: SLF001
        assert trigger is participant.behavior_trigger
        assert source == "participant:walker-1"

    def test_prefers_approaching_distance_over_other_events(self) -> None:
        scenario = _make_scenario(
            events=[
                _distance_event("ev-far", 10.0, comparator=">"),
                _distance_event("ev-timer", 5.0, trigger_type=TriggerType.TIME),
                _distance_event("ev-cross", 39.0, relation="longitudinal"),
            ]
        )
        trigger, source = scenario._select_walker_release_trigger(_participant())  # noqa: SLF001
        assert trigger is not None
        assert source == "event:ev-cross"
        assert trigger.value == 39.0 and trigger.relation == "longitudinal"

    def test_falls_back_to_time_event_when_no_distance_event(self) -> None:
        scenario = _make_scenario(
            events=[
                _distance_event("ev-timer", 2.0, trigger_type=TriggerType.TIME)
            ]
        )
        trigger, source = scenario._select_walker_release_trigger(_participant())  # noqa: SLF001
        assert trigger is not None and trigger.trigger_type is TriggerType.TIME
        assert source == "event:ev-timer"

    def test_disabled_or_unsupported_participant_trigger_falls_back_to_event(self) -> None:
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        for own in (
            SceneEventTrigger(trigger_type=TriggerType.DISABLED),
            SceneEventTrigger(trigger_type=TriggerType.EVENT, event_name="collision"),
            SceneEventTrigger(trigger_type=TriggerType.POSITION, value=1.0),
        ):
            participant = _participant(behavior_trigger=own)
            trigger, source = scenario._select_walker_release_trigger(participant)  # noqa: SLF001
            assert trigger is not None and source == "event:ev-1"

    def test_no_event_returns_none(self) -> None:
        scenario = _make_scenario()
        trigger, source = scenario._select_walker_release_trigger(_participant())  # noqa: SLF001
        assert trigger is None and source == ""

    def test_disable_scene_event_triggers_returns_none(self) -> None:
        scenario = _make_scenario(
            events=[_distance_event("ev-1", 15.0)],
            extra_params={"disable_scene_event_triggers": True},
        )
        participant = _participant(
            behavior_trigger=SceneEventTrigger(
                trigger_type=TriggerType.TIME, value=2.0, comparator=">"
            )
        )
        assert scenario._select_walker_release_trigger(participant) == (None, "")  # noqa: SLF001


class TestWalkerRegistrationWaitsForPreset:
    def test_crossing_walker_registers_waiting_on_scene_event(self) -> None:
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        participant = _participant()
        _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.mode == "cross"
        assert walker.waiting is True
        assert walker.release_trigger is not None
        assert walker.release_source == "event:ev-1"
        assert walker.speed_ms == pytest.approx(1.2)

    def test_sudden_cross_ignores_far_scene_event_and_keeps_dash_speed(self) -> None:
        """V3.12.13：sudden_cross 忽略远距离场景事件放行，改走动态接近触发。"""
        scenario = _make_scenario(
            events=[_distance_event("ev-1", 39.0, relation="longitudinal")]
        )
        participant = _participant(
            "animal-1", source_behavior_type="sudden_cross", speed=4.0
        )
        _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.mode == "dash"
        assert walker.waiting is True
        assert walker.release_trigger is None
        assert walker.release_source == ""
        assert walker.trigger_distance_m == pytest.approx(_SUDDEN_CROSS_TRIGGER_M)
        assert walker.dash_speed_ms == pytest.approx(_SUDDEN_CROSS_DASH_SPEED_MS)

    def test_sudden_cross_without_trigger_keeps_legacy_fallback(self) -> None:
        scenario = _make_scenario()
        participant = _participant(
            "animal-1", source_behavior_type="sudden_cross", speed=4.0
        )
        _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.mode == "dash"
        assert walker.waiting is True
        assert walker.release_trigger is None
        assert walker.trigger_distance_m == pytest.approx(_SUDDEN_CROSS_TRIGGER_M)

    def test_crossing_walker_without_trigger_moves_immediately(self) -> None:
        scenario = _make_scenario()
        _register_walker(scenario, _participant())
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.waiting is False
        assert walker.release_trigger is None


class TestWalkerReleaseAndTickOrder:
    def _metrics(self, *, euclidean: float, longitudinal: Optional[float] = None) -> TriggerMetrics:
        distances = {"euclidean": euclidean}
        if longitudinal is not None:
            distances["longitudinal"] = longitudinal
        return TriggerMetrics(elapsed_s=1.0, relative_distance_m=distances)

    def test_waits_until_trigger_then_releases_once(self) -> None:
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        actor = _register_walker(scenario, _participant())
        walker = scenario._scripted_walkers[0]  # noqa: SLF001

        scenario._release_scripted_walkers(self._metrics(euclidean=20.0))  # noqa: SLF001
        assert walker.waiting is True
        assert actor._transform.location.y == pytest.approx(0.0)  # noqa: SLF001

        scenario._release_scripted_walkers(self._metrics(euclidean=14.9))  # noqa: SLF001
        assert walker.waiting is False

        # 条件回落不重新进入等待（单次放行；之后按场景速度继续横穿）
        scenario._release_scripted_walkers(self._metrics(euclidean=30.0))  # noqa: SLF001
        assert walker.waiting is False

    def test_metrics_none_keeps_walker_waiting(self) -> None:
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        _register_walker(scenario, _participant())
        scenario._release_scripted_walkers(None)  # noqa: SLF001
        assert scenario._scripted_walkers[0].waiting is True  # noqa: SLF001

    def test_tick_releases_and_advances_walker_same_tick(self) -> None:
        """场景事件触发命中同一 tick 行人即开始移动（不再等自车贴到 0.5m）。"""
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        ego = _attach_ego(scenario, x=-20.0, y=0.0, speed=1.0)
        participant = _participant(behavior="pedestrian_cross")
        actor = _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001

        # 自车距行人 40m > 15m：场景事件未命中，行人保持出生点
        scenario.tick(None, 0.10, 0.10)
        assert walker.waiting is True
        assert actor._transform.location.y == pytest.approx(0.0)  # noqa: SLF001
        assert scenario._event_detector.detected_events == []  # noqa: SLF001

        # 自车推进到距行人 14m：事件与行人放行同 tick 生效
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(6.0, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        scenario.tick(None, 0.20, 0.10)
        assert walker.waiting is False
        assert actor._transform.location.y == pytest.approx(1.2 * 0.10)  # noqa: SLF001
        assert actor._transform.location.x == pytest.approx(20.0)  # noqa: SLF001
        events = scenario._event_detector.detected_events  # noqa: SLF001
        assert len(events) == 1 and events[0].event_id == "ev-1"

    def test_tick_sudden_cross_waits_for_dynamic_proximity_not_far_event(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """V3.12.13：事件 trigger_reached 照常记录，但动物只在自车逼近时以 4.5m/s 窜出。"""
        caplog.set_level(logging.INFO, logger="hunter_sim.scene_runner.builtin_scenario")
        scenario = _make_scenario(
            events=[_distance_event("ev-1", 25.0, relation="longitudinal")]
        )
        ego = _attach_ego(scenario, x=-20.0, y=0.0, speed=1.0)
        participant = _participant(
            "animal-1", source_behavior_type="sudden_cross", speed=4.0
        )
        actor = _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.dash_speed_ms == pytest.approx(4.5)

        # 初始纵向距离 40m：等待
        scenario.tick(None, 0.10, 0.10)
        assert walker.waiting is True
        assert actor._transform.location.y == pytest.approx(0.0)  # noqa: SLF001

        # 自车接近到 24m（纵向 <25）：场景事件记录 trigger_reached，
        # 但动物不得被远距离事件提前放行，仍原地等待。
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(-4.0, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        walker.destination = (20.0, 12.0, 0.5)
        scenario.tick(None, 0.20, 0.10)
        assert walker.waiting is True
        assert actor._transform.location.y == pytest.approx(0.0)  # noqa: SLF001
        events = scenario._event_detector.detected_events  # noqa: SLF001
        assert len(events) == 1 and events[0].event_id == "ev-1"

        # 自车贴近到动态阈值内（gap=4m ≤ 1m/s×cross_time×0.8+1）：
        # 立即以 4.5m/s × 0.10s 窜入，并记录 dynamic_proximity 放行日志。
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(16.0, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        scenario.tick(None, 0.30, 0.10)
        assert walker.waiting is False
        assert actor._transform.location.y == pytest.approx(0.45)  # noqa: SLF001
        assert ego._velocity.x == pytest.approx(1.0)  # noqa: SLF001
        assert any(
            "source=dynamic_proximity" in record.getMessage() for record in caplog.records
        )

    def test_participant_trigger_releases_before_scene_event_threshold(self) -> None:
        scenario = _make_scenario(events=[_distance_event("ev-1", 15.0)])
        ego = _attach_ego(scenario, x=-20.0, y=0.0, speed=1.0)
        participant = _participant(
            behavior_trigger=SceneEventTrigger(
                trigger_type=TriggerType.DISTANCE,
                value=25.0,
                comparator="<",
                relation="euclidean",
            )
        )
        actor = _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.release_source == "participant:walker-1"

        # 自车推进到 (-4,0)：距行人 24m，参与者自身触发 <25 命中，场景事件 <15 未命中
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(-4.0, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        scenario.tick(None, 0.10, 0.10)
        assert walker.waiting is False
        assert actor._transform.location.y == pytest.approx(0.12)  # noqa: SLF001
        assert scenario._event_detector.detected_events == []  # noqa: SLF001
