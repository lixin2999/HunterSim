"""V3.12.3 真 SIL 上行吞吐/积压全量修复专项单测。

覆盖（针对 V3.12.2 现场复测仍存在的问题）：
- EdgeLink 上行限频改按采集时刻 sim_ts（双轴隔离）：超频丢弃不推进基线、
  首帧放行、sim 停滞/回退退回墙钟轴；ego_state 限频丢弃计入 _rate_drops；
  frame_fps_map() 只读限频表（供采集端早筛）与 max_block_ms=250；
- BuiltinScenario 采集端早筛（sink + fps hook 才启用）：超频帧不拷贝不入队、
  不破坏无 sink 队列溢出语义，overview 编码忙/积压时整帧跳过；
- depth 分发在无 hub/recorder/sink 时不再 UnboundLocalError；
- _feed_edge_link 超龄 step_id 帧不上行（仍进 hub/录制/ROS）；
- 事件动作说明日志（expectation_baseline / deferred_to_*）按 event/action 去重；
- _warn_ego_speed_stuck 补 fwd/steer 且 autopilot 报运行态；
- 边控制路径物理卡滞诊断 ego_physical_stuck_edge / _recovered（仅诊断不改控）；
- 仿真时钟 elapsed 注入 SceneStateManager（/viz 进度与仿真同源，PAUSED 冻结）；
- Lidar 蓝图对齐 sensor_tick=1/rotation_frequency_hz。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from hunter_sim.cloud import edge_link as edge_link_module
from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.common.models import (
    EdgeLinkSettings,
    HunterSimSettings,
    KafkaSettings,
    SceneStatus,
    SensorType,
)
from hunter_sim.scene_runner.builtin_scenario import BuiltinScenario
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig, SpawnPoint
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from hunter_sim.sensor_sim.frame_hub import (
    STREAM_DEPTH,
    STREAM_LIDAR,
    STREAM_OVERVIEW,
    STREAM_RGB,
    FrameHub,
)
from hunter_sim.sensor_sim.sensor_factory import (
    LidarConfig,
    SensorBlueprintFactory,
)
from tests.mocks.carla_mocks import (
    MockLocation,
    MockRotation,
    MockTransform,
    MockVector3D,
    MockVehicle,
)

_EPOCH_BASE = 1_760_000_000.0


# ─── 桩件 ────────────────────────────────────────────────────────────────────


class _Clock:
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


def _make_ego() -> SimpleNamespace:
    return SimpleNamespace(
        get_transform=lambda: SimpleNamespace(
            location=SimpleNamespace(x=0.0, y=0.0, z=0.0),
            rotation=SimpleNamespace(pitch=0.0, yaw=0.0, roll=0.0),
        ),
        get_velocity=lambda: SimpleNamespace(x=1.0, y=0.0, z=0.0),
        get_angular_velocity=lambda: SimpleNamespace(x=0.0, y=0.0, z=0.0),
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
        HunterSimSettings(
            env="dev",
            kafka=KafkaSettings(
                bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT"
            ),
            edge_link=EdgeLinkSettings(enabled=True, **edge_overrides),
        ),
        sim_id="sim-v3123",
        runner_provider=lambda: runner,
        scene_id="scene-v3123",
        map_id="Town06",
        producer_factory=lambda: prod,
        consumer_factory=lambda _topics: SimpleNamespace(poll=lambda _timeout: {}),
    )
    link._producer = prod  # noqa: SLF001  桩件注入，跳过 start() 线程
    return link, prod


class _Sink:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float, bytes, dict[str, Any]]] = []

    def __call__(
        self,
        stream: str,
        sim_ts: float,
        wall_ts_ns: int,
        payload: bytes,
        meta: Optional[dict[str, Any]] = None,
    ) -> bool:
        self.calls.append((stream, sim_ts, payload, dict(meta or {})))
        return True


_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-v3123",
    "map_id": "Town06",
    "duration_seconds": 60.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": True,
        "initial_speed_ms": 1.2,
    },
    "traffic_participants": [],
}


def _make_scenario(
    overrides: Optional[dict[str, Any]] = None,
    *,
    control_driver: Any = None,
    edge_link_sink: Any = None,
    edge_link_fps: Any = None,
    frame_hub: Any = None,
) -> BuiltinScenario:
    config = SceneConfig(**{**_BASE_CONFIG, **(overrides or {})})
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        frame_hub=frame_hub,
        control_driver=control_driver,
        edge_link_sink=edge_link_sink,
        edge_link_fps=edge_link_fps,
    )


def _ego(speed: float = 0.0) -> MockVehicle:
    ego = MockVehicle("vehicle.hunter_se")
    ego._velocity = MockVector3D(speed, 0.0, 0.0)  # noqa: SLF001
    ego._transform = MockTransform(  # noqa: SLF001
        MockLocation(0.0, 0.0, 0.5), MockRotation(yaw=0.0)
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


def _image_data(width: int = 4, height: int = 2, ts: float = 100.0) -> Any:
    return SimpleNamespace(
        data=bytes(width * height * 4), width=width, height=height, timestamp=ts
    )


def _lidar_data(points: int = 3, ts: float = 100.0) -> Any:
    return SimpleNamespace(data=bytes(points * 16), timestamp=ts)


# ─── EdgeLink 采集时刻 sim_ts 限频 ───────────────────────────────────────────


class TestSimTsRateLimit:
    def test_over_rate_dropped_without_advancing_sim_baseline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """超频丢弃不推进 sim 基线：下一帧相对上次接受帧重新达标即放行。

        墙钟完全不动，验证判定走的是采集时刻 sim_ts 轴而非处理时刻墙钟轴。
        """
        clock = _Clock()
        # V3.12.8 默认 rgb 5Hz 保守档；本用例验证 10Hz 超频判定语义，显式指定 10Hz
        link, prod = _make_link(clock, monkeypatch, rgb_fps=10.0)
        assert link.publish_sensor("rgb", 0.0, 0, b"a") is True
        assert link.publish_sensor("rgb", 0.02, 0, b"b") is False
        assert link.publish_sensor("rgb", 0.05, 0, b"c") is False
        assert link.publish_sensor("rgb", 0.10, 0, b"d") is True
        stats = link.stats
        assert stats["sensor_rate_dropped"]["rgb"] == 2
        assert stats["sensor_sent"]["rgb"] == 2
        assert len(prod.sent) == 2

    def test_first_frame_with_nonzero_sim_ts_allowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """首帧不可拿 sim_ts 与 0.0 比（0.02 相对 10Hz 会被误判超限）。"""
        link, _prod = _make_link(_Clock(), monkeypatch)
        assert link.publish_sensor("lidar", 0.02, 0, b"abc") is True
        assert link.stats["sensor_rate_dropped"].get("lidar", 0) == 0

    def test_sim_ts_stagnation_falls_back_to_wall_clock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """sim 停滞（同 sim_ts）时退回墙钟轴，防止同一仿真时刻被反复上行。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch)
        assert link.publish_sensor("rgb", 0.0, 0, b"a") is True
        assert link.publish_sensor("rgb", 0.0, 0, b"b") is False  # 墙钟未动
        clock.advance(0.2)
        assert link.publish_sensor("rgb", 0.0, 0, b"c") is True

    def test_sim_ts_rollback_falls_back_to_wall_clock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _Clock()
        # V3.12.8 默认 imu 30Hz；本用例按 50Hz 步长验证回退语义，显式指定 50Hz
        link, _prod = _make_link(clock, monkeypatch, imu_fps=50.0)
        assert link.publish_sensor("imu", 5.0, 0, b"a") is True
        assert link.publish_sensor("imu", 4.0, 0, b"b") is False  # 回退且墙钟未过 20ms
        clock.advance(0.03)
        assert link.publish_sensor("imu", 4.0, 0, b"c") is True

    def test_unknown_stream_sim_axis_unlimited(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        link, _prod = _make_link(_Clock(), monkeypatch)
        assert link.publish_sensor("custom", 0.0, 0, b"a") is True
        assert link.publish_sensor("custom", 0.0, 0, b"b") is True

    def test_ego_state_rate_drops_counted_with_sim_cadence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """20Hz ego_state 按 sim 时钟 cadence：0.02s 步长下每 3 tick 放行 1 帧。"""
        clock = _Clock()
        link, _prod = _make_link(clock, monkeypatch, ego=_make_ego())
        for index, sim_time in enumerate((0.02, 0.04, 0.06, 0.08)):
            link.step(0.02, sim_time=sim_time, step_id=index + 1)
        stats = link.stats
        assert stats["sensor_sent"].get("ego_state", 0) == 2
        assert stats["sensor_rate_dropped"].get("ego_state", 0) == 2

    def test_frame_fps_map_defaults_and_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        link, _prod = _make_link(_Clock(), monkeypatch)
        fps = link.frame_fps_map()
        assert set(fps) == {"rgb", "depth", "lidar", "imu", "ego_state"}
        # V3.12.8 带宽保守档默认：rgb/lidar 5Hz、imu 30Hz、ego_state 20Hz
        # （depth 默认 2Hz 可能被本地 .env EDGE_LINK_DEPTH_FPS 覆盖，仅验显式覆盖）
        assert fps["rgb"] == pytest.approx(5.0)
        assert fps["lidar"] == pytest.approx(5.0)
        assert fps["imu"] == pytest.approx(30.0)
        assert fps["ego_state"] == pytest.approx(20.0)
        link2, _prod2 = _make_link(
            _Clock(), monkeypatch, rgb_fps=8.0, imu_fps=40.0, depth_fps=2.0
        )
        fps2 = link2.frame_fps_map()
        assert fps2["rgb"] == pytest.approx(8.0)
        assert fps2["imu"] == pytest.approx(40.0)
        assert fps2["depth"] == pytest.approx(2.0)

    def test_producer_max_block_ms_reduced(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _StubProducer:
            def __init__(self, **kwargs: Any) -> None:
                captured.update(kwargs)

        monkeypatch.setattr("kafka.KafkaProducer", _StubProducer)
        link, _prod = _make_link(_Clock(), monkeypatch)
        link._build_producer()  # noqa: SLF001
        assert captured["max_block_ms"] == 250


# ─── BuiltinScenario 采集端早筛 / overview 忙丢 / depth 兜底 / 超龄跳过 ──────


class TestSensorGate:
    def test_over_rate_frame_dropped_before_copy_and_enqueue(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sink = _Sink()
        scenario = _make_scenario(
            edge_link_sink=sink, edge_link_fps=lambda: {"rgb": 10.0}
        )
        monkeypatch.setattr(scenario, "_ensure_frame_worker", lambda: None)

        scenario._on_sensor_data(STREAM_RGB, _image_data(ts=1.0))  # noqa: SLF001
        assert scenario._frame_drops.get(STREAM_RGB, 0) == 0  # noqa: SLF001
        assert scenario._frame_queue.qsize() == 1  # noqa: SLF001

        scenario._on_sensor_data(STREAM_RGB, _image_data(ts=1.01))  # noqa: SLF001
        assert scenario._frame_drops[STREAM_RGB] == 1  # noqa: SLF001
        assert scenario._frame_queue.qsize() == 1  # noqa: SLF001

        scenario._on_sensor_data(STREAM_RGB, _image_data(ts=1.10))  # noqa: SLF001
        assert scenario._frame_queue.qsize() == 2  # noqa: SLF001

        scenario._on_sensor_data(STREAM_RGB, _image_data(ts=1.15))  # noqa: SLF001
        assert scenario._frame_drops[STREAM_RGB] == 2  # noqa: SLF001
        assert scenario._frame_queue.qsize() == 2  # noqa: SLF001

    def test_stalled_timestamp_passes_gate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scenario = _make_scenario(
            edge_link_sink=_Sink(), edge_link_fps=lambda: {"rgb": 10.0}
        )
        monkeypatch.setattr(scenario, "_ensure_frame_worker", lambda: None)
        scenario._on_sensor_data(STREAM_RGB, _image_data(ts=2.0))  # noqa: SLF001
        scenario._on_sensor_data(STREAM_RGB, _image_data(ts=2.0))  # noqa: SLF001
        assert scenario._frame_drops.get(STREAM_RGB, 0) == 0  # noqa: SLF001
        assert scenario._frame_queue.qsize() == 2  # noqa: SLF001

    def test_gate_disabled_without_fps_hook_or_sink(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 带 sink 但无 fps hook（旧调用/单测桩）：不筛
        only_sink = _make_scenario(edge_link_sink=_Sink())
        monkeypatch.setattr(only_sink, "_ensure_frame_worker", lambda: None)
        only_sink._on_sensor_data(STREAM_RGB, _image_data(ts=1.0))  # noqa: SLF001
        only_sink._on_sensor_data(STREAM_RGB, _image_data(ts=1.01))  # noqa: SLF001
        assert only_sink._frame_drops.get(STREAM_RGB, 0) == 0  # noqa: SLF001
        assert only_sink._frame_queue.qsize() == 2  # noqa: SLF001

        # 有 fps hook 但无 sink（纯录制/回传路径）：不筛
        only_fps = _make_scenario(edge_link_fps=lambda: {"rgb": 10.0})
        monkeypatch.setattr(only_fps, "_ensure_frame_worker", lambda: None)
        only_fps._on_sensor_data(STREAM_RGB, _image_data(ts=1.0))  # noqa: SLF001
        only_fps._on_sensor_data(STREAM_RGB, _image_data(ts=1.01))  # noqa: SLF001
        assert only_fps._frame_drops.get(STREAM_RGB, 0) == 0  # noqa: SLF001
        assert only_fps._frame_queue.qsize() == 2  # noqa: SLF001

    def test_fps_hook_cached_across_frames(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[int] = []

        def _provider() -> dict[str, float]:
            calls.append(1)
            return {"rgb": 10.0}

        scenario = _make_scenario(
            edge_link_sink=_Sink(), edge_link_fps=_provider
        )
        monkeypatch.setattr(scenario, "_ensure_frame_worker", lambda: None)
        for ts in (1.0, 1.1, 1.2):
            scenario._on_sensor_data(STREAM_RGB, _image_data(ts=ts))  # noqa: SLF001
        assert len(calls) == 1

    def test_overview_skipped_while_encoding_or_queued(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        scenario = _make_scenario()
        monkeypatch.setattr(scenario, "_ensure_overview_worker", lambda: None)
        scenario._overview_encoding = True  # noqa: SLF001
        scenario._on_sensor_data(STREAM_OVERVIEW, _image_data(ts=1.0))  # noqa: SLF001
        assert scenario._frame_drops[STREAM_OVERVIEW] == 1  # noqa: SLF001
        assert scenario._overview_queue.empty()  # noqa: SLF001

        scenario._overview_encoding = False  # noqa: SLF001
        scenario._on_sensor_data(STREAM_OVERVIEW, _image_data(ts=1.1))  # noqa: SLF001
        assert scenario._overview_queue.qsize() == 1  # noqa: SLF001
        # 队列已有待编帧：再来整帧跳过（不做拷贝、不排队）
        scenario._on_sensor_data(STREAM_OVERVIEW, _image_data(ts=1.2))  # noqa: SLF001
        assert scenario._frame_drops[STREAM_OVERVIEW] == 2  # noqa: SLF001
        assert scenario._overview_queue.qsize() == 1  # noqa: SLF001

    def test_depth_dispatch_without_exits_is_safe(self) -> None:
        """无 hub/recorder/sink 时 meters 未初始化会抛 UnboundLocalError。"""
        scenario = _make_scenario()
        scenario._dispatch_sensor_data(STREAM_DEPTH, _image_data())  # noqa: SLF001

    def test_depth_dispatch_with_sink_only_still_feeds(self) -> None:
        sink = _Sink()
        scenario = _make_scenario(edge_link_sink=sink)
        scenario._dispatch_sensor_data(STREAM_DEPTH, _image_data())  # noqa: SLF001
        assert len(sink.calls) == 1
        assert sink.calls[0][3]["encoding"] == "32FC1"

    def test_stale_step_frame_not_fed_upstream(self) -> None:
        sink = _Sink()
        hub = FrameHub()
        scenario = _make_scenario(edge_link_sink=sink, frame_hub=hub)
        scenario._step_id = 100  # noqa: SLF001
        # 100 - 5 = 95：step_id=90 超龄 → 不上行，但 hub 仍收到
        scenario._dispatch_sensor_data(  # noqa: SLF001
            STREAM_LIDAR, _lidar_data(points=2), step_id=90
        )
        assert sink.calls == []
        assert hub.latest(STREAM_LIDAR) is not None
        # 差值恰在容忍窗口内 → 上行
        scenario._dispatch_sensor_data(  # noqa: SLF001
            STREAM_LIDAR, _lidar_data(points=2), step_id=95
        )
        assert len(sink.calls) == 1
        assert sink.calls[0][3]["step_id"] == 95


# ─── 事件动作日志去重 / 卡滞诊断 ─────────────────────────────────────────────


class TestDiagnosticsNoise:
    def test_deferred_log_printed_once_per_event(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        scenario._ego = _ego()  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        fired = SimpleNamespace(
            event_id="ev-1", action_type="brake", action_parameters={}
        )
        with caplog.at_level(logging.INFO):
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001
        assert caplog.text.count("scene_event_action deferred_to_edge_control") == 1

    def test_expectation_baseline_log_printed_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        scenario = _make_scenario(
            {"action_semantics": "expectation_only"},
            control_driver=lambda _dt: 0,
        )
        scenario._ego = _ego()  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        fired = SimpleNamespace(
            event_id="ev-2", action_type="brake", action_parameters={}
        )
        with caplog.at_level(logging.INFO):
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001
            scenario._apply_scene_event_actions([fired])  # noqa: SLF001
        assert caplog.text.count("scene_event_action expectation_baseline") == 1

    def test_stuck_warning_reports_fwd_steer_and_runtime_autopilot(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: 0)
        ego = _ego(0.0)
        ego.get_autopilot = lambda: False  # type: ignore[attr-defined]
        scenario._ego = ego  # noqa: SLF001
        scenario._ego_deterministic = False  # noqa: SLF001
        scenario._elapsed = 20.0  # noqa: SLF001
        scenario._slow_since_s = 1.0  # noqa: SLF001
        scenario._edge_last_linear_x = 1.2  # noqa: SLF001
        scenario._ego_ctrl_steer = -1.0  # noqa: SLF001
        scenario._edge_watchdog_stale = False  # noqa: SLF001
        with caplog.at_level(logging.WARNING):
            scenario._warn_ego_speed_stuck()  # noqa: SLF001
        assert "ego_speed_stuck: desired=1.2 m/s" in caplog.text
        assert "fwd=0.00 m/s" in caplog.text
        assert "steer=-1.00" in caplog.text
        # 运行态 autopilot（False），不是场景配置值（initial autopilot=True）
        assert "autopilot=False" in caplog.text

    def test_edge_physical_stuck_diagnostic_latch_and_recover(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        scenario = _make_scenario(control_driver=lambda _dt: _cmd(linear_x=2.0))
        _attached(scenario, _ego(0.0))
        scenario._elapsed = 10.0  # noqa: SLF001
        scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert scenario._ego_phys_stuck_since_s == pytest.approx(10.0)  # noqa: SLF001

        scenario._elapsed = 14.0  # noqa: SLF001
        with caplog.at_level(logging.WARNING):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert "ego_physical_stuck_edge:" in caplog.text
        assert scenario._ego_phys_stuck_warned is True  # noqa: SLF001

        scenario._ego = _ego(0.5)  # noqa: SLF001
        scenario._elapsed = 15.0  # noqa: SLF001
        with caplog.at_level(logging.INFO):
            scenario._apply_edge_control(0.02)  # noqa: SLF001
        assert "ego_physical_stuck_edge_recovered" in caplog.text
        assert scenario._ego_phys_stuck_warned is False  # noqa: SLF001
        assert scenario._ego_phys_stuck_since_s == 0.0  # noqa: SLF001


# ─── 仿真时钟 elapsed 注入 ───────────────────────────────────────────────────


class TestSimElapsedStateManager:
    def _running(self) -> SceneStateManager:
        mgr = SceneStateManager("scene-v3123")
        mgr.set_duration(100.0)
        mgr.transition_to(SceneStatus.LOADING)
        mgr.transition_to(SceneStatus.READY)
        mgr.transition_to(SceneStatus.RUNNING)
        return mgr

    def test_sim_elapsed_drives_elapsed_and_progress(self) -> None:
        mgr = self._running()
        mgr.set_sim_elapsed(12.5)
        snap = mgr.get_snapshot()
        assert snap.elapsed_seconds == pytest.approx(12.5)
        assert snap.progress == pytest.approx(0.125)

    def test_paused_and_terminal_do_not_update(self) -> None:
        mgr = self._running()
        mgr.set_sim_elapsed(12.5)
        mgr.transition_to(SceneStatus.PAUSED)
        mgr.set_sim_elapsed(99.0)
        assert mgr.get_snapshot().elapsed_seconds == pytest.approx(12.5)
        mgr.transition_to(SceneStatus.RUNNING)
        # 暂停恢复保留仿真 elapsed（不清零）
        assert mgr.get_snapshot().elapsed_seconds == pytest.approx(12.5)
        mgr.set_sim_elapsed(20.0)
        mgr.transition_to(SceneStatus.COMPLETED)
        mgr.set_sim_elapsed(50.0)
        assert mgr.get_snapshot().elapsed_seconds == pytest.approx(20.0)

    def test_non_running_injection_ignored(self) -> None:
        mgr = SceneStateManager("scene-v3123")
        mgr.set_duration(100.0)
        mgr.set_sim_elapsed(5.0)
        assert mgr.get_snapshot().elapsed_seconds == 0.0


# ─── Lidar 蓝图 sensor_tick ──────────────────────────────────────────────────


class _StubBP:
    def __init__(self, type_id: str) -> None:
        self.id = type_id
        self.attributes: dict[str, str] = {}

    def set_attribute(self, key: str, value: str) -> None:
        self.attributes[key] = value


class _StubLib:
    def find(self, type_id: str) -> Optional[_StubBP]:
        return _StubBP(type_id)


def test_lidar_blueprint_sensor_tick_matches_rotation_frequency() -> None:
    factory = SensorBlueprintFactory(_StubLib())
    bp = factory.create(SensorType.LIDAR, LidarConfig(rotation_frequency_hz=10.0))
    assert bp.attributes["rotation_frequency"] == "10.0"
    assert bp.attributes["sensor_tick"] == str(1.0 / 10.0)
