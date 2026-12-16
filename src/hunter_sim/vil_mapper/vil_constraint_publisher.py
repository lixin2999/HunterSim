"""VIL 下行虚拟约束发布器（V3.11.0 Step C）。

从场景度量快照（TTC/THW/虚拟冲突区）按安全等级生成**约束**（不是指令），
以 ``constraint_hz``（默认 10Hz）latest-wins 发布到
``carla.{sim_id}.vil_constraint``（key=sim_id）。车端 HunterEdge
``vil_guard_agent`` 消费后转 ``/safety/virtual_constraint``，由
``safety_guard`` 统一仲裁；ttl 过期未续发即失效（fail-open）。

契约：``contracts/kafka/schemas/carla_vil_constraint.schema.json``
（schema_version=1.0.0，additionalProperties=false）。

安全边界：**只产生约束，严禁产生控制指令**；无约束时不发布任何消息，
由车端 ttl 超时自然失效，避免「空约束帧」与「无帧」语义混淆。
"""

from __future__ import annotations

import json
import math
import threading
import time
from typing import Any, Callable, Optional

from hunter_sim.cloud.kafka_security import (
    build_consumer_security_kwargs,
    ssl_failure_hint,
)
from hunter_sim.common.exceptions import KafkaConnectionError
from hunter_sim.common.models import KafkaSettings
from hunter_sim.common.utils import get_logger

logger = get_logger(__name__)

_SCHEMA_VERSION = "1.0.0"
#: TTC 低于该值 → stop 级虚拟限速 0（建议停车，仍由 safety_guard 平滑仲裁）
_TTC_STOP_S = 1.5
#: TTC 低于该值或 THW 低于 _THW_WARN_S → warn 级虚拟限速
_TTC_WARN_S = 3.0
_THW_WARN_S = 1.0
#: warn 级虚拟限速上限（m/s），与车端 virtual_speed_limit_max 默认一致
_WARN_SPEED_LIMIT_MS = 0.5
#: 危险区默认半径（m）
_ZONE_RADIUS_M = 3.0


class VILConstraintPublisher:
    """按仿真时钟限频发布虚拟约束（latest-wins，seq 单调递增）。

    Args:
        kafka_settings: Kafka 连接配置（复用全局 KafkaSettings）。
        sim_id: 仿真会话 ID（渲染 Topic 与消息 key）。
        vehicle_id: 目标实车 ID。
        hz: 发布频率上限（Hz）。
        ttl_ms: 约束有效期（毫秒）。
        calib_version: 生成本约束所用标定版本（空串 = 未启用版本校验）。
        run_id: 用例运行 ID（可选，回放包关联）。
        producer_factory: Kafka 生产者工厂（单测注入；None 走 kafka-python）。
    """

    def __init__(
        self,
        kafka_settings: KafkaSettings,
        *,
        sim_id: str,
        vehicle_id: str,
        hz: float = 10.0,
        ttl_ms: int = 1000,
        calib_version: str = "",
        run_id: str = "",
        producer_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._kafka = kafka_settings
        self._sim_id = sim_id
        self._vehicle_id = vehicle_id
        self._hz = max(0.1, float(hz))
        self._ttl_ms = int(ttl_ms)
        self._calib_version = calib_version
        self._run_id = run_id
        self._producer_factory = producer_factory
        self._topic = f"carla.{sim_id}.vil_constraint"
        self._security_kwargs = build_consumer_security_kwargs(kafka_settings)
        self._producer: Any = None
        self._seq = 0
        self._published = 0
        self._active_level: Optional[str] = None
        self._last_publish_sim: Optional[float] = None
        self._lock = threading.Lock()

    @property
    def topic(self) -> str:
        """下行约束 Topic（``carla.{sim_id}.vil_constraint``）。"""
        return self._topic

    @property
    def stats(self) -> dict[str, Any]:
        """发布统计（供 VILRuntime.stats / 实例视图）。"""
        with self._lock:
            return {
                "constraints_published": self._published,
                "active_level": self._active_level,
                "seq": self._seq,
                "topic": self._topic,
            }

    def start(self) -> None:
        """构建生产者（Kafka 不可达 → KafkaConnectionError 快速失败）。

        Raises:
            KafkaConnectionError: sim_id 缺失 / 生产者构建失败。
        """
        with self._lock:
            if self._producer is not None:
                return
            if not self._sim_id:
                raise KafkaConnectionError(
                    self._kafka.bootstrap_servers, "vil_constraint requires sim_id"
                )
            try:
                if self._producer_factory is not None:
                    self._producer = self._producer_factory()
                else:
                    self._producer = self._build_producer()
            except KafkaConnectionError:
                raise
            except Exception as exc:  # noqa: BLE001  快速失败：明确报错而非静默
                raise KafkaConnectionError(
                    self._kafka.bootstrap_servers,
                    f"vil_constraint producer unavailable: {exc} "
                    f"({ssl_failure_hint(exc)})",
                ) from exc
        logger.info(
            f"VIL constraint publisher started: topic={self._topic} "
            f"hz={self._hz} ttl_ms={self._ttl_ms}"
        )

    def stop(self) -> None:
        """flush 并关闭生产者（幂等，失败不阻断实例回收）。"""
        with self._lock:
            producer = self._producer
            self._producer = None
        if producer is None:
            return
        try:
            producer.flush(timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"vil_constraint flush failed: {exc}")
        try:
            producer.close(timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"vil_constraint close failed: {exc}")

    def maybe_publish(
        self,
        sim_time: Optional[float],
        step_id: Optional[int],
        snapshot: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """按快照评估约束并限频发布；返回已发布消息（未发布返回 None）。

        Args:
            sim_time: 当前仿真时间（秒；None 时时钟未知，不发布）。
            step_id: 当前同步步进序号（None 时以 0 占位）。
            snapshot: 场景度量快照，可选键：
                ``ttc_s``/``thw_s``（float）、``danger_zone``
                （``{x, y, radius_m?, level?, reason?}``）。

        Returns:
            已发布的约束消息 dict；无约束/限频/时钟未知时 None。
        """
        with self._lock:
            constraint = self._evaluate(snapshot)
            if constraint is None:
                self._active_level = None
                return None
            self._active_level = str(constraint["level"])
            if sim_time is None:
                return None
            interval = 1.0 / self._hz
            if (
                self._last_publish_sim is not None
                and sim_time - self._last_publish_sim < interval
            ):
                return None
            producer = self._producer
            if producer is None:
                return None
            message = self._build_message(constraint, float(sim_time), step_id)
            try:
                producer.send(
                    self._topic,
                    key=self._sim_id.encode("utf-8"),
                    value=json.dumps(message).encode("utf-8"),
                )
            except Exception as exc:  # noqa: BLE001  单帧发布失败不阻断仿真
                logger.warning(f"vil_constraint publish failed: {exc}")
                return None
            self._seq += 1
            self._published += 1
            self._last_publish_sim = float(sim_time)
            return message

    # ── 内部 ────────────────────────────────────────────────────────────────

    def _evaluate(self, snapshot: dict[str, Any]) -> Optional[dict[str, Any]]:
        """由度量快照生成约束（无风险返回 None）。

        优先级：虚拟危险区 > TTC stop > TTC/THW warn。
        """
        zone = snapshot.get("danger_zone")
        if isinstance(zone, dict):
            try:
                x = float(zone["x"])
                y = float(zone["y"])
            except (KeyError, TypeError, ValueError):
                zone = None
            else:
                radius = float(zone.get("radius_m", _ZONE_RADIUS_M))
                return {
                    "constraint_type": "danger_zone",
                    "zone": {
                        "x": x,
                        "y": y,
                        "radius_m": max(0.0, radius),
                        "frame": "carla",
                    },
                    "level": str(zone.get("level", "warn")),
                    "reason": str(zone.get("reason", "virtual conflict zone"))[:256],
                }
        ttc = _optional_float(snapshot.get("ttc_s"))
        thw = _optional_float(snapshot.get("thw_s"))
        if ttc is not None and ttc < _TTC_STOP_S:
            return {
                "constraint_type": "speed_limit",
                "speed_limit_ms": 0.0,
                "level": "stop",
                "reason": f"TTC {ttc:.2f}s < {_TTC_STOP_S}s",
            }
        if (ttc is not None and ttc < _TTC_WARN_S) or (
            thw is not None and thw < _THW_WARN_S
        ):
            detail = (
                f"TTC {ttc:.2f}s" if ttc is not None and ttc < _TTC_WARN_S
                else f"THW {thw:.2f}s"
            )
            return {
                "constraint_type": "speed_limit",
                "speed_limit_ms": _WARN_SPEED_LIMIT_MS,
                "level": "warn",
                "reason": f"{detail} below warn threshold",
            }
        return None

    def _build_message(
        self, constraint: dict[str, Any], sim_time: float, step_id: Optional[int]
    ) -> dict[str, Any]:
        """组装契约消息（carla_vil_constraint.schema.json 1.0.0）。"""
        message: dict[str, Any] = {
            "schema_version": _SCHEMA_VERSION,
            "sim_id": self._sim_id,
            "vehicle_id": self._vehicle_id,
            "seq": self._seq,
            "sim_ts": sim_time,
            "step_id": int(step_id) if step_id is not None else 0,
            "calib_version": self._calib_version,
            "constraint_type": constraint["constraint_type"],
            "level": constraint["level"],
            "reason": constraint["reason"],
            "issued_at": time.time(),
            "ttl_ms": self._ttl_ms,
        }
        if self._run_id:
            message["run_id"] = self._run_id
        if constraint["constraint_type"] == "speed_limit":
            message["speed_limit_ms"] = constraint["speed_limit_ms"]
        else:
            message["zone"] = constraint["zone"]
        return message

    def _build_producer(self) -> Any:
        """惰性构建 kafka-python KafkaProducer（acks=1 低延迟）。"""
        from kafka import KafkaProducer  # noqa: PLC0415  可选依赖惰性导入

        return KafkaProducer(
            bootstrap_servers=self._kafka.bootstrap_servers.split(","),
            acks=1,
            linger_ms=5,
            retries=3,
            max_block_ms=1000,
            **self._security_kwargs,
        )


def _optional_float(value: Any) -> Optional[float]:
    """安全转 float（None/非法/非有限返回 None）。"""
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


__all__ = ["VILConstraintPublisher"]
