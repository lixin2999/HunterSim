"""场景执行平面（V2.4.0 执行面分离）。

``ExecutionPlane`` 是执行面的唯一入口：为实例租用 CARLA 引擎、加载地图、
切换同步模式并创建 ``SceneRunnerService``；释放时销毁运行器并归还引擎租约。
控制面（``api/runtime.py``）只做 HTTP 错误映射与实例状态流转，不再直接
操作 CARLA 世界。
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from hunter_sim.common.utils import get_logger
from hunter_sim.engine.carla_mailbox import get_mailbox
from hunter_sim.execution.engine_pool import EngineEndpoint, EnginePool
from hunter_sim.scene_runner.scene_runner_service import SceneRunnerService

logger = get_logger(__name__)

# 场景运行循环帧间隔（50Hz）
_DEFAULT_FIXED_DELTA_SECONDS = 0.02

#: 装配/释放类长事务在信箱上等端点空闲的上限（秒）。超时即明确失败：
#: 上一个场景的 tick 线程还在推世界时，绝不允许对同一个 world 发 ``load_world``
#: （旧行为是两个线程并发操作同一个 Client 连接 → 原生崩溃）。
_ASSEMBLY_MAILBOX_TIMEOUT_S = 30.0

# MapManager 解析器：按引擎端点返回 MapManager（None 表示该端点不可用）
MapManagerResolver = Callable[[EngineEndpoint], Optional[Any]]

#: 信箱未能执行时的哨兵 fallback（区分「执行了但返回 None」与「根本没执行」）
_NOT_EXECUTED = object()


class ExecutionUnavailable(RuntimeError):
    """执行面不可用（引擎被占用、端点无客户端或地图加载失败）。"""


def _tick_thread_owns_world(runner: Any) -> bool:
    """运行器的 tick 线程是否仍在持有 world（True = 本线程不得再发 CARLA 请求）。

    V3.5.6 ①：`destroy()` 只等待有限时间，返回后线程若仍存活，说明场景清理
    （传感器/Actor 销毁）尚未结束。此时释放线程再去 ``world.apply_settings``
    或 ``traffic_manager.set_synchronous_mode``，就是两个线程并发操作同一个
    CARLA Client 连接（非线程安全），现场表现为进程无 traceback 原生退出
    （0xC0000409 / 0xC00000FD）。读不到状态时按「不持有」处理，不阻断释放。
    """
    if runner is None:
        return False
    try:
        return bool(getattr(runner, "is_running", False))
    except Exception:  # noqa: BLE001  桩对象属性异常不影响释放主流程
        return False


def _world_map_id(world: Any, fallback: str) -> str:
    """读取世界实际地图 ID（CARLA 返回 ``/Game/Maps/Town03`` 取末段）。

    Mock/受限 world 无 ``get_map`` 时回退到请求地图，不阻断装配。
    """
    try:
        name = str(world.get_map().name)
    except Exception:  # noqa: BLE001  地图名不可读不影响主流程
        return fallback
    tail = name.rstrip("/").split("/")[-1] if name else ""
    return tail or fallback


class ExecutionPlane:
    """场景执行平面。

    V2.6.0 锁粒度拆分：注册表互斥（``lock``，与 API 层共享）只保护字典
    读写与租约领取；耗时的 ``load_world``/同步模式切换/运行器销毁在
    **引擎级锁**（按端点 host:rpc_port 懒创建）下执行，不同引擎的实例
    装配可并行，同一端点的 CARLA 操作仍串行为单线程（CARLA Client 非线程安全）。

    Args:
        pool: 引擎租约池。
        map_manager_resolver: 端点 → MapManager 解析器（测试/多引擎实现注入点）。
        runner_factory: 运行器工厂（默认 SceneRunnerService）。
        lock: 注册表互斥锁（与 API 层共享同一把锁，保护运行器注册表）。
        fixed_delta_seconds: 同步模式固定步长。
        runners: 复用的运行器注册表（与 ``app.state.scene_runners`` 同对象）。
        cloud_settings: 可选 CloudSettings（启用时为每个实例创建独立 SimDataProducer）。
    """

    def __init__(
        self,
        pool: EnginePool,
        map_manager_resolver: MapManagerResolver,
        runner_factory: Callable[..., Any] = SceneRunnerService,
        lock: Optional[threading.RLock] = None,
        fixed_delta_seconds: float = _DEFAULT_FIXED_DELTA_SECONDS,
        runners: Optional[dict[str, Any]] = None,
        cloud_settings: Optional[Any] = None,
    ) -> None:
        self._pool = pool
        self._resolve_map_manager = map_manager_resolver
        self._runner_factory = runner_factory
        self._registry_lock = lock or threading.RLock()
        self._fixed_delta_seconds = fixed_delta_seconds
        self._runners: dict[str, Any] = runners if runners is not None else {}
        self._runner_engines: dict[str, str] = {}
        # 实例 → (world, traffic_manager)：释放时用于恢复异步模式，避免 CARLA
        # 停在同步模式等待 tick（场景结束后表现为模拟器卡死）
        self._cleanup_info: dict[str, tuple[Any, Any]] = {}
        # 实例 → 端点 key：与 _cleanup_info 同命期，供收尾时定位应走哪个信箱
        self._cleanup_engines: dict[str, str] = {}
        # 端点 key → 引擎级装配/销毁锁（在注册表锁内懒创建，避免建锁竞态）
        self._engine_locks: dict[str, threading.RLock] = {}
        # V2.9.0：在途装配计数与取消标记（解决"装配窗口内销毁实例"的泄漏竞态）
        self._assembling: dict[str, int] = {}
        self._cancelled: set[str] = set()
        # V2.10.0：平台发布相关
        self._cloud_settings = cloud_settings
        # V2.12.0：producer 字典独立互斥锁（创建需建连，不可在注册表锁内做）
        self._producer_lock: threading.RLock = threading.RLock()
        self._cloud_producers: dict[str, Any] = {}  # sim_id -> SimDataProducer
        self._instance_sim_ids: dict[str, str] = {}  # instance_id -> sim_id

    @property
    def pool(self) -> EnginePool:
        """引擎租约池（供快照/排障）。"""
        return self._pool

    @property
    def runners(self) -> dict[str, Any]:
        """实例 → 场景运行器注册表（与 ``app.state.scene_runners`` 同对象）。"""
        return self._runners

    @property
    def active_engine_count(self) -> int:
        """当前被占用的引擎端点数。"""
        return self._pool.active_count

    def ensure_runner(
        self,
        instance: Any,
        on_state_change: Optional[Callable[..., None]] = None,
        on_event: Optional[Callable[..., None]] = None,
        runner_hooks: Optional[dict[str, Any]] = None,
    ) -> Any:
        """确保实例已装配运行器并返回（可能触发地图加载，阻塞）。

        锁分层（V2.6.0）：注册表锁内完成重复检查与租约领取（短临界区），
        随后仅持有该端点的引擎锁执行慢速 CARLA 操作；多引擎部署时
        不同端点的装配互不阻塞。

        Args:
            instance: 仿真实例（需含 sim_instance_id/map_id/carla_* 字段）。
            on_state_change: 场景状态变化回调（持久化/推送）。
            on_event: 场景事件回调。
            runner_hooks: 额外运行器关键字参数（VIL pose_driver/sample_sink 等）。

        Returns:
            SceneRunnerService（或注入的运行器）。

        Raises:
            ExecutionUnavailable: 引擎被占用、端点无客户端或地图加载失败。
        """
        instance_id = instance.sim_instance_id
        with self._registry_lock:
            existing = self._runners.get(instance_id)
            if existing is not None:
                return existing

            endpoint = self._endpoint_of(instance)
            try:
                lease = self._pool.acquire(instance_id, endpoint, instance.map_id)
            except Exception as exc:  # EngineUnavailable 等 → 统一为执行面不可用
                raise ExecutionUnavailable(str(exc)) from exc
            engine_lock = self._engine_lock(lease.endpoint.key)
            # V2.9.0：登记在途装配，让并发 release()（实例销毁）能取消本次慢装配
            self._assembling[instance_id] = self._assembling.get(instance_id, 0) + 1
            self._cancelled.discard(instance_id)

        # 慢操作（load_world 可达 10~30s）在注册表锁外、引擎锁内执行
        try:
            with engine_lock:
                # 同实例并发调用在等锁期间可能已被先者装配：事后再查一次避免重复 load
                with self._registry_lock:
                    raced = self._runners.get(instance_id)
                    if raced is not None:
                        # 早退也要释放装配名额（否则 release() 会误判仍有在途装配）
                        self._release_assembly_slot(instance_id)
                if raced is not None:
                    return raced
                map_manager = self._resolve_map_manager(lease.endpoint)
                if map_manager is None:
                    raise ExecutionUnavailable(
                        f"No CARLA client available for engine '{lease.endpoint.key}' "
                        f"(target {lease.endpoint.host}:{lease.endpoint.rpc_port})"
                    )
                # V3.6.0：load_world / apply_settings / TM 切换全部经端点信箱串行派发。
                # 引擎锁只能串行化 plane 自己的调用，盖不到 tick 线程；信箱才补上这一块。
                # allow_queue=False：装配是「独占端点的长事务」，宁可等锁超时失败，
                # 也不能把 load_world 排进上一个场景 tick 循环里执行。
                mailbox = get_mailbox(lease.endpoint.key)
                world = mailbox.run_required(
                    map_manager.load_map,
                    instance.map_id,
                    name="load_world",
                    timeout=_ASSEMBLY_MAILBOX_TIMEOUT_S,
                    allow_queue=False,
                )
                sync_enabled = bool(
                    mailbox.run_required(
                        self._configure_world,
                        world,
                        name="configure_world",
                        timeout=_ASSEMBLY_MAILBOX_TIMEOUT_S,
                        allow_queue=False,
                    )
                )
                traffic_manager = (
                    mailbox.run_required(
                        self._configure_traffic_manager,
                        map_manager,
                        lease.endpoint.tm_port,
                        name="configure_traffic_manager",
                        timeout=_ASSEMBLY_MAILBOX_TIMEOUT_S,
                        allow_queue=False,
                    )
                    if sync_enabled
                    else None
                )
                # P2-14：以事实加载的地图登记端点地图，下次调度才能命中亲和
                self._pool.note_loaded_map(
                    lease.endpoint.key, _world_map_id(world, instance.map_id)
                )
                self._cleanup_info[instance_id] = (world, traffic_manager)
                self._cleanup_engines[instance_id] = lease.endpoint.key
                runner_kwargs = self._runner_kwargs(instance, runner_hooks)
                runner_kwargs.setdefault("traffic_manager", traffic_manager)
                runner_kwargs.setdefault("traffic_manager_port", lease.endpoint.tm_port)
                runner_kwargs.setdefault("engine_key", lease.endpoint.key)
                runner = self._runner_factory(
                    world,
                    on_state_change=on_state_change,
                    on_event=on_event,
                    **runner_kwargs,
                )
        except ExecutionUnavailable:
            with self._registry_lock:
                self._release_assembly_slot(instance_id)
                self._cancelled.discard(instance_id)
            self._restore_world_async(instance_id)
            self._pool.release(instance_id)
            raise
        except Exception as exc:
            with self._registry_lock:
                self._release_assembly_slot(instance_id)
                self._cancelled.discard(instance_id)
            self._restore_world_async(instance_id)
            self._pool.release(instance_id)
            raise ExecutionUnavailable(
                f"Failed to assemble scene runtime on engine "
                f"'{lease.endpoint.key}' for map '{instance.map_id}': {exc}"
            ) from exc

        cancelled = False
        with self._registry_lock:
            # 递减与“查取消/登记运行器”必须同一临界区，否则存在毫秒级竞态窗口
            self._release_assembly_slot(instance_id)
            if instance_id in self._cancelled:
                self._cancelled.discard(instance_id)
                cancelled = True
            else:
                self._runners[instance_id] = runner
                self._runner_engines[instance_id] = lease.endpoint.key

        if cancelled:
            # V2.9.0：装配期间实例已被销毁/释放——丢弃刚建好的运行器与租约，
            # 避免“实例已不存在但仍占引擎/仍在 tick”的泄漏
            self._pool.release(instance_id)
            self._close_producer_for_instance(instance_id)
            with engine_lock:
                try:
                    runner.destroy()
                except Exception as exc:  # noqa: BLE001  取消路径的销毁失败不阻断
                    logger.warning(f"Cancelled runner destroy failed for {instance_id}: {exc}")
                # 恢复到异步模式，否则端点上的世界会等待已不存在的 tick 线程
                self._restore_world_async(instance_id)
            logger.info(f"Execution plane assembly cancelled: instance={instance_id}")
            raise ExecutionUnavailable(
                f"Scene assembly cancelled: instance '{instance_id}' was released while loading"
            )

        logger.info(
            f"Execution plane assembled: instance={instance_id}, "
            f"engine={lease.endpoint.key}, map={instance.map_id}"
        )
        return runner

    def release(self, instance_id: str) -> bool:
        """释放实例运行器并归还引擎租约，返回是否确实释放。

        V2.12.0：同时关闭该实例的 ``SimDataProducer``（否则每个实例会泄漏
        一条 Kafka 连接与有界重投缓冲，长时间运行后连接数单调增长）。
        """
        with self._registry_lock:
            # V2.9.0：若有在途装配，登记取消标记；装配完成时自弃运行器与租约
            if self._assembling.get(instance_id):
                self._cancelled.add(instance_id)
            assembling = bool(self._assembling.get(instance_id))
            runner = self._runners.pop(instance_id, None)
            engine_key = self._runner_engines.pop(instance_id, None)
            released = self._pool.release(instance_id)
            engine_lock = self._engine_locks.get(engine_key) if engine_key else None
        # 收尾每一步都落 INFO：CARLA 原生 fail-fast 会让进程直接退出，
        # 只能靠最后一条日志判定崩在释放前还是释放中（V3.5.4 现场即如此）
        logger.info(
            f"Execution plane releasing: instance={instance_id}, "
            f"runner={'yes' if runner is not None else 'no'}"
        )
        self._close_producer_for_instance(instance_id)
        # 装配在途时由 ensure_runner 的取消路径在引擎锁内完成销毁/异步恢复，
        # 避免这里无锁操作仍在使用中的 world
        if runner is None and (assembling or instance_id not in self._cleanup_info):
            return released

        # 销毁场景 Actor 同样是 CARLA 操作：在同一引擎锁下与后续装配串行，
        # 避免“旧运行器还在销毁、新实例已在同端点 load_world”的并发
        def _destroy() -> None:
            if runner is not None:
                try:
                    runner.destroy()
                except Exception as exc:  # noqa: BLE001  释放失败不应阻塞实例销毁
                    logger.warning(f"Scene runtime release failed for instance {instance_id}: {exc}")
            if _tick_thread_owns_world(runner):
                # 运行循环退出前已自行把世界恢复异步（_run_loop 的收尾第一步），
                # 因此这里跳过世界操作不会把 CARLA 留在同步模式等待 tick
                self._forget_cleanup_info(instance_id)
                logger.warning(
                    "Execution plane release deferred: instance=%s, "
                    "world left to scene tick thread (no concurrent CARLA calls)",
                    instance_id,
                )
                return
            # runner.destroy() 已 join tick 线程；此时把世界/TM 恢复异步模式，
            # 否则端点上的 CARLA 会停在同步模式等待永远不会到来的 tick
            self._restore_world_async(instance_id)

        if engine_lock is not None:
            with engine_lock:
                _destroy()
        else:
            _destroy()
        logger.info(f"Execution plane released: instance={instance_id}")
        return runner is not None or released

    def release_all(self) -> int:
        """释放全部运行器（服务关停），返回释放数量。"""
        with self._registry_lock:
            instance_ids = list(self._runners)
        released = 0
        for instance_id in instance_ids:
            if self.release(instance_id):
                released += 1
        return released

    def get_runner(self, instance_id: str) -> Any | None:
        """查询已装配运行器（未装配返回 None）。"""
        with self._registry_lock:
            return self._runners.get(instance_id)

    def heartbeat(self, instance_id: str) -> bool:
        """为存活运行器续一次引擎心跳（V2.7.0 P1-7）。

        仅当运行器存在且 ``is_running`` 为真时才续租；线程已死的僵尸运行器
        不会刷新心跳，租约因而逐渐变旧并被 ``/execution`` 标为 ``stale``。
        不支持 ``is_running`` 的运行器（测试桩）按存活处理，避免误伤。
        """
        with self._registry_lock:
            runner = self._runners.get(instance_id)
            if runner is None:
                return False
            # V2.10.0：存活判定与取运行器同属注册表临界区，避免释放/替换竞态
            alive = getattr(runner, "is_running", True)
            try:
                alive = bool(alive)
            except Exception:  # noqa: BLE001  is_running 不应抛；防御性按存活处理
                alive = True
        return self._pool.renew(instance_id) if alive else False

    def renew_live_leases(self) -> int:
        """对当前全部存活运行器批量续租（健康巡检周期调用），返回续租数。"""
        with self._registry_lock:
            instance_ids = list(self._runners)
        return sum(1 for iid in instance_ids if self.heartbeat(iid))

    def stale_instance_ids(self) -> list[str]:
        """返回心跳已超时的租约对应实例 ID（不区分运行器是否存活）。

        V2.10.0：新 docstring 与实现对齐；存活性由 ``heartbeat`` 负责
        （存活运行器会持续续租，因此不会出现在这里）。
        """
        return [lease.instance_id for lease in self._pool.stale_leases()]

    def endpoint_key_of(self, instance_id: str) -> str:
        """实例当前占用的端点 key（无租约时返回空串，P2-14）。"""
        with self._registry_lock:
            cached = self._runner_engines.get(instance_id)
        if cached:
            return str(cached)
        lease = self._pool.get(instance_id)
        if lease is not None:
            return lease.endpoint.key
        return ""

    def map_conflict(
        self, endpoint_key: str, holder_instance_id: str, target_map_id: str
    ) -> tuple[str, str]:
        """端点地图冲突检查（P2-14：从全局单地图下沉到端点级）。

        仅当端点被**其他**实例活跃占用且已加载地图与目标地图不同时返回冲突。

        Returns:
            ``(冲突占用者实例 ID, 端点已加载地图)``；无冲突时为 ``("", "")``。
        """
        if not endpoint_key:
            return "", ""
        lease = self._pool.lease_of(endpoint_key)
        if lease is None or lease.instance_id == holder_instance_id:
            return "", ""
        loaded = self._pool.loaded_map_of(endpoint_key)
        if loaded and loaded != target_map_id:
            return lease.instance_id, loaded
        return "", ""

    def force_release(self, instance_id: str) -> bool:
        """管理强制回收：释放运行器与引擎租约（用于僵尸持有者，P1-7）。

        与 ``release`` 的区别：即使运行器对象不存在也强制归还租约（僵尸清理）。
        """
        released = self.release(instance_id)
        pool_released = self._pool.release(instance_id)
        return released or pool_released

    def lease_of(self, instance_id: str) -> Any | None:
        """实例当前引擎租约（无租约返回 None，V2.9.0 回收前判定）。"""
        return self._pool.get(instance_id)

    def is_stale_lease(self, instance_id: str) -> bool:
        """实例租约是否已心跳超时（僵尸持有者；无租约或未启用心跳时为 False）。"""
        return bool(self._pool.is_stale(instance_id))

    def _release_assembly_slot(self, instance_id: str) -> None:
        """递减在途装配计数（调用方必须持注册表锁）。"""
        pending = self._assembling.get(instance_id, 0) - 1
        if pending > 0:
            self._assembling[instance_id] = pending
        else:
            self._assembling.pop(instance_id, None)

    def snapshot(self) -> dict[str, Any]:
        """执行面快照（引擎、租约、运行器）。"""
        payload = self._pool.snapshot()
        with self._registry_lock:
            payload["runners"] = [
                {
                    "instance_id": instance_id,
                    "engine": self._runner_engines.get(instance_id),
                }
                for instance_id in self._runners
            ]
        return payload

    def _engine_lock(self, endpoint_key: str) -> threading.RLock:
        """获取（必要时创建）端点对应的引擎级锁（调用方已持注册表锁）。"""
        return self._engine_locks.setdefault(endpoint_key, threading.RLock())

    @staticmethod
    def _endpoint_of(instance: Any) -> EngineEndpoint:
        """从实例字段构造引擎端点（缺省回退本地 2000）。"""
        rpc_port = int(getattr(instance, "carla_rpc_port", 2000))
        stream_port = int(getattr(instance, "carla_stream_port", rpc_port + 1))
        tm_port = int(getattr(instance, "carla_tm_port", 8000))
        return EngineEndpoint(
            host=str(getattr(instance, "carla_host", "127.0.0.1")),
            rpc_port=rpc_port,
            stream_port=stream_port,
            tm_port=tm_port,
        )

    def _configure_world(self, world: Any) -> bool:
        """把世界切换到同步模式（固定 50Hz），返回是否成功。

        Returns:
            True 表示世界已进入同步模式；False 表示读取/应用设置失败
            （调用方应跳过 Traffic Manager 同步设置）。
        """
        try:
            settings = world.get_settings()
        except Exception as exc:  # noqa: BLE001  Mock/受限 world 无设置接口
            logger.warning(f"Cannot read world settings: {exc}")
            return False
        if settings is None:
            return False
        try:
            settings.synchronous_mode = True
            settings.fixed_delta_seconds = self._fixed_delta_seconds
            # V3.12.6：显式关闭物理子步进——只写 sync + fixed_delta 会继承服务器残留
            # 的 substepping=True（如外部诊断脚本遗留），改变接触解算、污染场景物理。
            # （V3.12.7 复核：诊断脚本 elapsed/tick=2×fixed_delta 在 substepping=False
            # 下仍出现（frame/tick=2.00），卡滞主因不在此，而是 EMA 刹车残留尾巴。）
            settings.substepping = False
            world.apply_settings(settings)
            logger.info(
                f"World switched to synchronous mode ({1.0 / self._fixed_delta_seconds:.0f}Hz)"
            )
            return True
        except Exception as exc:  # noqa: BLE001  同步模式失败时退回异步推进
            logger.warning(f"Cannot enable synchronous mode: {exc}")
            return False

    def _configure_traffic_manager(self, map_manager: Any, tm_port: int) -> Any:
        """把 Traffic Manager 同步到世界的同步模式。

        世界进入同步模式后，Traffic Manager 若仍处于异步模式，所有
        ``set_autopilot(True)`` 的车辆会停在原地等待世界 tick。这里通过
        ``client.get_trafficmanager(port)`` 取 TM 并显式开启同步模式。

        Returns:
            Traffic Manager 实例；不可用时返回 None（场景仍可运行，
            仅 autopilot 车辆可能静止）。
        """
        try:
            traffic_manager = map_manager.get_traffic_manager(tm_port)
        except Exception as exc:  # noqa: BLE001  旧版/受限客户端不支持 TM
            logger.warning(f"Traffic Manager unavailable (port={tm_port}): {exc}")
            return None
        try:
            traffic_manager.set_synchronous_mode(True)
            logger.info(f"Traffic Manager switched to synchronous mode (port={tm_port})")
        except Exception as exc:  # noqa: BLE001  TM 同步失败不阻断场景装配
            logger.warning(f"Cannot enable Traffic Manager synchronous mode: {exc}")
        return traffic_manager

    def _forget_cleanup_info(self, instance_id: str) -> None:
        """丢弃实例的世界/TM 句柄（**不向 world 发任何请求**）。

        tick 线程仍持有世界时，释放线程不得再用缓存句柄；但登记必须清掉，
        否则会把已失效的 world/traffic_manager 长期握在字典里（内存与连接泄漏）。
        """
        self._cleanup_info.pop(instance_id, None)
        self._cleanup_engines.pop(instance_id, None)

    def _restore_world_async(self, instance_id: str) -> None:
        """把实例对应的世界与 Traffic Manager 恢复为异步模式（经端点信箱）。

        场景结束后若世界仍停留在同步模式，CARLA 会等待 ``world.tick()``，
        表现为模拟器无响应（后续 ``load_map`` 超时）。释放路径必须恢复。

        拿不到端点时不硬撞：投递给 owner 线程代执行，并留下 WARNING。
        """
        info = self._cleanup_info.pop(instance_id, None)
        engine_key = self._cleanup_engines.pop(instance_id, "")
        if info is None:
            return
        world, traffic_manager = info

        def _apply() -> None:
            if traffic_manager is not None:
                try:
                    traffic_manager.set_synchronous_mode(False)
                except Exception as exc:  # noqa: BLE001  TM 可能已随世界失效
                    logger.debug(f"Restore Traffic Manager async failed: {exc}")
            try:
                settings = world.get_settings()
                if settings is not None:
                    settings.synchronous_mode = False
                    settings.fixed_delta_seconds = 0.0
                    world.apply_settings(settings)
                    logger.info(f"World restored to asynchronous mode: instance={instance_id}")
            except Exception as exc:  # noqa: BLE001  世界可能已被重置/销毁
                logger.debug(f"Restore world async failed for {instance_id}: {exc}")

        mailbox = get_mailbox(engine_key or "default")
        executed = mailbox.run(
            _apply, name="restore_world_async", fallback=_NOT_EXECUTED
        )
        if executed is _NOT_EXECUTED:
            if mailbox.submit(_apply, name="restore_world_async"):
                logger.info(
                    f"Restore world async queued for CARLA owner thread: instance={instance_id}"
                )
            else:
                logger.warning(
                    f"Restore world async skipped (engine busy): instance={instance_id}; "
                    "the world may stay in synchronous mode until the next assembly"
                )

    # ── V2.10.0 平台发布工厂辅助 ──────────────────────────────────────

    def _runner_kwargs(
        self, instance: Any, runner_hooks: Optional[dict[str, Any]]
    ) -> dict[str, Any]:
        """合并平台发布参数与调用方注入的运行器钩子（VIL 等）。"""
        kwargs = self._build_runner_kwargs(instance)
        if runner_hooks:
            kwargs.update(runner_hooks)
        return kwargs

    def producer_for_sim_id(self, sim_id: str) -> Any | None:
        """按 sim_id 取已接入的 ``SimDataProducer``（未启用/未创建返回 None）。"""
        if not sim_id:
            return None
        with self._producer_lock:
            return self._cloud_producers.get(sim_id)

    def producer_for_instance(self, instance_id: str) -> Any | None:
        """按实例 ID 取 ``SimDataProducer``（未启用/未创建返回 None）。"""
        with self._producer_lock:
            sim_id = self._instance_sim_ids.get(instance_id)
        return self.producer_for_sim_id(sim_id) if sim_id else None

    def _build_runner_kwargs(self, instance: Any) -> dict[str, Any]:
        """为 SceneRunnerService 构造平台发布相关关键字参数。

        若 ``cloud_settings`` 未启用或为 None，返回空字典（不注入任何平台参数）。
        否则为当前实例创建/复用独立的 ``SimDataProducer``，并返回 sim_id 等字段。
        """
        sim_id = getattr(instance, "sim_id", "") or instance.sim_instance_id
        kwargs: dict[str, Any] = {
            "sim_id": sim_id,
            "vehicle_id": getattr(instance, "vehicle_id", ""),
            "scene_id": getattr(instance, "scene_id", ""),
        }
        if self._cloud_settings is None or not self._cloud_settings.enabled:
            return kwargs

        # 周期上报间隔来自 CloudSettings（不硬编码在运行器中）
        kwargs["status_interval_s"] = float(
            getattr(self._cloud_settings, "status_report_interval_s", 1.0)
        )
        kwargs["telemetry_interval_s"] = float(
            getattr(self._cloud_settings, "telemetry_proxy_interval_s", 0.1)
        )

        # 建连是慢操作：在 producer 锁内完成，避免阻塞注册表临界区
        with self._producer_lock:
            producer = self._cloud_producers.get(sim_id)
            if producer is None:
                from hunter_sim.cloud.sim_data_producer import SimDataProducer  # noqa: PLC0415

                producer = SimDataProducer(self._cloud_settings, sim_id=sim_id)
                producer.connect()
                self._cloud_producers[sim_id] = producer
            self._instance_sim_ids[instance.sim_instance_id] = sim_id
        kwargs["sim_data_producer"] = producer
        return kwargs

    def close_cloud_producer(self, sim_id: str) -> None:
        """关闭并移除指定 sim_id 的 SimDataProducer（按 sim_id 释放）。"""
        with self._producer_lock:
            producer = self._cloud_producers.pop(sim_id, None)
        self._close_producer(sim_id, producer)

    def _close_producer_for_instance(self, instance_id: str) -> None:
        """按实例 ID 关闭并移除其 SimDataProducer（实例释放/装配取消路径）。"""
        with self._producer_lock:
            sim_id = self._instance_sim_ids.pop(instance_id, None)
            producer = self._cloud_producers.pop(sim_id, None) if sim_id else None
        if sim_id is not None:
            self._close_producer(sim_id, producer)

    @staticmethod
    def _close_producer(sim_id: str, producer: Any) -> None:
        """关闭 producer（None 或关闭失败均不抛）。"""
        if producer is None:
            return
        try:
            producer.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"Closing SimDataProducer[{sim_id}] failed: {exc}")


__all__ = ["ExecutionPlane", "ExecutionUnavailable", "MapManagerResolver"]
