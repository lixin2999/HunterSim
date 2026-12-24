"""V3.12.6 世界切同步时显式清除残留 substepping 专项单测。

背景：运行期只写 ``synchronous_mode`` + ``fixed_delta_seconds``，服务器上被外部
诊断/配置遗留的 ``substepping=True`` 会被继承进场景（同步 50Hz 下每 tick 实际
推进约翻倍到 ~0.04 s 并改变接触解算，污染物理）。本组用例守护两处切换点
（``ExecutionPlane._configure_world`` / ``SceneRunnerService._ensure_sync_mode``）
都显式把 ``substepping`` 置 False。

用桩件隔离 CARLA，不依赖真实服务器。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

from hunter_sim.execution.engine_pool import EnginePool
from hunter_sim.execution.plane import ExecutionPlane
from hunter_sim.scene_runner.scene_runner_service import SceneRunnerService


class _Settings:
    """WorldSettings 替身：初始为「外部诊断残留」状态 substepping=True。"""

    def __init__(self) -> None:
        self.synchronous_mode = False
        self.fixed_delta_seconds = 0.0
        self.substepping = True


class _World:
    """CARLA world 替身：记录 apply_settings 次数与最终设置。"""

    def __init__(self) -> None:
        self.settings = _Settings()
        self.applied = 0

    def get_map(self) -> Any:
        return SimpleNamespace(name="/Game/Maps/Town06")

    def get_settings(self) -> Optional[_Settings]:
        return self.settings

    def apply_settings(self, settings: _Settings) -> None:
        self.settings = settings
        self.applied += 1


class _TrafficManager:
    def __init__(self) -> None:
        self.sync_calls: list[bool] = []

    def set_synchronous_mode(self, value: bool) -> None:
        self.sync_calls.append(value)


def _plane() -> ExecutionPlane:
    return ExecutionPlane(EnginePool(), lambda _endpoint: None)


def _runner(world: _World, traffic_manager: Any) -> SceneRunnerService:
    return SceneRunnerService(
        world=world,
        sim_id="sim-v3126-test",
        vehicle_id="veh-test",
        scene_id="scene-test-001",
        traffic_manager=traffic_manager,
        engine_key="",
    )


def test_configure_world_clears_residual_substepping() -> None:
    world = _World()
    plane = _plane()

    assert plane._configure_world(world) is True  # noqa: SLF001

    assert world.applied == 1
    assert world.settings.synchronous_mode is True
    assert world.settings.fixed_delta_seconds == 0.02
    assert world.settings.substepping is False


def test_ensure_sync_mode_clears_residual_substepping() -> None:
    world = _World()
    traffic_manager = _TrafficManager()
    runner = _runner(world, traffic_manager)

    runner._ensure_sync_mode()  # noqa: SLF001

    assert world.applied == 1
    assert world.settings.synchronous_mode is True
    assert world.settings.fixed_delta_seconds == 0.02
    assert world.settings.substepping is False
    assert traffic_manager.sync_calls == [True]
