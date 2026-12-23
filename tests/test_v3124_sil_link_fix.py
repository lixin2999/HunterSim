"""V3.12.4 真 SIL 闭环修复专项单测。

覆盖：
- EdgeLinkRuntime.set_waypoints / boot 帧 meta.waypoints（过滤非法/截断 32）；
- BuiltinScenario 沿 ego 出生车道链生成 SIL 航点（跳过近点/短间距、朝向异常放弃）；
- _publish_sil_waypoints 登记到 sink，sink 异常不阻断场景；
- SceneRunnerService 透传 edge_link_waypoints_sink 到 BuiltinScenario；
- _cap_bundle_to_edge_fps 按 min(profile, edge_fps) 收缩蓝图出帧率（不改原 bundle）；
- _reapply_post_spawn_controls_once 在 SIL 下首 tick 后固化 set_autopilot(False)；
- _attach_overview_camera 在 SIL 下把环视帧率上限压到 _SIL_OVERVIEW_MAX_FPS；
- _run_loop_body 超时改仿真时钟主判据（低 RTF 不误杀）+ 墙钟硬上限兜底。
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import MagicMock, patch

import pytest

from hunter_sim.cloud.edge_link import EdgeLinkRuntime
from hunter_sim.common.models import (
    EdgeLinkSettings,
    HunterSimSettings,
    KafkaSettings,
    SceneStatus,
)
from hunter_sim.scene_runner import builtin_scenario as builtin_module
from hunter_sim.scene_runner import scene_runner_service as service_module
from hunter_sim.scene_runner.builtin_scenario import (
    _SIL_OVERVIEW_MAX_FPS,
    BuiltinScenario,
)
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import (
    EgoVehicleConfig,
    SceneConfig,
    SpawnPoint,
)
from hunter_sim.scene_runner.scene_runner_service import SceneRunnerService
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from hunter_sim.sensor_sim.sensor_factory import (
    DepthCameraConfig,
    IMUConfig,
    LidarConfig,
    RGBCameraConfig,
    SensorConfigBundle,
)
from tests.mocks.carla_mocks import MockLocation, MockTransform


# ─── 桩件 ────────────────────────────────────────────────────────────────────


def _make_scenario(
    *,
    sink: Optional[Any] = None,
    control_driver: Optional[Any] = None,
    edge_link_sink: Optional[Any] = None,
    edge_link_fps: Optional[Any] = None,
) -> BuiltinScenario:
    config = SceneConfig(
        scene_id="scene-v3124",
        map_id="Town06",
        duration_seconds=60.0,
        ego_vehicle=EgoVehicleConfig(
            spawn_point=SpawnPoint(x=100.0, y=50.0, z=0.5, yaw_deg=0.0),
            autopilot=True,
            initial_speed_ms=1.2,
        ),
    )
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        control_driver=control_driver,
        edge_link_sink=edge_link_sink,
        edge_link_fps=edge_link_fps,
        edge_link_waypoints_sink=sink,
    )


class _FakeWp:
    def __init__(self, x: float, y: float, yaw_deg: float) -> None:
        self.transform = SimpleNamespace(
            location=SimpleNamespace(x=x, y=y, z=0.5),
            rotation=SimpleNamespace(yaw=yaw_deg, pitch=0.0, roll=0.0),
        )
        self._nxt: list["_FakeWp"] = []

    def next(self, _step: float) -> list["_FakeWp"]:
        return self._nxt


def _lane_world(spawn: SpawnPoint, coords: list[tuple[float, float]], yaw_deg: float) -> Any:
    """构造一条沿车道链的假世界：get_waypoint(出生点) 返回链头。"""
    root = _FakeWp(spawn.x, spawn.y, yaw_deg)
    chain = [root] + [_FakeWp(x, y, yaw_deg) for x, y in coords]
    for cur, nxt in zip(chain, chain[1:]):
        cur._nxt = [nxt]

    class _Map:
        def get_waypoint(self, _location: Any, **_kwargs: Any) -> _FakeWp:
            return root

    return SimpleNamespace(get_map=lambda: _Map())


# ─── EdgeLink boot 帧 waypoints ─────────────────────────────────────────────


def _make_link() -> EdgeLinkRuntime:
    ego = SimpleNamespace(
        get_transform=lambda: SimpleNamespace(
            location=SimpleNamespace(x=100.0, y=50.0, z=0.5),
            rotation=SimpleNamespace(pitch=0.0, yaw=0.0, roll=0.0),
        ),
        get_velocity=lambda: SimpleNamespace(x=0.0, y=0.0, z=0.0),
        get_angular_velocity=lambda: SimpleNamespace(x=0.0, y=0.0, z=0.0),
    )
    runner = SimpleNamespace(ego_vehicle=ego)
    prod = SimpleNamespace(send=lambda *a, **k: None, flush=lambda: None, close=lambda: None)
    link = EdgeLinkRuntime(
        HunterSimSettings(
            env="dev",
            kafka=KafkaSettings(
                bootstrap_servers="localhost:9092", security_protocol="PLAINTEXT"
            ),
            edge_link=EdgeLinkSettings(enabled=True),
        ),
        sim_id="sim-v3124",
        runner_provider=lambda: runner,
        scene_id="scene-v3124",
        map_id="Town06",
        producer_factory=lambda: prod,
        consumer_factory=lambda _topics: SimpleNamespace(poll=lambda _timeout: {}),
    )
    link._producer = prod  # noqa: SLF001  桩件注入，跳过 start() 线程
    return link


def test_set_waypoints_filters_and_truncates() -> None:
    link = _make_link()
    assert link.set_waypoints("bad") == 0
    accepted = link.set_waypoints(
        [
            {"x": 120.0, "y": 50.0, "z": 0.3, "yaw": 0.0},
            "not-a-dict",
            {"x": float("nan"), "y": 1.0, "yaw": 0.0},
            {"x": 140.0, "y": 50.0},  # 缺 yaw
        ]
    )
    assert accepted == 1
    meta = link._build_session_envelope_locked("boot")["meta"]  # noqa: SLF001
    assert meta["waypoints"] == [{"x": 120.0, "y": 50.0, "z": 0.3, "yaw": 0.0}]
    assert link.stats["waypoints"] == 1

    many = [{"x": float(i * 20), "y": 50.0, "yaw": 0.0} for i in range(40)]
    assert link.set_waypoints(many) == 32
    assert len(link._build_session_envelope_locked("boot")["meta"]["waypoints"]) == 32  # noqa: SLF001
    # stop 帧不带航点
    assert "waypoints" not in link._build_session_envelope_locked("stop")["meta"]  # noqa: SLF001


def test_boot_envelope_omits_waypoints_when_unset() -> None:
    link = _make_link()
    meta = link._build_session_envelope_locked("boot")["meta"]  # noqa: SLF001
    assert "waypoints" not in meta
    assert link.stats["waypoints"] == 0


# ─── 车道链航点生成 ─────────────────────────────────────────────────────────


def test_generate_lane_waypoints_skips_near_and_short_gaps() -> None:
    scenario = _make_scenario(sink=lambda _w: 0)
    spawn = SpawnPoint(x=100.0, y=50.0, z=0.5, yaw_deg=0.0)
    scenario._ego_spawn = spawn  # noqa: SLF001
    # 第一点距出生 0.1m（≤0.30 跳过）；随后 1.0m 首点（<MIN_GAP 跳过）；再 103m 接受；
    # 121m；121.5m（<2 跳过）；141m
    world = _lane_world(
        spawn,
        [(100.1, 50.0), (101.0, 50.0), (103.0, 50.0), (121.0, 50.0), (121.5, 50.0), (141.0, 50.0)],
        yaw_deg=90.0,
    )
    points = scenario._generate_lane_waypoints(world)  # noqa: SLF001
    assert [p["x"] for p in points] == [103.0, 121.0, 141.0]
    assert points[0]["yaw"] == pytest.approx(1.5708, abs=1e-4)
    assert all(
        abs(points[i]["x"] - points[i - 1]["x"]) >= 2.0 for i in range(1, len(points))
    )


def test_generate_lane_waypoints_aborts_on_heading_mismatch() -> None:
    scenario = _make_scenario(sink=lambda _w: 0)
    spawn = SpawnPoint(x=100.0, y=50.0, z=0.5, yaw_deg=0.0)
    scenario._ego_spawn = spawn  # noqa: SLF001
    world = _lane_world(spawn, [(120.0, 50.0), (140.0, 50.0)], yaw_deg=170.0)
    assert scenario._generate_lane_waypoints(world) == []  # noqa: SLF001


def test_generate_lane_waypoints_without_map_returns_empty() -> None:
    scenario = _make_scenario(sink=lambda _w: 0)
    scenario._ego_spawn = SpawnPoint(x=100.0, y=50.0, z=0.5, yaw_deg=0.0)  # noqa: SLF001
    assert scenario._generate_lane_waypoints(SimpleNamespace()) == []  # noqa: SLF001
    scenario._ego_spawn = None  # noqa: SLF001
    assert scenario._generate_lane_waypoints(SimpleNamespace()) == []  # noqa: SLF001


def test_publish_sil_waypoints_registers_and_tolerates_sink_error() -> None:
    recorded: list[list[dict[str, float]]] = []
    scenario = _make_scenario(sink=lambda wps: recorded.append(wps) or len(wps))
    spawn = SpawnPoint(x=100.0, y=50.0, z=0.5, yaw_deg=0.0)
    scenario._ego_spawn = spawn  # noqa: SLF001
    world = _lane_world(spawn, [(120.0, 50.0), (140.0, 50.0)], yaw_deg=0.0)
    scenario._publish_sil_waypoints(world)  # noqa: SLF001
    assert len(recorded) == 1 and len(recorded[0]) == 2
    assert scenario._sil_waypoints == recorded[0]  # noqa: SLF001

    def _boom(_wps: Any) -> Any:
        raise RuntimeError("sink down")

    broken = _make_scenario(sink=_boom)
    broken._ego_spawn = spawn  # noqa: SLF001
    broken._publish_sil_waypoints(world)  # 不抛异常  # noqa: SLF001
    assert len(broken._sil_waypoints) == 2  # noqa: SLF001

    no_sink = _make_scenario()
    no_sink._ego_spawn = spawn  # noqa: SLF001
    no_sink._publish_sil_waypoints(world)  # noqa: SLF001
    assert no_sink._sil_waypoints == []  # noqa: SLF001


def test_scene_runner_passes_waypoints_sink_to_scenario() -> None:
    sink = lambda _wps: 0  # noqa: E731
    runner = SceneRunnerService(
        world=SimpleNamespace(),
        sim_data_producer=None,
        sim_id="sim-v3124",
        vehicle_id="veh-v3124",
        scene_id="scene-v3124",
        engine_key="127.0.0.1:2190",
        edge_link_waypoints_sink=sink,
    )
    config = SceneConfig(
        scene_id="scene-v3124",
        ego_vehicle=EgoVehicleConfig(spawn_point=SpawnPoint(x=0.0, y=0.0)),
        duration_seconds=30.0,
        timeout_seconds=60.0,
    )
    with (
        patch.object(runner, "_apply_scene_weather"),
        patch.object(runner, "_cleanup"),
        patch.object(runner, "_ensure_sync_mode"),
        patch.object(runner, "_get_actor_count", return_value=0),
        patch("hunter_sim.scene_runner.scene_runner_service.BuiltinScenario") as mock_scenario,
    ):
        mock_scenario.return_value.setup = MagicMock()
        runner.load_scene(config)
    assert mock_scenario.call_args.kwargs["edge_link_waypoints_sink"] is sink


# ─── RTF 降载 ────────────────────────────────────────────────────────────────


def _bundle() -> SensorConfigBundle:
    return SensorConfigBundle(
        profile_name="hunter_se_full",
        lidar=LidarConfig(rotation_frequency_hz=10.0),
        rgb_camera=RGBCameraConfig(fps=30.0),
        depth_camera=DepthCameraConfig(fps=30.0),
        imu=IMUConfig(frequency_hz=100.0),
    )


def test_cap_bundle_to_edge_fps_shrinks_without_mutating() -> None:
    original = _bundle()
    scenario = _make_scenario(
        edge_link_fps=lambda: {"rgb": 10.0, "depth": 1.0, "lidar": 5.0, "imu": 50.0}
    )
    capped = scenario._cap_bundle_to_edge_fps(original)  # noqa: SLF001
    assert capped.rgb_camera is not None and capped.rgb_camera.fps == 10.0
    assert capped.depth_camera is not None and capped.depth_camera.fps == 1.0
    assert capped.lidar is not None and capped.lidar.rotation_frequency_hz == 5.0
    assert capped.imu is not None and capped.imu.frequency_hz == 50.0
    # 原 bundle 不被就地修改
    assert original.rgb_camera is not None and original.rgb_camera.fps == 30.0


def test_cap_bundle_never_raises_above_profile() -> None:
    scenario = _make_scenario(
        edge_link_fps=lambda: {"rgb": 60.0, "depth": 60.0, "lidar": 30.0, "imu": 200.0}
    )
    bundle = _bundle()
    assert scenario._cap_bundle_to_edge_fps(bundle) is bundle  # noqa: SLF001
    no_hook = _make_scenario()
    assert no_hook._cap_bundle_to_edge_fps(bundle) is bundle  # noqa: SLF001


# ─── 诊断与控制模式修正 ──────────────────────────────────────────────────────


def test_reapply_post_spawn_controls_disables_autopilot_in_sil() -> None:
    calls: list[Any] = []

    class _Ego:
        def set_autopilot(self, *args: Any) -> None:
            calls.append(args)

    scenario = _make_scenario(control_driver=lambda _dt: None)
    scenario._ego = _Ego()  # noqa: SLF001
    scenario._post_tick_done = False  # noqa: SLF001
    scenario._reapply_post_spawn_controls_once()  # noqa: SLF001
    scenario._reapply_post_spawn_controls_once()  # 只执行一次（幂等）
    assert calls == [(False,)]


def test_overview_fps_capped_for_sil(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[Any] = []

    class _Factory:
        def __init__(self, _library: Any) -> None:
            pass

        def create(self, _sensor_type: Any, camera_config: Any) -> Any:
            captured.append(camera_config)
            return SimpleNamespace()

    monkeypatch.setattr(
        builtin_module,
        "load_overview_camera_config",
        lambda: {"enabled": True, "fps": 10.0, "width": 1920, "height": 1080},
    )
    monkeypatch.setattr(builtin_module, "SensorBlueprintFactory", _Factory)
    mount_manager = SimpleNamespace(
        attach_sensor=lambda *a, **k: SimpleNamespace(listen=lambda _cb: None)
    )

    sil = _make_scenario(edge_link_sink=lambda *a, **k: True)
    sil._attach_overview_camera(SimpleNamespace(), SimpleNamespace(), mount_manager)  # noqa: SLF001
    assert captured[-1].fps == _SIL_OVERVIEW_MAX_FPS

    non_sil = _make_scenario()
    non_sil._attach_overview_camera(  # noqa: SLF001
        SimpleNamespace(), SimpleNamespace(), mount_manager
    )
    assert captured[-1].fps == 10.0


# ─── 场景超时：仿真时钟主判据 + 墙钟兜底 ─────────────────────────────────────


class _TickWorld:
    def __init__(self) -> None:
        self.ticks = 0

    def tick(self) -> None:
        self.ticks += 1


def _loop_runner(timeout_seconds: float, engine_key: str) -> tuple[SceneRunnerService, _TickWorld, MagicMock]:
    world = _TickWorld()
    runner = SceneRunnerService(
        world=world,
        sim_data_producer=None,
        sim_id="sim-v3124",
        vehicle_id="veh-v3124",
        scene_id="scene-v3124",
        engine_key=engine_key,
    )
    runner._config = SceneConfig(  # noqa: SLF001
        scene_id="scene-v3124",
        ego_vehicle=EgoVehicleConfig(spawn_point=SpawnPoint(x=0.0, y=0.0)),
        duration_seconds=30.0,
        timeout_seconds=timeout_seconds,
    )
    state_mgr = MagicMock()
    state_mgr.status = SceneStatus.RUNNING
    runner._state_mgr = state_mgr  # noqa: SLF001
    runner._get_ego_state = lambda *_a, **_k: {}  # type: ignore[method-assign]  # noqa: SLF001
    runner._refresh_actor_states = lambda: None  # type: ignore[assignment]  # noqa: SLF001
    runner._refresh_actor_count = lambda: None  # type: ignore[assignment]  # noqa: SLF001
    return runner, world, state_mgr


def test_loop_timeout_uses_sim_clock_not_wall_clock() -> None:
    """低 RTF（墙钟 1s/tick）下仍按仿真时钟推进判定，不提前 WallTimeout。"""
    runner, world, state_mgr = _loop_runner(0.05, "127.0.0.1:2191")
    wall = {"now": 0.0}

    def _perf() -> float:
        wall["now"] += 1.0
        return wall["now"]

    fake_time = SimpleNamespace(
        perf_counter=_perf,
        sleep=lambda _s: None,
        time=lambda: 1_760_000_000.0,
    )
    with patch.object(service_module, "time", fake_time):
        runner._run_loop_body()  # noqa: SLF001
    # tick0: sim=0 通过；tick1: 0.02；tick2: 0.04；tick3: 0.06 > 0.05 → Timeout
    assert world.ticks == 3
    state_mgr.transition_to.assert_called_once_with(SceneStatus.FAILED, "Timeout")


def test_loop_wall_timeout_is_last_resort() -> None:
    """仿真时钟彻底不前进（如卡在 tick 前）时，墙钟硬上限兜底 WallTimeout。"""
    runner, world, state_mgr = _loop_runner(7200.0, "127.0.0.1:2192")
    ticks = itertools.chain([0.0, 0.0], itertools.repeat(1e9))
    fake_time = SimpleNamespace(
        perf_counter=lambda: next(ticks),
        sleep=lambda _s: None,
        time=lambda: 1_760_000_000.0,
    )
    with patch.object(service_module, "time", fake_time):
        runner._run_loop_body()  # noqa: SLF001
    assert world.ticks == 0
    state_mgr.transition_to.assert_called_once_with(SceneStatus.FAILED, "WallTimeout")
