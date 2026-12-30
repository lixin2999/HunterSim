"""V3.12.11 现场仿真端日志复核专项单测。

2026-12-25 真 SIL 复测（修复前 V3.12.9 现场）仿真端日志取证：

- CARLA ``frame/tick`` 全程恒为 2.00（tick=1 frame=8531543 → tick=9855
  frame=8551251，9855 tick 推进 19708 帧），物理推进 ≈2× 场景时钟
  （trace「位移速率/指令速度」中位 2.04）；
- 固定 64m 航点在 sim≈64.8s 走完（42.0s 行驶 63.65m ≈ 1.52 m/s_sim），余下 153.8s 静止。

V3.12.10 的 185m 路线在现场 2× 节奏下仍会在 sim≈93~122s（43%~56% 时长）耗尽并提前泊车。
本版把路线长乘节奏系数（218s → 436m），并修正评估引擎「终航点必达」判据的覆盖速度
（``cruise_speed_ms`` 与场景 ``initial_speed`` 取较小值），避免长路线被误判失败。

用桩件隔离 CARLA/Kafka，不启动线程。
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from hunter_sim.eval_service.evaluation_engine import EvaluationEngine
from hunter_sim.scene_runner.builtin_scenario import (
    SIL_WAYPOINT_MIN_GAP_M,
    _SIL_WAYPOINT_DESIGN_SPEED_MS,
    _SIL_WAYPOINT_DURATION_FRACTION,
    _SIL_WAYPOINT_MAX_COUNT,
    _SIL_WAYPOINT_MAX_STEP_M,
    _SIL_WAYPOINT_MIN_COUNT,
    _SIL_WAYPOINT_MIN_GAP_M,
    _SIL_WAYPOINT_MIN_ROUTE_M,
    _SIL_WAYPOINT_PACE_FACTOR,
    BuiltinScenario,
)
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import MockLocation, MockTransform


def _make_scenario(*, duration_seconds: float = 218.0) -> BuiltinScenario:
    config = SceneConfig(
        scene_id="scene-v31211",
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
    )


def _states(speed: float) -> list[dict[str, Any]]:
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


def _evaluate(
    sil: Optional[dict[str, Any]],
    *,
    duration: float = 218.0,
    speed: float = 3.0,
) -> Any:
    return EvaluationEngine().evaluate_scene(
        scene_id="scene-v31211",
        vehicle_states=_states(speed),
        events=[],
        collision_events=[],
        ttc_samples=[5.0],
        min_distances=[10.0],
        scene_duration_s=duration,
        desired_speed_ms=speed,
        edge_control_frames=10,
        sil_completion=sil,
    )


class TestPaceConstants:
    def test_pace_constants(self) -> None:
        assert _SIL_WAYPOINT_DESIGN_SPEED_MS == 1.0
        assert _SIL_WAYPOINT_DURATION_FRACTION == 1.0
        # V3.12.13：物理时间/场景时钟 1:1 对齐，路线恢复 1× 规划
        assert _SIL_WAYPOINT_PACE_FACTOR == 1.0
        assert _SIL_WAYPOINT_MAX_STEP_M == 16.0
        assert _SIL_WAYPOINT_MIN_GAP_M == SIL_WAYPOINT_MIN_GAP_M == 2.0


class TestPacePlanning:
    def test_218s_scene_covers_full_duration_at_unit_pace(self) -> None:
        scenario = _make_scenario(duration_seconds=218.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        # 218m → ceil(218/8)=28 点 → step=218/28
        assert count == 28
        assert step == pytest.approx(218.0 / 28.0)
        coverage = count * step
        # 1× 节奏下的覆盖时长 = 路线长 / (设计巡航速度 × 节奏系数) ≥ 场景时长
        pace_speed = _SIL_WAYPOINT_DESIGN_SPEED_MS * _SIL_WAYPOINT_PACE_FACTOR
        covered_s = coverage / pace_speed
        assert covered_s >= 218.0 - 1e-6
        # 远大于现场修复前固定 64m 路线
        assert coverage >= 218.0

    def test_medium_scene_covers_exact_duration(self) -> None:
        scenario = _make_scenario(duration_seconds=100.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        # 100×1.0×1.0=100 → ceil(100/8)=13 点 → step=100/13
        assert count == 13
        assert step == pytest.approx(100.0 / 13.0)

    def test_route_floor_keeps_short_scene(self) -> None:
        scenario = _make_scenario(duration_seconds=20.0)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        assert count == _SIL_WAYPOINT_MIN_COUNT
        expected_step = _SIL_WAYPOINT_MIN_ROUTE_M / _SIL_WAYPOINT_MIN_COUNT
        assert step == pytest.approx(expected_step)

    @pytest.mark.parametrize("duration", [10.0, 30.0, 60.0, 120.0, 218.0])
    def test_coverage_never_shrinks_before_contract_cap(self, duration: float) -> None:
        scenario = _make_scenario(duration_seconds=duration)
        count, step = scenario._sil_waypoint_plan()  # noqa: SLF001
        coverage = count * step
        needed = duration * _SIL_WAYPOINT_DESIGN_SPEED_MS * _SIL_WAYPOINT_PACE_FACTOR
        cap = _SIL_WAYPOINT_MAX_COUNT * _SIL_WAYPOINT_MAX_STEP_M
        assert coverage >= min(needed, cap) - 1e-6
        assert _SIL_WAYPOINT_MIN_GAP_M <= step <= _SIL_WAYPOINT_MAX_STEP_M


class TestSnapshotAndEvaluationPace:
    def test_snapshot_exposes_cruise_speed(self) -> None:
        snapshot = _make_scenario(duration_seconds=218.0).sil_completion_snapshot()
        assert snapshot["cruise_speed_ms"] == _SIL_WAYPOINT_DESIGN_SPEED_MS

    def test_long_route_under_pace_not_failing_near_final(self) -> None:
        """2× 节奏下 436m 路线走一半（progress=218）不判 waypoints 未完成。"""
        result = _evaluate(
            {
                "waypoint_total": 32,
                "route_length_m": 436.0,
                "progress_m": 218.0,
                "final_waypoint_distance_m": 218.0,
                "completed_route": False,
                "cruise_speed_ms": 1.0,
            }
        )
        assert result.success_criteria["sil_completion_reasons"] == []
        assert result.passed is True

    def test_without_cruise_speed_legacy_rule_would_fail(self) -> None:
        """对照：无 cruise_speed_ms 时按 initial_speed=3.0 折算会误判为未到终航点。"""
        result = _evaluate(
            {
                "waypoint_total": 32,
                "route_length_m": 436.0,
                "progress_m": 218.0,
                "final_waypoint_distance_m": 218.0,
                "completed_route": False,
            }
        )
        assert "sil_waypoints_not_completed" in result.success_criteria[
            "sil_completion_reasons"
        ]

    def test_cruise_speed_above_desired_keeps_min(self) -> None:
        """cruise_speed_ms 高于 desired_speed_ms 时取 desired，短路线旧判据保持。"""
        result = _evaluate(
            {
                "waypoint_total": 10,
                "route_length_m": 40.0,
                "progress_m": 35.0,
                "final_waypoint_distance_m": 20.0,
                "completed_route": False,
                "cruise_speed_ms": 8.0,
            },
            duration=20.0,
            speed=5.0,
        )
        assert "sil_waypoints_not_completed" in result.success_criteria[
            "sil_completion_reasons"
        ]

    def test_short_route_with_cruise_speed_still_requires_final(self) -> None:
        """route ≤ min(desired, cruise)×时长×0.8 时仍要求到终航点。"""
        result = _evaluate(
            {
                "waypoint_total": 10,
                "route_length_m": 6.0,
                "progress_m": 5.0,
                "final_waypoint_distance_m": 20.0,
                "completed_route": False,
                "cruise_speed_ms": 1.0,
            },
            duration=20.0,
            speed=3.0,
        )
        assert "sil_waypoints_not_completed" in result.success_criteria[
            "sil_completion_reasons"
        ]

    def test_completed_route_still_passes(self) -> None:
        result = _evaluate(
            {
                "waypoint_total": 32,
                "route_length_m": 436.0,
                "progress_m": 436.0,
                "final_waypoint_distance_m": 0.2,
                "completed_route": True,
                "cruise_speed_ms": 1.0,
            }
        )
        assert result.success_criteria["sil_completion_reasons"] == []
        assert result.passed is True
