"""仿真评估指标计算引擎（PROMPT-ENG-007-A）。

实现安全、效率、舒适性、任务四类评估指标的计算，
以及评估等级判定（S/A/B/C/D）和报告生成。
"""

from __future__ import annotations

import bisect
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from hunter_sim.common.models import EvalGrade
from hunter_sim.common.utils import get_logger

logger = get_logger(__name__)

# ─── 评估目标阈值（设计文档 §9.2 指标表） ────────────────────────────
MIN_TTC_TARGET_S = 3.0           # 最小 TTC > 3.0s
MIN_DISTANCE_TARGET_M = 3.0      # 最小车距 > 3.0m
EMERGENCY_BRAKE_LIMIT = 2        # 紧急制动 < 2 次/场景
AVG_ACCEL_TARGET_MS2 = 1.0       # 平均加速度 < 1.0 m/s²
MAX_ACCEL_TARGET_MS2 = 2.0       # 最大加速度 < 2.0 m/s²
AVG_JERK_TARGET_MS3 = 2.0        # 平均加加速度 < 2.0 m/s³
STEERING_SMOOTHNESS_TARGET = 0.3  # 转向平滑度 < 0.3 rad/s

# 默认帧步长（秒，50Hz）：仅在无法从数据帧时间戳推导时作为回退（审查项 R）
DEFAULT_FRAME_DT_S = 0.02

#: V3.8.8：欠速侧偏差评估的起步窗口排除时长（秒）：场景开始前 N 秒为加速/起步
#: 阶段，不计入平均速度，避免正常起步被误判欠速；无 ramp 后采样时跳过欠速检查。
_EVAL_SPEED_RAMPUP_S = 5.0

#: V3.11.0：TTC 近失（near_miss）样本级阈值（秒）：未碰撞但 TTC 低于该值
#: 的采样计入 near_miss_count（与下行约束 stop 阈值 1.5s 区分：近失更严）。
NEAR_MISS_TTC_S = 1.0

#: V3.11.0：执行器饱和判定阈值（油门/制动/转向绝对值达到该值计一次饱和）。
_ACTUATOR_SATURATION_THRESHOLD = 0.95

#: V3.8.9：平台未下发 ``max_speed_deviation`` 判据时的「停驶/楔死」兜底阈值系数。
#: 仅当自车全程最高速 **与** 起步窗口后均值同时 < 期望速度 × 该系数，才判定自车
#: 几乎没起步（区别于「先加速到期望、后刹停避让」——后者最高速≈期望，不触发），
#: 修复「卡滞 214s 仍 passed=True」的默认放行假通过不再依赖平台是否发该可选判据。
_EVAL_STOP_FRACTION = 0.5

# 评估等级标准
_EVAL_THRESHOLDS: list[tuple[EvalGrade, float, float]] = [
    (EvalGrade.S, 0.95, 0.00),   # 通过率 >= 95%, 碰撞率 0%
    (EvalGrade.A, 0.85, 0.02),
    (EvalGrade.B, 0.70, 0.05),
    (EvalGrade.C, 0.50, 0.10),
]

#: V3.12.0：评估三态判定（规范 §7.2）
VERDICT_PASSED = "PASSED"
VERDICT_FAILED = "FAILED"
VERDICT_INVALID = "INVALID"
VERDICTS = (VERDICT_PASSED, VERDICT_FAILED, VERDICT_INVALID)

#: V3.12.0：INVALID 原因 / quality_flags 受控词表（与 HunterCore schema 对齐，规范 §7.1）
INVALID_REASONS = frozenset(
    {
        "seq_gap",
        "stream_stalled",
        "clock_stalled",
        "clock_regressed",
        "control_starved",
        "barrier_miss",
        "calibration_mismatch",
        "first_control_timeout",
        "data_barrier_timeout",
    }
)

#: 关键传感器流（至少一路有效）：丢帧率/中断超门槛判 INVALID(stream_stalled)
KEY_QUALITY_STREAMS = ("lidar", "imu", "rgb")
#: 关键流丢帧率门槛（目标初值 0.1% → 有效率 ≥ 99.9%，规范 §11）
MAX_KEY_STREAM_DROP_RATE = 0.001
#: 单流 seq 跳号率门槛（目标初值 1%）
MAX_STREAM_SEQ_GAP_RATE = 0.01
#: 车端回传时钟停滞阈值（V3.12.1 H2）：超此值判 clock_stalled
EDGE_CLOCK_STALLED_MS = 1000.0


def _nonneg_int(value: Any) -> Optional[int]:
    """安全转非负整数（None/bool/非法/负值返回 None）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def _nonneg_float(value: Any) -> Optional[float]:
    """安全转非负有限浮点（None/非法/负值返回 None）。"""
    result = _finite_float(value)
    if result is None or result < 0.0:
        return None
    return result


def derive_invalid_reasons(
    data_quality: Optional[dict[str, Any]],
    vehicle_states: list[dict[str, Any]],
    edge_control_frames: Optional[int] = None,
) -> list[str]:
    """由数据质量摘要推导 INVALID 原因（规范 §7.2，V3.12.0；V3.12.1 H2/H4 修订）。

    判据映射：
    ① 关键传感器流（lidar/imu/rgb）**至少一路**整场有帧且丢帧率 ≤ 0.1%
       才算有效；全部关键流都无效/缺失 → ``stream_stalled``（H4）；
    ② 控制帧整场 0 帧 / quality_flags 带 ``control_starved`` → ``control_starved``；
    ③ ``clock_stalled`` / ``clock_regressed`` 标记直通；
    ④ ``first_control_timeout`` / ``data_barrier_timeout`` / ``calibration_mismatch`` 直通；
    ⑤ 单流 seq 跳号率 > 1% → ``seq_gap``（本端 streams + 车端 edge_side）；
    ⑥ 评估必需输入缺失（车辆状态帧为空）→ ``stream_stalled``；
    ⑦ 车端回传 ``edge_side``（H2）：``clock_stalled_ms`` 超阈 → ``clock_stalled``；
       各流 ``seq_gaps`` 比例超阈 → ``seq_gap``；``quality_flags`` 受控词直通。

    ``data_quality=None`` 时仅保留 ⑥ 之外的判定不作质量裁决（返回空列表，
    由调用方保持存量 PASSED/FAILED 语义）；空列表表示数据有效性满足。
    """
    if not isinstance(data_quality, dict):
        return []
    reasons: list[str] = []

    def _add(reason: str) -> None:
        if reason in INVALID_REASONS and reason not in reasons:
            reasons.append(reason)

    # ⑥ 评估必需输入缺失（车辆状态帧为空）
    if not vehicle_states:
        _add("stream_stalled")

    raw_flags = data_quality.get("quality_flags")
    flags = (
        {str(flag) for flag in raw_flags}
        if isinstance(raw_flags, (list, tuple, set))
        else set()
    )
    for flag in (
        "clock_stalled",
        "clock_regressed",
        "calibration_mismatch",
        "first_control_timeout",
        "data_barrier_timeout",
        "control_starved",
    ):
        if flag in flags:
            _add(flag)
    if data_quality.get("first_control_timeout") is True:
        _add("first_control_timeout")
    if data_quality.get("barrier_timeout") is True:
        _add("data_barrier_timeout")

    # ② 控制帧整场 0 帧（data_quality 未给时回退评估入参）
    control_frames = _nonneg_int(data_quality.get("control_frames"))
    if control_frames is None:
        control_frames = _nonneg_int(edge_control_frames)
    if control_frames == 0:
        _add("control_starved")

    # ①⑤ 各流丢帧/中断与 seq 跳号率（streams 存在时自行判定，避免非关键流误判）
    streams = data_quality.get("streams")
    if isinstance(streams, dict):
        key_streams_present = False
        key_stream_ok = False
        for name, raw in streams.items():
            if not isinstance(raw, dict):
                continue
            frames = _nonneg_int(raw.get("frames")) or 0
            drops = _nonneg_int(raw.get("drops")) or 0
            gaps = _nonneg_int(raw.get("seq_gaps")) or 0
            total = frames + drops
            drop_rate = _nonneg_float(raw.get("drop_rate"))
            if drop_rate is None:
                drop_rate = drops / total if total > 0 else 0.0
            if name in KEY_QUALITY_STREAMS:
                key_streams_present = True
                if frames > 0 and drop_rate <= MAX_KEY_STREAM_DROP_RATE:
                    key_stream_ok = True
            if total > 0 and gaps > 0 and (gaps / total) > MAX_STREAM_SEQ_GAP_RATE:
                _add("seq_gap")
        # V3.12.1（H4）：关键流「至少一路」有效即不判 stream_stalled
        if not key_streams_present or not key_stream_ok:
            _add("stream_stalled")
    else:
        # 无 streams 明细时回退 quality_flags 直通
        if "stream_stalled" in flags:
            _add("stream_stalled")
        if "seq_gap" in flags:
            _add("seq_gap")

    # ⑦ 车端回传链路质量（V3.12.1 H2）：加入数据质量/INVALID 判据
    edge_side = data_quality.get("edge_side")
    if isinstance(edge_side, dict):
        edge_clock_ms = _nonneg_float(edge_side.get("clock_stalled_ms"))
        if edge_clock_ms is not None and edge_clock_ms > EDGE_CLOCK_STALLED_MS:
            _add("clock_stalled")
        edge_recv = edge_side.get("recv")
        if isinstance(edge_recv, dict):
            for raw in edge_recv.values():
                if not isinstance(raw, dict):
                    continue
                recv = _nonneg_int(raw.get("recv")) or 0
                gaps = _nonneg_int(raw.get("seq_gaps")) or 0
                denom = recv if recv > 0 else gaps
                if gaps > 0 and denom > 0 and (gaps / denom) > MAX_STREAM_SEQ_GAP_RATE:
                    _add("seq_gap")
        edge_flags = edge_side.get("quality_flags")
        if isinstance(edge_flags, (list, tuple, set)):
            for flag in edge_flags:
                _add(str(flag))
    return reasons


def determine_grade(pass_rate: float, collision_rate: float) -> EvalGrade:
    """根据通过率和碰撞率确定评估等级。

    碰撞率按“不超过上限”判定（S 级要求碰撞率恰好为 0）。
    """
    for grade, min_pass, max_coll in _EVAL_THRESHOLDS:
        if pass_rate >= min_pass and collision_rate <= max_coll:
            return grade
    return EvalGrade.D


def _finite_float(value: Any) -> Optional[float]:
    """安全转有限浮点（None/非法/inf/nan 返回 None，V3.11.0 采样清洗用）。"""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _rms(values: list[float]) -> float:
    """均方根（空列表返回 0.0）。"""
    if not values:
        return 0.0
    return math.sqrt(sum(v * v for v in values) / len(values))


@dataclass
class SafetyMetrics:
    """安全指标计算结果。

    Attributes:
        collision_count: 碰撞总次数。
        min_ttc_s: 最小碰撞时间（TTC，秒）。
        min_distance_m: 最小车距（米）。
        emergency_brake_count: 紧急制动次数。
        lane_invasion_count: 车道偏离次数。
        red_light_count: 闯红灯次数。
    """

    collision_count: int = 0
    min_ttc_s: float = float("inf")
    min_distance_m: float = float("inf")
    emergency_brake_count: int = 0
    lane_invasion_count: int = 0
    red_light_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "collision_count": self.collision_count,
            "min_ttc_s": self.min_ttc_s if self.min_ttc_s != float("inf") else None,
            "min_distance_m": self.min_distance_m if self.min_distance_m != float("inf") else None,
            "emergency_brake_count": self.emergency_brake_count,
            "lane_invasion_count": self.lane_invasion_count,
            "red_light_count": self.red_light_count,
        }

    def meets_targets(self) -> bool:
        """安全指标是否全部达到文档 §9.2.1 目标值。"""
        return (
            self.collision_count == 0
            and (self.min_ttc_s == float("inf") or self.min_ttc_s > MIN_TTC_TARGET_S)
            and (self.min_distance_m == float("inf") or self.min_distance_m > MIN_DISTANCE_TARGET_M)
            and self.emergency_brake_count < EMERGENCY_BRAKE_LIMIT
            and self.lane_invasion_count == 0
            and self.red_light_count == 0
        )


@dataclass
class EfficiencyMetrics:
    """效率指标计算结果（文档 §9.2.2）。

    Attributes:
        avg_speed_ms: 平均速度（m/s）。
        max_speed_ms: 最大速度（m/s）。
        total_distance_m: 总行驶距离（米）。
        scene_duration_s: 场景实际运行时长（秒，即场景完成时间）。
        waiting_time_s: 等待（停止）时间（秒）。
        completion_rate: 场景完成率 (0~1)。
    """

    avg_speed_ms: float = 0.0
    max_speed_ms: float = 0.0
    total_distance_m: float = 0.0
    scene_duration_s: float = 0.0
    waiting_time_s: float = 0.0
    completion_rate: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "avg_speed_ms": round(self.avg_speed_ms, 3),
            "max_speed_ms": round(self.max_speed_ms, 3),
            "total_distance_m": round(self.total_distance_m, 2),
            "scene_duration_s": round(self.scene_duration_s, 2),
            "waiting_time_s": round(self.waiting_time_s, 2),
            "completion_rate": round(self.completion_rate, 3),
        }


@dataclass
class ComfortMetrics:
    """舒适性指标计算结果。

    Attributes:
        avg_acceleration_ms2: 平均加速度绝对值（m/s²）。
        max_acceleration_ms2: 最大加速度（m/s²）。
        avg_jerk_ms3: 平均加加速度（m/s³）。
        max_jerk_ms3: 最大加加速度（m/s³）。
        steering_smoothness_rad_s: 转向平滑度（平均角速度，rad/s）。
    """

    avg_acceleration_ms2: float = 0.0
    max_acceleration_ms2: float = 0.0
    avg_jerk_ms3: float = 0.0
    max_jerk_ms3: float = 0.0
    steering_smoothness_rad_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "avg_acceleration_ms2": round(self.avg_acceleration_ms2, 3),
            "max_acceleration_ms2": round(self.max_acceleration_ms2, 3),
            "avg_jerk_ms3": round(self.avg_jerk_ms3, 3),
            "max_jerk_ms3": round(self.max_jerk_ms3, 3),
            "steering_smoothness_rad_s": round(self.steering_smoothness_rad_s, 4),
        }

    def meets_targets(self) -> bool:
        """舒适性指标是否全部达到文档 §9.2.3 目标值。"""
        return (
            self.avg_acceleration_ms2 < AVG_ACCEL_TARGET_MS2
            and self.max_acceleration_ms2 < MAX_ACCEL_TARGET_MS2
            and self.avg_jerk_ms3 < AVG_JERK_TARGET_MS3
            and self.steering_smoothness_rad_s < STEERING_SMOOTHNESS_TARGET
        )


@dataclass
class SafetyRuleMetrics:
    """安全规则指标（V3.11.0 评估拆分：规则符合性视角）。

    与 :class:`SafetyMetrics`（文档 §9.2 目标值）互补：本组聚焦 TTC/THW
    车头时距与规则违规计数，``truth_source`` 显式标注真值来源。

    Attributes:
        min_ttc_s: 最小碰撞时间（秒，无采样为 inf）。
        min_thw_s: 最小车头时距（秒，无采样为 inf）。
        collision_count: 碰撞次数。
        near_miss_count: 近失次数（TTC < NEAR_MISS_TTC_S 的采样数）。
        lane_invasion_count: 车道偏离次数。
        red_light_count: 闯红灯次数。
        truth_source: 真值来源（仿真地面真值）。
    """

    min_ttc_s: float = float("inf")
    min_thw_s: float = float("inf")
    collision_count: int = 0
    near_miss_count: int = 0
    lane_invasion_count: int = 0
    red_light_count: int = 0
    truth_source: str = "sim_ground_truth"

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_ttc_s": self.min_ttc_s if math.isfinite(self.min_ttc_s) else None,
            "min_thw_s": self.min_thw_s if math.isfinite(self.min_thw_s) else None,
            "collision_count": self.collision_count,
            "near_miss_count": self.near_miss_count,
            "lane_invasion_count": self.lane_invasion_count,
            "red_light_count": self.red_light_count,
            "truth_source": self.truth_source,
        }


@dataclass
class TrackingControlMetrics:
    """跟踪控制指标（V3.11.0：以场景参考轨迹/期望速度为真值）。

    Attributes:
        lateral_error_rms_m: 横向跟踪误差 RMS（米，相对车道中心线）。
        lateral_error_max_m: 横向跟踪误差最大值（米）。
        longitudinal_speed_error_rms_ms: 纵向速度跟踪误差 RMS（m/s）。
        longitudinal_speed_error_max_ms: 纵向速度跟踪误差最大值（m/s）。
        avg_jerk_ms3: 平均加加速度（m/s³，由采样加速度差分）。
        max_jerk_ms3: 最大加加速度（m/s³）。
        actuator_saturation_ratio: 执行器饱和占比（0~1）。
        sample_count: 跟踪采样总数。
        lateral_sample_count: 含横向参考的采样数（0 时横向误差不可用）。
        truth_source: 真值来源（仿真地面真值）。
    """

    lateral_error_rms_m: float = 0.0
    lateral_error_max_m: float = 0.0
    longitudinal_speed_error_rms_ms: float = 0.0
    longitudinal_speed_error_max_ms: float = 0.0
    avg_jerk_ms3: float = 0.0
    max_jerk_ms3: float = 0.0
    actuator_saturation_ratio: float = 0.0
    sample_count: int = 0
    lateral_sample_count: int = 0
    truth_source: str = "sim_ground_truth"

    def to_dict(self) -> dict[str, Any]:
        return {
            "lateral_error_rms_m": round(self.lateral_error_rms_m, 3),
            "lateral_error_max_m": round(self.lateral_error_max_m, 3),
            "longitudinal_speed_error_rms_ms": round(self.longitudinal_speed_error_rms_ms, 3),
            "longitudinal_speed_error_max_ms": round(self.longitudinal_speed_error_max_ms, 3),
            "avg_jerk_ms3": round(self.avg_jerk_ms3, 3),
            "max_jerk_ms3": round(self.max_jerk_ms3, 3),
            "actuator_saturation_ratio": round(self.actuator_saturation_ratio, 3),
            "sample_count": self.sample_count,
            "lateral_sample_count": self.lateral_sample_count,
            "truth_source": self.truth_source,
        }


@dataclass
class VILConsistencyMetrics:
    """虚实一致性指标（V3.11.0：孪生体 vs 实车，按 sim_time 插值对齐）。

    Attributes:
        pose_error_rms_m: 位姿偏差 RMS（米）。
        pose_error_max_m: 位姿偏差最大值（米）。
        speed_error_rms_ms: 速度偏差 RMS（m/s）。
        speed_error_max_ms: 速度偏差最大值（m/s）。
        aligned_samples: 成功对齐的采样数（超出 ego 采样窗口的外推帧不计）。
        constraint_timing_deviation_ms: 约束触发时机偏差（毫秒；需车端回传
            约束激活的 sim_ts 后才可度量，当前契约未提供时为 None）。
        truth_source: 真值来源（实车定位）。
    """

    pose_error_rms_m: float = 0.0
    pose_error_max_m: float = 0.0
    speed_error_rms_ms: float = 0.0
    speed_error_max_ms: float = 0.0
    aligned_samples: int = 0
    constraint_timing_deviation_ms: Optional[float] = None
    truth_source: str = "vehicle_localization"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pose_error_rms_m": round(self.pose_error_rms_m, 3),
            "pose_error_max_m": round(self.pose_error_max_m, 3),
            "speed_error_rms_ms": round(self.speed_error_rms_ms, 3),
            "speed_error_max_ms": round(self.speed_error_max_ms, 3),
            "aligned_samples": self.aligned_samples,
            "constraint_timing_deviation_ms": self.constraint_timing_deviation_ms,
            "truth_source": self.truth_source,
        }


@dataclass
class SceneEvaluationResult:
    """单场景完整评估结果。

    Attributes:
        scene_id: 场景 ID。
        grade: 评估等级（V3.12.1 H5：INVALID 时按规范 §7.2 置 None）。
        safety: 安全指标。
        efficiency: 效率指标。
        comfort: 舒适性指标。
        passed: 是否通过（基于文档 §9.2 成功准则）。
        timestamp: 评估时间。
        events: 事件列表。
        takeover: 是否发生人工接管（文档 §9.2.4 接管率统计）。
        success_criteria: 成功准则明细（文档 §9.4）。
        safety_rules: 安全规则指标（V3.11.0，总是计算）。
        tracking_control: 跟踪控制指标（V3.11.0，无跟踪采样时 None）。
        vil_consistency: 虚实一致性指标（V3.11.0，非 VIL/无孪生帧时 None）。
        verdict: 三态判定（V3.12.0）：PASSED / FAILED / INVALID，缺省由 passed 推导。
        invalid_reasons: INVALID 原因列表（受控词表，V3.12.0）。
        data_quality: 链路数据质量摘要（V3.12.0，无质量数据时为空 dict）。
    """

    scene_id: str
    grade: Optional[EvalGrade]
    safety: SafetyMetrics
    efficiency: EfficiencyMetrics
    comfort: ComfortMetrics
    passed: bool
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    events: list[dict[str, Any]] = field(default_factory=list)
    takeover: bool = False
    success_criteria: dict[str, Any] = field(default_factory=dict)
    safety_rules: Optional[SafetyRuleMetrics] = None
    tracking_control: Optional[TrackingControlMetrics] = None
    vil_consistency: Optional[VILConsistencyMetrics] = None
    verdict: str = ""
    invalid_reasons: list[str] = field(default_factory=list)
    data_quality: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.verdict:
            self.verdict = VERDICT_PASSED if self.passed else VERDICT_FAILED

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "scene_id": self.scene_id,
            "grade": self.grade.value if self.grade is not None else None,
            "passed": self.passed,
            "verdict": self.verdict,
            "invalid_reasons": list(self.invalid_reasons),
            "timestamp": self.timestamp,
            "takeover": self.takeover,
            "success_criteria": self.success_criteria,
            "safety": self.safety.to_dict(),
            "efficiency": self.efficiency.to_dict(),
            "comfort": self.comfort.to_dict(),
            "events": self.events,
            "data_quality": self.data_quality,
        }
        # V3.11.0 三组拆分指标（无数据时不写入，旧版报告格式兼容）
        if self.safety_rules is not None:
            payload["safety_rules"] = self.safety_rules.to_dict()
        if self.tracking_control is not None:
            payload["tracking_control"] = self.tracking_control.to_dict()
        if self.vil_consistency is not None:
            payload["vil_consistency"] = self.vil_consistency.to_dict()
        return payload


#: V3.12.8：真 SIL 默认偏道阈值（米）——车道半宽（对齐 builtin_scenario
#: ``_EGO_BRAKE_LANE_HALF_M=2.0``）；平台可用 success_criteria.max_lane_offset_m 覆盖。
_DEFAULT_SIL_LANE_DEPARTURE_M = 2.0
#: V3.12.8：航点到达容差（米）——终航点距车中心在此时也视为到达。
_DEFAULT_SIL_WAYPOINT_REACH_M = 3.0


class EvaluationEngine:
    """评估指标计算主引擎。

    输入仿真运行数据（轨迹、事件列表），输出 SceneEvaluationResult。
    """

    def evaluate_scene(
        self,
        scene_id: str,
        vehicle_states: list[dict[str, Any]],
        events: list[dict[str, Any]],
        collision_events: list[dict[str, Any]],
        ttc_samples: list[float],
        min_distances: list[float],
        speed_limit_ms: float = 10.0,
        scene_duration_s: float = 60.0,
        completed: bool = True,
        takeover: bool = False,
        min_safe_distance_m: float | None = None,
        max_speed_deviation_ms: float | None = None,
        desired_speed_ms: float | None = None,
        edge_control_frames: int | None = None,
        thw_samples: list[float] | None = None,
        tracking_samples: list[dict[str, Any]] | None = None,
        twin_samples: list[dict[str, Any]] | None = None,
        min_thw_s: float | None = None,
        max_tracking_error_m: float | None = None,
        max_twin_pose_error_m: float | None = None,
        data_quality: dict[str, Any] | None = None,
        sil_completion: dict[str, Any] | None = None,
        max_lane_offset_m: float | None = None,
    ) -> SceneEvaluationResult:
        """计算单场景的完整评估结果。

        Args:
            scene_id: 场景 ID。
            vehicle_states: 车辆状态帧列表（含 velocity/acceleration 字段）。
            events: 检测到的事件列表。
            collision_events: 碰撞事件列表。
            ttc_samples: TTC 采样值列表。
            min_distances: 最小距离采样列表。
            speed_limit_ms: 限速值。
            scene_duration_s: 场景设定运行时长。
            completed: 场景是否正常完成。
            takeover: 是否发生人工接管（文档 §9.2.4）。
            min_safe_distance_m: 平台成功判据的最小安全距离阈值（米，V3.8.4）；
                None 表示不下发该判据，退回文档默认目标。
            max_speed_deviation_ms: 平台成功判据的速度偏差上限（m/s，V3.8.4）；
                None 表示不下发该判据。
            desired_speed_ms: 场景期望巡航速度（m/s，V3.8.8/V3.8.9）。与
                max_speed_deviation_ms 同时下发时偏差判据双边（超速/欠速取大）；
                未下发 max_speed_deviation_ms 但给出期望速度时，V3.8.9 启用内置
                兜底：自车全程几乎没起步（最高速与 ramp 后均值均 < 期望×系数）
                则判 fail，修复「停驶 87% 时长却 passed=True」不再依赖平台可选判据。
            edge_control_frames: 真 SIL 边缘链路收到的控制帧数（V3.9.1）。``None``
                表示非 SIL_EDGE（不参与裁决）；``0`` 表示车端全栈整场未回传
                ``/cmd_vel``（自车被看门狗刹停），评估结论不可用，直接判 fail——
                避免「车端根本没接入却 passed=True」的假通过。
            thw_samples: THW 采样值列表（V3.11.0，与 TTC 同源导出）。
            tracking_samples: 跟踪采样（V3.11.0，含 lateral_error_m/
                speed_error_ms/throttle/brake/steer/acceleration_ms2/sim_time）。
            twin_samples: 孪生体位姿采样（V3.11.0，含 sim_time/x/y/speed_ms，
                地图坐标系；与 ego 采样按 sim_time 线性插值对齐）。
            min_thw_s: 平台成功判据的最小车头时距阈值（秒，V3.11.0）；
                None 表示不下发该判据。
            max_tracking_error_m: 平台成功判据的横向跟踪误差上限（米，V3.11.0）。
            max_twin_pose_error_m: 平台成功判据的孪生位姿偏差上限（米，V3.11.0）。
            data_quality: 链路数据质量摘要（V3.12.0，``edge_link.data_quality``
                结构）；None 时保持存量 PASSED/FAILED 二态语义，给出时按规范
                §7.2 判定 INVALID（不计入通过率分母）。
            sil_completion: 真 SIL 完成度观测快照（V3.12.8，
                ``BuiltinScenario.sil_completion_snapshot``：航点总数/路线长度/
                实际进度/终航点距离/最大偏道/卡滞计数）；None/空 dict 时不启用
                SIL 完成度判据（非 SIL / 旧调用向后兼容）。
            max_lane_offset_m: 平台下发的最大偏道阈值（米，V3.12.8；可选，
                缺省用 ``_DEFAULT_SIL_LANE_DEPARTURE_M``）。

        Returns:
            SceneEvaluationResult。
        """
        # 安全指标
        safety = self._compute_safety(collision_events, events, ttc_samples, min_distances)

        # 效率指标
        efficiency = self._compute_efficiency(vehicle_states, scene_duration_s, completed)

        # 舒适性指标
        comfort = self._compute_comfort(vehicle_states)

        # V3.11.0 评估拆分：安全规则 / 跟踪控制 / 虚实一致性三组指标
        safety_rules = self._compute_safety_rules(
            collision_events, events, ttc_samples, thw_samples or []
        )
        tracking = (
            self._compute_tracking_control(tracking_samples)
            if tracking_samples
            else None
        )
        consistency = (
            self._compute_vil_consistency(twin_samples, vehicle_states)
            if twin_samples
            else None
        )

        # 成功准则（文档 §9.4 success_criteria）
        overspeed_deviation = max(0.0, efficiency.max_speed_ms - speed_limit_ms)
        # V3.8.8/V3.8.9：欠速侧偏差——原判据只抓超速（max_speed − limit），自车长时间
        # 停驶/爬行时 max_speed ≤ limit → deviation=0 → 假通过（实机 SCN-2085 冻结 214s
        # 仍 passed=True）。V3.8.9 起欠速偏差的计算不再门控平台是否下发 max_speed_deviation：
        # 只要给出期望速度就计算并留痕；是否据此判失败见下方 speed_deviation_ok 分支。
        underspeed_deviation = 0.0
        avg_post_ramp: float | None = None
        if desired_speed_ms:
            avg_post_ramp = self._post_ramp_avg_speed(vehicle_states, desired_speed_ms)
            if avg_post_ramp is not None:
                underspeed_deviation = max(0.0, desired_speed_ms - avg_post_ramp)
        # 双边偏差供报告展示与平台判据裁决用
        max_speed_deviation = max(overspeed_deviation, underspeed_deviation)
        min_distance_ok = (
            min_safe_distance_m is None
            or safety.min_distance_m == float("inf")
            or safety.min_distance_m >= min_safe_distance_m
        )
        if max_speed_deviation_ms is not None:
            # 平台显式下发偏差上限：双边按其阈值裁决（V3.8.8 语义，向后兼容）。
            speed_deviation_ok = max_speed_deviation <= max_speed_deviation_ms
        else:
            # V3.8.9：平台未下发偏差上限时的内置兜底——只拦「全程几乎没起步」的停驶/楔死
            # 假通过，不约束超速侧（保持不发该判据的旧场景向后兼容）；合法「先行驶后刹停
            # 避让」的最高速≈期望，不会被误判。
            speed_deviation_ok = True
        # V3.9.1：无论平台是否下发阈值，「整场没起步」都不得判通过——否则平台给了
        # 一个宽松的 max_speed_deviation（如 20 m/s）就能掩盖自车 0 m/s 的假通过。
        if self._ego_never_moved(efficiency.max_speed_ms, avg_post_ramp, desired_speed_ms):
            speed_deviation_ok = False
        # V3.9.1：SIL_EDGE 下控制帧为 0 = 车端全栈整场未参与，评估结论无意义。
        edge_control_ok = edge_control_frames is None or edge_control_frames > 0
        # V3.11.0：新增可选判据（min_thw_s/max_tracking_error_m/max_twin_pose_error_m）；
        # 未下发或无对应采样时放行（空采样≠违规，与 V3.8.4 同口径）。
        min_thw_observed = (
            safety_rules.min_thw_s if math.isfinite(safety_rules.min_thw_s) else None
        )
        min_thw_ok = (
            min_thw_s is None
            or min_thw_observed is None
            or min_thw_observed >= min_thw_s
        )
        tracking_error_observed = (
            tracking.lateral_error_max_m
            if tracking is not None and tracking.lateral_sample_count > 0
            else None
        )
        tracking_ok = (
            max_tracking_error_m is None
            or tracking_error_observed is None
            or tracking_error_observed <= max_tracking_error_m
        )
        twin_error_observed = (
            consistency.pose_error_max_m
            if consistency is not None and consistency.aligned_samples > 0
            else None
        )
        twin_ok = (
            max_twin_pose_error_m is None
            or twin_error_observed is None
            or twin_error_observed <= max_twin_pose_error_m
        )
        # V3.12.8：真 SIL 完成度判据（不再只凭 elapsed≥duration 判 succeeded）：
        # 已下发航点时必须沿路线推进、未偏出车道、未出现物理/低速卡滑。
        sil_ok = True
        sil_reasons: list[str] = []
        sil: dict[str, Any] = dict(sil_completion) if sil_completion else {}
        if sil:
            lane_observed = sil.get("lane_offset_max_m")
            lane_limit = (
                max_lane_offset_m
                if max_lane_offset_m is not None
                else _DEFAULT_SIL_LANE_DEPARTURE_M
            )
            try:
                if lane_observed is not None and float(lane_observed) > float(lane_limit):
                    sil_ok = False
                    sil_reasons.append("sil_lane_departure")
            except (TypeError, ValueError):
                pass
            try:
                if int(sil.get("physical_stuck_events") or 0) > 0:
                    sil_ok = False
                    sil_reasons.append("sil_physical_stuck")
                if int(sil.get("speed_stuck_events") or 0) > 0:
                    sil_ok = False
                    sil_reasons.append("sil_speed_stuck")
            except (TypeError, ValueError):
                pass
            try:
                total_wp = int(sil.get("waypoint_total") or 0)
            except (TypeError, ValueError):
                total_wp = 0
            if total_wp > 0:
                route_len = float(sil.get("route_length_m") or 0.0)
                progress = float(sil.get("progress_m") or 0.0)
                expected_speed = (
                    float(desired_speed_ms)
                    if desired_speed_ms is not None and float(desired_speed_ms) > 0.0
                    else None
                )
                # V3.12.11：航点路线按 SIL 设计巡航速度（cruise_speed_ms，默认 1.0）×
                # 内部推进节奏系数（2×）规划，而 desired_speed_ms 取场景 initial_speed
                # （现场 3.0 m/s）。「终航点必达」判据覆盖速度取两者较小值：否则按
                # 3.0 m/s 折算会把按巡航速度严谨规划的长路线误判成「必须在终点」。
                cover_speed = expected_speed
                try:
                    cruise_raw = sil.get("cruise_speed_ms")
                    if cruise_raw is not None and float(cruise_raw) > 0.0:
                        cruise_speed = float(cruise_raw)
                        cover_speed = (
                            min(expected_speed, cruise_speed)
                            if expected_speed is not None
                            else cruise_speed
                        )
                except (TypeError, ValueError):
                    cover_speed = expected_speed
                # 进度下限：时长期望里程的 20%（容忍合法待行/避让，拦截原地画龙/卡死）
                min_progress = max(3.0, 0.02 * route_len)
                if expected_speed is not None and scene_duration_s > 0.0:
                    min_progress = min(
                        route_len * 0.9,
                        max(min_progress, expected_speed * float(scene_duration_s) * 0.2),
                    )
                if completed and progress < min_progress:
                    sil_ok = False
                    sil_reasons.append("sil_route_not_progressed")
                if (
                    completed
                    and cover_speed is not None
                    and route_len > 0.0
                    and route_len <= cover_speed * float(scene_duration_s) * 0.8
                    and not bool(sil.get("completed_route", False))
                ):
                    final_dist = sil.get("final_waypoint_distance_m")
                    try:
                        near_final = final_dist is not None and float(final_dist) <= (
                            _DEFAULT_SIL_WAYPOINT_REACH_M
                        )
                    except (TypeError, ValueError):
                        near_final = False
                    if not near_final:
                        sil_ok = False
                        sil_reasons.append("sil_waypoints_not_completed")
        success_criteria = {
            "no_collision": safety.collision_count == 0,
            "max_speed_deviation": round(max_speed_deviation, 3),
            "min_safe_distance": (
                safety.min_distance_m
                if safety.min_distance_m != float("inf")
                else None
            ),
            # V3.8.4：平台判据阈值与逐项达标布尔（供平台裁决与报告展示）。
            "min_safe_distance_required": min_safe_distance_m,
            "max_speed_deviation_limit": max_speed_deviation_ms,
            # V3.8.8：过/欠速明细（超速侧/欠速侧各自偏差，便于报告与排障）
            "overspeed_deviation_ms": round(overspeed_deviation, 3),
            "underspeed_deviation_ms": round(underspeed_deviation, 3),
            "min_safe_distance_ok": min_distance_ok,
            "max_speed_deviation_ok": speed_deviation_ok,
            # V3.9.1：SIL_EDGE 控制链路参与度（None=非边缘链路，不参与裁决）
            "edge_control_frames": edge_control_frames,
            "edge_control_ok": edge_control_ok,
            # V3.11.0：三组拆分指标对应的可选判据（观测量/阈值/逐项达标）
            "min_thw_s": min_thw_observed,
            "min_thw_required": min_thw_s,
            "min_thw_ok": min_thw_ok,
            "max_tracking_error_m": tracking_error_observed,
            "max_tracking_error_limit": max_tracking_error_m,
            "max_tracking_error_ok": tracking_ok,
            "max_twin_pose_error_m": twin_error_observed,
            "max_twin_pose_error_limit": max_twin_pose_error_m,
            "max_twin_pose_error_ok": twin_ok,
            # V3.12.8：真 SIL 完成度（航点进度/偏道/卡滞）观测与判据
            "sil_completion": sil if sil else None,
            "sil_completion_ok": sil_ok,
            "sil_completion_reasons": sil_reasons,
        }

        # 任务指标：基于成功准则判定通过/失败（文档 §9.3 步骤 5）
        # V3.8.4：叠加平台下发的 min_safe_distance / max_speed_deviation 判据，
        # 避免「近距擦碰/超速却 passed=True」的假通过。
        passed = (
            completed
            and not takeover
            and safety.meets_targets()
            and min_distance_ok
            and speed_deviation_ok
            and edge_control_ok
            and min_thw_ok
            and tracking_ok
            and twin_ok
            and sil_ok
        )

        # 等级判定（单场景用 pass/fail，批量用 pass_rate）
        # V3.12.0：三态判定（规范 §7.2）——给出 data_quality 时按数据质量判
        # INVALID；无 data_quality（旧调用/无边缘链路）保持二态兼容。
        verdict = VERDICT_PASSED if passed else VERDICT_FAILED
        invalid_reasons: list[str] = []
        quality_summary: dict[str, Any] = {}
        if data_quality is not None:
            quality_summary = dict(data_quality)
            invalid_reasons = derive_invalid_reasons(
                quality_summary, vehicle_states, edge_control_frames
            )
            if invalid_reasons:
                verdict = VERDICT_INVALID
                passed = False
        # V3.12.1（H5）：INVALID 时按规范 §7.2 置 grade=None（不计入等级/通过率分母）
        grade: Optional[EvalGrade]
        if verdict == VERDICT_INVALID:
            grade = None
        else:
            grade = EvalGrade.S if passed else EvalGrade.D

        return SceneEvaluationResult(
            scene_id=scene_id,
            grade=grade,
            safety=safety,
            efficiency=efficiency,
            comfort=comfort,
            passed=passed,
            events=events,
            takeover=takeover,
            success_criteria=success_criteria,
            safety_rules=safety_rules,
            tracking_control=tracking,
            vil_consistency=consistency,
            verdict=verdict,
            invalid_reasons=invalid_reasons,
            data_quality=quality_summary,
        )

    @staticmethod
    def publish_results(
        sim_data_producer: Any,
        sim_id: str,
        vehicle_id: str,
        scene_id: str,
        result: SceneEvaluationResult,
        eval_bucket: str = "hunter-raw-data",
    ) -> None:
        """将评估结果发布到平台（ sim_metrics + artifact）。

        应在场景终止评估完成后调用。无 ``sim_data_producer`` 时安全返回。

        Args:
            sim_data_producer: ``SimDataProducer`` 实例。
            sim_id: 仿真实例 ID。
            vehicle_id: 孪生车 ID。
            scene_id: 场景 ID。
            result: 单场景评估结果。
            eval_bucket: 产物文件存储 Bucket。
        """
        if sim_data_producer is None:
            return
        try:
            import json as _json
            import time as _time

            from hunter_sim.cloud.sim_data_mapper import build_sim_metrics  # noqa: PLC0415

            seq_metrics = sim_data_producer.next_seq()
            metrics_msg = build_sim_metrics(
                sim_id=sim_id,
                vehicle_id=vehicle_id or None,
                scene_id=scene_id,
                seq=seq_metrics,
                ts=_time.time(),
                grade=(result.grade.value if result.grade is not None else None),
                passed=result.passed,
                safety=result.safety.to_dict(),
                efficiency=result.efficiency.to_dict(),
                comfort=result.comfort.to_dict(),
                task={
                    "completion_rate": result.efficiency.completion_rate,
                    "scene_duration_s": result.efficiency.scene_duration_s,
                },
                success_criteria_result=result.success_criteria,
                takeover_required=result.takeover,
                # V3.11.0 三组拆分指标（无数据时不写入，旧版平台兼容）
                safety_rules=(
                    result.safety_rules.to_dict() if result.safety_rules is not None else None
                ),
                tracking_control=(
                    result.tracking_control.to_dict()
                    if result.tracking_control is not None
                    else None
                ),
                vil_consistency=(
                    result.vil_consistency.to_dict()
                    if result.vil_consistency is not None
                    else None
                ),
                # V3.12.0 三态与数据质量（C-B2）
                verdict=result.verdict,
                invalid_reasons=list(result.invalid_reasons),
                data_quality=(result.data_quality or None),
            )
            sim_data_producer.publish_metrics(metrics_msg)

            # 发布 artifact：将评估结果作为 eval.json 登记到平台
            result_dict = result.to_dict()
            json_bytes = _json.dumps(result_dict, default=str).encode("utf-8")
            size_bytes = len(json_bytes)
            import hashlib
            sha256 = hashlib.sha256(json_bytes).hexdigest()
            object_key = f"scenarios/simulations/{sim_id}/{scene_id}/eval.json"
            sim_data_producer.publish_artifact(
                name="eval.json",
                bucket=eval_bucket,
                object_key=object_key,
                size_bytes=size_bytes,
                sha256=sha256,
                media_type="application/json",
                vehicle_id=vehicle_id or None,
                scene_id=scene_id,
            )
        except Exception as exc:  # noqa: BLE001  发布失败不阻断主流程
            logger.warning(f"publish_results failed: {type(exc).__name__}: {exc}")

    @staticmethod
    def _frame_time_s(frame: dict[str, Any]) -> float:
        """读取帧时间戳（秒）：兼容规范字段 time_stamp 与遥测/录制字段 timestamp（审查项 R）。"""
        value = frame.get("time_stamp")
        if value is None:
            value = frame.get("timestamp")
        if value is None:
            return 0.0
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    @classmethod
    def _derive_frame_dt(cls, states: list[dict[str, Any]]) -> float:
        """从相邻帧时间戳推导帧步长（取中位数，对丢帧/异常值鲁棒）。

        推导失败（帧数不足或时间戳无效/非单调）时回退 DEFAULT_FRAME_DT_S。
        """
        times = [cls._frame_time_s(s) for s in states]
        diffs = sorted(b - a for a, b in zip(times, times[1:]) if 0.0 < b - a < 1.0)
        if not diffs:
            return DEFAULT_FRAME_DT_S
        return diffs[len(diffs) // 2]

    @staticmethod
    def _compute_safety(
        collisions: list[dict[str, Any]],
        events: list[dict[str, Any]],
        ttc_samples: list[float],
        min_distances: list[float],
    ) -> SafetyMetrics:
        lane_inv = sum(1 for e in events if e.get("event_type") == "lane_invasion")
        red_light = sum(1 for e in events if e.get("event_type") == "red_light")
        emergency_brake = sum(1 for e in events if e.get("event_type") == "emergency_brake")
        return SafetyMetrics(
            collision_count=len(collisions),
            min_ttc_s=min(ttc_samples) if ttc_samples else float("inf"),
            min_distance_m=min(min_distances) if min_distances else float("inf"),
            emergency_brake_count=emergency_brake,
            lane_invasion_count=lane_inv,
            red_light_count=red_light,
        )

    @staticmethod
    def _compute_safety_rules(
        collisions: list[dict[str, Any]],
        events: list[dict[str, Any]],
        ttc_samples: list[float],
        thw_samples: list[float],
    ) -> SafetyRuleMetrics:
        """安全规则指标（V3.11.0：TTC/THW 同源采样 + 违规计数）。"""
        finite_ttc = [v for v in (_finite_float(s) for s in ttc_samples) if v is not None]
        finite_thw = [v for v in (_finite_float(s) for s in thw_samples) if v is not None]
        return SafetyRuleMetrics(
            min_ttc_s=min(finite_ttc) if finite_ttc else float("inf"),
            min_thw_s=min(finite_thw) if finite_thw else float("inf"),
            collision_count=len(collisions),
            near_miss_count=sum(1 for v in finite_ttc if v < NEAR_MISS_TTC_S),
            lane_invasion_count=sum(
                1 for e in events if e.get("event_type") == "lane_invasion"
            ),
            red_light_count=sum(1 for e in events if e.get("event_type") == "red_light"),
        )

    @staticmethod
    def _compute_tracking_control(
        samples: list[dict[str, Any]],
    ) -> TrackingControlMetrics:
        """跟踪控制指标（V3.11.0：参考轨迹/期望速度为真值）。

        横向误差取采样 ``lateral_error_m``（自车到车道中心线距离）；纵向
        以速度误差 ``speed_error_ms`` 表达；jerk 由相邻采样加速度差分；
        饱和占比 = 油门/制动/转向达到阈值的采样比例。缺失字段跳过不计。
        """
        lateral: list[float] = []
        speed_err: list[float] = []
        jerks: list[float] = []
        saturated = 0
        prev_accel: Optional[float] = None
        prev_t: Optional[float] = None
        for sample in samples:
            lat = _finite_float(sample.get("lateral_error_m"))
            if lat is not None:
                lateral.append(abs(lat))
            err = _finite_float(sample.get("speed_error_ms"))
            if err is not None:
                speed_err.append(abs(err))
            throttle = _finite_float(sample.get("throttle")) or 0.0
            brake = _finite_float(sample.get("brake")) or 0.0
            steer = _finite_float(sample.get("steer")) or 0.0
            if (
                throttle >= _ACTUATOR_SATURATION_THRESHOLD
                or brake >= _ACTUATOR_SATURATION_THRESHOLD
                or abs(steer) >= _ACTUATOR_SATURATION_THRESHOLD
            ):
                saturated += 1
            accel = _finite_float(sample.get("acceleration_ms2"))
            t = _finite_float(sample.get("sim_time"))
            if accel is not None and t is not None:
                if prev_accel is not None and prev_t is not None:
                    dt = t - prev_t
                    if 0.0 < dt < 1.0:
                        jerks.append(abs(accel - prev_accel) / dt)
                prev_accel, prev_t = accel, t
        count = len(samples)
        return TrackingControlMetrics(
            lateral_error_rms_m=_rms(lateral),
            lateral_error_max_m=max(lateral) if lateral else 0.0,
            longitudinal_speed_error_rms_ms=_rms(speed_err),
            longitudinal_speed_error_max_ms=max(speed_err) if speed_err else 0.0,
            avg_jerk_ms3=sum(jerks) / len(jerks) if jerks else 0.0,
            max_jerk_ms3=max(jerks) if jerks else 0.0,
            actuator_saturation_ratio=saturated / count if count else 0.0,
            sample_count=count,
            lateral_sample_count=len(lateral),
        )

    @classmethod
    def _compute_vil_consistency(
        cls,
        twin_samples: list[dict[str, Any]],
        vehicle_states: list[dict[str, Any]],
    ) -> VILConsistencyMetrics:
        """虚实一致性（V3.11.0：vil_state 原始帧 vs CARLA ego 按 sim_time 插值）。

        孪生帧超出 ego 采样时间窗口时不做外推（避免把对齐缺口当成偏差）；
        ego 帧缺 x/y 时不参与对齐。两侧均无有效采样时返回零值指标。
        """
        ego: list[tuple[float, dict[str, Any]]] = []
        for state in vehicle_states:
            t = _finite_float(state.get("sim_time", state.get("time_stamp")))
            if t is None or "x" not in state or "y" not in state:
                continue
            ego.append((t, state))
        ego.sort(key=lambda item: item[0])
        times = [t for t, _ in ego]
        states = [s for _, s in ego]
        pose_errors: list[float] = []
        speed_errors: list[float] = []
        for twin in twin_samples:
            t = _finite_float(twin.get("sim_time"))
            tx = _finite_float(twin.get("x"))
            ty = _finite_float(twin.get("y"))
            if t is None or tx is None or ty is None:
                continue
            interp = cls._interpolate_ego(times, states, t)
            if interp is None:
                continue
            ex, ey, espeed = interp
            pose_errors.append(math.hypot(tx - ex, ty - ey))
            tspeed = _finite_float(twin.get("speed_ms"))
            if tspeed is not None and espeed is not None:
                speed_errors.append(abs(tspeed - espeed))
        return VILConsistencyMetrics(
            pose_error_rms_m=_rms(pose_errors),
            pose_error_max_m=max(pose_errors) if pose_errors else 0.0,
            speed_error_rms_ms=_rms(speed_errors),
            speed_error_max_ms=max(speed_errors) if speed_errors else 0.0,
            aligned_samples=len(pose_errors),
        )

    @staticmethod
    def _interpolate_ego(
        times: list[float], states: list[dict[str, Any]], t: float
    ) -> Optional[tuple[float, float, Optional[float]]]:
        """在 ego 采样序列上按 sim_time 线性插值 (x, y, speed)。

        t 落在采样窗口外（含端点外）返回 None；恰好命中采样点时直接取值。
        """
        if not times or t < times[0] or t > times[-1]:
            return None
        idx = bisect.bisect_left(times, t)
        if idx < len(times) and times[idx] == t:
            frame = states[idx]
            return (
                float(frame.get("x", 0.0)),
                float(frame.get("y", 0.0)),
                _finite_float(frame.get("vehicle_speed")),
            )
        lo, hi = states[idx - 1], states[idx]
        span = times[idx] - times[idx - 1]
        ratio = (t - times[idx - 1]) / span if span > 0.0 else 0.0
        x = float(lo.get("x", 0.0)) + ratio * (
            float(hi.get("x", 0.0)) - float(lo.get("x", 0.0))
        )
        y = float(lo.get("y", 0.0)) + ratio * (
            float(hi.get("y", 0.0)) - float(lo.get("y", 0.0))
        )
        speed_lo = _finite_float(lo.get("vehicle_speed"))
        speed_hi = _finite_float(hi.get("vehicle_speed"))
        speed: Optional[float]
        if speed_lo is None:
            speed = speed_hi
        elif speed_hi is None:
            speed = speed_lo
        else:
            speed = speed_lo + ratio * (speed_hi - speed_lo)
        return x, y, speed

    @staticmethod
    def _post_ramp_avg_speed(
        states: list[dict[str, Any]], desired_speed_ms: float
    ) -> float | None:
        """起步窗口后的平均速度（V3.8.8 欠速判据用）；无采样返 None 跳过检查。

        只取帧时间 ≥ ``_EVAL_SPEED_RAMPUP_S`` 的 ``vehicle_speed``，排除起步/加速
        阶段；时间戳缺失或全部落在 ramp 窗口内（短场景）时返 None，避免把
        「没测到」当成「欠速」（与 V3.8.4 空采样教训同口径）。
        """
        speeds = [
            float(s.get("vehicle_speed", 0.0))
            for s in states
            if EvaluationEngine._frame_time_s(s) >= _EVAL_SPEED_RAMPUP_S
        ]
        if not speeds:
            return None
        return sum(speeds) / len(speeds)

    @staticmethod
    def _ego_never_moved(
        max_speed_ms: float,
        avg_post_ramp: float | None,
        desired_speed_ms: float | None,
    ) -> bool:
        """判定自车是否「全程几乎没起步」（V3.8.9 欠速兜底，区别于先行驶后刹停）。

        仅当最高速 **与** 起步窗口后均值同时 < 期望×``_EVAL_STOP_FRACTION`` 才判停驶/楔死：
        先加速到期望再刹停避让的场景最高速≈期望，不触发（避免误杀合法避让）；
        无期望速度或 ramp 窗口内无采样（``avg_post_ramp is None``）时不判（空采样≠欠速）。
        """
        if not desired_speed_ms or desired_speed_ms <= 0.0:
            return False
        if avg_post_ramp is None:
            return False
        threshold = desired_speed_ms * _EVAL_STOP_FRACTION
        return max_speed_ms < threshold and avg_post_ramp < threshold

    @staticmethod
    def _compute_efficiency(
        states: list[dict[str, Any]],
        duration_s: float,
        completed: bool,
    ) -> EfficiencyMetrics:
        speeds = [s.get("vehicle_speed", 0.0) for s in states]
        avg_speed = sum(speeds) / len(speeds) if speeds else 0.0
        max_speed = max(speeds) if speeds else 0.0
        total_dist = 0.0
        for i in range(1, len(states)):
            # 审查项 R：时间字段兼容 time_stamp（规范）/timestamp（录制），不再只读单一字段
            dt = EvaluationEngine._frame_time_s(states[i]) - EvaluationEngine._frame_time_s(states[i - 1])
            if 0.0 < dt < 0.1:
                total_dist += states[i].get("vehicle_speed", 0.0) * dt
        # 审查项 R：帧步长由数据帧时间戳推导，不再硬编码 50Hz
        frame_dt = EvaluationEngine._derive_frame_dt(states)
        waiting = sum(1 for s in speeds if s < 0.2) * frame_dt
        return EfficiencyMetrics(
            avg_speed_ms=avg_speed,
            max_speed_ms=max_speed,
            total_distance_m=total_dist,
            scene_duration_s=duration_s,
            waiting_time_s=waiting,
            completion_rate=1.0 if completed else 0.0,
        )

    @staticmethod
    def _compute_comfort(states: list[dict[str, Any]]) -> ComfortMetrics:
        # 审查项 R：帧步长从数据推导（回退 50Hz），不再在三处硬编码 0.02
        dt = EvaluationEngine._derive_frame_dt(states) or DEFAULT_FRAME_DT_S
        accels = []
        yaws = []
        prev_speeds: list[float] = []
        for s in states:
            ax, ay, _ = s.get("acceleration", (0.0, 0.0, 0.0))
            accels.append(math.sqrt(ax ** 2 + ay ** 2))
            yaws.append(s.get("steering", 0.0))
            prev_speeds.append(s.get("vehicle_speed", 0.0))

        avg_acc = sum(accels) / len(accels) if accels else 0.0
        max_acc = max(accels) if accels else 0.0

        # Jerk 估算（加速度差分）
        jerks: list[float] = []
        for i in range(1, len(accels)):
            jerks.append(abs(accels[i] - accels[i - 1]) / dt)
        avg_jerk = sum(jerks) / len(jerks) if jerks else 0.0
        max_jerk = max(jerks) if jerks else 0.0

        # 转向平滑度
        steer_rates: list[float] = []
        for i in range(1, len(yaws)):
            steer_rates.append(abs(yaws[i] - yaws[i - 1]) / dt)
        steer_smooth = sum(steer_rates) / len(steer_rates) if steer_rates else 0.0

        return ComfortMetrics(
            avg_acceleration_ms2=avg_acc,
            max_acceleration_ms2=max_acc,
            avg_jerk_ms3=avg_jerk,
            max_jerk_ms3=max_jerk,
            steering_smoothness_rad_s=steer_smooth,
        )


class BatchEvaluator:
    """批量场景评估器。

    管理多个场景评估结果，计算总体通过率和等级。
    """

    def __init__(self) -> None:
        self._results: list[SceneEvaluationResult] = []

    def add_result(self, result: SceneEvaluationResult) -> None:
        """添加单场景评估结果。"""
        self._results.append(result)

    def results(self) -> list[SceneEvaluationResult]:
        """返回全部场景评估结果。"""
        return list(self._results)

    def _valid_results(self) -> list[SceneEvaluationResult]:
        """参与通过率/等级统计的结果（排除 INVALID，V3.12.0 规范 §7.2）。"""
        return [r for r in self._results if r.verdict != VERDICT_INVALID]

    def overall_grade(self) -> EvalGrade:
        """计算批量评估总体等级（INVALID 不计入分母；无有效场景返 D）。"""
        valid = self._valid_results()
        if not valid:
            return EvalGrade.D
        pass_rate = sum(1 for r in valid if r.passed) / len(valid)
        collision_rate = sum(1 for r in valid if r.safety.collision_count > 0) / len(valid)
        return determine_grade(pass_rate, collision_rate)

    def summary(self) -> dict[str, Any]:
        """返回批量评估摘要（含文档 §9.2.4 任务指标与 §9.5 汇总项）。

        V3.12.0：INVALID 单独计数并列出原因，不计入 pass_rate/等级/均值分母；
        ``results`` 保留全量（含 INVALID 场景明细）。
        """
        total = len(self._results)
        if total == 0:
            return {"total": 0}
        valid = self._valid_results()
        valid_count = len(valid)
        invalid_results = [r for r in self._results if r.verdict == VERDICT_INVALID]
        passed = sum(1 for r in valid if r.passed)
        invalid_reasons: list[str] = []
        for result in invalid_results:
            for reason in result.invalid_reasons:
                if reason not in invalid_reasons:
                    invalid_reasons.append(reason)

        def _rate(count: int) -> float:
            return count / valid_count if valid_count > 0 else 0.0

        def _avg(total_value: float) -> float:
            return total_value / valid_count if valid_count > 0 else 0.0

        return {
            "total_scenes": total,
            "valid_scenes": valid_count,
            "invalid": len(invalid_results),
            "passed": passed,
            "failed": valid_count - passed,
            "pass_rate": _rate(passed),
            # V3.12.0 三态：INVALID 场景与原因汇总
            "invalid_scenes": [r.scene_id for r in invalid_results],
            "invalid_reasons": invalid_reasons,
            # 任务指标（文档 §9.2.4）
            "collision_rate": _rate(sum(1 for r in valid if r.safety.collision_count > 0)),
            "takeover_rate": _rate(sum(1 for r in valid if r.takeover)),
            "target_achievement_rate": _rate(
                sum(1 for r in valid if r.efficiency.completion_rate >= 1.0)
            ),
            "overall_grade": self.overall_grade().value,
            "avg_collision_count": _avg(sum(r.safety.collision_count for r in valid)),
            # 各指标均值（文档 §9.5 汇总报告）
            "metric_averages": {
                "avg_speed_ms": round(_avg(sum(r.efficiency.avg_speed_ms for r in valid)), 3),
                "avg_distance_m": round(_avg(sum(r.efficiency.total_distance_m for r in valid)), 2),
                "avg_acceleration_ms2": round(
                    _avg(sum(r.comfort.avg_acceleration_ms2 for r in valid)), 3
                ),
                "avg_jerk_ms3": round(_avg(sum(r.comfort.avg_jerk_ms3 for r in valid)), 3),
            },
            # 失败场景列表（文档 §9.5 汇总报告；不含 INVALID）
            "failed_scenes": [r.scene_id for r in valid if not r.passed],
            "results": [r.to_dict() for r in self._results],
        }

    def to_json(self, indent: int = 2) -> str:
        """序列化为 JSON 字符串。"""
        return json.dumps(self.summary(), indent=indent, default=str)
