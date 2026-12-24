"""应用版本单一事实源（V3.12.8）。

问题背景：``importlib.metadata.version("hunter-sim")`` 依赖本机已安装的分发
元数据；源码直跑 / 旧镜像 / 陈旧 ``*.dist-info`` 会返回与源码树不一致的旧值
（例如前端仍显示 3.12.7）。本模块统一解析顺序：

1. 源码树 ``HunterSim/pyproject.toml`` 的 ``[project].version``（唯一事实源）；
2. 已安装包元数据 ``importlib.metadata``（wheel/冻结部署场景，源码树缺失时）；
3. ``0.0.0+unknown`` 兜底（不抛异常）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_PYPROJECT_PATH = Path(__file__).resolve().parents[3] / "pyproject.toml"
_VERSION_LINE_RE = re.compile(r"""^\s*version\s*=\s*["']([^"']+)["']""", re.MULTILINE)


def _read_pyproject_version(path: Path) -> Optional[str]:
    """从 ``pyproject.toml`` 提取 ``[project].version``（失败返回 None）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        import tomllib  # noqa: PLC0415  Python >= 3.11

        data = tomllib.loads(text)
        value = data.get("project", {}).get("version")
        if isinstance(value, str) and value.strip():
            return value.strip()
    except Exception:  # noqa: BLE001  tomllib 不可用/格式异常时退回正则
        pass
    match = _VERSION_LINE_RE.search(text)
    if match and match.group(1).strip():
        return match.group(1).strip()
    return None


def _read_installed_version() -> Optional[str]:
    """读取已安装分发元数据版本（失败返回 None）。"""
    try:
        from importlib.metadata import version as _pkg_version  # noqa: PLC0415

        value = _pkg_version("hunter-sim")
    except Exception:  # noqa: BLE001
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def app_version() -> str:
    """返回应用版本字符串（源码树 pyproject 优先，保证前端与源码一致）。"""
    return _read_pyproject_version(_PYPROJECT_PATH) or _read_installed_version() or "0.0.0+unknown"


__all__ = ["app_version"]
