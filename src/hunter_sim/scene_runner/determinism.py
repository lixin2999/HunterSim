"""确定性种子派生与应用（V3.11.0 Step B）。

同一 ``scene_id + case_key`` 在任意进程/任意次运行派生出相同种子，
使批量 suite run 的每个用例可复现；显式下发 ``seed`` 时优先使用。

应用范围：
- Python 全局 ``random``（脚本化行为/生成兜底路径）；
- ``numpy.random``（可选依赖，缺失时跳过）；
- CARLA Traffic Manager ``set_random_seed``（可用时开启确定性模式）。

控制器内部状态（低通/滞回/卡滞计数）由 ``BuiltinScenario.setup`` 显式重置，
不依赖本模块。
"""

from __future__ import annotations

import hashlib
import random
from typing import Any, Optional

from hunter_sim.common.utils import get_logger

logger = get_logger(__name__)

#: 派生种子上界（TM/legacy API 对 32 位有符号种子最稳妥）
_SEED_MODULUS = 2**31


def derive_seed(scene_id: str, case_key: str = "") -> int:
    """由场景与用例键稳定派生种子（跨进程一致，与哈希随机化无关）。

    Args:
        scene_id: 场景 ID。
        case_key: 用例键（suite run 区分同场景不同用例；单实例为空串）。

    Returns:
        ``[0, 2**31)`` 内的确定性种子。
    """
    payload = f"{scene_id}|{case_key}".encode("utf-8")
    digest = hashlib.blake2b(payload, digest_size=8).digest()
    return int.from_bytes(digest, "big") % _SEED_MODULUS


def apply_seed(seed: int, traffic_manager: Optional[Any] = None) -> None:
    """把种子落到全部随机源（缺失的随机源静默跳过，不阻断场景）。

    Args:
        seed: 确定性种子。
        traffic_manager: CARLA TM 句柄（None 或无 set_random_seed 时跳过）。
    """
    random.seed(seed)
    try:
        import numpy as np  # noqa: PLC0415  可选依赖：缺失时降级
    except ImportError:
        np = None  # type: ignore[assignment]
    if np is not None:
        np.random.seed(seed % (2**32))
    if traffic_manager is None:
        return
    setter = getattr(traffic_manager, "set_random_seed", None)
    if not callable(setter):
        return
    try:
        # CARLA PythonAPI：set_random_seed(seed, True) 开启确定性 TM 行为
        setter(seed, True)
    except TypeError:
        try:
            setter(seed)
        except Exception as exc:  # noqa: BLE001  TM 版本差异不阻断场景
            logger.debug(f"TM set_random_seed fallback failed: {exc}")
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"TM set_random_seed failed: {exc}")


__all__ = ["apply_seed", "derive_seed"]
