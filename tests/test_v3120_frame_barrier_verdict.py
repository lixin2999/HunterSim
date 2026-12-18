"""V3.12.0 帧屏障与三态判定（INVALID）专项单测（HunterSim S-B1/S-B2）。

覆盖：
- EdgeLinkSettings.frame_barrier 默认关闭/可开启；
- EdgeLinkRuntime 帧屏障：满足/未满足（保持上一已控制、``barrier_miss`` 累计）、
  连续 miss 超 ``sim_lag_timeout_ms`` 刹停并置 ``barrier_timeout`` 与
  ``edge_control_barrier_timeout`` PAUSED 状态；
- ``data_quality`` 摘要结构（qualitySummary）、受控词表 ``quality_flags``、
  seq_gap / clock_regressed / clock_stalled / control_starved /
  first_control_timeout 标记；
- ``derive_invalid_reasons`` 各判据分支与 data_quality=None 兼容；
- ``evaluate_scene`` 三态 verdict/invalid_reasons/data_quality 与 INVALID 降级；
- ``BatchEvaluator`` INVALID 单独计数、不计入 pass_rate/等级分母；
- ``sim_data_mapper`` 1.1.0 契约：新字段仅非 None 写入、旧 payload 键集不变；
- ``executor``：``_evaluate`` 读取 edge_link.data_quality、终态 result 携带
  verdict/invalid_reasons。

用桩件隔离 Kafka/CARLA，时钟完全可控，不启动消费线程。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud import edge_link as edge_link_module
from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.cloud.sim_data_mapper import (
    SCHEMA_VERSION,
    SimStatusPayload,
    build_sim_metrics,
    build_sim_status,
    build_sim_telemetry,
)
from hunter_sim.common.models import (
    EdgeLinkSettings,
    EvalGrade,
    HunterSimSettings,
    KafkaSettings,
    SimNodeSettings,
)
from hunter_sim.eval_service.evaluation_engine import (
    INVALID_REASONS,
    VERDICT_FAILED,
    VERDICT_INVALID,
    VERDICT_PASSED,
    BatchEvaluator,
    ComfortMetrics,
    EfficiencyMetrics,
    EvaluationEngine,
    SafetyMetrics,
    SceneEvaluationResult,
    derive_invalid_reasons,
)
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.executor import SimulationExecutor, _RunContext
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.platform_adapter.store import InstanceStore
from hunter_sim.scene_runner.scene_config import SceneConfig

_EPOCH_BASE = 1_760_000_000.0


# ─── 桩件 ────────────────────────────────────────────────────────────────────


class _Clock:
    """可控墙钟（替换 edge_link 模块的 time，不污染全局）。"""

    def __init__(self, start: float = _EPOCH_BASE) -> None:
        self.now = start

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        return None

    def advance(self, delta: float) -> None:
        self.now += delta


class _Producer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes]] = []

    def send(self, topic: str, key: Any = None, value: bytes = b"") -> None:
        self.sent.append((topic, value))

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None


class _Ego:
    """最小自车真值桩（ego_state 读取路径）。"""

    def get_transform(self) -> Any:
        return SimpleNamespace(
            location=SimpleNamespace(x=1.0, y=2.0, z=0.5),
            rotation=SimpleNamespace(yaw=0.0, pitch=0.0, roll=0.0),
        )

    def get_velocity(self) -> Any:
        return SimpleNamespace(x=1.0, y=0.0, z=0.0)

    def get_angular_velocity(self) -> Any:
        return SimpleNamespace(x=0.0, y=0.0, z=0.0)


def _settings(**edge_overrides: Any) -> HunterSimSettings:
    return HunterSimSettings(
        env="dev",
        kafka=KafkaSettings(
            bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT"
        ),
        edge_link=EdgeLinkSettings(enabled=True, **edge_overrides),
        sim_node=SimNodeSettings(enabled=False),
    )


def _make_link(
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
    *,
    ego: Any = None,
    **edge_overrides: Any,
) -> tuple[EdgeLinkRuntime, _Producer]:
    monkeypatch.setattr(edge_link_module, "time", clock)
    prod = _Producer()
    runner = None if ego is None else SimpleNamespace(ego_vehicle=ego)
    link = EdgeLinkRuntime(
        _settings(**edge_overrides),
        sim_id="sim-v3120",
        runner_provider=lambda: runner,
        scene_id="scene-v3120",
        map_id="Town03",
        producer_factory=lambda: prod,
        consumer_factory=lambda _topics: SimpleNamespace(poll=lambda _timeout: {}),
    )
    link._producer = prod  # noqa: SLF001  桩件注入，跳过 start() 的线程启动
    return link, prod


def _control_frame(
    seq: int,
    *,
    sim_ts: Optional[float] = None,
    step_id: Optional[int] = None,
    linear_x: float = 1.5,
    quality: Optional[dict[str, Any]] = None,
    quality_flags: Optional[list[str]] = None,
) -> bytes:
    frame: dict[str, Any] = {
        "linear_x": linear_x,
        "angular_z": 0.0,
        "seq": seq,
        "wall_ts_ns": seq,
    }
    if sim_ts is not None:
        frame["sim_ts"] = sim_ts
    if step_id is not None:
        frame["step_id"] = step_id
    if quality is not None:
        frame["quality"] = quality
    if quality_flags is not None:
        frame["quality_flags"] = quality_flags
    return json.dumps(frame).encode("utf-8")


def _good_streams(frames: int = 100, drops: int = 0) -> dict[str, dict[str, Any]]:
    total = frames + drops
    drop_rate = round(drops / total, 6) if total > 0 else 0.0
    return {
        "lidar": {"frames": frames, "drops": drops, "drop_rate": drop_rate, "seq_gaps": 0},
        "imu": {"frames": frames, "drops": drops, "drop_rate": drop_rate, "seq_gaps": 0},
        "rgb": {"frames": frames, "drops": drops, "drop_rate": drop_rate, "seq_gaps": 0},
    }


def _good_quality(**overrides: Any) -> dict[str, Any]:
    quality: dict[str, Any] = {
        "streams": _good_streams(),
        "clock_stalled_ms": 0.0,
        "control_frames": 10,
        "control_seq_gaps": 0,
        "barrier_miss": 0,
        "barrier_timeout": False,
        "first_control_timeout": False,
        "quality_flags": [],
    }
    quality.update(overrides)
    return quality


_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-v3120",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
    },
    "traffic_participants": [],
}


# ─── 配置默认值 ──────────────────────────────────────────────────────────────


class TestFrameBarrierSettings:
    def test_default_off(self) -> None:
        settings = EdgeLinkSettings()
        assert settings.frame_barrier is False

    def test_can_enable(self) -> None:
        assert EdgeLinkSettings(frame_barrier=True).frame_barrier is True

    def test_default_slack_steps(self) -> None:
        """V3.12.2：帧屏障默认容忍 10 步（50Hz 下 200ms，覆盖 RTT/抖动）。"""
        assert EdgeLinkSettings().frame_barrier_slack_steps == 10
        assert EdgeLinkSettings(frame_barrier_slack_steps=0).frame_barrier_slack_steps == 0


# ─── S-B1 帧屏障 ─────────────────────────────────────────────────────────────


class TestFrameBarrierRuntime:
    def test_publish_sensor_stamps_step_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = _Clock()
        link, prod = _make_link(clock, monkeypatch, ego=_Ego())
        assert link.publish_sensor("lidar", 0.06, 123, b"abc") is True
        envelope = json.loads(prod.sent[-1][1].decode("utf-8"))
        assert envelope["meta"]["step_id"] == 3  # round(0.06 / 0.02)
        assert "step_id" not in envelope  # 顶层严格契约不放 step_id

    def test_publish_sensor_respects_explicit_step_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, prod = _make_link(clock, monkeypatch, ego=_Ego())
        assert link.publish_sensor("imu", 0.5, 1, b"abc", meta={"step_id": 77}) is True
        envelope = json.loads(prod.sent[-1][1].decode("utf-8"))
        assert envelope["meta"]["step_id"] == 77

    def test_barrier_miss_holds_last_control_and_counts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock,
            monkeypatch,
            ego=_Ego(),
            frame_barrier=True,
            frame_barrier_slack_steps=0,
            sim_lag_timeout_ms=100,
        )
        # 首次 step：建立会话，ego_state（20Hz）上行 step_id=1
        assert link.step(0.02, sim_time=0.02, step_id=1) is not None
        # 控制 seq=1 step_id=1：满足屏障（published=1）
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.02, step_id=1, linear_x=1.5)
        )
        res = link.step(0.02, sim_time=0.04, step_id=2)
        assert res is not None and res.stale is False
        assert res.linear_x == pytest.approx(1.5)
        assert res.barrier_miss is False
        # 发布传感器帧 step_id=3 → 基准推进
        assert link.publish_sensor("lidar", 0.06, 10, b"abc") is True
        # 控制 seq=2 step_id=2 < published 3：未满足，保持上一已应用控制
        link._handle_control(  # noqa: SLF001
            _control_frame(2, sim_ts=0.06, step_id=2, linear_x=2.0)
        )
        res = link.step(0.02, sim_time=0.08, step_id=4)
        assert res is not None
        assert res.barrier_miss is True
        assert res.stale is False
        assert res.linear_x == pytest.approx(1.5)
        stats = link.stats
        assert stats["frame_barrier"] is True
        assert stats["barrier_miss"] == 1
        assert stats["barrier_timeout"] is False
        quality = link.data_quality
        assert quality["barrier_miss"] == 1
        assert "barrier_miss" in quality["quality_flags"]
        # 控制 step_id 追上基准（seq=3 step_id=4）：恢复应用最新控制
        link._handle_control(  # noqa: SLF001
            _control_frame(3, sim_ts=0.08, step_id=4, linear_x=1.2)
        )
        res = link.step(0.02, sim_time=0.10, step_id=5)
        assert res is not None and res.barrier_miss is False
        assert res.linear_x == pytest.approx(1.2)

    def test_barrier_miss_without_applied_control_brakes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock,
            monkeypatch,
            ego=_Ego(),
            frame_barrier=True,
            frame_barrier_slack_steps=0,
            sim_lag_timeout_ms=500,
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        assert link.publish_sensor("lidar", 0.10, 10, b"abc") is True  # step 5
        # 首帧控制就落后（step_id=1 < 5），尚无已应用控制 → 零速刹停
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.10, step_id=1, linear_x=3.0)
        )
        res = link.step(0.02, sim_time=0.12, step_id=6)
        assert res is not None
        assert res.barrier_miss is True
        assert res.stale is True
        assert res.linear_x == 0.0

    def test_barrier_timeout_trips_and_pauses(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock,
            monkeypatch,
            ego=_Ego(),
            frame_barrier=True,
            frame_barrier_slack_steps=0,
            sim_lag_timeout_ms=100,
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.02, step_id=1, linear_x=1.5)
        )
        res = link.step(0.02, sim_time=0.04, step_id=2)
        assert res is not None and res.stale is False
        assert link.publish_sensor("lidar", 0.06, 10, b"abc") is True  # step 3
        # 首帧 miss（step_id=2 < 3），sim_time=0.08 记录 miss 起点
        link._handle_control(  # noqa: SLF001
            _control_frame(2, sim_ts=0.06, step_id=2, linear_x=2.0)
        )
        res = link.step(0.02, sim_time=0.08, step_id=4)
        assert res is not None and res.barrier_miss is True
        # 控制帧时钟新鲜（sim_ts=0.20）但 step_id 仍落后，连续 miss 超 100ms → 刹停
        link._handle_control(  # noqa: SLF001
            _control_frame(3, sim_ts=0.20, step_id=2, linear_x=2.0)
        )
        res = link.step(0.02, sim_time=0.20, step_id=10)
        assert res is not None
        assert res.stale is True
        assert res.barrier_miss is True
        assert res.linear_x == 0.0
        stats = link.stats
        assert stats["barrier_timeout"] is True
        assert stats["barrier_miss"] == 2
        quality = link.data_quality
        assert quality["barrier_timeout"] is True
        assert "data_barrier_timeout" in quality["quality_flags"]
        assert link.status_override() == ("PAUSED", "edge_control_barrier_timeout")
        # 超时标记粘滞（评估判 INVALID(data_barrier_timeout)），但控制恢复应用
        link._handle_control(  # noqa: SLF001
            _control_frame(4, sim_ts=0.22, step_id=11, linear_x=1.2)
        )
        res = link.step(0.02, sim_time=0.22, step_id=11)
        assert res is not None and res.stale is False
        assert res.linear_x == pytest.approx(1.2)

    def test_barrier_off_keeps_legacy_behavior(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), sim_lag_timeout_ms=500
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        assert link.publish_sensor("lidar", 0.10, 10, b"abc") is True
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.10, step_id=1, linear_x=3.0)
        )
        res = link.step(0.02, sim_time=0.12, step_id=6)
        assert res is not None
        assert res.barrier_miss is False
        assert res.stale is False
        assert res.linear_x == pytest.approx(3.0)
        assert link.stats["barrier_miss"] == 0

    def test_barrier_non_blocking_when_control_lags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """V3.12.2：屏障未满足时不阻塞 tick（旧版 H6 在 step 内等满超时）。"""
        clock = _Clock()
        link, _prod = _make_link(
            clock,
            monkeypatch,
            ego=_Ego(),
            frame_barrier=True,
            frame_barrier_slack_steps=0,
            sim_lag_timeout_ms=500,
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.02, step_id=1, linear_x=1.5)
        )
        link.step(0.02, sim_time=0.04, step_id=2)
        assert link.publish_sensor("lidar", 0.06, 10, b"abc") is True  # published=3
        link._handle_control(  # noqa: SLF001
            _control_frame(2, sim_ts=0.06, step_id=2, linear_x=2.0)
        )
        started = time.monotonic()
        res = link.step(0.02, sim_time=0.08, step_id=4)
        elapsed = time.monotonic() - started
        assert res is not None and res.barrier_miss is True
        assert res.stale is False
        assert res.linear_x == pytest.approx(1.5)
        assert elapsed < 0.1  # 立即返回，不等满 sim_lag_timeout_ms
        assert link.stats["barrier_timeout"] is False

    def test_barrier_slack_tolerates_rtt_lag(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """V3.12.2：默认容忍窗口内（≤10 步）的 RTT 级落后视为满足并应用最新控制。"""
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), frame_barrier=True, sim_lag_timeout_ms=500
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        # published=5（step 5），控制 step_id=3：落后 2 步 ≤ 10 → 满足
        assert link.publish_sensor("lidar", 0.10, 10, b"abc") is True
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.10, step_id=3, linear_x=2.5)
        )
        res = link.step(0.02, sim_time=0.12, step_id=6)
        assert res is not None
        assert res.barrier_miss is False
        assert res.stale is False
        assert res.linear_x == pytest.approx(2.5)
        assert link.stats["barrier_miss"] == 0
        # published=20，控制 step_id=3：落后 17 步 > 10 → 判 miss，保持上一已应用控制
        assert link.publish_sensor("rgb", 0.40, 10, b"abc") is True  # step 20
        res = link.step(0.02, sim_time=0.42, step_id=21)
        assert res is not None and res.barrier_miss is True
        assert res.stale is False
        assert res.linear_x == pytest.approx(2.5)
        assert link.stats["barrier_miss"] == 1


# ─── S-B2 data_quality 摘要 ──────────────────────────────────────────────────


class TestDataQuality:
    def test_structure_and_controlled_flags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        quality = link.data_quality
        assert set(quality) == {
            "streams",
            "clock_stalled_ms",
            "control_frames",
            "control_seq_gaps",
            "barrier_miss",
            "barrier_timeout",
            "first_control_timeout",
            "quality_flags",
        }
        # V3.12.1（H3）：只输出已见流；未启动未发送任何流时不误判 stream_stalled
        assert quality["streams"] == {}
        assert quality["control_frames"] == 0
        assert "control_starved" in quality["quality_flags"]
        assert "stream_stalled" not in quality["quality_flags"]
        assert set(quality["quality_flags"]) <= INVALID_REASONS

    def test_clock_regressed_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link.step(0.02, sim_time=1.0, step_id=50)
        link.step(0.02, sim_time=0.5, step_id=25)
        assert "clock_regressed" in link.data_quality["quality_flags"]

    def test_clock_stalled_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """V3.12.1（M1）：持续 step 但仿真时钟冻结 → clock_stalled。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego(), watchdog_ms=500)
        link.step(0.02, sim_time=0.0, step_id=0)
        # 相邻 step 墙钟间隔 0.6s < 1.0s（不触发暂停恢复），累计 2.4s 仿真时钟未动
        for _ in range(4):
            clock.advance(0.6)
            link.step(0.02, sim_time=0.0, step_id=0)
        quality = link.data_quality
        assert quality["clock_stalled_ms"] == pytest.approx(2400.0, abs=1.0)
        assert "clock_stalled" in quality["quality_flags"]

    def test_send_failure_counts_drop_not_seq_gap(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """V3.12.1（H1/M2）：发送失败计入 drops，不计已发送、不产生 seq 缺口。"""
        clock = _Clock()
        link, prod = _make_link(clock, monkeypatch, ego=_Ego())
        original_send = prod.send

        def _boom(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("kafka down")

        prod.send = _boom  # type: ignore[method-assign]
        assert link.publish_sensor("lidar", 0.02, 10, b"abc") is False
        quality = link.data_quality
        assert quality["streams"]["lidar"]["frames"] == 0
        assert quality["streams"]["lidar"]["drops"] == 1
        assert quality["streams"]["lidar"]["seq_gaps"] == 0
        assert "seq_gap" not in quality["quality_flags"]
        # 恢复后首帧 seq 仍为 1（失败不消耗序号）
        prod.send = original_send  # type: ignore[method-assign]
        clock.advance(1.0)
        assert link.publish_sensor("lidar", 0.02, 10, b"abc") is True
        envelope = json.loads(prod.sent[-1][1].decode("utf-8"))
        assert envelope["seq"] == 1

    def test_control_seq_gaps_counted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link._handle_control(_control_frame(1, sim_ts=0.0, step_id=1))  # noqa: SLF001
        link._handle_control(_control_frame(4, sim_ts=0.0, step_id=2))  # noqa: SLF001
        quality = link.data_quality
        assert quality["control_frames"] == 2
        assert quality["control_seq_gaps"] == 2
        assert "seq_gap" in quality["quality_flags"]

    def test_first_control_timeout_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), first_control_timeout_s=0.05
        )
        link.step(0.02, sim_time=0.02, step_id=1)
        clock.advance(0.2)
        res = link.step(0.02, sim_time=0.04, step_id=2)
        assert res is not None and res.fatal is True
        quality = link.data_quality
        assert quality["first_control_timeout"] is True
        assert "first_control_timeout" in quality["quality_flags"]

    def test_only_seen_streams_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """V3.12.1（H3）：只输出实际发送过的流，未启用流不误判停滞。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        assert link.publish_sensor("lidar", 0.02, 10, b"abc") is True
        quality = link.data_quality
        assert set(quality["streams"]) == {"lidar"}
        assert "stream_stalled" not in quality["quality_flags"]

    def test_freeze_quality_ignores_shutdown_delay(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """V3.12.1（H3）：冻结快照后即使墙钟大幅推进（收尾耗时）也不判停滞。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link.step(0.02, sim_time=0.02, step_id=1)
        assert link.publish_sensor("lidar", 0.02, 10, b"abc") is True
        frozen = link.freeze_quality()
        assert "stream_stalled" not in frozen["quality_flags"]
        clock.advance(30.0)
        quality = link.data_quality
        assert quality == frozen
        assert "stream_stalled" not in quality["quality_flags"]

    def test_edge_quality_sidecar_merged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """V3.12.1（H2）：车端回传 quality/quality_flags 并入 data_quality 与判据。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link._handle_control(  # noqa: SLF001
            _control_frame(
                1,
                sim_ts=0.0,
                step_id=1,
                quality={
                    "recv": {"lidar": {"recv": 100, "drop": 3, "seq_gaps": 0}},
                    "last_sim_ts": 0.0,
                    "clock_stalled_ms": 1500.0,
                },
                quality_flags=["calibration_mismatch"],
            )
        )
        quality = link.data_quality
        assert "edge_side" in quality
        assert quality["edge_side"]["clock_stalled_ms"] == 1500.0
        assert quality["edge_side"]["recv"]["lidar"]["drop"] == 3
        assert "clock_stalled" in quality["quality_flags"]
        assert "calibration_mismatch" in quality["quality_flags"]
        assert set(quality["quality_flags"]) <= INVALID_REASONS

    def test_pause_resume_does_not_mark_invalid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """V3.12.1（M1）：暂停 5s 后恢复不产生 clock_stalled / control_starved。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego(), watchdog_ms=500)
        link.step(0.02, sim_time=0.02, step_id=1)
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=0.02, step_id=1, linear_x=1.0)
        )
        res = link.step(0.02, sim_time=0.04, step_id=2)
        assert res is not None and res.stale is False
        # 暂停（无 tick）5s 后恢复
        clock.advance(5.0)
        res = link.step(0.02, sim_time=0.06, step_id=3)
        assert res is not None and res.stale is True  # 宽限期零速保持
        link._handle_control(  # noqa: SLF001
            _control_frame(2, sim_ts=0.06, step_id=3, linear_x=1.2)
        )
        res = link.step(0.02, sim_time=0.08, step_id=4)
        assert res is not None and res.stale is False
        assert res.linear_x == pytest.approx(1.2)
        quality = link.data_quality
        assert quality["clock_stalled_ms"] < 500.0
        assert "clock_stalled" not in quality["quality_flags"]
        assert "control_starved" not in quality["quality_flags"]

    def test_watchdog_gap_marks_control_starved(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """非暂停的正常运行中看门狗触发仍留痕 control_starved。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego(), watchdog_ms=500)
        link._handle_control(_control_frame(1, sim_ts=0.0, step_id=1))  # noqa: SLF001
        link.step(0.02, sim_time=0.02, step_id=1)
        clock.advance(0.6)  # < 1.0s 暂停阈值，属正常断流
        res = link.step(0.02, sim_time=0.04, step_id=2)
        assert res is not None and res.stale is True
        assert "control_starved" in link.data_quality["quality_flags"]

    def test_fallback_step_id_uses_actual_step_delta(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """V3.12.1（M3）：无显式 step_id 时按 step() 实际步长回退换算。"""
        clock = _Clock()
        link, prod = _make_link(clock, monkeypatch, ego=_Ego())
        link.step(0.05, sim_time=0.05, step_id=1)
        assert link.publish_sensor("lidar", 0.10, 10, b"abc") is True
        envelope = json.loads(prod.sent[-1][1].decode("utf-8"))
        assert envelope["meta"]["step_id"] == 2  # round(0.10 / 0.05)


# ─── S-B2 INVALID 判据推导 ───────────────────────────────────────────────────


class TestDeriveInvalidReasons:
    def test_none_quality_is_noop(self) -> None:
        assert derive_invalid_reasons(None, [{"sim_time": 0.0}]) == []

    def test_good_quality_has_no_reasons(self) -> None:
        assert derive_invalid_reasons(_good_quality(), [{"sim_time": 0.0}]) == []

    def test_empty_vehicle_states_is_stream_stalled(self) -> None:
        reasons = derive_invalid_reasons(_good_quality(), [])
        assert reasons == ["stream_stalled"]

    def test_key_stream_drop_rate_exceeds_threshold(self) -> None:
        """V3.12.1（H4）：关键流「至少一路」有效 → 其余关键流超阈不判 INVALID。"""
        streams = _good_streams()
        streams["lidar"] = {
            "frames": 998,
            "drops": 2,
            "drop_rate": round(2 / 1000, 6),
            "seq_gaps": 0,
        }
        reasons = derive_invalid_reasons(
            _good_quality(streams=streams), [{"sim_time": 0.0}]
        )
        assert reasons == []

    def test_all_key_streams_invalid_is_stream_stalled(self) -> None:
        """V3.12.1（H4）：全部关键流无效/缺失 → stream_stalled。"""
        streams = {
            "lidar": {"frames": 998, "drops": 2, "drop_rate": 0.002, "seq_gaps": 0},
            "imu": {"frames": 0, "drops": 5, "drop_rate": 1.0, "seq_gaps": 0},
            "rgb": {"frames": 0, "drops": 0, "drop_rate": 0.0, "seq_gaps": 0},
        }
        reasons = derive_invalid_reasons(
            _good_quality(streams=streams), [{"sim_time": 0.0}]
        )
        assert reasons == ["stream_stalled"]

    def test_edge_side_quality_judged(self) -> None:
        """V3.12.1（H2）：车端回传质量快照并入 INVALID 判据。"""
        states = [{"sim_time": 0.0}]
        edge_clock = derive_invalid_reasons(
            _good_quality(
                edge_side={
                    "recv": {"lidar": {"recv": 100, "drop": 0, "seq_gaps": 0}},
                    "last_sim_ts": 0.0,
                    "clock_stalled_ms": 1500.0,
                    "quality_flags": [],
                }
            ),
            states,
        )
        assert "clock_stalled" in edge_clock

        edge_gap = derive_invalid_reasons(
            _good_quality(
                edge_side={
                    "recv": {"lidar": {"recv": 100, "drop": 0, "seq_gaps": 5}},
                    "last_sim_ts": 0.0,
                    "clock_stalled_ms": 0.0,
                    "quality_flags": [],
                }
            ),
            states,
        )
        assert edge_gap == ["seq_gap"]

        edge_flags = derive_invalid_reasons(
            _good_quality(
                edge_side={
                    "recv": {},
                    "last_sim_ts": 0.0,
                    "clock_stalled_ms": 0.0,
                    "quality_flags": ["calibration_mismatch"],
                }
            ),
            states,
        )
        assert edge_flags == ["calibration_mismatch"]

        # 车端 drop 口径含限频节流，不套 0.1% 关键流丢帧阈值
        edge_drop = derive_invalid_reasons(
            _good_quality(
                edge_side={
                    "recv": {"lidar": {"recv": 100, "drop": 50, "seq_gaps": 0}},
                    "last_sim_ts": 0.0,
                    "clock_stalled_ms": 0.0,
                    "quality_flags": [],
                }
            ),
            states,
        )
        assert edge_drop == []

    def test_non_key_stream_missing_is_not_invalid(self) -> None:
        streams = _good_streams()
        streams["depth"] = {"frames": 0, "drops": 0, "drop_rate": 0.0, "seq_gaps": 0}
        reasons = derive_invalid_reasons(
            _good_quality(streams=streams), [{"sim_time": 0.0}]
        )
        assert reasons == []

    def test_control_starved_from_flags_and_frames(self) -> None:
        reasons = derive_invalid_reasons(
            _good_quality(control_frames=0, quality_flags=["control_starved"]),
            [{"sim_time": 0.0}],
        )
        assert reasons == ["control_starved"]

    def test_clock_and_barrier_flags_passthrough(self) -> None:
        reasons = derive_invalid_reasons(
            _good_quality(
                quality_flags=[
                    "clock_stalled",
                    "clock_regressed",
                    "calibration_mismatch",
                    "first_control_timeout",
                    "data_barrier_timeout",
                ],
                first_control_timeout=True,
                barrier_timeout=True,
            ),
            [{"sim_time": 0.0}],
        )
        assert set(reasons) == {
            "clock_stalled",
            "clock_regressed",
            "calibration_mismatch",
            "first_control_timeout",
            "data_barrier_timeout",
        }
        assert len(reasons) == len(set(reasons))

    def test_stream_seq_gap_rate_exceeds_threshold(self) -> None:
        streams = _good_streams(frames=100)
        streams["imu"]["seq_gaps"] = 5  # 5 / 105 > 1%
        reasons = derive_invalid_reasons(
            _good_quality(streams=streams), [{"sim_time": 0.0}]
        )
        assert reasons == ["seq_gap"]

    def test_flags_fallback_when_streams_absent(self) -> None:
        quality = _good_quality(quality_flags=["stream_stalled", "seq_gap"])
        quality.pop("streams")
        reasons = derive_invalid_reasons(quality, [{"sim_time": 0.0}])
        assert set(reasons) == {"stream_stalled", "seq_gap"}


# ─── S-B2 evaluate_scene / BatchEvaluator ────────────────────────────────────


def _passing_states() -> list[dict[str, Any]]:
    return [
        {
            "time_stamp": 0.0,
            "sim_time": 0.0,
            "vehicle_speed": 5.0,
            "acceleration": (0.0, 0.0, 0.0),
            "steering": 0.0,
            "x": 0.0,
            "y": 0.0,
        }
    ]


class TestEvaluateSceneVerdict:
    def _evaluate(
        self, data_quality: Optional[dict[str, Any]] = None
    ) -> SceneEvaluationResult:
        return EvaluationEngine().evaluate_scene(
            scene_id="scene-v3120",
            vehicle_states=_passing_states(),
            events=[],
            collision_events=[],
            ttc_samples=[],
            min_distances=[],
            scene_duration_s=30.0,
            completed=True,
            data_quality=data_quality,
        )

    def test_legacy_without_quality_stays_two_state(self) -> None:
        result = self._evaluate()
        assert result.passed is True
        assert result.verdict == VERDICT_PASSED
        assert result.invalid_reasons == []
        assert result.data_quality == {}

    def test_good_quality_passed(self) -> None:
        result = self._evaluate(_good_quality())
        assert result.passed is True
        assert result.verdict == VERDICT_PASSED
        assert result.invalid_reasons == []
        assert result.data_quality["control_frames"] == 10

    def test_control_starved_marks_invalid(self) -> None:
        result = self._evaluate(_good_quality(control_frames=0))
        assert result.verdict == VERDICT_INVALID
        assert result.invalid_reasons == ["control_starved"]
        assert result.passed is False
        # V3.12.1（H5）：INVALID 按规范 §7.2 置 grade=null
        assert result.grade is None
        payload = result.to_dict()
        assert payload["grade"] is None
        assert payload["verdict"] == VERDICT_INVALID
        assert payload["invalid_reasons"] == ["control_starved"]
        assert payload["data_quality"]["control_frames"] == 0

    def test_scene_evaluation_default_verdict_from_passed(self) -> None:
        failed = SceneEvaluationResult(
            scene_id="s1",
            grade=EvalGrade.D,
            safety=SafetyMetrics(),
            efficiency=EfficiencyMetrics(),
            comfort=ComfortMetrics(),
            passed=False,
        )
        assert failed.verdict == VERDICT_FAILED
        assert failed.to_dict()["verdict"] == VERDICT_FAILED


class TestBatchEvaluatorInvalid:
    def _result(self, scene_id: str, passed: bool, **kwargs: Any) -> SceneEvaluationResult:
        return SceneEvaluationResult(
            scene_id=scene_id,
            grade=EvalGrade.S if passed else EvalGrade.D,
            safety=SafetyMetrics(),
            efficiency=EfficiencyMetrics(completion_rate=1.0),
            comfort=ComfortMetrics(),
            passed=passed,
            **kwargs,
        )

    def test_invalid_excluded_from_denominator(self) -> None:
        evaluator = BatchEvaluator()
        evaluator.add_result(self._result("good", passed=True))
        evaluator.add_result(
            self._result(
                "bad-data",
                passed=False,
                verdict=VERDICT_INVALID,
                invalid_reasons=["stream_stalled"],
                data_quality={"control_frames": 0},
            )
        )
        summary = evaluator.summary()
        assert summary["total_scenes"] == 2
        assert summary["valid_scenes"] == 1
        assert summary["invalid"] == 1
        assert summary["passed"] == 1
        assert summary["failed"] == 0
        assert summary["pass_rate"] == 1.0
        assert summary["overall_grade"] == "S"
        assert summary["invalid_scenes"] == ["bad-data"]
        assert summary["invalid_reasons"] == ["stream_stalled"]
        assert summary["failed_scenes"] == []
        assert len(summary["results"]) == 2

    def test_all_invalid_returns_grade_d(self) -> None:
        evaluator = BatchEvaluator()
        evaluator.add_result(
            self._result(
                "only",
                passed=False,
                verdict=VERDICT_INVALID,
                invalid_reasons=["control_starved"],
            )
        )
        summary = evaluator.summary()
        assert summary["valid_scenes"] == 0
        assert summary["pass_rate"] == 0.0
        assert summary["overall_grade"] == "D"


# ─── 契约 1.1.0：sim_data_mapper 新字段仅非 None 写入 ────────────────────────


class TestSimDataMapperV3120:
    def _status_payload(self, **overrides: Any) -> SimStatusPayload:
        base: dict[str, Any] = {
            "status": "RUNNING",
            "progress_percent": 10.0,
            "elapsed_time": 3.0,
            "total_time": 30.0,
            "actors_count": 2,
            "collisions": 0,
            "lane_invasions": 0,
            "ego_state": {"x": 0.0, "y": 0.0, "velocity": 1.0},
        }
        base.update(overrides)
        return SimStatusPayload(**base)

    def test_schema_version(self) -> None:
        assert SCHEMA_VERSION == "1.1.0"
        msg = build_sim_telemetry(
            sim_id="sim-1",
            vehicle_id=None,
            scene_id="scene-1",
            seq=1,
            ts=100.0,
            pose={"x": 0.0, "y": 0.0},
            twist={},
            velocity=1.0,
            steering=0.0,
            acceleration=0.0,
        )
        assert msg["schema_version"] == "1.1.0"
        assert "quality" not in msg

    def test_sim_status_old_payload_keys_unchanged(self) -> None:
        msg = build_sim_status(
            sim_id="sim-1",
            scene_id="scene-1",
            payload=self._status_payload(),
            seq=1,
            timestamp=100.0,
        )
        payload = msg["payload"]
        assert "verdict" not in payload
        assert "invalid_reasons" not in payload
        assert "quality" not in msg

    def test_sim_status_with_verdict_and_quality(self) -> None:
        msg = build_sim_status(
            sim_id="sim-1",
            scene_id="scene-1",
            payload=self._status_payload(
                verdict=VERDICT_INVALID, invalid_reasons=["control_starved"]
            ),
            seq=1,
            timestamp=100.0,
            quality=_good_quality(),
        )
        payload = msg["payload"]
        assert payload["verdict"] == "INVALID"
        assert payload["invalid_reasons"] == ["control_starved"]
        assert msg["quality"]["control_frames"] == 10

    def _metrics(self, **kwargs: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "sim_id": "sim-1",
            "vehicle_id": None,
            "scene_id": "scene-1",
            "seq": 1,
            "ts": 100.0,
            "grade": "S",
            "passed": True,
            "safety": {},
            "efficiency": {},
            "comfort": {},
            "task": {},
            "success_criteria_result": {},
        }
        base.update(kwargs)
        return build_sim_metrics(**base)

    def test_sim_metrics_old_payload_keys_unchanged(self) -> None:
        msg = self._metrics()
        payload = msg["payload"]
        assert set(payload) == {
            "grade",
            "passed",
            "safety",
            "efficiency",
            "comfort",
            "task",
            "success_criteria_result",
        }
        assert "quality" not in msg

    def test_sim_metrics_with_verdict_and_quality(self) -> None:
        msg = self._metrics(
            verdict=VERDICT_INVALID,
            invalid_reasons=["data_barrier_timeout"],
            data_quality=_good_quality(barrier_timeout=True),
            quality=_good_quality(barrier_timeout=True),
        )
        payload = msg["payload"]
        assert payload["verdict"] == "INVALID"
        assert payload["invalid_reasons"] == ["data_barrier_timeout"]
        assert payload["data_quality"]["barrier_timeout"] is True
        assert msg["quality"]["barrier_timeout"] is True

    def test_sim_metrics_invalid_omits_grade(self) -> None:
        """V3.12.1（H5）：INVALID（grade=None）不写入 payload.grade。"""
        msg = self._metrics(
            grade=None,
            passed=False,
            verdict=VERDICT_INVALID,
            invalid_reasons=["control_starved"],
            data_quality=_good_quality(control_frames=0),
        )
        payload = msg["payload"]
        assert "grade" not in payload
        assert payload["verdict"] == "INVALID"
        assert payload["invalid_reasons"] == ["control_starved"]


# ─── executor：data_quality 透传与三态落库 ──────────────────────────────────


class TestExecutorQualityPassthrough:
    def _executor(
        self, tmp_path: Path
    ) -> tuple[SimulationExecutor, InstanceStore]:
        settings = _settings()
        adapter = AdapterSettings(
            db_path=str(tmp_path / "adapter.db"),
            artifacts_dir=str(tmp_path / "artifacts"),
            record_enabled=False,
        )
        store = InstanceStore(str(tmp_path / "adapter.db")).connect()
        plane = SimpleNamespace(producer_for_sim_id=lambda _sim_id: None)
        return SimulationExecutor(settings, adapter, store, plane), store  # type: ignore[arg-type]

    def _context(
        self,
        store: InstanceStore,
        data_quality: dict[str, Any],
        instance_id: str = "inst-v3120",
    ) -> _RunContext:
        record = InstanceRecord(
            instance_id=instance_id,
            sim_id="sim-v3120",
            scene_id="scene-v3120",
            total_time_s=30.0,
            scene_config=dict(_BASE_CONFIG),
        )
        store.insert(record)
        runner = SimpleNamespace(
            detected_events=[],
            min_distance_samples=[],
            ttc_samples=[],
            thw_samples=[],
            tracking_samples=[],
        )
        context = _RunContext(
            record=record, scene=SceneConfig(**_BASE_CONFIG), runner=runner
        )
        context.samples = [
            {
                "sim_time": 0.0,
                "time_stamp": 0.0,
                "vehicle_speed": 5.0,
                "acceleration": (0.0, 0.0, 0.0),
                "steering": 0.0,
                "x": 0.0,
                "y": 0.0,
            }
        ]
        context.edge_link = SimpleNamespace(  # type: ignore[assignment]
            stats={"control_received": data_quality.get("control_frames", 0)},
            data_quality=data_quality,
        )
        return context

    def test_evaluate_reads_data_quality(self, tmp_path: Path) -> None:
        executor, store = self._executor(tmp_path)
        try:
            good = executor._evaluate(  # noqa: SLF001
                self._context(store, _good_quality()), completed=True
            )
            assert good.verdict == VERDICT_PASSED
            assert good.passed is True

            data_quality = _good_quality(control_frames=0)
            context = self._context(store, data_quality, instance_id="inst-v3120-b")
            invalid = executor._evaluate(context, completed=True)  # noqa: SLF001
            assert invalid.verdict == VERDICT_INVALID
            assert invalid.invalid_reasons == ["control_starved"]
            assert invalid.passed is False
        finally:
            store.close()

    def test_complete_instance_writes_verdict(self, tmp_path: Path) -> None:
        executor, store = self._executor(tmp_path)
        try:
            context = self._context(
                store, _good_quality(control_frames=0)
            )
            snapshot = SimpleNamespace(elapsed_seconds=1.0)
            executor._complete_instance(context, snapshot)  # noqa: SLF001
            final = store.get("inst-v3120")
            assert final is not None and final.result is not None
            assert final.result["verdict"] == VERDICT_INVALID
            assert final.result["invalid_reasons"] == ["control_starved"]
            assert final.result["success"] is False
        finally:
            store.close()
