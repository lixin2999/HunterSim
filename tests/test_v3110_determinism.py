"""V3.11.0 确定性种子与状态重置专项单测（HunterSim Step B）。

覆盖：
- derive_seed：跨调用稳定、case_key 区分、取值范围；
- apply_seed：random 序列可复现、TM set_random_seed 双参/单参回退、
  缺失/异常 TM 不阻断；
- BuiltinScenario.setup：显式种子优先、缺省派生、TM 收到种子、
  外部控制态（倒车锁存/帧计数/最近指令）重置、cleanup 幂等；
- SceneRunnerService：load_scene → _load_scene_impl → BuiltinScenario
  的 seed/case_key 透传。

用 CARLA Mock 隔离引擎，不启动真实仿真。
"""

from __future__ import annotations

import random
from typing import Any, Iterator, Optional

import pytest

from hunter_sim.engine.carla_mailbox import reset_mailboxes
from hunter_sim.scene_runner import scene_runner_service as runner_module
from hunter_sim.scene_runner.builtin_scenario import BuiltinScenario
from hunter_sim.scene_runner.determinism import apply_seed, derive_seed
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_runner_service import SceneRunnerService
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager
from tests.mocks.carla_mocks import MockLocation, MockTransform, MockWorld

_BASE_CONFIG: dict[str, Any] = {
    "scene_id": "scene-seed",
    "map_id": "Town03",
    "duration_seconds": 30.0,
    "ego_vehicle": {
        "vehicle_blueprint": "hunter_se",
        "spawn_point": {"x": 0.0, "y": 0.0},
        "autopilot": False,
    },
    "traffic_participants": [],
}


@pytest.fixture(autouse=True)
def _clean_mailboxes() -> Iterator[None]:
    reset_mailboxes()
    yield
    reset_mailboxes()


class _TM:
    """记录 set_random_seed 调用的 TM 桩件。"""

    def __init__(self, *, single_arg: bool = False, raises: bool = False) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self._single_arg = single_arg
        self._raises = raises

    def set_random_seed(self, seed: int, deterministic: bool = True) -> None:
        if self._single_arg:
            raise TypeError("legacy TM only accepts seed")
        if self._raises:
            raise RuntimeError("tm unavailable")
        self.calls.append((seed, deterministic))


class _LegacyTM:
    def __init__(self) -> None:
        self.calls: list[int] = []

    def set_random_seed(self, seed: int) -> None:
        self.calls.append(seed)


def _make_scenario(
    *,
    seed: Optional[int] = None,
    case_key: str = "",
    traffic_manager: Any = None,
    overrides: Optional[dict[str, Any]] = None,
) -> BuiltinScenario:
    config = SceneConfig(**{**_BASE_CONFIG, **(overrides or {})})
    return BuiltinScenario(
        config,
        SceneStateManager(config.scene_id),
        EventDetector(config.scene_events),
        transform_factory=lambda _world, sp: MockTransform(
            MockLocation(sp.x, sp.y, sp.z or 0.5)
        ),
        traffic_manager=traffic_manager,
        seed=seed,
        case_key=case_key,
    )


# ─── derive_seed ─────────────────────────────────────────────────────────────


class TestDeriveSeed:
    def test_stable_across_calls(self) -> None:
        assert derive_seed("scene-a", "case-1") == derive_seed("scene-a", "case-1")

    def test_case_key_differentiates(self) -> None:
        assert derive_seed("scene-a", "case-1") != derive_seed("scene-a", "case-2")
        assert derive_seed("scene-a") != derive_seed("scene-b")

    def test_range(self) -> None:
        for key in ("", "case-1", "用例-中文"):
            value = derive_seed("scene-a", key)
            assert 0 <= value < 2**31


# ─── apply_seed ──────────────────────────────────────────────────────────────


class TestApplySeed:
    def test_random_sequence_reproducible(self) -> None:
        apply_seed(20261023)
        first = [random.random() for _ in range(8)]
        apply_seed(20261023)
        second = [random.random() for _ in range(8)]
        assert first == second

    def test_tm_receives_deterministic_seed(self) -> None:
        tm = _TM()
        apply_seed(42, tm)
        assert tm.calls == [(42, True)]

    def test_legacy_tm_single_arg_fallback(self) -> None:
        tm = _LegacyTM()
        apply_seed(42, tm)
        assert tm.calls == [42]

    def test_tm_without_setter_skipped(self) -> None:
        apply_seed(42, object())  # 无 set_random_seed 不抛异常

    def test_tm_error_does_not_propagate(self) -> None:
        apply_seed(42, _TM(raises=True))  # TM 异常不阻断场景


# ─── BuiltinScenario.setup 种子与状态重置 ────────────────────────────────────


class TestScenarioSeed:
    def test_explicit_seed_wins(self) -> None:
        tm = _TM()
        scenario = _make_scenario(seed=777, traffic_manager=tm)
        scenario.setup(MockWorld())
        assert scenario.effective_seed == 777
        assert tm.calls == [(777, True)]

    def test_default_seed_derived_from_scene_and_case(self) -> None:
        scenario = _make_scenario(case_key="case-9")
        scenario.setup(MockWorld())
        assert scenario.effective_seed == derive_seed("scene-seed", "case-9")

    def test_case_key_changes_seed(self) -> None:
        first = _make_scenario(case_key="case-1")
        second = _make_scenario(case_key="case-2")
        first.setup(MockWorld())
        second.setup(MockWorld())
        assert first.effective_seed != second.effective_seed

    def test_effective_seed_none_before_setup(self) -> None:
        assert _make_scenario().effective_seed is None

    def test_setup_resets_edge_control_state(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)
        # 模拟上一轮运行残留的外部控制态
        scenario._edge_reverse = True  # noqa: SLF001
        scenario._edge_watchdog_stale = True  # noqa: SLF001
        scenario._edge_control_frames = 123  # noqa: SLF001
        scenario._edge_stale_frames = 45  # noqa: SLF001
        scenario._edge_last_linear_x = 3.0  # noqa: SLF001
        scenario._edge_last_angular_z = 0.5  # noqa: SLF001
        scenario.setup(world)
        assert scenario._edge_reverse is False  # noqa: SLF001
        assert scenario._edge_watchdog_stale is False  # noqa: SLF001
        assert scenario._edge_control_frames == 0  # noqa: SLF001
        assert scenario._edge_stale_frames == 0  # noqa: SLF001
        assert scenario._edge_last_linear_x == 0.0  # noqa: SLF001
        assert scenario._edge_last_angular_z == 0.0  # noqa: SLF001

    def test_setup_resets_controller_filters_and_stuck(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)
        scenario._ego_ctrl_throttle = 0.9  # noqa: SLF001
        scenario._ego_brake_latched = True  # noqa: SLF001
        scenario._ego_phys_stuck_since_s = 12.0  # noqa: SLF001
        scenario._ego_event_brake_ms = 1.0  # noqa: SLF001
        scenario.setup(world)
        assert scenario._ego_ctrl_throttle == 0.0  # noqa: SLF001
        assert scenario._ego_brake_latched is False  # noqa: SLF001
        assert scenario._ego_phys_stuck_since_s == 0.0  # noqa: SLF001
        assert scenario._ego_event_brake_ms is None  # noqa: SLF001

    def test_cleanup_idempotent(self) -> None:
        scenario = _make_scenario()
        world = MockWorld()
        scenario.setup(world)
        ego = scenario.ego_actor
        scenario.cleanup(world)
        assert ego is not None and ego.is_alive() is False
        alive_after_first = len([a for a in world.get_actors() if a.is_alive()])
        scenario.cleanup(world)  # 重复调用安全，不再触发销毁
        assert len([a for a in world.get_actors() if a.is_alive()]) == alive_after_first
        assert scenario.ego_actor is None


# ─── SceneRunnerService 种子透传 ─────────────────────────────────────────────


class _RecordingScenario:
    """捕获构造参数的 BuiltinScenario 替身。"""

    last_kwargs: dict[str, Any] = {}

    def __init__(self, config: Any, *_args: Any, **kwargs: Any) -> None:
        type(self).last_kwargs = dict(kwargs)
        self._config = config

    def setup(self, _world: Any) -> None:
        return None


class TestRunnerSeedPassthrough:
    def test_load_scene_forwards_seed_and_case_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runner = SceneRunnerService(world=MockWorld())
        received: list[tuple[Any, ...]] = []

        def _impl(config: Any, scenario: Any, seed: Any = None, case_key: str = "") -> None:
            received.append((config, scenario, seed, case_key))

        monkeypatch.setattr(runner, "_load_scene_impl", _impl)
        config = SceneConfig(**_BASE_CONFIG)
        runner.load_scene(config, seed=31337, case_key="case-7")
        assert received == [(config, None, 31337, "case-7")]

    def test_load_scene_impl_constructs_scenario_with_seed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runner = SceneRunnerService(world=MockWorld())
        monkeypatch.setattr(runner_module, "BuiltinScenario", _RecordingScenario)
        monkeypatch.setattr(runner, "_apply_scene_weather", lambda _config: None)
        monkeypatch.setattr(runner, "_get_actor_count", lambda: 0)
        config = SceneConfig(**_BASE_CONFIG)
        runner._load_scene_impl(config, None, 4242, "case-3")  # noqa: SLF001
        assert _RecordingScenario.last_kwargs.get("seed") == 4242
        assert _RecordingScenario.last_kwargs.get("case_key") == "case-3"

    def test_load_scene_defaults_keep_legacy_behavior(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runner = SceneRunnerService(world=MockWorld())
        received: list[tuple[Any, ...]] = []

        def _impl(config: Any, scenario: Any, seed: Any = None, case_key: str = "") -> None:
            received.append((seed, case_key))

        monkeypatch.setattr(runner, "_load_scene_impl", _impl)
        runner.load_scene(SceneConfig(**_BASE_CONFIG))
        assert received == [(None, "")]
