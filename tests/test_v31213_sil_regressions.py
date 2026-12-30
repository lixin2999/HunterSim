"""V3.12.13 真 SIL 现场复测三项回归单测。

1. **评估无结果竞态**：运行器终态快照（COMPLETED/FAILED）不得在状态回调或进度
   落库时提前写终态；终态只能由 ``_complete_instance`` / ``_fail_instance`` 在
   评估、写产物、发布后落库；旧竞态残留（succeeded 但 result 缺 evaluation）
   由完成路径重跑评估修复。
2. **行人/动物提前横穿**：``sudden_cross`` / 动物参与者忽略场景事件里的远距离
   放行条件（如 longitudinal < 39m），保持等待并在自车动态接近阈值内以
   4.5m/s 窜入；事件检测器仍独立记录 ``trigger_reached``。
3. **frame/tick≠1 运行期纠偏**：检测到每轮 ``world.tick()`` 推进 2 帧时，把
   ``world.fixed_delta_seconds`` 自适应调为 0.01s（每步 2 帧合计仍 0.02s），
   使物理推进与场景时钟 1:1 对齐；恢复 1× 时自动调回 0.02s，正常 1× 场景
   不修改世界设置。

用桩件隔离 CARLA/Kafka，不启动线程。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.scene_runner.builtin_scenario import (
    BuiltinScenario,
    _SIL_WAYPOINT_PACE_FACTOR,
    _SUDDEN_CROSS_DASH_SPEED_MS,
)
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import (
    SceneConfig,
    SceneEventDefinition,
    SceneEventTrigger,
    SceneEventType,
    SpawnPoint,
    TrafficParticipantConfig,
    TriggerType,
    ScenarioBehaviorType,
)
from hunter_sim.scene_runner.scene_runner_service import SceneRunnerService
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
) -> SceneEventDefinition:
    return SceneEventDefinition(
        event_id=event_id,
        event_type=SceneEventType.CUSTOM,
        trigger=SceneEventTrigger(
            trigger_type=TriggerType.DISTANCE,
            value=value,
            comparator=comparator,  # type: ignore[arg-type]
            relation=relation,  # type: ignore[arg-type]
        ),
    )


def _make_scenario(
    *,
    events: Optional[list[SceneEventDefinition]] = None,
    duration_seconds: float = 60.0,
) -> BuiltinScenario:
    config = SceneConfig(
        scene_id="scene-v31213",
        map_id="Town06",
        duration_seconds=duration_seconds,
        ego_vehicle={
            "vehicle_blueprint": "hunter_se",
            "spawn_point": {"x": 0.0, "y": 0.0},
            "autopilot": False,
        },
        traffic_participants=[],
        scene_events=events or [],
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
    destination: tuple[float, float, float] = (39.0, 12.0, 0.5),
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


def _walker_participant(
    participant_id: str = "animal-1",
    *,
    source_behavior_type: str = "sudden_cross",
    animal_kind: str = "",
    object_kind: str = "",
    spawn: tuple[float, float] = (39.0, 0.0),
    speed: float = 4.0,
) -> TrafficParticipantConfig:
    return TrafficParticipantConfig(
        participant_id=participant_id,
        actor_type="walker",
        blueprint="walker.pedestrian.0001",
        spawn_point=SpawnPoint(x=spawn[0], y=spawn[1], z=0.5),
        behavior=ScenarioBehaviorType.PEDESTRIAN_CROSS,
        speed_ms=speed,
        source_behavior_type=source_behavior_type,
        source_actor_type="other",
        animal_kind=animal_kind,
        object_kind=object_kind,
    )


class TestDynamicProximityDash:
    def test_animal_kind_mapped_walker_uses_dynamic_dash(self) -> None:
        """动物参与者（即使行为名是普通 pedestrian_crossing）按窜入动态触发。"""
        scenario = _make_scenario(
            events=[_distance_event("ev-1", 39.0, relation="longitudinal")]
        )
        participant = _walker_participant(
            source_behavior_type="pedestrian_crossing",
            animal_kind="dog",
        )
        _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.mode == "dash"
        assert walker.waiting is True
        assert walker.release_trigger is None
        assert walker.release_source == ""
        assert walker.dash_speed_ms == pytest.approx(_SUDDEN_CROSS_DASH_SPEED_MS)

    def test_object_kind_animal_uses_dynamic_dash(self) -> None:
        scenario = _make_scenario()
        participant = _walker_participant(
            participant_id="animal-2",
            source_behavior_type="pedestrian_crossing",
            object_kind="deer",
        )
        _register_walker(scenario, participant)
        walker = scenario._scripted_walkers[0]  # noqa: SLF001
        assert walker.mode == "dash" and walker.release_trigger is None

    def test_far_scene_event_records_trigger_but_does_not_release_animal(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """现场回归：ev-1 longitudinal<39 在 38.5m 命中，但动物等到近距才窜出。"""
        caplog.set_level(logging.INFO, logger="hunter_sim.scene_runner.builtin_scenario")
        scenario = _make_scenario(
            events=[_distance_event("ev-1", 39.0, relation="longitudinal")]
        )
        ego = _attach_ego(scenario, x=0.0, y=0.0, speed=1.0)
        participant = _walker_participant(spawn=(39.0, 0.0), speed=4.0)
        actor = _register_walker(
            scenario, participant, destination=(39.0, 12.0, 0.5)
        )
        walker = scenario._scripted_walkers[0]  # noqa: SLF001

        # 38.5m：场景事件命中并记录 trigger_reached，但参与者不得被放行
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(0.5, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        scenario.tick(None, 0.10, 0.10)
        assert walker.waiting is True
        assert actor._transform.location.y == pytest.approx(0.0)  # noqa: SLF001
        events = scenario._event_detector.detected_events  # noqa: SLF001
        assert len(events) == 1
        assert events[0].event_id == "ev-1"
        assert events[0].event_type == SceneEventType.TRIGGER_REACHED

        # 远距再推进 0.5s：仍原地等待
        for step in range(5):
            scenario.tick(None, 0.20 + step * 0.02, 0.02)
        assert walker.waiting is True
        assert actor._transform.location.y == pytest.approx(0.0)  # noqa: SLF001

        # 贴近到动态阈值内（gap=4.0m ≤ max(4, 1m/s×12/4.5×0.8+1)=4.0）
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(35.0, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        scenario.tick(None, 0.40, 0.10)
        assert walker.waiting is False
        assert actor._transform.location.y == pytest.approx(0.45)  # noqa: SLF001
        assert any(
            "source=dynamic_proximity" in record.getMessage()
            for record in caplog.records
        )


class TestWorldFramePaceCorrection:
    @staticmethod
    def _runner(world: Any) -> Any:
        runner = object.__new__(SceneRunnerService)
        runner._world = world  # noqa: SLF001
        runner._last_world_frame = None  # noqa: SLF001
        runner._world_frame_warn_at = 0.0  # noqa: SLF001
        runner._world_frame_deltas = []  # noqa: SLF001
        runner._world_fixed_delta_s = 0.02  # noqa: SLF001
        return runner

    @staticmethod
    def _world(deltas: list[int]) -> Any:
        """按每次 get_snapshot 的 delta 推进 frame（首项 delta=0 用作锚点）。"""
        state = {
            "settings": SimpleNamespace(
                synchronous_mode=False,
                fixed_delta_seconds=0.02,
                substepping=True,
            ),
            "apply_calls": [],
        }
        iterator = iter(deltas)
        frame = {"value": 100}

        class _World:
            def get_snapshot(self) -> Any:
                frame["value"] += next(iterator)
                return SimpleNamespace(frame=frame["value"])

            def get_settings(self) -> Any:
                return SimpleNamespace(
                    synchronous_mode=state["settings"].synchronous_mode,
                    fixed_delta_seconds=state["settings"].fixed_delta_seconds,
                    substepping=state["settings"].substepping,
                )

            def apply_settings(self, settings: Any) -> None:
                state["settings"] = settings
                state["apply_calls"].append(
                    (
                        settings.synchronous_mode,
                        settings.fixed_delta_seconds,
                        settings.substepping,
                    )
                )

        world = _World()
        world.state = state  # type: ignore[attr-defined]
        return world

    def test_double_frame_pace_halves_fixed_delta_and_restores(self) -> None:
        # 首帧锚点 + 10 个 Δframe=2 窗口 → 调整一次
        deltas = [0] + [2] * 20 + [1] * 10
        world = self._world(deltas)
        runner = self._runner(world)
        for tick in range(11):
            SceneRunnerService._check_world_frame_advance(runner, tick)
        assert world.state["apply_calls"] == [(True, 0.01, False)]
        assert runner._world_fixed_delta_s == pytest.approx(0.01)  # noqa: SLF001

        # 稳定 2× 继续推进一个窗口：口径已对齐，不再重复 apply
        for tick in range(11, 21):
            SceneRunnerService._check_world_frame_advance(runner, tick)
        assert len(world.state["apply_calls"]) == 1

        # 外部 tick 源消失：恢复 Δframe=1，再经一个窗口调回 0.02
        for tick in range(21, 31):
            SceneRunnerService._check_world_frame_advance(runner, tick)
        assert len(world.state["apply_calls"]) == 2
        assert world.state["apply_calls"][-1] == (True, 0.02, False)
        assert runner._world_fixed_delta_s == pytest.approx(0.02)  # noqa: SLF001

    def test_normal_one_frame_per_tick_never_changes_world_settings(self) -> None:
        world = self._world([0] + [1] * 30)
        runner = self._runner(world)
        for tick in range(25):
            SceneRunnerService._check_world_frame_advance(runner, tick)
        assert world.state["apply_calls"] == []
        assert runner._world_fixed_delta_s == pytest.approx(0.02)  # noqa: SLF001


class TestWaypointPaceRestored:
    def test_route_plan_uses_unit_pace_after_clock_correction(self) -> None:
        assert _SIL_WAYPOINT_PACE_FACTOR == pytest.approx(1.0)
        scenario = _make_scenario(duration_seconds=218.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        assert count == 28
        assert step == pytest.approx(218.0 / 28.0)
