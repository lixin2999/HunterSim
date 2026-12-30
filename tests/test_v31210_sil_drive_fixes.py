"""V3.12.10 真 SIL 现场复测（2026-12-25 四条反馈）专项单测。

覆盖本轮两处仿真侧修复：

- 纵向速度环改 PI 伺服（``_edge_twist_to_control``）：
  · 闭环收敛：一阶车辆 plant（不同油门/刹车/阻力增益、0.02/0.04s 控制周期）下
    速度收敛到指令值、稳态不再出现周期性刹车脉冲（消除旧「纯 P + 死区」在低阻
    工况下「加速→猛刹→再加速」的自激极限环；现场 trace cmd 恒 1.00 时
    v_fwd 在 0.26~1.20 间摆动）；
  · 积分限幅 ``[-ff, I_MAX]`` 与抗饱和（油门顶满/刹车顶满时停积）；
  · 零指令/换挡/看门狗 stale 时积分清零；
  · 目标阶跃（1.0→0.5→0.0→1.0）与外部掉速扰动后能恢复稳定跟踪。
- SIL 航点按场景时长自适应覆盖（``_sil_waypoint_plan`` /
  ``_generate_lane_waypoints``）：
  · 路线覆盖 ≈ duration × 1.0 × 覆盖比例（V3.12.13 起比例 1.0、节奏系数恢复 1.0，
    见 ``test_v31211_sil_waypoint_pace.py``），点数 clamp 到 [8, 32]
    （契约 maxItems=32），步长限制在 [2, 16] m；
  · V3.12.13 起物理时间与场景时钟 1:1 对齐后恢复 1× 规划：218s 场景产出
    28 点×7.79m ≈ 218m（V3.12.11 曾按 frame/tick≈2 乘 2.0 产出 436m；旧 16×4m=64m
    使车 sim≈64s 抵达末点后车端
    ``cruise_completed`` 停发非零速 → 行人穿过后一直停在原地）。

用桩件隔离 CARLA/Kafka，不启动线程。
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Callable, Optional

import pytest

from hunter_sim.scene_runner.builtin_scenario import (
    SIL_WAYPOINT_MIN_GAP_M,
    _EDGE_DEFAULT_DT_S,
    _EDGE_SPEED_I_MAX,
    _EDGE_SPEED_KI,
    _EDGE_SPEED_KP,
    _EGO_BRAKE_GAIN,
    _EGO_BRAKE_HOLD,
    _EGO_SPEED_DEADBAND,
    _EGO_SPEED_FEEDFORWARD,
    _SIL_WAYPOINT_COUNT,
    _SIL_WAYPOINT_MAX_COUNT,
    _SIL_WAYPOINT_MAX_STEP_M,
    _SIL_WAYPOINT_MIN_COUNT,
    _SIL_WAYPOINT_MIN_GAP_M,
    _SIL_WAYPOINT_STEP_M,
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
    *,
    duration_seconds: float = 30.0,
    control_driver: Any = None,
    edge_link_waypoints_sink: Any = None,
) -> BuiltinScenario:
    config = SceneConfig(
        scene_id="scene-v31210",
        map_id="Town06",
        duration_seconds=duration_seconds,
        ego_vehicle={
            "vehicle_blueprint": "hunter_se",
            "spawn_point": {"x": 0.0, "y": 0.0},
            "autopilot": False,
        },
        traffic_participants=[],
    )
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        control_driver=control_driver,
        edge_link_waypoints_sink=edge_link_waypoints_sink,
    )


def _ego(speed: float = 0.0) -> MockVehicle:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=0.0)
    )
    return ego


def _attached(scenario: BuiltinScenario, ego: MockVehicle) -> BuiltinScenario:
    scenario._ego = ego  # noqa: SLF001
    scenario._ego_spawn = SpawnPoint(x=0.0, y=0.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
    return scenario


def _cmd(linear_x: float, *, stale: bool = False) -> Any:
    return SimpleNamespace(
        linear_x=linear_x, angular_z=0.0, stale=stale, fatal=False, reason=""
    )


def _simulate(
    target_fn: Callable[[float], float],
    *,
    accel_per_throttle: float,
    decel_per_brake: float,
    drag_per_ms: float,
    dt: float,
    duration_s: float,
    disturb_fn: Optional[Callable[[float, float], float]] = None,
) -> list[tuple[float, float, float, float, float]]:
    """驱动真实 ``_apply_edge_control``（含 EMA/反馈低通）+ 一阶车辆 plant。"""
    state = {"target": 0.0}

    def driver(_dt: float) -> Any:
        return _cmd(state["target"])

    scenario = _attached(_make_scenario(control_driver=driver), _ego(speed=0.0))
    ego = scenario._ego  # noqa: SLF001
    assert ego is not None
    v = 0.0
    trace: list[tuple[float, float, float, float, float]] = []
    steps = int(round(duration_s / dt))
    for i in range(steps):
        t = i * dt
        state["target"] = float(target_fn(t))
        scenario._apply_edge_control(dt)  # noqa: SLF001
        thr = scenario._ego_ctrl_throttle  # noqa: SLF001
        brk = scenario._ego_ctrl_brake  # noqa: SLF001
        dv = (accel_per_throttle * thr - decel_per_brake * brk - drag_per_ms * v) * dt
        v = max(0.0, v + dv)
        if disturb_fn is not None:
            v = disturb_fn(t, v)
        ego._velocity = MockVector3D(v, 0.0, 0.0)  # noqa: SLF001
        trace.append(
            (t, v, thr, brk, scenario._edge_speed_integral)
        )  # noqa: SLF001
    return trace


class TestPiSpeedServoClosedLoop:
    @pytest.mark.parametrize(
        ("accel_t", "decel_b", "drag", "dt"),
        [
            (3.0, 12.0, 0.05, 0.02),   # 典型车：油门 3 m/s²/单位、刹车 12、阻力线性
            (3.0, 20.0, 0.005, 0.02),  # 近零阻力（现场 trace 特征：ff 在 1m/s 仍加速）
            (4.0, 25.0, 0.08, 0.04),   # 现场 frame/tick=2（物理 dt 翻倍）+ 强刹车
        ],
    )
    def test_closed_loop_converges_without_limit_cycle(
        self, accel_t: float, decel_b: float, drag: float, dt: float
    ) -> None:
        """旧极限环（v 在 0.26~1.20 摆动）在本组 plant 下必须收敛到 1.0±0.15。"""
        trace = _simulate(
            lambda _t: 1.0,
            accel_per_throttle=accel_t,
            decel_per_brake=decel_b,
            drag_per_ms=drag,
            dt=dt,
            duration_s=40.0,
        )
        tail = [x for x in trace if x[0] >= trace[-1][0] - 15.0]
        v_tail = [x[1] for x in tail]
        assert min(v_tail) > 0.85, f"稳态欠速：{min(v_tail):.3f}"
        assert max(v_tail) < 1.15, f"稳态超速：{max(v_tail):.3f}"
        # 稳态不应再有周期性刹车脉冲（旧实现反复「猛刹→猛加速」）
        brake_ticks = sum(1 for x in tail if x[3] > 0.01)
        assert brake_ticks == 0, f"稳态刹车脉冲 {brake_ticks} 拍"
        # 逐拍速度变化平滑（无 bang-bang 骤变）
        max_dv = max(
            abs(trace[i][1] - trace[i - 1][1]) for i in range(1, len(trace))
        )
        assert max_dv < 0.2
        # 积分学到真实稳态油门（明显低于前馈 0.12），证明 I 项在起作用
        assert trace[-1][4] < -0.05
        assert trace[-1][2] < _EGO_SPEED_FEEDFORWARD

    def test_target_step_and_velocity_drop_recover(self) -> None:
        """目标 1.0→0.5→0.0→1.0 阶跃与外部掉速（0.2m/s）扰动后均恢复跟踪。"""

        def target_fn(t: float) -> float:
            if 16.0 <= t < 24.0:
                return 0.5
            if 24.0 <= t < 27.0:
                return 0.0
            return 1.0

        def disturb(t: float, v: float) -> float:
            if 32.0 <= t < 32.06:
                return 0.2
            return v

        trace = _simulate(
            target_fn,
            accel_per_throttle=3.0,
            decel_per_brake=12.0,
            drag_per_ms=0.05,
            dt=0.02,
            duration_s=42.0,
            disturb_fn=disturb,
        )

        def seg_value(t_from: float, t_to: float) -> float:
            seg = [x for x in trace if t_from <= x[0] < t_to]
            return seg[-1][1]

        assert seg_value(14.0, 16.0) == pytest.approx(1.0, abs=0.1)
        assert seg_value(22.0, 24.0) == pytest.approx(0.5, abs=0.1)
        assert seg_value(26.5, 27.0) == pytest.approx(0.0, abs=0.05)
        assert seg_value(40.0, 42.0) == pytest.approx(1.0, abs=0.1)


class TestPiSpeedServoIntegral:
    def test_steady_state_keeps_feedforward(self) -> None:
        """error=0 且 I=0 时仍精确输出巡航前馈（对齐 V3.9.0 既有语义）。"""
        scenario = _make_scenario()
        throttle, brake, _ = scenario._edge_twist_to_control(3.0, 0.0, 3.0)  # noqa: SLF001
        assert throttle == pytest.approx(_EGO_SPEED_FEEDFORWARD)
        assert brake == pytest.approx(0.0)

    def test_integral_accumulates_and_stops_when_throttle_saturated(self) -> None:
        """持续欠速：积分上积直到油门顶满后停积（抗饱和），不得越过 I_MAX。"""
        scenario = _make_scenario()
        for _ in range(500):
            throttle, brake, _ = scenario._edge_twist_to_control(2.0, 0.0, 1.0)  # noqa: SLF001
            assert scenario._edge_speed_integral <= _EDGE_SPEED_I_MAX + 1e-9  # noqa: SLF001
            assert brake == pytest.approx(0.0)
        assert throttle == pytest.approx(1.0)
        # 饱和后继续调用，积分不再上涨（drive>=1 停积）
        before = scenario._edge_speed_integral  # noqa: SLF001
        scenario._edge_twist_to_control(2.0, 0.0, 1.0)  # noqa: SLF001
        assert scenario._edge_speed_integral == pytest.approx(before)  # noqa: SLF001

    def test_integral_floor_is_minus_feedforward(self) -> None:
        """持续轻超速：积分下压但不低于 -ff；制动保持连续比例输出。"""
        scenario = _make_scenario()
        for _ in range(2000):
            scenario._edge_twist_to_control(1.0, 0.0, 1.18)  # noqa: SLF001
            assert (
                scenario._edge_speed_integral
                >= -_EGO_SPEED_FEEDFORWARD - 1e-9  # noqa: SLF001
            )
        throttle, brake, _ = scenario._edge_twist_to_control(1.0, 0.0, 1.18)  # noqa: SLF001
        assert scenario._edge_speed_integral == pytest.approx(  # noqa: SLF001
            -_EGO_SPEED_FEEDFORWARD, abs=1e-6
        )
        assert throttle == pytest.approx(0.0)
        assert brake > 0.0
        # 连续比例：小超速的刹车显著小于大超速
        _, big_brake, _ = scenario._edge_twist_to_control(1.0, 0.0, 2.0)  # noqa: SLF001
        assert brake < big_brake

    def test_zero_command_clears_integral_and_holds_brake(self) -> None:
        scenario = _make_scenario()
        for _ in range(20):
            scenario._edge_twist_to_control(2.0, 0.0, 1.0)  # noqa: SLF001
        assert scenario._edge_speed_integral > 0.0  # noqa: SLF001
        throttle, brake, _ = scenario._edge_twist_to_control(0.0, 0.0, 0.0)  # noqa: SLF001
        assert throttle == pytest.approx(0.0)
        assert brake == pytest.approx(_EGO_BRAKE_HOLD)
        assert scenario._edge_speed_integral == 0.0  # noqa: SLF001

    def test_gear_shift_clears_integral(self) -> None:
        scenario = _make_scenario()
        for _ in range(20):
            scenario._edge_twist_to_control(2.0, 0.0, 1.0)  # noqa: SLF001
        before = scenario._edge_speed_integral  # noqa: SLF001
        assert before > 0.1
        # 换挡本拍清零后，同一拍又按新挡误差积分一步（err=1×KI×dt=0.006）
        scenario._edge_twist_to_control(-1.0, 0.0, 0.0)  # noqa: SLF001
        assert scenario._edge_reverse is True  # noqa: SLF001
        assert scenario._edge_speed_integral == pytest.approx(  # noqa: SLF001
            _EDGE_SPEED_KI * 1.0 * _EDGE_DEFAULT_DT_S
        )
        assert scenario._edge_speed_integral < before

    def test_watchdog_stale_clears_integral(self) -> None:
        state = {"stale": False}

        def driver(_dt: float) -> Any:
            return _cmd(1.0, stale=state["stale"])

        scenario = _attached(_make_scenario(control_driver=driver), _ego(speed=0.5))
        for _ in range(10):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert scenario._edge_speed_integral != 0.0  # noqa: SLF001
        state["stale"] = True
        scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert scenario._edge_speed_integral == 0.0  # noqa: SLF001

    def test_pi_gains_are_conservative(self) -> None:
        """参数守护：P 低于旧 0.6 且 I 上限足够学出稳态油门，但不会打满油门域。"""
        assert 0.2 <= _EDGE_SPEED_KP <= 0.4
        assert 0.1 <= _EDGE_SPEED_KI <= 0.5
        assert 0.5 <= _EDGE_SPEED_I_MAX <= 0.95
        assert _EDGE_DEFAULT_DT_S == pytest.approx(0.02)
        # 刹车饱和阈值（drive <= -Kp/GAIN）应明显深于死区：确保比例映射可满舵
        assert -_EDGE_SPEED_KP / _EGO_BRAKE_GAIN < -_EGO_SPEED_DEADBAND


class TestSilWaypointPlan:
    def test_plan_scales_with_scene_duration(self) -> None:
        scenario = _make_scenario(duration_seconds=218.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        # V3.12.13：物理时间与场景时钟 1:1 对齐后恢复 1× 规划：
        # 218×1.0×1.0=218m → ceil(218/8)=28 点；步长 218/28
        assert count == 28
        assert step == pytest.approx(218.0 / 28.0)
        coverage = count * step
        assert coverage >= 218.0 - 1e-6
        assert coverage >= 64.0  # 长场景远大于旧固定 64m

    def test_short_scene_uses_route_floor(self) -> None:
        scenario = _make_scenario(duration_seconds=30.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        assert count == _SIL_WAYPOINT_MIN_COUNT
        assert step == pytest.approx(64.0 / _SIL_WAYPOINT_MIN_COUNT)

    def test_long_scene_clamps_to_contract_max_items(self) -> None:
        scenario = _make_scenario(duration_seconds=400.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        assert count == _SIL_WAYPOINT_MAX_COUNT  # 契约 meta.waypoints maxItems=32
        # V3.12.13：400×1.0/32=12.5m（≤ 单步上限 16m）
        assert step == pytest.approx(12.5)

    @pytest.mark.parametrize("duration", [5.0, 60.0, 120.0, 218.0, 300.0, 3600.0])
    def test_plan_bounds_hold_for_any_duration(self, duration: float) -> None:
        scenario = _make_scenario(duration_seconds=duration)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        assert _SIL_WAYPOINT_MIN_COUNT <= count <= _SIL_WAYPOINT_MAX_COUNT
        assert SIL_WAYPOINT_MIN_GAP_M <= step <= _SIL_WAYPOINT_MAX_STEP_M
        assert math.isfinite(step)

    @pytest.mark.parametrize("bad_duration", [0.0, -5.0, float("nan")])
    def test_invalid_duration_falls_back_to_floor(self, bad_duration: float) -> None:
        scenario = _make_scenario(duration_seconds=30.0)
        # SceneConfig 自身校验 >0，这里直接替换配置对象模拟异常/历史脏值
        scenario._config = SimpleNamespace(duration_seconds=bad_duration)  # noqa: SLF001
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        assert count == _SIL_WAYPOINT_MIN_COUNT
        assert step == pytest.approx(64.0 / _SIL_WAYPOINT_MIN_COUNT)

    def test_legacy_constant_names_kept(self) -> None:
        assert _SIL_WAYPOINT_MIN_GAP_M == SIL_WAYPOINT_MIN_GAP_M == 2.0
        assert _SIL_WAYPOINT_STEP_M == 4.0
        assert _SIL_WAYPOINT_COUNT == 16


class _StepWaypoint:
    """假车道点：``next(step)`` 按传入步长沿 +X 前进（验证 plan_step_m 生效）。"""

    def __init__(self, x: float, y: float, yaw_deg: float, *, max_x: float) -> None:
        self._x = x
        self._y = y
        self._yaw_deg = yaw_deg
        self._max_x = max_x
        self.transform = SimpleNamespace(
            location=SimpleNamespace(x=x, y=y, z=0.5),
            rotation=SimpleNamespace(yaw=yaw_deg, pitch=0.0, roll=0.0),
        )

    def next(self, step: float) -> list["_StepWaypoint"]:
        nxt_x = self._x + float(step)
        if nxt_x > self._max_x:
            return []
        return [_StepWaypoint(nxt_x, self._y, self._yaw_deg, max_x=self._max_x)]


def _lane_world(spawn: SpawnPoint, *, max_x: float) -> Any:
    root = _StepWaypoint(spawn.x, spawn.y, spawn.yaw_deg, max_x=max_x)

    class _Map:
        def get_waypoint(self, _location: Any, **_kwargs: Any) -> _StepWaypoint:
            return root

    return SimpleNamespace(get_map=lambda: _Map())


class TestGenerateLaneWaypointsUsesPlan:
    def test_long_scene_generates_plan_count_with_plan_step(self) -> None:
        recorded: list[list[dict[str, float]]] = []
        scenario = _make_scenario(
            duration_seconds=218.0,
            edge_link_waypoints_sink=lambda wps: recorded.append(wps) or len(wps),
        )
        spawn = SpawnPoint(x=100.0, y=50.0, z=0.5, yaw_deg=0.0)
        scenario._ego_spawn = spawn  # noqa: SLF001
        expected_count, expected_step = scenario._sil_waypoint_plan()  # noqa: SLF001
        world = _lane_world(spawn, max_x=100.0 + expected_step * (expected_count + 2))
        points = scenario._generate_lane_waypoints(world)  # noqa: SLF001
        assert len(points) == expected_count
        # 相邻间距 = plan step（四舍五入到 0.01）
        for prev, cur in zip(points, points[1:]):
            gap = math.hypot(cur["x"] - prev["x"], cur["y"] - prev["y"])
            assert gap == pytest.approx(expected_step, abs=0.02)
        # 首点落在出生前方 > first clearance，总覆盖 ≈ plan_count × step
        assert points[0]["x"] - spawn.x == pytest.approx(expected_step, abs=0.02)
        total_span = points[-1]["x"] - spawn.x
        assert total_span >= 218.0 - expected_step  # V3.12.13：≈218m 1× 覆盖

        scenario._publish_sil_waypoints(world)  # noqa: SLF001
        assert len(recorded) == 1
        assert len(recorded[0]) == expected_count
        assert len(scenario._sil_waypoints) == expected_count  # noqa: SLF001
