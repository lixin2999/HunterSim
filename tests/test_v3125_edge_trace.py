"""V3.12.5 真 SIL 只增日志诊断专项单测。

覆盖：
- EdgeLinkRuntime：控制状态跃迁日志归因 ``waiting_first``/``grace``/
  ``watchdog_age``/``sim_lag``/组合，仅跃迁时打一条（不逐 tick 刷屏），
  且控制返回值/看门狗状态与 V3.12.4 完全一致（只增日志不改行为）；
- BuiltinScenario：``HUNTER_SIM_EDGE_TRACE`` 默认关（不打 trace）、N 采样、
  四类判据字段（stale/ctl/tgt/apd/rb/v_fwd/v/pose/near_scene/near_world）齐备、
  ``rb`` 取本 tick 下发前的上一 tick 残留控制（可暴露 TM autopilot 覆盖）、
  ``near_world`` 覆盖未登记 Actor 且排除自车、读取失败降级 ``n/a`` 不阻断控制。

用桩件隔离 Kafka/CARLA，时钟可控。
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud import edge_link as edge_link_module
from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.common.models import EdgeLinkSettings, HunterSimSettings, KafkaSettings
from hunter_sim.scene_runner import builtin_scenario as builtin_scenario_module
from hunter_sim.scene_runner.builtin_scenario import (
    BuiltinScenario,
    _edge_trace_every,
)
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig, SpawnPoint
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import (
    MockLocation,
    MockRotation,
    MockTransform,
    MockVector3D,
    MockVehicle,
)

_EDGE_LOGGER = "hunter_sim.cloud.edge_link"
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
        sim_id="sim-trace-1",
        runner_provider=lambda: runner,
        scene_id="scene-trace",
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
    return json.dumps(frame).encode("utf-8")


def _edge_messages(caplog: pytest.LogCaptureFixture, token: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if token in r.getMessage()]


# ─── EdgeLink 状态跃迁归因日志 ───────────────────────────────────────────────


class TestEdgeLinkStaleLog:
    def test_waiting_first_then_recovered_then_watchdog_age(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            control = link.step(0.02, sim_time=0.02, step_id=1)
        assert control is not None and control.stale is True
        waits = _edge_messages(caplog, "EdgeLink 控制断流")
        assert len(waits) == 1
        assert "state=init->waiting_first" in waits[0]

        caplog.clear()
        link._handle_control(_control_frame(1, sim_ts=0.02, step_id=1))  # noqa: SLF001
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            control = link.step(0.02, sim_time=0.04, step_id=2)
        assert control is not None and control.stale is False
        recovered = _edge_messages(caplog, "EdgeLink 控制恢复")
        assert len(recovered) == 1
        assert "state=waiting_first->active" in recovered[0]

        caplog.clear()
        clock.advance(1.0)
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            assert link.step(0.02, sim_time=0.5, step_id=25) is not None
            assert link.step(0.02, sim_time=0.52, step_id=26) is not None
        stale = _edge_messages(caplog, "EdgeLink 控制断流")
        # 连续 stale 只打跃迁那一条，不逐 tick 刷屏
        assert len(stale) == 1
        assert "state=active->watchdog_age" in stale[0]
        assert "watchdog_ms=500" in stale[0]
        assert "age_ms=1000" in stale[0]

    def test_sim_lag_attributed(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(
            clock, monkeypatch, ego=_Ego(), sim_lag_timeout_ms=1000,
            sim_lag_confirm_s=0.0,  # V3.12.9：本用例固定旧「超限即判」行为
        )
        link._handle_control(  # noqa: SLF001
            _control_frame(1, sim_ts=10.0, step_id=500)
        )
        clock.advance(0.05)
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            link.step(0.02, sim_time=10.02, step_id=501)
        caplog.clear()
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            control = link.step(0.02, sim_time=11.5, step_id=575)
        assert control is not None and control.stale is True
        assert link.status_override() == ("PAUSED", "edge_control_sim_stale")
        stale = _edge_messages(caplog, "EdgeLink 控制断流")
        assert len(stale) == 1
        assert "->sim_lag" in stale[0]
        assert "sim_lag_s=1.50" in stale[0]

    def test_resume_grace_attributed(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
        clock.advance(0.05)
        link.step(0.02, sim_time=10.02, step_id=501)
        clock.advance(5.0)  # 暂停 > max(1.0s, 10×步长)
        caplog.clear()
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            control = link.step(0.02, sim_time=10.04, step_id=502)
        # 行为不变：宽限期内仍零速 stale
        assert control is not None and control.stale is True
        stale = _edge_messages(caplog, "EdgeLink 控制断流")
        assert len(stale) == 1
        assert "->grace" in stale[0]

    def test_steady_state_logs_nothing(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_Ego())
        with caplog.at_level(logging.INFO, logger=_EDGE_LOGGER):
            link.step(0.02, sim_time=10.02, step_id=501)  # 首帧未到→waiting_first
            link._handle_control(_control_frame(1, sim_ts=10.0))  # noqa: SLF001
            for i in range(10):
                clock.advance(0.02)
                link.step(0.02, sim_time=10.04 + i * 0.02, step_id=502 + i)
        stale = _edge_messages(caplog, "EdgeLink 控制断流")
        recovered = _edge_messages(caplog, "EdgeLink 控制恢复")
        # 仅首帧 waiting_first 一次 + active 恢复一次，稳态不打
        assert len(stale) == 1
        assert "waiting_first" in stale[0]
        assert len(recovered) == 1


# ─── BuiltinScenario 逐 tick trace ───────────────────────────────────────────


_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-v3125-trace",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
    },
    "traffic_participants": [],
}


def _make_scenario(*, control_driver: Any = None) -> BuiltinScenario:
    config = SceneConfig(**_BASE_CONFIG)
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        control_driver=control_driver,
    )


def _ego(speed: float = 0.0, yaw: float = 0.0) -> MockVehicle:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=yaw)
    )
    return ego


def _attached(scenario: BuiltinScenario, ego: MockVehicle) -> BuiltinScenario:
    scenario._ego = ego  # noqa: SLF001
    scenario._ego_spawn = SpawnPoint(  # noqa: SLF001
        x=0.0, y=0.0, z=0.5, yaw_deg=0.0
    )
    return scenario


def _cmd(linear_x: float = 0.0, angular_z: float = 0.0, stale: bool = False) -> Any:
    return SimpleNamespace(
        linear_x=linear_x, angular_z=angular_z, stale=stale, fatal=False, reason=""
    )


class TestEdgeTraceEnv:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (None, 0),
            ("", 0),
            ("   ", 0),
            ("0", 0),
            ("-3", 0),
            ("abc", 0),
            ("10", 10),
            (" 25 ", 25),
        ],
    )
    def test_env_parsing(
        self, monkeypatch: pytest.MonkeyPatch, raw: Optional[str], expected: int
    ) -> None:
        if raw is None:
            monkeypatch.delenv("HUNTER_SIM_EDGE_TRACE", raising=False)
        else:
            monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", raw)
        assert _edge_trace_every() == expected

    def test_dotenv_fallback_used_when_env_absent(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Any,
    ) -> None:
        # .env 不会被 pydantic 注入 os.environ，需文件兜底才生效
        (tmp_path / ".env").write_text(
            "# comment\nHUNTER_SIM_EDGE_TRACE=25  # 5Hz 采样\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("HUNTER_SIM_EDGE_TRACE", raising=False)
        monkeypatch.setattr(builtin_scenario_module, "_DOTENV_TRACE_CACHE", None)
        assert _edge_trace_every() == 25

    def test_env_takes_precedence_over_dotenv(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Any,
    ) -> None:
        (tmp_path / ".env").write_text(
            "HUNTER_SIM_EDGE_TRACE=25\n", encoding="utf-8"
        )
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", "5")
        monkeypatch.setattr(builtin_scenario_module, "_DOTENV_TRACE_CACHE", None)
        assert _edge_trace_every() == 5

    def test_dotenv_absent_or_invalid_is_disabled(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Any,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("HUNTER_SIM_EDGE_TRACE", raising=False)
        monkeypatch.setattr(builtin_scenario_module, "_DOTENV_TRACE_CACHE", None)
        assert _edge_trace_every() == 0
        (tmp_path / ".env").write_text(
            "HUNTER_SIM_EDGE_TRACE=abc\n", encoding="utf-8"
        )
        monkeypatch.setattr(builtin_scenario_module, "_DOTENV_TRACE_CACHE", None)
        assert _edge_trace_every() == 0

    def test_trace_disabled_by_default(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.delenv("HUNTER_SIM_EDGE_TRACE", raising=False)
        ego = _ego()
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.5)), ego
        )
        with caplog.at_level(logging.WARNING):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert not _edge_messages(caplog, "edge_tick_trace")
        assert ego._control is not None and ego._control.throttle > 0.0  # noqa: SLF001


class TestEdgeTraceOutput:
    def test_trace_line_contains_all_diagnostic_groups(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", "1")
        ego = _ego()
        other = MockVehicle("vehicle.truck")
        other._transform = MockTransform(  # noqa: SLF001
            MockLocation(1.0, 0.0, 0.5)
        )
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.5)), ego
        )
        scenario._world = SimpleNamespace(get_actors=lambda: [ego, other])  # noqa: SLF001
        with caplog.at_level(logging.WARNING):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        lines = _edge_messages(caplog, "edge_tick_trace")
        assert len(lines) == 1
        line = lines[0]
        for token in (
            "edge_tick_trace #1",
            "stale=False",
            "ctl=(v=1.50",
            "tgt=(",
            "apd=(t=",
            "rb=(",
            "v_fwd=0.00",
            "pose=(x=0.00,y=0.00",
            "near_scene=",
            "near_world=",
        ):
            assert token in line
        # 未登记（不在 self._actors）的近距 Actor 也要点名；自车不得计入
        assert "vehicle.truck@1.0m" in line
        assert "vehicle.hunter_se@0.0m" not in line
        # 行为不变：控制照常下发
        assert ego._control is not None and ego._control.throttle > 0.0  # noqa: SLF001

    def test_trace_sampling_every_n_ticks(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", "2")
        ego = _ego()
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.0)), ego
        )
        with caplog.at_level(logging.WARNING):
            for _ in range(3):
                scenario._apply_edge_control(0.02)  # noqa: SLF001
        lines = _edge_messages(caplog, "edge_tick_trace")
        assert len(lines) == 1
        assert "edge_tick_trace #2" in lines[0]

    def test_readback_is_previous_tick_control_before_apply(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """rb 取本 tick apply 之前读回的控制：可暴露 TM autopilot 在 tick 内覆盖。"""
        monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", "1")
        ego = _ego()
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.5)), ego
        )
        with caplog.at_level(logging.WARNING):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
            # 模拟上一 tick 后车辆侧残留控制被 TM 覆盖为零油
            ego._control = SimpleNamespace(  # noqa: SLF001
                throttle=0.0, brake=0.0, steer=0.0, reverse=False
            )
            caplog.clear()
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        lines = _edge_messages(caplog, "edge_tick_trace")
        assert len(lines) == 1
        assert "rb=(t=0.00,b=0.00,s=0.00,rev=False)" in lines[0]

    def test_trace_degrades_on_read_errors(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", "1")

        class _BrokenEgo(MockVehicle):
            def get_control(self) -> Any:
                raise RuntimeError("readback failed")

        ego = _BrokenEgo("vehicle.hunter_se")
        ego._transform = MockTransform(  # noqa: SLF001
            MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=0.0)
        )
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(linear_x=1.5)), ego
        )

        def _boom() -> Any:
            raise RuntimeError("world actors failed")

        scenario._world = SimpleNamespace(get_actors=_boom)  # noqa: SLF001
        with caplog.at_level(logging.WARNING):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        lines = _edge_messages(caplog, "edge_tick_trace")
        assert len(lines) == 1
        assert "rb=(n/a)" in lines[0]
        assert "near_world=n/a" in lines[0]
        # 读取失败不影响控制下发
        assert ego._control is not None and ego._control.throttle > 0.0  # noqa: SLF001

    def test_stale_tick_traced_with_zero_hold(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("HUNTER_SIM_EDGE_TRACE", "1")
        ego = _ego(speed=2.0)
        scenario = _attached(
            _make_scenario(control_driver=lambda _dt: _cmd(stale=True)), ego
        )
        with caplog.at_level(logging.WARNING):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        lines = _edge_messages(caplog, "edge_tick_trace")
        assert len(lines) == 1
        assert "stale=True" in lines[0]
        # 行为不变：看门狗仍立即零油保持制动
        assert ego._control.throttle == pytest.approx(0.0)  # noqa: SLF001
        assert ego._control.brake > 0.0  # noqa: SLF001
