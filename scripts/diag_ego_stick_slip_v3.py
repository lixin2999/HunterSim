#!/usr/bin/env python3
"""真 SIL 卡滞第 3 轮纯 CARLA 判别脚本：把「P 环 / 刹车 / EMA 斜坡 / 落地静置」拆开。

第 2 轮（``diag_ego_stick_slip.py``）已在纯 CARLA 下复现「钉死-弹射」：
全部运行期变量（walker / 环视相机 / TM+autopilot / 刹车前奏 / 残留 substepping /
额外 RPC+墙钟节拍 / 4 传感器 / 航点起点）均不能消除，baseline 也复现，且碰撞事件 0。

但第 2 轮同时留下三个未解事实，需要本轮判别：

1. 旧口径「恒定 throttle=0.84」在空世界 / v1 同一出生点能平滑加速到 28 m/s，
   而现场同款 P 环在相同出生点、相同 0.84 稳态油门却 95% tick 钉死 → 触发因
   只能落在 **控制时序**（EMA 斜坡 / 超速刹车 / 先停再给油）或 **落地静置**；
2. 第 2 轮所有变体观测到服务端时间 **每 tick 推进 0.04 s**（fixed_delta 回读
   0.02，且 substepping 回读 False 仍如此），而真实 SIL 日志（HunterSim 时钟）
   是 0.02 s/tick；且两边卡滞周期在 **tick 数** 上都是 ~200 tick（脚本 8.1 s ≈
   203 tick，现场 4.1 s ≈ 205 tick）——本轮用 frame/tick、elapsed/tick 和
   fixed_delta=0.01 变体一起定死这条；
3. 卡滞期的物理状态（z / 俯仰 / 侧倾 / brake 最大值）没有逐 tick 记录——本轮
   默认打印卡滞期统计，``--trace`` 时额外打印逐 tick 波形。

变量矩阵（顺序即执行顺序）：

* ``p_ring``                     复刻第 2 轮 baseline（现场同款 P 环，预期 STALL）
* ``open_loop_084``              恒定 throttle=0.84（v0/v1 旧口径，预期 NO_STALL）
* ``p_ring_no_brake``            P 环去掉超速刹车（超速只减油门）
* ``p_ring_instant_ema``         P 环 EMA alpha=1.0（首 tick 就给 0.84，无斜坡）
* ``p_ring_no_brake_instant``    去刹车 + 无 EMA
* ``p_ring_80_then_open``        P 环先跑 80 tick 再切回恒定 0.84（卡死后能否被恒油门救回）
* ``settle60_then_p_ring``       先零控制静置 60 tick 再 P 环（落地静置影响）
* ``settle60_then_open``         先零控制静置 60 tick 再恒定 0.84
* ``p_ring_z06``                 出生 z 0.30→0.60（落地/穿透影响）
* ``p_ring_lincoln``             换蓝图 vehicle.lincoln.mkz_2017（车模专有性）
* ``p_ring_dt001``               fixed_delta=0.01（周期随步长缩放 vs 随 tick 固定）

第 4 轮补充（v3 实测后的机制确认：EMA 残留微量 brake>0 压制油门）：

* ``const_thr_brake_1e4``        恒定 0.84 + 恒定 brake=1e-4（验证任何 brake>0 都卡死）
* ``const_thr_brake_1e2``        恒定 0.84 + 恒定 brake=1e-2
* ``p_ring_floor_1e2``           P 环 EMA 后 brake<0.01 置 0（验证修复阈值）
* ``p_ring_floor_2e2``           P 环 EMA 后 brake<0.02 置 0（阈值寻优：启动有效刹车首一脚 EMA = 0.35×0.8×0.15 = 0.042）
* ``p_ring_floor_3e2``           P 环 EMA 后 brake<0.03 置 0
* ``p_ring_floor_1e3``           P 环 EMA 后 brake<0.001 置 0
* ``p_ring_floor_1e4``           P 环 EMA 后 brake<0.0001 置 0

第 5 轮寻优结论（现场实测，Town06 P 环 40s）：0.001→16.68m/0.417/40.0%；0.01→
29.68m/0.743/8.2%；0.02→33.21m/0.831/1.3%；0.03→45.16m/1.130/1.1%（与
``p_ring_no_brake`` 46.80m/1.171/1.1% 齐平）→ V3.12.8 定
``_EGO_CTRL_BRAKE_SNAP_EPS=3e-2``（须严格小于最小有效刹车首脚 0.042）。

用法（在装有 ``carla`` 模块的解释器中执行；CARLA 服务器需已启动）::

    python scripts/diag_ego_stick_slip_v3.py
    python scripts/diag_ego_stick_slip_v3.py --variant p_ring,open_loop_084,settle60_then_open
    python scripts/diag_ego_stick_slip_v3.py --trace --variant p_ring
    python scripts/diag_ego_stick_slip_v3.py --list-variants
    python scripts/diag_ego_stick_slip_v3.py --selftest

退出码：0 正常跑完（无论是否复现）；2 参数 / 连接 / 依赖错误。
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

# 与第 2 轮脚本同目录：复用检定口径（卡滞段检测 / 判定 / 传感器挂载）与控制常量
sys.path.insert(0, str(Path(__file__).resolve().parent))
import diag_ego_stick_slip as v2  # noqa: E402

TRACE_HEAD_TICKS = 25
TRACE_AROUND_TICKS = 12
TRACE_EPISODES_MAX = 2


@dataclass(frozen=True)
class Experiment:
    """一次判别实验（默认 = 第 2 轮 baseline：现场同款 P 环）。"""

    name: str
    description: str
    control: str = "p_ring"  # p_ring | open_loop | zero
    alpha: float = v2.CTRL_EMA_ALPHA
    brake_enabled: bool = True
    throttle: float = v2.DEFAULT_THROTTLE
    target_speed: float = v2.DEFAULT_TARGET_SPEED
    spawn: tuple[float, float, float, float] = v2.DEFAULT_SPAWN
    blueprints: tuple[str, ...] = ("vehicle.tesla.model3",)
    fixed_delta: float = v2.DEFAULT_FIXED_DELTA
    settle_ticks: int = 0
    settle_brake: float = 0.0
    p_ring_ticks: int = 0  # >0：P 环跑满该 tick 数后切恒定 throttle
    const_brake: float = 0.0  # open_loop 模式下恒定叠加的 brake（测 brake>0 压制油门）
    brake_floor: float = 0.0  # >0：EMA 后 brake 低于该值直接置 0（测修复阈值）
    sensors: bool = True


@dataclass
class Trace:
    """一 tick 的完整真值（含服务端 frame/elapsed 与车身姿态，用于判别物理机制）。"""

    tick: int
    frame: int
    elapsed: float
    x: float
    y: float
    z: float
    yaw: float
    pitch: float
    roll: float
    vx: float
    vy: float
    vz: float
    speed: float
    v_fwd: float
    throttle: float
    brake: float


@dataclass
class RunResult:
    """一个实验的原始产物。"""

    blueprint_id: str
    traces: list[Trace]
    samples: list[v2.Sample]
    settings: dict[str, object]
    collisions: list[dict[str, Any]]
    wall_elapsed_s: float
    error: str


def build_experiments() -> list[Experiment]:
    """判别清单（顺序即执行顺序）。"""
    return [
        Experiment(
            name="p_ring",
            description="复刻第 2 轮 baseline：现场同款 P 环（v_target=1.2，EMA=0.35，含超速刹车）",
        ),
        Experiment(
            name="open_loop_084",
            description="恒定 throttle=0.84 / brake=0（v0 空世界 / v1 旧口径）",
            control="open_loop",
        ),
        Experiment(
            name="p_ring_no_brake",
            description="P 环去掉超速刹车（超速只把目标油门打到 0，brake 恒 0）",
            brake_enabled=False,
        ),
        Experiment(
            name="p_ring_instant_ema",
            description="P 环 EMA alpha=1.0（首 tick 即 0.84，无斜坡）",
            alpha=1.0,
        ),
        Experiment(
            name="p_ring_no_brake_instant",
            description="P 环去刹车 + 无 EMA",
            alpha=1.0,
            brake_enabled=False,
        ),
        Experiment(
            name="p_ring_80_then_open",
            description="P 环先跑 80 tick（3.2s 仿真）再切恒定 0.84（测卡死后能否被恒油门救回）",
            p_ring_ticks=80,
        ),
        Experiment(
            name="settle60_then_p_ring",
            description="先零控制静置 60 tick（2.4s 仿真）再开 P 环",
            settle_ticks=60,
        ),
        Experiment(
            name="settle60_then_open",
            description="先零控制静置 60 tick 再恒定 0.84（测落地静置本身是否就卡死）",
            control="open_loop",
            settle_ticks=60,
        ),
        Experiment(
            name="p_ring_z06",
            description="出生 z 0.30→0.60（抬高 30cm 再开 P 环）",
            spawn=(v2.DEFAULT_SPAWN[0], v2.DEFAULT_SPAWN[1], 0.60, v2.DEFAULT_SPAWN[3]),
        ),
        Experiment(
            name="p_ring_lincoln",
            description="换蓝图 vehicle.lincoln.mkz_2017",
            blueprints=("vehicle.lincoln.mkz_2017",),
        ),
        Experiment(
            name="p_ring_dt001",
            description="fixed_delta=0.01（测卡滞周期随步长缩放还是随 tick 数固定）",
            fixed_delta=0.01,
        ),
        Experiment(
            name="const_thr_brake_1e4",
            description="恒定 0.84 + 恒定 brake=1e-4（验证任何 brake>0 都压制油门/卡死）",
            control="open_loop",
            const_brake=1e-4,
        ),
        Experiment(
            name="const_thr_brake_1e2",
            description="恒定 0.84 + 恒定 brake=0.01",
            control="open_loop",
            const_brake=0.01,
        ),
        Experiment(
            name="p_ring_floor_1e2",
            description="P 环 EMA 后 brake<0.01 直接置 0（测修复阈值）",
            brake_floor=0.01,
        ),
        Experiment(
            name="p_ring_floor_2e2",
            description="P 环 EMA 后 brake<0.02 直接置 0（阈值寻优；有效刹车首脚 EMA=0.042）",
            brake_floor=0.02,
        ),
        Experiment(
            name="p_ring_floor_3e2",
            description="P 环 EMA 后 brake<0.03 直接置 0（阈值寻优）",
            brake_floor=0.03,
        ),
        Experiment(
            name="p_ring_floor_1e3",
            description="P 环 EMA 后 brake<0.001 直接置 0（测修复阈值）",
            brake_floor=0.001,
        ),
        Experiment(
            name="p_ring_floor_1e4",
            description="P 环 EMA 后 brake<0.0001 直接置 0（测修复阈值）",
            brake_floor=0.0001,
        ),
    ]


@dataclass
class LongCtrl:
    """纵向控制（P 环 / 恒定油门 / 零控制，可叠加静置前奏与 P 环时长上限）。"""

    exp: Experiment
    ticks: int = 0
    throttle: float = 0.0
    brake: float = 0.0

    def _p_ring(self, current: float) -> tuple[float, float]:
        """复刻 ``_edge_twist_to_control`` 纵向部分（可关刹车 / 可换 EMA 系数）。"""
        exp = self.exp
        error = exp.target_speed - current
        if error > v2.CTRL_DEADBAND:
            target_t = min(1.0, max(0.0, v2.CTRL_FEEDFORWARD + v2.CTRL_KP * error))
            target_b = 0.0
        elif error < -v2.CTRL_DEADBAND:
            target_t = 0.0
            target_b = 0.0
            if exp.brake_enabled:
                target_b = min(1.0, max(0.0, v2.CTRL_BRAKE_GAIN * -error))
        else:
            target_t = v2.CTRL_FEEDFORWARD
            target_b = 0.0
        self.throttle += exp.alpha * (target_t - self.throttle)
        self.brake += exp.alpha * (target_b - self.brake)
        if exp.brake_floor > 0.0 and self.brake < exp.brake_floor:
            self.brake = 0.0
        return self.throttle, self.brake

    def update(self, current: float) -> tuple[float, float]:
        """按上一 tick 前向速度给出本 tick 的 (throttle, brake)。"""
        exp = self.exp
        self.ticks += 1
        if exp.control == "zero" or self.ticks <= exp.settle_ticks:
            return 0.0, exp.settle_brake
        if exp.control == "open_loop":
            return exp.throttle, exp.const_brake
        if exp.control == "p_ring":
            if exp.p_ring_ticks and self.ticks > exp.p_ring_ticks:
                return exp.throttle, 0.0
            return self._p_ring(current)
        return 0.0, 0.0


def apply_settings(world: Any, exp: Experiment) -> dict[str, object]:
    """显式写 sync / fixed_delta / substepping=False 并回读确认。"""
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = exp.fixed_delta
    try:
        settings.substepping = False
    except AttributeError:
        pass
    world.apply_settings(settings)
    readback = world.get_settings()
    return {
        "synchronous_mode": bool(readback.synchronous_mode),
        "fixed_delta_seconds": readback.fixed_delta_seconds,
        "substepping": bool(getattr(readback, "substepping", False)),
        "no_rendering_mode": bool(getattr(readback, "no_rendering_mode", False)),
    }


def _trace_tick(carla: Any, ego: Any, world: Any, index: int, thr: float, brk: float) -> tuple[Trace, v2.Sample]:
    """读一 tick 的物理真值 + 服务端 frame/elapsed + 车身姿态。"""
    snapshot = world.get_snapshot()
    frame = int(getattr(snapshot, "frame", -1))
    elapsed = float(snapshot.timestamp.elapsed_seconds)
    tf = ego.get_transform()
    loc, rot = tf.location, tf.rotation
    vel = ego.get_velocity()
    acc = ego.get_acceleration()
    yaw_rad = math.radians(float(rot.yaw))
    vx, vy, vz = float(vel.x), float(vel.y), float(vel.z)
    speed = math.hypot(vx, vy)
    v_fwd = vx * math.cos(yaw_rad) + vy * math.sin(yaw_rad)
    trace = Trace(
        tick=index,
        frame=frame,
        elapsed=elapsed,
        x=float(loc.x),
        y=float(loc.y),
        z=float(loc.z),
        yaw=float(rot.yaw),
        pitch=float(rot.pitch),
        roll=float(rot.roll),
        vx=vx,
        vy=vy,
        vz=vz,
        speed=speed,
        v_fwd=v_fwd,
        throttle=thr,
        brake=brk,
    )
    sample = v2.Sample(
        tick=index,
        t=elapsed,
        x=float(loc.x),
        y=float(loc.y),
        z=float(loc.z),
        yaw=float(rot.yaw),
        speed=speed,
        v_fwd=v_fwd,
        accel=math.sqrt(float(acc.x) ** 2 + float(acc.y) ** 2 + float(acc.z) ** 2),
        throttle=thr,
        brake=brk,
    )
    return trace, sample


def run_experiment(
    carla: Any,
    world: Any,
    exp: Experiment,
    *,
    ticks: int,
    baseline_settings: Any,
) -> RunResult:
    """按实验配置跑一次纯 CARLA 直线 rollout。"""
    created: list[Any] = []
    collisions: list[dict[str, Any]] = []
    traces: list[Trace] = []
    samples: list[v2.Sample] = []
    blueprint_id = "n/a"
    settings_info: dict[str, object] = {}
    error = ""
    started = time.monotonic()
    try:
        settings_info = apply_settings(world, exp)
        blueprint = v2._resolve_blueprint(world, exp.blueprints)
        blueprint_id = str(blueprint.id)
        sx, sy, sz, yaw = exp.spawn
        spawn_tf = carla.Transform(
            carla.Location(x=sx, y=sy, z=sz),
            carla.Rotation(yaw=yaw),
        )
        try:
            ego = world.spawn_actor(blueprint, spawn_tf)
        except RuntimeError as exc:
            error = f"spawn_actor 失败（{sx:.2f},{sy:.2f},{sz:.2f}）：{exc}"
            return RunResult(blueprint_id, traces, samples, settings_info, collisions,
                             time.monotonic() - started, error)
        created.append(ego)
        if exp.sensors:
            created.extend(v2._attach_runtime_sensors(carla, world, ego))
        collision_sensor, collisions = v2._attach_collision_sensor(carla, world, ego)
        if collision_sensor is not None:
            created.append(collision_sensor)
        controller = LongCtrl(exp)
        current = 0.0
        started = time.monotonic()
        for index in range(1, ticks + 1):
            thr, brk = controller.update(current)
            ego.apply_control(carla.VehicleControl(throttle=thr, brake=brk, steer=0.0, reverse=False))
            world.tick()
            trace, sample = _trace_tick(carla, ego, world, index, thr, brk)
            traces.append(trace)
            samples.append(sample)
            current = sample.v_fwd
        if samples:
            t0 = samples[0].t
            for sample in samples:
                sample.t -= t0
    except Exception as exc:  # noqa: BLE001  诊断脚本：异常转为结果里的 error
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
    return RunResult(blueprint_id, traces, samples, settings_info, collisions,
                     time.monotonic() - started, error)


def _stepping_summary(traces: list[Trace]) -> tuple[Optional[float], Optional[float]]:
    """估计服务端每 tick 推进的 frame 数与 elapsed 秒数。"""
    if len(traces) < 2:
        return None, None
    n = len(traces) - 1
    frame_delta = (traces[-1].frame - traces[0].frame) / n if traces[0].frame >= 0 and traces[-1].frame >= 0 else None
    elapsed_delta = (traces[-1].elapsed - traces[0].elapsed) / n
    return frame_delta, elapsed_delta


def _stall_stats(traces: list[Trace], samples: list[v2.Sample]) -> dict[str, object]:
    """统计「卡滞 tick」期间的控制与姿态（用来判别是否被顶住 / 是否压进地面）。"""
    stalled = [i for i, s in enumerate(samples) if v2._is_stalled(s)]
    if not stalled:
        return {}
    rows = [traces[i] for i in stalled]
    return {
        "stalled_ticks": len(stalled),
        "thr_mean": sum(r.throttle for r in rows) / len(rows),
        "brake_max": max(r.brake for r in rows),
        "brake_end": rows[-1].brake,
        "z_min": min(r.z for r in rows),
        "z_max": max(r.z for r in rows),
        "pitch_max": max(abs(r.pitch) for r in rows),
        "roll_max": max(abs(r.roll) for r in rows),
        "speed_max": max(r.speed for r in rows),
    }


def print_report(
    exp: Experiment,
    result: RunResult,
    verdict: v2.Verdict,
    episodes: list[v2.Episode],
) -> None:
    """打印单个实验的报告。"""
    if result.error:
        print(f"  运行失败：{result.error}")
        return
    sx, sy, sz, yaw = exp.spawn
    print(f"  蓝图={result.blueprint_id}  出生=({sx:.2f},{sy:.2f},{sz:.2f},yaw={yaw:.1f})")
    settings = result.settings
    print(
        f"  world settings 回读: sync={settings['synchronous_mode']} "
        f"fixed_delta={settings['fixed_delta_seconds']} substepping={settings['substepping']} "
        f"no_rendering={settings['no_rendering_mode']}"
    )
    frame_delta, elapsed_delta = _stepping_summary(result.traces)
    frame_text = f"{frame_delta:.2f}" if frame_delta is not None else "n/a"
    elapsed_text = f"{elapsed_delta:.4f}" if elapsed_delta is not None else "n/a"
    print(f"  服务端步进: frame/tick={frame_text}  elapsed/tick={elapsed_text}")
    rtf = verdict.sim_span_s / result.wall_elapsed_s if result.wall_elapsed_s > 0 else 0.0
    print(f"  采样时长={verdict.sim_span_s:.2f}s  墙钟={result.wall_elapsed_s:.1f}s  RTF={rtf:.2f}")
    print(
        f"  总位移={verdict.total_dx:.2f}m  平均速度={verdict.avg_speed:.3f} m/s  "
        f"峰值速度={verdict.max_speed:.2f} m/s  卡滞 tick 占比={verdict.stall_fraction * 100:.1f}%"
    )
    if episodes:
        period_text = "n/a"
        if verdict.period_s is not None:
            step_s = elapsed_delta if elapsed_delta else 0.02
            period_text = f"{verdict.period_s:.2f}s（约 {verdict.period_s / step_s:.0f} tick）"
        print(
            f"  卡滞段={len(episodes)}  平均卡滞={verdict.mean_stall_s:.2f}s  "
            f"周期中位数={period_text}"
        )
        for idx, ep in enumerate(episodes[:3], start=1):
            print(
                f"    第{idx}次: t={ep.start_t:.2f}..{ep.end_t:.2f}s 持续{ep.duration_s:.2f}s "
                f"位置=({ep.start_pos[0]:.2f},{ep.start_pos[1]:.2f})->{ep.end_pos[0]:.2f},{ep.end_pos[1]:.2f} "
                f"解除后0.6s: 峰值v={ep.peak_v_after:.2f} m/s 位移={ep.disp_after:.2f}m"
            )
        stats = _stall_stats(result.traces, result.samples)
        if stats:
            print(
                "  卡滞期: throttle均值={thr_mean:.2f} brake最大={brake_max:.2e} "
                "brake末值={brake_end:.2e} "
                "z范围=[{z_min:.3f},{z_max:.3f}] 最大俯仰={pitch_max:.2f}° 最大侧倾={roll_max:.2f}°".format(**stats)
            )
    else:
        print("  卡滞段=0（全程未出现「高油门且几乎不动」）")
    print(f"  碰撞事件={len(result.collisions)}")
    tag = "STALL_REPRO（复现「钉死-弹射」）" if verdict.reproduced else "NO_STALL（未复现卡滞）"
    print(f"  判定：{tag}")


def print_micro_trace(traces: list[Trace], samples: list[v2.Sample], episodes: list[v2.Episode]) -> None:
    """逐 tick 微轨迹：开头若干 tick + 前两个卡滞段解除前后。"""
    if not traces:
        return
    indices: list[int] = list(range(min(TRACE_HEAD_TICKS, len(traces))))
    for ep in episodes[:TRACE_EPISODES_MAX]:
        lo = max(0, ep.end_i - TRACE_AROUND_TICKS)
        hi = min(len(traces), ep.end_i + TRACE_AROUND_TICKS + 1)
        indices.extend(range(lo, hi))
    seen: set[int] = set()
    ordered: list[int] = []
    for i in sorted(indices):
        if i in seen:
            continue
        seen.add(i)
        ordered.append(i)
    print("  逐 tick 微轨迹（tick frame elapsed x z pitch roll vx vy vz speed thr brk）:")
    for i in ordered:
        r = traces[i]
        print(
            f"    #{i + 1:>4} f={r.frame:>6} e={r.elapsed:>7.3f} x={r.x:>8.3f} z={r.z:>7.3f} "
            f"pitch={r.pitch:>6.2f} roll={r.roll:>6.2f} v=({r.vx:>6.2f},{r.vy:>6.2f},{r.vz:>6.2f}) "
            f"|v|={r.speed:>5.2f} thr={r.throttle:.2f} brk={r.brake:.2e}"
        )


def print_summary(rows: list[tuple[str, v2.Verdict, str]]) -> None:
    """汇总矩阵并按关键对比给出判别解读。"""
    print("")
    print("================ 判别矩阵汇总 ================")
    print("实验                     判定        卡滞段 平均卡滞s 总位移m  均速m/s 峰速m/s")
    verdicts: dict[str, v2.Verdict] = {}
    for name, verdict, error in rows:
        if error:
            print(f"{name:<24} ERROR       -      -       -        -       -   {error[:50]}")
            continue
        verdicts[name] = verdict
        tag = "STALL_REPRO" if verdict.reproduced else "NO_STALL"
        print(
            f"{name:<24} {tag:<11} {len(verdict.episodes):>5} {verdict.mean_stall_s:>7.2f}  "
            f"{verdict.total_dx:>7.2f} {verdict.avg_speed:>7.3f} {verdict.max_speed:>7.2f}"
        )
    print("")
    base = verdicts.get("p_ring")
    if base is None or not base.reproduced:
        print("注意：p_ring 对照组未复现 → 本轮无法做相对判别，先看 p_ring 的 error / 设置回读。")
        return
    print("判别解读（p_ring 复现为前提）：")
    checks: list[tuple[str, str, str, str]] = [
        ("open_loop_084", "恒定 0.84 是否消除",
         "消除 → 触发因确实在控制时序（P 环的减速/刹车/斜坡），不是地图/模型本身",
         "未消除 → 与 v0/v1 旧结论冲突，检查本次脚本设置/服务器状态差异"),
        ("p_ring_no_brake", "去掉超速刹车是否消除",
         "消除 → 超速刹车是触发因（刹车后进入钉死态）",
         "未消除 → 不是刹车，继续看 throttle 调低/斜坡"),
        ("p_ring_instant_ema", "去掉 EMA 斜坡是否消除",
         "消除 → 慢斜坡起步是触发因（起步阶段落地/压陷后被锁死）",
         "未消除 → 不是起步斜坡"),
        ("p_ring_80_then_open", "卡死后切恒定 0.84 能否解除",
         "仍复现 → 一旦进入钉死态，恒定 0.84 也救不回（「先卡死」是必要条件）",
         "消除 → 钉死态可被恒定油门救回，锁死与当前控制指令强相关"),
        ("settle60_then_open", "静置 60 tick 后恒定 0.84 是否复现",
         "复现 → 落地静置本身会进入钉死态（与 P 环无关，进入方式问题）",
         "不复现 → 静置不卡，是 P 环减速/刹车过程把它带进钉死态"),
        ("p_ring_z06", "抬高出生 z 是否消除",
         "消除 → 出生高度/落地穿透相关（可修在落位 z 或预沉降）",
         "未消除 → 与落地高度无关"),
        ("p_ring_lincoln", "换车模是否消除",
         "消除 → tesla.model3 车模专有",
         "未消除 → 通用车辆物理/接触解算问题"),
        ("p_ring_dt001", "fixed_delta=0.01 是否改变周期/消除",
         "周期按秒减半（tick 数不变）→ 周期由 tick 计数驱动",
         "周期秒数不变（tick 数减半）→ 周期由服务端仿真时间驱动"),
    ]
    for key, title, yes, no in checks:
        verdict = verdicts.get(key)
        if verdict is None:
            continue
        print(f"- {title}（{key}）：" + (yes if not verdict.reproduced else no))
    dt_verdict = verdicts.get("p_ring_dt001")
    if dt_verdict is not None and dt_verdict.reproduced and dt_verdict.period_s is not None:
        if base.period_s is not None:
            print(f"  周期对比：p_ring={base.period_s:.2f}s  p_ring_dt001={dt_verdict.period_s:.2f}s")
    for key in ("const_thr_brake_1e4", "const_thr_brake_1e2"):
        v = verdicts.get(key)
        if v is None:
            continue
        if v.avg_speed < 0.05:
            print(f"- 恒定 0.84 + 恒定微小刹车（{key}）：全程卡死（位移 {v.total_dx:.2f}m，"
                  "仅 1 个长卡滞段 → 判定按 NO_STALL 显示但位移≈0）"
                  " → 证明任何 brake>0 都压制油门")
        else:
            print(f"- 恒定 0.84 + 恒定微小刹车（{key}）：未卡死（位移 {v.total_dx:.2f}m）"
                  " → brake>0 不压制油门，机制判断有误")
    floor_notes: list[str] = []
    for key in (
        "p_ring_floor_1e2",
        "p_ring_floor_2e2",
        "p_ring_floor_3e2",
        "p_ring_floor_1e3",
        "p_ring_floor_1e4",
    ):
        v = verdicts.get(key)
        if v is None:
            continue
        floor_notes.append(f"{key.split('floor_')[-1]}={'消除' if not v.reproduced else '仍复现'}")
    if floor_notes:
        print("- P 环 EMA 后 brake 低于阈值置 0（修复验证）：" + "  ".join(floor_notes))
    print(
        "补充：所有实验默认打印「服务端 frame/tick、elapsed/tick」——若 elapsed/tick≈2×fixed_delta "
        "且 frame/tick≈2，说明每次 world.tick() 推进了 2 个服务端帧（需查其它客户端/残留 TM 或配置）。"
    )


def _selftest() -> int:
    """不连 CARLA 自检：控制模式语义 + 判定/汇总逻辑可跑。"""
    base = Experiment(name="p", description="d")
    ctrl = LongCtrl(base)
    for _ in range(60):
        thr, brk = ctrl.update(0.0)
    assert abs(thr - 0.84) < 1e-6 and brk == 0.0, (thr, brk)
    thr, brk = ctrl.update(1.4)
    assert brk > 0.0 and thr < 0.84, (thr, brk)

    no_brake = LongCtrl(Experiment(name="nb", description="d", brake_enabled=False))
    for _ in range(60):
        no_brake.update(0.0)
    thr, brk = no_brake.update(1.4)
    assert brk == 0.0 and thr < 0.84, (thr, brk)

    instant = LongCtrl(Experiment(name="i", description="d", alpha=1.0))
    thr, brk = instant.update(0.0)
    assert abs(thr - 0.84) < 1e-6 and brk == 0.0, (thr, brk)

    settle = LongCtrl(Experiment(name="s", description="d", control="open_loop", settle_ticks=5))
    for _ in range(5):
        assert settle.update(0.0) == (0.0, 0.0)
    assert settle.update(0.0) == (0.84, 0.0)

    switch = LongCtrl(Experiment(name="w", description="d", p_ring_ticks=3))
    for _ in range(3):
        switch.update(0.0)
    assert switch.update(0.0) == (0.84, 0.0)

    const_brake = LongCtrl(
        Experiment(name="cb", description="d", control="open_loop", const_brake=1e-4)
    )
    assert const_brake.update(0.0) == (0.84, 1e-4)

    floor_ctrl = LongCtrl(Experiment(name="f", description="d", brake_floor=1e-3))
    for _ in range(60):
        floor_ctrl.update(0.0)
    floor_ctrl.update(1.4)
    assert floor_ctrl.brake > 0.0
    for _ in range(200):
        floor_ctrl.update(1.2)
    assert floor_ctrl.brake == 0.0, floor_ctrl.brake

    # 复用第 2 轮合成序列：确认判定函数在本脚本可用
    dt = v2.DEFAULT_FIXED_DELTA
    samples: list[v2.Sample] = []
    t = 0.0
    for _ in range(2):
        for _ in range(100):
            t += dt
            samples.append(v2.Sample(len(samples) + 1, t, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.84, 0.0))
        for _ in range(10):
            t += dt
            samples.append(v2.Sample(len(samples) + 1, t, 0.05 * len(samples), 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.12, 0.0))
    episodes = v2.detect_stall_episodes(samples)
    verdict = v2.build_verdict(samples, episodes)
    assert len(episodes) == 2 and verdict.reproduced
    print(f"selftest OK：控制模式语义（P 环 / 去刹车 / 无 EMA / 静置 / 切换 / 恒刹车 / 刹车阈值）+ 判定复用"
          f"（合成序列检出 {len(episodes)} 段，周期 {verdict.period_s:.2f}s）")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """命令行参数。"""
    parser = argparse.ArgumentParser(
        description="真 SIL 卡滞第 3 轮：控制律/刹车/EMA/静置/落位/车模/步长 纯 CARLA 判别",
    )
    parser.add_argument("--host", default=v2.DEFAULT_HOST, help=f"CARLA 服务器地址（默认 {v2.DEFAULT_HOST}）")
    parser.add_argument("--port", type=int, default=v2.DEFAULT_PORT, help=f"CARLA 端口（默认 {v2.DEFAULT_PORT}）")
    parser.add_argument("--map", default=v2.DEFAULT_MAP, help=f"地图名（默认 {v2.DEFAULT_MAP}）")
    parser.add_argument("--keep-map", action="store_true", help="不切图，直接在当前地图上跑")
    parser.add_argument("--variant", default=None, help="只跑指定实验（可逗号分隔）；缺省=全部")
    parser.add_argument("--list-variants", action="store_true", help="列出实验后退出（不连 CARLA）")
    parser.add_argument("--ticks", type=int, default=1000, help="每个实验跑多少 tick（默认 1000）")
    parser.add_argument("--trace", action="store_true", help="额外打印逐 tick 微轨迹")
    parser.add_argument("--selftest", action="store_true", help="不连 CARLA 自检控制模式与判定复用")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """入口：解析参数 → 自检 / 列清单 / 连服务器跑判别矩阵。"""
    args = _build_parser().parse_args(argv)
    if args.selftest:
        return _selftest()
    experiments = build_experiments()
    catalog = {exp.name: exp for exp in experiments}
    if args.list_variants:
        print("可用实验（自动模式按此顺序全部执行）：")
        for exp in experiments:
            print(f"  {exp.name:<26} {exp.description}")
        return 0
    chosen: list[Experiment] = []
    if args.variant is not None:
        for raw in args.variant.split(","):
            name = raw.strip()
            if not name:
                continue
            if name not in catalog:
                print(f"错误：未知实验 {name}（--list-variants 查看清单）", file=sys.stderr)
                return 2
            chosen.append(catalog[name])
        if not chosen:
            print("错误：--variant 不能为空", file=sys.stderr)
            return 2
    else:
        chosen = list(experiments)
    if args.ticks < 1:
        print("错误：--ticks 必须 >= 1", file=sys.stderr)
        return 2
    try:
        carla = v2._import_carla()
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
        print("请确认 CARLA 服务器已启动：端口与 HunterSim 运行期一致（engine=127.0.0.1:2000）。",
              file=sys.stderr)
        return 2
    print(
        f"已连接 CARLA {args.host}:{args.port}  地图={args.map}  "
        f"实验={','.join(exp.name for exp in chosen)}  ticks={args.ticks}"
    )
    baseline_settings = world.get_settings()
    rows: list[tuple[str, v2.Verdict, str]] = []
    for exp in chosen:
        print("")
        print(f"==== 实验 {exp.name}：{exp.description} ====")
        result = run_experiment(carla, world, exp, ticks=args.ticks, baseline_settings=baseline_settings)
        episodes = v2.detect_stall_episodes(result.samples)
        verdict = v2.build_verdict(result.samples, episodes)
        print_report(exp, result, verdict, episodes)
        if args.trace and not result.error:
            print_micro_trace(result.traces, result.samples, episodes)
        rows.append((exp.name, verdict, result.error))
    if len(rows) > 1:
        print_summary(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
