"""内置场景执行器测试（V2.3.0）。

用 CARLA Mock 验证「场景配置 → 自车/交通参与者/事件传感器」的最小闭环，
不依赖真实 CARLA server 与 Python SDK。
"""

from __future__ import annotations

import sys
import time
import types
import logging
from typing import Any
from unittest import mock

import pytest

from hunter_sim.common.exceptions import CarlaSimulationError
from hunter_sim.scene_runner.builtin_scenario import (
    _EGO_BRAKE_HOLD,
    _EGO_CTRL_EMA_ALPHA,
    _EGO_EVENT_BRAKE_MAX_HOLD_S_DEFAULT,
    _EGO_PHYS_STUCK_PROBE_INTERVAL_S,
    _EGO_PHYS_STUCK_PROBE_THROTTLE,
    _EGO_SPEED_FEEDFORWARD,
    BuiltinScenario,
)
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig, SpawnPoint
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from hunter_sim.scene_runner.spawn_resolver import is_placeholder_origin
from tests.mocks.carla_mocks import (
    MockActor,
    MockBlueprint,
    MockLocation,
    MockRotation,
    MockTrafficManager,
    MockTransform,
    MockVector3D,
    MockVehicle,
    MockWorld,
)

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-builtin-1",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 1.0, "y": 2.0},
        "autopilot": True,
    },
    "traffic_participants": [
        {
            "participant_id": "car-1",
            "actor_type": "vehicle",
            "blueprint": "vehicle.tesla.model3",
            "spawn_point": {"x": 10.0, "y": 0.0},
            "behavior": "constant_speed",
        },
        {
            "participant_id": "walker-1",
            "actor_type": "walker",
            "blueprint": "walker.pedestrian.0001",
            "spawn_point": {"x": 20.0, "y": 0.0},
            "behavior": "static",
        },
    ],
}


def _make_scenario(
    overrides: dict[str, Any] | None = None,
    *,
    traffic_manager: Any = None,
    traffic_manager_port: int = 8000,
) -> BuiltinScenario:
    """构造内置场景（注入 Transform 工厂，脱离 carla SDK）。"""
    config = SceneConfig(**{**_BASE_CONFIG, **(overrides or {})})
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(MockLocation(sp.x, sp.y, sp.z or 0.5)),
        traffic_manager=traffic_manager,
        traffic_manager_port=traffic_manager_port,
    )


class TestSetup:
    def test_spawns_ego_and_participants(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()

        scenario.setup(world)

        assert scenario.ego_actor is not None
        assert scenario.ego_actor.type_id == "vehicle.hunter_se"
        # hunter_se 候选名补全为 vehicle.hunter_se，且自车启用 autopilot
        assert scenario.ego_actor._autopilot is True
        assert len(world.get_actors()) == 3
        assert len(scenario.spawned_actor_ids) == 3

        participants = [a for a in world.get_actors() if a.id != scenario.ego_actor.id]
        vehicle = next(a for a in participants if a.type_id.startswith("vehicle."))
        walker = next(a for a in participants if a.type_id.startswith("walker."))
        assert vehicle._autopilot is True  # 非 static 车辆参与者交由 TM 驾驶
        assert walker.type_id.startswith("walker.")

    def test_unknown_participant_blueprint_falls_back_to_generic(self) -> None:
        """未安装的参与者蓝图必须回退到同类通用蓝图，而不是静默丢弃。

        现场回归：平台下发的 walker/vehicle 蓝图在标准 CARLA 里不存在时，旧实现
        只记一条 WARNING 就跳过，可视化里就只剩自车在跑（看不到儿童追球）。
        """
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "ghost",
                        "blueprint": "vehicle.not_installed",
                        "spawn_point": {"x": 5.0, "y": 5.0},
                    }
                ]
            }
        )
        world = MockWorld()

        scenario.setup(world)

        assert scenario.ego_actor is not None
        actors = world.get_actors()
        assert len(actors) == 2  # 自车 + 回退蓝图的参与者
        assert any(actor.type_id == "vehicle.tesla.model3" for actor in actors)

    def test_setup_twice_recycles_previous_actors(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)
        first_ego = scenario.ego_actor

        scenario.setup(world)

        assert first_ego is not None
        assert first_ego.is_alive() is False
        assert scenario.ego_actor is not first_ego
        # 旧场景 3 个 Actor 全部销毁，仅保留新场景 3 个
        assert len([a for a in world.get_actors() if a.is_alive()]) == 3

    def test_world_without_blueprint_library_raises(self) -> None:
        scenario = _make_scenario()
        with pytest.raises(CarlaSimulationError):
            scenario.setup(object())


class TestMotionAndBehaviors:
    """同步模式下自车/参与者的运动与行为执行。"""

    def test_ego_initial_speed_passed_to_traffic_manager(self) -> None:
        tm = MockTrafficManager()
        scenario = _make_scenario(
            {"ego_vehicle": {**_BASE_CONFIG["ego_vehicle"], "initial_speed_ms": 8.0}},
            traffic_manager=tm,
        )
        world = MockWorld()

        scenario.setup(world)

        ego = scenario.ego_actor
        assert ego is not None
        assert tm.desired_speeds[ego.id] == pytest.approx(8.0)

    def test_ego_autopilot_uses_configured_tm_port(self) -> None:
        scenario = _make_scenario(traffic_manager=MockTrafficManager(), traffic_manager_port=9123)
        world = MockWorld()

        scenario.setup(world)

        # 自车 autopilot 使用的端口来自实例 TM 端口（而不是硬编码 8000）
        assert scenario._traffic_manager_port == 9123  # noqa: SLF001

    def test_non_static_vehicle_participant_gets_desired_speed(self) -> None:
        tm = MockTrafficManager()
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 10.0, "y": 0.0},
                        "behavior": "constant_speed",
                        "speed_ms": 7.0,
                    }
                ]
            },
            traffic_manager=tm,
        )
        world = MockWorld()

        scenario.setup(world)

        vehicle = next(
            a for a in world.get_actors() if a.type_id == "vehicle.tesla.model3"
        )
        assert vehicle._autopilot is True
        assert tm.desired_speeds[vehicle.id] == pytest.approx(7.0)

    def test_decelerate_behavior_reduces_desired_speed_over_ticks(self) -> None:
        tm = MockTrafficManager()
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 10.0, "y": 0.0},
                        "behavior": "decelerate",
                        "speed_ms": 10.0,
                    }
                ]
            },
            traffic_manager=tm,
        )
        world = MockWorld()
        scenario.setup(world)
        vehicle = next(
            a for a in world.get_actors() if a.type_id == "vehicle.tesla.model3"
        )
        assert tm.desired_speeds[vehicle.id] == pytest.approx(10.0)

        scenario.tick(world, 1.0, 1.0)
        assert tm.desired_speeds[vehicle.id] == pytest.approx(8.0)

        scenario.tick(world, 2.0, 1.0)
        assert tm.desired_speeds[vehicle.id] == pytest.approx(6.0)

    def test_cut_in_forces_lane_change_only_once(self) -> None:
        tm = MockTrafficManager()
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 10.0, "y": 0.0},
                        "behavior": "cut_in",
                        "speed_ms": 6.0,
                    }
                ]
            },
            traffic_manager=tm,
        )
        world = MockWorld()
        scenario.setup(world)
        vehicle = next(
            a for a in world.get_actors() if a.type_id == "vehicle.tesla.model3"
        )

        scenario.tick(world, 1.0, 0.02)
        scenario.tick(world, 2.0, 0.02)

        # 自车在参与者右侧（ego y=2 > participant y=0）→ direction=True（向右）
        assert tm.lane_changes == [(vehicle.id, True)]

    def test_cut_in_changes_left_when_ego_is_on_left(self) -> None:
        tm = MockTrafficManager()
        scenario = _make_scenario(
            {
                "ego_vehicle": {
                    **_BASE_CONFIG["ego_vehicle"],
                    "spawn_point": {"x": 1.0, "y": -2.0},
                },
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 10.0, "y": 0.0},
                        "behavior": "cut_in",
                        "speed_ms": 6.0,
                    }
                ],
            },
            traffic_manager=tm,
        )
        world = MockWorld()
        scenario.setup(world)
        vehicle = next(
            a for a in world.get_actors() if a.type_id == "vehicle.tesla.model3"
        )

        scenario.tick(world, 1.0, 0.02)

        # 自车在左侧（ego y=-2）→ direction=False（向左）
        assert tm.lane_changes == [(vehicle.id, False)]

    def test_cut_out_changes_to_opposite_side_of_ego(self) -> None:
        tm = MockTrafficManager()
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 10.0, "y": 0.0},
                        "behavior": "cut_out",
                        "speed_ms": 6.0,
                    }
                ]
            },
            traffic_manager=tm,
        )
        world = MockWorld()
        scenario.setup(world)
        vehicle = next(
            a for a in world.get_actors() if a.type_id == "vehicle.tesla.model3"
        )

        scenario.tick(world, 1.0, 0.02)

        # 自车在右侧 → 切出应向左（direction=False）
        assert tm.lane_changes == [(vehicle.id, False)]

    def test_static_vehicle_is_braked(self) -> None:
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 10.0, "y": 0.0},
                        "behavior": "static",
                    }
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()

        scenario.setup(world)

        vehicle = next(
            a for a in world.get_actors() if a.type_id == "vehicle.tesla.model3"
        )
        assert vehicle._autopilot is False
        assert vehicle._control is not None
        assert vehicle._control.brake == pytest.approx(1.0)

    def test_walker_crossing_uses_ai_controller(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 默认走脚本化横穿；仅在显式开启时启用原生 AI 导航控制器。
        monkeypatch.setenv("SCENE_WALKER_AI_CONTROLLER", "1")
        fake_carla = types.SimpleNamespace(
            Transform=lambda *args, **kwargs: MockTransform(),
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
        )
        monkeypatch.setitem(sys.modules, "carla", fake_carla)
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "walker-1",
                        "actor_type": "walker",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 20.0, "y": 0.0},
                        "behavior": "pedestrian_cross",
                        "speed_ms": 1.2,
                    }
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()

        scenario.setup(world)

        assert len(scenario._walker_controllers) == 1  # noqa: SLF001
        controller = scenario._walker_ai_controllers[0]  # noqa: SLF001
        assert controller._started is True
        assert controller.destination is not None
        assert controller.max_speed == pytest.approx(1.2)
        # 控制器必须以相对 transform（单位变换）附着，否则会摆到「出生点×2」
        assert controller.attached_transform == MockTransform()

    def test_walker_defaults_to_scripted_to_avoid_offnavmesh_crash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """默认不走原生 AI 导航（避免 off-mesh go_to_location 原生栈溢出）。

        回归 V3.6.2：场景行人坐标为平台下发的任意值，不保证在导航网格上；
        对 off-mesh 点调用 controller.ai.walker.go_to_location 会触发 CARLA 原生
        RecastNavigation 深层递归（0xC00000FD）。默认必须走脚本化横穿。
        """
        monkeypatch.delenv("SCENE_WALKER_AI_CONTROLLER", raising=False)
        fake_carla = types.SimpleNamespace(
            Transform=lambda *args, **kwargs: MockTransform(),
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
        )
        monkeypatch.setitem(sys.modules, "carla", fake_carla)
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "animal-1",
                        "actor_type": "walker",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 548.6, "y": 37.2},
                        "behavior": "pedestrian_cross",
                        "speed_ms": 1.2,
                    }
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()

        scenario.setup(world)

        # 不生成任何原生 AI 控制器（否则会在真实 CARLA 上 go_to_location 崩溃）
        assert scenario._walker_ai_controllers == []  # noqa: SLF001
        assert scenario._walker_controllers == []  # noqa: SLF001
        # 但行人仍通过脚本化横穿保留行为
        assert len(scenario._scripted_walkers) == 1  # noqa: SLF001

    def test_missing_ai_controller_falls_back_to_scripted_crossing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``controller.ai.walker`` 缺失时行人仍应横穿（脚本化兜底）。"""

        class _Rotation:
            def __init__(self, pitch: float = 0.0, yaw: float = 0.0, roll: float = 0.0) -> None:
                self.pitch = pitch
                self.yaw = yaw
                self.roll = roll

        class _Transform:
            def __init__(self, location: Any = None, rotation: Any = None) -> None:
                self.location = location or MockLocation(0.0, 0.0, 0.0)
                self.rotation = rotation or _Rotation()

        fake_carla = types.SimpleNamespace(
            Transform=_Transform,
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
            Rotation=_Rotation,
        )
        monkeypatch.setitem(sys.modules, "carla", fake_carla)
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "walker-1",
                        "actor_type": "walker",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 20.0, "y": 0.0},
                        "behavior": "pedestrian_cross",
                        "speed_ms": 1.2,
                    }
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()
        library = world.get_blueprint_library()
        library._blueprints = [  # noqa: SLF001  模拟服务端未安装行人 AI 蓝图
            bp for bp in library._blueprints if bp.id != "controller.ai.walker"  # noqa: SLF001
        ]

        scenario.setup(world)

        assert scenario._walker_ai_controllers == []  # noqa: SLF001
        assert len(scenario._scripted_walkers) == 1  # noqa: SLF001
        walker = next(
            actor for actor in world.get_actors() if actor.type_id.startswith("walker.")
        )
        before = walker.get_transform().location
        for _ in range(25):
            scenario.tick(world, time.time(), 0.2)
        after = walker.get_transform().location

        assert ((after.x - before.x) ** 2 + (after.y - before.y) ** 2) ** 0.5 > 1.0

    def test_scripted_walker_not_teleported_by_placeholder_origin(self) -> None:
        """首 tick 前占位原点读数不得把脚本化行人瞬移到世界原点。

        回归 V3.6.3：scenario.tick() 先于 world.tick() 执行，同步模式下首 tick 前
        walker.get_transform() 返回 (0,0,0)。若不判据就会把行人从真实出生点
        (548.6,37.2) 推向目标 (548.6,47.7) 时以原点为起点，等价于瞬移到世界原点再
        横穿整张地图（画面里动物消失、视区外数百米）。
        """
        from hunter_sim.scene_runner.builtin_scenario import _ScriptedWalker

        class _Rotation:
            def __init__(self, pitch: float = 0.0, yaw: float = 0.0, roll: float = 0.0) -> None:
                self.pitch, self.yaw, self.roll = pitch, yaw, roll

        class _Transform:
            def __init__(self, location: Any, rotation: Any) -> None:
                self.location, self.rotation = location, rotation

        fake_carla = types.SimpleNamespace(
            Transform=lambda loc, rot: _Transform(loc, rot),
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
            Rotation=_Rotation,
        )

        class _WalkerActor:
            def __init__(self, real: tuple[float, float, float]) -> None:
                self.real = MockLocation(*real)
                self.report_placeholder = True
                self.set_calls: list[Any] = []

            def get_transform(self) -> Any:
                loc = (
                    MockLocation(0.0, 0.0, 0.0)
                    if self.report_placeholder
                    else self.real
                )
                return _Transform(loc, _Rotation())

            def set_transform(self, transform: Any) -> None:
                self.set_calls.append(transform)
                self.real = transform.location

        scenario = _make_scenario(traffic_manager=MockTrafficManager())
        walker = _WalkerActor((548.6, 37.2, 0.3))
        scenario._scripted_walkers.append(  # noqa: SLF001
            _ScriptedWalker(
                actor=walker,
                destination=(548.6, 47.7, 0.3),
                speed_ms=1.5,
                carla_module=fake_carla,
                spawn=SpawnPoint(x=548.6, y=37.2, z=0.3),
            )
        )

        # 未同步（读数落在原点）：本 tick 必须跳过推进，绝不 set_transform
        scenario._advance_scripted_walkers(0.02)  # noqa: SLF001
        assert walker.set_calls == []
        assert scenario._scripted_walkers[0].done is False  # noqa: SLF001

        # 位姿同步后：从真实出生点沿 +y 推向目标，x 基本不变（不会往原点跑）
        walker.report_placeholder = False
        scenario._advance_scripted_walkers(0.02)  # noqa: SLF001
        assert len(walker.set_calls) == 1
        new_loc = walker.set_calls[0].location
        assert abs(new_loc.x - 548.6) < 1.0
        assert new_loc.y > 37.2

    def test_sudden_cross_dash_waits_for_ego_then_dashes(self) -> None:
        """sudden_cross 行人：自车接近前保持在出生点，到位后以窜入速度冲过。

        V3.7.0：把 sudden_cross 从「起步即匀速横穿」改为「等待→快速窜入」，
        恢复鬼探头的时机语义（自车冲近才突然穿出），避免行人过早站在车道中间
        让 Traffic Manager 持续刹车、把自车卡在低速。
        """
        from hunter_sim.scene_runner.builtin_scenario import _ScriptedWalker

        class _Rotation:
            def __init__(self, pitch: float = 0.0, yaw: float = 0.0, roll: float = 0.0) -> None:
                self.pitch, self.yaw, self.roll = pitch, yaw, roll

        class _Transform:
            def __init__(self, location: Any, rotation: Any) -> None:
                self.location, self.rotation = location, rotation

        class _WalkerActor:
            def __init__(self, real: tuple[float, float, float]) -> None:
                self.real = MockLocation(*real)
                self.set_calls: list[Any] = []

            def get_transform(self) -> Any:
                return _Transform(self.real, _Rotation())

            def set_transform(self, transform: Any) -> None:
                self.set_calls.append(transform)
                self.real = transform.location

        fake_carla = types.SimpleNamespace(
            Transform=lambda loc, rot: _Transform(loc, rot),
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
            Rotation=_Rotation,
        )

        scenario = _make_scenario(traffic_manager=MockTrafficManager())
        walker = _WalkerActor((548.6, 37.2, 0.3))
        scenario._scripted_walkers.append(  # noqa: SLF001
            _ScriptedWalker(
                actor=walker,
                destination=(548.6, 54.0, 0.3),
                speed_ms=1.5,
                carla_module=fake_carla,
                spawn=SpawnPoint(x=548.6, y=37.2, z=0.3),
                mode="dash",
                waiting=True,
                trigger_distance_m=15.0,
                dash_speed_ms=4.5,
            )
        )
        ego = MockActor("vehicle.hunter_se")
        # V3.12.9：触发距离按车速动态缩放，本用例自车给 1m/s
        ego._velocity = MockVector3D(1.0, 0.0, 0.0)  # noqa: SLF001
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=548.6, y=37.2, z=0.3, yaw_deg=0.0)  # noqa: SLF001

        # 自车相距 60m（>> 动态触发距离 4.0m）：行人保持在出生点，绝不 set_transform
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(488.6, 37.2, 0.3), MockRotation(yaw=0.0)
        )
        scenario._advance_scripted_walkers(0.5)  # noqa: SLF001
        assert walker.set_calls == []
        assert scenario._scripted_walkers[0].waiting is True  # noqa: SLF001

        # 自车 2m/s 接近到 6m：动态触发距离 = 2.0×cross_time×0.8+1.0 ≈ 6.97m > 6m，
        # 时机到，切窜入速度（4.5×0.5=2.25m）沿 +y 冲出
        ego._velocity = MockVector3D(2.0, 0.0, 0.0)  # noqa: SLF001
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(542.6, 37.2, 0.3), MockRotation(yaw=0.0)
        )
        scenario._advance_scripted_walkers(0.5)  # noqa: SLF001
        assert scenario._scripted_walkers[0].waiting is False  # noqa: SLF001
        assert len(walker.set_calls) == 1
        moved = walker.set_calls[0].location
        assert abs(moved.x - 548.6) < 1.0
        assert moved.y > 37.2

    def test_crossing_offset_clears_wide_road(self) -> None:
        """有地图时横穿终点应越出对向路缘，而非停在行车道中间。"""
        scenario = _make_scenario()
        fake_carla = types.SimpleNamespace(
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z)
        )

        class _Wp:
            def __init__(self, loc: Any) -> None:
                self.transform = types.SimpleNamespace(location=loc)

        class _Map:
            # 模拟路面横带：y 在 [36, 50] 视为仍在行车道，之外返回 None（路缘外）
            def get_waypoint(self, loc: Any, project_to_road: bool = True) -> Any:
                if 36.0 <= loc.y <= 50.0:
                    return _Wp(loc)
                return None

        world = types.SimpleNamespace(get_map=lambda: _Map())
        spawn = SpawnPoint(x=548.6, y=37.2, z=0.3)
        # direction=+1, left=(0,1) → 沿 +y 横穿；纯几何 base_offset 只有 10.5m
        offset = scenario._crossing_offset(world, fake_carla, spawn, 1.0, 0.0, 1.0, 10.5, 4.5)  # noqa: SLF001
        assert offset > 12.0            # 明显大于纯几何估算，按实际路面宽度延伸
        assert spawn.y + offset > 50.0  # 终点落在路面（<=50）之外

    def test_crossing_offset_falls_back_without_map(self) -> None:
        """无法读取地图时退回几何下限，绝不报错。"""
        scenario = _make_scenario()
        fake_carla = types.SimpleNamespace(
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z)
        )
        world = types.SimpleNamespace()  # 无 get_map
        spawn = SpawnPoint(x=548.6, y=37.2, z=0.3)
        offset = scenario._crossing_offset(world, fake_carla, spawn, 1.0, 0.0, 1.0, 10.5, 4.5)  # noqa: SLF001
        assert offset == pytest.approx(10.5)


class TestEgoFallback:
    """标准 CARLA 不带 vehicle.hunter_se 资产时的自车回退。"""

    class _StrictLibrary:
        """模拟真实 CARLA：find 不存在的 ID 抛 IndexError。"""

        def __init__(self) -> None:
            self._blueprints = [
                MockBlueprint("vehicle.tesla.model3"),
                MockBlueprint("walker.pedestrian.0001"),
            ]

        def find(self, type_id: str) -> MockBlueprint:
            for bp in self._blueprints:
                if bp.id == type_id:
                    return bp
            raise IndexError(f"Blueprint '{type_id}' not found")

        def filter(self, pattern: str) -> list[MockBlueprint]:
            prefix = pattern[:-1] if pattern.endswith("*") else pattern
            return [bp for bp in self._blueprints if bp.id.startswith(prefix)]

    def test_ego_falls_back_when_hunter_se_missing(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        world._bp_lib = self._StrictLibrary()

        scenario.setup(world)

        assert scenario.ego_actor is not None
        assert scenario.ego_actor.type_id == "vehicle.tesla.model3"


class TestEventSensors:
    def test_attaches_collision_and_lane_invasion_sensors(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_carla = types.SimpleNamespace(
            Transform=lambda *args, **kwargs: MockTransform(),
            Vector3D=lambda *args, **kwargs: MockVector3D(*(args or (0.0, 0.0, 0.0))),
        )
        monkeypatch.setitem(sys.modules, "carla", fake_carla)
        monkeypatch.setattr(
            MockActor,
            "listen",
            lambda self, callback: setattr(self, "_listener", callback),
            raising=False,
        )

        scenario = _make_scenario(
            {
                "scene_events": [
                    {
                        "event_id": "e-collision",
                        "event_type": "collision",
                        "trigger": {"trigger_type": "event", "event_name": "collision"},
                    },
                    {
                        "event_id": "e-lane",
                        "event_type": "lane_invasion",
                        "trigger": {"trigger_type": "event", "event_name": "lane_invasion"},
                    },
                ]
            }
        )
        world = MockWorld()

        scenario.setup(world)

        sensor_types = {a.type_id for a in world.get_actors() if a.type_id.startswith("sensor.")}
        assert sensor_types == {"sensor.other.collision", "sensor.other.lane_invasion"}
        assert all(hasattr(a, "_listener") for a in world.get_actors() if a.type_id.startswith("sensor."))


class TestLifecycle:
    def test_cleanup_is_idempotent(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)
        ego = scenario.ego_actor

        scenario.cleanup(world)
        assert scenario.ego_actor is None
        assert ego is not None and ego.is_alive() is False

        scenario.cleanup(world)  # 第二次调用不应抛异常

    def test_check_finish_after_duration(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)

        assert scenario.check_finish(world, 0.0) is False
        scenario._start_time = time.perf_counter() - 31.0
        scenario._update_elapsed()
        assert scenario.check_finish(world, 31.0) is True

    def test_elapsed_follows_sim_time_when_provided(self) -> None:
        """V3.12.2：主循环传入 sim_time 时 elapsed 与仿真时钟同源。

        回归现场：50Hz tick 被拖到 ~10Hz 时墙钟 elapsed 跑到 sim 的 ~4.8 倍，
        duration 提前结束、卡滞阈值失真。传入 sim_time 后 elapsed 直接等于它。
        """
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)
        scenario._update_elapsed(10.0)
        assert scenario.elapsed_seconds == pytest.approx(10.0)
        assert scenario.check_finish(world, 10.0) is False
        scenario._update_elapsed(30.0)
        assert scenario.elapsed_seconds == pytest.approx(30.0)
        assert scenario.check_finish(world, 30.0) is True


class _FlakyEgoWorld(MockWorld):
    """首次 spawn 返回 None（位置被占用），用于验证候选出生点重试。"""

    def __init__(self) -> None:
        super().__init__()
        self.spawn_attempts = 0

    def try_spawn_actor(self, blueprint: Any, transform: Any, attach_to: Any = None) -> Any:
        self.spawn_attempts += 1
        if self.spawn_attempts == 1:
            return None
        return super().spawn_actor(blueprint, transform, attach_to=attach_to)


class TestSpawnReplacement:
    """原点替换 + 参与者相对偏移（HunterCore V1.25.0 契约）。"""

    def test_origin_ego_replaced_and_participants_follow(self) -> None:
        scenario = _make_scenario(
            {
                "map_type": "carla_town",
                "spawn_semantics": "relative_to_ego",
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
                        "spawn_point": {"x": 5.0, "y": -2.0},
                        "behavior": "static",
                    }
                ],
            }
        )
        world = MockWorld()

        scenario.setup(world)

        ego = scenario.ego_actor
        assert ego is not None
        ego_spawn = scenario._ego_spawn
        assert ego_spawn is not None
        # 原点被替换为地图合法出生点
        assert is_placeholder_origin(ego_spawn) is False

        participant = next(a for a in world.get_actors() if a.id != ego.id)
        transform = participant.get_transform()
        assert transform.location.x == pytest.approx(ego_spawn.x + 5.0)
        assert transform.location.y == pytest.approx(ego_spawn.y - 2.0)

    def test_absolute_semantics_keeps_participant_coordinates(self) -> None:
        scenario = _make_scenario(
            {
                "map_type": "carla_town",
                "spawn_semantics": "absolute",
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                },
                "traffic_participants": [
                    {
                        "participant_id": "car-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 7.0, "y": 3.0},
                        "behavior": "static",
                    }
                ],
            }
        )
        world = MockWorld()

        scenario.setup(world)

        ego = scenario.ego_actor
        participant = next(a for a in world.get_actors() if a.id != ego.id)
        assert participant.get_transform().location.x == pytest.approx(7.0)
        assert participant.get_transform().location.y == pytest.approx(3.0)

    def test_ego_spawn_retries_next_candidate(self) -> None:
        scenario = _make_scenario(
            {
                "map_type": "carla_town",
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                },
                "traffic_participants": [],
            }
        )
        world = _FlakyEgoWorld()

        scenario.setup(world)

        assert scenario.ego_actor is not None
        assert world.spawn_attempts >= 2
        assert scenario._ego_spawn is not None
        assert is_placeholder_origin(scenario._ego_spawn) is False

    def test_participant_states_reports_relative_bearing(self) -> None:
        """可视化参与者面板：身份 / 期望行为 / 车体系方位 / 是否在主视区。"""
        scenario = _make_scenario(
            {
                "spawn_semantics": "relative_to_ego",
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                    "autopilot": False,
                },
                "traffic_participants": [
                    {
                        "participant_id": "lead-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 18.0, "y": 0.0},
                        "behavior": "constant_speed",
                    }
                ],
            }
        )
        world = MockWorld()

        scenario.setup(world)

        states = scenario.participant_states()
        assert len(states) == 1
        state = states[0]
        assert state["id"] == "lead-1"
        assert state["behavior"] == "constant_speed"
        assert state["spawned"] is True
        # 车体系分量：x 前向/y 左向，偏移 (18, 0) → 正前方 18m
        assert state["ahead_m"] == pytest.approx(18.0, abs=0.5)
        assert state["left_m"] == pytest.approx(0.0, abs=0.5)
        assert state["distance_to_ego_m"] == pytest.approx(18.0, abs=0.5)
        assert state["visible"] is True

    def test_participant_states_flags_actor_behind_ego(self) -> None:
        """车后的参与者必须标记为不在主视区（否则现场只能凭画面猜）。"""
        scenario = _make_scenario(
            {
                "spawn_semantics": "relative_to_ego",
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                    "autopilot": False,
                },
                "traffic_participants": [
                    {
                        "participant_id": "rear-1",
                        "actor_type": "vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": -9.0, "y": 0.0},
                        "behavior": "constant_speed",
                    }
                ],
            }
        )
        world = MockWorld()

        scenario.setup(world)

        state = scenario.participant_states()[0]
        assert state["ahead_m"] == pytest.approx(-9.0, abs=0.5)
        assert state["visible"] is False


class TestSemanticsV126Execution:
    """V1.26.0 执行端语义：prop/cyclist/行人速度/initial_steer/boarding。"""

    def test_prop_spawn_no_control(self) -> None:
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "cone-1",
                        "actor_type": "prop",
                        "blueprint": "static.prop.constructioncone",
                        "spawn_point": {"x": 6.0, "y": 2.0},
                        "behavior": "static",
                    }
                ]
            }
        )
        world = MockWorld()

        scenario.setup(world)

        prop = next(
            actor for actor in world.get_actors() if actor.type_id.startswith("static.prop.")
        )
        # static.prop 没有车辆控制接口，绝不能进入车辆控制分支
        assert not hasattr(prop, "get_control")
        assert not hasattr(prop, "set_autopilot")

    def test_parked_vehicle_prop_braked(self) -> None:
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "parked-1",
                        "actor_type": "prop",
                        "object_kind": "parked_vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 12.0, "y": 0.0},
                        "behavior": "static",
                    }
                ]
            }
        )
        world = MockWorld()

        scenario.setup(world)

        prop = next(
            actor
            for actor in world.get_actors()
            if actor.type_id == "vehicle.tesla.model3"
        )
        control = prop.get_control()
        assert control is not None
        assert control.brake == pytest.approx(1.0)
        assert prop._autopilot is False

    def test_cyclist_uses_vehicle_blueprint(self) -> None:
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "cyc-1",
                        "actor_type": "cyclist",
                        "blueprint": "vehicle.bh.crossbike",
                        "spawn_point": {"x": 8.0, "y": 1.0},
                        "behavior": "constant_speed",
                        "speed_ms": 4.0,
                    }
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()

        scenario.setup(world)

        cyclist = next(
            actor for actor in world.get_actors() if actor.type_id == "vehicle.bh.crossbike"
        )
        assert cyclist._autopilot is True

    def test_walker_speed_not_capped_at_1_4(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SCENE_WALKER_AI_CONTROLLER", "1")
        fake_carla = types.SimpleNamespace(
            Transform=lambda *args, **kwargs: MockTransform(),
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
        )
        monkeypatch.setitem(sys.modules, "carla", fake_carla)
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "walker-fast",
                        "actor_type": "walker",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 20.0, "y": 0.0},
                        "behavior": "pedestrian_cross",
                        "speed_ms": 3.2,
                    }
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()

        scenario.setup(world)

        controller = scenario._walker_ai_controllers[0]  # noqa: SLF001
        assert controller.max_speed == pytest.approx(3.2)

    def test_initial_steer_applied_in_manual_mode(self) -> None:
        scenario = _make_scenario(
            {
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 1.0, "y": 2.0},
                    "autopilot": False,
                    "initial_steer": 0.35,
                },
                "traffic_participants": [],
            }
        )
        world = MockWorld()

        scenario.setup(world)

        ego = scenario.ego_actor
        assert ego is not None
        assert ego.get_control().steer == pytest.approx(0.35)

    def test_boarding_targets_parked_vehicle(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SCENE_WALKER_AI_CONTROLLER", "1")
        fake_carla = types.SimpleNamespace(
            Transform=lambda *args, **kwargs: MockTransform(),
            Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
        )
        monkeypatch.setitem(sys.modules, "carla", fake_carla)
        scenario = _make_scenario(
            {
                "traffic_participants": [
                    {
                        "participant_id": "parked-1",
                        "actor_type": "prop",
                        "object_kind": "parked_vehicle",
                        "blueprint": "vehicle.tesla.model3",
                        "spawn_point": {"x": 12.0, "y": 0.0},
                        "behavior": "static",
                    },
                    {
                        "participant_id": "person-1",
                        "actor_type": "walker",
                        "source_behavior_type": "boarding",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 10.0, "y": 5.0},
                        "behavior": "pedestrian_cross",
                        "speed_ms": 1.2,
                    },
                ]
            },
            traffic_manager=MockTrafficManager(),
        )
        world = MockWorld()

        scenario.setup(world)

        controller = scenario._walker_ai_controllers[0]  # noqa: SLF001
        destination = controller.destination
        assert destination is not None
        distance = ((destination.x - 12.0) ** 2 + (destination.y - 0.0) ** 2) ** 0.5
        assert distance == pytest.approx(1.0, abs=0.05)

    def test_tick_evaluates_scene_triggers(self) -> None:
        scenario = _make_scenario(
            {
                "traffic_participants": [],
                "scene_events": [
                    {
                        "event_id": "ev-time",
                        "event_type": "custom",
                        "trigger": {"trigger_type": "time", "value": 0.5},
                    }
                ],
            }
        )
        world = MockWorld()
        scenario.setup(world)

        scenario.tick(world, 0.0, 0.4)
        assert scenario._event_detector.detected_events == []  # noqa: SLF001
        scenario.tick(world, 0.6, 0.2)
        events = scenario._event_detector.detected_events  # noqa: SLF001
        assert len(events) == 1
        assert events[0].event_type == "trigger_reached"
        assert events[0].event_id == "ev-time"


# ── V3.5.3：同步模式下的跟车场景出生点基准 ──────────────────────────────────────


class _SyncMockMap:
    """只含一个合法出生点的地图 Mock（使自车替换结果可预期）。"""

    def __init__(self, spawn_points: list[MockTransform]) -> None:
        self._spawn_points = spawn_points

    def get_spawn_points(self) -> list[MockTransform]:
        return list(self._spawn_points)


class _SyncMockWorld(MockWorld):
    """CARLA 同步模式 Mock：首 ``tick()`` 之前 Actor 位姿停在世界原点。

    线上跟车场景的失败条件正是这个：``setup()`` 在「World switched to
    synchronous mode」之后、首个 tick 之前执行，此时新 spawn 的 Actor
    ``get_transform()`` 仍返回 ``(0,0,0)``，旧实现把它当自车实时位姿用作
    参与者偏移基准，旋转叠加因此作用在占位原点上。
    """

    def __init__(self, spawn_points: list[MockTransform] | None = None) -> None:
        super().__init__()
        if spawn_points is not None:
            self._map = _SyncMockMap(spawn_points)  # type: ignore[assignment]
        self._pending: list[tuple[MockActor, MockTransform]] = []

    def spawn_actor(
        self,
        blueprint: MockBlueprint,
        transform: MockTransform,
        attach_to: MockActor | None = None,
    ) -> MockActor:
        actor = super().spawn_actor(blueprint, transform, attach_to)
        actor._transform = MockTransform()  # noqa: SLF001  未同步：世界原点
        self._pending.append((actor, transform))
        return actor

    def tick(self) -> int:
        count = super().tick()
        for actor, transform in self._pending:
            actor._transform = transform  # noqa: SLF001
        self._pending.clear()
        return count


_TOWN_SPAWN = MockTransform(MockLocation(392.47, 212.90, 0.30), MockRotation(yaw=90.0))

_LEAD_FOLLOW_CONFIG: dict[str, Any] = {
    "scene_id": "SCN-0176-FOL-LVV-L1-LVV-1a1e-lead",
    "map_id": "Town01",
    "map_type": "carla_town",
    "spawn_semantics": "relative_to_ego",
    "duration_seconds": 60.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        # 平台下发的占位原点：由仿真端替换为地图出生点（yaw=90）
        "spawn_point": {"x": 0.0, "y": 0.0, "z": 0.0, "yaw_deg": 0.0},
        "autopilot": True,
        "initial_speed_ms": 8.2,
    },
    "traffic_participants": [
        {
            "participant_id": "lead-1",
            "actor_type": "vehicle",
            "blueprint": "vehicle.tesla.model3",
            # 车体系偏移：自车正前方 18.5m
            "spawn_point": {"x": 18.5, "y": 0.0, "z": 0.0, "yaw_deg": 0.0},
            "behavior": "constant_speed",
            "speed_ms": 8.0,
        }
    ],
    "scene_events": [
        {
            "event_id": "ev-headway",
            "event_type": "custom",
            "trigger": {"trigger_type": "time_headway", "value": 2.0, "comparator": "<"},
        }
    ],
}


def _make_follow_scenario(
    *, participant_x: float = 18.5, traffic_manager: Any = None
) -> BuiltinScenario:
    """构造跟车场景（与线上失败场景同构：占位原点 + relative_to_ego）。"""
    config = SceneConfig(**_LEAD_FOLLOW_CONFIG)
    config.traffic_participants[0].spawn_point.x = participant_x
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5), MockRotation(yaw=sp.yaw_deg)
        ),
        traffic_manager=traffic_manager,
    )


class TestSyncModeEgoBase:
    """回归：同步模式首 tick 前位姿未同步时，参与者基准必须是自车出生点。"""

    def test_ego_spawn_kept_when_transform_unsynced(self) -> None:
        """自车实时位姿为占位原点时不得覆盖出生点（旧版取到 (0,0,0)）。"""
        scenario = _make_follow_scenario()
        world = _SyncMockWorld([_TOWN_SPAWN])

        scenario.setup(world)

        ego = scenario.ego_actor
        assert ego is not None
        location = ego.get_transform().location
        assert (location.x, location.y) == (0.0, 0.0)  # 首 tick 前读数仍在原点
        base = scenario._participant_base()  # noqa: SLF001
        assert base.x == pytest.approx(392.47, abs=0.01)
        assert base.y == pytest.approx(212.90, abs=0.01)
        assert base.yaw_deg == pytest.approx(90.0, abs=0.01)

    def test_lead_vehicle_lands_ahead_of_ego_not_at_world_origin(self) -> None:
        """前车必须落在自车前方 18.5m（沿自车航向旋转），而非世界 (18.5, 0)。"""
        scenario = _make_follow_scenario()
        world = _SyncMockWorld([_TOWN_SPAWN])

        scenario.setup(world)

        spawn = scenario._participant_spawns["lead-1"]  # noqa: SLF001
        assert spawn.x == pytest.approx(392.47, abs=0.6)  # yaw=90 → 前向沿 +y
        assert spawn.y == pytest.approx(212.90 + 18.5, abs=0.6)
        assert spawn.yaw_deg == pytest.approx(90.0, abs=0.1)

        # 首 tick 之前（位姿未同步）与之后都必须给出同样的车体系偏移
        unsynced = scenario.participant_states()[0]
        assert unsynced["ahead_m"] == pytest.approx(18.5, abs=0.6)
        assert unsynced["left_m"] == pytest.approx(0.0, abs=0.6)

        world.tick()  # 位姿同步到真实出生点
        synced = scenario.participant_states()[0]
        assert synced["spawned"] is True
        assert synced["ahead_m"] == pytest.approx(18.5, abs=0.6)
        assert synced["left_m"] == pytest.approx(0.0, abs=0.6)
        assert synced["visible"] is True

    def test_tm_controls_reapplied_on_first_tick_only(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """首 tick 后补发 TM 指令；后续 tick 不重复补发。"""
        tm = MockTrafficManager()
        scenario = _make_follow_scenario(traffic_manager=tm)
        world = _SyncMockWorld([_TOWN_SPAWN])
        scenario.setup(world)
        lead_id = scenario._actor_by_participant["lead-1"].id  # noqa: SLF001
        ego_id = scenario.ego_actor.id
        assert tm.desired_speeds[lead_id] == pytest.approx(8.0)
        tm.desired_speeds.clear()

        with caplog.at_level("INFO", logger="hunter_sim.scene_runner.builtin_scenario"):
            scenario.tick(world, 0.02, 0.02)
            assert "post_tick_controls_reapplied" in caplog.text
            assert tm.desired_speeds[lead_id] == pytest.approx(8.0)
            assert tm.desired_speeds[ego_id] == pytest.approx(8.2)

            tm.desired_speeds.clear()
            caplog.clear()
            scenario.tick(world, 0.04, 0.02)
            assert "post_tick_controls_reapplied" not in caplog.text

    def test_follow_condition_warns_when_lead_is_behind(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """声明了跟车事件但前方无车：必须限频告警，不再只留「0 条事件」。"""
        scenario = _make_follow_scenario(participant_x=-18.5)
        world = _SyncMockWorld([_TOWN_SPAWN])
        scenario.setup(world)
        world.tick()

        with caplog.at_level("WARNING", logger="hunter_sim.scene_runner.builtin_scenario"):
            scenario.tick(world, 0.02, 0.02)
            warnings = [
                r.getMessage()
                for r in caplog.records
                if "follow_condition_unmet" in r.getMessage()
            ]
            assert len(warnings) == 1, warnings
            assert "lead-1" in warnings[0]
            scenario.tick(world, 0.04, 0.02)

    def test_scene_expectations_log_offsets_and_world_coords(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """期望日志同时给 offset 与 world，避免把车体系偏移读成世界坐标。"""
        scenario = _make_follow_scenario()
        world = _SyncMockWorld([_TOWN_SPAWN])

        with caplog.at_level("INFO", logger="hunter_sim.scene_runner.builtin_scenario"):
            scenario.setup(world)

        line = next(
            record.getMessage()
            for record in caplog.records
            if "Scene expectations" in record.getMessage()
        )
        assert "offset=(18.5,0.0)" in line
        assert "speed=8.0m/s" in line
        assert "world=(392.5,231.4,yaw=90)" in line


class TestDrivingLaneSnap:
    """车辆类参与者落在非行车道时投影到车道中心（否则 TM 无法接管）。"""

    @staticmethod
    def _fake_carla(monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(
            sys.modules,
            "carla",
            types.SimpleNamespace(
                Location=lambda x=0.0, y=0.0, z=0.0: MockLocation(x, y, z),
                LaneType=types.SimpleNamespace(Driving="driving"),
            ),
        )

    def test_off_lane_point_snaps_to_lane_center(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._fake_carla(monkeypatch)
        lane = MockTransform(MockLocation(100.0, 200.0, 0.3), MockRotation(yaw=90.0))
        calls: list[bool] = []

        class _Map:
            @staticmethod
            def get_waypoint(_location, project_to_road=True, lane_type=None):  # noqa: ANN001
                calls.append(project_to_road)
                if not project_to_road:
                    return None  # 原点不在行车道上
                return types.SimpleNamespace(transform=lane)

        world = types.SimpleNamespace(get_map=lambda: _Map())
        scenario = _make_scenario()

        snapped = scenario._snap_to_driving_lane(  # noqa: SLF001
            world, SpawnPoint(x=100.0, y=201.6, z=0.0, yaw_deg=0.0), "lead-1"
        )

        assert (snapped.x, snapped.y) == (100.0, 200.0)
        assert snapped.yaw_deg == pytest.approx(90.0)
        assert calls == [False, True]

    def test_point_already_on_driving_lane_is_left_untouched(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._fake_carla(monkeypatch)

        class _Map:
            @staticmethod
            def get_waypoint(location, project_to_road=True, lane_type=None):  # noqa: ANN001
                return types.SimpleNamespace(
                    transform=MockTransform(MockLocation(location.x, location.y, 0.3))
                )

        world = types.SimpleNamespace(get_map=lambda: _Map())
        scenario = _make_scenario()
        requested = SpawnPoint(x=30.0, y=5.0, z=0.0, yaw_deg=45.0)

        assert scenario._snap_to_driving_lane(world, requested, "car-1") is requested  # noqa: SLF001


class _ConstYawWaypoint:
    """恒定航向的车道点：next() 保持同 yaw（直道）或递增 yaw（弯道）。"""

    def __init__(self, yaw: float, step_yaw: float) -> None:
        self.transform = MockTransform(
            MockLocation(0.0, 0.0, 0.3), MockRotation(yaw=yaw)
        )
        self._yaw = yaw
        self._step_yaw = step_yaw

    def next(self, _distance: float) -> list["_ConstYawWaypoint"]:
        self._yaw += self._step_yaw
        return [_ConstYawWaypoint(self._yaw, self._step_yaw)]


class _RoadMap:
    def __init__(self, step_yaw: float) -> None:
        self._step_yaw = step_yaw

    def get_waypoint(self, _loc: Any, project_to_road: bool = True) -> Any:
        return _ConstYawWaypoint(0.0, self._step_yaw)


class _LaneMap:
    """V3.8.3 车道保持测试地图：next() 返回指定坐标的车道前视点。"""

    def __init__(self, ahead_x: float, ahead_y: float) -> None:
        self._x = ahead_x
        self._y = ahead_y

    def get_waypoint(self, _loc: Any, project_to_road: bool = True) -> Any:
        return self

    def next(self, _distance: float) -> list[Any]:
        return [
            types.SimpleNamespace(
                transform=MockTransform(location=MockLocation(self._x, self._y, 0.3))
            )
        ]


class TestDeterministicEgoDrive:
    """V3.8.0：SIL 直道自车确定性纵向控制（绕开 TM 速度环振荡）。"""

    @staticmethod
    def _ego_scenario(speed: float = 3.0) -> BuiltinScenario:
        return _make_scenario(
            {
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 1.0, "y": 2.0},
                    "autopilot": True,
                    "initial_speed_ms": speed,
                },
                "traffic_participants": [],
            }
        )

    def test_road_is_straight_true_when_heading_constant(self) -> None:
        scenario = self._ego_scenario()
        scenario._ego_spawn = SpawnPoint(x=1.0, y=2.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        world = types.SimpleNamespace(get_map=lambda: _RoadMap(step_yaw=0.0))
        assert scenario._road_is_straight(world) is True  # noqa: SLF001

    def test_road_is_straight_false_when_heading_drifts(self) -> None:
        scenario = self._ego_scenario()
        scenario._ego_spawn = SpawnPoint(x=1.0, y=2.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        # 每步 +3°，4m 步长 10 步内即超过 8° 阈值
        world = types.SimpleNamespace(get_map=lambda: _RoadMap(step_yaw=3.0))
        assert scenario._road_is_straight(world) is False  # noqa: SLF001

    def test_straight_road_switches_ego_to_deterministic_control(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._traffic_manager = MockTrafficManager()  # noqa: SLF001
        ego = MockVehicle()
        ego._autopilot = True  # noqa: SLF001  模拟 spawn 阶段已开 TM
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=1.0, y=2.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        world = types.SimpleNamespace(get_map=lambda: _RoadMap(step_yaw=0.0))

        scenario._configure_ego_motion(world)  # noqa: SLF001

        assert scenario._ego_deterministic is True  # noqa: SLF001
        assert ego._autopilot is False  # noqa: SLF001  TM 已解除
        assert scenario._ego_manual_speed == pytest.approx(3.0)  # noqa: SLF001
        # 未走 TM 期望速度分支
        assert ego.id not in scenario._traffic_manager.desired_speeds  # noqa: SLF001

    def test_env_force_tm_keeps_traffic_manager_on_straight_road(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HUNTER_SIM_EGO_DRIVE", "tm")
        scenario = self._ego_scenario(3.0)
        tm = MockTrafficManager()
        scenario._traffic_manager = tm  # noqa: SLF001
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=1.0, y=2.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        world = types.SimpleNamespace(get_map=lambda: _RoadMap(step_yaw=0.0))

        scenario._configure_ego_motion(world)  # noqa: SLF001

        assert scenario._ego_deterministic is False  # noqa: SLF001
        assert tm.desired_speeds[ego.id] == pytest.approx(3.0)

    def test_curved_road_keeps_traffic_manager(self) -> None:
        scenario = self._ego_scenario(3.0)
        tm = MockTrafficManager()
        scenario._traffic_manager = tm  # noqa: SLF001
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=1.0, y=2.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        world = types.SimpleNamespace(get_map=lambda: _RoadMap(step_yaw=3.0))

        scenario._configure_ego_motion(world)  # noqa: SLF001

        assert scenario._ego_deterministic is False  # noqa: SLF001
        assert tm.desired_speeds[ego.id] == pytest.approx(3.0)

    def test_deterministic_controller_throttle_brake_regions(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001

        # 低于期望：油门 > 巡航前馈、无制动
        ego._velocity = MockVector3D(1.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle > _EGO_SPEED_FEEDFORWARD  # noqa: SLF001
        assert ego._control.brake == pytest.approx(0.0)  # noqa: SLF001

        # 高于期望：零油门、有制动
        ego._velocity = MockVector3D(4.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle == pytest.approx(0.0)  # noqa: SLF001
        assert ego._control.brake > 0.0  # noqa: SLF001

        # 稳态（死区内）：保持巡航前馈油门
        ego._velocity = MockVector3D(3.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle == pytest.approx(_EGO_SPEED_FEEDFORWARD)  # noqa: SLF001
        assert ego._control.brake == pytest.approx(0.0)  # noqa: SLF001

    @staticmethod
    def _fired(action_type: str, **params: Any) -> Any:
        return types.SimpleNamespace(
            event_id="ev-1", action_type=action_type, action_parameters=params
        )

    @staticmethod
    def _hazard(x: float, y: float) -> Any:
        actor = MockActor("walker.pedestrian.0001")
        actor.set_transform(MockTransform(location=MockLocation(x, y, 0.3)))
        return actor

    def test_event_brake_engages_only_in_deterministic_mode(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001

        # 未启用确定性控制：TM 负责避让，不接管
        scenario._apply_scene_event_actions([self._fired("brake")])  # noqa: SLF001
        assert scenario._ego_event_brake_ms is None  # noqa: SLF001

        # 确定性控制下：brake 动作接回自车（默认目标 0=停车）
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._apply_scene_event_actions([self._fired("brake")])  # noqa: SLF001
        assert scenario._ego_event_brake_ms == pytest.approx(0.0)  # noqa: SLF001

    def test_non_brake_action_does_not_engage(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._apply_scene_event_actions([self._fired("change_lane")])  # noqa: SLF001
        assert scenario._ego_event_brake_ms is None  # noqa: SLF001

    def test_event_brake_target_speed_from_parameters(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._apply_scene_event_actions(  # noqa: SLF001
            [self._fired("emergency_stop", target_speed=1.5)]
        )
        assert scenario._ego_event_brake_ms == pytest.approx(1.5)  # noqa: SLF001

    def test_event_brake_controller_decelerates_then_holds(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001  事件已触发制动
        # V3.8.2：制动生效需危险物在自车行驶路径内（前方且横向≤半宽）
        scenario._actors = [self._hazard(10.0, 0.0)]  # noqa: SLF001

        # 尚在以 3 m/s 前进：目标 0 → 零油门、强制动
        ego._velocity = MockVector3D(3.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle == pytest.approx(0.0)  # noqa: SLF001
        assert ego._control.brake > 0.5  # noqa: SLF001

        # 已停稳（死区内）：保持制动而非前馈油门（防止重新推进）
        ego._velocity = MockVector3D(0.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle == pytest.approx(0.0)  # noqa: SLF001
        assert ego._control.brake == pytest.approx(_EGO_BRAKE_HOLD)  # noqa: SLF001

    def test_event_brake_inactive_while_hazard_waits_at_curb(self) -> None:
        """V3.8.2：等待型横穿伏在路缘（横向数米）时不刹停，避免互锁死锁。"""
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001  事件已武装
        scenario._actors = [self._hazard(10.0, 4.5)]  # noqa: SLF001  路缘等待

        assert scenario._ego_event_brake_active() is None  # noqa: SLF001
        # 未进路径：恢复巡航（低于期望给油），而非被刹停
        ego._velocity = MockVector3D(1.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle > _EGO_SPEED_FEEDFORWARD  # noqa: SLF001
        assert ego._control.brake == pytest.approx(0.0)  # noqa: SLF001

    def test_event_brake_active_when_hazard_enters_lane(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001
        scenario._actors = [self._hazard(10.0, 0.0)]  # noqa: SLF001  窜入车道

        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        ego._velocity = MockVector3D(3.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.brake > 0.5  # noqa: SLF001

    def test_event_brake_inactive_for_hazard_behind_ego(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001
        scenario._actors = [self._hazard(-10.0, 0.0)]  # noqa: SLF001  已越过自车
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001

    def test_event_brake_releases_after_hazard_clears_lane(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001
        actor = self._hazard(10.0, 0.0)
        scenario._actors = [actor]  # noqa: SLF001
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        # 横穿完成、离开车道横向半宽 → 解除制动恢复巡航
        actor.set_transform(MockTransform(location=MockLocation(10.0, 6.0, 0.3)))
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001

    @staticmethod
    def _lane_ego() -> Any:
        ego = MockVehicle()
        ego.set_transform(
            MockTransform(MockLocation(0.0, 0.0, 0.3), MockRotation(yaw=0.0))
        )
        return ego

    def test_lane_keep_steer_turns_toward_left_curve(self) -> None:
        """V3.8.3：前视点偏左 → 正转向（向左过弯），不再固定 0 转向冲出路外。"""
        scenario = self._ego_scenario(3.0)
        scenario._ego = self._lane_ego()  # noqa: SLF001
        scenario._world = types.SimpleNamespace(  # noqa: SLF001
            get_map=lambda: _LaneMap(10.0, 2.0)
        )
        steer = scenario._compute_lane_keep_steer()  # noqa: SLF001
        assert steer > 0.0
        assert -1.0 <= steer <= 1.0

    def test_lane_keep_steer_turns_toward_right_curve(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = self._lane_ego()  # noqa: SLF001
        scenario._world = types.SimpleNamespace(  # noqa: SLF001
            get_map=lambda: _LaneMap(10.0, -2.0)
        )
        assert scenario._compute_lane_keep_steer() < 0.0  # noqa: SLF001

    def test_lane_keep_steer_zero_on_straight(self) -> None:
        scenario = self._ego_scenario(3.0)
        scenario._ego = self._lane_ego()  # noqa: SLF001
        scenario._world = types.SimpleNamespace(  # noqa: SLF001
            get_map=lambda: _LaneMap(10.0, 0.0)
        )
        assert scenario._compute_lane_keep_steer() == pytest.approx(0.0)  # noqa: SLF001

    def test_lane_keep_steer_falls_back_without_map(self) -> None:
        """无世界/地图接口时退回初始转向（向后兼容 Mock/旧客户端）。"""
        scenario = self._ego_scenario(3.0)
        scenario._ego = self._lane_ego()  # noqa: SLF001
        scenario._ego_initial_steer = 0.2  # noqa: SLF001
        scenario._world = None  # noqa: SLF001
        assert scenario._compute_lane_keep_steer() == pytest.approx(0.2)  # noqa: SLF001

    def test_deterministic_control_applies_lane_keep_steer(self) -> None:
        """V3.8.3：确定性模式下控制指令的 steer 来自车道保持而非固定初始值。"""
        scenario = self._ego_scenario(3.0)
        ego = self._lane_ego()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._world = types.SimpleNamespace(  # noqa: SLF001
            get_map=lambda: _LaneMap(10.0, 2.0)
        )
        ego._velocity = MockVector3D(1.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.1)  # noqa: SLF001  达到重算间隔
        assert ego._control.steer > 0.0  # noqa: SLF001

    def test_non_deterministic_control_keeps_initial_steer(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = self._lane_ego()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._ego_initial_steer = 0.0  # noqa: SLF001
        scenario._world = types.SimpleNamespace(  # noqa: SLF001
            get_map=lambda: _LaneMap(10.0, 2.0)
        )
        ego._velocity = MockVector3D(1.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.1)  # noqa: SLF001
        assert ego._control.steer == pytest.approx(0.0)  # noqa: SLF001


class TestV3810EventBrakeMaxHold:
    """V3.8.10：事件制动最长保持兜底，打破「刹停自车楔住脚本化横穿→整场冻结」。"""

    @staticmethod
    def _scenario() -> BuiltinScenario:
        scenario = _make_scenario(
            {
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                    "autopilot": True,
                    "initial_speed_ms": 3.0,
                },
                "traffic_participants": [],
            }
        )
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001
        return scenario

    @staticmethod
    def _hazard(x: float, y: float) -> Any:
        actor = MockActor("walker.pedestrian.0001")
        actor.set_transform(MockTransform(location=MockLocation(x, y, 0.3)))
        return actor

    def test_hold_within_limit_keeps_braking(self) -> None:
        scenario = self._scenario()
        scenario._actors = [self._hazard(10.0, 0.0)]  # noqa: SLF001
        scenario._elapsed = 100.0
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        assert scenario._ego_event_brake_since_s == pytest.approx(100.0)  # noqa: SLF001
        scenario._elapsed = 100.0 + _EGO_EVENT_BRAKE_MAX_HOLD_S_DEFAULT - 1.0
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        assert scenario._ego_event_brake_hold_expired is False  # noqa: SLF001

    def test_hold_timeout_forces_release_and_latches_expired(self) -> None:
        scenario = self._scenario()
        scenario._actors = [self._hazard(10.0, 0.0)]  # noqa: SLF001
        scenario._elapsed = 100.0
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        scenario._elapsed = 100.0 + _EGO_EVENT_BRAKE_MAX_HOLD_S_DEFAULT + 0.1
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001
        assert scenario._ego_event_brake_hold_expired is True  # noqa: SLF001
        assert scenario._ego_brake_latched is False  # noqa: SLF001
        # 过期后即使危险物仍在路径内也不再回检
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001

    def test_hazard_clearing_resets_hold_timer(self) -> None:
        scenario = self._scenario()
        actor = self._hazard(10.0, 0.0)
        scenario._actors = [actor]  # noqa: SLF001
        scenario._elapsed = 100.0
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        # 危险物离开路径 → 复位计时（未过期）
        actor.set_transform(MockTransform(location=MockLocation(10.0, 6.0, 0.3)))
        scenario._elapsed = 110.0
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001
        assert scenario._ego_event_brake_since_s is None  # noqa: SLF001
        assert scenario._ego_event_brake_hold_expired is False  # noqa: SLF001
        # 重新进入路径 → 从头计时，旧时长不累计
        actor.set_transform(MockTransform(location=MockLocation(10.0, 0.0, 0.3)))
        scenario._elapsed = 112.0
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        assert scenario._ego_event_brake_since_s == pytest.approx(112.0)  # noqa: SLF001

    def test_rearm_resets_expired_flag(self) -> None:
        scenario = self._scenario()
        scenario._ego_event_brake_hold_expired = True  # noqa: SLF001
        scenario._ego_event_brake_since_s = 50.0  # noqa: SLF001
        fired = types.SimpleNamespace(
            event_id="ev-2", action_type="brake", action_parameters={}
        )
        scenario._apply_scene_event_actions([fired])  # noqa: SLF001
        assert scenario._ego_event_brake_hold_expired is False  # noqa: SLF001
        assert scenario._ego_event_brake_since_s is None  # noqa: SLF001

    def test_env_zero_disables_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HUNTER_SIM_EGO_EVENT_BRAKE_MAX_HOLD_S", "0")
        scenario = self._scenario()
        scenario._actors = [self._hazard(10.0, 0.0)]  # noqa: SLF001
        scenario._elapsed = 100.0
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        scenario._elapsed = 1000.0  # 远超默认阈值，但兜底已关闭
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        assert scenario._ego_event_brake_hold_expired is False  # noqa: SLF001


class TestV384SmoothingHysteresisAndMetrics:
    """V3.8.4：控制低通（画面抖动）、制动滞回（近距擦碰）、行人速度/最小车距上报。"""

    @staticmethod
    def _ego_scenario(speed: float = 3.0) -> BuiltinScenario:
        return _make_scenario(
            {
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 1.0, "y": 2.0},
                    "autopilot": True,
                    "initial_speed_ms": speed,
                },
                "traffic_participants": [],
            }
        )

    @staticmethod
    def _hazard(x: float, y: float) -> Any:
        actor = MockActor("walker.pedestrian.0001")
        actor.set_transform(MockTransform(location=MockLocation(x, y, 0.3)))
        return actor

    def _brake_scenario(self) -> BuiltinScenario:
        scenario = self._ego_scenario(3.0)
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001
        return scenario

    def test_brake_hysteresis_holds_between_engage_and_release(self) -> None:
        scenario = self._brake_scenario()
        actor = self._hazard(10.0, 2.5)  # 介于进入 2.0 与释放 3.0 之间
        scenario._actors = [actor]  # noqa: SLF001
        # 未锁存：2.5 > 进入半宽 → 不制动
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001
        # 窜入车道 → 锁存制动
        actor.set_transform(MockTransform(location=MockLocation(10.0, 0.0, 0.3)))
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        # 回到 2.5（>进入但<释放）：锁存保持制动，不抖振
        actor.set_transform(MockTransform(location=MockLocation(10.0, 2.5, 0.3)))
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        # 横向越过释放半宽 → 解锁恢复巡航
        actor.set_transform(MockTransform(location=MockLocation(10.0, 3.5, 0.3)))
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001

    def test_brake_hysteresis_releases_when_hazard_behind(self) -> None:
        scenario = self._brake_scenario()
        actor = self._hazard(10.0, 0.0)
        scenario._actors = [actor]  # noqa: SLF001
        assert scenario._ego_event_brake_active() == pytest.approx(0.0)  # noqa: SLF001
        actor.set_transform(MockTransform(location=MockLocation(-5.0, 0.0, 0.3)))
        assert scenario._ego_event_brake_active() is None  # noqa: SLF001

    def test_deterministic_control_lowpass_smooths_throttle(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        ego._velocity = MockVector3D(3.0, 0.0, 0.0)  # noqa: SLF001  稳态死区→前馈油门
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        # 首 tick 低通从 0 起步：输出 = alpha × 前馈，而非阶跃到前馈
        assert ego._control.throttle == pytest.approx(  # noqa: SLF001
            _EGO_CTRL_EMA_ALPHA * _EGO_SPEED_FEEDFORWARD
        )
        # 多 tick 后收敛到前馈（稳态不衰减）
        for _ in range(60):
            scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle == pytest.approx(  # noqa: SLF001
            _EGO_SPEED_FEEDFORWARD, abs=1e-3
        )

    def test_non_deterministic_control_not_smoothed(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        ego._velocity = MockVector3D(3.0, 0.0, 0.0)  # noqa: SLF001
        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        assert ego._control.throttle == pytest.approx(  # noqa: SLF001
            _EGO_SPEED_FEEDFORWARD
        )

    def test_scripted_walker_speed_reported_while_dashing(self) -> None:
        from hunter_sim.scene_runner.builtin_scenario import _ScriptedWalker

        scenario = self._ego_scenario(3.0)
        actor = MockActor("walker.pedestrian.0001")
        walker = _ScriptedWalker(
            actor=actor,
            destination=(0.0, 20.0, 0.3),
            speed_ms=4.0,
            carla_module=types.SimpleNamespace(),
            spawn=SpawnPoint(x=0.0, y=0.0, z=0.3, yaw_deg=90.0),
            mode="dash",
            waiting=False,
            dash_speed_ms=4.5,
        )
        scenario._scripted_walkers.append(walker)  # noqa: SLF001
        assert scenario._participant_speed_ms(actor) == pytest.approx(4.5)  # noqa: SLF001
        walker.waiting = True
        assert scenario._participant_speed_ms(actor) == pytest.approx(0.0)  # noqa: SLF001
        walker.waiting = False
        walker.done = True
        assert scenario._participant_speed_ms(actor) == pytest.approx(0.0)  # noqa: SLF001

    def test_min_distance_samples_recorded(self) -> None:
        scenario = self._ego_scenario(3.0)
        ego = MockVehicle()
        ego.set_transform(MockTransform(location=MockLocation(100.0, 100.0, 0.3)))
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=100.0, y=100.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._actors = [self._hazard(110.0, 100.0)]  # noqa: SLF001
        scenario._trigger_metrics(None, 1.0, 0.02)  # noqa: SLF001
        assert scenario.min_distance_samples == [pytest.approx(10.0)]


class TestV385TmTeardownFollowingAndSpeedChange:
    """V3.8.5：TM 托管收尾先释放、跟车不误报卡滞、speed_change 动作生效。"""

    @staticmethod
    def _scenario(speed: float = 15.0) -> BuiltinScenario:
        return _make_scenario(
            {
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 100.0, "y": 100.0},
                    "autopilot": True,
                    "initial_speed_ms": speed,
                },
                "traffic_participants": [],
            }
        )

    def test_cleanup_releases_tm_before_destroy(self) -> None:
        scenario = self._scenario()
        calls: list[str] = []

        def _actor(aid: int) -> Any:
            a = mock.Mock()
            a.id = aid
            a.set_autopilot.side_effect = lambda on: calls.append(f"autopilot{aid}={on}")
            a.destroy.side_effect = lambda: calls.append(f"destroy{aid}")
            return a

        ego = _actor(1)
        lead = _actor(2)
        scenario._ego = ego  # noqa: SLF001
        scenario._actors = [lead]  # noqa: SLF001
        scenario._tm_managed = [(lead, 4.0)]  # noqa: SLF001
        scenario.cleanup(object())
        assert calls.index("autopilot1=False") < calls.index("destroy1")
        assert calls.index("autopilot2=False") < calls.index("destroy2")
        assert scenario._tm_managed == []  # noqa: SLF001

    def _following_scenario(self, with_lead: bool) -> BuiltinScenario:
        scenario = self._scenario(15.0)
        ego = MockVehicle()
        ego._velocity = MockVector3D(x=4.0, y=0.0, z=0.0)  # noqa: SLF001
        ego.set_transform(
            MockTransform(location=MockLocation(100.0, 100.0, 0.3), rotation=MockRotation(yaw=0.0))
        )
        ego.apply_control(types.SimpleNamespace(throttle=0.2, brake=0.0))
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_spawn = SpawnPoint(x=100.0, y=100.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._elapsed = 20.0  # noqa: SLF001
        scenario._slow_since_s = 1.0  # noqa: SLF001  # 已低速 19s，首调即应告警
        if with_lead:
            lead = MockVehicle()
            lead._velocity = MockVector3D(x=4.0, y=0.0, z=0.0)  # noqa: SLF001
            lead.set_transform(
                MockTransform(location=MockLocation(110.0, 100.0, 0.3), rotation=MockRotation(yaw=0.0))
            )
            scenario._actors = [lead]  # noqa: SLF001
            scenario._actor_by_participant = {"cyclist-1": lead}  # noqa: SLF001
            scenario._tm_managed = [(lead, 4.0)]  # noqa: SLF001
        return scenario

    def test_stuck_warning_suppressed_when_tm_following(self, caplog) -> None:
        scenario = self._following_scenario(with_lead=True)
        with caplog.at_level(logging.WARNING):
            scenario._warn_ego_speed_stuck()  # noqa: SLF001
        assert "ego_speed_stuck" not in caplog.text

    def test_stuck_warning_fires_without_lead(self, caplog) -> None:
        scenario = self._following_scenario(with_lead=False)
        with caplog.at_level(logging.WARNING):
            scenario._warn_ego_speed_stuck()  # noqa: SLF001
        assert "ego_speed_stuck" in caplog.text

    def test_speed_change_tm_sets_desired_speed(self) -> None:
        scenario = self._scenario()
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._ego = mock.Mock()  # noqa: SLF001
        definition = types.SimpleNamespace(
            event_id="ev-1", action_type="speed_change",
            action_parameters={"speed": 2.0},
        )
        scenario._apply_scene_event_actions([definition])  # noqa: SLF001
        scenario._ego.set_desired_speed.assert_called_once_with(2.0)

    def test_speed_change_deterministic_sets_manual_speed(self) -> None:
        scenario = self._scenario()
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        definition = types.SimpleNamespace(
            event_id="ev-1", action_type="custom_speed_change",
            action_parameters={"target_speed": 2.0},
        )
        scenario._apply_scene_event_actions([definition])  # noqa: SLF001
        assert scenario._ego_manual_speed == 2.0  # noqa: SLF001

    def test_speed_change_missing_param_ignored(self, caplog) -> None:
        scenario = self._scenario()
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        definition = types.SimpleNamespace(
            event_id="ev-1", action_type="speed_change", action_parameters={},
        )
        with caplog.at_level(logging.WARNING):
            scenario._apply_scene_event_actions([definition])  # noqa: SLF001
        assert scenario._ego_manual_speed == 3.0  # noqa: SLF001
        assert "speed_change_unsupported" in caplog.text


class TestV386IntersectionBranchSampleRetentionAndWedgeGuard:
    """V3.8.6：路口直行优先、cleanup 保留最小车距采样、物理卡滞停油保护。"""

    @staticmethod
    def _scenario() -> BuiltinScenario:
        return _make_scenario(
            {
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                    "autopilot": True,
                    "initial_speed_ms": 3.0,
                },
                "traffic_participants": [],
            }
        )

    def test_cleanup_retains_min_distance_samples(self) -> None:
        scenario = self._scenario()
        scenario.min_distance_samples = [0.788, 5.0]  # noqa: SLF001
        scenario.cleanup(object())
        # 评估在 cleanup 之后读采样，清空会导致 inf→假通过
        assert scenario.min_distance_samples == [0.788, 5.0]  # noqa: SLF001

    def test_lane_keep_prefers_straight_branch_at_intersection(self) -> None:
        scenario = self._scenario()
        ego = mock.Mock()
        ego.get_transform.return_value = types.SimpleNamespace(
            location=types.SimpleNamespace(x=0.0, y=0.0, z=0.0),
            rotation=types.SimpleNamespace(yaw=0.0),
        )
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_initial_steer = 0.0  # noqa: SLF001

        def _wp(x: float, y: float) -> Any:
            return types.SimpleNamespace(
                transform=types.SimpleNamespace(location=types.SimpleNamespace(x=x, y=y))
            )

        left = _wp(10.0, 10.0)  # 左转分支（bearing 45°）
        straight = _wp(10.0, 0.0)  # 直行分支（bearing 0°）
        waypoint = mock.Mock()
        waypoint.next.return_value = [left, straight]  # ahead[0] 为左转
        carla_map = mock.Mock()
        carla_map.get_waypoint.return_value = waypoint
        world = mock.Mock()
        world.get_map.return_value = carla_map
        scenario._world = world  # noqa: SLF001
        fake_carla = types.SimpleNamespace(
            Location=lambda x, y, z: types.SimpleNamespace(x=x, y=y, z=z)
        )
        with mock.patch.dict(sys.modules, {"carla": fake_carla}):
            steer = scenario._compute_lane_keep_steer()  # noqa: SLF001
        # 应选直行分支→转向近 0，而非被左转分支甩出去
        assert abs(steer) < 0.1

    def test_physical_wedge_guard_stops_throttle(self) -> None:
        scenario = self._scenario()
        ego = mock.Mock()
        ego.get_velocity.return_value = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
        ego.get_transform.return_value = types.SimpleNamespace(
            location=types.SimpleNamespace(x=0.0, y=0.0, z=0.0),
            rotation=types.SimpleNamespace(yaw=0.0),
        )
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._elapsed = 10.0  # noqa: SLF001
        with mock.patch.object(scenario, "_apply_vehicle_control") as ctl:
            scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001  # 计时起点
            scenario._elapsed = 14.0  # noqa: SLF001  # 持续 4s > 3s
            scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        kwargs = ctl.call_args.kwargs
        assert kwargs["throttle"] == 0.0
        assert kwargs["brake"] == pytest.approx(_EGO_BRAKE_HOLD)


class TestV388StuckProbeRecovery:
    """V3.8.8：卡滞 latch 周期探测恢复，修复自锁死锁。

    V3.8.6 的复位条件「throttle≤0.5 或 current≥0.1」被 latch 自身施加的制动阻断：
    P 控制器恒重算出 throttle=1.0、制动使 current 恒 0 → 永不复位（实机 SCN-2085
    动物已离开路径仍冻结 214s）。改为：探测间隔到期释放制动给油试探，
    速度达阈值解除并复位；事件制动在路径时禁止探测；真楔住时探测窗口到期回锁。
    """

    @staticmethod
    def _scenario() -> BuiltinScenario:
        scenario = TestV386IntersectionBranchSampleRetentionAndWedgeGuard._scenario()
        ego = mock.Mock()
        ego.get_velocity.return_value = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)
        ego.get_transform.return_value = types.SimpleNamespace(
            location=types.SimpleNamespace(x=0.0, y=0.0, z=0.0),
            rotation=types.SimpleNamespace(yaw=0.0),
        )
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001  避开 EMA 低通
        scenario._ego_manual_speed = 3.0  # noqa: SLF001
        scenario._actors = []  # noqa: SLF001  无危险物→事件制动不拦截探测
        return scenario

    @staticmethod
    def _drive(
        scenario: BuiltinScenario, timeline: list[tuple[float, float]]
    ) -> dict[str, float]:
        """按 (elapsed, forward_speed) 序列逐 tick 驱动，返回末 tick 控制量。"""
        ego = scenario._ego  # noqa: SLF001
        with mock.patch.object(scenario, "_apply_vehicle_control") as ctl:
            for elapsed, speed in timeline:
                scenario._elapsed = elapsed  # noqa: SLF001
                ego.get_velocity.return_value = types.SimpleNamespace(
                    x=speed, y=0.0, z=0.0
                )
                scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        return dict(ctl.call_args.kwargs)

    def test_probe_recovers_and_clears_latch(self, caplog) -> None:
        """latch 后到期探测给油；速度恢复→落 recovered 痕并复位状态机。"""
        scenario = self._scenario()
        with caplog.at_level(logging.INFO):
            kwargs = self._drive(
                scenario,
                [
                    (10.0, 0.0),  # 计时起点
                    (14.0, 0.0),  # 持续 4s>3s → latch
                    (19.0, 0.0),  # 探测间隔到期 → 释放制动给油
                    (19.5, 0.5),  # 探测窗口内速度达阈值 → 解除
                ],
            )
        assert kwargs["throttle"] == pytest.approx(1.0)  # 解除后本 tick 即恢复常规 P 输出
        assert kwargs["brake"] == pytest.approx(0.0)
        assert "ego_physical_stuck:" in caplog.text
        assert "ego_physical_stuck_probe" in caplog.text
        assert "ego_physical_stuck_recovered" in caplog.text
        assert scenario._ego_phys_stuck_warned is False  # noqa: SLF001
        assert scenario._ego_phys_stuck_since_s == 0.0  # noqa: SLF001
        assert scenario._ego_phys_stuck_latched_at_s == 0.0  # noqa: SLF001

    def test_true_wedge_relocks_after_probe_window(self) -> None:
        """真楔住（物理上不动）：探测窗口到期回锁，下个间隔再探。"""
        scenario = self._scenario()
        kwargs = self._drive(
            scenario,
            [
                (10.0, 0.0),
                (14.0, 0.0),  # latch
                (19.0, 0.0),  # 起探：给油
                (19.5, 0.0),  # 窗口内仍不动，继续探测给油
                (20.1, 0.0),  # 窗口到期（>19+1.0）回锁：停油+制动
            ],
        )
        assert kwargs["throttle"] == 0.0
        assert kwargs["brake"] == pytest.approx(_EGO_BRAKE_HOLD)
        assert scenario._ego_phys_stuck_warned is True  # noqa: SLF001
        # 下一轮探测时刻已在起探时一次性排定（窗口截止 + 间隔），回锁不重排
        assert scenario._ego_phys_stuck_next_probe_at_s == pytest.approx(  # noqa: SLF001
            20.0 + _EGO_PHYS_STUCK_PROBE_INTERVAL_S
        )
        # 到下个探测时刻仍不动 → 再次释放制动
        kwargs = self._drive(scenario, [(25.2, 0.0)])
        assert kwargs["throttle"] == pytest.approx(_EGO_PHYS_STUCK_PROBE_THROTTLE)

    def test_no_probe_while_event_brake_in_path(self) -> None:
        """危险物仍在行驶路径（事件制动生效）时绝不探测，避免冲撞。"""
        scenario = self._scenario()
        hazard = mock.Mock()
        hazard.get_transform.return_value = types.SimpleNamespace(
            location=types.SimpleNamespace(x=5.0, y=0.0, z=0.0),
            rotation=types.SimpleNamespace(yaw=0.0),
        )
        scenario._actors = [hazard]  # noqa: SLF001  在路径内→制动保持
        scenario._ego_event_brake_ms = 0.0  # noqa: SLF001  武装事件制动（brake 动作默认停驶）
        kwargs = self._drive(
            scenario,
            [
                (10.0, 0.0),
                (14.0, 0.0),  # latch
                (20.0, 0.0),  # 已到探测时刻，但危险物在路径 → 不探测
            ],
        )
        assert kwargs["throttle"] == 0.0
        assert kwargs["brake"] == pytest.approx(_EGO_BRAKE_HOLD)
        assert scenario._ego_phys_stuck_probe_until_s == 0.0  # noqa: SLF001


class TestV387ParticipantLabelAndActionSemantics:
    """V3.8.7：参与者面板回显平台行为标签 + action_semantics 标记消费。

    待办 1：participant_states 写行补 source_behavior_type（映射层已保留
    sudden_cross，只差上报/展示链路）；待办 2：expectation_only = 事件动作
    是评估基线而非指令，按标记分支留痕，当前行为不变。
    """

    @staticmethod
    def _sudden_cross_scenario(**config_overrides: Any) -> BuiltinScenario:
        return _make_scenario(
            {
                "spawn_semantics": "relative_to_ego",
                "ego_vehicle": {
                    "vehicle_blueprint": "hunter_se",
                    "spawn_point": {"x": 0.0, "y": 0.0},
                    "autopilot": False,
                },
                "traffic_participants": [
                    {
                        "participant_id": "animal-1",
                        "actor_type": "walker",
                        "blueprint": "walker.pedestrian.0001",
                        "spawn_point": {"x": 12.0, "y": -4.5},
                        "behavior": "pedestrian_cross",
                        "source_behavior_type": "sudden_cross",
                    }
                ],
                **config_overrides,
            }
        )

    def test_participant_states_echo_platform_behavior_label(self) -> None:
        """面板行为标签回显平台原值 sudden_cross，内部执行行为保持不变。"""
        scenario = self._sudden_cross_scenario()
        scenario.setup(MockWorld())

        state = scenario.participant_states()[0]
        assert state["behavior"] == "pedestrian_cross"
        assert state["source_behavior_type"] == "sudden_cross"

    def test_participant_states_legacy_payload_label_empty(self) -> None:
        """旧载荷无平台行为标签时字段为空串（面板退回内部行为）。"""
        scenario = _make_scenario()
        scenario.setup(MockWorld())

        states = scenario.participant_states()
        assert states
        assert all(state["source_behavior_type"] == "" for state in states)

    def test_setup_logs_expectation_only_semantics(self, caplog) -> None:
        scenario = self._sudden_cross_scenario(action_semantics="expectation_only")
        with caplog.at_level(logging.INFO):
            scenario.setup(MockWorld())
        assert "Scene action semantics: expectation_only" in caplog.text

    def test_setup_logs_undeclared_semantics(self, caplog) -> None:
        scenario = self._sudden_cross_scenario()
        with caplog.at_level(logging.INFO):
            scenario.setup(MockWorld())
        assert "Scene action semantics: 未声明" in caplog.text

    def test_expectation_only_brake_leaves_trace_and_keeps_behavior(self, caplog) -> None:
        """expectation_only 分支落期望基线留痕；确定性控制制动接管行为不变。"""
        scenario = self._sudden_cross_scenario(action_semantics="expectation_only")
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        fired = types.SimpleNamespace(
            event_id="ev-1", action_type="brake", action_parameters={}
        )

        with caplog.at_level(logging.INFO):
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001

        assert "scene_event_action expectation_baseline" in caplog.text
        assert "semantics=expectation_only" in caplog.text
        # 行为不变：brake 仍按 V3.8.2 口径武装制动目标（默认 0=停车）
        assert scenario._ego_event_brake_ms == pytest.approx(0.0)  # noqa: SLF001

    def test_without_marker_no_baseline_trace_but_brake_still_engages(self, caplog) -> None:
        """旧平台未声明标记：不留期望基线痕，接管行为维持历史口径。"""
        scenario = self._sudden_cross_scenario()
        scenario._ego = MockVehicle()  # noqa: SLF001
        scenario._ego_deterministic = True  # noqa: SLF001
        fired = types.SimpleNamespace(
            event_id="ev-1", action_type="brake", action_parameters={}
        )

        with caplog.at_level(logging.INFO):
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001

        assert "expectation_baseline" not in caplog.text
        assert scenario._ego_event_brake_ms == pytest.approx(0.0)  # noqa: SLF001
