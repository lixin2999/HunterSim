"""场景事件检测器（PROMPT-ENG-003-B）。

支持内置事件（碰撞、车道偏离、障碍物）和自定义事件（超速、急刹车、闯红灯等）。
事件通过 CARLA sensor 回调或每 tick 检查产生。
"""

from __future__ import annotations

import math
import threading

from collections import deque
from dataclasses import dataclass, field

from typing import Any, Callable, Optional

from hunter_sim.common.models import VehicleState
from hunter_sim.common.utils import get_logger
from hunter_sim.scene_runner.scene_config import (
    SceneEventDefinition,
    SceneEventTrigger,
    SceneEventType,
    TriggerType,
)

logger = get_logger(__name__)


@dataclass
class TriggerMetrics:
    """平台事件每 tick 评估所需的度量快照。

    Attributes:
        elapsed_s: 场景已运行时间（秒）。
        traveled_distance_m: 自车已行驶里程（积分）。
        speed_ms: 自车速度（m/s）。
        acceleration_ms2: 加速度模长（m/s²）。
        offroad: 是否越界（0/1 指标）。
        relative_distance_m: 按关系类型（longitudinal/lateral/euclidean/sightline）的最近距离。
        time_headway_s: 纵向车头时距（秒），前方无车时为 None。
        time_to_collision_s: 碰撞时间（秒），前方无车时为 None。
    """

    elapsed_s: float = 0.0
    traveled_distance_m: float = 0.0
    speed_ms: float = 0.0
    acceleration_ms2: float = 0.0
    offroad: bool = False
    relative_distance_m: dict[str, float] = field(default_factory=dict)
    time_headway_s: Optional[float] = None
    time_to_collision_s: Optional[float] = None


@dataclass
class DetectedEvent:
    """运行时检测到的场景事件。

    Attributes:
        event_id: 关联的事件定义 ID。
        event_type: 事件类型字符串。
        time_stamp: 事件发生仿真时间戳。
        description: 事件描述。
        data: 附加数据字典（碰撞对象 ID、速度值等）。
        event_level: 事件级别（info/warning/critical），V2.10.0 新增。
        sim_time: 当前仿真时间轴（秒）， V2.10.0 新增（用于 build_sim_event）。
    """

    event_id: str
    event_type: str
    time_stamp: float
    description: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    event_level: str = "info"   # info/warning/critical
    sim_time: float = 0.0       # 当前仿真时刻（秒）

    def to_dict(self) -> dict[str, Any]:
        """序列化为字典（供 WebSocket 推送）。"""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "time_stamp": self.time_stamp,
            "description": self.description,
            "data": self.data,
            "event_level": self.event_level,
            "sim_time": self.sim_time,
        }


class EventDetector:
    """场景事件检测器。

    管理事件定义列表，提供 CARLA sensor 回调注册接口，
    以及每 tick 检查的自定义事件判定逻辑。

    Args:
        event_definitions: 场景配置中的事件定义列表。
        on_event: 事件触发回调函数。
        max_events: 事件环形缓冲上限（超出后淘汰最旧事件，防止 50Hz 长时间运行无界增长）。
    """

    def __init__(
        self,
        event_definitions: list[SceneEventDefinition],
        on_event: Optional[Callable[[DetectedEvent], None]] = None,
        max_events: int = 1000,
    ) -> None:
        self._definitions: dict[str, SceneEventDefinition] = {
            d.event_id: d for d in event_definitions
        }
        self._on_event = on_event
        self._lock: threading.Lock = threading.Lock()
        self._detected: deque[DetectedEvent] = deque(maxlen=max_events)
        # 边沿触发闩锁：条件持续成立时仅在 False→True 跳变时上报一次，
        # 避免 50Hz 每 tick 重复产生同类事件导致评估计数失真
        self._latched: set[str] = set()
        # V3.12.9：场景事件越沿单次锁存（触发一次后即使条件回落也不再重复上报，
        #   避免车辆掉头/绕圈反复穿越触发区导致 trigger_reached 同一事件多次）。
        self._scene_triggered: set[str] = set()
        self._prev_speed: float = 0.0
        self._prev_accel: float = 0.0
        self._collision_count: int = 0
        self._target_reached: bool = False
        self._timeout_emitted: bool = False

    @property
    def detected_events(self) -> list[DetectedEvent]:
        """已检测事件列表（只读快照）。"""
        with self._lock:
            return list(self._detected)

    @property
    def failure_events(self) -> list[DetectedEvent]:
        """失败级别事件列表。"""
        with self._lock:
            return [
                e for e in self._detected
                if self._definitions.get(e.event_id) is not None
                and self._definitions[e.event_id].is_failure_condition
            ]

    def on_collision(self, timestamp: float, other_actor_id: int, impulse: float) -> None:
        """碰撞事件回调（由 CARLA collision sensor 触发）。

        Args:
            timestamp: 碰撞仿真时间戳。
            other_actor_id: 碰撞对象 Actor ID。
            impulse: 碰撞冲量（N·s）。
        """
        event = DetectedEvent(
            event_id="collision_detected",
            event_type=SceneEventType.COLLISION.value,
            time_stamp=timestamp,
            description=f"Collision with actor {other_actor_id}, impulse={impulse:.1f} N·s",
            data={"other_actor_id": other_actor_id, "impulse": impulse},
        )
        self._emit(event)
        self._collision_count += 1

    def on_lane_invasion(self, timestamp: float, lane_type: str) -> None:
        """车道偏离回调（由 CARLA lane_invasion sensor 触发）。

        Args:
            timestamp: 偏离仿真时间戳。
            lane_type: 越线的车道类型。
        """
        event = DetectedEvent(
            event_id="lane_invasion_detected",
            event_type=SceneEventType.LANE_INVASION.value,
            time_stamp=timestamp,
            description=f"Lane invasion: {lane_type}",
            data={"lane_type": lane_type},
        )
        self._emit(event)

    def _edge_latch(self, key: str, condition: bool) -> bool:
        """边沿触发闩锁：条件首次成立返回 True，持续成立返回 False，条件解除后重新加密。"""
        with self._lock:
            if not condition:
                self._latched.discard(key)
                return False
            if key in self._latched:
                return False
            self._latched.add(key)
            return True

    def check_speed_violation(
        self, timestamp: float, speed_ms: float, limit_ms: float
    ) -> None:
        """检查超速事件（每 tick 调用，边沿触发只上报一次）。

        Args:
            timestamp: 当前仿真时间戳。
            speed_ms: 当前车速（m/s）。
            limit_ms: 限速值（m/s）。
        """
        if self._edge_latch("speed_violation", speed_ms > limit_ms * 1.1):  # 超过限速 10% 才触发
            event = DetectedEvent(
                event_id="speed_violation",
                event_type=SceneEventType.SPEED_VIOLATION.value,
                time_stamp=timestamp,
                description=f"Speed violation: {speed_ms:.1f} m/s > limit {limit_ms:.1f} m/s",
                data={"speed_ms": speed_ms, "limit_ms": limit_ms},
            )
            self._emit(event)

    def check_emergency_brake(
        self, timestamp: float, acceleration_ms2: float
    ) -> None:
        """检查紧急制动（减速度 > 3 m/s²，每 tick 调用，边沿触发）。

        Args:
            timestamp: 当前仿真时间戳。
            acceleration_ms2: 纵向加速度（m/s²，负值=制动）。
        """
        if self._edge_latch("emergency_brake", acceleration_ms2 < -3.0):
            event = DetectedEvent(
                event_id="emergency_brake",
                event_type=SceneEventType.EMERGENCY_BRAKE.value,
                time_stamp=timestamp,
                description=f"Emergency brake: decel={abs(acceleration_ms2):.2f} m/s²",
                data={"deceleration": abs(acceleration_ms2)},
            )
            self._emit(event)

    def check_red_light_violation(
        self, timestamp: float, light_is_red: bool, in_intersection: bool
    ) -> None:
        """检查闯红灯（通过路口时信号灯为红灯，设计文档 §5.5.2，边沿触发）。

        Args:
            timestamp: 当前仿真时间戳。
            light_is_red: 前方信号灯是否为红灯。
            in_intersection: 车辆是否正在通过路口。
        """
        if self._edge_latch("red_light_violation", light_is_red and in_intersection):
            event = DetectedEvent(
                event_id="red_light_violation",
                event_type=SceneEventType.RED_LIGHT.value,
                time_stamp=timestamp,
                description="Ran red light while crossing intersection",
                data={"light_is_red": True},
            )
            self._emit(event)

    def check_min_safe_distance(
        self, timestamp: float, gap_m: Optional[float], min_safe_gap_m: float = 3.0
    ) -> None:
        """检查未保持安全距离（与前车距离 < 安全距离，设计文档 §5.5.2，边沿触发）。

        Args:
            timestamp: 当前仿真时间戳。
            gap_m: 与前车实际距离（米），None 表示前方无车。
            min_safe_gap_m: 最小安全距离阈值（米，设计文档 §9.2.1 默认 3.0）。
        """
        if self._edge_latch(
            "min_safe_distance", gap_m is not None and gap_m < min_safe_gap_m
        ):
            event = DetectedEvent(
                event_id="min_safe_distance_violation",
                event_type=SceneEventType.MIN_SAFE_DISTANCE.value,
                time_stamp=timestamp,
                description=f"Unsafe gap to leading vehicle: {gap_m:.2f} m < {min_safe_gap_m:.2f} m",
                data={"gap_m": gap_m, "min_safe_gap_m": min_safe_gap_m},
            )
            self._emit(event)

    def check_target_reached(
        self,
        timestamp: float,
        x: float,
        y: float,
        target_x: float,
        target_y: float,
        radius_m: float = 2.0,
    ) -> bool:
        """检查到达目标点（车辆位置在目标点半径内，设计文档 §5.5.2）。

        Args:
            timestamp: 当前仿真时间戳。
            x: 车辆当前 X 坐标（米）。
            y: 车辆当前 Y 坐标（米）。
            target_x: 目标点 X 坐标（米）。
            target_y: 目标点 Y 坐标（米）。
            radius_m: 到达判定半径（米）。

        Returns:
            True 表示已到达目标点（首次到达时同时发出事件）。
        """
        distance = math.hypot(x - target_x, y - target_y)
        if distance <= radius_m and not self._target_reached:
            self._target_reached = True
            event = DetectedEvent(
                event_id="target_reached",
                event_type=SceneEventType.TARGET_REACHED.value,
                time_stamp=timestamp,
                description=f"Target reached, distance={distance:.2f} m (radius {radius_m:.1f} m)",
                data={"distance_m": distance, "radius_m": radius_m},
            )
            self._emit(event)
        return self._target_reached

    def check_scene_timeout(self, timestamp: float, elapsed_s: float, duration_s: float) -> None:
        """检查场景超时（运行时间 > 场景设定时长，设计文档 §5.5.2）。

        Args:
            timestamp: 当前仿真时间戳。
            elapsed_s: 已运行时间（秒）。
            duration_s: 场景设定时长（秒）。
        """
        if elapsed_s > duration_s and not self._timeout_emitted:
            self._timeout_emitted = True
            event = DetectedEvent(
                event_id="scene_timeout",
                event_type=SceneEventType.SCENE_TIMEOUT.value,
                time_stamp=timestamp,
                description=f"Scene timeout: elapsed {elapsed_s:.1f}s > duration {duration_s:.1f}s",
                data={"elapsed_s": elapsed_s, "duration_s": duration_s},
            )
            self._emit(event)

    def check_tick(
        self,
        timestamp: float,
        vehicle_state: VehicleState,
        speed_limit_ms: float = 10.0,
        leading_gap_m: Optional[float] = None,
        min_safe_gap_m: float = 3.0,
        light_is_red: bool = False,
        in_intersection: bool = False,
    ) -> None:
        """每 tick 统一调用，执行所有自定义事件检查。

        Args:
            timestamp: 当前仿真时间戳。
            vehicle_state: 当前车辆状态。
            speed_limit_ms: 当前路段限速（m/s）。
            leading_gap_m: 与前车距离（米），None 表示前方无车。
            min_safe_gap_m: 最小安全距离阈值（米）。
            light_is_red: 前方信号灯是否为红灯。
            in_intersection: 车辆是否正在通过路口。
        """
        self.check_speed_violation(timestamp, vehicle_state.vehicle_speed, speed_limit_ms)
        self.check_min_safe_distance(timestamp, leading_gap_m, min_safe_gap_m)
        self.check_red_light_violation(timestamp, light_is_red, in_intersection)
        accel = vehicle_state.acceleration
        forward_accel = math.sqrt(accel[0] ** 2 + accel[1] ** 2)
        # 只在制动时传入负值
        if vehicle_state.brake > 0.5:
            self.check_emergency_brake(timestamp, -forward_accel)
        self._prev_speed = vehicle_state.vehicle_speed

    def update_scene_triggers(
        self, timestamp: float, metrics: TriggerMetrics
    ) -> list[SceneEventDefinition]:
        """逐个评估平台事件定义；只发出 ``TRIGGER_REACHED`` 标记，不判失败。

        Args:
            timestamp: 当前仿真时间戳（秒）。
            metrics: 本 tick 的度量快照。

        Returns:
            本 tick **越沿新触发**的事件定义列表（供场景执行层按 ``action_type``
            驱动自车/参与者动作）；未触发时为空列表。
        """
        fired: list[SceneEventDefinition] = []
        for definition in list(self._definitions.values()):
            trigger = definition.trigger
            if not definition.is_runtime_evaluable:
                continue
            if trigger.trigger_type in (
                TriggerType.DISABLED,
                TriggerType.EVENT,
                TriggerType.POSITION,
            ):
                # EVENT 由碰撞传感器驱动，POSITION 仅用于参与者行为触发
                continue
            actual = _actual_value(trigger, metrics)
            if actual is None:
                continue
            key = f"definition:{definition.event_id}"
            with self._lock:
                if key in self._scene_triggered:
                    continue
            hit = _compare(actual, trigger.comparator, trigger.value)
            if not self._edge_latch(key, hit):
                continue
            with self._lock:
                self._scene_triggered.add(key)
            fired.append(definition)
            self._emit(
                DetectedEvent(
                    event_id=definition.event_id,
                    event_type=SceneEventType.TRIGGER_REACHED.value,
                    time_stamp=timestamp,
                    sim_time=timestamp,
                    description=(
                        f"Trigger reached: {trigger.trigger_type.value} "
                        f"{trigger.comparator} {trigger.value:g} (actual={actual:.3f})"
                    ),
                    data={
                        "trigger_type": trigger.trigger_type.value,
                        "comparator": trigger.comparator,
                        "threshold": trigger.value,
                        "actual": actual,
                        "relation": trigger.relation,
                        "approximate": trigger.is_approximate,
                        "expects_action": definition.action_type,
                        "expects_action_parameters": definition.action_parameters,
                    },
                    event_level="info",
                )
            )
        return fired

    def _emit(self, event: DetectedEvent) -> None:
        """记录事件并触发回调。"""
        with self._lock:
            self._detected.append(event)
        logger.info(f"Event detected: [{event.event_type}] {event.description}")
        if self._on_event:
            try:
                self._on_event(event)
            except Exception as exc:
                logger.warning(f"Event callback error: {exc}")

    def reset(self) -> None:
        """清空已检测事件列表与闩锁状态（场景重启时调用）。"""
        with self._lock:
            self._detected.clear()
            self._latched.clear()
            self._scene_triggered.clear()
        self._collision_count = 0
        self._target_reached = False
        self._timeout_emitted = False
        logger.debug("EventDetector reset")


def trigger_matches(
    trigger: SceneEventTrigger, metrics: TriggerMetrics
) -> Optional[bool]:
    """评估单个触发器是否命中；当前度量无法评估时返回 None。

    V3.12.12：场景事件评估与脚本化横穿参与者放行共用同一判定口径，
    避免「事件已触发但参与者仍按另一套自车到达启发式等待」的语义分裂。
    """
    actual = _actual_value(trigger, metrics)
    if actual is None:
        return None
    return _compare(actual, trigger.comparator, trigger.value)


def _actual_value(trigger: SceneEventTrigger, metrics: TriggerMetrics) -> Optional[float]:
    """按触发类型取出本 tick 的实际度量；无法评估时返回 None。"""
    trigger_type = trigger.trigger_type
    if trigger_type is TriggerType.TIME:
        return metrics.elapsed_s
    if trigger_type is TriggerType.VELOCITY:
        return metrics.speed_ms
    if trigger_type is TriggerType.ACCELERATION:
        return metrics.acceleration_ms2
    if trigger_type is TriggerType.OFFROAD:
        return 1.0 if metrics.offroad else 0.0
    if trigger_type is TriggerType.TRAVELED_DISTANCE:
        return metrics.traveled_distance_m
    if trigger_type is TriggerType.TIME_HEADWAY:
        return metrics.time_headway_s
    if trigger_type is TriggerType.TIME_TO_COLLISION:
        return metrics.time_to_collision_s
    if trigger_type is TriggerType.DISTANCE:
        relation = trigger.relation or "euclidean"
        return metrics.relative_distance_m.get(relation) or metrics.relative_distance_m.get(
            "euclidean"
        )
    return None


def _compare(actual: float, comparator: str, threshold: float) -> bool:
    """按平台 ``rule`` 比较实际值与阈值。"""
    if comparator == ">":
        return actual > threshold
    if comparator == ">=":
        return actual >= threshold
    if comparator == "<":
        return actual < threshold
    if comparator == "<=":
        return actual <= threshold
    if comparator == "==":
        return abs(actual - threshold) < 1e-6
    if comparator == "!=":
        return abs(actual - threshold) >= 1e-6
    return False
