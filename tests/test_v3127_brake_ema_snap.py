"""V3.12.7 控制低通刹车「残留尾巴」归零专项单测。

背景：确定性控制 / 真 SIL 控制都用一阶低通（``alpha=0.35``）平滑 throttle/brake，
刹车脉冲之后的 brake 只会渐近趋近 0（1e-13 级）而永不等于 0。CARLA 对任何
``brake > 0`` 的输入都会压制油门：残留尾数把自车钉死（throttle≈0.84 却 v≈0），
直到尾数逐 tick 衰减到浮点下溢（~200 tick）才弹射一次，随后超速刹车再次写入
残留，形成周期性「钉死-弹射」。本组用例守护两条 EMA 路径（真 SIL 边控 / 确定性
控制）在刹车量低于 ``_EGO_CTRL_BRAKE_SNAP_EPS`` 时精确归零、正在刹车时不误清。
V3.12.8 按现场纯 CARLA 阈值寻优把阈值 1e-3 → 3e-2（须严格小于最小有效刹车首
tick = alpha×GAIN×DEADBAND = 0.042），本组用例随之守护「最小有效刹车不被误清」。
V3.12.10 纵向改 PI 连续映射后，用例的「目标刹车期望值」改按新映射计算，
但守护语义不变：刹车脉冲后的低通尾巴必须精确归零、正在刹车时不得误清。

用桩件隔离 CARLA，不依赖真实服务器。
"""

from __future__ import annotations

import types
from typing import Any

import pytest

from hunter_sim.scene_runner.builtin_scenario import (
    _EDGE_SPEED_KI,
    _EDGE_SPEED_KP,
    _EGO_BRAKE_GAIN,
    _EGO_CTRL_BRAKE_SNAP_EPS,
    _EGO_CTRL_EMA_ALPHA,
    _EGO_SPEED_FEEDFORWARD,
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

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-v3127-brake",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
    },
    "traffic_participants": [],
}


def _make_scenario(*, control_driver: Any = None) -> BuiltinScenario:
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


def _cmd(linear_x: float) -> Any:
    return types.SimpleNamespace(
        linear_x=linear_x, angular_z=0.0, stale=False, fatal=False, reason=""
    )


def _drive_edge(scenario: BuiltinScenario, ego: MockVehicle, speed: float) -> None:
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    scenario._apply_edge_control(0.02)  # noqa: SLF001


def _edge_brake_target(error: float, dt: float = 0.02) -> float:
    """V3.12.10 PI 映射：首拍（I=0）经一步积分（未饱和）后的目标刹车。"""
    drive = _EGO_SPEED_FEEDFORWARD + _EDGE_SPEED_KP * error
    drive += _EDGE_SPEED_KI * error * dt  # 首拍未饱和 → 先积分一步再映射
    if drive >= 0.0:
        return 0.0
    return min(1.0, _EGO_BRAKE_GAIN * (-drive) / _EDGE_SPEED_KP)


class TestEdgeControlBrakeSnap:
    def test_brake_pulse_then_decay_reaches_exact_zero(self) -> None:
        """超速刹车脉冲后连续稳态：低通 brake 必须精确归零，不得留 1e-13 尾巴。"""
        ego = _ego(speed=2.0)
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.2)), ego
        )

        # 第 1 tick：2.0 > 1.2，超速误差 -0.8。
        # V3.12.10：纵向改 PI 连续映射，drive = ff + Kp·error + I，drive<0 给
        # brake = GAIN·(-drive)/Kp（不再直接等于 GAIN·|error|）。
        expected_target = _edge_brake_target(1.2 - 2.0)
        assert expected_target > 0.0
        scenario._apply_edge_control(0.02)  # noqa: SLF001
        first = scenario._ego_ctrl_brake  # noqa: SLF001
        assert first == pytest.approx(_EGO_CTRL_EMA_ALPHA * expected_target)
        assert ego._control.brake == pytest.approx(first)  # noqa: SLF001
        assert first > _EGO_CTRL_BRAKE_SNAP_EPS

        # 稳态（死区内 target brake=0）：低通逐 tick 衰减，低于阈值即精确 0。
        # V3.12.9：速度反馈一阶低通使前几拍误差仍略超死区（目标刹车仍为正），
        # 峰值后单调衰减直至精确归零。
        decay: list[float] = []
        for _ in range(40):
            _drive_edge(scenario, ego, speed=1.2)
            decay.append(scenario._ego_ctrl_brake)  # noqa: SLF001
        peak = decay.index(max(decay))
        assert decay[peak] > 0.0
        assert all(
            decay[i] >= decay[i + 1] - 1e-12 for i in range(peak, len(decay) - 1)
        )
        assert decay[-1] == 0.0
        assert scenario._ego_ctrl_brake == 0.0  # noqa: SLF001
        assert ego._control.brake == 0.0  # noqa: SLF001
        assert all(v >= 0.0 for v in decay)
        # 归零后再来一次刹车脉冲同样能再次精确归零（循环不积残留）。
        # V3.12.10：反馈低通使误差逐拍放大（首拍滤波仅到 1.52），给 5 拍爬坡。
        for _ in range(5):
            _drive_edge(scenario, ego, speed=2.0)
        assert scenario._ego_ctrl_brake > _EGO_CTRL_BRAKE_SNAP_EPS  # noqa: SLF001
        for _ in range(60):
            _drive_edge(scenario, ego, speed=1.2)
        assert scenario._ego_ctrl_brake == 0.0  # noqa: SLF001

    def test_active_brake_not_snapped(self) -> None:
        """明显超速时低通 brake 处于有效区间，不得被阈值误清。"""
        ego = _ego(speed=2.2)
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.2)), ego
        )
        # error = -1.0 → 首拍 drive = 0.12 - 0.35 - 0.006 = -0.236 → target ≈ 0.54
        expected_target = _edge_brake_target(1.2 - 2.2)
        assert expected_target > 0.0
        scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert scenario._ego_ctrl_brake == pytest.approx(  # noqa: SLF001
            _EGO_CTRL_EMA_ALPHA * expected_target
        )
        assert scenario._ego_ctrl_brake > _EGO_CTRL_BRAKE_SNAP_EPS  # noqa: SLF001
        assert ego._control.brake > 0.0  # noqa: SLF001

    def test_minimal_active_brake_onset_not_snapped(self) -> None:
        """制动刚生效的最小有效刹车（target_b≈0.126，低通首 tick≈0.044）不得被误清。

        V3.12.10：PI 连续映射下 brake 在 drive<0（即 error < -ff/Kp ≈ -0.343 m/s）
        才出现，故取 error=-0.5 构造「略超新阈值、最小有效刹车」的最小样本。
        """
        speed = 1.2 + 0.5
        ego = _ego(speed=speed)
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.2)), ego
        )
        expected_target = _edge_brake_target(1.2 - speed)
        assert expected_target > _EGO_CTRL_BRAKE_SNAP_EPS / _EGO_CTRL_EMA_ALPHA
        scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert scenario._ego_ctrl_brake == pytest.approx(  # noqa: SLF001
            _EGO_CTRL_EMA_ALPHA * expected_target
        )
        assert scenario._ego_ctrl_brake > _EGO_CTRL_BRAKE_SNAP_EPS  # noqa: SLF001
        assert ego._control.brake > 0.0  # noqa: SLF001


class TestDeterministicControlBrakeSnap:
    def test_brake_pulse_then_decay_reaches_exact_zero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """确定性控制路径的低通 brake 同样必须精确归零。"""
        ego = _ego(speed=2.0)
        scenario = _attached(_make_scenario(), ego)
        scenario._ego_deterministic = True  # noqa: SLF001
        scenario._ego_manual_speed = 1.2  # noqa: SLF001
        monkeypatch.setattr(scenario, "_lane_keep_steer", lambda _dt: 0.0)

        scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
        first = scenario._ego_ctrl_brake  # noqa: SLF001
        assert first == pytest.approx(_EGO_CTRL_EMA_ALPHA * 0.64)
        assert ego._control.brake == pytest.approx(first)  # noqa: SLF001

        decay: list[float] = []
        for _ in range(40):
            ego._velocity = MockVector3D(1.2, 0.0, 0.0)  # noqa: SLF001
            scenario._apply_ego_manual_speed(0.02)  # noqa: SLF001
            decay.append(scenario._ego_ctrl_brake)  # noqa: SLF001
        assert decay[0] < first and decay[0] > 0.0
        assert scenario._ego_ctrl_brake == 0.0  # noqa: SLF001
        assert ego._control.brake == 0.0  # noqa: SLF001


def test_snap_epsilon_is_small_positive_threshold() -> None:
    """阈值语义：正数且严格小于最小有效刹车首 tick（alpha×GAIN×DEADBAND=0.042）。"""
    assert 0.0 < _EGO_CTRL_BRAKE_SNAP_EPS < _EGO_CTRL_EMA_ALPHA * 0.8 * 0.15
