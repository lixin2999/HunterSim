#!/usr/bin/env python3
"""真 SIL 自车「走一步停一下」卡滞的纯 CARLA 最小复现与运行期变量叠加脚本。

背景（V3.12.5 带 ``edge_tick_trace`` 的真 SIL 日志 + 首次本脚本 baseline 结果）
---------------------------------------------------------------------------
日志已排除控制链路四类候选：``stale=False``（非断流）、``rb`` 精确等于上一 tick
的 ``apd``（无 TM / 第二控制源覆盖）、5 m 内无任何其它 Actor、``rev=False`` 且
``steer≈0``（非倒车满舵）。残余现象是「钉死-弹射」：约 4.0–4.2 sim s 一个周期，
油门 0.84 / 刹车 0 下静止约 4 s → 0.2–0.4 s 前窜 0.28–0.65 m（中途速度冲过
1.35 m/s 触发 P 环刹车）→ 再次钉死。现场要点（日志行号）：

* L84 ``synchronous mode (50Hz)``、``fixed_delta=0.02``；L98 蓝图回退
  ``vehicle.tesla.model3``；L99 ``ego_spawn_replaced reason=placeholder_origin``
  → 散列出生点 ``(503.56, 41.73, 0.30)``，与 SIL 航点起点 ``(523.56, 41.72)``
  相差 20 m；L104 walker ``animal-1`` 在 45 m 外 ``(548.6, 37.2)``；
* L101/L120/L132 自车 autopilot 开→关 + TM(8000) 同步；L111-112 另有
  ``overview_camera`` 1920x1080@5Hz 挂在 ``(-7.37, 0, 3.98)``；L135-145 前
  1.64 sim s 处于控制断流 watchdog ``brake=0.30`` 零速保持；
* 控制是闭环 P 环跟踪 ``v_target=1.2``（``_edge_twist_to_control``：
  ``throttle=clamp(0.12+0.6·err)`` / ``brake=clamp(0.8·(-err))`` / deadband 0.15
  + EMA α=0.35），**不是**恒定油门。

首次 baseline（open-loop 恒定 throttle=0.84）结果：**未复现卡滞**——车辆起步即
平滑加速到 34 m/s，15 s 开出 190 m，最终撞上 ``static.terrain`` /
``static.vegetation`` 永久卡住（碰撞传感器能报静态网格，``other_id=0``）。同时
发现该次运行继承了服务器残留 ``substepping=True``（max_substeps=10、
max_substep_delta_time=0.01），时戳显示每 tick 推进约 0.04 sim s（≠ 0.02）。
因此本版修正为：

1. baseline 改为「最小纯 CARLA + 现场同款 P 环闭环 + 显式 ``substepping=False``」
   （留存 ``--open-loop`` 保留恒定油门对照）；
2. 无论 baseline 是否复现都会跑完清单：baseline 复现 → 看哪些变量**消除**卡滞；
   baseline 不复现 → 看哪些运行期要素**叠加引入**卡滞（walker / 环视相机 /
   TM+autopilot / watchdog 刹车前奏 / substepping 残留 / 额外读 RPC+墙钟节拍 /
   全要素合成）。

用法（在装有 ``carla`` 模块的解释器中执行；CARLA 服务器需已启动）::

    # 自动：跑 baseline + 全部对照/叠加变体（每个约 1 分钟，--ticks 可缩短）
    python scripts/diag_ego_stick_slip.py

    # 只跑指定变体（可逗号分隔多个）/ 看清单 / 不连 CARLA 自检
    python scripts/diag_ego_stick_slip.py --variant full_runtime,walker
    python scripts/diag_ego_stick_slip.py --list-variants
    python scripts/diag_ego_stick_slip.py --selftest

    # 恒定油门旧口径 / 换时长
    python scripts/diag_ego_stick_slip.py --open-loop --variant baseline --ticks 1000

退出码：0 正常跑完（无论是否复现）；2 参数 / 连接 / 依赖错误。
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from dataclasses import dataclass
from typing import Any, Optional

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 2000
DEFAULT_MAP = "Town06"
# 与现场日志对齐：L98 蓝图回退 vehicle.tesla.model3；L99
# ego_spawn_replaced after=(503.56,41.73,0.30,yaw=-0.0)
DEFAULT_SPAWN: tuple[float, float, float, float] = (503.56, 41.73, 0.30, 0.0)
DEFAULT_FIXED_DELTA = 0.02
DEFAULT_THROTTLE = 0.84  # trace 卡滞稳态 tgt=(t=0.84,b=0.00)，open-loop 旧口径用
# trace ctl=(v=1.20,w=0.00)：真 SIL 闭环目标速度
DEFAULT_TARGET_SPEED = 1.2
# 复刻 builtin_scenario._edge_twist_to_control 纵向参数（L213-216、L260）
CTRL_FEEDFORWARD = 0.12
CTRL_KP = 0.6
CTRL_BRAKE_GAIN = 0.8
CTRL_DEADBAND = 0.15
CTRL_EMA_ALPHA = 0.35
# L121 sil_waypoints_ready first=(523.56,41.72,yaw=-0.0)，用于对照出生点
WAYPOINT_START: tuple[float, float, float, float] = (523.56, 41.72, 0.30, 0.0)
# 传感器挂点取自日志 L114-117（参数简化：只吃 CPU 负载，不参与车辆物理）
RUNTIME_SENSOR_MOUNTS: tuple[tuple[str, tuple[float, float, float], float], ...] = (
    ("sensor.camera.rgb", (1.98, 0.0, 1.38), -8.0),
    ("sensor.camera.depth", (1.98, 0.0, 1.38), -8.0),
    ("sensor.other.imu", (0.03, 0.0, 0.74), 0.0),
    ("sensor.lidar.ray_cast", (0.0, 0.0, 1.63), 0.0),
)
# 日志 L111-112：overview_camera 1920x1080@5Hz 挂在 (-7.37, 0, 3.98, pitch=-20)
RUNTIME_OVERVIEW_MOUNT: tuple[float, float, float] = (-7.37, 0.0, 3.98)
RUNTIME_OVERVIEW_PITCH = -20.0
# 日志 L104：walker animal-1 spawn=(548.6,37.2,0.3,yaw=90)
RUNTIME_WALKER_BLUEPRINT = "walker.pedestrian.0001"
RUNTIME_WALKER_SPAWN: tuple[float, float, float, float] = (548.6, 37.2, 0.30, 90.0)
RUNTIME_TM_PORT = 8000
# 日志 L135-145：前 1.64 sim s 控制断流，watchdog 施加「零速刹停保持」brake=0.30
WATCHDOG_BRAKE = 0.30
WATCHDOG_STALE_S = 1.64
# 判「不动」的速度上限（与 builtin_scenario._EGO_PHYS_STUCK_LATCH_MS 同口径）
STALL_SPEED_MS = 0.05
# 判「油门高」的下限（运行期卡滞诊断口径 throttle>0.5）
STALL_THROTTLE_MIN = 0.5
# 连续不动达到该时长才记一次卡滞段（对齐 _EGO_PHYS_STUCK_S=3.0 的一半，留足余量）
STALL_MIN_S = 1.0
# 卡滞解除后观察「窜动」的窗口
LURCH_WINDOW_S = 0.6


@dataclass(frozen=True)
class Variant:
    """一个待测变量组合（默认值 = 最小纯 CARLA + 现场同款 P 环）。"""

    name: str
    description: str
    blueprints: tuple[str, ...] = ("vehicle.tesla.model3",)
    spawn: tuple[float, float, float, float] = DEFAULT_SPAWN
    synchronous: bool = True
    fixed_delta: Optional[float] = DEFAULT_FIXED_DELTA
    substepping: bool = False
    sensors: bool = True
    overview_camera: bool = False
    walker: bool = False
    tm_autopilot: bool = False
    brake_prelude_s: float = 0.0
    extra_rpc: bool = False
    pace_wall: bool = False
    prune_other_actors: bool = False
    destructive: bool = False


@dataclass
class Sample:
    """一 tick 的车辆物理真值采样（直接读 CARLA Actor，不经过控制链路）。"""

    tick: int
    t: float
    x: float
    y: float
    z: float
    yaw: float
    speed: float
    v_fwd: float
    accel: float
    throttle: float = 0.0
    brake: float = 0.0


@dataclass
class PController:
    """复刻 builtin_scenario._edge_twist_to_control 的纵向部分（仅前进挡）。

    ``error = v_target - current``；超速侧改出 brake；输出经一阶低通 EMA 后下发。
    """

    target_speed: float = DEFAULT_TARGET_SPEED
    feedforward: float = CTRL_FEEDFORWARD
    kp: float = CTRL_KP
    brake_gain: float = CTRL_BRAKE_GAIN
    deadband: float = CTRL_DEADBAND
    alpha: float = CTRL_EMA_ALPHA
    throttle: float = 0.0
    brake: float = 0.0

    def update(self, current: float) -> tuple[float, float]:
        """按当前前向投影速度算出本 tick 的 (throttle, brake)。"""
        error = self.target_speed - current
        if error > self.deadband:
            target_t = min(1.0, max(0.0, self.feedforward + self.kp * error))
            target_b = 0.0
        elif error < -self.deadband:
            target_t = 0.0
            target_b = min(1.0, max(0.0, self.brake_gain * -error))
        else:
            target_t = self.feedforward
            target_b = 0.0
        self.throttle += self.alpha * (target_t - self.throttle)
        self.brake += self.alpha * (target_b - self.brake)
        return self.throttle, self.brake


@dataclass
class Episode:
    """一次「卡滞段 + 其后的窜动」。"""

    start_i: int
    end_i: int
    start_t: float
    end_t: float
    duration_s: float
    start_pos: tuple[float, float]
    end_pos: tuple[float, float]
    peak_v_after: float
    disp_after: float


@dataclass
class Verdict:
    """一个变体 rollout 的整体判定结果。"""

    reproduced: bool
    episodes: list[Episode]
    sim_span_s: float
    total_dx: float
    avg_speed: float
    max_speed: float
    stall_fraction: float
    period_s: Optional[float]
    mean_stall_s: float


@dataclass
class RunArtifacts:
    """一次变量运行的原始产物。"""

    blueprint_id: str
    samples: list[Sample]
    collisions: list[dict[str, Any]]
    settings: dict[str, object]
    wall_elapsed_s: float
    pruned_actors: int
    error: str


def build_variants() -> list[Variant]:
    """变量清单（顺序即执行顺序；破坏性变体不在自动矩阵内）。

    前 7 个是「运行期要素逐项叠加」：baseline 不复现时用它们找引入卡滞的变量；
    后 3 个是经典对照：baseline 复现时用它们找消除卡滞的变量。
    """
    return [
        Variant(
            name="baseline",
            description="最小纯 CARLA：P 环 1.2 m/s + sync 0.02 + substepping=False + 4 传感器 + model3 @ 散列出生点",
        ),
        Variant(
            name="walker",
            description="+ 运行期 45 m 外静止 walker（L104）",
            walker=True,
        ),
        Variant(
            name="overview_camera",
            description="+ 运行期 1920x1080@5Hz 环视相机（L111-112）",
            overview_camera=True,
        ),
        Variant(
            name="tm_autopilot",
            description="+ TM(8000) 同步 + 自车 autopilot 开→关→首 tick 后补关（L101/L120/L132）",
            tm_autopilot=True,
        ),
        Variant(
            name="brake_prelude",
            description="+ 前 1.64 s watchdog 零速刹停保持 brake=0.30（L135-145）",
            brake_prelude_s=WATCHDOG_STALE_S,
        ),
        Variant(
            name="substepping",
            description="+ 残留 substepping=True（max_substeps=10, max_substep_dt=0.01）",
            substepping=True,
        ),
        Variant(
            name="extra_rpc_paced",
            description="+ 逐 tick 额外只读 RPC（含每 10 tick 全 Actor 刷新）+ 20 ms 墙钟节拍",
            extra_rpc=True,
            pace_wall=True,
        ),
        Variant(
            name="full_runtime",
            description="全部运行期要素叠加（walker+环视相机+TM+刹车前奏+额外 RPC+墙钟节拍）",
            walker=True,
            overview_camera=True,
            tm_autopilot=True,
            brake_prelude_s=WATCHDOG_STALE_S,
            extra_rpc=True,
            pace_wall=True,
        ),
        Variant(
            name="waypoint_start",
            description="对照：出生点改为 SIL 航点起点 (523.56,41.72)",
            spawn=WAYPOINT_START,
        ),
        Variant(
            name="no_sensors",
            description="对照：去掉 4 个运行时传感器（只保留碰撞观测传感器）",
            sensors=False,
        ),
    ]


def build_destructive_variants() -> list[Variant]:
    """会改动世界状态（销毁地图自带车辆/行人）的变体，仅允许显式点名执行。"""
    return [
        Variant(
            name="prune_other_actors",
            description="销毁地图自带车辆/行人（验证「空世界」与现场的差异是否来自其它 Actor）",
            prune_other_actors=True,
            destructive=True,
        ),
    ]


def _is_stalled(sample: Sample, stall_speed_ms: float = STALL_SPEED_MS) -> bool:
    """该 tick 是否「油门高但几乎不动」。"""
    return sample.throttle > STALL_THROTTLE_MIN and abs(sample.speed) < stall_speed_ms


def _tick_dt(samples: list[Sample]) -> float:
    """估计逐 tick 采样间隔（异步模式下不固定，取前两 tick 差值）。"""
    if len(samples) >= 2:
        dt = samples[1].t - samples[0].t
        if dt > 0:
            return dt
    return DEFAULT_FIXED_DELTA


def detect_stall_episodes(
    samples: list[Sample],
    *,
    stall_speed_ms: float = STALL_SPEED_MS,
    min_duration_s: float = STALL_MIN_S,
    lurch_window_s: float = LURCH_WINDOW_S,
) -> list[Episode]:
    """找出「油门高但速度≈0 持续 ≥ min_duration_s」的卡滞段及其后的窜动。"""
    if not samples:
        return []
    dt = _tick_dt(samples)
    episodes: list[Episode] = []
    run_start: Optional[int] = None
    for index, sample in enumerate(samples):
        if _is_stalled(sample, stall_speed_ms):
            if run_start is None:
                run_start = index
            continue
        if run_start is None:
            continue
        episode = _close_episode(samples, run_start, index - 1, dt, min_duration_s, lurch_window_s)
        if episode is not None:
            episodes.append(episode)
        run_start = None
    if run_start is not None:
        episode = _close_episode(
            samples, run_start, len(samples) - 1, dt, min_duration_s, lurch_window_s
        )
        if episode is not None:
            episodes.append(episode)
    return episodes


def _close_episode(
    samples: list[Sample],
    start_i: int,
    end_i: int,
    dt: float,
    min_duration_s: float,
    lurch_window_s: float,
) -> Optional[Episode]:
    """把一个连续卡滞区间收尾成 Episode（太短则返回 None），并量其后窜动。"""
    duration = (end_i - start_i + 1) * dt
    if duration < min_duration_s:
        return None
    end_pos = (samples[end_i].x, samples[end_i].y)
    t_limit = samples[end_i].t + lurch_window_s
    peak_v = 0.0
    disp = 0.0
    for sample in samples[end_i + 1:]:
        if sample.t > t_limit:
            break
        peak_v = max(peak_v, abs(sample.speed))
        disp = math.hypot(sample.x - end_pos[0], sample.y - end_pos[1])
    return Episode(
        start_i=start_i,
        end_i=end_i,
        start_t=samples[start_i].t,
        end_t=samples[end_i].t,
        duration_s=duration,
        start_pos=(samples[start_i].x, samples[start_i].y),
        end_pos=end_pos,
        peak_v_after=peak_v,
        disp_after=disp,
    )


def build_verdict(
    samples: list[Sample], episodes: list[Episode], *, stall_speed_ms: float = STALL_SPEED_MS
) -> Verdict:
    """从采样与卡滞段汇总判定：至少 2 个卡滞段才判「复现」。"""
    if not samples:
        return Verdict(
            reproduced=False,
            episodes=[],
            sim_span_s=0.0,
            total_dx=0.0,
            avg_speed=0.0,
            max_speed=0.0,
            stall_fraction=0.0,
            period_s=None,
            mean_stall_s=0.0,
        )
    first, last = samples[0], samples[-1]
    span = max(0.0, last.t - first.t)
    total_dx = math.hypot(last.x - first.x, last.y - first.y)
    max_speed = max(abs(sample.speed) for sample in samples)
    stalled = sum(1 for sample in samples if _is_stalled(sample, stall_speed_ms))
    periods = [later.start_t - earlier.start_t for earlier, later in zip(episodes, episodes[1:])]
    period = sorted(periods)[len(periods) // 2] if periods else None
    mean_stall = sum(episode.duration_s for episode in episodes) / len(episodes) if episodes else 0.0
    return Verdict(
        reproduced=len(episodes) >= 2,
        episodes=episodes,
        sim_span_s=span,
        total_dx=total_dx,
        avg_speed=total_dx / span if span > 0 else 0.0,
        max_speed=max_speed,
        stall_fraction=stalled / len(samples),
        period_s=period,
        mean_stall_s=mean_stall,
    )


def _import_carla() -> Any:
    """惰性导入 carla：脚本在无 CARLA 环境（含 --selftest / --list-variants）也可运行。"""
    import carla  # noqa: PLC0415  仅连接服务器时才需要

    return carla


def _try_set_attr(blueprint: Any, name: str, value: str) -> None:
    """设置蓝图属性，失败静默忽略（不同 CARLA 版本属性集有差异）。"""
    try:
        blueprint.set_attribute(name, value)
    except Exception:  # noqa: BLE001  诊断脚本：属性不存在不影响复现
        pass


def _resolve_blueprint(world: Any, blueprints: tuple[str, ...]) -> Any:
    """按候选顺序取第一个可用的车辆蓝图。"""
    library = world.get_blueprint_library()
    for blueprint_id in blueprints:
        matches = library.filter(blueprint_id)
        if matches:
            return matches[0]
    raise RuntimeError(f"找不到任何候选蓝图：{blueprints}")


def _apply_variant_settings(world: Any, variant: Variant) -> dict[str, object]:
    """按变体显式写入世界设置（sync / fixed_delta / substepping）并回读确认。

    运行期 ``_ensure_sync_mode`` 只写 synchronous_mode + fixed_delta，会继承服务器
    残留的 substepping——这里每个变体都显式写 substepping，避免变量相互污染。
    """
    settings = world.get_settings()
    settings.synchronous_mode = variant.synchronous
    settings.fixed_delta_seconds = variant.fixed_delta
    try:
        settings.substepping = bool(variant.substepping)
        if variant.substepping:
            settings.max_substeps = 10
            settings.max_substep_delta_time = 0.01
    except AttributeError:
        print("  [warn] 当前 CARLA 版本的 WorldSettings 不支持 substepping，忽略该变量")
    world.apply_settings(settings)
    readback = world.get_settings()
    return {
        "synchronous_mode": bool(readback.synchronous_mode),
        "fixed_delta_seconds": readback.fixed_delta_seconds,
        "substepping": bool(getattr(readback, "substepping", False)),
        "max_substeps": getattr(readback, "max_substeps", "n/a"),
        "max_substep_delta_time": getattr(readback, "max_substep_delta_time", "n/a"),
        "no_rendering_mode": bool(getattr(readback, "no_rendering_mode", False)),
    }


def _attach_runtime_sensors(carla: Any, world: Any, ego: Any) -> list[Any]:
    """按现场日志挂 4 个运行时传感器（近似负载，参数简化；不参与车辆物理）。"""
    attached: list[Any] = []
    for blueprint_id, (sx, sy, sz), pitch in RUNTIME_SENSOR_MOUNTS:
        matches = world.get_blueprint_library().filter(blueprint_id)
        if not matches:
            continue
        blueprint = matches[0]
        _try_set_attr(blueprint, "sensor_tick", "0.1")
        if blueprint_id == "sensor.lidar.ray_cast":
            _try_set_attr(blueprint, "channels", "32")
            _try_set_attr(blueprint, "range", "50")
            _try_set_attr(blueprint, "points_per_second", "100000")
        if blueprint_id in ("sensor.camera.rgb", "sensor.camera.depth"):
            _try_set_attr(blueprint, "image_size_x", "640")
            _try_set_attr(blueprint, "image_size_y", "360")
        mount = carla.Transform(
            carla.Location(x=sx, y=sy, z=sz),
            carla.Rotation(pitch=pitch),
        )
        try:
            sensor = world.spawn_actor(blueprint, mount, attach_to=ego)
        except RuntimeError as exc:
            print(f"  [warn] 传感器 {blueprint_id} 挂载失败（忽略）：{exc}")
            continue
        sensor.listen(lambda _data: None)
        attached.append(sensor)
    return attached


def _attach_overview_camera(carla: Any, world: Any, ego: Any) -> list[Any]:
    """按日志 L111-112 挂 1920x1080@5Hz 环视相机（复现运行期的渲染/编码负载）。"""
    matches = world.get_blueprint_library().filter("sensor.camera.rgb")
    if not matches:
        return []
    blueprint = matches[0]
    _try_set_attr(blueprint, "image_size_x", "1920")
    _try_set_attr(blueprint, "image_size_y", "1080")
    _try_set_attr(blueprint, "fov", "100")
    _try_set_attr(blueprint, "sensor_tick", "0.2")
    ox, oy, oz = RUNTIME_OVERVIEW_MOUNT
    mount = carla.Transform(
        carla.Location(x=ox, y=oy, z=oz),
        carla.Rotation(pitch=RUNTIME_OVERVIEW_PITCH),
    )
    try:
        camera = world.spawn_actor(blueprint, mount, attach_to=ego)
    except RuntimeError as exc:
        print(f"  [warn] 环视相机挂载失败（忽略）：{exc}")
        return []
    camera.listen(lambda _data: None)
    return [camera]


def _spawn_runtime_walker(carla: Any, world: Any) -> list[Any]:
    """按日志 L104 在 45 m 外摆一个静止 walker（不挂 AI 控制器）。"""
    matches = world.get_blueprint_library().filter(RUNTIME_WALKER_BLUEPRINT)
    if not matches:
        return []
    wx, wy, wz, wyaw = RUNTIME_WALKER_SPAWN
    transform = carla.Transform(
        carla.Location(x=wx, y=wy, z=wz),
        carla.Rotation(yaw=wyaw),
    )
    try:
        walker = world.spawn_actor(matches[0], transform)
    except RuntimeError as exc:
        print(f"  [warn] walker 生成失败（忽略）：{exc}")
        return []
    return [walker]


def _flip_tm_autopilot(client: Any, ego: Any, tm_port: int = RUNTIME_TM_PORT) -> None:
    """复刻运行期 TM 托管→解除序列（日志 L101/L120/L132）：TM 同步、autopilot 开→关。"""
    try:
        traffic_manager = client.get_trafficmanager(tm_port)
        traffic_manager.set_synchronous_mode(True)
    except Exception as exc:  # noqa: BLE001  诊断脚本：TM 不可用不影响其它变量
        print(f"  [warn] TM({tm_port}) 同步失败（忽略）：{exc}")
    try:
        ego.set_autopilot(True, tm_port)
        ego.set_autopilot(False)
    except Exception as exc:  # noqa: BLE001
        print(f"  [warn] autopilot 开→关失败（忽略）：{exc}")


def _runtime_rpc_load(world: Any, ego: Any, index: int) -> None:
    """模拟运行期 tick 线程的额外只读 RPC 负载（位姿/速度/控制回读 + 周期 Actor 刷新）。"""
    for _ in range(3):
        ego.get_transform()
        ego.get_velocity()
    try:
        ego.get_control()
    except Exception:  # noqa: BLE001  桩对象可能没有 get_control
        pass
    if index % 10 == 0:
        for actor in world.get_actors():
            try:
                actor.get_transform()
            except Exception:  # noqa: BLE001  Actor 可能已失效
                continue


def _pace_tick(tick_started: float, period_s: float) -> None:
    """把本 tick 墙钟耗时不短于 period_s（模拟运行期 50Hz 节拍）。"""
    remaining = period_s - (time.monotonic() - tick_started)
    if remaining > 0:
        time.sleep(remaining)


def _attach_collision_sensor(carla: Any, world: Any, ego: Any) -> tuple[Any, list[dict[str, Any]]]:
    """挂碰撞观测传感器（只读）。

    实测 Town06 下碰撞传感器可触发 ``static.terrain`` / ``static.vegetation``
    （``other_id=0``），因此「0 条事件」基本可以排除任何碰撞；判定仍同时以
    速度/位姿波形为准。
    """
    events: list[dict[str, Any]] = []

    def _on_collision(event: Any) -> None:
        # 同步模式回调线程内不得再发 RPC（避免死锁）：只取事件自带字段
        other = event.other_actor
        impulse = event.normal_impulse
        events.append(
            {
                "frame": int(getattr(event, "frame", -1)),
                "other_id": int(getattr(other, "id", -1)),
                "other_type": str(getattr(other, "type_id", "?")),
                "impulse": (float(impulse.x), float(impulse.y), float(impulse.z)),
            }
        )

    matches = world.get_blueprint_library().filter("sensor.other.collision")
    if not matches:
        return None, events
    try:
        sensor = world.spawn_actor(matches[0], carla.Transform(), attach_to=ego)
    except RuntimeError as exc:
        print(f"  [warn] 碰撞传感器挂载失败（忽略）：{exc}")
        return None, events
    sensor.listen(_on_collision)
    return sensor, events


def _prune_other_actors(world: Any, ego: Any) -> int:
    """销毁地图自带车辆/行人（仅 prune_other_actors 变体使用，需重载地图还原）。"""
    ego_id = getattr(ego, "id", None)
    removed = 0
    for actor in world.get_actors():
        if ego_id is not None and getattr(actor, "id", None) == ego_id:
            continue
        type_id = str(getattr(actor, "type_id", ""))
        if type_id.startswith(("vehicle.", "walker.", "controller.ai.walker")):
            try:
                actor.destroy()
                removed += 1
            except RuntimeError:
                continue
    return removed


def _sample_tick(ego: Any, world: Any, index: int, throttle: float, brake: float) -> Sample:
    """读取一 tick 的车辆物理真值（位姿 / 速度 / 加速度 + 本 tick 下发控制）。"""
    transform = ego.get_transform()
    velocity = ego.get_velocity()
    acceleration = ego.get_acceleration()
    yaw_rad = math.radians(float(transform.rotation.yaw))
    vx, vy = float(velocity.x), float(velocity.y)
    return Sample(
        tick=index,
        t=float(world.get_snapshot().timestamp.elapsed_seconds),
        x=float(transform.location.x),
        y=float(transform.location.y),
        z=float(transform.location.z),
        yaw=float(transform.rotation.yaw),
        speed=math.hypot(vx, vy),
        v_fwd=vx * math.cos(yaw_rad) + vy * math.sin(yaw_rad),
        accel=math.hypot(float(acceleration.x), float(acceleration.y), float(acceleration.z)),
        throttle=throttle,
        brake=brake,
    )


def _run_variant(
    carla: Any,
    client: Any,
    world: Any,
    variant: Variant,
    *,
    ticks: int,
    open_loop: bool,
    throttle: float,
    target_speed: float,
    baseline_settings: Any,
    progress_every: int = 0,
) -> RunArtifacts:
    """按变体配置跑一次纯 CARLA 直线 rollout，返回逐 tick 采样与观测数据。"""
    created: list[Any] = []
    collisions: list[dict[str, Any]] = []
    samples: list[Sample] = []
    blueprint_id = "n/a"
    settings_info: dict[str, object] = {}
    pruned = 0
    error = ""
    started = time.monotonic()
    try:
        settings_info = _apply_variant_settings(world, variant)
        blueprint = _resolve_blueprint(world, variant.blueprints)
        blueprint_id = str(blueprint.id)
        sx, sy, sz, yaw = variant.spawn
        spawn_transform = carla.Transform(
            carla.Location(x=sx, y=sy, z=sz),
            carla.Rotation(yaw=yaw),
        )
        try:
            ego = world.spawn_actor(blueprint, spawn_transform)
        except RuntimeError as exc:
            error = f"spawn_actor 失败（出生位姿 ({sx:.2f},{sy:.2f},{sz:.2f}) 被占/非法）：{exc}"
            return RunArtifacts(
                blueprint_id, samples, collisions, settings_info,
                time.monotonic() - started, pruned, error,
            )
        created.append(ego)
        if variant.walker:
            created.extend(_spawn_runtime_walker(carla, world))
        if variant.overview_camera:
            created.extend(_attach_overview_camera(carla, world, ego))
        if variant.sensors:
            created.extend(_attach_runtime_sensors(carla, world, ego))
        collision_sensor, collisions = _attach_collision_sensor(carla, world, ego)
        if collision_sensor is not None:
            created.append(collision_sensor)
        if variant.prune_other_actors:
            pruned = _prune_other_actors(world, ego)
        if variant.tm_autopilot:
            _flip_tm_autopilot(client, ego)
        controller = PController(target_speed=target_speed)
        tick_dt = variant.fixed_delta or DEFAULT_FIXED_DELTA
        prelude_ticks = int(round(variant.brake_prelude_s / tick_dt)) if variant.brake_prelude_s > 0 else 0
        current = 0.0
        t_base: Optional[float] = None
        started = time.monotonic()
        for index in range(1, ticks + 1):
            tick_wall = time.monotonic()
            if prelude_ticks and index <= prelude_ticks:
                thr, brk = 0.0, WATCHDOG_BRAKE
            elif open_loop:
                thr, brk = throttle, 0.0
            else:
                thr, brk = controller.update(current)
            ego.apply_control(carla.VehicleControl(throttle=thr, brake=brk, steer=0.0, reverse=False))
            if variant.synchronous:
                world.tick()
            else:
                world.wait_for_tick()
            if variant.tm_autopilot and index == 1:
                try:
                    ego.set_autopilot(False)
                except Exception:  # noqa: BLE001  桩对象兼容
                    pass
            if variant.extra_rpc:
                _runtime_rpc_load(world, ego, index)
            sample = _sample_tick(ego, world, index, thr, brk)
            samples.append(sample)
            current = sample.v_fwd
            if t_base is None:
                t_base = sample.t
            if variant.pace_wall:
                _pace_tick(tick_wall, tick_dt)
            if progress_every and index % progress_every == 0:
                print(
                    f"  ... tick {index}/{ticks}  t={sample.t - t_base:.1f}s  "
                    f"x={sample.x:.2f} v={sample.speed:.2f} "
                    f"ctl=({sample.throttle:.2f},{sample.brake:.2f})  "
                    f"墙钟 {time.monotonic() - started:.0f}s"
                )
        if samples:
            t0 = samples[0].t
            for sample in samples:
                sample.t -= t0
    except Exception as exc:  # noqa: BLE001  诊断脚本：任何 CARLA 侧异常转为结果里的 error
        error = f"{type(exc).__name__}: {exc}"
    finally:
        for actor in reversed(created):
            try:
                actor.destroy()
            except Exception:  # noqa: BLE001  Actor 可能已随地图/服务器失效
                pass
        try:
            world.apply_settings(baseline_settings)
        except Exception:  # noqa: BLE001  服务器已断开时忽略恢复失败
            pass
    return RunArtifacts(
        blueprint_id, samples, collisions, settings_info,
        time.monotonic() - started, pruned, error,
    )


def _print_report(variant: Variant, run: RunArtifacts, verdict: Verdict, *, control_desc: str) -> None:
    """打印单个变体的 rollout 报告。"""
    sx, sy, sz, yaw = variant.spawn
    if run.error:
        print(f"  运行失败：{run.error}")
        return
    print(
        f"  蓝图={run.blueprint_id}  出生=({sx:.2f},{sy:.2f},{sz:.2f},yaw={yaw:.1f})  "
        f"控制={control_desc}"
    )
    settings = run.settings
    print(
        f"  world settings 回读: sync={settings['synchronous_mode']} "
        f"fixed_delta={settings['fixed_delta_seconds']} "
        f"substepping={settings['substepping']} max_substeps={settings['max_substeps']} "
        f"max_substep_dt={settings['max_substep_delta_time']} "
        f"no_rendering={settings['no_rendering_mode']}"
    )
    if run.pruned_actors:
        print(f"  已销毁地图自带 Actor 数：{run.pruned_actors}")
    rtf = verdict.sim_span_s / run.wall_elapsed_s if run.wall_elapsed_s > 0 else 0.0
    print(f"  仿真时长={verdict.sim_span_s:.2f}s  墙钟={run.wall_elapsed_s:.1f}s  RTF={rtf:.2f}")
    print(
        f"  总位移={verdict.total_dx:.2f}m  平均速度={verdict.avg_speed:.3f} m/s  "
        f"峰值速度={verdict.max_speed:.2f} m/s  卡滞 tick 占比={verdict.stall_fraction * 100:.1f}%"
    )
    if verdict.episodes:
        period_text = f"{verdict.period_s:.2f}s" if verdict.period_s is not None else "n/a"
        print(
            f"  卡滞段={len(verdict.episodes)}  平均卡滞={verdict.mean_stall_s:.2f}s  "
            f"周期中位数={period_text}"
        )
        for index, episode in enumerate(verdict.episodes[:3], start=1):
            print(
                f"    第{index}次: t={episode.start_t:.2f}..{episode.end_t:.2f}s "
                f"持续{episode.duration_s:.2f}s "
                f"位置=({episode.start_pos[0]:.2f},{episode.start_pos[1]:.2f})->"
                f"({episode.end_pos[0]:.2f},{episode.end_pos[1]:.2f}) "
                f"解除后{LURCH_WINDOW_S:.1f}s: 峰值v={episode.peak_v_after:.2f} m/s "
                f"位移={episode.disp_after:.2f}m"
            )
        if len(verdict.episodes) > 3:
            print(f"    ...（其余 {len(verdict.episodes) - 3} 次略）")
    if run.collisions:
        print(f"  碰撞事件={len(run.collisions)}  前3条={run.collisions[:3]}")
    else:
        print("  碰撞事件=0（未观测到任何碰撞事件；碰撞传感器实测覆盖 static.* 静态网格）")
    tag = (
        "STALL_REPRO（复现「钉死-弹射」）"
        if verdict.reproduced
        else "NO_STALL（未复现卡滞）"
    )
    print(f"  判定：{tag}")


def _print_matrix_summary(rows: list[tuple[str, Verdict, str]]) -> None:
    """打印变量对照汇总表与结论。"""
    print("")
    print("================ 变量对照汇总 ================")
    print("变量                   判定          卡滞段  平均卡滞s  总位移m  均速m/s  峰速m/s")
    for name, verdict, error in rows:
        if error:
            print(f"{name:<22}  ERROR         -        -          -        -        -   {error[:60]}")
            continue
        tag = "STALL_REPRO" if verdict.reproduced else "NO_STALL"
        print(
            f"{name:<22}  {tag:<12}  {len(verdict.episodes):>5}  "
            f"{verdict.mean_stall_s:>8.2f}  {verdict.total_dx:>7.2f}  "
            f"{verdict.avg_speed:>7.3f}  {verdict.max_speed:>7.2f}"
        )
    ok_rows = [(name, verdict) for name, verdict, error in rows if not error]
    baseline = next((verdict for name, verdict in ok_rows if name == "baseline"), None)
    print("")
    if baseline is not None and baseline.reproduced:
        cleared = [name for name, verdict in ok_rows if name != "baseline" and not verdict.reproduced]
        print(
            "结论：baseline 在纯 CARLA 下复现 → 卡滞定案在 CARLA 车辆物理/地图静态几何层"
            "（与 HunterSim 控制链路、edge 链路无关）。"
        )
        if cleared:
            print("可消除卡滞的变量（消抖因子候选）：" + ", ".join(cleared))
        else:
            print("矩阵内所有变量均未消除 → 继续排查未覆盖的运行时差异。")
        return
    introduced = [name for name, verdict in ok_rows if name != "baseline" and verdict.reproduced]
    if introduced:
        print(
            "结论：baseline（纯 CARLA + P 环）未复现，卡滞由以下运行期要素引入："
            + ", ".join(introduced)
        )
        print("      可对这些名字逐个 --variant 复跑确认，再在 HunterSim 里做对应收敛。")
    else:
        print(
            "结论：baseline 与全部递增变体均未复现 → 单进程纯 CARLA 侧无法复现，差异在 "
            "HunterSim 进程内（多线程 RPC 并发 / 传感器回调 / 信箱调度 / 帧屏障等），"
            "下一步在 HunterSim 内逐项做减法或加逐 tick 物理探针。"
        )


def _selftest() -> int:
    """不连 CARLA 的判定逻辑与 P 环自检（--selftest）。"""
    dt = DEFAULT_FIXED_DELTA
    # ① P 环复刻：v=0 稳态应逼近 (0.84, 0.0)；超速进死区回落到前馈；再超速出刹车
    controller = PController()
    for _ in range(60):
        thr, brk = controller.update(0.0)
    assert abs(thr - DEFAULT_THROTTLE) < 1e-6 and brk == 0.0, (thr, brk)
    controller.update(1.14)  # error=0.06 在死区内 → 目标回前馈 0.12
    assert controller.throttle < DEFAULT_THROTTLE and controller.brake == 0.0
    controller.update(1.40)  # error=-0.20 → brake 目标 0.16
    assert controller.brake > 0.0 and controller.throttle < DEFAULT_THROTTLE
    # ② 合成「停 4 s → 0.25 s 窜 0.5 m」周期序列：应判 STALL_REPRO
    samples: list[Sample] = []
    x = DEFAULT_SPAWN[0]
    t = 0.0
    for _ in range(3):
        for _ in range(int(round(4.0 / dt))):
            t += dt
            samples.append(
                Sample(len(samples) + 1, t, x, 41.73, 0.0, 0.0, 0.0, 0.0, 0.0, DEFAULT_THROTTLE, 0.0)
            )
        burst = int(round(0.25 / dt))
        for k in range(burst):
            t += dt
            x += 0.5 / burst
            speed = 2.0 * math.sin(math.pi * (k + 0.5) / burst)  # 峰值 2.0 m/s 半正弦脉冲
            samples.append(
                Sample(len(samples) + 1, t, x, 41.73, 0.0, 0.0, speed, speed, 0.0, CTRL_FEEDFORWARD, 0.0)
            )
    episodes = detect_stall_episodes(samples)
    verdict = build_verdict(samples, episodes)
    assert len(episodes) == 3, f"应检出 3 段卡滞，实际 {len(episodes)}"
    assert verdict.reproduced, "应判 STALL_REPRO"
    assert verdict.period_s is not None and abs(verdict.period_s - 4.25) < 0.2, verdict.period_s
    assert abs(verdict.total_dx - 1.5) < 1e-6, verdict.total_dx
    # ③ 平滑加速序列（低油门巡航）：应判 NO_STALL
    smooth: list[Sample] = []
    t, x, v = 0.0, 0.0, 0.0
    for _ in range(1000):
        t += dt
        v = min(1.2, v + 1.5 * dt)
        x += v * dt
        smooth.append(
            Sample(len(smooth) + 1, t, x, 0.0, 0.0, 0.0, v, v, 1.5, CTRL_FEEDFORWARD, 0.0)
        )
    smooth_episodes = detect_stall_episodes(smooth)
    smooth_verdict = build_verdict(smooth, smooth_episodes)
    assert not smooth_episodes and not smooth_verdict.reproduced, "平滑序列不应误报"
    print(
        f"selftest OK：P 环复刻（v=0 稳态 throttle={DEFAULT_THROTTLE:.2f}）；合成卡滞序列"
        f"检出 {len(episodes)} 段（周期 {verdict.period_s:.2f}s，总位移 {verdict.total_dx:.2f}m），"
        "平滑序列无误报"
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """命令行参数。"""
    parser = argparse.ArgumentParser(
        description="真 SIL 自车「走一步停一下」卡滞：纯 CARLA 最小复现与运行期变量叠加（只读诊断）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"CARLA 服务器地址（默认 {DEFAULT_HOST}）")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"CARLA 端口（默认 {DEFAULT_PORT}，与 HunterSim 运行期一致）",
    )
    parser.add_argument("--map", default=DEFAULT_MAP, help=f"地图名（默认 {DEFAULT_MAP}）")
    parser.add_argument(
        "--keep-map",
        action="store_true",
        help="不切换地图（即使当前地图不是 --map，直接在当前地图上跑）",
    )
    parser.add_argument(
        "--variant",
        default=None,
        help="只跑指定变体（可逗号分隔多个，--list-variants 看清单）；缺省=自动跑完整清单",
    )
    parser.add_argument(
        "--list-variants", action="store_true", help="列出全部变体后退出（不连 CARLA）"
    )
    parser.add_argument(
        "--ticks",
        type=int,
        default=2000,
        help="每个变体跑多少 tick（默认 2000=40s 仿真）",
    )
    parser.add_argument(
        "--open-loop",
        action="store_true",
        help="改用旧的恒定油门口径（每 tick throttle=--throttle / brake=0），不复刻 P 环",
    )
    parser.add_argument(
        "--throttle",
        type=float,
        default=DEFAULT_THROTTLE,
        help=f"--open-loop 的恒定油门（默认 {DEFAULT_THROTTLE}，取自 trace tgt=(t=0.84,b=0.00)）",
    )
    parser.add_argument(
        "--target-speed",
        type=float,
        default=DEFAULT_TARGET_SPEED,
        help=f"P 环目标速度 m/s（默认 {DEFAULT_TARGET_SPEED}，取自 trace ctl=v=1.20）",
    )
    parser.add_argument(
        "--selftest", action="store_true", help="不连 CARLA，用合成数据自检判定逻辑与 P 环"
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """入口：解析参数 → （自检 / 列清单 / 连服务器跑 rollout 与变量矩阵）。"""
    args = _build_parser().parse_args(argv)
    if args.selftest:
        return _selftest()
    variants = build_variants()
    destructive = build_destructive_variants()
    catalog = {variant.name: variant for variant in variants + destructive}
    if args.list_variants:
        print("可用变体（自动模式按此顺序全部执行）：")
        for variant in variants:
            print(f"  {variant.name:<20} {variant.description}")
        print("破坏性变体（只能 --variant 显式点名，跑完自动重载地图还原因销毁的 Actor）：")
        for variant in destructive:
            print(f"  {variant.name:<20} {variant.description}")
        return 0
    chosen_names: list[str] = []
    if args.variant is not None:
        for raw in args.variant.split(","):
            name = raw.strip()
            if not name:
                continue
            if name not in catalog:
                print(f"错误：未知变体 {name}（--list-variants 查看清单）", file=sys.stderr)
                return 2
            chosen_names.append(name)
        if not chosen_names:
            print("错误：--variant 不能为空", file=sys.stderr)
            return 2
    if args.ticks < 1:
        print("错误：--ticks 必须 >= 1", file=sys.stderr)
        return 2
    try:
        carla = _import_carla()
    except ImportError as exc:
        print(
            f"错误：无法导入 carla 模块（{exc}）。请在装有 CARLA PythonAPI 的解释器里运行"
            "（现场通常是 HunterSim 的 .venv：D:\\python\\HunterSim\\.venv\\Scripts\\python.exe）",
            file=sys.stderr,
        )
        return 2
    try:
        client = carla.Client(args.host, args.port)
        client.set_timeout(30.0)
        world = client.get_world()
        current_map = str(world.get_map().name).split("/")[-1]
        if not args.keep_map and current_map != args.map:
            print(f"当前地图 {current_map} != {args.map}，load_world({args.map}) ...")
            world = client.load_world(args.map)
    except Exception as exc:  # noqa: BLE001  连接失败给出可操作提示即可
        print(f"错误：连接 CARLA 服务器 {args.host}:{args.port} 失败：{exc}", file=sys.stderr)
        print(
            "请确认 CARLA 服务器已启动：端口与 HunterSim 运行期一致（engine=127.0.0.1:2000）。",
            file=sys.stderr,
        )
        return 2
    if args.open_loop:
        control_desc = f"恒定 throttle={args.throttle:.2f}/brake=0.00（open-loop 旧口径）"
    else:
        control_desc = (
            f"P 环 v_target={args.target_speed:.2f} m/s（ff={CTRL_FEEDFORWARD:.2f} "
            f"kp={CTRL_KP:.2f} deadband={CTRL_DEADBAND:.2f} brake_gain={CTRL_BRAKE_GAIN:.2f} "
            f"EMA={CTRL_EMA_ALPHA:.2f}；复刻 _edge_twist_to_control）"
        )
    print(
        f"已连接 CARLA {args.host}:{args.port}  地图={args.map}  "
        f"变量={','.join(chosen_names) if chosen_names else '自动完整清单'}  "
        f"ticks={args.ticks}  控制={control_desc}"
    )
    baseline_settings = world.get_settings()
    if bool(getattr(baseline_settings, "substepping", False)):
        print(
            "注意：运行前 CARLA 世界残留 substepping=True（历史诊断/配置遗留，会继承给运行期）；"
            "各变体已按清单显式写 substepping（baseline=False），跑完恢复原设置。"
        )
    chosen = [catalog[name] for name in chosen_names] if chosen_names else variants
    progress_every = max(100, args.ticks // 5)
    rows: list[tuple[str, Verdict, str]] = []
    for variant in chosen:
        print("")
        print(f"==== 变量 {variant.name}：{variant.description} ====")
        run = _run_variant(
            carla,
            client,
            world,
            variant,
            ticks=args.ticks,
            open_loop=args.open_loop,
            throttle=args.throttle,
            target_speed=args.target_speed,
            baseline_settings=baseline_settings,
            progress_every=progress_every,
        )
        episodes = detect_stall_episodes(run.samples)
        verdict = build_verdict(run.samples, episodes)
        _print_report(variant, run, verdict, control_desc=control_desc)
        rows.append((variant.name, verdict, run.error))
        if variant.destructive:
            try:
                world = client.load_world(args.map)
                baseline_settings = world.get_settings()
                print(f"  已重载 {args.map} 还原被 prune 的地图自带 Actor")
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 重载地图失败（请手动重启/重载）：{exc}")
        if not chosen_names and variant.name == "baseline" and not verdict.reproduced:
            print(
                "  说明：baseline 纯 CARLA + P 环无卡滞 → 继续按清单叠加运行期要素，"
                "寻找「引入卡滞」的变量"
            )
    if len(rows) > 1:
        _print_matrix_summary(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
