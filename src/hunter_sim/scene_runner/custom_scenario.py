"""自定义场景基类（PROMPT-ENG-003-B）。

用户继承 CustomScenarioBase 实现自定义 Python 场景逻辑。
框架在每个仿真 tick 调用 tick()，并检查 check_finish() 决定是否结束。
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any, Optional

from hunter_sim.common.models import SceneStatus  # noqa: F401  # 保留：对外 re-export，下游按模块路径引用
from hunter_sim.common.utils import get_logger
from hunter_sim.scene_runner.event_detector import EventDetector
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.scene_runner.scene_state_manager import SceneStateManager

logger = get_logger(__name__)


class CustomScenarioBase(ABC):
    """自定义 Python 场景基类。

    子类需实现：
    - ``setup(world)`` - 初始化场景（生成 Actor、注册回调等）
    - ``tick(world, timestamp)`` - 每帧逻辑
    - ``check_finish(world, timestamp)`` - 返回 True 时场景结束
    - ``cleanup(world)`` - 场景结束后清理资源

    Args:
        config: 场景配置。
        state_manager: 状态机管理器。
        event_detector: 事件检测器。
    """

    def __init__(
        self,
        config: SceneConfig,
        state_manager: SceneStateManager,
        event_detector: EventDetector,
    ) -> None:
        self._config = config
        self._state_mgr = state_manager
        self._event_detector = event_detector
        self._start_time: float = 0.0
        self._elapsed: float = 0.0

    @property
    def config(self) -> SceneConfig:
        """场景配置（只读）。"""
        return self._config

    @property
    def elapsed_seconds(self) -> float:
        """场景已运行时间（秒）。"""
        return self._elapsed

    @abstractmethod
    def setup(self, world: Any) -> None:
        """初始化场景。

        在状态转为 RUNNING 之前调用。生成 Actor、设置天气、注册传感器回调等。

        Args:
            world: CARLA World 对象。
        """
        ...

    @abstractmethod
    def tick(self, world: Any, timestamp: float, delta_seconds: float) -> None:
        """每仿真帧调用一次。

        Args:
            world: CARLA World 对象。
            timestamp: 当前仿真时间戳（秒）。
            delta_seconds: 帧间隔（秒）。
        """
        ...

    @abstractmethod
    def check_finish(self, world: Any, timestamp: float) -> bool:
        """检查场景是否结束。

        Args:
            world: CARLA World 对象。
            timestamp: 当前仿真时间戳。

        Returns:
            True 表示场景已完成，框架将转为 COMPLETED 状态。
        """
        ...

    @abstractmethod
    def cleanup(self, world: Any) -> None:
        """场景结束/失败后清理资源。

        必须销毁所有已生成的 Actor，注销传感器回调。

        Args:
            world: CARLA World 对象。
        """
        ...

    def participant_states(self) -> list[dict[str, Any]]:
        """交通参与者状态快照（可视化「参与者」面板数据源）。

        默认返回空列表：未声明交通参与者的自定义场景不需要实现。子类若生成了
        参与者，可覆写返回 ``id/actor_type/behavior/位置/速度`` 等字段；框架会
        在 tick 线程按 5Hz 调用并缓存，供 executor / HTTP 线程读取（不要在
        HTTP 线程直接调 CARLA RPC）。
        """
        return []

    def _update_elapsed(self, sim_time: Optional[float] = None) -> None:
        """内部方法：更新已运行时间（V3.12.2 优先采用仿真时钟）。

        主循环以 ``sim_time = tick_count × 固定步长`` 为唯一时钟源；墙钟会因 tick
        阻塞/暂停而偏离仿真时间（现场 50Hz tick 被拖到 ~10Hz 时墙钟 elapsed 是
        sim 的 ~4.8 倍，duration/超时/卡滞判定全部失真）。传入 ``sim_time`` 时
        直接采用；缺省（旧调用/单测）保持 perf_counter 回退。
        """
        if sim_time is not None:
            self._elapsed = max(0.0, float(sim_time))
            return
        if self._start_time == 0.0:
            self._start_time = time.perf_counter()
        self._elapsed = time.perf_counter() - self._start_time

    def is_timeout(self) -> bool:
        """检查场景是否超时（超出配置的 duration_seconds）。"""
        return self._elapsed > self._config.duration_seconds
