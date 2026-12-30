# HunterSim 发布说明

> 本文件采用**追加式**版本记录：新增版本时追加新章节，不修改历史内容。
>
> **版本号与条目规则（自 V3.4.1 起执行）**
> 1. **每次改动都必须新增发布条目**：无论是功能开发还是问题修复，均不得合并进已有版本章节，也不得改写历史内容。
> 2. **功能新增或功能变更**：版本号在**第二位（minor）**递增，第三位归零（例：`3.4.1` → `3.5.0`）。
> 3. **问题修复或功能完善**：版本号在**第三位（patch）**递增（例：`3.4.0` → `3.4.1`）。
> 4. 新条目需同步更新 `pyproject.toml` 的 `version`，并在条目中写明「验证（测试/mypy/flake8）」与「分发」tag。
> 5. 每条发布必须同步更新**文档四件套**：`README.md`（当前版本 + 能力清单）、`user_manual.md`（端点数/面板行为/FAQ）、`deployment_and_operations.md`（升级章节）、`docs/单机部署指南.md`（版本头 + 排障表），缺一不算发版完成。

---

## V2.0.0 — HunterSim 架构重构版

**发布日期**：2026-09-30
**版本定位**：依据《HunterSim_AI辅助开发提示词工程》规范，从旧采集/处理架构**从零重构**为 CARLA + ROS2 + FastAPI 的 VIL/SIL/Replay 虚拟仿真平台。

### 概览

HunterSim 2.0.0 是一次彻底的重写，围绕 **HUNTER SE 自动驾驶底盘车**（820×640×310 mm / 60 kg / 轴距 0.46 m / 后驱阿克曼 / 最大 4.8 m/s）建立三层 C/S 架构：接口层（FastAPI）、服务层（业务编排，可独立单测）、引擎层（CARLA 原子能力封装）。旧架构模块（acquisition / processing / evaluation-legacy / container 等）已整体移除。

### 新增能力

- **三种运行模式**：VIL（车辆在环）、SIL（软件在环 / 场景驱动）、REPLAY（数据回放）。
- **引擎层 `engine/`**：`map_manager`（内置 8 幅 Town 地图 + OpenDRIVE 自定义地图 + 地面高度查询）、`weather_manager`（8 种天气预设与渐变过渡）、`hunter_se_vehicle`（VIL `set_transform` / SIL `apply_control` 双模式控制器）、`vehicle_blueprint_generator`（HUNTER SE 蓝图与传感器安装位）、`coordinate_converter`（CARLA↔ROS↔车辆坐标）、`opendrive_parser`、`carla_server_config`（Windows 服务端启动参数与命令生成）、`check_environment`（GPU/CUDA/驱动/Python 环境校验）。
- **场景运行 `scene_runner/`**：`scene_config`（场景 JSON 契约）、`scene_validator`、`scene_converter`、`scene_state_manager`（状态机）、`event_detector`、`scenario_adapter`、`custom_scenario`。
- **虚实映射 `vil_mapper/`**：`telemetry_buffer`（环形缓冲）、`pose_extrapolator`（位姿外推）、`data_health_monitor`（延迟与健康监测）、`calibration_manager`（初始标定）、`state_visualizer`、`vil_data_consumer`、`vil_sync_service`（同步主循环）。
- **传感器仿真 `sensor_sim/`**：`sensor_factory`、`sensor_mount`、`data_converters`、`topic_mapper`（ROS2 话题映射）、`carla_ros_bridge`、`data_recorder`。
- **交通流 `traffic_sim/`**：`traffic_flow_manager`、`actor_behaviors`、`behavior_tree`、`walker_controller`、`trigger_conditions`。
- **回放与评估 `replay_service/` `eval_service/`**：数据加载、回放引擎、数字孪生；轨迹/舒适性/安全性/覆盖率四维评估与 S/A/B/C/D 评级。
- **资源编排 `resource_manager/`**：`instance_manager`（实例生命周期状态机）、`gpu_resource_pool`（按画质限制并发：low≤8 / medium≤4 / epic≤2）、`health_monitor`。

### 接口层（REST + WebSocket）

统一前缀 `/api/v1/sim`，响应体 `{code, message, data}`，HS256 JWT 鉴权（密钥 `API_JWT_SECRET`）：

- **健康/指标**：`/health`、`/health/live`、`/health/ready`、`/metrics`（Prometheus 文本格式）。
- **实例**：创建/列出/查询/启动/停止/暂停/恢复/销毁。
- **场景**：加载/状态/启动/停止/暂停/恢复/天气/标定/截图。
- **资源**：地图/车辆/天气预设/GPU 状态/用户配额。
- **实时推送**：`WS /ws/sim/{instance_id}/status`（订阅实例状态与遥测）。

### 配置

- `common/models.py` 聚合 pydantic `BaseSettings`，按前缀分组：`HUNTER_SIM_` / `CARLA_` / `KAFKA_` / `VIL_` / `API_` / `RESOURCE_`；优先级 环境变量 > `.env` > 默认值。
- `configs/` 提供 `weather_profiles.json`（8 预设）、`sensor_configs.json`（7 类传感器）、`scene_templates.json`（7 场景模板）、`traffic_config.json`（默认 + 5 档位）。

### 部署与可观测性

- `docker/`：多阶段 `Dockerfile`（setuptools builder + uvicorn/uvloop 运行时）、`docker-compose.yml`（Kafka + 仿真服务 + Prometheus + Grafana）、`prometheus.yml` 抓取 `/api/v1/sim/metrics`、Grafana 数据源自动配置。
- `k8s/`：`namespace` / `configmap` / `secret` / `deployment`（含 liveness/readiness 探针）/ `service`。
- 新增 `requirements.txt` 与修正 `pyproject.toml` 构建后端（`setuptools.build_meta` + `packages.find where=["src"]`）。

### 质量与工程规范

- **测试**：457 项单元 + 集成测试全绿；行覆盖率 **82.56%**（≥80% 门禁），分支覆盖率达标；CARLA/ROS2 依赖通过 `sys.modules` 桩注入，无引擎环境可运行。
- **工具链**：Ruff（lint）、mypy（类型）、pytest + coverage（`fail_under=80`）。
- 移除一次性脚手架脚本、空目录与调试产物；强化 `.gitignore`（Python/打包/虚拟环境/工具缓存/临时产物/仿真大文件）。

### 破坏性变更

- **完全替换 1.x 数据管道架构**：接口、配置模型、模块结构均不向后兼容。
- 依赖要求升级至 **Python 3.12 / CARLA 0.9.16 / ROS2 Humble / Kafka 3.6**。
- 评估/回放 API 语义随新架构重新定义，旧客户端需按 `user_manual.md` 迁移。

### 已知限制

- CARLA 服务端仅原生运行于 Windows；跨平台部署采用「Windows CARLA 主机 + 服务主机」双机方案。
- ROS2 / CARLA 相关引擎路径在无对应运行库时以桩覆盖，端到端联调需在真实环境验证。
- K8s 部署需集群已安装 NVIDIA GPU Operator；`k8s/secret.yaml` 中 `jwt_secret` 为占位值，上线前**必须替换**。

---

## V2.1.0 — 设计文档 V4.0 全面对齐版

**发布日期**：2026-09-30
**版本定位**：依据《Carla 仿真系统详细设计文档》V4.0 第 3–15 章逐条比对落地，补齐标准接口面（§12）、安全设计（§14）、性能目标与监控告警（§13/§15.4）、容器化 CARLA 引擎与 K8s GPU 编排（§15.1/§15.3），并按附录 B 统一地图上传与自定义地图引用契约。

### 接口层（对齐 §12 标准接口）

- **实例子资源标准化**：`GET /instances/{id}/status`（实时状态）、`POST /instances/{id}/scene`（场景下发 §12.4）、`POST /instances/{id}/weather`、`POST /instances/{id}/vil/calibrate`（odom↔map 标定 §12.3，请求体 `map_x/map_y/map_heading` + `odom_*`）、`GET /instances/{id}/screenshot`、`GET /instances/{id}/stream`（WebRTC 视频流地址，`API_STREAM_BASE_URL`）。
- **创建实例响应对齐 §12.2**：返回 `sim_instance_id`、`status`、`carla_server{host, rpc_port, stream_port}`、`stream_url`；请求体支持 `map`（兼容 `map_id`）、`vehicle_model`、大小写不敏感 `quality`、`replay_config` 回放窗口。
- **批量场景测试（§9.5/§11.2）**：新增 `POST /scenarios/batch` 注册多场景任务（后台执行器可注入 `app.state.scenario_batch_executor`），`GET /scenarios/{task_id}/report` 输出通过率与逐场景评估结果。
- 旧 `/scenes/*` 路由保留为兼容入口，内部实现与实例子资源共享。

### 安全设计（§14，全部默认启用）

- **权限分级**：创建/销毁实例要求 JWT 载荷 `role=admin`（缺失默认 `guest`），角色不足返回 `403`（code 1015）。
- **并发配额（§14.2）**：单用户默认 5 个实例（`RESOURCE_MAX_INSTANCES_PER_USER`）、全局 50 个；超限创建返回 `503`，销毁自动释放配额名额。
- **车辆模型白名单（§14.3）**：`vehicle_model` 必须在平台审核白名单（`SUPPORTED_VEHICLES` ∪ `hunter.se`）内，否则 `422`。
- **审计日志**：实例创建/启动/停止/销毁写入 `hunter_sim.audit` 结构化日志（action / user_id / target / detail）。
- **实例守护（§14.1）**：健康监控周期化——探针失败自动重启（≤ `RESOURCE_MAX_RETRY_COUNT` 默认 3 次，耗尽标记不可恢复），超时实例（默认 2h）自动回收；恢复健康后重试计数归零。
- **场景安全审核**：`scene_validator` 新增硬限制——自车速度 > 2× 物理极限（9.6 m/s）或交通参与者 > 200 判定为 error 拒绝加载。
- **地图上传安全**：`map_id` 白名单字符校验（防路径穿越）、文件大小 ≤ 50 MB、入库前 OpenDriveParser 解析审核，不合格即回滚删除。

### 资源仓库与自定义地图（§10.4 / 附录 B）

- `POST /maps/upload` 主形式改为 **multipart/form-data**（`file` + 可选 `map_id`，缺省从文件名推导），保留 JSON `{map_id, content}` 兼容形式。
- 自定义地图统一以 **`custom/{map_name}`** 引用：`GET /maps` 列表、上传响应 `reference` 字段、`MapManager.load_map` 前缀自动从 `resources/maps/custom` 导入并动态加载。
- 新增 `docker/Dockerfile.carla`（§15.3 CARLA 引擎镜像）、`hunter_assets/`（引擎镜像构建上下文占位）。

### 可观测性（§13.1 / §15.4）

- 新增 `GET /health/performance-targets`：输出 §13.1 六项性能目标（FPS≥30、VIL 端到端 <300ms、场景加载 <30s 等）与 §15.4 六项告警阈值。
- `/metrics` 扩展条件输出 gauge：`huntersim_carla_rpc_latency_seconds`、`huntersim_simulation_fps`、`huntersim_vil_latency_ms`、`huntersim_disk_usage_ratio`（由服务注册 `app.state` 后输出）。
- 新增 `docker/alerts.yml`：7 条 Prometheus 告警规则（RPC>5s、GPU 利用率>95% 持续 10min、显存>90%、FPS<20、VIL>500ms、磁盘>85%、实例数异常下降），`prometheus.yml` 已挂载 `rule_files`。

### 部署编排（§15.1 / §15.3）

- `docker-compose.yml` 新增 `carla-engine` profile 服务（NVIDIA Container Toolkit、端口 2000/2001、资源卷挂载）：`--profile carla up -d` 可在 Linux GPU 主机容器化运行 CARLA；`sim-service` 挂载 `resources/` 数据卷。
- `k8s/deployment.yaml` 新增 **CARLA GPU Deployment**（`nvidia.com/gpu: "1"`、`-RenderOffScreen`）与 **ReadWriteMany PVC**（500Gi 共享资源仓库），`sim-service` 挂载同一 PVC。

### 配置新增

| 环境变量 | 默认 | 说明 |
|----------|------|------|
| `RESOURCE_MAX_INSTANCES_PER_USER` | `5` | 单用户并发实例配额（§14.2） |
| `RESOURCE_MAX_INSTANCES_TOTAL` | `50` | 全局并发实例上限 |
| `RESOURCE_MAX_RETRY_COUNT` | `3` | 实例异常自动重启上限（§14.1） |
| `RESOURCE_HEALTH_CHECK_INTERVAL_SECONDS` | `10` | 健康巡检周期 |
| `RESOURCE_RESOURCES_DIR` | `resources` | 资源仓库根目录（§10.4.1） |
| `API_STREAM_BASE_URL` | `webrtc://localhost:8080` | WebRTC 视频流基础地址（§12.2） |

### 质量

- **测试**：557 项单元 + 集成测试全绿（较 2.0.0 新增约 100 项，覆盖安全权限、配额、监控周期、multipart 上传、批量场景、性能端点）；CARLA/ROS2 依赖仍通过桩注入，无引擎环境可运行。

### 兼容性说明

- 无破坏性变更：`/scenes/*` 旧路径、`map_id` 字段别名、JSON 上传形式均保留。
- **行为收紧**（升级需注意）：创建/销毁实例需 `role=admin` Token；单用户超过 5 个并发实例创建被拒（`503`）；非白名单 `vehicle_model` 拒绝（`422`）。

---

## V2.1.1 — PR 审查阻塞问题修复版（天气闭环 / 安全加固 / 配额账本）

**发布日期**：2026-10-01
**版本定位**：针对 V2.1.0 PR Review 判定的 A–F 六项阻塞问题逐项修复：打通天气设置到 CARLA 世界的端到端链路，统一天气刻度单一换算出口，收紧上传与数据查询安全边界，并将实例配额释放收敛为单一出口。

### 天气端到端闭环（§3.4.1）

- **天气接口改调真实实现**：`POST /instances/{id}/weather`（兼容 `/scenes/{id}/weather`）改为调用 `WeatherManager` 真实接口——预设分支 `set_preset` / `start_transition`，自定义分支以当前天气为基底合并显式字段后 `set_weather`；未知预设名返回 `422`；`transition_seconds=0` 立即生效；响应新增 `transitioning` 字段。
- **渐变真正生效**：`SceneRunnerService` 装配 `WeatherManager(world)` 并暴露 `weather_manager`，运行循环每 tick 调用 `update_transition()` 推进渐变（实例需处于 `running` 状态）。
- **实际下发 CARLA 世界**：`WeatherManager._apply_profile` 改为实例方法，构造 `carla.WeatherParameters` 并调用 `world.set_weather()`；无 carla 包（`ImportError`）或 CARLA 断连（`RuntimeError`）时记录警告降级，不再静默丢弃。
- **单一换算出口**：`scene_converter` 删除手工 `/100` 归一化，场景 JSON 天气字段与 API 同为 **0–100 统一刻度**，经 `WeatherProfile.to_carla_dict()` 唯一出口换算为 CARLA 参数，杜绝双刻度漂移。

### 安全加固（§10.4 / §14.2）

- **地图上传需 admin**：`POST /maps/upload` 纳入 `role=admin` 权限分级，非管理员返回 `403`（code 1015）。
- **路径穿越双重校验**：`map_id` / 自定义地图名改用 `re.fullmatch`（封堵尾换行绕过 `$` 锚的漏洞）；`MapManager` 加载 `custom/{name}` 追加 `resolve().is_relative_to()` 目录越界检查，非法名直接拒绝。
- **回放数据查询防注入**：`data_loader` PostgreSQL 路径引入表名白名单（`vehicle_telemetry`/`scene_events`）+ `psycopg2.sql.Identifier` 参数化表名；数据库连接改为 `try/finally` 确保关闭，消除连接泄漏。

### 配额账本闭环（§14.2）

- 配额释放收敛至 `SimInstanceManager.destroy_instance()` 唯一出口（锁内移除实例、锁外释放配额，无死锁环），同时覆盖 DELETE API、超时回收（§14.1）与异常销毁全部路径，杜绝漏放与重复释放。
- 创建实例失败路径补全：GPU/配额 `ResourceError` → 释放预留配额并返回 `503`；其他异常 → 释放配额后原样抛出。

### 质量

- **测试**：593 项单元 + 集成测试全绿（较 2.1.0 新增约 36 项：`world.set_weather` 下发断言、渐变/立即生效分支、未知预设 422、表名白名单、路径穿越参数化、上传 admin 403，以及建议级 G–T 行为断言如边沿闩锁、端口递增、触发帧时间基准、步长推导、任务归属 404 等）。
- **质量门禁**：mypy strict + flake8 零违规（`setup.cfg` 统一配置），覆盖率 `fail_under=80`。
- **测试桩对齐**：天气相关测试桩方法名与真实 `WeatherManager` 接口严格一致（`set_preset`/`set_weather`/`start_transition`/`current_profile`），并通过伪 `carla` 模块注入验证天气真正下发到世界。

### 行为变更（升级注意）

- `POST /maps/upload` 需 `role=admin` Token（原任意登录角色可上传）。
- 未知天气预设名返回 `422`（不再静默接受）。
- 天气渐变仅在场景运行循环推进（实例 `running`）期间生效。
- 批量任务报告查询增加归属校验，非属主 Token 查看他人任务返回 `404`。
- CARLA 启动参数：显卡选择由 `-gpu=` 改为 `-graphicsadapter=`；`-benchmark` 与同步定步模式互斥（默认关闭）。

### PR 审查建议级问题修复（G–T）

- **仿真行为正确性**：脚本化 Actor 行为改以触发时刻为时间基准（触发后相对时间，修复 cut_in 等延迟触发行为首帧进度跳变）；角速度单位边界规范化（内部 rad/s，CARLA `set_angular_velocity` 边界换算 deg/s，原直传差 57.3 倍）。
- **事件与日志防洪泛**：事件检测器改边沿触发（条件持续成立仅上报一次）+ 有界缓冲（默认 1000 条）；可视化绘制失败日志由 DEBUG 静吞改为限流 WARNING（同一上下文 30s 一条）。
- **降级健壮性**：无 carla 包环境 VIL 同步循环惰性导入降级，不再逐 tick 抛 `ModuleNotFoundError` 累加同步错误计数。
- **并发与资源回收**：健康监控共享集合全面加锁，过期/销毁实例自动注销，后台循环异常不再静默终止线程；批量场景任务表有界（1000）+ 锁内状态写 + 任务归属隔离（非创建者查看报告 404）。
- **生产装配主线打通**：`lifespan` 集中装配 `gpu_pool / instance_manager / scene_runners / map_manager / health_monitor`（only-if-absent，不覆盖测试/外部注入），`/health`、`/metrics`、实例与资源端点不再仅测试路径可达；CARLA 连通性/活跃实例数由健康监控周期刷新。
- **CARLA 启动与端口**：显卡选择参数修正为 `-graphicsadapter=`（旧 `-gpu=` 在 0.9.16 引擎不生效）；`-benchmark` 与同步定步模式互斥改为默认关闭；多实例 CARLA RPC/流端口按空闲对递增分配，避免 load_world 互相重置。
- **API 响应性**：场景加载/停止/天气/截图等含阻塞操作的路由改走 `asyncio.to_thread`，不再阻塞事件循环。
- **评估引擎**：帧步长从数据时间戳推导（中位数，回退 50Hz），不再三处硬编码 0.02；时间字段兼容规范名 `time_stamp` 与录制名 `timestamp`。
- **部署配置**：K8s 共享 PVC 显式指定 RWX `storageClassName`；`carla-engine` 改单副本（多副本会负载均衡到错误引擎）并新增 `carla-engine-svc` 集群内入口；Prometheus 补 `alerting` 段并新增 Alertmanager 服务与最小路由配置（`docker/alertmanager.yml`）；`Dockerfile.carla` 移除冗余 fastapi/uvicorn/kafka-python 依赖。

### 迁移说明（破坏性变更，升级前必读）

以下变更随 2.1.x 逐步引入，旧客户端/旧部署配置升级时需逐项确认：

1. **Kafka 消费组切换**：`KAFKA_GROUP_ID` 默认值由 `hunter_sim_consumer` 改为 `carla-vil`（对齐设计文档 §4.2.2）。切换后旧组 offset 不再继承（默认 `latest` 不重放）；多副本共用默认组会触发分区再平衡，生产建议按部署显式设置。
2. **`POST /instances` 响应体替换**：返回体改为标准 `InstanceResponse` 结构（`{code,message,data}` 包裹，data 含 `sim_instance_id/status/gpu_id/carla_host/carla_rpc_port` 等）；旧半结构化 dict 字段不再兼容。
3. **VIL 标定请求体改名**：`CalibrationRequest` 采用 `map_x / map_y / map_heading` + `odom_x / odom_y / odom_heading`（heading 为弧度）；旧字段名（`origin_*` 类）不再接受，缺失返回 422。
4. **交通配置改名**：`ignore_lane_change_rate`（比例 0–1）改为 `allow_lane_change`（布尔，默认 `true`）；`configs/traffic_config.json` 旧字段需手工替换，未知字段会被 pydantic 校验拒绝。
5. **ROS 话题前缀统一**：仿真侧话题统一为 `/carla/*`（如 `/carla/lidar_points`、`/carla/rgb_front/color/image_raw`），经 `TopicMapper` 映射实车话题；旧订阅/发布脚本需同步改话题名或改用映射接口。
6. **CARLA 启动参数变更**：自写启动脚本中 `-gpu=` 应改 `-graphicsadapter=`；如依赖 `-benchmark`，需确认运行于异步模式（同步定步下两者互斥）。

---

## V2.1.2 — CARLA 连通性可诊断 / `.env` 前缀配置修复

**发布日期**：2026-10-21
**版本定位**：修复实机部署中“CARLA 服务已在运行，`/health` 却长期 `degraded` 且响应不含任何原因”的问题——补齐探测失败原因链，区分“SDK 未安装 / 客户端初始化失败 / 目标不可达”；同时修复 `.env` 对 `CARLA_*/KAFKA_*/VIL_*/API_*/RESOURCE_*` 前缀既可能启动失败、也可能完全不生效的配置缺陷。

### 现场（实机现象）

- 服务主机 Windows（`192.168.1.103`，源码部署于 `D:\python\HunterSim`）：`CarlaUE4.exe` 正常运行，`Test-NetConnection 127.0.0.1 -Port 2000` 可通，`carla.Client(...).get_server_version()` 可返回版本。
- 但 `GET /health` 持续返回 `{"status":"degraded","carla_connected":false}`，`/health/ready` 为 `code=503`，`/metrics` 中 `huntersim_carla_connected 0`，响应体中没有任何原因说明。
- 服务进程由 `D:\python\HunterSim\.venv\Scripts\python.exe` 启动；验证 CARLA 用的解释器则是系统 Python（`...\Python312\Lib\site-packages\carla`）。

### 根因（已定位，实机复测见待办）

1. **解释器不一致**：服务跑在项目 venv，CARLA PythonAPI 安装在系统解释器；venv 内 `import carla` 失败 → `_assemble_services` 走 `ImportError` 降级分支，`carla_client=None`。
2. **不可自愈**：CARLA 客户端仅在 lifespan 装配一次，`_probe_carla(None)` 恒返回 `False`；CARLA 随后就绪也不会恢复，必须重启服务。
3. **无诊断输出**：`_probe_carla` 吞掉异常，不记录 `host:port` 与原因，`/health` 也不暴露，只能靠翻启动日志与猜测。
4. **`.env` 配置缺陷**：`.env` 写 `CARLA_HOST` 会被 `HunterSimSettings` 的 `extra=forbid` 判为非法键抛 `ValidationError`；嵌套分组未配置 `env_file`，文档宣称的 `.env` 优先级对上述前缀不成立。

### 修复内容

- **探测可诊断**：`_probe_carla` 改为返回 `(是否连通, 失败摘要)`；新增 `_refresh_carla_state` 统一刷新 `app.state.carla_connected / carla_probe_error / carla_probe_evaluated`，仅在**首次评估与状态翻转**时记录日志（含 `host:port` 与异常摘要，持续不可达不刷屏），失败摘要截断至 200 字符。
- **`/health` 新增字段**：`carla_sdk_installed`（服务解释器是否可导入 carla SDK）、`carla_probe_error`（探测目标 + 异常摘要，连通时为 `null`）；启动期即写入“SDK 未安装 / 客户端初始化失败”结论，无需等首个巡检周期。
- **启动健壮性**：`import carla` 成功但 `carla.Client(...)` 构造失败时不再阻断服务启动，降级为可诊断状态并记录 error 日志。
- **`.env` 前缀配置**：`CarlaSettings / KafkaSettings / VILSettings / APISettings / ResourceSettings` 增加 `env_file=".env"`，与 `HunterSimSettings` 统一 `extra="ignore"`；`.env` 中其他前缀与未知键不再触发校验错误，真实环境变量仍优先于 `.env`。

### 向后兼容

- `/health` 仅新增字段，`status / carla_connected / uptime_seconds / active_instances` 语义与取值不变。
- 配置读取由“部分键直接报错 / 部分前缀静默忽略”改为“按前缀生效”，环境变量优先级不变。

### 风险

- 若部署目录 `.env` 曾残留无效的 `CARLA_*` 配置，升级后将开始生效，需复核。
- 探测日志仅在首次评估与状态翻转时输出，长期断连不会每 10s 刷屏。

### 验证

- 新增单测：探测成功清空错误、失败记录 `host:port` 与异常类型、无 SDK 时给出安装提示、`/health` 暴露 `carla_probe_error`、`.env` 嵌套前缀生效 / 环境变量优先 / 未知键不崩溃。
- 质量门禁：`pytest` 601 项全绿；`mypy --strict` 71 个源文件无问题；`flake8` 无告警。

### 实机执行

- 待办（尚未在实机验证）：把 CARLA PythonAPI 装进**服务 venv** 后重启，复测 `/health` 是否转 `healthy`。

### 分发

- 镜像 tag 提升为 `hunter-sim:2.1.2`（`k8s/deployment.yaml`、部署手册已同步）；源码部署需同步 `src/`、`tests/` 并重启 uvicorn（`--workers 1`）。

### 待办

- [ ] `D:\python\HunterSim\.venv\Scripts\python.exe -m pip install "carla==0.9.16"`，用同一解释器验证 `get_server_version()`。
- [ ] 重启服务后复查：预期一个巡检周期（默认 10s）内 `carla_connected=true`、`carla_probe_error=null`、`/health/ready` 返回 `code=0`。
- [ ] （可选）后续版本增加“运行时补装 SDK 后自动重试导入”，避免必须重启。

---

## V2.2.0 — Windows 桌面仿真客户端 / ScenarioRunner / Windows Docker 编排 / HunterCore 接入

**发布日期**：2026-10-21
**版本定位**：面向 **HUNTER SE 车辆在环（VIL）/ 软件在环（SIL）** 实机测试训练，新增 **PySide6 原生 Windows 桌面仿真客户端**（对标 CarlaSceneX，进程内直连 CARLA 与 ScenarioRunner）、**Windows 单机全容器编排**（Docker Desktop + WSL2 + NVIDIA Container Toolkit，含 ROS2 Bridge 容器）与 **HunterCore 数据采集分析平台接入**（Kafka 遥测 Topic + MinIO bag 预签名直传，`192.168.31.35`）。纯新增能力，**向后兼容**，不改动既有 REST/服务层行为。

### 新增内容

- **配置模型（`common/models.py`）**：新增 `CloudSettings`（`env_prefix="HUNTER_CORE_"`：`enabled`/`vehicle_id`/`kafka_bootstrap`/`security_protocol`/`sasl_mechanism`/`sasl_username`/`sasl_password`/`ca_cert_path`/`telemetry_interval_s`/`telemetry_topic`/`event_topic`/`health_topic`/`gateway_url`/`jwt_token`/`rosbag_bucket`/`upload_timeout_s`）与 `GuiSettings`（`env_prefix="GUI_"`：`theme`/`default_map`/`stream_fps`/`scenario_runner_path`），聚合进 `HunterSimSettings.cloud` / `.gui`（`default_factory`）。
- **HunterCore 接入 `cloud/`（新包，非界面逻辑无 Qt/无引擎依赖）**：
  - `telemetry_mapper`：`VehicleState`/`Transform` → `telemetry.schema.json` 载荷（仅 required 六段，`additionalProperties=false`，heading 归一 [-π,π]），并提供 `build_health` / `build_event`（事件等级按 EVENT_LEVEL_BY_TYPE 自动映射，未知类型抛 `ValueError`）。
  - `telemetry_producer`：kafka-python `KafkaProducer`（SASL_SSL/SCRAM-SHA-512，key=vehicle_id，topic 模板 `{vehicle_id}` 解析），发送失败入有界缓冲（maxlen=1000），`flush()` 尽力重投；未启用/依赖缺失/构造失败整体降级 no-op，不阻断仿真。
  - `bag_uploader`：`httpx` 调 data-collector `POST /api/v1/data/files/presign` → 单次 PUT / 分片 PUT（>32MiB）→ `POST /api/v1/data/files/complete`（流式 size/md5/sha256）；解统一响应体 `{code,message,data}`，`code≠0` 抛 `UploadError`；缺 JWT/未启用降级 no-op。
  - `connector`：`CloudConnector` 聚合 producer+uploader，`start/stop/publish_state/publish_event/publish_health/upload_bag`；`publish_state` 按 `telemetry_interval_s` 节流。
- **桌面客户端 `gui/`（新包，PySide6 可选依赖，惰性导入）**：
  - `scenario_launcher`（无 Qt）：`ScenarioRunnerLauncher` 构建并管理官方 `scenario_runner.py` 子进程（`--host/--port/--trafficManagerPort/--timeout/[--sync]/--openscenario|--scenario/--waitForEgo`），`start/stop(terminate→kill)/read_output/is_running`，与既有 `scene_runner.scenario_adapter` 并存。
  - `sim_presets` / `camera_bridge` / `theme`（无 Qt）：传感器蓝图与安装位预置表、CARLA BGRA→RGB 帧转换（交换 R/B 通道 + 行序翻正）、深/浅 QSS 主题。
  - `sim_worker`：`SimWorker(QThread)` 独占 `carla.Client`，命令队列 + world tick 循环，所有阻塞 CARLA 调用仅在本线程；Qt 信号回推画面/状态/日志。
  - 面板与视图：连接/地图/Actor/传感器/控制/场景面板 + CARLA LIVE STREAM 画面 + 带时间戳日志；`main_window` 装配（QSplitter 左控制右画面+日志 + 状态栏 + 键盘 Manual 控制）；`app.main()` 入口（`python -m hunter_sim.gui.app` 或 `hunter-sim-gui`），无 PySide6 时提示而非崩溃。
- **Windows Docker 编排**：新增 `docker/docker-compose.windows.yml`（`carla-server` GPU 离屏 :2000/:2001/:8000 + `ros2-bridge` + `sim-management` :8080 + `kafka`）；既有 `docker/docker-compose.yml` 增补 `ros2-bridge`（profile `ros`），默认编排不变。
- **打包**：`pyproject.toml` 版本 2.2.0，新增 extras `gui`（PySide6）/`cloud`，`[project.scripts] hunter-sim-gui`，mypy overrides 增补 `PySide6.*`/`scenario_runner.*` 与 Qt-only 界面模块 `ignore_errors`，coverage 排除 Qt 界面组件；`requirements.txt` 增补可选依赖说明。

### 向后兼容

- 全为新增：`cloud/`、`gui/` 新包，`CloudSettings`/`GuiSettings` 默认 `enabled=false`/深色，不影响无 Qt/无 CARLA/未接入环境下的 `import hunter_sim` 与既有 REST/服务层行为。
- `scenario_adapter.py` 因新增 `scenario_runner.*` mypy override，移除一处冗余 `# type: ignore[import-not-found]`（运行行为不变）。

### 风险

- CARLA 官方镜像为 Linux，Windows 全容器需 WSL2 + NVIDIA Container Toolkit GPU 直通；桌面客户端与 `sim-management` 服务各自独立连 CARLA，同一 server 建议单控制端以避免并发写冲突。
- HunterCore 接入按契约命名 `hunter.{vehicle_id}.*` 与 data-collector presign/complete，不新增 Topic/字段；实机连通（Kafka SASL/MinIO/JWT）依赖 HunterCore 侧账号与 Topic 已开通。

### 验证

- 新增单测：`test_cloud_telemetry_mapper`（required 字段/无多余键/heading 归一/事件等级）、`test_cloud_producer`（topic 解析/key/缓冲重投/no-op）、`test_bag_uploader`（presign→PUT→complete/分片/`code≠0`/缺 JWT 降级）、`test_cloud_connector`（聚合/节流/no-op）、`test_scenario_launcher`（命令行构建/生命周期打桩）、`test_gui_logic`（预置位姿/分辨率→蓝图映射/BGRA→RGB/主题），扩展 `test_settings_env`（`HUNTER_CORE_`/`GUI_` 前缀生效 + 未知键忽略）。
- 质量门禁：`pytest` **635 项全绿**，覆盖率 **80.70%**（≥80 门禁）；`mypy src` 无问题（95 源文件）；`flake8 src tests` 无告警。

### 实机执行（待办，尚未实机验证）

- [ ] `pip install -e ".[gui]"` 并安装 CARLA 0.9.16 同版本 wheel，`hunter-sim-gui` 启动冒烟：连接本机/局域网 CARLA，加载 Town03、生成自车、挂载 RGB 相机出画面、Spawn/Manual(WASD)/Autopilot、启动 ScenarioRunner `.xosc`。
- [ ] `docker compose -f docker/docker-compose.windows.yml up -d`（Docker Desktop WSL2 + NVIDIA Container Toolkit）复测 `carla-server` GPU 直通与 `ros2-bridge` 话题桥接。
- [ ] 配置 `HUNTER_CORE_*` 凭据，验证 Kafka `SASL_SSL/SCRAM` 连通、遥测三 Topic 落数、bag presign→complete 成功。

### 分发

- 镜像 tag 提升 `hunter-sim:2.2.0`；桌面客户端随源码分发，`pip install -e ".[gui]"` 后 `hunter-sim-gui` 启动；`docker/docker-compose.windows.yml` 为 Windows 单机验证拓扑（非生产多并发编排）。

---

## V2.2.1 — 代码审查修复专题（桌面客户端实时画面 / 同步与线程生命周期 / HunterCore 遥测与上传健壮性）

**发布日期**：2026-10-21
**版本定位**：针对 V2.2.0 代码审查（CodeReview）判定的阻塞合入项（A-1/B-1/B-2/B-3/B-4/C-1/C-2/C-3）逐项修复，聚焦**桌面客户端实时画面真机可用性**、**同步模式与线程生命周期健壮性**、**HunterCore 遥测/上传链路的非阻塞与失败回捞**。纯缺陷修复，不改 V2.2.0 对外契约与 REST/服务层行为，**向后兼容**（`upload_bag` 返回类型变更见行为变更）。其中部分项（raw_data 取数、画面方向）需 CARLA 0.9.16 真机冒烟才能最终确认，已列入实机待办。

### 实时画面链路（`gui/camera_bridge` / `gui/sim_worker`）

- **A-1 `image_to_rgb_array` 取数属性名**：改为 `getattr(carla_image, "raw_data", None)` 优先取官方 `carla.Image.raw_data`，缺失时回退 `.data`（兼容旧版/桩）；真机不再因属性名不存在而 `AttributeError`（原被 `_on_frame` 的 `try/except` 吞掉，表现为永不出图 + 日志风暴）。
- **B-1 相机回调传 sensor id**：`carla.Image` 不携带 actor id，原 `sensor.listen(self._on_frame)` + `image.actor_id` 真机必抛 `AttributeError`。改为闭包绑定 `sensor.listen(lambda image, sid=sensor.id: self._on_frame(sid, image))`，`_on_frame` 增 `sensor_id` 形参并经 `frameReady(int, object)` 正确发射（与 `StreamView.on_frame` 签名对齐）。

### 同步模式与线程生命周期（`gui/sim_worker` / `gui/main_window`）

- **B-2 关闭同步模式**：`_do_set_sync` 中 `WorldSettings.fixed_delta_seconds` 由 `None` 改为 `0.0`——CARLA pybind `float` 字段赋 `None` 会抛 `TypeError` 致 `apply_settings` 不执行、世界冻结；`0.0` 为官方“变步长”语义。
- **B-3 同步模式单一事实源**：抽出 `_apply_sync_settings()`，在 `_do_connect`/`_do_load_map`/`_do_import_xodr`/`_do_set_sync` 统一按 `_sync_mode` 标志下发 `synchronous_mode`+`fixed_delta_seconds`——修复 `load_world`/`generate_opendrive_world` 返回新 world 重置为异步后标志与 world 长期脱节。
- **B-4 `closeEvent` 线程竞态**：`_worker.wait(3000)` 超时则 `event.ignore()` 并提示稍后重试，避免在运行中的 QThread 上析构导致 `QThread: Destroyed while thread is still running` / 回调向已销毁 QObject 发信号崩溃。

### HunterCore 遥测/上传健壮性（`cloud/connector` / `cloud/telemetry_producer`）

- **C-1 异常收口**：`CloudConnector.publish_event` 统一 `try/except`，未知 `event_type` 映射失败时记 WARN 返回 `False`；`upload_bag` 异常在上传线程内由 `_perform_upload` 收口为 WARN，绝不冒泡阻断仿真主循环。
- **C-2 `upload_bag` 非阻塞化**：大文件的哈希+presign+PUT 移入后台守护线程（队列 + 惰性幂等启动，`stop()` 发终止哨兵并 `join`）；`upload_bag` 改为 fire-and-forget，调用线程（GUI/仿真）不再被长时 IO 卡住。**重启安全**：`stop()` 置空 `_upload_thread/_upload_q/_upload_stop`，`_ensure_upload_worker()` 重启时分配**全新 Event**，`stop→start` 后新 worker 不会因旧 Event 已置位而立即退出。**并发串行化**：`_upload_exec_lock` 保证任意时刻至多一次在途 `uploader.upload`，即便 `join(3.0)` 超时导致旧收尾线程与新线程短暂并存也杜绝并发双上传。
- **C-3 Kafka 异步失败回捞**：`_send` 捕获 `send()` 返回的 Future 并挂 `add_errback`，broker 不可达/SASL 失败/投递超时等异步错误经回调重入有界缓冲（不再静默丢失）；KafkaProducer 配置增 `max_block_ms=1000`/`delivery_timeout_ms=5000` 限定 send 对调用线程最大阻塞。桩生产者无 `add_errback` 时自动跳过，兼容既有单测。

### 行为变更（升级注意）

- `CloudConnector.upload_bag` 返回类型由 `Optional[Any]` 改为 `None`（fire-and-forget，上传结果仅记日志，不再同步返回）；尚无生产调用点，不影响现有代码。

### 质量

- **测试**：`pytest` **640 项全绿**（较 V2.2.0 新增 5 项：`test_publish_event_swallows_exception`/`test_upload_bag_swallows_exception`（异常收口）、`test_upload_bag_runs_in_background`（后台执行）、`test_upload_worker_restarts_after_stop`（重启安全）、`test_async_send_error_rebuffers`（errback 回捞））。
- **质量门禁**：覆盖率 **81%**（≥80 门禁，较 V2.2.0 的 80.70% 因新增连接器/生产者后台路径用例而上）；`mypy src` 无问题（95 源文件）；`flake8 src tests` 无告警。

### 实机执行（待办，尚未实机验证）

- [ ] 挂 RGB 相机一次真实冒烟：确认 `raw_data` 取数与画面方向/通道正确，据此决定 `camera_bridge` 行序纵向翻转（A-3）**去留**（本次未盲改）。
- [ ] 云端回传链路尚未接入 `SimWorker` 主循环（当前 `publish_state` 需 `VehicleState`，worker 侧为裸 dict，需新增装配）。
- [ ] 本地 `docker-compose.windows.yml` 的 Kafka 为 PLAINTEXT 而 `CloudSettings` 默认 `SASL_SSL`，默认组合下会静默降级 no-op；需 `.env`/compose 显式对齐（`HUNTER_CORE_SECURITY_PROTOCOL=PLAINTEXT`、`HUNTER_CORE_KAFKA_BOOTSTRAP=kafka:9092`）。

### 分发

- `pyproject.toml` 版本提升 `2.2.1`，镜像 tag `hunter-sim:2.2.1`。仅含代码修复，无新增能力/依赖；从 V2.2.0 升级可直接替换。

---

## V2.2.2 — 桌面客户端启动崩溃修复（`map_panel` QComboBox API 误用）+ 应用版本动态化

**发布日期**：2026-10-21
**版本定位**：修复自 V2.2.0 起桌面客户端启动即崩溃的 GUI 缺陷。因 `gui/*` 被排除在单测/mypy/coverage 之外（`pyproject.toml` 中 Qt 界面组件 `ignore_errors` + coverage omit），该错误仅在真机 `python -m hunter_sim.gui.app` 才暴露。纯缺陷修复，**向后兼容**。

### 桌面客户端启动崩溃（`gui/panels/map_panel`）

- **现象**：`MainWindow._build_panels` 构造 `MapPanel` 时抛 `AttributeError: 'PySide6.QtWidgets.QComboBox' object has no attribute 'addSortedItems'`，客户端启动即退出。
- **根因**：`QComboBox` 从不存在 `addSortedItems` 方法（Qt/PySide6 未提供此 API）；待插入列表已由 `sorted(BUILTIN_MAPS)` 排好序，属臆造方法名。
- **修复**：`map_panel.py` 改用 `self._combo.addItems(sorted(BUILTIN_MAPS))`。已逐一复核其余全部 GUI 组件（`connection/map/actor/sensor/control/scenario` 面板、`stream_view`、`log_console`、`main_window`）的 Qt API 调用均为合法方法，无同类臆造问题。

### 应用版本动态化（`api/main`）

- FastAPI `app` 的 `version` 原硬编码 `"2.1.2"`，与 `pyproject.toml` 长期漂移；改为经 `importlib.metadata.version("hunter-sim")` 动态读取，包未安装时降级 `"0.0.0+unknown"`。`/health`、OpenAPI 文档版本随包元数据保持一致，后续升版无需再手改此处。

### Docker 编排可用性修正（`docker/docker-compose*.yml`，同日并入）

> 仅变更 docker 编排配置与文档，**未动 Python 源码**；故 `pyproject.toml` 与 `hunter-sim` 镜像 tag 保持 `2.2.2` 不变，不另起包版本。

- **Kafka 镜像失效**：`bitnami/kafka:3.6` 因 Bitnami 将 `docker.io/bitnami/*` 旧 tag 从 Docker Hub 免费目录下架（Nov 2024 迁移）而 `not found`；两份 compose 均改用内容一致的 `bitnamilegacy/kafka:3.6`（`KAFKA_CFG_*` 环境变量与 `kafka-topics.sh` healthcheck 无需改）。
- **移除 obsolete `version: "3.9"`**：Compose v2 已忽略该字段并告警；两份 compose 删除该行（文件早已使用 `profiles`/healthcheck `condition` 等 v2-only 特性，本就仅适用 v2）。
- **windows 栈本地镜像未构建提示**：`docker-compose.windows.yml` 头注与部署手册§4.1 明确 `carla-server`/`sim-management` 为本地构建镜像，首次需 `up -d --build`（并先构建 `hunter-carla`）。
- **新增故障排查条目**（§8.2）：docker.sock 权限（`usermod -aG docker`）、registry mirror 拒服/缺库（换稳定 mirror 或直连 Docker Hub）、`bitnami/kafka not found`、windows 栈本地镜像 `not found`。

### 质量

- **测试**：`pytest` **640 项全绿**（GUI 界面组件不在单测覆盖内；本项修复由用户真机 traceback 定位、Qt API 语义确证，非盲改）。`mypy src` 无问题（95 源文件）；`flake8 src tests` 无告警；覆盖率 **81%**。
- **编排配置**：两份 compose 经 PyYAML 解析验证通过（`version` 字段已移除、Kafka 镜像为 `bitnamilegacy/kafka:3.6`）；镜像实际可拉性依赖用户环境的 registry mirror/凭证（未在本机跑 docker 验证）。

### 实机执行（待办，尚未实机验证）

- [ ] 在装有 PySide6 + CARLA 0.9.16 的机器完整启动客户端，走完 Connect→Load Map→Spawn→Attach→Start，确认修复后无后续 GUI 步骤崩溃（本次仅确证到原崩溃点之前的组件构造，崩溃点之后的交互需真机走一遍）。
- [ ] 在实际部署主机验证 `docker compose -f docker/docker-compose.yml up -d` 能成功拉起 `bitnamilegacy/kafka:3.6`（本修改基于用户日志中已拉取成功的事实，未在本机 docker 环境验证）；windows 栈需 `up -d --build` + 预先 `docker build -f docker/Dockerfile.carla -t hunter-carla:0.9.16 .`。

### 分发

- `pyproject.toml` 版本提升 `2.2.2`，镜像 tag `hunter-sim:2.2.2`；桌面客户端随源码分发，`pip install -e ".[gui]"` 后 `hunter-sim-gui` 启动。纯修复，向后兼容，从 V2.2.1 可直接替换。

---

## V2.3.0 — 阶段一「可用性止血」：REST 场景闭环 + 安全基线

**发布日期**：2026-10-22
**版本定位**：落地系统评审报告阶段一（P0）。目标是让 `docker compose up -d` 之后，**仅通过 REST 就能完整拉起并跑完一个场景**：获取 Token → 创建实例 → 下发场景（真实加载地图、生成自车）→ 启动 → 查询进度 → 停止/销毁；同时补齐鉴权、密钥闸门、日志级别与指标等「可用性/安全速赢」。向后兼容（行为变更见下）。

### 控制面与执行面闭环（`api/runtime` / `scene_runner`）

- **新增 `api/runtime.py`**：实例首次下发场景/启动时，按需装配 `SceneRunnerService`——`load_map` → 切换同步模式（50Hz）→ 创建运行器 → 登记到 `app.state.scene_runners`；实例状态自动 `CREATED→LOADING→READY`。此前 `scene_runners` 永远为空，所有 `/scenes/*` 与 `/instances/{id}/scene` 请求均报 404。
- **新增 `scene_runner/builtin_scenario.py`**：把 `SceneConfig` 真正落到 CARLA —— 按 `ego_vehicle` 生成自车（蓝图名自动补全 `vehicle.` 前缀、按地图车道推算高度、`autopilot` 交由 Traffic Manager）、生成交通参与者（车辆非 static 行为启用 autopilot，行人/骑行者先静态生成）、按 `scene_events` 挂载碰撞/车道偏离传感器并回调 `EventDetector`。单个参与者失败不阻断整场景；同一运行器重复下发会先回收旧 Actor。
- **自车蓝图回退**：标准 CARLA 0.9.16 不含 `vehicle.hunter_se` 资产，且 `BlueprintLibrary.find` 对不存在的 ID 抛 `IndexError` 而非返回 `None`。现统一捕获并按 `vehicle.micro.mpc.gen_01` → `vehicle.tesla.model3` → `vehicle.*` 顺序回退（WARNING 日志），保证「未部署 HUNTER SE 蓝图」时默认示例仍能生成自车。
- **`SceneRunnerService` 增强**：默认使用内置场景；下发时应用场景天气（预设名或自定义参数）；`start()` 重入保护（重复启动返回 409，防双线程 tick 同一 world）；运行时长达到 `duration_seconds` 正常转 `COMPLETED`（超时仅作兜底 `FAILED`）；`_cleanup` 幂等，`stop/reload` 不再残留 Actor。
- **实例路由打通**：`create` 响应新增 `next_step`；`start/stop/pause/resume/status` 与实际运行器联动（start 未下发场景且 CARLA 就绪时返回 409；stop/destroy 先释放运行器再流转状态；status 附带场景进度）；`GET /instances/{id}/stream` 返回 CARLA 连接信息。
- **资源回收**：健康巡检的超时回收、服务关停都会释放运行器（停 tick 线程 + 销毁 Actor）；CARLA 未就绪时 `start` 降级为纯状态流转（响应 `scene_runner=unavailable`），服务本身仍可用。
- **单引擎单场景约束**：一个 CARLA server 同一时刻只允许一个实例持有运行器，跨地图或重复占用返回 503 并给出处置指引，避免 `load_world` 重置他人世界。

### 安全基线

- **新增 `POST /api/v1/sim/auth/token`**：用 `API_ADMIN_USERNAME` / `API_ADMIN_PASSWORD` 换取 JWT（HS256、`role=admin`、常量时间比较、非 ASCII 凭据不报 500）。此前该路径只在白名单与数据模型里存在，没有实现，接入方拿不到 Token 形成死循环。
- **生产启动闸门**：`HUNTER_SIM_ENV=prod` 时，默认/过短 JWT 密钥、CORS `*`、默认管理员口令 `admin` 任一命中直接拒绝启动。
- **WebSocket 握手鉴权**：`/ws/sim/{id}/status` 支持 `?token=<JWT>` 或 `Authorization: Bearer`，校验实例归属；缺失/非法令牌以 4401 关闭，越权以 4403 关闭。
- **实例级越权（IDOR）修复**：实例详情/启动/停止/暂停/恢复/状态/视频流/场景子资源均校验归属，非本人实例仅 `admin` 可操作（403）。
- **日志级别生效**：`HUNTER_SIM_LOG_LEVEL` 通过 `set_default_log_level` 同步已创建的 `hunter_sim.*` logger，不再被模块内 `setLevel(INFO)` 覆盖。
- **指标落地**：巡检周期写入 `carla_rpc_latency_seconds`、`disk_usage_ratio`，由 `/metrics` 条件输出；`/health` 的 `carla_probe_error` 可直接用于诊断 503。

### 部署闭环（Docker）

- **镜像内置 CARLA SDK**：`docker/Dockerfile` 默认安装 `carla==0.9.16`（`ARG CARLA_VERSION` / `INSTALL_CARLA` 可覆盖），容器内 sim-service 可直接连接宿主机 CARLA 并生成 Actor；无 manylinux wheel 的平台可置 `INSTALL_CARLA=false`（服务可启动，下发场景返回 503）。
- **`docker-compose.yml`**：`sim-service` 支持 `.env` 变量插值（密钥/管理员口令/CORS/CARLA 地址/Kafka），新增 `hunter-sim:2.3.0` 镜像名与 build args；Kafka 健康检查增加 `start_period` 与重试次数，缓解首次启动误判。
- **K8s 清单对齐 prod 闸门**：`deployment.yaml` 注入 `API_ADMIN_USERNAME` / `API_ADMIN_PASSWORD`（`hunter-sim-secrets`）与 `API_CORS_ALLOW_ORIGINS`（`hunter-sim-config`），避免 `HUNTER_SIM_ENV=prod` 因默认口令/CORS 被闸门拒绝启动。
- **新增根目录 `.env.example`**：开发默认值可直接使用，生产必须替换（闸门会拦截）。
- **rosbag 录制**：`DataRecorder` 子进程输出改为 `DEVNULL`，避免长时间录制写满管道缓冲区阻塞 `ros2 bag record`。

### 行为变更（升级注意）

- `POST /instances/{id}/start`：CARLA 就绪但**未下发场景**时返回 409（此前会直接置 RUNNING 而没有场景）；CARLA 未就绪仍返回 200 并标 `scene_runner=unavailable`。
- `POST /instances/{id}/scene`：CARLA 不可用时返回 503（附诊断原因与处置指引），地图与实例不一致返回 422。
- 同一 CARLA 引擎同一时刻只能有一个实例持有场景运行器（单引擎单场景）；第二个实例下发场景返回 503。
- WebSocket 订阅必须携带 JWT；旧的无令牌客户端会被 4401 拒绝。
- `stop` 后实例进入终态 `COMPLETED`，如需再次运行请新建实例（与状态机语义一致）。
- `HUNTER_SIM_ENV=prod` 的启动条件变严（见上）。

### 质量

- `pytest` **675 项全绿**（较 V2.2.2 新增 33 项）：`test_builtin_scenario`（自车/参与者/事件传感器/幂等清理/时长完成/蓝图缺失回退）、`test_runtime`（按需装配/复用/地图冲突/引擎占用/释放/归属校验）、`test_auth_router`（Token 获取与使用、错误口令、非 ASCII、四类生产闸门）、以及 WebSocket 鉴权与场景下发归属用例。
- 无真实 CARLA 环境亦可全量回归（`tests/mocks/carla_mocks.py` 桩注入）。

### 已知限制（后续阶段）

- 单 CARLA 引擎仅支持单场景实例；多实例并发需多引擎/多容器编排（阶段二）。
- 实例与场景状态仍在进程内存，服务重启丢失（阶段二持久化）。
- 行人/骑行者 AI 控制器、OpenSCENARIO `.xosc` 执行仍属 P1；当前内置场景为配置驱动的最小闭环。
- 真机验收待办：`docker compose up -d` + 宿主机 CARLA 0.9.16，按 `docs/单机部署指南.md` 阶段 5 的五步冒烟（token → create → scene → start → status → stop/delete）走通并记录 FPS。

### 分发

- `pyproject.toml` / `/health` 应用版本提升 `2.3.0`，镜像 tag `hunter-sim:2.3.0`，`k8s/deployment.yaml` 同步。升级步骤：`git pull` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；已有 `.env` 需补充 `API_ADMIN_USERNAME` / `API_ADMIN_PASSWORD`（生产）。

---

## V2.4.0 — 阶段二「执行面分离与状态持久化」：多引擎并行 + 重启恢复

**发布日期**：2026-10-22
**版本定位**：落地系统评审报告阶段二（P1）。把 CARLA 世界/地图加载/运行器生命周期从 API 进程逻辑中剥离为**执行平面**，以端点库存 + 独占租约支撑**多引擎并行**；实例与场景绑定落 **SQLite**，服务重启后实例可查询、可继续启动，场景定义自动恢复。向后兼容单引擎部署（行为变更见下）。

### 执行面分离（新增 `execution/` 包）

- **`engine_pool.py`**：`EngineEndpoint(host, rpc_port, stream_port, tm_port)`、`EngineLease`（实例/端点/地图/获取时间）、`EnginePool` 独占租约（同一端点同时只允许一个实例；同一实例不可运行时换引擎；释放后可复用）、`parse_engine_endpoints` 解析 `EXECUTION_ENGINE_ENDPOINTS=host:rpc[:stream[:tm]],...`（端口范围/重复/数量校验，非法配置抛 `ConfigurationError`）。
- **`plane.py`**：`ExecutionPlane` 是执行面唯一入口——租约 → `MapManager.load_map` → world 切 50Hz 同步模式 → 创建 `SceneRunnerService`；失败自动归还租约并抛 `ExecutionUnavailable`；另提供 `release/release_all/get_runner/snapshot`。
- **`api/runtime.py` 重写为控制面适配层**：只做权限/状态机/HTTP 错误映射；装配互斥锁与执行面共用 `RLock`（可重入，避免死锁）；按端点解析 `MapManager`（注入表 → 共享实例 → 惰性 `carla.Client`）。
- **多引擎语义**：未声明端点库存时所有实例共享单引擎（同一时刻仅一个场景，与 2.3.0 一致）；声明后每个实例独占一个端点并行运行，端点耗尽时创建实例返回 **503** 并提示扩引擎或销毁空闲实例。
- **移除端口递增猜测**：V2.1.1 的「RPC/流端口按空闲对递增」会让第二个实例指向不存在的引擎（2002），现改为端点库存分配 + 租约；修复单引擎下实例 2 必然连不上 CARLA 的可用性缺陷。
- **新增 `GET /api/v1/sim/execution`（admin）**：返回引擎清单及 holder/map_id、活跃租约、运行器与所在引擎、持久化开关/路径/恢复实例数，用于容量核对与排障。

### 状态持久化（新增 `persistence/` 包）

- **`StateStore`（SQLite，WAL）**：`instances` 表存实例完整记录，`scene_bindings` 表存场景 ID/地图/完整 `SceneConfig` JSON 与最近快照（status/progress/elapsed/error）；`check_same_thread=False` + `RLock`，父目录自动创建，损坏记录跳过不阻断启动。
- **落盘时机**：实例创建、每次状态流转（含失败原因）、销毁（级联删除场景绑定）；场景下发成功后写入绑定，运行中状态变化回调更新快照。
- **重启恢复**：`SimInstanceManager.restore()` 重建实例表——`LOADING→CREATED`、`RUNNING/PAUSED→READY`、`gpu_id=-1`（GPU 池不持久化），非终态实例回填用户配额（防重启绕过并发限制）；`normalize_scene_statuses()` 把 loading/running/paused 归一为 ready。
- **场景定义恢复**：重启后首次装配运行器时，若运行器尚无场景且存在绑定，自动 `load_scene(SceneConfig(**config))`（`EXECUTION_RESTORE_SCENE_ON_ASSEMBLE` 可关闭）；恢复失败仅告警，等待重新下发。
- **查询不再断崖**：`GET /instances/{id}/status` 与 `GET /scenes/{id}/status` 在运行器未装配时回落持久化快照（`scene.detached=true`），只有既无运行器也无记录才 404。
- **`/health` 新增**：`version`（动态包版本）、`state_persistence`、`restored_instances`。

### 配置新增

| 环境变量 | 默认 | 说明 |
|----------|------|------|
| `EXECUTION_ENGINE_ENDPOINTS` | 空 | CARLA 引擎清单 `host:rpc[:stream[:tm]],...`；空 = 单引擎（`CARLA_HOST:CARLA_RPC_PORT`） |
| `EXECUTION_MAX_ENGINES` | `8` | 端点清单最大解析数量（1-64） |
| `EXECUTION_RESTORE_SCENE_ON_ASSEMBLE` | `true` | 装配运行器时自动恢复已持久化场景 |
| `STATE_ENABLED` | `false`（compose/k8s 默认 `true`） | 是否启用状态持久化 |
| `STATE_DB_PATH` | `data/state/hunter_sim.db` | SQLite 路径（compose 挂载 `data/` 卷） |
| `STATE_RECOVER_INSTANCES` | `true` | 启动时恢复未终态实例 |
| `STATE_RESTORE_SCENES` | `true` | 启动后按需恢复场景定义 |
| `STATE_BUSY_TIMEOUT_SECONDS` | `5.0` | SQLite 忙等待超时 |

### 部署编排

- **`docker-compose.yml`**：镜像 tag `hunter-sim:2.4.0`；新增 `carla-engine-2`（profile `carla`，宿主 2100/2101/8100）用于多引擎并行；`sim-service` 注入 `EXECUTION_*`/`STATE_*` 并挂载 `../data:/home/hunter/app/data`。
- **`docker-compose.windows.yml`**：镜像 tag 与 `EXECUTION_*`/`STATE_*`、`data` 卷同步。
- **`k8s/`**：`configmap` 增加 `execution_engine_endpoints/execution_max_engines/state_enabled/state_db_path`；`deployment` 注入对应环境变量，新增 **RWO `hunter-sim-state-pvc`（10Gi）** 挂载 `/home/hunter/app/data/state`（SQLite WAL 不适用 NFS/RWX）；CARLA 扩容注释改为 StatefulSet + Headless Service + 端点清单。
- **`.env.example`**：版本头与 `EXECUTION_*`/`STATE_*` 示例（部署默认开启持久化）。

### 行为变更（升级注意）

- 未声明 `EXECUTION_ENGINE_ENDPOINTS` 时，新实例不再获得 `2002/2003` 递增端口，而是与首个实例共享 `CARLA_HOST:CARLA_RPC_PORT`；同一时刻仍只允许一个场景运行（第二个返回 503）。
- 声明端点库存后，实例创建即绑定端点：库存耗尽返回 503（此前不限制）；销毁实例后端点立即可复用。
- 服务重启后实例状态归一（RUNNING→READY、LOADING→CREATED），场景保留定义但不延续运行进度；需要重新 `start`。
- `STATE_ENABLED` 默认 false（源码直跑不产生本地文件）；compose/.env.example/k8s 部署默认开启。

### 质量

- `pytest` **749 项全绿**（较 2.3.0 新增 74 项）：`test_state_store`（实例/场景读写、快照更新、损坏跳过、级联删除、重启归一）、`test_engine_pool`（端点解析非法分支/独占租约/释放复用/快照）、`test_execution_plane`（装配/回调/占用/失败回滚/多引擎并行/释放）、`test_execution_router`（admin 200 / user 403 / 未带令牌 401、两次 `create_app` 重启恢复与销毁不恢复）、`test_runtime` 场景持久化/恢复/`describe_execution`、`test_resource_manager` 端点库存分配与实例恢复配额。
- `mypy src`（strict）无问题；YAML 清单经 `safe_load_all` 解析校验。

### 已知限制

- SQLite 为单写者：`sim-service` 保持 `replicas=1`，共享卷（NFS/RWX）上 WAL 锁不可靠，K8s 使用 RWO 卷。
- 重启只恢复「实例 + 场景定义」，不恢复运行中的 tick 线程与 Actor；恢复后的场景需重新 `POST /start`。
- 多引擎要求各端点端口/`load_world` 互不干扰；同一引擎仍禁止两个实例并行（租约强制）。
- 引擎端点库存为静态配置，暂不支持运行时热扩缩容（扩容需改环境变量并重启）。

### 分发

- `pyproject.toml` 版本提升 `2.4.0`，镜像 tag `hunter-sim:2.4.0`（compose/k8s 已同步）。升级步骤：`git pull` → 合并 `.env.example` 新增的 `EXECUTION_*`/`STATE_*` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；已有 `.env` 若保留 `STATE_ENABLED` 未设，compose 默认注入 `true`。

---

## V2.5.0 — 阶段三「平台化」：多租户 / 服务账号 / 场景库 / 审计

**发布日期**：2026-10-22
**版本定位**：落地系统评审报告阶段三（P2）。V2.4.0 已把控制面、执行面与状态面拆开；本版在此基础上把「单机单用户服务」补齐为可运营平台：请求主体携带租户身份并按租户隔离资源，服务间调用改用服务账号 API Key，场景可入库版本化后按 ID 下发，批量任务与审计事件落 SQLite 可跨重启查询，并新增平台概览与审计查询端点。向后兼容（行为变更见下）。

### 多租户与 RBAC（`common/models.py` / `api/deps.py`）

- **新增 `PlatformSettings`**（`env_prefix="PLATFORM_"`）：`default_tenant`（`default`）、`max_instances_per_tenant`（`20`）、`api_keys_enabled`（`true`）、`audit_enabled`（`true`），聚合为 `HunterSimSettings.platform`。
- **统一请求主体 `Principal`**：`user_id / role / tenant / auth_type / api_key_id`，并提供 `is_admin` 与 `has_role()`；角色层级固定为 **guest(0) < viewer(1) < operator(2) < admin(3)**。`get_principal()` 优先使用中间件写入的 `request.state.principal`，其次 Token 载荷，最后从 Bearer 头解析；`require_operator()` 返回 `Principal`。
- **JWT 增加 `tenant` claim**：`POST /auth/token` 签发的 Token 携带平台默认租户；旧 Token（无该 claim）与未显式声明租户的请求统一回落 `PLATFORM_DEFAULT_TENANT`，升级后既有客户端无需改 Token。
- **实例归属租户**：`SimInstance.tenant` 落库/回显；旧状态库记录无 `tenant` 时恢复为平台默认租户。
- **租户配额**：`create_instance` 在分配 GPU 前校验 `PLATFORM_MAX_INSTANCES_PER_TENANT`（统计非终态实例），与「单用户 5 / 全局 50」叠加生效；超限返回 `503`。
- **隔离语义**：列表/详情/场景子资源/WebSocket 订阅全链路校验租户；非 admin **按 ID 读取跨租户实例/场景库条目/任务报告返回 `404`**（不泄露资源是否存在），显式以 `tenant` 指定他租户的列表/创建返回 `403`，WebSocket 跨租户订阅以 `4403` 关闭；同租户非属主仍为 `403`；admin 可跨租户查看与运维（显式设计，便于平台运维），`GET /instances`、`GET /scenes/library` 等支持 `tenant` 过滤。
- **权限下沉**：`POST /instances`、`POST /scenes/library`、`DELETE /scenes/library/{id}`、`POST /scenarios/batch` 改为 `operator` 及以上（admin 天然满足）；`DELETE /instances/{id}`、`POST /maps/upload`、`GET /execution`、`GET /audit`、`GET /platform/overview` 仍需 `admin`。

### 服务账号 API Key（`api/middleware/auth.py` / `api/routers/auth.py`）

- **签发 `POST /auth/api-keys`（admin）**：请求体 `name / role(viewer|operator|admin) / tenant / expires_in_days`；返回 **仅一次** 的明文 `hsk_<key_id>_<secret>` 与 `warning`，库中只保存 `salt` 与 `sha256("salt:secret")`。
- **列表 `GET /auth/api-keys`（admin）**：返回元数据（`key_id/name/role/tenant/created_at/expires_at/last_used_at/revoked`），不含密钥；默认本租户，admin 可指定 `tenant`。
- **吊销 `DELETE /auth/api-keys/{key_id}`（admin）**：置 `revoked_at`，立即生效；已吊销/不存在返回 `404`（重复调用不改变服务端状态）。
- **认证方式**：`X-API-Key: hsk_...` 或 `Authorization: ApiKey hsk_...`；校验摘要用 `hmac.compare_digest` 常量时间比较，已吊销/已过期/摘要不匹配均拒绝；`last_used_at` 按 **60 秒节流** 回写，避免每请求写库。
- **主体合成**：API Key 请求的 `sub` 为 `svc:<name>`，并携带 Key 绑定的 `role/tenant`；审计 `auth_type=api_key`、`api_key_id=<key_id>`。
- **开关与依赖**：`PLATFORM_API_KEYS_ENABLED=false` 时中间件不再接受 API Key（回退 JWT），签发接口返回 `403`；API Key 必须持久化，未启用状态库（`STATE_ENABLED=false`）时签发/列表/吊销返回 `503`。
- **审计事件**：`auth.api_key.create` / `auth.api_key.revoke`。

### 场景库（`/scenes/library`，新增 `api/routers/scene_library.py`）

- **版本化保存 `POST /scenes/library`**：请求体 `name / description / config / scene_id`，先经 `SceneConfig` 校验；同租户同名再次保存自动 **版本自增** 并把旧版本归档（`archived=true`），返回 `library_scene_id / name / version / scene_id / map_id`（不回传完整配置）。
- **查询**：`GET /scenes/library` 列出租户条目（默认不含历史版本，`include_archived=true` 可含）；`GET /scenes/library/{library_scene_id}` 返回含完整 `config` 的条目，可直接用于下发。
- **归档**：`DELETE /scenes/library/{library_scene_id}` 为软删除，已下发到实例的场景不受影响。
- **按库下发**：`POST /instances/{id}/scene` 请求体现在支持 `library_scene_id`，与 `scene_config` **二选一**（同时提供或都不提供返回 422）；非 admin 仅能引用本租户条目（否则 404），admin 可跨租户引用；状态库未启用返回 `503`。
- **审计事件**：`scene.library.save` / `scene.library.delete`。

### 批量任务持久化与任务中心（`api/routers/scenarios.py` / `persistence/state_store.py`）

- **双写状态库**：新增 `batch_tasks` 表；`POST /scenarios/batch` 注册任务时同时写内存热缓存与 SQLite，执行结束（或生成报告时）回写 `status/results/report`；写库失败仅告警，任务仍按内存态执行。
- **重启归一**：服务启动时 `normalize_batch_tasks()` 把残留的 `running/pending` 任务标记 `failed`（`error_message=interrupted by service restart`），不再出现永远 pending 的僵尸任务。
- **任务中心 `GET /scenarios`**：合并状态库与内存缓存（新→旧，最多 200 条）；非 admin 仅返回本人任务，admin 可查看本租户全部。
- **报告不丢失**：`GET /scenarios/{task_id}/report` 内存未命中时从状态库读回（read-through），重启后历史报告仍可查询。
- **维护**：状态库提供 `prune_batch_tasks(keep=1000)` 供运维脚本裁剪历史任务（不在请求路径自动触发）。

### 审计落库与查询（`api/middleware/logging.py` / `api/routers/audit.py`）

- **落库 sink**：`audit_log(action, user_id, target, detail, tenant, auth_type)` 在保持 stdout 结构化输出的同时，经 `set_audit_sink(store.append_audit)` 写入 `audit_logs` 表；落库失败仅告警，不影响主流程。
- **覆盖面**：`instance.create/start/stop/destroy`、`scenario.batch.create`、`scene.library.save/delete`、`auth.api_key.create/revoke`；记录租户与认证方式（`jwt`/`api_key`）。
- **查询 `GET /audit`（admin）**：支持 `tenant`（`*` 为全部租户）、`action`、`user_id` 过滤与 `limit/offset` 分页，返回 `{items,total,limit,offset,tenant}`；`PLATFORM_AUDIT_ENABLED=false` 返回 `403`，状态库未启用返回 `503`。

### 平台概览（`GET /platform/overview`，新增 `api/routers/platform.py`）

管理员汇总视图，`tenant` 缺省取调用方租户、`tenant=*` 为全局统计，返回：`tenant/default_tenant`、`limits`（租户/用户/全局配额）、`instances`（总数/按状态/按租户）、`quota`、`scene_library`、`batch_tasks`（总数/按状态）、`api_keys`（总数/生效数）、`features`（API Key/审计开关）、`persistence`（开关/路径/恢复实例数）、`execution`（引擎租约快照，复用 `/execution` 数据）。

### 配置新增

| 环境变量 | 默认 | 说明 |
|----------|------|------|
| `PLATFORM_DEFAULT_TENANT` | `default` | 默认租户（旧 Token 与未声明租户的归属） |
| `PLATFORM_MAX_INSTANCES_PER_TENANT` | `20` | 单租户最大并发实例数（与用户级/全局配额叠加） |
| `PLATFORM_API_KEYS_ENABLED` | `true` | 是否接受服务账号 API Key 认证 |
| `PLATFORM_AUDIT_ENABLED` | `true` | 是否将审计事件落库并允许 `GET /audit` 查询 |

### 部署编排

- **`docker/docker-compose.yml` / `docker-compose.windows.yml`**：镜像 tag `hunter-sim:2.5.0`；`sim-service` / `sim-management` 注入 `PLATFORM_DEFAULT_TENANT` / `PLATFORM_MAX_INSTANCES_PER_TENANT` / `PLATFORM_API_KEYS_ENABLED` / `PLATFORM_AUDIT_ENABLED`（均可经 `.env` 覆盖）。
- **`k8s/`**：`configmap.yaml` 增加 `platform_default_tenant/platform_max_instances_per_tenant/platform_api_keys_enabled/platform_audit_enabled`；`deployment.yaml` 注入对应环境变量并同步镜像 tag。
- **`uv.lock`**：`hunter-sim` 版本同步为 `2.5.0`（此前 lock 中的版本号长期落后于 `pyproject.toml`）。

### 行为变更（升级注意）

- `POST /instances` 所需角色由 `admin` 下沉为 **`operator`**；`guest/viewer` 返回 `403`（`/auth/token` 签发的内置管理员 Token 仍为 admin，不受影响）。`DELETE /instances/{id}` 仍限 admin。
- 跨租户访问实例/场景库：非 admin 按 ID 读取返回 **404**（不泄露存在性），显式指定他租户的列表/创建返回 **403**；WebSocket 跨租户订阅关闭码 **4403**（同租户非属主仍为 403）。
- `POST /instances` 新增可选 `tenant`（跨租户仅 admin），创建响应新增 `tenant` 字段。
- 未启用状态库时，`/auth/api-keys`、`/scenes/library`、`/audit` 返回 `503`；批量任务仍可执行但不持久化。
- 服务重启后未完成的批量任务由 `pending/running` 变为 `failed`（此前重启即从内存消失）。
- 审计 stdout 记录新增 `tenant` 与 `auth_type` 字段。
- WebSocket 握手仍只接受 **JWT**（`?token=` 或 `Authorization: Bearer`），不支持 API Key。

### 质量

- `pytest` **776 项全绿**（较 V2.4.0 的 749 项新增 27 项）：新增 `tests/test_platform.py` 覆盖平台配置与 `Principal` 角色层级、API Key 签发/校验/吊销与节流、场景库版本自增与租户隔离、批量任务持久化与重启归一、审计落库/查询、租户配额、跨租户 `404`/admin 运维访问、`/platform/overview` 聚合字段。
- `mypy src`（strict）无问题（107 个源文件）；`flake8 src tests` 无告警；覆盖率门禁配置未变（`fail_under=80`）。

### 已知限制

- 租户隔离为应用层约束（同一 JWT 密钥、共享 SQLite）；尚无租户级签名密钥与数据库行级安全。
- admin 跨租户可读可操作是刻意的运维能力，审计按 `tenant` 记录实际目标；若需强隔离的多运营方场景，应拆分独立部署。
- API Key 仅用于 REST；WebSocket 订阅需 JWT。
- SQLite 单写者约束不变：`sim-service` 保持 `replicas=1`、`--workers 1`。

### 分发

- `pyproject.toml` / `uv.lock` 版本提升 `2.5.0`，镜像 tag `hunter-sim:2.5.0`（compose / k8s 已同步）。升级步骤：`git pull` → 按需在 `.env` 增加 `PLATFORM_*` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；已有状态库无需迁移（新表在启动时自动创建），旧 Token / 旧实例记录自动回落默认租户。

---

## V2.6.0 — 阶段四「并发安全与稳定性加固」（P0）

**发布日期**：2026-10-22
**版本定位**：落地系统评审报告 P0 五项改进（线程安全 / 安全治理 / 数据链路背压 / 可观测性），并顺带修复两处真实缺陷。本版不改接口契约与状态库结构，升级即得；默认参数对正常客户端零感知。

### 现场（评审发现的问题）

1. 运行器注册表 `app.state.scene_runners` 与全局装配锁均在请求路径内**惰性创建**（`getattr`→`setattr` 非原子），首个并发请求可能各自建锁，装配互斥形同虚设。
2. 多引擎并行部署下，`ensure_runner` 用**一把全局锁**串行化所有引擎的 `load_world`（单引擎仍受单场景租约约束）：第二个引擎装配最长被阻塞 30s+，V2.4.0 的多引擎并行能力被锁层级抵消。
3. `API_RATE_LIMIT_PER_MINUTE` 配置**声明了但没有任何消费方**：全部接口（含 `/auth/token`）无限流与口令爆破防护。
4. cloud bag 上传队列为**无界 `queue.Queue`**：MinIO/网络长故障时上传任务无限堆积，内存持续增长。
5. `/metrics` **手工拼接文本**：仅输出少量 Gauge，无 HTTP 延迟/错误、无安全与链路计数；请求级指标完全缺失，告警只能依赖瞬时 Gauge。

### 根因

- 锁与注册表的生命周期没有与 lifespan 对齐，「谁先请求谁建锁」留下竞态窗口；
- 装配互斥粒度错误地按「进程」而非「CARLA 引擎端点」划分；
- 配置模型与中间件装配脱节（声明未接线）；
- 后台队列无背压与丢弃策略设计；
- 指标未走 `prometheus_client` 统一注册与导出。

### 修复内容

- **P0-1 eager 初始化（`api/runtime.py` / `api/main.py`）**：新增 `init_runtime_state(app)`，`create_app` 阶段即建立唯一的 `scene_runtime_lock` 与 `scene_runners` 注册表；模块级 `_BOOT_LOCK` 双检兜底保留（兼容测试/外部注入路径），并发初始化只会得到同一把锁。
- **P0-2 引擎级装配锁（`execution/plane.py`）**：全局装配锁拆分为 `_engine_locks: dict["host:rpc_port", RLock]`（`dict.setdefault` 原子懒建）；控制面注册表锁只保护租约与登记（短临界区），`load_world`/建运行器等慢操作在**对应引擎锁**内执行——不同引擎并行装配，同一引擎严格串行；`release` 同样按引擎锁串行销毁。
- **P0-3 限流与登录退避（新增 `api/middleware/rate_limit.py`）**：
  - `TokenBucket` 按客户端 IP 令牌桶（线程安全、空闲桶 600s 回收、键数软上限 4096），`RateLimitMiddleware` 仅对 `/api/v1/sim/**` 生效，豁免 `/health*`、`/metrics`、`/ws/`，超限返回 **429**（统一响应体）+ `Retry-After`；`API_RATE_LIMIT_PER_MINUTE` / `API_RATE_LIMIT_ENABLED` 自此真正生效。
  - `LoginFailureGuard`：`/auth/token` 同 IP 连续失败达 `API_LOGIN_MAX_FAILED_ATTEMPTS`（默认 5）后指数退避 `base * 2^min(failures-max, 16)`（默认 2s 起、封顶 60s），退避期直接 429 + `Retry-After`（不进入凭据比较），成功登录即清零。
- **P0-4 上传队列有界化（`cloud/connector.py`）**：队列容量 `HUNTER_CORE_UPLOAD_QUEUE_MAX_SIZE`（默认 32，1~1024）；队满丢**最旧**为新任务腾位，腾位仍失败则丢新任务；丢弃计入 `huntersim_cloud_upload_dropped_total` 并记 WARN；新增 `upload_stats`（success/failed/dropped 三重计数）。
- **P0-5 标准化指标（新增 `common/metrics.py`，`/metrics` 改 `generate_latest()` 导出）**：`huntersim_http_request_duration_seconds`（method/path/status_class，路径归一化 `{id}` 防高基数）、`rate_limited_rejections_total`、`login_rejections_total{reason=credential|backoff}`、`instance_lifecycle_total{event}`、`carla_rpc_errors_total`、`kafka_consume_errors_total`、`cloud_upload_total{result}`、`cloud_upload_dropped_total`；app.state 派生 Gauge（uptime/连接状态/RPC 延迟/FPS/VIL 延迟/磁盘）改由**抓取时刻刷新**，缺值写 NaN（不误告警）。Grafana 预置盘 `docker/grafana/provisioning/dashboards/huntersim-overview.json`（uid `huntersim-overview`，file provisioning 自动加载）。
- **缺陷修复 1（`api/error_handlers.py`）**：`http_exception_handler` 此前**丢弃 `exc.headers`**——401 的 `WWW-Authenticate: Bearer` 与 429 的 `Retry-After` 均到不了客户端。`_err_response` 增加 `headers` 参数并在各分支透传。
- **缺陷修复 2（`common/metrics.py`）**：`_GAUGE_SPECS` 解包顺序写反导致刷新 Gauge 时 `KeyError`（开发期暴露、已修）；测试辅助 `metric_exists` 改用公开 API `REGISTRY.collect()`（不再依赖 `_names` 私有属性）。

### 向后兼容

- 接口契约、状态库、JWT/API Key 语义均不变；限流默认 1000 req/min·IP、退避默认 5 次起 2s，正常客户端零感知；`API_RATE_LIMIT_ENABLED=false` 可整体关闭。
- 多引擎部署下装配从全局串行变为引擎级并行（行为增强，无需改配置）；同一引擎并发语义与 V2.4.0/V2.5.0 一致。
- `/metrics` 改标准 prometheus_client 导出：浮点按最小精度序列化（如 `420.0` 而非 `420.0000`）——若对导出文本做过固定格式抓取/解析需自查；`huntersim_*` 指标族名不变，`docker/alerts.yml` 规则兼容。

### 风险

- 限流按**直连源 IP** 计数：经无反向代理透传 `X-Forwarded-For` 时所有请求可能计入代理 IP（容量规划时按聚合值调 `API_RATE_LIMIT_PER_MINUTE`）。
- 限流/退避为进程内计数，与 `--workers 1` 单副本前提一致；多副本部署需网关层全局限流。
- 上传队列「丢最旧」策略意味着 HunterCore 接入故障时长录制可能丢 bag——有审计级留存要求需自行落盘归档（丢弃均有 WARN 日志与指标可告警）。

### 验证

- `mypy src`（strict）通过：**109 个源文件无问题**。
- `pytest` 全量：**822 项通过**（较 V2.5.0 的 776 项新增 46 项，58 项告警为既有第三方告警）。
- 覆盖率门禁：`pytest --cov` **Total coverage 81.11% ≥ 80%**（`fail_under=80`）。
- 新增/扩展测试：`test_rate_limit.py`（令牌桶/中间件豁免与 429+Retry-After/退避守卫/`/auth/token` 集成退避）、`test_metrics.py`（路径归一化/直方图与计数观测/Gauge 刷新/REGISTRY 判断/`/metrics` 端点族名）、`test_execution_plane.py::TestEngineLocks`（不同端点并行装配 Barrier 验证、外部持锁串行、同实例去重、释放销毁串行）、`test_runtime.py::TestInitRuntimeState`（预初始化幂等、并发单锁、惰性兜底）、`test_cloud_connector.py`（丢最旧/丢新/get 竞态落 worker、端到端背压计数）。
- CARLA/ROS2 依赖仍经 `tests/mocks/carla_mocks.py` 桩注入，无引擎环境全量回归。

### 实机执行（待办）

- [ ] 双引擎真机：两个实例并行下发场景，日志确认 `load_world` 交叠执行（此前被全局锁串行），单引擎仍严格串行。
- [ ] 对 `/auth/token` 连续错口令 ≥5 次，抓包确认 429 携带 `Retry-After` 头（V2.6.0 前的错误处理器会丢掉）。
- [ ] 压测脚本超 `API_RATE_LIMIT_PER_MINUTE` 触发 429，Prometheus 侧 `huntersim_rate_limited_rejections_total` 增长。
- [ ] Grafana 打开预置盘 **HunterSim 平台总览**（`docker/grafana/provisioning/dashboards/huntersim-overview.json`）确认面板取数。
- [ ] 接入 HunterCore 拔网线制造上传故障，确认队列深度封顶 32、`huntersim_cloud_upload_dropped_total` 增长且内存不漂移。

### 分发

- `pyproject.toml` 版本提升 `2.6.0`，镜像 tag `hunter-sim:2.6.0`（compose / compose.windows / Dockerfile 注释 / k8s deployment 已同步）；k8s `configmap.yaml` 新增 `api_rate_limit_* / api_login_*` 键并由 deployment 注入；compose 两栈注入 `API_RATE_LIMIT_* / API_LOGIN_* / HUNTER_CORE_UPLOAD_QUEUE_MAX_SIZE`（默认值同代码）。升级步骤：`git pull` → 按需在 `.env` 增加上述变量（可全省略，走默认）→ `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；无状态库迁移。

---

## V2.7.0 — 阶段五「稳定性与数据链路加固」（P1）

**发布日期**：2026-10-22
**版本定位**：落地系统评审报告 P1 七项改进（认证生命周期 / 租约心跳 / 消费自愈 / VIL 链路强化 / 持久化写节流 / 日志统一 / 端到端集成测试）。接口契约与状态库既有表结构不变，升级即得；默认参数对正常客户端零感知。本版顺带修复一处**真实安全缺陷**：JWT 吊销校验在中间件中永远取不到状态库（见「缺陷修复」）。

### 现场（评审发现的问题）

1. JWT 签发后**无法提前撤销**：无 `jti`、无吊销名单，Token 一旦泄漏在有效期内（默认 24h）永远可用；也无续期端点，长时批量任务只能重新登录拿新 Token。
2. 引擎租约只在创建时写入、销毁时删除，**没有存活证据**：运行器意外死亡（如 tick 线程崩溃未被感知）时租约永久占用端点，新实例持续 503，只能重启服务解堵。
3. Kafka 消费侧遇到 broker 抖动/会话失效后 `poll` 持续报错就**永久空转**，不重建不降级；无法区分“消费健康”与“消费卡死”；坏消息（非法 JSON）只丢掉计数，无事后排查入口。
4. VIL 链路无**单调性/去重闸门**：重发、乱序的遥测帧直接入环，位姿外推会被旧帧拉回；环深（默认 10 帧）与外推窗口/频率无联动，10Hz×150ms 够用但 20Hz 或长外推窗口下覆盖不足；健康报告只有均值，无 P95/P99 分位数，告警对拖尾不敏感。
5. 运行循环每 tick 状态回调都**无条件写 SQLite**：50Hz 下单实例每天约 430 万次写，与实例创建/销毁写争抢单写者锁。
6. 日志无统一装配：各模块 `get_logger` 自挂 handler，格式不可控；无 request_id 贯穿，排障无法串联一次请求跨多模块的日志；无文件输出与轮转。
7. 既有测试均为组件级单测/局部集成，**没有一条从 REST 入口跑到引擎交互再回到持久化的端到端用例**，重启恢复、租约归还等跨层链路靠人肉验证。

### 根因

- 认证只做了“签发 + 过期”，未设计撤销通道与续期通道（jti 从未进入 payload）；
- 租约是静态映射而非心跳型资源，缺少 `last_renew_at` 与僵判定；
- 消费循环把“错误处理”与“会话恢复”混在一起，没有重建策略与积压指标；
- 链路假设上游严格有序，缺少入口闸门与配置自适应；观测只有均值；
- 回调与落库 1:1 直连，未区分“心跳型重复写”与“跃迁型必写”；
- 日志装配分散在每个模块的 import 路径里，contextvar 没有任何载体；
- 测试基建缺一个能同时提供 FakeCarla + 真 REST + 真 SQLite 的装配层。

### 修复内容

- **P1-6 JWT 吊销与滑动续期（`api/deps.py` / `api/routers/auth.py` / `api/middleware/auth.py` / `persistence/state_store.py`）**：`mint_access_token` 统一签发携带 `jti`+`exp` 的 Token；状态库新增 `token_revocations` 表（`revoke_token` 幂等、`is_token_revoked`、`prune_revoked_tokens` 只清自然过期记录）；中间件逐请求校验吊销名单（命中 401 + `WWW-Authenticate`）。新增 `POST /auth/refresh`（有效 Token 换发新 Token，旧 `jti` 就地吊销——轮换；需 `API_JWT_REFRESH_ENABLED` 与状态库）与 `POST /auth/revoke`（立即吊销当前 Token，幂等；旧版无 `jti` 的 Token 返回 `revoked=false`）。审计事件 `auth.token.refresh` / `auth.token.revoke`；指标 `huntersim_auth_token_events_total{event=refresh|revoke|revoked_hit}`。
- **P1-7 租约心跳与僵尸回收（`execution/engine_pool.py` / `execution/plane.py` / `api/runtime.py` / `api/routers/execution.py`）**：`EngineLease` 增加 `last_renew_at` 与 `renew()/is_stale(ttl)`；`EXECUTION_LEASE_HEARTBEAT_ENABLED=true` 时租约池按 `EXECUTION_LEASE_TTL_SECONDS`（默认 120s，下限 10s）启用僵判定（禁用时 TTL=0 永不判僵，与 V2.6.0 行为一致）；健康巡检周期对全部存活运行器批量续租（`renew_live_leases`，仅对 `is_running` 为真的运行器续）；`GET /execution` 快照暴露每个租约/端点的 `stale` 标志与 `stale_leases` 计数；新增 **`DELETE /execution/leases/{instance_id}`（admin）**强制回收僵尸租约（释放运行器 + 归还端点，计入 `huntersim_execution_lease_reclaims_total`；未知实例 404，operator 403）。
- **P1-8 Kafka 消费自愈与 DLQ（`vil_mapper/vil_data_consumer.py`）**：连续 `poll` 错误达 `KAFKA_REBUILD_AFTER_ERRORS`（默认 10）自动关闭旧消费者并重建（`KAFKA_ENABLE_SELF_HEAL=false` 可禁用，保持旧行为）；新指标 `huntersim_kafka_consumer_rebuilds_total` / `huntersim_kafka_consumed_total` / `huntersim_kafka_consumer_lag`（end offset − position，best-effort）；坏消息（JSON 解析失败）转发 `KAFKA_DLQ_TOPIC`（留空仅计数），计入 `huntersim_cloud_dlq_published_total`；DLQ producer 惰性创建、`stop()` 时 flush+close。
- **P1-9 VIL 链路强化（`vil_mapper/vil_data_consumer.py` / `telemetry_buffer.py` / `data_health_monitor.py`）**：入口单调性闸门 `_accept_in_order` 按 `seq`（缺省回退 `timestamp`）丢弃重复/回退消息，计入 `huntersim_vil_message_dropped_total`（`VIL_ORDERING_GUARD_ENABLED` 默认开，关则透传）；`compute_auto_buffer_depth(extrapolation_ms, telemetry_frequency_hz)` = `ceil(窗口×频率)+5` 帧余量、钳制 `[10,200]`，`VIL_AUTO_BUFFER_DEPTH=true`（默认）时 `TelemetryBuffer` 按 `VILSettings` 自动推导环深覆盖手工值；`push()` 单点观测收帧延迟→ `huntersim_vil_latency_seconds` 直方图（P50/P95/P99 用 `histogram_quantile`）；`DataHealthReport` 新增 `p50/p95/p99_latency_ms`（最近秩法）。
- **P1-10 快照写节流（`api/runtime.py`）**：`STATE_SNAPSHOT_WRITE_INTERVAL_SECONDS`（默认 1.0，0 不节流）——同一实例同状态间隔内只落库一次，**状态跃迁（running→paused→completed 等）不受限必写**，恢复语义不丢关键节点；守卫挂 `app.state`（双检锁惰性创建，每实例 `(last_status, last_ts)`）；settings 缺失/无 `state` 配置回退不节流（兼容测试桩）。
- **P1-11 日志统一（`common/utils.py` / `api/main.py` / `api/middleware/logging.py`）**：新增 `configure_logging(log_level, json_logs, log_file, log_max_bytes, log_backup_count)`，lifespan 启动时统一装配（幂等：清重复 handler）；文本模式格式 `[时间][级别][模块][request_id] 消息`，JSON 模式 structlog `ProcessorFormatter + JSONRenderer`；request_id 经 structlog contextvars 贯穿——中间件优先复用客户端 `X-Request-ID`（截断 64 字符）便于全链路追踪，`finally` 必清理；`log_file` 非空时挂 `RotatingFileHandler`（默认 10 MiB × 5 份）；`get_logger` 未装配时保持旧行为，存量脚本/单测不受影响。配置：`HUNTER_SIM_LOG_JSON` / `HUNTER_SIM_LOG_FILE` / `HUNTER_SIM_LOG_MAX_BYTES` / `HUNTER_SIM_LOG_BACKUP_COUNT`。
- **P1-12 端到端集成测试（新增 `tests/integration/test_e2e_rest_flow.py`）**：FakeCarla（`sys.modules` 注入）+ 真 FastAPI 路由链 + 真 SQLite，同库双 app 验证重启恢复。7 条链路：登录→创建→scenes/load→start（真实 tick 循环）→租约查询→stop→销毁→租约归还；快照跃迁落库；服务重启后实例恢复 + detached 快照 + 再装配；refresh 轮换并吊销旧 Token；revoke 幂等；admin 强制回收/operator 403/未知实例 404。新增 `tests/test_p1_vil_chain.py`（19 项）、`tests/test_p1_ops_chain.py`（25 项）覆盖 P1-6〜P1-11 单元行为。
- **缺陷修复（`api/middleware/auth.py`，集成测试暴露的真 bug）**：吊销校验 `_is_revoked` 此前经 `self.app`（`BaseHTTPMiddleware` 包装的内层 ASGI 应用，无 `.state`）取状态库，**永远取不到 → 吊销名单形同虚设**；改为 `request.app.state`。该 bug 由 `test_e2e_rest_flow` 首跑失败定位，修复后吊销链路由 REST 入口真实验证。

### 向后兼容

- 接口仅新增（`/auth/refresh`、`/auth/revoke`、`DELETE /execution/leases/{id}`），既有端点请求/响应结构不变；旧版无 `jti` 的 Token 仍可正常使用（只是无可吊销）。
- 状态库仅新增 `token_revocations` 表，启动时自动创建，既有表无需迁移；`STATE_ENABLED=false` 时吊销/续期降级（refresh/revoke 返回 503，中间件不校验名单）。
- VIL 组件为库层，新参数全部带默认值：不传 `vil_settings` 时 `TelemetryBuffer` 行为与 V2.6.0 完全一致；`ordering_guard_enabled/auto_buffer_depth` 默认开，若上游确实需要重复帧回放可显式关闭。
- 节流默认 1s 仅合并“同状态”重复写，跃迁必写，`GET /scenes/{id}/status` 语义不变；`0` 回到旧版逐 tick 全写。
- `HUNTER_SIM_LOG_JSON=false`（默认）保持可读文本格式；仅新增 `[request_id]` 字段——若有按旧格式正则采集的脚本需适配（建议改 JSON 模式）。
- 心跳禁用（`EXECUTION_LEASE_HEARTBEAT_ENABLED=false`）时租约永不判僵，与 V2.6.0 行为一致。

### 风险

- `/auth/refresh` 是**轮换式**：旧 Token 即时失效，客户端必须拿到新 Token 后立即替换；刷新请求失败而旧 Token 已吊销时需重新登录（best-effort：吊销写入失败不阻断新 Token 签发）。
- 吊销名单为进程内 SQLite：多副本部署下吊销存在复制间隙（与限流/退避同一前提，`--workers 1`）。
- 心跳依赖健康巡检周期（默认 10s）续租：TTL 必须显著大于巡检周期（默认 120s ≥ 12×周期，调低 TTL 需同步调密巡检）。
- Kafka 自愈重建后按 `auto_offset_reset` 语义继续，可能少量重复——由 P1-9 去重闸门兜底（两者配合才完整）。
- 环深自动推导钳制 `[10,200]`：超低频（<1Hz）或超长外推窗口场景需显式关闭 `VIL_AUTO_BUFFER_DEPTH` 并手设 `max_frames`。
- 写节流后极端情况下快照最多滞后一个落库间隔（默认 1s）；对“秒内崩溃”的恢复粒度有要求时调小或置 0。

### 验证

- `mypy src`（strict）通过：**109 个源文件无问题**。
- `pytest` 全量：**867 项通过**（较 V2.6.0 的 822 项新增 45 项，含 7 项端到端集成链路）；覆盖率 **83.31% ≥ 80%**（`fail_under=80`）。
- 端到端：FakeCarla 下完整 REST 生命周期（含真实 tick 循环与租约获取/归还）、重启恢复后 `detached` 快照可查、refresh 后旧 Token 请求 401、admin 强收后 operator 强收 403。
- 编排配置：两份 compose 与 k8s 五份清单经 PyYAML 解析验证；deployment 引用的全部 configmap 键逐一核对存在。
- CARLA/ROS2/Kafka 依赖仍经 `sys.modules` 桩注入，无引擎/无 broker 环境可全量回归。

### 实机执行（待办，尚未实机验证）

- [ ] 真机杀掉运行中实例的 tick 线程（或断 CARLA），确认心跳停止后 TTL 到期 `GET /execution` 显示 `stale=true`，`DELETE /execution/leases/{id}` 后新实例立即可装配。
- [ ] 停/启 Kafka broker：确认消费者自动重建（`huntersim_kafka_consumer_rebuilds_total` 增长）且恢复后计数归零；向 telemetry topic 灌非法 JSON 确认落 `KAFKA_DLQ_TOPIC`。
- [ ] VIL 真机：`histogram_quantile(0.95, huntersim_vil_latency_seconds)` 与 `DataHealthReport.p95_latency_ms` 交叉比对；乱序重发实测闸门丢弃。
- [ ] 长时运行对 SQLite 的写入频率采样，确认节流后快照写入量下降而状态跃迁零丢失。
- [ ] 生产侧开启 `HUNTER_SIM_LOG_JSON=true`，验证采集链路（Loki/ELK）解析与 request_id 串联查询。

### 分发

- `pyproject.toml` / `uv.lock` 版本提升 `2.7.0`，镜像 tag `hunter-sim:2.7.0`（compose / compose.windows / k8s deployment 已同步）；k8s `configmap.yaml` 新增 `execution_lease_* / state_snapshot_write_interval_seconds / kafka_enable_self_heal / kafka_rebuild_after_errors / kafka_dlq_topic / vil_ordering_guard_enabled / vil_auto_buffer_depth / api_jwt_revocation_enabled / api_jwt_refresh_enabled / log_json` 并由 deployment 注入；compose 两栈与 `.env.example` 注入同名 `EXECUTION_LEASE_* / STATE_SNAPSHOT_WRITE_INTERVAL_SECONDS / KAFKA_* / VIL_* / API_JWT_* / HUNTER_SIM_LOG_*`（默认值同代码）。升级步骤：`git pull` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；无状态库迁移（新表启动时自动创建）；依赖新增 structlog（已在 requirements/pyproject，无则 `uv sync`）。

### 待办

- [ ] 吊销名单定期清理：`prune_revoked_tokens()` 目前作为维护方法提供（参照 `prune_batch_tasks` 模式），尚未接入健康巡检周期自动触发；名单膨胀仅影响查询效率不影响正确性。
- [ ] WebSocket 握手 Token 的吊销校验目前仅在建连时一次；长连接期间 Token 被吊销不会主动断开（后续可加周期复核）。

---

## V2.8.0 — 阶段六「多用户 / 调度智能化 / 引擎自愈 / 部署体验」（P2）

**发布日期**：2026-10-22
**版本定位**：落地系统评审报告 P2 五项改进（多用户体系 / 地图感知调度 / CARLA 进程自愈 / 部署预检体验 / 无状态化边界）。状态库仅新增 `users` 表（启动自动建表，无迁移），接口只增不改；未启用新开关时行为与 V2.7.0 一致。本版顺带修复两处真实缺陷：口令策略实现与自身文档语义相反、控制面同批实例被调度到同一引擎端点（见「缺陷修复」）。

### 现场（评审发现的问题）

1. 平台只有**一个内置管理员账号**（`API_ADMIN_USERNAME` / `API_ADMIN_PASSWORD` 与配置明文比对）：无法区分操作人，审计里所有变更都记在 `admin` 一个主体上；口令不落库、不能改、不能禁用，人员变动只能改环境变量并重启服务；多租户（V2.5.0）在“人”这一维度形同虚设。
2. 地图冲突判定是**进程级全局**的：V2.4.0 的 `scene_world_map_id` 一旦加载 A 地图，任何请求 B 地图的实例都会被 `SceneRuntimeUnavailable` 拒绝——即使执行面还挂着多个空闲引擎端点。多引擎并行部署被「单引擎单地图」这一局部约束误伤为「全局限一地图」。
3. **CARLA 服务端进程无人监管**：Windows 单机部署下 `CarlaUE4.exe` 崩溃 / OOM / 显卡复位后不会自动拉起，只能人工干预；期间新实例持续 503、运行中场景丢失，且没有任何「引擎死过几次、何时恢复」的留痕。
4. 部署全靠按文档逐条手工检查（Python 版本、JWT 密钥是否仍是占位值、8080 是否被占、磁盘余量、GPU/CUDA、CARLA SDK、状态库路径可写）：新环境首启失败排查成本高，没有一条命令能回答「这台机器能不能上线」。
5. 编排层监控栈**无 healthcheck、无依赖条件**：Grafana 早于 Prometheus 就绪会反复重试数据源；`sim-service` 早于 Kafka 就绪首连报错。同时「单副本 + 重启恢复」这一受支持形态从未在文档中成为明确契约，容易被误用为可水平扩展服务。

### 根因

- 认证模型停留在「一个引导账号」：没有用户实体、没有摘要存储、没有角色/租户与人的绑定关系；
- 地图约束按「一个进程 = 一个世界」建模，未随 V2.4.0 引擎端点抽象下沉到端点粒度，也没有「端点当前加载了什么地图」的记忆；
- 引擎被当成外部黑盒依赖，控制面不拥有其生命周期，缺少进程托管与退避重启预算；
- 环境校验逻辑只活在 `engine/check_environment.py`（面向 GPU/CUDA 的库函数）与文档步骤里，缺一个面向运维、聚合全部前置条件的入口；
- compose 只声明「依赖关系」而未声明「健康状态」；容量边界只在实现细节中，未沉淀为用户契约。

### 修复内容

- **P2-13 多用户体系（`persistence/state_store.py` / `api/routers/users.py` / `api/routers/auth.py` / `api/deps.py`）**：状态库新增 `users` 表（`username` 主键 + `tenant/role/pass_hash/salt/iterations/created_by/created_at/updated_at/last_login_at/disabled_at`，附 tenant 索引，启动自动建表）。口令以 **PBKDF2-HMAC-SHA256** 摘要 + 每用户随机 salt 入库，迭代次数逐条随记录保存（`PLATFORM_PASSWORD_HASH_ITERATIONS` 默认 100000，调高后旧记录仍可按自身参数校验），全程 stdlib 实现不引入新依赖；`verify_password` 用 `hmac.compare_digest` 恒时比对，非法格式/算法不符一律判失败。**用户不存在时也跑一次同迭代次数的 PBKDF2**（虚假 salt），使「无此用户」与「口令错」响应时间近似相等，堵住用户名枚举的时序侧信道。新增 admin 限定路由 `POST/GET /auth/users`、`GET/PATCH/DELETE /auth/users/{username}` 与自助改密 `POST /auth/password`；对外视图裁剪掉摘要/salt/迭代次数。登录链 `_authenticate` **先查用户表再回退内置管理员**（校验经 `run_in_threadpool` 下沉线程池，100k 迭代不阻塞事件循环），角色与租户写入 JWT 声明，审计主体与 `created_by` 由此落到具体人。口令策略：长度 ≥ `PLATFORM_MIN_PASSWORD_LENGTH`（默认 10）、须同时含字母与数字、不得等于或包含登录名（不分大小写），违反返回 422。防护：内置管理员不可经接口修改（409）、**最后一名可用 admin** 不得降级/禁用/删除（409 锁死保护）、禁用用户登录 401、`PLATFORM_USERS_ENABLED=false` 管理接口整体 403、`STATE_ENABLED=false` 返回 503。指标 `huntersim_user_events_total{event=create|update|delete|password_change|password_change_denied|login|login_denied}`；审计 `auth.user.create/update/delete/password_change` 与 `auth.login`。
- **P2-14 地图感知调度（`execution/engine_pool.py` / `execution/plane.py` / `resource_manager/instance_manager.py` / `api/runtime.py`）**：`EnginePool` 新增端点地图记忆 `_endpoint_maps`（`note_loaded_map` / `loaded_map_of`，空地图不覆盖事实）——`acquire` 记「申请地图」，`ensure_runner` 在 `load_world` 成功后以 `_world_map_id(world)` 读回的**实际地图**覆盖（Mock/受限 world 无 `get_map` 时回退申请值）。新增 `pick_free_endpoint(candidates, prefer_map_id)`：三档优先级「已加载目标地图的空闲端点 → 从未加载过地图的空闲端点 → 声明顺序首个空闲」，全占用返回 `None`；配套 `is_endpoint_free` / `lease_of`。控制面创建实例改为按地图亲和调度，决策打点 `huntersim_scheduling_decisions_total{kind=affinity_reuse|fresh_endpoint|fallback}`。冲突检查从进程级下沉为端点级：`plane.map_conflict(endpoint_key, holder, target_map)` 仅当**该端点被其他实例活跃占用且已加载地图不同**才拒绝，`api/runtime.py` 据此替换原全局 `scene_world_map_id` 判定（单引擎形态 `active_engine_count <= 1` 仍保留该全局字段，`/health` 与旧客户端依赖不变）——多引擎下 A 地图运行中不再误伤 B 地图新实例，同地图多实例则复用已加载引擎省一次 `load_world`。`GET /execution` 空闲端点也展示最后已知地图并置 `map_affinity_enabled=true`。
- **P2-15 引擎自愈（新增 `engine/carla_supervisor.py`，`api/main.py` 装配）**：`CarlaProcessSupervisor` 看门狗线程托管**本地回环端点**（`127.*` / `localhost` / `::1`；远程端点自动忽略，由其自身编排器负责），进程退出即按 `CARLA_SUPERVISOR_RESTART_BACKOFF_SECONDS` 退避重启，单 300s 窗口内最多 `CARLA_SUPERVISOR_MAX_RESTARTS`（默认 3）次，超预算转 `exhausted` 并停止抢管（避免崩溃循环）；拉起后探测 RPC 端口就绪（`CARLA_SUPERVISOR_READY_TIMEOUT_SECONDS`，默认 60s，超时记 `ready_timeout` 并回收进程重试）。状态机 `idle/starting/running/crashed/backoff/exhausted/disabled/unconfigured`，事件 `start/exit/restart/ready_timeout/exhausted/stop/giveup` 同时进指标 `huntersim_carla_supervisor_events_total{event}`、内存环形 `recent_events`（上限 50）、审计 `engine.carla.<event>`（主体 `carla-supervisor`，`auth_type=system`，便于区分人操与自愈）。仅 `CARLA_SUPERVISOR_ENABLED=true` 时装配；`CARLA_SUPERVISOR_BINARY_PATH` 为空则**只观测不自愈**（`unconfigured`）。lifespan 关停只终止本服务亲自拉起的进程（人工启动的不接管）。新增 admin 路由 **`POST /execution/engines/restart?endpoint=127.0.0.1:2000`**（手动重启不计入自动重启预算；未启用 409、仅观测 409、端点不受管 404，审计 `engine.carla.manual_restart`）；`GET /execution` 新增 `carla_supervisor` 快照。
- **P2-16 部署体验（新增 `cli/main.py`、`Makefile`，compose 编排）**：`huntersim doctor` 一次跑完单机部署指南的手工检查项——`config / python / jwt_secret / admin_password / users / disk_space / state_store / gpu_env / carla_sdk / carla_reachable / api_port`；`ok|warn|fail|skip` 四级，依赖缺失（无 nvidia-smi、未装 SDK）记 warn/skip，只有会让服务起不来或跑不稳的问题才 fail（默认密钥 `CHANGE_ME_IN_PRODUCTION` 等在 prod 直接 fail、dev 记 warn；生产密钥长度下限 32 与启动闸门同源；磁盘 <20GB warn、<5GB fail；API 端口可 bind→ok、被占可连→warn、被占不可连→fail）。`--json` 输出 `{version, env, checks, counts}` 供脚本消费，`--strict` 把 warn 提为 fail 作上线门禁，`--path` 指定磁盘/状态库基准路径；退出码 0/1/2（成功/失败/参数错）。入口注册为 `pyproject` 的 `huntersim` console script。新增 `Makefile` 统一日常回路（`install/sync/dev-install/doctor/serve/test/coverage/typecheck/lint/image/up/up-carla/down/logs/clean`，Windows 与 Linux/macOS 通用，变量 `PYTHON`/`COMPOSE_FILE`/`IMAGE_TAG` 可覆盖）。compose：Kafka/Prometheus/Alertmanager/Grafana 加 healthcheck，`sim-service` 改 `depends_on.kafka.condition: service_healthy`、Grafana 等 Prometheus 健康后再起（P2-16 就绪探针用镜像内置 busybox `wget --spider`，不额外装包）。
- **P2-17 无状态化边界（文档化）**：本版明确**受支持形态 = 单副本 + 重启恢复**（`--workers 1`；限流/登录退避/JWT 吊销名单/引擎租约/进程托管均为进程内状态，SQLite 为单写者）。多副本水平扩展需外置会话与共享状态库（PostgreSQL/Redis + 引擎注册中心），列为长期项，不在本版范围。文档落点：`deployment_and_operations.md` §受支持的部署形态与边界、`docs/单机部署指南.md` §容量边界、`README.md` §运行形态；`k8s/deployment.yaml` 头注同步声明（`replicas: 1` + RWO 卷，进程自愈在 K8s 形态由 Pod liveness 承担）。
- **缺陷修复 1（`api/routers/users.py`，单测暴露）**：`_check_password_policy` 原写 `password in username`（口令是用户名的**子串**才拒），与自身文档「不得等于/包含用户名」相反——`admin` 账号配 `grace-2026-pass` 这类口令可正常创建。改为「等于或包含（不分大小写）即拒」，`detail` 与文档同步。新增大小写不敏感用例守护。
- **缺陷修复 2（`resource_manager/instance_manager.py`，单测暴露的真实隐患）**：`_assign_endpoint` 走 engine_pool 分支时**未排除「控制面已分配给活跃实例、但租约尚未产生」的端点**（租约在场景装配时才建立，create→assemble 存在时间窗），同批多个实例会被调度到同一引擎，直到装配期才以 `EngineUnavailable` 失败。改为先按活跃实例（非 `completed/failed/destroyed`）已分配地址算 `reserved` 集合、过滤后再交给 `pick_free_endpoint`；新增模块级 `_TERMINAL_STATUSES` 与 `_endpoint_addr()` 统一地址投影。

### 向后兼容

- 接口只新增（`/auth/users*`、`/auth/password`、`POST /execution/engines/restart`），既有端点请求/响应结构不变；`GET /execution` 新增 `carla_supervisor`（未启用为 `null`）与端点 `map_id`/`map_affinity_enabled` 字段，属增量字段，旧客户端忽略即可。
- 登录语义**只增不改**：用户表未命中（含空表、`STATE_ENABLED=false`、`PLATFORM_USERS_ENABLED=false`）时完整回退 V2.3.0 的内置管理员明文比对，既有脚本与凭据无需修改。
- 状态库仅新增 `users` 表，启动自动创建，既有表无迁移。
- 调度改造对单引擎部署零感知（`active_engine_count <= 1` 时保留原全局地图字段）；多引擎部署从「跨地图互斥」放宽为「同端点互斥」，属行为增强。
- `CARLA_SUPERVISOR_ENABLED=false`（默认，且 compose/K8s 显式置 false）时不装配 supervisor、不托管任何进程，`/execution/engines/restart` 返回 409。
- 口令策略只作用于**新建/改密**，不影响存量摘要校验；迭代次数入库逐条记录，后续调高 `PLATFORM_PASSWORD_HASH_ITERATIONS` 不需重建用户（存量摘要仍按入库时的次数校验，需提升强度则重置其口令）。

### 风险

- 内置管理员口令仍来自 `API_ADMIN_PASSWORD` 明文配置（用户表不存它）：本版引入 bcrypt/argon2 与 OIDC 对接仍列为待办，生产建议尽快建用户表并收敛内置账号使用面（改密走环境变量 + 重启）。
- 删除用户为硬删除，已签发 JWT 靠自然过期失效（默认 24h）；需即时失效请配合 `POST /auth/revoke` 或等吊销名单接入用户删除链路（待办）。
- PBKDF2 迭代 100k 时单次登录约几十毫秒 CPU 开销（已下沉线程池不阻塞事件循环）；高并发登录场景请按机器规格调 `PLATFORM_PASSWORD_HASH_ITERATIONS`，过低削弱抗爆破能力、过高放大 CPU 争抢。
- 进程自愈仅在**服务与 CARLA 同机、且端点为回环地址**时可用；托管进程会重置世界，该端点上的场景需重新装配——`restart` 前有活跃实例时应先销毁或迁移实例。远程/K8s 形态请依赖容器 restart 与 liveness，不要开启 supervisor（跨层抢管进程）。**单机指南的容器拓扑（sim-service 在 Linux 容器、CarlaUE4 在 Windows 宿主）同样不适用自愈**：容器无法启动 Windows 可执行文件，且 `host.docker.internal` 非回环端点会被自动忽略（`carla_supervisor` 恒为 `null`，手动 restart 返回 409/404），已在单机部署指南新增「提示 F」与附录条目 27 明记边界。
- 地图亲和依赖「端点最后加载地图」内存记忆：服务重启后记忆清空，首批调度按「从未加载过地图的空闲端点」优先级选择，正确性不受影响但可能多一次 `load_world`。
- `doctor` 为只读检查，不覆盖真实渲染链路（无 CARLA 二进制时 GPU/CUDA 项按 warn/skip）：warn 不阻断上线，`--strict` 才提为 fail。`Makefile` 配方本身不依赖 sh 专有语法（只调 `python` / `docker`），但 `make` 本体为 Unix 工具，**Windows 不自带**（需 GNU make 或 Git Bash / WSL）：文档已注明无 `make` 时直接执行等价命令。

### 验证

- `mypy src`（strict）通过：**113 个源文件无问题**（较 V2.7.0 增 4 个：`cli/main.py`、`engine/carla_supervisor.py` 及新路由/工具模块）。
- `pytest` 全量：**1008 项通过**（较 V2.7.0 的 867 项新增 141 项），无失败、无跨用例污染；告警 74 条均为既有第三方告警（starlette/httpx 弃用提示）。
- 覆盖率门禁：`pytest --cov` 全量 **Total coverage 84.3% ≥ 80%**（`fail_under=80`，分支覆盖开启；小数点后第二位因分支部分覆盖计数而跳动）；新增模块自身覆盖率：`cli/main.py` 92%、`engine/carla_supervisor.py` 93%、`api/routers/users.py` 91%、`execution/engine_pool.py` 99%。
- 新增测试文件：`test_users_router.py`（31 项：对外视图不含摘要字段、重复 409、`created_by` 落到调用主体、tenant/disabled 过滤、口令策略三类 422 + 含登录名（含大小写不敏感）、内置 admin 409、最后一名 admin 降级/禁用/删除 409、自助改密全链（401/403/409/轮换后旧口令失效）、用户表登录 JWT 携带 role+tenant、禁用用户 401、`last_login_at` 回写、`PLATFORM_USERS_ENABLED=false` 403、无状态库 503）、`test_carla_supervisor.py`（26 项：仅回环托管、启动成功/就绪超时/启动失败/未配二进制四种状态迁移、崩溃自动重启与计数、窗口内达上限转 exhausted 且不再拉起、过期记录 prune 恢复预算、开关关闭 disabled、手动 restart 不耗预算、stop 幂等与事件落 sink、sink 抛异常不影响自愈、snapshot 字段、recent_events 上限）、`test_doctor_cli.py`（29 项：11 个检查项三态与 hint 文案、多端点逐个探测、配置加载失败短路、`--strict` 提级、默认密钥 dev-warn/prod-fail、磁盘三档与 OSError skip、state_store 路径不可写 fail、api_port ok/warn/fail、gpu_env 折叠/展开/异常、`--json` 载荷键、退出码 0/1/2）、`test_map_scheduling.py`（10 项：同图亲和复用、异图优先干净端点、**双重占用防护**、销毁后端点回收、全占用 `ResourceError`、fallback/fresh 指标、无池回退 V2.4.0 语义）。扩展 `test_engine_pool.py::TestMapAffinity`（12 项）、`test_execution_plane.py`（实际地图覆盖、`endpoint_key_of`、`map_conflict` 四态）、`test_state_store.py`（摘要格式/恒时比对/非法摘要参数化 6 项、用户表 CRUD、**时序对齐**以 `_password_fingerprint` 探针断言恰为一次虚假 salt 调用）、`test_execution_router.py`（supervisor 未装配/仅观测/非托管端点/成功重启/非 admin 403）。
- 编排与清单：两份 compose + k8s 五份清单经 PyYAML 解析验证；deployment 引用的全部 configmap 键逐一核对存在；`Makefile` 各配方仅调用 `python`/`docker`，不依赖 sh 专有语法。
- CARLA/ROS2/Kafka/Qt 依赖仍经 `sys.modules` 桩注入，无引擎/无 broker/无 GPU 环境可全量回归。

### 实机执行（待办，尚未实机验证）

- [ ] Windows 单机：置 `CARLA_SUPERVISOR_ENABLED=true` + `CARLA_SUPERVISOR_BINARY_PATH`，任务管理器强杀 CarlaUE4，确认看门狗自动拉起、`GET /execution` 的 `carla_supervisor.endpoints[].total_restarts` 增长、审计出现 `engine.carla.exit/restart`。
- [ ] 连续强杀至窗口内达上限，确认转 `exhausted` 后不再抢管且有 `engine.carla.exhausted` 审计（防崩溃循环），人工 `POST /execution/engines/restart` 后恢复托管且不计入自动预算。
- [ ] 双引擎真机：实例 1 占 Town03 运行中，创建 Town05 实例，确认落到另一引擎且装配成功（V2.7.0 此场景被全局单地图误伤）；再创建 Town03 实例确认复用同图引擎、日志无多余 `load_world`。
- [ ] 建 3 个不同租户/角色用户，分别登录并创建/销毁实例，`GET /audit` 按 `actor` 核对操作可归属到人（不再全是 `admin`）。
- [ ] 全新机器按 `make doctor` → `make up` 走完首启；`huntersim doctor --json --strict` 接入 CI 作为上线门禁。
- [ ] `docker compose up -d` 观察启动顺序：确认 `sim-service` 等 Kafka healthy、Grafana 等 Prometheus healthy，Grafana 面板不再出现数据源首连失败重试。
- [ ] 重建镜像后验证容器内预检可用：`docker compose -f docker/docker-compose.yml exec sim-service huntersim doctor --strict`（本版已补 `ENV PATH` 指向 `--user` 脚本目录，**未在本机 docker 环境实机验证**；旧镜像可等价改用 `python -m hunter_sim.cli.main doctor`）。

### 分发

- `pyproject.toml` / `uv.lock` 版本提升 `2.8.0`，镜像 tag `hunter-sim:2.8.0`（compose / compose.windows / k8s deployment / `Dockerfile` 头注已同步）；新增 console script `huntersim`（Windows 编辑安装后为 `.venv\Scripts\huntersim.exe`）。
- **镜像内 console script 修复**：`docker/Dockerfile` 的 runtime 阶段依赖全部 `pip install --user`，入口脚本落在 `/home/hunter/.local/bin` 而该目录不在默认 `PATH`，导致 `docker compose exec sim-service huntersim doctor` 会 `command not found`；本版在 wheels 安装后补 `ENV PATH="/home/hunter/.local/bin:${PATH}"`（仅影响 PATH，不改 ENTRYPOINT/HEALTHCHECK 与依赖层次）。
- k8s：`configmap.yaml` 新增 `platform_users_enabled / platform_min_password_length / platform_password_hash_iterations`，deployment 注入上述三项 + `CARLA_SUPERVISOR_ENABLED="false"` / `CARLA_SUPERVISOR_BINARY_PATH=""`（集群形态显式关闭进程托管）。
- compose 两栈注入 `PLATFORM_USERS_ENABLED / PLATFORM_MIN_PASSWORD_LENGTH / PLATFORM_PASSWORD_HASH_ITERATIONS / CARLA_SUPERVISOR_*`，`.env.example` 同步（默认值同代码）。
- 升级步骤：`git pull` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`（或 `make up`）；无状态库迁移（`users` 表启动自动创建）；无新增第三方依赖（PBKDF2 走 stdlib `hashlib`）。上线前建议先跑 `huntersim doctor --strict`；建第一个平台用户：`POST /auth/users`（admin Token）。

### 待办

- [ ] 口令哈希升级为 bcrypt/argon2（需引入依赖）与 OIDC/LDAP 对接：本版为 stdlib PBKDF2，抗 GPU 破解强度低于专用 KDF。
- [ ] 多副本无状态化：限流/退避/吊销名单/租约/进程托管外置共享，SQLite 换 PostgreSQL——本版仅在文档中明确「单副本 + 重启恢复」为受支持形态。
- [ ] 用户删除时联动吊销其已签发 Token（当前靠自然过期）。
- [ ] supervisor 与引擎租约联动：自动重启前主动回收该端点上的租约并标记实例需重装配。
- [ ] `huntersim doctor` 增加 `login`（真实凭据试登录）与 `scenario`（端到端下发一个小场景）两个可选写操作检查（需显式开关，保持默认只读）。

---

## V2.9.0 — 阶段七「代码审查缺陷修复」（Blocker + High）

**发布日期**：2026-10-23
**版本定位**：针对系统代码审查报告中的 **1 个 Blocker + 4 个 High** 逐项修复，全部是既有代码的**正确性缺陷**（多引擎会把地图打到错误端点、禁用账号仍可续期、强收会挖断活场景、重启会阻塞整个服务、装配期销毁泄漏运行器）。不新增功能、不引入新依赖、不改库表结构；接口仅 `DELETE /execution/leases/{instance_id}` 语义收紧与回收响应新增 `instance_failed` 字段。

### 审查结论（V2.8.0 遗留）

1. **Blocker｜多引擎共用一个 MapManager/Client**：执行面装配时按端点解析管理器，但共享 `map_manager` 分支对**所有端点无条件命中** —— 多引擎部署下所有实例的 `load_world` 都打在 base 引擎上（A 实例加载地图会顶掉 B 端点正在跑的世界），且不同端点锁下并发复用同一个 `carla.Client`（CARLA 官方明确非线程安全）。
2. **High｜`/auth/refresh` 不回查用户表**：续期只验签名与吊销名单，账号被禁用/删除后旧 Token 在过期前可反复续期，角色被降级后仍按 Token 里的旧 claim 签发高权限。
3. **High｜强收不看租约死活、不处置实例**：`DELETE /execution/leases/{id}` 对**活跃租约**也直接回收（等于把正在跑的场景的引擎挖走）；回收后又只释放租约，实例仍停在 `running`，`_assign_endpoint` 继续把该端点算作已分配 —— 端点实际空闲却调度不到。
4. **High｜引擎重启阻塞事件循环**：`POST /execution/engines/restart` 在协程内同步调用 `supervisor.restart()`（拉起进程 + 就绪轮询，最长 `CARLA_SUPERVISOR_READY_TIMEOUT_SECONDS` 默认 60s），期间整个服务的 REST/WS 全部停摆。
5. **High｜装配-销毁竞态泄漏**：`ensure_runner` 的慢装配在注册表锁外执行（`load_world` 10~30s），窗口内 `release()` 查不到运行器与租约（尚未登记）而返回“未释放”，装配随后成功登记 —— **孤儿运行器继续 tick 且端点被永久占用**。

### 修复内容

- **Blocker 1 端点级 MapManager/Client 隔离（`api/runtime.py`）**：新增 `_resolve_map_manager(app, endpoint)` 与 `_is_base_endpoint(settings, endpoint)`，`ExecutionPlane` 的装配回调由“固定返回共享管理器”改为按端点解析。优先级：① `app.state.map_managers` 显式注入（键依次试 `endpoint.key` / `host` / `host:rpc`，注入即权威、未声明端点返回 `None`）→ ② 共享 `app.state.map_manager` **仅当端点确为 base 端点**（`host`+`rpc_port` 与 `CARLA_HOST`/`CARLA_RPC_PORT` 一致）时复用 → ③ 其余端点惰性新建 `carla.Client(host, rpc_port)` 并以 `CARLA_TIMEOUT_SECONDS` 设超时、包成独立 `MapManager`，按 `endpoint.key` 缓存到 `app.state.execution_map_managers`（端点不可达时告警并返回 `None`，由上层转 503）。无 `settings` 上下文（测试/库用法）时保持旧行为。
- **High 2 续期回查用户表（`api/routers/auth.py`）**：新增 `_resolve_refresh_claims(principal)`，签新 Token 前先 `StateStore.get_user()`：记录存在且禁用 → `401`（detail 含 `disabled`）；记录存在且启用 → 角色与租户**取自库内当前值**（降级即时生效）；记录不存在（已删除）→ 仅内置管理员（`principal.user_id == API_ADMIN_USERNAME`）放行，其余 `401`（detail 含 `not stored`）。新增 `_record_disabled(record)` 统一禁用口径：`StateStore.get_user()` 返回的是**原始行**（禁用标记为 `disabled_at` 时间戳），`list_users()` 才派生布尔 `disabled` —— 两种口径都认，字段类型异常按“已禁用”处理（fail-closed）。轮换式吊销（旧 `jti` 即时失效）语义不变。
- **High 3 回收仅限僵尸租约 + 联动实例终态（`api/routers/execution.py` / `api/runtime.py`）**：回收前先查 `plane.lease_of(instance_id)`，若租约仍在且 `not plane.is_stale_lease(instance_id)` → `409`（提示先 `stop` 或 `DELETE` 实例，不要挖断活场景）；强收成功后调用新增 `runtime.mark_instance_failed(app, id, reason)` 经实例状态机置 `FAILED` 终态（状态机拒绝时返回 `False` 只记 debug 日志，不影响回收结果），响应体新增 `instance_failed` 字段供调用方判断实例是否已同步失效。`EnginePool.is_stale()` / `ExecutionPlane.is_stale_lease()` 复用既有 `EngineLease.is_stale(ttl)` 判定，`EXECUTION_LEASE_HEARTBEAT_ENABLED=false`（TTL=0）时永不判僵，也就无从强收。
- **High 4 重启下沉线程 + 关停可中断（`api/routers/execution.py` / `api/main.py` / `engine/carla_supervisor.py`）**：路由改为 `await asyncio.to_thread(supervisor.restart, endpoint)`，重启期间事件循环继续服务其他请求；`_wait_ready()` 在轮询中就绪等待中检查 `self._stop.is_set()`，服务关停或手动重启时**立即返回**，不再白等 `ready_timeout` 并遗留孤儿进程；启动路径移除同步 `ensure_started()`（原实现会阻塞启动最长 `ready_timeout × 端点数`，且与看门狗首轮检查存在**双拉起窗口**），改为 `supervisor.start()` 后由看门狗首轮立即检查，进程就绪前 `/health` 保持 `degraded`（语义与 V2.8.0 观测一致）。
- **High 5 装配取消闸门（`execution/plane.py`）**：`ExecutionPlane` 新增 `_assembling: dict[str, int]`（在途装配计数）与 `_cancelled: set[str]`（取消标记）。装配进入慢操作前在注册表锁内登记在途；`release()` 在**同一把注册表锁**内发现该实例有在途装配即打取消标记（即使运行器/租约尚未登记也能传达销毁意图）；装配成功后在同一临界区内递减计数并查取消标记 —— 命中则**归还租约、销毁刚建好的运行器**并抛 `ExecutionUnavailable("Scene assembly cancelled: ...")`，正常路径才登记 `_runners`/`_runner_engines`。异常路径（装配失败/取消）统一清空计数与标记，避免状态残留。

### 向后兼容

- 接口仅一处语义收紧：`DELETE /execution/leases/{instance_id}` 对**活跃租约**由 200 改为 `409`（僵尸租约仍 200），响应 `data` 新增 `instance_failed`（增量字段）；其余端点请求/响应结构不变。
- 单引擎部署（默认形态）不受 Blocker 修复影响：唯一端点是 base 端点，仍复用启动期 `map_manager`，`/health` 与 `GET /execution` 字段不变。
- 续期回查只增加一次主键读：`STATE_ENABLED=false` 时 refresh 本就返回 503；内置管理员不受用户表约束（行为同 V2.7.0）。
- 回收后实例进入 `failed` 终态属**预期行为变更**：此前“回收但实例仍 running”是缺陷，依赖该错误状态的脚本应改为“回收后重建实例”。
- 装配取消仅发生在“装配窗口内主动销毁实例”这一竞态下：正常串行调用（装配完成后再销毁）行为不变；取消时返回 `503`（`ExecutionUnavailable`）而非 200，客户端销毁接口本身仍是幂等成功。
- 进程托管语义不变（默认 `CARLA_SUPERVISOR_ENABLED=false`）；仅启动不再同步拉起进程，`/health` 在首轮就绪前短暂 `degraded`。

### 风险

- `mark_instance_failed` 依赖实例状态机允许 `READY/LOADING/RUNNING/PAUSED → FAILED`；若实例已 `destroyed/completed` 则返回 `false`，此时端点释放已完成但实例状态不变（本就终态，无占用）。
- 端点级 `MapManager` 缓存（`execution_map_managers`）**无上限、无端口关闭**：端点数由 `EXECUTION_ENGINE_ENDPOINTS` 固定，长跑影响可忽略；引擎下线/换址需重启服务清缓存（与租约池的地图记忆同生命周期）。
- 续期回查在用户表不可读（状态库异常）时会抛错转为 500/503，属 fail-closed 方向：宁可拒绝续期也不签发无法追溯的 Token。
- 重启下沉线程后，同一端点的并发重启请求不再被事件循环天然串行化；supervisor 内部状态机（`backoff/exhausted`）与进程句柄仍会互斥，但建议运维不要并发触发同一端点重启。
- 取消闸门用“实例 ID”做键：同一 ID 被释放后在装配完成前**重新创建**（当前控制面不允许同 ID 重建，仅测试可构造）会被误取消。

### 验证

- `mypy src`（strict）通过：**113 个源文件无问题**。
- `pytest` 全量：**1030 项通过**（较 V2.8.0 的 1008 项新增 22 项，并改写 1 项端到端用例），无失败、无跨用例污染。
- 覆盖率门禁：`pytest --cov` 全量 **Total coverage 84.7%（实测 84.71%）≥ 80%**（`fail_under=80`）；重点模块 `api/routers/execution.py` 98%、`execution/engine_pool.py` 99%、`execution/plane.py` 94%。
- 新增用例：`test_execution_plane.py::TestAssemblyCancellation`（3 项：装配阻塞期间 `release()` → 抛 `ExecutionUnavailable` 且文案含 `cancelled`、已建运行器被 `destroy`、端点归还且计数/取消标记清空；成功装配无残留；无在途装配时 `release()` 不打标记）与 `TestLeaseStaleness`（1 项）；`test_engine_pool.py::TestLeaseStaleness`（3 项：TTL=0 永不判僵、超 TTL 判僵且 `renew` 可复活、未知实例 `False`）；`test_runtime.py::TestMapManagerResolution`（3 项：base 端点复用共享管理器、非 base 端点新建**独立** `Client`/`MapManager` 并按 key 缓存、注入的 `map_managers` 优先且未声明端点返回 `None`）与 `TestMarkInstanceFailed`（3 项：`READY→FAILED`、无实例管理器、状态机抛异常）；`test_execution_router.py::TestLeaseReclaim`（4 项：活跃租约 409 且租约仍在、僵尸租约 200 + `instance_failed=true` + 实例 `failed` + 端点空闲、未知租约 404、非 admin 403）与 `TestRestartNonBlocking`（1 项：`restart` 阻塞 0.2s 期间事件循环仍推进 ≥5 个 tick）；`test_users_router.py::TestRefreshRevalidatesUser`（4 项：禁用账号 401、operator 降级 viewer 后续期 JWT `role=viewer`、删除账号 401、内置管理员放行）。
- 端到端改写：`tests/integration/test_e2e_rest_flow.py::TestLeaseReclaim::test_admin_reclaims_only_stale_lease` —— operator 403 → 活跃租约 409 → 把 `lease.renew(now=time.time()-10000)` 伪造成僵尸 → 200 且 `instance_failed=true` → `GET /execution` 租约消失 → `GET /instances/{id}` 为 `failed`。
- **测试过程中抓到两个真实缺陷**（均已修复）：① 初版续期回查只读 `record.get("disabled")`，而 `StateStore.get_user()` 返回的行只有 `disabled_at`，禁用账号仍能续期 —— 新增 `_record_disabled()` 双口径后修复；② e2e 旧用例按“活跃租约可强收”断言 200，与新语义冲突，按 409→伪造 stale→200 的完整链路改写。

### 实机执行（待办，尚未实机验证）

- [ ] 双引擎真机：实例 A 占 Town03、实例 B 请求 Town05，确认 B 的 `load_world` 落在**自己的端点**（V2.8.0 会全部落在 base）且 A 世界不受影响；两实例并发加载地图确认无 `Client` 线程安全异常。
- [ ] 建普通账号登录 → admin 禁用该账号 → 用旧 Token 调 `POST /auth/refresh` 确认 `401`；恢复启用后再次续期应为 200 且 `role` 为库内当前值；降级后再验一次。
- [ ] 运行中实例执行强收确认 `409` 文案；杀 tick 线程/断 CARLA 等 TTL 过期后强收确认 200 + `instance_failed=true`、`GET /instances/{id}` 为 `failed`，随后创建新实例立即装配成功。
- [ ] 真实 CARLA 下 `POST /execution/engines/restart`，期间并发 `GET /health` 与 WebSocket 订阅，确认无请求堆积/超时（V2.8.0 期间整服务停摆）。
- [ ] 真实 `load_world`（≥10s）期间 `DELETE /instances/{id}`，确认日志出现 assembly cancelled、`GET /execution` 端点空闲、无孤儿运行器 tick。

### 分发

- `pyproject.toml` / `uv.lock` 版本提升 `2.9.0`，镜像 tag `hunter-sim:2.9.0`（`docker/docker-compose.yml` / `docker-compose.windows.yml` / `k8s/deployment.yaml` / `Makefile` 的 `IMAGE_TAG` / `docker/Dockerfile` 头注示例已同步）；文档（README、运维手册、用户手册、单机部署指南）同步 V2.9.0。
- 无新增第三方依赖；无库表结构变化与迁移（`users`/`token_revocations` 等表与 V2.8.0 一致，启动自动建表）。
- k8s / compose 环境变量无新增：本版只改代码路径，`EXECUTION_LEASE_*`、`CARLA_SUPERVISOR_*` 语义沿用 V2.7.0/V2.8.0。
- 升级步骤：`git pull` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`（或 `make up`）；单机指南拓扑需把 `build -t hunter-sim:2.9.0` 的 tag 与本步对齐。

### 待办

- [ ] `_assign_endpoint` 仍以控制面实例状态为准，回收与调度的一致性靠 `mark_instance_failed` 保证；后续可让调度**直接以租约为唯一真源**，彻底消除“状态与租约两份真相”。
- [ ] 端点级 `MapManager` 缓存与 `carla.Client` 无关闭路径：多引擎动态上下线场景需引入端点生命周期管理（当前端点数静态）。
- [ ] 续期回查为每次一次状态库读：外置 PostgreSQL 后可加短 TTL 缓存，避免高频 refresh 放大数据库压力。
- [ ] 并发重启同一端点的互斥仍靠 supervisor 内部状态机，可考虑在路由层加端点级异步锁以给出明确的 409/排队语义。

---

## V2.10.0 — 阶段八「代码审查缺陷修复」（Medium + Low）

**发布日期**：2026-10-23
**版本定位**：在 V2.9.0（Blocker + High）基础上继续修复代码审查报告中的 **Medium + Low** 问题，集中在**事件循环阻塞、进程内状态无界增长、安全校验缺口与接口契约一致性**四类。不新增功能、不引入新依赖、不改库表结构；仅 `GET /execution` 回退快照补字段、`StateStore.get_user()` 返回值补 `disabled` 键，以及关闭用户体系后的续期语义收紧。

### 审查结论（V2.9.0 遗留）

1. **Medium｜认证链路在事件循环内同步访问状态库**：用户管理路由（含 PBKDF2 100k 次日均计算）、`/auth/refresh` 回查用户表、JWT 中间件逐请求查吊销名单、API Key 摘要校验、WS 吊销查询全部同步执行，高并发登录/鉴权时整个事件循环被阻塞。
2. **Medium｜进程内状态无界增长**：`LoginFailureGuard._states` 按 IP 累积且无回收；快照写节流守卫 `_snapshot_write_guard["last"]` 按实例累积，销毁后不清理；`StateStore.prune_revoked_tokens()` 已实现但无任何调用点，`revoked_tokens` 表随时间单调增长。
3. **Medium｜关闭用户体系后旧 Token 仍可续期**：`/auth/refresh` 未检查 `PLATFORM_USERS_ENABLED`，用户表账号在用户体系关闭后仍能反复换取新 Token（登录路径已按开关跳过用户表，两条链路语义不一致）。
4. **Medium｜用户表两条读路径结构不一致**：`StateStore.get_user()` 返回原始行（禁用标记为 `disabled_at` 时间戳），`list_users()` 才派生布尔 `disabled` —— 这正是 V2.9.0“禁用账号仍可续期”缺陷的根因温床。
5. **Medium｜执行面回退快照缺字段**：`describe_execution()` 在执行平面未初始化时返回的 payload 缺少 `stale_leases` / `lease_ttl_seconds` / `map_affinity_enabled`，与 `ExecutionPlane.snapshot()` 的契约不一致，客户端/看板需做条件分支。
6. **Medium｜WebSocket 广播被慢客户端拖住**：`broadcast()` 串行 `await send_text()`，同一实例一个慢连接会阻塞其他所有订阅者；且握手与长连接均不校验吊销名单，已退出登录的 Token 仍可新建/保持订阅。

### 修复内容

- **认证链路下沉线程池（`api/routers/users.py` / `api/routers/auth.py` / `api/middleware/auth.py`）**：用户 CRUD、改密、续期、吊销、API Key 签发/列表/吊销中的全部 `StateStore` 调用改为 `run_in_threadpool`（含 PBKDF2 计算与 SQLite 读写）；`_guard_last_admin` 改为 async；JWT 中间件 `_is_revoked()` 与 API Key `verify_api_key()` 同样离开事件循环。登录路径原本已用线程池，本版把其余认证入口对齐。
- **限流守卫空闲回收（`api/middleware/rate_limit.py`）**：`LoginFailureGuard._states` 值扩展为 `(failures, blocked_until, last_seen)`；`record_failure` 在新键且达 `4096` 软上限时回收空闲超过 3600s 的记录，`retry_after` 查询到过期记录时顺带删除；`reset`/退避判定语义不变。
- **快照守卫与吊销名单清理（`api/runtime.py` / `api/main.py`）**：新增 `_forget_snapshot_guard()` / `_clear_snapshot_guards()`，在 `release_scene_runner`、`force_release_execution_lease`、`release_all_scene_runners` 中清理；守卫条目达 `4096` 时按活跃运行器集合兜底清理残留键。健康巡检新增 `_prune_revoked_tokens()`，按 3600s 节流调用 `StateStore.prune_revoked_tokens()`，避免每个巡检周期扫表。
- **续期遵守用户体系开关（`api/routers/auth.py`）**：`PLATFORM_USERS_ENABLED=false` 时仅内置管理员（`API_ADMIN_USERNAME`）可续期，用户表账号返回 `401` 并提示重新用内置账号登录；开关打开时保持 V2.9.0 的回查语义（禁用 401、删除后非内置 401、降级按库内新角色签发）。
- **用户表读路径对齐（`persistence/state_store.py`）**：`get_user()` 与 `list_users()` 一样派生布尔 `disabled`（字段异常按已禁用 fail-closed），原始 `disabled_at` 保留；`verify_user()` 仍直接用时间戳，行为不变。
- **执行面回退契约补齐（`api/runtime.py`）**：无执行平面时按 `EXECUTION_LEASE_HEARTBEAT_ENABLED` / `lease_ttl_seconds` 计算并返回 `stale_leases=0`、`lease_ttl_seconds`、`map_affinity_enabled=true`，与平面快照字段对齐。
- **WebSocket 广播隔离与吊销复核（`api/routers/websocket.py`）**：`broadcast()` 改为 `asyncio.gather` 并发发送，单条 `send_text` 设 5s 超时，失败/超时连接统一清理；新增 `_is_token_revoked()`（经 `asyncio.to_thread` 查库，读库失败按未吊销处理），握手阶段即拒绝已吊销 Token，长连接每 60s 心跳前复核一次，命中则 `4401` 关闭。

### 低危项同步修复

- `_resolve_map_manager()` 复用 `_is_base_endpoint()`，删除重复的 base 端点判定；`settings` 缺省时新建 `carla.Client` 仍设 10s 超时。
- `ExecutionPlane.heartbeat()` 将 `is_running` 读取移入注册表锁内，消除与释放/替换的毫秒级竞态。
- `ExecutionPlane.stale_instance_ids()` 修正 docstring，与“返回全部心跳超时租约”的实现一致。
- `release_scene_runner()` / `force_release_execution_lease()` 的 `active_engine_count` 判断与 `scene_world_map_id` 写入移入控制面锁，与装配路径的写入口径一致。
- `RequestLogMiddleware` 对 query 中的 `token` / `access_token` / `api_key` / `password` 值脱敏为 `***` 后再入日志。
- `EnginePool.snapshot()` 的 `stale_leases` 直接复用租约字典里已计算的 `stale` 标记，去掉一次重复遍历。

### 向后兼容

- `GET /execution` 仅在“执行平面未初始化”的回退分支新增 3 个字段，正常分支字段不变；客户端可无条件读取 `stale_leases` / `lease_ttl_seconds` / `map_affinity_enabled`。
- `StateStore.get_user()` 返回值新增 `disabled` 布尔键（增量）；`disabled_at`、`pass_hash` 等原有字段与 `verify_user()` 行为不变。
- 认证结果语义不变，仅执行位置从事件循环移到线程池；登录/改密/API Key 校验的响应码与文案保持原样。
- `PLATFORM_USERS_ENABLED=false` 时用户表账号续期由“可续期”改为 `401`（预期语义收紧，与登录路径对齐）；内置管理员不受影响。
- WebSocket 握手与长连接新增吊销校验：已吊销 Token 的新连接会被 `4401` 拒绝，存量连接在下一个 60s 心跳周期内断开（安全行为增强）。
- 日志中敏感 query 值显示为 `***`：排障时不能再从日志读取 Token/密钥（安全优先）。
- 无新增环境变量、无新增第三方依赖、无库表结构变化或迁移。

### 风险

- 线程池化后高并发认证会在默认线程池排队，极端压力下延迟上升，但不再阻塞其他 REST/WS 请求；后续可对登录单独限流。
- WebSocket 每连接每分钟一次吊销名单查询：大量订阅时读库次数 = 连接数/分钟，主键索引查询成本低，仍建议按实例连接数规划 SQLite 负载。
- `get_user()` 新增 `disabled` 键会改变“严格比较返回字典”的外部脚本行为（内部调用方已适配）。
- 快照守卫的软上限清理只删除“不在 `scene_runners` 中”的键：若实例被绕过释放路径直接删除，残留键要等到下一次软上限触发才清理。
- 日志 query 脱敏不可逆：需要原始参数复现问题时请使用请求体/客户端抓包。

### 验证

- `mypy src`（strict）通过：**113 个源文件无问题**。
- `pytest` 全量：**1047 项通过**（较 V2.9.0 的 1030 项新增 17 项），无失败、无跨用例污染。
- 覆盖率门禁：`pytest --cov=src/hunter_sim --cov-fail-under=80` 全量 **Total coverage 84.86% ≥ 80%**；重点模块 `api/middleware/rate_limit.py` 100%、`execution/engine_pool.py` 99%、`execution/plane.py` 94%、`api/routers/users.py` 91%。
- 新增/调整用例：`test_rate_limit.py`（失败状态软上限回收、查询时回收）；`test_state_store.py`（`get_user` 派生 `disabled`）；`test_runtime.py`（回退快照 3 字段契约）；`test_p1_ops_chain.py`（守卫 `_forget_snapshot_guard`、软上限兜底、吊销名单按小时节流与无存储跳过）；`test_users_router.py`（关闭用户体系后用户表账号续期 401、内置管理员仍可续期）；`test_websocket_router.py`（慢客户端不阻塞广播、吊销命中/缺 jti/无存储/读库失败）；新增 `test_request_logging.py`（query 脱敏 4 项）。

### 实机执行（待办，尚未实机验证）

- [ ] 并发压测 `/auth/token` 与 `/auth/users`（PBKDF2 100k 次），确认登录期间 `GET /health` 与 WebSocket 推送延迟无明显抖动。
- [ ] 建立 WS 订阅后调用 `POST /auth/revoke`，确认连接在下一个心跳周期内收到 `4401` 关闭；用已吊销 Token 新建连接应立即被拒。
- [ ] 置 `PLATFORM_USERS_ENABLED=false` 后用普通用户旧 Token 调 `/auth/refresh` 确认 `401`，内置管理员仍能续期。
- [ ] 长时间运行后检查 `revoked_tokens` 行数受小时裁剪控制、`LoginFailureGuard._states` 与快照守卫不再随请求/实例数单调增长。
- [ ] 多客户端订阅同一实例，注入一个不读消息的慢连接，确认其他客户端推送不受影响且慢连接在 5s 后被清理。

### 分发

- `pyproject.toml` / `uv.lock` 版本提升 `2.10.0`，镜像 tag `hunter-sim:2.10.0`（`docker/docker-compose.yml` / `docker-compose.windows.yml` / `k8s/deployment.yaml` / `Makefile` 的 `IMAGE_TAG` / `docker/Dockerfile` 头注示例已同步）；文档（README、运维手册、用户手册、单机部署指南）同步 V2.10.0。
- 无新增第三方依赖；无库表结构变化与迁移（`revoked_tokens`、`users` 等表与 V2.9.0 一致，启动自动建表）。
- k8s / compose 环境变量无新增：本版只改代码路径与巡检清理逻辑。
- 升级步骤：`git pull` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`（或 `make up`）；单机指南拓扑需把 `build -t hunter-sim:2.10.0` 的 tag 与本步对齐。

### 待办

- [ ] WebSocket 只在心跳周期复核**吊销名单**，账号禁用/删除仍不即时断开（需在心跳中增加用户表查询或引入 token 版本号）。
- [ ] 改密/删除用户仍不批量吊销其已签发 Token：需按 `user_id` 记录签发批次或引入“用户级 token 版本”。
- [ ] `audit_log()` 的 SQLite sink 仍在事件循环内同步写（单条 INSERT，影响小）；后续可改为有界队列 + 后台 writer。
- [ ] 端点级 `MapManager` / `carla.Client` 仍无关闭路径，端点动态上下线需引入生命周期管理。
- [ ] 并发重启同一端点仍靠 supervisor 内部状态机，路由层端点级互斥锁未实现。

---

## V2.10.1 — Docker 构建 pip 超时修复（网络环境）

### 现场

Windows + Docker Desktop 实机执行 `docker compose -f docker/docker-compose.yml build sim-service`：`requirements.txt` 安装阶段耗时异常（1100s+），随后在 `pip install carla==0.9.16` 下载 34MB wheel 时速度仅约 45 kB/s，最终报 `pip._vendor.urllib3.exceptions.ReadTimeoutError: HTTPSConnectionPool(host='files.pythonhosted.org')`，构建失败（exit code 2）。

### 根因

非代码缺陷：容器内 pip 直连 PyPI CDN 速度过慢。Docker/WSL2 容器不继承 Windows 系统代理，宿主机挂 VPN 对容器内下载无效；原 Dockerfile 未设 `--timeout/--retries`，也无镜像源切换入口。

### 修复内容

- `docker/Dockerfile`：新增 `ARG PIP_INDEX_URL` / `ARG PIP_TRUSTED_HOST`（默认官方源，不改变既有构建行为），runtime 阶段 `requirements.txt` 与 CARLA SDK 安装均接入镜像源参数，并统一加 `--retries 5 --timeout 120`；builder 阶段同步加重试/超时。
- `docker/docker-compose.yml`：`sim-service.build.args` 透传 `PIP_INDEX_URL` / `PIP_TRUSTED_HOST`（默认为官方源，可用环境变量覆盖）。
- `docs/单机部署指南.md`：§3.1 构建要点新增“慢速网络构建”说明（含阿里云镜像源示例与代理不继承提示）；§3.4 故障排查表新增 `ReadTimeoutError ... files.pythonhosted.org` 条目。

### 向后兼容

默认参数仍为 `https://pypi.org/simple` + `--retries 5 --timeout 120`，不传 build-arg 时构建行为与 patch1 前一致（仅抗超时能力增强）；无代码/接口/依赖变化。

### 风险

- 镜像源与 PyPI 存在同步延迟（小时级），选版本严格 pin 的包（carla==0.9.16）影响可忽略；使用第三方镜像源需自行信任其内容。

### 验证

- Dockerfile / compose 改动后语法校验无误（多阶段 ARG 作用域已在 base/runtime 两段分别声明）；本次未涉及 Python 代码，不影响 mypy/pytest 门禁。
- [ ] 实机验证待确认：在 D:\python\HunterSim 用镜像源参数重跑 build 并确认 artifacts 生成、容器 healthy（见待办）。

### 实机执行（待办）

```powershell
# PowerShell 下重跑构建（镜像源）：
$env:PIP_INDEX_URL="https://mirrors.aliyun.com/pypi/simple/"
$env:PIP_TRUSTED_HOST="mirrors.aliyun.com"
docker compose -f docker/docker-compose.yml build sim-service
docker compose -f docker/docker-compose.yml up -d sim-service
```

- [ ] 确认 build 成功且 `docker compose ps` 中 sim-service 转 healthy，`/health` 显示 `carla_sdk_installed=true`。
- [ ] 如仍超时，备选：Docker Desktop → Settings → Resources → Proxies 配置宿主机代理（需代理允许容器网络访问）。

### 分发

- 仅改 `docker/Dockerfile`、`docker/docker-compose.yml`、`docs/单机部署指南.md`；镜像版本/包版本不变，无需重新分发 hunter-sim 包。

---

## V2.10.2 — 桌面客户端出生点与传感器 Parent 易用性改进

### 现场

Windows 实机使用桌面客户端（HUNTER SE — CARLA 仿真客户端）：连接 Town03 后在 Add Actor 以默认坐标 (0,0,0.5) 点 Spawn → 日志“生成失败（位置非法/被占）”；随后在 Add Sensor 以默认 Parent=0 点 Attach → “ERROR: 父 Actor 不存在：0”；右侧画面一直 `Waiting for Signal...`。

### 根因

非连接/崩溃缺陷，为 GUI 易用性问题：

- 世界原点 (0,0) 在多数地图（含 Town03）不是合法出生点（空地/水面/路网外），`try_spawn_actor` 返回 None；
- Actor 未生成→ `_actors` 为空，而 Parent 输入框默认 0（CARLA 真实 actor id 自分配、非 0），挂载传感器必然“父 Actor 不存在”；无相机→无帧。

### 修复内容

- **A、出生点回退**：`sim_presets.py` 新增无 Qt 纯逻辑 `choose_spawn_point_index` / `pick_spawn_point`（count≤0 返回 None，preferred 越界回落随机，可注入 rng）；`sim_worker.py` 的 `_do_spawn` 新增 `use_spawn_point` 参数，勾选或坐标仍为默认 (0,0) 时从 `world.get_map().get_spawn_points()` 取合法出生点；失败日志附实际坐标与“可勾选使用地图出生点”提示，自车生成成功时回显 id 引导挂载。`actor_panel.py` 新增“使用地图出生点”复选框，`spawnRequested` 信号扩展为 `(str,float,float,float,bool)`。
- **B、Parent 自动回填**：`sensor_panel.py` 将 Parent 由 `QSpinBox` 改为可编辑 `QComboBox`，`set_parents()` 用已生成 actor id 回填下拉（保留当前输入），新增 `_parse_actor_id` 解析（非数字回退 0，由 worker 统一报错）；`main_window.py` 无需改动（`actorsChanged → set_parents` 已接线）。

### 向后兼容

- `request_spawn` 新增参带默认值 `False`，旧调用方不变；`spawnRequested` 信号多一个 bool，与新 `request_spawn` 签名对齐（同一仓库内接线）。
- Parent 从数字框改为可编辑下拉，仍可手动输入未列出的 id；交互语义不变。
- 无新增环境变量/第三方依赖，无库表变化。

### 风险

- 随机出生点可能在连续多次 Spawn 时选到相邻/相同位置导致互相占用（`try_spawn_actor` 返回 None）；日志会提示改用其他坐标或勾选出生点，用户可重试。
- 坐标恰为 (0,0) 的刻意生成会被回退逻辑拦截（(0,0) 在常见地图几乎总是非法，误伤概率极低）。

### 验证

- **flake8**（项目 setup.cfg 配置，v6.1.0）：改动的 5 个文件零报错。
- **mypy strict**：`sim_presets.py`（未排除，strict）与 `sim_worker.py`/panels（按 pyproject `ignore_errors` 排除）均无问题。
- **pytest**：全量 **1052 项通过**（较 patch1 前新增 5 项）；新增 `test_gui_logic.py` 对 `choose_spawn_point_index`（空/越界/优先/随机可复现）与 `pick_spawn_point` 的直接覆盖。

### 实机执行（待办，尚未实机验证）

- [ ] 桌面客户端连 Town03：不填坐标直接勾选“使用地图出生点” Spawn，确认自车落在路面且日志回显 id；Parent 下拉自动含该 id。
- [ ] 选 Parent 后 Attach RGB Camera + Start，确认右侧 SOURCE 出图（不再 `Waiting for Signal`）。

### 分发

- 仅改 `src/hunter_sim/gui/`（sim_presets / sim_worker / panels/actor_panel / panels/sensor_panel）与 `tests/test_gui_logic.py`、`user_manual.md`、`release.md`；需重新构建含 GUI extras 的桌面客户端环境（`pip install -e ".[gui]"`）后重启客户端生效。

---

## V2.11.0 — 数据采集分析系统接入全量重构（2026-10-23）

### 概述

本版本完成 HunterSim 与 数据采集分析系统的 Kafka 契约对齐：以 `carla.{sim_id}.sensor_data`（6 类消息）取代旧 `hunter.{vehicle_id}.telemetry/event/health` 发布链路，以 `carla.{sim_id}.vil_state` 取代旧 `telemetry_clean` 消费链路。所有实例按 `sim_id` 隔离 Topic 命名空间，支持多实例并行接入平台。

### 核心变更

| 模块 | 变更 |
|------|------|
| **消息契约层** | 新增 `cloud/sim_data_mapper.py`（6 类构造函数 + `SimStatusPayload` dataclass）；新增 `cloud/vil_state_parser.py`（解析 vil_state → TelemetryFrame） |
| **生产者** | 新增 `cloud/sim_data_producer.py`（`SimDataProducer`：key=sim_id、acks=all、有界缓冲 2000、DLQ 转发）；`CloudConnector` 聚合入口全面替换为 SimDataProducer |
| **配置模型** | `CloudSettings` 删除旧 `vehicle_id/telemetry_topic/event_topic/health_topic`，新增 `sim_id_prefix/sensor_data_topic_template/sensor_data_dlq_template/sensor_data_acks/sensor_data_max_inflight/status_report_interval_s/telemetry_proxy_interval_s/sim_id`；`KafkaSettings.telemetry_topic` 改为 `carla.{sim_id}.vil_state` 模板，新增 `sim_id/legacy_telemetry_topic` |
| **VIL 消费** | `VILDataConsumer` 支持 `{sim_id}` 模板渲染、sim_id 一致性校验、新/旧格式自动检测、`vil_state_parser` 集成 |
| **场景运行器** | `SceneRunnerService` 注入 `SimDataProducer`：1Hz `sim_status`、10Hz `sim_telemetry`、逐事件 `sim_event`；`DetectedEvent` 新增 `event_level/sim_time` |
| **评估回传** | `EvaluationEngine.publish_results()`（@staticmethod）发布 `sim_metrics` + `artifact`；`EvaluationReport.to_artifact_info()` 辅助；`CloudConnector.upload_bag` 成功后自动发布 `sensor_file` |
| **API / 实例** | `CreateInstanceRequest` 新增 `sim_id/calibration/kafka_topics`；新增 `VilCalibration/KafkaTopicConfig/BatchScenarioRequest` 模型；`SimInstance` 扩展 `sim_id/calibration/vil_state_topic/sensor_data_topic`；新增 `POST /instances/{id}/vil/calibrate` 与 `POST /instances/batch` |
| **监控指标** | 8 个新 Prometheus 指标：`SIM_STATUS_PUBLISHED_TOTAL`、`SIM_EVENT_PUBLISHED_TOTAL`、`SIM_METRICS_PUBLISHED_TOTAL`、`SENSOR_FILE_PUBLISHED_TOTAL`、`SIM_DATA_PRODUCER_ERRORS_TOTAL`(labeled)、`SIM_DATA_BUFFER_SIZE`(labeled)、`VIL_STATE_CONSUMED_TOTAL`、`VIL_E2E_LAG_MS`(Histogram) |
| **循环导入修复** | `vil_mapper/__init__.py` 改 PEP 562 `__getattr__` 延迟导入 `parse_vil_state`，消除 `cloud ↔ vil_mapper` 循环依赖 |
| **向后兼容** | `TelemetryProducer` 标注 @deprecated 保留；`legacy_telemetry_topic` 兼容旧 telemetry_clean 单机调试；`KafkaSettings.telemetry_topic` 渲染前保留原始模板 |

### 新增/删除文件

| 操作 | 文件 |
|------|------|
| 新增 | `cloud/sim_data_producer.py`、`cloud/sim_data_mapper.py`、`cloud/vil_state_parser.py` |
| 新增 | `tests/test_sim_data_producer.py`、`tests/test_sim_data_mapper.py`、`tests/test_vil_state_parser.py`、`tests/test_cloud_connector_sim.py`、`tests/test_vil_data_consumer.py`、`tests/test_scene_runner_service.py` |
| 修改 | `common/models.py`、`common/metrics.py`、`cloud/connector.py`、`cloud/__init__.py`、`cloud/bag_uploader.py`、`cloud/telemetry_producer.py`、`vil_mapper/vil_data_consumer.py`、`vil_mapper/__init__.py`、`scene_runner/scene_runner_service.py`、`scene_runner/event_detector.py`、`eval_service/evaluation_engine.py`、`eval_service/evaluation_report.py`、`api/runtime.py`、`api/models/__init__.py`、`api/routers/instances.py`、`resource_manager/instance_manager.py`、`.env.example` |

### Topic 命名规范

```
上行（发布 → 平台）：carla.{sim_id}.sensor_data        — 6 种 type
死信队列：           carla.{sim_id}.sensor_data.dlq    — Schema 校验失败/broker 不可达
下行（平台 → VIL）： carla.{sim_id}.vil_state          — 平台转发的实车状态（10Hz）
兼容旧格式（可选）： legacy_telemetry_topic            — 单机调试用
```

### 统一消息信封

```json
{
  "schema_version": "1.0.0",
  "sim_id": "sim-20261023-0001",
  "vehicle_id": "HUNTER-001",
  "scene_id": "uuid",
  "timestamp": 1724035200.123,
  "seq": 42,
  "type": "sim_status|sim_telemetry|sim_event|sim_metrics|sensor_file|artifact",
  "payload": { ... }
}
```

### 环境变量迁移

| 旧（V2.10.0） | 新（V2.11.0） | 说明 |
|---|---|---|
| `HUNTER_CORE_VEHICLE_ID` | 已删除 | sim_id 由实例创建时传入或自动 |
| `HUNTER_CORE_TELEMETRY_TOPIC` | `HUNTER_CORE_SENSOR_DATA_TOPIC_TEMPLATE` | `carla.{sim_id}.sensor_data` |
| `HUNTER_CORE_EVENT_TOPIC` | 已删除 | 统一走 sensor_data（type=sim_event） |
| `HUNTER_CORE_HEALTH_TOPIC` | 已删除 | 统一走 sensor_data（type=sim_status） |
| `KAFKA_TELEMETRY_TOPIC` | `KAFKA_TELEMETRY_TOPIC` | 默认值改为 `carla.{sim_id}.vil_state` |
| — | `KAFKA_SIM_ID` | 新增：当前实例 sim_id |
| — | `KAFKA_LEGACY_TELEMETRY_TOPIC` | 新增：兼容旧单机模式 |
| — | `HUNTER_CORE_SIM_ID_PREFIX` | 新增：GUI 单实例模式 sim_id 前缀 |
| — | `HUNTER_CORE_SIM_ID` | 新增：手动指定当前 sim_id |
| — | `HUNTER_CORE_STATUS_REPORT_INTERVAL_S` | 新增：sim_status 周期（1s） |
| — | `HUNTER_CORE_TELEMETRY_PROXY_INTERVAL_S` | 新增：sim_telemetry 周期（100ms） |

### 向后兼容声明

- `TelemetryProducer` 保留但不再被 `CloudConnector` 使用，供独立调试脚本继续使用。
- 未配置 `KAFKA_LEGACY_TELEMETRY_TOPIC`（默认空）时，VIL 仅订阅新格式 `carla.{sim_id}.vil_state`。
- API 端点完全兼容旧调用（新增字段均可选，不传时行为不变）。
- `CreateInstanceRequest.sim_id` 为空时由本服务自动生成（`sim-{YYYYMMDD}-{random4}`）。

### 测试验证

- 260 项 V2.11.0 相关单元测试 + 集成回归全部通过（0 failure）。
- 新增 6 个测试文件 + 更新 10 个既有测试文件。
- 循环导入已修复（`cloud.__init__` → `vil_state_parser` ← `vil_mapper.__init__`）。
- `publish_results` 改为 `@staticmethod`（无 self 引用）。

### 实机部署验证步骤

> 前提：已按单机部署指南完成源码安装 / Docker Compose 部署，CARLA 0.9.16 已启动，Kafka Broker 可达。

| # | 验证项 | 操作 | 预期结果 |
|---|--------|------|----------|
| 1 | 服务健康 | `GET /api/v1/sim/health` | `status=ok`，`carla_connected=true`，`kafka_connected=true`（平台启用时） |
| 2 | Kafka 连通 | `SimDataProducer.connect()` 或 `kafka-producer-perf-test` | 返回 True / 发送成功 |
| 3 | Topic 模板渲染 | 启动日志或 `GET /instances/{id}` 查看 `sensor_data_topic` / `vil_state_topic` | 形如 `carla.sim-20261023-0001.sensor_data`，含正确 sim_id |
| 4 | 创建实例（含 sim_id） | `POST /instances` body 指定 `sim_id`、`vehicle_id`、`calibration` | 响应 200，`data.sim_id` 与传入一致 |
| 5 | 下发场景 + 启动 | `POST /instances/{id}/scene` → `POST /instances/{id}/start` | 状态机转 `running`，无 503 |
| 6 | 上行消息验证 | `kafka-console-consumer --topic carla.{sim_id}.sensor_data --from-beginning --max-messages 10` | 收到 `type=sim_status`（1Hz）和 `type=sim_telemetry`（10Hz）消息，信封字段完整 |
| 7 | sim_event 触发 | 在场景中制造碰撞/急刹事件 | consumer 中出现 `type=sim_event` 且 `payload.event_level` 非空 |
| 8 | VIL 消费链路 | 向 `carla.{sim_id}.vil_state` 写入测试帧 → 查看实例日志 | VILDataConsumer 输出 “consumed vil_state” 且映射为 TelemetryFrame |
| 9 | 评估回传 | 场景结束后触发评测 → 观察 sensor_data Topic | 出现 `type=sim_metrics`（含 scores）和 `type=artifact`（含 download_url） |
| 10 | Bag 上传 → sensor_file | 实例停止后配置 `bag_upload_enabled=true` → 观察 Topic | `upload_bag` 回调后自动发布 `type=sensor_file` |
| 11 | DLQ 转发 | 手动投入格式错误消息到 producer | `carla.{sim_id}.sensor_data.dlq` 可消费到失败消息 |
| 12 | Prometheus 指标 | `GET /metrics` | 包含 `huntersim_sim_status_published_total`、`huntersim_vil_state_consumed_total`、`huntersim_vil_e2e_lag_ms` 等新指标 |
| 13 | 回归确认 | `pytest tests/ -x -q` | 260+ 用例全部通过，无 failure |

### 待办 / 已知边界

- 生产环境多副本需外置 Kafka 凭证与 Redis 缓冲（当前为进程内有界 deque）。
- DLQ 消费侧告警与自动重试属平台侧职责，本服务仅负责写入。
- `sensor_file` 消息中 `start_time/end_time/frame_count` 当前传入 0（需与 bag 录制元数据打通，后续版本补充）。

---

## V2.12.0 — 接入方案代码审查缺陷修复（2026-10-24）

### 概述

对照《CARLA 仿真系统接入数据采集与分析系统方案》（V1.0，1961 行）对 V2.11.0 落地实现做逐条审查，覆盖 14 个生产文件，修复**契约不符、发布链路断点、连接/内存泄漏、并发竞态**四类缺陷。审查结论：方案主体链路已打通，但存在 1 处契约严重偏离（vil_state 扁平格式）、3 处死代码未接线、2 处确定泄漏/死锁风险。

### 核心变更

| 类别 | 模块 | 修复内容 |
|------|------|----------|
| 契约对齐 | `cloud/vil_state_parser.py` | 重写对齐方案 §5.3：支持 `twist.linear[]`/`angular[]` 数组格式、`chassis.velocity`/`steering_angle`、`perception.objects[].object_id` 字符串（CRC32 稳定映射为非负 int）、`calibration` 段、`source_seq`/`source_timestamp`/`forwarded_at` 透传；`pose` 缺失改为抛 `KeyError` 走 DLQ，不再静默补 0 |
| 契约对齐 | `cloud/sim_data_mapper.py` | `sim_event` 增 `event_id`（幂等键，方案 §7.3.1，缺省 `uuid4().hex`）；`sim_status` 增 `events_triggered`（§5.4）；`sim_telemetry` 并发 `steering_angle`（规范名）与 `steering`（兼容别名）；`sensor_file` 增 `md5`/`format`/`topics`；`build_sim_status` 支持 `vehicle_id` |
| 发布链路 | `scene_runner/scene_runner_service.py` | `sim_status` 改用 `next_seq()` 递增（原恒 0，导致平台 `(sim_id, seq)` 幂等键失效）；状态跃迁即时上报 + PAUSED 期间按周期上报（原仅 1Hz 轮询且 PAUSED 完全静默）；终态补发幂等（`_terminal_status_published`）；`_handle_event` 接线使 `publish_event_to_platform()` 真正生效（原为死代码）；上报周期可配（`status_interval_s`/`telemetry_interval_s` 取自 `CloudSettings`，含下限钳制） |
| 死锁规避 | `scene_runner/scene_runner_service.py` | `_handle_state_change` 改用回调入参 `snapshot`，不再回查 `get_state_snapshot()` —— `SceneStateManager._lock` 为**不可重入** `Lock` 且持锁调用回调，回查会自死锁 |
| 资源回收 | `execution/plane.py` | 云端 producer 生命周期闭环：`release()` 与取消分支关闭 producer 并移出字典（原永不关闭 → Kafka 连接与内存泄漏）；新增 `_producer_lock` 保护 `_cloud_producers`/`_instance_sim_ids`，消除装配期无锁写竞态 |
| 实例校验 | `resource_manager/instance_manager.py` | `sim_id` 正则校验 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`；模式必填校验（VIL 需 `vehicle_id`、REPLAY 需 `replay_config`、非 VIL 不得携带 `calibration`）；同一 `vehicle_id` 仅允许一个活动 VIL 会话（方案 §6.4）；`sim_id` 重复直接拒绝；`SimInstance` 持久化并恢复 `sim_id`/`calibration`/`vil_state_topic`/`sensor_data_topic`（原重启后丢失平台绑定） |
| HTTP 语义 | `common/exceptions.py`、`api/error_handlers.py`、`api/routers/instances.py` | `ResourceError` 新增可选 `http_status` 提示：入参非法 → **400**、`sim_id` 重复/同车 VIL 互斥 → **409**（原先一律 503，平台侧会把调用方参数错误当作服务故障重试并告警）；GPU/引擎/配额耗尽不加 hint，仍返回 503 |
| API | `api/routers/instances.py` | 实例响应回填 `sim_id`/`vil_state_topic`/`sensor_data_topic` |
| 健壮性 | `cloud/sim_data_producer.py` | 新增 `SIM_DATA_DROPPED_TOTAL` 指标；本地缓冲溢出计数 + 告警（原静默丢最旧）；`flush()` 重投注册 errback（原投递失败被静默吞掉） |
| 健壮性 | `vil_mapper/vil_data_consumer.py` | command_result 回读改为就地更新最新帧，不再重复入环（原污染 `total_received` 与延迟直方图，且与消费线程存在写竞态）；`sim_id` 为空时不订阅字面量模板（原会静默卡在永远无数据的 Topic）；Topic 模板未知占位符降级跳过而非 `KeyError` 中断订阅；`sim_id` 不匹配计入丢弃指标 |
| 并发/性能 | `vil_mapper/vil_sync_service.py` | 断流（`SimTimeoutError`）日志 5s 限频；`stats`/`_latency_samples`/`_tick_times` 写入加锁 |
| 并发/性能 | `vil_mapper/vil_data_consumer.py` | `_update_lag` 由逐分区 `position(tp)` 改为一次 `position(assignments)`，减少 RPC 次数 |
| 类型门禁 | `api/models/__init__.py`、`cloud/connector.py`、`scene_runner/scene_runner_service.py` | 修复 3 处 mypy strict 错误（`dict`→`dict[str, Any]`、`Callable`→`Callable[..., Any]`、移除失效 `type: ignore`），`mypy src/hunter_sim` 恢复 0 错误 |

### 新增/变更指标

| 指标 | 类型 | 标签 | 含义 |
|------|------|------|------|
| `huntersim_sim_data_dropped_total` | Counter | `sim_id`、`reason` | 上行消息被丢弃数（当前 `reason=buffer_overflow`：本地有界缓冲满时丢最旧） |
| `huntersim_vil_message_dropped_total` | Counter | `reason` | 新增 `reason=sim_id_mismatch` 取值（原有 `out_of_order`/`duplicate_seq`） |

### 测试验证

- 全量回归 `pytest -q`：**1193 passed**，0 failure。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 116 source files**。
- 新增回归用例（共 54 例）：
  - `tests/test_vil_state_parser.py`：§5.3 契约 9 例（数组 twist / `chassis.velocity` / CRC32 `object_id` / `calibration` / 缺失 `pose` 走 DLQ）
  - `tests/test_sim_data_mapper.py`：V2.12 契约 8 例（`event_id` / `events_triggered` / `steering_angle` / `md5`+`format`+`topics`）
  - `tests/test_scene_runner_service.py`：发布链 5 例（跃迁即时发布 / seq 单调 / `vehicle_id`+`events_triggered` / 终态仅一次 / 事件上报）
  - `tests/test_resource_manager.py`：校验与持久化 10 例（模式必填 / `sim_id` 正则 / 重复拒绝 / 同车互斥 / 持久化往返 / 400、409 状态码 hint）
  - `tests/test_execution_plane.py`：producer 生命周期 3 例（释放即关闭 / 复用不重建 / 取消分支关闭）
  - `tests/test_sim_data_producer.py`：溢出计数与 errback 4 例
  - `tests/test_vil_data_consumer.py`：V2.12 加固 6 例（命令回读不重复入环 / Topic 模板降级 / 空 `sim_id` / `sim_id_mismatch` 指标）
  - `tests/test_instances_router.py`：HTTP 语义 3 例（VIL 缺 `vehicle_id` → 400 / 非法 `sim_id` → 400 / 重复 `sim_id` → 409）
  - `tests/test_vil_sync_service.py`（新增文件）：并发与日志治理 6 例（stats 快照副本 / 平均延迟推导 / 断流告警 5s 限频但逐帧计数 / 健康周期统计）

### 待办 / 待确诊

以下缺口经本次审查**确认存在但未修复**，需后续版本处理（不得按已闭环理解）：

- **`EvaluationEngine.publish_results()` 在生产链路无调用方**：全仓检索仅见定义（`eval_service/evaluation_engine.py`）与自身异常日志，`EvaluationEngine` 亦无实例化点。因此 `type=sim_metrics` 与 `type=artifact` 消息**当前不会被发出**；V2.11.0 中「评估回传」条目应据此现状理解，闭环需补齐「场景终止 → 评估 → 发布」的装配与 API 触发点。
- **`VILSyncService` 未被实例化**：仅 `vil_mapper/__init__.py` 导出，无生产装配点，VIL 同步循环实际未运行。
- **VIL 断流未上报 `sim_status(PAUSED)`**：方案 §8.2.3 要求实车数据中断时主动上报暂停语义，当前仅本地日志限频告警。
- **`VILSyncService` / `VILDataConsumer` 与 `SimDataProducer` 尚未打通**：VIL 侧未发布任何上行消息。
- `sensor_file` 的 `start_time`/`end_time`/`frame_count` 仍传 0（沿用 V2.11.0 待办）。

---

## V2.13.0 — HunterCore CARLA 管理面闭环（2026-10-28）

### 概述

新增独立包 `hunter_sim.platform_adapter`，以 `huntersim carla-manager` 进程提供 **CARLA 管理面控制平面**（默认 `127.0.0.1:8090`，仅内网、无鉴权头、不暴露 Ingress/NodePort）。HunterCore `scene-service` 通过 `CARLA_MANAGEMENT_ENDPOINT` 调用 8 个端点，完成实例创建、场景下发、进度/结果轮询与暂停/恢复/停止全链路。

适配器复用既有执行面（`ExecutionPlane` / `SceneRunnerService`）、数据面（`SimDataProducer` / `sim_data_mapper` / `VILDataConsumer` / `VILSyncService`）与评估/产物能力，不复制场景执行逻辑。V2.12.0 遗留的 `sim_metrics`/`artifact` 发布、`VILSyncService` 装配、VIL 断流 `PAUSED` 三项已在管理面链路闭环，并修正 `sim_telemetry` 的 `pose.yaw`、数值型 `velocity`/`acceleration` 等契约偏差。

### 核心变更

| 类别 | 模块 | 内容 |
|------|------|------|
| 控制平面 | `platform_adapter/app.py` | 新增 8 个平台端点与 `GET /health`；生命周期内完成注册表连接、重启恢复、执行器启停；实例视图同时返回 `sim_instance_id`/`instance_id`/`id`，状态使用平台词汇并附 `carla_status` |
| 串行调度 | `platform_adapter/executor.py` | 单 CARLA 世界串行队列：同一时刻只运行一个场景；`create`/`submit` 立即返回，地图加载（10~30s）在后台完成；相邻 revision 合并，只执行最新场景 |
| 幂等与合并 | `platform_adapter/service.py` | `sim_id` 命中非终态实例直接返回；同 `scene_id` 已有活动实例返回已有实例；`create` 后紧随的 `submit` 若配置等价（忽略 `quality`）不重启世界，配置真正变化才提高 revision 并重跑 |
| 重启恢复 | `platform_adapter/store.py` | 独立 SQLite 注册表（实例/场景/sim_id/进度/结果/看门狗截止时间），启动时把所有非终态实例标记为 `failed(message=adapter restarted)`，避免平台永久轮询 |
| 看门狗 | `platform_adapter/executor.py` | 超时阈值 `duration × 3 + 120s`（`ADAPTER_WATCHDOG_FACTOR` / `ADAPTER_WATCHDOG_GRACE_SECONDS`），超时停止运行器并置 `failed(message=watchdog_timeout)`；运行期间 0.5s 级落库进度 |
| 场景映射 | `platform_adapter/scene_mapper.py` | 只读平台已合并的 `scene_config`，**不重复应用 `param_overrides`、不改 `map`**；不支持的参与者行为/仿真模式显式失败（`unsupported_behavior:<value>` / `unsupported_mode:<mode>`），不做静默降级；`replay` 明确不支持 |
| VIL 数据面 | `platform_adapter/vil.py`、`vil_mapper/vil_sync_service.py` | VIL 运行时消费 `carla.{sim_id}.vil_state`（默认消费组 `carla-vil`），latest-wins + odom→map 标定 + `extrapolation_ms` 外推；`apply_once()` 挂到场景唯一 tick，禁止第二个 `world.tick()`；断流按 3.0 m/s² 减速至停车并上报 `PAUSED(message=vil_data_interrupted)`；会话/场景切换清空帧缓存与乱序闸门 |
| 回传面 | `platform_adapter/executor.py`、`platform_adapter/artifacts.py` | 场景结束后用 `EvaluationEngine` 生成评估结果，发布 `sim_metrics` 与 `artifact`；产物 `eval.json`/`events.jsonl`/`run.log` 先落本地，再尽力预签名上传 `hunter-scene-assets`，失败不阻断结果；`object_key` 形如 `scenarios/simulations/{sim_id}/{scene_id}/{name}` |
| 遥测契约 | `cloud/sim_data_mapper.py`、`scene_runner/scene_runner_service.py` | `sim_telemetry.pose` 统一提供 `yaw`（保留 `heading` 别名）与真实 `z`（`roll`/`pitch` 字段保留、缺省 0）；`velocity`/`acceleration` 改为契约要求的 number；`twist.vx/vy` 由速度与航向分解；`twist` 保留向量语义；支持可选 `sim_time`；`sim_status.updated_at` 改为 Unix epoch 秒（平台对外视图仍为 ISO8601 UTC） |
| 运行器扩展点 | `execution/plane.py`、`scene_runner/scene_runner_service.py` | 新增 `runner_hooks`（`pose_driver` / `sample_sink` / `status_provider`）与 `producer_for_sim_id()` / `producer_for_instance()`；`SceneRunnerService` 暴露 `world`/`ego_vehicle`/`get_ego_state()`，供 VIL 绑定与进度视图读取 |
| CLI | `cli/main.py` | 新增 `huntersim carla-manager`，支持 `--host` / `--port` / `--db-path` / `--log-level`，默认取 `ADAPTER_*` 环境变量 |

### 控制平面端点（默认 8090，仅内网）

| 方法与路径 | 语义 |
|------------|------|
| `POST /api/v1/instances` | 创建实例并立即入队；请求含 `scene_id`/`scene_name`/`scene_config`/`sim_id`/`mode`/`vehicle_id`/`vil`/`quality`；响应回显平台 `sim_id` 与三种实例 ID 键名 |
| `GET /api/v1/instances?scene_id=` | 按场景查询进行中/历史实例；无匹配返回 **200** + `{"items": []}`；不带参数时返回全部（创建时间倒序） |
| `POST /api/v1/instances/{id}/scenario` | 下发/重发场景配置；`scene_config` 已由平台合并 `param_overrides`；不存在返回 **404** |
| `GET /api/v1/instances/{id}` | 进度快照（状态/进度/碰撞/车道偏离/自车状态/时间戳）；不存在返回 **404** |
| `GET /api/v1/instances/{id}/result` | 结果视图；**非终态也返回 200 + 当前状态**（平台据此映射 3003），终态附 `success`/`evaluation`/`success_criteria_result`/`artifacts`/`failure_reason` |
| `POST /api/v1/instances/{id}/pause` | 幂等暂停；`status=running` 且 `carla_status=PAUSED`、`message=paused` |
| `POST /api/v1/instances/{id}/resume` | 幂等恢复；终态实例原样返回 |
| `POST /api/v1/instances/{id}/stop` | 幂等停止并回收 CARLA 资源；终态为 `canceled` |
| `GET /health` | 容器 liveness/readiness 探针 |

响应中的平台状态映射如下（未知原始状态**按失败处理**，不猜测）：

| CARLA/内部状态 | 平台状态 | 说明 |
|----------------|----------|------|
| `CREATED` / `LOADING` / `READY` / `PENDING` | `pending` | 世界加载中 |
| `RUNNING` | `running` | 正常运行 |
| `PAUSED` | `running` | 通过 `message=paused` 表达暂停 |
| `COMPLETED` / `SUCCEEDED` | `succeeded` | 场景正常结束 |
| `FAILED` | `failed` | 失败原因写入 `message` |
| `CANCELED` / `CANCELLED` | `canceled` | 平台停止或回收 |
| 其他未知值 | `failed` | fail-closed |

### 执行与恢复语义

- **单世界串行**：适配器只维护一个执行队列；实例按创建顺序执行，同一时刻只有一个场景运行，符合 CARLA 单世界约束。多实例请求排队而非并发加载。
- **立即返回**：`create` 只做幂等检查与入队，`submit` 只更新配置/revision；两者都不等待 `load_world`。平台应按 `pending → running → 终态` 轮询。
- **场景合并**：平台 `create` 时已携带完整 `scene_config`，随后的 `submit` 通常是同一份配置；适配器用规范化 JSON 比较（忽略 `quality` 元数据），配置等价时不重启，避免重复 `load_world`。
- **重启恢复**：进程重启不会续跑旧世界；所有 `pending`/`running` 实例统一置 `failed`，`message=adapter restarted`，由平台决定是否重新创建。已进入终态的实例保留结果可查。
- **看门狗**：从场景开始加载起计时，阈值 `duration × 3 + grace`；超时后停止运行器、释放端点并置 `failed(message=watchdog_timeout)`，防止单场景占满世界。
- **失败可见**：场景映射错误直接写实例 `message`（如 `unsupported_mode:replay`、`unsupported_behavior:xxx`、`invalid_scene_config:map`），不会以“成功但空跑”掩盖；执行环境不可用写 `execution_unavailable:<detail>`，内部异常写 `adapter_internal_error:<type>`。
- **平台已合并配置**：适配器不重新应用 `param_overrides`，也不修改 `scene_config.map`。平台需要覆盖参数时应在下发前完成合并。

### VIL 数据面

- **订阅**：`carla.{sim_id}.vil_state`，默认消费组 `carla-vil`（可由 `KAFKA_GROUP_ID` 覆盖）；`sim_id` 取平台 create 时原样回显的值，空值不订阅字面量模板。
- **标定**：平台 `vil.calibration` 的 `map_x/map_y/map_heading/odom_x/odom_y/odom_heading` 转为 `CalibrationParams`：
  - `yaw0 = -map_heading - odom_heading`
  - `x0 = map_x - (odom_x*cos(yaw0) - odom_y*sin(yaw0))`
  - `y0 = map_y + (odom_x*sin(yaw0) + odom_y*cos(yaw0))`
- **同步**：`TelemetryBuffer` latest-wins；`PoseExtrapolator` 在 `extrapolation_ms` 内做延迟补偿；每 tick 在 `world.tick()` 之前应用一次位姿，避免与场景运行器并发 tick。
- **断流**：超过 `max_data_latency_ms` 或尚无首帧时，按 3.0 m/s² 逐步减速至停车（不冻结在最后一帧）；健康状态判定为中断后，`sim_status` 上报 `PAUSED`、`message=vil_data_interrupted`；恢复收帧后回到 `RUNNING`。
- **会话切换**：自车 Actor 替换/场景重载时清空帧缓存并重置 `VILDataConsumer` 的 seq/timestamp 闸门，避免新会话首帧被误判为乱序丢弃。
- **配置覆盖**：`vil.extrapolation_ms` 与 `vil.data_timeout_ms` 可按实例覆盖（分别钳制 0~1000ms、100~5000ms）。

### 回传面与产物

- `sim_metrics`：场景结束后发布评估等级、`passed`、安全/效率/舒适分项、任务完成率、成功判据结果、接管标记。
- `artifact`：每个产物发布 `name`/`bucket`/`object_key`/`size_bytes`/`sha256`/`media_type`，Bucket 默认 `hunter-scene-assets`。
- 产物生成：`eval.json`（评估结果）、`events.jsonl`（检测事件）、`run.log`（运行摘要）。
- 上传：配置 `HUNTER_CORE_ENABLED=true` 且 `HUNTER_CORE_JWT_TOKEN` 有效时调用 data-collector `/api/v1/data/files/presign` 与 `/complete`；上传失败只告警，本地副本与结果登记仍保留（`object_key` 使用约定键）。
- 无 producer（未启用平台接入）时，指标/产物发布安全跳过，不影响场景结果与 `GET .../result`。

### 新增配置（`ADAPTER_*`）

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `ADAPTER_HOST` | `127.0.0.1` | 监听地址；仅内网/本机，不要设为 `0.0.0.0` 后暴露公网 |
| `ADAPTER_PORT` | `8090` | 控制平面端口（平台 `CARLA_MANAGEMENT_ENDPOINT` 对应） |
| `ADAPTER_DB_PATH` | `data/adapter/carla_instances.db` | 实例注册表 SQLite 路径（重启恢复/幂等） |
| `ADAPTER_ARTIFACTS_DIR` | `data/adapter/artifacts` | 产物本地暂存目录 |
| `ADAPTER_ARTIFACT_BUCKET` | `hunter-scene-assets` | 产物对象存储 Bucket |
| `ADAPTER_BUSY_TIMEOUT_SECONDS` | `5.0` | SQLite 忙等待超时 |
| `ADAPTER_WATCHDOG_FACTOR` | `3.0` | 看门狗时长倍数 |
| `ADAPTER_WATCHDOG_GRACE_SECONDS` | `120` | 看门狗基础宽限（秒） |
| `ADAPTER_PROGRESS_INTERVAL_SECONDS` | `0.5` | 进度落库间隔（秒） |
| `ADAPTER_DEFAULT_DURATION_SECONDS` | `60` | 场景未提供 duration 时的默认时长 |
| `ADAPTER_MAX_SCENE_SECONDS` | `7200` | 平台下发时长上限；超限映射失败 |

平台侧对应配置：`CARLA_MANAGEMENT_ENDPOINT=http://127.0.0.1:8090`（跨机部署填内网地址）；创建实例、下发场景为**非幂等**调用，平台不自动重试，暂停/恢复/停止为幂等调用。

### CLI

```bash
huntersim carla-manager                    # 默认读取 ADAPTER_*，监听 127.0.0.1:8090
huntersim carla-manager --host 0.0.0.0 --port 8090
huntersim carla-manager --db-path data/adapter/carla_instances.db --log-level debug
```

### V2.12.0 待办闭环情况

| V2.12.0 待办 | V2.13.0 状态 | 说明 |
|--------------|--------------|------|
| `EvaluationEngine.publish_results()` 无生产调用方 | **管理面链路已闭环** | 执行器直接实例化 `EvaluationEngine`，场景结束后发布 `sim_metrics` 与 `artifact`；`publish_results()` 本身仍未被调用 |
| `VILSyncService` 未被实例化 | **管理面链路已闭环** | `VILRuntime` 按实例创建并绑定 `VILSyncService`，挂到场景唯一 tick 循环 |
| VIL 断流未上报 `sim_status(PAUSED)` | **已闭环** | `status_provider` 在断流时覆盖为 `PAUSED(message=vil_data_interrupted)` |
| `VILSyncService`/`VILDataConsumer` 与 `SimDataProducer` 未打通 | **管理面链路已闭环** | VIL 实例经 `SceneRunnerService` 发布 `sim_telemetry`/`sim_status`/`sim_event`；适配器另外发布 `sim_metrics`/`artifact` |
| `sensor_file.start_time`/`end_time`/`frame_count` 仍为 0 | **未修复** | 沿用 V2.11.0 待办，bag 上传链路未改动 |

> 上述闭环仅适用于 `carla-manager` 管理面装配路径；`/api/v1/sim` 旧 REST 入口的 VIL 装配不在本次改动范围。

### 测试验证

- 全量回归 `pytest -q`：**1289 passed**，0 failure。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 126 source files**。
- 覆盖率：全仓 **84.77%**；`platform_adapter` 包 **88.76%**。
- 新增适配器测试 **95 例**（7 个文件）：
  - `test_platform_adapter_app.py`（20）：8 端点契约、空查询、404、ISO 时间戳、状态映射、生命周期恢复
  - `test_platform_adapter_executor.py`（23）：串行队列、revision 合并、看门狗、暂停/恢复/取消、评估/发布、重启清理
  - `test_platform_adapter_vil.py`（12）：标定公式、外推、断流减速、PAUSED 覆盖、会话切换重置
  - `test_platform_adapter_mapper.py`（12）：场景/参与者/事件/天气映射、`param_overrides` 不重复应用、不支持行为/模式显式失败
  - `test_platform_adapter_service.py`（11）：`sim_id`/`scene_id` 幂等、create/submit 合并、控制语义
  - `test_platform_adapter_artifacts.py`（10）：产物落盘、object_key、预签名上传成功/失败降级
  - `test_platform_adapter_store.py`（7）：注册表 CRUD、幂等查询、重启标记
- 既有文件补充：`test_vil_data_consumer.py` 增加乱序闸门重置 1 例；`test_sim_data_mapper.py` 同步 `sim_telemetry`/`updated_at` 契约断言。

### 待办 / 已知边界

- `sensor_file` 的 `start_time`/`end_time`/`frame_count` 仍传 0（V2.11.0 遗留）。
- `sim_telemetry.sim_time` 已支持但当前场景运行器未传，消息中不出现该字段；平台侧应按可选字段处理。
- 管理面单实例串行，不支持同一进程并行跑多个 CARLA 世界；需要并行请部署多个管理面进程/端口并在平台侧分片。
- 适配器无鉴权，安全边界依赖网络隔离；禁止把 8090 暴露到公网或经 Ingress/NodePort 转发。
- 产物预签名上传失败只保留本地文件与约定 `object_key`；需要可下载时需修复 JWT/MinIO 连通后重跑或手工补传。

---

## V3.0.0 — 仿真端收敛与 VIL / 传感器链路补齐

**发布日期**：2026-11-02
**版本定位**：仿真端只做「执行」（跑 CARLA、用实车数据驱动虚拟自车、回传状态/事件/指标/传感器文件/画面），治理能力全部归云端；补齐 VIL 车辆状态同步与传感器录制–上传–通知全链。

### 概览

目标拓扑收敛为两个进程：

```
huntersim carla-manager  :8090   唯一业务入口（内网、无鉴权）
huntersim probes         :8080   只读探针面（/health + /metrics）
```

数据面契约不变：消费 `carla.{sim_id}.vil_state`，发布 `carla.{sim_id}.sensor_data`（6 类 type）+ `.dlq`。

### 破坏性变更

| 项 | 变更 |
|---|---|
| 业务面 | `/api/v1/sim` 全部端点删除；8080 只保留 `/health`（+`/health/live`、`/health/ready`）与 `/metrics` |
| 鉴权 | JWT / API Key / 用户 / 角色 / 限流 / 登录退避全部移除（安全边界改为网络隔离） |
| 模块 | 删除 `gui/`、`replay_service/`、`api/`、`persistence/`、`resource_manager/` |
| 配置前缀 | 删除 `API_*` / `STATE_*` / `PLATFORM_*` / `GUI_*`；新增 `PROBE_*`；`KAFKA_COMMAND_TOPIC` 删除 |
| 依赖 | 删除 `python-jose[cryptography]` / `websockets` / `python-multipart` / `aiofiles`；新增 `mcap` / `mcap-ros2-support`；删除 `[gui]` extra |
| CLI | `huntersim serve` → `huntersim probes`；`doctor` 删除 `state_store`/`users`/`jwt`，新增 `adapter_db`/`recordings_dir`/`mcap` |
| 版本 | `2.13.0` → `3.0.0`（同时修正 README 与包版本漂移） |

### 一、模块裁剪与替代

- 新增 `probes/`：`create_probes_app()` 仅注册 `GET /health`、`/health/live`、`/health/ready`、`GET /metrics`。`/health` 通过 `PROBE_ADAPTER_URL` 拉取控制面快照并透传 `carla_connected` / `carla_probe_error` / `active_instance` / `vil_state` / `sensor` / `cloud` / `version`；上游不可达仍返回 **200 + `status=degraded`**，失败原因写 `upstream.error`（避免容器 liveness 反复杀进程）。
- `common/models.py` 精简：删除 `APISettings` / `PlatformSettings` / `StateSettings` / `GuiSettings`；新增 `ProbeSettings`（`PROBE_` 前缀）；`ResourceSettings` 仅留 `instance_max_lifetime_seconds` / `health_check_interval_seconds`；`HunterSimSettings` 新增 `adapter` 字段（与 8090 共用同一份配置对象）。
- 编排收敛：`docker/Dockerfile` 去 `--workers`，`ENTRYPOINT huntersim` + `CMD carla-manager`，`EXPOSE 8090 8080`；`docker-compose.yml` 为 `sim-service` + `probes` + `kafka` + `prometheus` + `alertmanager` + `grafana`（`carla-engine` 收进 `--profile carla`）；`docker-compose.windows.yml` 为 `carla-server` + `sim-service` + `kafka`；`k8s/deployment.yaml` 改为单 Pod 双容器（`sim-service` + `probes`）、`replicas: 1`；`Makefile` 为 `manager` / `probes` / `test` / `coverage` / `typecheck` / `lint`。

### 二、VIL Bridge 补齐

- 新增 `vil_mapper/frame_aligner.py`：把 10–50Hz 实车帧规约到固定 10Hz 栅格。`grid_index = floor(now × target_hz)` 同栅格去重（降采样）；跨 `now` 的左右帧线性插值（航向最短弧）→ `interpolated`；仅左帧且在 `max_extrapolation_ms` 内 → `extrapolated`；其余 → `nearest` 并记录 `skew_ms`。
- `vil_mapper/vil_sync_service.py`：`apply_once()` 改走 `FrameAligner.next(now)`；新增舵角写入（`set_wheel_steer_angle` 前左/前右）、灯光同步（`StateVisualizer.apply_vehicle_lights`）、感知叠加（`PerceptionOverlay`，每 3 个栅格绘制一次）。CARLA 调用失败降级为 debug 日志，不影响 tick。
- `cloud/vil_state_parser.py`：新增 `lights` 段解析（`left_turn`/`right_turn`/`low_beam`/`hazard`，顶层或 `chassis.lights`），缺省时不写入任何键（不改动已开灯光）；`chassis.steering_angle` 内部统一**弧度**，报文标注 `steering_unit="deg"` 时解析阶段换算。`VehicleState` 增加 `lights`。
- `platform_adapter/vil.py`：装配 `FrameAligner` / `StateVisualizer` / `PerceptionOverlay`；`vil_config` 支持 `target_hz` / `overlay_enabled` / `lights_enabled` 覆盖；`status_override()` 在连续 `nearest` 且 `skew > 2×max_data_latency_ms` 时同样上报 `PAUSED(vil_data_interrupted)`。

### 三、Sensor Emulator 落地

- 新增 `sensor_sim/profiles.py`：`helios_16p`（16 线/150m/10Hz/FOV ±15°/σ=0.02m/131072 pts·s⁻¹）、`d435`（RGB 1280×720 HFOV 69° 30fps + Depth 1280×720 HFOV 87° 0.2–10m）、`ch10x`（IMU 100Hz/accel σ=0.01/gyro σ=0.001）、默认 `hunter_se_full`（三件套 + 三类事件传感器）。`configs/sensor_configs.json` 增 `profiles` 段，与代码双向对应（单测逐字段断言）。
- `scene_runner/scene_config.py` 增 `SensorSpec{profile, enabled, ros_enabled, record}` 与 `SceneConfig.sensors`；`platform_adapter/scene_mapper.py` 增 `sensors` 映射（平台缺省 → 默认 `hunter_se_full`）。
- 新增 `sensor_sim/frame_hub.py`：线程安全，`push/latest/stats`，stream ∈ `{rgb, depth, lidar, imu}`，只保留最新帧并维护 fps。
- `scene_runner/builtin_scenario.py`：`_attach_sim_sensors()` 按剖面创建 bundle 并挂到自车（安装位取 `HunterSESpec` 偏移与 `sensor_configs.json.mount`），回调统一走 `data_converters` → `FrameHub.push` → 录制器，`ros_enabled` 时额外投递 ROS2；`cleanup()` 幂等销毁；blueprint 缺失只 warning 不阻断。
- 新增 `sensor_sim/mcap_recorder.py`：纯 Python（`mcap` + `mcap_ros2.writer`），主题 `/carla/lidar_points`（PointCloud2）、`/carla/camera/color/image_raw`、`/carla/camera/depth/image_rect_raw`（Image）、`/carla/imu/data`（Imu）；`open/push_stream/close → RecordStats(start_time, end_time, frame_count, topics, size_bytes, path)`；依赖缺失或写失败降级 no-op + warning。`sensor_sim/data_recorder.py`（`ros2 bag record` 子进程包装）删除。
- ROS2 出口：`CarlaRosBridge` 由 `SimulationExecutor._ros_bridge_for(scene)` 按 `sensors[].ros_enabled` 惰性装配（`rclpy` 或构造失败 → None + warning），修复“导出但从未实例化”的死代码问题。

### 四、Monitor & Recorder

- 新增 `GET /api/v1/instances/{id}/screenshot`（`image/jpeg`，无相机/无帧 → `409 camera_not_attached`，实例不存在 → `404`）与 `GET /api/v1/instances/{id}/stream.mjpg`（`multipart/x-mixed-replace; boundary=frame`，客户端断开即结束）。
- `AdapterSettings` 新增 `stream_fps`(10.0) / `stream_max_width`(640) / `screenshot_quality`(75) / `recordings_dir` / `recording_retention_hours`(24)。
- 录制→上传→通知全链：`SimulationExecutor` 按 `sensors[].record` 打开 `McapRecorder`（`recordings_dir/{instance_id}/sensors_r{revision}.mcap`）→ 运行期逐帧写入 → 终态（成功/失败/取消）close 得 `RecordStats` → `cloud.enabled` 时上传 → 成功后发布 `sensor_file`。
- `sensor_file` 的 `start_time` / `end_time` / `frame_count` / `topics` / `size_bytes` 改为 `RecordStats` 真值，`file_format="mcap"`。
- `InstanceRecord` 增 `recording_path` / `recording_bytes`，`GET /instances/{id}` 与 `/result` 可见；录制文件按 `ADAPTER_RECORDING_RETENTION_HOURS` 在 `_watchdog_loop` 周期清理。

### 五、四条断链修复（对照）

| 断链 | 状态 | 落地方式 |
|---|---|---|
| `sensor_file` 时间/帧数恒为 0 | **已修复** | `RecordStats` 真值回填 |
| `CloudConnector.upload_bag()` 无调用点 | **已修复** | 场景结束链路上传并发布 `sensor_file` |
| 无画面回传端点 | **已修复** | `/screenshot` + `/stream.mjpg`（MJPEG） |
| `StateVisualizer` / `CarlaRosBridge` 导出未接线 | **已修复** | VIL 灯光同步 + 执行器 ROS2 桥接装配 |

### 六、质量门禁（实测）

- `pytest tests -q --cov=src/hunter_sim`：**1007 passed**，全仓行覆盖 **83.79%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 80 source files**。
- `flake8 src tests`：**0 告警**。
- 新增“无死代码”门禁 `tests/test_no_orphan_exports.py`：AST 扫描 `__init__.py` 的 `__all__`，断言本期接入符号（`StateVisualizer`/`FrameHub`/`McapRecorder`/`FrameAligner`/`CarlaRosBridge`）在生产代码有引用；历史欠账以只减不增的 allowlist 固定。
- 新增控制面 VIL 全链集成测试 `tests/integration/test_vil_e2e_control_plane.py`（CARLA / Kafka / MinIO / VILRuntime 全替身）：`create → 断流 PAUSED → 恢复 → completed + sim_metrics + sensor_file`。
- 补回执行面测试：`test_engine_pool_lease.py`(25) + `test_execution_plane_lifecycle.py`(35)，覆盖租约/心跳/地图亲和/装配取消/生产者生命周期。

### 七、兼容性说明

- **服务端**：平台只配置 `CARLA_MANAGEMENT_ENDPOINT` 即可（无变化）；新端点与 `sensors` 字段均为增量，旧报文仍可解析（`lights`/`steering_unit` 缺省时行为与旧版一致）。
- **数据面**：Topic 名与 6 类 type 不变；唯一语义变化是 `sensor_file` 从“恒 0”变为真值，严格 Schema 校验方需放行。
- **部署**：镜像 tag 改 `3.0.0`，`CMD` 为 `carla-manager`；compose 新增 `probes` 服务，需同步更新 Prometheus 抓取目标（业务指标从 `:8090/metrics`，探针自身从 `:8080/metrics`）。
- **运维脚本**：凡引用 `/api/v1/sim`、`huntersim serve`、`API_JWT_SECRET` 的脚本必须改写（迁移对照见 `user_manual.md` §12）。

### 八、待办 / 已知边界

- 真实 CARLA 环境下的画面观感（灯光、转向灯、感知叠加节流）与 MJPEG 在平台前端的播放效果**未实测**（本期测试全部使用 CARLA/Kafka/MinIO 替身）。
- `.mcap` 仅用 `mcap` Python reader 读回验证，尚未用 Foxglove/ROS2 工具在同一环境下复核。
- ROS2 出口（`ros_enabled=true`）在装有 `rclpy` 的环境中**未实测**。
- MinIO 实际上传与平台消费方对 `sensor_file.topics` 的解析**未联调**。
- 单进程单世界仍是硬约束；需要并行只能部署多个控制面进程/端口并在平台侧分片（不共享注册表）。

---

## V3.0.1 — V3.0.0 代码审查缺陷修复

**发布日期**：2026-10-29
**版本定位**：按代码审查报告（功能遗漏 / 边界与异常 / 并发与性能）修复 V3.0.0 的三条高危与多条中低危缺陷，不改变对外数据契约。

### 现场 / 根因

| 级别 | 缺陷 | 根因 |
|---|---|---|
| 高 | ROS2 出口静默失效 | `_ros_bridge_for()` 只构造 `CarlaRosBridge()` 不调 `initialize()`，`is_initialized` 恒 False，所有 `publish_*` 被 `_publish_ros` 跳过 |
| 高 | 传感器编码占用 CARLA tick 线程 | `sensor.listen()` 回调在 `world.tick()` 线程内同步做 BGRA→RGB、降采样、JPEG 编码与 mcap zstd 写盘，单帧 15–25 ms（帧预算 20 ms），50 Hz 被拖到 20–30 Hz |
| 高（未修，见待办） | `record` 默认 True，无录制总开关/空间闸门 | 平台未显式关闭时必录；磁盘满只会逐帧写失败 |
| 中 | Pillow 不在依赖 | `encode_jpeg` 惰性导入 PIL，缺包时恒回退 PNG，`ADAPTER_SCREENSHOT_QUALITY` 失效且带宽翻倍 |
| 中 | MJPEG 占用 anyio 线程 | 同步生成器 + `time.sleep` 被 `iterate_in_threadpool` 包裹，每个客户端独占 1 个工作线程（默认线程池 40） |
| 中 | mcap 写失败无熔断 | 磁盘满时逐帧重试 + 逐帧 warning，日志与 IO 二次放大 |
| 中 | 上传任务跨实例串台 | 上传线程执行时读 `self._producer`，单世界串行下可能已被下一个实例替换，`sensor_file` 发到错误 sim 的 Topic |
| 低 | `lights: {}` 不回退 | `isinstance({}, dict)` 为真，顶层空字典被当作“已上报”而不回退 `chassis.lights` |
| 低 | 探针吞掉上游 degraded | 聚合状态只按上游可达性给 `ok`，上游自报 degraded 被掩盖 |

### 修复内容

- **ROS2 装配（`platform_adapter/executor.py`）**：`_ros_bridge_for()` 构造后立即 `initialize()`（失败 → None + warning）；`_RunContext` 新增 `ros_bridge`，`_run` 的 `finally` 调 `_shutdown_ros_bridge()` 幂等释放节点。
- **传感器回调队列化（`scene_runner/builtin_scenario.py`）**：回调只做「拷贝为不可变载荷 `_SensorFrame` + 入有界队列（上限 32）」；新增 `hunter-sensor-encoder` 守护线程串行执行编码/落盘/ROS 发布，保帧序；队满丢帧并计入 `huntersim_sensor_frames_dropped_total{stream}`；新增 `drain_sensor_frames()`，`cleanup()` 先停收帧 → 排空队列 → 销毁传感器，收尾不丢已采集帧；线程停止后复位待处理计数，避免下一场景重放旧帧。
- **Pillow 依赖**：`pyproject.toml` / `requirements.txt` 增 `Pillow>=10.0,<12.0`（缺失时仍降级 PNG，不阻断启动）。
- **MJPEG 异步化（`platform_adapter/service.py` / `app.py` / `config.py`）**：`stream_frames` 改为异步生成器（`await asyncio.sleep`），路由改 `async def` 并用 `anext()` 预取首帧；新增 `StreamLimitExceeded` 与 `ADAPTER_STREAM_MAX_CLIENTS`（默认 8，0 = 不限），超限直接 `503 stream_limit_reached`（不再“先 200 再中途断流”）；`_mjpeg_chunks` 为异步生成器，`finally` 中 `aclose()` 上游保证名额立即释放。
- **mcap 熔断（`sensor_sim/mcap_recorder.py`）**：连续写失败 10 次即熔断（`_broken`），后续 `push` 立即返回 False、日志只在前几条与每 100 条记一次；`RecordStats` 新增 `write_errors`；`close()` 在熔断路径下仍调 `finish()` 落盘已写分块并返回真值统计。
- **上传任务捕获生产者（`cloud/connector.py`）**：`upload_bag()` 把投递时刻的 `self._producer` 随任务入队，`_perform_upload(..., producer=)` 优先使用任务自带生产者（None 才回退当前）。
- **灯光回退（`cloud/vil_state_parser.py`）**：`lights` 顶层缺失**或为空字典**时回退 `chassis.lights`。
- **探针状态聚合（`probes/app.py`）**：新增 `_derive_status()`，上游 `degraded` 原样透传；上游 `status=ok` 但 `carla_probe_error` 非空时降为 `degraded`。

### 配置与指标变更（增量，默认值向后兼容）

| 项 | 默认 | 说明 |
|---|---|---|
| `ADAPTER_STREAM_MAX_CLIENTS` | `8` | MJPEG 并发客户端上限，超限 `503`；`0` = 不限 |
| `huntersim_sensor_frames_dropped_total{stream}` | — | 新增 Counter：编码队列满导致的丢帧计数 |
| `RecordStats.write_errors` | `0` | 新增字段：mcap 写失败累计次数（熔断后仍可从 `close()` 读取） |

`.env.example`、两套 compose、`k8s/configmap.yaml` + `k8s/deployment.yaml` 已同步 `ADAPTER_STREAM_MAX_CLIENTS`。

### 质量门禁（实测）

- `pytest tests -q --cov=src/hunter_sim`：**1022 passed**，全仓行覆盖 **83.96%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 80 source files**。
- `flake8 src tests`：**0 告警**。
- 新增/改写测试：`test_adapter_stream.py`（异步推流 + 客户端上限 `503` + 名额计数）、`test_builtin_scenario_sensors.py`（回调入队 / worker 落盘 / `cleanup` 排空 / 队满丢帧计数）、`test_platform_adapter_executor.py`（`initialize()` 必调、初始化失败降级、`shutdown()` 幂等）、`test_mcap_recorder.py`（熔断阈值、熔断后不再触底 writer、已写帧仍可读回）、`test_vil_state_parser_lights.py`（空 `lights` 回退）、`test_probes_app.py`（上游 degraded 透传 / 探针错误降级）、`test_cloud_connector_sim.py`（任务携带 enqueue 时刻 producer）。

### 兼容性说明

- 对外 REST/数据面契约不变；`stream.mjpg` 新增一种**成功建立前**的错误码 `503 stream_limit_reached`。
- `RecordStats` 新增字段为向后兼容增量；`sensor_file` 报文结构未改。
- 传感器帧进入 FrameHub / 录制 / ROS 的顺序与内容不变（单 worker 串行），变化仅是执行线程与丢弃策略（队满丢帧而非阻塞 tick）。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.0.0 → 3.0.1`，镜像 tag `hunter-sim:3.0.1`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）。升级步骤：`git pull` → `uv sync`（新增 Pillow）→ `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；`.env` 可选择性新增 `ADAPTER_STREAM_MAX_CLIENTS`（缺省 8）。

### 待办 / 已知边界

- **`record` 默认值与录制总开关、运行期空间闸门未改**：属产品口径决策（默认是否录制 / 低磁盘时是否自动停止），需与平台侧确认后再落。
- **失败/取消路径是否也应上传 mcap** 未定（当前维持既有触发点）。
- 时钟域假设（CARLA sim 时间 vs 系统时间）未引入偏置估计；`depth` 未进 `FrameHub`；上传失败无自动重试、`_sweep_recordings` 与上传存在竞态窗口。
- 本次修复的 MJPEG 与 ROS2 行为仍使用替身验证，真实 CARLA + `rclpy` 环境与平台前端播放效果**未实测**。

---

## V3.0.2 — 代码审查剩余 6 项缺陷修复（录制闸门 / 上传韧性 / 时钟偏置 / depth 入 Hub）

**发布日期**：2026-10-29
**版本定位**：收口 V3.0.0 代码审查报告中 V3.0.1 未处理、原本标为“需产品口径”与低优先级的 6 项（H3 / L4 / M4 / L1 / L5 / L6）。全部采用「可配置开关 + 保守默认」，**默认行为与 V3.0.1 完全一致**，不改变对外 REST / 数据面契约。

### 现场 / 根因

| 级别 | 缺陷 | 根因 |
|---|---|---|
| 高 | `record` 无总开关与空间闸门 | 平台未显式关闭时必录；磁盘满/卷耗尽只会逐帧写失败（叠加 mcap 熔断后表现为“录制静默变空”），无运行期保护 |
| 低 | 失败/取消/看门狗超时路径不上传 mcap | 已录内容在失败场景直接落盘待保留期清理，无法用于事故复盘 |
| 中 | VIL 时钟域假设未验证 | 实车与仿真端时钟不同源时 `skew` 恒大，栅格对齐偏差被误判为链路延迟；阈值告警失真 |
| 低 | `depth` 未进 `FrameHub` | 深度只在录制/ROS 出口可见，控制面与调试工具无法取最新深度帧 |
| 中 | 上传失败无重试 | 短暂网络抖动即判定失败，`sensor_file` 永久缺失，需人工重跑场景 |
| 中 | 保留期清理与上传竞态 + 产物暂存无清理 | `_sweep_recordings` 只看目录 mtime，可能删除正在上传的 mcap 父目录；`artifacts/<sim>/<scene>/` 导出后长期堆积无上限 |

### 修复内容

- **录制三级闸门（`platform_adapter/executor.py`）**：`_start_recording()` 依次判定 `ADAPTER_RECORD_ENABLED` 总开关 → 场景 `sensors[].record` → `ADAPTER_RECORD_MIN_FREE_GB` 磁盘余量（`shutil.disk_usage` 测所在卷，目录未建时向上找已存在父目录，测量失败不拦截）；新增 `_enforce_disk_gate()` 在完成等待循环内每 5s 复查，跌破阈值置 `recording_stopped=low_disk` 并主动收尾（已录部分照常 close/上传）；生命周期事件计入 `huntersim_recording_events_total{event}`（`started` / `skipped_disabled` / `skipped_low_disk` / `stopped_low_disk`）。
- **失败路径可选上传（`platform_adapter/executor.py`）**：`ADAPTER_UPLOAD_ON_FAILURE`（默认 `false`）开启后，`canceled` / `watchdog_timeout` / `failed` 三条路径也调用 `_upload_recording()`；默认沿用 V3.0.1 触发点，避免残片污染平台 `sensor_file` 列表。
- **上传自动重试（`cloud/connector.py` / `common/models.py`）**：`_perform_upload` 改重试循环，`1 + HUNTER_CORE_UPLOAD_MAX_RETRIES` 次尝试，间隔 `HUNTER_CORE_UPLOAD_RETRY_BACKOFF_S` 且用 `_upload_stop.wait()` 退避（`stop()` 立即中断）；仅末次失败才计 `failed`。
- **上传在途登记（`cloud/connector.py`）**：新增 `_pending_paths` + `pending_upload_paths()`，入队前登记、`_perform_upload` 的 `finally` 注销（成功/失败/停止都注销）；队满丢任务时同步注销。`_sweep_recordings()` 通过 `pending_upload_paths()` 跳过在途目录，消除保留期清理与上传的竞态。
- **产物暂存保留期清理（`platform_adapter/executor.py`）**：新增 `_sweep_artifacts()`，`_watchdog_loop` 周期删除 `artifacts/<sim>/<scene>/` 下超过 `ADAPTER_ARTIFACT_RETENTION_HOURS`（默认 72）未更新的 scene 目录，随后尝试 `rmdir` 空的 sim 目录（非空自动跳过）；`_newest_mtime()` 读失败返回 None 时跳过删除。
- **VIL 时钟偏置估计（`vil_mapper/frame_aligner.py` / `platform_adapter/vil.py`）**：`FrameAligner` 新增 `clock_offset_auto`，按 `receive_time - timestamp` 的 30 样本滑动窗口取**最小值**作为偏置（样本 < 3 或 |Δ| > 3600s 不补偿），`clock_time = now - offset` 参与栅格索引计算；`AlignerStats.clock_offset_ms` 随 `stats()` 暴露，控制面可由场景 `vil.clock_offset_auto` 覆盖全局默认值。默认关闭（`VIL_CLOCK_OFFSET_AUTO=false`），保持既有对齐行为。
- **depth 进 FrameHub（`scene_runner/builtin_scenario.py`）**：深度分支把 `depth_bgra_to_meters()` 结果只算一次，同时推送 FrameHub（`encoding=32FC1` + `width`/`height`/`frame_id`）与 mcap（`build_image_message(..., "32FC1", ...)`），控制面可同源取最新深度帧。

### 配置与指标变更（增量，默认值向后兼容）

| 项 | 默认 | 说明 |
|---|---|---|
| `ADAPTER_RECORD_ENABLED` | `true` | 传感器录制总开关；`false` 时忽略场景 `sensors[].record` |
| `ADAPTER_RECORD_MIN_FREE_GB` | `0.5` | 录制所需最小空闲磁盘（GB）：启动前不足则不录，运行期每 5s 复查跌破即停录；`0` = 不检查 |
| `ADAPTER_UPLOAD_ON_FAILURE` | `false` | 失败/取消/看门狗超时路径是否也上传已录 mcap |
| `ADAPTER_ARTIFACT_RETENTION_HOURS` | `72` | 产物暂存目录保留期（小时），看门狗周期清理；`0` = 不清理 |
| `HUNTER_CORE_UPLOAD_MAX_RETRIES` | `2` | bag/mcap 上传失败后的自动重试次数；`0` = 不重试 |
| `HUNTER_CORE_UPLOAD_RETRY_BACKOFF_S` | `1.0` | 重试退避秒数（`stop()` 时立即中断） |
| `VIL_CLOCK_OFFSET_AUTO` | `false` | 是否自动估计并补偿实车与仿真端时钟偏置 |
| `huntersim_recording_events_total{event}` | — | 新增 Counter：录制生命周期事件（`started` / `skipped_disabled` / `skipped_low_disk` / `stopped_low_disk`） |
| `AlignerStats.clock_offset_ms` | `0.0` | 新增字段：当前估计的时钟偏置（毫秒，未开启补偿时恒 `0`） |

`.env.example`、两套 compose、`k8s/configmap.yaml` + `k8s/deployment.yaml` 已同步上述全部新增项（`deployment.yaml` 用 `configMapKeyRef` 逐项引用小写 key）；场景级 `vil.clock_offset_auto` 可作为会话级覆盖。

### 质量门禁（实测）

- `pytest tests -q --cov=src/hunter_sim`：**1041 passed**，全仓行覆盖 **84%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 80 source files**。
- `flake8 src tests`：**0 告警**。
- 新增/改写测试：`test_platform_adapter_executor.py`（`TestRecordingGates` 总开关/低磁盘跳过启动/余量充足启动/运行期低磁盘停录，`TestFailureUpload` 默认不改变触发点与开关开启后上传，`TestRetentionSweep` 过期录制清理/在途上传避让/过期产物清理/新产物保留）、`test_cloud_connector_sim.py`（重试成功、重试耗尽计 failed、`pending_upload_paths` 在途跟踪）、`test_frame_aligner.py`（`TestClockOffset` 六个用例：默认关闭、补偿后 skew、不补偿对照、样本不足、未标定时间戳、`reset` 清除）、`test_builtin_scenario_sensors.py`（四路进 FrameHub 与 `depth` 的 `32FC1` 载荷校验）。

### 兼容性说明

- **录制**：`record` 默认仍为 `true`，`ADAPTER_RECORD_ENABLED` 默认 `true`，既有部署行为不变；仅新增低磁盘保护（`ADAPTER_RECORD_MIN_FREE_GB=0.5`）。若目标卷基线空闲本就低于 0.5GB，表现为“不录制”（`skipped_low_disk`），按实际调整或置 `0` 关闭检查。
- **失败路径 mcap**：`ADAPTER_UPLOAD_ON_FAILURE` 默认 `false`，失败/取消场景仍不产生 `sensor_file`，与 V3.0.1 一致。
- **时钟偏置**：`VIL_CLOCK_OFFSET_AUTO` 默认 `false`，对齐行为与 V3.0.1 完全一致；开启后 `stats()` 的 `skew_ms` 扣除估计偏置，`VIL_MAX_DATA_LATENCY_MS` 告警阈值按扣除后口径判定。
- **清理语义**：录制目录清理新增“在途上传避让”，只会更保守；产物暂存新增保留期删除（默认 72h），如需永久保留置 `0`。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.0.1 → 3.0.2`，镜像 tag `hunter-sim:3.0.2`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）。升级步骤：`git pull` → `uv sync` → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`；`.env` 可选择性新增上述 7 项（均有默认值，不填即保持 V3.0.1 行为）。

### 待办 / 已知边界

- 时钟偏置估计仅在受控时钟替身下验证（窗口最小值法），**未经实车时钟不同源的联调**；开启前建议先用 `clock_offset_ms` 观察收敛值。
- `_sweep_artifacts()` 按“目录内最新文件 mtime”判定过期，长期未更新但仍在引用的产物目录会被清理；若有外部引用需求，需将 `ADAPTER_ARTIFACT_RETENTION_HOURS` 置 `0`。
- 磁盘闸门以“卷余量”为准，不区分其他进程占用；多进程共用同一卷时阈值需按总占用上调。
- 本次修复的 MJPEG 与 ROS2 行为仍使用替身验证，真实 CARLA + `rclpy` 环境与平台前端播放效果**未实测**；MinIO 实际重试链路（网络抖动）未做故障注入实测。

---

## V3.0.3 — HunterCore mTLS 客户端证书支持（9093 双向 TLS 接入）

**发布日期**：2026-10-29
**版本定位**：补齐 HunterCore 数据面接入的 mTLS 能力。仅新增可选配置项与参数透传，**未配置客户端证书时行为与 V3.0.2 完全一致**，不改变对外 REST / 数据面契约。

### 现场 / 根因

| 级别 | 缺陷 | 根因 |
|---|---|---|
| 高 | HunterCore 9093 接入面遥测 / sensor_file 全部静默丢失 | 平台侧 `infra/deploy/docker-compose.yml` 的 `KAFKA_CFG_SSL_CLIENT_AUTH` 默认 `required`（双向 TLS），而 HunterSim 的 producer 只透传 `ssl_cafile`（`sim_data_producer` / `telemetry_producer`），没有 `ssl_certfile` / `ssl_keyfile`。SCRAM 账号口令正确也过不了 TLS 握手，`connect()` 捕获异常后整体降级为 no-op（仅一条 warning），表现为“平台什么也没收到” |
| 低 | 配置错误难定位 | 证书路径写错/只配一半时没有任何前置校验，只能从 kafka-python 抛出的模糊 SSL 错误反推 |

### 修复内容

- **新增 `cloud/kafka_security.py`**：`build_ssl_kwargs(settings)` 把 `CloudSettings` 的 CA / 客户端证书 / 私钥路径翻译为 kafka-python 的 `ssl_cafile` / `ssl_certfile` / `ssl_keyfile`；仅当 `security_protocol` 以 `SSL` 结尾（`SASL_SSL` / `SSL`）时生效。客户端证书与私钥**必须成对配置**，缺一抛 `ValueError`；三类文件均做存在性校验，缺失抛 `FileNotFoundError`（提前失败，由 `connect()` 捕获并降级为 no-op，日志给出明确原因）。
- **`common/models.py`**：`CloudSettings` 新增 `client_cert_path` / `client_key_path`（环境变量 `HUNTER_CORE_CLIENT_CERT_PATH` / `HUNTER_CORE_CLIENT_KEY_PATH`），取值即接入包中的 `client-cert.pem` / `client-key.pem`。
- **`cloud/sim_data_producer.py` / `cloud/telemetry_producer.py`**：`_build_kafka_producer()` 统一改为 `kwargs.update(build_ssl_kwargs(s))`，两端 SSL 参数不再各写一份，避免配置漂移。

### 配置与指标变更（增量，默认值向后兼容）

| 项 | 默认 | 说明 |
|---|---|---|
| `HUNTER_CORE_CLIENT_CERT_PATH` | 空 | mTLS 客户端证书路径（接入包 `client-cert.pem`）；空 = 不做客户端认证，行为同 V3.0.2 |
| `HUNTER_CORE_CLIENT_KEY_PATH` | 空 | mTLS 客户端私钥路径（接入包 `client-key.pem`）；与证书必须成对 |
| `HUNTER_CORE_CA_CERT_PATH` | 空 | 既有项，本次一并纳入存在性校验，并在两套 compose 中补上透传 |

`.env.example` 与两套 compose（`docker-compose.yml` / `docker-compose.windows.yml`）已同步上述三项。容器内路径需在挂载卷内可见，推荐把接入包证书放到 `data/certs/`（`../data` 已挂载到 `/home/hunter/app/data`），即 `HUNTER_CORE_CLIENT_CERT_PATH=/home/hunter/app/data/certs/client-cert.pem`。

### 质量门禁（实测）

- `pytest tests -q --cov=src/hunter_sim`：**1049 passed**，全仓行覆盖 **84.25%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 81 source files**。
- `flake8 src tests`：**0 告警**。
- 新增测试（`tests/test_sim_data_producer.py`）：`TestSslKwargs`（非 SSL 协议不注入、仅 CA、CA+证书+私钥三件套、半配置报 `ValueError`、文件缺失报 `FileNotFoundError`）、`TestProducerMtlsWiring`（`SimDataProducer` 与 `TelemetryProducer` 均把 `ssl_cafile/ssl_certfile/ssl_keyfile` 透传给 `KafkaProducer`）；`tests/test_settings_env.py` 新增环境变量映射用例（`HUNTER_CORE_CLIENT_CERT_PATH` / `HUNTER_CORE_CLIENT_KEY_PATH` / `HUNTER_CORE_CA_CERT_PATH` → `CloudSettings`）。

### 兼容性说明

- 未设置 `HUNTER_CORE_CLIENT_CERT_PATH` / `HUNTER_CORE_CLIENT_KEY_PATH` 时 SSL 参数与 V3.0.2 一致（仅 `ssl_cafile` 可选），单向 TLS / SCRAM 环境不受影响。
- 唯一行为变化：CA / 客户端证书路径**不存在**时，从“握手期才失败”提前为初始化阶段 `warning` 明确原因后降级 no-op。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.0.2 → 3.0.3`，镜像 tag `hunter-sim:3.0.3`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）。升级步骤：`git pull` → `uv sync` → 放置接入包证书 → `.env` 配三项路径 → `docker compose -f docker/docker-compose.yml build sim-service` → `up -d`。

### 待办 / 已知边界

- **未与真实 HunterCore 9093 接入面联调验证**：本次仅以 `KafkaProducer` 参数替身断言参数透传正确，真实证书链、broker 侧 ACL 与用户名绑定仍需现场执行一次 `HUNTER_CORE_ENABLED=true` 的发布验证（观察 `huntersim_sim_status_published_total` 与平台 Topic）。
- **主机名校验未开放**：kafka-python 默认 `ssl_check_hostname=True`，若用 IP 直连且 broker 证书只含 DNS SAN，握手会失败；当前未暴露 `ssl_check_hostname` 开关，需平台侧证书补 IP SAN（或后续按需增加配置项）。
- **VIL 下行消费（`KafkaSettings`）仍无 SSL/CA/mTLS 配置**：`vil_data_consumer` 只透传 SASL 用户名口令，同样连不上 9093 双向 TLS 接入面，需另行补齐（本次未改动）。
- **k8s 形态需先建证书 Secret**：`k8s/deployment.yaml` 已把 `hunter-sim-tls` Secret 以 `optional` 方式挂到 `/home/hunter/app/certs`，并在 ConfigMap 预留三个路径键（默认空）。启用 mTLS 前需按 `k8s/secret.yaml` 注释创建 Secret 并把三个路径键指到挂载文件；Secret 缺失时只要路径留空，producer 行为与 V3.0.2 一致。

---

## V3.0.4 — `huntersim doctor` CUDA 判定口径修复（误报「CUDA 8.9」）

**发布日期**：2026-10-29
**版本定位**：只修预检项的取值口径与提示文案，**不改变任何运行时行为与对外契约**：`EnvironmentCheckResult` 新增一个仅用于展示的字段（带默认值），其余字段语义不变。

### 现场 / 根因

| 级别 | 缺陷 | 根因 |
|---|---|---|
| 中 | `huntersim doctor` 在 RTX 40 系机器上报 `cuda warn CUDA 8.9`，并提示「安装/升级 CUDA（要求 ≥11.0）」，误导运维 | `engine/check_environment.py` 用 `nvidia-smi --query-gpu=compute_cap` 取 CUDA 版本。该字段返回的是**GPU 计算能力**（Ada 架构 RTX 4070 为 `8.9`），与 CUDA 版本无关；结果被当作版本号与 `_MIN_CUDA_VERSION=(11, 0)` 比较，必然判定「过低」 |
| 低 | 同一行字串里分不清哪是 CUDA 版本、哪是算力 | 计算能力占用了 `cuda_version` 字段，没有独立的展示项 |

### 修复内容

- **`engine/check_environment.py`**：
  - 新增 `_GpuProbe`（`driver_version` / `cuda_version` / `compute_capability` / `memory_gb` / `gpu_name`）承载探测结果，`_check_nvidia_smi()` 换为 `_probe_gpu()`。
  - **CUDA 版本改从 `nvidia-smi` 表头解析**（`CUDA Version: 13.0`，`_parse_cuda_version` + `_CUDA_VERSION_PATTERN`），即驱动最高支持版本；`compute_cap` 只作为算力字段上报。
  - `--query-gpu` 增加 `compute_cap` 列；旧驱动不认该列导致整体查询失败时，回退到 `driver_version,memory.total,name` 三列，算力留空。
  - 判定逻辑：有 CUDA 版本则照旧与 ≥11.0 比较；**只有算力没有 CUDA 版本**时不再判失败（能枚举出 GPU 即说明驱动自带 CUDA 运行时）；两者都没有才记 `Could not detect CUDA version`。
  - `EnvironmentCheckResult` 新增 `gpu_compute_capability: Optional[str] = None`（尾部带默认值，位置参数构造方式不受影响）。
- **`cli/main.py`**：`cuda` 检查项改为 `CUDA 13.0（驱动支持），计算能力 8.9` 的形式（`_describe_cuda` 组装，缺字段自动省略），失败提示改为「安装/升级 NVIDIA 驱动（要求驱动支持 CUDA ≥11.0）」。

### 验证

- `pytest -q`：**1058 passed**（含新增 `tests/test_check_environment.py` 8 个用例与 `tests/test_doctor_cli.py` 1 个展示用例）。
- `mypy src/hunter_sim tests/test_check_environment.py`（strict）：**Success: no issues found in 82 source files**。
- `flake8 src/hunter_sim/engine/check_environment.py src/hunter_sim/cli/main.py tests/test_check_environment.py tests/test_doctor_cli.py`：**0 告警**。
- 新增用例覆盖：表头解析 CUDA 版本、算力不被当作 CUDA 版本、旧驱动回退查询、`nvidia-smi` 缺失降级为空探测、RTX 4070 场景（`cuda_version=13.0` + `compute_capability=8.9`）不再产生 `CUDA ... < required` 错误、仅有算力时不判失败、无 GPU 时驱动与 CUDA 同时失败。

### 兼容性说明

- `doctor` 输出变化：`cuda` 行的数值从「计算能力」改为「驱动支持的 CUDA 版本」，并在有值时附带「计算能力 8.9」；原本因算力导致的 `warn` 在本机变为 `ok`，`--strict` 门禁不再被误报阻断。
- `EnvironmentCheckResult.gpu_compute_capability` 带默认值 `None`，旧代码以关键字或位置参数构造均不受影响；仅 `doctor` 读取该字段（使用 `getattr` 容错，外部 stub 对象缺该属性也不会崩）。
- 本版未新增/删除任何环境变量，未改动端口、接口或数据契约。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.0.3 → 3.0.4`，镜像 tag `hunter-sim:3.0.4`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步），`README.md` 与 `docs/单机部署指南.md`、`deployment_and_operations.md`、`user_manual.md` 版本号同步。升级步骤：`git pull` → `uv sync` → `huntersim doctor` 复跑确认 `cuda` 项取值。

### 待办 / 已知边界

- **未在带 GPU 的机器上实机复跑 `doctor`**：本次验证基于 `nvidia-smi` 输出的打桩断言（采集自现场报告的 `617.42 / RTX 4070 / 8.9`），需现场执行一次 `huntersim doctor` 确认 `cuda` 项显示为 `CUDA <版本>（驱动支持），计算能力 8.9` 且状态为 `ok`。
- **CUDA 版本依赖 `nvidia-smi` 表头**：部分精简镜像/受限环境（如仅含 `nvidia-smi` 子集或 MIG 场景）可能不输出 `CUDA Version:`，此时该字段为空、按「仅有算力」处理（不报 warn），无法反映真实 CUDA 上限——如需严格判定，后续可改为查询 `nvcc --version` 或 CUDA runtime 库版本。

---

## V3.1.0 — 一键启动编排 + 只读可视化客户端（画面 / 传感器 / 事件 / 日志）

**发布日期**：2026-10-30
**版本定位**：把「起服务」与「看状态」两件运维动作收进同一条命令与同一个页面。新增 `huntersim up`（预检 → 两进程 → 打开可视化客户端 → Ctrl+C 统一回收）与 `/viz` 只读单页应用；**不新增 REST 业务面、不改平台 10 个端点契约、不改数据面 Topic**，可视化完全复用既有 MJPEG / 截图出口与进程内数据。

### 现场 / 需求

| 类型 | 诉求 | 现状缺口 |
|---|---|---|
| 运维 | 一条脚本拉起全套并看到各模块状态 | 需手工开两个终端起 `carla-manager` 与 `probes`，预检、端口占用、CARLA 可达性、平台连通性只能逐项自查 |
| 观测 | 页面里同时看到画面、传感器、事件、日志 | 只有 `/docs`、`/health`、`/metrics` 与裸 MJPEG 地址；事件只在产物 JSON 里，日志只在终端 |
| 排障 | 现场问题需要「日志全量 + 场景事件 + 传感器帧率」对照时间线 | 缺少带时间序号的进程内日志缓冲，`<img src=stream.mjpg>` 之外无法定位断流点 |

### 新增能力

- **一键启动 `huntersim up`（`cli/main.py` + `visualization/launcher.py`）**：
  - 流程：`doctor` 预检 → 依次拉起 `carla-manager`(:8090) 与 `probes`(:8080，可选) → 轮询 `/health` 就绪 → `webbrowser.open` 打开 `/viz` → 前台守护，`Ctrl+C` 统一回收子进程。
  - 参数：`--skip-doctor`（跳过预检）、`--strict`（warn 提为 fail）、`--force`（有 fail 项仍启动）、`--no-browser`（只打印地址）、`--no-probes`（不拉探针面）、`--path`（磁盘/状态库基准路径）、`--log-level`。
  - 幂等：目标端口已有同服务在跑时识别为「已运行」并复用，不重复拉起；子进程异常退出时按非零码返回并回收其余进程。
- **`doctor` 新增 `platform` 检查项（`cli/main.py`）**：`HUNTER_CORE_ENABLED=false` 时 `skip`；开启时解析 `HUNTER_CORE_GATEWAY_URL` 并对 api-gateway 做 TCP 探测，不可达给 `warn`（遥测/上传将降级），地址不可解析时同样 `warn` 并给出原因（Kafka 连通性由独立的 `kafka` 项检查）。
- **只读可视化客户端 `/viz`（`visualization/routes.py` + `assets/`）**：单页应用（无构建步骤），8 个端点全部 `include_in_schema=False`，不进 OpenAPI、不算第二套业务面：

  | 端点 | 作用 |
  |---|---|
  | `GET /viz` | 单页应用页面 |
  | `GET /viz/assets/{name}` | 静态资产（白名单外一律 404，防路径穿越） |
  | `GET /viz/api/status` | 顶栏状态灯 + 模块连通性（控制面/CARLA/平台/ROS2/场景） |
  | `GET /viz/api/instances/{id}/events` | 场景事件（碰撞/偏离/通过等）+ 按类型计数 |
  | `GET /viz/api/instances/{id}/sensors` | 各传感器流的帧数/帧率/最新帧摘要 + ROS2 话题状态 |
  | `GET /viz/api/instances/{id}/sensors/{stream}` | 单流预览：`rgb` 透传、`depth`→灰度 PNG、`lidar`→抽样点、`imu`→JSON |
  | `GET /viz/api/logs` | 日志快照（`level` / `contains` / `since_seq` / `limit` 过滤） |
  | `GET /viz/api/logs/stream` | 日志 SSE 实时推送（首屏回放历史，心跳 15s） |

- **画面**：直接复用既有 `GET /api/v1/instances/{id}/stream.mjpg`（MJPEG）与 `/screenshot`，同源无跨域；`<img>` 报错或 6s 无新帧时自动降级为单帧截图轮询，避免「黑屏但连接正常」。
- **传感器**：`rgb` 原字节透传（JPEG/PNG）；`depth`（32FC1，米制）经 numpy 归一化到 0~50m 映射灰度后缩放输出 PNG；`lidar`（float32 xyz）按 `VIZ_LIDAR_MAX_POINTS` 抽样后以 JSON 交给 Canvas 俯视散点；`imu` 的 `repr((accel,gyro))` 解析失败时回退原始文本。
- **事件**：读 `EventDetector` 的 `detected_events`（经 `executor`/`service` 只读方法暴露），首列显示**仿真时间** `t=<sim_time>s`（`time_stamp` 为仿真秒，而非墙钟）。
- **日志（全量）**：新增 `visualization/logbus.py`——root logger 旁路 `Handler` + 有界 `deque`（默认 2000 条）+ 订阅者投递；SSE 收到即推（断线或环境不支持 SSE 时降级为 `since_seq` 轮询 1.5s），页面最多保留 1500 行并可暂停滚动、按级别/关键字过滤。

### 修复与实现要点

- **`platform_adapter/executor.py`**：新增 `detected_events()`、`ros_status()` 只读访问器，事件与 ROS 话题状态不再需要绕过执行器直接摸内部字段。
- **`platform_adapter/service.py`**：新增 `events()` / `sensor_frame()` / `sensors()` / `ros()` / `runtime_status()` 五个只读方法；`events()` 返回注解引入模块级别名 `EventItems = list[dict[str, Any]]`（类内已有同名方法 `list`，直接写 `list[...]` 会被遮蔽，mypy strict 报 `Function "AdapterService.list" is not valid as a type`）。
- **`platform_adapter/app.py`**：lifespan 内装配 `LogBus` 并 `register_viz_routes()`；顺手收窄配置类型——`HunterSimSettings` 加载失败时显式 `raise RuntimeError`，而不是把 `None` 继续往下传（原先 mypy strict 报 3 处 `Optional` 实参错误）。
- **`visualization/sensor_view.py`**：深度图渲染把 Pillow 降为**可选**——numpy 缺失时返回 `None`（端点 503 并提示「深度渲染不可用（需 numpy）」）；Pillow 缺失时走新增的 `_encode_gray_png()` 标准库兜底（`struct` + `zlib` 手写 IHDR/IDAT/IEND），保证 requirements 未装 Pillow 的环境仍能出图。
- **打包**：`pyproject.toml` 新增 `[tool.setuptools.package-data]`，把 `assets/*.html|css|js` 纳入 wheel，容器/K8s 形态 `pip install .` 后页面不会 404。

### 配置与指标变更（增量，默认值向后兼容）

| 项 | 默认 | 说明 |
|---|---|---|
| `VIZ_ENABLED` | `true` | 是否注册 `/viz` 页面与 `/viz/api/*` 只读端点 |
| `VIZ_AUTO_OPEN_BROWSER` | `true` | `huntersim up` 就绪后是否自动开浏览器（`--no-browser` 可临时覆盖） |
| `VIZ_LOG_BUFFER_SIZE` | `2000` | 日志总线环形缓冲条数（进程内，重启即清空） |
| `VIZ_LOG_HISTORY_LIMIT` | `500` | 首屏/重连最多回放的日志条数 |
| `VIZ_EVENT_LIMIT` | `200` | 事件面板返回条数上限 |
| `VIZ_LIDAR_MAX_POINTS` | `4000` | 激光雷达俯视抽样点数上限 |
| `VIZ_DEPTH_MAX_WIDTH` | `480` | 深度图预览输出宽度上限（像素，0 = 不缩放） |

`.env.example` 新增 `VIZ_*` 整块（7 项，含逐行中文注释）；`Makefile` 新增 `up-local` / `up-local-headless` / `viz` 三个目标。

### 质量门禁（实测）

- `pytest -q`：**1126 passed**，全仓行覆盖 **84.40%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 86 source files**。
- `flake8 src tests`：**0 告警**。
- **启动冒烟（本机实测，无 CARLA）**：`huntersim up --no-browser --no-probes --skip-doctor` 正常拉起控制面；`/viz` 与 `/viz/assets/style.css` 返回 `200`（`text/html` / `text/css` 均带 `charset=utf-8`），`/viz/api/status` 返回 `200` 且 `version=3.1.0` / `carla.connected=false` / `log.records=3`（启动日志已进旁路缓冲），`/viz/api/logs` 返回带 `seq` 的记录与 `counts`；未知资产与未知实例均为 `404`（`instance not found: nope`），平台端点 `/api/v1/instances` 正常返回。引擎未启动时顶栏 CARLA 灯为未连接属预期。
- 新增测试：`tests/test_log_bus.py`（级别归一化、环形容量、`since_seq`/`level`/`contains`/`limit` 过滤、`counts`、格式化失败回退原模板、`attach`/`detach` 幂等、handler 吞异常不影响业务、订阅者异常不阻断 `publish`）、`tests/test_viz_api.py`（页面与资产白名单 404、**OpenAPI 不含 `/viz`**、状态汇总降级、事件计数、传感器流 404/409、lidar 抽样、imu 解析与原始回退、depth PNG 与 numpy 缺失 503、日志续传、SSE 首帧 history）、`tests/test_viz_launcher.py`（服务规格端口跟随配置、`0.0.0.0`→`127.0.0.1`、`/health` 就绪判定、复用已运行服务、必需未就绪返回 1、可选失败不阻断、`Ctrl+C` 回收、`terminate` 超时 `kill`、浏览器失败不致命、`up` 子命令 `--force`/`--no-probes` 透传）；`tests/test_doctor_cli.py` 新增 `TestPlatformCheck` 4 个用例。

### 兼容性说明

- **对外契约零改动**：平台 10 个 `/api/v1/*` 端点、`/health`、`/metrics`、MJPEG/截图出口与全部 Kafka Topic 均未变；`/viz*` 全部 `include_in_schema=False`，OpenAPI 与平台侧接口发现不受影响（`test_viz_is_not_in_openapi` 显式守护）。
- **既有启动方式仍可用**：`huntersim carla-manager` / `huntersim probes` 分进程手工启动完全保留，`up` 只是在其上做编排；`VIZ_ENABLED=false` 可整体关闭可视化端点。
- **Pillow 变为事实可选**：深度预览不再硬依赖 Pillow（缺失走标准库 PNG 编码），`numpy` 仍是深度渲染的必要条件（缺失时该端点返回 503 并在页面提示，不影响其余面板）。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.0.4 → 3.1.0`，镜像 tag `hunter-sim:3.1.0`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步），`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md` 已同步。升级步骤：`git pull` → `uv sync` → `huntersim up`（或维持原分进程启动）；`.env` 可选择性新增 `VIZ_*` 7 项（均有默认值）。

### 待办 / 已知边界

- **真实 CARLA + `rclpy` 环境未联调**：画面（MJPEG 降级链）、传感器帧渲染与 ROS2 话题状态均以替身对象验证；真实场景下的首帧时延、点云抽样规模与话题计数准确性需现场确认。
- **`/viz` 在容器/K8s 形态的访问方式未实测**：两套 compose 与 `k8s/service.yaml` 只暴露 `8090` 业务端口，页面沿用同一端口因此无需新增映射；但若通过 Ingress/NodePort 暴露，按「8090 无鉴权」约定**仍只允许内网访问**，不得加公网入口。
- **日志只覆盖本进程**：`LogBus` 是控制面进程内的旁路 handler，`probes` 进程与 CARLA 引擎侧日志不在其中；跨进程日志仍需 `HUNTER_SIM_LOG_FILE` 或容器日志采集。
- **SSE 未经反向代理实测**：心跳 15s 用于规避空闲断连，但 Nginx/网关的缓冲与超时配置未验证；断线时页面会降级为轮询，功能可用但实时性下降。
- **事件列表为内存快照**：`detected_events` 随实例生命周期存在，实例终态回收后页面不再展示历史事件（历史事件需从产物 JSON / 平台侧获取）。
- **ruff 全仓风格欠账未处理**：`make lint` 门禁仍是 flake8（0 告警）；`ruff check` 对历史代码仍报大量 UP/I 类风格问题，属独立清理任务，本版未纳入。

---

## V3.1.1 — `/viz` 让失败可见 + `huntersim up --demo` 冒烟场景

**发布日期**：2026-10-30
**版本定位**：V3.1.0 交付后的首个可用性补丁。只改「人怎么知道发生了什么」：页面把实例 `message`、参与者数与场景名/ID 写出来，终态实例不再无效拉流；`up` 新增 `--demo`，就绪后自动提交一个 SIL 冒烟场景。**无新增端点、无配置项变更、无数据面/平台契约变更**。

### 现场 / 需求

现场按 V3.1.0 执行 `huntersim up` 后打开 `/viz`，看到的现象：

| 位置 | 现象 |
|---|---|
| 顶栏 | 控制面/日志正常，CARLA 灯未连接 |
| 实例下拉 | 存在一个 `failed / FAILED` 实例，场景名显示为 `????` |
| 画面 | 一直「暂无画面」，无报错文案 |
| 传感器/事件 | 全空；日志面板仅 3 条启动日志 |
| 服务端日志 | `screenshot` / `sensors/lidar` / `sensors/imu` / `stream.mjpg` 连续 `409` |

用户诉求：「页面能看出为什么没画面」与「`up` 之后能马上看到东西」。

### 根因（对照服务日志与代码）

1. **`failed` 实例是重启前遗留的旧实例**：控制面重启时会把未结束实例收敛为 `failed(message=adapter restarted)`（既有 fail-fast 语义）。`status` 非活动后，`/stream.mjpg`、`/screenshot`、`/sensors/*` 一律 `409`——这是设计行为，但页面**既没有展示 `message`，也没有在终态停止拉流**，于是表现为「静默无画面 + 409 刷屏」。
2. **本次 `up` 没有创建任何实例**：服务日志中无 `POST /api/v1/instances`，平台也没有下发场景；`up` 只负责起服务，页面自然没有活场景可看。此前缺少「不依赖平台也能立刻验证链路」的入口。
3. **场景名 `????` 与 409 无关**：中文在提交端按 GBK 拼进 JSON（Windows 控制台/PowerShell 默认编码），服务端按 UTF-8 解码失败——属提交通道编码问题，非服务端缺陷。

### 新增能力

- **`huntersim up --demo`（`cli/main.py`）**：全部服务就绪后 `POST /api/v1/instances` 创建 SIL 冒烟场景，参数为 `mode=sil` / `map=Town03` / `ego_vehicle=hunter_se` / `sensors=[hunter_se_full]`（`record=false`，不占现场磁盘）/ `duration=120s`；请求体显式 `ensure_ascii=False` + UTF-8 编码，避免中文场景名退化为 `????`；创建超时 20s。
  - 失败只提示不阻断：`[up] 就绪后附加动作失败（…），服务仍在运行`（CARLA 未起时冒烟场景会以 `failed` 结束，重跑 `--demo` 即可）。
  - 输出提示实例 ID 与 `/viz` 地址，页面下拉选中后即可看画面/传感器/事件。
- **`visualization/launcher.py` 新增就绪回调 `on_ready`**：`Launcher.run(..., on_ready=callable)`，在全部服务就绪（含复用已运行服务）后执行一次；异常只 `emit` 提示，不影响守护与 `Ctrl+C` 回收语义。

### 修复与实现要点

- **实例面板展示失败原因（`assets/app.js`）**：新增「原因」行直接渲染 `message`（`failed` 红、其余黄），状态行按 `failed`/`canceled` 高亮；场景显示为 `name（id）`；新增「参与者」数（`actors_count`）。`assets/style.css` 新增 `.kv dd.err/.warn` 与 `.kv dt.kv-label.err/.warn` 高亮规则（复用既有 `--err`/`--warn` 变量）。
- **终态不再拉流**：`refreshDetail` 检测到实例进入终态时 `stopVideo()` 并在画面区写明「实例已结束（failed）：<原因>」；`startVideo` 对终态实例直接提示而不再发起 `stream.mjpg`/截图轮询，消除 `409` 持续刷屏。
- **`up` 输出改为逐行刷新**：`Launcher` 默认 `emit` 换成 `flush=True` 的 `_print_line`，`_run_demo` 与 `_cmd_up` 进度输出同样刷新，并把 `sys.stdout` 设为 `line_buffering=True`（尽力而为）。此前 `huntersim up > up.log` 时父进程被块缓冲，现场看到的是「服务起来了但日志一片空白」。
- **文档修正（`platform` 检查项口径）**：V3.1.0 章节与手册原写作「校验 `HUNTER_CORE_KAFKA_BOOTSTRAP`」，与实现不符——`_check_platform` 读的是 `settings.cloud.gateway_url`（`HUNTER_CORE_GATEWAY_URL`）并对 api-gateway 做 TCP 探测，Kafka 由独立的 `kafka` 项检查。`release.md` V3.1.0 章节、`user_manual.md` §2.2 已改正。

### 配置与指标变更

- **无新增配置项**：`--demo` 复用 `ADAPTER_HOST` / `ADAPTER_PORT` 与 `VIZ_AUTO_OPEN_BROWSER`；冒烟时长（120s）与创建超时（20s）为 `cli/main.py` 内常量。
- 无新增/变更 Prometheus 指标。

### 质量门禁（实测）

- `pytest -q`：**1140 passed**，全仓行覆盖 **84.4%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 86 source files**。
- `flake8 src tests`：**0 告警**。
- 新增测试（`tests/test_viz_launcher.py` +14）：`on_ready` 就绪后执行一次 / 复用已运行服务时也执行 / 异常只提示不改退出码 / 必需服务未就绪时不执行；`up --demo` 仅登记回调（不在 `up` 内立即执行）、默认无回调；`_demo_payload` 字段口径；`_manager_base_url` 通配回落；`_create_demo_instance` 的 UTF-8 请求体与 `Content-Type`、`instance_id`/`sim_instance_id` 解析、时间戳场景 ID、HTTP 失败 / 响应不可解析 / 缺 `instance_id` 三类错误；`_run_demo` 输出实例 ID 与 `/viz` 地址。`node --check assets/app.js` 通过。
- **启动冒烟（本机实测，无 CARLA）**：`huntersim up --skip-doctor --no-browser --no-probes --demo` 拉起后自动创建实例 `inst-3ca0…`：`POST /api/v1/instances` 返回 `200`，`scene_name` 为 `一键冒烟（SIL · Town03）`（中文未退化为 `????`）且无平台下发；因缺 `carla` 模块，实例按预期以 `failed(message=execution_unavailable:No CARLA client available…)` 结束——这正是页面「原因」行要展示的内容，`actors_count=1`、`total_time_s=120` 符合预期；`/viz/api/status` 返回 `version=3.1.1` / `instances.total=1,active=0` / `platform.enabled=false`。

### 兼容性说明

- **对外契约零改动**：平台 10 个 `/api/v1/*` 端点、`/health`、`/metrics`、MJPEG/截图出口与 Kafka Topic 均未变；`/viz*` 仍全部 `include_in_schema=False`。
- **`up` 默认行为不变**：不加 `--demo` 时与本补丁前的编排完全一致；`on_ready` 是可选形参，既有调用方无需改动。
- **页面仅增展示**：`instance-info` 新增「原因」「参与者」行，原有键值顺序保留，不影响任何脚本解析（API 未变）。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.1.0 → 3.1.1`，镜像 tag `hunter-sim:3.1.1`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）；`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md` 已同步。升级步骤：`git pull` → `uv sync` → `uv pip install -e .`（刷新安装元数据，否则 `/viz/api/status` 仍显示旧版本）→ `huntersim up --demo`。

### 待办 / 已知边界

- **未在带 CARLA 的现场机器复跑 `--demo` 端到端**：本机沙箱无 CARLA（`CarlaUE4.exe` 与工作区不在同一盘符），冒烟链路仅验证到「请求构造 + 响应解析 + 回调时序」；CARLA 就绪后 `--demo` 的首帧时延、`Town03` 默认出生点是否可用需现场确认。
- **`????` 需现场按 UTF-8 复验**：页面/服务端已确认不破坏中文（请求体显式 UTF-8）；PowerShell 侧仍需 `[Console]::OutputEncoding = [Text.Encoding]::UTF8` + `Invoke-RestMethod -ContentType 'application/json; charset=utf-8'`，或用 `curl.exe --data-binary @file.json` 规避编码转换。
- **旧实例的 `failed` 记录不会自动清理**：实例库保留历史实例，`/viz` 下拉仍能看到重启前的 `failed(adapter restarted)`；属审计需要，不视为缺陷。
- **`--demo` 只建一个场景**：单世界串行语义下重复执行会排队/与运行中实例冲突（返回 `409`），提示后自行决定是否重试。

---

## V3.1.2 — VIL 消费侧支持 SASL_SSL / mTLS 接入

### 现场问题

仿真端源码直跑、要与平台端打通做 VIL 全链路时，若平台 Kafka 只开放 9093 SASL_SSL 接入面（mTLS 强制 `ssl.client.auth=required`）：

- `KAFKA_USERNAME/KAFKA_PASSWORD` 配了也**不生效**，日志里看不到任何认证信息；
- 实例可以 `create` 成功、状态 `running`，但 `vil_state` 永远无数据，最终只能靠 `vil_data_interrupted` 判断“断流”；
- 部分机器上消费线程持续重建（`huntersim_kafka_consumer_rebuilds_total` 增长），日志只有 `Kafka consumer rebuild failed`。

### 根因

1. **消费端从未传 `security_protocol`**：`VILDataConsumer._create_consumer` 的 kwargs 只有 `bootstrap_servers/group_id/auto_offset_reset/enable_auto_commit/value_deserializer/consumer_timeout_ms`。kafka-python 默认 `PLAINTEXT`，即使给了 SASL 账号也不会启用 SASL；TLS/证书参数更是完全没有入口（`cloud/kafka_security.py` 当时只服务发布侧）。
2. **凭据键名非法**：旧代码写的是 `sasl_username` / `sasl_password`，而 kafka-python `KafkaConsumer` 的合法键是 `sasl_plain_username` / `sasl_plain_password`，且它对本类未识别键**直接抛** `KafkaConfigurationError`（不是忽略）——因此只要配了账号，消费者初始化就会失败。
3. **配置错误暴露得太晚**：参数在消费线程里才拼装，线程异常只写日志，实例侧看不到“认证配置错了”，表现为“跑着但没数据”。

### 修复内容

- **`KafkaSettings` 新增 5 项接入安全配置**：`security_protocol`（默认 `PLAINTEXT`）、`sasl_mechanism`（默认 `SCRAM-SHA-512`）、`ca_cert_path`、`client_cert_path`、`client_key_path`。默认值与旧行为一致，现场不配即零改动。
- **`cloud/kafka_security.py` 泛化**：
  - `normalize_protocol()`：去空白 + 大写，非法取值（如 `SASL_TLS`）直接报错并列出可选值；
  - `build_ssl_kwargs(settings, *, env_prefix="HUNTER_CORE")`：改为面向最小协议接口，发布侧（`HUNTER_CORE_*`）与消费侧（`KAFKA_*`）共用，错误信息按前缀定位（`KAFKA_CLIENT_KEY_PATH` / `HUNTER_CORE_CLIENT_KEY_PATH`）；
  - 新增 `build_consumer_security_kwargs()`：输出协议 + SASL 凭据 + TLS 证书全套，`SCRAM/PLAIN` 机制缺账号即报错，证书/私钥不成对或文件缺失即报错，`PLAINTEXT` 下配了账号只告警不打包。
- **`VILDataConsumer` 应用安全参数**：构造期解析并缓存 `_security_kwargs`（配置错误会让实例以 `execution_unavailable:*` 失败，而不是起一个空转线程）；`_create_consumer` 与坏消息 DLQ 的 `KafkaProducer` 共用同一套参数；初始化日志增加 `protocol=…, tls=on/off`。
- **`huntersim doctor` 的 `kafka` 项**：先按消费端口径解析接入参数，协议拼写错误 / SASL 缺账号 / mTLS 不成对或证书缺失直接判 **fail**（附 `KAFKA_*` 变量提示）；可连通时 detail 带出实际协议（如 `127.0.0.1:9092 可连通（SASL_SSL）`）。

### 配置变更（新增，均有默认值）

| 变量 | 默认 | 说明 |
|------|------|------|
| `KAFKA_SECURITY_PROTOCOL` | `PLAINTEXT` | `PLAINTEXT` / `SASL_PLAINTEXT` / `SSL` / `SASL_SSL`，大小写不敏感 |
| `KAFKA_SASL_MECHANISM` | `SCRAM-SHA-512` | 仅 `SASL_*` 协议生效；`PLAIN` / `SCRAM-SHA-256` / `SCRAM-SHA-512` 需账号 |
| `KAFKA_USERNAME` / `KAFKA_PASSWORD` | 空 | SASL 凭据；`PLAINTEXT` 下不生效（doctor 与日志会提示） |
| `KAFKA_CA_CERT_PATH` | 空 | CA 证书，留空用系统信任链 |
| `KAFKA_CLIENT_CERT_PATH` / `KAFKA_CLIENT_KEY_PATH` | 空 | mTLS 必须成对配置 |

无新增 Prometheus 指标；`KAFKA_SECURITY_PROTOCOL` 只影响连接参数，Topic 与消息契约不变。

### 质量门禁（实测）

- `pytest -q`：**1156 passed**（较 V3.1.1 +16），全仓行覆盖 **84.7%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 86 source files**。
- `flake8 src tests`：**0 告警**。
- 新增测试 16 条：`tests/test_vil_data_consumer.py::TestSecurityConfig`（13）覆盖默认 PLAINTEXT、协议大小写与非法值、`SASL_PLAINTEXT` 无证书、`SASL_SSL` + CA、纯 mTLS 三项、证书/私钥不成对、CA 文件缺失、SASL 缺账号、空账号视为未配置、PLAINTEXT 下账号被忽略、真实 `KafkaConsumer` kwargs 不含非法键 `sasl_username`、DLQ 生产者复用同一套参数；`tests/test_doctor_cli.py`（3）覆盖协议透出与两类配置错误判 fail。

### 兼容性说明

- **默认零改动**：不设 `KAFKA_SECURITY_PROTOCOL` 即为 `PLAINTEXT`，与本补丁前的实际连接参数一致（唯一差异是删除了会被 kafka-python 拒绝的 `sasl_username*` 键）。
- **对外契约不变**：`/api/v1/*`、`/health`、`/metrics`、Topic 名与消息格式均未变。
- **doctor 更严格**：SASL 缺账号、mTLS 不成对等配置错误由“可能 ok”变为 `fail`，属预期收紧（这类配置下 VIL 必然失败）。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.1.1 → 3.1.2`，镜像 tag `hunter-sim:3.1.2`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）；`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md` 已同步。升级步骤：`git pull` → `uv sync` → `uv pip install -e .`（刷新安装元数据）→ `huntersim doctor` 确认 `kafka` 项。

### 待办 / 已知边界

- **未在真实 SASL_SSL / mTLS 集群上联调**：本机无平台 Kafka，验证止于参数构建与 kwargs 接线（`KafkaConsumer`/`KafkaProducer` 均以桩对象断言）；实际握手、证书链、ACL 授权需在现场按 `KAFKA_SECURITY_PROTOCOL=SASL_SSL` + 三项证书路径复验。
- **仅支持口令类 SASL**：`GSSAPI` / `OAUTHBEARER` 未提供凭据入口（会按机制名透传，但需要额外参数）。
- **DLQ 写入仍是 best-effort**：DLQ 生产者创建失败或发送异常只计数丢弃，不阻塞消费主循环。

---

## V3.1.3 — `/viz` 终态实例停止帧类轮询（消除持续 `409`）

**发布日期**：2026-11-02
**版本定位**：V3.1.1「终态不再拉流」的收尾补丁。V3.1.1 只停了 `stream.mjpg` / `screenshot`，传感器帧统计、事件列表、点云与 IMU 预览三类定时轮询仍在按 1.5–2s 打向已结束的实例，服务端 access log 被 `409` 刷满。**无新增端点、无配置项变更、无平台/数据面契约变更**。

### 现场

`huntersim up`（Windows 宿主源码直跑）后打开 `/viz`：

- 预检全绿（`carla_reachable ok 127.0.0.1:2000`），面板显示「实例 1 个（活动 0）」；
- 下拉选中 `inst-d408ba35…`：`failed / FAILED`，原因 `execution_unavailable:No CARLA client available for engine 'host.docker.internal:2000'`，场景名 `?????(smoke-001)`，**更新时间 2026-10-30**（早于本次启动 3 天）；
- 本次启动日志里**没有任何 `POST /api/v1/instances`**，只有 GET；
- 控制台每 1.5–2s 成对刷出 `GET /viz/api/instances/{id}/sensors/lidar … 409` 与 `…/sensors/imu … 409`，开头还有一条 `stream.mjpg` / `screenshot` 的 409。

### 根因

1. **`409` 刷屏（本版修复）**：`assets/app.js` 的 `bootstrap()` 把 `refreshSensors` / `refreshEvents` / `refreshPreviews` 直接挂到 `setInterval`，只有 `startVideo` / `pollScreenshot` 路径带 `TERMINAL` 判断。实例进入终态后已无帧，`/viz/api/instances/{id}/sensors/{stream}` 按设计返回 `409 sensor_frame_unavailable`（`visualization/routes.py`），于是页面按 `POLL_MS.preview=1500ms` 无限要 409。`/sensors`（帧统计）与 `/events` 返回 `200` 空快照，不报错但同样是无用轮询。
2. **页面上的 `failed` 是历史记录，不是本次失败**：实例库 `data/adapter/carla_instances.db` 按审计语义保留历史实例，无活动实例时下拉回落列表首项，于是三天前的失败原因被当成当前故障展示。
3. **`host.docker.internal:2000` 的来源（未改代码，只补文档）**：端点 host 取自 `CARLA_HOST`（`platform_adapter/executor.py::_plane_instance` → `execution/plane.py::ExecutionPlane._endpoint_of`），`build_execution_plane` 的 `resolve()` 在 `carla.Client(host, port)` / `MapManager` 构造失败时返回 `None`，`ensure_runner` 据此抛 `ExecutionUnavailable`。`host.docker.internal` 是 Docker Desktop 只注入给**容器**的 DNS 别名，Windows 宿主直跑 Python 时解析不到——即那次运行用的是容器形态的 `.env`。当前主机直跑配置（`127.0.0.1:2000`）已正确，无需改代码。

### 修复内容

- **`assets/app.js` 新增 `isTerminalInstance()`**：以既有 `TERMINAL = [succeeded, failed, canceled]` 判定当前实例是否已结束。
- **三类定时轮询短路**：`bootstrap()` 中 `refreshSensors` / `refreshEvents` / `refreshPreviews` 的 `setInterval` 回调改为先判 `isTerminalInstance()`；`refreshPreviews` 自身入口同样加 `|| isTerminalInstance()` 守卫（覆盖 `selectInstance` 之外的调用路径）。
- **终态收尾加载**：新增 `state.terminalSynced`（`selectInstance` 切换实例时复位），`refreshDetail` 首次观测到实例进入终态时主动调用一次 `refreshSensors()` + `refreshEvents()`，保证传感器帧数与事件列表落到最终值——只是此后不再周期性要。
- **文档**：`README.md` §4.4 补 Windows 中文 `scene_name` 的 UTF-8 提交写法；`docs/单机部署指南.md` 排障表新增「`No CARLA client available for engine 'host.docker.internal:2000'`」与「持续 `409`」两行；`user_manual.md` 可视化「终态实例」条目、`deployment_and_operations.md` §4.6 / §5.7 与 §7 升级说明同步口径。

### 配置与指标变更

无新增/删除环境变量，无默认值变更，无 Prometheus 指标变化。

### 质量门禁（实测）

- `pytest -q`：**1157 passed**（较 V3.1.2 +1），全仓行覆盖 **84.67%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 86 source files**。
- `flake8 src tests`：**0 告警**。
- `node --check src/hunter_sim/visualization/assets/app.js`：通过。
- 新增测试（`tests/test_viz_api.py::TestPageAndAssets::test_terminal_instance_stops_frame_polling`）：以源码接线方式锁定 `isTerminalInstance` 定义、`refreshPreviews` 入口守卫、三个 `setInterval` 均走短路、以及 `state.terminalSynced` 收尾加载存在（前端无 JS 测试框架，沿用本仓库既有的静态资源直出断言方式）。

### 兼容性说明

- **纯前端行为**：只改 `/viz` 只读页面内部逻辑，平台 10 个 `/api/v1/*` 端点、`/health`、`/metrics`、MJPEG/截图出口、Kafka Topic 与消息契约均未变。
- **服务端 `409` 语义不变**：`/viz/api/instances/{id}/sensors/{stream}` 对无帧实例仍返回 `409 sensor_frame_unavailable`（其它调用方依赖该状态码），本版只让页面不再去要。
- **在跑实例零感知**：守卫仅在 `status ∈ {succeeded, failed, canceled}` 时生效，`pending`/`running` 的轮询节奏与 V3.1.1 完全一致。
- **旧 `failed` 记录不清理**：审计语义保留；需干净列表时停服务后删 `data/adapter/carla_instances.db`。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.1.2 → 3.1.3`，镜像 tag `hunter-sim:3.1.3`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）；`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md`、`.env.example` 已同步。升级步骤：`git pull` → `uv sync` → `uv pip install -e .`（刷新安装元数据）→ **Ctrl+F5 强刷 `/viz`**（前端资源无缓存版本号）。

### 待办 / 已知边界

- **未在浏览器里实测终态页面的轮询停止**：本机沙箱无 CARLA、无活实例，验证止于源码接线断言与 `node --check`。现场确认方式：选中一个 `failed` 实例后观察服务端 access log，`sensors/lidar`、`sensors/imu` 应只在切换实例时各出现一次 `409`，之后不再按 1.5s 周期刷出。
- **`????` 场景名仍未做现场 UTF-8 复验**（承接 V3.1.1 待办）：服务端链路已确认不丢字（`--demo` 请求体显式 UTF-8、SQLite TEXT 与 JSON 响应均 UTF-8、静态资源带 `charset=utf-8`，且 `tests/test_platform_adapter_app.py` / `test_platform_adapter_store.py` 以中文 `scene_name` 覆盖往返），丢字发生在提交端把中文按控制台代码页交给 `curl` / `Invoke-RestMethod` 的那一步，服务端无法还原。本版只补文档写法，未加运行期拦截或告警。
- **无活动实例时下拉仍选中历史 `failed` 首项**：`refreshInstances` 的 `running → pending → 首项` 优先级本身正确，但库里只剩历史实例时易被误读为当前故障；建议后续在页面顶部对「所选实例并非本次运行创建」给出提示。

---

## V3.2.0 — 仿真节点接入（HunterCore node 模式）

**发布日期**：2026-11-03
**版本定位**：让 HunterSim 可作为「仿真节点」注册到 HunterCore 平台。平台开启 `SIM_DISPATCH_MODE=node` 后，场景库下发不再依赖固定 IP：平台从入站请求头**自学习**仿真机地址，再按该地址直推本机 CARLA 管理 API（`:8090`）。**默认关闭**，不开启时与本补丁前完全一致（不发起任何平台请求）。

### 背景

平台原有 node 模式契约（`PUT /api/v1/scene/sim-nodes/{node_id}` 注册、`POST /api/v1/scene/sim-nodes/{node_id}/heartbeat` 心跳）已就绪，但 HunterSim 侧缺少注册/心跳客户端，仿真机无法进入平台的可调度节点列表。本版按 HunterCore `docs/HunterSim接入清单.md` 补齐仿真端实现。

### 新增配置（前缀 `HUNTER_CORE_SIM_NODE_`）

| 变量 | 默认 | 说明 |
|------|------|------|
| `ENABLED` | `false` | 总开关；关闭时不注册、不心跳、无后台线程 |
| `ID` | 空 | 节点永久标识（`^[a-z0-9][a-z0-9._-]{2,63}$`，禁止 IP 形式）；启用时必填 |
| `SERVICE_TOKEN` | 空 | 平台签发的服务令牌（`service:{client_id}`）；启用时必填 |
| `BASE_URL` | 空 | 平台基础地址；空表示复用 `HUNTER_CORE_GATEWAY_URL` |
| `HEARTBEAT_INTERVAL_SECONDS` | `20` | 心跳周期，范围 5–30s（平台租约默认 90s） |
| `REQUEST_TIMEOUT_SECONDS` | `5` | 注册/心跳单次 HTTP 超时 |
| `CAPACITY` | `1` | 可并行实例上限（1–32，参与平台选节点排序） |
| `MAPS` | 空 | 可用地图清单（逗号分隔，上限 64；空 = 不做地图过滤） |
| `CARLA_VERSION` | 空 | 登记展示用；空时尝试从已安装 `carla` SDK 元数据推导 |
| `PROTOCOL` | `http` | 平台回访管理 API 的协议（`http`/`https`） |
| `MANAGER_PORT` | 空 | 管理 API 端口；空表示复用 `ADAPTER_PORT`（默认 8090） |
| `LABELS` | `{}` | 自定义标签（JSON 对象，仅展示） |
| `RUNTIME_HINT` | 空 | 节点自述地址（仅展示，绝不参与寻址） |

### 运行行为

- **启动即注册，之后周期心跳**：`platform_adapter` 启动时构建 `SimNodeClient`，后台线程（`HunterSimNodeHeartbeat`）先 `PUT` 注册，随后按周期 `POST` 心跳；心跳携带当前 `pending`/`running` 实例 ID（上限 32）。
- **地址只由平台自学习**：注册体仅包含 `capacity`/`protocol`/`manager_port`/`maps`/`carla_version`/`labels`/`runtime_hint`（平台 `extra="forbid"`，多字段即 422）；节点 IP 由平台从 `X-Real-IP`/`X-Forwarded-For`/TCP 对端学习。
- **租约过期自愈**：心跳返回 `404` 或 `code=3001` 时记录 `sim_node_lease_expired`，下一轮自动回到注册分支；`401/403` 只告警并继续重试（提示检查令牌/角色）；网络与超时异常不杀死线程，也不影响本机场景执行。
- **地址漂移可见**：平台回显的 `endpoint_ip` 变化时打印 `sim_node_endpoint_refreshed`（旧/新地址 + 来源）；与本机网卡不一致时打印 `sim_node_endpoint_mismatch`（代理/NAT 场景属预期）。
- **健康与控制台**：`GET /health` 新增 `sim_node` 快照（`enabled`/`node_id`/`base_url`/`online`/`endpoint_ip`/`endpoint_source`/`manager_port`/`lease_seconds`/`running_count`/`last_error`/`last_ok_at`/`heartbeat_interval_seconds`）；`huntersim up` 启动计划新增「仿真节点」行。
- **`huntersim doctor` 新增 `sim_node` 检查**：启用但缺 `node_id`/服务令牌 → `fail`；`ADAPTER_HOST` 为回环地址 → `warn`（平台无法回访）；平台地址直连网关 `8080` → `warn`（平台可能学到网关容器地址）；平台不可达 → `warn`（注册/心跳会重试）。

### 质量门禁（实测）

- `pytest -q`：**1174 passed**（较 V3.1.3 +17），全仓行覆盖 **84.38%**（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 87 source files**。
- `flake8 src tests`：**0 告警**。
- 新增测试 17 条（`tests/test_sim_node_client.py`）：覆盖注册请求体只含声明字段与 Bearer 鉴权头、心跳上报活动实例（过滤空值/截断 32 项/提供者异常降级为空）、`404`/`3001` 后下一轮自动重注册、配置不完整时不启动、`HUNTER_CORE_SIM_NODE_ID` 环境变量按文档生效、应用 lifespan 启停与 `/health` 快照、doctor 的 fail/warn/ok 判定；网络全部由 `httpx.MockTransport` 打桩。

### 兼容性说明

- **默认零改动**：`HUNTER_CORE_SIM_NODE_ENABLED=false` 时不创建客户端、不启动线程、不产生任何出向请求，既有行为与 V3.1.3 一致。
- **对外契约只增不改**：10 个 `/api/v1/*` 实例端点、`/metrics`、VIL 数据面与 Kafka 消息格式均未变；`/health` 仅新增可选 `sim_node` 字段。
- **注册体不含地址**：这是平台契约要求（地址由平台自学习），不是遗漏；手工把 IP 写进注册体属于错误用法。
- **`node_id` 校验更严**：除平台正则外额外禁止 IP 形式，符合接入清单「标识必须与地址解耦」；已用 IP 作 `node_id` 的现场需改用固定名字（如 `sim-node-01`）。
- **版本**：`pyproject.toml` / `/health` 应用版本 `3.1.3 → 3.2.0`，镜像 tag `hunter-sim:3.2.0`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）；`README.md`（§4.6 接入说明与配置表）、`user_manual.md`（§2.4 / §9.1）、`deployment_and_operations.md`（§3.8 / §5.8 / §7）、`docs/单机部署指南.md`、`.env.example`、`k8s/configmap.yaml`、`k8s/secret.yaml` 已同步。升级步骤：`git pull` → `uv sync` → `uv pip install -e .`（刷新安装元数据）→ 按需配置 `HUNTER_CORE_SIM_NODE_*` → `huntersim doctor` 确认 `sim_node` 项。

### 待办 / 已知边界

- **未与真实平台联调**：本机无 HunterCore 平台，验证止于 `httpx.MockTransport` 打桩与配置/生命周期断言；注册成功后的真实下发链路（平台 → 本机 `:8090`）需在现场按接入清单复验。
- **直连网关 `8080` 仍是常见坑**：此时平台学到的是网关容器地址，会登记出「在线但永远打不通」的节点；应走 web-portal 80/443，或确认网关透传 `X-Real-IP` 并在平台配置 `SIM_NODE_ALLOWED_NETWORKS`。doctor 只能提示，无法代替现场网络验证。
- **Windows 防火墙/AP 隔离**：平台主机需能入向访问本机 `:8090`，需放行平台地址；WiFi AP 隔离会表现为节点在线但下发超时，属环境问题而非客户端缺陷。
- **无本地指标**：本版未新增 Prometheus 指标，节点状态以 `/health` 快照与结构化日志（`sim_node_registered` / `sim_node_endpoint_refreshed` / `sim_node_*_failed`）呈现。

---

## V3.2.1 — 留空环境变量不再中断配置加载（`.env` 模板首启失败修复）

**发布日期**：2026-11-04
**版本定位**：修复 V3.2.0 引入 `HUNTER_CORE_SIM_NODE_MANAGER_PORT` 后暴露的**首启阻塞**问题：按文档 `copy .env.example .env` 后，模板里的留空项会让整份配置加载以 `ValidationError` 失败，`huntersim up` / `huntersim doctor` 直接起不来。同时把 `.env.example` 的**平台接入开关与注释/文档口径对齐**（保持预置开启，口径统一为「默认开启，需补凭据」）。纯缺陷修复 + 配置模板口径修正，不改接口契约与任何字段默认值。

### 现场

- Windows 源码部署（`D:\python\HunterSim`，`huntersim version` = 3.2.0）执行 `copy .env.example .env` 后：

  ```text
  huntersim up
  配置加载失败：ValidationError: 1 validation error for SimNodeSettings
  manager_port
    Input should be a valid integer, unable to parse string as an integer
    [type=int_parsing, input_value='', input_type=str]
  ```

- `huntersim doctor` 同样失败，只在 `config` 项记一条 `fail`，其余检查项全部未执行（`Summary: 0 ok, 0 warn, 1 fail, 0 skip`）。
- 未改动任何配置值，用的是仓库自带的 `.env.example`——即**每台按文档起步的新机器都会命中**。

### 根因

- `.env.example` 中 `HUNTER_CORE_SIM_NODE_MANAGER_PORT=` 留空，注释与 README/user_manual 都写明「空 = 复用 `ADAPTER_PORT`」，即留空是**受支持的写法**。
- `SimNodeSettings.manager_port` 声明为 `Optional[int]`（默认 `None`）。pydantic-settings 对标量字段会把环境值原样送入校验，空串 `""` 不是合法整数 → `int_parsing`；`Optional[int]` 只允许 `int | None`，空串**不会**被当作 `None`，于是异常冒泡到 CLI 的配置加载入口。
- 同一缺陷面在 k8s 清单上同样存在：`k8s/configmap.yaml` 的 `hunter_core_sim_node_manager_port: ""` 会注入空值环境变量，Pod 启动即崩。
- 同类隐患：留空的凭据/证书字段（`KAFKA_USERNAME=`、`HUNTER_CORE_JWT_TOKEN=`、`KAFKA_CA_CERT_PATH=` 等）虽不报错，但会解析成**空口令/空路径**对象而非「未配置」，与字段文档语义（`None` = 用系统信任链）不一致。

### 修复内容（`common/models.py`）

- 新增 `_blank_is_unset()` 前置校验器与三个可选字段类型别名 `OptionalInt` / `OptionalStr` / `OptionalSecret`：**空白值（`""` 或纯空格）归一为 `None`**，回落字段默认值；非空值完全按原有类型与范围校验。
- 应用到全部声明为 Optional 的配置字段：`SimNodeSettings.manager_port` / `.service_token`；`CloudSettings.sasl_username` / `.sasl_password` / `.ca_cert_path` / `.client_cert_path` / `.client_key_path` / `.jwt_token`；`KafkaSettings.username` / `.password` / `.ca_cert_path` / `.client_cert_path` / `.client_key_path`。必填标量（如 `ADAPTER_PORT`）留空仍报错——那是真实的配置错误，不属本次归一范围。
- 消费方无需改动：读取这些字段的代码（`platform_adapter/sim_node.py`、`cli/main.py`、`cloud/kafka_security.py`、`cloud/telemetry_producer.py`、`cloud/sim_data_producer.py`、`platform_adapter/artifacts.py`、`cloud/bag_uploader.py`）本来就以 `is None` / 真值判断分支，`None` 与空串走同一降级路径。
- **预检提示给出可查路径**（`cli/main.py`）：`config` 失败时的 hint 补上「可选字段留空不算错误」，并把原本指向不存在的《单机部署指南》§2.3 改为实际章节（`deployment_and_operations.md` §5.9 与本指南 §2）。

### 模板口径统一（`.env.example` 与四份文档）

现场确认：模板把 `HUNTER_CORE_ENABLED` / `HUNTER_CORE_SIM_NODE_ENABLED` 预置为 `true`（面向平台联调机），而同一行注释与 README/user_manual 写的是「默认关闭」——两者必须挑一个口径。本版**保留 `true`**（不影响已接入节点的现场默认），把注释与文档改为「本模板默认开启，需补凭据」并突出首启必填项：

- `.env.example`：标题行升 V3.2.1；文件头新增「首启必补清单」（`CARLA_HOST` / 节点服务令牌 / 平台地址 / `ADAPTER_HOST` / 数据面凭据，逐项写明漏填后果）；两个接入分节标题改为「本模板默认开启，需补凭据」并补上「暂不接入请置 `false`」的退路；`_SERVICE_TOKEN` / `_NODE_ID` 标为「开启接入时必填」；在 `HUNTER_CORE_GATEWAY_URL` 旁注明「节点注册不要直连网关 8080」。
- **取值一个字没改**：两个开关仍为 `true`，与旧版模板行为一致；变的只有注释与文档。
- `README.md`（§4.3 启动提醒、§4 节点接入要点、§5 配置表注）与 `user_manual.md`（§2.1 首启必填表、§2.4、FAQ）、`deployment_and_operations.md`（§2.1 首启必填表与「模板取值 vs 代码默认」区分、§3.1 表注、§3.8、§5.8、§7）、`docs/单机部署指南.md`（版本演进句、§2 两个开关说明、必填表改为★首启必填并新增三项、§9 速查表新增四行）同步。
- **预检提示补退路**（`cli/main.py`）：`sim_node` 因缺服务令牌报 fail 时，hint 除了「按接入清单配置」，同时给出「暂不接入置 `HUNTER_CORE_SIM_NODE_ENABLED=false`」。
- **附带类型修正**（`visualization/sensor_view.py`）：开发 venv 装上 Pillow 后 mypy 开始解析真实类型存根，`Image.NEAREST` 报 `attr-defined`；改用 `Image.Resampling.NEAREST`（依赖下界 `Pillow>=10.0` 支持）。该分支为防御性下采样兜底，当前代码路径不触发（行为无变）。

### 向后兼容

- **只放宽不收紧**：原先能加载的配置继续按原值解析；原先因留空而崩溃的配置现在能加载。
- **模板取值不变**：`HUNTER_CORE_ENABLED` / `HUNTER_CORE_SIM_NODE_ENABLED` 仍为 `true`，已有现场升级后行为与 V3.2.0 一致（变的只有注释与文档，以及可选字段留空的容错）。
- 默认值、字段范围校验、接口契约、日志与指标均无变化；留空凭据由「空对象」变为 `None`，所有消费点判定结果相同（已逐一复核）。
- **版本**：`pyproject.toml` / `huntersim version` / `/health` 应用版本 `3.2.0 → 3.2.1`，镜像 tag `hunter-sim:3.2.1`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）；`README.md`、`user_manual.md`、`deployment_and_operations.md`（§2.1 / §3.1 / §3.8 / §5.8 / §5.9 / §7）、`docs/单机部署指南.md`（§2 留空语义与首启必填 + §9 故障速查新增四行：`int_parsing`、`config` 单项 fail 短路、`sim_node` 参数缺失、`version` 旧值）、`.env.example` 已同步。

### 风险

- 归一后「留空 = 用默认」会**掩盖把必填凭据写成空值的意图**（例如本想禁用某功能却忘填口令）；此类情况仍由 `huntersim doctor` 的 `kafka` / `sim_node` 项与启动日志的降级原因暴露。
- 模板保持预置开启意味着**新机器首检必带一条 `sim_node` fail**（不填令牌就过不了 `up` 预检）。这是选定口径的代价，已在四处给出退路：`.env.example` 分节注释、文件头首启清单、`docs/单机部署指南.md` §2 与 `huntersim doctor` 的 hint。

### 验证（实测）

- `pytest -q`：**1182 passed**（较 V3.2.0 +8），全仓行覆盖 84.30%（门禁 `fail_under=80`）。
- `mypy src/hunter_sim`（strict）：**Success: no issues found in 87 source files**；`flake8 src tests`：**0 告警**（门禁四件全绿；`ruff` 不在门禁内，存量告警未动）。
- 新增 8 条用例：`tests/test_settings_env.py::TestBlankOptionalValues` 5 条（留空端口解析为 `None`、留空凭据/证书路径解析为 `None`、非空值照常按类型解析、端口越界仍被拒（归一不得绕过范围校验）、**直接加载仓库 `.env.example` 必须成功**并断言两个接入开关为 `True`）+ 1 条**模板口径守护**（预置 `true` 必须与「本模板默认开启，需补凭据」「开启接入时必填」注释同口径，两处分节标题逐一断言）；`tests/test_doctor_cli.py` 新增 `TestSimNodeCheck` 2 条（缺令牌 fail 的 detail 与「置 false」退路、未启用为 skip）并给 `config` 失败补两条 hint 断言。
- 手工复现验证：把 `.env.example` 拷为 `.env` 后加载 `HunterSimSettings` 不再抛错，`sim_node.manager_port` 为 `None`（由 `SimNodeClient` 回落 `ADAPTER_PORT=8090`），`node_id` 仍读出 `sim-node-01`。
- 本地同路径实测（拷 `.env.example` 为 `.env` 后执行）：`huntersim version` → `3.2.1`；`huntersim doctor` 首项转为 `config ok 配置加载成功（env=dev）`，17 项检查全部跑完（`Summary: 9 ok, 6 warn, 2 fail, 0 skip`），不再止步于 `int_parsing`；`sim_node` 转为带退路说明的明确 fail（原文已核对：「模板默认开启接入：……暂不接入平台则置 HUNTER_CORE_SIM_NODE_ENABLED=false」）。本机的 2 项 `fail` 是环境事实（模板服务令牌留空、CARLA 未启动），不是配置加载问题；验证后已删除临时 `.env`。

### 实机执行（现场待办）

- 现场需 `git pull` → `uv pip install -e .`（刷新安装元数据）→ `huntersim version` 应为 `3.2.1` → `huntersim doctor`。
- 修复后 `doctor`/`up` 不再报 `int_parsing`；因模板有意保留预置开启，服务令牌留空时仍会转为**明确的** `sim_node` fail：「节点注册参数缺失：HUNTER_CORE_SIM_NODE_SERVICE_TOKEN」。接入平台前需填 `node_id`/服务令牌/平台地址（并把 `ADAPTER_HOST` 改为非回环地址），暂不接入则置 `HUNTER_CORE_SIM_NODE_ENABLED=false`——本项属配置动作，非代码缺陷。
- 本次模板改动只涉及注释与文档，**不需重建镜像**（`.env.example` 不在 wheel 内）；K8s 侧若沿用 `configmap.yaml` 里的显式取值，行为也不变。

### 待办 / 已知边界

- **模板开关口径（本版已选定）**：曾发现 `.env.example` 预置 `true` 与注释/文档「默认关闭」矛盾，上一轮只作为待办如实登记；经确认现场意图后，本版选定「**保留预置开启 + 注释与文档统一为默认开启、需补凭据**」（未动取值，以免已接入节点的部署发生默认漂移）。
- **`HUNTER_CORE_GATEWAY_URL` 示例仍为网关 `8080`（未改）**：节点注册地址留空时会复用本行，因而命中 `doctor` 的 `sim_node` warn（平台可能学到网关容器地址）。本版只在模板与文档里加提醒，没改示例值——该地址同时被数据面使用，改动会影响已在用它的现场；待确认后决定是否拆分为两个示例。
- **留空语义暂不得扩展至必填项**：`ADAPTER_PORT=`、`CARLA_HOST=` 等留空仍会以 `ValidationError` 中断加载（属真实配置错误）；若后续需要「留空即默认」的更一致口径，应连同报错文案一起重构，而非在各字段上逐个打补丁。
- **`sensor_view.py` 的 `Image.Resampling.NEAREST` 分支无测试覆盖**：该 `resize` 守卫在当前代码路径下永不触发（上游已用 numpy 步长下采样），本轮只修类型，未新增用例；后续若确认冗余可整块删除。
- **`Image.fromarray(..., mode=...)` 的 Pillow 13 前瞻问题（未改）**：装上 Pillow 11 后测试日志开始出现 `'mode' parameter is deprecated`（`sensor_view.py` 与 `image_codec.py` 共两处）。当前依赖上限 `Pillow<12.0` 不会被真的移除，且不产生功能差异，所以本轮不动；升级 Pillow 前需去掉 `mode` 参数。

---

## V3.2.2 — 平台接入默认打开 + V2.0 节点级回传通道 + 极简环境模板

**发布日期**：2026-11-04
**版本定位**：按 HunterCore《仿真端接入平台系统方案》§2.5 与《HunterSim 接入清单》§1.5 打通仿真端与平台的通信及数据，落地 V2.0「一键开通/三步接入」的仿真端侧能力，并按现场诉求**简化运行环境配置**：接入开关默认全开、无凭据即静默跳过、`.env.example` 收敛为极简模板。

### 概览

仿真端在 V3.2.0/V3.2.1 的 node 模式接入（注册/心跳 + 实例级 Kafka 回传）基础上，本版补齐 V2.0 的两处关键链路——**节点级结果回传通道**与**下发通道 mTLS**，并把「每次升级要改一大堆配置项」的痛点从根上解决：默认值内聚到代码、模板只留首启必改项。全程延续「依赖惰性导入 + 无凭据安全 no-op」的韧性纪律，**绝不阻断本机仿真**。

### 新增能力

- **节点级 Kafka 回传通道（方案 §2.5.4 / §8.1）**：新增 `cloud/node_result_producer.py`——`NodeResultProducer` 复用平台数据面凭据（`CloudSettings` 的 SASL/TLS），把**实例终态结果摘要**按节点聚合回传到 `simulation.{node_id}.result`（配套派生死信 `.dlq` 模板），由平台 `data-collector-simulation` 消费组消费，与实例级 `carla.{sim_id}.sensor_data` 并存、与真实车队 Topic 物理隔离。`build_node_result` 构造对齐方案 §5.4 结果视图的消息（`type=simulation_result`、key=sim_id、acks=all）。`common/metrics.py` 注册并导出 `huntersim_node_result_published_total{node_id}`。
- **执行器终态挂载**：`platform_adapter/executor.py` 在四个终态路径（`_complete_instance` / `_fail_instance`（含看门狗超时与场景失败）/ `cancel`）挂载 `_publish_node_result`，惰性连接、全程 `try/except`，回传失败仅告警、不影响结果落库；非终态与配置不足时安全跳过。
- **接入配置字段（`common/models.py`）**：`SimNodeSettings` 新增 `result_enabled`（默认开）、`result_topic_template`、`result_dlq_template` 与 `render_result_topic()` / `render_result_dlq_topic()`（`node_id` 为空返回空串，表示不可用）。
- **下发通道 mTLS（接入清单 §1.5 step3）**：`platform_adapter/config.py` 的 `AdapterSettings` 新增 `ssl_certfile` / `ssl_keyfile` / `ssl_ca_certfile` / `ssl_client_auth_required` / `ssl_allowed_client_cn` 与 `tls_enabled` 属性（空白证书路径归一为 `None`）。`huntersim carla-manager` 在成对配置服务端证书/私钥时以 TLS 提供服务，配置 CA 即信任平台 CA 校验回访客户端证书，`ssl_client_auth_required=true` 时强制双向 TLS（`ssl_cert_reqs=required`，否则 `optional`）。
- **三步接入 step1→配置 —— 安装管理员转交的接入包**：`platform_adapter/sim_node.py` 提供 `SimNodeClient.install_bundle()`（本地操作，不访问平台）。因 `GET /sim-nodes/{node_id}/bundle` 挂 `scene:execute`（admin/operator）且包内含节点 Kafka 客户端**私钥**（敏感物），节点服务令牌（`data-uploader`）**无权下载**（缺身份头→1001、角色不足→1002），故接入包由**管理员下载并安全转交**仿真机，仿真端只做本地解压与配置。新增 `huntersim connect --bundle <路径>` 子命令安装转交包（校验合法 ZIP → 解压到本地工作目录），并打印 step2（填一次性 SCRAM 口令）与 step3（启用 TLS/mTLS、注册体转 `https`）的后续指引。文件缺失/非法 ZIP/解压出错仅记日志返回 `None`（与心跳一样不阻断本机）。

### 配置简化（现场核心诉求）

- **接入开关默认全开**：`CloudSettings.enabled` 与 `SimNodeSettings.enabled` 的代码默认由 `False` 翻转为 `True`；模板不再逐条写 `HUNTER_CORE_ENABLED=true` / `HUNTER_CORE_SIM_NODE_ENABLED=true`，升级改默认值时无需再同步改模板。
- **无凭据即静默跳过**：未配 Kafka 凭据/服务令牌/`node_id` 时，遥测、上传、注册心跳、节点级结果回传一律安全降级为 no-op，本机场景照常执行。
- **doctor 缺凭据 fail → warn**：`_check_sim_node` 在启用但缺 `node_id`/服务令牌时改记 `warn`（原为 `fail`），不再拦住 `huntersim up`；彻底关闭仍走 `HUNTER_CORE_SIM_NODE_ENABLED=false`（转 `skip`）。
- **`.env.example` 收敛为极简模板**：从 251 行精简到约 64 行，只保留「本机首启可能要改」（`CARLA_HOST`/`CARLA_VERSION`/`HUNTER_SIM_LOG_LEVEL`）与「接入平台需补」两节；绝大多数调优项（看门狗、录制、MJPEG、VIL 对齐、上传重试、探针/可视化等）改由代码默认值承载，需要覆盖时按 `变量名=值` 追加即可（键名见 `common/models.py` 与 `user_manual.md`）。本机零配置可整份不改直接 `huntersim up`。

### 兼容与迁移

- 旧「服务令牌 + 自注册」路径（接入清单 §2–§4）保留可用；V2.0 一键开通（`POST /sim-nodes`、`/bundle`、`rotate-scram`/`retry-provision`/`deprovision`、下发 mTLS、`SIM_DISPATCH_MTLS_ENABLED`）在平台侧为 `contract_defined`，**后端与前端向导待实现**——仿真端能力已就绪，平台落地即可对接。
- 纯本机联调无需任何凭据即可起（开关默认开但静默跳过）；已在用「显式关闭」的部署可继续显式置 `false`，行为不变。

### 质量门禁

- `mypy src/hunter_sim`（strict）：88 文件无问题；`flake8 src tests`：改动文件全绿；`pytest`：**1197 passed**（新增 `tests/test_sim_node_v2_onboarding.py` 覆盖结果消息/Topic 渲染/回传门控与降级/TLS 归一/bundle 下载/执行器终态挂载/doctor 降级；更新 `tests/test_settings_env.py`、`tests/test_doctor_cli.py`、`tests/test_sim_node_client.py` 以匹配「默认打开 + 缺凭据 warn + 极简模板」新口径）。

### 版本与镜像

- **版本**：`pyproject.toml` / `huntersim version` `3.2.1 → 3.2.2`，镜像 tag `hunter-sim:3.2.2`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）；`README.md`、`.env.example` 已同步。

### 实机执行（现场待办）

- `git pull` → `uv pip install -e .`（刷新安装元数据）→ `huntersim version` 应为 `3.2.2` → `huntersim doctor`：`sim_node` 缺凭据转为 `warn`（不再是 `fail`），本机 `huntersim up` 不再被拦住。
- 接入平台（V2.0）：管理员一键开通后，由**管理员下载接入包并连同一次性 SCRAM 口令安全转交**仿真机，仿真端执行 `huntersim connect --bundle <路径>`（step1 本地解压/配置）→ 把一次性 SCRAM 口令填入包内 `kafka.properties`（step2）→ 用包内证书配 `ADAPTER_SSL_*` 并重启 `carla-manager` 启用 TLS/mTLS、把 `HUNTER_CORE_SIM_NODE_PROTOCOL` 改为 `https`（step3）。
- `.env.example` 属仓库根目录、不在 wheel 内，**模板改动无需重建镜像**；mTLS/`connect` 属代码改动，容器部署需 `--force-recreate` 生效。

### 待办 / 已知边界

- **平台侧一键开通/`/bundle`/mTLS 下发尚未落地**：均为 `contract_defined`；后端实现前，`huntersim connect` 会因平台无该端点而返回失败并降级为日志告警，旧 §2–§4 路径仍可用。
- **`ssl_allowed_client_cn` 仅登记不强制**：uvicorn/SSL 以 CA 链信任校验客户端证书，不做 CN 白名单过滤；因每个节点的 `sim-platform-{node_id}` 证书 CN 唯一，CA 信任已等效保证「只有平台签发证书可接入」，本版只把预期 CN 打印提示，未加自定义 ASGI 中间件做强 CN 校验。
- **回传通道无凭据即 no-op**：`HUNTER_CORE_KAFKA_BOOTSTRAP`/SASL/证书留空时，实例级与节点级回传均降级为 no-op（本机场景与结果落库不受影响），符合「默认开、无凭据静默跳过」的选定口径。

---

## V3.2.3 — 修复 mTLS 启动 ssl_cert_reqs 参数类型错误

**发布日期**：2026-11-05

### 现场

实机执行 `huntersim up` 启用下发通道 mTLS（`ADAPTER_SSL_CLIENT_AUTH_REQUIRED=true`）后，carla-manager 启动崩溃：
```
ValueError: 'required' is not a valid VerifyMode
```

### 根因

`cli/main.py` 向 uvicorn 传递 `ssl_cert_reqs="required"`（字符串），而 uvicorn 0.29.0 的 `Config.__init__` 声明该参数为 `int`（默认 `ssl.CERT_NONE`=0），内部直接 `ssl.VerifyMode(cert_reqs)` 构造枚举——字符串无法被 `VerifyMode` 识别，抛 `ValueError`。

### 修复内容

- `src/hunter_sim/cli/main.py`：
  - 顶部新增 `import ssl`；
  - `ssl_cert_reqs` 赋值由 `"required"` → `ssl.CERT_REQUIRED`（整型 2）、`"optional"` → `ssl.CERT_OPTIONAL`（整型 1）。

### 向后兼容

纯修复，无接口/配置变更；未启用 mTLS 的部署完全不受影响。

### 风险

无——仅修正已有缺陷，不引入新逻辑分支。

### 验证

- `pytest tests/test_platform_adapter_app.py tests/test_settings_env.py tests/test_doctor_cli.py`：全部通过。
- 实机验证：`huntersim up` 服务正常以 mTLS 启动，平台已检测到节点在线。

### 分发

镜像 tag `hunter-sim:3.2.3`。

---

## V3.2.4 — 修复 mTLS 就绪探测失败与可视化页面不可达

**发布日期**：2026-11-05

### 现场

V3.2.3 修复后 carla-manager 已正常以 mTLS 启动，平台也检测到 sim-node-01 在线，但：
1. `huntersim up` 报 “未在 60s 内就绪”并停止子进程；
2. 浏览器自动打开 `http://127.0.0.1:8090/viz` 显示 `ERR_EMPTY_RESPONSE`。

### 根因

1. **就绪探测失败**：`ServiceSpec.url` 始终用 `http://` scheme，而 mTLS 服务监听在 HTTPS 端口。`http_ok()` 对 HTTPS 端口发纯 HTTP 请求必然失败；即使改为 HTTPS，mTLS 强制客户端证书也会拒绝无证书的健康检查。
2. **可视化页面不可达**：`viz_url()` 同样硬编码 `http://`，浏览器对 HTTPS 端口发纯 HTTP 请求得到空响应；且 mTLS 要求客户端证书，浏览器无法直接访问。

### 修复内容

- `src/hunter_sim/visualization/launcher.py`：
  - `ServiceSpec` 新增 `tls: bool = False` 字段，`url` 属性根据 `tls` 切换 `http`/`https` scheme；
  - 新增 `probe_host` 属性（通配地址回落 127.0.0.1）；
  - 新增 `tcp_port_ok(host, port, timeout)` 函数，用 TCP 端口连接判断服务是否已绑定 socket；
  - `Launcher._probe_spec()` 方法：TLS 场景用 TCP 端口探测，非 TLS 保持原有 HTTP 探测；
  - `build_service_specs()` 传入 `tls=adapter.tls_enabled`。
- `src/hunter_sim/visualization/routes.py`：
  - `viz_url()` 根据 `adapter.tls_enabled` 返回正确 scheme。
- `src/hunter_sim/cli/main.py`：
  - `_cmd_up()` 检测 mTLS 强制客户端证书时跳过自动打开浏览器，并提示用户通过平台 Web 端访问或导入证书后手动访问。

### 向后兼容

纯修复，无接口/配置变更；未启用 mTLS 的部署完全不受影响（`tls` 默认 `False`，走原有 HTTP 探测 + 自动打开浏览器路径）。

### 风险

无——仅修正已有缺陷，不引入新逻辑分支。

### 验证

- `pytest tests/` 全量：**1200 passed**。

### 实机执行

`git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.2.4` → 配好 `ADAPTER_SSL_*` 后 `huntersim up` 应正常以 mTLS 起 carla-manager 并检测就绪，不再报超时。

### 分发

镜像 tag `hunter-sim:3.2.4`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）。

### 待办 / 已知边界

- **mTLS 下本机 viz 浏览器访问**：需将客户端证书导入 Windows 证书存储后浏览器才能完成 mTLS 握手；或通过平台 Web 端访问可视化页面。后续可考虑在探针面（:8080 HTTP）代理 viz 内容以方便本机访问。
- 沿用 3.2.2 待办项。

---

## V3.2.5 — viz 改由探针面 HTTP 反向代理访问（免除浏览器导入证书）

**发布日期**：2026-11-05

### 现场

V3.2.4 后 `huntersim up` 已能正常以 mTLS 起 carla-manager 并通过就绪探测，但本机访问可视化页面仍有障碍：管理面 `:8090` 全程 HTTPS+mTLS，浏览器需将 `client-cert.pem` + `client-key.pem` 导入 Windows 证书存储（`certutil -importpfx`）才能完成 mTLS 握手，操作繁琐；V3.2.4 临时以“跳过自动打开浏览器 + 提示导入证书”缓解。

### 根因

mTLS 是 TLS 层全有或全无，无法按路径豁免：`:8090` 一旦启用客户端证书校验，浏览器不导入证书就无法直接访问任何端点（含 `/viz`）。

### 修复内容（功能完善：探针面反向代理）

架构：`:8090` 保持 HTTPS+mTLS（平台下发通道安全契约不变）；`:8080` 探针面（HTTP）新增 viz 反向代理，浏览器直接访问 `http://<IP>:8080/viz`，无需任何客户端证书；探针进程用同机同一份 `ADAPTER_SSL_CERTFILE`/`KEYFILE` 作为客户端证书连接管理面，在本机回环完成 mTLS 握手。

- 新增 `src/hunter_sim/probes/viz_proxy.py`：反向代理核心模块。
  - `resolve_upstream_base()`：TLS 时计算 `https://<host>:<adapter_port>`（通配地址回落 127.0.0.1）；
  - `build_ssl_kwargs()`：按 adapter TLS 配置组装 httpx 客户端 `cert`/`verify` 参数；
  - `proxy_request()`：透明转发 method/path/query/headers/body，过滤 hop-by-hop 头；对流式响应（MJPEG `multipart/x-mixed-replace`、SSE `text/event-stream`）用 `StreamingResponse` 逐块转发，普通 JSON/图片缓冲返回；上游不可达 502、超时 504；
  - `register_viz_proxy()`：在探针应用注册 `/viz`、`/viz/assets/{name}`（直读静态文件）、`/viz/api/*`、`/api/v1/*`、`/docs`、`/openapi.json`（代理到管理面）；client 由 lifespan 写入 `app.state`，路由内部延迟取值。
- `src/hunter_sim/probes/app.py`：`create_probes_app()` 在 `adapter.tls_enabled` 时以 lifespan 管理全局 `httpx.AsyncClient`（证书缺失时降级、不阻断启动）并调用 `register_viz_proxy()`；`_fetch_upstream()` 新增 `ssl_kwargs` 透传，`_health_body()` TLS 时用 `resolve_upstream_base` 计算上游地址。
- `src/hunter_sim/visualization/routes.py`：`viz_url()` 在 TLS 时返回 `http://<probe_host>:<probe_port>/viz`，非 TLS 保持 `http://<adapter_host>:<adapter_port>/viz`。
- `src/hunter_sim/cli/main.py`：`_cmd_up()` 恢复无条件自动打开浏览器（URL 已自动指向 8080），移除 V3.2.4 临时加的“mTLS 跳过浏览器 + 导入证书提示”逻辑。

### 向后兼容

无平台侧接口/配置变更；未启用 mTLS 的部署完全不受影响（探针面不注册代理路由，`viz_url` 仍指向 8090，走原有 HTTP 探测 + 自动打开浏览器路径）。平台 Web 端仍通过 `https://<IP>:8090` 访问管理 API（mTLS 契约不变）。

### 风险

低。新增探针面 HTTP 代理仅在本机回环转发 viz 只读页面与 API；探针与管理面同机，代理使用与 server 端同一份证书完成 mTLS，不扩大攻击面。要求探针面与管理面同机部署。

### 验证

- `pytest tests/` 全量：**1217 passed**（新增 `tests/test_probes_viz_proxy.py` 17 项：`resolve_upstream_base`/`build_ssl_kwargs`/`viz_url` scheme 切换、TLS/非 TLS 路由注册差异、`proxy_request` JSON 转发与 502、`_fetch_upstream` ssl_kwargs 透传）。
- `mypy src/hunter_sim`（strict）：89 文件无告警；`flake8` 变更文件零违规。

### 实机执行

`git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.2.5` → 配好 `ADAPTER_SSL_*` 后 `huntersim up` 正常以 mTLS 起 carla-manager 并检测就绪；浏览器自动打开 `http://127.0.0.1:8080/viz`，无需导入任何证书即可看到画面/传感器/事件/日志。

### 分发

镜像 tag `hunter-sim:3.2.5`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）。

### 待办 / 已知边界

- **mTLS 下本机 viz 浏览器访问**：已通过探针面（:8080 HTTP）反向代理解决，浏览器直接访问 `http://<IP>:8080/viz` 即可，无需导入证书。要求探针面与管理面同机部署（回环 mTLS 代理）。
- 沿用 3.2.2 待办项。

---

## V3.2.6 — 修复 viz 代理向管理面建连时服务端证书 EKU 校验失败（502）

**发布日期**：2026-11-05

### 现场

V3.2.5 后 `huntersim up` 启用下发 mTLS 能正常起 carla-manager 并自动打开 `http://127.0.0.1:8080/viz`，`/viz` 页面与 `/viz/assets/*` 静态资源直出正常（200）；但所有代理到管理面的 API 请求（`/viz/api/status`、`/viz/api/logs`、`/api/v1/instances` 等）全部返回 **502 Bad Gateway**，日志刷屏：

```
Viz proxy connect failed: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unsuitable certificate purpose (_ssl.c:1000)
```

页面表现为“加载中 / 未推流”，控制面本身健康（平台仍可正常下发）。

### 根因

管理面 `:8090` 的服务端证书 `ADAPTER_SSL_CERTFILE` 复用接入包内的**客户端证书**（EKU 为 `clientAuth`，用于节点向平台认证）。V3.2.5 的 `build_ssl_kwargs()` 在有 CA 时传 `verify=ssl_ca_certfile`，httpx（Python `ssl`）以 `SERVER_AUTH` purpose 校验管理面服务端证书链时，因该证书 EKU 不含 `serverAuth` 而报 `unsuitable certificate purpose`，握手直接失败。平台（Go 客户端）不强制校验 EKU，故平台→管理面正常，仅本机 Python 代理受影响。

### 修复内容

- `src/hunter_sim/probes/viz_proxy.py`：`build_ssl_kwargs()` 不再以 CA 校验服务端证书，固定返回 `verify=False`（本机回环不跨网，不验证服务端证书可接受）；仍保留 `cert=(ssl_certfile, ssl_keyfile)` 呈现客户端证书，管理面 `CERT_REQUIRED` 照常校验该证书完成 mTLS 握手。同步更新模块设计约束注释。
- `tests/test_probes_viz_proxy.py`：`test_cert_and_verify` 改为断言 `verify is False`（回环代理不验证服务端证书）。

### 向后兼容

无接口/配置变更；仅影响 mTLS 下的本机 viz 代理链路。非 TLS 部署不注册代理路由，完全不受影响；平台→管理面的 mTLS 契约不变。

### 风险

低。`verify=False` 仅作用于探针→管理面的 **127.0.0.1 回环**一跳（不经网络），不降低对外链路安全。

### 验证

- `pytest tests/` 全量：**1217 passed**（`tests/test_probes_viz_proxy.py` 17 项）。
- `mypy src/hunter_sim`（strict）与 `flake8` 变更文件均无告警。

### 实机执行

`git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.2.6` → 配好 `ADAPTER_SSL_*` 后 `huntersim up`，浏览器打开 `http://127.0.0.1:8080/viz` 后顶栏状态灯转绿、实例/日志/传感器面板正常拉取（不再 502）。

### 分发

镜像 tag `hunter-sim:3.2.6`（`Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步）。

### 待办 / 已知边界

- 无新增。沿用 3.2.2 待办项。

---

## V3.3.0 — VIL 消费端 Kafka 连接参数自动继承 CloudSettings（消除 .env 重复）

**发布日期**：2026-11-05
**版本定位**：功能变更——减少平台接入配置重复，简化 .env 复杂度。

### 背景与痛点

VIL 消费端（`KAFKA_*`）与数据回传端（`HUNTER_CORE_KAFKA/SASL/CLIENT_*`）指向同一平台 Kafka broker，凭据和证书完全相同，但旧版要求用户在 .env 中写两份。接入平台后 .env 臃肿且易出现两处不一致。

### 修复内容

- **`HunterSimSettings._inherit_kafka_from_cloud`**（`common/models.py`）：新增 `model_validator(mode="after")`，当用户显式配置了 `HUNTER_CORE_SASL_USERNAME`（非空）时，自动把 CloudSettings 的整套 Kafka 连接参数（bootstrap / 安全协议 / SASL 机制 / 凭据 / 证书路径）继承到 KafkaSettings 中未被显式设定的字段。
- **显式优先**：若用户单独配置了 `KAFKA_BOOTSTRAP_SERVERS` 等，不会被继承覆盖（保留精确控制能力）。
- **本机零影响**：未配置任何平台 SASL 凭据时不触发继承，KafkaSettings 维持默认 `localhost:9092 PLAINTEXT`。

### .env 简化效果

接入平台时用户只需配置 `HUNTER_CORE_*` 一组 Kafka 参数，不再需要写 `KAFKA_BOOTSTRAP_SERVERS` / `KAFKA_USERNAME` / `KAFKA_PASSWORD` / `KAFKA_CA_CERT_PATH` / `KAFKA_CLIENT_CERT_PATH` / `KAFKA_CLIENT_KEY_PATH` 等重复行。`.env.example` 已同步更新。

### 验证

- 全量 `pytest -q`：**1221 passed**（较 V3.2.6 +4 新增继承测试）。
- `mypy --strict`：无告警。
- `flake8`：0 告警。
- 新增测试 `TestKafkaInheritance`（4 例）：无平台配置保持默认、完整继承、显式不覆盖、留空不触发。

### 兼容性

- **默认零改动**：未配 `HUNTER_CORE_SASL_USERNAME` 的现场不受影响。
- **已配 KAFKA_* 的现场**：仍优先用自己的值，行为不变。
- **建议迁移**：平台接入现场可删除 .env 中整块 `KAFKA_*` 配置，仅保留 `HUNTER_CORE_*` 组（并补上 `HUNTER_CORE_CA_CERT_PATH`）。

### 分发

镜像 tag `hunter-sim:3.3.0`。

---

## V3.3.1 — 平台下发报「Carla 管理 API 连接超时」：管理面监听改绑 0.0.0.0（配置修复）

**发布日期**：2026-11-05
**版本定位**：配置修复——无源码变更，仅本机 `.env` 调整。

### 现场

平台以 `SIM_DISPATCH_MODE=node` 下发仿真任务，前端显示 **「Carla 管理 API 连接超时」**。排障时 `netstat` 只见：

```
TCP    127.0.0.1:8090    ...    ESTABLISHED
```

管理 API 仅监听本机回环，外部（平台主机）连接根本到不了 8090 端口——**防火墙规则不是根因**。

### 根因

仿真机按极简模板纯本机联调启动，未创建 `.env`（或其中未设置 `ADAPTER_HOST`），`AdapterSettings.host` 落回代码默认值 `127.0.0.1`（仅回环可达）。node 模式平台需按心跳学习到的地址回访本机 `:8090`，回环绑定导致回访必然超时。该配置点在 `docs/单机部署指南.md`（`ADAPTER_HOST` 行）与 `.env.example` 中早有说明，属现场漏配，非代码缺陷。

### 修复内容

- 新建仓库根目录 `.env`（按 `.env.example` 极简模板生成，`.gitignore` 已排除、不入库），显式设定：
  - `ADAPTER_HOST=0.0.0.0` —— 管理面接受所有网卡入站，平台可回访 `http://<本机内网IP>:8090`；
  - 本机段保留 `CARLA_HOST=127.0.0.1` / `CARLA_VERSION=0.9.16` / `HUNTER_SIM_LOG_LEVEL=INFO`；
  - 平台接入与 Kafka 回传凭据段留空（无凭据静默跳过，不阻断本机）。
- 无源码 / 镜像 / 接口 / 文档结构变更（`docs/单机部署指南.md` §ADAPTER_HOST 既有指引与本次修复一致）。

### 向后兼容

完全兼容。纯本机联调不受影响（不建 `.env` 仍是默认 `127.0.0.1`）；Docker / k8s 部署本就固定 `ADAPTER_HOST=0.0.0.0`，不受本次调整影响。

### 风险

中低。`0.0.0.0` + 8090 **无鉴权**扩大了可达面：须确保仅在受信内网、Windows 防火墙只放行平台主机地址、绝不加 Ingress/NodePort 或映射公网。更收紧的做法是把 `ADAPTER_HOST` 绑到内网网卡具体 IP 而非 `0.0.0.0`。

### 验证

- 配置加载验证：`AdapterSettings()` 读取 `.env` 后解析为 `host = 0.0.0.0, port = 8090`（已在本机执行确认）。
- `huntersim up`/`carla-manager` 启动路径与探针面按 settings 取值传参（`launcher.py` 以 `--host adapter.host` 透传），无硬编码冲突。

### 实机执行

重启管理面（`huntersim up` 或 `huntersim carla-manager`）后依次确认：

1. 启动日志打印 `CARLA manager listening on http://0.0.0.0:8090`；
2. `netstat -ano | findstr :8090` 出现 `0.0.0.0:8090 ... LISTENING`（不再是 `127.0.0.1:8090`）；
3. 平台主机回访通：`curl http://<仿真机内网IP>:8090/health` 返回 `status=ok`；
4. 平台重新下发仿真，「Carla 管理 API 连接超时」消除；本机 `/health` 的 `sim_node` 段可见 `endpoint_ip`/`endpoint_source`。

（端到端 2–4 步待现场重启后执行确认，本文档如实登记为待实机闭环。）

### 分发

镜像 tag `hunter-sim:3.3.1`（`pyproject.toml` / `Makefile` / 两套 compose / `k8s/deployment.yaml` / `README.md` 已同步递增；本次无源码变更，镜像内容较 3.3.0 完全一致）；`.env` 为本机私有配置，不随仓库/镜像分发，各仿真机需自行按本节补配。

### 待办 / 已知边界

- 本条目为**配置修复**，未改任何源码；若现场仍需 8090 鉴权或 TLS，走 V2.0 三步接入的 `ADAPTER_SSL_*`（绑 `0.0.0.0` 与 mTLS 可叠加）。
- 沿用 3.2.2 待办项。
- **本条目结论已被 V3.3.2 推翻**：现场后续排查证明，`ADAPTER_HOST=0.0.0.0` 当时早已正确配置且生效，最初的「Carla 管理 API 连接超时」根因并非绑定地址问题（详见 V3.3.2 根因小节）。本条目中的配置修复本身无害、可保留，但不应作为该次故障的定论。

---

## V3.3.2 — `endpoint_mismatch` 误报修复 + NAT 导致平台学到错误回调地址的排障定论

**发布日期**：2026-11-05
**版本定位**：代码修复——改进仿真节点自学习地址的校验逻辑；同时补充 V3.3.1 那次「Carla 管理 API 连接超时」的真实根因定论（此前误判为绑定地址问题）。

### 现场

现场机器网络拓扑为：仿真机接入一台路由器，路由器上联口地址 `192.168.31.20`（与平台 `192.168.31.35` 同网段），路由器自身为仿真机创建了下挂网段 `192.168.1.0/24`，仿真机实际地址是 `192.168.1.103`。仿真机对平台的注册/心跳出向请求经 NAT 出去，平台从入站请求头学到的源地址是路由器的上联口地址 `192.168.31.20`，而不是仿真机自己的 `192.168.1.103`。平台之后按学到的 `192.168.31.20:8090` 回访下发任务，路由器未做端口转发，导致连接必然超时——这正是最初「Carla 管理 API 连接超时」的真实根因，与 `ADAPTER_HOST` 绑定地址无关（V3.3.1 曾误判为绑定问题，见该节末尾的推翻说明）。

排障过程中还发现一个干扰项：HunterSim 自诊断日志会打印

```
sim_node_endpoint_mismatch: node_id=sim-node-01, platform_learned=192.168.31.20, local_ipv4=['192.168.1.103']
```

但如果机器本身就是多网卡（如同时接办公网和仿真网两个真实网段，均无 NAT），这行日志也会因为旧实现探测不到其它网卡的真实 IP 而误报，把「正常拓扑」误判成「平台学到了陌生地址」，干扰排障方向。

### 根因

`src/hunter_sim/platform_adapter/sim_node.py` 的 `_local_ipv4_addresses()` 旧实现只用 `socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)` 取地址。该方法在多网卡机器上通常只返回主机名解析到的那一个地址（一般是默认路由网卡），**不会枚举机器上其它网卡的真实 IP**。`_warn_endpoint_mismatch()` 直接用这个不完整的集合判断「平台学到的地址是否属于本机」，因此：

- 多网卡但无 NAT 的正常拓扑会被**误报**为 `endpoint_mismatch`；
- 真正经过 NAT 的拓扑（本案例）也会被这个笼统提示掩盖——旧文案只有一句「若经代理/NAT 属预期」，没给出可直接定位的证据，排障时容易先怀疑到绑定地址/防火墙上去。

### 修复内容

- `_local_ipv4_addresses()`：在原 `getaddrinfo` 结果基础上补一次 `socket.gethostbyname_ex(socket.gethostname())[2]`，取同一主机名下的别名地址，降低漏检概率；两个探测各自 `try/except OSError` 独立降级，不再因为其中一个失败而直接返回空集合。
- 新增 `_primary_source_ip_for(destination_host, port=80)`：用 `SOCK_DGRAM` 套接字对平台主机做一次 `connect()` + `getsockname()`（不发送任何报文，只借内核做一次路由查询），拿到「本机访问平台时内核实际选中的源 IPv4」——这是判断平台会看到哪个本机地址的可靠依据，不受主机名解析结果限制。
- `_warn_endpoint_mismatch()`：改为用「`_local_ipv4_addresses()` ∪ 源地址探测结果」这个更完整的集合判断是否真的不一致；确属不一致时，告警文案新增本机访问平台的实际源地址（`本机访问 <host> 的实际源地址=<ip>`）和更明确的排障指引（直连同网段 / 中间设备配端口转发 / 检查多网卡路由），不再是一句笼统的「若经代理/NAT 属预期」。诊断逻辑本身不变（仍只打 `warning` 日志，不阻断注册/心跳/仿真）。

### 向后兼容

无接口 / 配置 / 平台契约变更；`_local_ipv4_addresses()`、`_primary_source_ip_for()` 均为模块内部私有函数，不影响 `SimNodeClient` 对外的 `register()`/`heartbeat()`/`snapshot()` 行为。

### 风险

低。`_primary_source_ip_for()` 打开的 UDP 套接字不做任何实际收发（不发包），仅在操作系统路由表不可达时按 `OSError` 捕获降级为 `None`；不影响注册/心跳主流程，也不引入新依赖（纯标准库 `socket` 实现，未新增 `psutil` 等可选依赖，与项目「最小依赖面」口径一致）。

### 验证

- `pytest tests/` 全量：**1231 passed**（`tests/test_sim_node_client.py` 新增 3 个测试类、10 个用例：`TestLocalIpv4Addresses`（多网卡枚举合并 / 单个探测失败降级 / 两个都失败返回空集）、`TestPrimarySourceIpFor`（命中路由源地址 / 空主机名 / 不可达降级）、`TestWarnEndpointMismatch`（回环不告警 / 多网卡但源地址命中不告警——回归本次误报场景 / 别名枚举命中不告警 / 确属 NAT 时告警且提示带源地址与端口转发线索））。
- `mypy src/hunter_sim`（strict）与 `flake8` 变更文件均无告警。

### 实机执行

`git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.3.2` → 重启 `huntersim carla-manager`：

- 若换网后（仿真机与平台直连同网段、不经 NAT），`sim_node_endpoint_mismatch` 不再出现；
- 若仍经 NAT/代理，日志会给出「本机访问 <平台主机> 的实际源地址=<ip>」，据此判断平台学到的地址是中间设备地址而非本机地址，应改走直连同网段或在中间设备上为 `:8090` 配端口转发。

### 分发

镜像 tag `hunter-sim:3.3.2`（`pyproject.toml` / `Makefile` / 两套 compose / `k8s/deployment.yaml` / `README.md` 已同步递增）。

### 待办 / 已知边界

- 本版本修复的是**诊断准确性**，不改变网络拓扑本身：经过 NAT 的接入路径仍然需要现场按上文处理（直连同网段或端口转发），HunterSim 无法替现场穿透 NAT。
- 若后续要精确枚举机器上**所有**网卡真实 IP（而不只是「访问平台走的这一张」），仍建议评估引入 `psutil.net_if_addrs()`；本次为控制依赖面未采用。
- 沿用 3.2.2 待办项。

---

## V3.3.3 — 平台连续下发两个场景，第二个把整个控制面带崩：CARLA 客户端跨实例复用触发 LibCarla 原生断言

**发布日期**：2026-11-05
**版本定位**：代码修复——执行面装配不再跨实例缓存复用 `carla.Client`。

### 现场

平台在同一个 `carla-manager` 进程内连续下发两个 SIL 场景（均为 Town02）：

| 时刻 | 事件 |
|------|------|
| 16:32:42 | ① `inst-9c18806b…` queued/created，`Loading map: Town02` → 16:32:51 加载成功（9402ms），场景正常跑完 |
| 16:35:19 | ① `running → completed`、`Instance completed passed=True`、`Execution plane released` |
| 16:35:44 | ② `inst-130c7e930…` queued/created，`McapRecorder opened`，`Loading map: Town02` |
| 16:35:44 | **`Assertion failed: _episode != nullptr, file …/carla/client/detail/Simulator.h, line 129`** |
| 16:35:53 | `/viz` 代理建连失败（`Viz proxy connect failed`），`/api/v1/instances` 转 502/500 |
| 收尾 | **`[up] carla-manager 已退出（code=3221226505）`** → `[up] 已停止 probes` |

页面表现：`控制面 离线`、`场景 pending`、主视区「暂无活动场景，等待平台下发实例…」、实例状态「无活动实例」（②停在 `pending`，从未进入 `running`）。

### 根因

`platform_adapter/app.py` 的 `build_execution_plane()` 把 `carla.Client` 连同 `MapManager` **按端点缓存在 `managers` 字典里、永久复用**（`resolve()` 命中缓存直接返回）。现场日志正好构成一组对比：

- 首个实例（进程刚启动）用**新建**客户端 `load_world` → 成功；
- 上一场景 `destroy` / 执行面释放后，第二个实例在**同一个缓存客户端**上再次 `load_world` → 命中 LibCarla 的 `_episode != nullptr` 原生断言。

该断言在 C++ 侧（LibCarla），触发后直接 `abort()`，对应退出码 `3221226505` = `0xC0000409`（STATUS_STACK_BUFFER_OVERRUN / fastfail）。**它不是 Python 异常，`try/except` 与看门狗都接不住**，整个控制面进程直接消失；因此②不是「慢」或「卡」，而是带着它的那个 `carla-manager` 已经死了。

两个实例相差 25 s、①的引擎租约已释放，因此**不是并发冲突**，而是同一端点上的**跨实例连接复用**。页面里成片的 `409 Conflict`（`screenshot` / `sensors/lidar` / `stream.mjpg`）是传感器帧未就绪的正常响应，与本次崩溃无关。

### 修复内容

- `src/hunter_sim/platform_adapter/app.py`：
  - 抽出模块级 `_make_map_manager_resolver(settings)`，其 `resolve(endpoint)` **每次调用都新建一个 `carla.Client` + `MapManager`**，不再返回缓存对象；
  - 删除 `managers` 缓存字典与 `managers_lock`（连带移除不再使用的 `import threading`）；
  - `build_execution_plane()` 改用 `_make_map_manager_resolver(settings)`，docstring 同步为「每次装配新建 CARLA 连接」。
- 代价评估：`carla.Client(...)` 构造是惰性的（首次 RPC 才真正建连），每次装配重建只多一次亚秒级握手，相对 `load_world` 的秒级耗时可忽略；换来的是干净的连接状态。
- 无接口 / 配置 / 平台契约变更；`ExecutionPlane`、`EnginePool`、`MapManager` 本身未改动。

### 向后兼容

完全兼容。仅影响控制面内部的装配方式；单引擎串行、多引擎并行、地图亲和调度、重启恢复、录制与上报链路行为均不变。升级后无需改 `.env`。

### 风险

低。每个实例多一个 `carla.Client` 对象，旧对象随运行器释放由 GC 回收；极端情况下若现场 CARLA 服务端对并发连接数有限制，旧连接回收延迟可能短暂占用一个槽位（不影响单世界串行形态）。

### 验证

- `pytest -q` 全量：**1234 passed**（较 V3.3.2 +3），覆盖率门禁达标。
- 新增回归测试 `tests/test_platform_adapter_app.py::TestMapManagerResolverFreshConnection`（3 例）：
  1. 连续两次 `resolve(同一端点)` 必须构造两个 `carla.Client`（替身计数断言）且返回不同 `MapManager`；
  2. 装配入口 `build_execution_plane()` 同样不缓存（两次解析得到两条新连接）——防止只在子函数修、接线处仍缓存；
  3. 无 CARLA SDK 时降级返回 `None`（报 `Adapter map manager unavailable`），不抛异常、不阻断启动。
- 先写测试后改代码：修改前该组用例因 `ImportError: cannot import name '_make_map_manager_resolver'` 收集失败（红灯已确认）。
- `mypy src/hunter_sim`（strict）无告警；`flake8 src tests` 0 告警。

### 实机执行

现场按下列顺序闭环：

1. `git pull` → `uv pip install -e .`（或 `pip install -e .`）→ `huntersim version` 应为 `3.3.3`；
2. 重启 `huntersim up`（CARLA 服务端不需重启）；
3. 平台连续下发两个场景（建议仍用同一地图以复现本次现场序列），第二个应正常 `pending → running → succeeded`，`carla-manager` 不再退出；
4. 若仍复现，先抓 `carla-manager` 日志确认是否仍是 `_episode != nullptr`，并检查 CARLA 服务端是否已先于控制面退出（看 `CarlaUE4` 窗口/日志）。

（本条目代码已落地并通过全量单测与静态检查；**尚未在带真实 CARLA 服务端的现场复验**，实机第 3–4 步待现场升级后执行确认。）

### 分发

镜像 tag `hunter-sim:3.3.3`（`pyproject.toml` / `Makefile` / 两套 compose / `k8s/deployment.yaml` 已同步递增）。文档同步：《部署与运维指南》§5.6 与 `docs/单机部署指南.md` §9 故障速查均新增本现象条目。

### 待办 / 已知边界

- **episode 失效的确切内部条件尚未确诊**：本版本按现场日志对比（新建客户端成功 / 复用客户端崩溃）消除了「跨实例复用」这个变量，但未能证明 LibCarla 不存在按 `host:port` 共享底层连接状态的情形。若升级后实机仍报 `_episode != nullptr`，下一个候选方案是「目标地图与端点已加载地图相同时跳过 `load_world`，改用 `get_world()`」（正好避开本次出错的那次调用），仍未验证，不得当作已修复。
- `huntersim up` 对 `carla-manager` 异常退出**只关停其余子进程、不自动重启**（本次现场即如此），缺少崩溃自愈与告警；建议后续补「异常退出自动重启 + 计数告警」。
- 同一份现场日志还暴露两个与本崩溃无关、**本版本未改动**的问题（如实登记为待处理）：
  - `SimDataProducer` / `NodeResultProducer` 初始化失败降级为 no-op：`SSLCertVerificationError … self-signed certificate in certificate chain`，属自签 CA 未导入（`HUNTER_CORE_CA_CERT_PATH` 等），后果是云端上行静默丢失；
  - `Ego blueprint 'HUNTER_SE' unavailable, fallback to 'vehicle.tesla.model3'`，属 CARLA 资源未安装 HUNTER_SE 蓝图，后果是自车外观/尺寸与实车不一致。
- 沿用 3.2.2 待办项。

---

## V3.3.4 — 实机「画面空白 + 传感器无数据 + 自车状态恒 0」：传感器取数按测试占位对象形态写死，真机一律落空

**发布日期**：2026-11-05
**版本定位**：代码修复——传感器取数改按 CARLA 官方 API 属性名，自车状态与 `ego_vehicle` 同源，帧失败不再静默。

### 现场

V3.3.3 升级后首次实机下发场景（`SCN-1501-SNO-STD-L1-v12.7`，雪天，`inst-4d020810…`），控制面本身健康（`doctor` 14 项全绿、mTLS 生效、实例 `running/RUNNING`、进度正常推至 13%），但可视化页面三处异常：

| 区域 | 现象 |
|------|------|
| 主视区 | 「相机未挂载（场景未加载或实例已结束）」 |
| 传感器流 | rgb **0 帧**、depth **0 帧**、点云「无点云数据」；imu **774 帧**但三轴恒 `0.000`、payload 只有 **34 B** |
| 自车状态 | x/y/z/heading/velocity/steering **全 0**，车辆栏 `—`，事件 0 条 |
| 日志 | `Sim sensors attached: 4 (profile=hunter_se_full, record=True, ros=False)` |

关键矛盾：日志明确显示 4 个传感器**挂载成功**、IMU **仍在持续出帧**（774 帧），说明回调线程、编码线程、FrameHub 链路都是活的——不是「没数据进来」，而是「进来的数据被当成空帧」。「相机未挂载」只是 `/sensors/...` 返回 409（FrameHub 无帧）时的前端文案，并不反映挂载状态。

### 根因

传感器管线（V3.0.0 引入）按**单测占位对象的属性名**而非**官方 PythonAPI**取数，三处形态不匹配（已对照 CARLA 0.9.16 官方文档逐项确认）：

1. **图像字节位置错**：官方 `carla.Image` 的像素在 `raw_data`，**没有 `data` 属性**；`_raw_image()` 写的是 `getattr(data, "data", b"")` → 真机得到 `b""` → `bgra_to_rgb()` 抛 `bgra buffer size mismatch: expect 1228800, got 0`。
2. **点云字节位置错**：`carla.LidarMeasurement` 同样只有 `raw_data`；`_frame_of()` 的 lidar 分支读 `.data` → 空点云，`_lidar_xyz()` 长度不合法直接返回 `(b"", 0)`，连异常都不抛。
3. **IMU 三轴形态错**：官方 `carla.IMUMeasurement.accelerometer/gyroscope` 是 `carla.Vector3D`，**只有 `x/y/z` 属性、不可迭代也不可下标**；`_vec3()` 用 `[float(item) for item in value]` 取值，`TypeError` 被吞后回退 `(0.0, 0.0, 0.0)`。34 B 恰好等于 `len(repr(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))))`，而静止车辆的 IMU 本应含重力 9.81——这是形态判断错误的铁证。

上述异常全只写 `logger.debug(...)`，默认日志级别下不可见，**真机表现为「无数据且零线索」**，本次排查因此耗时。

**自车状态恒 0** 是独立的第二个缺陷：`scene_runner_service._get_ego_state()` 只试 `scenario.get_ego_vehicle()` 与 `scenario._ego_vehicle`，而 `BuiltinScenario` 暴露的是 `ego_actor` property（内部存 `_ego`）——两者皆无 → 永远返回零值 default。同文件上方的 `ego_vehicle` property 已经实现了正确的三级解析，只是没被复用。影响面不止页面：SQLite 实例记录的 `ego_state`、上行 `sim_status` / `sim_telemetry` 的位姿与速度、`sample_sink` 评估采样均被污染为静止假象。

同一坑 V2.2.1 曾在 `gui/camera_bridge` 修过并写入过 release（「`raw_data` 优先、`.data` 回退，否则表现为永不出图」），但该模块已在后续版本删除，修复经验没有沉进 V3.0.0 的新传感器管线。

**「ROS2 未启用」不是缺陷**：`SimulationExecutor._ros_bridge_for()` 仅在场景 `sensors[].ros_enabled` 为真时才创建桥接器，下发场景默认 `false`（日志 `ros=False` 已印证），且需本机安装 `rclpy`。属配置开关，本版本不改默认值。

### 修复内容

- `src/hunter_sim/scene_runner/builtin_scenario.py`：
  - 新增 `_measurement_bytes(data)`：**`raw_data` 优先、`data` 回退**（兼容旧版 SDK 与内部跨线程帧对象），`_raw_image()`、`_frame_of()` 的 lidar 分支、`_dispatch_sensor_data()` 的 lidar 分支统一改用它；
  - `_vec3()` 先按 `x/y/z` 属性取（官方 `carla.Vector3D`），再回退序列形态（兼容元组占位对象），非法输入仍回退零向量；`_dispatch_sensor_data()` 的 imu 分支不再自行展开，改调 `_vec3()`；
  - 新增 `_warn_frame_error(stage, stream, exc)`：帧取数/编码失败从 `debug` 提升为 **WARNING**（可视化日志面板可见），策略为「每流首次立即报 + 30s 窗口内聚合成一条」（`_SENSOR_ERROR_LOG_INTERVAL_S`，带锁计数，附 `(+N suppressed)`），既不留白也不形成 50Hz 日志风暴；`_on_sensor_data()` 与 `_frame_worker_loop()` 均改用它。
- `src/hunter_sim/scene_runner/scene_runner_service.py`：`_get_ego_state()` 改用同文件已有的 `self.ego_vehicle` property，不再自己拼一套（旧名 `_ego_vehicle` 仍作为 property 的最后一档保留，向后兼容）；`_vec3` 返回定长三元组后，mypy 报多余的 `# type: ignore[arg-type]` 已删。
- `src/hunter_sim/sensor_sim/image_codec.py`：模块注释「相机回调给出的是 `Image.data`」修正为 `Image.raw_data`，避免后人再按错属性名取数。
- `src/hunter_sim/probes/viz_proxy.py`（本次一并确诊并修复，上一轮排查中的疑似项）：流式转发从 `aiter_bytes(chunk_size=4096)` 改为 **`aiter_raw()`**。实测（真 socket 上游逐段 1s）：`chunk_size=4096` 下前两段小字节数据被攒住，直到第三段 5000B 到达才一次性下发（到达时刻 2.16s vs 0.00s）；mTLS 下浏览器只能走探针面 :8080 代理，因此该缓冲会拖住日志首屏回放与小尺寸 MJPEG 帧。`aiter_raw()` 同时保证不重组上游分帧边界。
- 无接口 / 配置 / 平台契约变更。

### 向后兼容

完全兼容。取数改为「`raw_data` 优先、`data` 回退」、`_vec3`「先属性后序列」，旧 SDK 与现有单测占位对象（`data=` / 元组）仍走回退分支；`_get_ego_state()` 对只提供 `get_ego_vehicle()` 的旧 scenario 行为不变。升级后无需改 `.env`、无需重新下发接入包。

### 风险

低。代理改 `aiter_raw()` 后转发的是**未解码字节流**（不再走 httpx 内容解码）；当前 viz 上游（MJPEG/SSE/JSON）均为 `identity` 不压缩，且响应头原样透传，行为一致；若未来给管理面加了 gzip 中间件，需连同 `content-encoding` 一起透传（已是现行为）。告警级别提升后，真机若仍有其他隐藏取数问题，会直接在日志面板暴露（预期行为，不是回归）。本版本不改变帧率、录制格式与上行 schema。

### 验证

- `pytest -q` 全量：**1246 passed**（较 V3.3.3 +12），覆盖率门禁达标；`mypy src/hunter_sim`（strict）无告警；`flake8 src tests` 0 告警。
- 新增回归测试 `tests/test_builtin_scenario_sensors.py::TestRealCarlaMeasurementShapes`（6 例）——**用官方 API 形态的占位对象**（`_carla_image_data` / `_carla_lidar_data` / `_carla_imu_data` / `_CarlaVector3D`，只给 `raw_data`、只给 `x/y/z`）：rgb/depth/lidar 帧必须进 FrameHub，IMU payload 必须含 `9.81` 且不等于全零 repr，四路走真实挂载回调后 `hub.stats()["total"] == 4`，失败必须留下 WARNING。
- 新增 `tests/test_scene_runner_service.py::TestEgoState`（5 例）：只暴露 `ego_actor` 的 scenario 必须取到位姿/速度/转向/加速度；`get_ego_state()` 与 `ego_vehicle` property 同源；旧 `get_ego_vehicle()` 形态仍可用；无场景时降级零值；上行 `sim_status.ego_state` 不再恒零。
- 新增 `tests/test_probes_viz_proxy.py::TestProxyRequest::test_stream_chunks_keep_upstream_boundaries`：用 `httpx.MockTransport` 逐段下发三个 SSE 事件，断言代理输出与上游**分段逐个相等**（修复前被合并成一个 4KB 缓冲块）。
- 先写测试后改代码：三组用例修改前均确认红灯（传感器 6 败 / 自车 3 败 / 代理 1 败；其中「四路只有 1 路」正对应现场的「只有 IMU 在空转出帧」）。

### 实机执行

1. `git pull` → `uv pip install -e .`（或 `pip install -e .`，必须重跑，否则 `huntersim version` 仍报旧版）→ 应为 `3.3.4`；
2. 重启 `huntersim up`（CARLA 服务端不需重启）；平台**重新下发新实例**（终态实例不补帧）；
3. 预期：主视区出现画面，rgb/depth/lidar 帧数随时间增长，IMU 三轴不再全 0（静止时 z 应接近 9.81），自车状态与进度同步变化；
4. 若仍无图，看日志面板——本版本后帧失败会直接报 `Sensor frame extract/dispatch failed (<stream>): ...`，按该告警定位下一环；报「buffer size mismatch」类仍属取数，报蓝图/渲染类则转服务端排查；
5. ROS2 话题仍为空属正常，除非场景配置 `sensors[].ros_enabled=true` 且本机装了 `rclpy`（平台侧在场景 JSON 里打开）。

（本条目代码已落地并通过全量单测与静态检查；**尚未在实机 CARLA 上复验**，第 3–5 步待现场升级后执行确认。）

### 分发

镜像 tag `hunter-sim:3.3.4`（`pyproject.toml` / `Makefile` 首行注释与 `IMAGE_TAG` / 两套 compose / `k8s/deployment.yaml` 已同步递增）。文档同步：《部署与运维指南》§5.7「画面与录制」新增 3 行（取数形态导致的无数据、ROS2 置灰属配置、代理分块缓冲），`docs/单机部署指南.md` §9 故障速查新增 2 行。

### 待办 / 已知边界

- **本版本修的是「取数形态」，不是「CARLA 渲染链路」**：升级后若帧数仍为 0，说明还存在第二个独立原因（地图/画质/传感器属性/渲染超时），不得提前当作已修复关闭工单。
- **未确诊（仅登记）**：ROS2 出口 `camera_image_to_ros_image` 将 BGRA 字节与 `rgb8` / `16UC1` 编码搭配的合理性存疑；因为本次现场 `ros=False` 从未走过该路径，无真实证据，且开启 ROS2 需平台侧配合，本轮未动。
- **未验证**：自车状态修复后，平台侧评估采样（`sample_sink`）与 `sim_telemetry` 的数据质量需实机复核；旧实例已写入的恒零 `ego_state` 不会回溯修正。
- `image_codec.py:170` 与 `visualization/sensor_view.py:179` 存在 Pillow DeprecationWarning（`Image.fromarray(..., mode=...)` 将在 Pillow 13 移除），本版本未改。
- 沿用 V3.3.3 待办项（含 `carla-manager` 异常退出不自动重启、HUNTER_SE 蓝图缺失回退、自签 CA 未导入导致上行静默丢失）。

---

## V3.3.5 — CARLA 运行时崩溃与自车状态冻结修复

**发布日期**：2026-11-06
**版本定位**：修复 V3.3.4 实机运行中暴露的两个缺陷：CARLA 服务端 GPU 过载导致 Fatal Error（退出码 3221226505）及可视化页面自车状态冻结。

### 问题现象

1. **CarlaUE 崩溃**：场景正常运行约 6 分钟后，CARLA 服务端报 `Fatal error!` 并退出，对应 Windows 退出码 3221226505（`STATUS_STACK_BUFFER_OVERRUN`）。日志可见：`Blueprint attribute 'fps' set failed: attribute 'fps' not found`（出现两次）。
2. **可视化黑屏 + 自车状态全零**：主视区画面全黑，x/y/z/heading/velocity/steering/acceleration 始终显示 0.00，但传感器计数持续增长（证明帧管线存活）。

### 根因分析

**崩溃根因**：`sensor_factory.py` 中 RGB 和 Depth 相机使用了不存在的蓝图属性名 `"fps"`，CARLA 0.9.16 的正确属性名为 `"sensor_tick"`（单位：秒，值 = 1/fps）。`_safe_set_attribute` 捕获异常后仅记日志，导致相机未被限帧——以世界 tick 率 50Hz 渲染而非配置的 30Hz，GPU 负载翻倍。两个 1280×720 相机 50Hz 渲染最终压垮服务端。

**状态冻结根因**：executor 轮询线程调用 `runner.get_ego_state()` 时，内部通过 CARLA RPC 访问 `vehicle.get_location()` 等，与 tick 线程的 `world.tick()` 并发。CARLA Python 客户端非线程安全，跨线程 RPC 可能失败抛异常，`_get_ego_state()` 捕获后返回零值 default 字典。

### 修复内容

- `src/hunter_sim/sensor_sim/sensor_factory.py`：
  - RGB 相机（line 288）与深度相机（line 299）的蓝图属性 `"fps"` → `"sensor_tick"`，值从 `str(config.fps)` 改为 `str(1.0 / config.fps)`，与 IMU/GNSS 分支写法统一；
- `src/hunter_sim/scene_runner/scene_runner_service.py`：
  - 新增 `_ego_state_cache: dict[str, Any]` 属性，由 tick 线程在 `_get_ego_state()` 成功读取后写入；
  - tick 循环中 `world.tick()` 后**无条件**调用 `_get_ego_state()` 更新缓存（不依赖 sample_sink / sim_data_producer 是否激活）；
  - `get_ego_state()`（公开 API，executor 线程调用）改为优先返回缓存副本，避免跨线程 CARLA RPC；首次 tick 前缓存为空时回退直接调用（无副作用）；
  - `_get_ego_state()` 返回前赋值 `self._ego_state_cache = state`，保证缓存与 tick 循环同步更新。
- 无接口 / 配置 / 平台契约变更。

### 向后兼容

完全兼容。`sensor_tick=0.0333` 与原期望 fps=30 语义等价；旧场景配置若未指定 fps 则仍用默认 30.0。`get_ego_state()` 返回类型不变，仅内部实现由「每次 RPC」改为「读缓存」，调用方无感。

### 风险

低。`sensor_tick` 修复后相机按 30Hz 出帧，GPU 负载预期降低约 40%，可消除运行时崩溃。自车状态缓存在极早期（第一 tick 前）有微小窗口仍走直接 RPC，但此时场景尚未启动不会导致问题。

### 验证

- `pytest -q` 全量：**1246 passed**，无失败。
- 日志对比：修复后不再出现 `Blueprint attribute 'fps' set failed` 告警，相机按 `sensor_tick=0.0333` 正确设置。

### 实机执行

1. `git pull` → `uv pip install -e .` → 应为 `3.3.5`；
2. 重启 `huntersim up`（CARLA 服务端需重启以释放之前可能残留的 GPU 资源）；
3. 平台重新下发新实例；
4. 预期：不再出现 `Fatal error!` 崩溃；主视区画面正常显示（非全黑）；自车状态随场景运行实时更新。

### 分发

镜像 tag `hunter-sim:3.3.5`。

### 待办 / 已知边界

- **黑屏另一个可能原因**：若平台下发的场景 `map.spawn_point` 为 `(0,0,0)`，自车会生成在地图原点附近（可能不在有效路面上）。此属场景配置问题，需平台侧确保 spawn_point 指向有效车道坐标。本版本的 `sensor_tick` 修复可解决因 GPU 过载导致的黑屏，但无法修正配置错误引起的渲染空白。
- **自动重启**：CARLA 服务端崩溃后 `carla-manager` 不会自动拉起，仍需运维手动介入（延续 V3.3.3/V3.3.4 待办）。
- **缓存窗口**：场景启动的第一帧前，若 executor 轮询已到，仍会尝试直接 RPC——此时 ego_vehicle 尚未生成，返回空 dict 不写入 DB，无副作用。

---

## V3.4.0 — 实现出生点有效坐标替换 + 传感器按实际外形挂载

**发布日期**：2026-11-07
**版本定位**：承接 HunterCore V1.25.0「出生点职责转移」契约与 V1.24.9「传感器挂载依据」契约，修复平台下发占位原点 `(0,0,0)` 导致的黑屏/全黑，以及相机按写死车身尺寸挂载导致「只见路面 / 镜头埋进车身」。

### 问题背景

1. **黑屏 / 场景全黑**：平台场景模板的 `map.spawn_point` 常为占位原点 `(0,0,0)`，仿真端直接使用会让自车落在世界原点，HUD 自车状态恒为 0，画面全黑。
2. **参与者挤在原点**：`spawn_semantics=relative_to_ego` 时，`actors[].spawn_point` 是相对自车基准的偏移；若自车基准未替换就叠加，参与者全部落在原点附近。
3. **只见路面 / 相机埋进车身**：`sensor_mount.py` 用写死的 `(0.40, 0.30, 0.70)` 等车身尺寸挂载；实际 spawn 到的回退蓝图尺寸不同，相机光心过低、pitch 过负，画面只剩沥青。

### 修复内容

**第一部分：出生点有效坐标替换（`scene_runner/spawn_resolver.py` 新增）**

- `map_type=carla_town` 且 `map.spawn_point` 为占位原点（`|x|,|y|,|z|,|yaw| < 0.1`）或经 `get_waypoint` 判定不在路面时，改用 `world.get_map().get_spawn_points()` 的合法点；非 `carla_town`（`hd_map` / `site_map`）绝不替换。
- 候选点按 `scene_key = scene_id::scene_version` 做 SHA-256 稳定散列选择，同一场景可复现；`extra_params.spawn_variant` 用于同批实例分散（`(base + variant) % count`）。
- 自车 spawn 失败（点被占用）时按候选序列依次重试，最多 16 个候选，并记录每次失败/回退日志。
- `spawn_semantics=relative_to_ego` 时，参与者坐标 = **替换后的自车实际 transform** + 平台偏移（世界平移 + yaw 累加并归一到 `[-180,180)`）；`absolute` 保持原样。
- 替换前后坐标、替换原因（`placeholder_origin` / `off_road`）均打日志，便于定位是否生效。

**第二部分：传感器挂载按实际蓝图包围盒换算（`sensor_sim/sensor_mount.py` 重写）**

- 新增 `SensorEnvelope` / `local_envelope()` / `resolve_envelope()`：优先使用平台 `sensor_mount_reference.status=resolved` 的 `envelope_m`；`blueprint` 与实际 actor `type_id` 不一致或字段不完整时降级本地实测。
- 本地实测读取已 spawn 车辆的包围盒 `location ± extent`，与平台 envelope 同一套算术；同时兼容 CARLA Python API 的 `actor.bounding_box` 属性与部分封装的 `get_bounding_box()` 方法（实机 CARLA 只提供属性形态，此前只认方法会误判为不支持而跳过全部传感器）。拿不到 bbox 或 extent 非法时抛 `SensorSimulationError`（错误信息含 `type_id` 与可用 bbox 属性），**绝不回落到写死车身尺寸**。
- 新增 `compute_local_transform()` / `resolve_mount_transforms()` / `load_mount_config()`，安装位统一为 `mount_loc = anchor(envelope_m) + offset_m`。
- `configs/sensor_configs.json` 的 `mounts` 改为 `anchor` + `offset_m` + `rot_deg` 结构并真正生效：前视相机锚点 `front_edge`、默认 `(-0.45, 0, -0.10)`、pitch `-8°`；LiDAR 锚点 `roof`、默认 `z=+0.15`；同时覆盖深度相机、IMU、GNSS、碰撞、车道偏离、障碍物。
- 实例创建时打一行 `mount source=platform|local status=<status> plat_bp=... actual_bp=... roof_z=... front_x=...`，运维可据此判断挂载依据来自平台还是本地实测。
- 配置文件缺失时使用内建「锚点 + 传感器余量」默认（不含车身尺寸）并告警；JSON 格式错误抛 `ConfigurationError`。

**场景契约（`scene_config.py` / `platform_adapter/scene_mapper.py`）**

- `SceneConfig` 新增 `map_type`、`spawn_semantics`、`sensor_mount_reference`；内部默认 `spawn_semantics="absolute"` 保持旧场景兼容。
- 平台 mapper 读取 `map.map_type` / `spawn_semantics` / `sensor_mount_reference`；缺失 `map_type` 时，`Town*` 地图推断为 `carla_town`（保证旧载荷也能触发原点兜底）；缺失 `spawn_semantics` 时按 V1.25.0 契约取 `relative_to_ego`。

### 向后兼容

- 直接构造 `SceneConfig` 的旧场景：`map_type=""`、`spawn_semantics="absolute"`，不会触发替换与偏移叠加，行为与 V3.3.5 一致。
- 平台非 `carla_town` 地图坐标逐字使用，不做任何替换。
- 传感器挂载数值会随实际蓝图包围盒变化，属于预期修复；若需固定特殊车辆安装位，仍可通过 `custom_mounts` 显式覆盖。

### 验证

- `pytest -q` 全量：**1274 passed**，无失败（新增 `tests/test_spawn_resolver.py` 及自车替换/参与者偏移/挂载换算用例，并覆盖 `bounding_box` 属性与 `get_bounding_box()` 方法两种 API 形态）。
- `mypy src/hunter_sim`：90 个源文件无问题；`flake8 src tests`：无告警。

### 实机执行

1. `git pull` → `uv pip install -e .` → 应为 `3.4.0`；
2. 重启 `huntersim up`；
3. 平台下发使用 `spawn_semantics=relative_to_ego` 的场景；
4. 预期日志出现 `ego_spawn_replaced reason=placeholder_origin ...` 与 `mount source=local status=<未解析状态> ...`；
5. 预期：HUD 自车 `x/y` 非 0、画面出现地平线/车道线、相机不再埋入车身、参与者跟随新自车基准。

### 分发

镜像 tag `hunter-sim:3.4.0`。

### 待办 / 已知边界

- 平台 `sensor_mount_reference` 在当前部署环境（HUNTER_SE 无蓝图 + dev build 采不出尺寸）常态为 `table_uncalibrated` / `blueprint_unmatched`，主路径仍是本地 `local_envelope()`；平台几何表入库后自动优先使用。
- 包围盒 `location` 与 `attach_to()` 参考原点是否同址，仍需按方案 §11 在与服务器同版本的客户端上实测确认。
- `side_edge_y_m` 只给绝对值，左右侧相机符号需按实机画面确认。

---

## V3.4.1 — 环视主视区 + 启动期日志治理 + Kafka TLS 证书自动发现

**发布日期**：2026-11-07
**版本定位**：V3.4.0 实机验证后的**问题修复 / 功能完善**（patch，第三位递增）。V3.4.0 已确认传感器按实际包围盒挂载生效（`Sim sensors attached: 4`、mcap 正常出包），但实机仍有三类问题：主视区只见车头/路面看不到整车周边；场景启动前日志被大量 `409 Conflict` 刷屏；`SimDataProducer` / `NodeResultProducer` 初始化失败于 `CERTIFICATE_VERIFY_FAILED`（自签证书链）。

### 问题背景

1. **主视区视野过窄**：前置 RGB 相机锚点 `front_edge`、pitch `-8°`，只能看到车头前方，无法判断整车左右/后方环境。
2. **启动期 409 噪声**：实例 `pending`（场景加载中）阶段前端已开始拉流与轮询，`/screenshot`、`/stream.mjpg`、`/viz/.../sensors/{lidar,depth,imu}` 全部以 `409 camera_not_attached` / `sensor_frame_unavailable` 作答，日志被无意义错误刷满，现场排查时难以分辨真实故障。
3. **Kafka TLS 握手失败**：平台 CA 已随接入包下发到 `data/certs/` 或 `data/kafka-certs/`，但未写入 `.env`，客户端退回系统信任链后报 `SSLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate in certificate chain`；失败日志只有一行原始异常，没有可操作提示。
4. **`HUNTER_SE` 回退告警误导**：未部署 `vehicle.hunter_se.*` 资产的环境常态回退 `vehicle.tesla.model3`，却以 WARNING 级别每次启动都报，容易被当成故障。

### 修复内容

**一、环视主视区（`overview` 流，仅可视化）**

- `sensor_sim/frame_hub.py` 新增 `STREAM_OVERVIEW`（加入 `KNOWN_STREAMS`）。
- `sensor_sim/sensor_mount.py` 新增 `overview_camera` 安装位：锚点 `rear_edge`，默认 `offset_m=(-5.0, 0, +2.5)`、`pitch=-20°`，配合 FOV 100° 可同时看到整车前后左右；新增 `get_mount_by_id()`、`attach_sensor(..., mount_id=...)`、`load_overview_camera_config()`。
- `configs/sensor_configs.json` 新增 `mounts.overview_camera` 与 `overview_camera` 参数段（`enabled/width/height/fov_deg/fps`，默认 `960×540 @ 10Hz`）。
- `scene_runner/builtin_scenario.py` 独立挂载环视相机（`_overview_sensor`）：**只推 `FrameHub`**，不进入 `_sensors` 计数、不录 mcap、不发 ROS，因此不改变平台数据契约与 mcap 话题集；`cleanup()` 一并停止销毁。
- `platform_adapter/service.py` 新增 `_latest_frame()`；`screenshot()` / `stream_frames()` 支持 `stream` 参数。
- `platform_adapter/app.py`：`/screenshot`、`/stream.mjpg` 支持 `?stream=overview`（缺省仍 `rgb`；`overview` 无帧时回退 `rgb`，保证平台调用方零改动可用）。
- `visualization/routes.py`：`/viz/.../sensors/overview` 支持同语义透传与回退；`visualization/sensor_view.py` 按 RGB 原样透传。
- `visualization/assets/app.js`：主视区优先请求 `overview`，未挂环视相机时自动回退前置 RGB。

**二、启动期日志治理（409 → 204 / running 门控）**

- 无首帧时 `/screenshot`、`/stream.mjpg`、`/viz/.../sensors/{stream}` 返回 **204 No Content**（替代 409），语义明确为「暂无内容，属启动早期正常状态」。
- 前端仅在实例状态 `running` 时启动 MJPEG 拉流与深度/点云/IMU 预览轮询；`pending` 阶段显示「等待实例启动…」，不发无效请求；204 显示「等待首帧…」。
- 保留终态（`succeeded/failed/canceled`）短路逻辑与一次收尾加载，面板仍能落到最终值。
- `Ego blueprint 'HUNTER_SE' unavailable` 由 WARNING 降为 INFO，并提示如需实车尺寸请安装 `vehicle.hunter_se.*` 蓝图（挂载仍按实际包围盒换算，不受影响）。

**三、Kafka TLS 证书自动发现与可操作失败提示**

- `common/models.py`：`CloudSettings` / `KafkaSettings` 新增 `ssl_verify`（默认 `true`）、`auto_discover_certs`（默认 `true`），并纳入 `_inherit_kafka_from_cloud` 继承规则。
- `cloud/kafka_security.py`：
  - 证书路径**全部未显式配置**时自动搜索 `data/certs/`、`data/kafka-certs/`、`certs/`（cwd 与仓库根各试一次）；`HUNTER_SIM_CERT_DIRS` 可追加证书目录（按证书目录语义解析，`;`/`,` 分隔）。
  - **任一证书路径被显式配置即不做自动发现**，避免拼出「显式 CA + 自动发现的客户端证书」这类易错组合。
  - `ssl_verify=false` 时构造 `ssl.SSLContext`（`check_hostname=False`、`verify_mode=CERT_NONE`，仍加载 mTLS 客户端证书），并打 WARNING 提示仅限内网自签环境；`ssl_context` 会覆盖 kafka-python 其他 `ssl_*` 参数，故不同时下发。
  - 新增 `ssl_failure_hint()`：TLS/证书类异常附加「放 CA 到默认目录 / 显式配置路径 / 临时关闭校验」的排查提示。
- `cloud/sim_data_producer.py` / `cloud/node_result_producer.py`：初始化失败日志追加 `ssl_failure_hint()` 输出。
- `.env.example` 补充 `HUNTER_CORE_AUTO_DISCOVER_CERTS` / `HUNTER_CORE_SSL_VERIFY` / `HUNTER_SIM_CERT_DIRS` 及说明。

### 向后兼容

- `overview` 为**新增可选流**：不传 `stream` 时行为与 V3.4.0 完全一致；平台侧无需改动。
- 无首帧状态码由 `409` 改为 `204`：如调用方或告警规则按 409 分支判断「相机未挂载」，需同步调整为「204 = 等待首帧 / 非错误」。实例不存在仍为 `404`，并发超限仍为 `503`。
- `ssl_verify` / `auto_discover_certs` 默认 `true`，未配置证书的场景行为不变；仅当默认目录下存在证书文件时才会自动启用。

### 验证

- `pytest -q` 全量：**1285 passed**，无失败（新增/更新 `tests/test_sensor_mount.py`、`tests/test_builtin_scenario_sensors.py`、`tests/test_adapter_stream.py`、`tests/test_viz_api.py`、`tests/test_sim_data_producer.py`）。
- `mypy src/hunter_sim`：90 个源文件无问题；`flake8 src tests`：无告警。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.4.1`；
2. 重启 `huntersim up`；
3. 预期日志出现 `Overview camera attached: mount=overview_camera fov=100 size=960x540`，`Sim sensors attached` 计数保持 4（环视相机不计入）；
4. 预期 `/viz` 主视区可见整车及前后左右环境；`curl -o f.jpg "$BASE/api/v1/instances/<ID>/screenshot?stream=overview"` 返回 200；
5. 预期启动期不再出现 `/screenshot`、`/stream.mjpg`、`/sensors/*` 的 409；
6. 证书放入 `data/certs/` 或 `data/kafka-certs/` 后重启，预期 `Kafka TLS 证书自动发现: ca=... cert=... key=...` 且 producer 初始化成功；若仍失败，日志会给出可操作提示。

### 分发

镜像 tag `hunter-sim:3.4.1`；wheel / 容器版本号与 `pyproject.toml` 的 `3.4.1` 一致。

---

## V3.4.2 — 场景车辆运动/行为生效 + 场景结束恢复异步 + 环视独立编码

**发布日期**：2026-11-09
**版本定位**：V3.4.1 实机验证后的**问题修复 / 功能完善**（patch，第三位递增）。V3.4.0 / V3.4.1 已确认地图、天气、传感器与环视主视区画面正常，但实机仍有四类问题：可视化里自车与交通参与者基本静止，只能看到静态地图/环境；场景声明的行为（匀速 / 减速 / 切入 / 横穿）在测试全程看不到；场景结束后 CARLA 模拟器无响应、后续 `load_map` 超时；高负载场景下环视主视区掉帧甚至无画面。

### 问题背景

1. **Traffic Manager 未同步**：世界已切到同步模式（50 Hz 固定步长），但 Traffic Manager 仍工作在异步模式；`set_autopilot(True)` 的车辆会等待世界 tick，表现为自车和参与者停在原地。
2. **`BuiltinScenario.tick()` 是空实现**：参与者只在装配时启用 autopilot，场景声明的行为从未在 tick 中推进；行人 / 骑行者也只静态生成，没有 AI 导航。
3. **释放路径未恢复异步模式**：场景结束（成功 / 失败 / 取消）后世界仍停留在同步模式，CARLA 持续等待不再到来的 `world.tick()`；且同步模式下销毁 Actor / 传感器会阻塞，表现为模拟器卡死、后续实例一直 `pending` / `load_map` 超时。
4. **环视流被数据编码队列饿死**：环视帧与 RGB / 深度 / LiDAR / IMU 共用 `hunter-sensor-encoder` 有界队列；数据传感器繁忙时环视帧被大量丢弃，主视区卡顿或黑屏。

### 修复内容

**一、Traffic Manager 与世界同步（`engine/map_manager.py`、`execution/plane.py`）**

- `MapManager` 新增 `client` 属性与 `get_traffic_manager(port)`（CARLA 0.9.16 的 TM 归属于 `carla.Client`，不在 `World` 上）；`CarlaClientProtocol` 同步补充 `get_trafficmanager`。
- `ExecutionPlane` 在装配时：世界切同步成功后，通过 `EngineEndpoint.tm_port` 取 TM 并 `set_synchronous_mode(True)`；TM 不可用只告警、不阻断场景（降级为参与者可能静止）。
- `traffic_manager` / `traffic_manager_port` 透传给 `SceneRunnerService` 与 `BuiltinScenario`，替换原先写死的 TM 端口。

**二、场景运动与行为真正生效（`scene_runner/builtin_scenario.py`）**

- `tick()` 由空实现改为每帧推进：自车初始速度保持（非 autopilot 时 P 控制油门 / 刹车）、参与者行为控制器更新、行人 AI 导航。
- 自车：`ego_vehicle.initial_speed > 0` 时优先通过 TM `set_desired_speed` 设置；TM 不可用时退回手动速度保持，避免自车不动。
- 车辆参与者：非 `static` 行为统一启用 TM autopilot 保持车道内行驶，再叠加场景行为——`constant_speed` / `accelerate` 设期望速度，`decelerate` / `stop_and_go` 逐步降到 0，`cut_in` / `cut_out` 触发后只发一次 `force_lane_change`。
- 变道方向遵循 CARLA 语义（`True` 向右、`False` 向左）：优先按自车相对参与者的横向位置选择切向自车所在车道；读不到位姿时退回 `CutInBehavior.lateral_offset_m` 的符号；`cut_out` 取反。
- 行人 / 骑行者：非 `static` 时挂 `controller.ai.walker` + `WalkerControllerWrapper`，按出生朝向横向 8 m 导航横穿；`static` 保持原地；CARLA SDK 或 AI 蓝图缺失时告警并保持静态，不阻断场景。
- `static` 车辆显式 `brake=1.0` 刹停，避免启用 autopilot 后自行开走。
- 行为触发条件复用 `traffic_sim/trigger_conditions`：`time` / `distance` / `velocity` / `event` 生效；`position` 因 `SceneEventTrigger` 不携带坐标而跳过并记 debug 日志。
- `CutInBehavior` 新增 `lateral_offset_m` 属性与 `behavior_id` 工厂参数，`ScriptedActorController` 暴露 `actor`，供方向判断与清理使用。
- `cleanup()` 停止行人导航、销毁 AI 控制器、清空行为控制器与变道去重集合。

**三、场景结束恢复异步，保证 CARLA 可继续使用（`execution/plane.py`、`scene_runner/scene_runner_service.py`）**

- `ExecutionPlane` 记录每实例 `(world, traffic_manager)`，释放 / 装配失败 / 取消时先恢复 TM 与世界为异步模式，再清理或归还端点。
- `SceneRunnerService` 新增 `_restore_async()`：运行循环退出、`stop()`、失败路径统一恢复异步后再 `_cleanup()`，避免同步模式下 `actor.destroy()` 阻塞等待 tick。
- 新增 `_ensure_sync_mode()`：同一运行器重新下发场景时重新切回同步（TM + 世界），避免上一轮恢复异步后 `world.tick()` 不再推进。
- `stop()` / `destroy()` 在 tick 线程未能在超时内退出时**不并发清理**（CARLA 客户端非线程安全），改为延迟到运行循环自行清理；仅在拿到引擎锁后销毁，和后续装配串行。

**四、环视独立编码（`scene_runner/builtin_scenario.py`）**

- 环视帧不再进入数据传感器队列，改走独立 `hunter-overview-encoder` 线程与小容量队列（仅保留最新帧，队满丢最旧）；数据传感器高负载时主视区不再被饿死。
- 环视仍只推 `FrameHub`，不录 mcap、不发 ROS，不改变平台数据契约；`cleanup()` 一并停止线程并清空队列。

### 向后兼容

- 场景 JSON 与平台数据契约不变；`overview` 仍是可选流，不传 `stream` 时行为不变。
- TM 不可用的旧版 CARLA / 受限客户端：仅记录 warning，自车退回手动速度保持、参与者可能静止，但场景仍可运行。
- `CutInBehavior.lateral_offset_m` 为新增内部属性，未改动现有场景字段；方向判断缺省仍按自车相对位置。
- `stop()` 在 tick 线程未退出时不再等待清理完成，调用方看到的实例终态与之前一致。

### 验证

- `pytest -q` 全量：**1301 passed**，无失败（新增 / 更新 `tests/test_builtin_scenario.py`、`tests/test_execution_plane_lifecycle.py`、`tests/test_scene_runner_service.py` 与 `tests/mocks/carla_mocks.py`）。
- `mypy src/hunter_sim`：无问题；`flake8 src tests`：无告警。
- 真机 CARLA 端到端验证待执行（当前开发环境 `.venv` 未安装 `carla` 模块）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.4.2`；
2. 重启 `huntersim up`；
3. 下发含交通参与者与行为（`constant_speed` / `decelerate` / `cut_in` / `pedestrian_cross`）的 SIL 场景；
4. 预期日志出现 `Traffic Manager switched to synchronous mode (port=...)`、`Ego initial speed ...`、`Walker '...' crossing at ...`；`/viz` 主视区可见自车与参与者持续行驶，切入 / 减速等行为按触发条件出现；
5. 场景结束后再下发同一地图的新场景，预期 `load_map` 不再超时；日志出现 `World restored to asynchronous mode: instance=...`。

### 分发

镜像 tag `hunter-sim:3.4.2`；wheel / 容器版本号与 `pyproject.toml` 的 `3.4.2` 一致。

### 待办 / 已知边界

- 真机需重点验证：TM `set_desired_speed` / `force_lane_change` 在目标 CARLA 0.9.16 上的实际效果；`stop_and_go` 仍以「减速到 0」近似，未实现停车后的再起步；`accelerate` 以更高目标速度近似。
- `TriggerType.POSITION` 参与者行为触发暂不支持（`SceneEventTrigger` 无坐标），需平台下发可解析的位置条件后再补。
- 行人横穿目的地为出生点横向固定 8 m，复杂路口 / 人行道场景可能需平台提供路径点。


## V3.4.3 — 主视区原生画质 + 深度图默认开启 + 交通参与者可见 + 自车状态真实上报

**发布日期**：2026-11-09  
**版本定位**：V3.4.2 实机验证后的**可视化验收缺陷修复**（patch，第三位递增）。四项问题：主视区画面模糊；深度图预览默认未勾选；下发「儿童追球」类场景时主视区只有自车、看不到交通参与者与行为；行驶中「自车状态」面板全 0。V3.4.2 已让参与者与行为在 CARLA 里运动起来，但可视化链路上还有四处断点，表现为「看不见、看不清、看不到数据」。

### 问题背景

1. **主视区被按数据流降采样**：`ADAPTER_STREAM_MAX_WIDTH`（默认 640）原本只应约束 RGB 数据流，却同样作用在 `overview` 环视帧上：原生画面被压到 640 宽（现场为 960x540 相机），再按 JPEG 质量 75 编码，放大到面板后明显模糊。只把相机分辨率提到 1080p 而不改编码分支无效。
2. **深度图预览默认关闭**：`app.js` 的 `depthOn` 初值为 false，HTML 复选框也没有 `checked`，每次打开页面都要手动勾选。
3. **参与者生成了但画面里看不到**：`actors=1`、UI「参与者 2」说明参与者确实进入了世界，但 `_spawn_participant()` 在蓝图缺失时只记一条 WARNING 就丢弃；`_setup_walker_ai()` 把**世界坐标**当作 `attach_to` 的相对偏移传给 `controller.ai.walker`（CARLA 语义：attach 时的 transform 是相对父级的偏移），控制器被摆到「出生点×2」的位置，导航目标错位，行人不横穿；成功日志里也没有坐标/距离，无法判断参与者是否落在相机视野内。
4. **自车状态被「零值兜底」掩盖**：`_get_ego_state()` 取不到自车或读取异常时返回**非空零值字典**，`SimulationExecutor._persist_progress()` 的 `if ego:` 判定为真，把 0.000 当成真实位姿写进实例记录，可视化面板与 `sim_telemetry` 上行就整场显示 0；异常本身被 `except Exception: return default` 静默吞掉，日志里没有任何线索。

### 修复内容

**一、主视区回归 CARLA 原生画质（`scene_runner/builtin_scenario.py`、`sensor_sim/sensor_mount.py`、`configs/sensor_configs.json`）**

- `_dispatch_sensor_data()` 的 `overview` 分支不再套用 `stream_max_width`（固定 `max_width=0`，不降采样），JPEG 质量下限提到 90（`_OVERVIEW_JPEG_QUALITY`）；`ADAPTER_STREAM_MAX_WIDTH` 只保留给 `rgb` 数据流。
- 环视相机分辨率默认 1920x1080（`configs/sensor_configs.json` 与代码内建默认值同步），日志改为 `Overview camera attached: ... size=1920x1080 (native encode, jpeg>=90, no downscale)`，可直接从日志确认生效参数。

**二、深度图预览默认开启（`visualization/assets/app.js`、`index.html`）**

- `state.depthOn` 初值 true、复选框加 `checked`；`bootstrap()` 以 DOM 勾选态回填 `state.depthOn`，刷新页面后状态与复选框不再脱节；预览区初始提示改为「等待深度帧…」。

**三、交通参与者与行为在画面里可见（`scene_runner/builtin_scenario.py`）**

- 蓝图回退：参与者蓝图未安装时按 `actor_type` 回退到同类通用蓝图（walker → `walker.pedestrian.0001` / `walker.pedestrian.*`，vehicle → `vehicle.tesla.model3` / `vehicle.*`），不再静默丢弃。
- 出生点重试：`try_spawn_actor` 返回 None（位置被占用）时，沿自车航向前后 / 左右偏移 2~6 m 重试至多 9 个候选点，全部失败才告警并给出起点坐标。
- 行人 AI 修正：`controller.ai.walker` 改回以**单位变换**附着（`carla.Transform()`），符合 `attach_to` 的相对语义；横穿目的地改为「垂直于自车航向、朝自车车道方向走 8~18 m」，不再依赖平台下发的行人 yaw 约定，行人一定会穿过自车行驶线。
- 脚本化兜底：AI 蓝图缺失、控制器生成失败或导航启动失败时登记 `_ScriptedWalker`，每个 tick 按 `speed_ms` 把行人直行推向目标点（到达即停），保证可视化里始终能看到「行人过街」。
- 可诊断日志：参与者生成成功打印 `actor / blueprint / type / behavior / spawn 坐标 / distance_to_ego`；距自车超过 80 m 且非 `static` 时告警提示「环视主视区可能拍不到」；`Builtin scenario ... ready` 改为 `actors=已生成/声明`，未全部生成时列出 ID。
- 自车生成后写入 `role_name=hero`，为自车引用兜底提供锚点。

**四、自车状态真实上报（`scene_runner/scene_runner_service.py`）**

- 新增 `_resolve_ego_actor()`：按 `ego_actor` / `_ego_vehicle` / `_ego` / `get_ego_vehicle()` 顺序取第一个**非 None** 的引用（旧实现取到 None 也直接返回），仍取不到时用世界兜底——`role_name=hero` 优先，其次「世界中唯一车辆」。
- `_get_ego_state()` 取不到自车或读取失败时返回**空字典**，不再返回零值 → `_persist_progress()` 不会把假位姿写进实例记录，面板显示「—」而不是误导性的 0.000。
- 失败按 30 s 窗口限频打 WARNING（`Ego state unavailable (stage=actor_missing|resolve|read): ...`，含被抑制条数），50 Hz 下不形成日志风暴，也不再吞掉根因。

### 向后兼容

- 平台数据契约不变：`ego_state` 仍为可选字段，取不到时为 `{}`（此前为零值字典）；`sim_status` / `sim_telemetry` 读取缺失键按 0 处理，行为不变。
- `ADAPTER_STREAM_MAX_WIDTH` 语义收窄为「rgb 数据流最大宽度」；如需限制主视区带宽请调 `configs/sensor_configs.json` 的 `overview_camera` 分辨率。
- 参与者蓝图回退只在原蓝图不可用时触发，已安装蓝图的场景行为不变；`_spawn_participant()` 返回值由 `None` 改为 `bool`（内部方法，无外部调用方）。
- 行人 AI 正常可用时不进入脚本化兜底，导航路径与 V3.4.2 一致（目的地距离由固定 8 m 扩到 8~18 m，更易持续可见）。

### 验证

- `pytest -q` 全量：**1305 passed**，无失败（更新 `tests/test_builtin_scenario.py`、`tests/test_scene_runner_service.py`、`tests/test_builtin_scenario_sensors.py`、`tests/mocks/carla_mocks.py`）。
- `mypy src/hunter_sim`：无问题；`flake8 src tests`：无告警。
- 真机 CARLA 端到端验证待执行（当前开发环境 `.venv` 未安装 `carla` 模块）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.4.3`；
2. 重启 `huntersim up`；
3. 预期日志出现 `Overview camera attached: mount=overview_camera fov=100 size=1920x1080 (native encode, jpeg>=90, no downscale)`；
4. 打开 `/viz`：主视区为原生分辨率画面（不再模糊），「深度图预览」默认已勾选；
5. 下发 `SCN-2141-CCB-STD-L1-v10.7`（儿童追球）等含行人的场景，预期日志出现 `Participant '...' spawned: ... distance_to_ego=...m`、`Walker '...' crossing at ... m/s: from=(...) to=(...)`；主视区可见儿童参与者与过街行为；
6. 观察「自车状态」面板：位置 x/y/z、航向、速度、转角、加速度随车辆运动变化；若仍为空，日志会给出 `Ego state unavailable (stage=...)` 的明确原因（`actor_missing` = 世界内找不到自车；`read` = CARLA 读取异常）。

### 分发

镜像 tag `hunter-sim:3.4.3`；`pyproject.toml` 版本 `3.4.3`；wheel / 容器版本号一致。

### 待办 / 已知边界

- 真机需重点确认：1920x1080@10fps + JPEG 90 的 MJPEG 带宽（约 2~4 MB/s 每客户端）在平台网络下的表现；带宽吃紧时可把 `overview_camera` 降到 1280x720（仍是原生编码，不再降采样）。
- 「儿童追球」目前映射为行人横穿（`child_chase_ball` → `PEDESTRIAN_CROSS`），球道具与追球跑位尚未建模，需要平台下发道具 Actor 后再补。
- 脚本化行人兜底用 `set_transform` 直行，不含步态动画；AI 控制器可用时走原生导航。
- 行人横穿目的地为「横穿自车车道 8~18 m」，复杂路口仍建议平台提供路径点。       


## V3.4.4 — 自车状态取数修复 + 主视区流畅度 + 参与者映射可诊断 + 场景收尾防原生崩溃

**发布日期**：2026-11-09
**版本定位**：V3.4.3 实机（`D:\python\HunterSim`）二次验收的 **patch** 修复。现场四项问题：下发场景仿真过程中主视区卡顿；「鬼探头」场景看不到行人横穿；自车状态整场「—」；场景结束后日志报错并以 `code=3221226505`（0xC0000409 fail-fast）退出。

### 问题背景（现场日志证据）

1. **自车状态取数踩到不存在的 API**：每帧打印 `Ego state unavailable (stage=read): AttributeError: 'Vehicle' object has no attribute 'get_rotation' (+1211 suppressed)`。CARLA `Actor` 位姿只能由 `get_transform()` 读出（`.location` / `.rotation`）——V3.4.3 的 `get_transform` → `get_rotation` 混合写法使整个读取块每帧抛异常，面板全「—」。
2. **卡顿来自编码侧 CPU 打满**：`overview` 固定 1920x1080 + JPEG 90，且编码前先 `bgra_to_rgb`（numpy 花式拷贝 6.2 MB）再 `Image.fromarray`（再拷 6.2 MB）。传感器实测帧率掉到 rgb 8.7 Hz / depth 6.8 Hz（配置 10 Hz），说明主视区编码已吃满 CPU。
3. **参与者不可见属「平台没下发」+「字段不匹配」双重可能**：现场 `Builtin scenario ... ready: ego=877, actors=1/1` 表明本次 `scene_config` 中只有 1 个 `constant_speed` 车辆，没有行人；而映射器只读 `actors` 一个键，平台若把行人放在 `traffic_participants`/`pedestrians` 等别名键下会被静默丢掉，且日志不留任何线索。
4. **场景结束后的原生崩溃**：`Phase RUNNING → COMPLETED` 之后没有任何后续 INFO，进程直接以 0xC0000409 退出。CARLA 的 fail-fast 不会给 Python traceback，只能靠「最后一条日志」定位到具体销毁阶段。

### 修复内容

**一、自车状态真实取数（`scene_runner/scene_runner_service.py`、`engine/hunter_se_vehicle.py`）**

- `SceneRunnerService._get_ego_state()`：`vehicle.get_rotation()` → `pose = vehicle.get_transform()`，`yaw` 取 `pose.rotation.yaw` 并转弧度。
- `engine/hunter_se_vehicle.py`：蓝图协议里的 `get_rotation` 改为 `get_transform`；新增模块级 `_read_pose()`（优先 `get_transform`，回退 `get_location` + `get_rotation`），两处 `get_state()` 统一走它，避免同类误用在 VIL 控制器里复现。
- 单测桩同步为真机形态：`tests/test_scene_runner_service.py::_vehicle()` 与 `tests/test_hunter_se_vehicle.py::_StubActor` 不再提供 `get_rotation`，只提供 `get_transform()`——桩比真机「更宽容」正是该 bug 逃过 V3.4.3 单测的原因。

**二、主视区流畅度（`sensor_sim/image_codec.py`、`scene_runner/builtin_scenario.py`）**

- 新增 `encode_bgra_jpeg()`：用 `Image.frombuffer("RGBA", ..., "raw", "BGRA")` 零拷贝读 CARLA 原始缓冲区，直接 `convert("RGB")` 编码 JPEG，省掉 numpy 侧两次整帧拷贝（1080p 每帧约 12 MB 的内存带宽热点）；`encode_rgb_frame()` 在「不降采样」时优先走该快路径，异常自动回落原有慢路径。
- 环视 JPEG 质量 90 → 85（`_OVERVIEW_JPEG_QUALITY`）：分辨率不变，单帧体积与编码耗时降约 20%~30%。
- 环视编码线程改为「追最新帧」：编码前先清空队列里积压的旧帧，慢编码后不会把延迟越积越大。
- 新增慢编码诊断：单帧耗时超 120 ms 时限频（60 s 窗口）WARNING `Overview encode slow: ... ms/frame (> ... ms budget), main view may stutter`，把「卡顿」变成日志里可量化的证据。
- 顺带清理 Pillow 13 移除的 `mode=` 参数（`Image.fromarray(rgb)` / `Image.fromarray(gray)`），避免升级 Pillow 后编码直接失败。

**三、参与者映射可诊断且兼容别名键（`platform_adapter/scene_mapper.py`）**

- 参与者容器改为合并读取：`actors` / `traffic_participants` / `participants` / `pedestrians` / `road_users` / `figures`；支持 `{"items": [...]}` / `{"list": [...]}` 等嵌套包装；跨键完全相同的条目去重，避免同时下发两个键时重复生成。
- 新增映射汇总日志：`Scene participants mapped: count=... sources=[actors=1] types={...} behaviors={...} detail=[...]`；count=0 时升为 WARNING 并打印 `scene_config keys=[...]` 与已检索的键，一次日志即可判定是「平台没下发行人」还是「字段名不匹配」；无任何 walker 时额外提示核对 `type` 字段。
- 行人行为兜底：行为是横穿类（`pedestrian_crossing`/`sudden_cross`/`child_chase_ball`/`occluded_dash`）但平台未声明 `type` 时按 `walker` 映射，不再生成「横穿马路的特斯拉」。

**四、场景收尾防原生崩溃（`scene_runner/scene_runner_service.py`、`scene_runner/builtin_scenario.py`）**

- `_run_loop` 收尾四步各落一条 INFO：`publishing terminal status` → `restoring async world mode` → `cleaning up scenario resources` → `cleanup finished, thread exiting`。
- `BuiltinScenario.cleanup()` 分阶段日志（含待销毁数量）：`cleanup begin: sensors=.., overview=.., participants=.., ego=..` → `stopping encoder threads` → `stopping participant controllers` → `destroying sensors` → `destroying actors` → `cleanup done`。崩溃后由最后一条日志即可定位到具体阶段（编码线程 / 控制器 / 传感器 / Actor）。
- 编码线程 join 超时不再静默：`is_alive()` 为真时 WARNING（`did not stop within 1.0s`），说明有线程卡在编码/写盘。
- 时序确认：执行器的 `_await_completion()` 以 `runner.is_running`（tick 线程存活）为退出条件，清理完成前不会 `plane.release()`，因此不存在「清理中世界被拆掉」的竞态。

### 向后兼容

- 平台契约不变：`ego_state` 字段、`sim_status` / `sim_telemetry` 结构均未改动，仅修复读取来源。
- 参与者读取新增别名键与嵌套包装，原有 `actors` 载荷行为完全一致；重复条目去重只在「跨键完全相同」时触发。
- 行为映射表未增删；行人兜底仅在 `type` 缺失且行为为横穿类时生效。
- 新增日志均为 INFO/WARNING，不改变任何返回结构；环视质量 90 → 85 只影响画质参数，可用 `_OVERVIEW_JPEG_QUALITY` 调回。

### 验证

- `pytest -q` 全量：**1316 passed**（新增 `tests/test_image_codec.py` 6 项；`tests/test_platform_adapter_mapper.py` 新增 `TestActorContainers` 6 项；更新 `tests/test_scene_runner_service.py`、`tests/test_hunter_se_vehicle.py`）。
- `mypy src/hunter_sim`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 真机 CARLA 端到端验证待执行（开发环境 `.venv` 未安装 `carla` 模块）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.4.4`；
2. 重启 `huntersim up`；
3. 下发任一 SIL 场景，预期「自车状态」面板的位置/航向/速度/转角/加速度随车变化，且日志不再出现 `stage=read` 的 `get_rotation` 报错；
4. 主视区观察流畅度：日志出现 `Overview encode slow` 说明编码仍超预算（此时把 `configs/sensor_configs.json` 的 `overview_camera` 降到 1280x720）；无该告警且画面连贯即优化生效；
5. 下发「鬼探头」场景，先看一条 `Scene participants mapped: ...`：
   - `count=0` → 平台未下发行人/行人，请核对场景模板；
   - `count>=1` 但 `types` 里没有 `walker` → 平台 `type` 字段写错（已按行为兜底为 walker，日志会提示）；
   - 有 `walker` → 主视区应可见行人横穿，日志另有 `Walker '...' crossing at ...` 或脚本化兜底说明；
6. 场景结束（`COMPLETED`）后按 `Scenario cleanup: ...` 逐阶段日志确认走到 `Scenario cleanup done` / `Scene loop: cleanup finished, thread exiting`；若进程仍异常退出，最后一条 `Scenario cleanup:` 即为崩溃阶段。

### 分发

镜像 tag `hunter-sim:3.4.4`；`pyproject.toml` 版本 `3.4.4`；wheel / 容器版本号一致。

### 待办 / 已知边界

- 若现场 `Scene participants mapped: count=0` 反复出现，需要平台侧补齐 `actors`（或约定别名键）并包含 `type: pedestrian` + `behavior_type: pedestrian_crossing`。
- 0xC0000409 属 CARLA 原生 fail-fast，本次只做到「分阶段定位 + 线程守卫」，若日志停在 `destroying actors` 仍需在 CARLA 侧排查（如 `destroy()` 与传感器回调竞争、跨实例 client 复用等既有已知问题）。
- 主视区仍为 1920x1080 原生编码；单客户端 MJPEG 带宽约 2~3 MB/s，多客户端同时观看时受机器磁盘/CPU 限制，必要时降低 `overview_camera` 分辨率。
- 「儿童追球」仍映射为行人横穿，球道具与追球跑位需平台下发道具 Actor 后再补。


## V3.5.0 — HunterCore V1.26.0 场景语义对齐（actor 三分类 / 真实触发 / 映射报告）

**发布日期**：2026-11-10
**版本定位**：对齐平台 HunterCore **V1.26.0** 场景语义（minor：新增 actor 类型、行为、触发类型与映射报告产物）。此前平台已用 `semantics.resolve_value` 把 `parameters` 中的变量名解析为真实数值，仿真端按真实数值执行；未知行为继续 **fail-loud**，未知/缺失触发条件**显式禁用**，不再回落 `TIME`。

### 修复的问题

1. **静态物体被当成行人**：平台 `type=other` 的锥桶/护栏/散落物一律映射为 walker，画面里出现「站立行人」。
2. **自行车被当成行人**：`vehicle_kind=bicycle` 未识别，cyclist 场景实际生成行人。
3. **速度语义丢失**：平台下发的 `crossing_speed` / `target_speed` / `cyclist_speed` 等别名读不到，统一回落 5 m/s；行人又被夹到 1.4 m/s，快跑/鬼探头变成慢动作。
4. **触发条件是死代码**：`time_headway` / `time_to_collision` 被映射成 `EVENT` 但从未 `fire()`；`traveled_distance` 被当成「与自车距离」；缺失 `condition_type` 一律回落 `TIME=0`，导致 `t=0` 即触发。
5. **平台事件没有每 tick 消费者**：`EventDetector.check_tick` 全仓无调用，`cut_in` / `pedestrian_crossing` / `obstacle_appearance` 等事件永远进不了 `events.jsonl`。
6. **无法离线定位映射问题**：平台升级后只能等真机跑场景，缺少参与者/事件/告警的结构化报告。

### 新增与变更

**一、数据模型（`scene_runner/scene_config.py`）**

- `TriggerType` 新增 `ACCELERATION` / `OFFROAD` / `TRAVELED_DISTANCE` / `TIME_HEADWAY` / `TIME_TO_COLLISION` / `DISABLED`。
- `SceneEventTrigger` 新增 `comparator`（`>` `>=` `<` `<=` `==` `!=`）、`relation`（longitudinal/lateral/euclidean/sightline）、`source_condition_type`、`is_approximate`。
- `TrafficParticipantConfig.actor_type` 扩展为 `vehicle/walker/cyclist/prop`，并新增 `source_actor_type` / `source_behavior_type` / `object_kind` / `vehicle_kind` / `animal_kind` / `blueprint_candidates` / `behavior_params` / `target_distance_m`。
- `SpawnPoint` 新增 `lane_id`（原值透传，`"lane-1"` 等占位值不参与选道）与 `lane_index`（仅可转整数时填充）；`EgoVehicleConfig` 新增 `initial_steer`。
- `SceneEventType.TRIGGER_REACHED`：平台触发器命中标记，不参与碰撞/失败统计。
- `SceneEventDefinition` 新增 `action_type` / `action_parameters` / `is_runtime_evaluable`；`SceneConfig` 新增 `mapping_warnings`。

**二、平台映射（`platform_adapter/scene_mapper.py`）**

- **actor 三分类**：`vehicle_kind=bicycle` → `cyclist`；`object_kind` 非空 → `prop`；`animal_kind` → 资产降级为 walker 并告警；`type=other` 且无任何 kind → 保持 walker 兼容并打 `actor_type_legacy_other`。
- **行为对齐**：`cross_road` 修正为 `PEDESTRIAN_CROSS`；`borrow_oncoming` / `door_open` / `boarding` 可执行但标记 `behavior_approx`；未知 `behavior_type` 仍抛 `SceneMappingError(unsupported_behavior:*)`。
- **速度**：支持 `speed/speed_ms/target_speed/target_speed_ms/velocity/crossing_speed/cut_in_speed/cyclist_speed/animal_speed`；按 actor 类型分档；行人夹取到 0.3–4.0 m/s 并告警；参数值仍是变量名时记 `unresolved_param` 后使用默认值。
- **prop 蓝图链**：`object_kind` → `static.prop.*` 候选链（锥桶/护栏/集装箱/轮胎/路牌/垃圾桶等）；停放/事故/故障车走 `vehicle.*`；`ball` / `bus_stop_shelter` / `building_corner` / `gravel` / `liquid` 标记 `prop_asset_degraded`；未知 kind 打 `object_kind_unknown` 后按锥桶近似。
- **触发条件**：未知/缺失 `condition_type` → `DISABLED`（`condition_unknown` / `condition_missing`），**绝不回落 TIME**；`reach_position` 近似为 `TRAVELED_DISTANCE`，`offroad` 标注近似；保留平台 `rule` 比较符与 `relative_distance_type`。
- **映射报告**：`extra_params["mapping_report"]` 汇总 actors（declared/mapped/by_source_type/by_actor_type/by_behavior）、events（total/runtime_evaluable/disabled/by_condition）、warnings 与 `warning_counts`。

**三、执行端（`scene_runner/builtin_scenario.py`、`scene_runner/scene_converter.py`）**

- 新增 prop / cyclist 生成分支：`static.prop` 不进入车辆控制；车类 prop 显式驻车（含手刹）；`door_open` 探测 `open_door()`，缺失时日志 `door_api_unavailable` 并降级为路边停车；`boarding` 走向最近停放车辆（>15 m 或不存在时退化为向自车走 2.5 m 并告警）。
- 行人速度按 0.3–4.0 m/s 执行，不再截断到 1.4；`WalkerControllerWrapper` 同步放宽上限。
- 自车 `initial_steer` 在手动模式应用；autopilot 模式下忽略并告警。
- 每 tick 评估平台事件：积分已行驶里程、读取加速度/越界/相对距离/THW/TTC，命中后发出 `TRIGGER_REACHED`（边沿闩锁，只发一次）。
- `SceneConfigConverter`：`prop → static_prop`、`cyclist → cyclist`；autopilot 仅对 vehicle/cyclist 且非 `STATIC` 开启。

**四、产物与 CLI（`platform_adapter/executor.py`、`cli/main.py`）**

- 实例产物新增 `mapping.json`（映射报告），`run.log` 汇总 actors/events/warnings。
- 新增 `huntersim scene-check --input <json> [--json-out] [--strict]`：离线执行平台 → 内部映射，输出参与者/事件/告警统计；`--strict` 下映射失败或存在 `unresolved_param` / `condition_unknown` 返回非零退出码，可直接用于平台升级门禁。

### 向后兼容与行为变化（需公告）

- **事件流会变化**：V3.4.4 及以前平台事件基本不会进入 `events.jsonl`；V3.5.0 起会按真实条件触发并输出 `TRIGGER_REACHED`，同场景评估基线会变化。`TRIGGER_REACHED` 不计入碰撞/失败统计。
- 旧载荷（无 `condition_type`）仍可加载，但对应事件为 `DISABLED`，不参与运行时评估；碰撞事件仍由碰撞传感器驱动，不受影响。
- `type=other` 且无 kind 保持 walker 兼容（仅新增告警）；原有 `actors` 载荷与别名键读取逻辑不变。
- `lane_id` 仅透传，不改变出生点选择；`initial_steer` 仅在非 autopilot 模式生效。

### 验证

- `pytest -q` 全量：**1399 passed**（新增 `tests/test_scene_fixtures.py` 24 项；场景语义相关单测覆盖 mapper/scene_config/event_detector/trigger_conditions/scene_converter/builtin_scenario/actor_behaviors/walker_controller）。
- `mypy src/hunter_sim`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 新增 fixture：`tests/fixtures/scenes/semantics_sample_v1_26.json`、`legacy_v1_25_sample.json`、`unknown_behavior.json`、`unknown_condition.json`、`missing_condition.json`、`prop_kinds.json`。
- 离线 CLI 验证：`huntersim scene-check --input tests/fixtures/scenes/semantics_sample_v1_26.json --json-out build/mapping_report.json` → `scenes=6 ok=6 actors=11 events=9`。
- 真机 CARLA 0.9.16 端到端验收待执行（开发环境 `.venv` 未安装 `carla` 模块）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.0`；
2. 升级前先用 `huntersim scene-check --input <平台样本> --strict` 核对映射报告，确认 `condition_unknown` / `unresolved_param` 为 0（旧载荷的 `condition_missing` 属预期）；
3. 重启 `huntersim up`，下发场景后检查日志：`actors=N/N`、`Scene participants mapped: ...`、无未知 `object_kind` 的 `spawn skipped`；
4. 检查实例产物 `mapping.json` 的 `warning_counts` 与 `run.log` 汇总；
5. 复核评估：`events.jsonl` 中的 `TRIGGER_REACHED` 不应计入碰撞/失败。

### 分发

镜像 tag `hunter-sim:3.5.0`；`pyproject.toml` 版本 `3.5.0`；wheel / 容器版本号一致。

### 待办 / 已知边界

- `reach_position` 仅按 `traveled_distance` 近似（平台只下发标量距离），复杂路口仍建议平台提供路径点。
- `offroad` 使用 waypoint 车道类型判断；无 `get_waypoint` 接口或地图数据缺失时按「未越界」容错。
- 动物资产在 CARLA 0.9.16 缺失，仍降级为行人外观并报 `animal_asset_missing`。
- 车类 prop 的开门动画依赖 CARLA `open_door()`；无该 API 时只做路边停车降级。
- 事件 `action`（如 `emergency_stop`）当前只随 `TRIGGER_REACHED.data` 留存，不在仿真端执行。

---

## V3.5.1 — 实例装配报 `load_map(Town06) time-out of 10000ms`：地图加载沿用普通 RPC 超时

**发布日期**：2026-11-10
**版本定位**：patch 修复。平台下发 3-actor 行人横穿场景（SCN-8990-CP-NRN-14）后，实例 11s 内直接 `failed`：`execution_unavailable:Failed to assemble scene runtime on engine '127.0.0.1:2000' for map 'Town06': [carla_engine][load_map(Town06)] time-out of 10000ms while waiting for the simulator`；`sensors_r1.mcap` 为 `frames=0`（331B 空包）。

### 根因

1. **超时口径错配**：`MapManager.load_map` 直接走 `client.load_world()`，而 CARLA 客户端的 RPC 超时只有一个（`CARLA_TIMEOUT_SECONDS`，默认 **10s**，V3.3.3 起为每次装配新建连接并 `set_timeout`）。`load_world` 不是普通 RPC：首次加载/切换地图需服务端重建世界、加载建筑与导航数据，Town06 这类大地图冷启动普遍 **20~60s**，于是服务端还在加载、客户端已抛 `time-out of 10000ms while waiting for the simulator`。时间线亦吻合：`10:15:20` 开始加载 → `10:15:31` 失败（≈ 10s 超时 + 开销）。
2. **排障信息不足**：错误只透传 LibCarla 原文，看不出是「加载慢」还是「CARLA 卡在同步模式等 tick」，也看不到真实加载耗时（成功分支才有 `loaded in ...ms`）。

### 修复

- **`common/models.py`**：`CarlaSettings` 新增 `map_load_timeout_seconds`（`CARLA_MAP_LOAD_TIMEOUT_SECONDS`，默认 **180s**，上限 1800s），与常规 `timeout_seconds` 分离。
- **`engine/map_manager.py`**：新增 `_map_load_timeout()` 上下文管理器——仅 `load_world` / `generate_opendrive_world` 期间把客户端超时临时放宽到 `map_load_timeout_seconds`，**无论成功或异常都恢复**为常规超时（生成、推进、取快照等仍受 10s 约束，避免真卡死时长时间阻塞）。配置写反（加载超时 < 常规超时）时按常规超时执行，不缩减。客户端无 `set_timeout`（Mock/受限实现）时退化为原行为。
- **`platform_adapter/app.py`**：装配器把两个超时同时注入 `MapManager`。
- **错误信息**：超时失败追加处置提示（调大 `CARLA_MAP_LOAD_TIMEOUT_SECONDS` / 检查 CARLA 是否停在同步模式等 tick），非超时错误保持原样；成功日志新增 `rpc timeout raised to ...s`，便于判断真实加载耗时。
- **文档/模板**：`.env.example`、`user_manual.md` FAQ 补充该变量与排障口径。

### 向后兼容与行为变化

- 新增变量有默认值，`.env` 不填照样生效（默认 180s）；旧配置文件零改动。
- 上限从「所有 RPC 10s」变为「地图加载 180s + 其余 10s」：仅当地图确实加载超过 10s 时行为变化（从失败变为等待）。若 CARLA server 真死，实例会在 180s 后失败（仍受 `ADAPTER_WATCHDOG_*` 看门狗兜底）。

### 验证

- `pytest -q` 全量：**1404 passed**（新增 `tests/test_map_manager.py::TestMapLoadTimeout` 5 项：加载期间放宽并恢复、失败路径恢复 + 提示文案、非超时错误无提示、无 `set_timeout` 的客户端仍可加载、配置写反不缩超时）。`tests/mocks/carla_mocks.py` 的 `MockCarlaClient` 补齐 `set_timeout`/`timeout`/`timeout_seen_during_load`。
- `mypy src/hunter_sim`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 真机 CARLA 0.9.16 复测待执行（开发环境 `.venv` 未安装 `carla` 模块，无法本地拉起引擎）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.1`；
2. 重启 `huntersim up`（配置无需修改，默认即生效）；
3. 重新下发该场景，日志应出现 `Map 'Town06' loaded in <ms> (rpc timeout raised to 180s)`，其后正常进入 `Scene participants mapped` 与传感器推流；
4. 若仍报超时：先看 `<ms>` 与 CARLA server 控制台；若 `load_world` 在 180s 内无任何进度输出，按「CARLA 停在同步模式等待 tick」处理——重启 CARLA server，必要时调 `CARLA_MAP_LOAD_TIMEOUT_SECONDS`。

### 分发

镜像 tag `hunter-sim:3.5.1`；`pyproject.toml` 版本 `3.5.1`；wheel / 容器版本号一致。

---

## V3.5.2 — 跟车场景主车前看不到目标车：参与者出生点未按自车航向旋转

**发布日期**：2026-11-10
**版本定位**：patch 修复（含配套可视化补强）。平台下发跟车场景 `SCN-0176-FOL_LVV-L1-LVV-1a1e`（参与者 `lead-1`，`spawn_semantics=relative_to_ego` x=18.47 m / y=0 m，行为 `lane_follow`）后：

1. 测试主车（自车）**前方看不到任何车辆**，但日志 `actors=1/1`、`Participant 'lead-1' spawned: spawn=(18.5, 0.0, 0.0, yaw=0) distance_to_ego=18.5m` 一切「正常」；
2. `/viz` 只能看到主视区画面，**无法确认场景声明了哪些参与者、各自期望行为、为什么画面里没有**；
3. 日志夹杂三类噪声/真实故障：`SimDataProducer 初始化失败，降级为 no-op：KafkaConfigurationError: Must set delivery_timeout_ms higher than linger_ms + request_timeout_ms`、`ERROR: Exception in ASGI application` + `httpcore.ReadError`（HTTP 500）、`Viz proxy connect failed`（502）。

### 根因

1. **相对偏移只做了平移、没做旋转（核心）**。`spawn_resolver.resolve_actor_spawn` 对 `relative_to_ego` 直接 `world = base + offset`，未按自车 `yaw` 把**车体系**（x 前向 / y 左向）转到世界系。本例自车占位被替换为 `(392.47, 212.90, 0.30, yaw=90)`，于是「正前方 18.47 m」被放到了**自车正右方 18.47 m**（`world≈(410.94, 212.90)`）；环视相机前向 FOV 100°，自然拍不到。日志三处自相矛盾正是证据：`ego ... yaw=90` + `spawn=(18.5, 0.0, 0.0, yaw=0)`（车体系原值直接当世界坐标输出）+ `distance_to_ego=18.5m`（距离对、方位错）。自车 `yaw=0` 时平移恰好等价，因此历史场景未暴露。
2. **Kafka producer 超时组合不合法**。kafka-python 校验 `delivery_timeout_ms >= linger_ms + request_timeout_ms`；三个 producer 只设了 `delivery_timeout_ms=5000/10000`，而 `request_timeout_ms` 未设时默认 30000 → 构造即 `KafkaConfigurationError`，`SimDataProducer` 降级为 **no-op**：整场 `sensor_data` / `telemetry` / 节点结果**静默不上报**，平台侧同样「看不到数据」。
3. **viz 反向代理未兜住读取期异常**。探针面 `:8080` 反代控制面 `:8090` 时只把 `ConnectError` / `TimeoutException` 做了映射；`httpcore.ReadError` / `RemoteProtocolError` 属 `httpx.HTTPError` 但不在捕获链内，冒泡成 ASGI 500 + traceback（日志被刷屏），流式中途断开还会连带 `Viz proxy connect failed` 502。
4. **可观测性缺口**：可视化只有「画面 / 传感器 / 事件 / 日志」，没有「参与者」维度；日志也不打印参与者相对自车的前向/侧向分解与视区判定，无法一眼定责「是平台偏移下错、还是仿真端放错、还是相机拍不到」。

### 修复

**一、出生点旋转（`scene_runner/spawn_resolver.py`、`scene_runner/builtin_scenario.py`）**

- `resolve_actor_spawn` 改为按 `base.yaw_deg` 旋转：`world = base + x*forward + y*left`（`forward=(cos,sin)`、`left=(-sin,cos)`），`yaw = base.yaw + offset.yaw`；新增 `relative_offset_from_ego(ego_transform, point) -> (ahead, left)` 反解工具（世界→车体系），并入 `__all__`。
- `builtin_scenario` 的出生基准改为**自车实时位姿**（`_participant_base()` 读 `get_transform()`，取不到才回落 `_ego_spawn` / 配置值），修掉「占位原点被替换后仍按原配置算偏移」的隐患；新增 `_actor_spawn_point` / `_estimate_participant_visible` / `_participant_base`，`_collect_parked_spawns` / `_participant_spawn_candidates` / `_distance_to_ego` 统一走实时基准。
- 新增 `participant_states()`：按 `traffic_participants` 逐个输出 `{id, actor_type, behavior, blueprint, spawned, speed_ms, x/y/z, yaw_deg, ahead_m, left_m, distance_to_ego_m, visible}`，供可视化只读消费；`custom_scenario` 补默认 `participant_states() -> []`。

**二、参与者可观测性（`scene_runner_service` → `platform_adapter` → `/viz`）**

- `scene_runner_service`：新增 `_ACTOR_STATE_REFRESH_TICKS = 10`（tick 50 Hz → 快照 5 Hz）与 `_actor_state_cache`，tick 线程写、HTTP 线程无锁读，`actor_states()` 返回副本；异常限频 WARNING 并保留旧快照，释放时清空。
- `executor.actors(instance_id)` / `service.actors(instance_id)`：只读降级（运行器已释放/未运行一律空列表，不 500）；`service` 侧新增 `ActorItems` 类型别名（类内 `list` 方法会遮蔽内置 `list`）。
- 新增 `GET /viz/api/instances/{id}/actors`（`include_in_schema=False`）：返回 `{instance_id, count, spawned, visible, items}`，`visible` 按环视相机几何粗估（后向 2.5 m 内、80 m 外、侧向超出 100° FOV 判为不可见）。
- `/viz` 新增「参与者」面板：`ID / 类型 / 期望行为 / 车速 / 相对自车（前·左）/ 距自车 / 环视主视区`，1 s 轮询，不可见行置灰（`stale`）；`count>0 && visible==0` 时面板顶部直接提示「检查平台下发的相对偏移（x 前向 / y 左向，米）」。

**三、日志口径（`builtin_scenario.py`）**

- 新增 `Participant '<id>' spawn resolve: semantics=... offset=(...) base=(...) world=(...)`：把「平台给的偏移 / 自车基准 / 最终世界位姿」三段一次打全，可直接判定错在哪一层。
- `Participant '<id>' spawned:` 追加 `ego=(x,y,yaw)`、`relative=(ahead=..m, left=..m)`；判为视区外时输出 WARNING（车后、超 80 m 或侧向偏出 FOV），点名核对平台偏移语义。
- `setup()` 末尾新增 `Scene expectations:`：列出声明的参与者清单与行为，并显式提示「事件 `action_type` 仅留存不执行，需由参与者行为体现」（避免把「前车减速/急刹」误判为仿真端漏做）。

**四、Kafka 上报（`cloud/sim_data_producer.py`、`telemetry_producer.py`、`node_result_producer.py`）**

- 三个 producer 统一补 `_LINGER_MS=5`、`_REQUEST_TIMEOUT_MS=10_000`、`_DELIVERY_TIMEOUT_MS=30_000`，显式传 `request_timeout_ms` / `delivery_timeout_ms`，满足 `delivery ≥ linger + request` 校验，不再降级 no-op。

**五、viz 反向代理容错（`probes/viz_proxy.py`）**

- 建连/发送：`TimeoutException → 504`，`httpx.HTTPError`（含 `httpcore.ReadError`、`RemoteProtocolError`）`→ 502`，其余兜底 `→ 502`，新增 `_proxy_error(status, detail)` 统一错误体。
- 流式与读体：`_stream()` 捕获异常后打 WARNING 正常结束（不再冒泡成 ASGI 500），新增 `_safe_aclose()` 保证释放；`aread()` 失败返回 502。

### 向后兼容与行为变化（需公告）

- **相对偏移语义修正**：`spawn_semantics=relative_to_ego` 且**自车 `yaw≠0`** 的场景，参与者出生位置会变（此前落在错误方位）；`yaw=0` 的场景结果与旧版一致。平台侧偏移定义（x 前向 / y 左向 / 米）不变。
- **平台会重新收到数据**：Kafka 从「配置非法 → no-op」变为真正上报，此前静默缺失的 `sensor_data` / `telemetry` / 节点结果将恢复，平台侧注意去重与基线。
- **HTTP 状态码**：viz 反代失败由 `500` 改为 `502`（上游不可达/协议中断）/`504`（超时），前端与告警按新码归类。
- **新增只读接口**：`GET /viz/api/instances/{id}/actors`，只增不改，不进 OpenAPI；页面资源无版本号，升级后需 **Ctrl+F5 强刷**。

### 验证

- `pytest -q` 全量：**1412 passed**（新增 `tests/test_spawn_resolver.py` 航向旋转/左向/往返/后方 5 项，`tests/test_builtin_scenario.py` 参与者相对方位与车后判定 2 项，`tests/test_viz_api.py` 参与者面板聚合 2 项）。
- `mypy src/hunter_sim`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 真机 CARLA 0.9.16 端到端复测待执行（开发环境 `.venv` 未安装 `carla` 模块）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.2`；
2. 重启 `huntersim up`，重新下发该跟车场景，日志应出现 `Participant 'lead-1' spawn resolve: semantics=relative_to_ego offset=(18.47,0.00,0.00,yaw=0.00) base=(392.47,212.90,yaw=90.00) world=(392.47,231.37,yaw=90.00)`，其后 `relative=(ahead=18.5m, left=0.0m)` 且**无**「落在环视主视区外」WARNING；
3. 打开 <http://127.0.0.1:8090/viz>（Ctrl+F5），「参与者」面板应为 `声明 1 / 已生成 1 / 主视区 1`，行内 `相对自车 ≈ 前 18.5 m / 左 0.0 m`，环视画面中目标车位于自车正前方约 18 m 处；
4. 确认 `SimDataProducer` 不再打印 `KafkaConfigurationError`，`/health` 的 `cloud` 段为启用态；viz 日志不再出现 `Exception in ASGI application`。

### 分发

镜像 tag `hunter-sim:3.5.2`；`pyproject.toml` 版本 `3.5.2`；wheel / 容器版本号一致。

### 待办 / 已知边界

- 自车蓝图 `hunter_se` 未部署时仍回退 `tesla.model3`（日志 `ego blueprint ... 回退`），包围盒与相机挂载尺寸按回退蓝图计算，属 V3.4.x 既有行为；需要精确外廓时请在 `assets` 中提供 `hunter_se`。
- 平台事件 `action_type`（如 `emergency_stop`）仍**仅随 `TRIGGER_REACHED` 留存、不在仿真端执行**；「前车减速/急刹」要可见，需平台把动作映射为参与者行为（如 `lane_follow` 叠加减速度）。
- `visible` 为按环视相机位姿与 FOV 的几何粗估，未做遮挡判断；自车正前方被大车遮挡时可能「标记可见但实际被挡」。

---

## V3.5.3 — 跟车场景仍然跑不起来：V3.5.2 的旋转基准取自「未同步的实时位姿」

**发布日期**：2026-11-10
**版本定位**：patch 修复。V3.5.2 修正了「相对偏移未旋转」，但**旋转所绕的基准点仍不可信**，同一跟车场景在真机上依旧失败。实例 `inst-87ef52e5104444fb8bb4d6052f72adb5`，场景 `SCN-0176-FOL-LVV-L1-LVV-1a1e-lead`（ID `85bf2b73-be71-45a3-bf48-f9f4a057e5a8`），两次下发（13:47 / 13:50）现象完全一致。

### 现象与「平台场景 ↔ 仿真端实际场景」对账

| 项目 | 平台下发（场景编辑页） | 仿真端实际落地（日志 / `/viz`） | 判定 |
| --- | --- | --- | --- |
| 自车出生点 | 占位原点 `(0,0,0,yaw=0)`（平台不给自车坐标） | `ego_spawn_replaced ... after=(392.47,212.90,0.30,yaw=90.0) candidates=16` | ✅ 符合契约（仿真端按地图替换） |
| `lead-1` 偏移 | `relative_to_ego`，`x=18.47 m / y=0`（正前方）、行为 `lane_follow` | `spawn resolve: ... base=(0.0,0.0,0.0,yaw=0) world=(18.5,0.0,0.0,yaw=0)` | ❌ **基准取了占位原点**，前车被放到世界 `(18.5, 0)` |
| 相对方位 | 期望「自车前方 18.5 m」 | `spawned: ... ego=(0.0,0.0,yaw=0)`（自车已在 392/213）；面板实测 `距自车 435.4 m（后 241.6 / 左 362.2）`、视区外 | ❌ 相距数百米且**不在路面上** |
| 运动状态 | 自车 8.2 m/s（TM 期望）、前车 `lane_follow` | 自车实测 2.27 m/s、前车实测 0.9 m/s | ❌ TM 指令未生效 |
| 事件 | `time_headway < 2.0 s` | 场景事件 **0 条**，日志无任何归因 | ❌ 前车不在前方 → `lead_gap=None` |
| 日志 | — | 8 条 `Viz proxy stream interrupted: ReadError:` / `Viz proxy upstream error: ReadError:`（WARNING，消息体为空） | ⚠️ 非故障，长连接正常断开 |

### 根因

1. **旋转基准取自未同步的实时位姿（核心）**。`_participant_base()` 在 V3.5.2 改为优先读自车 `get_transform()`，但日志第 203 行的 `World switched to synchronous mode (50Hz)` 发生在场景 `setup()` **之前**：CARLA 同步模式下，`world.tick()` 之前新生成的 Actor `get_transform()` 仍返回世界原点 `(0,0,0)`。于是「按自车航向旋转」作用在**占位原点**上，`offset=(18.5,0)` 原封不动变成世界坐标 `(18.5,0)` —— 与自车真实出生点相距 `√((392.47-18.5)² + 212.90²) ≈ 435 m`，且该点不在任何车道上。
2. **方位「一会在前、一会在后」是上一条的必然结果**。前车被钉死在世界 `(18.5,0)`，自车则沿 `yaw=90` 的车道行驶，两者连线与自车航向的夹角每帧都在变，`ahead/left` 自然在正负之间漂移，跟车行为无从验证。
3. **Traffic Manager 指令在首 tick 前下发被静默丢弃**。`set_autopilot` / `set_desired_speed` 都在 `setup()` 里调用（首 tick 之前），TM 当时尚未掌握这些 Actor，故自车只以 2.27 m/s 爬行、路面外的前车 0.9 m/s 抖动。
4. **可观测性仍有缺口**：`lead_gap=None` 时不产生任何日志，「场景事件 0 条」无从归因；`Scene expectations` 把车体系偏移印成 `lead-1[.../@(18.5,0.0)]`，极易被误读成世界坐标。
5. `ReadError:` 空消息：`httpx.ReadError` 的 `str()` 为空串，`f"{type}: {exc}"` 只剩前缀；且把浏览器关页这类正常断连按 WARNING 逐条刷屏。

### 修复

**一、基准改为确定性出生点（`scene_runner/builtin_scenario.py`）**

- `_participant_base()`：**优先返回 `self._ego_spawn`**（原点替换/兜底后真正生效的出生位姿），其次才是实时位姿，最后回落配置值 —— 相对偏移从此绕「自车实际所在车道」旋转，且同一场景重复下发布局可复现。
- 新增 `_ego_live_pose()` / `_reference_pose()` 与模块级 `_pose_not_synced(pose, reference)`：以「读数为占位原点、而已知预期位置不是」为判据识别未同步读数；运行期相对方位走 `_reference_pose()`（实时位姿优先，未同步时回落出生点），保证面板既跟手又不骗人。
- `_actual_ego_spawn()`：实时位姿判为未同步时**保留候选出生点**并 WARNING `ego_transform_not_synced`，不再让 `(0,0,0)` 顶掉真实出生点。
- `participant_states()`：参与者位姿同样做未同步判定，未同步时回落到已登记的出生点（面板不再显示 `(0,0)` 假位置）。

**二、让车真正跑起来**

- 新增 `_reapply_post_spawn_controls_once()`，由 `tick()` 在**首个 tick 之后**补发一次：自车与所有 TM 托管参与者的 `set_autopilot` + `set_desired_speed`，并输出 `post_tick_controls_reapplied: ego=[autopilot speed=8.2m/s] tm_participants=1`（只执行一次）。`_enable_autopilot()` 顺带登记 `(actor, speed_ms)` 到 `_tm_managed`。
- 新增 `_snap_to_driving_lane()`：车辆类参与者解析后的坐标若**不在行车道上**（`get_waypoint(project_to_road=False, lane_type=Driving) is None`），投影到最近行车道中心并取车道航向，输出 `participant_spawn_snapped`；已在车道内的坐标一律不动，保留平台意图。避免「前车生成在路肩/隔离带 → TM 不接管 → 原地抖动」。

**三、可观测性与日志口径**

- 新增 `_warn_follow_condition_unmet()`：场景声明了 `time_headway` / `time_to_collision` 但自车前方找不到目标车时，30 s 限频 WARNING `follow_condition_unmet`，并附各参与者当前 `ahead/left` 布局（旧版此处完全静默）。
- `Scene expectations` 改为 `id[type/behavior speed=8.0m/s offset=(18.5,0.0) world=(392.5,231.4,yaw=90)]`：车体系偏移与叠加结果同时给出，一次对账即可定责。
- `probes/viz_proxy.py`：新增 `_describe_exc()`（异常 `str()` 为空时只输出类型名，不再留 `ReadError:` 空消息）；`httpx.ReadError` / `RemoteProtocolError` / `StreamClosed` 归类为**长连接正常断开** —— 流式路径降为 DEBUG 并每 60 s 汇总一条 INFO，建连路径保留 502 但改为 60 s 限频（`_rate_limited_warning`）；`TimeoutException → 504`、其余 `httpx.HTTPError → 502` 的映射不变。

### 向后兼容与行为变化（需公告）

- **`relative_to_ego` 场景的参与者落点会变**：凡「同步模式 + 自车 `yaw≠0`」的已下发场景，V3.5.2 生成的参与者位置是错的，本版起才会真正落在自车车体系偏移处；`absolute` 语义场景不受影响。
- **TM 参与者的运动状态变化**：首 tick 后补发指令，此前「爬行/静止」的自车与背景车将按场景速度行驶，平台侧的事件数量与耗时基线会变。
- **生成坐标可能被车道投影改写**：仅当解析结果不在行车道上时触发，并有 `participant_spawn_snapped` 日志可追溯；行人/骑行者/prop 不参与投影。
- **日志级别**：viz 反代断连由「每条一警」变为 DEBUG + 限频汇总，依赖该类 WARNING 做告警的规则需改盯 `Viz proxy 长连接断开汇总`。

### 验证

- `pytest -q` 全量：**1419 passed**（新增 `tests/test_builtin_scenario.py::TestSyncModeEgoBase` 5 项、`::TestDrivingLaneSnap` 2 项；含同步模式 Mock `_SyncMockWorld`：首 `tick()` 前 Actor 位姿保持世界原点）。
- 关键回归断言：`base=(392.47,212.90,yaw=90)`、`world=(392.5,231.4,yaw=90)`、`ahead_m≈18.5 / left_m≈0.0`（未同步与已同步两种情况均成立）。
- `mypy src`：**90 source files, Success: no issues found**；`flake8`（改动文件）：无告警。
- 真机 CARLA 0.9.16 端到端复测待执行（开发环境 `.venv` 未安装 `carla` 模块）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.3`；
2. 重启 `huntersim up`，重新下发该跟车场景，日志应依次出现：`ego_spawn_replaced ... after=(392.47,212.90,0.30,yaw=90.0)` → `Participant 'lead-1' spawn resolve: ... base=(392.5,212.9,0.3,yaw=90) world=(392.5,231.4,0.3,yaw=90)` → `Participant 'lead-1' spawned: ... ego=(392.5,212.9,yaw=90) relative=(ahead=18.5m, left=0.0m)`，且**无**「落在环视主视区外」WARNING；
3. 启动后第一个 tick 应出现 `post_tick_controls_reapplied: ego=[autopilot speed=8.2m/s] tm_participants=1`，随后自车与前车速度都应接近场景速度（不再是个位数 m/s）；
4. `/viz`（Ctrl+F5）「参与者」面板：`相对自车 ≈ 前 18.5 m / 左 0.0 m` 且随行驶**始终为正**（不再前后跳变），`环视主视区=可见`；跟车距离进入阈值后应产生 `time_headway` 事件；
5. 若仍出现 `follow_condition_unmet`，按其中打印的 `ahead/left` 直接核对平台偏移符号约定（x 前向为正）；若出现 `participant_spawn_snapped`，说明平台偏移把车放到了车道外，需修正场景；
6. viz 页面反复开关后，日志应只剩周期性的 `Viz proxy 长连接断开汇总`，不再出现空消息 `ReadError:`。

### 分发

镜像 tag `hunter-sim:3.5.3`；`pyproject.toml` 版本 `3.5.3`；wheel / 容器版本号一致。

### 待办 / 已知边界

- **VIL 模式不适用本补发逻辑**：自车由实车状态驱动时，`set_autopilot` 会被 VIL 同步覆盖；跟车类场景仍建议在 SIL/autopilot 模式下验证。
- 前车 `speed` 平台未下发时仍取默认 `8.0 m/s`（`scene_mapper._DEFAULT_SPEED`）；若平台期望「与前车同速」需显式下发，映射侧不告警。
- 补发只做一次（首 tick 后）：若 CARLA server 在运行中重启，Actor 引用与 TM 注册同时失效，属实例重建范畴，不在本版本处理。
- `/viz` 实例列表的「参与者」计数与参与者面板的「声明」口径尚未统一（前者含 prop/自车等），待下一版对齐。

---

## V3.5.4 — 场景跑完 `carla-manager` 被原生 fail-fast 带走，`up` 顺手停掉 probes：仿真端整体下线

**发布日期**：2026-11-10
**版本定位**：可靠性修复——`huntersim up` 具备崩溃自愈能力，子进程异常退出不再牵连其余服务，仿真端跑完一个场景后继续常驻等待下一个任务。

### 现场

单实例 SIL 场景（`inst-9cde30160c1d42029a064806b496d14e`，Town06，3 名骑车人参与者）在真机 CARLA 0.9.16 上完整跑完，随后整个仿真端消失：

| 时刻 | 事件 |
|------|------|
| 14:45:25 | `ego_spawn_replaced ... after=(-99.96,145.85,0.30,yaw=-179.9)`、`ego_transform_not_synced` WARNING、`Participant 'cyclist-1' spawn resolve: ... base=(-100.0,145.8,0.3,yaw=-180) world=(-143.7,144.7,...)`（V3.5.3 修复在真机已生效） |
| 14:45:26 | `post_tick_controls_reapplied: ego=[autopilot speed=13.7m/s] tm_participants=3`（首 tick 补发生效，自车不再停在个位数 m/s） |
| 14:48:53 | `running → completed` → `Scene loop exited: publishing terminal status` → `restoring async world mode` → `cleaning up scenario resources` → `Scenario cleanup begin/…` |
| 14:48:54 | `Scenario cleanup done`；**其后 `Scene loop: cleanup finished`、`Instance completed`、`Execution plane released` 三条全部缺失** |
| 14:48:59 | probes：`Viz proxy upstream disconnected: ReadError ... （管理面重启/连接被中断，已返回 502）`，同一秒 `/api/v1/instances/{id}`、`/viz/api/.../actors`、`/viz/api/status` 集体 502 |
| 收尾 | `[up] carla-manager 已退出（code=3221226505）` → `[up] 已停止 probes` → 回到 PowerShell 提示符 |

### 逐条对账

1. **日志里的「报错」（502）不是代理 bug，而是症状**：`httpx.ReadError` 是「已建连、连接被强行中断」（服务拒连会是 `ConnectError`），说明控制面进程当场消失，`/viz` 只能回 502；`http_ok` TCP 探测也失败 → 页面「控制面 离线」。
2. **`carla-manager` 不是「主动退出」**：退出码 `3221226505` = `0xC0000409`（STATUS_STACK_BUFFER_OVERRUN / fastfail），与 V3.3.3 记录的 `Assertion failed: _episode != nullptr`（LibCarla `Simulator.h`）同类。**它在 C++ 侧 `abort()`，Python 的 `try/except`、看门狗、`finally` 都接不住**，因此不可能靠「场景结束后别退」这个开关阻止。
3. **一次原生崩溃被放大为整个仿真端下线**：旧 `_guard` 语义是「任一子进程退出 → 返回其退出码 → `finally` 回收其余子进程」。本例只有控制面崩了，probes 也被带走，平台侧看不到任何可轮询的仿真端节点（心跳中断）。
4. **本次不是 V3.3.3 那个变量**：本轮日志只有一个实例、也没第二次 `load_world`，仍然崩在「收尾/空闲」窗口，说明触发面不止跨实例复用连接。具体原生调用点无法从日志定位（三条收尾锚点全丢），本版本不臆测，而是「外层自愈 + 补齐锚点」。

### 修复内容

- **`src/hunter_sim/visualization/launcher.py`（核心）**：`_guard()` 重写为自愈守护循环。
  - 子进程**非零退出**时不再返回退出码，而是按退避（`_RESTART_BACKOFF_S = 3/5/10/30s`，末位重复）重新拉起同一命令行（`_relaunch()`），并等待就绪；其余子进程**保持运行不受牵连**；
  - 计数口径：`SERVICE_STABLE_SECONDS`（默认 30 s）内算「未稳定」，连续未稳定重启达 `_RESTART_MAX_ATTEMPTS`（默认 4）次则停止守护，并给出「先确认 CarlaUE4.exe / :2000 与端口占用再重跑 `huntersim up`」的明确指引；已稳定后再崩则重新计一次额度（避免长跑偶尔崩一次就耗尽额度）；
  - **不重启的情形**：`code == 0`（正常停止）、已收到 Ctrl+C（`self._stopping`）、`restart_on_failure=False`；
  - 重启成功提示：`[up] carla-manager 已重启并就绪（https://127.0.0.1:8090），继续等待平台下发场景`；
  - `Launcher(..., restart_on_failure: bool = True)` 新增开关，类/模块 docstring 同步补「崩溃自愈」要点。
- **`src/hunter_sim/cli/main.py`**：`up` 新增 `--no-restart`（保留旧行为）；启动计划后一行打印自愈声明，便于现场知道默认已变。
- **`src/hunter_sim/platform_adapter/executor.py`**：实例收尾后新增 INFO `Manager idle: waiting for next scene (instance=...)`——「没退、在等下一个场景」的凭证，也是下次定位崩溃点的尾锚。
- **`src/hunter_sim/execution/plane.py`**：`release()` 开头新增 INFO `Execution plane releasing: instance=..., runner=yes/no`，把「崩在释放前还是释放中」区分开（沿 V3.4.4「收尾每一步都落 INFO」的做法）。
- **`src/hunter_sim/probes/viz_proxy.py`**：502 提示补全为「管理面重启/连接被中断，已返回 502；huntersim up 会自动拉起控制面」，避免现场把 502 误读为代理自身故障。

### 向后兼容与行为变化

- **有意的默认行为变化**：`huntersim up` 不再因单个子进程异常退出而整体下线，而是自动拉起并继续守护；Ctrl+C 与正常停止路径不变（仍统一回收全部子进程）。
- 控制面重启后，上次遗留的非终态实例仍由既有 `mark_restarted_instances_failed` 标为 `failed`，平台需重新下发该场景（本轮实例已 `succeeded`，不受影响）；节点注册/心跳为启动即重建，重启窗口（退避 3 s）远小于 `lease_seconds=90`，平台侧不会判定节点掉线。
- **仅适用于 `up` 托管路径**：直接跑 `huntersim carla-manager`（systemd / Docker / K8s）时自愈不生效，重启仍由编排器（`restart: always` / `restartPolicy`）负责，本版本未改动其语义。
- 无接口/配置/平台契约变更；`pyproject.toml` 版本 `3.5.3` → `3.5.4`（修复/完善按第三位递增）。

### 风险

- 自动重启可能「隐藏」反复崩溃：已用退避 + 上限 + 计数日志三重限制，触顶后不静默退出而是给出排查指引；`--no-restart` 可回到旧行为。
- 重启期间（退避 3 s + 启动约 2 s）平台下发会碰到 502/拒连；属预期，重试即可（平台侧已有重连语义）。
- 新增两条 INFO 只增加日志量（每实例各一条），不影响行为。

### 验证

- `pytest -q` 全量：**1428 passed**（较 V3.5.3 +9），覆盖率门禁达标。
- 新增回归测试：
  - `tests/test_viz_launcher.py::TestGuardAutoRestart`（6 例）：原生崩溃码 `3221226505` 触发重启且**兄弟 probes 未被牵连 terminate**、重启后回到守护循环继续等下一个场景、`code=0` 不重启、`restart_on_failure=False` 保留旧行为、连续未稳定触顶后「停止守护」并提示 CarlaUE4、稳定后再崩重新计额度；
  - `tests/test_viz_launcher.py::TestUpCommand`（+2 例）：默认开启自愈、`--no-restart` 关闭并打印提示；`test_parser_defaults` 补 `args.no_restart` 默认值断言；
  - `tests/test_platform_adapter_executor.py::TestExecution.test_finished_scene_leaves_manager_idle`：实例终态后恰好一条 `Manager idle: waiting for next scene` 且带 instance id。
- `mypy src`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 真机复测待执行（开发环境 `.venv` 未安装 `carla` 模块，原生 fail-fast 无法在本地复现）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.4`；
2. `huntersim up`（启动计划后应多一行「子进程异常退出将自动重启，并继续等待平台下发仿真场景」）；
3. 下发场景并等其跑完：日志尾部必须出现 `Scenario cleanup done` → `Execution plane releasing: instance=..., runner=yes` → `Execution plane released` → `Instance completed ... passed=...` → **`Manager idle: waiting for next scene (instance=...)`**；若仍缺尾部行且进程消失，则说明崩在更早一步，按缺哪一行定位；
4. 如果仍发生原生崩溃，控制台必须只出现 `[up] carla-manager 异常退出（code=3221226505），3s 后自动重启（第 1/4 次），其余服务保持运行` → `[up] carla-manager 已重启并就绪（https://127.0.0.1:8090），继续等待平台下发场景`，**不得再出现 `[up] 已停止 probes`**；`/viz` 应短暂 502 后自动恢复；
5. 重启后向同一节点重新下发场景，应正常 `pending → loading → running`（控制面启动时会把上次遗留的非终态实例标 `failed`，属既有行为）；
6. 需要旧语义（子进程退出就退出 `up`，便于外部监控接管）时，用 `huntersim up --no-restart`。

### 分发

镜像 tag `hunter-sim:3.5.4`；`pyproject.toml` 版本 `3.5.4`；wheel / 容器版本号一致。文档四件套（`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md`）已同步。

### 待办 / 已知边界

- **原生 fail-fast 的确切调用点仍未定位**：V3.3.3 消除了「跨实例复用 `carla.Client`」，本轮日志证明「单实例收尾/空闲」也会崩。下一步靠本版新增的尾锚（`Execution plane releasing` / `Manager idle`）二分：尾锚齐全 = 崩在释放后的空闲期（候选：`carla.Client`/`world` 引用被 GC）；缺尾锚 = 崩在评估/发布/录制收尾中。
- **自愈只在 `huntersim up` 层**：`carla-manager` 自身无法接住原生 `abort()`；非 `up` 托管部署需由 systemd/Docker/K8s 的 restart 策略承担（文档已写明）。
- **不做「崩溃后自动接着跑完上一个实例」**：重启后遗留实例标 `failed`、等平台重下发，是既有重启恢复语义；自动续跑属功能级变更（需递增次版本号）。
- 沿用 V3.5.3 待办（VIL 模式不适用首 tick 补发、前车默认 8.0 m/s、补发仅一次、`/viz` 参与者计数口径）与 V3.3.3 待办（自签 CA 未导入导致上行静默丢失、HUNTER_SE 蓝图缺失回落 model3）。

---

## V3.5.5 — 主视区「幻灯片化」专项：降级不可逆 + 推流名额滞留 + 深度预览抢编码核（按 i7-14700KF / RTX 4070 校准到 1080p@20fps）

**发布日期**：2026-11-10
**版本定位**：性能修复——消除三类会把可视化画面长期锁在 ~1.4 fps 的路径，并按仿真端机器配置（Intel i7-14700KF 3.40 GHz / 32 GB / NVIDIA RTX 4070 12 GB）把主视区帧率上限从 10 fps 提到 20 fps，同时保留高清分辨率。接口面、平台契约、录制与上行链路零改动。

### 现场

平台下发场景后 `/viz` 主视区严重卡顿（页面版本 v3.5.3·dev）：

| 读数 | 值 | 结论 |
|------|----|------|
| 画面模式提示 | `单帧轮询（MJPEG 不可用（相机未挂载或推流已达上限））` | 画面走 `pollScreenshot`，`POLL_MS.screenshot = 700 ms` → **上限 ~1.4 fps**，与分辨率/带宽无关 |
| overview 流 | 1707 帧 / 10.0 Hz / 1920×1080 / 单帧 218 KB | 相机已挂载且稳定出帧 → 排除「相机未挂载」，只剩**名额已满**或首帧 6 s 看门狗超时 |
| depth 流 | 1280×720 32FC1 / 9.6 Hz | 单帧原始 3.69 MB（3.52 MiB），且深度预览勾选后**每个请求**都要重算一次 |
| 参与者 | 3 名 cyclist 均在车后 138~151 m | 主视区看不到它们属场景偏移（V3.5.3 已处理），与卡顿无关 |

### 逐条对账

1. **降级是单向永久门**：`switchToScreenshot()` 把 `state.videoMode` 置为 `screenshot` 后，代码里**没有任何回到 MJPEG 的路径**，页面挂得越久越卡，只能人工刷新。
2. **推流名额会滞留**：路由先 `await anext(frames)` 拉首帧，异常路径不关闭生成器，名额释放只发生在 `finally`，而异步生成器回收要等事件循环空闲。反复刷新/代理掉线会把 `stream_max_clients=8` 吃满 → 之后 MJPEG 永远 503 → 前端永久降级（正好解释读数 1）。
3. **深度预览抢的是编码核**：`/sensors/depth` 旧实现对 921,600 个 float32 先 `nan_to_num` + 归一化 + ×255 + PNG，**再**跨步抽样——单次请求的运算量与输出尺寸无关。这些运算与环视编码挤在同一个核（JPEG 编码单线程 + GIL），一勾深度预览环视就跟不上下集。
4. **帧率天花板是 10 fps**：`overview_camera.fps=10` 与 `ADAPTER_STREAM_FPS=10` 取小者，即使 MJPEG 正常也只有 10 fps，肉眼看仍是不流畅。
5. **现场无法定性**：名额占用数、上限、当前帧率、当前画质档在页面上全都看不到，只能猜「相机未挂载还是名额满」。

### 机器配置校准（为什么选 1080p@20fps 而不是 720p@30fps）

| 项 | 依据与取值 |
|----|------------|
| CPU i7-14700KF（3.40 GHz，强单核） | JPEG 编码是**单线程 + GIL**，多核补不上，只能压单帧成本；1080p q85 单帧约 25~45 ms，20 fps 占一个核的 40~70%，仍留余量给 CARLA 主循环与监督线程 |
| RAM 32 GB | 环视独立队列 `maxsize=4` + drop-stale，20 fps 下积压上限 <1 s，增量 <10 MB，不构成约束 |
| RTX 4070 12 GB | 渲染侧产出 1080p 环视 + 数据传感器充足，瓶颈在 CPU 编码不在 GPU；故保持 `1920×1080` 不降分辨率 |
| 内网带宽 | 218 KB × 20 fps ≈ 4.4 MB/s/客户端，8 客户端 ≈ 35 MB/s，千兆（125 MB/s）可承受 |

结论：取 **1920×1080 @ 20 fps**（高清优先），用抽样先行 + 并发闸 + 自适应降质三重限制兜住跑不动的情形；弱机一个环境变量即可回退（见「行为变化」）。

### 修复内容

- **`src/hunter_sim/visualization/assets/app.js`（① 降级可逆）**：新增 `scheduleMjpegReprobe()` / `reprobeMjpeg()` / `reprobeDelayMs()` / `clearReprobe()` 与 `state.videoReprobe` / `state.mjpegFailures`。降级到单帧轮询后按 **10 → 20 → 40 → 80 s 封顶**的递增退避回探；探测用 `fetch` + `AbortController` **只读响应头**（判 `multipart` 可用性、拿到即断），不打断当前单帧画面、不长占推流名额；探到即 `startVideo()` 并提示「图像流已可用，切回 MJPEG」，首帧 `img.onload` 到手才复位退避。回探前复查 `videoMode === "screenshot"`、实例未进终态且仍在运行，`stopVideo()` 拆掉待触发定时器。
- **`src/hunter_sim/visualization/sensor_view.py`（② 深度预览降载）**：`depth_png` 拆为 `_depth_render`（校验 + 缓存/并发闸）与 `_encode_depth`（抽样 + 归一化 + 编码）。**抽样先行**：先按目标宽度跨步取稀再参与运算，1280×720 + `max_width=480`（step=3）下参与运算的元素从 921,600 降到 102,480（约 1/9）；**并发闸** `_DEPTH_COMPUTE_GATE` 非阻塞获取，编码不排队，已有在算则复用上一帧（无上一帧返回 None → 路由 503）；**上一帧缓存** `_DEPTH_CACHE` 按 `宽x高@目标宽` 分键，同一 `seq` 重复请求零重算（前端 1.5 s 轮询快于深度出帧）。
- **`src/hunter_sim/platform_adapter/service.py`（③ 名额租约）**：`_stream_slots`（token → 最近活跃时刻）+ `_stream_slot_seq` 取代裸计数；`stream_frames` 每次出帧 `_touch_stream_slot()`，`_acquire_stream_slot()` 申请前先 `_sweep_stale_stream_slots()` 回收闲置 > `_STREAM_SLOT_STALE_S`（30 s）的僵尸租约并打 WARNING `Stream slots reclaimed as stale`；`_release_stream_slot()` 用 `pop` 保证不重复减计数（Gauge 仍 `inc()/dec()`，保留多实例叠加语义）。新增 `_stream_view()`，`health_snapshot()` 与 `runtime_status()` 各输出 `stream.{clients,limit,fps}`。
- **`src/hunter_sim/platform_adapter/app.py`（③ 异常归还）**：`stream.mjpg` 拉首帧的 `try` 补 `except BaseException: await frames.aclose(); raise`——首帧等待期间客户端断开/被取消时，本次迭代已占用的名额必须立即归还，不再只靠事件循环空闲时的异步生成器回收兜底。
- **`src/hunter_sim/visualization/routes.py`（③ 可观测）**：`/viz/api/status` 默认 payload 补 `"stream": {"clients": 0, "limit": 0, "fps": 0.0}`，服务无 `runtime_status` 时面板显示「—」而不报错。
- **`src/hunter_sim/scene_runner/builtin_scenario.py`（④ 自适应降质）**：新增阶梯 `_OVERVIEW_QUALITY_LADDER = (85, 78, 72)`、`_OVERVIEW_SLOW_STREAK = 8`、`_OVERVIEW_FAST_STREAK = 150` 与 `_overview_quality()` / `_track_overview_encode_cost()` / `_adapt_overview_quality()` / `_warn_overview_floor()`。环视编码线程逐帧计时：连续 8 帧超预算（>120 ms）逐档降质、连续 150 帧宽裕升回；**逐档推进到生效值真的变化才落日志**（被 `screenshot_quality` 夹住的档位不报假变化），触底则限频提示改 `overview_camera` 分辨率/帧率（需重建传感器，不自动做）。编码使用当前档并把 `quality` 推进 FrameHub meta；挂载日志改为 `jpeg 85→78→72 adaptive, no downscale`。V3.4.4 的 `Overview encode slow` 告警保留。
- **配置（⑤ 帧率校准）**：`configs/sensor_configs.json` `overview_camera.fps` 10.0 → **20.0**（description 补「fps 与 `ADAPTER_STREAM_FPS` 需一致，否则取两者较小值」）；`platform_adapter/config.py` `stream_fps` 默认 10.0 → **20.0**。

### 向后兼容与行为变化

- **主视区默认帧率 10 → 20 fps**（`overview_camera.fps` 与 `ADAPTER_STREAM_FPS` 两处都要动，实际取小者）。弱机回退：`ADAPTER_STREAM_FPS=10` 且 `overview_camera.fps` 改回 `10.0`，其余修复与帧率无关可全部保留。
- **降级不再是终点**：落到单帧轮询后会自动回探 MJPEG（10/20/40/80 s），提示语补「· 稍后自动重试图像流」，成功切回时显示「图像流已可用，切回 MJPEG」。
- **推流名额租约化**：客户端异常断开留下的名额最长滞留 30 s，下一次申请时自动回收并告警；`StreamLimitExceeded` → 503 语义不变。
- **画质可自动变化**：持续超预算时 JPEG 质量 85 → 78 → 72（**不降分辨率**），长期宽裕升回；面板元信息新增 `q85`/`q78`，不静默。
- **新增可观测**：`/health`（探针代理）与 `runtime_status`、`/viz/api/status` 新增 `stream.{clients,limit,fps}`；`/viz` 模块信息新增「推流客户端 n / 8（20 fps）」行。
- 无接口/配置项增删（仅两处默认值调整）；`pyproject.toml` 版本 `3.5.4` → `3.5.5`（修复/完善按第三位递增）。

### 风险

- 20 fps 使编码线程负载翻倍：若同时开深度预览，弱机可能反而更卡——由抽样先行、并发闸让路、自适应降质三重限制；仍不够时按触底提示降分辨率/帧率。
- 回探会额外发起 MJPEG 请求：拿到响应头即 `abort()`，不消费流；服务端首帧异常路径立即归还名额，最坏滞留 30 s 后被 sweep 回收。
- 画质降到 78/72 档块效应可见，但只在持续超预算时发生且会自行升回，面板 `q` 值可读。
- 租约闲置判定基于 `time.time()`（与同模块 `_STREAM_IDLE_TIMEOUT_S` 同源）：系统时钟大幅回拨可能提前回收名额，后果仅为一次画面重连。
- 深度预览「忙时给上一帧」会让画面短暂滞后一帧（<1.5 s），换取不阻塞编码线程；刻意取舍，已在 docstring 写明。

### 验证

- `pytest -q` 全量：**1452 passed**（较 V3.5.4 +24），覆盖率门禁达标。
- 新增/改动测试：
  - **`tests/test_viz_sensor_view.py`（新文件，12 例）**：抽样必须发生在逐像素运算之前（1280×720 + `max_width=480` → `nan_to_num` 入参只能是 `240×427`）、PNG 头尺寸即抽样结果、`max_width=0` 不抽样、payload/meta 异常返回 None、同 `seq` 重复请求零重算、新 `seq` 必重算、并发让路拿上一帧 / 无缓存返回 None、缓存按尺寸分键、`render_stream` 走同一实现；
  - **`tests/test_adapter_stream.py::TestStreamSlotLease`（4 例）**：首帧拉取异常必须 `aclose()` 并归还名额（路由层，`raise_server_exceptions=False`）、僵尸租约在下一次申请前回收且**不重复减计数**、活跃连接每帧 touch 不被误回收、`health_snapshot`/`runtime_status` 的 `stream` 三字段随连接变化；既有 4 项名额契约（`active_streams`/Gauge 增减、`StreamLimitExceeded.limit`、503 `stream_limit_reached`）全部保持；
  - **`tests/test_builtin_scenario_sensors.py::TestOverviewQuality`（7 例）**：默认档仍 85（不为「优化」先降质）、单帧抖动不跳档、连续 8 帧超预算降 78 并落日志、`meta.quality` 随档位变化且分辨率不变、150 帧宽裕升回 85、被 `screenshot_quality=80` 夹住的档不报假变化（只报 `85→80`）、触底提示限频（60 s 内一条）；
  - **`tests/test_viz_api.py`**：新增 `test_mjpeg_fallback_is_not_terminal`（app.js 源码契约：回探调度、递增退避、探测只读响应头、成功复位、名额与 `q` 档可读），`/viz/api/status` 的 `stream` 字段与缺 `runtime_status` 时的零值降级；
  - **`tests/test_settings_env.py`**：`stream_fps` 默认值断言 10.0 → 20.0。
- `mypy src`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 真机（CARLA 0.9.16 + 该台 14700KF/4070）复测待执行：开发环境 `.venv` 未安装 `carla` 模块，20 fps 编码耗时、回探实际节奏与画面流畅度需上机核对。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.5`（页面左上角应显示 `v3.5.5`）；
2. `huntersim up` 后下发场景，日志应出现 `Overview camera attached: ... jpeg 85→78→72 adaptive, no downscale`；传感器面板 overview 行应为 **20.0 Hz** 量级；
3. `/viz`（Ctrl+F5）模块信息应出现「推流客户端 1 / 8（20 fps）」；画面提示应为「图像流（MJPEG 实时）」，元信息带 `q85`；
4. 反复刷新页面 5~6 次（模拟异常断开）后：名额读数应回落，最迟下一次申请时日志出现 `Stream slots reclaimed as stale: count=N, idle>30s`，画面不得永久停在「单帧轮询」；
5. 若确实落到单帧轮询，提示应带「· 稍后自动重试图像流」，并在 ≤80 s 内自动切回「图像流已可用，切回 MJPEG」（不必人工刷新）；
6. 勾选深度预览连续观察 2 min：环视不应再出现 `Overview encode slow`；若出现且随后有 `Overview encode adapted: jpeg quality 85→78`，说明自适应生效；若已有 `still slow at lowest jpeg quality` 提示，则按提示下调 `overview_camera` 分辨率/帧率（或用 `ADAPTER_STREAM_FPS=10` 回退）并重启。

### 分发

镜像 tag `hunter-sim:3.5.5`；`pyproject.toml` 版本 `3.5.5`；wheel / 容器版本号一致。文档四件套（`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md`）已同步。

### 待办 / 已知边界

- **未启用 GPU/硬编码路径**：RTX 4070 的 NVENC 与 `imagecodecs` 类加速未接入（会引入 CUDA 依赖与容器差异）。本版本只压单帧成本与抢核路径；若 20 fps 仍不达标，硬编码是下一候选（属功能级变更，需递增次版本号）。
- **自适应只降 JPEG 质量，不自动降分辨率/帧率**：后者需重建传感器、会打断画面与录制链路，故只给日志提示，不自动做。
- 回探依赖代理不把首个 `multipart` 块整体缓冲；被缓冲时探测走异常分支继续退避，画面不受影响（仍是单帧轮询）。
- 主视区、深度预览与日志 SSE 共用浏览器同源连接上限（HTTP/1.1 每主机 6 条）；三者同时开启时仍可能排队，属客户端限制，未在本版本处理。
- 沿用 V3.5.4 待办（原生 fail-fast 调用点未定位、自愈只在 `up` 层）与 V3.5.3 待办（VIL 模式不适用首 tick 补发、前车默认 8.0 m/s）。

---

## V3.5.6 — 502 风暴根治：两处「跨线程并发操作同一 CARLA Client」原生崩溃 + 代理/前端退避治理

**发布日期**：2026-11-10
**版本定位**：问题修复——现场日志里的 41 条 `502 Bad Gateway` 不是网关故障，而是**控制面进程两次原生崩溃**的症状。本版消除两条已定位的跨线程并发路径（场景收尾期与首个 tick 之前的进度轮询），并把「上游暂时不在」与「网关收到无效响应」在语义、状态码、退避行为上彻底分开。接口面、平台契约、录制与上行链路零改动。

### 现场（685 行日志读数）

| 时刻 | 读数 | 结论 |
|------|------|------|
| 16:14:26 → 16:14:33 | 下发 `inst-51e5…`（Town07 / 3 名 cyclist）→ `running`，轮询全 200 | 正常 |
| 16:14:33 | `Ego state unavailable (stage=actor_missing)` | 首个成功 tick 之前的窗口被命中（崩溃② 的入口条件） |
| 16:15:04 | `state: running → completed` → `restoring async world mode` → `Scenario cleanup begin: sensors=4, overview=True, participants=3, ego=True` → `stopping encoder threads` → **同秒** executor 插入 `Execution plane releasing: instance=…, runner=yes` → tick 线程继续 `stopping participant controllers` → `destroying sensors` → `destroying actors` | 释放线程与 tick 线程**同时**在动 world |
| 16:15:04 之后 | `Scenario cleanup done` **0 次**、`Execution plane released` **0 次**（`Execution plane releasing` 1 次） | 收尾被截断，进程崩在销毁 Actor 中途 |
| 16:15:11 | `Viz proxy upstream disconnected: ReadError url=https://127.0.0.1:8090/…/stop（…已返回 502…）` + 41 条 `502 Bad Gateway`（含 `POST /stop`）+ `[up] carla-manager 异常退出（code=3221226505），3s 后自动重启（第 1/4 次）` | 崩溃①：`0xC0000409` STATUS_STACK_BUFFER_OVERRUN（fail-fast） |
| 16:15:26 → 16:15:33 | 重启后就绪 → 下发 `inst-7606…`（Town06 / 2 名 walker）→ 又一轮 `stage=actor_missing` → blueprint fallback → `crossing_pedestrian-1 spawned` → **紧接一片 502** → `[up] … 异常退出（code=3221225725）… （第 2/4 次）` | 崩溃②：`0xC00000FD` STATUS_STACK_OVERFLOW |
| 16:15:48 | `Marked 1 non-terminal instance(s) as failed: adapter restarted` | 平台侧看到的只是「场景莫名失败」 |

16:15:04 → 16:15:11 的 7 s 与「旧 `join(5.0)` 超时返回 + tick 线程继续销毁」的耗时完全吻合。

### 根因（两条独立因果链，同一类错误）

carla-manager 被 CARLA/LibCarla **原生**带走时不会留下 Python traceback，`try/except`、看门狗、`up` 自愈都只能「事后拉起」，接不住现场。两条链的共同点是：**两个线程并发操作同一个 `carla.Client` 连接**（LibCarla 客户端非线程安全）。

1. **崩溃①（`0xC0000409`）— 释放路径在清理期内改世界**
   `ExecutionPlane._destroy()` 里 `runner.destroy()` → `stop()` 的 `join` 上限是 **5 s**，而现场销毁「4 个传感器 + 自车 + 3 名参与者」实测约 7 s → `destroy()` 走 deferred 分支提前返回（注释已声明「清理交给 tick 线程」），但 `release()` 随后**无条件**执行 `_restore_world_async()`：`world.apply_settings()` + `traffic_manager.set_synchronous_mode(False)` 与 tick 线程正在进行的 `actor.destroy()` 撞在同一个连接上 → fail-fast。
2. **崩溃②（`0xC00000FD`）— 非 tick 线程直读 CARLA**
   `SceneRunnerService.get_ego_state()` 的实现是 `return dict(cache) if cache else self._get_ego_state()`。缓存在**首个成功 tick** 之前是空的（日志 `stage=actor_missing` 即该窗口），于是 executor worker 线程按 `_PROGRESS_MIN_INTERVAL_S = 0.5` 的节奏直接落到 `world.get_actors()` / `get_transform()` / `get_velocity()` / `get_control()`，与 tick 线程的 `spawn_actor`（行人 + `controller.ai.walker` 的 `attach_to`）并发 → 栈溢出。
3. **症状层放大器**：崩溃到 `up` 重启完成的 10~20 s 里，`/viz` 一个页面就有 **7 路 `setInterval` 定时轮询**（状态 / 实例 / 详情 / 传感器 / 事件 / 参与者 / 预览）加上单帧截图的 `setTimeout` 续排，继续逐个撞已断开的 8090 端口，代理逐个回 502（且 502 语义本身是错的：那是「上游暂时不在」，不是「网关收到无效响应」），真正的报警被 41 条 502 淹没。

### 修复内容

- **`src/hunter_sim/scene_runner/scene_runner_service.py`（① join 上限 + deferred 语义外显）**：新增模块常量 `_RUNNER_JOIN_TIMEOUT_S = 20.0`（旧值 5 s 会在真实销毁未完时提前返回，直接制造了并发）；`stop(timeout_s=…)`、`destroy(timeout_s=…)`、`_stop_if_running(timeout_s=…)` 由 `None` 改为**返回 `bool`**（`True` = tick 线程仍持有 world，本线程不得再发任何 CARLA 请求），`destroy()` 去掉原先重复的 `thread.is_alive()` 判定；`load_scene()` 在 `_stop_if_running()` 返回 `True` 时抛 `CarlaSimulationError("scene_reload", "上一场景清理未完成（tick 线程仍在销毁 Actor），已拒绝重下发；请重新提交场景")`，不再带着未结束的销毁流程继续 `scenario.setup()`。
- **`src/hunter_sim/scene_runner/scene_runner_service.py`（② ego 只读缓存）**：`get_ego_state()` 删除 `else self._get_ego_state()` 兜底，缓存未写入时返回 `{}`。docstring 写明这是原生崩溃源头，并确立口径：**进度字段允许缺席，不允许用崩溃换读数**。
- **`src/hunter_sim/execution/plane.py`（① 释放期绝不碰 world）**：新增模块级 `_tick_thread_owns_world(runner)`（只读 `is_running`，属性异常按「不持有」处理，不阻断释放）；`_destroy()` 在 `runner.destroy()` 之后若 tick 线程仍存活 → `self._forget_cleanup_info(instance_id)` + WARNING `Execution plane release deferred: instance=%s, world left to scene tick thread (no concurrent CARLA calls)` 后 `return`，**跳过** `_restore_world_async()`（运行循环退出前已自行把世界恢复异步，不会把 CARLA 留在同步模式等 tick）；新增 `_forget_cleanup_info()`：丢弃实例的 world/TM 句柄但不发任何请求（登记必须清掉，否则长期握着失效句柄）。
- **`src/hunter_sim/probes/viz_proxy.py`（③ 状态码语义 + 熔断）**：上游「暂时不在」的三类路径（握手/首包前断开 `ReadError` 等、`ConnectError`、读响应体失败）由 **502 改 503 + `Retry-After`**；新增 `_DOWN_COOLDOWN_S = 2.0` 熔断窗口与 `_in_down_window()` / `_open_down_window()` / `_close_down_window()`（`_down_state = [到期时刻, 窗口内快速失败次数]`）：窗口内**直接快速失败，不再逐个撞已断开的端口**，窗口到期时 INFO 汇总「熔断窗口关闭：窗口内快速失败 N 次」；上游成功应答即 `_close_down_window()`；非传输类异常（代码缺陷）仍返回 502 以保留真报警；`_proxy_error()` 新增 `retry_after_s` 关键字参数下发 `Retry-After` 头。
- **`src/hunter_sim/visualization/assets/app.js`（③ 前端统一退避闸门）**：新增 `UPSTREAM_BACKOFF_MS = 2000`、`upstreamBackoffUntil` 与 `isUpstreamDown()` / `retryAfterMs()`（优先读 `Retry-After`）/ `noteUpstreamUnavailable()` / `clearUpstreamBackoff()` / `inUpstreamBackoff()` / `gate(task)`；`fetchJSON` 入口加闸门、读到 502/503/504 即进入退避、成功即清零；`bootstrap` 的 7 处 `setInterval` 全部改为 `setInterval(gate(...), …)`（共 8 个轮询入口，`startLogs` 自带 SSE 重连不重复计）；`postControl` 遇 50x 只提示 + 开启退避而**不把自己的请求静默掉**（用户动作不能被吞）；`reprobeMjpeg` 同步识别 50x；`pollScreenshot` 顶部在退避期内**仍续排 `setTimeout`**（否则控制面恢复后画面永久停住），并提示「控制面不可用，已暂停轮询（自动恢复）」。
- **`src/hunter_sim/visualization/launcher.py`（④ 可观测）**：新增 `_NATIVE_EXIT_HINTS`（`0xC0000409` 原生 fail-fast、`0xC00000FD` 栈溢出、`0xC0000005` 访问违例、`0xC000013A` CTRL+C）与 `describe_exit_code(code)`（按 32 位无符号掩码，兼容 Windows 正整数与 shell 转发的补码负数，**未知码返回空串不编造原因**）；接入 `_guard` 的三条退出提示（`异常退出` / `已退出` / 触顶「停止守护」），现场不必再对着 `code=3221226505` 查 Windows 异常码表。

### 向后兼容与行为变化

- **代理状态码语义变化（对外可见）**：控制面重启/断连期间 `/viz` 代理由 `502` 改 `503` + `Retry-After: 2`。按 502 判「网关故障」告警的平台侧规则需一并匹配 503；上游自身返回的状态码（含它自己的 5xx）仍原样透传，代理自己冒 `502`（`detail=upstream error`）只剩最后兜底分支捕获的未预期异常这一条路径。
- **`SceneRunnerService.stop()/destroy()/_stop_if_running()` 返回值由 `None` 改 `bool`**（新增 deferred 告知）。仓内唯一调用方 `ExecutionPlane` 已按新语义处理；外部自定义运行器包装若忽略返回值，行为不变（向后兼容的签名扩展）。
- **进度里的 `ego_state` 可能短暂无值**（首个成功 tick 之前、或 tick 线程尚未写入缓存）：不再退回跨线程直读。平台侧「车辆是否在动」的判读需容忍该窗口缺席（原本就是空值/零值不可信）。
- **同实例「运行中重下发」可能被拒**：上一场景 tick 线程仍在销毁 Actor 时，本次下发直接判 `failed`（`CarlaSimulationError`，operation=`scene_reload`），平台重发即可；旧版本此处会「接受下发」并在数秒内崩掉整个控制面。
- **前端在控制面不可用时会暂停只读轮询**（最长一个 `Retry-After` 窗口，默认 2 s），页面读数短暂停滞后自动恢复；用户点击类控制动作不受闸门影响。
- 无接口/配置项增删；`pyproject.toml` 版本 `3.5.5` → `3.5.6`（修复/完善按第三位递增）。

### 风险

- **join 上限 5 s → 20 s**：`release()` 最长可能阻塞 20 s（在同一引擎锁内），期间同端点的新场景下发会排队。取舍明确：**排队远比崩溃便宜**；正常收尾实测约 7 s，20 s 只是上限而非常态。
- **崩溃② 的「直接触发者」可能仍在 CARLA 侧**：`0xC00000FD` 的栈溢出发生在 LibCarla/导航内部，本版消除的是**我们能控制的前提**（并发操作同一连接）。置信度：跨线程并发是必要诱因（两次崩溃都紧贴 `stage=actor_missing` 或 `destroying actors` 窗口），但无法排除服务端另有独立缺陷；若修复后仍崩，`describe_exit_code` 给出的码 + 本版新增 WARNING 尾锚即为下一轮定位入口。
- **熔断窗口会短暂放大失败率**：窗口内的请求直接 503 而不尝试转发（最长 2 s）。这是刻意取舍——把「7 路轮询（+ 截图续排）× 20 s」的 41 条报警压成 1 条 WARNING + 1 条 INFO。
- **`_tick_thread_owns_world()` 读不到状态时按「不持有」处理**：宁可保留旧行为（恢复异步）也不让释放卡死；此时并发风险退化为原有水平，不会更差。

### 验证

- `pytest -q` 全量：**1468 passed**（较 V3.5.5 +16），覆盖率门禁达标；`mypy src/hunter_sim`：**90 source files, Success: no issues found**；`flake8 src tests`：无告警。
- 新增/改动测试：
  - `tests/test_execution_plane_lifecycle.py::TestRelease::test_release_defers_world_restore_while_tick_thread_is_cleaning`：`destroy()` 被 tick 线程接走时**必须** `world.apply_settings` 计数不变、TM 不再收 `set_synchronous_mode(False)`、`_cleanup_info` 已丢弃、实例已摘除；替身 `_Runner.destroy()` 补上真实语义（正常返回即线程已 join 退出，`destroy_deferred` 复现超时窗口）；
  - `tests/test_scene_runner_service.py::TestEgoState`：新增 `test_public_get_ego_state_never_touches_world`（`world.get_actors` 换成会抛断言的 mock，公开入口必须返回 `{}` 且一次都不触达 world）、`test_public_get_ego_state_returns_cache_copy`（返回副本，不污染 tick 线程快照）；5 项「tick 线程取数」用例改调 `_get_ego_state()`（语义归位，不再依赖崩溃路径）；
  - `tests/test_scene_runner_service.py::TestStopDestroyDeferral`（4 例）：`stop()`/`destroy()` deferred 时返回 `True` 且**不写世界设置**、`destroy()` 提前丢场景引用被禁止、`_RUNNER_JOIN_TIMEOUT_S ≥ 15 s` 的常量护栏、`load_scene()` 在 tick 线程存活时抛 `CarlaSimulationError(scene_reload)`；
  - `tests/test_probes_viz_proxy.py`：`test_connect_error_returns_502` → `test_connect_error_returns_503_with_retry_after`（503 + `Retry-After: 2`）、`test_down_window_fast_fails_without_touching_upstream`（`client.send` 只被 await 一次）、`test_upstream_response_closes_down_window`（窗口到期后首次成功应答彻底关窗、不留残余时间戳）、`test_unexpected_error_still_returns_502`（代码缺陷不得伪装成服务不可用）；新增模块级 autouse fixture 复位 `_down_state` / `_warn_state`；
  - `tests/test_viz_launcher.py`：`TestGuardAutoRestart` 断言崩溃行必须带 `0xC0000409` + `fail-fast`，新增 `test_crash_hint_is_appended_per_exit_code`（三种码 × 现场 `已退出`/`异常退出` 两条路径）、`test_clean_exit_gets_no_crash_hint`（0/未知码/非数字都不得编造原因）、`test_two_complement_form_maps_to_same_code`（补码负数同一译法）；`launcher._guard` 的「已退出」分支同步补上译码（`--no-restart` 时也要能读懂）；
  - `tests/test_viz_api.py`：新增 `test_upstream_backoff_gates_readonly_polling`（app.js 源码契约：`isUpstreamDown` 三码判定、`Retry-After` 优先、**7 处 `setInterval(gate(`**、控制动作不静默、单帧轮询退避期仍续排）；`test_terminal_instance_stops_frame_polling` 的 setInterval 断言随 `gate()` 包裹同步更新。
- 真机复测待执行：开发环境 `.venv` 未安装 `carla` 模块，原生 fail-fast / 栈溢出无法本地复现；本版按「日志锚点 + 单测护栏」定位与收口。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.5.6`（`/viz` 左上角 `v3.5.6`，浏览器需 Ctrl+F5）；
2. 下发一个带参与者的场景并等其自然结束，日志尾部必须**按顺序**出现：`Scenario cleanup done` → `Execution plane releasing: instance=…, runner=yes` → `Execution plane released: instance=…` → `World restored to asynchronous mode`（或 `Scene stopped and cleaned up`）→ `Manager idle: waiting for next scene`；
3. 若销毁确实超过 20 s，应看到 `Scene loop did not stop within 20s; deferring cleanup to the tick thread` + **`Execution plane release deferred: instance=…, world left to scene tick thread`**，随后进程**不得退出**（这是本版新增的安全出口，出现即说明崩溃① 的路径已被绕开）；
4. 重启后立刻再下发场景：若命中 `上一场景清理未完成（tick 线程仍在销毁 Actor），已拒绝重下发`，属预期（该实例判 `failed`），**等 2~3 s 重发即可**，不得再出现进程退出；
5. 人为把 carla-manager 停掉（或让控制面重启）观察 `/viz`：代理日志应只有 **1 条** WARNING（`…（已熔断 2s：窗口内直接返回 503，不再逐个撞已断开的端口）`）+ 1 条 INFO（`Viz proxy 熔断窗口关闭：窗口内快速失败 N 次`），**不再有几十条 502**；页面读数暂停 ≤2 s 后自动恢复，画面提示「控制面不可用，已暂停轮询（自动恢复）」并自行回到正常轮询；
6. 若仍有原生崩溃，`[up]` 行现在应直接给出 `异常退出（code=3221226505）（0xC0000409 原生 fail-fast，多为两个线程并发操作同一 CARLA Client 连接）`——把这一行连同**最后 20 行 INFO** 一起回传即可继续定位。

### 分发

镜像 tag `hunter-sim:3.5.6`；`pyproject.toml` 版本 `3.5.6`；wheel 与镜像 tag 按此命名手工构建。

> 注意：仓库内的 `docker/docker-compose.yml`（`hunter-sim:3.4.0`）、`docker-compose.windows.yml`（`hunter-sim:3.3.5`）与 `Makefile` 的 `IMAGE_TAG`（`3.4.0`）仍按历史值固定，**不随版本自动同步**（V3.4.x 以来一直如此）。直接 `docker compose up` 拉到的是旧镜像；本地起新版需 `docker build -f docker/Dockerfile -t hunter-sim:3.5.6 .` 并同步修正上述三处 tag（改动会直接影响现有部署，因此本版不擅自修改，仅备案）。文档四件套（`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md`）已同步。

### 待办 / 已知边界

- **原生崩溃仍只能「事后自愈」**：`up` 层的重启兜底 + 本版两条并发路径消除是**必要不充分**；彻底解法需要把 CARLA 客户端访问收敛为单线程信箱（所有 RPC 经 tick 线程串行派发），属架构级改动（需递增次版本号）。
- **不做「崩溃后自动接着跑完上一个实例」**：重启后遗留实例标 `failed`、等平台重下发，是既有恢复语义。
- **平台侧告警规则需同步**：若有按 `502` 关键字匹配的规则，应改为 `50[234]` 或直接改用 `/health` 探针；本版把「上游暂时不在」归入 503。
- **compose / Makefile 镜像 tag 长期滞后**：`docker-compose.yml`、`docker-compose.windows.yml`、`Makefile` 三处仍指旧 tag（见上方「分发」），下一版建议统一改用 `${HUNTERSIM_IMAGE}` 变量或由 `pyproject` 版本注入，避开人工同步漏改。
- 沿用 V3.5.5 待办（未接入 NVENC 硬编码、自适应只降 JPEG 质量）与 V3.5.4 待办（自愈只在 `up` 层；本版已把「原生 fail-fast 调用点」从「未定位」收敛为「两条已定位路径」）。

---

## V3.6.0 — 原生崩溃根治：CARLA 客户端访问收敛为单线程信箱（全部 RPC 经 tick 线程串行派发）

**发布日期**：2026-11-10
**版本定位**：架构级变更（按发版规则递增次版本号）。V3.5.x 一直在做「事后自愈」——逐个消除已定位的并发路径＋`up` 层重启兜底，**必要不充分**：本版把「同一时刻只有一个线程碰 `carla.Client`」从**人肉约定**变成**结构性约束**：新增 `engine/carla_mailbox.py`，每个 CARLA 端点（`host:rpc_port`）有且只有一个 owner 线程（场景 tick 线程），其余线程的 RPC 只能投递给 owner 代执行或**直接降级**，拿不到执行机会就明确失败，绝不并发操作同一连接。同时审计并堵住了剩余跨线程入口（VIL 同步循环、进度读数、天气/传感器读数的后台调用），并补齐日志与进程级可观测。

### 现场（本次 139 行日志，已是 V3.5.6 构建）

| 时刻 | 读数 | 结论 |
|------|------|------|
| 17:25:32 | 下发 `inst-e003…`（Town04 / 6 名 walker：5 名 `pedestrian_cross` + 1 名 `static`） | 行人密集场景，正是崩溃高发的「多个 `spawn_actor` + 控制器 `attach_to`」窗口 |
| 17:25:32→42 | `Loading map: Town04` → `Map 'Town04' loaded in 5615ms` → `World switched to synchronous mode (50Hz)` → `Traffic Manager switched to synchronous mode` → `Execution plane assembled: engine=127.0.0.1:2000` | 装配阶段就共存着大量面板轮询请求（第 10~47 行） |
| 17:25:42 | `Ego state unavailable (stage=actor_missing)` → `ego_transform_not_synced` → `Participant 'crossing_pedestrian-1' spawned: actor=2514` | 与 V3.5.6 日志中的崩溃前序完全一致 |
| 17:25:47 | `Viz proxy upstream disconnected: ReadError …（已返回 503…）（已熔断 2s…）` + 20 条 `503` | 上游连接当场断开（503 口径已生效，证明构建版本确实是 V3.5.6） |
| 17:25:47 | `[up] carla-manager 异常退出（code=3221225725）（0xC00000FD 原生栈溢出…），3s 后自动重启（第 1/4 次）` | **V3.5.6 两条路径消除后仍崩**——「必要不充分」的实证 |
| 17:25:51 | `Marked 1 non-terminal instance(s) as failed: adapter restarted` → `已重启并就绪` | 自愈只能「事后拉起」，接不住现场 |

关键一点：崩溃窗口内 tick 线程正在 `spawn_actor`，而 HTTP/executor 线程在同一连接上轮询读数。V3.5.6 只封死了两条**已知**路径，但只要「任何线程都能直接拿 `World`/`Actor` 对象发 RPC」这个能力存在，下一个入口就还会出现。

此外日志本身也报了两个问题：① 所有 `INFO:     …` 行（uvicorn 自带 dictConfig）没有时间戳/线程名，无法与业务日志对齐时间轴；② 旧格式根本没有线程名字段，即使怀疑跨线程也无法取证。

### 根因与设计

LibCarla 的 Python `Client`/`World`/`Actor` 均非线程安全：两个线程同时对同一连接发请求会在原生侧直接挂掉（无 traceback，只有 NTSTATUS 退出码）。因此本版的目标不是「少并发」，而是**不保留并发能力**：

```
owner（tick）线程：mailbox.run/submit 内联执行，每 tick drain() 一批
其他线程    ：mailbox.run(...) → 入队 → 等 owner drain（默认 2s）→ 超时返回 fallback
装配长事务  ：run_required(..., allow_queue=False) → 只能内联抢锁，抢不到就报错
只读降级    ：can_access_directly(op) → False 时调用方必须退到缓存/空值
```

不变式（本版逐步落实到代码，均由单测护栏固定）：

1. **一个端点一个 owner**：`claim()` 后 owner **持续持有端点锁**直到 `relinquish()`；上一个场景的 tick 线程还在推世界时，不允许对同一个 `world` 发 `load_world`/`apply_settings`。
2. **装配不排队**：`load_world` / `configure_world` / `configure_traffic_manager` / `scene_load` 均 `allow_queue=False`——绝不能把这些长事务排进**另一个场景的 tick 循环**里执行（否则两个场景生命周期互相交错）。
3. **告警不能阻止崩溃**：有缓存可退的读数路径一律用 `can_access_directly()` **直接降级**（返回 `None`/缓存快照），而不是发一条 WARNING 后继续硬撞。
4. **每 tick 消费信箱**：`_run_loop_body()` 开头与暂停分支都调 `drain()`（单批上限 `_DRAIN_BATCH=8`）。只在循环退出时 `drain()` 是错的：场景可跑几十分钟，期间排进来的调用会全部超时，信箱退化为「只能降级」。
5. **死亡 owner 可接管**：自研 `_EndpointLock`（按线程 ident 计数）在 `acquire` 时发现持有线程已死就地接管并告警；`threading.RLock` 被已退出线程持有时会永不释放， tick 线程异常退出后端点将**永久降级**。
6. **加锁顺序固定为引擎锁 → 信箱**，反向不得嵌套（避免死锁）。

### 修复内容

- **新增 `src/hunter_sim/engine/carla_mailbox.py`（架构主体）**：`CarlaMailbox`（`claim/relinquish/run/run_required/submit/drain/stats/owner_name/is_claimed/is_owner/pending`）、`can_access_directly(op)`（降级型守护）与 `require_owner(op)`（断言型守护，用于 setup/teardown/apply_settings）、`_EndpointLock`（可重入、可接管死亡持有者，busy 提示里带持有线程名）、端点级注册表 `get_mailbox(key)` / `reset_mailboxes()`、异常 `CarlaMailboxTimeout` / `CarlaThreadViolation`；严格模式 `CARLA_MAILBOX_STRICT=1|true|yes|on`（违例直接抛异常，把「进程无声消失」换成「一条 Python 异常 + 栈」）；违例告警按操作名 30s 限频并累加被抑制条数；`stats` 区分 `inline/queued/executed/timeout/dropped`（旧实现 `queued` 在入队与执行两处重复计数，会误读为「并发仍存活」）；`_inline` 抢锁超时必须返回**调用方哨兵** `fallback` 而不是 `None`（`scene_stop`/`restore_world_async` 靠它区分「没执行」与「执行了但返回空」）。
- **`src/hunter_sim/scene_runner/scene_runner_service.py`**：构造函数新增 `engine_key`（同端点共用一个信箱）与只读属性 `mailbox`；`load_scene()` 的 setup 走 `run_required(name="scene_load", timeout=_SETUP_MAILBOX_TIMEOUT_S=120.0, allow_queue=False)`，`CarlaMailboxTimeout` 包装为 `CarlaSimulationError("scene_load")`；`_run_loop()` 先 `claim(thread_name, timeout=_OWNER_CLAIM_TIMEOUT_S=10.0)`，抢不到则 ERROR `Scene loop refused to start: CARLA engine '…' is still owned by thread '…'` 并判实例失败（**不开第二个 tick 循环**），退出时按顺序 `_publish_terminal_status()` → `drain(max_tasks=32)` → `_restore_async()` → `_cleanup()` → `relinquish()`，全部落 INFO 锚点；`stop()` 拿不到端点时改为 `mailbox.submit(_teardown_world, name="scene_stop")` 交给 owner 代执行并返回 `True`（deferred）；`_actor_from_world()` / `_get_actor_count()` / `_get_ego_state()` 三个后台可达入口改用 `can_access_directly()` 降级（分别返回 `None` / `_actors_count_cache` / `dict(_ego_state_cache)`）；`_publish_sim_status()` 只读缓存不再发 RPC。
- **`src/hunter_sim/execution/plane.py`**：装配三处 CARLA 长事务全部经 `get_mailbox(lease.endpoint.key).run_required(..., timeout=_ASSEMBLY_MAILBOX_TIMEOUT_S=30.0, allow_queue=False)`；失败落入现有 `except Exception` → `ExecutionUnavailable("Failed to assemble scene runtime on engine …")` 并**释放租约**（旧行为：带着未结束的并发继续往下走）；`runner_kwargs` 默认注入 `engine_key=lease.endpoint.key`；`_restore_world_async()` 改为 `mailbox.run(..., fallback=_NOT_EXECUTED)`，未执行则 `mailbox.submit()` 投递给 owner（成功日志 `Restore world async queued for CARLA owner thread`）。
- **`src/hunter_sim/platform_adapter/executor.py`**：`_runner_ego_state()` 删除对私有 `_get_ego_state` 的回退（那条回退会从 HTTP/watchdog 线程直接对 `world`/`actor` 发 RPC）；字段允许缺席，不允许用崩溃换读数。
- **`src/hunter_sim/vil_mapper/vil_sync_service.py` + `src/hunter_sim/platform_adapter/vil.py`**：`VILSyncService` 新增 `mailbox` 参数（由 `vil.py` 传 `getattr(runner, "mailbox", None)`）；`apply_once()` 第 0 步：异线程调用直接返回 `"skipped"`（位姿缺席可恢复，并发写 `set_transform` 不可恢复）；`start_sync_loop()` 在端点已被占时抛 `CarlaSimulationError("vil_sync_loop", …)`，**结构性拒绝第二个 `world.tick()` 循环**（旧版只靠文档约束）。
- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：`setup()` 逐阶段落 INFO 锚点（`stage=blueprints` / `stage=participant_begin index=i/N id=… type=… behavior=…` / `stage=sensors spawned=i/N` / `stage=motion`）。原生崩溃不留 traceback，只能靠「最后一条日志是什么」判定崩在哪一次 `spawn_actor`；旧版只在生成**成功后**打日志。
- **`src/hunter_sim/common/metrics.py`**：新增 `huntersim_carla_mailbox_tasks_total{engine,op,result=ok|queued|timeout|dropped}` 与 `huntersim_carla_offowner_rpc_total{engine,op}`（后者**长期为 0 是本版正确性断言**，非 0 即说明还有未收口直连入口）。
- **日志（`src/hunter_sim/common/utils.py` + `src/hunter_sim/cli/main.py`）**：文本格式新增 **线程名** `[%(threadName)s]`；`_AccessLogNoiseFilter` 只降级「GET + 状态码 <400 + 面板轮询路径」并每 60s 输出一条汇总（错误、非 GET、非轮询一律保留，`HUNTER_SIM_LOG_ACCESS_POLLING=1` 可关，DEBUG 级不降噪）；新增 `_install_third_party_logging()` 把 `uvicorn` / `uvicorn.error` / `uvicorn.access` 接到统一出口（`uvicorn` 为汇聚点 `propagate=False`，子 logger 靠传播去重，并摘除旧 dictConfig 残留 handler）；**修正一个长期存在的配置缺口**：`configure_logging()` 此前从未被任何入口调用，导致 `HUNTER_SIM_LOG_LEVEL` / `HUNTER_SIM_LOG_JSON` / `HUNTER_SIM_LOG_FILE` / `HUNTER_SIM_LOG_MAX_BYTES` 与线程名、降噪规则在真实进程里全不生效——现由 `cli/main.py::_apply_logging_config()` 在 `carla-manager` / `probes` 两个服务入口调用，并以 `uvicorn.run(..., log_config=None)` 禁用 uvicorn 自带日志配置；优先级：显式 `--log-level debug` > `HUNTER_SIM_LOG_LEVEL`。
- **`src/hunter_sim/visualization/launcher.py`（进程级）**：`Launcher` 新增可注入 `port_probe`；`_relaunch()` 在 `_wait_ready()` 失败**且新进程已退出**时用 `_port_conflict_hint()` 区分「慢启动」与「残留进程占住端口」（Windows 下父进程被杀不会带走 `CarlaUE4` 孙进程），命中则输出可直接执行的 `Get-NetTCPConnection -LocalPort <port> | Select-Object OwningProcess` 提示并停止无效重试；TLS 场景不探测明文端口（避免假阳性）。
- **测试替身 `tests/mocks/carla_thread_mocks.py`（新增）**：`held_endpoint_owner(mailbox, *, name, drain)` 上下文管理器（真实线程 `claim` 后阻塞、退出前 `drain` + `relinquish`，暴露 `executed`/`claim_ok`）与 `endpoint_owner_thread_died_without_release`，供四个测试模块复用，避免每个模块各写一套“假 owner”。

### 向后兼容与行为变化

- **失败面变大（刻意）**：同一引擎上「旧场景未收尾 + 新场景下发」不再排队交错，而是直接判失败：装配报 `Failed to assemble scene runtime on engine …`（日志 `CARLA engine '…' is busy (call '…' not started within 30.0s; endpoint held by thread '…')`），tick 循环报 `Scene loop refused to start`。**平台重发即可**，代价从「整控制面带崩」降为「一次任务失败」。
- **进度字段可能短暂无值**：`actors_count` / `ego_state` 在端点被 owner 占用且尚未首帧时返回缓存快照（可能为空/旧值）；`VILSyncService.apply_once()` 异线程返回 `"skipped"`。
- **日志格式对外可见变更**：文本行新增线程名段（`[时间][级别][模块][线程][rid] 消息`）；解析日志行的外部脚本需适配。uvicorn 的 `INFO:     …` 行现在带完整前缀（不再裸输出），面板轮询成功请求会被降噪。
- **新增环境变量**：`CARLA_MAILBOX_STRICT`（严格模式，测试/排查专用）、`HUNTER_SIM_LOG_ACCESS_POLLING`（关闭访问日志降噪）；`HUNTER_SIM_LOG_JSON` / `HUNTER_SIM_LOG_FILE` / `HUNTER_SIM_LOG_MAX_BYTES` / `HUNTER_SIM_LOG_BACKUP_COUNT` 自本版起**真正生效**（之前无入口调用 `configure_logging`）。
- **`SceneRunnerService.__init__` 新增 `engine_key` 关键字参数**（缺省 `"default"`，单线程测试路径无 owner 时行为与旧版一致）；`VILSyncService.__init__` 新增 `mailbox`（默认 `None` 不拦截）。
- 无接口/平台契约变更；`pyproject.toml` 版本 `3.5.6` → `3.6.0`（架构级/功能新增按次位递增）。

### 风险

- **owner 挂锁期间同端点事务会排队或失败**：owner 在持有期间一直占端点锁，其他线程的长调用只能排队（默认 2s）或直接超时。取舍明确：**宁失败不崩溃**；`_SETUP_MAILBOX_TIMEOUT_S=120.0` 专为首次导航网格构建等长尾留了宽裕。
- **`drain()` 引入尾延迟**：每 tick 最多代执行 8 条排队调用（典型为读状态/收尾），单条超慢会吃掉该帧预算。面板轮询已全部改为读缓存，预期排队量接近 0；`stats["queued"]`/`stats["executed"]` 非零即为需继续收敛的信号。
- **严格模式会改变故障形态**：`CARLA_MAILBOX_STRICT=1` 下违例抛 `CarlaThreadViolation`（表现为任务失败而非降级），只用于排查，不得在产线常开。
- **死亡 owner 接管并非无损**：`_EndpointLock` 只能证明持有线程已不在 `threading.enumerate()` 里；若 owner 是在 C 层卡住（未退出但不可用），接管仍会等锁超时——这正是需要的保守行为。
- **本版不能保证「绝对不再崩」**：若崩溃源于 CARLA 服务端自身缺陷（如同步模式下深层递归），信箱只能保证**客户端访问串行**这个前提不再由我们破坏；届时 `huntersim_carla_offowner_rpc_total` 为 0 + 阶段锚点就是下一轮定位的入口。

### 验证

- `pytest -q -p no:randomly` 全量：**1536 passed**（较 V3.5.6 +68），覆盖率门禁达标；`mypy src/hunter_sim`：**91 source files, Success: no issues found**；`flake8 src tests`：exit 0（无告警）。
- 新增/改动测试：
  - `tests/test_carla_mailbox.py`（新增 24 例）：owner 内联不排队、非 owner 排队后由 `drain()` 代执行、超时回退到**调用方哨兵**、`allow_queue=False` 拒绝排队（`pytest.raises(CarlaMailboxTimeout, match="is busy")` 与 `match="held by thread 'Assembler'"`）、`submit()` 抢不到锁时不得谎报已投递、死亡 owner 就地接管、`require_owner`/`can_access_directly` 告警限频与严格模式抛错、注册表按端点隔离与 `stats` 语义（`queued` 与 `executed` 分开计数）；
  - `tests/test_scene_runner_service.py::TestOffOwnerReadsDegradeToCache`（6 例）：owner 占用期间 `world.get_actors` 换成会抛断言的 mock，`ego_vehicle`/`_get_actor_count`/`_get_ego_state`/`_publish_sim_status` 必须降级到缓存且**零 RPC**；`test_teardown_is_deferred_while_owner_holds_endpoint`（with 块内 0 次、owner 退出后代执行 1 次）；`test_owner_thread_still_reads_world_directly` 确保不把正常 tick 路径堵死；`TestTickLoopDrainsMailbox`（2 例）：真实 tick 线程运行中，其他线程 `mailbox.run(...)` 必须在一个帧周期内被代执行（结果等于 owner 线程名），暂停分支同样消费；
  - `tests/test_execution_plane_lifecycle.py::TestEndpointMailboxSerialization`（3 例，`_ASSEMBLY_MAILBOX_TIMEOUT_S` 压到 0.2s）：端点被占时装配明确失败并**释放租约**；`engine_key` 与端点一致；收尾在未执行时投递给 owner；
  - `tests/test_vil_sync_service.py::TestMailboxThreadGuards`（3 例）：异线程 `apply_once()` 返回 `"skipped"` 且不碰 Actor；端点被占时 `start_sync_loop()` 抛 `CarlaSimulationError("vil_sync_loop")`；owner 线程自身不受限；
  - `tests/test_common_utils.py`：`TestLogFormatterCarriesThreadName`（2）、`TestAccessLogNoiseFilter`（7）、`TestUvicornLoggingRouting`（4：接管后带时间戳/线程名、只有树根持 handler、幂等、旧 dictConfig 残留 handler 被摘除）；
  - `tests/test_cli_logging.py`（新增 12 例）：`--log-level debug` 优先于环境变量、默认 info 时让 `HUNTER_SIM_LOG_LEVEL` 生效、JSON/文件轮转参数透传、配置加载失败仍完成装配、级别别名表（含 `trace`→`DEBUG`）、两个服务子命令均以 `log_config=None` 启动 uvicorn；
  - `tests/test_viz_launcher.py::TestRelaunchPortConflictDiagnosis`（3 例）：端口被占→给出 `Get-NetTCPConnection` 可执行提示并停止重试；端口空闲→仍按「慢启动」重试；TLS 不盲探。
- 真机复测待执行：开发环境 `.venv` 未安装 `carla` 模块，`0xC00000FD` 无法本地复现；本版按「结构性约束 + 日志锚点 + 指标护栏」收口。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.6.0`（`/viz` 左上角 `v3.6.0`，浏览器 Ctrl+F5）；
2. 确认日志新格式真的生效（本版才接上入口）：业务行应为 `[时间][INFO][hunter_sim.…][SceneRunner-…][-] …`，且 `Get-Content` 里**不再出现裸 `INFO:     ` 前缀**的 uvicorn 行；
3. 重跑本版崩溃现场同款场景（Town04 / 6 名行人），必须看到 `CarlaMailbox[127.0.0.1:2000] owner claimed: SceneRunner-…` 与退出时的 `CarlaMailbox[…] owner released`；期间不断发 `/viz` 轮询也不得出现 `异常退出`；
4. 跑 `curl -s http://127.0.0.1:8090/metrics | Select-String "carla_offowner_rpc"` 与 `carla_mailbox_tasks_total`：前者**必须长期为 0**（非 0 即说明还有未收口的直连入口，把 `op` 标签值回传即可定位）；后者 `result="timeout"`/`"dropped"` 持续非零则说明排队预算不够，需继续把调用点改成只读缓存；
5. 人为在上一个场景未收尾时重下发：日志应只看到 `CARLA engine '…' is busy …` + `Failed to assemble scene runtime`，进程**不得退出**；
6. 需要进一步定位时临时开严格模式：`$env:CARLA_MAILBOX_STRICT="1"` 后重启控制面（违例会直接抛 `CarlaThreadViolation` 带栈，排查完必须关掉）；
7. 重启卡在就绪阶段且新进程已退出时，`[up]` 应直接给出 `Get-NetTCPConnection -LocalPort 2000 | Select-Object OwningProcess` 类提示（残留 `CarlaUE4` 占端口的场景）。

### 分发

镜像 tag `hunter-sim:3.6.0`；`pyproject.toml` 版本 `3.6.0`；wheel 与镜像 tag 按此命名手工构建。

> 注意：仓库内的 `docker/docker-compose.yml`（`hunter-sim:3.4.0`）、`docker-compose.windows.yml`（`hunter-sim:3.3.5`）与 `Makefile` 的 `IMAGE_TAG`（`3.4.0`）仍按历史值固定，**不随版本自动同步**（V3.4.x 以来一直如此）。本地起新版需 `docker build -f docker/Dockerfile -t hunter-sim:3.6.0 .` 并同步修正三处 tag（改动会直接影响现有部署，本版仍不擅自修改，仅备案）。文档四件套（`README.md`、`user_manual.md`、`deployment_and_operations.md`、`docs/单机部署指南.md`）已同步。

### 文档同步明细

- `README.md`：当前版本→`3.6.0` 与 V3.6.0 一句话叙述；新增「CARLA 访问线程模型」段；`engine/` 职责补 `carla_mailbox`；§7 监控新增两个指标与两个排查开关；§8 门禁基线改为 `1536 passed` / `91 个源文件`。
- `user_manual.md`：版本头→V3.6.0；新增 **§2.6 CARLA 线程模型与日志**（owner / 非 owner / 装配三态行为表、可观测与开关、日志五段格式与降噪）；§3.3 补 `is busy` 重发口径、§3.4 补降级读缓存口径；§9.2 新增两指标行；§10 新增 `is busy` 失败行；§11 FAQ 新增三问（「V3.5.6 后仍崩怎么办」/「日志格式变了」/「重启卡在就绪」）。
- `deployment_and_operations.md`：版本头→V3.6.0；§5.7 排障表新增 5 行；新增 **`### V3.5.6 → V3.6.0`** 升级章节（9 条，含升级六步核对）；§8 健康检查补信箱指标 curl。
- `docs/单机部署指南.md`：版本头与演进段补 V3.5.6 / V3.6.0；§2 新增两条可选配置（日志与线程治理、`CARLA_MAILBOX_STRICT`）；§4 新增「原生崩溃结构性消除与重启就绪提示」段；§5 冒烟新增 V3.6.0 预期四条；§9 排障表新增 5 行。
- `pyproject.toml`：`version` 3.5.6 → **3.6.0**。

### 待办 / 已知边界

- **LibCarla 原生 stdout 仍不经 formatter**：日志里的 `INFO:  Found the required file in cache! Carla/Maps/Nav/Town04.bin` 是 C++ 层直写进程 stdout，要统一格式需做 **fd 级输出泵**（子进程管道＋逐行重入 logging），风险高于收益，本版作为已知限制保留并写入文档，不擅自改动。
- **未接入信箱的存量入口**：`traffic_sim/traffic_flow_manager.py`、`engine/vehicle_blueprint_generator.spawn_hunter_se`、`engine/hunter_se_vehicle.VehicleControllerFactory/apply_state` 在仓内**无生产调用点**（仅单测调用），因此本版未改造；一旦外部脚本或服务把它们接进 HTTP 线程，必须先走 `mailbox.run()`。
- **传感器回调线程（LibCarla 自有线程）不进信箱**：`BuiltinScenario._on_sensor_data` 只做「一次性拷贝＋入有界队列」（不发 RPC，`EventDetector` 自带锁），因此不属于崩溃风险；若后续在回调里加任何 `world.*` 调用，本版守护会立即以 `carla_offowner_rpc_total` 报出。
- **多引擎并行仍靠「一个端点一个 owner」**：不同 `host:rpc_port` 完全并行；同端点串行是预期行为。
- **平台侧告警规则需同步**：沿用 V3.5.6（上游不在已改 503）；本版新增「装配 busy」失败形态，若平台按 `code` 匹配重试，建议对 `ExecutionUnavailable`/`scene_load` 失败做自动重发。
- **compose / Makefile 镜像 tag 长期滞后**（见上方「分发」），下一版建议统一改用 `${HUNTERSIM_IMAGE}` 变量或由 `pyproject` 版本注入。
- 沿用 V3.5.5 待办（未接入 NVENC 硬编码、自适应只降 JPEG 质量）。

---

## V3.6.1 — 场景结束后崩溃补修 + follow_condition_unmet 偏移计算修正

**发布日期**：2026-11-11
**版本定位**：补丁修复（第三位递增）。V3.6.0 信箱结构收口了 owner / 非 owner 两类并发，但实机验证发现两条仍可导致 `0xC0000409` 的路径：① 场景 cleanup 后 `relinquish()` 立刻释放端点锁，executor 线程紧接着访问 CARLA Client 时 LibCarla 内部线程仍有在途传感器回调未排空——两个线程并发操作同一连接；② `_warn_follow_condition_unmet()` 缺少 `_pose_not_synced` 检查，首 tick 前占位原点 `(0,0,0)` 被当作参与者真实坐标参与相对偏移计算，导致告警日志输出数百米的荒谬 ahead/left 值。

### 现场

| 时刻 | 读数 | 结论 |
|------|------|------|
| 08:28:43 | `follow_condition_unmet: lead-1(ahead=-212.9m, left=392.5m)` | lead-1 实际相对 ego 仅 ahead=18.5m，偏差来源：参与者位姿仍为占位原点 `(0,0,0)`，`_warn_follow_condition_unmet` 直接采信并与 ego 真实位置做差 |
| 08:30:21 | `CarlaMailbox[127.0.0.1:2000] owner released` | tick 线程正常释放信箱 |
| 08:30:26 | `[up] carla-manager 异常退出（code=3221226505）（0xC0000409 原生 fail-fast…）` | cleanup 后约 5s（executor 完成 artifact 上传并调用 `plane.release()`）时，LibCarla 传感器回调线程仍在往 Python callback 投帧，executor 线程对同一 Client 发 RPC，两者并发触发 fail-fast |

### 修复内容

- **`src/hunter_sim/scene_runner/scene_runner_service.py`**：`_run_loop()` 的 finally 块在 `self._mailbox.relinquish()` 之前增加 `time.sleep(_CALLBACK_DRAIN_S)`（默认 0.5s），等待 LibCarla 网络 I/O 线程把在途传感器帧投递完毕再归还端点。新增常量 `_CALLBACK_DRAIN_S = 0.5` 并附中文注释说明取舍。
- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：`_warn_follow_condition_unmet()` 补充 `_pose_not_synced` 检查——若 `_actor_spawn_point(actor)` 返回占位原点且 `_participant_spawns` 中记录的出生点不是原点，则不使用该未同步读数，改回落出生点，与 `participant_states()` 的判据对齐。

### 向后兼容

- 无接口/契约变更；`_CALLBACK_DRAIN_S` 在 owner 退出路径增加约 0.5s 延迟，场景结束后控制面回到「Manager idle」状态的时刻略晚，不影响平台下发。
- `pyproject.toml` 版本 `3.6.0` → `3.6.1`（问题修复，第三位递增）。

### 验证

- `pytest -q -p no:randomly` 全量：**1536 passed**，与 V3.6.0 基线一致（本次修复不引入新逻辑分支，通过现有回归护栏验证）；
- 关键路径测试：`TestSyncModeEgoBase::test_follow_condition_warns_when_lead_is_behind`（占位原点 lead-1 场景必须触发 `follow_condition_unmet` WARNING）通过；
- `mypy src/hunter_sim`：**91 source files, Success: no issues found**；`flake8 src tests`：exit 0。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.6.1`；
2. 跑 Town01/lead_follow 场景，等待场景自然结束，`[up]` **不应出现** `异常退出（code=3221226505）` 行；
3. 跟车场景 `follow_condition_unmet` 日志（若有）中 `lead-1(ahead=…m, left=…m)` 数值应在合理范围内（与 spawn 日志中 `relative=(ahead=…)` 量级一致，不应出现数百米）。

### 分发

镜像 tag `hunter-sim:3.6.1`；`pyproject.toml` 版本 `3.6.1`。

### 文档同步明细

- `README.md`：当前版本 → `3.6.1`，V3.6.x 条目追加补丁说明。
- `user_manual.md`：版本头 → V3.6.1；§11 FAQ 补充「场景结束后崩溃是否已修」与「follow_condition_unmet 偏移荒谬值」两问。
- `deployment_and_operations.md`：版本头 → V3.6.1；§5.7 排障表补充 V3.6.1 两行；新增 `### V3.6.0 → V3.6.1` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.6.1；§9 排障表补充 V3.6.1 两行；§5 冒烟预期补充「场景结束不应崩溃」。
- `pyproject.toml`：`version` 3.6.0 → **3.6.1**。

---

## V3.6.2 — 行人场景原生栈溢出修复（off-navmesh `go_to_location` 崩溃）

**发布日期**：2026-11-11
**版本定位**：补丁修复（第三位递增）。V3.6.0/V3.6.1 处理的是 `0xC0000409`（fail-fast）；本版修复现场新暴露的一类**不同**原生崩溃——`0xC00000FD`（原生栈溢出，`code=3221225725`），只在**行人/动物横穿**类场景复现，与信箱并发无关。

### 现场

| 时刻 | 读数 | 结论 |
|------|------|------|
| 08:44:38 | `Participant 'animal-1' spawned: actor=528 blueprint=walker.pedestrian.0001 ... world=(548.6,37.2,0.3,yaw=90) relative=(ahead=45.0m, left=-4.5m)` | 狗（`object_kind=dog`）无资产降级为行人，被放到自车前方 45m 的**路面坐标**（非人行道导航网格） |
| 08:44:38 之后 | **无任何 tick / `Walker ... crossing` / `Manager idle` 日志** | 崩在 `_setup_walker_ai` 内、tick 循环开始之前 |
| 08:44:44 | `Viz proxy timeout: ConnectTimeout` → 成片 503/504 → `[up] carla-manager 异常退出（code=3221225725）（0xC00000FD 原生栈溢出…）` | 控制面进程已被带走，探针面反代连不上 |

### 根因

`builtin_scenario._setup_walker_ai()` 把**平台下发的任意场景坐标**（行人出生点 + 几何算出的横穿目标 `_walker_destination()`）直接喂给 CARLA 原生 `controller.ai.walker.go_to_location()`。这些点不保证落在 RecastNavigation 导航网格上；对 off-mesh 点寻路会触发 CARLA 原生深层递归 → Windows 栈溢出（`0xC00000FD`），Python `try/except` 无法捕获，直接带走控制面进程。对照：`traffic_flow_manager._spawn_walkers()` 的出生点与目标点都取自 `world.get_random_location_from_navigation()`（保证在网格上），故那条路径不崩——问题只在场景运行器的行人装配路径。

### 修复内容

- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：`_setup_walker_ai()` **默认改走脚本化横穿**（`_register_scripted_walker` → 每 tick `set_transform` 纯运动学推进，不碰原生导航，行为等价且不会崩），不再对场景任意坐标调用 `controller.ai.walker.go_to_location`。新增环境变量开关 `SCENE_WALKER_AI_CONTROLLER`（默认关闭）：仅在确认行人坐标都落在导航网格上时置 `1` 才启用原生 AI 控制器（换取真实步态/避障）。新增模块级辅助 `_walker_ai_controller_enabled()` 与常量 `_WALKER_AI_CONTROLLER_ENV`，并补 `import os`。

### 向后兼容

- 无接口/契约变更。默认行为变化：场景行人由「原生 AI 导航」改为「脚本化直行横穿」，视觉行为一致（仍能过街），但无步态动画与避障；需原生步态时显式设 `SCENE_WALKER_AI_CONTROLLER=1`（自担 off-mesh 崩溃风险）。
- `traffic_flow_manager` 的背景行人仍走 `get_random_location_from_navigation()` 原生导航，不受影响。
- `pyproject.toml` 版本 `3.6.1` → `3.6.2`（问题修复，第三位递增）。

### 验证

- `pytest -q -p no:randomly` 全量：**1537 passed**（较 V3.6.1 基线 1536 +1，为新增回归用例）；
- 新增回归用例 `test_walker_defaults_to_scripted_to_avoid_offnavmesh_crash`：默认（未设开关）下 `_walker_ai_controllers == []`、`_walker_controllers == []`、`_scripted_walkers` 命中 1，锁死「不再对场景坐标调用原生 `go_to_location`」；
- 原 3 条断言 AI 控制器的用例（`test_walker_crossing_uses_ai_controller` / `test_walker_speed_not_capped_at_1_4` / `test_boarding_targets_parked_vehicle`）改为显式 `monkeypatch.setenv("SCENE_WALKER_AI_CONTROLLER", "1")` 后通过。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.6.2`；
2. 重下发 `SCN-2054-AC-DOG-L4`（动物穿行 / `sudden_cross`）场景，行人/狗降级为 walker 后应看到 `Walker 'animal-1' scripted crossing: ...` 日志，且 `[up]` **不再出现** `异常退出（code=3221225725）`；
3. 若需原生行人步态，确认坐标都在导航网格上后设 `SCENE_WALKER_AI_CONTROLLER=1`。

### 分发

镜像 tag `hunter-sim:3.6.2`；`pyproject.toml` 版本 `3.6.2`。

### 文档同步明细

- `README.md`：当前版本 → `3.6.2`，V3.6.x 条目追加补丁说明。
- `user_manual.md`：版本头 → V3.6.2；§11 FAQ 补充「行人/动物场景原生栈溢出」问答。
- `deployment_and_operations.md`：版本头 → V3.6.2；§5.7 排障表补充 V3.6.2 行；新增 `### V3.6.1 → V3.6.2` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.6.2；§9 排障表补充 V3.6.2 行；§5 冒烟预期补充「行人场景不应原生栈溢出」。
- `pyproject.toml`：`version` 3.6.1 → **3.6.2**。

---

## V3.6.3 — 脚本化行人被占位原点瞬移修复（动物横穿「看不到」）

**发布日期**：2026-11-11
**版本定位**：补丁修复（第三位递增）。V3.6.2 把场景行人默认改为脚本化横穿后，崩溃消失，但暴露同源的**位姿未同步**缺陷：动物不再出现在横穿画面里，面板显示其「视区外数百米 / 0.0 m/s」。

### 现场

| 时刻 | 读数 | 结论 |
|------|------|------|
| 09:17:58 | `Walker 'animal-1' scripted crossing: speed=1.50 m/s from=(548.6,37.2) to=(548.6,47.7)` | 脚本化横穿已登记（V3.6.2 生效，不再崩溃） |
| 09:17:58 | `Event detected: [trigger_reached] Trigger reached: distance < 39 (actual=0.000)` | t=0 自车↔行人距离读到 **0.000**（占位原点假读数） |
| 09:19:xx | 面板 `animal-1 ... 0.0 m/s 后 476.9 / 右 35.0 479.1 m 视区外` | 行人不在自车前方 45m，而在世界原点附近 |

### 根因

`scene_runner_service._run_loop_body()` 里 `scenario.tick()`（含 `_advance_scripted_walkers`）**先于** `world.tick()` 执行。同步模式下首 tick 前 Actor 的 `get_transform()` 返回**占位原点 (0,0,0)**（V3.5.3/V3.6.1 已记录的同源现象）。`_advance_scripted_walkers` 未做未同步判据，直接以 `(0,0,0)` 为起点朝目标 `(548.6,47.7)` 推进 → `set_transform` 把行人从真实出生点 (548.6,37.2) **瞬移到世界原点**，再横穿整张地图。`_relative_gaps()` 同样在首 tick 前把自车与参与者都读成原点，`euclidean=0` 误触发 DISTANCE 事件（`actual=0.000`）。

### 修复内容

- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - `_ScriptedWalker` 新增 `spawn` 字段（登记时的真实出生点）；`_register_scripted_walker` 写入 `spawn=spawn_point`。
  - `_advance_scripted_walkers()`：推进前判据——读数落在占位原点而登记的出生点不在原点时**跳过本 tick**（不 `set_transform`、不置 `done`），等位姿同步后再走。与 `_pose_not_synced` 同口径。
  - `_relative_gaps()`：自车读数判为未同步时本 tick 不产出距离度量；逐个参与者跳过占位原点读数，消除 `actual=0.000` 误触发。

### 向后兼容

- 无接口/契约变更。仅纠正「首 tick 前占位读数被当真值」的错误行为：行人保持在真实出生点横穿、距离事件不再在 t=0 误触发。
- `pyproject.toml` 版本 `3.6.2` → `3.6.3`（问题修复，第三位递增）。

### 验证

- `pytest -q -p no:randomly` 全量：**1538 passed**（较 V3.6.2 基线 1537 +1，为新增回归用例）；flake8 exit=0；mypy no issues。
- 新增回归用例 `test_scripted_walker_not_teleported_by_placeholder_origin`：占位原点读数下 `_advance_scripted_walkers` **不得** `set_transform`（行人不被瞬移到原点）；位姿同步后从真实出生点沿横穿方向推进、x 基本不变。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.6.3`；
2. 重下发 `SCN-2054-AC-DOG-L4`（动物穿行）场景：自车前方约 45m 应看到动物横向穿过路面，面板 `animal-1` 距离回到数十米量级、不再「视区外几百米」；
3. `trigger_reached ... actual=0.000` 不再在 t=0 出现。

### 分发

镜像 tag `hunter-sim:3.6.3`；`pyproject.toml` 版本 `3.6.3`。

### 文档同步明细

- `README.md`：当前版本 → `3.6.3`，V3.6.x 条目追加补丁说明；测试计数 1537 → 1538。
- `user_manual.md`：版本头 → V3.6.3；§11 FAQ 补充「行人/动物横穿看不到」问答。
- `deployment_and_operations.md`：版本头 → V3.6.3；§5.7 排障表补充 V3.6.3 行；新增 `### V3.6.2 → V3.6.3` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.6.3；§9 排障表补充 V3.6.3 行；§5 冒烟预期补充「动物应在自车前方横穿」。
- `pyproject.toml`：`version` 3.6.2 → **3.6.3**。

---

## V3.7.0 — 动物/行人穿行语义对齐：带符号纵向加速度 + sudden_cross 时机化窜入 + 横穿终点离路

**发布日期**：2026-11-11
**版本定位**：功能变更（第二位递增）。V3.6.3 后动物已能横穿，但对照场景语义仍有三处偏差——面板加速度恒正（实为三维模长）、`sudden_cross` 被近似成「起步即匀速横穿」（丢失「突然」时机）、横穿终点落在行车道中间（行人 done 后杵在自车行驶线上，TM 持续刹车把自车卡在低速）。本版逐项对齐。

### 现场

| 现象 | 读数/日志 | 结论 |
|------|-----------|------|
| 面板「加速度一直为正、速度卡在 0.35」 | `ego_state.acceleration` 取 `\|acceleration\|` 三维模长 | 恒 ≥0，把横向/垂向分量与制动都显示成正值，误导为「一直加速」 |
| 鬼探头「不突然」 | `scene_mapping_warning code=unresolved_param:crossing_speed`；`scripted crossing: speed=1.50` | `sudden_cross→PEDESTRIAN_CROSS`，起步即以步速匀速横穿，无等待/窜入 |
| 自车低速爬行 | `from=(548.6,37.2) to=(548.6,47.7)`，终点仅越自车线 6m | 行人停在行车道内，TM 避让持续刹车 |

### 变更内容

- **`src/hunter_sim/scene_runner/scene_runner_service.py`**：`_acceleration_magnitude` → `_longitudinal_acceleration(vehicle, yaw_rad)`，把加速度投影到自车前向单位向量 `(cos(yaw), sin(yaw))`，得到**带符号纵向加速度**（加速为正、制动为负，忽略含重力的 z 分量）；`ego_state["acceleration"]` 与 `sim_telemetry.acceleration` 随之上行，面板显示口径修正。
- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - `_trigger_metrics` 的事件度量 `acceleration_ms2` 同样改为沿自车前向的带符号投影——顺带修正 `emergency_brake`（判据 `< -3.0`）此前因恒正模长**永不触发**的问题。
  - **sudden_cross 时机化窜入**：`_ScriptedWalker` 新增 `mode`/`waiting`/`trigger_distance_m`/`dash_speed_ms`；`_register_scripted_walker` 按 `participant.source_behavior_type == "sudden_cross"` 走 `dash` 模式；`_advance_scripted_walkers` 在自车水平距离进入 `_SUDDEN_CROSS_TRIGGER_M`（15m）前保持在出生点不动，到位后以 `_SUDDEN_CROSS_DASH_SPEED_MS`（4.5 m/s）快速窜入。实时位姿未同步时不判定（沿用 V3.6.3 占位原点判据）。
  - **横穿终点离路**：`_walker_destination` 新增 `_crossing_offset`——沿横穿方向用 `get_waypoint(project_to_road=True)` 逐点探测路面，越过最靠外仍在路面的点后加 `_CURB_CLEARANCE_M`（3m）余量，确保终点落在对向路缘外；无法读图时退回「至少跨过自车车道 + 余量」的几何估算。`_setup_walker_ai` 调用处补传 `world`。

### 向后兼容

- **接口/契约无字段增删**，但有两处**语义变更**：
  1. 面板/`sim_telemetry`/事件度量的 `acceleration` 由「三维模长」改为「带符号纵向分量」——读数会由恒正变为可正可负，制动为负。
  2. `sudden_cross` 参与者由「起步即匀速横穿」改为「等待自车接近再快速窜入」，画面上行人会先伏在路缘、自车临近时冲出。
- `pyproject.toml` 版本 `3.6.3` → `3.7.0`（功能变更，第二位递增、第三位归零）。

### 验证

- `pytest -q` 全量：**1541 passed**（较 V3.6.3 基线 1538 +3 新增用例）；flake8 exit=0；mypy no issues。
- 新增/调整用例：
  - `test_sudden_cross_dash_waits_for_ego_then_dashes`：自车 60m 外不推进（保持等待），接近到 6m 后以窜入速度冲出。
  - `test_crossing_offset_clears_wide_road` / `test_crossing_offset_falls_back_without_map`：宽路面下终点越出路面；无地图退回几何下限。
  - `test_ego_state_reads_ego_actor_attribute`：加速度断言改为带符号纵向分量（`yaw=90°`、`accel=(0,-2,9.81)` → `-2.0`，z 被忽略）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.7.0`；
2. 重下发 `SCN-2054-AC-DOG-L4`（动物穿行）：面板加速度制动时转负、速度随自车加速正常上升；动物先伏在路缘、自车临近时快速窜过并离开路面，不再卡在低速；
3. 日志中 `Walker 'animal-1' scripted sudden-dash crossing ... [wait until ego<15m then dash 4.5m/s]` 为 sudden_cross 生效标志。

### 分发

镜像 tag `hunter-sim:3.7.0`；`pyproject.toml` 版本 `3.7.0`。

### 文档同步明细

- `README.md`：当前版本 → `3.7.0`，追加 V3.7.0 能力条目；测试计数 1538 → 1541。
- `user_manual.md`：版本头 → V3.7.0；FAQ 补充「加速度恒正 / 自车卡在低速 / sudden_cross 不突然」问答。
- `deployment_and_operations.md`：版本头 → V3.7.0；§5.7 排障表补充 V3.7.0 行；新增 `### V3.6.3 → V3.7.0` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.7.0；§9 排障表补充 V3.7.0 行；§5 冒烟预期补充「sudden_cross 等待后窜入、终点离路」。
- `pyproject.toml`：`version` 3.6.3 → **3.7.0**。

---

## V3.7.1 — 纵向加速度改前向速度时间导数（消除近静止抖动尖峰）+ SIL 卡低速可观测性

**发布日期**：2026-11-11
**版本定位**：问题修复 / 功能完善（第三位递增）。V3.7.0 把加速度从「三维模长」改为「沿航向带符号投影」，方向正确，但仍直接采信 CARLA `get_acceleration()` 的**瞬时物理读数**：自车近乎静止/低速抖动时，逐帧速度抖动除以 `dt` 会得到 ±数 m/s² 的无意义尖峰（现场表现为「速度 0.03、加速度 6.2」），且 `emergency_brake` 判据 `< -3.0` 会被抖动误触。本版改用**前向投影速度的时间导数 + 一阶低通**，并补一条 SIL「卡低速」归因日志。

### 现场

| 现象 | 读数 | 结论 |
|------|------|------|
| 面板加速度 6.22 / 5.69 / 7.77，但速度只有 0.03 / 0.42 / 0.70 m/s | `ego_state.acceleration` 取 `get_acceleration()` 沿航向投影 | 瞬时物理值在近静止时被数值抖动主导，与「车几乎没动」自相矛盾 |
| 自车全程 ~0.68 m/s 爬行（期望 3.0） | 位置 x 由 503.56→536.47（48.4s）→576.44（106.8s） | 真实低速，非显示问题；根因需运行时定位（TM 保守 vs 物理卡滞） |
| 面板「加速度」来源确认 | `visualization/assets/app.js` 读 `ego_state.acceleration` | V3.7.0 改动确已接入面板，问题在取数口径而非接线 |

### 变更内容

- **`src/hunter_sim/scene_runner/scene_runner_service.py`**：
  - `_longitudinal_acceleration(vehicle, yaw)`（投影 `get_acceleration()`）→ `_update_longitudinal_accel(vel, yaw_rad, delta_seconds)`：对**前向投影速度** `fwd = vel·(cos yaw, sin yaw)` 做时间差分 `a = Δfwd/Δt`，再经一阶低通 `a = α·raw + (1-α)·a_prev`（`_ACCEL_EMA_ALPHA = 0.5`）。匀速/停车≈0、加速为正、制动为负；首帧无历史返回 0。
  - `_get_ego_state(delta_seconds=0.02)` 新增步长入参，tick 主循环按 50Hz 传 `delta_seconds`；主循环起始重置估计器（`_accel_prev_fwd`/`_accel_ema`），避免沿用上场景速度历史造成首帧假尖峰。
  - `_publish_sim_telemetry` 改读 `_ego_state_cache`，不再重复调 `_get_ego_state`（否则一 tick 内估计器被推进两次、同一步长差分两次）。
- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - `_trigger_metrics` 的事件度量 `acceleration_ms2` 同步改为前向速度时间导数 + 低通（口径与面板/遥测一致），使 `emergency_brake` 不再被瞬时抖动误触；新增实例态 `_accel_prev_fwd`/`_accel_ema` 并在 `setup()` 重置。
  - **SIL 卡低速可观测性**：新增 `_warn_ego_speed_stuck()`（每 tick 调用）——自车实际速度连续 >4s 低于期望（`initial_speed_ms`）的 40% 时，每 15s 打一条 WARNING，附 `throttle`/`brake`、脚本化行人 `mode/waiting` 状态、`tm_managed` 数与 `autopilot`，用于区分「TM 为避让人/车而低速（brake 高）」与「物理卡滞/坡道/碰撞（throttle 高却不动）」。

### 向后兼容

- **接口/契约无字段增删**；`acceleration` 语义由「瞬时物理投影」细化为「前向速度的平滑时间导数」——读数更贴近真实纵向加/减速度，近静止时回到 ~0 而非抖动尖峰。
- `pyproject.toml` 版本 `3.7.0` → `3.7.1`（问题修复，第三位递增）。

### 验证

- `pytest -q` 全量：**1542 passed**（较 V3.7.0 基线 1541 +1 新增用例）；flake8 exit=0；mypy no issues。
- 新增/调整用例：
  - `test_acceleration_is_smoothed_velocity_derivative`：首帧 0；`vel.y` 由 0→-0.08（`dt=0.02`、`yaw=90°`）→ `raw=-4.0`、EMA=`-2.0`（制动为负、无抖动尖峰）。
  - `test_ego_state_reads_ego_actor_attribute`：加速度断言改为「首帧无历史 → 0.0」。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.7.1`；
2. 重下发 `SCN-2054-AC-DOG-L4`：面板「加速度」在自车近乎静止时回到 ~0（不再是 6~7），加速为正、鬼探头自车制动时为负；
3. 若自车仍长期低速，观察日志 `ego_speed_stuck: desired=3.0 actual=... (throttle=.. brake=..) scripted_walkers=...`——`brake` 高且行人 `wait` 多为 TM 避让，可据此判断是否需要调整行人等待位姿或 TM 策略；`throttle` 高却不动多为物理/坡道/碰撞卡滞。

### 分发

镜像 tag `hunter-sim:3.7.1`；`pyproject.toml` 版本 `3.7.1`。

### 文档同步明细

- `README.md`：当前版本 → `3.7.1`，追加 V3.7.1 条目；测试计数 1541 → 1542。
- `user_manual.md`：版本头 → V3.7.1；加速度口径说明补充「前向速度时间导数（平滑）」；FAQ 补充「加速度显示大值但车没动」「自车卡低速如何归因」。
- `deployment_and_operations.md`：版本头 → V3.7.1；§5.7 排障表补充 V3.7.1 行；新增 `### V3.7.0 → V3.7.1` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.7.1；§9 排障表补充 V3.7.1 行；§5 冒烟预期补充「加速度近静止回到 ~0」。
- `pyproject.toml`：`version` 3.7.0 → **3.7.1**。

---

## V3.8.0 — SIL 直道自车确定性纵向控制（绕开 Traffic Manager 速度环极限环）

**发布日期**：2026-11-11
**版本定位**：功能变更（第二位递增）。V3.7.1 新增的 `ego_speed_stuck` 归因日志在实机运行中定位到 SIL 自车「卡低速」的真正根因：**Traffic Manager 在 50Hz 同步模式下对自车速度环存在油门/刹车极限环**——`throttle=0.85 ↔ brake=0.70` 反复交替、净速度仅 ~0.7 m/s、IMU 纵向出现 ±15~22 m/s² 剧烈抖动，且**在行人尚有 33 m、仍 `wait` 未窜入时就已发生**（排除「为避让行人」）。本版对直道场景改用**确定性纵向控制**（P + 巡航前馈）接管自车、解除 TM，弯道/复杂路况仍交 TM。

### 现场（V3.7.1 实机日志 + 面板）

| 现象 | 读数 | 结论 |
|------|------|------|
| 自车全程净速度 ~0.7 m/s（期望 3.0），位置 503→542 单调缓行 | `ego_speed_stuck` 15 条：`throttle=0.85`↔`brake=0.70` 交替 | TM 速度环极限环，非行人避让（首条 t=4s 时行人 33 m 外 `wait`） |
| 面板加速度 7.30/5.85/3.86 与 IMU `加速度x` −14.6/−22.7/+7.4 一致 | 前向速度时间导数（V3.7.1 平滑后） | V3.7.1 加速度取数正确，读数反映的是**真实剧烈抖动**，非测量假象 |
| 场景结束 `destroying actors` 后 `0xC0000409` 原生崩溃、`up` 自动重启 | 日志 L146–L182 | teardown 窗口仍有并发 CARLA Client 访问残留（本版未涵盖，列入后续） |

### 变更内容

- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - `_configure_ego_motion(world)` 新增 `world` 入参，autopilot 场景先经 `_resolve_ego_drive_mode(world)` 决策：直道→`_enable_deterministic_ego_drive`（`set_autopilot(False)` + 确定性纵向控制），否则维持 TM。
  - `_road_is_straight(world)`：沿自车出生车道 `get_waypoint` 逐段（步长 4 m、探测 40 m）累计航向变化，超过 8° 判为弯道；地图/`get_waypoint` 缺失或异常按「非直道」处理（**向后兼容**：无 `get_waypoint` 的 Mock/旧客户端不会误切入确定性控制）。`carla.Location` 构造在导入失败时回退轻量对象，便于隔离测试。
  - `_apply_ego_manual_speed` 升级为确定性速度控制器：以**前向投影速度**为反馈，`error>死区` 给 `throttle=clamp(前馈+Kp·error)`、`error<-死区` 给 `brake=clamp(Kb·|error|)`、稳态保留巡航前馈油门（`_EGO_SPEED_KP=0.6 / _EGO_SPEED_FEEDFORWARD=0.12 / _EGO_BRAKE_GAIN=0.8 / _EGO_SPEED_DEADBAND=0.15`），消除 coast-down 往复。
  - `_reapply_post_spawn_controls_once` 在确定性模式（`_ego_deterministic`）下跳过 TM 补发，避免首 tick 后把 autopilot 又打开。
  - **运维开关**：场景参数 `ego_drive_mode` 或环境变量 `HUNTER_SIM_EGO_DRIVE`（`auto`|`tm`|`manual`）可强制驱动方式，`auto` 为默认（直道 manual、其余 tm）。

### 向后兼容

- 默认 `auto`：仅**直道**自车由 TM 改由确定性控制驱动；弯道、`autopilot=False`、无 `get_waypoint` 的环境行为不变。设 `HUNTER_SIM_EGO_DRIVE=tm` 可整体回退到 V3.7.1 的 TM 驱动。
- 面板/遥测/事件度量口径不变（沿用 V3.7.1 前向速度时间导数）。
- `pyproject.toml` 版本 `3.7.1` → `3.8.0`（功能变更，第二位递增）。

### 验证

- `pytest -q` 全量：**1548 passed**（较 V3.7.1 基线 1542 +6 新增用例）；flake8 exit=0；mypy no issues。
- 新增用例（`tests/test_builtin_scenario.py::TestDeterministicEgoDrive`）：
  - `_road_is_straight` 恒航向→True、递增航向→False；
  - 直道 `_configure_ego_motion` → `_ego_deterministic=True`、`set_autopilot(False)`、`_ego_manual_speed=3.0`、未写 TM 期望速度；
  - `HUNTER_SIM_EGO_DRIVE=tm` 与弯道均保持 TM（`desired_speeds[ego]=3.0`）；
  - 确定性控制器三区：低于期望油门>前馈且无制动、高于期望零油门有制动、稳态保持巡航前馈。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.8.0`；
2. 重下发 `SCN-2054-AC-DOG-L4`：日志应出现 `ego_drive_mode=deterministic_straight: 直道检测通过…已解除 TM`；自车应平稳加速到期望 3.0 m/s，`ego_speed_stuck` 不再刷屏，面板加速度在无真实加减速时回到 ~0；
3. 若仍需回到旧行为对比：`set HUNTER_SIM_EGO_DRIVE=tm` 重启控制面。

### 分发

镜像 tag `hunter-sim:3.8.0`；`pyproject.toml` 版本 `3.8.0`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.0`，追加 V3.8.0 条目；测试计数 1542 → 1548。
- `user_manual.md`：版本头 → V3.8.0；补充 SIL 自车驱动方式（直道确定性纵向控制 / 弯道 TM）与 `HUNTER_SIM_EGO_DRIVE` 开关；FAQ 补充「自车卡低速油门刹车振荡」。
- `deployment_and_operations.md`：版本头 → V3.8.0；§5.7 排障表补充 V3.8.0 行；新增 `### V3.7.1 → V3.8.0` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.0；§9 排障表补充 V3.8.0 行；§5 冒烟预期补充「直道自车平稳到期望速度、`ego_drive_mode=deterministic_straight`」。
- `pyproject.toml`：`version` 3.7.1 → **3.8.0**。

---

## V3.8.1 — 封死 teardown 并发窗口（0xC0000409 原生崩溃）+ 事件制动接入自车减速

**发布日期**：2026-11-11
**版本定位**：问题修复 + 功能完善（第三位递增）。修掉 V3.8.0 明确遗留的「场景结束 `destroying actors` 后 `0xC0000409` 原生崩溃」，并把 V3.8.0 确定性控制的副作用（横穿/跟车场景自车不再由 TM 避让）补齐——把平台事件 `ev-*.action_type=brake` 接入自车减速。

### 现场（V3.8.0 实机日志）

| 现象 | 定位证据 | 根因 |
|------|----------|------|
| 场景 completed 后 cleanup 全部成功、`owner released`（L127, 08:30:21），5s 后控制面进程 `code=3221226505`（0xC0000409）崩溃、`up` 自动重启 | L116–L150：崩溃发生在 owner **已释放之后**的收尾窗口 | tick 线程 `relinquish()` 释放端点锁后，`can_access_directly` 对「无 owner」直接放行、调用方随后**不持锁**裸发 `world.get_actors()` RPC；HTTP/viz 轮询线程与 executor 释放线程并发操作同一 `carla.Client` → 原生 fail-fast |
| `Scene event actions (仅留存不执行)` + 跟车场景自车不因前车制动减速 | L104/L111：`ev-1:emergency_brake->brake`、`follow_condition_unmet` | 确定性纵向控制解除 TM 后，自车不再由 TM 避让前车/窜出物，事件 `brake` 动作历史仅留存不执行 |

### 变更内容

- **`src/hunter_sim/engine/carla_mailbox.py`**：新增 `direct_call(fn, *args, name, timeout, fallback)`——只读兜底类 CARLA 调用的**串行执行**入口：有存活他人 owner 时降级返回 `fallback`（不撞正在 tick 的连接），无 owner 时**先获取端点锁再发 RPC**（owner 线程重入计数、异线程互斥串行），彻底封死 teardown 窗口的并发裸发。
- **`src/hunter_sim/scene_runner/scene_runner_service.py`**：三处「`can_access_directly` 判定后裸发 RPC」的只读兜底改走 `direct_call`——`_actor_from_world`（`world.get_actors(ego_fallback)`）、`_get_actor_count`（`world.get_actors(count)`）、`_get_ego_state`（`actor.get_transform(ego_state)`）；拿不到端点时分别降级为 `[]`/缓存计数/缓存位姿。
- **`src/hunter_sim/scene_runner/event_detector.py`**：`update_scene_triggers` 返回本 tick **越沿新触发**的事件定义列表（原返回 `None`，向后兼容）。
- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - `tick` 捕获 `update_scene_triggers` 返回值并调用新增 `_apply_scene_event_actions(fired)`。
  - `_apply_scene_event_actions`：`action_type` 命中 brake/stop/decelerate 关键字（`_is_ego_brake_action`）且**处于确定性控制**时，置 `_ego_event_brake_ms`（默认目标 0 m/s 停车，可用 `action_parameters.target_speed[_ms]` 覆盖）；TM 托管时仅记 `deferred_to_traffic_manager`（避让仍由 TM 负责）。
  - `_apply_ego_manual_speed`：事件制动触发后以 `_ego_event_brake_ms` 为目标减速，**达到目标后保持制动**（`_EGO_BRAKE_HOLD=0.3`）而非巡航前馈油门，避免停稳后被重新推进。

### 向后兼容

- 只读兜底语义不变（能读则读、不能读降级为缓存），仅把「裸发 RPC」改为「持端点锁发 RPC」。
- 事件制动**只在 V3.8.0 直道确定性控制下生效**；TM 托管、`autopilot=False` 场景行为不变；仍可用 `HUNTER_SIM_EGO_DRIVE=tm` 整体回退。
- `pyproject.toml` 版本 `3.8.0` → `3.8.1`（问题修复，第三位递增）。

### 验证

- `pytest -q` 全量：**1556 passed**（较 V3.8.0 基线 1548 +8）；flake8 exit=0；mypy no issues。
- 新增用例：
  - `tests/test_carla_mailbox.py::TestDirectCall`：无 owner 内联执行、有存活 owner 降级 `fallback`、**8 线程并发直读串行（任何时刻最多 1 个在发 RPC）**、owner 线程重入不死锁；
  - `tests/test_builtin_scenario.py::TestDeterministicEgoDrive`：brake 仅在确定性模式接车、非制动动作不接管、`target_speed` 解析、事件制动三区（前进→零油门强制动、停稳→保持制动）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.8.1`；
2. 重下发跟车/横穿场景：直道确定性控制下日志应出现 `scene_event_action ego_brake: event=ev-1 ... 自车减速目标 0.0 m/s`，自车对前车紧急制动自动减速并停稳；
3. 场景结束不再出现 `0xC0000409`（`owner released` 后收尾窗口内多线程只读均经端点锁串行）。

### 分发

镜像 tag `hunter-sim:3.8.1`；`pyproject.toml` 版本 `3.8.1`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.1`，追加 V3.8.1 条目；测试计数 1548 → 1556。
- `user_manual.md`：版本头 → V3.8.1；FAQ 补充「场景结束偶发原生崩溃已修复」与「事件制动驱动自车减速」。
- `deployment_and_operations.md`：版本头 → V3.8.1；排障表补充 V3.8.1 行；新增 `### V3.8.0 → V3.8.1` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.1；排障表补充 V3.8.1 行；冒烟预期补充「事件 `brake` 驱动自车减速、场景结束不再崩溃」。
- `pyproject.toml`：`version` 3.8.0 → **3.8.1**。

---

## V3.8.2 — 修复事件制动与等待型横穿的互锁死锁（危险物在路径内才制动）

**发布日期**：2026-11-11
**版本定位**：问题修复（第三位递增）。修掉 V3.8.1 事件制动接入后在 `sudden_cross`（鬼探头/动物突然窜出）场景引入的**互锁死锁**：自车被过早刹停、行人永远等不到自车靠近，整场双方冻结。

### 现场（V3.8.1 实机日志 + /viz 截图）

| 现象 | 定位证据 | 根因 |
|------|----------|------|
| 自车整场 0.00 m/s、位置不变；动物整场 0.0 m/s 伏在路缘（前 38.1/右 4.5）不窜出；`ego_speed_stuck` 从 4s 刷到 214s | L95 `scripted sudden-dash … [wait until ego<15m then dash]`；L117 `Trigger reached: distance < 39 (actual=38.905)`（t≈1.3s）；L118 `ego_brake -> 自车减速目标 0.0`；L119+ `throttle=0.00 brake=0.30` | 平台条件「动物进入车道且距自车低于阈值」被映射为**纯欧氏距离** `distance<39`，丢掉了「进入车道」合取项：动物还在路缘（横向 4.5m、未进车道）时即越沿触发→V3.8.1 立即把自车刹停到 0；而 `sudden_cross` 要等自车 <15m 才窜出→自车被刹停在 38.9m 永远到不了 15m→**互锁死锁** |
| 场景「completed/passed=True」但实际什么都没发生 | L142–L159：时长耗尽自然结束 | 死锁下无碰撞/无越界，判据空转通过，掩盖了行为缺陷 |

### 变更内容

- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - 新增常量 `_EGO_BRAKE_LANE_HALF_M=2.0`（事件制动「在路径内」横向半宽）。
  - 新增 `_hazard_in_ego_path()`：是否存在**前方且 |横向|≤半宽**的参与者（跳过占位原点读数）。
  - 新增 `_ego_event_brake_active()`：事件越沿触发只「武装」`_ego_event_brake_ms`；仅当 `_hazard_in_ego_path()` 为真才返回制动目标，否则返回 `None`（恢复巡航）。
  - `_apply_ego_manual_speed` 改以 `_ego_event_brake_active()` 为事件制动输入：等待型横穿伏在路缘时不刹停、窜入车道才减速、横穿离开后恢复巡航。
  - `_warn_ego_speed_stuck` 在事件制动生效期间**不告警**（主动停车不是「卡低速」，避免误归因 TM 避让）。
  - `_apply_scene_event_actions` 日志/文案更新为「目标进入自车行驶路径后才制动」。

### 向后兼容

- 事件制动仍**只在直道确定性控制下生效**；TM 托管场景行为不变（`deferred_to_traffic_manager`）。
- 跟车场景前车本就在车道内（横向≈0），事件触发即制动，行为与 V3.8.1 一致；仅「触发源尚未进入自车路径」的情形不再过早刹停。
- 不改对外接口、不新增环境变量；`pyproject.toml` 版本 `3.8.1` → `3.8.2`。

### 验证

- `pytest -q` 全量：**1560 passed**（较 V3.8.1 基线 1556 +4）；flake8 exit=0；mypy no issues。
- 新增/调整用例（`tests/test_builtin_scenario.py::TestDeterministicEgoDrive`）：路缘等待不制动且恢复巡航、窜入车道才制动、身后目标不制动、横穿离开后解除制动；原「停稳保持制动」用例补「危险物在路径内」前置。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.8.2`；
2. 重下发 `SCN-2054-AC-DOG-L4`：自车应**先平稳加速接近**（不再 t≈1.3s 即刹停），动物在自车 <15m 时窜入车道，自车随即减速避让；`ego_speed_stuck` 不再整场刷屏；
3. 动物横穿离开后自车恢复巡航；场景结束仍无 `0xC0000409`（V3.8.1 修复保持）。

### 分发

镜像 tag `hunter-sim:3.8.2`；`pyproject.toml` 版本 `3.8.2`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.2`，追加 V3.8.2 条目；测试计数 1556 → 1560。
- `user_manual.md`：版本头 → V3.8.2；FAQ 补充「事件制动与等待型横穿互锁死锁已修」。
- `deployment_and_operations.md`：版本头 → V3.8.2；新增 `### V3.8.1 → V3.8.2` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.2；排障表补充 V3.8.2 行；冒烟预期补充「自车先接近、动物窜出才制动」。
- `pyproject.toml`：`version` 3.8.1 → **3.8.2**。

---

## V3.8.3 — 确定性控制补车道保持转向（修复直道判定后弯道把自车甩出路外）

**发布日期**：2026-11-11
**版本定位**：问题修复（第三位递增）。修掉 V3.8.2 实机暴露的**自车冲出路外物理卡滞**：直道判定只保证出生点前 40m 是直道，而确定性控制的转向固定为初始值，地图后续弯道无横向控制，自车沿直线冲上草地后 `throttle=1` 却 `0 m/s` 整场卡死。

### 现场（V3.8.2 实机日志 + /viz 截图）

| 现象 | 定位证据 | 根因 |
|------|----------|------|
| 自车先正常接近/制动（V3.8.2 互锁死锁已修），但随后偏离车道冲上草地、最终整场 0 m/s | 截图 t=35.9s 自车贴左路肩、t=46.4s 完全在草地上；日志 `ego_speed_stuck … throttle=1.00 brake=0.00 actual=0.00`（物理卡滞而非制动） | 确定性纵向控制只控油门/刹车，`steer` 固定 `_ego_initial_steer`(=0)；`_road_is_straight` 仅探出生点前 40m，Town06 后续弯道无横向控制→自车沿直线冲出路外 |
| `ego_speed_stuck` 归因文案误导（提示 TM 避让/物理卡滞二选一） | 实为「off-road 后物理卡滞」，与 TM 无关 | 缺少车道保持，自车根本不在路上 |

### 变更内容

- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - 新增常量 `_EGO_LANE_LOOKAHEAD_M=10.0`（纯追踪前视）、`_EGO_LANE_WHEELBASE_M=2.9`、`_EGO_LANE_MAX_STEER_RAD=0.7`（steer=1 对应前轮转角）、`_EGO_LANE_STEER_INTERVAL_S=0.1`（转向重算间隔）。
  - `setup` 注入 `self._world`、`cleanup` 置空；新增转向缓存 `_ego_lane_steer` / `_ego_lane_steer_age_s`。
  - 新增 `_lane_keep_steer(delta)`：按 0.1s 间隔重算（降低 `get_waypoint` RPC 频率），间隔内保持上次转向。
  - 新增 `_compute_lane_keep_steer()`：地图 waypoint 取前视点，按自行车模型纯追踪（`curvature=2·sin α/Ld`、`steer=atan(wheelbase·curvature)/max_steer`）算 -1~1 转向；地图/接口缺失退回初始转向。
  - `_apply_ego_manual_speed` 在**确定性模式**下 steer 改用车道保持；非确定性（纯 manual）仍用初始转向。

### 向后兼容

- 仅确定性模式启用横向车道保持；TM 托管与纯 manual 行为不变。
- 无 `get_waypoint` 的 Mock/旧客户端退回初始转向（与 V3.8.0 直道判定同样的容错）。
- 不改对外接口、不新增环境变量；`pyproject.toml` 版本 `3.8.2` → `3.8.3`。

### 验证

- `pytest -q` 全量：**1566 passed**（较 V3.8.2 基线 1560 +6）；flake8 exit=0；mypy no issues。
- 新增用例（`tests/test_builtin_scenario.py::TestDeterministicEgoDrive`）：左/右弯转向符号、直道零转向、无地图回退初始转向、确定性模式控制指令 steer 来自车道保持、非确定性保持初始转向。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.8.3`；
2. 重下发 `SCN-2054-AC-DOG-L4`：自车接近→动物窜出制动→横穿离开恢复巡航，且**全程保持在车道内过弯**，不再冲上草地/物理卡滞；
3. `ego_speed_stuck` 不再因 off-road 刷屏；场景结束仍无 `0xC0000409`（V3.8.1 修复保持）。

### 分发

镜像 tag `hunter-sim:3.8.3`；`pyproject.toml` 版本 `3.8.3`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.3`，追加 V3.8.3 条目；测试计数 1560 → 1566。
- `user_manual.md`：版本头 → V3.8.3；FAQ 补充「确定性控制弯道冲出路外已修」。
- `deployment_and_operations.md`：版本头 → V3.8.3；新增 `### V3.8.2 → V3.8.3` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.3；排障表补充 V3.8.3 行；冒烟预期补充「全程车道内过弯」。
- `pyproject.toml`：`version` 3.8.2 → **3.8.3**。

---

## V3.8.4 — 控制平滑/制动滞回 + 成功判据接入评估（修画面抖动、近距擦碰假通过、面板速度误显）

**发布日期**：2026-11-11
**版本定位**：问题修复 + 功能完善（第三位递增）。针对 V3.8.3 实机（inst-df9c1572…）与 /viz、平台场景页逐项比对暴露的四类问题：①环视画面自车抖动；②事件制动在横穿边界抖振导致近距擦碰（trigger `actual=0.050`）却 `passed=True`；③脚本化行人面板速度恒 0；④平台成功判据（`min_safe_distance`/`max_speed_deviation`）未接入评估。

### 现场与根因（V3.8.3 实机日志 + /viz + 平台场景页）

| 现象 | 定位证据 | 根因 |
|------|----------|------|
| 环视画面自车抖动 | /viz 主视区自车/背景高频微颤；确定性控制油门/刹车/转向为 bang-bang 阶跃 | 控制输出无低通，阶跃激励悬架俯仰/侧倾（环视相机刚性挂自车） |
| 近距擦碰却 passed=True | 日志 `trigger_reached distance<39 (actual=0.050)`（自车与动物仅 5cm）；平台 `min_safe_distance=4.25` | `executor._evaluate` 硬编码 `min_distances=[]`、`speed_limit_ms=10`，`success_criteria` 存而不用 |
| 动物面板 0.0 m/s 却在移动 | /viz 交通参与者 animal-1 `speed=0.0` 但 ahead/left 持续变化 | 脚本化行人用 `set_transform` 推进，`get_velocity()` 恒 0 |
| 制动↔巡航高频切换 | 横穿物在 2m 横向半宽边界来回穿越 | 事件制动门控无滞回 |

### 变更内容

- **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
  - 新增常量 `_EGO_BRAKE_RELEASE_HALF_M=3.0`（制动释放滞回半宽）、`_EGO_CTRL_EMA_ALPHA=0.35`（控制输出低通）、`_MAX_MIN_DISTANCE_SAMPLES=20000`。
  - `_hazard_in_ego_path` 改带滞回锁存 `_ego_brake_latched`：未锁存用进入半宽 2.0，锁存后用释放半宽 3.0 且要求仍在前方，越界/落后再解锁。
  - `_apply_ego_manual_speed` 确定性模式下对油门/刹车/转向输出一阶低通（抑制悬架阶跃抖动）；非确定性不变。
  - 新增 `_participant_speed_ms`：脚本化行人报脚本有效速度（等待/到达=0、dash 用窜入速度），非脚本仍读物理速度；`participant_states` 改用之。
  - `_trigger_metrics` 累积 `min_distance_samples`（自车-参与者最小欧氏距离），供评估判定 `min_safe_distance`；setup/cleanup 重置新增状态。
- **`src/hunter_sim/scene_runner/scene_runner_service.py`**：新增 `min_distance_samples` 属性透传场景采样。
- **`src/hunter_sim/eval_service/evaluation_engine.py`**：`evaluate_scene` 新增可选 `min_safe_distance_m` / `max_speed_deviation_ms` 判据；`passed` 叠加逐项达标；`success_criteria` 增加阈值与 `min_safe_distance_ok` / `max_speed_deviation_ok` 布尔。
- **`src/hunter_sim/platform_adapter/executor.py`**：`_evaluate` 消费 `extra_params.success_criteria` 与 `runner.min_distance_samples`；速度偏差基准改场景期望初速（替代硬编码 10 m/s）。

### 场景内容 vs 仿真实现差距（逐项核对）

| 平台配置 | 仿真实现 | 状态 |
|----------|----------|------|
| 自车模型 HUNTER_SE | 蓝图缺失回退 `vehicle.tesla.model3`（挂载按包围盒换算） | 遗留（需装 hunter_se 蓝图） |
| 动物 dog / sudden_cross | 资产缺失回退 `walker.pedestrian`；wait-then-dash 语义保留 | 遗留（资产）+ 语义已对齐 |
| 动物速度 5 m/s | 夹取 [0.3,4.0]→4.0；dash 阶段 4.5 | 平台语义夹取（告警已留） |
| 偏移 (45,-4.5)、yaw 90° | 相对自车出生点叠加 world=(548.6,37.2) | 对齐 |
| 事件 ev-1「进入车道且距离<阈值」 | 映射为纯距离越沿（车道合取丢失）；V3.8.2 起制动另加在路径内门控 | 部分对齐（触发仍纯距离） |
| 成功判据 4.25 / 1.15 / 禁撞 | V3.8.4 起接入评估 | **本版已修** |
| 天气 云1/其余0 | WeatherManager custom | 对齐 |
| 生成点 (0,0,0) 占位 | 替换为地图有效车道出生点 | 对齐（占位语义） |

### 面板指标异常核对（/viz）

- animal-1 `speed=0.0` 却移动：**本版已修**（改报脚本有效速度，dash 显 4.5）。
- rgb/depth 实测 8.6/7.1 Hz 低于标称 30：编码/带宽瓶颈（自适应 jpeg 已启用），非数据错误；lidar 18 Hz 与 ROS2 标称 10 Hz 为传感器原生 vs 桥接降频两种口径。
- ROS2 已发布全 0：rclpy 未安装、桥接未启用，预期。
- 自车加速度 -3.69 与 IMU x 0.322 口径不同（面板为纵向投影低通，IMU 为比力含重力分量），非错误。
- 碰撞 0 / 车道侵入 0：无接触/未越线，正确；近距擦碰改由 `min_safe_distance` 判据捕获（本版）。

### 向后兼容

- 判据参数可选：未下发时退回文档默认（`meets_targets`），旧场景/测试行为不变。
- 控制低通与制动滞回仅确定性模式；TM 托管与纯 manual 不变。
- 不改对外接口、不新增环境变量；`pyproject.toml` 版本 `3.8.3` → `3.8.4`。

### 验证

- `pytest -q` 全量：**1576 passed**（较 V3.8.3 基线 1566 +10）；flake8 exit=0；mypy no issues。
- 新增用例：制动滞回保持/释放、低通首 tick 与收敛、非确定性不平滑、脚本行人速度、最小车距采样（`TestV384SmoothingHysteresisAndMetrics`）；评估 `min_safe_distance`/`max_speed_deviation` 达标与超标（`TestEvaluationEngine`）。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.8.4`；
2. 重下发 `SCN-2054-AC-DOG-L4`：画面抖动应明显减轻；动物横穿时自车停稳待其完全离开（横向>3m）再恢复，不再 5cm 擦碰；
3. 面板 animal-1 速度 dash 阶段应显 4.5 m/s；
4. 若仍近距擦碰，`eval.json` / 平台 `success_criteria_result.min_safe_distance_ok=false` → `passed=false`（不再假通过）。

### 分发

镜像 tag `hunter-sim:3.8.4`；`pyproject.toml` 版本 `3.8.4`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.4`，追加 V3.8.4 条目；测试计数 1566 → 1576。
- `user_manual.md`：版本头 → V3.8.4；FAQ 补充「画面抖动/近距擦碰假通过/行人速度误显已修」。
- `deployment_and_operations.md`：版本头 → V3.8.4；新增 `### V3.8.3 → V3.8.4` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.4；排障表补充 V3.8.4 行；冒烟预期补充「抖动减轻/不再假通过」。
- `pyproject.toml`：`version` 3.8.3 → **3.8.4**。

---

## V3.8.5 — TM 托管收尾顺序修复 + 跟车误报抑制 + speed_change 事件动作（修 cyclist 群场景 teardown 0xC0000409、卡低速误报、事件动作被忽略）

**发布日期**：2026-11-11
**版本定位**：问题修复 / 功能完善（patch）。针对 V3.8.4 实机回传的 **Town07 三骑行者（cyclist）群场景**（TM 托管、自车期望 15 m/s）日志暴露的三类缺陷：收尾原生崩溃、跟车被误报为卡滞、`speed_change` 事件动作只留存不执行。

### 现场（inst-4a56…，Town07，3×cyclist constant_speed 4 m/s，ego TM autopilot 15 m/s）

| 日志锚点 | 现象 | 判定 |
|---|---|---|
| L109→L110→L115→L149 | `restoring async world mode` → `cleaning up` → `destroying actors (participants=3)` → `code=3221226505 (0xC0000409)` | **收尾崩溃**：先恢复异步使 TM/世界在独立线程自动 tick，再销毁 TM 托管 Actor → 并发 fail-fast |
| L63/64/65/68… | `ego_speed_stuck desired=15 actual≈4.09 throttle≈0.2 brake=0` 持续刷 | **误报**：TM 正常跟随 4 m/s 前车（actual≈lead），非物理卡滞 |
| L54 | `ev-1:custom->speed_change` | **契约缺口**：仅 brake/stop/decelerate 关键字被消费，`speed_change` 被静默忽略 |
| L61/62/70-98 | `trigger distance<1 actual=0.14~1.0` 反复越沿 | 自车与骑行者近距（<1 m）；事件本应减速却未执行 |

### 根因

1. **teardown 顺序**：`scene_runner_service` 循环退出与 `_teardown_world` 均「先 `_restore_async()` 再 `_cleanup()`」。恢复异步后 TM 切异步并在自有线程 tick，此时销毁仍被 TM 登记的 Actor（本场景 ego+3 cyclist 全 TM 托管）与 TM 线程并发 → LibCarla fail-fast。V3.8.1 的 `direct_call` 只封了「只读兜底裸发 RPC」窗口，未覆盖此「异步恢复先于销毁」顺序窗口。
2. **跟车误报**：`_warn_ego_speed_stuck` 只比较 desired 与 actual，未识别「TM 跟车时 actual≈前车速度」属预期行为。
3. **speed_change 未消费**：`_apply_scene_event_actions` 仅匹配 `_EGO_BRAKE_ACTION_KEYWORDS`，`speed_change` 既不制动也不改期望速度。

### 变更

- `scene_runner/scene_runner_service.py`：**收尾顺序反转**——循环退出与 `_teardown_world` 改为「先 `_cleanup()`（仍同步、TM 不 tick）销毁 Actor，再 `_restore_async()`」；日志改 `cleaning up scenario resources while synchronous` → `restoring async world mode`。
- `scene_runner/builtin_scenario.py`：
  - `cleanup()` 销毁 Actor 前新增「releasing Traffic Manager control」阶段：对 ego+全部参与者 `set_autopilot(False)` 并清空 `_tm_managed`，双保险解除 TM 登记。
  - `_warn_ego_speed_stuck()`：非确定性（TM）模式下新增 `_tm_lead_speed()`（复用 `_relative_gaps` 前车判定），`abs(actual-lead)≤1.0` 判为跟车 → 重置计时不告警。
  - 新增 `_EGO_SPEED_CHANGE_KEYWORDS=(speed_change,change_speed,set_speed,adjust_speed)` + `_is_ego_speed_change_action()` + `_apply_ego_speed_change()`：从 `action_parameters` 的 speed/target_speed/desired_speed/speed_ms/value 取目标速度；确定性改 `_ego_manual_speed`、TM 改 `set_desired_speed`；缺省/负值告警忽略。

### 验证

- 全量 `pytest`：**1583 passed**（1576 + 7 新增）。
- 新增单测：`TestV385TmTeardownFollowingAndSpeedChange`（cleanup 先 set_autopilot(False) 再 destroy、TM 跟车不告警/无前车仍告警、speed_change TM/确定性/缺参 3 例）+ `TestV385TeardownOrder`（`_teardown_world` 先 cleanup 再 restore_async）。
- `flake8` exit=0；`mypy` Success（2 源文件）。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.5`（`pip show hunter-sim` 核版本）。
2. 重下发 Town07 cyclist 群场景：收尾日志应为 `cleaning up … while synchronous` → `destroying actors` → `releasing Traffic Manager control` → `restoring async world mode`，**不再 0xC0000409**。
3. TM 跟随 4 m/s 前车时**不再刷 `ego_speed_stuck`**；若平台 ev-1 带 speed_change 参数，日志出现 `scene_event_action ego_speed_change … -> 期望速度 X m/s`。

### 分发

镜像 tag `hunter-sim:3.8.5`；`pyproject.toml` 版本 `3.8.5`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.5`，追加 V3.8.5 条目；测试计数 1576 → 1583。
- `user_manual.md`：版本头 → V3.8.5；FAQ 补充「TM 群场景收尾崩溃/跟车误报/speed_change 已修」。
- `deployment_and_operations.md`：版本头 → V3.8.5；新增 `### V3.8.4 → V3.8.5` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.5；排障表补充 V3.8.5 行；冒烟预期补充「TM 群场景收尾不崩溃」。
- `pyproject.toml`：`version` 3.8.4 → **3.8.5**。

---

## V3.8.6 — 路口直行优先 + 评估采样保留 + 物理卡滞停油保护（修 Town01 自车冲出路外楔死、近距接触仍 passed=True）

**发布日期**：2026-11-11
**版本定位**：问题修复 / 功能完善（patch）。V3.8.5 实机回传 Town01 三动物（cattle→walker sudden_cross）场景：收尾已不崩溃（V3.8.5 生效），但自车在路口被车道保持甩出路外物理楔死（throttle=1.00/actual=0.00 刷 170s），且与动物近距接触（trigger actual=0.788 < 平台阈值 4.25）仍 `passed=True`。

### 现场（inst-6775…，Town01，3×animal sudden_cross，ego 确定性 3 m/s）

| 日志/截图锚点 | 现象 | 判定 |
|---|---|---|
| L131→L151 | `ego_speed_stuck desired=3 actual=0.00 throttle=1.00 brake=0.00` 刷 170s | **物理楔死**：自车冲出路外顶住地形/障碍，油门全开却不动 |
| /viz 自车 (344.16,322.39)、steer=-0.720 | 自车 y 偏离出生轴 123m、硬左转向 | **路口分支误选**：lane-keep 取 `waypoint.next()[0]`，路口首分支为左转→纯追踪把自车甩离直线路径 |
| L134 + L170 | `trigger distance<39 actual=0.788` 但 `passed=True` | **假通过回归**：`cleanup()` 清空 `min_distance_samples`，而评估在 cleanup 之后读→空采样→inf→判据放行 |
| L154→L165 | 同步 cleanup→release TM→restore async，无崩溃 | V3.8.5 收尾修复**已验证生效** |

### 根因

1. **路口分支误选**：`_compute_lane_keep_steer` 用 `ahead[0]` 作前视点；路口 `next()` 返回多分支，首分支可能为左/右转→纯追踪产生大转向（-0.72）把自车甩出路外→物理楔死。
2. **评估采样被 cleanup 清空**：V3.8.4 在 `cleanup()` 重置 `min_distance_samples=[]`，但 `executor._evaluate` 在 cleanup 之后才读 `runner.min_distance_samples`→空→`safety.min_distance_m=inf`→`min_distance_ok=True`→近距接触假通过。
3. **楔死后仍全油门**：确定性控制无「油门高却不动」保护，throttle=1 空转楔死整场。

### 变更

- `builtin_scenario._compute_lane_keep_steer`：路口多分支改取**与当前航向夹角最小**者（直行优先），不再盲取 `ahead[0]`。
- `builtin_scenario.cleanup`：**不再清空** `min_distance_samples`（评估在 cleanup 后读）；新场景由 `setup()` 重置。
- `builtin_scenario._apply_ego_manual_speed`：新增物理卡滞保护——`throttle>0.5 且 current<0.1` 持续 `_EGO_PHYS_STUCK_S=3.0`s → 停油 + 保持制动（`_EGO_BRAKE_HOLD`）并落 `ego_physical_stuck` WARNING；速度恢复后自动复位。

### 验证

- 全量 `pytest`：**1586 passed**（1583 + 3 新增）。
- 新增单测 `TestV386IntersectionBranchSampleRetentionAndWedgeGuard`：cleanup 保留采样、路口直行优先（ahead[0]=左转仍选直行）、楔死保护停油保持制动。
- `flake8` exit=0；`mypy` Success。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.6`。
2. 重下发 Town01 animal 场景：自车应**沿直行车道过路口**（不再硬左甩出路外、不再 y 偏移百米）；若仍楔死，3s 后应见 `ego_physical_stuck` 并停油（不再 throttle=1 刷整场）。
3. 与动物近距接触（<4.25m）时 `success_criteria_result.min_safe_distance_ok=false` → `passed=false`（不再假通过）。

### 分发

镜像 tag `hunter-sim:3.8.6`；`pyproject.toml` 版本 `3.8.6`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.6`，追加 V3.8.6 条目；测试计数 1583 → 1586。
- `user_manual.md`：版本头 → V3.8.6；FAQ 补充「路口甩出路外/楔死/近距接触假通过已修」。
- `deployment_and_operations.md`：版本头 → V3.8.6；新增 `### V3.8.5 → V3.8.6` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.6；排障表补充 V3.8.6 行；冒烟预期补充「路口直行/不再假通过」。
- `pyproject.toml`：`version` 3.8.5 → **3.8.6**。

---

## V3.8.7 — 场景语义对齐三项待办（participant_states 补 source_behavior_type + 消费 action_semantics 标记 + 产物直传接入 SOP）

**发布日期**：2026-11-11
**版本定位**：问题修复 / 功能完善（patch）。落地《HunterSim场景语义对齐方案》（HunterCore docs）登记的三项 HunterSim 待办：两项代码修复/完善 + 一项接入配置登记（非代码缺陷）。不改对外接口、不新增环境变量（`.env.example` 补的是既有 `CloudSettings.jwt_token` 的模板占位）。

### 待办 1：participant_states 补 source_behavior_type（面板回显平台原始行为标签）

- **现象/根因**：重下发 `SCN-2054-AC-HRD` 后 `/viz` 参与者面板只显内部映射行为 `pedestrian_cross`，看不到平台原始标签 `sudden_cross`。映射层 `TrafficParticipantConfig.source_behavior_type` 已保留 `sudden_cross`，根因在仿真端上报/展示链路：`participant_states` 写行未带该字段、面板只回显内部行为值；平台下发侧无配合项。
- **变更**：
  - `scene_runner/builtin_scenario.py`：`participant_states` 写行补 `source_behavior_type`（取参与者配置原值）。
  - `visualization/assets/app.js`：行为列优先回显 `source_behavior_type`（旧载荷无此字段回落 `behavior`），行 tooltip 追加内部映射行为。
  - `visualization/assets/index.html`：表头「期望行为」→「行为标签」（title 说明平台原始标签语义）。
  - `scene_runner/scene_runner_service.py` / `visualization/routes.py`：docstring 字段列表同步。
- **验收**：重下发 `SCN-2054-AC-HRD` 后面板「行为标签」列回显 `sudden_cross`。

### 待办 2：消费 action_semantics 标记（防御性，当前行为不变）

- **语义背景**：平台 V1.27.0+ 下发载荷**顶层** `action_semantics=expectation_only`（与 `spawn_semantics` 并列）表示事件动作是评估基线而非指令；替自车执行期望动作会使评估 oracle 恒真。
- **变更**（按标记分支、留痕，不改变现有确定性接管行为）：
  - `scene_runner/scene_config.py`：`SceneConfig` 新增 `action_semantics` 字段（空 = 旧平台未声明，按历史行为处理）。
  - `platform_adapter/scene_mapper.py`：新增 `_action_semantics` 助手（归一化大小写/空白；未知值告警 `action_semantics_unknown:<value>` 并保留原值；缺省不猜版本），`map_scene_config` 接入并写入 `extra_params.platform_scene_config` 与 `mapping_report`。
  - `scene_runner/builtin_scenario.py`：`_log_scene_expectations` 按标记三分支落日志（`expectation_only` / 未识别 / 未声明）；`_apply_scene_event_actions` 对命中 brake/speed_change 的事件在 `expectation_only` 下追加 `scene_event_action expectation_baseline` 留痕，后续执行逻辑完全不动。
- **验收**：日志出现 `Scene action semantics: expectation_only…`；事件制动/变速接管行为与 V3.8.6 完全一致（单测钉死 `_ego_event_brake_ms` 仍被武装）。

### 待办 3：仿真节点产物直传（接入配置，非代码缺陷）

- **现象/根因**：平台 result 的 `download_url` 下载报 `NoSuchKey`。`ArtifactManager` 预签名直传链路（presign→PUT→complete）代码完备，但节点未配 `HUNTER_CORE_JWT_TOKEN` 时按 best-effort 跳过（日志「HUNTER_CORE_JWT_TOKEN 未配置，产物仅落本地」），预签名地址指向的对象从未上传。
- **变更**（配置与文档，无代码改动）：
  - `.env.example`：补 `HUNTER_CORE_JWT_TOKEN=` 及注释（client_id 与 node_id 同值、可复用注册/心跳令牌、禁用 admin 登录 Token、TTL 7 天）。
  - `deployment_and_operations.md`：新增 §5.10 产物直传三步接入 SOP + §5.7 排障行。
- **接入三步**：① 管理员签发服务令牌（client_id 与 node_id 同值以对齐 owner 绑定，已有注册/心跳令牌可复用；禁用 admin 登录 Token 的 V1.23.6 约定）→ ② 节点配 `HUNTER_CORE_GATEWAY_URL` + `HUNTER_CORE_JWT_TOKEN` 并重启 → ③ 重下发。
- **验收**：result 的 `download_url` 直接 200 下载、不再 `NoSuchKey`。
- **易踩点**：令牌 TTL 7 天过期需重签；预签名 host 依赖平台 `MINIO_PUBLIC_ENDPOINT` 从仿真机可达。

### 验证

- 全量 `pytest`：**1597 passed**（1586 + 11 新增）；覆盖率门禁复测 **83.48%**（≥80%）。
- 新增单测：`TestV387ParticipantLabelAndActionSemantics`（6 例：写行两字段、三分支语义日志、`expectation_baseline` 留痕且制动接管不变）、`TestActionSemantics`（4 例：留存+报告/缺省不猜/未知告警/归一化）、viz actors 透传（1 例）。
- `flake8` exit=0；`mypy` Success（91 源文件）。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.7`（`pip show hunter-sim` 核版本）。
2. 重下发 `SCN-2054-AC-HRD`：`/viz` 参与者面板「行为标签」列应显 `sudden_cross`（行悬停见 `pedestrian_cross`）；日志出现 `Scene action semantics: expectation_only`（旧载荷为 `未声明`），事件制动/变速行为与 V3.8.6 一致。
3. 产物直传（需管理员/部署机配合）：按《部署与运维指南》§5.10 签发服务令牌 → 节点 `.env` 配 `HUNTER_CORE_GATEWAY_URL` + `HUNTER_CORE_JWT_TOKEN` → 重启 `huntersim up` → 重下发；result 的 `download_url` 应直接 200 下载。

### 分发

镜像 tag `hunter-sim:3.8.7`；`pyproject.toml` 版本 `3.8.7`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.7`，追加 V3.8.7 条目；测试计数 1586 → 1597，覆盖率基线 82.7% → 83.5%。
- `user_manual.md`：版本头 → V3.8.7；参与者面板改「行为标签」说明；FAQ 补充「面板行为标签/NoSuchKey 直传接入」「action_semantics 日志含义」。
- `deployment_and_operations.md`：版本头 → V3.8.7；§5.7 补 NoSuchKey 排障行；新增 §5.10 产物直传接入 SOP；新增 `### V3.8.6 → V3.8.7` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.7；排障表补充 V3.8.7 两行（行为标签/NoSuchKey）；冒烟预期补充 V3.8.7 bullet。
- `.env.example`：补 `HUNTER_CORE_JWT_TOKEN=` 及接入注释。
- `pyproject.toml`：`version` 3.8.6 → **3.8.7**。

---

## V3.8.8 — 卡滞 latch 自锁修复 + 速度偏差判据双边化（实机 SCN-2085 暴露）

**发布日期**：2026-11-12
**版本定位**：问题修复（patch）。V3.8.7 实机验收（动物穿行 SCN-2085-AC-HRD-L4）确认待办 1/2 通过后，暴露两个存量缺陷：自车 0 m/s 冻结 214s（V3.8.6 卡滞保护自锁）却仍 `passed=True`（偏差判据单边）。

### 缺陷 A：物理卡滞 latch 自锁（冻结整场）

- **现象**：`18:20:10 ego_physical_stuck: throttle=1.00 却 actual=0.00` 后，`ego_speed_stuck …throttle=0.00 brake=0.30` 持续刷屏到 214s 场景结束；期间动物已 done 并离开行驶路径（横向 5.6m > 释放半宽 3.0m，事件制动已正确释放），自车仍不动。
- **根因**：V3.8.6 卡滞保护的复位/恢复检查嵌在「`throttle>0.5 且 current<0.1`」门内：latch 后施加 `brake=0.30` 使 `current` 恒 0，而恢复行驶时 `throttle` 由 P 控制器重算（目标 3.0、current≈0 → 仍 >0.5）——两个方向的复位条件都不可达，形成**自锁死锁**：保护机制把自己焊死在保护态。
- **变更**（`scene_runner/builtin_scenario.py`）：
  - latch 态改为**优先判定的周期探测状态机**：`current ≥ _EGO_PHYS_STUCK_CLEAR_MS(0.3)` 即解除并落 `ego_physical_stuck_recovered` INFO（恢复判定不再受原门条件限制）；未恢复时每 `_EGO_PHYS_STUCK_PROBE_INTERVAL_S(5.0)` 释放制动、给 `_EGO_PHYS_STUCK_PROBE_THROTTLE(0.6)` 探 `_EGO_PHYS_STUCK_PROBE_S(1.0)`，落 `ego_physical_stuck_probe` WARNING；真楔住时窗口到期自动回锁、下个间隔再探。
  - **危险物仍在行驶路径（事件制动生效）时绝不探测**，避免顶着制动给油冲撞参与者（与 V3.8.2 互锁修复口径对齐）。
  - latch/探测日志附 `_nearest_actor_summary()`（最近 Actor 距离/前瞻/横向），区分「顶住障碍」与「空转打滑/路外」两类根因。
  - 新常量 `_EGO_PHYS_STUCK_LATCH_MS=0.1`（沿用旧语义）与探测/滞回阈值；新状态字段 `_ego_phys_stuck_latched_at_s/_next_probe_at_s/_probe_until_s`（`__init__` + `setup()` 重置）。

### 缺陷 B：速度偏差判据单边（停驶假通过）

- **现象**：自车 0 m/s 冻结 87% 时长，`Instance completed: passed=True`。
- **根因**：`eval_service/evaluation_engine.py` 的 `max_speed_deviation = max(0, max_speed − speed_limit)` 只抓超速侧；冻结时 `max_speed(3.0) ≤ limit(3.0)` → deviation=0 → `speed_deviation_ok=True`。与 V3.8.4「空采样=达标」同类：「没测到超速」被当成「没违规」。
- **变更**：
  - `evaluate_scene` 新增可选参 `desired_speed_ms`；仅当下发 `max_speed_deviation_ms` **且**给出期望速度时启用欠速侧：`_post_ramp_avg_speed` 取排除起步窗口（`_EVAL_SPEED_RAMPUP_S=5.0`s）后的平均速度，`underspeed_deviation = max(0, desired − avg)`，偏差取过/欠两侧较大者；ramp 窗口内无采样（短场景）则跳过，不误伤。
  - `success_criteria` 新增 `overspeed_deviation_ms` / `underspeed_deviation_ms` 明细供报告与排障。
  - `platform_adapter/executor._evaluate` 透传 `desired_speed_ms=initial_speed_ms`（>0 才传）。
  - 实机场景复算：avg≈0.1 → deviation≈2.9 > 1.15 → `passed=false`；正常短暂停驶（如 60s 巡航中停 6s）deviation≈0.5 < 1.15 不误伤。

### 验证

- 全量 `pytest`：**1605 passed**（1597 + 8 新增）；覆盖率门禁复测 **83.46%**（≥80%）。
- 新增单测：`TestV388StuckProbeRecovery`（3 例：探测恢复解除/真楔住窗口到期回锁且下轮已排定/事件制动在路径不探测）、`TestV388BilateralSpeedDeviation`（5 例：冻结复算失败/正常不误伤/未传期望退回单边/短场景跳过/ramp 过滤）。
- `flake8` exit=0；`mypy` Success（91 源文件）。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.8`。
2. 重下发动物穿行场景：若再发生卡滞，日志应每 5s 出现一次 `ego_physical_stuck_probe`；动物离开路径后探测成功应落 `ego_physical_stuck_recovered` 并恢复巡航（不再冻结到场景结束）。
3. 即使因物理原因（顶住障碍）整场停驶，评估应输出 `underspeed_deviation_ms > 上限` → `passed=false`（不再假通过）。

### 分发

镜像 tag `hunter-sim:3.8.8`；`pyproject.toml` 版本 `3.8.8`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.8`，追加 V3.8.8 条目；测试计数 1597 → 1605。
- `user_manual.md`：版本头 → V3.8.8；FAQ 补充「卡滞探测恢复日志」「停驶不再假通过」。
- `deployment_and_operations.md`：版本头 → V3.8.8；新增 `### V3.8.7 → V3.8.8` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.8；排障表补充 V3.8.8 行；冒烟预期补充 V3.8.8 bullet。
- `pyproject.toml`：`version` 3.8.7 → **3.8.8**。

---

## V3.8.9 — 欠速兜底解耦平台可选判据 + presign 4xx 记录响应体（实机 SCN-2085-1a1e-animal 暴露）

**发布日期**：2026-11-12
**版本定位**：问题修复（patch）。V3.8.8 实机验收确认卡滞 latch 自锁（缺陷 A）已修复（`ego_physical_stuck_probe` 每 6s 稳定探测、不再永久冻结），但停驶假通过（缺陷 B）**仍未兜住**：本场景 `success_criteria` 未带 `max_speed_deviation` 判据 → V3.8.8 欠速检查被整块跳过 → 冻结 218s 仍 `passed=True`。同时 presign 由 401 转 422（令牌已修、但响应体被丢弃无法定位）。

### 缺陷 C：欠速检查门控在平台可选判据上（V3.8.8 未修干净）

- **现象**：实机 `Instance completed: passed=True`，而自车 0.05 m/s 卡滞 218s（占 90% 时长）；`ego_physical_stuck_probe` 一路探到 233s 说明是真物理卡死、非 latch 自锁。
- **根因**：V3.8.8 把欠速检查门控在 `max_speed_deviation_ms is not None` 上，而该值来自平台可选判据 `criteria.get("max_speed_deviation")`；本场景不下发该判据 → `max_speed_deviation_ms=None` → 整块欠速检查跳过，且 `speed_deviation_ok = (max_speed_deviation_ms is None or …)` 在判据缺失时恒 True。**把「防假通过」挂在了平台可发可不发的判据上，不发就消失**——正是 V3.8.4/V3.8.8 反复出现的「默认放行假通过」同类。
- **变更**（`eval_service/evaluation_engine.py`）：
  - 欠速偏差 `underspeed_deviation` 的计算**不再门控 `max_speed_deviation_ms`**：只要给出 `desired_speed_ms` 就算并留痕。
  - `speed_deviation_ok` 分两支：① 平台下发 `max_speed_deviation_ms` → 双边按其阈值裁决（V3.8.8 语义，向后兼容）；② **平台未下发时启用内置兜底** `_ego_never_moved()`——仅当**全程最高速 与 ramp 后均值同时** < 期望×`_EVAL_STOP_FRACTION(0.5)` 才判「全程几乎没起步」→ fail。
  - **兜底只拦停驶/楔死、不约束超速侧**（不发该判据的旧场景向后兼容）；**不误杀「先加速到期望、后刹停避让」**（后者最高速≈期望，不触发）；ramp 窗口内无采样（短场景）或无期望速度时不判（空采样≠欠速，与 V3.8.4 同口径）。
  - `executor._evaluate` 无需改动（`desired_speed_ms` 已在 V3.8.8 透传）。

### 缺陷 D：presign/complete 4xx 丢弃响应体（422 黑盒）

- **现象**：产物直传 `presign HTTP 422`（V3.8.7 令牌 SOP 生效后 401 消失、认证已通过），但日志只有 `RuntimeError: /api/v1/data/files/presign HTTP 422`，看不到是哪个字段不合法。
- **根因**：`platform_adapter/artifacts.py::_post` 在 4xx 时 `raise RuntimeError(f"{path} HTTP {status}")`，**只带状态码、丢弃响应体**。
- **变更**：新增 `_response_detail()`（优先 `text` 后退 `content`、折叠空白、截断 `_RESPONSE_DETAIL_MAX_CHARS=200`、兼容无属性 mock 返回空串）；`_post` 4xx 异常与直传 `put` 失败日志均拼接截断响应体，使 422/4xx 可定位到具体非法字段。

### 验证

- 全量 `pytest`：**1615 passed**（1605 + 10 新增）；覆盖率门禁复测 **83.50%**（≥80%）。
- 新增单测：`TestV389UnderspeedFallbackWithoutCriterion`（6 例：无判据卡滞复算失败/先行驶后刹停不误杀/正常巡航通过/短场景跳过/无期望无判据退回旧行为/`_ego_never_moved` 阈值与 None 守卫）、`TestV389PresignErrorDetail`（4 例：422 日志含响应体/字节解码截断/空白折叠/无属性 mock 返回空串）。
- `flake8` exit=0；`mypy` Success（91 源文件）。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.9`。
2. 重下发同一动物穿行场景：即使平台仍不下发 `max_speed_deviation`，只要自车全程几乎没起步，评估应输出 `max_speed_deviation_ok=false` → `passed=false`（不再假通过）。
3. 若产物直传仍 422：日志会带上平台校验回文（如 `bucket`/`vehicle_id` 字段错误），据此定位请求体不合法字段。

### 遗留（非本版本代码范围，属实机环境/平台侧）

- **自车真物理卡死**：出生起 `throttle=1.0` 持续 3s → `actual=0.00`、最近障碍 45m 外、TM 已解除（`ego_speed_stuck` 里 `autopilot=True` 是日志误读配置声明值、非运行时状态）；探测给油仍不动 → 属 CARLA 物理/出生点层面（蓝图缺失回退、spawn z、路面几何），需现场排查。
- **数据面 Kafka 全挂**：`sensor_data` 与 `simulation.sim-node-01.result` 全程 `Failed to update metadata after 1.0 secs`（doctor 显示 9093 可达但取不到 topic metadata）→ 典型 topic 未建+禁自动创建 / SASL 无 DESCRIBE 权限 / advertised.listeners 不可达，需平台侧处理。
- **资产缺失**：`hunter_se` 蓝图缺失回退 `vehicle.tesla.model3`；animal `object_kind=cattle` 回退 pedestrian 蓝图。

### 分发

镜像 tag `hunter-sim:3.8.9`；`pyproject.toml` 版本 `3.8.9`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.9`，追加 V3.8.9 条目；测试计数 1605 → 1615。
- `user_manual.md`：版本头 → V3.8.9；FAQ 补充「停驶假通过兜底不再依赖平台判据」「presign 4xx 带响应体」。
- `deployment_and_operations.md`：版本头 → V3.8.9；新增 `### V3.8.8 → V3.8.9` 升级章节；排障表补 presign 422 行。
- `docs/单机部署指南.md`：版本头 → V3.8.9；排障表补充 V3.8.9 行；冒烟预期补充 V3.8.9 bullet。
- `pyproject.toml`：`version` 3.8.8 → **3.8.9**。

---

## V3.8.10 — presign 422 根因修复（bucket 枚举越界）+ 事件制动最长保持兜底（实机 SCN-2056-1a1e-animal 暴露）

**发布日期**：2026-11-12
**版本定位**：问题修复（patch）。承接 V3.8.9 遗留的两项实机问题：① 产物直传 `presign HTTP 422`（V3.8.9 已能打印响应体 `参数错误`，但根因未定位）——对照 data-collector `FilePresignRequest` schema 确认是 `bucket` 枚举越界；② 动物穿行场景自车整场 0 m/s 冻结（brake 逻辑本身正确，真因是刹停自车把带碰撞的脚本化横穿楔在车侧、危险物永不离开行驶路径 → 滞回锁存恒真）。

### 缺陷 E：产物 presign `bucket` 不在 UploadBucket 枚举内（422 根因）

- **现象**：动物穿行场景 4 个产物（mapping/eval/events/run.log）上传全部 `presign HTTP 422 {"code":2001,"message":"参数错误"}`，本地副本保留、结果仍发布。
- **根因**：data-collector `FilePresignRequest.bucket` 为枚举 `UploadBucket = hunter-raw-data | hunter-rosbag | hunter-video`，而产物链路发的是 `hunter-scene-assets`（**不在枚举**）→ 平台 schema 校验拒绝（422）。其余必填字段（`vehicle_id` 满足 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`、`data_type=other` 在枚举内、`file_name`/`file_size` 合规）均无问题；bag 链路 `rosbag_bucket=hunter-rosbag` 合法，故 422 全来自产物 bucket。V3.8.9 的 `_response_detail` 让 422 可见但未修根因。
- **变更**：产物 bucket 默认值 `hunter-scene-assets` → **`hunter-raw-data`**（eval/report/log 属通用数据），覆盖代码默认值 + 所有会盖回默认值的部署 env：
  - `platform_adapter/config.py`（`artifact_bucket`，生产链路真正取值处）、`eval_service/evaluation_engine.py`（`eval_bucket`）、`eval_service/evaluation_report.py`（`to_artifact_info` bucket）、`platform_adapter/artifacts.py`（文档字符串）。
  - `docker/docker-compose.yml`、`docker/docker-compose.windows.yml`、`k8s/configmap.yaml` 的 `ADAPTER_ARTIFACT_BUCKET` 默认值（deployment.yaml 仅引用 configmap key）。
  - 仍可用 `ADAPTER_ARTIFACT_BUCKET` 环境变量覆盖。

### 缺陷 F：事件制动无最长保持兜底 → 楔死后整场冻结

- **现象**：自车 `distance<12` 触发刹停后 56s 全程 0 m/s，面板行人「前 0.3 / 右 1.0」几乎不动（紧贴车侧 ≈ 车半宽 1.08m），横穿走不完。
- **根因**：`_ego_event_brake_active()`/`_hazard_in_ego_path()` 设计正确（危险物离开 3m 释放半宽即恢复巡航），但脚本化横穿（deer 回退 pedestrian）带碰撞体，被刹停在横穿走廊里的自车物理挡住 → 危险物永远在路径内 → 滞回锁存恒真 → 制动永不释放 → 整场冻结（掩盖真实评估结果）。
- **变更**（`scene_runner/builtin_scenario.py`）：为事件制动加**最长保持时长兜底**——新增 `_ego_event_brake_since_s`（连续「在路径内」起始时刻）与 `_ego_event_brake_hold_expired`（本次武装内一次性强制释放、不再回检，避免反复制动↔巡航抖振）；`_ego_event_brake_active()` 在危险物持续在路径内超过 `_ego_event_brake_max_hold_s()`（默认 **15s**，env `HUNTER_SIM_EGO_EVENT_BRAKE_MAX_HOLD_S` 覆盖，`<=0` 关闭兜底=旧行为）时强制释放制动、复位锁存、落 `ego_event_brake_hold_timeout` WARNING。计时在危险物离开路径时复位，故正常横穿（数秒内完成）不受影响；新事件重新武装时复位过期标记。init/setup/cleanup/`_apply_scene_event_actions` 同步复位新状态。

### 验证

- 全量 `pytest`：**1620 passed**（1615 + 5 新增）。
- 新增单测：`TestV3810EventBrakeMaxHold`（5 例：阈值内持续制动/超时强制释放并锁存过期/危险物离开复位计时/重新武装复位过期标记/env=0 关闭兜底）。presign bucket 相关断言随 `test_platform_adapter_artifacts`/`test_platform_adapter_executor` 更新为 `hunter-raw-data`。
- `flake8` exit=0；`mypy` Success。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.10`（或 `uv pip install -e .`）。
2. 重下发动物穿行场景：产物直传应 presign 成功（bucket=`hunter-raw-data`）；自车若被楔住，约 15s 后见 `ego_event_brake_hold_timeout` 并恢复巡航（不再整场冻结）。
3. 若产物仍 422：核对平台 `UploadBucket` 是否已含 `hunter-raw-data`，或用 `ADAPTER_ARTIFACT_BUCKET` 指定合法枚举。

### 遗留（非本版本代码范围）

- **deer/cattle 动物资产缺失**：CARLA 0.9.16 无动物蓝图，`object_kind=deer` 有意回退 `walker.pedestrian`（保留横穿运动，为无资产条件下最优近似）。要真实渲染鹿需给服务端挂载自定义鹿蓝图后再在 `scene_mapper` 加映射链——本次维持现状。
- **空产物 `file_size=0` 潜在 422**：`write_jsonl` 在 0 事件时产出空内容 → `file_size=0` 违反 schema `>=1`；本场景有事件未触发，留待后续加「空产物跳过上传」兜底。

### 分发

镜像 tag `hunter-sim:3.8.10`；`pyproject.toml` 版本 `3.8.10`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.10`，追加 V3.8.10 条目；测试计数 1615 → 1620。
- `user_manual.md`：版本头 → V3.8.10；FAQ 补充「presign 422 根因是 bucket 枚举」「事件制动最长保持兜底」。
- `deployment_and_operations.md`：版本头 → V3.8.10；新增 `### V3.8.9 → V3.8.10` 升级章节；排障表更新 presign 422 行、补事件制动超时行。
- `docs/单机部署指南.md`：版本头 → V3.8.10；排障表补充 V3.8.10 行。
- `pyproject.toml`：`version` 3.8.9 → **3.8.10**。

---

## V3.8.11 — presigned 直传携带 Authorization 头导致 MinIO 400（multiple authentication types）（实机 SCN-2056-1a1e-animal 暴露）

**发布日期**：2026-11-12
**版本定位**：问题修复（patch）。承接 V3.8.10：bucket 枚举修正后 presign 已过（不再 422），PUT 直传第一次真正执行，随即暴露下一层潜伏缺陷——向 presigned URL 的 PUT 复用了带 `Authorization: Bearer` 的网关客户端，MinIO 返回 400。V3.8.10 之前 presign 先失败于 422，PUT 从未执行，故该 400 一直潜伏。

### 缺陷 G：presigned PUT 与网关 POST 共用带鉴权头的客户端（直传 400）

- **现象**（实机日志）：产物四个文件（mapping.json/eval.json/events.jsonl/run.log）均 `产物直传失败 … HTTP 400: <Error><Code>InvalidRequest</Code><Message>Invalid Request (request has multiple authentication types, please use one)</Message><Resource>/hunter-raw-data/SIM-…`；bag 链路同步 `bag 上传完成：sensors_r1.mcap → None`（PUT 400 抛 `UploadError`被 connector 兼容后返回 None）。
- **根因**：`ArtifactManager._default_client()` 与 `BagUploader._default_client()` 构的 httpx.Client 默认带 `Authorization: Bearer <jwt>` 头（网关 presign/complete POST 需要），但同一个 client 被复用于向 **presigned `upload_url` 发 PUT**。presigned URL 已把签名放在查询串（X-Amz-Credential/X-Amz-Signature），再叠加 Authorization 头 → MinIO/S3 判定「多种鉴权方式并存」拒 400。
- **变更**：`platform_adapter/artifacts.py` 与 `cloud/bag_uploader.py` 均新增 `_default_upload_client()`（**无鉴权头**的 httpx.Client）；直传 PUT（含 bag 分片 part PUT）改用 `upload_client`，网关 presign/complete POST 仍用带 Bearer 的 `client`。生产（无 `client_factory`）两个客户端分开、`finally` 各自 close；测试注入时 `upload_client is client`（复用同一 mock，`put` 无副作用），既有断言全部不变。

### 验证

- 新增单测：`test_platform_adapter_artifacts.TestV3811PresignedPutNoAuthHeader`、`test_bag_uploader.test_v3811_presigned_put_uses_no_auth_client`（各断言：直传客户端不含 Authorization、网关 POST 客户端含 Bearer、两者为不同实例）。
- 聚焦回归：`test_platform_adapter_artifacts`/`test_bag_uploader`/`test_adapter_recording_flow`/`test_cloud_connector` 共 **51 passed**；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.11`（或 `uv pip install -e .`）。
2. 重下发动物穿行场景：产物直传应 `产物已上传：…`（不再 400）；bag 上传不再 `→ None`。

### 遗留（非本版本代码范围）

- **事件制动释放后自车仍物理楔住**（本轮实机日志确认）：V3.8.10 的 15s 兜底已按预期触发（`ego_event_brake_hold_timeout` 强制释放制动），但释放后自车立即 `ego_physical_stuck`（throttle=1.00 却 0 m/s、nearest≈1.0m）——脚本化横穿（deer 回退 pedestrian）与自车已物理接触、互相顶住，15s 释放只解「制动锁存」不解「物理碰撞」。`passed=False` 是 V3.8.9 欠速兜底的**正确结果**（不再假通过）。根除需平台侧补横穿路径净空/真实动物资产（见 V3.8.10 遗留 deer 项），非仿真端快速修复。
- **空产物 `file_size=0` 潜在 422**（V3.8.10 遗留、未修）。

### 分发

镜像 tag `hunter-sim:3.8.11`；`pyproject.toml` 版本 `3.8.11`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.11`，追加 V3.8.11 条目；测试计数 1620 → 1622。
- `user_manual.md`：版本头 → V3.8.11；FAQ 补充「presign 已过但直传 PUT 400 multiple authentication types」。
- `deployment_and_operations.md`：版本头 → V3.8.11；新增 `### V3.8.10 → V3.8.11` 升级章节；排障表补 presigned PUT 400 行。
- `docs/单机部署指南.md`：版本头 → V3.8.11；预期行补 V3.8.11。
- `pyproject.toml`：`version` 3.8.10 → **3.8.11**。

---

## V3.8.12 — presigned 直传 403 SignatureDoesNotMatch 定位诊断（实机 SCN-2056-1a1e-animal 暴露上传链第三层）

**发布日期**：2026-11-12
**版本定位**：可观测性修复（patch）。承接 V3.8.11：移除 Authorization 头后 400（multiple authentication types）已消失（实机日志确认），但暴露同一条上传链的**第三层**——`HTTP 403 SignatureDoesNotMatch`。因 V3.8.11 前 MinIO 在鉴权阶段就 400 拒掉、从未进入签名校验，签名不匹配一直被 400 掩盖。

### 缺陷 H：403 SignatureDoesNotMatch 无法定位（响应体被截断、签名口径不可见）

- **现象**（实机日志）：产物四个文件均 `产物直传失败 … HTTP 403: <Error><Code>SignatureDoesNotMatch</Code><Message>… Check your key and signing metho…`（截断），bag 同步 `→ None`。
- **分析**：签名由平台 data-collector 生成、MinIO 重算校验；HunterSim 只向不透明的 presigned URL PUT。不匹配的典型成因互斥且修法不同：①presign host ≠ 实际 PUT host（平台 `MINIO_PUBLIC_ENDPOINT`/反代改写 Host）；②`X-Amz-SignedHeaders` 含 `content-type` 而请求未带；③查询串被 httpx 重新编码；④时钟偏斜/密钥/区域错。旧日志将响应体截断在 200 字，正好切在 MinIO 回文的 `CanonicalRequest`/`StringToSign` 之前——那是定位的关键。本轮**不盲改上传行为**（会错），先补齐诊断。
- **变更**（`platform_adapter/artifacts.py`）：①`_RESPONSE_DETAIL_MAX_CHARS` 200→**800**，容纳 MinIO `SignatureDoesNotMatch` 的 `CanonicalRequest`/`StringToSign`；②新增 `_presign_diagnostics(upload_url)`，在直传失败日志中输出 presigned URL 的**非机密**签名口径字段（host、path、`X-Amz-SignedHeaders`/`X-Amz-Date`/`X-Amz-Expires`），**绝不输出 `X-Amz-Signature`**（机密）。据此下一次重下发即可一眼判定是 host 不一致、signed-headers 缺 content-type、还是时间/过期。

### 验证

- 新增单测：`TestV3812PresignDiagnostics`（2 例：诊断含 host/signed-headers 但不含签名；直传 403 日志带诊断且不泄露签名）。截断上限改动同步更新 `test_response_detail_decodes_bytes_and_truncates`。
- 全量 `pytest`：**1624 passed**（1622 + 2）；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

1. 升级 `pip install -U hunter-sim==3.8.12`。
2. 重下发同一场景：若仍 403，日志会带 `host=… X-Amz-SignedHeaders=… X-Amz-Date/Expires=…` 与更完整的 MinIO 回文；据此定位：host 与平台 `MINIO_PUBLIC_ENDPOINT` 不一致→平台侧改 presign endpoint；`X-Amz-SignedHeaders` 含 `content-type`→需平台 presign 不纳入或客户端补带；`X-Amz-Date`+`Expires` 与当前时间相差→仿真机/服务端时钟不同步。

### 遗留

- **本版本仅定位、未功性修复 403**：SignatureDoesNotMatch 的签名由平台生成，具体修复待诊断日志指认后确定正在客户端还是平台侧（bag 链路同机制，未单独加诊断，一次指认即可同时解释两条链路）。
- **事件制动释放后自车仍物理楔住**、**空产物 `file_size=0` 潜在 422**（V3.8.10/V3.8.11 遗留，未修）。

### 分发

镜像 tag `hunter-sim:3.8.12`；`pyproject.toml` 版本 `3.8.12`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.12`，追加 V3.8.12 条目；测试计数 1622 → 1624。
- `user_manual.md`：版本头 → V3.8.12；FAQ 补充「400 已消、现 403 SignatureDoesNotMatch（已加定位诊断）」。
- `deployment_and_operations.md`：版本头 → V3.8.12；新增 `### V3.8.11 → V3.8.12` 升级章节；排障表补 403 行。
- `docs/单机部署指南.md`：版本头 → V3.8.12；预期行补 V3.8.12。
- `pyproject.toml`：`version` 3.8.11 → **3.8.12**。

---

## V3.8.13 — 403 签名口径进一步定位（实机 V3.8.12 日志揭示：非 SigV4 查询签名、host 无不一致）

**发布日期**：2026-11-12
**版本定位**：可观测性修复（patch）。承接 V3.8.12：实机重下发后诊断日志首次输出了 presigned URL 形态，得到一个**关键异常**，仍需一轮才能定性。

### 实机日志新证据（V3.8.12 诊断）

- `host=192.168.31.35:9000`：PUT 目标 host **就是** presigned URL 的 host（直连 MinIO 9000）——**排除 host 不一致**假设。
- 但 `X-Amz-SignedHeaders`/`X-Amz-Date`/`X-Amz-Expires` **全为空**，MinIO 却回 `SignatureDoesNotMatch`（非匿名的 `AccessDenied`）——说明签名**确实参与校验，但不在标准 SigV4 的 `X-Amz-*` 查询参数命名下**（最可能为 SigV2 的 `Signature`/`AWSAccessKeyId`/`Expires`，或 presign 返回了我们未使用的 `headers`/`method` 字段）。
- MinIO 回文未带 `CanonicalRequest`/`StringToSign`（需服务端开调试才输出），因此仅靠响应体无法定性。

### 变更（`platform_adapter/artifacts.py`，仍不改上传行为）

V3.8.12 的 `_presign_diagnostics` 只白名单 5 个 `X-Amz-*` 键，无法反映非 SigV4 形态。V3.8.13 扩展：

1. **输出 upload_url 的查询参数名集合（值一律脱敏）** `query_keys=[...]` 与 `has_signature=True/False`——无论 SigV4/SigV2/其他，都能一眼看到签名口径。
2. **输出 presign 响应的字段名** `presign_keys=[...]`——发现平台是否返回了我们未使用的 `headers`/`method`/`signed_headers` 等需随 PUT 一同发送的字段（若签名时纳入了这些而请求未带，就是客户端 bug）。

### 验证

- 新增单测：`test_diagnostics_reveals_sigv2_query_shape`（SigV2 形态：无 X-Amz 但 query_keys 揭示 Signature/AWSAccessKeyId/Expires、签名值脱敏）；扩充 `test_diagnostics_expose_signed_headers_but_not_signature`（query_keys/has_signature）与 `test_direct_put_failure_logs_diagnostics`（presign_keys）。
- 全量 `pytest`：**1625 passed**（1624 + 1）；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

升级 `pip install -U hunter-sim==3.8.13` 后重下发同一场景，新的 `产物直传失败 … HTTP 403 [host=… query_keys=[…] has_signature=… presign_keys=[…]]` 将直接定性：
- `query_keys` 含 `Signature`/`AWSAccessKeyId`（SigV2）且 `presign_keys` 无额外字段 → 多为 httpx 对 presigned 查询串的百分号重编码破坏签名（客户端可修：原样传递 URL / 不重编码）；
- `presign_keys` 含 `headers`/`method` 等 → 平台 presign 要求随 PUT 发送这些头/方法，而我们未发送（客户端补上即可）；
- 两者都无签名参数→ presign 本身未签名，属平台侧返回错误。

### 遗留

- **本版本仍仅定位、未功性修复 403**：签名由平台生成，具体修复待本轮 `query_keys`/`presign_keys` 指认后确定（bag 链路同机制，一次指认同时解释两条链路）。
- **事件制动释放后自车仍物理楔住**、**空产物 `file_size=0` 潜在 422**（V3.8.10/V3.8.11 遗留，未修）。

### 分发

镜像 tag `hunter-sim:3.8.13`；`pyproject.toml` 版本 `3.8.13`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.13`，追加 V3.8.13 条目；测试计数 1624 → 1625。
- `user_manual.md`：版本头 → V3.8.13；FAQ 补充「403 进一步定位：非 SigV4 查询签名、已输出 query_keys/presign_keys」。
- `deployment_and_operations.md`：版本头 → V3.8.13；新增 `### V3.8.12 → V3.8.13` 升级章节；排障表 403 行补充 query_keys/presign_keys 定方法。
- `docs/单机部署指南.md`：版本头 → V3.8.13；预期行补 V3.8.13。
- `pyproject.toml`：`version` 3.8.12 → **3.8.13**。

---

## V3.8.14 — presigned 直传 403 SignatureDoesNotMatch 根因修复（回送签名时纳入的 content-type 头）（实机 V3.8.13 日志定性）

### 背景（实机日志定性证据）

V3.8.13 诊断行直接锁定了签名口径：

```
产物直传失败 mapping.json: HTTP 403 [host=192.168.31.35:9000 path=/hunter-raw-data/.../1794466476_13.json
query_keys=[AWSAccessKeyId,Expires,Signature,content-type] has_signature=True
presign_keys=['bucket','expires_in','method','object_key','parts','upload_id','upload_url']] : <Code>SignatureDoesNotMatch</Code>
```

关键判读：

- presigned URL 为 **SigV2 形态**（`AWSAccessKeyId`/`Expires`/`Signature`），且查询串里多出一个 **`content-type`** 参数——即 presigner 在签名时把 `content-type` 作为**已签名头**写进了 canonical request。
- 我们的 PUT 未回送这个 `Content-Type` 头 → MinIO 重算 canonical request 与实际不符 → `SignatureDoesNotMatch`。这同时解释了产物四件与 bag 链路（同一机制）。
- 排除项：非过期（过期会回 `AccessDenied: Request has expired`）、非 host 不一致（V3.8.12 已排除）。

### 变更（客户端功性修复，`common/utils.py` + `platform_adapter/artifacts.py` + `cloud/bag_uploader.py`）

1. **新增共享 helper `presigned_upload_headers(url)`**（`common/utils.py`）：从 presigned URL 查询串提取需随 PUT 原样回送的已签名头。**白名单**仅限真正的 HTTP 头参数（`content-type`/`content-encoding`/`content-disposition`），**绝不当头回送子资源参数**（`uploadId`/`partNumber`/`acl` 等），避免引入新的不符。
2. **产物直传**（`artifacts._try_upload`）：PUT 时 `headers=presigned_upload_headers(upload_url)`，回送签名时纳入的 `Content-Type`。
3. **bag 直传**（`bag_uploader._upload_single` / `_upload_multipart`）：单次与每个分片 PUT 同样回送（同一 presign 机制，一次修复同时覆盖两条链路）。
4. 无签名头参数时回送空字典（行为与旧版一致，不影响已有正常链路）。

### 验证

- 新增单测：`test_common_utils.TestPresignedUploadHeaders`（4 例：content-type 提取、保留/子资源参数忽略、空值不回送、不可解析降级）；`test_platform_adapter_artifacts.TestV3814SignedHeaderEcho`（2 例：回送签名 content-type / 无参数时空头）；`test_bag_uploader` 新增单次与分片回送各 1 例。
- mock `put` 均扩展 `headers` 参（无行为变化）。
- 全量 `pytest`：**1633 passed**（1625 + 8）；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

升级 `pip install -U hunter-sim==3.8.14` 后重下发同一场景：

- 预期 `产物直传失败 … HTTP 403 SignatureDoesNotMatch` 消失，产物 `uploaded=True`、bag `→ 非 None`；
- 若仍 403（但 `query_keys` 已无 content-type 不符），则转下一步候选：httpx 对 base64 `Signature` 百分号重编码破坏签名（新口径，仍靠本轮日志区分）。

### 遗留

- **`presign_keys` 含 `method`/`parts`/`upload_id`**：artifacts 链路当前固定 PUT（产物均为小单件）；bag 链路已按 `method` 分支单次/分片。若后续平台改推 multipart，artifacts 需同样按 `method` 分支（当前不影响本轮修复）。
- **事件制动释放后自车仍物理楔住**、**空产物 `file_size=0` 潜在 422**（V3.8.10/V3.8.11 遗留，未修）。

### 分发

镜像 tag `hunter-sim:3.8.14`；`pyproject.toml` 版本 `3.8.14`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.14`，追加 V3.8.14 条目；测试计数 1625 → 1633。
- `user_manual.md`：版本头 → V3.8.14；FAQ 补充「403 根因已修：回送签名时纳入的 content-type 头」。
- `deployment_and_operations.md`：版本头 → V3.8.14；新增 `### V3.8.13 → V3.8.14` 升级章节；排障表 403 行改为已功性修复。
- `docs/单机部署指南.md`：版本头 → V3.8.14；预期行补 V3.8.14（上传预期成功）。
- `pyproject.toml`：`version` 3.8.13 → **3.8.14**。

---

## V3.8.15 — bag 上传在 SIL 节点路径下从未真正发起（`attach_producer` 遗漏 `connect()`）（实机 V3.8.14 日志暴露）

### 背景与根因

实机 V3.8.14 日志（两场景）确认产物 presigned 直传修复生效：4 个产物文件均 `产物已上传`、无 403。产物问题消除后，`bag 上传完成：sensors_r1.mcap → None`（INFO 级、计数 success）成为唯一剩余上传异常，且**没有任何 4xx/5xx 失败痕迹**——说明这不是上传失败，而是上传从未发起。

源码回溯定位：

- `BagUploader.upload()` 唯一不抛异常返回 `None` 的路径是 `if not self._available: return None`；
- SIL 节点下 executor 走 `connector.attach_producer(producer, sim_id=...)`（`platform_adapter/executor.py` `_connector_for`），而非 `start()`；
- `attach_producer` 重建 `BagUploader` 后**遗漏 `connect()`**，`_available` 恒 False → bag 上传静默空转；`start()` 路径本就调用 `connect()`，两路径行为不一致；
- 旧 `_perform_upload` 把 `result is None` 计入 success 并打 INFO「完成→None」，进一步误导排障。

此前该缺陷被产物 403 掩盖：产物链路先失败时无人注意到 bag 一直空传。

### 变更

- `cloud/connector.py`：
  - `attach_producer()`：重建 uploader 后调用 `self.uploader.connect()`，与 `start()` 路径对齐；
  - `_perform_upload()`：`result is None` 分支改判为 failed——`CLOUD_UPLOAD_TOTAL{result="failed"}` 计数 + WARN「bag 上传跳过（uploader 不可用：核对 HUNTER_CORE_ENABLED 与 HUNTER_CORE_JWT_TOKEN）」，不再误报成功；`sensor_file` 发布逻辑移入真实成功分支。
- 新增单测：`test_cloud_connector.py` 2 例——`test_attach_producer_connects_uploader`（attach 后 `uploader.available is True`）、`test_perform_upload_none_marks_failed`（None 记 failed 不记 success）。
- 全量 `pytest`：**1635 passed**（1633 + 2）；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

升级 `pip install -U hunter-sim==3.8.15` 后重下发同一场景：

- 预期 `bag 上传完成：sensors_r1.mcap → BagUploadResult(bucket=..., object_key=..., ...)`，且平台侧收到 `sensor_file` 消息；
- 若仍见 None，日志将变为 WARN「bag 上传跳过（uploader 不可用）」，据此核对 `HUNTER_CORE_ENABLED` / `HUNTER_CORE_JWT_TOKEN`；
- bag 文件较大（~2 GB）将真正首次走 multipart 分片路径，若平台 presign `parts` 侧签名口径与产物不同可能暴露新错误（403/400），据本轮日志区分。

### 遗留

- **bag multipart 上传路径尚未在实机执行过**：V3.8.15 前从未真正发起，分片签名/合并口径待实机验证。
- **场景 `passed=False`**：`ego_physical_stuck` 探测循环、`follow_condition_unmet`（lead-1 ahead=18.5m 但报「找不到」）属既有 SIL 行为遗留，非本次修复范围。
- **空产物 `file_size=0` 潜在 422**（V3.8.10/V3.8.11 遗留，未修）。

### 分发

镜像 tag `hunter-sim:3.8.15`；`pyproject.toml` 版本 `3.8.15`。

### 文档同步明细

- `README.md`：当前版本 → `3.8.15`，追加 V3.8.15 条目；测试计数 1633 → 1635。
- `user_manual.md`：版本头 → V3.8.15；FAQ 补充「bag → None 根因：SIL 节点 attach 路径遗漏 connect，已修」。
- `deployment_and_operations.md`：版本头 → V3.8.15；新增 `### V3.8.14 → V3.8.15` 升级章节；排障表新增「bag 上传完成→None（V3.8.15 起为静默跳过已改 WARN）」行。
- `docs/单机部署指南.md`：版本头 → V3.8.15；预期行补 V3.8.15（bag 上传预期成功）。
- `pyproject.toml`：`version` 3.8.14 → **3.8.15**。

---

## V3.8.16 — bag 链 complete 首次真实到达即撞 422，但旧版丢弃响应体无法定位（实机 V3.8.15 日志暴露）

### 背景与根因

实机 V3.8.15 日志确认 attach 路径 connect() 修复生效：bag 历史上**首次真正发起上传**——presign（含 multipart parts）通过、2.06 GB 分片 PUT 全部成功（~100s），最终卡在 `POST /api/v1/data/files/complete → HTTP 422`，重试 3 次全同败。

两层缺陷：

1. **诊断黑盒复发**：`bag_uploader._post` 招 4xx 只报状态码、丢弃响应体——V3.8.9 在产物链路修的同一坑（当时新增的 `_response_detail` 未同步到 bag 链路），平台字段级校验错误（如 `field required`）只在响应体里，没有它就定不了非法字段；对比产物链 complete 同端点成功，差异集中在 bag 独有的 `upload_id`/`parts` 字段与 `data_type="rosbag"`，但具哪个字段非法必须靠响应体定性；
2. **确定性失败盲重试**：422 重试必重败，但旧重试逻辑会把 2 GB 文件**全量重传 3 次**（实机每次 ~100s，共白烧 ~5 分钟带宽与磁盘 IO）。

### 变更

- `common/utils.py`：新增共享 helper `response_detail(response, max_chars=800)`（由 artifacts 私有实现上提，行为一致：优先 text 退 content、bytes 解码、空白折叠、截断补省略号、mock/读异常不抛）；`artifacts.py` `_response_detail` 改为委托包装（对外行为无变化）。
- `cloud/bag_uploader.py`：
  - `UploadError` 新增 `status_hint`（HTTP 状态码）属性；
  - `_post` 4xx/5xx、`_upload_single` 与 `_upload_multipart` 直传失败均拼上截断响应体并携带 `status_hint`。
- `cloud/connector.py` `_perform_upload`：`400 <= status_hint < 500` 为确定性失败**不再重试**直接收口 failed；无 hint（网络错/原生异常）与 5xx 仍按 `upload_max_retries` 重试。
- 新增单测 9 例：`test_bag_uploader` 3（complete 422 携体+hint / 单次 PUT 403 携 MinIO 体 / 分片失败携分片号+hint）、`test_common_utils.TestResponseDetail` 4（折叠截断/bytes 解码/裸 mock/读异常）、`test_cloud_connector` 2（422 只调 1 次 / 503 跑满 3 次）。
- 全量 `pytest`：**1644 passed**（1635 + 9）；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

升级 `pip install -U hunter-sim==3.8.16` 后重下发同一场景：

- complete 仍 422 时日志变为单行（不重试）：`bag 上传失败（已忽略，不阻断仿真）：UploadError: /api/v1/data/files/complete HTTP 422: {…字段级校验错误原文…}`；
- 据响应体定性非法字段（候选：`parts` 项命名/类型、`upload_id` 缺失、`md5` 对 multipart 对象的形态、`data_type` 枚举）——若属客户端可修则下一版修，若属平台 schema 不匹配则转平台侧；
- 附带收益：整场失败回收从 ~5 分钟降到 ~100s（不再重传 2 次 2 GB）。

### 遗留

- **422 具体非法字段待响应体定性**（本版只保证「看得见」，修复待下一轮日志）。
- 重试为全量重传（含重新哈希+全部分片 PUT）：未做断点续传/仅重试 complete 步的精细恢复；若 422 定性后确属 complete 步可独立重试，再评估。
- 场景 `passed=False`（`ego_physical_stuck` 循环等）属既有 SIL 行为遗留；空产物 `file_size=0` 潜在 422（V3.8.10/V3.8.11 遗留）。

### 分发

镜像 tag `hunter-sim:3.8.16`；`pyproject.toml` 版本 `3.8.16`。

### 文档同步明细

- `README.md`：测试计数 1635 → 1644。
- `user_manual.md`：版本头 → V3.8.16；FAQ 补充「complete 422 黑盒：响应体已上共享 helper，4xx 不再盲重试」。
- `deployment_and_operations.md`：版本头 → V3.8.16；新增 `### V3.8.15 → V3.8.16` 升级章节；排障表新增「bag complete HTTP 422」行。
- `docs/单机部署指南.md`：版本头 → V3.8.16；预期行补 V3.8.16（422 携响应体、不重试）。
- `pyproject.toml`：`version` 3.8.15 → **3.8.16**。

---

## V3.8.17 — bag multipart 分片 1 MiB 撞 S3/MinIO 合并硬限（EntityTooSmall）（实机 V3.8.16 日志定性）

### 背景与根因

实机 V3.8.16 日志一次性验证了两处新语义：422 **不再重试**（单行 WARN，无 1/3、2/3 行）、响应体完整入日志——并直接给出根因原文：

```
UploadError: /api/v1/data/files/complete HTTP 422: {"code":2001,"message":"分片合并失败（upload_id=…）：An error occurred (EntityTooSmall) when calling the CompleteMultipartUpload operation: Your proposed upload is smaller than the minimum allowed object size."}
```

`bag_uploader._CHUNK` 旧值 **1 MiB**：S3/MinIO multipart 硬性要求除最后一片外每片 ≥ **5 MiB**，每片 PUT 单独都成功（服务端不拒小片），直到 CompleteMultipartUpload 合并才整体拒绝——属「客户端可修」确定无疑，无需平台侧改动。

### 变更

- `cloud/bag_uploader.py`：常量拆分——`_PART_SIZE = 8 MiB`（multipart 切片与 `_part_count` 申报口径，留出 5 MiB 硬限余量且内存可控：1.6 GB bag ≈ 193 片、末片 7.7 MiB）；`_HASH_CHUNK = 1 MiB`（仅流式哈希读块，与分片无关）；`_MULTIPART_THRESHOLD` 维持 32 MiB 不变。
- 新增回归守卫 `test_multipart_part_size_at_least_5mib`：断言 `_PART_SIZE ≥ 5 MiB`、实传切片长度 `[8 MiB, 尾片]`、实机体量 1618711702B 换算 193 片、片数与 presign 申报口径一致。
- 全量 `pytest`：**1645 passed**（1644 + 1）；`flake8` exit=0；`mypy` Success。

### 实机执行步骤

升级 `pip install -U hunter-sim==3.8.17` 后重下发同一场景：

- 预期 `rosbag 上传完成：{object_key}（{size} bytes）` + `bag 上传完成 … → BagUploadResult(...)`，平台收到 `sensor_file`；
- 分片数从 ≈1548（1 MiB×1.6 GB）降到 ≈193（8 MiB），HTTP 往返骤减，总耗时应持平或更快；
- 若 complete 再报 422，响应体原文仍会单行入日志（V3.8.16 语义），据原文继续定性。

### 遗留

- 重试仍为全量重传（含重新哈希+全部分片 PUT）；瞬态失败精细恢复（仅重试 complete 步/断点续传）待有需要再做。
- 场景 `passed=False`（`ego_physical_stuck` 循环：animal-1 楔在 lat≈-1.0m）属既有 SIL 行为遗留；空产物 `file_size=0` 潜在 422（V3.8.10/V3.8.11 遗留）。

### 分发

镜像 tag `hunter-sim:3.8.17`；`pyproject.toml` 版本 `3.8.17`。

### 文档同步明细

- `README.md`：测试计数 1644 → 1645。
- `user_manual.md`：版本头 → V3.8.17；FAQ 补充「complete 422 EntityTooSmall：分片 1 MiB 撞 5 MiB 合并硬限，已改 8 MiB」。
- `deployment_and_operations.md`：版本头 → V3.8.17；新增 `### V3.8.16 → V3.8.17` 升级章节；排障表 422 行更新为已功性修复。
- `docs/单机部署指南.md`：版本头 → V3.8.17；预期行补 V3.8.17（bag 上传预期全程成功）。
- `pyproject.toml`：`version` 3.8.16 → **3.8.17**。
---

## V3.8.18 — 可视化面板异常修复（时钟/评估/录制态/终态快照/横穿楔死/诊断）

**发布日期**：2026-11-13
**版本定位**：针对实机 SCN-2056 动物横穿场景 `/viz` 面板暴露的多项数据异常做逐项功性修复（patch）。不改对外接口与平台契约（均为追加字段），不新增环境变量。

### 背景

实机面板同时暴露多项异常：传感器帧龄 `age_s≈1.79e9 s`、时钟渲染成 1970 年、自车全程 0 m/s 却 `succeeded`、运行中「未录制」、终态参与者/事件面板空、ROS2 全 0、fps 低于标称。逐项定性为六个独立缺陷，本版逐一修复。

### 变更

- **A1 时钟统一**（`sensor_sim/frame_hub.py`、`scene_runner/builtin_scenario.py`、`sensor_sim/mcap_recorder.py`、`platform_adapter/service.py`、`visualization/assets/app.js`）：`Frame` 增 `wall_ts`（入汇聚中心墙钟 Unix 秒），`ts` 保留 CARLA 仿真经过秒（fps 滑窗语义不变）。面板时钟改渲染 `wall_ts`、传感器表新增「仿真时刻」列（`sim_ts`）；帧龄改 `now - wall_ts`（修 `age_s≈1.8e9 s`）；mcap `log_time_ns` 改墙钟 epoch ns（离线 bag 工具可按真实时间轴回放），仿真经过秒另存消息 meta（mcap_ros2 0.6.0 无 `metadata` 参数时自动探测降级走 `publish_time` 通道）。
- **A2 评估结果上屏**（`platform_adapter/models.py`、`app.js`）：`to_view()` 增 `evaluation` 摘要（`passed`/`grade`/`success_criteria` 明细，取自既有 `result.evaluation`，追加字段不改平台契约）；面板「平台状态」（succeeded）与「评估结论」（通过/未通过 + 逐项阈值对比）分行展示，未通过红色徽标——修「succeeded ≠ 评估通过」被掩盖。
- **A3 运行期录制态**（`platform_adapter/models.py`/`store.py`/`executor.py`、`app.js`）：`InstanceRecord` 增 `recording_active`（SQLite 幂等迁移）；录制启动即回写、运行期随进度周期回写（`bytes_written` payload 累计）、停录/终态翻转 False；面板运行中显「录制中 (xxx MB)」、终态显文件路径+大小——修运行中「未录制」假象。
- **A4 终态快照**（`platform_adapter/executor.py`）：`_run` finally 于 `plane.release` 前将运行器最后缓存的 `actors()`/`detected_events()` 存入 `result.terminal_snapshot`（追加字段）；`actors()`/`detected_events()` 终态回退读快照——修终态参与者/事件面板空。
- **A5 脚本横穿楔死修复**（`scene_runner/builtin_scenario.py`）：脚本化 walker/动物 `set_simulate_physics(False)`（纯运动学，`set_transform` 为唯一位姿权威），打破「事件制动 hold 超时→卡滞 latch→整场 0 m/s」物理楔死链条；与自车碰撞改由距离接触判定补报（水平距离 ≤1.5 m 报一次碰撞，离开 2 倍阈值复位、再接触可再报）——防「撞了行人却 no_collision=True」的新假通过。
- **A6 ROS2/fps 诊断**（`scene_runner/builtin_scenario.py`、`scene_runner/scene_runner_service.py`、`platform_adapter/executor.py`/`service.py`、`app.js`）：每流编码队列丢帧计数（`_frame_drops`）与标称帧率（`_nominal_fps`，按传感器剖面记录）；面板 fps 列显「实际 / 标称（丢 N）」；ROS2 状态 `reason` 三态（disabled=未启用 / unavailable=rclpy 缺失 / enabled），面板文案区分。真 SIL 场景由 V3.9.0 Kafka 链路替代，Windows 无需 rclpy。

### 验证

- 全量 `pytest`：**1677 passed**（1645 + 32 项新增 `test_v3818_panel_fixes.py` 专项守卫：时钟双字段/评估透出/录制态迁移/终态快照/脚本行人物理禁用+接触补报去重复位/丢帧诊断/ROS reason）；`flake8` exit=0；`mypy` Success（91 文件）；全仓行覆盖 **84.02%**（≥80% 门禁，较 V3.8.17 基线 83.5% 因新增专项守卫而上）。
- 新增回归守卫同时暴露并修复一处 A5 实现缺陷：原 `contact_reported` 早退使复位分支永不可达（去重标记无法复位），改为去重判定内置于接触判定。

### 分发

镜像 tag `hunter-sim:3.8.18`；`pyproject.toml` 版本 `3.8.18`。

### 文档同步明细

- `README.md`：当前版本 → 3.8.18；测试计数 1645 → 1677。
- `user_manual.md`：版本头 → V3.8.18；面板行为补充（评估结论行/录制态/仿真时刻列/fps 诊断/ROS 三态）+ FAQ。
- `deployment_and_operations.md`：版本头 → V3.8.18；新增 `### V3.8.17 → V3.8.18` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.8.18；排障表补面板异常条目。
- `pyproject.toml`：`version` 3.8.17 → **3.8.18**。
---

## V3.9.0 — 真 SIL 全栈闭环（Kafka 边缘链路接入 HunterEdge，控制权真正交给车端）

**发布日期**：2026-11-13
**版本定位**：功能新增（minor）。把此前由**仿真侧脚本自车**驱动的「假 SIL」换成真 SIL：CARLA 传感器经 Kafka 注入车端 HunterEdge 真实输入话题，车端全栈（感知/决策/巡航）产出的 `/cmd_vel` 回传驱动仿真自车。**被测软件与实车完全相同，只换输入来源**。平台（HunterCore）侧**零改动**，`edge_link` 默认关闭时行为与 V3.8.18 完全一致。

### 背景

V3.8.18 修完面板异常后，实机 SCN-2056 暴露的更本质问题是：SIL 模式下自车由仿真自己的确定性速度环 + 车道保持驱动，车端全栈并未参与，评估结论反映的是脚本而非被测软件。本版按已确认决策落地：**Kafka 数据总线桥接 + Jetson 实机 + HunterEdge 新增 `sil_bridge_agent` + 全栈自动驾驶闭环（mapping cruise）**。

```
CARLA 传感器 → BuiltinScenario(edge_link_sink) → EdgeLinkRuntime
  → Kafka carla.{sim_id}.edge_sensor (SASL_SSL)
  → Jetson sil_bridge_agent → ROS2 真实输入话题 → HunterEdge 全栈
    (perception / decision_making / auto_mission，mapping cruise 在线建图)
  → /cmd_vel → sil_bridge_agent → Kafka carla.{sim_id}.edge_control
  → EdgeLinkRuntime → control_driver hook → 仿真自车
```

### 变更

- **B1 仿真端 EdgeLinkRuntime**（新增 `cloud/edge_link.py`、`common/models.py` 增 `EdgeLinkSettings`）：单实例链路运行时，传感器上行 JSON 信封 `{stream, sim_ts, wall_ts_ns, seq, meta, payload_b64}`，五流 `rgb`(JPEG)/`depth`(32FC1)/`lidar`(XYZ float32)/`imu`/`ego_state`；控制下行订阅 `carla.{sim_id}.edge_control`（Twist 语义，按 `seq` 去重丢乱序、latest-wins）；会话信令 setup 发 `stream="session"` boot 帧（sim_id/scene_id/map_id/初始位姿/流清单/看门狗阈值）、cleanup 发 stop 帧。连接参数**复用既有 `KafkaSettings`**（SASL_SSL + SCRAM + 证书，`HUNTER_CORE_*` 自动继承到 `KAFKA_*`），新增配置组只管链路特有项（`EDGE_LINK_` 前缀）。带宽默认档：rgb/depth/lidar 10Hz、imu 50Hz、ego_state 20Hz，`watchdog_ms=500`、`max_payload_bytes=4 MiB`（超限丢弃并计数）。**复用既有编码产物，不重复编码**；rgb 宽度沿用 `ADAPTER_STREAM_MAX_WIDTH`（默认 640）。
- **B2 仿真端控制接管 hook**（`platform_adapter/executor.py`、`scene_runner/scene_runner_service.py`、`scene_runner/builtin_scenario.py`）：mode **仍是 `SIL`**（平台契约不变），由 `EdgeLinkSettings.enabled` 决定是否装配，装配方式与 VIL 对齐（`hooks["control_driver"]=edge_link.step`、`status_provider`、`edge_link_sink`、`edge_link_stats`）；场景 `extra_params.edge_link` 支持 bool/dict/字符串三形态逐场景覆盖。`control_driver` 非空时**完全绕过**脚本确定性纵向与车道保持：纵向沿用 P + 巡航前馈 + 稳态死区（含倒车挡滞回与换挡前停稳，反馈量按挡位取符号使负目标与前进同形）；横向按自行车模型 `steer = -atan(L·ω / max(|v|,0.5)) / MAX_STEER` 限幅归一——**负号是 CARLA/Unreal 左手系（steer>0 朝 +Y 右）与 ROS REP-103 右手系（ω>0 左转）的必然结果**。**看门狗**：控制帧断流 >500ms → 零速刹停保持（`brake=_EGO_BRAKE_HOLD`），**不经低通**（安全语义优先于画面平滑）并清空物理卡滞 latch（避免恢复后被旧 latch 冻住）；控制源抛异常**等同断流**，绝不沿用上一帧指令滑行；恢复后继续。Kafka 不可达 → `KafkaConnectionError` **快速失败**落 `_fail_instance` 并明确报错，**不静默回退脚本自车**（避免「假 SIL」）。新增 `control_source`（`script`/`edge_link`）与 `edge_control_diagnostics` 只读诊断。
- **B3 车端 HunterEdge `sil_bridge_agent`**（HunterEdge 仓 **V0.1.38**，ROS 包版本 1.0.0）：新增 ament_python 包，`codec.py`（坐标系转换 + 信封/payload 编解码）与 `session.py`（会话绑定 + 断流看门狗 + 控制序号 + 各流限频）**均无 rclpy/confluent_kafka 依赖**故可纯逻辑单测；`sil_bridge_agent.py` 为 ROS2 节点 + Kafka 收发线程（导入守卫，缺 ROS/缺库时明确报错而非崩溃）。正则订阅 `^carla\..+\.edge_sensor$` 后**按 boot 帧绑定唯一 sim_id**（多实例隔离，boot 幂等、异 sim_id 的 stop 不终止本会话）；注入 `/lidar_points`、`/camera/color/image_raw`、`/camera/depth/image_rect_raw`、`/imu/data`，`ego_state` → `/chassis/state` + `/localization/odom`（**SIL 用仿真真值定位替代 fast_lio2/robot_localization**）。坐标系反射 `R=diag(1,-1,1)`，**真向量 `(x,-y,z)` 与伪向量 `(-x,+y,-z)` 翻转规则不同**（四元数 `(-qx,+qy,-qz,qw)`、欧拉 `(-roll,+pitch,-yaw)`），是 B2 负号约定成立的前提。三条安全语义：传感器断流 >500ms **停发 ROS 帧**（让车端超时停车语义自然生效，**不伪造零速点云**）、**控制回传不停**（两侧看门狗不互相掩盖）、stop 与进程退出**补恰好一帧零速**且 `seq` 严格接续（否则自车滑行 500ms×3.5m/s≈1.75m）。配套 `hunter_bringup/launch/hunter_sil.launch.py` SIL 整栈编排（不启动真实传感器驱动/CAN/LIO 避免双发布者，`auto_mission` 走 **mapping cruise** 在线建图，规避 Town 地图与实车地图不匹配）。**已核实：mapping 模式下实车栈本就不启动 `safety_guard`**，`auto_mission` cruise 是 `/cmd_vel` 的**唯一所有者**，障碍制动由 `stop/warn_obstacle_dist` 阈值负责；SIL 保持一致避免双发布者（本文「对齐车端超时停车语义」指**看门狗语义对齐**，不意味着 SIL 下跑了 `safety_guard` 节点）。另：`health_monitor` 默认关闭（SIL 无 CAN 会持续报 CRITICAL → `auto_mission` 永久暂停巡航）；SIL **固定墙钟**，不提供 `use_sim_time` 旋钮（链路无 `/clock` 发布者，置 true 会让整栈定时器停摆且无报错）。`carla.*` 为 SIL 专用通道，**不走 `topic_name()` 8 Topic 契约**，契约文件不受影响；**不新增任何 ROS 话题/消息**，话题名与 `frame_id` 全取自既有 `sensor_params.yaml`。
- **B4 三方互联与可视化**（`cloud/sim_data_mapper.py`、`platform_adapter/service.py`、`visualization/routes.py`、`visualization/assets/{index.html,style.css,app.js}`）：`sim_status`/`sim_telemetry` payload 增 **`edge_link` 段**（`Optional`，未装配为 `null`，与既有 `message` 同风格）；平台契约走**精简 11 键** `summary()`（链路年龄/控制回传频率/看门狗态/控制源/馈送速率/发送错误/在线时长），完整 24 键 `stats` 只走 viz 只读端点，**不进 10Hz 上行报文**。viz 面板新增 **SIL 链路卡片**（仿真端/车端/平台三方状态、控制源、上下行 Topic、看门狗、控制延迟与频率、最新指令、上行错误、链路时长）+ 五流速率表（实际 Hz / 标称 Hz / 已发送 / 限频丢弃 / 超限丢弃），顶栏新增 SIL 徽标五态（未装配 / 已装配 / 等待车端 / 闭环中 / 断流刹停）。**未新增任何端点**：`edge_link` 是既有 `/viz/api/status` 的追加段，viz 仍 9 条路由、平台 10 个 `/api/v1/*` 零改动。断流判据 `count>0 且 actual=0`、降级判据 `actual < 标称×0.8` 命中行标黄；未装配时明示「脚本自车，无 Kafka 上行」。**评估引擎不变**：消费真实自车行为采样，`success_criteria` 照常裁决，结论真实反映 HunterEdge 全栈表现（V3.8.18 A2 保证上屏）。

### 本版新增测试暴露并修复的缺陷

- **`model_copy(update=...)` 不做校验（真实缺陷，热路径崩溃风险）**：Pydantic v2 的 `model_copy` 跳过校验，非法覆盖值（如 `rgb_fps="not-a-number"`）会**静默写入**，直到 `_fps_for` 转 float 才抛 `ValueError`——而那是 `stats`/viz 卡片/`sim_status` 上报的**热路径**，会致面板 500 与上报中断，docstring 声称的「非法值退回默认」从未生效。改走 `model_validate(base.model_dump() | update)` 完整校验，失败整体退回全局默认；`_fps_for` 另加 try/except 退回**字段声明默认档**（刻意不返回 0，否则变成不限频而撑爆带宽）。
- **浮点量级致标称帧率静默腰斩**：`time.time()` 处于 epoch 量级（~1.76e9）时 float64 间距约 2.4e-7 s，`now - last < 1/fps` 会把**恰好按标称周期到达**的帧误丢，10Hz 静默退化成约 5Hz。限频判据改带容差 `tol = max(1e-9, |now|*1e-15)`（与车端 `StreamRateLimiter` 同口径），新增扫 24 个相位的回归守卫证明标称周期不误丢。
- **Pydantic v2.11 实例访问 `model_fields` 已弃用**：改 `type(base).model_fields`（`model_fields_set` 是另一属性，未弃用），消除 17 条弃用告警。
- **`.env.example` 违背既有极简模板契约**：B1 初版逐条罗列 14 个调优键致模板 111 行，撞 `test_settings_env.py` 的 `<100` 行守护断言，且违背模板第 12–14 行明写的「绝大多数调优项**不在本模板罗列**」。精简为 7 行（**98 行**），只留开关与默认档说明，调优键指向 `models.py`/`user_manual.md`——**选择改模板而非放宽断言**，尊重仓库既有约定。
- **速率窗口锚点刻意区别于 `FrameHub.fps`**：同为 `(n-1)/span`、窗口 5.0s、样本上限 600，但右端锚 **`now`** 而非最后样本，使断流时速率衰减到 0；否则卡片会在看门狗已刹停后仍显标称速率，反而掩盖断流（FrameHub 另有 `age_s` 判 stale，此处没有）。

### 验证

- 全量 `pytest`：**1805 passed**（V3.8.18 基线 1677 + B2 `test_v390_edge_control.py` 56 项 + B4 `test_v390_edge_link_viz.py` 72 项）；`flake8` exit=0；`mypy` **Success（92 文件）**；全仓行覆盖 **84.49%**（≥80% 门禁，且**不低于 V3.8.18 基线 84.02%**）。
- B2 专项守卫：cmd_vel→throttle/brake/steer 换算（含倒车负值与符号约定）、看门狗刹停与恢复、控制源异常等同断流、`extra_params.edge_link` 三形态覆盖、Kafka 不可达快速失败不回退、脚本控制让位。
- B4 专项守卫：限频容差 24 相位扫描、速率断流衰减到 0、stats/summary 键集契约、看门狗可观测性、payload `edge_link` 段、运行器汇总、service 透出、viz 骨架、生命周期（mock Kafka 生产者/消费者工厂）、会话 boot/stop 信令、发送三条失败路径、Kafka 构建参数、配置覆盖非法值退回。
- **遵守编码规则 §10.2「禁止测试中 sleep()」**：消费循环测试改**同步驱动**（直调 `_consume_loop`，桩消费者批次耗尽即清 `_running` 自然退出），完全确定性、无线程调度抖动。此重构曾暴露一处测试自身陷阱：未注入桩消费者时 `_consume_loop` 走 `consumer is None → sleep → continue` 分支，而时钟桩的 `sleep` 是空操作 → **无限忙循环**；已补 `link._consumer` 注入修复。
- HunterEdge 侧：`sil_bridge_agent` **103 项单测**（mock rclpy / ROS 消息 / confluent_kafka / hunter_kafka）、`flake8` exit=0、`ruff`（F821/F822/F823/F811/F841）exit=0、`mypy` 复核通过——据 mypy 修正一处**类型不变量表达**（`on_message` 的 `stream` 改 `cast(str, ...)`：`decode_envelope` 已在入口拒绝非法 `stream`，但 `Optional[Dict[str, Any]]` 让检查器误报 `arg-type`；**零运行时行为变化**，改后四项门禁复跑全绿）；坐标系转换用**独立推导交叉校验**（先翻欧拉角再转四元数 ≡ 直接翻四元数分量、纯 yaw 与参考公式对照、单位范数），而非把实现公式抄进断言。
- **未做**：计划中的 docker-compose Kafka 环回集成测试需真实 broker，本环境不具备，改以**文档化实机验收剧本**替代（见 `user_manual.md`「真 SIL」章节）。

### 分发

镜像 tag `hunter-sim:3.9.0`；`pyproject.toml` 版本 `3.9.0`。车端配套 HunterEdge **V0.1.38**（`sil_bridge_agent` ROS 包 1.0.0）。

### 向后兼容与行为变化

- **默认零影响**：`EDGE_LINK_ENABLED` 默认 `false` → 不装配 EdgeLinkRuntime，SIL 仍走脚本自车，行为与 V3.8.18 完全一致。
- **平台契约零改动**：mode 仍是 `SIL`（不新增模式枚举）；10 个 `/api/v1/*` 端点、场景下发、`success_criteria`、结果回传全部沿用；车端→平台仍走现有 `hunter.<vid>.telemetry/event/health`。
- **追加字段**：`sim_status`/`sim_telemetry` 的 `edge_link` 为 `Optional`（未装配 `null`），旧消费方忽略即可；viz **未新增端点**。
- **开启后的行为变化（须知）**：① Kafka 不可达时实例**快速失败**并明确报错，**不再静默回退脚本自车**；② 自车控制权交车端，脚本确定性控制完全让位；③ 控制帧断流 >500ms **零速刹停保持**（对齐车端超时停车语义），面板显式标记控制源与看门狗态；④ 需车端同时起 HunterEdge SIL 模式，否则链路停在「等待车端」。
- **新增配置组**：`EDGE_LINK_*`（11 字段，均有合理默认，`.env.example` 只留开关一行）。

### 文档同步明细

- `README.md`：当前版本 → 3.9.0；能力清单补真 SIL 闭环；测试计数 1677 → 1805、覆盖率 84.02% → 84.49%。
- `user_manual.md`：版本头 → V3.9.0；新增「真 SIL 全栈闭环」章节（链路图/开启步骤/配置档位表/面板判读/**实机验收剧本**）+ FAQ。
- `deployment_and_operations.md`：版本头 → V3.9.0；新增 `### V3.8.18 → V3.9.0` 升级章节（含双端前置条件与回滚）。
- `docs/单机部署指南.md`：版本头 → V3.9.0；排障表补真 SIL 链路条目。
- `pyproject.toml`：`version` 3.8.18 → **3.9.0**。

---

## V3.9.1 — 真 SIL 首跑「假闭环」根因修复（edge Topic 自检补建 + 车端参与度入判 + 空产物跳过上传）

**发布日期**：2026-11-14
**版本定位**：问题修复（patch）。V3.9.0 把控制权交给车端后，实机首个场景跑出来的**不是闭环**，而是「车端没接上、自车原地刹停跑满时长，评估仍 `passed=True`」。本版按日志时间线逐层收敛：**Topic 缺失（首因）→ 发送阻塞与告警刷屏 → 控制回传 0 帧 → 看门狗刹停 → 评估假通过 → 空产物 422**。平台契约零改动；`EDGE_LINK_ENABLED=false` 时行为与 V3.9.0 完全一致。

### 背景（实机日志时间线）

| 环节 | 现象 | 根因 |
|------|------|------|
| 上行 Topic | 面板日志刷上千条 `kafka cluster ERROR ... Topic ... edge_sensor not found in cluster metadata` | HunterCore 9093 面关闭了 `auto.create.topics.enable`，而 `EdgeLinkRuntime` 此前**没有任何建 Topic 逻辑**（生产端是唯一 owner，车端消费者也建不了） |
| 上行阻塞 | 每条 `producer.send()` 阻塞满 `max_block_ms=1000` 后抛 `KafkaTimeoutError`：四路传感器「已发送 6/8/11/11」但「实际 Hz 0.0」，57 s 只挤进个位数帧 | Topic 元数据永远拿不到；**编码线程被同步阻塞**，`sensors_r1.mcap` 57 s 只录 50 帧 |
| 下行控制 | `edge_control` 消费者订阅的 Topic 同样不存在 → `control_received=0`，`/cmd_vel` 从未到达 | 同上（缺建 Topic 的下游后果） |
| 自车行为 | 看门狗按 500 ms 断流语义零速刹停，`ego_speed_stuck` 从 4 s 报到 51 s，全程 **0.00 m/s**；行人 `animal-1` 自然未被触发，「场景事件 共 0 条」 | 首因的必然后果 |
| 评估 | 仍 `passed=True` | ①场景时长到点 `completed=True` 就算完成，判据里**没有「车端是否参与」**这一项；②停驶兜底只在「平台不下发 `max_speed_deviation`」时生效，平台一旦给宽松阈值就能掩盖 0 m/s |
| 产物 | `/presign` 第 2 个产物失败 **422** | 唯一已知会触发平台 `file_size>=1` 校验的形态是 **0 字节 `events.jsonl`**（0 事件场景，挂了几版未修的遗留项），本场景恰好 0 事件 |

### 变更

1. **`cloud/edge_link.py` — Topic 自检/补建（首因修复）**：`start()` 在构建生产者/消费者**之前**先用 `KafkaAdminClient` 列 Topic，缺失则 `CreateTopics` 补建。**1 分区**（EdgeLink 以 `sim_id` 作 key，本就落同一分区保序，最省资源）；**RF = `min(3, broker 数)`**，**不用 `-1`**——kafka-python 的 `CreateTopics` 只到 v3，协议默认值语义不可靠，单 broker 现场必须为 1。**Topic 由本类预建、不引导手工建**（`sim_id` 每轮都变，手工 `kafka-topics.sh --topic carla.<sim_id>...` 无法作为常规手段）；**无权限建且 Topic 缺失** → `KafkaConnectionError` **快速失败**，报错给**权限口径**的两种修法：① 给 Kafka 主体（SASL/mTLS principal）授予 `carla.*` **前缀**的 `CREATE/DESCRIBE/READ/WRITE`（前缀 ACL 覆盖每轮变化的 `sim_id`）；② 单机测试环境可另开 broker `auto.create.topics.enable=true` 作兜底（预建在前，`CREATE` 仍需授）。**存在性自检本身失败只告警不阻断**（避免把只给读写 ACL 的现场误判为故障）；`TopicAlreadyExists` 视为并发竞态成功。
2. **Topic 供给路径（决策）**：常规路径是**仿真端实例创建时（`EdgeLinkRuntime.start()`）用 AdminClient 预建**两个 1 分区 Topic，**不做手工预建**——`sim_id` 每轮都变，手工建的 Topic 下轮就作废，也容易造成只测一轮就「看着好了」的假象。前置条件因此变成**权限口径**而非操作手册（见下）。
3. **`cloud/edge_link.py` — 发送失败告警节流**：Topic 缺失时每条 `send()` 都会抛异常（1Hz×5 流），旧版每秒刷 5 条同因告警、掩盖真正首因。改为**首条必报 + 其后每 10 s 汇总一条并附被抑制条数**（`_SEND_ERROR_LOG_INTERVAL_S = 10.0`），`send_errors` 计数与降级语义不变。
4. **`platform_adapter/executor.py` — 车端参与度入判**：SIL_EDGE 下把 `edge_link.stats["control_received"]` 作为 `edge_control_frames` 传入评估；**0 帧**时打 `edge_control_unavailable` 并判 fail，不再出现「车端没参与却通过」。未装配边缘链路传 `None`（不参与裁决，旧行为不变）。
5. **`eval_service/evaluation_engine.py` — 两道与平台阈值解耦的兜底**：①「整场没起步」判定（`_ego_never_moved`：最高速与 ramp 后均值**同时** < 期望 × `_EVAL_STOP_FRACTION`）改为**与平台阈值无关**，平台给 100 m/s 也拦；②新增 `edge_control_frames` / `edge_control_ok` 判据并入 `passed`，0 帧直接 `passed=False`（`None` 表示非边缘链路，不参与裁决）。
6. **`platform_adapter/artifacts.py` — 0 字节产物跳过 presign**：平台 schema 要求 `file_size >= 1`，0 字节必得 422 且只刷一条 WARNING。改为**跳过上传并保留本地文件**（日志 `产物为空（0 字节），跳过上传`），消掉 0 事件场景 `events.jsonl` 的 422。

### 验证

- 全量 `pytest`：**1818 passed**（V3.9.0 基线 1805 + **13 条新专项守卫**）；`flake8 src tests` **exit=0**；`mypy src` **Success（92 文件）**；全仓行覆盖 **84.45%**（≥80 门禁，与 V3.9.0 的 84.49% 基本持平——新增分支多于语句）。
- 新增守卫分布：`test_v390_edge_link_viz.py::TestTopicProvisioning` **7 条**（补建缺失并关闭 admin / 1 分区且 RF 封顶 / 已存在跳过创建 / `list_topics` 失败仅告警 / `TopicAlreadyExists` 视为成功 / 无权限快速失败且报错给 `carla.*` 前缀 ACL 与 broker `auto.create` 两种修法（并守住「手工预建不是常规手段」的反例断言）/ `start()` 先补建再建客户端）+ 发送告警**节流** 1 条；`test_eval_engine.py` **4 条**（平台宽松阈值仍拦「没起步」/ 0 帧判 fail / 有帧通过 / 未装配不参与裁决）；`test_platform_adapter_artifacts.py` **1 条**（0 字节不上传、本地保留）。

### 分发

镜像 tag `hunter-sim:3.9.1`；`pyproject.toml` 版本 `3.9.1`。

### 向后兼容与行为变化

- **默认零影响**：`EDGE_LINK_ENABLED=false` 时既不建 Topic 也不参与评估裁决，行为与 V3.9.0 完全一致。
- **开启真 SIL 后的行为变化**：①缺 Topic 时**自动补建**（账号有权限）；②无权限则**快速失败**并给出 `carla.*` 前缀 ACL / broker `auto.create` 两种修法，不再「静默跑满时长」；③`control_received=0` 的场景**评估必 fail**（`success_criteria.edge_control_ok=false`），车端未接入不再假通过；④平台下发宽松 `max_speed_deviation` **不再能掩盖整场 0 m/s**。
- **产物**：0 字节产物**只落本地不上传**（`uploaded=false`，`object_key` 保留本地约定路径），平台侧不再收到该文件；非空产物链路（含 bag）不受影响。

### 现场待办（非代码）

1. **代码同步**：本次日志来自 `D:\python\HunterSim`，改动在 `E:\python_work\HunterPilot\HunterSim`，需先同步/部署到运行机再复跑。
2. **Topic 供给与权限（不手工建）**：Topic 由 `start()` 用 AdminClient 预建（1 分区），**不要手工建**——`sim_id` 每轮都变，手工建的下一轮即失效。前置条件只剩**权限口径**，二选一：

   | 路径 | 做法 | 适用 |
   |------|------|------|
   | ① 单机测试环境 | broker `auto.create.topics.enable=true` + 给 Kafka 主体（SASL/mTLS principal）按 `carla.*` **前缀**授 `CREATE/DESCRIBE/READ/WRITE` | 快速联调；auto.create 只是兜底，四项 ACL 仍必需（预建在 `start()` 执行） |
   | ② 生产/受限环境 | 保持 auto.create 关闭，仅按 `carla.*` 前缀授 `CREATE/DESCRIBE/READ/WRITE`，由 AdminClient 预建 | 推荐，权限最小化且覆盖每轮新 `sim_id` |

   验证：实例创建后日志 `EdgeLink Topic 已创建：[…]`（第二轮起 Topic 已存在则无此行，属正常），面板五流实际 Hz 接近标称即供给正常。
3. **车端**：`sil_bridge_agent` 仍未启动时，本版**不会再「静默跑完并判通过」**，会明确落 `edge_control_ok=false` 的失败结论——失败即结论，不是回归。

### 已知遗留

- **平台侧待补字段级错误信息**：若第 2 个 422 的产物其实是 `eval.json` 而非 `events.jsonl`，现有客户端只能看到平台回的「参数错误」，无法继续定性（V3.8.9 已在客户端补截断响应体，但该 422 响应体内**无字段级信息**）。

### 文档同步明细

- `README.md`：当前版本 → 3.9.1；历史句补 V3.9.1（edge Topic 自检补建 / 车端参与度入判 / 空产物跳过上传）；测试计数 1805 → 1818。
- `user_manual.md`：版本头 → V3.9.1；§5.8 补「edge Topic 权限口径（AdminClient 预建，不手工建）」前置条件；§5.10/§5.12 补 0 帧失败语义与新验收点；FAQ 补 Topic 缺失、0 帧判 fail、0 字节产物三问。
- `deployment_and_operations.md`：版本头 → V3.9.1；新增 `### V3.9.0 → V3.9.1` 升级章节（含 Topic 权限口径与遗留项）；真 SIL 排障速查补 Topic 缺失/告警刷屏/评估假通过三行。
- `docs/单机部署指南.md`：版本头 → V3.9.1（三处）+ `huntersim version` 校验值；排障表补 edge Topic 与 0 帧假通过条目。
- `pyproject.toml`：`version` 3.9.0 → **3.9.1**。
---

## V3.9.2 — 真 SIL 无效跑收敛（首帧控制超时即失败 + 记录尺寸口径统一）

**发布日期**：2026-11-14
**版本定位**：问题修复（patch）。V3.9.1 让「车端没接上」这件事**判得出**了，但**判得太晚**：实机一轮 `control_received=0`，仿真端仍拉满 `duration_seconds`、录出 **1.87 GB** mcap、把整包上传完，最后才判 fail；同一轮面板还出现 `The message is 8376288 bytes ... max_request_size (1048576)` 的 `MessageSizeTooLargeError`（而面板「上行错误」显示 **0**）。本版两件事：①**首帧控制超时（默认 30 s）即结束场景判 fail**，把一次配置缺失从十几分钟压到半分钟；②**统一单条记录尺寸口径**（producer 显式 `max_request_size` + 按序列化后字节判限），不再让 kafka-python 默认 1 MiB 与仿真侧 4 MiB 帧上限互相打架。平台契约零改动。

### 背景（实机日志）

| 环节 | 现象 | 根因 |
|------|------|------|
| 供给 | `EdgeLink Topic 已创建：['carla.sim-….edge_sensor', 'carla.sim-….edge_control']` | V3.9.1 预建生效 |
| 上行 | 4803 帧 / mcap `1,872,402,894 bytes` / 面板「上行错误 0」 | 仿真端链路本身正常 |
| 下行 | `control_received=0 steps=2463`，`edge_control_unavailable: 车端整场未回传 /cmd_vel` | 车端 `sil_bridge` 未参与（非仿真端缺陷） |
| 收尾 | 看门狗全程零速刹停 → `ego_speed_stuck` 4 s → 79 s → **跑满时长才 fail**，bag 仍上传 | 没有「整场无控制」的时间上界 |
| 尺寸 | 面板红字 `The message is 8376288 bytes ... max_request_size (1048576)` | 所有 producer 都没设 `max_request_size`（kafka-python 默认 1 MiB），而 `EDGE_LINK_MAX_PAYLOAD_BYTES` 默认 4 MiB（base64 后约 5.6 MB），阈值口径不自洽 |

### 变更

1. **`common/models.py` + `cloud/edge_link.py` — 首帧控制超时（默认 30 s）**：新增 `EdgeLinkSettings.first_control_timeout_s`（`EDGE_LINK_FIRST_CONTROL_TIMEOUT_S`，默认 30，`0` 关闭，上限 600）。`step()` 首帧记 `_first_step_ts`；**会话已建立但从未收到任何 `/cmd_vel`** 且累计达到该时长时返回 `EdgeControl(0, 0, stale=True, fatal=True, reason=…)`。ERROR 只落一条（幂等），文案带车端排查指引：`sil_bridge` 是否在跑且绑定该 `sim_id`、`ros2 topic hz /cmd_vel`、`/auto_mission/start_mapping_cruise` 是否已启动。
2. **`scene_runner/builtin_scenario.py` — fatal 即场景失败**：`_apply_edge_control` 收到 `fatal` 直接 `raise CarlaSimulationError("edge_control", reason)`，复用既有失败路径（`SceneStatus.FAILED` → executor `_fail_instance`）；`upload_on_failure` 默认 False，故**不再上传残缺 mcap**。诊断仍落 `control_frames=0`，评估仍判 `edge_control_ok=false`（**失败即结论**，不是回归）。
3. **`cloud/kafka_limits.py`（新增）— 记录尺寸口径收敛一处**：`MAX_RECORD_BYTES = 1_048_576`（对齐 broker `message.max.bytes`）、`MAX_REQUEST_OVERHEAD_BYTES = 65_536`（协议头/批次预留）、`MAX_REQUEST_SIZE`。`edge_link` / `sim_data_producer` / `telemetry_producer` / `node_result_producer` / `vil_data_consumer`（DLQ）**全部显式**传 `max_request_size`，不再依赖 kafka-python 的默认值。
4. **`cloud/edge_link.py` — 按序列化后字节判限**：新增 `EdgeLinkSettings.max_record_bytes`（`EDGE_LINK_MAX_RECORD_BYTES`，默认 1 MiB，`ge=1024`）。`_send()` 在 `send()` **之前**按 `len(value)`（含 base64 膨胀与 JSON 信封）判限，超限丢弃 + `sensor_record_dropped` / `sensor_size_dropped[stream]` 计数 + **10 s 限频** WARNING（带 stream / 实际字节 / 上限 / 处置），不再把 `MessageSizeTooLargeError` 的裸异常栈抛给面板。`max_payload_bytes` 的语义收紧为「base64 **前**的单帧上限」。
5. **`cloud/sim_data_producer.py` — 超限记录不入缓冲**：`_send()` 同样先判 `MAX_RECORD_BYTES`，超限计 `SIM_DATA_DROPPED_TOTAL{reason="record_too_large"}` + 10 s 限频 WARNING 并返回 False；**不入重投缓冲**（超限记录每轮重投必然再失败，只会挤占真正可重投的消息）。
6. **可观测**：`edge_link.stats` 新增 `sensor_record_dropped` / `record_limit_bytes` / `first_control_timeout_s`；不进平台精简段 `summary()`（避免 10Hz 报文膨胀），viz 只读端点可取完整诊断。

### 验证

- 全量 `pytest`：**1832 passed**（V3.9.1 基线 1818 + **14 条新专项守卫**）；`flake8 src tests` **exit=0**；`mypy src` **Success（93 文件，新增 `cloud/kafka_limits.py`）**；全仓行覆盖 **84.50%**（≥80 门禁）。
- 新增守卫分布：`test_v390_edge_link_viz.py::TestFirstControlTimeout` **5 条**（到点才 fatal 且 2.0 s 前不 fatal / `0` 关闭 / 先到控制帧则永不 fatal / ERROR 只落一条 / stats 暴露配置值）+ `TestRecordSizeGate` **4 条**（超限在 `send()` 前丢弃且 `send_errors` 仍为 0 / 未超限照常发送 / 丢弃告警 10 s 限频 / 默认上限 1 MiB）+ producer kwargs 断言 `max_request_size = 记录上限 + 头预留`；`test_v390_edge_control.py` **2 条**（`fatal` → `CarlaSimulationError` 且不落假控制帧 / 无 reason 时用默认文案）；`test_sim_data_producer.py` **3 条**（超限不入缓冲 / 未超限照常发送 / `max_request_size` 对齐）。

### 分发

镜像 tag `hunter-sim:3.9.2`；`pyproject.toml` 版本 `3.9.2`。

### 向后兼容与行为变化

- **默认零影响**：`EDGE_LINK_ENABLED=false` 时既不建 Topic 也不参与裁决；`max_payload_bytes` 语义未变（仍是 base64 前）。新增 `max_request_size` 与 broker 默认 `message.max.bytes`（1 MiB）**等值**，正常负载（1Hz~50Hz 的 JPEG/点云/IMU/遥测）不受影响。
- **开启真 SIL 后的行为变化**：①整场无 `/cmd_vel` 的场景**30 s 内**以失败收尾，不再跑满时长、不再上传 GB 级残缺 mcap；②单条记录超 1 MiB 时**丢弃并计数**（`sensor_record_dropped` / `sim_data_dropped{reason="record_too_large"}`），日志给可执行处置，而不是把 `MessageSizeTooLargeError` 栈甩到面板。
- **想抬高交付上限**：必须**同时**改两处——broker `message.max.bytes`（含 topic 级覆盖）与 `EDGE_LINK_MAX_RECORD_BYTES`；只改一侧仍会在发送端或 broker 侧失败（`cloud/kafka_limits.py` 模块文档已写明）。

### 现场待办（非代码）

1. **代码同步**：本次日志来自 `D:\python\HunterSim`，改用 `E:\python_work\HunterPilot\HunterSim` 的 3.9.2 后复跑。
2. **车端 `sil_bridge_agent`**：本版不再让「车端没接上」空跑满时长——看到 `edge_control_unavailable ... 首帧控制超时` 即按 ERROR 里的三条指引检查（进程/`sim_id` 绑定、`ros2 topic hz /cmd_vel`、mapping cruise）。
3. **面板那条 8.3 MB 记录的定性**：请贴完整 traceback（本版已让仿真侧记录尺寸先于 `send()` 判限；若栈来自车端进程，属车端发端问题，仿真端口径已对齐）。

### 已知遗留

- **场景失败的上传语义**：当前由 `upload_on_failure`（默认 False）决定是否上传残缺 mcap，本版未改动该开关；若要「失败也留证据」，需显式开启并同步评估报告口径。
- **平台侧待补字段级错误信息**（沿用 V3.9.1 遗留）：产物 presign 422 的响应体内仍无字段级信息。

### 文档同步明细

- `README.md`：当前版本 → 3.9.2；历史句补 V3.9.2（首帧控制超时 / 记录尺寸口径统一）；测试计数 1818 → 1832。
- `user_manual.md`：版本头 → V3.9.2；§5.10 补「首帧控制超时 30 s 即判 fail」；§5.12 验收点补 `sensor_record_dropped`；FAQ 补「记录超限丢弃」与「为什么 30 s 就失败」两问。
- `deployment_and_operations.md`：版本头 → V3.9.2；新增 `### V3.9.1 → V3.9.2` 升级章节（含记录上限与 broker `message.max.bytes` 的联动）；真 SIL 排障速查补「记录超限」「首帧控制超时」两行。
- `docs/单机部署指南.md`：版本头 → V3.9.2 + `huntersim version` 校验值。
- `docs/真 SIL 全栈闭环（接入 HunterEdge）.md`：补「第二轮联调的收口（V3.9.2）」小节（首帧控制超时 + 记录尺寸口径单点收敛，及闭环验收口径再收紧一条）。
- `.env.example`：`EDGE_LINK_*` 段补 `EDGE_LINK_FIRST_CONTROL_TIMEOUT_S` / `EDGE_LINK_MAX_RECORD_BYTES` 注释默认值。
- `pyproject.toml`：`version` 3.9.1 → **3.9.2**。
---

## V3.10.0 — 可视化页面整体重排（排障视角重做布局 + 终态链路快照回显）

**发布日期**：2026-11-14
**版本定位**：功能变更（minor）。V3.9.2 之后排障时发现：`/viz` 把九块等权卡片平铺，日志挤在右下角只有半行宽，「看画面 → 找失败原因 → 对照日志」要在页面上来回滚；更要紧的是**面板结论与失败原因自相矛盾**——实例 `failed` 后 `EdgeLinkRuntime` 随场景销毁，`/viz/api/status` 的 `edge_link` 退回「未装配（脚本自车）」，页于是把一次「首帧控制超时失败」渲染成「脚本自车、无 Kafka 上行」。本版按排障路径重做整个页面，并修掉重排时暴露的三处面板缺陷。**平台契约零改动、无配置项变动、无 schema 迁移**。

> 布局定稿说明：本版布局被现场连否两稿——第一稿把右栏做成 `position: sticky` + 内部滚动（“左画面固定、右轨自己滚”），整页滑动时该栏浮在其它面板之上，实例状态压住传感器/交通参与者、场景事件被挤成一条缝；第二稿索性把九块面板压成一列全宽，比例与信息密度全失（标题栏冻住、实例状态占掉半屏、场景事件与日志被拆到页面两头）。**定稿回到原始两栏骨架**：左 `2fr` / 右 `1fr`，顶栏随页面滚走，右栏自上而下固定为「实例状态（实例/自车/模块同卡，行距与字号压紧、自车状态两列并排）→ 场景事件 → 仿真日志」，日志是唯一的弹性面板，拉伸到与左主栏等高，两栏底边齐平。

### 背景（现场日志与面板取证）

| 现象 | 定性 |
|------|------|
| 17:20:05 `create` → 17:20:13 `ready` → **17:20:44** `edge_control_unavailable: 会话已建立 30.0s …` → `failed` | V3.9.2 首帧控制超时**按设计生效**（车端 `control_received=0`、`steps=790`），不是回归 |
| 每 10 s 一条 `EdgeLink 记录超限丢弃：stream=depth bytes=4915401 limit=1048576` | depth 流序列化后 4.9 MB > 1 MiB，**该流全程 100% 丢弃**（V3.9.2 已从「裸栈刷屏」改为可诊断丢弃，但默认深度参数下仍交付不了，需降分辨率或抬 broker 上限） |
| `follow_condition_unmet`（`lead-1 ahead=18.5m`） | 场景声明跟车事件，自车 0 m/s 距离不缩短 → 条件永不满足（车端未接管的下游后果） |
| `自车期望蓝图 hunter_se 不可用，回退 vehicle.tesla.model3` + `mount table_uncalibrated` | 现场未装 HUNTER SE 蓝图与标定表；面板应能一眼看到，而不是埋在日志里 |
| 每 15 s `ego_speed_stuck desired=8.2 actual=0.00 autopilot=True` | SIL 下控制已交 `edge_link`，脚本自车的「卡低速」归因**属于噪声**，但仍在刷 |
| `McapRecorder closed: frames=1628, size=623139619B` | 31 s / 623 MB 本地膨胀（未上传，`upload_on_failure=false` 正确生效） |
| 实例 `failed` 后 SIL 卡片变成「未装配（脚本自车）」 | **前端缺陷**：与本场失败原因矛盾，本版修复 |

### 变更

1. **`visualization/assets/index.html` — 恢复两栏骨架并改右栏顺序**：顶栏（版本/运行时长 + 控制面/CARLA/平台/ROS2/SIL/场景六个状态灯 + 实例选择与 暂停/恢复/停止，**不再粘性**，随页面滚走）→ **左主栏**：画面（`16:9` 自适应）→ 交通参与者 → 传感器数据（统计表 + 深度/点云/IMU 三预览 + ROS2 映射）→ SIL 链路；**右栏**：实例状态（实例 / 自车状态 / 仿真端模块三段同一张卡）→ 场景事件 → 仿真日志。宽表（传感器 8 列、参与者 7 列）留在左主栏，不被右栏挤窄；两栏同一文档流，整页只有一条滚动条。**所有 DOM id、表头列数、`setInterval(gate(...)` 结构保持不变**，因此 `app.js` 与既有前端契约测试无需重写。
2. **`visualization/assets/style.css` — 布局重写**：`main` 用 `grid-template-columns: minmax(0,2fr) minmax(320px,1fr)`（左右 **2:1**，右栏不低于 320 px）；`main` 跨行拉伸、右栏日志 `flex:1 1 auto` 吃掉剩余高度，**两栏底边齐平**（取代旧版「右栏结束后一段页背景留白」）；实例状态卡压紧（段间距 4 px、行距 1 px、值 11 px）且自车状态 7 行短值两列并排，卡高约降三成；场景事件条目改为「时间 + 类型 / 整行描述」两行网格（三列并排在 400 px 右栏里会让类型压到描述上）；日志标题单行、工具栏独占一行（避免「仿真日志」被挤成「仿真日/志」）；`≤1024 px` 转单列（`display:contents` + `order`：画面 → 实例状态 → 场景事件 → 日志 → 参与者 → 传感器 → SIL）。
3. **`visualization/assets/app.js` — 终态链路快照（`state.lastEdge`）**：`edge_link.enabled===true` 时缓存快照；实例进入 `succeeded/failed/canceled` 且后端已回到「未装配」时，用 `detached:true` 回显最后一份快照（徽标 **SIL 已卸载**、卡片注「本场结束前最后快照」），切换实例即清空——面板结论不再与失败原因矛盾。
4. **空态占位**：新增 `.kv:empty::after` / `#imu-info:empty::after`，未出帧时显示「等待 IMU 帧…」（旧版是一块无法解释的空白）。
5. **`visualization/routes.py` — 资产可缓存性收敛**：`/viz` 与 `/viz/assets/*` 返回 `Cache-Control: no-cache`。资产名不带指纹，旧版无缓存头时浏览器启发式缓存会在升级后继续用旧 `style.css`/`app.js` 渲成「布局错乱」（本次开发中实测踩到，极易误判为样式回归）。
6. **回归守卫（`tests/test_viz_api.py`）**：`test_layout_uses_single_page_scroll` 断言 `.side-panel` 规则里没有 `position`/`overflow`/`max-height`、全文件只剩一处 `position: sticky`（表头），封死「右栏又变独立滚动区」；`test_panel_columns_are_kept` 断言左主栏承载画面/参与者/传感器/SIL、右栏自上而下为 实例状态 → 场景事件 → 日志，封死「事件区被挤掉或挪走」；`test_columns_keep_ratio_and_unpinned_topbar` 断言左右 2:1 分栏、`.topbar` 无 `position`（不冻结）、日志是右栏唯一弹性面板、自车状态为两列 `kv-tight`。

### 验证

- 全量 `pytest`：**1837 passed**（V3.9.2 基线 1832 + **5 条新守卫**：`test_assets_require_revalidation` 断言 `/viz` 与两资产的 `Cache-Control: no-cache`；`test_terminal_edge_snapshot_is_kept` 断言快照字段/徽标/切换清空；`test_layout_uses_single_page_scroll`、`test_panel_columns_are_kept`、`test_columns_keep_ratio_and_unpinned_topbar` 分别封死「右栏独立滚动」「事件区丢失/挪位」「比例与顶栏冻结」三条回归）；`flake8 src tests` **exit=0**；`mypy src` **Success（93 文件）**；全仓行覆盖 **84.49%**（≥80 门槛）。
- 前端专项：`test_viz_api.py` / `test_viz_launcher.py` / `test_probes_viz_proxy.py` / `test_state_visualizer.py` **119 passed**（含 `setInterval(gate(` 恰好 7 处、终态停轮询、上游退避、MJPEG 回探等既有契约）。
- 真渲染核对（静态页面 + 现场那场失败实例的真实数据，Chrome 无头截图，每次独立 profile 排除缓存干扰）：1920 / 1440 / 1123 / 780 四档**两栏比例一致、无浮层遮挡、无横向页面滚动、宽表不被截断**；1440 与 1123 下右栏「实例状态 → 场景事件 → 日志」顺序正确且两栏底边齐平；780 转单列后按「画面 → 实例状态 → 场景事件 → 日志 → 参与者 → 传感器 → SIL」排列；事件条目不再与类型文字重叠、日志标题不再折行、IMU/深度/点云空态文案正常。

### 分发

镜像 tag `hunter-sim:3.10.0`；`pyproject.toml` 版本 `3.10.0`。首次打开建议 `Ctrl+F5`（把旧版遗留的本地缓冲动掉）。

### 向后兼容与行为变化

- **接口与配置零影响**：未新增/修改任何 `/api/v1/*` 与 `/viz/api/*` 契约，未新增环境变量；前端仍为无构建步骤的同源静态资产。
- **行为变化（仅 UI）**：①页面保持「左主栏（画面/参与者/传感器/SIL）+ 右栏（实例·自车·模块 → 场景事件 → 日志）」左右 **2:1** 的两栏骨架，标题栏不再冻结，右栏日志拉伸到与左主栏等高使两栏底边齐平；②实例终态时 SIL 卡片保留本场快照（徽标「SIL 已卸载」），不再立即回到「脚本自车」；③`/viz` 与资产响应多一个 `Cache-Control: no-cache`（新增约几十字节响应头，对轮询端点无影响）。

### 现场待办（非代码，承接 V3.9.2 排障结论）

1. **depth 流记录超限**：`bytes=4915401 / limit=1048576`，需二选一——降 `EDGE_LINK_DEPTH_FPS` 或 `VIZ_DEPTH_MAX_WIDTH`/深度分辨率，或由运维抬 broker `message.max.bytes` 后**同步**改 `EDGE_LINK_MAX_RECORD_BYTES`（只改一侧仍失败）。
2. **车端未接入**：`control_received=0`，按 ERROR 里三条指引检查 `sil_bridge` 进程与 `sim_id` 绑定、`ros2 topic hz /cmd_vel`、`/auto_mission/start_mapping_cruise`。
3. **HUNTER SE 蓝图/标定缺失**：`hunter_se` 回退 `vehicle.tesla.model3`、`mount table_uncalibrated`，会影响外观与传感器安装位，需按部署文档安装蓝图与标定表。

### 已知遗留

- **SIL 下的 `ego_speed_stuck` 噪声**：控制已交 `edge_link` 时脚本自车的「卡低速」归因仍每 15 s 输出，本版只重排展示、未改日志抑制口径（属行为变更，留待单独版本评估）。
- **同一根因双 ERROR**：`edge_control_unavailable` 由 `cloud.edge_link` 与 `scene_runner.scene_runner_service` 各落一条（后者为包装），排障时需知两者同源。
- **右栏日志的空态留白**：日志是右栏唯一的弹性面板（拉伸以对齐两栏底边），当左主栏明显更高、日志又很短时，控制台下半部是一块空黑。要压缩它就得放弃「两栏底边齐平」，暂按齐平优先（不做粘性、不做独立滚动）。

### 文档同步明细

- `README.md`：当前版本 → 3.10.0；历史句补 V3.10.0（布局重排 / 终态链路快照 / 资产重验证）；测试计数 1832 → 1837；行覆盖实测 84.49%。
- `user_manual.md`：版本头 → V3.10.0；§6.2 新增「页面布局（V3.10.0 定稿）」与「静态资产缓存」两条，SIL 卡片补「终态实例回显本场最后快照」。
- `deployment_and_operations.md`：版本头 → V3.10.0；新增 `### V3.9.2 → V3.10.0` 升级章节（定性 / 变更摘要 / 升级 / 验收 / 回滚 / 遗留）。
- `docs/单机部署指南.md`：版本头 → V3.10.0（三处）+ `huntersim version` 校验值；排障表补「升级后仍是旧布局」一行。
- `pyproject.toml`：`version` 3.9.2 → **3.10.0**。

---

## V3.10.1 — 右栏垂直分配与双区滚动（场景事件 3 : 仿真日志 1）

**发布日期**：2026-11-14
**版本定位**：功能完善（patch）。V3.10.0 把页面收回两栏骨架后，右栏只剩「日志」一块弹性面板：**场景事件沿用旧版的 `max-height: 260px`，只够看两三条**，一场 24 条事件的场景有 20 多条永远看不到；日志反过来吃掉右栏约七成高度（≈1180 px）。本版把右栏剩余高度改为按 **3 : 1** 分给「场景事件 / 仿真日志」，两块**各自内部滚动**。仅改样式，**接口、配置、DOM 结构与 `app.js` 零改动**。

### 背景（为什么不是“再调一个 max-height”）

| 现象 | 定性 |
|------|------|
| 「场景事件」卡片只有 ~300 px（面板头 + 260 px 列表），24 条事件只显示 2~3 条 | 事件列表还留着旧版写死的 `max-height: 260px`，高度与右栏的剩余空间脱钩 |
| 仿真日志占掉右栏 ~70%（≈1180 px），而它同时只看到十来行 | 日志是右栏**唯一**的 `flex: 1 1 auto`，把所有剩余高度都吃掉了 |
| 事件再多也“看不到”，滚动条只在 260 px 的窄窗里出现 | 写死上限 + 内部滚动 ≠ 可读：窗口本身太小，滚也是为了看两三条 |
| 日志面板一旦压缩就把右栏撑破 | `.log-console` 还带着 `min-height: 220px`，容器再小也顶着不缩 |

### 变更

1. **`visualization/assets/style.css` — 右栏弹性分配改为 3 : 1**：`.col-side > .event-panel { flex: 3 1 0; min-height: 200px }`、`.col-side > .log-panel { flex: 1 1 0; min-height: 300px }`。`flex-basis` 归零后，两块高度**只看窗口剩余空间、不看事件/日志条数**（切换实例时右栏不会随数据跳高跳低）；`min-height` 是超短窗口的地板，避免某一块被压成一条缝。实例状态卡不受影响（仍按内容、约 476 px）。
2. **事件区：去掉写死上限，改为跟随分配 + 内部滚动**：`.event-list` 的 `max-height: 260px` 删除，改 `flex: 1 1 auto; min-height: 0`，保留 `overflow: auto`。1440 宽下事件区由 ~300 px 增至 **876 px**（约能同屏看 19 条），超过就滚。
3. **日志区：交给面板分配 + 内部滚动**：`.log-console` 的 `min-height` 220 → 0（不再反向撑高面板、不破坏 3:1），高度全部由 `.log-panel` 的 flex 决定，内容超出由既有 `overflow: auto` 滚动（1440 下 ≈307 px 面板 / 218 px 控制台，约 8 行）。
4. **单列（≤1024 px）保留固定滚动窗口**：单列下 `main` 不再做弹性分配，`.event-list { max-height: 360px; flex: 0 0 auto }`（否则上百条事件会把整页拉得很长），日志仍为 300 px 固定窗口。
5. **回归守卫（`tests/test_viz_api.py`）**：`test_columns_keep_ratio_and_unpinned_topbar` 的弹性断言由 `log-panel flex: 1 1 auto` 改为 **3:1**（`event-panel flex: 3 1 0` + `log-panel flex: 1 1 0`）；新增 `test_event_and_log_split_and_scroll` —— 断言事件列表规则里**不得再出现 `max-height`** 且必须 `overflow: auto`、`.log-console` 必须 `overflow: auto`、单列段必须退回 `max-height: 360px`。两条合起来封死「事件区又被写死上限」「某一块不能滚」两类回退。

### 验证

- 全量 `pytest`：**1838 passed**（V3.10.0 基线 1837 + **1 条新守卫** `test_event_and_log_split_and_scroll`）；`flake8 src tests` **exit=0**；`mypy src` **Success（93 文件）**。
- 前端专项：`test_viz_api.py` / `test_viz_launcher.py` / `test_probes_viz_proxy.py` / `test_state_visualizer.py` **120 passed**（V3.10.0 为 119）。
- 真渲染实测（离线静态页 + 24 条事件 + 40 行日志，Chrome 无头，读 DOM 实测高度，非目测）：

  | 视口 | 右栏 | 实例状态 | 场景事件 | 仿真日志 | 事件:日志 | 两区滚动 |
  |------|------|----------|----------|----------|-----------|----------|
  | 1440×1700 | 1679 | 476 | **876**（列表 822） | **307**（控制台 218） | 2.85 : 1 | 均有 |
  | 1123×1600 | 1513 | 502 | **691**（列表 637） | **300**（控制台 188） | 2.30 : 1 | 均有 |
  | 780×1600（单列） | — | 426 | 414（列表窗口 360） | 389（控制台 300） | — | 均有 |

  V3.10.0 同一页面为「事件 ≈300 / 日志 ≈1180」，本版事件区扩大约 **2.9 倍**、日志压缩到约 **1/3**；1123 这类笔电窗口下事件区仍有 691 px（约 13 条），不是「只多给一点点」。

### 分发

镜像 tag `hunter-sim:3.10.1`；`pyproject.toml` 版本 `3.10.1`。升级后刷新 `/viz`（建议 `Ctrl+F5`）。

### 向后兼容与行为变化

- **接口与配置零影响**：`/viz` 与 `/viz/assets/*` 之外的任何契约未动；未新增环境变量；HTML 结构与 `app.js` 未改（DOM id、表头列数、`setInterval(gate(...)` 七处全保持）。
- **行为变化（仅 UI）**：①右栏场景事件默认高度由 ~300 px 提升到 ~876 px（1440），超出内部滚动；②仿真日志压到 ~307 px，超出内部滚动；③两块高度不再随数据条数变化（只随窗口高度变化），切换实例时右栏不跳动；④页面级仍只有一条滚动条，顶栏仍不冻结。

### 已知遗留

- **事件很少时下半区留白**：3:1 是按窗口分配而非按条数分配，只有 2 条事件时事件卡下半部会空一截。这是「事件优先 + 高度稳定」的代价（按内容收缩会让右栏在两次轮询之间跳动，且日志区高度不可预测），暂不改。
- **V3.10.0 遗留项不变**：SIL 下 `ego_speed_stuck` 噪声、`edge_control_unavailable` 双 ERROR 同源、depth 流记录超限，均属行为变更，留待单独版本评估。

### 文档同步明细

- `README.md`：当前版本 → 3.10.1；历史句补 V3.10.1（右栏 3:1 分配与双区滚动）；测试计数 1837 → 1838（V3.10.1 新增 1 项守卫）。
- `user_manual.md`：版本头 → V3.10.1；§6.2「页面布局」补右栏 3:1 分配、两块各自滚动、单列 360 px 事件窗口。
- `deployment_and_operations.md`：版本头 → V3.10.1；新增 `### V3.10.0 → V3.10.1` 升级章节（定性 / 变更摘要 / 升级 / 验收 / 回滚 / 遗留）。
- `docs/单机部署指南.md`：版本头 → V3.10.1（三处）+ `huntersim version` 校验值。
- `pyproject.toml`：`version` 3.10.0 → **3.10.1**。

---

## V3.10.2 — 场景事件改为「三倍封顶 + 按内容增长」（V3.10.1 的 3:1 瓜分被现场打回）

**发布日期**：2026-11-14
**版本定位**：功能完善（patch）。V3.10.1 把右栏剩余高度按窗口 **3:1** 瓜分，事件区被拉到 ~876 px；现场按「**高度扩大太多了，原来的三倍即可**」打回——因为一场真实场景（尤其失败场）通常只产出 **2~4 条**事件，按窗口分配就会让卡内下半部全是空白。本版改为：**事件按内容增长、封顶到旧版约三倍**（列表 460 px，面板 ≈514 px，约 9~10 条），多出的高度还给日志。仅改样式，**接口、配置、DOM 结构与 `app.js` 零改动**。

### 背景（两种口径各自的问题）

| 现象 | 定性 |
|------|------|
| V3.10.1：事件区 876 px，而现场失败场景只产 2 条事件（卡内 ~700 px 空白） | 按窗口瓜分剩余高度 ⇒ 高度与数据量无关；现场要的是「能多装几条」，不是「占掉大半屏」 |
| 本版开发时一度把事件/日志都改成 `flex-basis: auto`，结果 40 行日志把整页撑到 **3490 px**、`scrollLog=false` | `flex-basis: auto` 的面板会把**内容高度**贡献给 grid 行高，弹性面板因此永远得不到「比内容短」的高度 ⇒ 日志必须 `flex: 1 1 **0**` |
| 旧版 `max-height: 260px` 只够两三条（上一轮报障的根因） | 写死上限太小；与「按窗口瓜分太大」是同一个问题的两头 |

### 变更

1. **`.col-side > .event-panel { flex: 0 0 auto }`**：事件卡不再瓜分剩余高度，按内容增长（2 条 ⇒ 面板 147 px，不留白）。
2. **`.event-list { max-height: 460px; flex: 0 0 auto; overflow: auto }`**：封顶取旧版两三条时面板高度（~147 px）的**约三倍**（列表 460 px / 面板 ≈514 px），约可同屏看 9~10 条，超出在卡内滚动。
3. **`.col-side > .log-panel { flex: 1 1 0; min-height: 300px }`**：日志重新吸收右栏剩余高度（1440 下 ≈640 px / 控制台 551 px，约 24 行）；**basis 必须为 0**（已写进注释与守卫，否则日志不滚动、整页被撑长）。
4. **单列（≤1024 px）共用同一封顶口径**：删掉 V3.10.1 单列专用的 `.event-list { max-height: 360px }`（不再维护两套高度），事件区沿用 460 px；日志仍为 300 px 固定窗口。
5. **回归守卫（`tests/test_viz_api.py`）**：`test_event_and_log_split_and_scroll` → `test_event_height_cap_and_both_panels_scroll`（断言事件列表必须 `max-height: 460px` + `overflow: auto`、`.log-console` 必须 `overflow: auto`、单列段日志仍为 300 px 窗口）；`test_columns_keep_ratio_and_unpinned_topbar` 的弹性断言改为 `event-panel flex: 0 0 auto` + `log-panel flex: 1 1 0`（封死「又变回按窗口瓜分」与「日志按内容撑高不滚动」两类回退）。

### 验证

- 全量 `pytest`：**1838 passed**（守卫改名与断言重写，条数不变）；`flake8 src tests` **exit=0**；`mypy src` **Success（93 文件）**；前端四项 **120 passed**。
- 真渲染实测（离线静态页 + Chrome 无头读 DOM 高度，分别跑 **24 条事件 / 2 条事件** 两份数据）：

  | 场景 | 视口 | 事件面板 | 事件列表 | 日志面板 / 控制台 | 两区滚动 | 整页高 |
  |------|------|----------|----------|----------------|----------|--------|
  | 24 条 | 1440×1700 | **514** | 460（封顶） | 640 / 551 | 均有 | 1808 |
  | 24 条 | 1123×1600 | **514** | 460（封顶） | 463 / 351 | 均有 | 1672 |
  | 24 条 | 780×1600（单列） | 514 | 460 | 389 / 300 | 均有 | 3157 |
  | 2 条 | 1440×1700 | **147**（按内容） | 93 | 1007 / 918 | 事件不滚（内容未超） | 1808 |

  对比：V3.10.1 同页事件区固定 876 px（**2 条时也 876 px**，空 700+ px）；旧版上限 260 px（只够 2~3 条）。本版 514 px 面板≈旧版两三条时的三倍，且不再随窗口抢高度。

### 分发

镜像 tag `hunter-sim:3.10.2`；`pyproject.toml` 版本 `3.10.2`。刷新 `/viz`（建议 `Ctrl+F5`）。

### 向后兼容与行为变化

- **接口与配置零影响**：未动任何 `/api/v1/*` 与 `/viz/api/*` 契约；HTML 结构与 `app.js` 未改。
- **行为变化（仅 UI）**：①事件区高度改为**按内容增长**、封顶 460 px 列表（面板 ≈514 px，约 9~10 条）；②日志重新吸收剩余高度（1440 下 ≈640 px）并内部滚动；③事件很少时事件卡不再留大片空白；④页面级仍只有一条滚动条，顶栏仍不冻结。

### 已知遗留

- **日志内容极少时下半部空黑**：日志仍是唯一弹性面板（拉伸以对齐两栏底边），只有几行日志时控制台会空一截——与 V3.10.0 同口径（齐平优先，不做粘性、不做双滚动条）。
- **V3.10.0 遗留项不变**：SIL 下 `ego_speed_stuck` 噪声、`edge_control_unavailable` 双 ERROR 同源、depth 流记录超限。

### 文档同步明细

- `README.md`：当前版本 → 3.10.2；历史句补 V3.10.2（事件三倍封顶 + 日志吸收剩余）；测试计数仍 1838（守卫改名）。
- `user_manual.md`：版本头 → V3.10.2；§6.2「页面布局」的右栏分配口径改为三倍封顶 + 按内容增长。
- `deployment_and_operations.md`：版本头 → V3.10.2；新增 `### V3.10.1 → V3.10.2` 升级章节（定性 / 变更摘要 / 升级 / 验收 / 回滚 / 遗留）。
- `docs/单机部署指南.md`：版本头 → V3.10.2（三处）+ `huntersim version` 校验值。
- `pyproject.toml`：`version` 3.10.1 → **3.10.2**。

---

## V3.10.3 — 真 SIL「车端在发、仿真端收不到」两端修复（boot 重发 + 控制消费组隔离）

**发布日期**：2026-12-01
**版本定位**：问题修复（patch）。V3.9.2 的首帧控制超时在实机连续两轮都触发了，但面板只剩一句 `edge_control_unavailable`，把两个独立的可修缺陷盖在同一个结论下：① 会话 boot 帧**只发一次**，车端晚启动（或 librdkafka 正则订阅还没发现新 `sim_id` 的 Topic）就永久错过它，车端 `SessionState` 永不 active → 整场 `pop_control()` 返回 None；② 控制下行消费组**全局共享** `carla-edge-control`，上一轮被强杀的进程留下僵尸成员，新一轮的分区分配要等 member 超时。本版两端各改一处：仿真端重发 boot + 消费组按实例隔离（本仓），车端 `auto.offset.reset` 改 `earliest` + 元数据刷新降到 5 s（HunterEdge 仓，需同步升级）。

### 背景（实机日志逐条对应）

| 现象 | 定性 |
|------|------|
| `control_received=0 steps=827` + 30 s 后 `edge_control_unavailable` | boot 只占 offset 0 一帧；车端若在场景开跑后才起（或元数据刷新未到），`auto.offset.reset=latest` 让它从**最新**开始消费，boot 已被跳过 |
| 车端 `/cmd_vel` 20 Hz 有输出，日志却是 `控制=0`、`rejected_frames` 持续上涨 | `SessionState.accepts()` 要求收到 boot 才 active；未 active 时控制帧全计入 rejected，`pop_control()` 恒 None |
| 面板 14:01:37 才出现分区分配，而场景 14:01:09 已判 fail | 共用消费组的残留成员持有分区直到 `session.timeout.ms`（15 s）+ rebalance，整段跨过 30 s 首帧窗口 |

### 变更（仿真端，本仓）

1. **boot 帧在首帧控制到达前每 2 s 幂等重发**（`cloud/edge_link.py`）：新增 `_BOOT_RESEND_INTERVAL_S = 2.0`；`step()` 里 `_boot_resend_due(now)` 成立时调 `_send_session("boot", announce=False)` 并累加 `_boot_resends`。重发只留 DEBUG（首次仍 INFO），**不动** `_first_step_ts`，所以首帧超时计时不受影响；一收到任何控制帧即停发。
2. **控制下行消费组每实例独立**：新增 `EdgeLinkRuntime.control_group_id` 属性 = `{EDGE_LINK_CONTROL_GROUP_ID}-{sim_id}`（配置值本身含 `{sim_id}` 模板或已含 sim_id 时不重复拼接），`_build_consumer()` 改用它；`stats` 新增 `control_group_id` / `boot_resends` 两键（viz 完整诊断可见，平台精简 11 键不变）。
3. **配置语义澄清**：`EdgeLinkSettings.control_group_id` 描述改为「组 ID **模板**，实际组名追加 `-{sim_id}`」，默认值不变（仍 `carla-edge-control`）。

### 变更（车端，HunterEdge 仓需同步升级）

- `hunter_agents/sil_bridge_agent/sil_bridge_agent/sil_bridge_agent.py` 传感器消费者：`auto.offset.reset` `latest` → **`earliest`**（新 Topic 的 offset 0 就是 boot 帧），并新增 `topic.metadata.refresh.interval.ms=5000`（librdkafka 默认 300 s，会把 30 s 首帧窗口整个吞掉）。对应单测断言同步改为 `earliest` + `5000`。
- **代价与约束**：`earliest` 意味着桥接长时间停机期间产生的历史 Topic 会被回放（先吃到旧会话的 boot）。因此车端 `sil-bridge` 必须 systemd 常驻（`Restart=on-failure`，模板见 `scripts/sil-bridge.service`），不要「跑一轮起一次」；常驻时它持续提交位点，不会堆积历史。

### 验证

- 全量 `pytest`：**1844 passed**（基线 1838 + 6 条新守卫）；`flake8 src tests` **exit=0**；`mypy src` **Success（93 文件）**。
- 新增守卫 `tests/test_v390_edge_link_viz.py::TestBootResendAndGroupIsolation`（6 项）：2 s 重发周期、收到控制后停发、重发不重置首帧超时、消费组每实例隔离、组名已含 sim_id 不重复拼、`{sim_id}` 模板只替换一次；同时把 `test_boot_sent_only_once` 更名 `test_boot_not_resent_within_period`（语义从「只发一次」改为「同一时刻不刷屏」），`test_consumer_kwargs` 的组名断言改为实例级。
- 实机验收（下一轮）：仿真端日志只应有 1 条 INFO `EdgeLink session boot`；车端 `sil_bridge` 日志出现 `session active: sim_id=...`；`control_received` 在 5~10 s 内 >0；面板可读 `boot_resends`（期望 0~2）与 `control_group_id`（带 sim_id 后缀）。

### 分发

镜像 tag `hunter-sim:3.10.3`；`pyproject.toml` 版本 `3.10.3`。

### 向后兼容与行为变化

- **接口零影响**：未新增环境变量；平台报文精简 11 键不变；`/viz` HTML/CSS/`app.js` 未改。
- **行为变化**：① 首帧控制未到期间，上行每 2 s 多一帧 boot（< 200 B，30 s 窗口内最多 15 帧）；② Kafka 侧每轮出现一个新消费组名，旧组随实例下线过期（不累积分区）；③ 现场若已经在 `EDGE_LINK_CONTROL_GROUP_ID` 里写了 `{sim_id}` 模板，行为等价。
- **未修**：本轮仍留 `ego_speed_stuck` 噪声与 depth 流（1280×720×32FC1 → base64 4.9 MB）超 1 MiB 必丢两条，需单独版本评估（前者等车端控制真正闭环后再看，后者要改流分辨率或 broker `message.max.bytes`）。

### 文档同步明细

- `README.md`：当前版本 → 3.10.3；历史句补 V3.10.3（boot 2 s 幂等重发 + 消费组每实例独立）；测试计数 1838 → 1844。
- `user_manual.md`：版本头 → V3.10.3；§5.11 补 `boot_resends`/`control_group_id` 判读与「车端 active 才收控制」的判据；§11 新增 `control_received=0` 排障 FAQ。
- `deployment_and_operations.md`：版本头 → V3.10.3；新增 `### V3.10.2 → V3.10.3` 升级章节（定性 / 变更摘要 / 车端同步 / 升级 / 验收 / 回滚 / 遗留）。
- `docs/单机部署指南.md`：版本头 → V3.10.3（三处）+ `huntersim version` 校验值。
- `docs/真 SIL 全栈闭环（接入 HunterEdge）.md`：补「第三轮实机联调收口（V3.10.3）」小节（两端 diff 与验收锚点）。
- `pyproject.toml`：`version` 3.10.2 → **3.10.3**。

---

## V3.10.4 — `/viz` 实例卡与终态面板显示口径修复（更新时间 / 航向 / 参与者 / SIL）

**发布日期**：2026-12-03
**版本定位**：问题修复（patch）。现场截图的红框「更新时间」直接上屏成 `2026-12-03 21:18:42.918243+08:00` 一类原始 ISO8601（带微秒与时区），同时审计发现实例卡还有几处会误导现场判读的数字：自车「航向」把弧度当度显示（1.57 rad → 1.6°）、「参与者」停在创建时的 0 而左侧交通参与者已显示 `1/1 已生成`、真 SIL 未收到任何控制帧时「最新指令」却显示 `v 0.00 · ω 0.00`。V3.10.4 实机复跑又暴露终态三处矛盾：`31.3 / 30.0 s` 却 100%、参与者列表 `0/0/0` 而实例卡 `7`、模块卡写「EdgeLink 已装配」而 SIL 徽标写「已卸载」。本版只改显示层与进度字段刷新，不动平台接口契约。

### 问题背景（截图逐项对应）

| 现象 | 定性 |
|------|------|
| 红框「更新时间」为 `2026-12-03 21:18:42.918243+08:00` | `InstanceRecord.to_view()` 输出原始 ISO8601；面板直接 `payload.updated_at` 上屏，微秒/时区后缀既长又与日志本地墙钟对不上 |
| 自车「航向」1.6°（实际约 90°） | `_get_ego_state()` 写入的 `heading/yaw` 是 `math.radians(rotation.yaw)`，`app.js` 直接拼 `°` |
| 实例卡「参与者 0」而参与者面板 `1/1 已生成` | `actors_count` 只在创建/下发时写入，`_persist_progress()` 未随运行器快照刷新 |
| SIL 卡「最新指令 v 0.00 m/s · ω 0.00 rad/s」 | 尚未收到控制帧时 `last_linear_x/last_angular_z` 仍是初始 0.0，显示成「已下发零速」 |
| 个别数值出现 `-0.00` | `toFixed()` 对极小负值的格式化产物，不是真实负值 |
| V3.10.4 实机：终态 `仿真时间 31.3 / 30.0 s` 但进度 100% | 收尾 tick 的 `elapsed_seconds` 略超场景上限，卡片直接原样上屏 |
| V3.10.4 实机：终态参与者列表 `声明 0 / 已生成 0`，实例卡却 `参与者 7` | 场景 cleanup 回收 Actor 后快照清空；实例卡 `actors_count` 保留本场最后值 |
| V3.10.4 实机：模块卡「EdgeLink 已装配」而 SIL 徽标「已卸载」 | 终态回显 `lastEdge` 快照，模块卡仍按 `enabled=true` 渲染 |

### 变更

1. **更新时间本地化（`visualization/assets/app.js`）**：新增 `parseTimestamp()` / `formatTimestamp()` / `timestampAge()`，兼容 ISO8601（`T` 或空格分隔、3/6 位微秒、`Z`/`±HH:MM`）与纯 epoch 秒；实例卡显示 `YYYY-MM-DD HH:mm:ss · N 前`，解析失败才回退原字符串。
2. **航向按度显示（`app.js`）**：`ego_state.heading/yaw`（弧度）× `180/π` 后按度保留一位小数；缺值仍显示 `—`。加速度补上 `m/s²` 单位。
3. **参与者数实时刷新（`platform_adapter/executor.py`）**：`_persist_progress()` 读取 `_runner_actor_states(runner)`，以 `len(已生成参与者) + 1（自车）` 回写 `actors_count`（`spawned=False` 的声明项不计）；运行器不支持该快照时保留原值。
4. **SIL 最新指令不再伪装（`app.js`）**：`control_received === 0` 时显示「—（尚未收到控制帧）」并标黄；收到控制帧后恢复 `v ... · ω ...`。
5. **负零归一（`app.js`）**：`num()` 把 `-0.00` / `-0` 规整为无负号文本。
6. **终态仿真时间截到上限（`app.js`）**：新增 `simTimeText()`，当 `current_time_s > total_time_s` 时显示值截到总时长（接口仍返回真实 elapsed），终态不再出现「31.3 / 30.0 s 却 100%」。
7. **参与者标签与终态列表（`app.js`）**：实例卡标签改为「参与者（含自车）」，与左侧「已生成 6」不再看起来矛盾；实例进入终态且快照已清空时，参与者面板不再显示 `0/0/0`，改为「实例已结束 · 参与者已回收」并指向实例卡本场数量。
8. **模块卡 SIL 状态（`app.js`）**：`edge.detached === true` 时显示「EdgeLink 已卸载（本场）」，与 SIL 徽标「SIL 已卸载」一致。

### 向后兼容

- **平台接口零变更**：`updated_at` / `actors_count` / `ego_state.heading` 的字段与单位不变（仍为 ISO8601 UTC / 世界 Actor 数 / 弧度），仅 `/viz` 展示换算；平台与其它消费方无需改动。
- `actors_count` 现在随进度周期（约 0.5 s）刷新，数值语义仍是「世界 Actor 数（含自车）」；无参与者的场景在运行器返回空快照时保留创建时的声明数。
- 无新增环境变量、无数据库迁移、无产物格式变化；车端（HunterEdge）无需升级。

### 验证

- 全量 `pytest -q`：**1847 passed**（基线 1844 + 3 条新守卫），无失败。
- 新增 `tests/test_viz_api.py::test_instance_panel_formats_time_and_heading`：时间格式化函数/更新时间行/弧度→度/未收到控制帧文案必须存在。
- 新增 `tests/test_viz_api.py::test_instance_panel_terminal_consistency`：终态时间截断、参与者含自车标签、参与者回收文案、EdgeLink 已卸载文案必须存在。
- 新增 `tests/test_platform_adapter_executor.py::test_persist_progress_syncs_live_participant_count`：声明 0 → 实时 1 个参与者 → 落库 `actors_count == 2`。
- `flake8 src tests`：无告警；`mypy src`：Success（93 文件）；`node --check src/hunter_sim/visualization/assets/app.js`：通过。

### 实机执行

1. `git pull` → `uv pip install -e .` → `huntersim version` 应为 `3.10.4` → 重启 `huntersim up`。
2. 打开 `/viz` 后按 `Ctrl+F5` 强刷（静态资产不带指纹，旧 `app.js` 可能被缓存）。
3. 实例卡「更新时间」应为本地 `YYYY-MM-DD HH:mm:ss · N 前`；「航向」与实际朝向一致（正东约 90.0°）。
4. 下发含 1 个交通参与者的 SIL 场景：左侧 `1/1 已生成` 时，实例卡「参与者（含自车）」应为 `2`（参与者 + 自车）。
5. 车端未起时 SIL 卡「最新指令」应为「—（尚未收到控制帧）」，不再出现 `v 0.00`。
6. 场景结束后：仿真时间不得显示成「当前 > 总时长」；参与者面板应写「实例已结束 · 参与者已回收」，而不是 `0/0/0`；模块卡 SIL 应写「EdgeLink 已卸载（本场）」。

### 分发

镜像 tag `hunter-sim:3.10.4`；`pyproject.toml` 版本 `3.10.4`；wheel / 容器版本号一致。

### 文档同步明细

- `README.md`：当前版本 → 3.10.4；历史句补 V3.10.4（更新时间本地化、航向按度、参与者数实时刷新、SIL 未收帧文案、负零归一、终态时间/参与者/EdgeLink 一致性）；测试计数 1844 → 1847。
- `user_manual.md`：版本头 → V3.10.4；§6.2 实例信息补显示口径；§11 新增「更新时间/航向为什么与接口原值不同」FAQ（含强刷提示）。
- `deployment_and_operations.md`：版本头 → V3.10.4；新增 `### V3.10.3 → V3.10.4` 升级章节（定性 / 变更摘要 / 升级 / 验收 / 回滚 / 遗留）。
- `docs/单机部署指南.md`：版本头 → V3.10.4（三处）+ `huntersim version` 校验值。
- `pyproject.toml`：`version` 3.10.3 → **3.10.4**。

### 待办 / 已知边界

- 更新时间按**浏览器本地时区**显示；跨时区远程访问时以浏览器为准，接口仍返回 ISO8601 UTC。
- 「参与者」沿用契约语义「世界 Actor 数（含自车）」，因此 1 个交通参与者时实例卡为 2；V3.10.4 起标签显式写「参与者（含自车）」。若现场希望只统计交通参与者，需要单独改字段语义（本轮未改，避免影响平台消费）。
- 终态参与者快照已被 cleanup 回收，面板只保留「已回收」说明，不回填最后列表；需要逐条复盘请查本场事件/日志或录制产物。
- 仿真时间显示在终态截到总时长；接口 `current_time_s` 仍是真实 elapsed（可能略超总时长）。
- 本版只修显示；SIL 整场收不到控制帧仍需按 V3.10.3 的 boot 重发 / 消费组隔离 / 车端 `earliest` 三项排查。

---

## V3.10.5 — 真 SIL 控制消费组固定已授权组名 + 建图轮减载 + 联调启动顺序

**发布日期**：2026-12-15
**版本定位**：问题修复（patch）。第四轮真 SIL 联调暴露阻塞项：控制下行消费组被 broker 拒为 `Broker: GroupAuthorization failed`。V3.10.3 把控制消费组改为每轮新建 `carla-edge-control-<sim_id>`，但 broker 侧按固定组名给仿真端 mTLS 主体授了 `GROUP` 权限，**topic 权限 ≠ group 权限**——即使 topic `carla.sim-*.edge_control` 已授 `READ/WRITE`，控制下行仍永远收不到帧，会话建立后 `control_received` 一直为 0，60 s 后仍被判 `edge_control_unavailable`。本版改用已授权的固定 `group.id`，同步建图轮减载配置与启动顺序约束。

### 问题背景（实机日志逐条对应）

| 现象 | 定性 |
|------|------|
| 仿真端日志 `Broker: GroupAuthorization failed` | 消费组 ACL 缺失：topic 的 `READ/WRITE` 不覆盖消费组 |
| 会话已建立但 `control_received=0`，60 s 后 `edge_control_unavailable` | 每轮新建 `carla-edge-control-<sim_id>` 未在 broker 授权列表，控制帧永远收不到 |
| 建图轮网络/磁盘压力大（depth 4.9 MB 超限、录制切片上传） | 默认 depth 10 fps + 1 MiB 记录上限 + 录制开启不适用于建图轮 |
| 先起车端 `hunter_sil_up.sh` 再起仿真端 | 车端 V0.3.8 可放行当轮起栈，但 60 s 后仿真端仍判 `edge_control_unavailable` |

### 变更

1. **控制下行消费组默认固定**（`cloud/edge_link.py`）：`EdgeLinkRuntime.control_group_id` 默认按 `EdgeLinkSettings.control_group_id` **字面值**使用（默认 `carla-edge-control`），不再每轮追加 `-{sim_id}`；仅当配置显式含 `{sim_id}` 模板时才按实例渲染（保留为现场已按前缀授 `GROUP` 权限时的 opt-in）。`start()` 日志新增 `group=`，便于现场核对实际消费组名。
2. **消费组 ACL 授权失败给出一次性明确提示**（`cloud/edge_link.py`）：`_consume_loop` 捕获 poll 异常，识别 `GroupAuthorizationFailedError` / `GroupAuthorization failed` 文案（`_is_group_auth_error`），仅落一条 ERROR（避免 0.5 s 刷屏），提示「`topic 权限 ≠ group 权限`」、应授 `GROUP READ/DESCRIBE on <组名>`（模板写法同时给出前缀如 `grp-*`）并保留 topic `READ`，或改用 broker 已授权固定组名 `EDGE_LINK_CONTROL_GROUP_ID`。
3. **配置语义更新**（`common/models.py`）：`EdgeLinkSettings.control_group_id` 描述改为「默认按字面值使用固定组，须与 broker 已授 GROUP 权限一致；仅显式 `{sim_id}` 模板才按实例渲染」。
4. **建图轮减载（配置口径，无新增代码开关）**：`.env` 置 `ADAPTER_RECORD_ENABLED=false` 时 `_start_recording` 记 `skipped_disabled` 跳过开录，`record_stats` 为空使 `_upload_recording` 直接返回，**同时关闭录制与 mcap 切片上传**；配合 `EDGE_LINK_DEPTH_FPS=1` 与 `EDGE_LINK_MAX_RECORD_BYTES=8388608`（8 MiB，须 ≤ broker `message.max.bytes`）。**改完必须 `huntersim down && huntersim up`** 重启生效。
5. **联调顺序固化到文档与模板**：先理顺仿真端 ACL 并重启 `huntersim up` 起新场景 → 再回车端跑 `hunter_sil_up.sh`；否则车端 V0.3.8 虽能放行当轮起栈，60 s 后仍会被仿真端判 `edge_control_unavailable`。

### 验证

- 全量 `pytest -q`：**1848 passed**（基线 1847 + 1 条新守卫：消费组 ACL 失败提示只落一条且含 `GROUP READ/DESCRIBE`、`carla-edge-control`、`topic 权限 ≠ group 权限`）；`flake8 src tests`、`mypy src` 通过。
- 新增/改写守卫 `tests/test_v390_edge_link_viz.py`：`test_control_group_is_fixed_authorized_group`（两实例组名一致且为 `carla-edge-control`）、`test_custom_fixed_group_passed_through`（自定义固定组原样透传）、`test_group_id_template_substituted_once`（模板 opt-in 且 ACL 提示含前缀）、`test_consume_loop_group_auth_error_logs_acl_hint_once`；`test_consumer_kwargs` 组名断言改为固定组；`test_default_record_limit_is_one_mib` 改为断言字段默认值并显式传参，与本地 `.env` 解耦。
- 录制相关测试（`test_adapter_recording_flow.py` / `test_platform_adapter_executor.py` / `integration/test_vil_e2e_control_plane.py`）显式传 `record_enabled=True`，不再受本地 `.env`（建图轮可能为 false）影响。
- 实机验收：仿真端日志无 `Broker: GroupAuthorization failed` / `消费组授权失败`；`EdgeLink runtime started` 的 `group=carla-edge-control`；会话建立后数秒内 `control_received > 0`，不再 60 s 报 `edge_control_unavailable`。

### 分发

镜像 tag `hunter-sim:3.10.5`；`pyproject.toml` 版本 `3.10.5`。

### 向后兼容与行为变化

- **接口零影响**：未新增环境变量；平台报文与 `/viz` 资产契约不变。
- **行为变化**：控制消费组默认名由 `carla-edge-control-<sim_id>` 回退为固定 `carla-edge-control`；V3.10.3 的每实例隔离仅在显式配置 `{sim_id}` 模板时保留。
- **运维前置**：broker 仍需给仿真端 mTLS 主体授 `GROUP READ/DESCRIBE on carla-edge-control` 及 topic `carla.sim-*.edge_control` 的 `READ/WRITE`；`EDGE_LINK_MAX_RECORD_BYTES=8388608` 须与 broker `message.max.bytes` 同步抬高。
- **CLI 说明**：本仓库 `huntersim` 无 `down` 子命令（仅 `up/doctor/carla-manager/probes/version/scene-check/connect`）；`huntersim down` 为现场外部编排封装，改 `.env` 后必须完整停栈再 `huntersim up` 生效。

### 文档同步明细

- `README.md`：当前版本 → 3.10.5；历史句补 V3.10.5（固定消费组、ACL ERROR 提示、建图轮减载与重启、联调顺序与验收）；`EDGE_LINK_` 配置表更新。
- `user_manual.md`：版本头 → V3.10.5；§5.9 配置表与「建图轮减载与 ACL」段；§5.11 会话绑定判据；§11 新增建图轮减载/ACL 排障 FAQ。
- `deployment_and_operations.md`：版本头 → V3.10.5；新增 `### V3.10.4 → V3.10.5` 升级章节（定性 / 变更 / 减载配置 / ACL 与顺序 / 升级 / 验收 / 回滚 / 遗留）。
- `docs/单机部署指南.md`：版本头 → V3.10.5（三处）+ 故障速查表新增 `GroupAuthorization failed` 与建图轮减载/重启顺序两行。
- `docs/真 SIL 全栈闭环（接入 HunterEdge）.md`：补「第四轮联调的收口（V3.10.5）」小节。
- `.env.example`：补 V3.10.5 固定消费组与建图轮减载说明（保持极简模板 <100 行）。
- `pyproject.toml`：`version` 3.10.4 → **3.10.5**。

---

## V3.11.0 — SIL/VIL 三端统一闭环：统一时钟 + 确定性复现 + VIL 双向约束 + 评估拆分 + 多引擎并行 + 自包含回放包

**发布日期**：2026-12-16
**版本定位**：功能新增（minor）。对齐 HunterCore V1.29.0 契约（`carla_vil_constraint.schema.json` 1.0.0、`carla_vil_state` safety/calib_version 扩展、`carla_sensor_data` 信封 sim_ts/step_id/run_id）与 HunterEdge V0.4.0（sil_bridge V0.2.0、vil_guard_agent V0.1.0、safety_guard V0.1.19）。`deterministic_straight`/TM 脚本基线保留不动。

### 根因 / 背景（本轮补齐的缺口）

| 缺口 | 后果 |
|------|------|
| 控制帧无 `sim_ts/step_id`，ROS stamp 用墙钟 | 看门狗/评估/虚实对齐全部基于墙钟，仿真时间加速/暂停/多实例时无法对齐 |
| 评估器 `ttc_samples=[]` 硬编码，无 THW/跟踪误差/虚实一致性 | 安全与跟踪质量不可评，`passed=True` 缺乏多维证据 |
| VIL 纯上行单向，无下行；车端 safety_guard 无虚拟输入 | 仿真无法向实车注入虚拟限速/危险区，VIL 只能「看」不能「干预」 |
| 无种子/状态重置；标定无版本 | 同场景两次结果不同；标定不一致时静默执行，虚实偏差无法归因 |
| executor 单 worker 串行，EnginePool 多端点能力闲置 | 多 CARLA 进程部署后仍只能排队单跑 |
| 无自包含回放包 | 复盘需东拼西凑产物，缺配置/时钟/种子快照无法复现 |

### 变更

**A. 统一时钟契约**
1. `cloud/edge_link.py`：`EdgeControl` 增 `sim_ts/step_id`（可选，旧车端兼容）；`_handle_control` 解析新字段；boot 会话信封 meta 增 `sim_ts/step_id/run_id/calib_version/seed`；`_publish_ego_state` 信封同步打标；看门狗在墙钟判据上叠加 **sim-time 滞后判据**（控制帧 sim_ts 落后当前 sim_time 超阈值 → stale 刹停）。
2. `scene_runner/scene_runner_service.py`：hook 签名扩展为 `control_driver(delta_seconds, sim_time, step_id)` / `pose_driver(delta_seconds, sim_time, step_id)`（inspect 签名探测，单参旧 hook 向后兼容）；新增 `clock_hook` 每 tick 广播 `(sim_time, step_id)`。
3. `sensor_sim/carla_ros_bridge.py`：启用时发布 `/clock`（rosgraph_msgs/Clock，sim_time），ROS 消息 stamp 改用 sim_time；`vil_mapper/frame_aligner.py` 对齐基准从 `time.time()` 切换为 sim_time（保留墙钟偏置诊断）。
4. `platform_adapter/executor.py`：样本与进度落库（0.5s）打标 `sim_time/step_id/run_id`；评估输入按 sim_time 排序去重。

**B. 确定性与状态隔离**
1. `scene_runner/builtin_scenario.py`：`load_scene` 接受 `seed`（缺省由 scene_id+case_key 派生），`random.seed`/`numpy.random.seed`/TM `set_random_seed` 三处同种子；控制器内部状态（低通滤波、事件滞回、卡滞计数）显式 reset；cleanup 幂等。
2. executor `_run` 前置 PREPARING 阶段：清理残留动态实体（复用 runner cleanup），失败/超时走同一幂等清理路径。

**C. VIL 双向闭环（下行只发约束，不发指令）**
1. 新增 `vil_mapper/vil_constraint_publisher.py`：从场景事件/虚拟冲突区（sudden_cross、cut_in 等触发器与 TTC/THW 越限）按安全等级生成 `speed_limit`/`danger_zone` 约束，10Hz latest-wins 发 `carla.{sim_id}.vil_constraint`（带 sim_ts/step_id/calib_version/ttl_ms，schema 对齐契约 1.0.0）。
2. `platform_adapter/vil.py`：`VILSettings` 新增 `constraint_enabled=False`（默认关）/`constraint_hz=10`/`constraint_ttl_ms=1000`（`VIL_CONSTRAINT_*` 可覆盖）；`step()` 随 tick 评估发布；`stats` 增 `constraints_published/active_level`。
3. 上行：`vil_state` 消费解析新增 `safety` 段（state/virtual_constraint_active/estop/intervention/source_timestamp）与 `calibration.calib_version`，透传到实例视图与一致性评估。

**D. 标定版本阻断校验**
1. `vil_mapper/calibration_manager.py` + `engine/coordinate_converter.py`：`CalibrationParams` 增 `calib_version`；`platform_adapter/scene_mapper.py map_calibration` 透传。
2. `VILRuntime.start()` / `EdgeLinkRuntime.start()`：会话标定版本与平台下发 `calib_version` 不一致 → 抛 `CalibrationMismatchError`，实例直接 FAILED（原因 `calibration_mismatch`），不静默执行。

**E. 评估体系拆分（`eval_service/evaluation_engine.py`）**
1. 新增三组指标 dataclass：`SafetyRuleMetrics`（min_ttc_s/min_thw_s/collision/near_miss/lane/red_light 违规）、`TrackingControlMetrics`（横向/纵向跟踪误差、jerk、执行器饱和占比）、`VILConsistencyMetrics`（孪生体 vs 实车位姿/速度偏差 RMS/max、约束触发时机偏差）；每项带 `truth_source: sim_ground_truth|vehicle_localization`。
2. `executor._evaluate`：`ttc_samples` 改从场景 metrics 同源导出（builtin_scenario 新增 `time_to_collision_s/time_headway_s` 导出列表）；跟踪误差以场景参考轨迹为真值；VIL 一致性用 vil_state 原始帧 vs CARLA ego 按 sim_time 线性插值对齐。
3. `eval.json`/`sim_metrics`/结果体增 `safety_rules`/`tracking_control`/`vil_consistency` 三段与 truth_source；等级判定沿用 success_criteria，新增可选键 `min_thw_s`、`max_tracking_error_m`、`max_twin_pose_error_m`。

**F. 多引擎并行与显式状态机**
1. `platform_adapter/executor.py`：单 worker 改 worker 池（`EXECUTION_MAX_WORKERS`，默认=端点数）；任务出队先经 `EnginePool.pick_free_endpoint(candidates, prefer_map_id)` 选点，无空闲端点 → 重排队（指数退避）而非 `EngineUnavailable` 失败；运行中周期 `renew()` 续租，看门狗回收 stale 租约并幂等清理。
2. 实例 record 增 `phase` 字段（PREPARING/RUNNING/PAUSED/DEGRADED/CLEANUP/ERROR），状态变更与进度落库透出；单世界 scene_id 幂等改为「同 scene_id 同配置合并、不同 run 允许并行」（suite run 显式带 case_key 区分）。
3. `engine/carla_mailbox.py` busy 语义保留（单端点单 owner 不变），并行发生在端点之间。

**G. 自包含回放包**
1. 新增 `platform_adapter/replay_bundle.py`：终态打包 `replay_manifest.json`（run_id、配置快照、calib_version、seed、引擎端点、版本四元组）、`clock_log.jsonl`（每 tick sim_time/step_id/墙钟）、`events.jsonl`、`eval.json`、`mapping.json`、mcap/rosbag 引用清单 → ArtifactManager 上传 + 结果体 `replay_bundle` 引用。

### 验证

- 全量 `pytest -q`：**2014 passed**，行覆盖 **84.72%**（门禁 fail_under=80）；`flake8 src tests`、`mypy src/hunter_sim`（strict）全绿。
- 新增专项守卫：edge_link 时钟字段与 sim-time 看门狗、hook 签名兼容、同 seed 两次轨迹哈希一致、vil_constraint 发布与 schema 校验、calib 阻断（calibration_mismatch）、评估三组指标与插值对齐、worker 池并行/重排队/租约回收、回放包完整性。
- 契约对齐：HunterCore `scripts/verify_data_layer.py` 36 项全过（含新 topic/schema/consumer-groups/DDL）。

### 分发

镜像 tag `hunter-sim:3.11.0`；`pyproject.toml` 版本 `3.11.0`。

### 向后兼容与行为变化

- **默认行为不变**：VIL 下行约束默认关（`VIL_CONSTRAINT_ENABLED=false`），需平台/配置显式开启；未开启时不发布 `vil_constraint`，存量链路零影响。
- hook 单参签名向后兼容；`EdgeControl.sim_ts/step_id` 可选，旧车端帧仍可消费（看门狗退回墙钟判据）。
- success_criteria 新键全部可选；未下发时评估口径与 V3.10.5 一致。
- **行为变化**：多端点配置（`EXECUTION_ENGINE_ENDPOINTS`）下由串行改并行（`EXECUTION_MAX_WORKERS` 默认=端点数）；单端点部署行为不变。标定版本不一致由静默执行改为 FAILED（`calibration_mismatch`）——这是有意的阻断，现场需保证平台下发与会话标定版本一致。

### 文档同步明细

- `README.md`：当前版本 → 3.11.0；数据面契约表补 `vil_constraint` 发布行；配置表补 `EXECUTION_MAX_WORKERS`/`VIL_CONSTRAINT_*`；门禁基线 → 2014 passed / 84.72%；容量边界改多端点并行口径。
- `user_manual.md`：版本头 → V3.11.0；新增 §5.14 统一时钟与确定性、§5.15 VIL 下行虚拟约束、§5.16 多引擎并行与回放包；§12 迁移表更新多引擎口径。
- `deployment_and_operations.md`：版本头 → V3.11.0；新增 `### V3.10.5 → V3.11.0` 升级章节（多端点配置/约束开关/标定阻断/验收/回滚）。
- `docs/单机部署指南.md`：版本头 → V3.11.0；故障速查表新增 calibration_mismatch、约束超时 fail-open、busy 重排队三行。
- `pyproject.toml`：`version` 3.10.5 → **3.11.0**。

---

## V3.12.0 — 帧屏障（EDGE_LINK_FRAME_BARRIER）+ 三态判定 INVALID + 数据质量摘要 qualitySummary（契约 1.1.0）

**发布日期**：2026-12-17
**版本定位**：功能新增（minor）。对齐 HunterCore V1.30.0 契约（`carla_sensor_data.schema.json` 1.1.0：`qualitySummary`、`verdict`/`invalidReasons`、`sim_metrics.data_quality`、信封顶层 `quality`）与 HunterEdge V0.5.0（sil_bridge V0.3.0 中继 `/clock` + `edge_control.quality`），落实《SIL-VIL 三端闭环改进方案》§5 阶段 2（S-B1 帧屏障 + S-B2 INVALID 判定）。既有脚本自车与旧车端行为不变。

### 根因 / 背景（本轮补齐的缺口）

| 缺口 | 后果 |
|------|------|
| 控制帧与传感器帧无步序屏障：车端可能用旧步序传感器算出的 `/cmd_vel` 驱动更新的仿真 tick | 闭环在时间上错位，弱网/抖动时出现「用旧感知控新车」的假闭环，评估结论不可信 |
| 评估只有 `passed` 二态：链路质量差（断流/丢帧/时钟停滞/控制饥荒）导致的失败与「算法真的没通过」混在一起 | `pass_rate` 被数据质量问题污染，无法区分「方案不行」与「这一跑数据不可信」 |
| 无统一数据质量摘要 | 平台/车端/仿真端各自数数，没有可对账的 qualitySummary 口径 |

### 变更

**A. S-B1 帧屏障与链路质量统计（`cloud/edge_link.py` + `common/models.py`）**
1. `EdgeLinkSettings` 新增 `frame_barrier: bool = False`（`EDGE_LINK_FRAME_BARRIER`，默认关，可被 `extra_params.edge_link` 逐实例覆盖）。
2. `publish_sensor` / `publish_ego_state` 记录已发布的最大 `step_id`（显式 `step_id` 优先，否则 `int(round(sim_ts / 0.02))`），并统一写入信封 `meta.step_id`（传感器信封顶层无 `step_id`，车端读 `meta.step_id`）。
3. 屏障开启时 `_handle_control` 仅接受 `step_id >= published_step_id` 的控制帧；落后帧判 `barrier_miss`：保持上一已应用控制（无上一控制则零速 stale）并累计计数；连续 miss（优先按 sim_time 差，回退墙钟）超 `sim_lag_timeout_ms` → 刹停 `stale=True, barrier_miss=True` 并粘滞标记（非 fatal），`status_override()` 报 `PAUSED/edge_control_barrier_timeout`。
4. 统计增强：发送失败计 `_stream_seq_gaps[stream]`；控制帧统计 `_max_control_gap_s` 与 `_control_seq_gaps`（控制 seq 缺口）。
5. 新增 `EdgeLinkRuntime.data_quality` property，输出 qualitySummary：`streams`（rgb/depth/lidar/imu/ego_state 五流 `frames/drops/drop_rate/seq_gaps`）、`clock_stalled_ms`、`control_frames`、`control_seq_gaps`、`barrier_miss`、`barrier_timeout`、`first_control_timeout`、`quality_flags`（九词受控词表去重保序）；`stats` 增 `frame_barrier/barrier_miss/barrier_timeout/quality_flags`。

**B. S-B2 三态判定 INVALID（`eval_service/evaluation_engine.py`）**
1. 新增常量 `VERDICT_PASSED/FAILED/INVALID`、`VERDICTS`、`INVALID_REASONS`（九词受控词表，与 HunterCore schema 对齐）、`KEY_QUALITY_STREAMS=("lidar","imu","rgb")`、`MAX_KEY_STREAM_DROP_RATE=0.001`、`MAX_STREAM_SEQ_GAP_RATE=0.01`。
2. 新增 `derive_invalid_reasons(data_quality, vehicle_states, edge_control_frames=None)`：关键流无帧或丢帧率超 0.1% / 空车辆状态 → `stream_stalled`；控制帧 0 帧 → `control_starved`；`clock_stalled`/`clock_regressed`/`first_control_timeout`/`data_barrier_timeout`/`calibration_mismatch`/`barrier_miss` 直通；单流 seq 跳号率 >1% → `seq_gap`；`data_quality=None` 返回 `[]`（旧两态语义不变）。
3. `SceneEvaluationResult` 增 `verdict`/`invalid_reasons`/`data_quality`（由 `passed` 推导缺省 `verdict`；`to_dict()` 写入三键）。`evaluate_scene(..., data_quality=None)`：INVALID 时强制 `passed=False`、等级 D，INVALID 不计入等级/pass_rate；`publish_results` 透传三键到 `build_sim_metrics`。
4. `BatchEvaluator`：新增 `_valid_results()` 排除 INVALID；`overall_grade` 与旧 summary 键按有效场景计算；summary 增 `valid_scenes/invalid/invalid_scenes/invalid_reasons`，`results` 保留全量。

**C. 平台契约 1.1.0（`cloud/sim_data_mapper.py`）**
1. `SCHEMA_VERSION` 1.0.0 → **1.1.0**（对齐 HunterCore V1.30.0；schema `schema_version` 枚举兼容旧 1.0.0）。
2. `SimStatusPayload` 增可选 `verdict`/`invalid_reasons`（`build_sim_status` 中为 None 时从 payload 移除，schema 不接受 null）；`_envelope`/`build_sim_status`/`build_sim_metrics` 增可选 `quality`（仅非 None 写顶层 `"quality"`）。
3. `build_sim_metrics` 增可选 `verdict`/`invalid_reasons`/`data_quality`/`quality`（仅非 None 写入 payload，旧键集不变）。
4. `replay_bundle.py` manifest 增 `verdict`/`invalid_reasons`/`data_quality` 三键（evaluation 非 dict 时降级 `None/[]/{}`）。
5. `platform_adapter/executor.py`：`_evaluate` 读取 `edge_link.data_quality`（dict 才用）传 `evaluate_scene`；`_complete_instance` 结果体增 `verdict`/`invalid_reasons`；`_publish` 透传四参数；`_maybe_upload_on_failure` 合并三键。

### 验证

- 全量 `pytest -q`：**2050 passed**（V3.11.0 基线 2014 → 新增 36 项），行覆盖 **84.85%**（门禁 fail_under=80）；`flake8 src tests`、`mypy src/hunter_sim`（strict，97 个源文件）全绿。
- 新增专项守卫 `tests/test_v3120_frame_barrier_verdict.py`（36 项）：帧屏障设置/运行时 7 项（`meta.step_id` 打标、显式 step_id、barrier_miss 保持上一控制并计数、无已应用控制时刹停、连续 miss 超时刹停并 PAUSED、barrier 关闭保持旧行为）、`data_quality` 6 项（结构、受控词表、clock_regressed、clock_stalled、发送失败 seq_gap、control_seq_gaps、first_control_timeout）、`derive_invalid_reasons` 9 项、`evaluate_scene` verdict 4 项、`BatchEvaluator` INVALID 汇总 2 项、`sim_data_mapper` 1.1.0 5 项（版本号/旧键集不变/新字段写入）、`executor` quality 透传 2 项。
- 回归适配：`tests/test_v3110_replay_bundle.py`（`sim_contract` 1.1.0 + manifest 三键断言）、`tests/test_v390_edge_link_viz.py`（传感器信封 `meta` 增 `step_id` 后放宽精确相等断言）。
- 契约对齐：HunterCore `scripts/verify_data_layer.py` 36 项全过。

### 分发

镜像 tag `hunter-sim:3.12.0`；`pyproject.toml` 版本 `3.12.0`。

### 向后兼容与行为变化

- **默认行为不变**：`EDGE_LINK_FRAME_BARRIER=false`（默认关）时控制帧处理、看门狗语义与 V3.11.0 一致；`EDGE_LINK_ENABLED=false` 时完全不受影响。
- `data_quality=None`（旧调用/非 SIL 路径）时 `evaluate_scene` 保持二态，`verdict` 由 `passed` 推导、`invalid_reasons=[]`；非 None 才可能判 INVALID。
- 契约 1.1.0 新字段全部可选：`sim_status` 无质量数据时不写 `verdict`/`invalid_reasons` 键（旧键集不变），`sim_metrics` 不写 `verdict`/`invalid_reasons`/`data_quality`，信封不写顶层 `quality`——旧版平台可照常消费。
- **行为变化**：① 传感器/自车信封 `meta` 统一增 `step_id`（车端 v0.5.0 起读 `meta.step_id`，旧车端忽略多余键但 `edge_link` 帧屏障对齐依赖该字段）；② SIL_EDGE 下评估接入 `data_quality`，链路质量差（关键流丢帧率 >0.1%、seq 跳号率 >1%、控制/时钟异常）会判 `INVALID` 而非 `FAILED`，`BatchEvaluator` 的通过率分母只含有效场景；③ barrier 开启后连续 miss 超 `sim_lag_timeout_ms` 会以 `PAUSED` 刹停（非 fatal，恢复控制步序后可继续）。

### 文档同步明细

- `README.md`：当前版本 → 3.12.0 并追加 V3.12.0 摘要；数据面契约表补契约 1.1.0 说明；`EDGE_LINK_` 配置行补 `sim_lag_timeout_ms`/`frame_barrier`；门禁基线 → 2050 passed / 84.85%。
- `user_manual.md`：版本头 → V3.12.0；§5.9 配置表补 `EDGE_LINK_FRAME_BARRIER`；新增 §5.17 数据质量与三态判定；FAQ 增 INVALID 与帧屏障问答。
- `deployment_and_operations.md`：版本头 → V3.12.0；新增 `### V3.11.0 → V3.12.0` 升级章节；真 SIL 排障速查表补 INVALID / barrier_timeout 行。
- `docs/单机部署指南.md`：版本头 → V3.12.0；真 SIL 配置与故障速查表补帧屏障/INVALID 行。
- `.env.example`：EDGE_LINK 注释区补 `EDGE_LINK_FRAME_BARRIER=false` 说明。
- `pyproject.toml`：`version` 3.11.0 → **3.12.0**。

---

## V3.12.1 — 三端审查整改：帧屏障/seq/快照口径修复 + 车端 quality 闭环（H1/H2/H3/H4/H5/H6/M1/M2/M3）

**发布日期**：2026-12-17
**版本定位**：问题修复（patch）。按三端代码审查逐项修复 HunterSim 项 H1–H6 / M1–M3（M6 测试补齐），并补齐 **H2 车端 `quality` 闭环**（消费 `edge_control.quality` 并入 `data_quality`/INVALID 判据，对齐 HunterCore V1.30.1 / HunterEdge V0.5.1）。默认行为与 V3.12.0 保持一致（`EDGE_LINK_ENABLED=false`、`EDGE_LINK_FRAME_BARRIER=false` 时脚本自车与旧车端不受影响）。

### 根因 / 背景（本次审查发现的问题）

| 编号 | 问题 | 后果 |
|------|------|------|
| H1 | 传感器上行 `seq` 全局单调（全部流共用一个计数器） | 与接口规范 §5.2「单流单调递增」不符，车端按流统计 `seq_gaps` 会把跨流跳变误记缺口 |
| H2 | 评估未消费车端回传的 `edge_control.quality` | 车端侧解码失败/限频/时钟停滞/seq 缺口在评估侧不可见，INVALID 判据只剩仿真本端视角 |
| H3 | `data_quality` 每 tick 随墙钟实时计算、未启用流也输出 | 收尾耗时污染评估读到的快照；未启用流被当成「无帧」误判 `stream_stalled` |
| H4 | 关键流判据要求 lidar/imu/rgb **全部**有效 | 单路关键流异常被放大为整场 INVALID |
| H5 | INVALID 时仍给出 `grade=D` | 与规范 §7.2「INVALID 不算等级」矛盾，平台/报告会把数据坏掉的一跑记为 D 档 |
| H6 | 帧屏障只在下行收到控制帧时判落后，tick 本身不等待 | 控制帧晚到一步即绕过屏障，屏障无法真正对齐步序 |
| M1 | 暂停/恢复（相邻 step 间隔远大于 tick 周期）被误判时钟停滞/看门狗/屏障超时 | 人工暂停后恢复直接 INVALID 或刹停 |
| M2 | 限频用「上次成功发送时刻」且发送失败时已提交计数 | 失败后序号/计数与真实不符，重试被限频吞掉 |
| M3 | `step_id` 缺失时硬编码 50Hz（`/0.02`）换算 | 非 50Hz 步长场景下 `meta.step_id` 漂移，屏障对齐错误 |

### 变更

**A. `cloud/edge_link.py`（H1/H2/H3/H6/M1/M2/M3）**
1. **H1**：`_seq_by_stream: dict[str, int]` 取代单一 `_seq`，各流 `seq` 独立从 0 递增。
2. **H2**：`_handle_control` 解析控制帧可选 `quality` 快照（`_parse_edge_quality`），暂存 `_edge_quality`/`_edge_quality_flags`；`data_quality` property 新增可选 `edge_side` 段（`recv`/`last_sim_ts`/`clock_stalled_ms`/`quality_flags` 9 词受控词表），并并入顶层 `quality_flags`。
3. **H3**：新增 `freeze_quality()` 在 `stop()` 停止前冻结 `_final_quality` 快照（此后 `data_quality` 不再随墙钟变化）；`_seen_streams` 只输出实际发布过的流；`_data_quality_locked` 优先返回冻结态。
4. **H6**：新增 `_control_cond = threading.Condition(self._lock)`；`step()` 在屏障开启且本 tick 尚无满足步序的控制帧时做**每 tick 有界门控等待**（`_handle_control` 收到新帧唤醒，超时按看门狗刹停）。
5. **M1**：`_RESUME_GAP_MIN_S=1.0`、`_RESUME_GRACE_MIN_S=1.0`——相邻 `step()` 墙钟间隔超过 `max(1.0, 10×步长)` 视为暂停后恢复：重置时钟基线（`_last_advance_wall`/`_barrier_miss_since_wall`）、置恢复宽限窗口（期间不计时钟停滞/屏障超时），`_suppress_control_gap_once`/`_watchdog_tripped_any` 抑制一次性控制间隔误判。
6. **M2**：限频节流改用 `_last_attempt_ts`（上次尝试时刻）；发送**成功**后才提交 `_sent_counts`/`seq`，失败计 `_send_failures` 并计入 drops。
7. **M3**：`_step_delta_s` 记录 `step()` 实际 `delta_seconds`，显式 `step_id` 缺失时按实际步长回退换算（不再硬编码 `/0.02`）；`scene_runner/builtin_scenario.py` 透传 `step_id`（显式传入则写入 `meta.step_id`，缺失则不写该键）。
8. **L3 写入约定**：`executor.py` 评估回传始终写 `invalid_reasons`（无原因 `[]`）与 `quality`（`data_quality` 快照）；`_evaluate` 前调用 `freeze_quality()`（H3），收尾耗时不影响停滞判定。

**B. `eval_service/evaluation_engine.py` + `evaluation_report.py`（H2/H4/H5）**
1. **H2**：新增 `EDGE_CLOCK_STALLED_MS = 1000.0`；`derive_invalid_reasons` 消费 `data_quality["edge_side"]`：`clock_stalled_ms > 1000` → `clock_stalled`；各流 `seq_gaps / recv`（`recv=0` 时分母取 gaps）> 1% → `seq_gap`；`quality_flags` 受控词直通。
2. **H4**：关键流判据改为「lidar/imu/rgb **至少一路**有帧且丢帧率 ≤ 0.1% 即有效」（`key_stream_ok`），全部关键流无效/缺失才判 `stream_stalled`。
3. **H5**：`SceneEvaluationResult.grade: Optional[EvalGrade]`，INVALID 时 `grade=None`；`to_dict()` 与 `evaluation_report` 输出 `"grade": None`；`build_sim_metrics` 写 `"grade": None`。

**C. `cloud/sim_data_mapper.py` + `platform_adapter/executor.py`（H5/H2 透传）**
1. `build_sim_metrics` 的 `grade` 仅非 None 写入有效等级，None 写 `null`。
2. `executor` 结果体 `grade=... if not None`、上报 `"grade": evaluation.get("grade") or ""`（INVALID 不伪造等级）。

**D. 测试（M6）**
- `tests/test_v3120_frame_barrier_verdict.py`（+263 行）：屏障门控等待（H6）、发送失败计 drops 不记 seq_gap（M2）、只输出已见流（H3）、`freeze_quality` 忽略收尾耗时（H3）、车端 `edge_side` 并入（H2）、暂停恢复不判 INVALID（M1）、看门狗间隔判 `control_starved`、`step_id` 回退按实际步长（M3）、全部关键流无效才是 `stream_stalled`（H4）、`edge_side` 判据（H2）、`sim_metrics` INVALID 不写 grade（H5）、`builtin_scenario` 透传/省略 `step_id`。
- `tests/test_v390_edge_control.py`（+18 行）、`tests/test_v3110_clock_contract.py`（4 行）、`tests/test_v390_edge_link_viz.py`（13 行）：适配单流 `seq` 与信封新字段。

### 验证

- 全量 `pytest tests -q`：**2062 passed**（V3.12.0 基线 2050 → 净增 12 项；93 warnings）；`tests/test_settings_env.py` 19 passed。
- `flake8 src tests`：**0 告警**；`mypy src/hunter_sim`（strict）：**97 个源文件 0 错误**。
- 契约对齐：HunterCore `scripts/verify_data_layer.py` **37 项全过**（含新增 `edge_side`/三态门禁）、`verify_infra.py` 全过；HunterCore scene-service `app/tests` 556 passed、data-analytics `app/tests` 129 passed。

### 分发

镜像 tag `hunter-sim:3.12.1`；`pyproject.toml` 版本 `3.12.1`。

### 向后兼容与行为变化

- **默认行为不变**：`EDGE_LINK_ENABLED=false` 时与 V3.12.0 一致；`EDGE_LINK_FRAME_BARRIER=false` 时屏障不生效（H6 门控等待仅在屏障开启时启用）。
- **INVALID 不再给等级**：`verdict=INVALID` 时 `grade` 由 `"D"` 改为 `null`（对齐规范 §7.2 与 HunterCore V1.30.1）；下游若把 `grade` 当必填字符串消费需容忍 `null`。
- **旧车端（不带 `quality`）行为不变**：`edge_side` 仅在收到车端 `quality` 时出现；HunterEdge V0.5.1 正常帧按 1Hz 节流携带快照（累计计数，latest-wins 不丢计数）。
- **关键流判据放宽**：单关键流异常不再自动 INVALID（全部关键流无效才判 `stream_stalled`），同时新增 `edge_side.clock_stalled_ms`/`seq_gaps` 判据。
- **告警影响**：传感器信封 `seq` 改为单流递增后，依赖旧全局单调 `seq` 的外部消费方需按 `stream` 分桶统计。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.0 → **3.12.1**。
- `README.md`：当前版本 → 3.12.1 并追加 V3.12.1 摘要；契约说明补 INVALID `grade=null`/`edge_side`；门禁基线 → 2062 passed（flake8/mypy 已重跑）。
- `user_manual.md`：版本头 → V3.12.1；§5.17 补 V3.12.1 口径（H1–H6/M1–M3）；FAQ 增 INVALID grade null 与暂停恢复/屏障门控问答。
- `deployment_and_operations.md`：版本头 → V3.12.1；新增 `### V3.12.0 → V3.12.1` 升级章节；真 SIL 排障速查表补 `edge_side`/grade null 行。
- `docs/单机部署指南.md`：版本头 → V3.12.1；真 SIL 配置项补 V3.12.1 行为说明与验收条目。
- `.env.example`：本次无新增环境变量（H1–M3 为内部语义修复，H6/M1 常量为代码内置），无须改动。

---

## V3.12.2 — 现场真 SIL 日志全量修复：帧屏障非阻塞 + 容忍窗口、场景 elapsed 改仿真时钟、/viz 透传 verdict/invalid_reasons

**发布日期**：2026-12-18
**版本定位**：问题修复（patch）。依据现场真 SIL 日志（仿真端 `huntersim up` 日志 + 车端 `hunter_sil_up.sh` 日志 + `/viz` 截图）逐项修复帧屏障阻塞、场景时钟混用与面板结论展示，并配套 HunterEdge V0.5.2（车端时钟单调 + 流帧龄阈值自适应）/ HunterCore V1.30.2（无契约变更）。**默认行为不变**：`EDGE_LINK_FRAME_BARRIER=false` 时与 V3.12.1 一致；契约仍为 1.1.0；新增一个可选环境变量 `EDGE_LINK_FRAME_BARRIER_SLACK_STEPS`（默认 10）。

### 根因 / 背景（现场真 SIL 日志诊断）

| 编号 | 问题 | 后果 |
|------|------|------|
| P0 | 帧屏障（V3.12.1 H6）每 tick 在 50Hz 循环中 `Condition.wait` 阻塞等待车端 echo | 上下行 RTT 远大于 20 ms tick，tick 被拖到 ~10 Hz；连锁 sim 时钟迟滞、看门狗刹停、`ego_speed_stuck` 刷屏与 `data_barrier_timeout` |
| P1 | 场景 `elapsed` 混用墙钟 `perf_counter` | tick 变慢后墙钟 elapsed 跑到仿真时钟 ~4.8 倍：duration 提前结束、4 s 卡滞阈值被放大 |
| P1 | `/viz` 评估结论卡不展示 `verdict`/`invalid_reasons` | `INVALID` 与 `FAILED` 在面板上不可区分 |
| 车端配套 | `SessionState` 的 `sim_ts`/`step_id` 非单调；`_stream_age_limit_ms` 按标称 fps 算阈值 | 乱序/重发 boot 使控制帧透传时钟回退；depth 1 Hz 上行被误报超阈（见 HunterEdge V0.5.2） |

### 变更

**A. `cloud/edge_link.py` + `common/models.py`（P0）**
1. `EdgeLinkSettings` 新增 `frame_barrier_slack_steps`（默认 10，环境变量 `EDGE_LINK_FRAME_BARRIER_SLACK_STEPS`，范围 0–200；`0` = 严格模式）。
2. `_barrier_violated_locked` 改为 `self._last_control_step_id < max(0, self._published_step_id - slack)`；落后不超 slack 视为满足，超窗才计 `barrier_miss`。
3. 删除 `_control_cond` 与 `_wait_barrier_and_apply` 阻塞等待，`step()` 改为持锁非阻塞 `_apply_barrier_control_locked`：满足即应用最新控制；未满足时保持上一已应用控制（无则零速 stale）并累计 `barrier_miss`；连续 miss 超 `sim_lag_timeout_ms` 调 `_trip_barrier_timeout_locked()` 刹停并 sticky `barrier_timeout`。

**B. 场景 elapsed 改仿真时钟（P1）**
1. `scene_runner/custom_scenario.py`：`_update_elapsed(sim_time: Optional[float] = None)` —— 传入 `sim_time` 时 `elapsed` 直接等于它；无参回退保留 `perf_counter` 墙钟（兼容旧调用/单测）。
2. `scene_runner/scene_runner_service.py`：主循环调 `self._scenario._update_elapsed(sim_time)`（`sim_time = tick_count × 0.02`）；`check_finish`/`is_timeout`/`ego_speed_stuck` 4s 卡滞/事件检测与仿真时钟同源。

**C. `/viz` 评估结论透传（P1）**
1. `platform_adapter/models.py`：`_evaluation_view()`/`to_result_view()` 透传 `verdict` 与 `invalid_reasons`。
2. `visualization/assets/app.js`：评估结论卡展示 `verdict` 与「无效原因」；`verdict === "INVALID"` 显式标注「数据无效 INVALID（不计等级/通过率）」，不再与 `FAILED` 混显。

**D. 测试**
- `tests/test_v3120_frame_barrier_verdict.py`：新增 `test_default_slack_steps`、`test_barrier_non_blocking_when_control_lags`、`test_barrier_slack_tolerates_rtt_lag`；旧 barrier 用例显式 `frame_barrier_slack_steps=0` 并将 H6 门控测试改写为非阻塞判定。
- `tests/test_builtin_scenario.py`：新增 `test_elapsed_follows_sim_time_when_provided`。
- `tests/test_v3818_panel_fixes.py`、`tests/test_viz_api.py`：新增 `verdict`/`invalid_reasons` 透传与 `/viz` 展示断言。

### 验证

- 全量 `pytest tests -q`：**2067 passed**（V3.12.1 基线 2062 → 净增 5，新增/改写 6 项）；`flake8 src tests` 0 告警；`mypy src/hunter_sim`（strict）0 错误。
- 回归修复：`tests/test_settings_env.py` 的 `.env.example` 极简长度守卫（<100 行）在本版新增注释行后触发失败，已将 V3.12.2 说明并入 V3.12.0 注释行，守卫重跑通过。
- 契约对齐：HunterCore `scripts/verify_data_layer.py` **37 项**全过（本版无契约变更）。

### 分发

镜像 tag `hunter-sim:3.12.2`；`pyproject.toml` 版本 `3.12.2`。

### 向后兼容与行为变化

- **默认行为不变**：`EDGE_LINK_FRAME_BARRIER=false` 时帧屏障不生效，与 V3.12.1 一致；`EDGE_LINK_ENABLED=false` 时完全不受影响。
- **帧屏障行为变化**：开启后不再阻塞 tick；`frame_barrier_slack_steps` 默认 10 步（200 ms）容忍上下行 RTT 抖动，需严格对齐时显式置 `0`；连续 miss 超 `EDGE_LINK_SIM_LAG_TIMEOUT_MS` 仍刹停并 sticky `barrier_timeout`。
- **场景时长/卡滞口径**：`elapsed` 改为仿真时钟，tick 被拖慢时不再提前结束或放大 4 s 卡滞阈值；无参 `_update_elapsed()` 保留旧行为。
- **面板展示**：`verdict`/`invalid_reasons` 为追加展示，接口字段与契约 1.1.0 不变；旧结果缺这两键时不显示该行。
- **配套版本**：车端 HunterEdge V0.5.2（`sim_ts`/`step_id` 单调、流帧龄阈值按实测频率自适应）；HunterCore V1.30.2（无契约变更，配套说明 + 门禁 37 项）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.1 → **3.12.2**。
- `README.md`：当前版本 → 3.12.2 并追加 V3.12.2 摘要；契约说明补 V3.12.2 变更；`EDGE_LINK_` 配置行补 `frame_barrier_slack_steps`；门禁基线 → 2067 passed。
- `user_manual.md`：版本头 → V3.12.2；§5.9 配置表补 `EDGE_LINK_FRAME_BARRIER_SLACK_STEPS` 与 V3.12.2 说明；§5.17 补 V3.12.2 口径表；FAQ 增 V3.12.2 问答。
- `deployment_and_operations.md`：版本头 → V3.12.2；真 SIL 排障速查表补帧屏障阻塞/结论展示行；新增 `### V3.12.1 → V3.12.2` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.2；`huntersim version` 预期 3.12.2；真 SIL 配置项补 V3.12.2 说明与验收条目；故障速查表补 V3.12.2 行。
- `.env.example`：V3.12.2 说明并入 V3.12.0 注释行（`EDGE_LINK_FRAME_BARRIER_SLACK_STEPS=10`），保持极简模板 <100 行。
---

## V3.12.3 — 真 SIL 上行吞吐/积压修复：采集时刻 sim_ts 限频 + 采集端早筛 + Lidar sensor_tick + 场景状态机仿真时钟 + 日志口径

**发布日期**：2026-12-18
**版本定位**：问题修复（patch）。依据 2026-12-18 真 SIL 现场复测日志（仿真端 `huntersim up` 日志 + 车端 `hunter_sil_up.sh` 日志 + `/viz` 截图）修复上行吞吐/积压与少量假象；配套 HunterEdge V0.5.3（`hunter_sil_up.sh` 判读三处修复）/ HunterCore V1.30.3（无契约变更）。**无新增/修改环境变量与契约（仍 1.1.0）**。

### 根因 / 背景（现场真 SIL 日志诊断）

| 编号 | 问题 | 后果 |
|------|------|------|
| P0 | EdgeLink 上行限频按「处理时刻墙钟」判定，编码队列积压后恢复时与采集节奏错拍 | 突发误丢（限流丢弃异常升高）或旧步帧晚发，车端单调 max 回显滞后 |
| P0 | Lidar 蓝图未设 `sensor_tick`（旋转频率 10Hz 但每仿真 tick 出帧） | 每 tick 出一帧 2MB 级点云，打满编码线程与上行，`max_block_ms=1000` 又把仿真 tick 拖慢 |
| P0 | `overview` 编码阻塞/队列积压时仍整帧 `bytes(raw_data)` 拷贝；depth 分发在无 hub/recorder/sink 时 `meters` 未赋值 | 编码积压放大 tick 抖动；特定路径 `UnboundLocalError` |
| P1 | `_feed_edge_link` 对超龄 `step_id` 帧仍上行 | 编码积压后旧步晚发使车端单调 max 回显滞后，触发帧屏障超时 |
| P1 | 场景状态机 `elapsed/progress` 仍按墙钟（V3.12.2 只修了 `custom_scenario`） | `/viz` 进度与仿真时钟不同源 |
| P1 | 日志噪声：`ego_speed_stuck` 缺前向/转向与运行态 autopilot；`_diagnose_edge_physical_stuck` 在 SIL 边控路径沿用脚本卡滞状态机；事件动作说明每 tick 刷屏 | 排障误判、证据被淹没 |
| 车端配套 | `hunter_sil_up.sh` 无会话态概念且 ⑦ 深度只看 <1Hz | ② 后误报「旧轮警示/继续待命」、心跳误打「待命」贴旧行、0.5Hz 低频档被误判稀疏阻断 ✓（见 HunterEdge V0.5.3） |

### 变更

**A. 上行吞吐与积压（`cloud/edge_link.py` / `platform_adapter/executor.py` / `scene_runner/*` / `sensor_sim/sensor_factory.py`）**

1. `EdgeLinkRuntime` 限频改按**采集时刻 sim_ts**：新增 `_last_attempt_sim` 与 `_last_attempt_ts` 双轴（sim 轴优先，sim 停滞/回退回退墙钟轴），`_rate_allowed_locked()` 统一判定；超频帧不推进基线、首帧放行；`ego_state` 同规则且限频丢弃计入 `_rate_drops`（面板与车端诊断同口径）。
2. 新增只读 `frame_fps_map()`（各流限频表）；`executor` 注入 `hooks["edge_link_fps"]`，`SceneRunnerService` 透传 `edge_link_fps`，`BuiltinScenario` 在采集回调 `bytes(raw_data)` 拷贝前做**采集端早筛** `_passes_edge_gate`（sink + fps 双非空才启用，`fps<=0`/无时间戳恒放行，超频不推进基线，时间戳停滞/回退放行）。
3. Kafka producer `max_block_ms` 1000→**250**（限制编码线程上行阻塞上限，失败路径不变）。
4. Lidar 蓝图 `sensor_tick = 1/rotation_frequency_hz`（10Hz→0.1s），与旋转频率对齐。
5. `overview` 编码线程 `try/finally` 维护 `_overview_encoding`，回调侧「编码忙或队列非空」整帧跳过（不拷贝）；depth 分发 `meters: bytes = b""` 修复无出口 `UnboundLocalError`；`_feed_edge_link` 超龄超过 `_EDGE_FEED_MAX_AGE_STEPS=5` 步的 `step_id` 帧不上行（仍进 FrameHub/录制/ROS）。
6. `SceneStateManager` 新增 `set_sim_elapsed()`（仅 RUNNING 生效，PAUSED/终态冻结，新一次运行重置），`SceneRunnerService` 主循环注入 `sim_time`，`/viz` elapsed/progress 与仿真时钟同源。

**B. 现场日志口径与诊断**

1. `_warn_ego_speed_stuck` 增打前向投影速度 `fwd=` 与 `steer=`，`autopilot=` 改报运行态 `_has_autopilot(self._ego)`（不再误报场景配置值）。
2. `_diagnose_edge_physical_stuck`（SIL 边控路径）为**仅诊断**：`ego_physical_stuck_edge` WARN / `ego_physical_stuck_edge_recovered` INFO，不改控制输出（脚本卡滞状态机仅脚本地图）。
3. 事件动作说明日志（`expectation_baseline` / `deferred_to_edge_control` 等）按 event/action 去重一次（`_log_action_once`），不再逐 tick 刷屏；重下发场景重置早筛/编码忙/去重状态。

**C. 测试**

- 新增 `tests/test_v3123_sil_throughput.py`（24 项）：sim_ts 双轴限频/首帧放行/停滞回退墙钟/超频不推进/`ego_state` 计入 `_rate_drops`/`frame_fps_map`/`max_block_ms=250`；采集端早筛（sink+fps 双非空、超频不拷贝不入队、无 sink 不回退旧语义、时间戳停滞放行）；overview 忙/积压跳过；depth 无出口不抛；`_feed_edge_link` 超龄不上行；事件日志去重；`ego_speed_stuck` 文案与运行态 autopilot；边控物理卡滞仅诊断与恢复；`SceneStateManager.set_sim_elapsed` 注入/冻结/重置；Lidar `sensor_tick` 对齐。

### 验证

- 新增专项 `pytest tests/test_v3123_sil_throughput.py -q`：**24 passed**。
- 全量 `pytest tests -q`：**2091 passed**（V3.12.2 基线 2067 → 净增 24）；`flake8 src tests` 0 告警；`mypy src/hunter_sim`（strict）0 错误。
- 契约对齐：HunterCore `scripts/verify_data_layer.py` **37 项**全过（本版无契约变更）。

### 分发

镜像 tag `hunter-sim:3.12.3`；`pyproject.toml` 版本 `3.12.3`。

### 向后兼容与行为变化

- **不新增/修改环境变量与契约**（仍 1.1.0）；`EDGE_LINK_ENABLED=false` 时与 V3.12.2 完全一致。
- **上行频率口径**：限频改为按采集时刻 `sim_ts`（双轴隔离），上行帧更均匀、不再在编码积压后突发误丢/旧步晚发；`ego_state` 限频丢弃计入面板 `限流丢弃`。
- **Lidar 出帧**：`sensor_tick` 对齐旋转频率后不再每 tick 出帧，点云帧率与旋转频率/`EDGE_LINK_LIDAR_FPS` 一致。
- **`/viz` 场景进度**：改为仿真时钟 elapsed/progress（暂停/终态冻结）。
- **日志**：事件动作说明去重；`ego_speed_stuck` 增 `fwd=/steer=` 与运行态 autopilot；SIL 边控路径物理卡滞仅 WARN/INFO 诊断不改控。
- **配套版本**：HunterEdge V0.5.3（`hunter_sil_up.sh` 三处判读修复）；HunterCore V1.30.3（无契约变更，配套说明 + 门禁 37 项）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.2 → **3.12.3**。
- `README.md`：当前版本 → 3.12.3，补丁清单追加 V3.12.3 要点；契约说明补 V3.12.3（键集不变）；`EDGE_LINK_` 行补限频/早筛说明；门禁基线 → 2091 passed。
- `user_manual.md`：版本头 → V3.12.3；§5.17 补 V3.12.3 口径表；FAQ 增 V3.12.3 问答。
- `deployment_and_operations.md`：版本头 → V3.12.3；真 SIL 排障速查表补 V3.12.3 行；新增 `### V3.12.2 → V3.12.3` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.3；补充预期补 V3.12.3 条目（`huntersim version` 预期 `3.12.3`）。
- `.env.example`：本次无新增环境变量，保持极简模板 <100 行不改动。

## V3.12.4 — 真 SIL 闭环修复：boot 航点下发（沿 ego 出生车道链）+ 场景超时仿真时钟口径 + RTF 降载 + 控制模式/诊断

**发布日期**：2026-12-18
**版本定位**：问题修复（patch）。依据 2026-12-18 真 SIL 现场日志（仿真端 `huntersim up` 日志 + 车端 `hunter_sil_up.sh` SIL 日志 + `/viz` 截图：场景下发后车辆一直不动、场景跑到一半被判 `FAILED("Timeout")`、RTF ≈0.29×）定位并修复整条 SIL 闭环的四处根因；配套 HunterEdge V0.5.4（boot 航点落盘 + 校验/回退）/ HunterCore V1.30.4（schema `meta.waypoints` 可选字段）。**无新增/修改环境变量**。

### 根因 / 背景（现场真 SIL 日志诊断）

| 编号 | 问题 | 后果 |
|------|------|------|
| P0-A | 车端 mapping cruise 消费的静态 `sil_waypoints_<map>.yaml` 取自地图 spawn 列表前 8 点，与仿真端按 scene_key 散列选出的**实际出生位姿**无关 | 车从出生点 (503.56,41.73) 斜插首个静态航点，冲出路边后物理楔死：`throttle=0.84`、`steer≈±1`、实际速度 0↔0.3~0.56 方波、`ego_physical_stuck_edge` 持续，车辆全程不动 |
| P0-B | `_run_loop_body` 超时用墙钟 `perf_counter() + timeout_seconds`（`max(60, duration*3)=655.8s`） | RTF 0.29 时 656s 墙钟仅推进 sim 190.1s（duration 218.6 未达）就误判 `FAILED("Timeout")` |
| P0-RTF | rgb/depth 蓝图 30fps（`sensor_tick=1/30`）、imu 100Hz、overview 1920×1080@10fps 编码 121~163ms/帧，与 `EDGE_LINK` 上行限频（rgb 10/depth 1/imu 50）严重不匹配 | CARLA 渲染/回调/编码打满 CPU，50Hz 固定步变 14.5Hz（RTF 0.29×），连锁触发看门狗/帧屏障超时 |
| P1-D | `_has_autopilot` 在真 CARLA 恒 True（无 `get_autopilot` 接口）；setup 期 `set_autopilot(False)` 可能被 TM 静默丢弃 | `ego_speed_stuck autopilot=True` 与「已解除 TM」矛盾；残留 autopilot 与车端 `/cmd_vel` 抢控制权 |

### 变更

**A. SIL 航点下发（`cloud/edge_link.py` / `platform_adapter/executor.py` / `scene_runner/*`）**

1. `EdgeLinkRuntime`：新增 `_waypoints` / `set_waypoints()`（过滤非法与非有限项、x/y/z round 2、yaw round 4、上限 `_SIL_WAYPOINTS_MAX=32` 与 HunterCore schema `maxItems` 对齐）、boot 帧 `meta.waypoints`（仅 boot 帧、`self._waypoints` 非空才写）、`stats["waypoints"]`。
2. `executor` 注入 `hooks["edge_link_waypoints_sink"] = edge_link.set_waypoints`；`SceneRunnerService` 新增 `edge_link_waypoints_sink` 参数/属性并透传 `BuiltinScenario`。
3. `BuiltinScenario`：新增 `_publish_sil_waypoints(world)`（setup 末尾在 `_configure_ego_motion` 后调用；sink/spawn 为空即返回；sink 异常不阻断场景；日志 `sil_waypoints_ready` / `sil_waypoints_unavailable`）与 `_generate_lane_waypoints(world)`：`get_map().get_waypoint(spawn, project_to_road=True, lane_type=Driving)` 沿出生车道 `next(20m)` 逐点前进（每轮取**当前点**的 `next`，最多 8 点/24 次尝试），首点距出生位姿 >0.30m、相邻间距 ≥2m、车道朝向与 `spawn.yaw_deg` 夹角 >90° 时 WARN `sil_waypoints_heading_mismatch` 放弃（回退车端静态文件）。

**B. 场景超时口径（`scene_runner/scene_runner_service.py`）**

`_run_loop_body`：`sim_time = tick_count * delta_seconds` 提到循环顶部；主判据 `sim_time > timeout_seconds` → `FAILED("Timeout")`（日志 `Scene timeout (sim clock)…`）；墙钟硬上限 `wall_timeout_s = max(120.0, timeout_seconds * 4.0)` 仅兜底仿真时钟彻底不前进的极端卡死 → `FAILED("WallTimeout")`。

**C. RTF 降载（`scene_runner/builtin_scenario.py`）**

1. 新增 `_cap_bundle_to_edge_fps(bundle)`：`edge_link_fps` hook 存在时按 `min(型号剖面, 上行限频)` 用 `model_copy(update=...)` 收缩 rgb/depth/lidar/imu 蓝图出帧率（不改原 bundle），日志 `Sim sensor profile capped to EdgeLink uplink fps: …`；无变化原样返回。
2. `_attach_sim_sensors` 在 `resolve_profiles` 后立即调用该收缩。
3. `_attach_overview_camera`：真 SIL（`_edge_link_sink` 非空）且请求 fps > `_SIL_OVERVIEW_MAX_FPS=5.0` 时压到 5Hz（日志 `Overview camera fps capped for SIL`）。

**D. 控制模式与诊断（`scene_runner/builtin_scenario.py`）**

1. `_reapply_post_spawn_controls_once`：SIL（`_control_driver` 非空）分支在首 tick 后补一次幂等 `set_autopilot(False)`（日志 `ego_cmds` 带 `autopilot=off`），防 TM 丢弃 setup 期解除指令。
2. `_warn_ego_speed_stuck`：`autopilot_running = False if self._control_driver is not None else self._has_autopilot(self._ego)`，消除真 CARLA 恒 True 假值。

### 测试

- 新增 `tests/test_v3124_sil_link_fix.py`（13 项）：`set_waypoints` 过滤/截断 32/boot `meta.waypoints`/stop 帧不带/stats；车道链生成（跳过近点与 <2m 间距、朝向异常放弃、无地图/无出生点返回空、沿当前点正确前进）；`_publish_sil_waypoints` 登记与 sink 异常容忍；`SceneRunnerService` 透传 `edge_link_waypoints_sink`；`_cap_bundle_to_edge_fps` 收缩/不改原 bundle/不放大；`_reapply_post_spawn_controls_once` SIL `set_autopilot(False)` 幂等；`overview` fps SIL 上限 5Hz / 非 SIL 保持；`_run_loop_body` 低 RTF 按仿真时钟 `Timeout`（不提前 WallTimeout）与墙钟兜底 `WallTimeout`。

### 验证

- 新增专项 `pytest tests/test_v3124_sil_link_fix.py -q`：**13 passed**。
- 全量 `pytest tests -q`：**2104 passed**（V3.12.3 基线 2091 → 净增 13）；`flake8 src tests` 0 告警；`mypy src/hunter_sim`（strict）0 错误。
- 契约对齐：HunterCore `scripts/verify_data_layer.py` **37 项**全过（V1.30.4 新增 `meta.waypoints` 可选字段，examples 自校验通过）。

### 分发

镜像 tag `hunter-sim:3.12.4`；`pyproject.toml` 版本 `3.12.4`。

### 向后兼容与行为变化

- **不新增/修改环境变量**；契约仅 boot 帧可选 `meta.waypoints`（旧车端忽略未知键）；`EDGE_LINK_ENABLED=false` 时与 V3.12.3 完全一致。
- **真 SIL 航点**：boot 帧携带沿 ego 实际出生车道链生成的航点；车端 V0.5.4 落盘后 mapping cruise 沿车道起步（旧车端回退静态文件，车辆可能仍不动）。
- **场景超时**：改按仿真时钟判定（低 RTF 不再提前 `Timeout`），墙钟硬上限仅兜底极端卡死。
- **传感器出帧率**：真 SIL 下按 `min(剖面, EDGE_LINK 上行限频)` 出帧（上行等价、CARLA 负载大幅下降，RTF 回升）；非 SIL 不受影响。
- **overview**：真 SIL 下帧率上限 5Hz（仅影响可视化主视区流畅度，不影响数据链路）。
- **诊断**：`ego_speed_stuck` 的 `autopilot` 在 SIL 下实报 `False`。
- **配套版本**：HunterEdge V0.5.4（boot 航点落盘 + 校验/回退）；HunterCore V1.30.4（`meta.waypoints` 契约字段）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.3 → **3.12.4**。
- `README.md`：当前版本 → 3.12.4，补丁清单追加 V3.12.4 要点；契约说明补 V3.12.4（`meta.waypoints`）；门禁基线 → 2104 passed。
- `user_manual.md`：版本头 → V3.12.4；§5.17 补 V3.12.4 口径表。
- `deployment_and_operations.md`：版本头 → V3.12.4；真 SIL 排障速查表补 V3.12.4 行；新增 `### V3.12.3 → V3.12.4` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.4；补充预期补 V3.12.4 条目（`huntersim version` 预期 `3.12.4`）。
- `.env.example`：本次无新增环境变量，保持不变。

---

## V3.12.5 — 真 SIL 卡滞定位的两处只增日志诊断（控制断流归因 + 逐 tick trace）

**发布日期**：2026-12-24
**版本定位**：功能完善（patch）。现场真 SIL 联调中「车辆走一步停一下」经独立 CARLA 复现已排除物理/资产/落位（同蓝图同落位油门 0.84 可正常加速至 28 m/s），剩余四类候选（A 链路 stale 交替 / B 场景内未登记阻挡 / C 第二控制源（TM autopilot）覆盖 / D 倒车满舵）需一轮运行一次性定案。本版**只增日志、不改任何控制/链路/评估行为**；无跨仓库契约变更（不涉及 HunterCore/HunterEdge）。

### 变更

**A. 控制断流归因日志（`cloud/edge_link.py`）**

1. `EdgeLinkRuntime.step()` 计算每 tick 控制状态字符串（`waiting_first` / `grace` / `watchdog_age` / `sim_lag` / `watchdog_age+sim_lag` / `active`，仅新增局部变量与 `_stale_state_logged` 去重字段，不参与任何判定）。
2. 跃迁时打**一条**日志（锁外输出）：非 `active` 为 WARNING `EdgeLink 控制断流: sim_id=... state=a->b age_ms=... watchdog_ms=... sim_lag_s=... sim_lag_limit_ms=... sim_time=... control_sim_ts=... published_step_id=... control_step_id=... barrier_miss=... control_frames=... steps=...`；`active` 为 INFO `EdgeLink 控制恢复: ...`；稳态不打印。
3. 新增 `_build_stale_transition_log()`；模块头补 V3.12.5 说明。

**B. 逐 tick 控制诊断 trace（`scene_runner/builtin_scenario.py`）**

1. 新增 env `HUNTER_SIM_EDGE_TRACE`（N>0 每 N 个 tick 打一条 WARNING，建议 N=10（5Hz）或 N=50（1Hz）；0/空/非法/负数 = 关，**默认关即与 V3.12.4 完全一致**）与 `_edge_trace_every()` 动态读取函数：优先级「进程环境变量 > CWD `.env` > 关」——`.env` 由 pydantic Settings 直接读文件解析、不注入 `os.environ`，`huntersim up` 拉起的子进程（Popen 继承真实进程环境）看不到它，故新增 `_edge_trace_from_dotenv()` 只读兜底（首次读取后缓存，剔行内 `#` 注释与引号，IO 异常按未配置）。
2. `_apply_edge_control()` 在 `_apply_vehicle_control()` **之前**调用 `_trace_edge_tick(...)`：一条日志同时带 `stale`、`ctl`（v/w/sim_ts/step/bmiss）、`tgt`（换算目标 t/b/s）、`apd`（EMA 后实际下发 t/b/s/rev）、`rb`（**本 tick 下发前**回读的上一 tick 车辆侧残留控制，TM autopilot 在 tick 内接管时可暴露不一致）、`v_fwd`/`v`、`pose`（x/y/z/yaw）、`near_scene`（仅已登记参与者，原 `_nearest_actor_summary`）与 `near_world`（整世界 5m 内……）——四类根因判据全在一行。
3. 新增 `_nearest_world_actors_summary(max_dist=5.0, limit=4)`：遍历 `world.get_actors()` 取 5m 内 `type_id@距离`（排除自车，最多 4 条 + `(+N)`，无则 `none`），用于点名未登记/残留 Actor；所有读取失败降级 `n/a`，异常不影响控制输出；`__init__` 新增 `_edge_trace_ticks` 计数。

### 测试

- 新增 `tests/test_v3125_edge_trace.py`（21 项）：`HUNTER_SIM_EDGE_TRACE` 解析（未设/空/0/负/非法/正整数）、默认关不打 trace；`.env` 兜底（环境变量缺失时读 CWD `.env`（含行内 `#` 注释）、环境变量优先于 `.env`、无 `.env` 或值非法=关闭）；跃迁日志 `init->waiting_first` / `waiting_first->active` / `active->watchdog_age`（`age_ms=1000`）/ `active->sim_lag`（`sim_lag_s=1.50`）/ `->grace`、连续 stale 仅 1 条、稳态不打印；trace 行字段齐备、`near_world` 点名未登记 `vehicle.truck@1.0m` 且排除自车、N 采样、`rb` 取 apply 前回读（TM 覆盖可辨）、读回/世界异常降级 `n/a` 且控制照常、stale tick trace 与零油保持行为不变。

### 验证

- 新增专项 `pytest tests/test_v3125_edge_trace.py -q`：**21 passed**。
- 全量 `pytest tests -q`：**2125 passed**（V3.12.4 基线 2104 → 净增 21）；`flake8` 改动文件 0 告警；`mypy src/hunter_sim`（strict）0 错误。

### 分发

镜像 tag `hunter-sim:3.12.5`；`pyproject.toml` 版本 `3.12.5`。

### 向后兼容与行为变化

- **行为零变化**：控制换算、看门狗刹停、帧屏障、上行限频、评估/契约全部不变；默认不打任何新日志（`HUNTER_SIM_EDGE_TRACE` 未设置）。
- **新增 env**：`HUNTER_SIM_EDGE_TRACE`（诊断专用，默认关；进程环境变量 > CWD `.env` > 默认关，两种写法均生效）；`.env.example` 补注释行。
- **新增日志**：`EdgeLink 控制断流/控制恢复`（状态跃迁各一条）、`edge_tick_trace`（仅显式开启时）；均为中文 WARNING/INFO，不影响既有日志口径。
- **配套版本**：无（无契约变更，只需升 HunterSim）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.4 → **3.12.5**。
- `README.md`：当前版本 → 3.12.5，能力清单追加 V3.12.5 要点，测试基线 → 2125 passed。
- `user_manual.md`：版本头 → V3.12.5；§5.17 补 V3.12.5 诊断口径与判读表。
- `deployment_and_operations.md`：版本头 → V3.12.5；真 SIL 排障速查表补 V3.12.5 行；新增 `### V3.12.4 → V3.12.5` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.5；补充预期补 V3.12.5 条目（`huntersim version` 预期 `3.12.5`）。
- `.env.example`：新增 `HUNTER_SIM_EDGE_TRACE` 注释（默认关）。

---

## V3.12.6 — 世界切同步时显式关闭物理子步进（清除外部残留 substepping 污染）

**发布日期**：2026-12-24
**版本定位**：问题修复（patch）。真 SIL 卡滞排查期间，独立 CARLA 诊断脚本（`scripts/diag_ego_stick_slip.py`）曾把服务器 `WorldSettings.substepping` 置 True 后未复原；而运行期切同步（`ExecutionPlane._configure_world` / `SceneRunnerService._ensure_sync_mode`）只写 `synchronous_mode` + `fixed_delta_seconds`，会**继承服务器残留的 `substepping=True`**——同步 50Hz 下每 tick 实际推进约翻倍（~0.04 s / 0.02 s）并改变接触解算，污染场景物理且在诊断口径上与现场不可比。本版两处切同步显式 `settings.substepping = False`；无契约变更（不涉及 HunterCore/HunterEdge）。

### 变更

**A. 执行面切同步（`execution/plane.py`）**

1. `ExecutionPlane._configure_world()` 写 `synchronous_mode=True` + `fixed_delta_seconds` 后追加 `settings.substepping = False`（注释说明残留来源与影响）。

**B. 场景运行器切回同步（`scene_runner/scene_runner_service.py`）**

1. `SceneRunnerService._ensure_sync_mode()` 同上追加 `settings.substepping = False`（重下发/恢复同步幂等路径一并生效；`_restore_async()` 保持原样，异步模式不涉及子步进）。

### 测试

- 新增 `tests/test_v3126_substep_reset.py`（2 项）：`_configure_world` 对残留 `substepping=True` 的 world 回写 `sync=True / fixed_delta=0.02 / substepping=False`；`_ensure_sync_mode` 同样清除残留并调用 TM `set_synchronous_mode(True)`。

### 验证

- 新增专项 `pytest tests/test_v3126_substep_reset.py -q`：**2 passed**。
- 全量 `pytest tests -q`：**2127 passed**（V3.12.5 基线 2125 → 净增 2）；`flake8` 改动文件 0 告警；`mypy src/hunter_sim`（strict）97 个源文件 0 错误。

### 分发

镜像 tag `hunter-sim:3.12.6`；`pyproject.toml` 版本 `3.12.6`。

### 向后兼容与行为变化

- **行为变化仅限世界设置**：每次切同步/重下发都会把 `substepping` 置 False（干净服务器本就默认 False，零差异）；已残留 True 的服务器从此不再继承，每 tick 恢复按 `fixed_delta_seconds` 等步推进。
- **无新增 env / 无契约变更**：`carla_server_config.build_sync_settings()` 模型与运行期切换解耦，未改。
- **配套版本**：无（无契约变更，只需升 HunterSim）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.5 → **3.12.6**。
- `README.md`：当前版本 → 3.12.6，能力清单追加 V3.12.6 要点，测试基线 → 2127 passed。
- `user_manual.md`：版本头 → V3.12.6；§5.17 补 V3.12.6 口径。
- `deployment_and_operations.md`：版本头 → V3.12.6；真 SIL 排障速查表补 V3.12.6 行；新增 `### V3.12.5 → V3.12.6` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.6；补充预期补 V3.12.6 条目（`huntersim version` 预期 `3.12.6`）；故障速查表补 V3.12.6 行。
- `.env.example`：本次无新增环境变量，保持不变。

## V3.12.7 — 真 SIL 卡滞修复：控制低通刹车残留尾巴精确归零

**发布日期**：2026-12-24
**版本定位**：问题修复（patch）。真 SIL「车辆走一步停一下」卡滞的最终修复：控制输出一阶低通（`alpha=0.35`）对刹车量的渐近衰减留下永不等于 0 的残留尾数（1e-13 级），而 CARLA 对任何 `brake > 0` 的输入都会压制油门（即使 1e-15）：自车以 `throttle≈0.84` 钉死在原地，直到尾数逐 tick 乘 0.65 衰减到浮点下溢（~200 tick）才「弹射」一次（0.23~0.30 m，峰值 ~1.4 m/s 刚越过 P 环超速阈值 1.35），随后超速刹车再次写入残留，形成周期性「钉死-弹射」。本版在两条 EMA 路径（真 SIL 边控 `_apply_edge_control` / 确定性控制 `_apply_ego_manual_speed`）将低于 `1e-3` 的刹车量直接置 `0.0`（同时清掉 EMA 状态）。无契约变更（不涉及 HunterCore/HunterEdge）。

### 定性依据（纯 CARLA 诊断矩阵 v2 → v3，现场复现）

- **v2**（`scripts/diag_ego_stick_slip.py`，11 变体）：P 环 baseline 复现（总位移 2.43 m / 80 s、卡滞 tick 占比 95.5%、周期 8.12 s ≈ 203 tick、每次弹射 0.23 m 峰值 1.38~1.41 m/s、碰撞 0）；walker / overview 相机 / TM autopilot / extra RPC / no_sensors / substepping / 航点起点等变量均不改变复现，仅 substepping=True 弹射更大（0.63 m / 2.20 m/s）。
- **v3**（`scripts/diag_ego_stick_slip_v3.py`，11 变体）：`p_ring` 复现；`open_loop_084`、`p_ring_no_brake`、`p_ring_instant_ema`、`p_ring_no_brake_instant`、`settle60_then_open` 均消除（45~225 m 正常行驶）；`p_ring_80_then_open` 在切恒定 `0.84` 后 0.6 s 内即加速到 3.56 m/s / 1.15 m（钉死瞬间解除，唯一区别是 `brake` 从残留 `~1e-13` 变为精确 `0.0`）；`settle60_then_p_ring` / `p_ring_z06` 仍复现（与落地静置/出生高度无关）；`p_ring_dt001`（`fixed_delta=0.01`）仍复现但周期**秒数减半**（4.40 s ≈ 220 tick；对照 `p_ring` 8.12 s ≈ 203 tick）→ 周期按 tick 计、与 EMA 逐 tick 衰减至下溢一致；`p_ring_lincoln` 仅首段 7.72 s 后解除（弹射峰值 1.34 m/s 未再越过 1.35 超速阈值 → 未再触发刹车、此后 `brake` 恰为 0 畅行 30.17 m）→ 独立佐证。
- **对 V3.12.6 说明的更正**：v3 所有变体在 `substepping=False` 回读下仍观测到 `frame/tick=2.00`、`elapsed/tick=2×fixed_delta`（0.04 s）——每 tick 推进 2 个服务端帧的现象**不是** substepping 导致的（V3.12.6 显式置 False 仍保留，用于避免继承残留子步进改变接触解算）；该 2 帧/tick 现象列为独立遗留项待后续排查（与本次卡滞无因果：`brake` 归零后双帧下车辆仍正常行驶）。源码 V3.12.6 两处注释同步更正口径。

### 变更

**A. 场景控制输出低通刹车归零（`scene_runner/builtin_scenario.py`）**

1. 新增常量 `_EGO_CTRL_BRAKE_SNAP_EPS = 1e-3`（含机制/量级注释：0.1% 制动踏板量对减速无意义；超速刚越死区 0.15 时目标刹车 ≥0.12，正常刹车不会被误清）。
2. `_apply_edge_control()`（真 SIL 边控路径）在 EMA 更新后：`if self._ego_ctrl_brake < _EGO_CTRL_BRAKE_SNAP_EPS: self._ego_ctrl_brake = 0.0`。
3. `_apply_ego_manual_speed()`（确定性控制路径）同样处理（修复同类潜在钉死）。

**B. 注释口径更正**

1. `execution/plane.py` / `scene_runner/scene_runner_service.py` 的 V3.12.6 `substepping=False` 注释补充 V3.12.7 复核结论（0.04 s/tick 亦可由 `frame/tick=2` 引起，与 substepping 无关）。

**C. 诊断脚本**

1. `scripts/diag_ego_stick_slip_v3.py` 增第 4 轮机制确认实验：`const_thr_brake_1e4` / `const_thr_brake_1e2`（恒定 0.84 + 恒定微小刹车，验证任何 `brake>0` 压制油门）与 `p_ring_floor_1e2` / `p_ring_floor_1e3` / `p_ring_floor_1e4`（EMA 后刹车低于阈值置 0，验证修复阈值）；报告刹车量改为科学计数打印（避免 2 位小数掩盖残留）。

### 测试

- 新增 `tests/test_v3127_brake_ema_snap.py`（4 项）：边控路径刹车脉冲后 EMA 衰减**精确归零**（`== 0.0`，再脉冲仍可归零）、正在刹车（`0.28`）不被阈值误清、确定性控制路径同样精确归零、阈值 `0 < eps < 0.01` 语义。

### 验证

- 新增专项 `pytest tests/test_v3127_brake_ema_snap.py -q`：**4 passed**。
- 全量 `pytest tests -q`：**2131 passed**（V3.12.6 基线 2127 → 净增 4）；`flake8` 改动文件 0 告警；`mypy src/hunter_sim`（strict）97 个源文件 0 错误。

### 分发

镜像 tag `hunter-sim:3.12.7`；`pyproject.toml` 版本 `3.12.7`。

### 向后兼容与行为变化

- **行为变化仅限控制输出尾数**：低通刹车量 <0.1% 时不再下发（此前下发 1e-13~1e-4 级尾数，物理上无减速效果但会锁死 CARLA 油门）；有效制动（≥0.12）与 `stale` 看门狗（不经低通直接 `_EGO_BRAKE_HOLD`）完全不变。
- **无新增 env / 无契约变更**：真 SIL 与确定性控制（含事件制动）同步受益；旧版车端/平台完全兼容。
- **配套版本**：无（无契约变更，只需升 HunterSim）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.6 → **3.12.7**。
- `README.md`：当前版本 → 3.12.7，能力清单追加 V3.12.7 要点，契约段补 V3.12.7 口径，测试基线 → 2131 passed。
- `user_manual.md`：版本头 → V3.12.7；§5.17 补 V3.12.7 口径（低通刹车归零与残留卡滞判读）。
- `deployment_and_operations.md`：版本头 → V3.12.7；真 SIL 排障速查表补「走一步停一下/周期弹射」行；新增 `### V3.12.6 → V3.12.7` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.7；补充预期补 V3.12.7 条目并更正 V3.12.6 说明；故障速查表补 V3.12.7 行。
- `.env.example`：本次无新增环境变量，保持不变。

### 遗留

- `frame/tick=2.00`（每次 `world.tick()` 推进 2 个服务端帧、`elapsed/tick=2×fixed_delta`）在 `substepping=False` 下依然存在，需后续排查（服务器/双客户端/`world.tick()` 语义），当前不影响本版卡滞修复。

---

## V3.12.8 — 真 SIL「车辆不停左右转向、无法沿车道直行」异常分析报告全量修复 + 低通刹车归零阈值上调 1e-3 → 3e-2

**发布日期**：2026-12-24
**版本定位**：问题完善 + 真 SIL 全量修复（patch，版本保持 3.12.8）。本版含两条主线：

1. **低通刹车归零阈值上调 1e-3 → 3e-2**（真 SIL 低速「走一步停一下」收口，见「变更 A」）：V3.12.7 把低通刹车残留尾巴归零后，「钉死-弹射」多秒卡滞段已消除，但现场纯 CARLA 第 5 轮阈值寻优显示 1e-3 仍偏保守：阈值越小拖尾越长（1e-3 从 ~0.2 衰减到 0 仍约 12 tick=0.48s），而 CARLA 对任何 `brake>0` 都会压制油门、且把刹停后的车继续钉在原地，导致每次超速刹车后多出约 0.5s 停顿（卡滞 tick 40%、均速 0.417 m/s）。上调为 3e-2 后仍严格小于最小有效刹车首 tick（`alpha×GAIN×DEADBAND = 0.35×0.8×0.15 = 0.042`），不误清有效刹车；纯 CARLA 结果与无刹车/无 EMA 参照齐平。
2. **真 SIL「车辆不停左右转向、无法沿车道直行」异常分析报告全量修复**（见「变更 B」）：版本展示单一事实源（前端 `/viz`、探针、CLI 统一读 `pyproject.toml` → 显示 3.12.8）、时钟口径统一（场景时钟写 `sim_ts`，CARLA 绝对时间放 `meta.carla_ts`）、上行默认降载档、SIL 航点 4m×16、SIL 完成度/偏道/卡滞判据与终态 `failed`、世界帧推进与面板 RTF 诊断、启动期旧日志归档隔离、`sim_data` 上行可观测、资产降级显式告警。

无契约破坏（`meta.carla_ts` 为开放 `meta` 的附加可选键，无 schema 变更）；配套 HunterEdge V0.5.5 / HunterCore V1.30.5。

### 定性依据（`scripts/diag_ego_stick_slip_v3.py` 第 4~5 轮）

- 第 4 轮机制证实：`const_thr_brake_1e4` / `const_thr_brake_1e2`（恒定油门 0.84 + 恒定 `brake=1e-4/1e-2`）总位移 0.00m、卡滞 tick 100%、整段 40s 钉死 → CARLA 中任何 `brake>0` 都完全压制油门（脚本判定行显示 NO_STALL 仅因判据要求 ≥2 个卡滞段）。
- 第 5 轮阈值寻优（P 环 40s @ Town06，同一出生点）：

| 阈值 | 总位移 | 均速 | 卡滞 tick 占比 | 卡滞段 |
|------|--------|------|----------------|--------|
| 无（baseline，拖尾至浮点下溢） | 1.18m | 0.030 m/s | 95.6% | 5 |
| 0.0001 | 12.59m | 0.315 m/s | 56.2% | 0 |
| 0.001（V3.12.7 原值） | 16.68~16.81m | 0.417~0.421 m/s | 39.9~40.0% | 0 |
| 0.01 | 29.68m | 0.743 m/s | 8.2% | 0 |
| 0.02 | 33.21m | 0.831 m/s | 1.3% | 0 |
| **0.03（本版取值）** | **45.16m** | **1.130 m/s** | **1.1%** | **0** |
| 参照：`p_ring_no_brake` | 46.80m | 1.171 m/s | 1.1% | 0 |
| 参照：`p_ring_instant_ema`（无拖尾） | 45.09m | 1.128 m/s | 1.2% | 0 |

- 取值约束：有效刹车只在 `error < -DEADBAND`（超速 >0.15）时产生，最小目标 `0.8×0.15 = 0.12`，经低通首 tick 最小 `0.35×0.12 = 0.042`；阈值必须严格小于 0.042，3e-2 留 1.4× 余量。

### 变更 A：低通刹车归零阈值（1e-3 → 3e-2）

**A. 阈值上调（`scene_runner/builtin_scenario.py`）**

1. `_EGO_CTRL_BRAKE_SNAP_EPS`: `1e-3` → `3e-2`；注释补充阈值寻优数据与上限约束（< 0.042）。
2. 两条 EMA 路径（`_apply_edge_control` / `_apply_ego_manual_speed`）的归零逻辑本身不变。

**B. 诊断脚本（`scripts/diag_ego_stick_slip_v3.py`）**

1. 第 4 轮补充实验新增 `p_ring_floor_2e2`（0.02）/ `p_ring_floor_3e2`（0.03）阈值寻优变体与汇总解读。

**C. 测试（`tests/test_v3127_brake_ema_snap.py`）**

1. 阈值语义断言改为「严格小于最小有效刹车首 tick（`alpha×GAIN×DEADBAND`）」；新增 `test_minimal_active_brake_onset_not_snapped`（刚越过死区的最小有效刹车 `target_b≈0.12`、低通首 tick≈0.042 不被误清）。

### 变更 B：真 SIL 异常分析报告全量修复

**A. 版本单一事实源（前端/探针/CLI 统一显示 3.12.8）**

1. 新增 `common/version.py::app_version()`：按 `pyproject.toml` `[project].version` → `importlib.metadata.version("hunter-sim")` → `"0.0.0+unknown"` 顺序解析；`visualization/routes.py`、`probes/app.py`、`cli/main.py` 三处版本解析全部改调用（此前各自硬编码/各读各的，前端顶栏会显示旧版本）。
2. `/viz/api/status` 的 `platform` 段补 `sim_data` 零值骨架（未装配时字段仍在，面板不再空白）。

**B. 时钟口径统一（`scene_runner/builtin_scenario.py` / `cloud/edge_link.py`）**

1. `BuiltinScenario` 每 tick 广播当前场景时钟 `_edge_sim_time`，`_SensorFrame` 增 `sim_time`；真 SIL 上行信封 `sim_ts` 改由场景时钟（scene tick 时间）填写，CARLA `data.timestamp` 移入 `meta.carla_ts` 作溯源（`meta` 为开放对象，属附加可选键）。
2. `edge_link` 的 sim-time 滞后判据改为 `abs(sim_time - last_control_sim_ts) > limit_ms / 1000.0`（按双向偏差判定，不再只看单向落后）。

**C. 上行降载默认档（`common/models.py` `EdgeLinkSettings`）**

1. 默认帧率下调：`rgb_fps` 10→5、`depth_fps` 10→2、`lidar_fps` 10→5、`imu_fps` 50→30、`ego_state_fps` 20 不变；无新增环境变量（仍可用 `EDGE_LINK_*_FPS` 逐项覆盖）。

**D. SIL 航点粒度（`scene_runner/builtin_scenario.py`）**

1. `_SIL_WAYPOINT_STEP_M` 20→4.0、`_SIL_WAYPOINT_COUNT` 8→16（总里程 64m 不变，受契约 `meta.waypoints` `maxItems=32` 约束）：20m×8 会跨过弯道，车端纯 P 控制持续过调蛇行并最终卡滞。

**E. SIL 结果判定与终态（`builtin_scenario.py` / `scene_runner_service.py` / `evaluation_engine.py` / `platform_adapter/executor.py`）**

1. `BuiltinScenario` 新增 `sil_completion_snapshot()`：返回 `{waypoint_total, route_length_m, progress_m, progress_fraction, final_waypoint_distance_m, completed_route, lane_offset_max_m, physical_stuck_events, speed_stuck_events, traveled_distance_m}`（`_update_sil_route_progress()` 按点到线段投影求进度；`_sil_lane_offset_max_m` / `_ego_phys_stuck_count` / `_speed_stuck_count` 统计）；`SceneRunnerService` 新增 `sil_completion_snapshot` 属性透传；`executor` 评估路径读取该快照，`max_lane_offset_m` 可由 `success_criteria.max_lane_offset_m` 覆盖。
2. `EvaluationEngine.evaluate_scene` 新增参数 `sil_completion` / `max_lane_offset_m`，新增常量 `_DEFAULT_SIL_LANE_DEPARTURE_M=2.0`、`_DEFAULT_SIL_WAYPOINT_REACH_M=3.0`，SIL 判据：
   - `sil_lane_departure`：最大横向偏移超阈值（默认 2.0m）；
   - `sil_physical_stuck` / `sil_speed_stuck`：物理卡滞 / 低速卡滞事件；
   - `sil_route_not_progressed`：进度不足 `min_progress = max(3.0, 0.02×route_len)`（有 `desired_speed_ms` 且 `scene_duration_s>0` 时取 `max(该值, 期望速度×时长×0.2)` 并封顶 `route_len×0.9`）；
   - `sil_waypoints_not_completed`：`route_len ≤ 期望速度×时长×0.8` 且未 `completed_route` 且终航点距离 >3.0m。
3. `success_criteria` 写 `sil_completion`（空则 `None`）/`sil_completion_ok`/`sil_completion_reasons`；`passed` 需 `sil_ok`。`executor` 终态改为 `PLATFORM_SUCCEEDED if passed else PLATFORM_FAILED`、`carla_status` `COMPLETED`/`FAILED`，`message` 写失败原因，`failure_reasons`（INVALID → `invalid_reasons`，FAILED → `sil_completion_reasons`）。

**F. 诊断与面板（`scene_runner/scene_runner_service.py` / `visualization/`）**

1. `SceneRunnerService._check_world_frame_advance(tick_count)`：每 tick 比对 CARLA world frame，delta≠1 时 30s 限频 WARNING `CARLA world frame advanced by %d per tick (tick=%d frame=%d)：存在其它 tick 源或非同步模式`。
2. `/viz` SIL 链路卡新增「仿真数据上行」行（同步 / 异步 / 丢缓冲 / 缓冲）；自车状态「仿真时间」后缀 `· RTF X×`；传感器表头「最新帧时间」→「墙钟时间」，sensor-note 补「墙钟=Unix 时间，仿真时刻=场景时钟；RTF=仿真时间增量 / 墙钟增量」。
3. `overview` 慢编码告警文案补充。

**G. `sim_data` 上行可观测（`cloud/sim_data_producer.py` / `platform_adapter/service.py`）**

1. `SimDataProducer` 新增 `_SEND_ERROR_LOG_INTERVAL_S=10.0`、`_send_errors/_async_errors/_buffer_dropped` 计数与 `stats()`，发送失败告警改 10s 节流汇总（`_warn_send_error_throttled`：首条必报 + 窗口内抑制数）；缓冲重投失败计数。
2. `AdapterService.sim_data(instance_id)`（fallback 零值，`enabled` 保留 raw 值）；`runtime_status` 的 `platform` 段输出 `sim_data`。

**H. 启动期日志隔离（`common/utils.py`）**

1. 新增 `_isolate_previous_log_file(log_file, backup_count)`：`configure_logging` 启动时把非空旧日志归档为 `<stem>-<mtime:YYYYmmdd-HHMMSS><ext>`（重名加 pid），仅保留最近 `backup_count` 份；单轮排障不再与历史轮日志混杂。

**I. 资产降级显式告警（`builtin_scenario.py` / `platform_adapter/scene_mapper.py`）**

1. ego 蓝图缺失降级（回退通用车辆、运动学仍按 HUNTER SE 轴距/舵角换算）日志级别升为 WARNING；动物参与者降级补 `participant_asset_degraded` WARNING（含 `animal_kind`、速度按行人范围夹取说明）；`animal_asset_missing` 告警文案补「CARLA 0.9.16 无动物资产，已显式降级为 walker 外观 + 行人步行步态，速度按行人范围夹取」。
2. 舵角/最小半径注释对齐（物理极限 `v·tan(0.7)/2.9 ≈ 0.29v`、最小半径 ≈3.44m），与 HunterEdge V0.5.5 `CRUISE_PARAMS` 的 `cruise_min_turn_radius=4.0` 对齐。

**J. 测试（`tests/test_v3128_sil_hardening.py` 20 项 + 既有用例同步）**

1. 新增 `tests/test_v3128_sil_hardening.py` 20 项：版本单一事实源与 `sim_data` 骨架、日志归档（mtime 后缀/空文件不归档/仅留最近 `backup_count` 份）、producer 发送失败 10s 节流与统计、`AdapterService.sim_data`、`evaluate_scene` SIL 判据（健康通过 / 偏道 / 物理与低速卡滞 / 路由未推进 / 航点未走完）；`test_v3110_evaluation.py` / `test_v3123_sil_throughput.py` / `test_v3818_panel_fixes.py` / `test_v390_edge_link_viz.py` 同步默认值、信封与 `args` 断言。

### 验证

- 专项 `pytest tests/test_v3127_brake_ema_snap.py -q`：**5 passed**（原 4 项 + 新增 1 项）。
- 专项 `pytest tests/test_v3128_sil_hardening.py -q`：**20 passed**。
- 全量 `pytest tests -q --ignore=tests\performance`：**2152 passed**（V3.12.7 基线 2131 → 刹车 +1、真 SIL 全量修复 +20）；`ruff check --select E,F,W --line-length 120` 改动/新增 12 个 py 文件 0 告警。

### 分发

镜像 tag `hunter-sim:3.12.8`；`pyproject.toml` 版本 `3.12.8`（`common/version.py` 为全仓库版本单一事实源）。

### 向后兼容与行为变化

- **版本展示统一**：前端 `/viz` 顶栏、探针 `/health`、`huntersim version` 均读 `pyproject.toml` 版本，统一显示 `3.12.8`。
- **信封字段**：`sim_ts` 语义收敛为场景时钟；`meta.carla_ts` 为开放 `meta` 的附加可选键（旧消费端忽略未知键，无 schema 变更）。
- **默认上行帧率下调**：rgb/depth/lidar/imu 默认 5/2/5/30 Hz，可 `EDGE_LINK_*_FPS` 逐项覆盖；上行带宽与编码压力下降。
- **SIL 判定更严格**：新增偏道 / 物理卡滞 / 低速卡滞 / 路由未推进 / 航点未走完判据，评估未通过时终态为 `failed`（此前 `succeeded` 掩盖评估 fail）。
- **行为变化（刹车）**：刹车量 <3% 时不再下发（正常刹车起始 ≥4.2%、稳态制动 ≥12% 不受影响）；`stale` 看门狗保持 `_EGO_BRAKE_HOLD=0.3` 不经低通，不变。
- **无新增 env / 无契约破坏**：旧版车端/平台兼容（车端需配 HunterEdge V0.5.5 才获得时钟权威与巡航保守化）。
- **配套版本**：HunterEdge V0.5.5（`session.py` ego_state 时钟权威 + 混钟门控、`sil_bridge_agent` 空闲巡检指数退避 `idle_discovery_interval_s`、`CRUISE_PARAMS` 横向保守化、`auto_mission` 航向 P+D `cruise_kd_yaw` 与无会话不发 `/cmd_vel`）；HunterCore V1.30.5（无契约变更，门禁复验 + 文档联动）。

### 文档同步明细

- `pyproject.toml`：`version` 3.12.7 → **3.12.8**。
- `README.md`：当前版本保持 3.12.8，能力清单追加 V3.12.8 全量修复要点，契约段补 `meta.carla_ts` 附加键与默认 fps 降载，测试基线 → 2152 passed。
- `user_manual.md`：版本头 → V3.12.8；§5.17 补 V3.12.8 口径（阈值 3e-2 与寻优依据 + 全量修复表）。
- `deployment_and_operations.md`：版本头 → V3.12.8；真 SIL 排障速查表补 V3.12.8 全量修复行；`### V3.12.7 → V3.12.8` 升级章节补全量修复内容与 2152 passed。
- `docs/单机部署指南.md`：版本头 → V3.12.8；补充预期补 V3.12.8 全量修复条目；故障速查表补 V3.12.8 行。
- `.env.example`：本版无新增环境变量，保持不变。

### 遗留

- `frame/tick=2.00`（每次 `world.tick()` 推进 2 个服务端帧、`elapsed/tick=2×fixed_delta`）仍存在，待后续排查（与卡滞无因果）；本版新增 `_check_world_frame_advance` 限频 WARNING 便于现场一次性定位（外部 tick 源/非同步模式）。
- SIL 判据阈值（偏道 2.0m、终航点 3.0m、进度下限 20%）为保守初值，需真 SIL 实跑标定后固化。
- 车端 `colcon build --packages-select sil_bridge_agent auto_mission` 与真 SIL 实机复测待 Jetson（本机 Windows 无 ROS2）。
- 行覆盖率与 `mypy strict` 未在 V3.12.8 重测（覆盖率最近基线为 V3.12.0 实测 84.85%）。

## V3.12.9 — 真 SIL「走一步停一步」与「行人过后胡乱行驶」全量修复（sim 滞后连续确认 + 纵向反馈低通/油门刹车互斥 + 场景语义对齐）

**发布日期**：2026-12-24
**版本定位**：真 SIL 闭环问题修复（patch，版本 3.12.8 → 3.12.9）。针对 2026-12-24 现场真 SIL 复测 6 条反馈（走一步停一步 / 行人通过后胡乱行驶 / 两端场景语义脱节），无契约破坏、无新增必需环境变量；配套 HunterEdge V0.5.6 / HunterCore V1.30.6。

### 一、定性（现场日志取证）

- **仿真端 1827 行日志**（`sim-20261224091013-a468561a` / `scene=002e8a81-d062-4e82-8e6f-4dbabeabe73b` / Town06 / 16 航点 / `cruise_max_speed=1.0`）：同一轮内 `EdgeLink` 控制状态 `active -> sim_lag` 达到 **148 次**——每次 `abs(sim_time - last_control_sim_ts) > 1000ms` 即判 stale，看门狗将控制切为 `PAUSED/edge_control_sim_stale` 并强刹，恢复后车端再次加速，形成「加速→刹车→减速→再加速」循环，即「走一步停一步」的直接诱因；同时 5 条传感器流均有收有发（点云 5.7Hz / 彩色图 2.3Hz / 深度 1.1Hz / IMU 27.4Hz / 真值 19.1Hz）、`/cmd_vel` 19.996Hz，说明并非链路断流。
- **车端 `hunter_sil_up.sh` 日志**：`sil_bridge_node` 巡检间隔 `9.4s / 8.3s / 38.4s / 27.5s` 抖动、`巡检 #382~#386` 增长缓慢 → 消费线程被 lidar/rgb/depth 重流的 decode+publish 阻塞；控制回传帧 `sim_ts` 透传的是「最近消费到的上行 `sim_ts`」（`_last_sim_ts`），消费批节使其周期性冻结在 1000ms 滞后阈值边缘，直接触发仿真端 `sim_lag` 首判。
- **行人通过后「胡乱行驶」**：`sudden_cross` 触发距离固定 6m 与低速自车不匹配（低速不接近、绕圈后重复触发）；`EventDetector` 场景事件每 tick 可重复触发；车端 `auto_mission` 完成态被重复 `start_mapping_cruise` 重启或不可达航点死锁在最小转弯圆内原地打转。

### 二、变更

1. **sim 滞后连续确认（`common/models.py` / `cloud/edge_link.py`）**：
   - `EdgeLinkSettings` 新增 `sim_lag_confirm_s: float = Field(1.0, ge=0.0, le=10.0)`（env `EDGE_LINK_SIM_LAG_CONFIRM_S`），描述含现场 148 次误刹背景；`EdgeLinkRuntime` 新增 `_sim_lag_over_since: Optional[float]`（墙钟起点）。
   - `_sim_lag_exceeded_locked` 改为连续确认：`abs(sim_time - last_control_sim_ts) > limit_ms/1000` 持续不足 `sim_lag_confirm_s` 时返回 `False`（不置 `_lag_tripped_any`）；超限回落 / 暂停恢复宽限 / 不可判（`limit_ms<=0` 或时钟未知）时复位计时；`0` 回旧即时判行为。
2. **纵向控制反馈低通 + 油门/刹车互斥（`scene_runner/builtin_scenario.py`）**：
   - 真 SIL 边控 `_apply_edge_control` 速度反馈加一阶低通 `_EDGE_SPEED_FEEDBACK_ALPHA = 0.4`（CARLA 投影速度 0.24~1.17m/s 噪声直进 P 环造成油门/刹车抖动）；stale 时 `_edge_speed_filt` 归 `_EGO_BRAKE_HOLD` 口径。
   - EMA 后油门/刹车互斥：目标制动时清油门残留、目标驱动时清刹车残留（防双通道叠加）；`_EGO_CTRL_BRAKE_SNAP_EPS = 3e-2` 保留。
3. **场景语义对齐（`scene_runner/builtin_scenario.py` / `scene_runner/event_detector.py`）**：
   - `sudden_cross` 触发距离由固定 6m 改为 `max(4.0, min(20.0, ego_speed * cross_time * 0.8 + 1.0))`（按自车车速与横穿时长动态对齐）。
   - `EventDetector` 场景事件单次锁存：同 `event_id` 条件满足后记入 `_scene_triggered` 仅触发一次，`reset()` 清空重武装（防行人通过后绕圈重复触发 `sudden_cross` 致车辆反复变向）。
4. **测试（2152 → 2163 passed）**：
   - 新增 `tests/test_v3129_sil_loop_fixes.py` 11 项：`TestSimLagConfirm`（默认 1.0 / 短时超限不 stale / 持续确认才 stale 且 `status_override()==("PAUSED","edge_control_sim_stale")` / 回落复位 / `0` 回旧行为）、`TestEdgeLongitudinalControl`（反馈低通首拍/次拍与 stale 归零、油门刹车互斥）、`TestSceneTriggerSingleShot`（条件回落不复触发 / `reset()` 重武装 / 不同 `event_id` 独立各触一次）。
   - 既有适配：`test_v3110_clock_contract.py` 两处、`test_v3125_edge_trace.py` 一处显式 `sim_lag_confirm_s=0.0` 保留旧即时判语义；`test_v3127_brake_ema_snap.py` 衰减断言改为峰值后单调衰减且最终归零；`test_builtin_scenario.py` `sudden_cross` 用例补 ego 车速。

### 三、验证

- HunterSim：`pytest tests -q --ignore=tests\performance` → **2163 passed**（V3.12.8 基线 2152 + 11 新增）；`ruff check --select E,F,W --line-length 120` 改动/新增文件 0 告警。
- HunterEdge 配套（V0.5.6）：sil_bridge `251 passed`（基线 246 + 5 新增 `async_heavy_publish`）、hunter_bringup `4 passed`、ruff 0 告警。
- HunterCore 配套（V1.30.6）：无契约/DDL 变更，`scripts/verify_data_layer.py` 复验口径不变（37 项通过）。

### 四、部署

- 仿真机：`git pull` → `uv pip install -e .`（`huntersim version` 应为 `3.12.9`）→ `huntersim down && huntersim up`；镜像 tag `hunter-sim:3.12.9`。无新增必需 `.env` 变量；`sim_lag_confirm_s` 默认 1.0s，可按需在 `.env` 设 `EDGE_LINK_SIM_LAG_CONFIRM_S`（0~10，0=旧即时判）。
- Jetson：同步 HunterEdge V0.5.6 后 `rm -rf build/auto_mission install/auto_mission && colcon build --symlink-install --packages-select sil_bridge_agent auto_mission`，确认 `sil_bridge_params.yaml` 含 `async_heavy_publish: true`，停旧进程后重跑 `bash src/hunter_bringup/scripts/hunter_sil_up.sh`。
- 平台：无动作（HunterCore V1.30.6 无契约变更）。

### 五、向后兼容与行为变化

- 新增 1 个可选配置 `sim_lag_confirm_s`（默认 1.0s，旧 `.env` 不写亦可）；`0` 可恢复旧即时判语义用于对照。
- 真有持续 sim 滞后（如车端卡死）时，stale 判定延迟至 `sim_lag_confirm_s` 后发生（默认 +1.0s 墙钟），`watchdog_age`（500ms 墙钟）与首帧控制超时不变；不建议将 `sim_lag_confirm_s` 设大于 2s。
- 真 SIL 边控速度反馈低通后，第 1 拍直接使用实测速度、其后按 0.4 系数平滑（stale 时归零口径不变）；油门/刹车互斥只在二者同时有残留时清除另一通道。
- `sudden_cross` 触发距离下限 4.0m、上限 20.0m；自车静止时与旧版 6m 不同（现为 4m），已有测试已适配。
- 无新增/修改 Kafka 契约、无新增接口、无破坏性配置变更。

### 六、文档同步

- `pyproject.toml`：`version` 3.12.8 → **3.12.9**（`common/version.py::app_version()` 单一事实源，`/viz` 顶栏与 `huntersim version` 显示 3.12.9）。
- `README.md`：当前版本 3.12.9、契约段补 V3.12.9、`EDGE_LINK_` 配置表补 `sim_lag_confirm_s`、测试基线 → 2163 passed。
- `user_manual.md`：版本头 → V3.12.9；§5.17 补 V3.12.9 全量修复表。
- `deployment_and_operations.md`：版本头 → V3.12.9；真 SIL 排障速查表补 V3.12.9 行；新增 `### V3.12.8 → V3.12.9` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.9；补充预期与故障速查表补 V3.12.9 条目。
- `.env.example`：无新增必需环境变量，保持不变。

### 七、遗留

- 行覆盖率与 `mypy strict` 未在 V3.12.9 重测（覆盖率最近基线为 V3.12.0 实测 84.85%）。
- 车端 `colcon build` 与真 SIL 实机复测待 Jetson（本机 Windows 无 ROS2/CARLA）。
- SIL 判据阈值（偏道 2.0m、终航点 3.0m、进度下限 20%）仍为保守初值，待真 SIL 实跑标定后固化。

## V3.12.10 — 真 SIL 现场复测修复：纵向速度环改 PI 伺服 + SIL 航点按场景时长自适应覆盖

**发布日期**：2026-12-25
**版本定位**：真 SIL 闭环问题修复（patch，版本 3.12.9 → 3.12.10）。针对 2026-12-25 现场真 SIL 复测反馈（持续加减速/走走停停/不停左右转、行人穿过后一直停在原地、控制权归属复核），无契约破坏、无新增必需环境变量；配套 HunterEdge V0.5.8 / HunterCore V1.30.6（无变更）。

### 一、定性（现场车端日志取证 + 代码/单测复现）

- **车端 `hunter_sil_up.sh` 日志**（`sim_id=sim-20261225014042-5057cec8` / `scene=002e8a81-d062-4e82-8e6f-4dbabeabe73b` / Town06 / 16 航点 / `cruise_max_speed=1.0`）：③a 自动巡航已启动；④ `/cmd_vel` `average rate: 20.031`；⑦ 五条上行流均有收有发（点云 2.8Hz 收 / 0.2Hz 发、IMU 13.2Hz、自车真值 9.2Hz）、下行 `/cmd_vel→edge_control` 会话建立后 30s 内累计 10→613 帧（≈20Hz）；后段 `巡检 #180` 后转为「无会话（可见 65 轮）」即场景时长结束后的正常待命。→ 链路/控制回传均非故障。
- ⑦ 采样窗口首组「下行 帧=10(1.0Hz) 末值 v=0.00 ω=0.00」是巡航尚未启动时的待命心跳（车端 `mapping_idle_cmd_hz_` 1Hz 零速保活），非下行节流。
- **「持续加减速 / 走走停停 / 不停左右转」根因**：真 SIL 边控纵向映射 V3.8.0 起为「纯 P + 死区 + 单通道离散刹车」（`throttle = ff + Kp*err`，超速即按 `GAIN` 整拍硬刹、刹车清油门后又掉速再猛加）；在低阻 plant（`ff` 在 1 m/s 仍净加速）下形成自激极限环——单测用一阶 plant 复现旧实现 `v` 在 0.26~1.20 m/s 间摆动、油门/刹车交替脉冲；低速时该环与横向 P 控制耦合，表现为车辆左右摆头。（本轮仿真端日志未附，定性以车端日志 + 单测复现为准。）
- **「行人穿过后一直停在原地」根因**：SIL 航点旧固定 16 点×4m=64m；218s 场景实际 sim 时钟约 64s 即抵达末点 → 车端 `auto_mission` 判定 `cruise_completed` 并停发非零速，此后即便行人已离开行驶路径也不会再恢复巡航。
- **控制权归属复核（现场第 5 条）**：`_configure_ego_motion` 在 `_control_driver` 非空时强制 `set_autopilot(False)` 并跳过初始速度配置；`_apply_scene_event_actions` / `_apply_ego_speed_change` 在 SIL 下记 `deferred_to_edge_control` 不接管；自车唯一控制源为车端 `/cmd_vel`，仿真端只做 v/ω → throttle/brake/steer 的执行器换算（plant）与场景/航点/车辆状态上行（V3.9.3 起已如此，本版维持）。

### 二、变更

1. **纵向 PI 速度伺服（`scene_runner/builtin_scenario.py` `_edge_twist_to_control` / `_apply_edge_control`）**：
   - 新增 `_EDGE_SPEED_KP = 0.35`（旧 0.6）、`_EDGE_SPEED_KI = 0.3`、`_EDGE_SPEED_I_MAX = 0.85`、`_EDGE_DEFAULT_DT_S = 0.02`；`drive = _EGO_SPEED_FEEDFORWARD + Kp*err + I`（`err = target - v_measured`）。
   - `drive >= 0` 给油门、`drive < 0` 给**连续**刹车 `brake = _EGO_BRAKE_GAIN * (-drive) / Kp`（替代旧「超死区即整拍 GAIN 刹车」），稳态小超速不再硬刹；油门/刹车顶满（`throttle>=1` / `brake>=1`）时停止积分（抗饱和）；积分下限 `-_EGO_SPEED_FEEDFORWARD`（保证稳态油门不被 I 项压成 0）。
   - 零指令清积分并保持 `_EGO_BRAKE_HOLD`；倒挡（`linear_x < 0`）换挡清积分；看门狗 stale 清积分；`_last_edge_dt` 取 `delta_seconds` 并夹到 `[0.005, 0.2]`（兼容 `frame/tick≈2` 的物理 dt 翻倍工况）。
2. **SIL 航点按场景时长自适应覆盖（`_sil_waypoint_plan` / `_generate_lane_waypoints`）**：
   - 目标路线 `max(64.0, duration_seconds * 1.0 * 0.85)`；点数 `clamp(ceil(route / 8.0), 8, 32)`（受契约 `meta.waypoints` `maxItems=32` 约束）；步长 `route / count` 并钳到 `[2.0, 10.0]` m；异常时长（`<=0` / `NaN`）回落 64m 兜底。
   - 218s 场景产出 **24 点 × 7.72m（≈185m）**，取代旧固定 16×4m=64m；`_generate_lane_waypoints` 改用 plan 的 count/step（旧常量名 `_SIL_WAYPOINT_STEP_M=4.0` / `_SIL_WAYPOINT_COUNT=16` 保留兼容）。
3. **测试（2163 → 2188 passed）**：
   - 新增 `tests/test_v31210_sil_drive_fixes.py` 25 项：PI 闭环收敛（3 组 plant 参数含近零阻力与 dt=0.04，稳态无刹车脉冲、逐拍 Δv<0.2、积分学出真实稳态油门）、目标阶跃（1.0→0.5→0.0→1.0）与外部掉速扰动恢复、积分抗饱和上下限、零指令/换挡/stale 清积分、参数守护；航点规划随时长缩放（218s→24 点）、短场景兜底、契约上限钳位（400s→32 点×10m）、任意时长边界、非法时长回退、旧常量名保留、`_generate_lane_waypoints` 按 plan 步长/点数生成。
   - 适配：`tests/test_v3127_brake_ema_snap.py` 刹车衰减断言改为连续比例输出口径；`tests/test_v3128_sil_hardening.py` 版本断言与 docstring 同步当前发布版本。

### 三、验证

- 专项 `pytest tests/test_v31210_sil_drive_fixes.py tests/test_v3127_brake_ema_snap.py -q`：**30 passed**。
- 全量 `pytest tests -q --ignore=tests\performance`：**2188 passed**（V3.12.9 基线 2163 + 25 新增）。
- 车端配套（HunterEdge V0.5.8）：`sil_bridge_agent` **252 passed**（基线 251 + 低延迟 fetch 断言 1 项）。

### 四、部署

- 仿真机：`git pull` → `uv pip install -e .`（`huntersim version` 应为 `3.12.10`）→ `huntersim down && huntersim up`；镜像 tag `hunter-sim:3.12.10`。无新增必需 `.env` 变量。
- Jetson：同步 HunterEdge V0.5.8 后 `rm -rf build/auto_mission install/auto_mission && colcon build --symlink-install --packages-select sil_bridge_agent auto_mission`，确认 `sil_bridge_params.yaml` 含 `async_heavy_publish: true`，停旧进程后重跑 `bash src/hunter_bringup/scripts/hunter_sil_up.sh`。
- 平台：无动作（HunterCore V1.30.6 无契约变更）。

### 五、向后兼容与行为变化

- 纵向控制：`drive<0` 时刹车为连续比例（不再整拍 `GAIN` 硬刹），积分下限 `-ff`；stale 看门狗保持 `_EGO_BRAKE_HOLD=0.3` 不经低通，不变。
- SIL 航点：点数/步长随场景时长变化（218s → 24×7.72m；30s 及以下 → 8×8m=64m，总覆盖与旧 16×4m 相同、点距放宽）；`meta.waypoints` 信封结构与 `maxItems=32` 契约不变。
- 无新增/修改 Kafka 契约、无新增接口与必需环境变量；旧车端/平台兼容。

### 六、文档同步

- `pyproject.toml`：`version` 3.12.9 → **3.12.10**（`common/version.py::app_version()` 单一事实源）。
- `README.md`：当前版本 3.12.10、补丁清单追加 V3.12.10 要点、契约段补 V3.12.10、测试基线 → 2188 passed。
- `user_manual.md`：版本头 → V3.12.10；§5.17 补 V3.12.10 表。
- `deployment_and_operations.md`：版本头 → V3.12.10；真 SIL 排障速查表补 V3.12.10 行；新增 `### V3.12.9 → V3.12.10` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.10；补充预期与故障速查表补 V3.12.10 条目。
- `.env.example`：无新增环境变量，保持不变。

### 七、遗留

- 行覆盖率与 `mypy strict` 未在 V3.12.10 重测（覆盖率最近基线为 V3.12.0 实测 84.85%）。
- 车端 `colcon build` 与真 SIL 实机复测待 Jetson（本机 Windows 无 ROS2/CARLA）。
- SIL 判据阈值（偏道 2.0m、终航点 3.0m、进度下限 20%）仍为保守初值，待真 SIL 实跑标定后固化。

## V3.12.11 — 仿真端日志复核：SIL 航点按内部推进节奏系数覆盖整段时长 + 评估终航点判据按巡航速度修正

**发布日期**：2026-12-25
**版本定位**：真 SIL 闭环问题修复（patch，版本 3.12.10 → 3.12.11）。针对 2026-12-25 现场真 SIL 复测反馈补齐的仿真端日志（`sim-20261225014042-5057cec8` / `scene=002e8a81-d062-4e82-8e6f-4dbabeabe73b` / Town06 / 1249 行，1093 条 `edge_tick_trace`；为 V3.12.10 上线前的 V3.12.9 现场）进行逐条量化核验，确认前 5 条反馈的根因判定，并修复新暴露的长场景提前到点缺口；无契约破坏、无新增必需环境变量；配套 HunterEdge V0.5.8 / HunterCore V1.30.6（无变更）。

### 一、仿真端日志核验结论

- **链路与看门狗**：巡航窗口（sim 22.78~64.78 s，211 条 trace）`stale=True` **0 次**、控制帧龄平均 0.41 s / 最大 1.22 s → 行驶中「走走停停」**不是**链路断流或看门狗强刹所致；5 次 `EdgeLink 控制断流`（含 sim_lag 15.02 / 2.00 / 2.02 / 1.90）与 6 次 `edge_control_watchdog` 全在起步等待段与停车尾段。
- **① 持续加减速 / 左右转向根因确认**：车端 `cmd_vel.v` 在 211 样本中 `v>=0.95` 156 次、`0.5~0.95` 23 次、`<0.5` 29 次（含 3 次 0）——约每 4 m 被压低一次（0.35~0.73）并伴随切点零速一拍（sim 41.98 / 48.98 / 61.98）；仿真端旧纯 P 环实测 `v` 0.00~1.20 m/s 摆动、`throttle≈0.84`；横向 `cmd_w` 符号翻转 23 次、切点后 ±0.13~0.25 尖峰、yaw −13.4°~+14.3°、y 漂移 0.66 m。→ V3.12.10（纵向 PI 伺服 + 航点按时长自适应）与 HunterEdge V0.5.8（切点不停车 / 仅末点减速 / D 项限幅）对症。
- **② 行人穿过后静止根因确认**：车辆在 sim 64.78（墙钟 09:42:53）到达末航点 (567.56,41.70) 的 0.23 m 内（`x=567.21`）→ 车端判定 `cruise_completed` 停发非零速，此后 153.8 s（约 70% 场景时长）静止；日志 `sil_waypoints_ready … count=16 last=(567.56,41.70)` 无 `plan=` 字段 → 确认是修复前 V3.12.9 的固定 16×4m=64m 航点。行人接触（actor 664，`gap=1.48m ≤ 1.50m`，`impulse=0.0`）发生在 09:42:27（sim≈51，伴随 `cv=0.37` 减速），早于停车约 26 s 墙钟 → 时间巧合而非因果。
- **⑤ 控制权归属符合要求**：日志 `ego_drive_mode=external_edge_control`、`post_tick_controls_reapplied: ego=[autopilot=off] tm_participants=0`、`Scene action semantics: expectation_only`、`deferred_to_edge_control: event=ev-1 action=brake` → 全程仅车端 `/cmd_vel` 驱动自车，仿真端只上行场景/车辆状态；`EdgeLink runtime stopped: control_received=3118 steps=10930`。
- **新发现缺口（本版修复）**：日志 14 条 `CARLA world frame advanced by 2 per tick`（tick=1 frame=8531543 → tick=9855 frame=8551251，9855 tick 推进 19708 帧，**全程严格 2.00**），trace「位移速率 / 指令速度」中位 **2.04**（巡航均速 0.74 m/s → 1.52 m/s_sim）→ CARLA 物理推进 ≈2× 场景时钟。V3.12.10 的 218s→185m 路线在该节奏下约 sim 93~122 s（43%~56% 时长）即耗尽，② 仍会复发。全 `src` 仅 `scene_runner_service.py:897` 一处 `self._world.tick()`、日志仅一个 `SceneRunner-002e8a81-…` 线程 → 第二 tick 源不在本进程，根因未闭环（列遗留）。
- 其他信号：`_check_world_frame_advance`（delta≠1 限频 WARNING）工作正常；`Overview encode slow: 132~162 ms/frame`；`animal_asset_missing` 降级 walker、`speed_out_of_range:5`、`ego_blueprint_degraded`、`initial_speed=3.0 m/s 仅作评估期望`。

### 二、变更

1. **SIL 航点按内部推进节奏系数覆盖整段时长（`scene_runner/builtin_scenario.py`）**：
   - 新增 `_SIL_WAYPOINT_PACE_FACTOR = 2.0`（内部推进节奏系数，对应 `frame/tick≈2` 的物理推进 2×）；`_SIL_WAYPOINT_DURATION_FRACTION` 0.85 → **1.0**；`_SIL_WAYPOINT_MAX_STEP_M` 10.0 → **16.0**。
   - `_sil_waypoint_plan()`：`target_m = max(64.0, duration × 1.0 × 1.0 × 2.0)`；`count = clamp(ceil(target/8), 8, 32)`；`step = target/count` 钳 `[2.0, 16.0]`。218s 场景 → **32 点 × 13.625 m ≈ 436 m**（旧 16×4m=64m / V3.12.10 24×7.72m≈185m）；短场景（20s / 30s）仍落 64m 下限 → 8×8m；在 1× 与 2× 节奏下长场景都不提前停死；契约 32 点 × 16m 覆盖 2× 节奏 ≤256 s 场景。
   - `_publish_sil_waypoints` 日志 `plan=(count=%d,step=%.1fm,duration=%.0fs,pace=%.1f)` 增 `pace=` 字段。
2. **评估「终航点必达」判据按巡航速度修正（`eval_service/evaluation_engine.py`）**：
   - `sil_completion_snapshot()` 末尾新增 `cruise_speed_ms = _SIL_WAYPOINT_DESIGN_SPEED_MS`（1.0）；
   - `evaluate_scene` 内新增 `cover_speed = min(desired_speed_ms, cruise_speed_ms)`（`desired_speed_ms` 取场景 `initial_speed`，现场 3.0 m/s，远高于车端巡航 1.0；无 `cruise_speed_ms` 回退 `expected_speed`，非法值容错）；`sil_waypoints_not_completed` 条件中的覆盖速度由 `expected_speed` 改为 `cover_speed`（不改阈值本身）——否则 436 m 长路线按 3.0×218×0.8=523.2 m 会被误判成「必须在终点」。
3. **测试（2188 → 2203 passed）**：
   - 新增 `tests/test_v31211_sil_waypoint_pace.py` 15 项：节奏常量守护、218s 满时长 2× 节奏规划（count=32 / step≈13.625 / 覆盖 ≥ 436m）、100s 中等场景（25×8m）、20s 短场景下限 8×8m、5 组时长覆盖不缩水（10/30/60/120/218s）、快照暴露 `cruise_speed_ms`、`route 436 + cruise_speed_ms=1.0` 不误报、无该字段保持旧判据仍报、`cruise_speed > desired` 取 min、短路线仍要求到终点、`completed_route` 仍通过。
   - 适配：`tests/test_v31210_sil_drive_fixes.py` 4 处断言/注释按 pace 口径更新（218s → 32×13.625、400s → 16m 钳位）；`tests/test_v3128_sil_hardening.py` 版本断言与 docstring → 3.12.11。

### 三、验证

- 专项 `pytest tests/test_v31211_sil_waypoint_pace.py tests/test_v31210_sil_drive_fixes.py tests/test_v3128_sil_hardening.py -q`：**60 passed**。
- 全量 `pytest tests -q --ignore=tests\performance`：**2203 passed**（V3.12.10 基线 2188 + 15 新增）。
- 车端/平台：HunterEdge V0.5.8、HunterCore V1.30.6 无需变更。

### 四、部署

- 仿真机：`git pull` → `uv pip install -e .`（`huntersim version` 应为 `3.12.11`）→ `huntersim down && huntersim up`；镜像 tag `hunter-sim:3.12.11`。无新增必需 `.env` 变量。
- Jetson：无动作（HunterEdge 保持 V0.5.8）。
- 平台：无动作（HunterCore V1.30.6 无契约变更）。
- 现场排查（遗留）：确认 CARLA 服务端是否有除 `huntersim` 外的第二个同步 tick 客户端（carla-ros-bridge / manual_control / 残留客户端），消除 `frame/tick=2`。

### 五、向后兼容与行为变化

- SIL 航点：点数/步长继续随时长变化（218s → 32×13.625m≈436m；≤20s 仍 64m 下限）；`meta.waypoints` 信封结构与 `maxItems=32` 契约不变。
- SIL 判据：仅在快照带 `cruise_speed_ms` 且 `desired_speed_ms > cruise_speed_ms` 时覆盖速度取小值；阈值（偏道 2.0m、终航点 3.0m、进度下限 20%）不变；旧快照/无该字段保持旧行为。
- 无新增/修改 Kafka 契约、无新增接口与必需环境变量；旧车端/平台兼容。

### 六、文档同步

- `pyproject.toml`：`version` 3.12.10 → **3.12.11**（`common/version.py::app_version()` 单一事实源）。
- `README.md`：当前版本 3.12.11、契约/补丁段补 V3.12.11 要点。
- `user_manual.md`：版本头 → V3.12.11；§5.17 补 V3.12.11 表（含测试 2203 passed）。
- `deployment_and_operations.md`：版本头 → V3.12.11；新增 `### V3.12.10 → V3.12.11` 升级章节（日志核验结论、变更摘要、升级步骤、验收、回滚、遗留）。
- `docs/单机部署指南.md`：版本头 → V3.12.11；补充预期补 V3.12.11 条目；故障速查表补 V3.12.11 行（含排查 CARLA 第二客户端提示）。
- `.env.example`：无新增环境变量，保持不变。

### 七、遗留

- `frame/tick=2` 根因未闭环：全 `src` 仅一处 `world.tick()`、日志仅一个 runner 线程，第二 tick 源疑似 CARLA 服务端其它同步客户端，需现场排查；本版以 `_SIL_WAYPOINT_PACE_FACTOR=2.0` 兼容 2× 节奏。
- 节奏系数为静态 2.0（按现场实测固化）；若服务端节奏恢复 1×，路线将在整段时长内走约一半后停（不影响安全，但场景尾段仍会泊车）——待 `frame/tick` 归一后再改回 1.0。
- `maxItems=32` 契约上限下，2× 节奏 >256 s 的更长场景仍可能提前到点（需扩契约或分段航点）。
- 行覆盖率与 `mypy strict` 未在 V3.12.11 重测（覆盖率最近基线为 V3.12.0 实测 84.85%）。
- 车端 `colcon build` 与真 SIL 实机复测待 Jetson（本机 Windows 无 ROS2/CARLA）。
- SIL 判据阈值（偏道 2.0m、终航点 3.0m、进度下限 20%）仍为保守初值，待真 SIL 实跑标定后固化。

## V3.12.12 — 真 SIL 现场复测修复：横穿参与者按场景预设触发条件放行

**发布日期**：2026-12-29
**版本定位**：真 SIL 闭环问题修复（patch，版本 3.12.11 → 3.12.12）。针对 2026-12-29 真 SIL 现场复测反馈（横穿参与者不按场景预设触发、直到自车贴近才启动）进行修复；无契约破坏、无新增必需环境变量；配套 HunterEdge V0.5.9 / HunterCore V1.30.7（无契约变更）。

### 一、现场证据与根因

- **run-1 `pedestrian_crossing`**：5 个行人全部在 setup 时立即起步，没有等待场景预设事件 `ev-1`（`distance < 15`）。
- **run-2 `animal_crossing`**：`animal-1` 出生点 `(548.6, 37.2)`（自车前方约 45m、左侧 -4.5m），配置速度 4.00 m/s、终点 `(548.6, 57.2)`；场景事件 `ev-1`（`relative_distance longitudinal < 39`）在仿真时刻 12.98 s 已触发（`actual=38.970`），但脚本化 walker 仍按旧版「自车距离动态启发式」在出生点等待，直到自车贴近约 0.5m 才以 4.5m/s 窜出；仿真 42.20 s 发生接触（`gap=1.44m ≤ 1.50m`）。
- **根因（`scene_runner/builtin_scenario.py`）**：脚本化横穿 walker 注册时未消费场景预设触发/事件语义——普通横穿在 t=0 立即起步；`sudden_cross` 无视配置的触发条件，固定使用「自车接近到动态距离」启发式；场景事件（`update_scene_triggers`）从未驱动 walker 放行。
- **修复**：`scene_runner/event_detector.py` 抽出共享 `trigger_matches(trigger, metrics)`；`builtin_scenario.py` 在 `tick()` 中先评估场景事件触发/动作，再放行并推进行人；脚本化 walker 注册时按「参与者 `behavior_trigger` 优先，其次场景距离逼近类事件（`DISTANCE` + `<`/`<=`，含 `relative_distance longitudinal`），再次其它 `DISTANCE`/可评估事件」选择放行触发条件，命中前保持出生点、命中同一 tick 即按场景速度横穿/窜入，且只放行一次；`sudden_cross` 保留 `_SUDDEN_CROSS_DASH_SPEED_MS=4.5` 窜入速度；无任何可用触发条件时保持旧行为（普通横穿立即走、`sudden_cross` 自车接近动态兜底）；`extra_params["disable_scene_event_triggers"]` 为真时禁用场景事件触发。

### 二、变更

1. **`src/hunter_sim/scene_runner/event_detector.py`**：
   - 新增模块级 `trigger_matches(trigger, metrics) -> Optional[bool]`，与 `EventDetector.update_scene_triggers` 共用 `_actual_value`/`_compare` 判定口径（缺度量返回 `None`）；`update_scene_triggers` 本身未改，避免影响既有事件检测行为。
2. **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
   - `_ScriptedWalker` 新增 `release_trigger` / `release_source`；`_register_scripted_walker` / `_select_walker_release_trigger` 按上述优先级选择放行触发条件并记录日志提示（`[wait for <source> <trigger> then ...]`）。
   - `_release_scripted_walkers(metrics)`：仅在 `release_trigger` 命中时清除 `waiting`（单次放行），未命中/无度量保持出生点。
   - `tick()`：先更新场景事件触发与动作，再用本 tick 指标放行脚本化 walker，随后推进；修复「预设事件已触发但参与者不启动 / 启动过晚」。
3. **测试（2203 → 2220 passed）**：
   - 新增 `tests/test_v31212_sil_crossing_triggers.py` 17 项：`trigger_matches` 距离关系与不可评估返回 None、参与者自身触发优先、逼近距离事件优先于其它距离/时间事件、无距离事件回退时间事件、参与者不可用触发类型回退场景事件、无事件返回 None、`disable_scene_event_triggers` 降级、普通横穿等待场景事件、`sudden_cross` 使用场景事件并保持 4.5m/s、无触发时 `sudden_cross` 保留动态距离兜底、无触发普通横穿立即起步、触发器单次释放且条件回落不重新等待、`metrics=None` 保持等待、`tick()` 命中同 tick 放行并推进、`sudden_cross` 命中按 4.5m/s 推进、参与者触发先于场景事件阈值生效。
   - 适配：`tests/test_v3128_sil_hardening.py` 版本断言与 docstring → 3.12.12。

### 三、验证

- 专项 `pytest tests/test_v31212_sil_crossing_triggers.py tests/test_v3128_sil_hardening.py -q`：**37 passed**。
- 全量 `pytest tests -q --ignore=tests\performance`：**2220 passed**（V3.12.11 基线 2203 + 17 新增）。
- 静态检查 `ruff check --select E,F,W --line-length 120`（改动/新增 py 文件）：**0 告警**。
- 车端/平台：HunterEdge V0.5.9（sil_bridge 254 + hunter_bringup 4 = 258 passed）、HunterCore V1.30.7（`verify_data_layer.py` 37 项通过、`verify_infra.py` 全部通过；无契约变更）。

### 四、部署

- 仿真机：`git pull` → `uv pip install -e .`（`huntersim version` 应为 `3.12.12`）→ `huntersim down && huntersim up`；镜像 tag `hunter-sim:3.12.12`。无新增必需 `.env` 变量。
- Jetson：同步 HunterEdge V0.5.9 后 `colcon build --symlink-install --packages-select sil_bridge_agent`（仅 Python `session.py` 改动，无需重编 `auto_mission`），停旧进程后重跑 `bash src/hunter_bringup/scripts/hunter_sil_up.sh`。
- 平台：同步 HunterCore V1.30.7（无契约/DDL/镜像变更）。

### 五、向后兼容与行为变化

- 横穿参与者：存在场景事件触发条件时，普通横穿不再 t=0 立即起步，而是等待触发命中；`sudden_cross` 优先遵守参与者自身 `behavior_trigger` 或场景事件触发，命中即按 4.5 m/s 窜入。无可用触发条件时保持 V3.12.11 行为。
- 触发选择只消费可评估的 `DISTANCE` 与其它度量型触发；`DISABLED`/`EVENT`/`POSITION` 不用于放行，避免死等。
- 无新增/修改 Kafka 契约、无新增接口与必需环境变量；旧车端/平台兼容。
- 残差（观察项，不在本版改动范围）：run-2 在 sim 201.72~202.16 出现约 1.7s 控制帧 `sim_ts` 停留（`step_id=10003`）导致一次短暂 `grace`/`sim_lag` 制动后自恢复（`control_sim_ts=201.06`、`sim_lag_s=1.10`），疑为上游瞬时帧滞后；run-1 直道段 cmd `v=1.0` 时 `v_fwd` 0.84~1.16（均值约 1.014）、油门 0.07~0.15、刹车 0，无油门/刹车翻转，属低速 CARLA 物理残差，本版不改 PI 参数。

### 六、文档同步

- `pyproject.toml`：`version` 3.12.11 → **3.12.12**。
- `README.md`：当前版本 3.12.12、补丁说明追加 V3.12.12、测试基线 → 2220 passed。
- `user_manual.md`：版本头 → V3.12.12；§5.17 补 V3.12.12 表。
- `deployment_and_operations.md`：版本头 → V3.12.12；真 SIL 排障速查表补 V3.12.12 行；新增 `### V3.12.11 → V3.12.12` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.12；补充预期与故障速查表补 V3.12.12 条目。
- `.env.example`：无新增环境变量，保持不变。

### 七、遗留

- 行覆盖率与 `mypy strict` 未在 V3.12.12 重测（覆盖率最近基线为 V3.12.0 实测 84.85%）。
- 车端 `colcon build` 与真 SIL 实机复测待 Jetson（本机 Windows 无 ROS2/CARLA）。
- run-2 的瞬时控制帧 `sim_ts` 停留（~1.7s）待结合上游日志继续排查；`frame/tick=2` 根因与 SIL 判据阈值遗留同前。

## V3.12.13 — 真 SIL 现场复测修复：评估终态竞态 + 动物动态窜入 + frame/tick 自适应纠偏

**发布日期**：2026-12-30
**版本定位**：真 SIL 闭环问题修复（patch，版本 3.12.12 → 3.12.13）。针对 2026-12-30 真 SIL 现场复测反馈（车辆走走停停/左右摇摆、动物车距 ~39m 提前横穿、终态 `succeeded / COMPLETED` 但弹性评估无结果）进行修复；无契约破坏、无新增必需环境变量；配套 HunterEdge V0.5.9 / HunterCore V1.30.7（无需变更）。

### 一、现场证据与根因

- 场景 `SCN-2054-AC-DOG-L4-DOG-1a1e-animal`（instance `inst-b8ca626776eb4f3f8d2605f13cd190fd`，duration 218.6s）：
  - **评估无结果**：终态 `/viz` 显示 `succeeded / COMPLETED`、`collision 1`、`lane_invasion 0`、评估结论「无评估结果」；尾部 `pose=(x=419.14,y=-13.95,yaw=179.3)`、`near_scene=147.6m`（偏离路线）。
  - **动物提前横穿**：`sim=9.58s` 车距 39.6m 时 `Trigger reached: distance < 39 (actual=38.981)`，随后 `scripted_walker_release: actor=670 source=event:ev-1 trigger=distance(longitudinal) < 39 sim_time=9.76s`，动物在车远距离时即完成横穿。
  - **世界节拍 2×**：日志 `CARLA world frame advanced by 2 per tick`（2×/停滞告警）；场景时钟 0.02s/tick 而 CARLA 物理实际推进 0.04s/tick，速度/转向响应快于指令，叠加纵向 PI 与横向控制表现为抖动/摇摆。
- **根因（五维度之一：数据处理/适配器）**：`executor._on_state_change` 收到运行器 `COMPLETED`/`FAILED` 快照即映射为平台终态 `succeeded`/`failed` 写库（无 `result`）；`_persist_progress` 每 0.2s 也会把终态快照写入 `status/carla_status`；`_complete_instance` 开头 `if current.status in TERMINAL_STATUSES: return` 直接返回，跳过 `_evaluate`/写产物/发布，最终形成「终态已落、评估为空」的竞态残留。
- **根因（仿真/映射）**：V3.12.12 让 `sudden_cross`/动物参与者同样复用场景事件的远距离放行条件（`relative_distance longitudinal < 39`），与「车靠近时突然窜入」的测试目的冲突；`mapper` 将动物保留 `source_behavior_type=sudden_cross` 与 `animal_kind/object_kind`，但注册时只按行为名判断。
- **根因（SIL 链路/车端算法）**：`frame/tick=2` 使 50Hz 场景步长对应 0.04s 物理时间（2×），V3.12.11 用 `_SIL_WAYPOINT_PACE_FACTOR=2.0` 拉长路线只是表象适配；V3.12.8 起 `_check_world_frame_advance` 仅做 30s 限频告警而不纠偏。全 `src` 仅 `scene_runner_service.py` 一处 `world.tick()`，外部第二 tick 源（诊断脚本/残留客户端）需现场排查，代码层提供运行期自适应兜底。

### 二、变更

1. **`src/hunter_sim/platform_adapter/executor.py`**：
   - `_on_state_change`：`to_platform_status(raw)` 落入 `TERMINAL_STATUSES` 的终态快照直接忽略（仅 DEBUG 日志），终态由收尾路径落库。
   - `_persist_progress`：终态快照不再写 `status`/`carla_status`/`phase`，仍刷新 `progress_percent`/`current_time_s`/`collisions`/`lane_invasions`/`ego_state`/`actors_count`/录制态，避免提前写终态。
   - `_complete_instance`：已是 `succeeded` 但 `result` 缺有效非空 `evaluation` 的旧竞态残留若为 `PLATFORM_SUCCEEDED` 且 `evaluation` 为空，则打 WARNING `already succeeded without evaluation result; re-evaluating to repair legacy race residue` 并继续评估/写产物/发布覆写；其它终态保持幂等不覆写。
2. **`src/hunter_sim/scene_runner/builtin_scenario.py`**：
   - 新增 `_DYNAMIC_DASH_BEHAVIORS = {"sudden_cross","occluded_dash","child_chase_ball","animal_crossing"}`、`_ANIMAL_WALKER_KINDS = {"animal","dog","cat","deer"}` 与 `_is_dynamic_dash_walker()`（行为名、`animal_kind` 非空或动物 `object_kind`）。
   - 注册脚本化 walker 时动态窜入类忽略预设 `release_trigger`（`release_trigger=None, release_source=""`），保持 `mode="dash"`、`waiting=True`、`dash_speed_ms=4.5`；`_advance_scripted_walkers` 动态分支按 `cross_time=cross_dist/max(dash_speed,0.5)`、`trigger_m=max(4.0,min(20.0,ego_speed*cross_time*0.8+1.0))` 放行并新增 `scripted_walker_release: actor=... source=dynamic_proximity ...` INFO 日志；普通 `cross` 保持 V3.12.12 预设触发等待语义；事件 `trigger_reached` 仍由 `EventDetector` 独立产生。
   - `_SIL_WAYPOINT_PACE_FACTOR` 2.0→**1.0**：物理时间与场景时钟 1:1 后恢复 1× 规划（218s→28 点×7.79m≈218m），`_sil_waypoint_plan` 注释同步更新；`maxItems=32` 契约不变。
3. **`src/hunter_sim/scene_runner/scene_runner_service.py`**：
   - 新增 `_WORLD_BASE_DELTA_S=0.02`、`_WORLD_PACE_WINDOW_TICKS=10`、`_WORLD_PACE_RATIO_TOL=0.15`、`_WORLD_MIN_FIXED_DELTA_S=0.002`；实例状态新增 `_world_frame_deltas`/`_world_fixed_delta_s`（`_run_loop_body` 起始重置）。
   - `_check_world_frame_advance`：`delta<=0` 忽略；`delta≠1` 保留 30s 限频 WARNING；累积 10 tick 均值与当前口径偏离超阈值时调用 `_apply_world_fixed_delta` 把 `settings.synchronous_mode=True`、`fixed_delta_seconds=0.02/frame_per_tick`（钳 `[0.002,0.02]`）、`substepping=False` 应用；1× 正常场景不改设置；恢复 1 帧/tick 自动调回 0.02s；异常（Mock/已销毁世界/无设置接口）`debug` 容错不影响仿真；新增 WARNING `world_tick_pace_corrected: 实测 CARLA frame/tick≈...`。
4. **测试（2220 → 2228 passed）**：
   - 新增 `tests/test_v31213_sil_regressions.py` 8 项：动物 `animal_kind`/`object_kind` 映射 walker 走动态窜入；`ev-1 longitudinal<39` 记录 `trigger_reached` 但动物保持等待、贴近后以 4.5m/s 窜入并记录 `source=dynamic_proximity`；`frame/tick=2` 调 `fixed_delta_seconds` 0.02→0.01、稳定窗口不重复 apply、恢复 1× 调回 0.02；1× 不改设置；航点 1× 规划。
   - 更新 `test_v31212_sil_crossing_triggers.py`（`sudden_cross` 忽略远距离事件，改动态接近放行并断言 `source=dynamic_proximity`）、`test_platform_adapter_executor.py`（终态快照不提前落终态、`_persist_progress` 终态不写 status、旧 succeeded 缺 evaluation 残留补评估）、`test_v31210_sil_drive_fixes.py`、`test_v31211_sil_waypoint_pace.py`（1× 航点断言与常量守护）、`test_v3128_sil_hardening.py` 版本断言 → 3.12.13。

### 三、验证

- 专项 `pytest tests/test_v31213_sil_regressions.py tests/test_v31212_sil_crossing_triggers.py tests/test_v31210_sil_drive_fixes.py tests/test_v31211_sil_waypoint_pace.py tests/test_platform_adapter_executor.py tests/test_v3128_sil_hardening.py -q`：**all passed**（194 passed 于核心专项集合）。
- 全量 `pytest tests -q --ignore=tests\performance`：**2228 passed**（V3.12.12 基线 2220 + 8 新增）。顺带修复存量测试时序竞态：`tests/test_v3110_parallel_executor.py` 两处等待条件补「运行器已注册且进入 running」后再 `finish()`，消除负载下偶发 5s 超时。
- 车端/平台：HunterEdge V0.5.9、HunterCore V1.30.7 无需变更。

### 四、部署

- 仿真机：`git pull` → `uv pip install -e .`（`huntersim version` 应为 `3.12.13`）→ `huntersim down && huntersim up`；镜像 tag `hunter-sim:3.12.13`。无新增必需 `.env` 变量。
- Jetson：无动作（HunterEdge 保持 V0.5.9）。
- 平台：无动作（HunterCore V1.30.7 无契约变更）。
- 现场排查：确认 CARLA 服务端是否仍有除 `huntersim` 外的第二 tick 客户端（残留诊断脚本/手动控制/ROS bridge），消除后日志会自动从 `frame/tick≈2` 纠偏回 1× 并回到 `fixed_delta_seconds=0.02`。

### 五、向后兼容与行为变化

- 鬼探头/动物参与者不再被场景事件远距离条件放行，仅动态接近时以 4.5m/s 窜入；`trigger_reached` 事件、动作语义（`expectation_only`）与普通 `cross` 参与者行为不变；`meta.waypoints` 契约（≤32 点）不变，218s 路线由 436m 恢复 218m（依赖纠偏生效）。
- 终态写库延迟到评估/产物/发布之后；旧 version 残留的 succeeded 缺 evaluation 实例在完成路径自动补评估覆写（带 WARNING 日志）。
- 无新增/修改 Kafka 契约、无新增接口与必需环境变量；旧车端/平台兼容。
- 1× 正常环境不改世界设置、不打印纠偏日志，行为与 V3.12.12 一致。

### 六、文档同步

- `pyproject.toml`：`version` 3.12.12 → **3.12.13**（`common/version.py::app_version()` 单一事实源）。
- `README.md`：当前版本 3.12.13、能力清单补 V3.12.13 要点、测试基线 → 2228 passed。
- `user_manual.md`：版本头 → V3.12.13；§5.17 补 V3.12.13 表。
- `deployment_and_operations.md`：版本头 → V3.12.13；真 SIL 排障速查表补 V3.12.13 行；新增 `### V3.12.12 → V3.12.13` 升级章节。
- `docs/单机部署指南.md`：版本头 → V3.12.13；补充预期补 V3.12.13 条目；故障速查表补 V3.12.13 行。
- `.env.example`：无新增环境变量，保持不变。

### 七、遗留

- `frame/tick=2` 来源仍待现场确认（本机无 CARLA/ROS2）；本版代码层自适应纠偏为兜底，外部第二 tick 源消除后自动恢复 1×。
- 行覆盖率与 `mypy strict` 未在 V3.12.13 重测（覆盖率最近基线为 V3.12.0 实测 84.85%）。
- 车端 `colcon build` 与真 SIL 实机复测待 Jetson。
- SIL 判据阈值（偏道 2.0m、终航点 3.0m、进度下限 20%）仍为保守初值；V3.12.12 遗留的控制帧 `sim_ts` 瞬时停留观察项待后续日志复核。
