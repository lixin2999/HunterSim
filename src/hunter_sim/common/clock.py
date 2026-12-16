"""仿真时钟 hook 兼容包装（V3.11.0 统一时钟契约）。

tick 循环向 ``control_driver`` / ``pose_driver`` 等 hook 广播仿真时钟
``(delta_seconds, sim_time, step_id)``；历史 hook 只接受单参
``(delta_seconds)``。本包装器用 ``inspect.signature`` 一次性判定签名
（缓存结果，热路径零开销），新签名三参直传、旧签名回退单参；
``sim_time`` 为 None（时钟未就绪）时同样走单参，保证向后兼容。
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Optional


def _accepts_clock_args(callback: Callable[..., Any]) -> bool:
    """判定回调是否接受 ``(delta_seconds, sim_time, step_id)`` 三参。

    - 显式位置参数 ≥ 3 或带 ``*args`` → 接受；
    - 签名不可解析（C 扩展/内置函数等）→ 保守按旧签名处理；
    - 仅 1~2 个位置参数 → 旧签名（第二参可能是历史遗留的 sim_time，
      但无 step_id 语义，统一按单参回退最安全）。
    """
    try:
        sig = inspect.signature(callback)
    except (TypeError, ValueError):
        return False
    positional = 0
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            return True
        if param.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            positional += 1
    return positional >= 3


class ClockHook:
    """把旧/新签名 hook 统一为 ``(delta_seconds, sim_time=None, step_id=None)``。

    Args:
        callback: 原始 hook（单参 ``(delta_seconds)`` 或三参
            ``(delta_seconds, sim_time, step_id)``）。

    首次以三参调用抛 ``TypeError`` 时自动降级为单参并缓存判定，
    覆盖签名探测误判（如装饰器改写 ``__signature__``）的边界。
    """

    def __init__(self, callback: Callable[..., Any]) -> None:
        self._callback = callback
        self._accepts_clock = _accepts_clock_args(callback)

    @property
    def callback(self) -> Callable[..., Any]:
        """被包装的原始回调（装配诊断用）。"""
        return self._callback

    def __call__(
        self,
        delta_seconds: float,
        sim_time: Optional[float] = None,
        step_id: Optional[int] = None,
    ) -> Any:
        if sim_time is None or not self._accepts_clock:
            return self._callback(delta_seconds)
        try:
            return self._callback(delta_seconds, sim_time, step_id)
        except TypeError:
            # 签名探测误判：降级单参并缓存，后续 tick 不再重试三参
            self._accepts_clock = False
            return self._callback(delta_seconds)


__all__ = ["ClockHook"]
