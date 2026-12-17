"""自包含回放包（V3.11.0 Step G）。

终态时打包 ``replay_manifest.json`` + ``clock_log.jsonl``，与既有
mapping/eval/events/run.log 一起经 ArtifactManager 落盘上传，并在
``simulation.{node_id}.result`` 的 artifacts 中引用。

manifest 携带 run_id、配置快照、calib_version、seed、引擎端点与版本四元组
（hunter_sim / carla / 上行契约 / VIL 下行契约），外加 mcap/rosbag 引用清单，
平台据此可离线复现与溯源一次运行；clock_log 逐 tick 记录
``(sim_time, step_id, 墙钟)``，用于虚实时间轴对齐诊断。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional

from hunter_sim.cloud.sim_data_mapper import SCHEMA_VERSION
from hunter_sim.common.models import HunterSimSettings
from hunter_sim.common.utils import get_logger
from hunter_sim.platform_adapter.artifacts import ArtifactManager, ArtifactResult
from hunter_sim.platform_adapter.config import AdapterSettings
from hunter_sim.platform_adapter.models import InstanceRecord
from hunter_sim.scene_runner.scene_config import SceneConfig
from hunter_sim.sensor_sim.mcap_recorder import RecordStats

logger = get_logger(__name__)

#: 时钟日志内存上限（tick 数）：超长场景截断尾部，避免回放包内存失控
MAX_CLOCK_TICKS = 200_000
#: VIL 下行约束契约版本（contracts/kafka/schemas/carla_vil_constraint.schema.json）
VIL_CONSTRAINT_SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class ClockTick:
    """一次 tick 的时钟三元组（仿真时间 / 步号 / 墙钟）。"""

    sim_time: float
    step_id: int
    wall_ts: float

    def to_row(self) -> dict[str, Any]:
        """JSONL 行（回放对齐用）。"""
        return {
            "sim_time": round(self.sim_time, 6),
            "step_id": self.step_id,
            "wall_ts": round(self.wall_ts, 6),
        }


def package_version() -> str:
    """HunterSim 包版本（源码直跑无元数据时降级）。"""
    try:
        from importlib.metadata import version  # noqa: PLC0415

        return str(version("hunter-sim"))
    except Exception:  # noqa: BLE001  未安装元数据
        return "0.0.0+unknown"


def carla_version_of(settings: HunterSimSettings) -> str:
    """CARLA 版本：节点配置优先，缺省从已安装 SDK 元数据推导。"""
    configured = (settings.sim_node.carla_version or "").strip()
    if configured:
        return configured
    try:
        from importlib.metadata import version  # noqa: PLC0415

        return str(version("carla"))
    except Exception:  # noqa: BLE001  未安装 SDK / 无包元数据
        return ""


class ReplayBundleBuilder:
    """回放包装配器（终态调用；产物写入失败由 ArtifactManager 内部降级）。

    Args:
        settings: 全局配置（取 CARLA 版本与节点信息）。
        adapter_settings: 适配器配置（保留扩展位，当前未用字段）。
    """

    def __init__(
        self, settings: HunterSimSettings, adapter_settings: AdapterSettings
    ) -> None:
        self._settings = settings
        self._adapter = adapter_settings

    def build(
        self,
        manager: ArtifactManager,
        *,
        record: InstanceRecord,
        scene: SceneConfig,
        clock_ticks: list[ClockTick],
        evaluation: Optional[dict[str, Any]],
        record_stats: Optional[RecordStats],
        endpoint: Optional[Any] = None,
    ) -> list[ArtifactResult]:
        """写 replay_manifest.json 与 clock_log.jsonl（返回产物元数据列表）。

        Args:
            manager: 产物管理器（与 mapping/eval 同一目录与 bucket）。
            record: 实例记录（run_id/seed/calib_version/case_key 来源）。
            scene: 映射后的场景配置（配置快照来源）。
            clock_ticks: 运行期逐 tick 时钟采样（可为空列表）。
            evaluation: 评估结果字典（失败路径可为 None）。
            record_stats: mcap 录制统计（未录制为 None）。
            endpoint: 实际使用的引擎端点（EngineEndpoint；替身可为 None）。
        """
        manifest = self._manifest(
            record=record,
            scene=scene,
            clock_ticks=clock_ticks,
            evaluation=evaluation,
            record_stats=record_stats,
            endpoint=endpoint,
        )
        artifacts = [
            manager.write_json("replay_manifest.json", manifest),
            manager.write_jsonl(
                "clock_log.jsonl", [tick.to_row() for tick in clock_ticks]
            ),
        ]
        logger.info(
            f"Replay bundle written: instance={record.instance_id}, "
            f"clock_ticks={len(clock_ticks)}, recording={'yes' if record_stats else 'no'}"
        )
        return artifacts

    def _manifest(
        self,
        *,
        record: InstanceRecord,
        scene: SceneConfig,
        clock_ticks: list[ClockTick],
        evaluation: Optional[dict[str, Any]],
        record_stats: Optional[RecordStats],
        endpoint: Optional[Any],
    ) -> dict[str, Any]:
        """回放清单（自包含复现所需的全部元数据）。"""
        evaluation_dict = evaluation if isinstance(evaluation, dict) else None
        return {
            "schema_version": "1.0.0",
            "run_id": record.run_id or None,
            "instance_id": record.instance_id,
            "sim_id": record.sim_id,
            "scene_id": record.scene_id,
            "case_key": record.case_key or None,
            "mode": record.mode,
            "status": record.status,
            "seed": record.seed,
            "calib_version": record.calib_version or None,
            "generated_at": time.time(),
            "config_snapshot": dict(record.scene_config or {}),
            "scene": {
                "scene_id": scene.scene_id,
                "map_id": scene.map_id,
                "duration_seconds": scene.duration_seconds,
            },
            "engine_endpoint": _endpoint_view(endpoint),
            "versions": {
                "hunter_sim": package_version(),
                "carla": carla_version_of(self._settings),
                "sim_contract": SCHEMA_VERSION,
                "vil_constraint": VIL_CONSTRAINT_SCHEMA_VERSION,
            },
            "clock": {
                "tick_count": len(clock_ticks),
                "first_sim_time": clock_ticks[0].sim_time if clock_ticks else None,
                "last_sim_time": clock_ticks[-1].sim_time if clock_ticks else None,
                "truncated": len(clock_ticks) >= MAX_CLOCK_TICKS,
            },
            "recording": _recording_view(record_stats),
            "evaluation_passed": (
                bool(evaluation_dict.get("passed")) if evaluation_dict is not None else None
            ),
            # V3.12.0：三态判定与数据质量摘要（失败路径无评估时给空值）
            "verdict": (
                evaluation_dict.get("verdict") if evaluation_dict is not None else None
            ),
            "invalid_reasons": (
                list(evaluation_dict.get("invalid_reasons") or [])
                if evaluation_dict is not None
                else []
            ),
            "data_quality": (
                dict(evaluation_dict.get("data_quality") or {})
                if evaluation_dict is not None
                else {}
            ),
        }


def _endpoint_view(endpoint: Optional[Any]) -> Optional[dict[str, Any]]:
    """引擎端点视图（替身/缺失返回 None）。"""
    if endpoint is None:
        return None
    host = getattr(endpoint, "host", None)
    if not host:
        return None
    return {
        "host": host,
        "rpc_port": getattr(endpoint, "rpc_port", None),
        "stream_port": getattr(endpoint, "stream_port", None),
        "tm_port": getattr(endpoint, "tm_port", None),
    }


def _recording_view(stats: Optional[RecordStats]) -> Optional[dict[str, Any]]:
    """mcap/rosbag 引用清单（本地路径 + 规模；上传 object_key 由 sensor_file 消息携带）。"""
    if stats is None or not stats.path:
        return None
    return {
        "format": "mcap",
        "local_path": stats.path,
        "size_bytes": stats.size_bytes,
        "frame_count": stats.frame_count,
        "topics": list(stats.topics),
        "start_time": stats.start_time,
        "end_time": stats.end_time,
        "write_errors": stats.write_errors,
    }


__all__ = [
    "ClockTick",
    "MAX_CLOCK_TICKS",
    "ReplayBundleBuilder",
    "carla_version_of",
    "package_version",
]
