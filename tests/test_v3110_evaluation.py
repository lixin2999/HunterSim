"""V3.11.0 评估体系拆分专项单测（HunterSim Step E）。

覆盖：
- SafetyRuleMetrics：TTC/THW 最小值、near_miss 计数、违规计数、truth_source；
- TrackingControlMetrics：横向/纵向误差 RMS/max、jerk、执行器饱和占比；
- VILConsistencyMetrics：sim_time 线性插值对齐、窗口外不外推、空采样零值；
- evaluate_scene：新增可选判据（min_thw_s/max_tracking_error_m/
  max_twin_pose_error_m）裁决与旧行为兼容、to_dict 三组指标；
- BuiltinScenario：TTC/THW 同源导出、跟踪采样限频、setup 重置；
- VILRuntime：孪生一致性采样（odom→map、限频、start 重置）；
- executor：采样喂入与终态结果三组指标透传。

用桩件隔离 Kafka/CARLA，不启动真实消费线程。
"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.common.models import (
    HunterSimSettings,
    KafkaSettings,
    SceneStatus,
    Transform,
    VehicleState,
    VILSettings,
)
from hunter_sim.eval_service.evaluation_engine import (
    NEAR_MISS_TTC_S,
    EvaluationEngine,
    SafetyRuleMetrics,
)
from hunter_sim.platform_adapter import vil as vil_module
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.executor import SimulationExecutor
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.platform_adapter.vil import VILRuntime
from hunter_sim.scene_runner.builtin_scenario import BuiltinScenario
from hunter_sim.scene_runner.event_detector import EventDetector, TriggerMetrics
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager, SceneStateSnapshot
from hunter_sim.vil_mapper.telemetry_buffer import TelemetryFrame
from tests.mocks.carla_mocks import MockLocation, MockTransform, MockWorld

_SIM_ID = "sim-e-1"
_VEHICLE_ID = "HUNTER-001"


def _engine() -> EvaluationEngine:
    return EvaluationEngine()


def _ego_states() -> list[dict[str, Any]]:
    """10Hz ego 采样（x=10*t，speed=5）供插值对齐。"""
    return [
        {
            "sim_time": float(i) * 0.1,
            "time_stamp": float(i) * 0.1,
            "x": float(i),
            "y": 0.0,
            "vehicle_speed": 5.0,
            "acceleration": (0.0, 0.0, 0.0),
        }
        for i in range(21)
    ]


# ─── 安全规则指标 ────────────────────────────────────────────────────────────


class TestSafetyRuleMetrics:
    def test_min_and_near_miss(self) -> None:
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=_ego_states(),
            events=[{"event_type": "lane_invasion"}, {"event_type": "red_light"}],
            collision_events=[{"event_type": "collision"}],
            ttc_samples=[4.0, 0.8, 2.5, 0.5],
            min_distances=[3.0],
            thw_samples=[2.0, 0.9],
        )
        rules = result.safety_rules
        assert rules is not None
        assert rules.min_ttc_s == pytest.approx(0.5)
        assert rules.min_thw_s == pytest.approx(0.9)
        assert rules.collision_count == 1
        assert rules.near_miss_count == 2  # 0.8 与 0.5 低于 NEAR_MISS_TTC_S
        assert rules.lane_invasion_count == 1
        assert rules.red_light_count == 1
        assert rules.truth_source == "sim_ground_truth"
        assert NEAR_MISS_TTC_S == 1.0

    def test_empty_samples_serialize_none(self) -> None:
        rules = SafetyRuleMetrics()
        payload = rules.to_dict()
        assert payload["min_ttc_s"] is None
        assert payload["min_thw_s"] is None
        assert payload["near_miss_count"] == 0

    def test_non_finite_samples_filtered(self) -> None:
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=[],
            events=[],
            collision_events=[],
            ttc_samples=[float("inf"), float("nan"), 3.0],
            min_distances=[],
            thw_samples=[float("inf")],
        )
        assert result.safety_rules is not None
        assert result.safety_rules.min_ttc_s == pytest.approx(3.0)
        assert result.safety_rules.min_thw_s == float("inf")


# ─── 跟踪控制指标 ────────────────────────────────────────────────────────────


class TestTrackingControlMetrics:
    def test_errors_jerk_saturation(self) -> None:
        samples = [
            {
                "sim_time": 0.0,
                "lateral_error_m": 0.2,
                "speed_error_ms": -1.0,
                "acceleration_ms2": 0.0,
                "throttle": 0.96,
                "brake": 0.0,
                "steer": 0.1,
            },
            {
                "sim_time": 0.5,
                "lateral_error_m": -0.4,
                "speed_error_ms": 0.5,
                "acceleration_ms2": 1.0,
                "throttle": 0.2,
                "brake": 0.0,
                "steer": 0.0,
            },
        ]
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=_ego_states(),
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
            tracking_samples=samples,
        )
        tracking = result.tracking_control
        assert tracking is not None
        assert tracking.sample_count == 2
        assert tracking.lateral_sample_count == 2
        assert tracking.lateral_error_max_m == pytest.approx(0.4)
        assert tracking.lateral_error_rms_m == pytest.approx(0.3162, abs=1e-3)
        assert tracking.longitudinal_speed_error_max_ms == pytest.approx(1.0)
        assert tracking.avg_jerk_ms3 == pytest.approx(2.0)  # |1-0|/0.5
        assert tracking.actuator_saturation_ratio == pytest.approx(0.5)
        assert tracking.truth_source == "sim_ground_truth"

    def test_missing_lateral_marks_unavailable(self) -> None:
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=[],
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
            tracking_samples=[{"sim_time": 0.0, "speed_error_ms": 0.1}],
            max_tracking_error_m=0.05,
        )
        tracking = result.tracking_control
        assert tracking is not None
        assert tracking.lateral_sample_count == 0
        # 无横向真值 → 观测量 None → 判据放行（空采样≠违规）
        assert result.success_criteria["max_tracking_error_m"] is None
        assert result.success_criteria["max_tracking_error_ok"] is True

    def test_no_tracking_samples_keeps_none(self) -> None:
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=[],
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
        )
        assert result.tracking_control is None
        assert result.vil_consistency is None
        assert "tracking_control" not in result.to_dict()
        assert "vil_consistency" not in result.to_dict()
        assert "safety_rules" in result.to_dict()


# ─── 虚实一致性（插值对齐） ──────────────────────────────────────────────────


class TestVILConsistency:
    def test_interpolated_alignment(self) -> None:
        # ego: x=10*t（0~2s）；twin t=0.55 → ego x=5.5，twin x=6.0 → 偏差 0.5
        twin = [{"sim_time": 0.55, "x": 6.0, "y": 0.0, "speed_ms": 5.5}]
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=_ego_states(),
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
            twin_samples=twin,
        )
        consistency = result.vil_consistency
        assert consistency is not None
        assert consistency.aligned_samples == 1
        assert consistency.pose_error_max_m == pytest.approx(0.5)
        assert consistency.pose_error_rms_m == pytest.approx(0.5)
        assert consistency.speed_error_max_ms == pytest.approx(0.5)
        assert consistency.truth_source == "vehicle_localization"
        assert consistency.constraint_timing_deviation_ms is None

    def test_out_of_window_not_extrapolated(self) -> None:
        twin = [
            {"sim_time": -0.5, "x": 0.0, "y": 0.0},
            {"sim_time": 9.0, "x": 90.0, "y": 0.0},
            {"sim_time": 1.0, "x": 10.0, "y": 0.0},
        ]
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=_ego_states(),
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
            twin_samples=twin,
        )
        consistency = result.vil_consistency
        assert consistency is not None
        assert consistency.aligned_samples == 1
        assert consistency.pose_error_max_m == pytest.approx(0.0)

    def test_empty_ego_gives_zero_metrics(self) -> None:
        result = _engine().evaluate_scene(
            scene_id="s",
            vehicle_states=[],
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
            twin_samples=[{"sim_time": 1.0, "x": 1.0, "y": 2.0}],
        )
        consistency = result.vil_consistency
        assert consistency is not None
        assert consistency.aligned_samples == 0
        assert consistency.pose_error_max_m == 0.0

    def test_interpolate_exact_hit_and_speed(self) -> None:
        states = _ego_states()
        times = [float(s["sim_time"]) for s in states]
        hit = EvaluationEngine._interpolate_ego(times, states, 1.0)  # noqa: SLF001
        assert hit == (10.0, 0.0, 5.0)
        mid = EvaluationEngine._interpolate_ego(times, states, 0.05)  # noqa: SLF001
        assert mid is not None
        assert mid[0] == pytest.approx(0.5)
        assert EvaluationEngine._interpolate_ego(times, states, 3.0) is None  # noqa: SLF001
        assert EvaluationEngine._interpolate_ego([], [], 0.0) is None  # noqa: SLF001


# ─── 新增可选判据裁决 ────────────────────────────────────────────────────────


class TestNewCriteria:
    def _evaluate(self, **kwargs: Any) -> Any:
        defaults: dict[str, Any] = {
            "scene_id": "s",
            "vehicle_states": _ego_states(),
            "events": [],
            "collision_events": [],
            "ttc_samples": [5.0],
            "min_distances": [5.0],
            "desired_speed_ms": 5.0,
        }
        defaults.update(kwargs)
        return _engine().evaluate_scene(**defaults)

    def test_min_thw_violation_fails(self) -> None:
        result = self._evaluate(thw_samples=[0.6], min_thw_s=1.0)
        assert result.passed is False
        assert result.success_criteria["min_thw_ok"] is False
        assert result.success_criteria["min_thw_s"] == pytest.approx(0.6)
        assert result.success_criteria["min_thw_required"] == 1.0

    def test_min_thw_met_passes(self) -> None:
        result = self._evaluate(thw_samples=[1.5], min_thw_s=1.0)
        assert result.success_criteria["min_thw_ok"] is True
        assert result.passed is True

    def test_tracking_error_violation_fails(self) -> None:
        result = self._evaluate(
            tracking_samples=[{"sim_time": 0.0, "lateral_error_m": 0.8}],
            max_tracking_error_m=0.5,
        )
        assert result.passed is False
        assert result.success_criteria["max_tracking_error_ok"] is False

    def test_twin_pose_violation_fails(self) -> None:
        result = self._evaluate(
            twin_samples=[{"sim_time": 1.0, "x": 12.0, "y": 0.0}],
            max_twin_pose_error_m=1.0,
        )
        assert result.passed is False
        assert result.success_criteria["max_twin_pose_error_ok"] is False
        assert result.success_criteria["max_twin_pose_error_m"] == pytest.approx(2.0)

    def test_legacy_behavior_unchanged_without_criteria(self) -> None:
        result = self._evaluate(thw_samples=[0.1])
        assert result.passed is True  # 未下发 min_thw_s 不裁决
        assert result.success_criteria["min_thw_required"] is None


# ─── BuiltinScenario 采样导出 ────────────────────────────────────────────────

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-e",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
        "initial_speed_ms": 5.0,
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


class TestScenarioExports:
    def test_setup_resets_sample_lists(self) -> None:
        scenario = _scenario()
        world = MockWorld()
        scenario.setup(world)
        scenario.ttc_samples.append(1.0)
        scenario.thw_samples.append(2.0)
        scenario.tracking_samples.append({"sim_time": 0.0})
        scenario.setup(world)
        assert scenario.ttc_samples == []
        assert scenario.thw_samples == []
        assert scenario.tracking_samples == []

    def test_trigger_metrics_exports_ttc_thw(self) -> None:
        scenario = _scenario()
        scenario.setup(MockWorld())
        # 桩件：前车 10m、前车速度 2、自车速度 5 → THW=2.0、TTC=10/3
        scenario._relative_gaps = lambda: (  # noqa: SLF001
            {"euclidean": 10.0},
            10.0,
            2.0,
        )
        scenario._current_speed = lambda _actor: 5.0  # noqa: SLF001
        scenario._trigger_metrics(MockWorld(), 1.0, 0.02)  # noqa: SLF001
        assert scenario.thw_samples == [pytest.approx(2.0)]
        assert scenario.ttc_samples == [pytest.approx(10.0 / 3.0)]
        assert len(scenario.tracking_samples) == 1
        sample = scenario.tracking_samples[0]
        assert sample["sim_time"] == 1.0
        assert sample["speed_error_ms"] == pytest.approx(0.0)  # 5 - 期望 5

    def test_tracking_sample_rate_limited(self) -> None:
        scenario = _scenario()
        scenario.setup(MockWorld())
        metrics = TriggerMetrics(speed_ms=5.0)
        scenario._maybe_sample_tracking(metrics, 1.0)  # noqa: SLF001
        scenario._maybe_sample_tracking(metrics, 1.2)  # noqa: SLF001  间隔内不采
        assert len(scenario.tracking_samples) == 1
        scenario._maybe_sample_tracking(metrics, 1.5)  # noqa: SLF001
        assert len(scenario.tracking_samples) == 2


# ─── VILRuntime 一致性采样 ───────────────────────────────────────────────────


class _FakeConsumer:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    def start(self) -> None:
        return None

    def stop(self, timeout_s: float = 3.0) -> None:
        return None

    def reset_ordering_guard(self) -> None:
        return None


def _settings() -> HunterSimSettings:
    return HunterSimSettings(
        env="dev",
        kafka=KafkaSettings(bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT"),
        vil=VILSettings(),
    )


def _runtime(monkeypatch: pytest.MonkeyPatch) -> VILRuntime:
    monkeypatch.setattr(vil_module, "VILDataConsumer", _FakeConsumer)
    return VILRuntime(
        _settings(),
        sim_id=_SIM_ID,
        vehicle_id=_VEHICLE_ID,
        vil_config=None,
        runner_provider=lambda: SimpleNamespace(),
    )


def _push_frame(runtime: VILRuntime, x: float, y: float, speed: float) -> None:
    runtime._buffer.push(  # noqa: SLF001
        TelemetryFrame(
            vehicle_id=_VEHICLE_ID,
            timestamp=time.time(),
            receive_time=time.time(),
            vehicle_state=VehicleState(
                time_stamp=time.time(),
                transform=Transform(x=x, y=y, z=0.0, yaw=0.0),
                vehicle_speed=speed,
            ),
        )
    )


class TestVilConsistencySampling:
    def test_samples_transformed_to_map(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(monkeypatch)
        runtime.start()
        _push_frame(runtime, 3.0, 4.0, 2.5)
        runtime.step(0.02, sim_time=1.0, step_id=50)
        samples = runtime.consistency_samples
        assert len(samples) == 1
        # 默认标定（原点/零航向）：x_map=x_odom，y_map=-y_odom（左手系取反）
        assert samples[0]["x"] == pytest.approx(3.0)
        assert samples[0]["y"] == pytest.approx(-4.0)
        assert samples[0]["speed_ms"] == pytest.approx(2.5)
        assert samples[0]["sim_time"] == 1.0
        runtime.stop()

    def test_rate_limited_and_no_frame_skips(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runtime = _runtime(monkeypatch)
        runtime.start()
        runtime.step(0.02, sim_time=1.0)  # 无帧 → 不采
        assert runtime.consistency_samples == []
        _push_frame(runtime, 1.0, 0.0, 1.0)
        runtime.step(0.02, sim_time=1.0)
        runtime.step(0.02, sim_time=1.2)  # 间隔内 → 不采
        assert len(runtime.consistency_samples) == 1
        runtime.step(0.02, sim_time=1.6)
        assert len(runtime.consistency_samples) == 2
        runtime.stop()

    def test_start_resets_samples(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(monkeypatch)
        runtime.start()
        _push_frame(runtime, 1.0, 0.0, 1.0)
        runtime.step(0.02, sim_time=1.0)
        assert len(runtime.consistency_samples) == 1
        runtime.stop()
        runtime.start()
        assert runtime.consistency_samples == []
        runtime.stop()


# ─── executor 喂入与结果透传 ─────────────────────────────────────────────────


class _FakeRunner:
    def __init__(self, snapshot: SceneStateSnapshot) -> None:
        self.snapshot = snapshot
        self.is_running = False
        self.on_state_change: Any = None
        self.hooks: dict[str, Any] = {}
        self.detected_events: list[Any] = []
        self.min_distance_samples = [5.0]
        self.ttc_samples = [2.5]
        self.thw_samples = [0.8]
        self.tracking_samples = [{"sim_time": 0.0, "lateral_error_m": 0.2}]

    def load_scene(self, scene: Any, **_kwargs: Any) -> None:
        return None

    def start(self) -> None:
        self.is_running = False

    def stop(self, timeout_s: float = 0.0) -> None:
        self.is_running = False

    def pause(self) -> None:
        return None

    def resume(self) -> None:
        return None

    def get_state_snapshot(self) -> SceneStateSnapshot:
        return self.snapshot

    def get_ego_state(self) -> dict[str, Any]:
        return {"x": 1.0, "y": 2.0, "yaw": 0.0, "velocity": 5.0}

    def actor_states(self) -> list[dict[str, Any]]:
        return []


class _FakePlane:
    def __init__(self, runner: _FakeRunner) -> None:
        self.runner = runner

    def ensure_runner(
        self,
        instance: Any,
        *,
        on_state_change: Any = None,
        on_event: Any = None,
        runner_hooks: Optional[dict[str, Any]] = None,
    ) -> _FakeRunner:
        self.runner.on_state_change = on_state_change
        self.runner.hooks = runner_hooks or {}
        return self.runner

    def get_runner(self, instance_id: str) -> _FakeRunner:
        return self.runner

    def release(self, instance_id: str) -> None:
        return None

    def release_all(self) -> None:
        return None

    def producer_for_sim_id(self, sim_id: str) -> None:
        return None


def _run_executor(
    test_settings: HunterSimSettings,
    tmp_path: Path,
    *,
    criteria: Optional[dict[str, Any]] = None,
) -> InstanceRecord:
    snapshot = SceneStateSnapshot(
        scene_id="scene-1",
        status=SceneStatus.COMPLETED,
        elapsed_seconds=30.0,
        progress=1.0,
    )
    runner = _FakeRunner(snapshot)
    store = InstanceStore(str(tmp_path / "adapter.db")).connect()
    executor = SimulationExecutor(
        test_settings,
        AdapterSettings(
            db_path=str(tmp_path / "adapter.db"),
            artifacts_dir=str(tmp_path / "artifacts"),
            record_enabled=False,
        ),
        store,
        _FakePlane(runner),
    )
    extra: dict[str, Any] = {}
    if criteria is not None:
        extra["success_criteria"] = criteria
    scene_config: dict[str, Any] = {
        "map": {
            "map_id": "Town03",
            "spawn_point": {"x": 1.0, "y": 2.0, "z": 0.0, "yaw": 0.0},
        },
        "duration": 30.0,
        "ego_vehicle": {"model": "hunter_se"},
        "actors": [],
    }
    scene_config.update(extra)
    record = InstanceRecord(
        instance_id="inst-e-1",
        sim_id=_SIM_ID,
        scene_id="scene-1",
        scene_name="评估拆分",
        mode="sil",
        scene_config=scene_config,
        total_time_s=30.0,
        actors_count=1,
    )
    store.insert(record)
    executor.start()
    try:
        executor.submit(record)
        deadline = time.time() + 5.0
        final: Optional[InstanceRecord] = None
        while time.time() < deadline:
            final = store.get(record.instance_id)
            if final is not None and final.status in {"succeeded", "failed", "canceled"}:
                break
            time.sleep(0.02)
        assert final is not None
        return final
    finally:
        executor.stop()
        store.close()


class TestExecutorEvaluationFeed:
    def test_metrics_groups_in_result(
        self, test_settings: HunterSimSettings, tmp_path: Path
    ) -> None:
        final = _run_executor(test_settings, tmp_path)
        # V3.12.8：评估不通过（TTC 2.5 < 3.0 目标值）时终态落 failed，不再恒为
        # succeeded；三组指标仍须完整透传。
        assert final.status == "failed"
        assert final.message is not None and final.message.startswith("evaluation FAILED")
        assert final.result is not None
        assert final.result["success"] is False
        assert final.result["verdict"] == "FAILED"
        evaluation = final.result["evaluation"]
        rules = evaluation["safety_rules"]
        assert rules["min_ttc_s"] == pytest.approx(2.5)
        assert rules["min_thw_s"] == pytest.approx(0.8)
        assert rules["truth_source"] == "sim_ground_truth"
        tracking = evaluation["tracking_control"]
        assert tracking["lateral_error_max_m"] == pytest.approx(0.2)
        assert tracking["truth_source"] == "sim_ground_truth"
        assert "vil_consistency" not in evaluation  # 非 VIL 无孪生帧

    def test_min_thw_criteria_fails_instance(
        self, test_settings: HunterSimSettings, tmp_path: Path
    ) -> None:
        final = _run_executor(
            test_settings, tmp_path, criteria={"min_thw_s": 1.0}
        )
        # V3.12.8：THW 0.8 < 1.0 → 评估不通过；终态随评估结论落 failed
        # （不再只凭 elapsed≥duration 判 succeeded），并带 success=False/原因摘要。
        assert final.status == "failed"
        assert final.message is not None and final.message.startswith("evaluation FAILED")
        assert final.result is not None
        assert final.result["success"] is False
        assert final.result["success_criteria_result"]["min_thw_ok"] is False
