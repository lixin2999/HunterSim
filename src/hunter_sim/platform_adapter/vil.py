"""VIL 运行时（适配器版，V3.0.0 栅格对齐）。

与 ``VILSyncService`` 的区别：**不自己 tick 世界**。适配器把 ``step()`` 挂到
``SceneRunnerService`` 的唯一 tick 循环上，只在该 tick 之前应用实车位姿，
避免双线程 ``world.tick()`` 造成帧同步错乱。

数据面沿用现有组件：

- ``VILDataConsumer``：消费 ``carla.{sim_id}.vil_state``（消费组 ``carla-vil``）；
- ``TelemetryBuffer``：latest-wins；
- ``FrameAligner``：10–50Hz 降采样到 ``target_hz`` 栅格 + 插值/外推；
- ``CoordinateTransformer``：odom → map 标定；
- ``PoseExtrapolator``：``extrapolation_ms`` 内延迟补偿；
- ``StateVisualizer`` / ``PerceptionOverlay``：灯光同步与感知叠加；
- ``DataHealthMonitor``：超时判定 → 减速/停车（不冻结位姿）。
"""

from __future__ import annotations

import math
import threading
from typing import Any, Callable, Optional

from hunter_sim.common.models import HunterSimSettings, VILSettings
from hunter_sim.common.utils import get_logger
from hunter_sim.engine.coordinate_converter import CalibrationParams, CoordinateTransformer
from hunter_sim.platform_adapter.scene_mapper import map_calibration
from hunter_sim.vil_mapper.calibration_manager import ensure_calib_version
from hunter_sim.vil_mapper.data_health_monitor import DataHealthMonitor
from hunter_sim.vil_mapper.frame_aligner import FrameAligner
from hunter_sim.vil_mapper.pose_extrapolator import PoseExtrapolator
from hunter_sim.vil_mapper.state_visualizer import PerceptionOverlay, StateVisualizer
from hunter_sim.vil_mapper.telemetry_buffer import TelemetryBuffer
from hunter_sim.vil_mapper.vil_constraint_publisher import VILConstraintPublisher
from hunter_sim.vil_mapper.vil_data_consumer import VILDataConsumer
from hunter_sim.vil_mapper.vil_sync_service import VILSyncService

logger = get_logger(__name__)

# 连续退化到 nearest 的栅格数阈值（10Hz 下 5 个栅格 = 500ms）；
# 超过该连续次数且偏差超过 2×max_data_latency_ms 时视为断流。
_NEAREST_PAUSE_STREAK = 5

#: V3.11.0：孪生一致性采样间隔（秒）与上限（2Hz，覆盖 10 分钟场景）。
_CONSISTENCY_SAMPLE_INTERVAL_S = 0.5
_MAX_CONSISTENCY_SAMPLES = 1200


class VILRuntime:
    """单实例 VIL 运行时。

    Args:
        settings: 全局配置（Kafka/VIL）。
        sim_id: 当前仿真实例 ID（渲染 ``carla.{sim_id}.vil_state``）。
        vehicle_id: 孪生车 ID。
        vil_config: 平台下发的 VIL 配置（含 calibration/target_hz/data_timeout_ms）。
        runner_provider: 返回当前 ``SceneRunnerService`` 的回调（延迟绑定自车）。
        calib_version: 会话标定版本（V3.11.0，随下行约束透传）。
        run_id: 用例运行 ID（V3.11.0，回放包关联）。
        constraint_producer_factory: 约束生产者工厂（单测注入）。
    """

    def __init__(
        self,
        settings: HunterSimSettings,
        sim_id: str,
        vehicle_id: str,
        vil_config: Optional[dict[str, Any]],
        runner_provider: Callable[[], Any],
        calib_version: str = "",
        run_id: str = "",
        constraint_producer_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._settings = settings
        self._sim_id = sim_id
        self._vehicle_id = vehicle_id
        self._vil_config = vil_config or {}
        self._runner_provider = runner_provider
        self._calib_version = calib_version
        self._run_id = run_id
        self._constraint_producer_factory = constraint_producer_factory

        overrides: dict[str, Any] = {}
        extrapolation_ms = _optional_int(self._vil_config.get("extrapolation_ms"))
        if extrapolation_ms is not None:
            overrides["extrapolation_ms"] = max(0, min(1000, extrapolation_ms))
        timeout_ms = _optional_int(self._vil_config.get("data_timeout_ms"))
        if timeout_ms is not None:
            overrides["max_data_latency_ms"] = max(100, min(5000, timeout_ms))
        # V3.0.0：平台可覆盖栅格频率与车辆状态同步开关
        target_hz = _optional_float(self._vil_config.get("target_hz"))
        if target_hz is not None:
            overrides["target_hz"] = max(1.0, min(50.0, target_hz))
        overlay_enabled = _optional_bool(self._vil_config.get("overlay_enabled"))
        if overlay_enabled is not None:
            overrides["overlay_enabled"] = overlay_enabled
        lights_enabled = _optional_bool(self._vil_config.get("lights_enabled"))
        if lights_enabled is not None:
            overrides["lights_enabled"] = lights_enabled
        # V3.0.2：时钟偏置自动补偿可由平台按会话覆盖（默认跟随全局配置）
        clock_offset_auto = _optional_bool(self._vil_config.get("clock_offset_auto"))
        if clock_offset_auto is not None:
            overrides["clock_offset_auto"] = clock_offset_auto
        # V3.11.0：下行虚拟约束开关/频率/有效期可由平台按会话覆盖（默认关）
        constraint_enabled = _optional_bool(self._vil_config.get("constraint_enabled"))
        if constraint_enabled is not None:
            overrides["constraint_enabled"] = constraint_enabled
        constraint_hz = _optional_float(self._vil_config.get("constraint_hz"))
        if constraint_hz is not None:
            overrides["constraint_hz"] = max(0.1, min(50.0, constraint_hz))
        constraint_ttl_ms = _optional_int(self._vil_config.get("constraint_ttl_ms"))
        if constraint_ttl_ms is not None:
            overrides["constraint_ttl_ms"] = max(100, min(10000, constraint_ttl_ms))
        self._vil_settings: VILSettings = (
            settings.vil.model_copy(update=overrides) if overrides else settings.vil
        )

        calibration = map_calibration(self._vil_config) or CalibrationParams(
            x0=settings.vil.calibration_x0,
            y0=settings.vil.calibration_y0,
            yaw0=settings.vil.calibration_yaw0,
            z_source="map",
        )
        self._calibration = calibration
        self._buffer = TelemetryBuffer(vil_settings=self._vil_settings)
        self._transformer = CoordinateTransformer(calibration)
        self._extrapolator = PoseExtrapolator(self._vil_settings.extrapolation_ms)
        self._health = DataHealthMonitor(self._vil_settings, self._buffer)
        self._aligner: Optional[FrameAligner] = None
        self._consumer: Optional[VILDataConsumer] = None
        self._publisher: Optional[VILConstraintPublisher] = None
        self._service: Optional[VILSyncService] = None
        self._bound_vehicle: Any = None
        self._interrupted = False
        self._lock = threading.RLock()
        self._steps = 0
        self._applied = 0
        # 连续退化到 nearest 的栅格计数 + 最近一次对齐偏差（断流判据）
        self._nearest_streak = 0
        self._last_skew_ms = 0.0
        self._last_nearest_count = 0
        # V3.11.0：最近一次 tick 广播的仿真时钟（诊断用）
        self._last_sim_time: Optional[float] = None
        self._last_step_id: Optional[int] = None
        # V3.11.0：孪生位姿采样（odom→map，供虚实一致性评估插值对齐）
        self._consistency_samples: list[dict[str, Any]] = []
        self._next_consistency_at_s: float = 0.0

    # ── 生命周期 ────────────────────────────────────────────────────────────

    def start(self) -> None:
        """启动 Kafka 消费线程（无 broker 时内部降级，不影响仿真）。

        Raises:
            CalibrationMismatchError: 平台下发 calib_version 与会话标定版本
                不一致（V3.11.0 阻断校验，实例直接 FAILED，不静默执行）。
        """
        with self._lock:
            if self._consumer is not None:
                return
            # V3.11.0：标定版本阻断校验（任一侧为空则兼容放行）
            ensure_calib_version(
                self._calib_version,
                self._calibration.calib_version,
                session=f"vil sim_id={self._sim_id}",
            )
            # V3.11.0：会话重启重置一致性采样（不携带上一轮孪生帧）
            self._consistency_samples = []
            self._next_consistency_at_s = 0.0
            self._consumer = VILDataConsumer(
                self._settings.kafka,
                self._vil_settings,
                self._vehicle_id,
                self._buffer,
                sim_id=self._sim_id,
            )
            self._consumer.start()
            # V3.11.0：下行虚拟约束（默认关；开启后 Kafka 不可达同样快速失败）
            if self._vil_settings.constraint_enabled:
                self._publisher = VILConstraintPublisher(
                    self._settings.kafka,
                    sim_id=self._sim_id,
                    vehicle_id=self._vehicle_id,
                    hz=self._vil_settings.constraint_hz,
                    ttl_ms=self._vil_settings.constraint_ttl_ms,
                    calib_version=self._calib_version,
                    run_id=self._run_id,
                    producer_factory=self._constraint_producer_factory,
                )
                self._publisher.start()
        logger.info(f"VIL runtime started: sim_id={self._sim_id}, vehicle_id={self._vehicle_id}")

    def stop(self, timeout_s: float = 3.0) -> None:
        """停止消费线程并释放绑定。"""
        with self._lock:
            consumer = self._consumer
            publisher = self._publisher
            self._consumer = None
            self._publisher = None
            self._service = None
            self._bound_vehicle = None
        if publisher is not None:
            try:
                publisher.stop()
            except Exception as exc:  # noqa: BLE001  停止失败不阻断实例回收
                logger.warning(f"VIL constraint publisher stop failed: {exc}")
        if consumer is not None:
            try:
                consumer.stop(timeout_s=timeout_s)
            except Exception as exc:  # noqa: BLE001  停止失败不阻断实例回收
                logger.warning(f"VIL consumer stop failed: {exc}")

    # ── 每 tick 调用 ────────────────────────────────────────────────────────

    def step(
        self,
        delta_seconds: float,
        sim_time: Optional[float] = None,
        step_id: Optional[int] = None,
    ) -> None:
        """在 ``world.tick()`` 前应用一次位姿（数据中断时减速）。

        V3.11.0：``sim_time``/``step_id`` 为统一时钟契约入参（旧单参兼容），
        对齐基准优先用仿真时钟；step_id 仅诊断留存。
        """
        with self._lock:
            self._steps += 1
            if sim_time is not None:
                self._last_sim_time = float(sim_time)
            if step_id is not None:
                self._last_step_id = int(step_id)
            # V3.11.0：随 tick 评估发布下行约束（不依赖位姿绑定是否就绪）
            self._publish_constraint_locked(sim_time, step_id)
            # V3.11.0：限频采样孪生位姿（虚实一致性评估真值侧）
            self._record_consistency_locked(sim_time)
            service = self._bind_locked()
            if service is None:
                return
            try:
                outcome = service.apply_once(sim_time=sim_time)
            except Exception as exc:  # noqa: BLE001  单帧失败不阻断场景
                logger.debug(f"VIL apply_once failed: {exc}")
                return
            self._interrupted = outcome == "interrupted"
            if outcome == "applied":
                self._applied += 1
                self._track_alignment()

    def status_override(self) -> Optional[tuple[str, Optional[str]]]:
        """返回状态覆盖（数据中断 → PAUSED），否则 None 由运行器自行上报。

        V3.0.0：除健康监控的延迟判据外，连续 ``_NEAREST_PAUSE_STREAK`` 个栅格
        退化为 nearest 且偏差超过 ``2×max_data_latency_ms`` 同样视为断流：
        此时位姿已经长时间未对齐（只有陈旧帧），继续跑只会让自车停在原位。
        """
        if self._interrupted:
            return ("PAUSED", "vil_data_interrupted")
        threshold_ms = 2.0 * self._vil_settings.max_data_latency_ms
        if self._nearest_streak >= _NEAREST_PAUSE_STREAK and self._last_skew_ms > threshold_ms:
            return ("PAUSED", "vil_data_interrupted")
        return None

    @property
    def interrupted(self) -> bool:
        """当前是否处于 VIL 数据中断状态。"""
        return self._interrupted

    @property
    def consistency_samples(self) -> list[dict[str, Any]]:
        """孪生位姿采样（V3.11.0，地图坐标系；评估按 sim_time 与 ego 插值对齐）。"""
        with self._lock:
            return list(self._consistency_samples)

    @property
    def stats(self) -> dict[str, Any]:
        """运行统计（脱敏，供实例视图/排障）。"""
        aligner_stats = self._aligner.stats if self._aligner is not None else None
        # V3.11.0：上行 safety 段与标定版本透传（实例视图/一致性评估用）
        latest_frames = self._buffer.get_last_n(1)
        latest = latest_frames[-1] if latest_frames else None
        vehicle_safety = latest.safety if latest is not None else None
        vehicle_calib_version = (
            str((latest.calibration or {}).get("calib_version", ""))
            if latest is not None
            else ""
        )
        return {
            "steps": self._steps,
            "applied": self._applied,
            "interrupted": self._interrupted,
            "buffer_frames": self._buffer.total_received,
            "max_frames": self._buffer.max_frames,
            "extrapolation_ms": self._vil_settings.extrapolation_ms,
            "max_data_latency_ms": self._vil_settings.max_data_latency_ms,
            "target_hz": self._vil_settings.target_hz,
            "align_skew_ms": self._last_skew_ms,
            "clock_offset_ms": (
                aligner_stats.clock_offset_ms if aligner_stats is not None else 0.0
            ),
            "align_modes": (
                {
                    "interpolated": aligner_stats.interpolated,
                    "extrapolated": aligner_stats.extrapolated,
                    "nearest": aligner_stats.nearest,
                    "skipped": aligner_stats.skipped,
                }
                if aligner_stats is not None
                else None
            ),
            # V3.11.0 统一时钟契约诊断
            "sim_time": self._last_sim_time,
            "step_id": self._last_step_id,
            "wall_sim_skew_ms": (
                getattr(getattr(self._service, "stats", None), "wall_sim_skew_ms", None)
                if self._service is not None
                else None
            ),
            # V3.11.0 下行虚拟约束统计（未开启时 0/None）
            "constraints_published": (
                self._publisher.stats["constraints_published"]
                if self._publisher is not None
                else 0
            ),
            "active_level": (
                self._publisher.stats["active_level"]
                if self._publisher is not None
                else None
            ),
            "vehicle_safety": vehicle_safety,
            "vehicle_calib_version": vehicle_calib_version,
        }

    def _track_alignment(self) -> None:
        """跟踪对齐质量（供 ``status_override`` 的 nearest 断流判据）。"""
        aligner = self._aligner
        if aligner is None:
            return
        stats = aligner.stats
        self._last_skew_ms = stats.last_skew_ms
        if stats.nearest > self._last_nearest_count:
            self._nearest_streak += 1
        else:
            self._nearest_streak = 0
        self._last_nearest_count = stats.nearest

    # ── 内部 ────────────────────────────────────────────────────────────────

    def _publish_constraint_locked(
        self, sim_time: Optional[float], step_id: Optional[int]
    ) -> None:
        """取场景度量快照并限频发布约束（持锁调用；失败不阻断仿真）。"""
        publisher = self._publisher
        if publisher is None:
            return
        clock = sim_time if sim_time is not None else self._last_sim_time
        if clock is None:
            return
        runner = self._runner_provider()
        snapshot: dict[str, Any] = {}
        if runner is not None:
            raw = getattr(runner, "vil_constraint_snapshot", None)
            if isinstance(raw, dict):
                snapshot = raw
        try:
            publisher.maybe_publish(
                clock,
                step_id if step_id is not None else self._last_step_id,
                snapshot,
            )
        except Exception as exc:  # noqa: BLE001  约束发布失败不阻断场景
            logger.debug(f"VIL constraint publish failed: {exc}")

    def _record_consistency_locked(self, sim_time: Optional[float]) -> None:
        """V3.11.0：限频采样孪生位姿（odom→map）；无帧/时钟未知时跳过。"""
        clock = sim_time if sim_time is not None else self._last_sim_time
        if clock is None or clock < self._next_consistency_at_s:
            return
        if len(self._consistency_samples) >= _MAX_CONSISTENCY_SAMPLES:
            return
        frame = self._buffer.get_latest()
        if frame is None:
            return
        self._next_consistency_at_s = clock + _CONSISTENCY_SAMPLE_INTERVAL_S
        state = frame.vehicle_state
        try:
            x, y, _z, _pitch, _yaw, _roll = self._transformer.odom_to_carla(
                float(state.transform.x),
                float(state.transform.y),
                float(state.transform.yaw),
            )
        except Exception as exc:  # noqa: BLE001  标定换算失败跳过该帧
            logger.debug(f"VIL consistency transform failed: {exc}")
            return
        self._consistency_samples.append(
            {
                "sim_time": float(clock),
                "x": float(x),
                "y": float(y),
                "speed_ms": float(state.vehicle_speed),
            }
        )

    def _bind_locked(self) -> Optional[VILSyncService]:
        """延迟绑定当前运行器/自车；场景重载（自车替换）时重建并清空缓存。"""
        runner = self._runner_provider()
        if runner is None:
            return None
        vehicle = getattr(runner, "ego_vehicle", None)
        world = getattr(runner, "world", None)
        if vehicle is None or world is None:
            return None
        if self._service is not None and vehicle is self._bound_vehicle:
            return self._service

        # 会话/场景切换：清空帧缓存（消费者持有同一 buffer 引用，不能替换对象）
        self._buffer.clear()
        consumer = self._consumer
        resetter = getattr(consumer, "reset_ordering_guard", None)
        if callable(resetter):
            resetter()
        self._health = DataHealthMonitor(self._vil_settings, self._buffer)
        # 栅格对齐器随世界重建：场景重载后旧帧时间戳已失效，必须 reset 栅格进度
        self._aligner = FrameAligner(
            self._buffer,
            target_hz=self._vil_settings.target_hz,
            max_extrapolation_ms=self._vil_settings.extrapolation_ms,
            clock_offset_auto=self._vil_settings.clock_offset_auto,
        )
        self._nearest_streak = 0
        self._last_skew_ms = 0.0
        self._last_nearest_count = 0
        self._service = VILSyncService(
            settings=self._vil_settings,
            buffer=self._buffer,
            coord_transformer=self._transformer,
            extrapolator=self._extrapolator,
            health_monitor=self._health,
            vehicle_actor=vehicle,
            world=world,
            ground_z_getter=self._ground_z_getter(world),
            aligner=self._aligner,
            overlay=(
                PerceptionOverlay(world)
                if self._vil_settings.overlay_enabled
                else None
            ),
            visualizer=(
                StateVisualizer(world)
                if self._vil_settings.lights_enabled
                else None
            ),
            # V3.6.0：把端点信箱交给同步服务——异线程调 apply_once / 再起 tick
            # 循环时会被直接拦下（写 Actor 位姿只能由持有端点的线程做）
            mailbox=getattr(runner, "mailbox", None),
        )
        self._bound_vehicle = vehicle
        logger.info(f"VIL runtime bound to ego actor: sim_id={self._sim_id}")
        return self._service

    @staticmethod
    def _ground_z_getter(world: Any) -> Optional[Callable[[float, float], float]]:
        """构造地图路面高度获取器（无 CARLA SDK/接口时返回 None）。"""
        try:
            import carla  # noqa: PLC0415
            game_map = world.get_map()
        except Exception:  # noqa: BLE001
            return None

        def _get(x: float, y: float) -> float:
            try:
                waypoint = game_map.get_waypoint(carla.Location(x=x, y=y, z=100.0))
                return float(waypoint.transform.location.z) if waypoint else 0.0
            except Exception:  # noqa: BLE001
                return 0.0

        return _get

    def _estimate_speed(self) -> float:
        """当前自车速度（用于统计/降级）。"""
        try:
            vehicle = self._bound_vehicle
            velocity = vehicle.get_velocity()
            return math.sqrt(velocity.x ** 2 + velocity.y ** 2 + velocity.z ** 2)
        except Exception:  # noqa: BLE001
            return 0.0


def _optional_int(value: Any) -> Optional[int]:
    """安全转 int（None/非法返回 None）。"""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> Optional[float]:
    """安全转 float（None/非法返回 None）。"""
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _optional_bool(value: Any) -> Optional[bool]:
    """安全转 bool（None/非法返回 None；字符串按常见写法解析）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
        return None
    if isinstance(value, (int, float)):
        return bool(value)
    return None


__all__ = ["VILRuntime"]
