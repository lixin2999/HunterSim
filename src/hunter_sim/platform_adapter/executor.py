"""仿真执行器（V3.11.0：多引擎端点间并行，单端点单世界约束不变）。

职责：
- worker 池消费实例队列（``EXECUTION_MAX_WORKERS``，缺省=端点数）；出队先经
  ``EnginePool.pick_free_endpoint`` 选点，无空闲端点指数退避重排队而非失败；
- ``create``/``submit`` 立即返回，地图加载（10~30s）在后台线程完成；
- 场景映射、VIL 运行时装配、看门狗（含 stale 租约回收）与终态结果发布；
- 传感器帧汇聚（FrameHub → MJPEG/截图）与 mcap 录制（→ sensor_file）；
- 重启恢复：由 ``InstanceStore`` 在启动时把非终态实例标记为 failed。

看门狗：``duration * 3 + 120s``（见 ``AdapterSettings.watchdog_timeout``）。
"""

from __future__ import annotations

import math
import os
import queue
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional, cast

from hunter_sim.cloud.connector import CloudConnector
from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.cloud.node_result_producer import NodeResultProducer, build_node_result
from hunter_sim.common.exceptions import (
    CalibrationMismatchError,
    CarlaSimulationError,
    ConfigurationError,
)
from hunter_sim.common.metrics import RECORDING_EVENTS_TOTAL
from hunter_sim.common.models import HunterSimSettings, SimMode
from hunter_sim.common.utils import get_logger
from hunter_sim.eval_service.evaluation_engine import EvaluationEngine, SceneEvaluationResult
from hunter_sim.execution.engine_pool import (
    EngineEndpoint,
    EngineUnavailable,
    parse_engine_endpoints,
)
from hunter_sim.execution.plane import ExecutionPlane, ExecutionUnavailable
from hunter_sim.platform_adapter.artifacts import ArtifactManager, ArtifactResult
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.models import (
    InstanceRecord,
    PLATFORM_CANCELED,
    PLATFORM_FAILED,
    PLATFORM_PENDING,
    PLATFORM_RUNNING,
    PLATFORM_SUCCEEDED,
    TERMINAL_STATUSES,
    to_platform_status,
)
from hunter_sim.platform_adapter.scene_mapper import (
    SceneMappingError,
    map_scene_config,
    resolve_mode,
)
from hunter_sim.platform_adapter.replay_bundle import (
    MAX_CLOCK_TICKS,
    ClockTick,
    ReplayBundleBuilder,
)
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.platform_adapter.vil import VILRuntime
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateSnapshot
from hunter_sim.sensor_sim.frame_hub import FrameHub
from hunter_sim.sensor_sim.mcap_recorder import McapRecorder, RecordStats

logger = get_logger(__name__)

# 评估采样频率（Hz）：10Hz 足够计算速度/加速度/距离指标，避免 50Hz 全量占用内存
_SAMPLE_INTERVAL_S = 0.1
_MAX_SAMPLES = 50_000
# 进度落库最小间隔（秒）
_PROGRESS_MIN_INTERVAL_S = 0.5
# 录制文件保留清理周期（秒）：看门狗每轮顺带检查
_RETENTION_SWEEP_INTERVAL_S = 300.0
# 完成时等待录制上传排空的超时（秒）：不阻断终态落库，但给上传线程机会
_UPLOAD_DRAIN_TIMEOUT_S = 10.0
# 录制期间磁盘剩余检查周期（秒）：低于阈值时中途停录，避免写满卷
_DISK_CHECK_INTERVAL_S = 5.0
# V3.11.0：引擎全忙重排队退避（秒）：首次延迟 / 上限 / 最大重试次数
_REQUEUE_BASE_DELAY_S = 0.5
_REQUEUE_MAX_DELAY_S = 30.0
_MAX_REQUEUE_ATTEMPTS = 60


def _edge_link_override(scene: SceneConfig) -> Optional[dict[str, Any]]:
    """场景 ``extra_params.edge_link`` 覆盖（V3.9.0）。

    支持 bool / dict / 字符串三种下发形态：bool 与字符串只覆盖 ``enabled``，
    dict 可逐字段覆盖（各流 fps / watchdog_ms / payload 上限等，由
    ``EdgeLinkRuntime`` 按模型字段过滤，非法值退回默认）。未声明返回 None。
    """
    raw = scene.extra_params.get("edge_link")
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, bool):
        return {"enabled": raw}
    if isinstance(raw, str) and raw.strip():
        return {"enabled": raw.strip().lower() in {"1", "true", "yes", "on"}}
    return None


@dataclass
class _RunContext:
    """一次运行的上下文（仅工作线程/看门狗访问）。"""

    record: InstanceRecord
    scene: SceneConfig
    runner: Any = None
    vil: Optional[VILRuntime] = None
    # V3.9.0：真 SIL 边缘链路（SIL 模式 + EdgeLinkSettings.enabled 时装配）
    edge_link: Optional[EdgeLinkRuntime] = None
    samples: list[dict[str, Any]] = field(default_factory=list)
    last_sample_time: float = -1.0
    last_progress_at: float = 0.0
    stop_reason: str = ""
    final_message: str = ""
    frame_hub: Optional[FrameHub] = None
    recorder: Optional[McapRecorder] = None
    record_stats: Optional[RecordStats] = None
    # 运行期磁盘闸门：上次检查时刻与停录原因（low_disk 表示中途主动停录）
    last_disk_check_at: float = 0.0
    recording_stopped: str = ""
    ros_bridge: Optional[Any] = None
    # V3.8.18：ROS2 桥接不可用原因（disabled=未启用 / unavailable=rclpy 缺失或初始化失败）
    ros_reason: str = "disabled"
    # V3.11.0：逐 tick 时钟采样（回放包 clock_log.jsonl；超限截断尾部）
    clock_ticks: list[ClockTick] = field(default_factory=list)

    def add_clock_tick(self, sim_time: float, step_id: int) -> None:
        """记录一次 tick 的 (sim_time, step_id, 墙钟)（回放对齐用）。"""
        if len(self.clock_ticks) >= MAX_CLOCK_TICKS:
            return
        self.clock_ticks.append(ClockTick(float(sim_time), int(step_id), time.time()))

    def add_sample(self, ego: dict[str, Any], sim_time: float) -> None:
        """按 10Hz 采样自车状态（供评估引擎消费）。

        V3.11.0：样本打标 sim_time/step_id/run_id（统一时钟契约，
        评估按 sim_time 排序去重，回放包可溯源到具体 run）。
        """
        if sim_time - self.last_sample_time < _SAMPLE_INTERVAL_S:
            return
        if len(self.samples) >= _MAX_SAMPLES:
            return
        self.last_sample_time = sim_time
        self.samples.append(
            {
                "time_stamp": sim_time,
                "timestamp": sim_time,
                "sim_time": float(ego.get("sim_time", sim_time)),
                "step_id": ego.get("step_id"),
                "run_id": self.record.run_id or None,
                "vehicle_speed": float(ego.get("velocity", 0.0)),
                "acceleration": (float(ego.get("acceleration", 0.0)), 0.0, 0.0),
                "steering": float(ego.get("steering", 0.0)),
                "x": float(ego.get("x", 0.0)),
                "y": float(ego.get("y", 0.0)),
            }
        )


def _ordered_samples(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """评估输入按 sim_time 排序去重（V3.11.0；旧样本回退 time_stamp）。

    同一 sim_time 的重复样本保留最后一条（重跑/重采样场景下后帧更新）。
    """
    keyed: dict[float, dict[str, Any]] = {}
    for sample in samples:
        raw = sample.get("sim_time", sample.get("time_stamp", sample.get("timestamp")))
        if raw is None:
            continue
        try:
            key = float(raw)
        except (TypeError, ValueError):
            continue
        keyed[key] = sample
    return [keyed[key] for key in sorted(keyed)]


def _float_samples(raw: Any) -> list[float]:
    """采样列表安全转 float（V3.11.0；非列表/非法元素跳过，不阻断评估）。"""
    if not isinstance(raw, (list, tuple)):
        return []
    result: list[float] = []
    for item in raw:
        try:
            value = float(item)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            result.append(value)
    return result


def _criteria_float(value: Any) -> Optional[float]:
    """平台可选判据阈值安全转 float（V3.11.0；None/非法返回 None 不参与裁决）。"""
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


class SimulationExecutor:
    """多引擎并行执行器（V3.11.0；单端点单 owner 语义不变）。

    Args:
        settings: 全局配置（CARLA/Kafka/Cloud/VIL/Execution）。
        adapter_settings: 适配器配置（产物目录/看门狗等）。
        store: 实例注册表。
        plane: 执行平面（可注入测试替身）。
    """

    def __init__(
        self,
        settings: HunterSimSettings,
        adapter_settings: AdapterSettings,
        store: InstanceStore,
        plane: ExecutionPlane,
    ) -> None:
        self._settings = settings
        self._adapter = adapter_settings
        self._store = store
        self._plane = plane
        self._queue: "queue.Queue[tuple[str, int]]" = queue.Queue()
        self._lock = threading.RLock()
        self._contexts: dict[str, _RunContext] = {}
        self._scene_instances: dict[str, str] = {}
        self._deadlines: dict[str, float] = {}
        self._stop_reasons: dict[str, str] = {}
        self._pause_requested: set[str] = set()
        # V3.11.0：worker 池（端点间并行）与选点/重排队状态
        self._workers: list[threading.Thread] = []
        self._endpoint_candidates: list[EngineEndpoint] = parse_engine_endpoints(
            settings.execution.engine_endpoints,
            settings.carla,
            settings.execution.max_engines,
        )
        configured_workers = int(getattr(settings.execution, "max_workers", 0) or 0)
        self._max_workers = max(1, configured_workers or len(self._endpoint_candidates))
        self._assigned_endpoints: dict[str, EngineEndpoint] = {}
        self._requeue_attempts: dict[str, int] = {}
        self._watchdog: Optional[threading.Thread] = None
        self._shutdown = threading.Event()
        self._evaluator = EvaluationEngine()
        # 传感器录制上传（复用 CloudConnector 的有界队列 + 后台线程）
        self._connector_lock = threading.Lock()
        self._connector: Optional[CloudConnector] = None
        self._last_retention_sweep = 0.0
        # 节点级结果回传（V2.0，simulation.{node_id}.result；惰性连接，全程 no-op 降级）
        self._result_lock = threading.Lock()
        self._result_producer: Optional[NodeResultProducer] = None

    # ── 生命周期 ────────────────────────────────────────────────────────────

    def start(self) -> None:
        """启动 worker 池与看门狗（V3.11.0：线程数=EXECUTION_MAX_WORKERS，缺省=端点数）。"""
        if any(worker.is_alive() for worker in self._workers):
            return
        self._shutdown.clear()
        self._workers = [
            threading.Thread(
                target=self._worker_loop,
                name=f"CarlaAdapterWorker-{index}",
                daemon=True,
            )
            for index in range(self._max_workers)
        ]
        self._watchdog = threading.Thread(
            target=self._watchdog_loop, name="CarlaAdapterWatchdog", daemon=True
        )
        for worker in self._workers:
            worker.start()
        self._watchdog.start()
        logger.info(
            f"Simulation executor started (workers={self._max_workers}, "
            f"engine_endpoints={len(self._endpoint_candidates)})"
        )

    def stop(self) -> None:
        """停止 worker 池、看门狗并释放执行平面。"""
        self._shutdown.set()
        workers = self._workers
        watchdog = self._watchdog
        for worker in workers:
            worker.join(timeout=5.0)
        if watchdog is not None:
            watchdog.join(timeout=5.0)
        self._workers = []
        self._watchdog = None
        self._stop_connector()
        self._stop_result_producer()
        try:
            self._plane.release_all()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Execution plane release_all failed: {exc}")
        logger.info("Simulation executor stopped")

    # ── 入队/控制 ───────────────────────────────────────────────────────────

    def submit(self, record: InstanceRecord, *, restart: bool = False) -> None:
        """把实例（按当前 revision）加入执行队列并立即返回。

        平台 ``submit_scenario`` 可能在实例运行中到达：``restart=True`` 时先停止
        当前运行器，工作线程随后按新 revision 重新装配（同一实例只跑最新版本；
        同场景不同 run/case_key 的实例可在不同端点并行）。
        """
        record.revision += 1
        record.status = PLATFORM_PENDING
        record.carla_status = "CREATED"
        record.message = None
        record.progress_percent = 0.0
        record.current_time_s = 0.0
        record.result = None
        record.finished_at = None
        record.watchdog_deadline = 0.0
        record.phase = ""
        self._store.update(record)
        with self._lock:
            self._requeue_attempts.pop(record.instance_id, None)
        if restart:
            self._interrupt(record.instance_id, "restart")
        self._queue.put((record.instance_id, record.revision))
        logger.info(
            f"Adapter instance queued: instance={record.instance_id}, "
            f"scene={record.scene_id}, revision={record.revision}"
        )

    def pause(self, instance_id: str) -> Optional[InstanceRecord]:
        """暂停实例（幂等）；终态实例原样返回。"""
        record = self._store.get(instance_id)
        if record is None or record.status in TERMINAL_STATUSES:
            return record
        with self._lock:
            self._pause_requested.add(instance_id)
            context = self._contexts.get(instance_id)
        if context is not None and context.runner is not None:
            try:
                context.runner.pause()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Pause failed for {instance_id}: {exc}")
        self._store.patch(
            instance_id,
            status=PLATFORM_RUNNING,
            carla_status="PAUSED",
            message="paused",
            phase="PAUSED",
        )
        return self._store.get(instance_id)

    def resume(self, instance_id: str) -> Optional[InstanceRecord]:
        """恢复实例（幂等）；终态实例原样返回。"""
        record = self._store.get(instance_id)
        if record is None or record.status in TERMINAL_STATUSES:
            return record
        with self._lock:
            self._pause_requested.discard(instance_id)
            context = self._contexts.get(instance_id)
        if context is not None and context.runner is not None:
            try:
                context.runner.resume()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Resume failed for {instance_id}: {exc}")
        self._store.patch(
            instance_id,
            status=PLATFORM_RUNNING,
            carla_status="RUNNING",
            message=None,
            phase="RUNNING",
        )
        return self._store.get(instance_id)

    def cancel(self, instance_id: str, reason: str = "canceled") -> Optional[InstanceRecord]:
        """停止实例并标记 canceled（幂等）。"""
        record = self._store.get(instance_id)
        if record is None or record.status in TERMINAL_STATUSES:
            return record
        with self._lock:
            self._pause_requested.discard(instance_id)
        self._interrupt(instance_id, "canceled")
        self._store.patch(
            instance_id,
            status=PLATFORM_CANCELED,
            carla_status="CANCELED",
            message=reason,
            finished_at=time.time(),
            phase="CLEANUP",
        )
        self._publish_node_result(instance_id)
        return self._store.get(instance_id)

    def frame_hub(self, instance_id: str) -> Optional[FrameHub]:
        """当前运行的传感器帧汇聚中心（无活动场景返回 None）。

        供控制面 MJPEG/截图端点取最新帧。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        return context.frame_hub if context is not None else None

    def detected_events(self, instance_id: str) -> list[dict[str, Any]]:
        """当前运行已检测到的场景事件（碰撞/偏离/超速等）。

        只读快照：事件由 ``EventDetector`` 有界缓冲持有；实例终态后运行器
        已释放，回退读终态快照（V3.8.18，旧版终态后面板永远为空）。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        if context is None or context.runner is None:
            return self._terminal_snapshot_items(instance_id, "events")
        return [_event_to_dict(event) for event in _detected_events(context.runner)]

    def actors(self, instance_id: str) -> list[dict[str, Any]]:
        """当前运行的交通参与者状态快照（可视化「参与者」面板）。

        数据来自 ``SceneRunnerService.actor_states()``（tick 线程 5Hz 缓存）：
        HTTP 线程不得直接访问 CARLA Actor。实例终态后回退读终态快照
        （V3.8.18）；未运行/未装配时返回空列表。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        if context is None or context.runner is None:
            return self._terminal_snapshot_items(instance_id, "actors")
        return _runner_actor_states(context.runner)

    def _terminal_snapshot_items(self, instance_id: str, key: str) -> list[dict[str, Any]]:
        """读终态快照中的 actors/events（无快照返回空列表，只读不抛异常）。"""
        try:
            record = self._store.get(instance_id)
        except Exception:  # noqa: BLE001  只读视图不得因存储瞬时异常 500
            return []
        if record is None or record.status not in TERMINAL_STATUSES:
            return []
        snapshot = (record.result or {}).get("terminal_snapshot") or {}
        items = snapshot.get(key) or []
        return [dict(item) for item in items if isinstance(item, dict)]

    def _persist_terminal_snapshot(self, context: _RunContext) -> None:
        """上下文释放前落终态快照（V3.8.18：参与者/事件面板终态不再空）。

        在 worker finally 释放 context 前调用：把运行器最后一帧缓存的
        参与者状态与已检测事件存入 ``result.terminal_snapshot``（追加字段，
        平台契约不受影响）。失败只告警不阻断收尾。
        """
        runner = context.runner
        if runner is None:
            return
        try:
            snapshot = {
                "actors": _runner_actor_states(runner),
                "events": [_event_to_dict(event) for event in _detected_events(runner)],
                "captured_at": time.time(),
            }
            record = self._store.get(context.record.instance_id)
            result = dict((record.result if record is not None else None) or {})
            result["terminal_snapshot"] = snapshot
            self._store.patch(context.record.instance_id, result=result)
        except Exception as exc:  # noqa: BLE001  快照失败不影响终态收尾
            logger.warning(f"Terminal snapshot persist failed for {context.record.instance_id}: {exc}")

    def ros_status(self, instance_id: str) -> dict[str, Any]:
        """当前运行的 ROS2 桥接状态（未启用时 ``enabled=False``）。

        Returns:
            ``{enabled, reason, topics:{topic: 已发布条数}}``；无活动场景返回禁用态。
            V3.8.18：``reason`` 区分 disabled（sensors[].ros_enabled 未开）/
            unavailable（rclpy 缺失或初始化失败）/ enabled，面板不再笼统
            显示「桥接未启用」。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        bridge = context.ros_bridge if context is not None else None
        if bridge is None:
            reason = context.ros_reason if context is not None else "disabled"
            return {"enabled": False, "reason": reason, "topics": {}}
        counter = getattr(bridge, "message_counts", None)
        counts = dict(counter) if isinstance(counter, dict) else {}
        return {
            "enabled": bool(getattr(bridge, "is_initialized", False)),
            "reason": "enabled",
            "topics": counts,
        }

    def sensor_diagnostics(self, instance_id: str) -> dict[str, Any]:
        """传感器诊断快照（V3.8.18：每流丢帧计数与标称帧率）。

        只读视图：运行器已释放/未装配时返回空字典，不抛异常。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        runner = context.runner if context is not None else None
        getter = getattr(runner, "sensor_diagnostics", None)
        if not callable(getter):
            return {"dropped": {}, "nominal_fps": {}}
        try:
            raw = getter()
        except Exception:  # noqa: BLE001  只读视图不得因运行器释放而 500
            return {"dropped": {}, "nominal_fps": {}}
        if not isinstance(raw, dict):
            return {"dropped": {}, "nominal_fps": {}}
        return {
            "dropped": dict(raw.get("dropped") or {}),
            "nominal_fps": dict(raw.get("nominal_fps") or {}),
        }

    def control_diagnostics(self, instance_id: str) -> dict[str, Any]:
        """自车控制源诊断（V3.9.0：脚本 / EdgeLink + 看门狗刹停态）。

        只读视图：运行器已释放/未装配时返回 ``source="script"``，不抛异常。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        runner = context.runner if context is not None else None
        getter = getattr(runner, "control_diagnostics", None)
        if not callable(getter):
            return {"source": "script"}
        try:
            raw = getter()
        except Exception:  # noqa: BLE001  只读视图不得因运行器释放而 500
            return {"source": "script"}
        return dict(raw) if isinstance(raw, dict) else {"source": "script"}

    def edge_link_status(self, instance_id: str) -> dict[str, Any]:
        """真 SIL 边缘链路状态（V3.9.0，三方互联面板数据源）。

        未装配时 ``enabled=False``；装配后透传 ``EdgeLinkRuntime.stats``
        （链路年龄/控制回传频率/看门狗态/馈送速率）并合并运行器侧控制诊断。
        """
        with self._lock:
            context = self._contexts.get(instance_id)
        link = context.edge_link if context is not None else None
        if link is None:
            return {"enabled": False, "control_source": "script"}
        try:
            stats = dict(link.stats)
        except Exception:  # noqa: BLE001  只读视图不得因链路释放而 500
            return {"enabled": False, "control_source": "script"}
        stats["control"] = self.control_diagnostics(instance_id)
        return stats

    def sim_data_status(self, instance_id: str) -> dict[str, Any]:
        """平台数据上行（SimDataProducer）失败计数快照（V3.12.8）。

        V3.12.8 真 SIL 现场发现 broker/生产者异常时失败只进日志、面板不可见。
        「上行错误」行目前在 EdgeLink 卡片只能看到 edge_sensor 通道，这里补上
        sim_status/telemetry/metrics 通道（sensor_data Topic）的同步/异步失败
        与缓冲丢弃计数，保证失败至少在面板可见一次。
        """
        fallback: dict[str, Any] = {
            "enabled": False,
            "send_errors": 0,
            "async_errors": 0,
            "buffer_dropped": 0,
            "buffer_size": 0,
        }
        with self._lock:
            context = self._contexts.get(instance_id)
        sim_id = getattr(context.record, "sim_id", "") if context is not None else ""
        producer = (
            self._plane.producer_for_sim_id(sim_id)
            if sim_id and hasattr(self._plane, "producer_for_sim_id")
            else None
        )
        if producer is None:
            return fallback
        getter = getattr(producer, "stats", None)
        if not callable(getter):
            return fallback
        try:
            raw = getter()
        except Exception:  # noqa: BLE001  只读视图不得因瞬时异常 500
            return fallback
        if not isinstance(raw, dict):
            return fallback
        stats = dict(raw)
        # producer.stats() 不带 enabled 字段：有 producer 即视为已接入
        stats.setdefault("enabled", True)
        return stats

    def _interrupt(self, instance_id: str, reason: str) -> None:
        """登记中断原因并停止当前运行器（不持锁调用 CARLA）。"""
        with self._lock:
            self._stop_reasons[instance_id] = reason
            context = self._contexts.get(instance_id)
        if context is not None and context.runner is not None:
            try:
                context.runner.stop(timeout_s=2.0)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Stop ({reason}) failed for {instance_id}: {exc}")

    # ── 工作线程 ────────────────────────────────────────────────────────────

    def _worker_loop(self) -> None:
        """worker 池消费队列；邻近 revision 被合并（同一实例只跑最新场景）。

        V3.11.0：出队先经 ``EnginePool.pick_free_endpoint`` 选点（地图亲和），
        无空闲端点 → 指数退避重排队而非 ``EngineUnavailable`` 失败；
        并行发生在端点之间，单端点单 owner（carla_mailbox busy 语义）不变。
        """
        while not self._shutdown.is_set():
            try:
                instance_id, revision = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                record = self._store.get(instance_id)
                if record is None or record.revision != revision:
                    continue
                if record.status in TERMINAL_STATUSES:
                    continue
                endpoint = self._pick_endpoint(record)
                if endpoint is None:
                    self._requeue(record)
                    continue
                with self._lock:
                    self._assigned_endpoints[instance_id] = endpoint
                self._run(record)
            except SceneMappingError as exc:
                self._fail_instance(instance_id, exc.code)
            except Exception as exc:  # noqa: BLE001  单实例失败不拖垮工作线程
                logger.error(f"Adapter worker crashed on {instance_id}: {exc}", exc_info=True)
                self._fail_instance(instance_id, f"adapter_internal_error:{type(exc).__name__}")
            finally:
                with self._lock:
                    self._contexts.pop(instance_id, None)
                    self._deadlines.pop(instance_id, None)
                    self._stop_reasons.pop(instance_id, None)
                    self._pause_requested.discard(instance_id)
                    self._assigned_endpoints.pop(instance_id, None)
                    for scene_id, mapped in list(self._scene_instances.items()):
                        if mapped == instance_id:
                            self._scene_instances.pop(scene_id, None)
                latest = self._store.get(instance_id)
                if latest is None or latest.status in TERMINAL_STATUSES:
                    with self._lock:
                        self._requeue_attempts.pop(instance_id, None)

    def _pick_endpoint(self, record: InstanceRecord) -> Optional[EngineEndpoint]:
        """为实例挑一个空闲引擎端点（同地图优先；全忙返回 None）。

        执行平面替身无租约池时退化为声明顺序首端点（兼容单引擎测试桩）。
        """
        pool = getattr(self._plane, "pool", None)
        picker = getattr(pool, "pick_free_endpoint", None)
        if not callable(picker):
            return self._endpoint_candidates[0] if self._endpoint_candidates else None
        picked = picker(self._endpoint_candidates, prefer_map_id=_requested_map_id(record))
        return cast(Optional[EngineEndpoint], picked)

    def _requeue(self, record: InstanceRecord) -> bool:
        """引擎全忙：指数退避后重新入队（返回 False 表示重试耗尽已落 FAILED）。"""
        instance_id = record.instance_id
        with self._lock:
            attempts = self._requeue_attempts.get(instance_id, 0) + 1
            self._requeue_attempts[instance_id] = attempts
        if attempts > _MAX_REQUEUE_ATTEMPTS:
            self._fail_instance(instance_id, "execution_unavailable:engine_busy_timeout")
            return False
        delay = min(_REQUEUE_MAX_DELAY_S, _REQUEUE_BASE_DELAY_S * (2 ** (attempts - 1)))
        try:
            self._store.patch(
                instance_id,
                carla_status="QUEUED",
                message=f"engine busy, retry in {delay:.1f}s (attempt {attempts})",
            )
        except Exception as exc:  # noqa: BLE001  排队态回写失败不阻断重排队
            logger.debug(f"Requeue state persist failed for {instance_id}: {exc}")
        timer = threading.Timer(
            delay, self._queue.put, args=((instance_id, record.revision),)
        )
        timer.daemon = True
        timer.start()
        logger.info(
            f"Adapter instance requeued (all engines busy): instance={instance_id}, "
            f"attempt={attempts}, delay={delay:.1f}s"
        )
        return True

    def _run(self, record: InstanceRecord) -> None:
        """装配并运行单个实例（阻塞直到场景结束/失败/取消）。"""
        instance_id = record.instance_id
        mode = resolve_mode(record.mode or "sil", "sil")

        scene = map_scene_config(
            record.scene_config,
            scene_id=record.scene_id,
            scene_name=record.scene_name,
            mode=mode,
            default_duration_seconds=self._adapter.default_duration_seconds,
            max_duration_seconds=self._adapter.max_scene_seconds,
            quality=_quality_of(record),
        )
        if self._is_stale(record):
            logger.info(
                f"Adapter instance superseded before loading: instance={instance_id}, "
                f"revision={record.revision}"
            )
            return

        started_at = time.time()
        self._store.patch(
            instance_id,
            status=PLATFORM_PENDING,
            carla_status="LOADING",
            message="loading",
            total_time_s=scene.duration_seconds,
            actors_count=len(scene.traffic_participants) + 1,
            started_at=started_at,
            finished_at=None,
            watchdog_deadline=started_at + self._adapter.watchdog_timeout(
                scene.duration_seconds
            ),
        )

        context = _RunContext(record=self._store.get(instance_id) or record, scene=scene)
        with self._lock:
            self._contexts[instance_id] = context
            self._scene_instances[scene.scene_id] = instance_id
            self._deadlines[instance_id] = started_at + self._adapter.watchdog_timeout(
                scene.duration_seconds
            )

        # 传感器出口：FrameHub 总是创建（画面回传），录制器按 sensors[].record 打开，
        # ROS2 桥接仅在 sensors[].ros_enabled 时惰性创建（rclpy 缺失时降级为 None）
        context.frame_hub = FrameHub()
        self._start_recording(context)
        # ROS2 桥接：构造后必须 initialize() 才会真正建 publisher，否则是静默死代码
        ros_bridge = self._ros_bridge_for(scene)
        context.ros_bridge = ros_bridge
        # V3.8.18：记录桥接状态原因（面板区分「未启用」与「不可用」）
        if ros_bridge is not None:
            context.ros_reason = "enabled"
        elif any(
            spec.ros_enabled
            for spec in getattr(scene, "sensors", [])
            if spec.enabled
        ):
            context.ros_reason = "unavailable"
        else:
            context.ros_reason = "disabled"

        vil: Optional[VILRuntime] = None
        edge_link: Optional[EdgeLinkRuntime] = None
        try:
            hooks: dict[str, Any] = {
                "sample_sink": context.add_sample,
                "frame_hub": context.frame_hub,
                "recorder": context.recorder,
                "ros_bridge": ros_bridge,
                "screenshot_quality": self._adapter.screenshot_quality,
                "stream_max_width": self._adapter.stream_max_width,
            }
            # V3.11.0：每 tick 记录时钟三元组（回放包）；桥接可用时同步广播 ROS /clock
            publish_clock = getattr(ros_bridge, "publish_clock", None)

            def _clock_tick(sim_time: float, step_id: int) -> None:
                context.add_clock_tick(sim_time, step_id)
                if callable(publish_clock):
                    publish_clock(sim_time)

            hooks["clock_hook"] = _clock_tick
            if mode is SimMode.VIL:
                vil = VILRuntime(
                    self._settings,
                    sim_id=record.sim_id,
                    vehicle_id=record.vehicle_id,
                    vil_config=record.vil_config,
                    runner_provider=lambda: self._plane.get_runner(instance_id),
                    # V3.11.0：标定版本/运行 ID 随下行约束透传（车端绑定与复现）
                    calib_version=record.calib_version,
                    run_id=record.run_id,
                )
                context.vil = vil
                hooks["pose_driver"] = vil.step
                hooks["status_provider"] = vil.status_override
            elif mode is SimMode.SIL:
                # V3.9.0 真 SIL：mode 仍是 SIL（平台契约不变），由 EdgeLinkSettings.enabled
                # 决定是否装配边缘链路；场景 extra_params.edge_link 可逐场景覆盖。
                edge_config = _edge_link_override(scene)
                enabled = self._settings.edge_link.enabled
                if edge_config is not None and "enabled" in edge_config:
                    enabled = bool(edge_config["enabled"])
                if enabled:
                    edge_link = EdgeLinkRuntime(
                        self._settings,
                        sim_id=record.sim_id,
                        runner_provider=lambda: self._plane.get_runner(instance_id),
                        scene_id=scene.scene_id,
                        map_id=scene.map_id,
                        edge_config=edge_config,
                        # V3.11.0：boot 会话帧透传 run/标定/种子（车端绑定与复现）
                        run_id=record.run_id,
                        calib_version=record.calib_version,
                        seed=record.seed,
                    )
                    context.edge_link = edge_link
                    hooks["control_driver"] = edge_link.step
                    hooks["status_provider"] = edge_link.status_override
                    hooks["edge_link_sink"] = edge_link.publish_sensor
                    # V3.12.3：各流上行限频表（采集回调早筛，超频帧不拷贝不入队）
                    hooks["edge_link_fps"] = edge_link.frame_fps_map
                    # V3.12.4：场景 setup 生成的 SIL 航点登记（boot 帧 meta.waypoints）
                    hooks["edge_link_waypoints_sink"] = edge_link.set_waypoints
                    # 平台契约用精简段（完整诊断走 viz 只读端点，不进 10Hz 上行报文）
                    hooks["edge_link_stats"] = edge_link.summary

            plane_instance = self._plane_instance(record, scene)
            runner = self._plane.ensure_runner(
                plane_instance,
                # V3.11.0：回调绑定实例 ID（同场景多实例并行时不再按 scene_id 反查）
                on_state_change=lambda snapshot, _iid=instance_id: self._on_state_change(
                    snapshot, _iid
                ),
                on_event=None,
                runner_hooks=hooks,
            )
            context.runner = runner
            if self._is_stale(record) or self._stop_reason_of(instance_id):
                return
            # V3.11.0：PREPARING 阶段——load_scene 内部先幂等清理上一场景残留
            # Actor（_load_scene_impl → _cleanup）；失败/超时/取消均由 finally
            # 的 plane.release → runner.destroy 走同一幂等清理路径
            self._store.patch(instance_id, phase="PREPARING")
            runner.load_scene(scene, seed=record.seed, case_key=record.case_key)
            if self._is_stale(record) or self._stop_reason_of(instance_id):
                return
            if vil is not None:
                vil.start()
            if edge_link is not None:
                # Kafka 不可达 → KafkaConnectionError，由下方 except 链落 _fail_instance
                # 快速失败并明确报错，绝不静默回退脚本自车（避免「假 SIL」）
                edge_link.start()
            runner.start()
            with self._lock:
                self._requeue_attempts.pop(instance_id, None)
            if self._pause_requested_of(instance_id):
                runner.pause()
                self._store.patch(
                    instance_id,
                    status=PLATFORM_RUNNING,
                    carla_status="PAUSED",
                    message="paused",
                    phase="RUNNING",
                )
            else:
                self._store.patch(
                    instance_id,
                    status=PLATFORM_RUNNING,
                    carla_status="RUNNING",
                    message=None,
                    progress_percent=0.0,
                    current_time_s=0.0,
                    phase="RUNNING",
                )
            self._await_completion(context)
        except SceneMappingError as exc:
            self._fail_instance(instance_id, exc.code)
        except CalibrationMismatchError as exc:
            # V3.11.0：标定版本不一致直接 FAILED，不静默执行
            self._fail_instance(instance_id, f"calibration_mismatch:{exc}")
        except (ConfigurationError, CarlaSimulationError) as exc:
            self._fail_instance(instance_id, f"scene_error:{exc}")
        except (ExecutionUnavailable, EngineUnavailable) as exc:
            # V3.11.0：端点被占（选点与租用间的竞态）→ 退避重排队；
            # 其余装配失败（无客户端/地图加载失败）仍快速失败
            if _is_busy_error(exc) and self._requeue(record):
                return
            self._fail_instance(instance_id, f"execution_unavailable:{exc}")
        except Exception as exc:  # noqa: BLE001  引擎不可用/装载失败
            logger.warning(f"Instance {instance_id} assembly failed: {exc}")
            self._fail_instance(instance_id, f"execution_unavailable:{exc}")
        finally:
            self._close_recording(context)
            self._shutdown_ros_bridge(context)
            if vil is not None:
                vil.stop()
            if edge_link is not None:
                edge_link.stop()
            # V3.8.18：必须在 plane.release 销毁运行器前落终态快照，
            # 否则参与者/事件缓存已清空，面板终态永远为空。
            self._persist_terminal_snapshot(context)
            try:
                self._plane.release(instance_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Release failed for {instance_id}: {exc}")
            # 管理面必须停在「空闲等待下发」而不是退出：日志里没有这一行而
            # 进程随后消失，说明收尾路径把进程带崩了（CARLA 原生 fail-fast）
            logger.info(f"Manager idle: waiting for next scene (instance={instance_id})")
            # V3.11.0：终态收尾阶段透出 CLEANUP（FAILED 保留 ERROR，重排队保持原 phase）
            # 注意：必须在 idle 锚点日志之后，保证 release 后日志时序与 V3.5.4 契约一致
            try:
                current = self._store.get(instance_id)
                if (
                    current is not None
                    and current.status in TERMINAL_STATUSES
                    and current.status != PLATFORM_FAILED
                ):
                    self._store.patch(instance_id, phase="CLEANUP")
            except Exception as exc:  # noqa: BLE001  phase 回写失败不影响收尾
                logger.debug(f"Cleanup phase persist failed for {instance_id}: {exc}")

    def _stop_reason_of(self, instance_id: str) -> str:
        """当前实例的中断原因（无则空串）。"""
        with self._lock:
            return self._stop_reasons.get(instance_id, "")

    def _is_stale(self, record: InstanceRecord) -> bool:
        """记录是否已被更新的 revision 取代（场景重新下发）。"""
        latest = self._store.get(record.instance_id)
        return latest is None or latest.revision != record.revision

    def _pause_requested_of(self, instance_id: str) -> bool:
        """实例是否在装配期间收到暂停请求。"""
        with self._lock:
            return instance_id in self._pause_requested

    def _await_completion(self, context: _RunContext) -> None:
        """等待运行器线程结束，期间落库进度并发布终态结果。"""
        instance_id = context.record.instance_id
        runner = context.runner
        while not self._shutdown.is_set():
            if self._stop_reason_of(instance_id):
                break
            if not _runner_alive(runner):
                break
            self._renew_lease(instance_id)
            self._persist_progress(context)
            self._enforce_disk_gate(context)
            time.sleep(0.2)

        # 录制收尾：成功/失败/取消/看门狗路径均到达此处（幂等）
        context.record_stats = self._close_recording(context)

        if self._shutdown.is_set():
            return
        reason = self._stop_reason_of(instance_id)
        if reason == "restart":
            # 平台重新下发场景：不写终态，工作线程会立即消费新 revision
            logger.info(f"Instance {instance_id} interrupted for scenario restart")
            return
        if reason == "canceled":
            self._store.patch(
                instance_id,
                status=PLATFORM_CANCELED,
                carla_status="CANCELED",
                message="canceled",
                finished_at=time.time(),
            )
            self._maybe_upload_on_failure(context)
            return
        if reason == "watchdog_timeout":
            self._fail_instance(instance_id, "watchdog_timeout")
            self._maybe_upload_on_failure(context)
            return
        if reason == "lease_expired":
            # V3.11.0：看门狗已回收 stale 租约并落 FAILED，此处只做录制收尾
            self._maybe_upload_on_failure(context)
            return
        snapshot = _safe_snapshot(runner)
        if snapshot is not None and snapshot.status.value == "failed":
            self._fail_instance(instance_id, snapshot.error_message or "scene_failed")
            self._maybe_upload_on_failure(context)
            return
        self._complete_instance(context, snapshot)

    def _renew_lease(self, instance_id: str) -> None:
        """运行中周期续租引擎心跳（V3.11.0；平面替身无心跳方法时安全跳过）。"""
        heartbeat = getattr(self._plane, "heartbeat", None)
        if not callable(heartbeat):
            return
        try:
            heartbeat(instance_id)
        except Exception as exc:  # noqa: BLE001  续租失败不阻断运行，看门狗兜底
            logger.debug(f"Lease heartbeat failed for {instance_id}: {exc}")

    # ── 结果与发布 ──────────────────────────────────────────────────────────

    def _complete_instance(
        self, context: _RunContext, snapshot: Optional[SceneStateSnapshot]
    ) -> None:
        """场景正常结束：评估、写产物、发布 sim_metrics/artifact。"""
        record = context.record
        instance_id = record.instance_id
        # V3.11.0：已被看门狗/取消落终态的实例不再覆写为 SUCCEEDED
        # V3.12.13：兼容旧版终态竞态残留——状态曾被进度/状态回调提前写成
        # succeeded 但 result 缺 evaluation（/viz 显示“无评估结果”）；此类记录
        # 继续走完评估/产物/发布并覆写终态，其余终态（failed/canceled/已有评估）
        # 仍保持幂等不覆写。
        current = self._store.get(instance_id)
        if current is not None and current.status in TERMINAL_STATUSES:
            existing = current.result if isinstance(current.result, dict) else {}
            existing_eval = existing.get("evaluation")
            has_eval = isinstance(existing_eval, dict) and bool(existing_eval)
            if current.status != PLATFORM_SUCCEEDED or has_eval:
                return
            logger.warning(
                "Instance %s already succeeded without evaluation result; "
                "re-evaluating to repair legacy race residue",
                instance_id,
            )
        elapsed = snapshot.elapsed_seconds if snapshot is not None else record.total_time_s
        evaluation = self._evaluate(context, completed=True)
        artifacts = self._write_artifacts(context, evaluation)
        # V3.11.0：自包含回放包（manifest + 时钟日志，随 artifacts 上传与回传引用）
        artifacts.extend(self._write_replay_bundle(context, evaluation.to_dict()))
        passed = bool(evaluation.passed)
        # V3.12.8：终态不再恒为 succeeded——FAILED/INVALID 落为 failed 并输出原因
        # （不再只凭 elapsed≥duration 就判 succeeded；SIL 完成度/安全/数据质量
        # 任一不达标均落 failed 并带 reasons，便于平台与面板直接定位）。
        failure_reasons: list[str] = []
        if not passed:
            if evaluation.verdict == "INVALID":
                failure_reasons = list(evaluation.invalid_reasons)
            else:
                sil_reasons = evaluation.success_criteria.get("sil_completion_reasons")
                if isinstance(sil_reasons, list):
                    failure_reasons = [str(item) for item in sil_reasons]
        message = (
            None
            if passed
            else f"evaluation {evaluation.verdict}: "
            + (",".join(failure_reasons) if failure_reasons else "criteria_failed")
        )
        result = {
            "success": passed,
            "success_criteria_result": evaluation.success_criteria,
            "evaluation": evaluation.to_dict(),
            # V3.12.0：三态判定与 INVALID 原因（PASSED/FAILED/INVALID）
            "verdict": evaluation.verdict,
            "invalid_reasons": list(evaluation.invalid_reasons),
            # V3.12.8：失败原因摘要（INVALID 为无效原因，FAILED 为 SIL 完成度原因）
            "failure_reasons": failure_reasons,
            "artifacts": [artifact.to_public() for artifact in artifacts],
            "replay_manifest": next(
                (
                    artifact.object_key
                    for artifact in artifacts
                    if artifact.name == "replay_manifest.json"
                ),
                None,
            ),
        }
        self._store.patch(
            instance_id,
            status=PLATFORM_SUCCEEDED if passed else PLATFORM_FAILED,
            carla_status="COMPLETED" if passed else "FAILED",
            message=message,
            progress_percent=100.0,
            current_time_s=round(elapsed, 3),
            finished_at=time.time(),
            result=result,
            watchdog_deadline=0,
        )
        self._upload_recording(context)
        self._publish(record, evaluation, artifacts)
        self._publish_node_result(instance_id)
        logger.info(f"Instance completed: {instance_id}, passed={passed}")

    def _fail_instance(self, instance_id: str, message: str) -> None:
        """标记 failed（保持平台可读的失败原因）。"""
        record = self._store.get(instance_id)
        if record is None or record.status in TERMINAL_STATUSES:
            return
        self._store.patch(
            instance_id,
            status=PLATFORM_FAILED,
            carla_status="FAILED",
            message=message,
            finished_at=time.time(),
            watchdog_deadline=0,
            phase="ERROR",
        )
        logger.warning(f"Adapter instance failed: {instance_id}: {message}")
        self._publish_node_result(instance_id)

    def _evaluate(
        self, context: _RunContext, completed: bool
    ) -> SceneEvaluationResult:
        """用已采样轨迹与事件计算评估结果。

        V3.8.4：接入平台成功判据（success_criteria）与自车-参与者最小距离采样，
        速度偏差以场景期望初速为基准，避免硬编码 10 m/s 与空采样导致的假通过。
        V3.8.8：透传 desired_speed_ms，使偏差判据双边化（长时间停驶/爬行不再
        因 max_speed ≤ limit 而假通过，实机 SCN-2085 冻结 214s 仍 passed=True）。
        """
        runner = context.runner
        events = [_event_to_dict(event) for event in _detected_events(runner)]
        collisions = [event for event in events if event.get("event_type") == "collision"]
        criteria = dict(context.scene.extra_params.get("success_criteria") or {})
        min_safe = criteria.get("min_safe_distance")
        max_dev = criteria.get("max_speed_deviation")
        desired_speed = float(context.scene.ego_vehicle.initial_speed_ms)
        # V3.9.3：SIL 期望速度口径显式化——真 SIL 下车端全栈（mapping cruise 上限等）
        # 决定实际巡航行速，与场景 initial_speed_ms 不一定相等。平台/场景可在
        # success_criteria 用 desired_speed_ms（或 target_speed_ms）显式对齐；
        # 未下发时保持 initial_speed_ms 并 WARN，避免「车端按自身限速稳定巡航却判
        # 欠速失败」被误读为被测系统缺陷。
        explicit_desired = criteria.get("desired_speed_ms", criteria.get("target_speed_ms"))
        if explicit_desired is not None:
            try:
                parsed_desired = float(explicit_desired)
            except (TypeError, ValueError):
                parsed_desired = 0.0
            if parsed_desired > 0.0:
                desired_speed = parsed_desired
        elif context.edge_link is not None and desired_speed > 0.0:
            logger.warning(
                "edge_eval_desired_speed: SIL 评估未下发 success_criteria.desired_speed_ms，"
                "沿用场景 initial_speed_ms=%.2f m/s；若与车端巡航上限不一致，请在"
                "success_criteria 显式下发 desired_speed_ms 对齐，避免欠速误判",
                desired_speed,
            )
        raw_samples = getattr(runner, "min_distance_samples", None)
        min_distances = (
            [float(v) for v in raw_samples] if isinstance(raw_samples, (list, tuple)) else []
        )
        # V3.11.0：TTC/THW/跟踪采样同源喂入三组指标（自定义场景缺省空）；
        # 孪生帧取 VILRuntime 一致性采样，评估端按 sim_time 与 ego 插值对齐
        ttc_samples = _float_samples(getattr(runner, "ttc_samples", None))
        thw_samples = _float_samples(getattr(runner, "thw_samples", None))
        raw_tracking = getattr(runner, "tracking_samples", None)
        tracking_samples = (
            [dict(item) for item in raw_tracking if isinstance(item, dict)]
            if isinstance(raw_tracking, (list, tuple))
            else []
        )
        twin_samples: list[dict[str, Any]] = []
        if context.vil is not None:
            try:
                twin_samples = list(context.vil.consistency_samples)
            except Exception:  # noqa: BLE001  诊断读取失败不阻断评估
                twin_samples = []
        # V3.9.1：SIL_EDGE 下把控制帧参与度交给评估裁决（0 帧 = 车端整场未接入，
        # 自车被看门狗刹停，评估结论不可用）。未装配边缘链路时为 None，不参与裁决。
        edge_control_frames: Optional[int] = None
        # V3.12.0：边缘链路数据质量摘要（S-B2 三态判定输入）；未装配/读取失败为 None
        data_quality: Optional[dict[str, Any]] = None
        # V3.12.8：真 SIL 完成度快照（航点进度/偏道/卡滑），供应评估裁决
        # （仅边缘链路 SIL 启用；非 SIL 脚本场景不参与，避免误伤旧场景判定）
        sil_completion: Optional[dict[str, Any]] = None
        if context.edge_link is not None:
            get_sil = getattr(runner, "sil_completion_snapshot", None)
            if callable(get_sil):
                try:
                    raw_sil = get_sil()
                    if isinstance(raw_sil, dict) and raw_sil:
                        sil_completion = raw_sil
                except Exception:  # noqa: BLE001  快照读取失败不阻断评估
                    sil_completion = None
            try:
                edge_control_frames = int(context.edge_link.stats.get("control_received", 0) or 0)
            except Exception:  # noqa: BLE001  诊断读取失败不阻断评估
                edge_control_frames = 0
            try:
                # V3.12.1（H3）：评估前先冻结数据质量快照，收尾耗时不影响停滞判定
                freeze = getattr(context.edge_link, "freeze_quality", None)
                if callable(freeze):
                    try:
                        freeze()
                    except Exception:  # noqa: BLE001  冻结失败退回实时读取
                        pass
                raw_quality = getattr(context.edge_link, "data_quality", None)
                if isinstance(raw_quality, dict):
                    data_quality = raw_quality
            except Exception:  # noqa: BLE001  质量读取失败不阻断评估
                data_quality = None
            if edge_control_frames == 0:
                logger.warning(
                    "edge_control_unavailable: 车端整场未回传 /cmd_vel（控制帧 0），"
                    "自车全程断流刹停，评估判 fail（SIL 结论不可用）"
                )
        return self._evaluator.evaluate_scene(
            scene_id=context.scene.scene_id,
            vehicle_states=_ordered_samples(context.samples),
            events=events,
            collision_events=collisions,
            ttc_samples=ttc_samples,
            min_distances=min_distances,
            speed_limit_ms=desired_speed if desired_speed > 0 else 10.0,
            scene_duration_s=context.scene.duration_seconds,
            completed=completed,
            min_safe_distance_m=float(min_safe) if min_safe is not None else None,
            max_speed_deviation_ms=float(max_dev) if max_dev is not None else None,
            desired_speed_ms=desired_speed if desired_speed > 0 else None,
            edge_control_frames=edge_control_frames,
            # V3.11.0：三组拆分指标与新增可选判据
            thw_samples=thw_samples,
            tracking_samples=tracking_samples,
            twin_samples=twin_samples,
            min_thw_s=_criteria_float(criteria.get("min_thw_s")),
            max_tracking_error_m=_criteria_float(criteria.get("max_tracking_error_m")),
            max_twin_pose_error_m=_criteria_float(criteria.get("max_twin_pose_error_m")),
            # V3.12.0：数据质量输入（None 时保持旧行为，不判 INVALID）
            data_quality=data_quality,
            # V3.12.8：真 SIL 完成度判据（非 SIL/无航点快照时为空，不参与裁决）
            sil_completion=sil_completion,
            max_lane_offset_m=_criteria_float(criteria.get("max_lane_offset_m")),
        )

    def _write_artifacts(
        self, context: _RunContext, evaluation: SceneEvaluationResult
    ) -> list[ArtifactResult]:
        """写 mapping.json/eval.json/events.jsonl/run.log（上传失败不阻断）。"""
        record = context.record
        current = self._store.get(record.instance_id) or record
        manager = ArtifactManager(
            self._settings.cloud,
            artifacts_dir=self._adapter.artifacts_dir,
            bucket=self._adapter.artifact_bucket,
            sim_id=record.sim_id,
            scene_id=record.scene_id,
        )
        mapping = dict(context.scene.extra_params.get("mapping_report") or {})
        warning_counts = mapping.get("warning_counts") or {}
        actors = mapping.get("actors") or {}
        events = mapping.get("events") or {}
        artifacts = [
            manager.write_json("mapping.json", mapping),
            manager.write_json("eval.json", evaluation.to_dict()),
            manager.write_jsonl(
                "events.jsonl", [_event_to_dict(event) for event in _detected_events(context.runner)]
            ),
            manager.write_text(
                "run.log",
                "\n".join(
                    [
                        f"sim_id={record.sim_id}",
                        f"scene_id={record.scene_id}",
                        f"instance_id={record.instance_id}",
                        f"status={current.status}",
                        f"message={current.message or ''}",
                        f"actors_declared={actors.get('declared', 0)}",
                        f"actors_mapped={actors.get('mapped', 0)}",
                        f"actors_by_type={actors.get('by_actor_type', {})}",
                        f"events_total={events.get('total', 0)}",
                        f"events_runtime={events.get('runtime_evaluable', 0)}",
                        f"events_disabled={events.get('disabled', 0)}",
                        f"mapping_warnings={warning_counts}",
                        *[
                            f"mapping_warning {warning.get('code', '')} "
                            f"{warning.get('detail', '')}".rstrip()
                            for warning in (mapping.get("warnings") or [])[:100]
                        ],
                    ]
                )
                + "\n",
            ),
        ]
        return artifacts

    def _write_replay_bundle(
        self, context: _RunContext, evaluation: Optional[dict[str, Any]]
    ) -> list[ArtifactResult]:
        """写自包含回放包（V3.11.0；manifest + 逐 tick 时钟日志）。"""
        record = context.record
        manager = ArtifactManager(
            self._settings.cloud,
            artifacts_dir=self._adapter.artifacts_dir,
            bucket=self._adapter.artifact_bucket,
            sim_id=record.sim_id,
            scene_id=record.scene_id,
        )
        with self._lock:
            endpoint = self._assigned_endpoints.get(record.instance_id)
        builder = ReplayBundleBuilder(self._settings, self._adapter)
        return builder.build(
            manager,
            record=self._store.get(record.instance_id) or record,
            scene=context.scene,
            clock_ticks=context.clock_ticks,
            evaluation=evaluation,
            record_stats=context.record_stats,
            endpoint=endpoint,
        )

    def _publish(
        self,
        record: InstanceRecord,
        evaluation: SceneEvaluationResult,
        artifacts: list[ArtifactResult],
    ) -> None:
        """发布 sim_metrics 与 artifact（无 producer 时安全跳过）。"""
        producer = self._plane.producer_for_sim_id(record.sim_id)
        if producer is None:
            logger.debug(f"No SimDataProducer for sim_id={record.sim_id}, skip metrics/artifacts")
            return
        try:
            from hunter_sim.cloud.sim_data_mapper import build_sim_metrics  # noqa: PLC0415

            metrics = build_sim_metrics(
                sim_id=record.sim_id,
                vehicle_id=record.vehicle_id or None,
                scene_id=record.scene_id,
                seq=producer.next_seq(),
                ts=time.time(),
                grade=(evaluation.grade.value if evaluation.grade is not None else None),
                passed=evaluation.passed,
                safety=evaluation.safety.to_dict(),
                efficiency=evaluation.efficiency.to_dict(),
                comfort=evaluation.comfort.to_dict(),
                task={
                    "completion_rate": evaluation.efficiency.completion_rate,
                    "scene_duration_s": evaluation.efficiency.scene_duration_s,
                },
                success_criteria_result=evaluation.success_criteria,
                takeover_required=evaluation.takeover,
                # V3.12.0：三态判定与数据质量（非 None 时写入 payload/信封）
                verdict=evaluation.verdict,
                invalid_reasons=list(evaluation.invalid_reasons),
                data_quality=(evaluation.data_quality or None),
                quality=(evaluation.data_quality or None),
            )
            producer.publish_metrics(metrics)
            for artifact in artifacts:
                producer.publish_artifact(
                    name=artifact.name,
                    bucket=self._adapter.artifact_bucket,
                    object_key=artifact.object_key,
                    size_bytes=artifact.size_bytes,
                    sha256=artifact.sha256,
                    media_type=artifact.media_type,
                    vehicle_id=record.vehicle_id or None,
                    scene_id=record.scene_id,
                )
        except Exception as exc:  # noqa: BLE001  发布失败不阻断结果落库
            logger.warning(f"Publish metrics/artifacts failed: {type(exc).__name__}: {exc}")

    # ── 节点级结果回传（V2.0）─────────────────────────────────────────

    def _result_producer_for(self) -> Optional[NodeResultProducer]:
        """取（并惰性连接）节点级结果回传生产者；不可用时返回 None。

        配置不足（未启用/无 node_id/无凭据）时 ``connect()`` 自行降级，返回的
        实例 ``available=False``，``publish`` 安全空转；绝不阻断主流程。
        """
        node = self._settings.sim_node
        if not (node.result_enabled and node.enabled and node.node_id):
            return None
        with self._result_lock:
            if self._result_producer is None:
                producer = NodeResultProducer(self._settings.cloud, node)
                producer.connect()
                self._result_producer = producer
            return self._result_producer

    def _publish_node_result(self, instance_id: str) -> None:
        """把实例终态结果摘要回传 ``simulation.{node_id}.result``（不阻断落库）。

        在四个终态路径（完成/失败/取消/看门狗）末尾调用；异常仅告警，
        避免回传通道影响本地仿真与结果持久化。
        """
        try:
            record = self._store.get(instance_id)
            if record is None or record.status not in TERMINAL_STATUSES:
                return
            producer = self._result_producer_for()
            if producer is None or not producer.available:
                return
            result = record.result or {}
            node = self._settings.sim_node
            evaluation = result.get("evaluation") or {}
            message = build_node_result(
                node_id=node.node_id,
                sim_id=record.sim_id,
                scene_id=record.scene_id,
                status=record.status,
                success=bool(result.get("success", False)),
                message=record.message,
                success_criteria_result=result.get("success_criteria_result"),
                metrics={
                    "collisions": int(record.collisions or 0),
                    "lane_invasions": int(record.lane_invasions or 0),
                    "current_time_s": round(float(record.current_time_s or 0.0), 3),
                    "total_time_s": round(float(record.total_time_s or 0.0), 3),
                    "progress_percent": round(float(record.progress_percent or 0.0), 3),
                    "grade": evaluation.get("grade") or "",
                    # V3.11.0 三组拆分指标（无数据时不写入，旧版平台兼容）
                    **{
                        key: evaluation[key]
                        for key in ("safety_rules", "tracking_control", "vil_consistency")
                        if key in evaluation
                    },
                },
                artifacts=result.get("artifacts") or [],
                provider="carla",
                provider_version=node.carla_version,
                started_at=record.started_at,
                finished_at=record.finished_at,
            )
            producer.publish(message)
        except Exception as exc:  # noqa: BLE001  回传失败不得影响结果落库/主循环
            logger.warning(
                f"Node result publish failed for {instance_id}: "
                f"{type(exc).__name__}: {exc}"
            )

    def _stop_result_producer(self) -> None:
        """关闭节点级结果回传生产者（幂等）。"""
        with self._result_lock:
            producer, self._result_producer = self._result_producer, None
        if producer is None:
            return
        try:
            producer.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Node result producer close failed: {exc}")

    # ── 回调/看门狗 ─────────────────────────────────────────────────────────

    def _on_state_change(
        self, snapshot: SceneStateSnapshot, instance_id: Optional[str] = None
    ) -> None:
        """状态跃迁落库（运行器持锁回调，不能回查运行器状态）。

        V3.11.0：``instance_id`` 由装配闭包绑定（同场景多实例并行时不再按
        scene_id 反查）；None 时回退旧注册表（兼容直接调用）。
        """
        raw = snapshot.status.value.upper()
        with self._lock:
            if instance_id is None:
                instance_id = self._scene_instances.get(snapshot.scene_id)
            if instance_id is None or instance_id in self._stop_reasons:
                return
        record = self._store.get(instance_id)
        if record is None or record.status in TERMINAL_STATUSES:
            return
        # V3.12.13：运行器进入 COMPLETED/FAILED 只说明场景循环收束，终态必须由
        # _complete_instance（先评估/写产物/发布）或 _fail_instance/取消/看门狗
        # 路径落库。这里若提前把 COMPLETED 映射为 succeeded 写库，_await_completion
        # 随后调用 _complete_instance 会被“已是终态”挡住跳过评估，最终出现
        # “succeeded / COMPLETED 但无评估结果”。终态快照直接忽略，由收尾路径处理。
        if to_platform_status(raw) in TERMINAL_STATUSES:
            logger.debug(
                "Ignore terminal runner snapshot in state callback: "
                "instance=%s raw=%s (terminal state is owned by completion path)",
                instance_id,
                raw,
            )
            return
        message = "paused" if raw == "PAUSED" else (snapshot.error_message or None)
        self._store.patch(
            instance_id,
            status=to_platform_status(raw),
            carla_status=raw,
            progress_percent=round(snapshot.progress * 100.0, 3),
            current_time_s=round(snapshot.elapsed_seconds, 3),
            message=message,
            phase=_phase_of(raw, record.phase),
        )

    def _persist_progress(self, context: _RunContext) -> None:
        """周期落库进度（避免每 tick 写 SQLite）。"""
        snapshot = _safe_snapshot(context.runner)
        if snapshot is None:
            return
        now = time.time()
        if now - context.last_progress_at < _PROGRESS_MIN_INTERVAL_S:
            return
        context.last_progress_at = now
        runner = context.runner
        events = _detected_events(runner)
        raw_status = snapshot.status.value.upper()
        platform_status = to_platform_status(raw_status)
        # V3.12.13：与 _on_state_change 同口径——进度落库不得提前写终态。
        # snapshot 为 COMPLETED/FAILED 时只刷新进度/指标等非终态字段，status/
        # carla_status/phase 留给 _complete_instance/_fail_instance 评估后落库。
        terminal_snapshot = platform_status in TERMINAL_STATUSES
        fields: dict[str, Any] = {
            "progress_percent": round(snapshot.progress * 100.0, 3),
            "current_time_s": round(snapshot.elapsed_seconds, 3),
            "collisions": sum(
                1 for event in events if getattr(event, "event_type", "") == "collision"
            ),
            "lane_invasions": sum(
                1 for event in events if getattr(event, "event_type", "") == "lane_invasion"
            ),
        }
        if not terminal_snapshot:
            fields["status"] = platform_status
            fields["carla_status"] = raw_status
            # V3.11.0：显式 phase 随进度透出（低磁盘停录 → DEGRADED）
            phase = _phase_of(raw_status, "")
            if context.recording_stopped == "low_disk" and phase == "RUNNING":
                phase = "DEGRADED"
            fields["phase"] = phase
        ego = _runner_ego_state(runner)
        if ego:
            # V3.11.0：进度快照打标仿真时钟与 run_id（平台/回放包对齐用）
            clock = getattr(runner, "sim_clock", None)
            if isinstance(clock, tuple) and len(clock) == 2:
                ego["sim_time"] = float(clock[0])
                ego["step_id"] = int(clock[1])
            if context.record.run_id:
                ego["run_id"] = context.record.run_id
            fields["ego_state"] = ego
        # 参与者数量以运行器实时快照为准（已生成参与者 + 自车）：场景装配后
        # 参与者可能动态生成/销毁，创建时写入的声明数会过期甚至停在 0，
        # 面板就会与「交通参与者」列表的 1/1 自相矛盾。
        actor_states = _runner_actor_states(runner)
        if actor_states:
            spawned = [state for state in actor_states if state.get("spawned", True)]
            fields["actors_count"] = len(spawned) + 1
        # V3.8.18：运行期录制态随进度周期回写（payload 累计字节，仅作进度参考；
        # 终态由 _close_recording 回写文件实际大小）。
        recorder = context.recorder
        if recorder is not None and recorder.is_recording:
            fields["recording_active"] = True
            fields["recording_bytes"] = recorder.bytes_written
        elif context.record_stats is not None or context.recording_stopped:
            fields["recording_active"] = False
        self._store.patch(context.record.instance_id, **fields)

    def _watchdog_loop(self) -> None:
        """看门狗：超时实例标记 failed 并停止运行器。"""
        while not self._shutdown.is_set():
            now = time.time()
            expired: list[str] = []
            with self._lock:
                for instance_id, deadline in list(self._deadlines.items()):
                    if deadline and now > deadline:
                        expired.append(instance_id)
            for instance_id in expired:
                logger.error(f"Watchdog timeout: instance={instance_id}")
                with self._lock:
                    self._stop_reasons[instance_id] = "watchdog_timeout"
                    context = self._contexts.get(instance_id)
                if context is not None and context.runner is not None:
                    try:
                        context.runner.stop(timeout_s=2.0)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"Watchdog stop failed for {instance_id}: {exc}")
                self._fail_instance(instance_id, "watchdog_timeout")
                with self._lock:
                    self._deadlines.pop(instance_id, None)
            # V3.11.0：回收心跳超时的僵尸租约（幂等清理，不阻断看门狗）
            try:
                self._reclaim_stale_leases()
            except Exception as exc:  # noqa: BLE001  回收失败不影响看门狗
                logger.warning(f"Stale lease reclaim failed: {exc}")
            if now - self._last_retention_sweep >= _RETENTION_SWEEP_INTERVAL_S:
                self._last_retention_sweep = now
                try:
                    self._sweep_recordings()
                except Exception as exc:  # noqa: BLE001  清理失败不影响看门狗
                    logger.warning(f"Recording retention sweep failed: {exc}")
                try:
                    self._sweep_artifacts()
                except Exception as exc:  # noqa: BLE001  清理失败不影响看门狗
                    logger.warning(f"Artifact retention sweep failed: {exc}")
            time.sleep(0.5)

    def _reclaim_stale_leases(self) -> None:
        """回收 stale 引擎租约（V3.11.0）：停运行器 + 落 FAILED + 强制归还端点。

        存活运行器由 ``_renew_lease`` 持续续租不会变 stale；变 stale 即僵尸
        持有者（线程已死/心跳断流）。全链路幂等：终态实例不重复落库，
        ``force_release`` 对无运行器/无租约的实例同样安全。
        """
        getter = getattr(self._plane, "stale_instance_ids", None)
        if not callable(getter):
            return
        try:
            stale_ids = list(getter())
        except Exception as exc:  # noqa: BLE001  读不到租约不阻断看门狗
            logger.debug(f"Stale lease query failed: {exc}")
            return
        for instance_id in stale_ids:
            logger.warning(f"Reclaiming stale engine lease: instance={instance_id}")
            self._interrupt(instance_id, "lease_expired")
            self._fail_instance(instance_id, "lease_expired")
            force_release = getattr(self._plane, "force_release", None)
            if callable(force_release):
                try:
                    force_release(instance_id)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"Force release failed for {instance_id}: {exc}")
            with self._lock:
                self._deadlines.pop(instance_id, None)

    # ── 传感器录制与上传 ─────────────────────────────────────────────────────

    @staticmethod
    def _ros_bridge_for(scene: Any) -> Optional[Any]:
        """按 ``sensors[].ros_enabled`` 惰性创建并初始化 ROS2 桥接器（默认关闭）。

        ``rclpy`` 或桥接器构造/初始化失败时返回 None（场景照常运行，仅少一路出口）。
        未调用 ``initialize()`` 时 ``is_initialized`` 恒为 False，话题一条都不会发。
        """
        specs = [spec for spec in getattr(scene, "sensors", []) if spec.enabled]
        if not any(spec.ros_enabled for spec in specs):
            return None
        try:
            from hunter_sim.sensor_sim.carla_ros_bridge import CarlaRosBridge  # noqa: PLC0415
        except Exception as exc:  # noqa: BLE001  可选依赖缺失降级
            logger.warning(f"ROS2 bridge unavailable: {type(exc).__name__}: {exc}")
            return None
        try:
            bridge = CarlaRosBridge()
            bridge.initialize()
        except Exception as exc:  # noqa: BLE001  初始化失败不阻断场景
            logger.warning(f"ROS2 bridge init failed, disabled: {type(exc).__name__}: {exc}")
            return None
        return bridge

    @staticmethod
    def _shutdown_ros_bridge(context: _RunContext) -> None:
        """释放本次运行的 ROS2 节点（幂等；未启用/已释放时不做事）。"""
        bridge = context.ros_bridge
        if bridge is None:
            return
        context.ros_bridge = None
        try:
            bridge.shutdown()
        except Exception as exc:  # noqa: BLE001  释放失败不影响终态
            logger.warning(f"ROS2 bridge shutdown failed: {type(exc).__name__}: {exc}")

    def _start_recording(self, context: _RunContext) -> None:
        """按总开关 + ``sensors[].record`` + 磁盘余量打开 mcap 录制。

        三级闸门（任一条不满足则不录制，但不影响场景本身）：

        1. ``ADAPTER_RECORD_ENABLED``：运维侧总开关（平台未显式关闭时也能停录）；
        2. ``sensors[].record``：平台下发的逐传感器开关；
        3. ``ADAPTER_RECORD_MIN_FREE_GB``：卷剩余空间低于阈值不开录（运行期另行监控）。
        """
        instance_id = context.record.instance_id
        if not self._adapter.record_enabled:
            RECORDING_EVENTS_TOTAL.labels(event="skipped_disabled").inc()
            logger.info(f"Sensor recording disabled by ADAPTER_RECORD_ENABLED: {instance_id}")
            return
        enabled = [spec for spec in context.scene.sensors if spec.enabled]
        if not any(spec.record for spec in enabled):
            return
        record = context.record
        root = Path(self._adapter.recordings_dir)
        free_gb = _free_disk_gb(root)
        if not _has_recording_space(free_gb, self._adapter.record_min_free_gb):
            RECORDING_EVENTS_TOTAL.labels(event="skipped_low_disk").inc()
            logger.warning(
                f"Sensor recording skipped (low disk {_disk_text(free_gb)} < "
                f"{self._adapter.record_min_free_gb}GB): {instance_id}"
            )
            return
        recorder = McapRecorder()
        path = root / _safe_segment(record.instance_id) / f"sensors_r{record.revision}.mcap"
        if not recorder.open(path):
            logger.warning(f"Sensor recording disabled for {instance_id} (degraded)")
            return
        context.recorder = recorder
        context.last_disk_check_at = time.time()
        RECORDING_EVENTS_TOTAL.labels(event="started").inc()
        # V3.8.18：录制启动即回写运行期录制态（旧版仅终态回写 recording_path，
        # 面板运行中一直显示「未录制」，与事实不符）。
        try:
            self._store.patch(record.instance_id, recording_active=True)
        except Exception as exc:  # noqa: BLE001  面板态回写失败不影响录制
            logger.debug(f"Recording active flag persist failed: {exc}")

    def _enforce_disk_gate(self, context: _RunContext) -> None:
        """运行期磁盘闸门：低于阈值时中途停录（已录部分照常收尾/上传）。

        录制中磁盘写满会让 mcap 逐帧失败（虽有熔断，但已写分块可能损坏），
        因此在看门狗之外另设每 ``_DISK_CHECK_INTERVAL_S`` 秒一次的余量检查。
        """
        min_free_gb = float(self._adapter.record_min_free_gb)
        if context.recorder is None or min_free_gb <= 0:
            return
        now = time.time()
        if now - context.last_disk_check_at < _DISK_CHECK_INTERVAL_S:
            return
        context.last_disk_check_at = now
        free_gb = _free_disk_gb(Path(self._adapter.recordings_dir))
        if _has_recording_space(free_gb, min_free_gb):
            return
        context.recording_stopped = "low_disk"
        RECORDING_EVENTS_TOTAL.labels(event="stopped_low_disk").inc()
        logger.warning(
            f"Sensor recording stopped (low disk {_disk_text(free_gb)} < {min_free_gb}GB): "
            f"{context.record.instance_id}"
        )
        self._close_recording(context)
        # V3.11.0：中途停录不阻断场景，但显式降级 phase 供平台/面板感知
        try:
            self._store.patch(context.record.instance_id, phase="DEGRADED")
        except Exception as exc:  # noqa: BLE001  phase 回写失败不影响停录
            logger.debug(f"Degraded phase persist failed: {exc}")

    def _close_recording(self, context: _RunContext) -> Optional[RecordStats]:
        """结束录制并回写路径/字节数（幂等）。

        Returns:
            本次录制的统计（未录制或已关闭返回 None）。
        """
        recorder = context.recorder
        if recorder is None:
            return context.record_stats
        context.recorder = None
        stats = recorder.close()
        context.record_stats = stats
        if not stats.path:
            return stats
        try:
            self._store.patch(
                context.record.instance_id,
                recording_path=stats.path,
                recording_bytes=stats.size_bytes,
                recording_active=False,
            )
        except Exception as exc:  # noqa: BLE001  记录回写失败不影响终态
            logger.debug(f"Recording metadata persist failed: {exc}")
        logger.info(
            f"Sensor recording closed: instance={context.record.instance_id}, "
            f"frames={stats.frame_count}, size={stats.size_bytes}B"
            + (f", stopped={context.recording_stopped}" if context.recording_stopped else "")
        )
        if stats.write_errors:
            logger.warning(
                f"Sensor recording truncated: instance={context.record.instance_id}, "
                f"write_errors={stats.write_errors}, frames={stats.frame_count}"
            )
        return stats

    def _upload_recording(self, context: _RunContext) -> None:
        """把录制文件投递到上传队列（后台线程，不阻塞终态落库）。"""
        stats = context.record_stats
        if stats is None or not stats.path or stats.frame_count <= 0:
            return
        path = Path(stats.path)
        if not path.is_file():
            logger.warning(f"Recording file missing, skip upload: {path}")
            return
        connector = self._connector_for(context.record)
        if connector is None:
            logger.info("Cloud disabled, sensor recording kept locally only")
            return
        connector.upload_bag(
            path,
            data_type="rosbag",
            stats=stats,
            scene_id=context.record.scene_id,
            vehicle_id=context.record.vehicle_id or None,
        )

    def _maybe_upload_on_failure(self, context: _RunContext) -> None:
        """失败/取消/看门狗路径的可选上传（``ADAPTER_UPLOAD_ON_FAILURE``）。

        默认只在正常完成时上传：失败路径的 mcap 往往是被中断的残片，上传会
        污染平台的 ``sensor_file`` 列表；需要留证据时由运维打开开关。
        """
        if not self._adapter.upload_on_failure:
            return
        self._upload_recording(context)
        # V3.11.0：留证据模式下同步写回放包（部分评估 + 时钟日志），
        # 并合并进已有 result.artifacts，保证节点回传能引用到残片证据。
        try:
            evaluation = self._evaluate(context, completed=False)
            replay = self._write_replay_bundle(context, evaluation.to_dict())
            record = self._store.get(context.record.instance_id)
            if record is not None:
                result = dict(record.result or {"success": False})
                merged = list(result.get("artifacts") or [])
                merged.extend(artifact.to_public() for artifact in replay)
                result["artifacts"] = merged
                result["replay_manifest"] = next(
                    (
                        artifact.object_key
                        for artifact in replay
                        if artifact.name == "replay_manifest.json"
                    ),
                    None,
                )
                # V3.12.0：失败路径评估同样携带三态判定与 INVALID 原因
                result["verdict"] = evaluation.verdict
                result["invalid_reasons"] = list(evaluation.invalid_reasons)
                self._store.patch(record.instance_id, result=result)
                # 证据合并晚于首次失败回传：补发一次带 replay 引用的结果摘要
                self._publish_node_result(record.instance_id)
        except Exception as exc:  # noqa: BLE001  回放包失败不阻断失败路径收尾
            logger.warning(f"Replay bundle on failure skipped: {exc}")

    def _connector_for(self, record: InstanceRecord) -> Optional[CloudConnector]:
        """取（并初始化）上传连接器；未启用云端或 producer 不可用时返回 None。

        复用执行平面已连接的 ``SimDataProducer``，避免同一 sim_id 双生产者。
        """
        if not self._settings.cloud.enabled:
            return None
        producer = self._plane.producer_for_sim_id(record.sim_id)
        if producer is None:
            return None
        with self._connector_lock:
            if self._connector is None:
                self._connector = CloudConnector(self._settings.cloud)
            connector = self._connector
        connector.attach_producer(producer, sim_id=record.sim_id)
        return connector

    def _stop_connector(self) -> None:
        """停止上传线程（不等待未完成上传）。"""
        with self._connector_lock:
            connector, self._connector = self._connector, None
        if connector is None:
            return
        try:
            connector.wait_upload_idle(_UPLOAD_DRAIN_TIMEOUT_S)
            connector.stop()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Cloud connector stop failed: {exc}")

    def _sweep_recordings(self) -> None:
        """按保留期清理录制文件（看门狗周期调用，异常不外抛）。

        跳过仍在上传队列/正在上传的文件所在目录：否则长保留期下的旧录制在上传
        中途被删除，上传线程会因 ``FileNotFoundError`` 静默失败并丢掉证据。
        """
        retention = float(self._adapter.recording_retention_hours)
        if retention <= 0:
            return
        root = Path(self._adapter.recordings_dir)
        if not root.is_dir():
            return
        cutoff = time.time() - retention * 3600.0
        protected = self._pending_upload_dirs()
        removed = 0
        for entry in root.iterdir():
            try:
                if not entry.is_dir():
                    continue
                if _norm_path(entry) in protected:
                    logger.debug(f"Recording retention keeps in-flight upload: {entry}")
                    continue
                newest = _newest_mtime(entry)
                if newest is None or newest >= cutoff:
                    continue
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
            except OSError as exc:
                logger.debug(f"Recording retention skip '{entry}': {exc}")
        if removed:
            logger.info(f"Recording retention removed {removed} directory(ies)")

    def _sweep_artifacts(self) -> None:
        """按保留期清理产物暂存目录（``<artifacts_dir>/<sim>/<scene>/``）。

        产物在写入时已尽力直传对象存储，本地副本只用于排障；无保留期时旧实例
        的目录会无限堆积（孤儿导出），按小时级保留期回收即可。
        """
        retention = float(self._adapter.artifact_retention_hours)
        if retention <= 0:
            return
        root = Path(self._adapter.artifacts_dir)
        if not root.is_dir():
            return
        cutoff = time.time() - retention * 3600.0
        removed = 0
        for sim_dir in root.iterdir():
            if not sim_dir.is_dir():
                continue
            try:
                scene_dirs = [entry for entry in sim_dir.iterdir() if entry.is_dir()]
            except OSError as exc:
                logger.debug(f"Artifact retention skip '{sim_dir}': {exc}")
                continue
            for scene_dir in scene_dirs:
                try:
                    newest = _newest_mtime(scene_dir)
                    if newest is None or newest >= cutoff:
                        continue
                    shutil.rmtree(scene_dir, ignore_errors=True)
                    removed += 1
                except OSError as exc:
                    logger.debug(f"Artifact retention skip '{scene_dir}': {exc}")
            try:
                sim_dir.rmdir()  # 仅在已空时成功，避免误删新实例目录
            except OSError:
                continue
        if removed:
            logger.info(f"Artifact retention removed {removed} directorie(s)")

    def _pending_upload_dirs(self) -> set[str]:
        """在途/排队上传文件所在目录（规范化路径），供保留期清理跳过。"""
        with self._connector_lock:
            connector = self._connector
        if connector is None:
            return set()
        getter = getattr(connector, "pending_upload_paths", None)
        if not callable(getter):
            return set()
        try:
            paths = getter()
        except Exception as exc:  # noqa: BLE001  取不到就退化为旧行为（不保护）
            logger.debug(f"Pending upload paths unavailable: {exc}")
            return set()
        return {_norm_path(Path(path).parent) for path in paths}

    # ── 辅助 ─────────────────────────────────────────────────────────────────

    def _plane_instance(self, record: InstanceRecord, scene: SceneConfig) -> Any:
        """构造执行平面所需的实例视图（字段名与 SimInstance 对齐）。

        V3.11.0：优先用 worker 池选中的端点（多引擎并行）；未选点时
        回退全局 CARLA 配置（单引擎兼容）。
        """
        carla = self._settings.carla
        with self._lock:
            endpoint = self._assigned_endpoints.get(record.instance_id)
        return SimpleNamespace(
            sim_instance_id=record.instance_id,
            sim_id=record.sim_id,
            scene_id=record.scene_id,
            vehicle_id=record.vehicle_id,
            map_id=scene.map_id,
            carla_host=endpoint.host if endpoint is not None else carla.host,
            carla_rpc_port=endpoint.rpc_port if endpoint is not None else carla.rpc_port,
            carla_stream_port=(
                endpoint.stream_port if endpoint is not None else carla.stream_port
            ),
            carla_tm_port=endpoint.tm_port if endpoint is not None else carla.tm_port,
        )


def _free_disk_gb(path: Path) -> Optional[float]:
    """目录所在卷的剩余空间（GB）；无法测量时返回 None。"""
    try:
        usage = shutil.disk_usage(_existing_path(path))
    except OSError as exc:
        logger.debug(f"Disk usage unavailable for '{path}': {exc}")
        return None
    return usage.free / (1024.0**3)


def _existing_path(path: Path) -> Path:
    """向上找到第一个已存在路径（目录尚未创建时仍可测量卷余量）。"""
    current = path
    while not current.exists():
        parent = current.parent
        if parent == current:
            return Path(".")
        current = parent
    return current


def _has_recording_space(free_gb: Optional[float], min_free_gb: float) -> bool:
    """磁盘余量是否满足录制要求（无法测量时不拦截，避免误停录）。"""
    if min_free_gb <= 0 or free_gb is None:
        return True
    return free_gb >= min_free_gb


def _disk_text(free_gb: Optional[float]) -> str:
    """磁盘余量的日志文本（未知时明确写 unknown）。"""
    return "unknown" if free_gb is None else f"{free_gb:.2f}GB"


def _newest_mtime(directory: Path) -> Optional[float]:
    """目录内（递归）最新文件 mtime；无文件时回退目录自身；无法读取返回 None。"""
    newest = 0.0
    try:
        for child in directory.rglob("*"):
            try:
                if child.is_file():
                    newest = max(newest, child.stat().st_mtime)
            except OSError:
                continue
        if newest > 0:
            return newest
        return directory.stat().st_mtime
    except OSError:
        return None


def _norm_path(path: Path) -> str:
    """路径规范化（绝对路径 + 平台大小写），用于清理时比对。"""
    try:
        return os.path.normcase(str(path.resolve()))
    except OSError:
        return os.path.normcase(os.path.abspath(str(path)))


def _safe_segment(value: str) -> str:
    """路径片段安全化（只保留字母数字与 ``._-``）。"""
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in value)
    return cleaned or "unknown"


def _quality_of(record: InstanceRecord) -> Optional[str]:
    """从记录读取平台画质（create 时保存在 scene_config 外层）。"""
    value = record.scene_config.get("quality") if isinstance(record.scene_config, dict) else None
    return str(value) if value else None


def _requested_map_id(record: InstanceRecord) -> str:
    """平台声明的地图 ID（选点亲和用；缺失返回空串，V3.11.0）。"""
    config = record.scene_config if isinstance(record.scene_config, dict) else {}
    map_section = config.get("map")
    if not isinstance(map_section, dict):
        return ""
    return str(map_section.get("map_id") or "").strip()


def _is_busy_error(exc: Exception) -> bool:
    """是否端点占用类执行面不可用（可重排队；其余装配失败不可，V3.11.0）。"""
    text = str(exc)
    return "is occupied by instance" in text or "already holds engine" in text


def _phase_of(carla_status: str, current_phase: str) -> str:
    """由 CARLA 状态推导显式 phase（V3.11.0；DEGRADED 不被常规 RUNNING 覆盖）。"""
    if carla_status == "PAUSED":
        return "PAUSED"
    if carla_status in {"FAILED", "ERROR"}:
        return "ERROR"
    if current_phase == "DEGRADED":
        return "DEGRADED"
    return "RUNNING"


def _runner_alive(runner: Any) -> bool:
    """运行器线程是否存活。"""
    try:
        return bool(getattr(runner, "is_running", False))
    except Exception:  # noqa: BLE001
        return False


def _safe_snapshot(runner: Any) -> Optional[SceneStateSnapshot]:
    """安全读取运行器状态快照。"""
    try:
        getter = getattr(runner, "get_state_snapshot", None)
        return getter() if callable(getter) else None
    except Exception:  # noqa: BLE001
        return None


def _detected_events(runner: Any) -> list[Any]:
    """安全读取运行器已检测事件。"""
    try:
        events = getattr(runner, "detected_events", None)
        return list(events) if events else []
    except Exception:  # noqa: BLE001
        return []


def _runner_actor_states(runner: Any) -> list[dict[str, Any]]:
    """安全读取运行器缓存的交通参与者状态（只读、不抛异常）。"""
    getter = getattr(runner, "actor_states", None)
    if not callable(getter):
        return []
    try:
        states = getter()
    except Exception:  # noqa: BLE001  运行器可能正在释放
        return []
    return [dict(item) for item in states or [] if isinstance(item, dict)]


def _runner_ego_state(runner: Any) -> dict[str, Any]:
    """安全读取运行器自车状态（用于进度视图）。

    V3.6.0：**不再回退到私有 ``_get_ego_state``**。那个回退会从 HTTP/watchdog 线程
    直接对 world/actor 发 CARLA RPC（与 tick 线程并发），正是原生崩溃的入口之一；
    进度字段允许缺席，不允许用崩溃换读数。
    """
    try:
        getter = getattr(runner, "get_ego_state", None)
        if callable(getter):
            return dict(getter() or {})
        return {}
    except Exception:  # noqa: BLE001
        return {}


def _event_to_dict(event: Any) -> dict[str, Any]:
    """DetectedEvent → 评估引擎事件字典。"""
    return {
        "event_id": getattr(event, "event_id", ""),
        "event_type": getattr(event, "event_type", ""),
        "time_stamp": float(getattr(event, "time_stamp", 0.0)),
        "sim_time": float(getattr(event, "sim_time", 0.0)),
        "description": getattr(event, "description", ""),
        "event_level": getattr(event, "event_level", "info"),
        "data": getattr(event, "data", {}) or {},
    }


__all__ = ["SimulationExecutor"]
