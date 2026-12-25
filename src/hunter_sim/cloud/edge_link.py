"""EdgeLinkRuntime — 真 SIL 边缘链路运行时（V3.9.0）。

仿真端 ↔ 车端 HunterEdge 的 Kafka 数据总线桥接，形成全栈自动驾驶闭环：

- **传感器上行**：``carla.{sim_id}.edge_sensor``，JSON 信封
  ``{stream, sim_ts, wall_ts_ns, seq, meta, payload_b64}``；流 ``rgb``(JPEG)、
  ``depth``(32FC1)、``lidar``(XYZ float32)、``imu``、``ego_state``(速度/横摆/位姿)。
- **控制下行**：``carla.{sim_id}.edge_control``，帧 ``{linear_x, angular_z,
  wall_ts_ns, seq}``（Twist 语义），latest-wins。
- **会话信令**：``stream="session"`` 的 boot（setup）/ stop（cleanup）帧。

与 :class:`~hunter_sim.platform_adapter.vil.VILRuntime` 同构：**不自己 tick 世界**。
``step()`` 挂到 ``SceneRunnerService`` 唯一 tick 循环（``control_driver`` hook），
只在该 tick 取最新控制指令 + 看门狗判定，并馈送 ``ego_state``；传感器上行由
``edge_link_sink`` 回调从编码 worker 线程注入（复用现有编码产物，不重复编码）。

连接参数复用 ``KafkaSettings``（SASL_SSL/SCRAM/证书，``build_consumer_security_kwargs``
在构造期解析，配置错误立即失败）；kafka-python 惰性导入，工厂注入点供单测桩替换。
**Kafka 不可达时 start() 快速失败**（抛 ``KafkaConnectionError``），不静默回退脚本
自车——避免「假 SIL」。看门狗：控制帧断流 > ``watchdog_ms`` → 零速刹停保持，
``status_override`` 报 PAUSED + 原因（对齐车端 safety_guard 语义）。

V3.9.1：``start()`` 先做 Topic 自检/补建。broker 关闭 ``auto.create.topics.enable``
时（HunterCore 的 9093 接入面正是如此），生产者每条 ``send()`` 会阻塞满
``max_block_ms`` 后抛 ``KafkaTimeoutError: Failed to update metadata``，消费者也
永远拿不到分区——表现为「传感器全部丢弃、``control_received=0``、自车被看门狗
刹停，但实例仍跑完」。

Topic 由**本类在 start() 时用 AdminClient 预建**（``sim_id`` 每轮都变，手工
``kafka-topics.sh`` 预建不是常规手段）：账号缺 ``CREATE`` 时快速失败，并在报错里
给出**权限口径**的修法——按 ``carla.*`` 前缀授予
``CREATE/DESCRIBE/READ/WRITE``（单机测试环境可再开 broker
``auto.create.topics.enable`` 作兜底）。而不是静默跑完一场假 SIL。

V3.12.0：帧屏障（S-B1，``EDGE_LINK_FRAME_BARRIER=true`` 时启用，默认关）与
数据质量摘要（S-B2 ``data_quality`` 属性）：控制帧 ``step_id`` 必须不小于已发布
传感器帧 ``step_id`` 才应用，否则保持上一控制并累计 ``barrier_miss``；连续 miss 超
``sim_lag_timeout_ms`` 刹停并标记 ``barrier_timeout``（评估侧判 INVALID）。

V3.12.1（SIL 闭环修复 H1/H3/H6/M1/M2/M3）：
- seq 按流独立单调递增（H1，车端按流求缺口）；
- ``data_quality`` 以最后 tick 墙钟为参考并支持冻结快照（H3）；只输出已见流；
- 帧屏障在 ``step()`` 中做每 tick 有界门控等待（H6：Condition 唤醒，超时刹停）；
- 暂停/恢复（step 间隔远大于 tick 周期）重置时钟基线并开恢复宽限窗口（M1）；
- 上行序号/计数仅发送成功后提交，失败计入 drops（M2）；
- step_id 缺失时按 step() 的实际步长回退，而非硬编码 50Hz（M3）。

V3.12.2（真 SIL 现场闭环修复）：
- 帧屏障改**非阻塞 + 容忍窗口**：H6 的每 tick ``Condition.wait`` 在 50Hz tick 里
  同步等待车端 echo（编码线程持续发布新帧 + 完整 RTT），实测把 tick 拖到 ~10Hz
  （steps 仅 2282 / 219s 墙钟）并连锁触发 sim 时钟迟滞、看门狗刹停与屏障超时；
  现改为持锁非阻塞判定，且 ``EDGE_LINK_FRAME_BARRIER_SLACK_STEPS``（默认 10 步
  = 200ms）内的 RTT 级落后视为满足，超过容忍窗口才计 ``barrier_miss``；
- 场景 elapsed 改按仿真时钟驱动（消除墙钟/仿真时钟混用导致的时长与卡滞误判）。

V3.12.3（真 SIL 上行吞吐/积压修复）：
- 上行限频改按**采集时刻 sim_ts**（双轴隔离：sim 轴 ``_last_attempt_sim`` +
  墙钟轴 ``_last_attempt_ts``），消除编码队列积压后「处理时刻墙钟限频」造成的
  突发误丢与旧步晚发；``ego_state`` 同规则并把限频丢弃计入 ``_rate_drops``；
- 新增只读 ``frame_fps_map()`` 供场景回调做采集端早筛（超频帧不拷贝不入队）；
- 生产者 ``max_block_ms`` 1000→250：tick 线程上行阻塞上限收敛，避免拖垮 tick 频率。

V3.12.4（真 SIL 航点下发）：
- 新增 ``set_waypoints()`` 与 boot 帧 ``meta.waypoints``：场景 setup 末尾按自车
  实际出生车道链生成航点（CARLA 原始系 ``{x,y,z,yaw}``），随会话 boot 下发给
  车端落盘，替代与出生位姿无关的静态 ``sil_waypoints_<map>.yaml``（车辆从散列
  出生点斜插首个静态航点冲出路外卡死）。

V3.12.5（只增日志的诊断）：
- ``step()`` 增控制状态跃迁日志 ``EdgeLink 控制断流: state=a->b age_ms=...
  sim_lag_s=... watchdog_ms=...`` / ``EdgeLink 控制恢复: ...``：仅状态变化时打
  一条，归因 ``waiting_first``/``grace``/``watchdog_age``/``sim_lag`` 组合，
  不参与任何判定，不改变看门狗/屏障/控制输出行为。
"""

from __future__ import annotations

import base64
import copy
import json
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Optional

from hunter_sim.cloud.kafka_limits import (
    MAX_REQUEST_OVERHEAD_BYTES as _MAX_REQUEST_OVERHEAD_BYTES,
)
from hunter_sim.cloud.kafka_security import (
    build_consumer_security_kwargs,
    ssl_failure_hint,
)
from hunter_sim.common.exceptions import KafkaConnectionError
from hunter_sim.common.models import EdgeLinkSettings, HunterSimSettings
from hunter_sim.common.utils import get_logger
from hunter_sim.vil_mapper.calibration_manager import ensure_calib_version

logger = get_logger(__name__)

#: Kafka 生产者超时组合（毫秒）：必须满足 delivery >= linger + request，
#: 否则 kafka-python 初始化抛 KafkaConfigurationError（与 SimDataProducer 同口径）。
_LINGER_MS = 5
_REQUEST_TIMEOUT_MS = 10_000
_DELIVERY_TIMEOUT_MS = 30_000

#: 各流默认上行限频（Hz）；EdgeLinkSettings 同名字段可覆盖。
_STREAM_FPS_FIELDS: dict[str, str] = {
    "rgb": "rgb_fps",
    "depth": "depth_fps",
    "lidar": "lidar_fps",
    "imu": "imu_fps",
    "ego_state": "ego_state_fps",
}

#: 速率滑动窗口（秒）与单流样本上限：**与 FrameHub.fps 同口径**，保证面板
#: 「传感器帧率」与「SIL 馈送速率」语义一致（太短会抖动，太长会掩盖掉帧）。
_FPS_WINDOW_S = 5.0
_MAX_FPS_SAMPLES = 600

#: 工厂注入点（单测用桩替换，避免依赖真实 kafka-python）。
ProducerFactory = Callable[[], Any]
ConsumerFactory = Callable[[list[str]], Any]
AdminFactory = Callable[[], Any]

#: Topic 补建超时（毫秒）与发送失败告警节流窗口（秒）。
_TOPIC_CREATE_TIMEOUT_MS = 10_000
_SEND_ERROR_LOG_INTERVAL_S = 10.0
_SIZE_DROP_LOG_INTERVAL_S = 10.0

#: 首帧控制到达前的 boot 重发周期（秒）：车端晚加入也不会漏掉会话信令。
_BOOT_RESEND_INTERVAL_S = 2.0

#: V3.12.4：boot 帧航点上限（与 HunterCore schema meta.waypoints maxItems 对齐）。
_SIL_WAYPOINTS_MAX = 32

#: CARLA 固定步长（秒）初始值：仅作显式 step_id 缺失时的回退口径（V3.12.1 M3：
#: 真实链路由场景显式传入 meta.step_id，回退按 step() 实际步长换算）。
_DEFAULT_TICK_DELTA_S = 0.02

#: 暂停/恢复判定：相邻 step 墙钟间隔超过 max(_RESUME_GAP_MIN_S, 10×步长) 视为
#: 暂停后恢复（M1），重置时钟基线并开恢复宽限窗口，不计链路故障。
_RESUME_GAP_MIN_S = 1.0
_RESUME_GRACE_MIN_S = 1.0

#: 受控质量词表（与 HunterCore schema / 规范 §7.1 对齐）。
_QUALITY_FLAGS: tuple[str, ...] = (
    "seq_gap",
    "stream_stalled",
    "clock_stalled",
    "clock_regressed",
    "control_starved",
    "barrier_miss",
    "calibration_mismatch",
    "first_control_timeout",
    "data_barrier_timeout",
)


@dataclass(frozen=True)
class EdgeControl:
    """车端回传的控制指令（Twist 语义）。

    Attributes:
        linear_x: 纵向速度指令（m/s，负值倒车）。
        angular_z: 横摆角速度指令（rad/s，左转为正）。
        stale: 是否处于看门狗/等待态（True 时 linear_x/angular_z 恒 0，
            调用方应零速刹停保持，不得沿用上一帧指令）。
        fatal: V3.9.2 首帧控制超时（会话已建立但整场无 ``/cmd_vel``），
            调用方应**结束场景**而非零速跑满时长（否则空跑满时长再判 fail）。
        reason: ``fatal=True`` 时的失败原因（透传给场景失败描述）。
        sim_ts: 控制帧绑定的 CARLA 仿真时间（V3.11.0；旧版车端无此字段为 None）。
        step_id: 控制帧绑定的同步步进序号（V3.11.0）。
        barrier_miss: V3.12.0 帧屏障未满足（控制帧 step_id 落后已发布传感器帧）：
            ``stale=False`` 时表示沿用上一已应用控制；``stale=True`` 时表示无可用
            上一控制或屏障超时刹停。
    """

    linear_x: float
    angular_z: float
    stale: bool = False
    fatal: bool = False
    reason: str = ""
    sim_ts: Optional[float] = None
    step_id: Optional[int] = None
    barrier_miss: bool = False


class EdgeLinkRuntime:
    """单实例真 SIL 边缘链路运行时。

    Args:
        settings: 全局配置（复用 ``kafka`` 连接参数 + ``edge_link`` 链路参数）。
        sim_id: 当前仿真实例 ID（渲染 ``carla.{sim_id}.edge_*`` Topic）。
        runner_provider: 返回当前 ``SceneRunnerService`` 的回调（延迟绑定自车）。
        scene_id: 场景 ID（会话 boot 帧用）。
        map_id: 地图 ID（会话 boot 帧用）。
        edge_config: 平台/场景下发的链路覆盖（enabled/各流 fps/watchdog_ms 等）。
        producer_factory: 可选生产者工厂（单测注入），``() -> producer``。
        consumer_factory: 可选消费者工厂（单测注入），``(topics) -> consumer``。
        admin_factory: 可选 Admin 工厂（单测注入），``() -> admin``；仅用于
            Topic 自检/补建。注入 producer/consumer 工厂时不做自检（连接由
            调用方托管）。
        run_id: 平台批量执行 run ID（V3.11.0，boot 会话帧透传给车端）。
        calib_version: 平台下发的标定版本（V3.11.0，boot 会话帧透传）。
        seed: 确定性随机种子（V3.11.0，boot 会话帧透传，供车端复现）。
    """

    def __init__(
        self,
        settings: HunterSimSettings,
        sim_id: str,
        runner_provider: Callable[[], Any],
        scene_id: str = "",
        map_id: str = "",
        edge_config: Optional[dict[str, Any]] = None,
        producer_factory: Optional[ProducerFactory] = None,
        consumer_factory: Optional[ConsumerFactory] = None,
        admin_factory: Optional[AdminFactory] = None,
        run_id: str = "",
        calib_version: str = "",
        seed: Optional[int] = None,
    ) -> None:
        self._settings = settings
        self._sim_id = sim_id
        self._scene_id = scene_id
        self._map_id = map_id
        self._run_id = run_id
        self._calib_version = calib_version
        # V3.11.0：会话标定版本（场景/平台经 edge_config 下发，缺失为空串不启用校验）
        self._session_calib_version = str((edge_config or {}).get("calib_version") or "")
        self._seed = seed
        # V3.12.4：沿自车出生车道链生成的 SIL 航点（boot 帧 meta.waypoints 下发）
        self._waypoints: list[dict[str, float]] = []
        self._runner_provider = runner_provider
        self._producer_factory = producer_factory
        self._consumer_factory = consumer_factory
        self._admin_factory = admin_factory
        self._edge_settings = self._resolve_edge_settings(edge_config or {})
        # 接入安全参数构造期解析：配置错误立即失败（不留空转线程）
        self._security_kwargs = build_consumer_security_kwargs(settings.kafka)

        self._producer: Any = None
        self._consumer: Any = None
        self._consumer_thread: Optional[threading.Thread] = None
        self._running = threading.Event()
        self._lock = threading.RLock()

        # 控制下行状态（latest-wins）
        self._latest_linear_x = 0.0
        self._latest_angular_z = 0.0
        self._last_control_recv_ts: Optional[float] = None
        self._last_control_wall_ts_ns: Optional[int] = None
        self._last_control_seq: Optional[int] = None
        # V3.11.0 统一时钟契约：控制帧绑定的仿真时钟（旧版车端无字段时保持 None）
        self._last_control_sim_ts: Optional[float] = None
        self._last_control_step_id: Optional[int] = None
        self._control_count = 0
        self._control_errors = 0
        self._control_age_s = 0.0
        self._control_stamps: deque[float] = deque(maxlen=_MAX_FPS_SAMPLES)

        # 传感器上行状态
        # V3.12.1（H1）：seq 按流独立单调递增（规范 §5.2，车端按流求缺口）
        self._seq_by_stream: dict[str, int] = {}
        self._last_send_ts: dict[str, float] = {}
        # V3.12.1（M2）：限频节流用上次尝试时刻；成功才提交发送计数/序号
        # V3.12.3：sim 轴（采集时刻）与墙钟轴独立存储，避免两轴混用永久限频
        self._last_attempt_ts: dict[str, float] = {}
        self._last_attempt_sim: dict[str, float] = {}
        self._sent_counts: dict[str, int] = {}
        self._rate_drops: dict[str, int] = {}
        self._size_drops: dict[str, int] = {}
        self._send_failures: dict[str, int] = {}
        # V3.12.1（H3）：已见流集合（只输出实际启用的流，未启用流不误判停滞）
        self._seen_streams: set[str] = set()
        # V3.12.1（M3）：step() 实际步长（显式 step_id 缺失时的回退换算口径）
        self._step_delta_s: float = _DEFAULT_TICK_DELTA_S
        self._send_errors = 0
        self._send_error_suppressed = 0
        self._last_send_error_log_ts = 0.0
        self._last_size_drop_log_ts = 0.0
        self._record_drops = 0
        self._send_stamps: dict[str, deque[float]] = {}

        # 会话/看门狗状态
        self._boot_sent = False
        self._last_boot_ts: Optional[float] = None
        self._boot_resends = 0
        self._stop_sent = False
        self._interrupted = False
        self._waiting_first = True
        self._first_step_ts: Optional[float] = None
        self._first_control_fatal = False
        self._bound_ego: Any = None
        self._steps = 0
        self._start_ts = time.time()
        # V3.11.0：当前仿真时钟（tick 循环经 step() 广播；未就绪为 None）
        self._sim_time: Optional[float] = None
        self._step_id: Optional[int] = None
        self._sim_lag_tripped = False

        # V3.12.0 帧屏障（S-B1）与数据质量摘要（S-B2）
        self._published_step_id: Optional[int] = None
        self._has_applied_control = False
        self._applied_linear_x = 0.0
        self._applied_angular_z = 0.0
        self._applied_sim_ts: Optional[float] = None
        self._applied_step_id: Optional[int] = None
        self._barrier_miss_count = 0
        self._barrier_miss_since_sim: Optional[float] = None
        self._barrier_miss_since_wall: Optional[float] = None
        self._barrier_timeout_tripped = False
        self._stream_seq_gaps: dict[str, int] = {}
        self._control_seq_gaps = 0
        self._max_control_gap_s = 0.0
        self._last_advance_wall: Optional[float] = None
        self._clock_stall_max_ms = 0.0
        self._clock_regressed = False
        self._lag_tripped_any = False
        # V3.12.9：sim_lag 超限连续计时起点（墙钟秒，None=当前未超限）
        self._sim_lag_over_since: Optional[float] = None
        # V3.12.1：冻结快照（H3）、最后 tick 墙钟（M1/H3）、暂停恢复宽限（M1）、
        # 看门狗刹停留痕（M1）、车端回传质量快照（H2）
        self._final_quality: Optional[dict[str, Any]] = None
        self._last_step_wall: Optional[float] = None
        self._resume_grace_until: Optional[float] = None
        self._suppress_control_gap_once = False
        self._watchdog_tripped_any = False
        # V3.12.5：控制状态跃迁日志去重（只增日志，不参与任何判定）
        self._stale_state_logged: Optional[str] = None
        self._edge_quality: Optional[dict[str, Any]] = None
        self._edge_quality_flags: list[str] = []

    # ── 配置 ────────────────────────────────────────────────────────────────

    def _resolve_edge_settings(self, overrides: dict[str, Any]) -> EdgeLinkSettings:
        """合并场景/平台覆盖到 EdgeLinkSettings（仅接受已知字段，非法值忽略）。"""
        base = self._settings.edge_link
        # 从类取字段表：Pydantic v2.11 起实例访问 model_fields 已弃用
        known = set(type(base).model_fields)
        update: dict[str, Any] = {}
        for key, value in overrides.items():
            if key in known and value is not None:
                update[key] = value
        if not update:
            return base
        try:
            # 必须走 model_validate：Pydantic v2 的 model_copy(update=...) **不做校验**，
            # 非法值（如 rgb_fps="abc"）会静默写入，直到 _fps_for 转 float 才抛错，
            # 而那是 stats/面板/上报的热路径。校验失败则整体退回全局默认。
            merged = base.model_dump()
            merged.update(update)
            return type(base).model_validate(merged)
        except Exception as exc:  # noqa: BLE001  非法覆盖退回全局默认，不阻断装配
            logger.warning(f"EdgeLink 配置覆盖非法，退回默认：{exc}")
            return base

    def set_waypoints(self, waypoints: Any) -> int:
        """登记 SIL 航点，随会话 boot 帧 ``meta.waypoints`` 下发（V3.12.4）。

        由场景 setup 末尾基于**实际 ego 出生位姿**沿行车道链生成（非地图
        既定列表）：车端 ``gen_sil_waypoints.py`` 静态航点与仿真端按 scene_key
        散列选出的出生点无关，mapping cruise 直线冲向首个航点会冲出路外卡死。

        坐标保持仿真端 CARLA 原始系 ``{x, y, z, yaw}``（m/yaw 弧度，与
        ``ego_state.pose`` 同口径），翻到 ROS 系由车端 codec 完成。

        Args:
            waypoints: 航点序列，每项 ``{"x","y","z","yaw"}``；非法项过滤。

        Returns:
            实际采纳的航点数（最多 ``_SIL_WAYPOINTS_MAX`` 个）。
        """
        cleaned: list[dict[str, float]] = []
        if isinstance(waypoints, (list, tuple)):
            for item in waypoints:
                if not isinstance(item, dict):
                    continue
                x = _optional_float(item.get("x"))
                y = _optional_float(item.get("y"))
                yaw = _optional_float(item.get("yaw"))
                z_raw = item.get("z", 0.0)
                z = 0.0 if z_raw is None else _optional_float(z_raw)
                if x is None or y is None or yaw is None or z is None:
                    continue
                cleaned.append(
                    {
                        "x": round(x, 2),
                        "y": round(y, 2),
                        "z": round(z, 2),
                        "yaw": round(yaw, 4),
                    }
                )
                if len(cleaned) >= _SIL_WAYPOINTS_MAX:
                    break
        with self._lock:
            self._waypoints = cleaned
        return len(cleaned)

    @property
    def enabled(self) -> bool:
        """链路是否启用（装配判定用）。"""
        return self._edge_settings.enabled

    @property
    def sensor_topic(self) -> str:
        """传感器上行 Topic 全名。"""
        return self._edge_settings.sensor_topic_template.format(sim_id=self._sim_id)

    @property
    def control_topic(self) -> str:
        """控制下行 Topic 全名。"""
        return self._edge_settings.control_topic_template.format(sim_id=self._sim_id)

    @property
    def control_group_id(self) -> str:
        """控制下行消费组全名：默认按配置字面值（已授权的固定组）。

        Kafka 的 **topic 权限 ≠ group 权限**：HunterCore 9093 面按固定消费组名
        授予 ``GROUP READ/DESCRIBE``，每轮新建 ``carla-edge-control-<sim_id>``
        会被 broker 拒为 ``GroupAuthorization failed``，控制下行永远收不到帧
        （60 s 后仍被首帧控制超时判 ``edge_control_unavailable``）。因此默认
        直接使用配置字面值；仅当显式写入 ``{sim_id}`` 模板时才按实例渲染
        （现场确已按前缀授予 GROUP 权限时再用，避免组名膨胀与 ACL 缺口）。
        """
        base = self._edge_settings.control_group_id
        if self._sim_id and "{sim_id}" in base:
            return base.format(sim_id=self._sim_id)
        return base

    # ── 生命周期 ────────────────────────────────────────────────────────────

    def start(self) -> None:
        """建立生产者 + 消费者并启动控制消费线程。

        Raises:
            KafkaConnectionError: sim_id 缺失 / Kafka 不可达 / 构建失败（快速失败，
                由 executor 捕获并将实例标记 failed，不静默回退脚本自车）。
            CalibrationMismatchError: 平台下发 calib_version 与会话标定版本
                不一致（V3.11.0 阻断校验，实例直接 FAILED）。
        """
        with self._lock:
            if self._producer is not None:
                return
            if not self._sim_id:
                raise KafkaConnectionError(
                    self._settings.kafka.bootstrap_servers,
                    "EdgeLink 需要 sim_id 渲染 carla.{sim_id}.edge_* Topic，当前为空",
                )
            # V3.11.0：标定版本阻断校验（任一侧为空则兼容放行）
            ensure_calib_version(
                self._calib_version,
                self._session_calib_version,
                session=f"edge_link sim_id={self._sim_id}",
            )
            bootstrap = self._settings.kafka.bootstrap_servers
            # V3.9.1：Topic 自检/补建（broker auto.create 关闭时必须预创建）。
            # 只用真实连接路径时执行；单测注入生产者/消费者工厂视为连接已托管。
            if self._producer_factory is None and self._consumer_factory is None:
                try:
                    self._ensure_topics()
                except KafkaConnectionError:
                    raise
                except Exception as exc:  # noqa: BLE001  自检失败同样快速失败
                    raise KafkaConnectionError(
                        bootstrap,
                        f"edge Topic 自检失败（SIL_EDGE 快速失败）："
                        f"{type(exc).__name__}: {exc}{ssl_failure_hint(exc)}",
                    ) from exc
            try:
                self._producer = (
                    self._producer_factory()
                    if self._producer_factory is not None
                    else self._build_producer()
                )
            except Exception as exc:  # noqa: BLE001  快速失败：明确报错而非假 SIL
                raise KafkaConnectionError(
                    bootstrap,
                    f"edge_sensor 生产者初始化失败（SIL_EDGE 快速失败，不退回脚本自车）："
                    f"{type(exc).__name__}: {exc}{ssl_failure_hint(exc)}",
                ) from exc
            try:
                self._consumer = (
                    self._consumer_factory([self.control_topic])
                    if self._consumer_factory is not None
                    else self._build_consumer()
                )
            except Exception as exc:  # noqa: BLE001
                self._close_producer_locked()
                raise KafkaConnectionError(
                    bootstrap,
                    f"edge_control 消费者初始化失败（SIL_EDGE 快速失败）："
                    f"{type(exc).__name__}: {exc}{ssl_failure_hint(exc)}",
                ) from exc
            self._running.set()
            self._consumer_thread = threading.Thread(
                target=self._consume_loop,
                name=f"EdgeLinkControl-{self._sim_id}",
                daemon=True,
            )
            self._consumer_thread.start()
        logger.info(
            "EdgeLink runtime started: sim_id=%s sensor=%s control=%s group=%s watchdog=%dms",
            self._sim_id,
            self.sensor_topic,
            self.control_topic,
            self.control_group_id,
            self._edge_settings.watchdog_ms,
        )

    def stop(self, timeout_s: float = 3.0) -> None:
        """发送会话 stop 帧、停止消费线程并关闭连接（幂等）。"""
        stop_envelope: Optional[dict[str, Any]] = None
        with self._lock:
            # V3.12.1（H3）：停止前冻结数据质量快照（此后 data_quality 不再随墙钟变化）
            if self._final_quality is None:
                self._final_quality = self._data_quality_locked(time.time())
            if not self._stop_sent and self._producer is not None:
                try:
                    stop_envelope = self._build_session_envelope_locked("stop")
                except Exception as exc:  # noqa: BLE001  stop 帧失败不阻断回收
                    logger.debug(f"EdgeLink stop frame failed: {exc}")
                self._stop_sent = True
            self._running.clear()
            consumer = self._consumer
            producer = self._producer
            thread = self._consumer_thread
            self._consumer = None
            self._producer = None
            self._consumer_thread = None
            self._bound_ego = None
        # V3.9.3：stop 帧在锁外发送（produce/flush 不得持锁阻塞消费线程）
        if stop_envelope is not None and producer is not None:
            try:
                self._send(stop_envelope, producer=producer)
                logger.info(
                    "EdgeLink session stop: sim_id=%s scene=%s",
                    self._sim_id,
                    self._scene_id,
                )
            except Exception as exc:  # noqa: BLE001  stop 帧失败不阻断回收
                logger.debug(f"EdgeLink stop frame failed: {exc}")
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)
        if consumer is not None:
            try:
                consumer.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"EdgeLink consumer close failed: {exc}")
        if producer is not None:
            self._flush_close_producer(producer)
        logger.info(
            "EdgeLink runtime stopped: sim_id=%s control_received=%d steps=%d",
            self._sim_id,
            self._control_count,
            self._steps,
        )

    def _build_producer(self) -> Any:
        """惰性构建 kafka-python KafkaProducer（传感器上行，acks=1 低延迟）。"""
        from kafka import KafkaProducer  # noqa: PLC0415  可选依赖惰性导入

        kwargs: dict[str, Any] = {
            "bootstrap_servers": self._settings.kafka.bootstrap_servers.split(","),
            "acks": 1,
            "linger_ms": _LINGER_MS,
            "retries": 3,
            # V3.12.3：1000→250，限制 tick/编码线程上行阻塞上限（元数据未就绪时
            # 不再把仿真 tick 拖到 1Hz 级；超时仍走既有 send 失败计数路径）
            "max_block_ms": 250,
            "request_timeout_ms": _REQUEST_TIMEOUT_MS,
            "delivery_timeout_ms": _DELIVERY_TIMEOUT_MS,
            # V3.9.2：显式对齐单条记录上限（默认 1 MiB + 协议头预留），否则
            # kafka-python 的默认 1 MiB 会在 send() 同步抛
            # MessageSizeTooLargeError（历史上表现为面板里裸的线程栈）。
            "max_request_size": self._edge_settings.max_record_bytes
            + _MAX_REQUEST_OVERHEAD_BYTES,
            **self._security_kwargs,
        }
        return KafkaProducer(**kwargs)

    def _build_consumer(self) -> Any:
        """惰性构建 kafka-python KafkaConsumer（控制下行，latest 偏移）。"""
        from kafka import KafkaConsumer  # noqa: PLC0415  可选依赖惰性导入

        kwargs: dict[str, Any] = {
            "bootstrap_servers": self._settings.kafka.bootstrap_servers.split(","),
            "group_id": self.control_group_id,
            "auto_offset_reset": "latest",
            "enable_auto_commit": True,
            "value_deserializer": lambda v: v,
            "consumer_timeout_ms": 1000,
            # V3.9.3：控制下行要求低延迟——压缩 broker 最长等待与单批条数，
            # 避免 fetch_max_wait_ms（默认 500ms）叠加看门狗阈值造成误刹。
            "fetch_max_wait_ms": 50,
            "fetch_min_bytes": 1,
            "max_poll_records": 100,
            **self._security_kwargs,
        }
        return KafkaConsumer(self.control_topic, **kwargs)

    def _build_admin(self) -> Any:
        """惰性构建 KafkaAdminClient（仅 Topic 自检/补建，V3.9.1）。"""
        from kafka.admin import KafkaAdminClient  # noqa: PLC0415

        return KafkaAdminClient(
            bootstrap_servers=self._settings.kafka.bootstrap_servers.split(","),
            client_id=f"hunter-sim-edge-{self._sim_id}"[:200],
            **self._security_kwargs,
        )

    def _ensure_topics(self) -> None:
        """确保 ``edge_sensor`` / ``edge_control`` 存在（缺则补建）。

        Raises:
            KafkaConnectionError: Topic 缺失且补建被拒（权限/策略），附按
                ``carla.*`` 前缀授权的口径说明。存在性自检本身失败时只告警，
                不阻断启动——避免在 ACL 只给 Write/Read 的现场把可用链路误
                判为故障。
        """
        admin = self._admin_factory() if self._admin_factory is not None else self._build_admin()
        try:
            try:
                existing = set(admin.list_topics())
            except Exception as exc:  # noqa: BLE001  自检不可用：保持既有行为
                logger.warning(
                    "EdgeLink Topic 存在性自检失败，跳过补建（需给 Kafka 主体对 "
                    f"carla.* 授予 DESCRIBE、或开 auto.create）：{type(exc).__name__}: {exc}"
                )
                return
            missing = [
                topic
                for topic in (self.sensor_topic, self.control_topic)
                if topic not in existing
            ]
            if not missing:
                return
            self._create_topics(admin, missing)
        finally:
            close = getattr(admin, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:  # noqa: BLE001  关闭失败不影响启动
                    logger.debug(f"EdgeLink admin close failed: {exc}")

    def _create_topics(self, admin: Any, missing: list[str]) -> None:
        """补建缺失 Topic；已存在视为成功，权限/策略拒绝给出人工操作指引。"""
        from kafka.admin import NewTopic  # noqa: PLC0415
        from kafka.errors import (  # noqa: PLC0415
            KafkaError,
            TopicAuthorizationFailedError,
        )

        # 单分区：EdgeLink 以 sim_id 为 key，消息本就会落到同一分区，1 分区即可
        # 保序且最省资源。副本数取 min(3, broker 数)——不能用 -1（kafka-python
        # 的 CreateTopics 只到 v3，协议默认值语义不可靠），单 broker 现场必须为 1。
        replication = self._replication_factor(admin)
        new_topics = [
            NewTopic(
                name=topic,
                num_partitions=1,
                replication_factor=replication,
            )
            for topic in missing
        ]
        try:
            admin.create_topics(new_topics, timeout_ms=_TOPIC_CREATE_TIMEOUT_MS)
        except TopicAuthorizationFailedError as exc:
            raise KafkaConnectionError(
                self._settings.kafka.bootstrap_servers,
                f"edge Topic 不存在且 Kafka 主体无 CREATE 权限（{missing}）："
                f"{type(exc).__name__}: {exc}。修法任选其一：① 给该主体授予 "
                f"carla.* 前缀的 CREATE/DESCRIBE/READ/WRITE（ACL 按前缀生效，"
                f"覆盖每轮变化的 sim_id）；② 单机测试环境可另开 broker "
                f"auto.create.topics.enable=true 作兜底（预建在前，CREATE 仍需授）。"
                f"注意 sim_id 每轮都变，手工 kafka-topics.sh 预建不是常规手段；"
                f"Topic 由 EdgeLinkRuntime.start() 用 AdminClient 预建。",
            ) from exc
        except KafkaError as exc:
            # TopicAlreadyExists 属竞态成功；其余（副本数/策略）仍应阻断启动。
            if type(exc).__name__ == "TopicAlreadyExistsError":
                logger.info(f"EdgeLink Topic 已被并发创建：{missing}")
                return
            raise KafkaConnectionError(
                self._settings.kafka.bootstrap_servers,
                f"edge Topic 补建失败（{missing}）：{type(exc).__name__}: {exc}",
            ) from exc
        logger.info(f"EdgeLink Topic 已创建：{missing}（broker auto.create 关闭时必需）")

    @staticmethod
    def _replication_factor(admin: Any) -> int:
        """按在线 broker 数取副本数（上限 3，下限 1）。"""
        try:
            brokers = admin.describe_cluster().get("brokers") or []
            return max(1, min(3, len(brokers)))
        except Exception as exc:  # noqa: BLE001  探测失败按单副本（最保守）
            logger.debug(f"EdgeLink describe_cluster failed, RF=1: {exc}")
            return 1

    def _close_producer_locked(self) -> None:
        """构建消费者失败时回收已建生产者（调用方持锁）。"""
        producer = self._producer
        self._producer = None
        if producer is not None:
            self._flush_close_producer(producer)

    @staticmethod
    def _flush_close_producer(producer: Any) -> None:
        """尽力 flush + close 生产者（桩可能不支持 timeout 参数）。"""
        try:
            producer.flush()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"EdgeLink producer flush failed: {exc}")
        try:
            producer.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"EdgeLink producer close failed: {exc}")

    # ── 每 tick 调用（control_driver hook）────────────────────────────────────

    def step(
        self,
        delta_seconds: float,
        sim_time: Optional[float] = None,
        step_id: Optional[int] = None,
    ) -> Optional[EdgeControl]:
        """取最新控制指令 + 看门狗判定（tick 线程调用）。

        V3.11.0：``sim_time``/``step_id`` 为统一时钟契约入参（旧单参调用兼容），
        用于信封打标与 sim-time 滞后看门狗。

        V3.9.3：Kafka 上行（boot 会话帧 / ego_state 真值）一律移出 ``_lock`` 后发送。
        原实现在持锁状态下走 ``producer.send``（元数据未就绪/缓冲压力时最多阻塞
        ``max_block_ms``=1s），会饿死控制消费线程的 ``_handle_control`` →
        面板「控制延迟 1088ms」超看门狗阈值、看门狗误刹自车。

        Returns:
            当前控制指令；看门狗/等待态返回 ``EdgeControl(0, 0, stale=True)``，
            调用方应零速刹停保持。自车未绑定（场景未就绪）时返回 None。
        """
        session_envelope: Optional[dict[str, Any]] = None
        session_announce = False
        result: Optional[EdgeControl] = None
        stale_log: Optional[tuple[bool, str]] = None
        with self._lock:
            self._steps += 1
            now = time.time()
            if delta_seconds and delta_seconds > 0.0:
                self._step_delta_s = float(delta_seconds)
            # V3.12.1（M1）：暂停/恢复——相邻 step 墙钟间隔远大于 tick 周期时重置
            # 时钟基线并开恢复宽限窗口（暂停期间无 tick，间隔不是链路故障），避免
            # clock_stalled / 看门狗 / 帧屏障把暂停误判成 INVALID。
            resume_gap = (
                self._last_step_wall is not None
                and (now - self._last_step_wall)
                > max(_RESUME_GAP_MIN_S, 10.0 * self._step_delta_s)
            )
            if resume_gap:
                self._last_advance_wall = now
                self._barrier_miss_since_wall = None
                self._barrier_miss_since_sim = None
                self._suppress_control_gap_once = True
                grace_s = max(
                    _RESUME_GRACE_MIN_S,
                    2.0 * self._edge_settings.watchdog_ms / 1000.0
                    + self._edge_settings.sim_lag_timeout_ms / 1000.0,
                )
                self._resume_grace_until = now + grace_s
            self._last_step_wall = now
            self._track_clock_locked(sim_time, now)
            if step_id is not None:
                self._step_id = int(step_id)
            if self._first_step_ts is None:
                self._first_step_ts = now
            self._bind_locked()
            if self._bound_ego is None:
                return None
            if not self._boot_sent:
                session_envelope = self._build_session_envelope_locked("boot")
                session_announce = True
                self._boot_sent = True
                self._last_boot_ts = now
            elif self._boot_resend_due(now):
                # V3.10.3：车端可能晚加入（进程刚起 / 正则订阅尚未发现新 sim_id
                # 的 Topic），而 boot 帧只发一次 → 车端 SessionState 永不 active，
                # 整场零控制。首帧控制到达前按 _BOOT_RESEND_INTERVAL_S 重发；
                # 车端对同 sim_id 的重复 boot 幂等（不重置看门狗与计数）。
                session_envelope = self._build_session_envelope_locked("boot")
                self._boot_resends += 1
                self._last_boot_ts = now
            watchdog_s = self._edge_settings.watchdog_ms / 1000.0
            in_grace = (
                self._resume_grace_until is not None
                and now < self._resume_grace_until
            )
            stale_state: Optional[str] = None
            age: Optional[float] = None
            sim_lag: Optional[float] = None
            if self._last_control_recv_ts is None:
                # 尚未收到任何控制帧：零速保持，等待车端全栈产出 /cmd_vel
                self._waiting_first = True
                self._interrupted = False
                stale_state = "waiting_first"
                if self._first_control_timeout(now):
                    result = EdgeControl(
                        0.0,
                        0.0,
                        stale=True,
                        fatal=True,
                        reason=(
                            "edge_control_unavailable: 会话已建立 "
                            f"{now - (self._first_step_ts or now):.1f}s 内未收到车端任何 "
                            "/cmd_vel（首帧控制超时，EDGE_LINK_FIRST_CONTROL_TIMEOUT_S）"
                        ),
                    )
                else:
                    result = EdgeControl(0.0, 0.0, stale=True)
            else:
                self._waiting_first = False
                age = now - self._last_control_recv_ts
                self._control_age_s = age
                # V3.11.0：墙钟断流判据之外叠加 sim-time 滞后判据（车端进程
                # 卡死但心跳线程仍在发帧时，墙钟 age 不会超阈，仿真时钟却已停滞）
                # V3.12.1（M1）：恢复宽限期内不判 sim 滞后也不记看门狗留痕
                sim_stale = False if in_grace else self._sim_lag_exceeded_locked(now)
                if self._sim_time is not None and self._last_control_sim_ts is not None:
                    sim_lag = self._sim_time - self._last_control_sim_ts
                if age > watchdog_s or sim_stale:
                    if in_grace:
                        # 安全上零速保持，但不计故障（暂停后车端帧未及时恢复属预期）
                        result = EdgeControl(0.0, 0.0, stale=True)
                        stale_state = "grace"
                    else:
                        self._interrupted = True
                        self._sim_lag_tripped = sim_stale and age <= watchdog_s
                        self._watchdog_tripped_any = True
                        result = EdgeControl(0.0, 0.0, stale=True)
                        if sim_stale and age > watchdog_s:
                            stale_state = "watchdog_age+sim_lag"
                        elif sim_stale:
                            stale_state = "sim_lag"
                        else:
                            stale_state = "watchdog_age"
                else:
                    self._interrupted = False
                    self._sim_lag_tripped = False
                    stale_state = "active"
                    if self._edge_settings.frame_barrier:
                        result = self._apply_barrier_control_locked(now)
                    else:
                        result = self._apply_control_locked(now)
            if stale_state is not None and stale_state != self._stale_state_logged:
                stale_log = self._build_stale_transition_log(
                    stale_state, self._stale_state_logged, age, sim_lag
                )
                self._stale_state_logged = stale_state
        if stale_log is not None:
            # V3.12.5：状态跃迁日志移出锁外输出（只增日志，不改变任何控制判定）
            is_warn, message = stale_log
            if is_warn:
                logger.warning(message)
            else:
                logger.info(message)
        if session_envelope is not None:
            self._send(session_envelope)
            if session_announce:
                logger.info(
                    "EdgeLink session %s: sim_id=%s scene=%s",
                    "boot",
                    self._sim_id,
                    self._scene_id,
                )
            else:
                logger.debug(
                    "EdgeLink session %s resend: sim_id=%s", "boot", self._sim_id
                )
        self._publish_ego_state()
        return result

    def _build_stale_transition_log(
        self,
        state: str,
        prev_state: Optional[str],
        age: Optional[float],
        sim_lag: Optional[float],
    ) -> tuple[bool, str]:
        """构造控制状态跃迁日志（V3.12.5，只增日志、调用方持锁、不参与任何判定）。

        现场真 SIL 卡滞需区分「链路断流刹停」的三类来源（墙钟 age 超 watchdog、
        仿真时钟 sim_ts 滞后超 sim_lag_timeout、暂停恢复宽限期）与等待首帧态，
        本方法把跃迁前后的状态与四个数值打在同一条日志里，一次运行即可归因。

        Returns:
            ``(is_warn, message)``：非 active 为 WARNING（断流），active 为 INFO（恢复）。
        """
        settings = self._edge_settings
        age_txt = "n/a" if age is None else f"{age * 1000.0:.0f}"
        lag_txt = "n/a" if sim_lag is None else f"{sim_lag:.2f}"
        sim_txt = "n/a" if self._sim_time is None else f"{self._sim_time:.2f}"
        message = (
            f"sim_id={self._sim_id} state={prev_state or 'init'}->{state} "
            f"age_ms={age_txt} watchdog_ms={settings.watchdog_ms} "
            f"sim_lag_s={lag_txt} sim_lag_limit_ms={settings.sim_lag_timeout_ms} "
            f"sim_time={sim_txt} control_sim_ts={self._last_control_sim_ts} "
            f"published_step_id={self._published_step_id} "
            f"control_step_id={self._last_control_step_id} "
            f"barrier_miss={self._barrier_miss_count} "
            f"control_frames={self._control_count} steps={self._steps}"
        )
        if state == "active":
            return False, f"EdgeLink 控制恢复: {message}"
        return True, f"EdgeLink 控制断流: {message}"

    def _sim_lag_exceeded_locked(self, now: Optional[float] = None) -> bool:
        """控制帧 sim_ts 是否落后当前 sim_time 超阈（调用方持锁，V3.11.0）。

        任一仿真时钟未知（旧版车端不带 sim_ts / tick 未广播时钟）或
        ``sim_lag_timeout_ms=0`` 时跳过判据，保持存量行为。
        V3.12.1（M1）：暂停恢复宽限期内跳过判据（暂停不是车端滞后）。
        V3.12.9：超阈需连续持续 ``sim_lag_confirm_s``（默认 1.0s 墙钟）才判 stale——
        控制帧 sim_ts 由车端透传「最近消费到的上行 sim_ts」，消费峰谷/网络抖动会让
        它周期性短时落到 1000ms 阈值边缘；旧实现首判即刹停（2026-12-24 现场整轮
        148 次 active->sim_lag，车辆周期性被刹停 → “走一步停一步”）。
        """
        if now is None:
            now = time.time()
        if self._resume_grace_until is not None and now < self._resume_grace_until:
            self._sim_lag_over_since = None
            return False
        limit_ms = self._edge_settings.sim_lag_timeout_ms
        if limit_ms <= 0 or self._sim_time is None or self._last_control_sim_ts is None:
            self._sim_lag_over_since = None
            return False
        # V3.12.8：取绝对偏差——车端控制帧 sim_ts 超前当前 sim_time（时钟口径错位/混钟）
        # 同样是链路时序异常，旧实现只判正值会使负滞后永不触发、看门狗形同虚设。
        over = abs(self._sim_time - self._last_control_sim_ts) > limit_ms / 1000.0
        if not over:
            self._sim_lag_over_since = None
            return False
        if self._sim_lag_over_since is None:
            self._sim_lag_over_since = now
        confirm = float(getattr(self._edge_settings, "sim_lag_confirm_s", 0.0) or 0.0)
        if confirm > 0.0 and (now - self._sim_lag_over_since) < confirm:
            # 超限仍在确认窗口内：不判 stale（也不计入质量标记）
            return False
        # V3.12.0：留痕供 data_quality 判 control_starved/clock_stalled
        self._lag_tripped_any = True
        return True

    def _track_clock_locked(self, sim_time: Optional[float], now: float) -> None:
        """跟踪仿真时钟推进/停滞/倒退（调用方持锁，V3.12.0）。

        * 倒退：新 sim_time 小于上次（超浮点容差）→ 标记 ``clock_regressed``；
        * 停滞：相邻两次推进之间的墙钟间隔记入 ``clock_stall_max_ms``；
        * 本方法同时负责写入 ``_sim_time``（sim_time 为 None 时不动）。
        """
        if sim_time is None:
            return
        new_sim = float(sim_time)
        if self._sim_time is None:
            self._last_advance_wall = now
        elif new_sim < self._sim_time - 1e-9:
            self._clock_regressed = True
        elif new_sim > self._sim_time + 1e-9:
            if self._last_advance_wall is not None:
                stall_ms = max(0.0, (now - self._last_advance_wall) * 1000.0)
                if stall_ms > self._clock_stall_max_ms:
                    self._clock_stall_max_ms = stall_ms
            self._last_advance_wall = now
        self._sim_time = new_sim

    def _apply_control_locked(self, now: float) -> EdgeControl:
        """应用最新控制帧（调用方持锁；帧屏障满足或未启用时使用，V3.12.1）。

        帧屏障未满足的保持/超时处理在 :meth:`_apply_barrier_control_locked`
        （V3.12.2：非阻塞，每 tick 判定一次）；本方法只做「满足后应用」与 miss
        计时重置。
        """
        self._barrier_miss_since_wall = None
        self._barrier_miss_since_sim = None
        self._applied_linear_x = self._latest_linear_x
        self._applied_angular_z = self._latest_angular_z
        self._applied_sim_ts = self._last_control_sim_ts
        self._applied_step_id = self._last_control_step_id
        self._has_applied_control = True
        return EdgeControl(
            self._latest_linear_x,
            self._latest_angular_z,
            stale=False,
            sim_ts=self._last_control_sim_ts,
            step_id=self._last_control_step_id,
        )

    def _apply_barrier_control_locked(self, now: float) -> EdgeControl:
        """帧屏障判定 + 应用（调用方持锁，非阻塞，V3.12.2）。

        V3.12.1（H6）的每 tick ``Condition.wait`` 阻塞门控在 50Hz tick 中等待车端
        echo（编码线程持续发布新帧 + 完整 RTT），实测把 tick 拖到 ~10Hz（steps 仅
        2282 / 219s 墙钟）并连锁触发 sim 时钟迟滞、看门狗刹停与屏障超时。本方法
        每 tick 只在持锁下判定一次、立即返回：

        * 落后不超过 ``frame_barrier_slack_steps``（默认 10 步=200ms，覆盖 RTT
          与编码线程抖动）→ 视为满足，应用最新控制；
        * 超过容忍窗口 → 计一次 ``barrier_miss``，保持上一已应用控制（无则零速
          刹停）；连续 miss 超 ``sim_lag_timeout_ms`` → 刹停并置
          ``barrier_timeout``（评估判 INVALID(data_barrier_timeout)）。
        """
        if not self._barrier_violated_locked(now):
            self._barrier_miss_since_wall = None
            self._barrier_miss_since_sim = None
            return self._apply_control_locked(now)
        self._barrier_miss_count += 1
        if self._barrier_miss_since_wall is None:
            self._barrier_miss_since_wall = now
            self._barrier_miss_since_sim = self._sim_time
        limit_ms = self._edge_settings.sim_lag_timeout_ms
        if limit_ms <= 0:
            return self._hold_on_barrier_miss_locked()
        elapsed_s = self._barrier_miss_elapsed_locked(now)
        if elapsed_s > limit_ms / 1000.0:
            self._trip_barrier_timeout_locked()
            return EdgeControl(0.0, 0.0, stale=True, barrier_miss=True)
        return self._hold_on_barrier_miss_locked()

    def _hold_on_barrier_miss_locked(self) -> EdgeControl:
        """屏障未满足但未超时：保持上一已应用控制，无则零速刹停（调用方持锁）。"""
        if self._has_applied_control:
            return EdgeControl(
                self._applied_linear_x,
                self._applied_angular_z,
                stale=False,
                sim_ts=self._applied_sim_ts,
                step_id=self._applied_step_id,
                barrier_miss=True,
            )
        return EdgeControl(0.0, 0.0, stale=True, barrier_miss=True)

    def _trip_barrier_timeout_locked(self) -> None:
        """标记帧屏障超时（幂等，只告警一次，调用方持锁）。"""
        if not self._barrier_timeout_tripped:
            self._barrier_timeout_tripped = True
            logger.error(
                "EdgeLink 帧屏障超时：控制帧 step_id=%s 连续落后已发布传感器帧 "
                "step_id=%s 超 %dms → 刹停并判 INVALID(data_barrier_timeout)",
                self._last_control_step_id,
                self._published_step_id,
                self._edge_settings.sim_lag_timeout_ms,
            )

    def _barrier_violated_locked(self, now: Optional[float] = None) -> bool:
        """帧屏障是否未满足（调用方持锁）。

        未开启 / 尚未发布任何带 step_id 的传感器帧时跳过（保持存量行为）；
        已发布但控制帧不带 step_id（旧版车端）视为未满足。
        V3.12.1（M1）：暂停恢复宽限期内不判屏障（车端 echo 需时间追上）。
        """
        if not self._edge_settings.frame_barrier:
            return False
        if now is None:
            now = time.time()
        if self._resume_grace_until is not None and now < self._resume_grace_until:
            return False
        if self._published_step_id is None:
            return False
        if self._last_control_step_id is None:
            return True
        # V3.12.2：容忍窗口——控制 step_id 落后不超 slack 步视为满足（RTT/抖动）
        slack = max(0, int(self._edge_settings.frame_barrier_slack_steps or 0))
        threshold = max(0, self._published_step_id - slack)
        return self._last_control_step_id < threshold

    def _barrier_miss_elapsed_locked(self, now: float) -> float:
        """连续 miss 持续时长（秒，调用方持锁）：取仿真时钟差与墙钟差较大者。

        V3.12.2：非阻塞判定下 tick 可能因机器负载变慢（仿真时钟推进比墙钟慢），
        两者取大才能在真实运行时间上按时超时；单测冻结时钟时仍可由 sim_time
        推进触发。
        """
        elapsed = 0.0
        if self._barrier_miss_since_sim is not None and self._sim_time is not None:
            elapsed = max(0.0, self._sim_time - self._barrier_miss_since_sim)
        if self._barrier_miss_since_wall is not None:
            elapsed = max(elapsed, max(0.0, now - self._barrier_miss_since_wall))
        return elapsed

    def _first_control_timeout(self, now: float) -> bool:
        """首帧控制是否已超时（幂等，只告警一次）。

        会话已建立但累计 ``first_control_timeout_s`` 仍未收到任何 ``/cmd_vel``
        时，返回 True 要求调用方结束场景：否则会拉完整个 ``duration_seconds``、
        录下数百 MB~GB mcap、再判 fail，把一次配置缺失拖成十几分钟的无效跑。
        """
        timeout_s = self._edge_settings.first_control_timeout_s
        if timeout_s <= 0.0 or self._first_step_ts is None:
            return False
        waited = now - self._first_step_ts
        if waited < timeout_s:
            return False
        if not self._first_control_fatal:
            self._first_control_fatal = True
            logger.error(
                "edge_control_unavailable: 会话已建立 %.1fs，仍未收到车端任何 /cmd_vel"
                "（首帧控制超时 %.0fs，EDGE_LINK_FIRST_CONTROL_TIMEOUT_S）→ 结束场景并判 fail。"
                "请查车端：sil_bridge 是否在跑且绑定 sim_id=%s、ros2 topic hz /cmd_vel 是否有输出、"
                "mapping cruise 是否已启动（/auto_mission/start_mapping_cruise）",
                waited,
                timeout_s,
                self._sim_id,
            )
        return True

    def _boot_resend_due(self, now: float) -> bool:
        """首帧控制到达前是否需要重发 boot（V3.10.3，幂等信令）。

        一旦收到任何控制帧就停止重发：此时车端已绑定会话，boot 已无意义，
        继续发只会白占上行带宽。
        """
        if self._last_control_recv_ts is not None:
            return False
        if self._last_boot_ts is None:
            return True
        return (now - self._last_boot_ts) >= _BOOT_RESEND_INTERVAL_S

    def status_override(self) -> Optional[tuple[str, Optional[str]]]:
        """看门狗/等待态 → PAUSED + 原因；控制正常流动时 None（运行器自行上报）。"""
        if self._waiting_first:
            return ("PAUSED", "edge_control_waiting")
        if self._interrupted:
            reason = "edge_control_sim_stale" if self._sim_lag_tripped else "edge_control_watchdog"
            return ("PAUSED", reason)
        if self._barrier_timeout_tripped:
            return ("PAUSED", "edge_control_barrier_timeout")
        return None

    # ── 传感器上行（edge_link_sink 回调，编码 worker 线程调用）─────────────────

    def publish_sensor(
        self,
        stream: str,
        sim_ts: float,
        wall_ts_ns: int,
        payload: bytes,
        meta: Optional[dict[str, Any]] = None,
    ) -> bool:
        """馈送一帧传感器（复用现有编码产物，限频 + 尺寸保护 + base64 信封）。

        Args:
            stream: 流名（rgb/depth/lidar/imu）。
            sim_ts: CARLA 仿真经过秒。
            wall_ts_ns: 墙钟 epoch 纳秒。
            payload: 已编码字节（JPEG / 32FC1 / XYZ float32 / IMU 打包）。
            meta: 流元数据（尺寸/编码/frame_id 等）。

        Returns:
            是否实际发送（限频/超限/不可用返回 False）。
        """
        if not payload:
            return False
        meta_dict = dict(meta or {})
        explicit_step = _optional_int(meta_dict.get("step_id"))
        fps = self._fps_for(stream)
        now = time.time()
        with self._lock:
            if self._producer is None:
                return False
            self._seen_streams.add(stream)
            step_id = (
                explicit_step
                if explicit_step is not None
                else int(round(float(sim_ts) / self._step_delta_s))
            )
            # V3.12.0：传感器帧 meta 统一打 step_id（帧屏障与车端 echo 同源）；
            # V3.12.1（M3）：真实链路由场景显式传入 meta.step_id，此处仅兜底回退。
            meta_dict["step_id"] = step_id
            # V3.12.1（M2）：限频节流用上次尝试时刻（失败帧不推进发送计数）
            # V3.12.3：优先按采集时刻 sim_ts cadence 限频（见 _rate_allowed_locked）
            if not self._rate_allowed_locked(stream, float(sim_ts), now, fps):
                self._rate_drops[stream] = self._rate_drops.get(stream, 0) + 1
                return False
            if len(payload) > self._edge_settings.max_payload_bytes:
                self._size_drops[stream] = self._size_drops.get(stream, 0) + 1
                logger.warning(
                    "EdgeLink 帧超尺寸上限丢弃：stream=%s bytes=%d limit=%d",
                    stream,
                    len(payload),
                    self._edge_settings.max_payload_bytes,
                )
                return False
            # V3.12.1（H1/M2）：单流序号预取，发送成功后才提交（失败不产生缺口）
            seq = self._seq_by_stream.get(stream, 0) + 1
        envelope = {
            "stream": stream,
            "sim_ts": float(sim_ts),
            "wall_ts_ns": int(wall_ts_ns),
            "seq": seq,
            "meta": meta_dict,
            "payload_b64": base64.b64encode(payload).decode("ascii"),
        }
        sent = self._send(envelope)
        with self._lock:
            if sent:
                self._commit_sent_locked(stream, seq, now, step_id)
            else:
                self._send_failures[stream] = self._send_failures.get(stream, 0) + 1
        return sent

    def _fps_for(self, stream: str) -> float:
        """流的上行限频（Hz）；未知流不限频（返回 0）。"""
        field = _STREAM_FPS_FIELDS.get(stream)
        if field is None:
            return 0.0
        try:
            return float(getattr(self._edge_settings, field, 0.0))
        except (TypeError, ValueError):
            # 兜底：非法值不得让 stats 热路径抛错，退回该字段声明的默认档
            # （不能返回 0，否则变成不限频而撑爆带宽）。
            default = type(self._edge_settings).model_fields[field].default
            return float(default)

    def frame_fps_map(self) -> dict[str, float]:
        """各流上行限频表（Hz，只读，V3.12.3）。

        供场景采集回调做早筛：超频帧在 ``bytes(raw_data)`` 全量拷贝与入队前丢弃，
        避免 2MB 级点云/图像洪峰把编码线程与上行队列打满。
        """
        return {name: self._fps_for(name) for name in _STREAM_FPS_FIELDS}

    def _rate_allowed_locked(
        self, stream: str, sim_ts: Optional[float], now: float, fps: float
    ) -> bool:
        """上行限频判定（调用方持锁，V3.12.3）。

        - ``fps<=0``：不限频（未知流），不写任何状态；
        - 有 ``sim_ts``：按采集时刻 cadence 判定（首帧放行；超频不推进 sim 轴，
          下帧相对上次**接受**帧重新判定；sim 停滞/回退时退回墙钟轴兜底），
          避免编码队列积压把采集时刻节奏变成「处理时刻突发」；
        - 无 ``sim_ts``：墙钟轴 ``_rate_limited``。
        """
        if fps <= 0:
            return True
        if sim_ts is None:
            if _rate_limited(now, self._last_attempt_ts.get(stream, 0.0), fps):
                return False
            self._last_attempt_ts[stream] = now
            return True
        last_sim = self._last_attempt_sim.get(stream)
        if last_sim is None:
            # 首帧放行（不能用 sim_ts vs 0.0 判，sim_ts=0.02 会被误判超限）
            self._last_attempt_sim[stream] = sim_ts
            self._last_attempt_ts[stream] = now
            return True
        if sim_ts > last_sim + 1e-9:
            if sim_ts - last_sim < (1.0 / fps) - 1e-9:
                return False
            self._last_attempt_sim[stream] = sim_ts
            self._last_attempt_ts[stream] = now
            return True
        # sim_ts 停滞/回退（None 已在上方处理）：走墙钟轴兜底
        if _rate_limited(now, self._last_attempt_ts.get(stream, 0.0), fps):
            return False
        self._last_attempt_sim[stream] = sim_ts
        self._last_attempt_ts[stream] = now
        return True

    def _publish_ego_state(self) -> None:
        """按 ego_state_fps 馈送自车速度/横摆角速度/位姿（tick 线程）。

        V3.9.3：读 CARLA 与 Kafka ``send`` 均在锁外执行，仅计数/限频在锁内，
        避免阻塞控制消费线程（控制延迟虚高/看门狗误刹）。
        """
        fps = self._edge_settings.ego_state_fps
        now = time.time()
        with self._lock:
            if self._producer is None:
                return
            self._seen_streams.add("ego_state")
            # V3.12.1（M2）：限频节流用上次尝试时刻
            # V3.12.3：按 tick 广播的仿真时钟 sim_ts cadence 限频（缺失走墙钟轴），
            # 并把限频丢弃计入 _rate_drops（面板与车端诊断同口径）
            if not self._rate_allowed_locked("ego_state", self._sim_time, now, fps):
                self._rate_drops["ego_state"] = (
                    self._rate_drops.get("ego_state", 0) + 1
                )
                return
            ego = self._bound_ego
        state = self._read_ego_state(ego)
        if state is None:
            return
        with self._lock:
            if self._producer is None:
                return
            seq = self._seq_by_stream.get("ego_state", 0) + 1
            # V3.11.0：信封 sim_ts 取 tick 广播的仿真时钟（旧实现恒 0.0，
            # 车端无法据此对齐 ROS stamp）；payload 同步打标供回放/评估对齐
            sim_ts = (
                self._sim_time
                if self._sim_time is not None
                else float(state.get("sim_ts", 0.0) or 0.0)
            )
            state["sim_ts"] = sim_ts
            ego_step_id = self._step_id
            if ego_step_id is None:
                ego_step_id = int(round(sim_ts / self._step_delta_s))
            state["step_id"] = ego_step_id
            meta: dict[str, Any] = {"frame_id": "base_link", "encoding": "json"}
            meta["step_id"] = ego_step_id
            if self._run_id:
                meta["run_id"] = self._run_id
            if self._calib_version:
                meta["calib_version"] = self._calib_version
            payload = json.dumps(state, default=str).encode("utf-8")
            envelope = {
                "stream": "ego_state",
                "sim_ts": sim_ts,
                "wall_ts_ns": int(now * 1e9),
                "seq": seq,
                "meta": meta,
                "payload_b64": base64.b64encode(payload).decode("ascii"),
            }
        sent = self._send(envelope)
        with self._lock:
            if sent:
                self._commit_sent_locked("ego_state", seq, now, ego_step_id)
            else:
                self._send_failures["ego_state"] = (
                    self._send_failures.get("ego_state", 0) + 1
                )

    def _read_ego_state(self, ego: Any = None) -> Optional[dict[str, Any]]:
        """读自车真值（tick 线程 = 信箱 owner，直读安全）；失败降级 None。

        CARLA ``get_angular_velocity`` 返回 deg/s，统一转 rad/s（ROS 口径）。
        """
        ego = ego if ego is not None else self._bound_ego
        if ego is None:
            return None
        try:
            transform = ego.get_transform()
            loc = transform.location
            rot = transform.rotation
            vel = ego.get_velocity()
            ang = ego.get_angular_velocity()
            speed = math.sqrt(vel.x ** 2 + vel.y ** 2 + vel.z ** 2)
            return {
                "speed_ms": round(speed, 4),
                "velocity": [round(vel.x, 4), round(vel.y, 4), round(vel.z, 4)],
                "yaw_rate": round(math.radians(float(ang.z)), 6),
                "angular_velocity": [
                    round(math.radians(float(ang.x)), 6),
                    round(math.radians(float(ang.y)), 6),
                    round(math.radians(float(ang.z)), 6),
                ],
                "pose": {
                    "x": round(float(loc.x), 4),
                    "y": round(float(loc.y), 4),
                    "z": round(float(loc.z), 4),
                    "yaw": round(math.radians(float(rot.yaw)), 6),
                    "pitch": round(math.radians(float(rot.pitch)), 6),
                    "roll": round(math.radians(float(rot.roll)), 6),
                },
            }
        except Exception as exc:  # noqa: BLE001  单帧读取失败不阻断场景
            logger.debug(f"EdgeLink ego_state read failed: {exc}")
            return None

    # ── 会话信令 ────────────────────────────────────────────────────────────

    def _build_session_envelope_locked(self, phase: str) -> dict[str, Any]:
        """构造会话 boot/stop 信封（调用方持锁；不做 Kafka I/O）。

        V3.11.0：meta 携带仿真时钟与 run_id/calib_version/seed，车端据此
        绑定会话、切换 sim_time  stamp 与复现确定性配置。
        """
        sim_ts = self._sim_time if self._sim_time is not None else 0.0
        meta: dict[str, Any] = {
            "phase": phase,
            "sim_id": self._sim_id,
            "scene_id": self._scene_id,
            "map_id": self._map_id,
            "sim_ts": sim_ts,
        }
        if self._step_id is not None:
            meta["step_id"] = self._step_id
        if self._run_id:
            meta["run_id"] = self._run_id
        if self._calib_version:
            meta["calib_version"] = self._calib_version
        if self._seed is not None:
            meta["seed"] = self._seed
        if phase == "boot":
            meta["initial_pose"] = self._read_ego_state()
            meta["streams"] = ["rgb", "depth", "lidar", "imu", "ego_state"]
            meta["watchdog_ms"] = self._edge_settings.watchdog_ms
            # V3.12.4：沿自车出生车道链生成的 SIL 航点（CARLA 系；车端翻系落盘）
            if self._waypoints:
                meta["waypoints"] = [dict(point) for point in self._waypoints]
        seq = self._next_seq_locked("session")
        return {
            "stream": "session",
            "sim_ts": sim_ts,
            "wall_ts_ns": int(time.time() * 1e9),
            "seq": seq,
            "meta": meta,
            "payload_b64": "",
        }

    def _send_session(self, phase: str, *, announce: bool = True) -> None:
        """发送会话 boot/stop 帧（锁内构造、锁外发送，不持锁走 Kafka I/O）。

        Args:
            phase: ``boot`` / ``stop``。
            announce: 是否落 INFO；重发的 boot 只留 DEBUG，避免每 2 s 刷屏。
        """
        with self._lock:
            envelope = self._build_session_envelope_locked(phase)
        self._send(envelope)
        if announce:
            logger.info(
                "EdgeLink session %s: sim_id=%s scene=%s",
                phase,
                self._sim_id,
                self._scene_id,
            )
        else:
            logger.debug("EdgeLink session %s resend: sim_id=%s", phase, self._sim_id)

    # ── 控制下行消费 ────────────────────────────────────────────────────────

    def _consume_loop(self) -> None:
        """控制消费主循环（独立线程，latest-wins）。"""
        try:
            import kafka  # noqa: F401,PLC0415  探测依赖
        except ImportError:
            logger.error("kafka-python not installed, EdgeLink control consumer disabled")
            self._running.clear()
            return
        group_auth_hint_logged = False
        while self._running.is_set():
            consumer = self._consumer
            if consumer is None:
                time.sleep(0.2)
                continue
            try:
                batches = consumer.poll(timeout_ms=100)
            except Exception as exc:  # noqa: BLE001  轮询失败退避重试，不退出循环
                if not group_auth_hint_logged and _is_group_auth_error(exc):
                    # V3.10.5：消费组授权失败时只落一条 ERROR（避免 0.5s 刷屏），
                    # 明确指出 GROUP ACL 与 topic ACL 是两套权限。
                    group_auth_hint_logged = True
                    logger.error(
                        "EdgeLink control consumer 消费组授权失败（group=%s）：%s: %s。"
                        "topic 权限 ≠ group 权限：请给仿真端 mTLS 主体授予 GROUP "
                        "READ/DESCRIBE on %s（同时保留 topic %s 的 READ）；"
                        "或改用 broker 已授权的固定组名 EDGE_LINK_CONTROL_GROUP_ID"
                        "（不要每轮新建组）。",
                        self.control_group_id,
                        type(exc).__name__,
                        exc,
                        self._group_acl_target(),
                        self.control_topic,
                    )
                else:
                    logger.warning(f"EdgeLink control poll error: {exc}")
                time.sleep(0.5)
                continue
            if not batches:
                continue
            for messages in batches.values():
                for msg in messages:
                    self._handle_control(msg.value)

    def _group_acl_target(self) -> str:
        """消费组 ACL 提示用的组名口径（模板写法同时给出前缀）。"""
        base = self._edge_settings.control_group_id
        if "{sim_id}" in base:
            prefix = base.split("{sim_id}", 1)[0]
            return f"{self.control_group_id}（或前缀 ACL {prefix}*）"
        return self.control_group_id

    def _handle_control(self, raw: bytes) -> None:
        """解析一帧控制指令并更新最新值（按 seq 去重/丢乱序）。"""
        try:
            frame = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
            self._control_errors += 1
            return
        if not isinstance(frame, dict):
            self._control_errors += 1
            return
        try:
            linear_x = float(frame.get("linear_x", 0.0))
            angular_z = float(frame.get("angular_z", 0.0))
        except (TypeError, ValueError):
            self._control_errors += 1
            return
        if not (math.isfinite(linear_x) and math.isfinite(angular_z)):
            self._control_errors += 1
            return
        seq = _optional_int(frame.get("seq"))
        wall_ts_ns = _optional_int(frame.get("wall_ts_ns"))
        # V3.11.0：控制帧绑定的仿真时钟（旧版车端无字段 → None，仅墙钟判据）
        sim_ts = _optional_float(frame.get("sim_ts"))
        step_id = _optional_int(frame.get("step_id"))
        # V3.12.1（H2）：车端链路质量快照（recv/last_sim_ts/clock_stalled_ms）与受控标记
        edge_quality = _parse_edge_quality(frame.get("quality"))
        raw_flags = frame.get("quality_flags")
        edge_flags = (
            [str(flag) for flag in raw_flags if str(flag) in _QUALITY_FLAGS]
            if isinstance(raw_flags, (list, tuple))
            else []
        )
        # V3.9.3：接收时刻在抢锁前记录，避免临界区排队放大 control_age
        recv_ts = time.time()
        with self._lock:
            if seq is not None and self._last_control_seq is not None and seq <= self._last_control_seq:
                return  # 重复/乱序：latest-wins 只接受更新的 seq
            if self._suppress_control_gap_once:
                # V3.12.1（M1）：暂停恢复后第一帧跨暂停间隔不计入控制到达间隔
                self._suppress_control_gap_once = False
            elif self._last_control_recv_ts is not None:
                gap_s = max(0.0, recv_ts - self._last_control_recv_ts)
                if gap_s > self._max_control_gap_s:
                    self._max_control_gap_s = gap_s
            self._latest_linear_x = linear_x
            self._latest_angular_z = angular_z
            self._last_control_recv_ts = recv_ts
            self._last_control_wall_ts_ns = wall_ts_ns
            if sim_ts is not None:
                self._last_control_sim_ts = sim_ts
            if step_id is not None:
                self._last_control_step_id = step_id
            if seq is not None:
                if self._last_control_seq is not None and seq > self._last_control_seq + 1:
                    self._control_seq_gaps += seq - self._last_control_seq - 1
                self._last_control_seq = seq
            self._control_count += 1
            self._control_stamps.append(recv_ts)
            if edge_quality is not None:
                self._edge_quality = edge_quality
                self._edge_quality_flags = edge_flags
            elif edge_flags:
                self._edge_quality_flags = edge_flags

    # ── 内部 ────────────────────────────────────────────────────────────────

    def _bind_locked(self) -> None:
        """延迟绑定当前运行器自车（场景重载自车替换时刷新引用，调用方持锁）。"""
        runner = self._runner_provider()
        if runner is None:
            return
        ego = getattr(runner, "ego_vehicle", None)
        if ego is not None:
            self._bound_ego = ego

    def _next_seq_locked(self, stream: str) -> int:
        """推进并返回单流单调序号（调用方持锁，立即提交；会话信令帧用）。"""
        seq = self._seq_by_stream.get(stream, 0) + 1
        self._seq_by_stream[stream] = seq
        return seq

    def _commit_sent_locked(
        self, stream: str, seq: int, now: float, step_id: Optional[int]
    ) -> None:
        """发送成功后提交单流序号/发送计数/时刻（调用方持锁，V3.12.1 H1/M2）。"""
        self._seq_by_stream[stream] = seq
        self._sent_counts[stream] = self._sent_counts.get(stream, 0) + 1
        self._last_send_ts[stream] = now
        self._stamp_send_locked(stream, now)
        if step_id is not None:
            self._remember_published_step_locked(step_id)

    def _remember_published_step_locked(self, step_id: int) -> None:
        """记录已发布的传感器帧最大 step_id（帧屏障基准，调用方持锁，V3.12.0）。"""
        if self._published_step_id is None or step_id > self._published_step_id:
            self._published_step_id = step_id

    def _stamp_send_locked(self, stream: str, now: float) -> None:
        """记一次实际上行样本（调用方持锁）；仅用于馈送速率滑窗。"""
        stamps = self._send_stamps.get(stream)
        if stamps is None:
            stamps = deque(maxlen=_MAX_FPS_SAMPLES)
            self._send_stamps[stream] = stamps
        stamps.append(now)

    def _send(self, envelope: dict[str, Any], producer: Any = None) -> bool:
        """发送一条 JSON 信封到传感器上行 Topic（best-effort，不阻断仿真）。

        ``producer`` 显式传入用于 stop 帧：此时 ``self._producer`` 已清空但连接待关闭。
        """
        producer = producer if producer is not None else self._producer
        if producer is None:
            return False
        key = self._sim_id.encode("utf-8")
        try:
            value = json.dumps(envelope, default=str).encode("utf-8")
        except (TypeError, ValueError) as exc:
            self._send_errors += 1
            logger.warning(f"EdgeLink envelope serialize failed: {exc}")
            return False
        # V3.9.2：按**序列化后**记录尺寸判限（而不是只看 base64 前的 payload）。
        # 超出 broker/producer 上限的记录 kafka-python 会在 send() 同步抛
        # MessageSizeTooLargeError，异常栈直接冒到面板且不带 stream/尺寸上下文；
        # 这里提前丢弃并计数，日志给出可执行的处置。
        limit = self._edge_settings.max_record_bytes
        if len(value) > limit:
            stream = str(envelope.get("stream") or "unknown")
            self._record_drops += 1
            self._size_drops[stream] = self._size_drops.get(stream, 0) + 1
            now = time.time()
            if now - self._last_size_drop_log_ts >= _SIZE_DROP_LOG_INTERVAL_S:
                self._last_size_drop_log_ts = now
                logger.warning(
                    "EdgeLink 记录超限丢弃：stream=%s bytes=%d limit=%d"
                    "（EDGE_LINK_MAX_RECORD_BYTES，须 ≤ broker message.max.bytes）"
                    "——可降该流 fps/分辨率，或让运维抬高 broker message.max.bytes "
                    "后同步调大本值",
                    stream,
                    len(value),
                    limit,
                )
            return False
        try:
            producer.send(self.sensor_topic, key=key, value=value)
        except Exception as exc:  # noqa: BLE001  发送失败计数降级，不冒泡阻断
            self._send_errors += 1
            now = time.time()
            # V3.9.1：Topic 缺失时每条 send() 都会抛 KafkaTimeoutError（1Hz×5 流），
            # 不节流会在面板刷出上千条同因告警，掩盖真正的首因。首条必报，其后
            # 每 10s 汇总一次被抑制条数。
            if now - self._last_send_error_log_ts >= _SEND_ERROR_LOG_INTERVAL_S:
                suppressed = self._send_error_suppressed
                self._send_error_suppressed = 0
                self._last_send_error_log_ts = now
                suffix = f"（近 {_SEND_ERROR_LOG_INTERVAL_S:.0f}s 另抑制 {suppressed} 条）" if suppressed else ""
                logger.warning(
                    f"EdgeLink send failed (stream={envelope.get('stream')}): "
                    f"{type(exc).__name__}: {exc}{suffix}"
                )
            else:
                self._send_error_suppressed += 1
            return False
        return True

    # ── 可观测 ──────────────────────────────────────────────────────────────

    @property
    def data_quality(self) -> dict[str, Any]:
        """数据质量摘要（V3.12.0 S-B2，C-B1 ``qualitySummary`` 结构）。

        V3.12.1（H3）：优先返回冻结快照（评估阶段 runner 已结束，收尾耗时
        不再影响停滞判定）。评估侧据此判定 ``verdict``/``invalid_reasons``
        （规范 §7.2），平台侧写入 ``sim_metrics.data_quality`` 与顶层信封 ``quality``。
        """
        with self._lock:
            if self._final_quality is not None:
                return copy.deepcopy(self._final_quality)
            return self._data_quality_locked(time.time())

    def freeze_quality(self) -> dict[str, Any]:
        """冻结数据质量快照并返回（V3.12.1 H3；幂等，评估前调用）。"""
        with self._lock:
            if self._final_quality is None:
                self._final_quality = self._data_quality_locked(time.time())
            return copy.deepcopy(self._final_quality)

    def _data_quality_locked(self, now: float) -> dict[str, Any]:
        """汇总链路数据质量（调用方持锁，V3.12.0；V3.12.1 H2/H3 修订）。

        口径：
        * ``streams``：仅输出实际出现过的流（H3；未启用的流不误判停滞）；
        * ``streams[<name>].frames``：实际上行帧数；
        * ``drops``：尺寸超限丢弃 + 发送失败（M2：失败不再产生 seq 缺口）；
        * ``drop_rate = drops / (frames + drops)``；
        * ``seq_gaps``：单流 seq 跳号（发送失败/限频不产生缺口）；
        * 停滞参考时刻取最后 tick 墙钟（``_last_step_wall``），评估收尾耗时
          不会把正常链路误判为停滞（H3）；
        * ``clock_stalled_ms``：仿真时钟停滞（本端 + 车端回传 ``clock_stalled_ms``）；
        * ``edge_side``：车端回传质量快照（H2；车端未回传时省略）；
        * ``quality_flags``：按规范 §7.1 受控词表去重保序输出（合并车端受控标记）。
        """
        watchdog_ms = float(self._edge_settings.watchdog_ms)
        ref = self._last_step_wall if self._last_step_wall is not None else now
        seen_names = [n for n in _STREAM_FPS_FIELDS if n in self._seen_streams]
        streams: dict[str, dict[str, Any]] = {}
        stalled_streams = not seen_names and self._steps > 0
        stream_gaps = 0
        for name in seen_names:
            frames = int(self._sent_counts.get(name, 0))
            drops = int(self._size_drops.get(name, 0)) + int(
                self._send_failures.get(name, 0)
            )
            total = frames + drops
            drop_rate = round(drops / total, 6) if total > 0 else 0.0
            gaps = int(self._stream_seq_gaps.get(name, 0))
            stream_gaps += gaps
            streams[name] = {
                "frames": frames,
                "drops": drops,
                "drop_rate": drop_rate,
                "seq_gaps": gaps,
            }
            last_send = self._last_send_ts.get(name)
            fps = self._fps_for(name)
            stall_window_ms = max(
                watchdog_ms, (2000.0 / fps) if fps > 0 else watchdog_ms
            )
            if last_send is None or (ref - last_send) * 1000.0 > stall_window_ms:
                stalled_streams = True
        current_stall_ms = 0.0
        if self._last_advance_wall is not None:
            current_stall_ms = max(0.0, (ref - self._last_advance_wall) * 1000.0)
        clock_stalled_ms = round(max(self._clock_stall_max_ms, current_stall_ms), 1)
        edge_quality = self._edge_quality
        edge_clock_ms = 0.0
        edge_seq_gap_any = False
        if isinstance(edge_quality, dict):
            try:
                edge_clock_ms = max(0.0, float(edge_quality.get("clock_stalled_ms") or 0.0))
            except (TypeError, ValueError):
                edge_clock_ms = 0.0
            recv = edge_quality.get("recv")
            if isinstance(recv, dict):
                for raw_item in recv.values():
                    if isinstance(raw_item, dict) and int(raw_item.get("seq_gaps") or 0) > 0:
                        edge_seq_gap_any = True
                        break
        edge_flags = [f for f in self._edge_quality_flags if f in _QUALITY_FLAGS]
        flags: list[str] = []

        def _flag(name: str, condition: bool) -> None:
            if condition and name not in flags:
                flags.append(name)

        _flag(
            "seq_gap",
            stream_gaps > 0
            or self._control_seq_gaps > 0
            or edge_seq_gap_any
            or "seq_gap" in edge_flags,
        )
        _flag("stream_stalled", stalled_streams or "stream_stalled" in edge_flags)
        _flag(
            "clock_stalled",
            clock_stalled_ms > watchdog_ms
            or (watchdog_ms > 0 and edge_clock_ms > watchdog_ms)
            or self._lag_tripped_any
            or "clock_stalled" in edge_flags,
        )
        _flag(
            "clock_regressed",
            self._clock_regressed or "clock_regressed" in edge_flags,
        )
        _flag(
            "control_starved",
            self._control_count == 0
            or self._watchdog_tripped_any
            or "control_starved" in edge_flags,
        )
        _flag("barrier_miss", self._barrier_miss_count > 0)
        _flag("first_control_timeout", self._first_control_fatal)
        _flag("data_barrier_timeout", self._barrier_timeout_tripped)
        for flag in edge_flags:
            _flag(flag, True)
        result: dict[str, Any] = {
            "streams": streams,
            "clock_stalled_ms": clock_stalled_ms,
            "control_frames": int(self._control_count),
            "control_seq_gaps": int(self._control_seq_gaps),
            "barrier_miss": int(self._barrier_miss_count),
            "barrier_timeout": bool(self._barrier_timeout_tripped),
            "first_control_timeout": bool(self._first_control_fatal),
            "quality_flags": flags,
        }
        if isinstance(edge_quality, dict):
            result["edge_side"] = {
                "recv": copy.deepcopy(edge_quality.get("recv") or {}),
                "last_sim_ts": edge_quality.get("last_sim_ts"),
                "clock_stalled_ms": round(edge_clock_ms, 1),
                "quality_flags": list(self._edge_quality_flags),
            }
        return result

    @property
    def stats(self) -> dict[str, Any]:
        """链路诊断（脱敏，供 sim_status/sim_telemetry 的 edge_link 段与 viz 卡片）。"""
        with self._lock:
            now = time.time()
            control_age_ms = (
                round((now - self._last_control_recv_ts) * 1000.0, 1)
                if self._last_control_recv_ts is not None
                else None
            )
            return {
                "enabled": True,
                "sim_id": self._sim_id,
                "sensor_topic": self.sensor_topic,
                "control_topic": self.control_topic,
                "control_group_id": self.control_group_id,
                "control_source": "edge_link",
                "boot_sent": self._boot_sent,
                "boot_resends": self._boot_resends,
                "waiting_first_control": self._waiting_first,
                "watchdog_tripped": self._interrupted,
                "watchdog_ms": self._edge_settings.watchdog_ms,
                "control_received": self._control_count,
                "control_errors": self._control_errors,
                "control_age_ms": control_age_ms,
                "control_hz": _rate_hz(self._control_stamps, now),
                "last_linear_x": self._latest_linear_x,
                "last_angular_z": self._latest_angular_z,
                # V3.11.0 统一时钟契约诊断
                "sim_time": self._sim_time,
                "step_id": self._step_id,
                "run_id": self._run_id,
                "calib_version": self._calib_version,
                "seed": self._seed,
                "waypoints": len(self._waypoints),
                "control_sim_ts": self._last_control_sim_ts,
                "control_step_id": self._last_control_step_id,
                "sim_lag_timeout_ms": self._edge_settings.sim_lag_timeout_ms,
                "sim_lag_tripped": self._sim_lag_tripped,
                # V3.12.0 帧屏障与数据质量摘要
                "frame_barrier": bool(self._edge_settings.frame_barrier),
                "barrier_miss": self._barrier_miss_count,
                "barrier_timeout": self._barrier_timeout_tripped,
                "quality_flags": (
                    list(self._final_quality["quality_flags"])
                    if self._final_quality is not None
                    else self._data_quality_locked(now)["quality_flags"]
                ),
                "sensor_sent": dict(self._sent_counts),
                "sensor_send_failed": dict(self._send_failures),
                "sensor_hz": {
                    name: _rate_hz(stamps, now)
                    for name, stamps in self._send_stamps.items()
                },
                "sensor_nominal_fps": {
                    name: self._fps_for(name) for name in _STREAM_FPS_FIELDS
                },
                "sensor_rate_dropped": dict(self._rate_drops),
                "sensor_size_dropped": dict(self._size_drops),
                "sensor_record_dropped": self._record_drops,
                "record_limit_bytes": self._edge_settings.max_record_bytes,
                "first_control_timeout_s": self._edge_settings.first_control_timeout_s,
                "send_errors": self._send_errors,
                "steps": self._steps,
                "uptime_s": round(max(0.0, now - self._start_ts), 1),
            }

    def summary(self) -> dict[str, Any]:
        """平台契约用的精简链路段（sim_status/sim_telemetry 的 ``edge_link``）。

        只透出裁决与排障必需项：链路年龄、控制回传频率、看门狗态、控制源、
        各流馈送速率。完整诊断（Topic 名/累计计数/丢弃明细）走 viz 只读端点，
        不进平台契约，避免 10Hz 上行报文膨胀。
        """
        stats = self.stats
        return {
            "enabled": True,
            "control_source": stats["control_source"],
            "session_booted": stats["boot_sent"],
            "waiting_first_control": stats["waiting_first_control"],
            "watchdog_tripped": stats["watchdog_tripped"],
            "watchdog_ms": stats["watchdog_ms"],
            "control_age_ms": stats["control_age_ms"],
            "control_hz": stats["control_hz"],
            "sim_time": stats["sim_time"],
            "step_id": stats["step_id"],
            "sensor_hz": stats["sensor_hz"],
            "send_errors": stats["send_errors"],
            "uptime_s": stats["uptime_s"],
        }


def _rate_hz(stamps: deque[float], now: float) -> float:
    """最近 ``_FPS_WINDOW_S`` 窗口内的速率（Hz），窗口右端锚 ``now``。

    样本数/跨度算法与 ``FrameHub.fps`` 一致（``(n-1)/span``），但锚点取 ``now``
    而非最后一个样本：链路断流时速率必须衰减到 0，否则卡片会在看门狗已刹停后
    仍显示标称速率，反而掩盖断流（FrameHub 另有 ``age_s`` 判 stale，此处没有）。
    """
    if len(stamps) < 2:
        return 0.0
    cutoff = now - _FPS_WINDOW_S
    window = [ts for ts in stamps if ts >= cutoff]
    if len(window) < 2:
        return 0.0
    span = window[-1] - window[0]
    if span <= 0:
        return 0.0
    return round((len(window) - 1) / span, 2)


def _rate_limited(now: float, last: float, fps: float) -> bool:
    """限频判定（带浮点量级容差）；``fps <= 0`` 表示不限频。

    ``time.time()`` 处于 epoch 量级（~1.7e9），float64 表示误差约 4e-7 s：
    恰好按标称周期到达的帧会算出略小于周期的差值而被误丢，10Hz 静默退化成
    约 5Hz。容差取 ``max(1e-9, |now| * 1e-15)`` 覆盖该量级误差（与车端
    sil_bridge 的 StreamRateLimiter 同口径）。
    """
    if fps <= 0.0:
        return False
    tol = max(1e-9, abs(now) * 1e-15)
    return (now - last) < (1.0 / fps) - tol


def _is_group_auth_error(exc: BaseException) -> bool:
    """判断异常是否为消费组授权失败（kafka-python 类型或 broker 文案）。"""
    if type(exc).__name__ == "GroupAuthorizationFailedError":
        return True
    text = str(exc).lower()
    return "groupauthorization" in text or "group authorization failed" in text


def _nonneg_int_value(value: Any) -> int:
    """安全转非负 int（None/bool/非法/负值返回 0，V3.12.1 H2）。"""
    if value is None or isinstance(value, bool):
        return 0
    try:
        result = int(value)
    except (TypeError, ValueError):
        return 0
    return result if result > 0 else 0


def _parse_edge_quality(raw: Any) -> Optional[dict[str, Any]]:
    """解析车端控制帧携带的链路质量快照（V3.12.1 H2）。

    返回 ``{"recv": {stream: {"recv", "drop", "seq_gaps"}},
    "last_sim_ts": float|None, "clock_stalled_ms": float}``；
    结构缺失/非法返回 None（兼容旧版车端不带 quality 的帧）。
    """
    if not isinstance(raw, dict):
        return None
    recv: dict[str, dict[str, int]] = {}
    raw_recv = raw.get("recv")
    if isinstance(raw_recv, dict):
        for name, item in raw_recv.items():
            if not isinstance(item, dict):
                continue
            recv[str(name)] = {
                "recv": _nonneg_int_value(item.get("recv")),
                "drop": _nonneg_int_value(item.get("drop")),
                "seq_gaps": _nonneg_int_value(item.get("seq_gaps")),
            }
    last_sim_ts = _optional_float(raw.get("last_sim_ts"))
    clock_raw = raw.get("clock_stalled_ms")
    clock_stalled_ms = 0.0
    if clock_raw is not None:
        try:
            clock_stalled_ms = max(0.0, float(clock_raw))
        except (TypeError, ValueError):
            clock_stalled_ms = 0.0
        if not math.isfinite(clock_stalled_ms):
            clock_stalled_ms = 0.0
    return {
        "recv": recv,
        "last_sim_ts": last_sim_ts,
        "clock_stalled_ms": round(clock_stalled_ms, 1),
    }


def _optional_int(value: Any) -> Optional[int]:
    """安全转 int（None/非法返回 None）。"""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> Optional[float]:
    """安全转有限 float（None/非法/非有限返回 None，V3.11.0 sim_ts 解析）。"""
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


__all__ = ["EdgeControl", "EdgeLinkRuntime"]
