# HunterSim · HUNTER SE 车辆在环（VIL）仿真端

HunterSim 是面向 **HUNTER SE 自动驾驶底盘车** 的仿真端：按平台下发的场景驱动 CARLA 0.9.16 世界，用实车遥测驱动虚拟自车，把状态、事件、指标、传感器文件与实时画面回传给云端。

仿真端只做「执行」——用户、租户、场景库、批量任务、审计、OTA、远程操控等**治理能力全部归云端**，本仓库不重复实现。

- **车辆规格**：820×640×310 mm，整备质量 60 kg，轴距 0.46 m，后轮驱动 + 前轮阿克曼转向，最大速度 4.8 m/s。
- **当前版本**：`3.12.13`（破坏性变更清单见 [`release.md`](release.md) 的 V3.0.0 章节，补丁修复见 V3.0.1 / V3.0.2 / V3.0.3 / V3.0.4 / V3.1.1 / V3.1.2 / V3.1.3 / V3.2.1 / V3.2.2 / V3.2.3 / V3.2.4 / V3.2.5 / V3.2.6 / V3.3.3 / V3.3.4 / V3.3.5 / V3.4.1 / V3.4.2 / V3.4.3 / V3.4.4 章节，V3.4.0 新增出生点有效坐标替换与传感器按实际外形挂载，V3.4.1 新增环视主视区、启动期日志治理（409→204）与 Kafka TLS 证书自动发现，V3.4.2 修复场景车辆与参与者不运动、场景行为不生效、场景结束后 CARLA 卡死，并将环视流改为独立编码，V3.4.3 让主视区回归 CARLA 原生 1080p 画质（overview 不再套用 `ADAPTER_STREAM_MAX_WIDTH` 降采样）、深度图预览默认勾选、修复行人 AI 附着坐标错误并新增蓝图回退/出生点重试/脚本化兜底，自车状态取不到时改返回空值不再写零位姿，V3.1.0 新增一键启动与可视化客户端，V3.2.0 新增仿真节点接入，V3.2.1 修复 `.env` 模板留空项导致的首启失败，V3.2.2 落地 V2.0 节点级回传通道与下发 mTLS、`huntersim connect` 三步接入，并把接入开关默认全开、无凭据静默跳过、`.env.example` 收敛为极简模板，V3.2.3 修复 mTLS 启动 `ssl_cert_reqs` 参数类型错误，V3.2.4 修复 mTLS 就绪探测失败，V3.2.5 将 viz 改为探针面（:8080 HTTP）反向代理访问、免除浏览器导入证书，V3.2.6 修复 viz 代理向管理面建连时服务端证书 EKU 校验失败导致的 502，V3.3.0 VIL 消费端 Kafka 连接参数自动继承 CloudSettings、消除 .env 重复配置，V3.3.1 曾将平台下发「Carla 管理 API 连接超时」归因于 `.env` 漏配 `ADAPTER_HOST`（后由 V3.3.2 定论为现场 NAT 拓扑问题，配置本身当时已正确），V3.3.2 修复仿真节点 `endpoint_mismatch` 诊断在多网卡场景下误报、并将 NAT 导致平台学到错误回调地址写成可直接定位的排障线索，V3.4.4 修复自车状态取数误用 `get_rotation` 导致整场无数据、主视区改为 BGRA 直编 JPEG 快路径并给出慢编码告警、参与者映射兼容 `traffic_participants` 等别名键并输出可诊断汇总、场景收尾按阶段落日志以便定位 CARLA 原生崩溃，V3.5.0 对齐 HunterCore V1.26.0 场景语义：actor 三分类（vehicle/walker/cyclist/prop）、行为/触发条件按真实数值执行、平台事件每 tick 触发并输出 `TRIGGER_REACHED`、新增 `mapping.json` 与 `huntersim scene-check` 离线校验，V3.5.1 修复大地图冷启动 `load_map` 误用 10s 普通 RPC 超时导致实例 `failed`（地图加载单独放宽到 `CARLA_MAP_LOAD_TIMEOUT_SECONDS`，默认 180s），V3.5.2 修复 `relative_to_ego` 参与者出生点未按自车航向旋转导致「主车前看不到目标车」（环视相机回退）、`/viz` 新增「参与者」面板与 `/viz/api/instances/{id}/actors`（声明数/已生成/主视区 + 相对自车前向·左向），并修复 Kafka producer 超时组合非法致上报静默降级 no-op、viz 反代读取异常由 500 改为 502/504；V3.5.3 进一步修复 V3.5.2 的旋转基准取自「同步模式首 tick 前未同步的实时位姿」（仍表现为目标车落在数百米外、方位前后跳变）：参与者偏移改绕自车确定性出生点旋转、首个 tick 后补发 Traffic Manager 指令、不在行车道上的车辆出生点投影到车道中心、新增 `follow_condition_unmet` 跟车条件归因日志，并将 viz 反代长连接正常断开由逐条 WARNING 改为限频汇总；V3.5.4 让 `huntersim up` 具备崩溃自愈：子进程异常退出（典型为 CARLA 原生 fail-fast `0xC0000409` 带走 `carla-manager`）按退避自动重启且不再牵连其余服务，场景跑完后仿真端继续常驻等待平台下发下一个任务（`--no-restart` 保留旧行为），并在实例收尾补 `Execution plane releasing` / `Manager idle` 两条定位锚点；V3.5.5 针对主视区「幻灯片化」做了四件事：落到单帧轮询后按 10/20/40/80 s 递增退避**自动回探 MJPEG**（探测只读响应头、不打断当前画面）、推流名额改**租约制**（闲置 >30 s 自动回收、首帧异常路径立即归还）并在 `/health`·`/viz/api/status`·`/viz` 顶栏暴露 `stream.{clients,limit,fps}`、深度预览改**抽样先行 + 并发闸 + 上一帧缓存**（不再抢编码核）、环视编码**自适应降质** 85→78→72（不降分辨率、宽裕时升回、面板可读 `q` 档），并按仿真端机器配置（i7-14700KF / 32 GB / RTX 4070）把主视区默认帧率 10→**20 fps**（弱机 `ADAPTER_STREAM_FPS=10` + `overview_camera.fps=10.0` 回退）；V3.5.6 根治「大量 502」：查明 41 条 502 只是症状，真因是控制面两次**原生崩溃**（`0xC0000409` / `0xC00000FD`），由此消除两条「两个线程并发操作同一 `carla.Client` 连接」的路径——场景收尾期 `join` 上限 5→**20 s** 且 tick 线程仍持有世界时释放线程**不再碰 world/TM**（日志 `Execution plane release deferred`）、`get_ego_state()` 只读 tick 线程缓存不再退回跨线程直读 CARLA；代理把「上游暂时不在」由 502 改 **503 + `Retry-After`** 并加 2 s 熔断窗口，`/viz` 8 路轮询统一走退避闸门（不再刷屏）；`huntersim up` 把 NTSTATUS 退出码直接译成中文原因；V3.6.0 把原生崩溃从「事后自愈」改为**结构性消除**：新增 `engine/carla_mailbox.py`，每个 CARLA 端点（`host:rpc_port`）只有一个 owner 线程（tick 线程），所有 CARLA 客户端访问收敛为**单线程信箱**——owner 内联执行、非 owner 入队由 owner **每 tick `drain()` 串行代执行**、拿不到结果才降级到缓存（返回调用方哨兵而非 `None`），装配类长事务不允许排队（`CARLA engine … is busy` 直接失败重发，宁失败不崩溃）；同时把 `configure_logging` 真正接进 `carla-manager` / `probes` 入口（此前为死配置），日志统一带线程名、uvicorn 原生输出并入同一出口、`/viz` 轮询访问日志降噪。自证入口：`huntersim_carla_offowner_rpc_total` 长期为 **0**）；V3.6.1 补修场景结束后另一类原生崩溃并修正 `follow_condition_unmet` 偏移基准；V3.6.2 根治行人/动物横穿场景的一类原生栈溢出（`0xC00000FD`：对 off-navmesh 坐标调用 CARLA 原生 `controller.ai.walker.go_to_location` 触发 RecastNavigation 深层递归），场景行人默认改走**脚本化横穿**（`set_transform` 逐帧推进、不碰原生导航），原生 AI 导航改由 `SCENE_WALKER_AI_CONTROLLER=1` 显式开启；V3.6.3 修复脚本化横穿的同源位姿未同步缺陷——`scenario.tick()` 先于 `world.tick()`，首 tick 前 `get_transform()` 返回占位原点 `(0,0,0)` 会把行人从真实出生点瞬移到世界原点（表现为「动物横穿看不到 / 视区外几百米」），`_advance_scripted_walkers`/`_relative_gaps` 补「占位读数不采信」判据后行人保持在真实出生点横穿、`trigger_reached actual=0.000` 不再在 t=0 误触发；V3.7.0 对齐动物/行人穿行场景语义：面板/遥测/事件度量的自车加速度由「三维模长」改为**沿航向的带符号纵向分量**（制动转负，顺带修正 `emergency_brake` 此前因恒正永不触发），`sudden_cross`（鬼探头）由「起步即匀速横穿」改为**等待自车接近再快速窜入**，横穿终点改为**按地图车道探测落到对向路缘外**（避免行人 done 后杵在行车道中间把自车卡在低速）；V3.7.1 把面板/遥测/事件度量的纵向加速度由「`get_acceleration()` 瞬时投影」改为**前向投影速度的时间导数 + 一阶低通**（消除自车近静止时的 ±数 m/s² 抖动尖峰，使读数与「车几乎没动」不再矛盾、emergency_brake 不被抖动误触），并新增 SIL「卡低速」归因日志 `ego_speed_stuck`；V3.8.0 依据 `ego_speed_stuck` 实机定位到自车卡低速的真因是 **Traffic Manager 同步模式速度环油门/刹车极限环**（行人 33 m 外即已发生，非避让），对 **SIL 直道**自车改走**确定性纵向控制**（P + 巡航前馈，解除 TM；弯道/复杂路况仍交 TM），可用环境变量 `HUNTER_SIM_EGO_DRIVE`（`auto`|`tm`|`manual`）或场景参数 `ego_drive_mode` 强制；V3.8.1 封死场景结束 teardown 窗口的并发 CARLA 访问残留（新增 `CarlaMailbox.direct_call`，`owner released` 后多线程只读兜底改持端点锁串行，消除 `0xC0000409`），并把平台事件 `brake`/`emergency_stop` 动作在确定性控制下接入自车减速（`_apply_scene_event_actions`）；V3.8.2 修复 V3.8.1 事件制动与等待型横穿（`sudden_cross`）的**互锁死锁**：事件越沿触发只「武装」制动目标，改由 `_ego_event_brake_active` 每 tick 判定危险物是否已进入自车行驶路径（前方且横向≤2 m）才真正制动，伏在路缘等待时不刹停、横穿离开后恢复巡航，并在事件制动生效期间抑制 `ego_speed_stuck` 误告警；V3.8.3 为确定性控制补**车道保持转向**（pure-pursuit 沿车道中心线过弯），修复直道判定之后的弯道把固定转向的自车甩出路外、冲上草地后物理卡滞（`throttle=1` 却 `0 m/s`）的缺陷；V3.8.4 对确定性控制输出一阶低通并为事件制动加横向滞回（修环视画面抖动与横穿边界抖振导致的近距擦碰），把平台成功判据（`min_safe_distance`/`max_speed_deviation`）与自车-参与者最小距离采样接入评估（修近距擦碰却 `passed=True` 的假通过），并让脚本化行人面板速度报脚本有效速度（修恒 0 m/s 误显）；V3.8.5 修复 TM 托管群场景收尾「先恢复异步再销毁 Actor」导致的 `0xC0000409`（改为仍同步时先销毁并解除 TM 托管）、抑制 TM 跟车被误报为卡低速、并消费平台 `speed_change` 事件动作改自车期望速度；V3.8.6 车道保持路口改取直行优先分支（修被左转分支甩出路外物理楔死）、cleanup 不再清空最小车距采样（修近距接触仍 passed=True 的假通过回归）、并新增物理卡滞停油保护（throttle 高却不动 >3s 停油保持制动）；V3.8.7 落地《HunterSim场景语义对齐方案》三项待办：`participant_states` 写行补 `source_behavior_type` 且 `/viz` 参与者面板「行为标签」列回显平台原始标签（如 `sudden_cross`，行悬停看内部映射行为）、消费平台顶层 `action_semantics` 标记（`expectation_only`=评估基线非指令，按标记分支留痕、现有确定性接管行为不变）、产物直传接入配置登记（`.env.example` 补 `HUNTER_CORE_JWT_TOKEN` + 运维指南 §5.10 三步 SOP，修 `download_url` NoSuchKey）；V3.8.8 修复实机动物穿行场景暴露的两个存量缺陷：V3.8.6 卡滞保护复位条件被自身制动阻断导致自锁冻结整场（改为周期释放制动探测恢复，危险物在路径时不探测），以及速度偏差判据只抓超速导致停驶 87% 时长仍 passed=True（改双边过/欠速取大，排除起步窗口后均值对比期望）；V3.8.9 修复 V3.8.8 欠速判据仍门控在平台可选 `max_speed_deviation` 上、本场景不下发该判据时停驶 218s 又 passed=True 的回归（改为：平台未下发时用内置兜底，仅当全程最高速与 ramp 后均值同时远低于期望才判「几乎没起步」，不误杀先行驶后刹停避让），并让产物直传 presign/complete 的 4xx 日志带上截断响应体（修 422 只报状态码、丢弃响应体无法定位非法字段）。V3.8.10 修复产物 presign 422 根因（`bucket` 枚举越界：产物 bucket 由不在 `UploadBucket` 枚举内的 `hunter-scene-assets` 改为 `hunter-raw-data`，代码默认值与 docker/k8s 部署 env 一并覆盖），并为事件制动加最长保持时长兜底（危险物持续在行驶路径内超 15s 强制释放恢复巡航，修刹停自车把带碰撞的脚本化横穿楔在车侧导致整场 0 m/s 冻结）。V3.8.11 修复 V3.8.10 bucket 修正后暴露的 presigned 直传 400（`multiple authentication types`：向 presigned URL 的 PUT 复用了带 `Authorization: Bearer` 的网关客户端，改为直传用无鉴权头独立客户端，产物与 bag 链路同步修复）。V3.8.12 为 400 消失后暴露的上传链第三层 `403 SignatureDoesNotMatch` 补定位诊断（扩大直传错误响应体截断以容纳 MinIO `CanonicalRequest`/`StringToSign`，并在直传失败日志输出 presigned URL 的非机密签名口径 host/`X-Amz-SignedHeaders`/`X-Amz-Date`/`Expires`、绝不泄露签名），以便区分 host 不一致/signed-headers 缺 content-type/时钟过期，不盲改上传行为。V3.8.13 根据实机 V3.8.12 日志揭示的新异常（`host=192.168.31.35:9000` 无 host 不一致、但 `X-Amz-*` 字段全空却回 `SignatureDoesNotMatch`，即签名不在标准 SigV4 查询参数命名下）进一步扩展诊断：输出 upload_url 的**查询参数名集合（值脱敏）**与 presign 响应的**字段名**，无论 SigV4/SigV2/其他都能一眼看到签名口径、并发现是否漏用 presign 返回的 headers/method；仍不改上传行为。V3.8.14 根据实机 V3.8.13 日志定性并**功性修复** 403：`query_keys=[AWSAccessKeyId,Expires,Signature,content-type]` 暴露 presigned URL 为 SigV2 形态且 presigner 把 `content-type` 作为已签名头写进了查询串，而我们 PUT 未回送该头使 MinIO 重算签名不符；新增共享 helper `presigned_upload_headers()` 从 URL 提取需回送的已签名头（白名单仅限真正的 HTTP 头，绝不回送 uploadId/partNumber 等子资源参数），产物与 bag（单次/分片）直传链路均原样回送，一次修复同时覆盖两条链路。V3.8.15–V3.8.17 收敛 bag 上传链四层问题（401/422-bucket/400/403 + None + EntityTooSmall，详见 release.md）；V3.8.18 逐项修复可视化面板异常（时钟混用、评估 fail 被 succeeded 掩盖、运行期未录制假象、终态面板空、脚本横穿物理楔死、ROS2 与 fps 诊断缺失）；**V3.9.0 新增真 SIL 全栈闭环**——CARLA 传感器经 Kafka `carla.{sim_id}.edge_sensor` 注入车端 HunterEdge 真实输入话题，车端全栈（感知/决策/巡航，mapping cruise 在线建图）产出的 `/cmd_vel` 经 `carla.{sim_id}.edge_control` 回传驱动仿真自车，**被测软件与实车完全相同、只换输入来源**；配套看门狗断流零速刹停、Kafka 不可达快速失败（不静默回退脚本自车）与 viz「SIL 链路」三方互联卡片。默认 `EDGE_LINK_ENABLED=false` 时行为与 V3.8.18 一致，平台契约零改动；V3.9.1 修复真 SIL 首跑暴露的「假闭环」（日志为「车端没接上、自车原地刹停跑满时长」）：`EdgeLinkRuntime.start()` 先做 **edge Topic 自检/补建**（`KafkaAdminClient`，1 分区、RF=`min(3, broker 数)`；broker 关 `auto.create` 时必须预创建，无权限且缺失则快速失败并给出 `carla.*` 前缀 ACL / broker `auto.create` 两种权限修法，不引导手工预建 Topic），发送失败告警改 10s 节流汇总（不再每秒刷 5 条同因告警），评估新增 **`edge_control_frames`/`edge_control_ok`** 判据（车端整场 0 帧必 fail，不再「没参与却通过」）且「整场没起步」判定与平台阈值脱钩（平台给宽松 `max_speed_deviation` 也拦），0 字节产物（典型 0 事件 `events.jsonl`）跳过 presign 消除 `file_size=0` 的 422；V3.9.2 收敛真 SIL 「无效跑」：新增 **首帧控制超时**（`EDGE_LINK_FIRST_CONTROL_TIMEOUT_S`，默认 30s，`0` 关闭）——会话已建立但整场未收到任何 `/cmd_vel` 即抛 `CarlaSimulationError` 结束场景判 fail（不再零速跑满时长、不再录并上传 GB 级残缺 mcap），并统一 **单条记录尺寸口径**（新增 `cloud/kafka_limits.py`：各 producer 显式 `max_request_size`，`edge_link` 按序列化后字节判限 `EDGE_LINK_MAX_RECORD_BYTES`（默认 1 MiB，与 broker `message.max.bytes` 同口径）丢弃并计数，超限不再把 `MessageSizeTooLargeError` 裸栈刷到面板）；V3.10.0 重排 `/viz` 单页布局（**左右 2:1 两栏**：左主栏 画面/参与者/传感器/SIL 链路，右栏 实例·自车·模块 → 场景事件 → 仿真日志；顶栏不冻结，日志拉伸使两栏底边齐平），终态实例回显最后一份 EdgeLink 快照（不再把「首帧控制超时」误显成「脚本自车」），页面与资产改为每次重验证（消除升级后旧 CSS 假象）；V3.10.1 把右栏剩余高度按 **3:1** 分给「场景事件 / 仿真日志」（1440 下事件区 ~876 px、可同屏约 19 条，日志压到 ~307 px），两块各自内部滚动，单列 `≤1024 px` 事件窗口固定 360 px；V3.10.2 把这一分配收回为「**事件按内容增长、封顶到旧版约三倍**」（列表 460 px / 面板 ≈514 px，约 9~10 条），多出的高度还给日志（`flex: 1 1 0` 吸收剩余并内部滚动）——因为真实场景通常只产 2~4 条事件，按窗口瓜分会让卡内下半部全是空白；V3.10.3 修复真 SIL「车端在发、仿真端 `control_received=0`」的两处信令/分配缺陷：会话 boot 帧改为**首帧控制到达前每 2 s 幂等重发**（车端晚启动或正则订阅尚未发现新 `sim_id` Topic 时不再漏掉会话信令、车端 `SessionState` 不再永不 active，重发不留 INFO 刷屏、也不重置首帧超时计时），控制下行消费组改为**每实例独立**（`carla-edge-control-{sim_id}`，避开上一轮被强杀进程的残留成员把分区分配拖过 30 s 首帧控制窗口）；V3.10.4 修复 `/viz` 实例卡显示口径：更新时间由原始 ISO8601（含微秒/时区）改为浏览器本地 `YYYY-MM-DD HH:mm:ss` 并附「N 前」，自车航向由弧度误当角度改为按度显示，实例「参与者」数随运行器已生成参与者快照实时刷新（不再停在创建时的 0），SIL「最新指令」在未收到控制帧时明示「—（尚未收到控制帧）」而不是误导性的 `v 0.00`，并消除 `-0.00` 负零显示；终态卡片进一步收敛为「仿真时间截到总时长、参与者标签含自车且回收后不再显示 0/0/0、EdgeLink 已卸载」的一致口径；V3.10.5 修复真 SIL 控制消费组 ACL 阻塞：控制下行消费组默认改用 broker 已授权的固定组 `carla-edge-control`（仅显式 `{sim_id}` 模板才按实例渲染，不再每轮新建 `carla-edge-control-<sim_id>` 触发 `Broker: GroupAuthorization failed`），启动日志透出 `group=` 并在消费组授权失败时落一条含 `GROUP READ/DESCRIBE` 与「topic 权限 ≠ group 权限」的排障 ERROR；建图轮减载配置为 `ADAPTER_RECORD_ENABLED=false`（同时关闭录制与 mcap 切片上传）+ `EDGE_LINK_DEPTH_FPS=1` + `EDGE_LINK_MAX_RECORD_BYTES=8388608`（须 ≤ broker `message.max.bytes`），改完必须 `huntersim down && huntersim up`；联调顺序为先理顺仿真端 ACL 并重启 `huntersim up` 起新场景 → 再车端跑 `hunter_sil_up.sh`（否则车端 V0.3.8 虽能放行当轮起栈、60 s 后仍会被仿真端判 `edge_control_unavailable`），验收为日志无 `Broker: GroupAuthorization failed`、会话建立后数秒内 `control_received > 0`；**V3.11.0 对齐 HunterCore V1.29.0 / HunterEdge V0.4.0 契约落地 SIL/VIL 三端统一闭环**——统一 sim-time 时钟（控制帧与信封打标 `sim_ts/step_id/run_id`、ROS `/clock` 发布、看门狗叠加 sim-time 滞后判据）、确定性种子与 PREPARING 状态重置（同 seed 两次轨迹一致）、VIL 下行虚拟约束 `carla.{sim_id}.vil_constraint`（默认关，只发约束不发指令，latest-wins + ttl）、标定 `calib_version` 不一致直接 FAILED（`calibration_mismatch`，不静默执行）、评估拆分 `safety_rules`/`tracking_control`/`vil_consistency` 三组指标（带 `truth_source`，新增可选判据 `min_thw_s`/`max_tracking_error_m`/`max_twin_pose_error_m`）、多引擎端点 worker 池并行（`EXECUTION_MAX_WORKERS` 默认=端点数，busy 指数退避重排队 + 租约续期/回收）、自包含回放包（`replay_manifest.json`/`clock_log.jsonl`/events/eval/mapping + mcap 引用清单）；**V3.12.0 落地 SIL 数据质量与三态判定（对齐 HunterCore V1.30.0 契约 1.1.0 与 HunterEdge V0.5.0）**——`edge_link` 新增 `EDGE_LINK_FRAME_BARRIER` 帧屏障（默认关：控制帧 `step_id` 落后已发布传感器步序即判 `barrier_miss` 保持上一已应用控制，连续 miss 超 `sim_lag_timeout_ms` 刹停并报 `PAUSED/edge_control_barrier_timeout`）与 `data_quality` 摘要（五流 frames/drops/drop_rate/seq_gaps、clock_stalled_ms、control_frames/control_seq_gaps、barrier_miss/barrier_timeout、quality_flags 九词受控词表）；评估新增三态 `verdict=PASSED/FAILED/INVALID` 与 `invalid_reasons`（INVALID 单独计数、不进 `pass_rate` 分母、不算等级，`passed` 保留兼容），`BatchEvaluator` 汇总增 `valid_scenes/invalid/invalid_scenes/invalid_reasons`；契约 `SCHEMA_VERSION` 1.0.0→1.1.0（`sim_metrics` 增可选 `verdict`/`invalid_reasons`/`data_quality`，信封增可选顶层 `quality`，回放包 manifest 增三键，旧字段与旧版平台全部兼容）；**V3.12.1（三端审查整改：H1/H2/H3/H4/H5/H6/M1/M2/M3 + M6 测试补齐）**：`seq` 按流独立递增、消费车端 `quality` 并入 `data_quality.edge_side` 与 INVALID 判据、`data_quality` 停止前冻结且只输出实际流、关键流至少一路有效即有效、INVALID 时 `grade=null`（不再写 D）、帧屏障每 tick 条件变量门控等待、暂停恢复宽限、发送失败计 drops 不提交序号、`step_id` 缺失按实际步长回退；默认开关（`EDGE_LINK_ENABLED=false` / `EDGE_LINK_FRAME_BARRIER=false`）与旧车端行为不变；**V3.12.2（现场真 SIL 日志全量修复）**：帧屏障改持锁非阻塞判定并新增容忍窗口 `EDGE_LINK_FRAME_BARRIER_SLACK_STEPS`（默认 10 步=200ms，0=严格模式），不再在 50Hz tick 中阻塞等待车端 echo（现场根因：tick 被拖到 ~10Hz，连锁 sim 时钟迟滞、看门狗刹停、`ego_speed_stuck` 刷屏与 `data_barrier_timeout`）；场景 `elapsed` 改为直接采用主循环 `sim_time`（不再混用墙钟，时长/卡滞/事件判定与仿真时钟同源）；`/viz` 评估结论卡透传并展示 `verdict`/`invalid_reasons`（区分 `INVALID` 与 `FAILED`）。**V3.12.3（现场真 SIL 上行吞吐/积压修复）**：`EdgeLinkRuntime` 上行限频改按采集时刻 `sim_ts` 双轴隔离（sim 轴 `_last_attempt_sim` + 墙钟轴 `_last_attempt_ts`，超频不推进基线、首帧放行、sim 停滞/回退回退墙钟轴；`ego_state` 限频丢弃计入 `_rate_drops`），新增只读 `frame_fps_map()` 供采集端早筛（`executor` 注入 `hooks["edge_link_fps"]`，sink+fps 双非空才启用，超频帧在 `bytes(raw_data)` 拷贝前丢弃），producer `max_block_ms` 1000→250；Lidar 蓝图 `sensor_tick=1/rotation_frequency_hz`；`overview` 编码忙/队列积压整帧跳过、depth 分发无出口 `UnboundLocalError` 修复、`_feed_edge_link` 超龄超 5 步 `step_id` 帧不上行（仍进 FrameHub/录制/ROS）；`SceneStateManager` 新增 `set_sim_elapsed()` 注入仿真时钟（`/viz` elapsed/progress 与仿真同源，PAUSED/终态冻结）；`ego_speed_stuck` 增 `fwd=/steer=` 且 `autopilot` 报运行态、SIL 边控路径 `ego_physical_stuck_edge(_recovered)` 仅诊断不改控、事件动作说明日志按 event/action 去重。**V3.12.4（真 SIL 闭环修复）**：boot 帧下发沿 ego 实际出生车道链生成的 SIL 航点（`BuiltinScenario._publish_sil_waypoints`/`_generate_lane_waypoints` → `hooks["edge_link_waypoints_sink"]` → `EdgeLinkRuntime.set_waypoints` → `meta.waypoints`，上游配套 HunterEdge V0.5.4 翻系落盘）；场景主循环超时改仿真时钟主判据（`sim_time > timeout_seconds` → `Timeout`）+ 墙钟硬上限 `max(120s, timeout×4)` 兜底（`WallTimeout`）；真 SIL 下传感器蓝图出帧率收缩为 `min(剖面, EDGE_LINK 上行限频)`（`_cap_bundle_to_edge_fps`）且 `overview` fps 上限 5Hz（`_SIL_OVERVIEW_MAX_FPS`）；首 tick 后 SIL 补 `set_autopilot(False)` 固化、`ego_speed_stuck` 的 `autopilot` 真 SIL 实报 `False`；无新增环境变量；**V3.12.5（只增日志诊断，不改任何行为）**：`edge_link.step()` 新增控制状态跃迁日志 `EdgeLink 控制断流:` / `EdgeLink 控制恢复:`（仅跃迁时一条，归因 `waiting_first`/`grace`/`watchdog_age`/`sim_lag` 组合并带 `age_ms`/`watchdog_ms`/`sim_lag_s`/`sim_lag_limit_ms`/`step_id`/`barrier_miss` 数值），场景侧新增 env `HUNTER_SIM_EDGE_TRACE=N`（默认关；N>0 每 N tick 打一条 `edge_tick_trace`：`stale`/`ctl`/`tgt`/`apd`/`rb`（apply 前回读的上一 tick 残留控制）/`v_fwd`/`pose`/`near_scene`/`near_world`（整世界 5m 内 `type_id@距离`，含未登记/残留 Actor）），一轮运行即可定死「链路断流 / 场景内阻挡 / 第二控制源覆盖 / 倒车满舵」四类卡滞根因；**V3.12.6（世界切同步显式关闭物理子步进）**：`ExecutionPlane._configure_world()` 与 `SceneRunnerService._ensure_sync_mode()` 在写 `synchronous_mode=True` + `fixed_delta_seconds` 后追加 `settings.substepping = False`，清除服务器被外部诊断/配置遗留的 `substepping=True`（旧版会继承：同步 50Hz 下每 tick 实际推进约翻倍至 ~0.04 s 并改变接触解算，污染场景物理）；无契约变更、无配套跨仓库版本；**V3.12.7（真 SIL 卡滞修复：低通刹车残留尾巴归零）**：控制输出一阶低通（`alpha=0.35`）对刹车量的渐近衰减留下永不等于 0 的残留尾数（1e-13 级），而 CARLA 对任何 `brake > 0` 都压制油门→自车 `throttle≈0.84` 钉死、尾数逐 tick 衰减到浮点下溢（~200 tick）才弹射一次并再次触发超速刹车，形成周期性「钉死-弹射」；`BuiltinScenario` 两条 EMA 路径（真 SIL 边控 `_apply_edge_control` / 确定性控制 `_apply_ego_manual_speed`）新增 `_EGO_CTRL_BRAKE_SNAP_EPS = 1e-3`：低通刹车量低于 0.1% 直接置 `0.0`（清 EMA 状态），有效制动不变；并更正 V3.12.6 口径（`elapsed/tick=2×fixed_delta` 亦可由 `frame/tick=2` 引起，与 substepping 无关，已列为遗留）；**V3.12.8（低通刹车归零阈值上调 1e-3→3e-2）**：同一归零阈值由 `1e-3` 上调为 `3e-2`（须严格小于最小有效刹车首 tick `alpha×GAIN×DEADBAND = 0.35×0.8×0.15 = 0.042`），消除低速松刹车 0.48s 拖尾导致的「走一步停一下」（P 环均速 0.417→1.130 m/s、卡滞 tick 40.0%→1.1%，与无刹车参照齐平）；无新增环境变量、无契约变更；**同版真 SIL 异常分析报告全量修复**：版本展示改为单一事实源 `common/version.py::app_version()`（前端 `/viz`、探针、CLI 统一读 `pyproject.toml` → 显示 3.12.8）；上行信封 `sim_ts` 统一为场景时钟、CARLA 时间移入 `meta.carla_ts`（开放 `meta` 附加可选键），`edge_link` sim 滞后判据改双向 `abs(...)`；`EdgeLinkSettings` 默认 fps 下调（rgb 10→5 / depth 10→2 / lidar 10→5 / imu 50→30，ego_state 20 不变）；SIL 航点 20m×8→4m×16（总 64m，受 maxItems=32 约束）；新增 `sil_completion_snapshot()` 与 SIL 判据（`sil_lane_departure` 默认 2.0m / `sil_physical_stuck` / `sil_speed_stuck` / `sil_route_not_progressed` / `sil_waypoints_not_completed`），评估未通过时终态为 `failed`；`SceneRunnerService._check_world_frame_advance` 30s 限频 WARNING、`/viz` 增「仿真数据上行」与 RTF、启动期旧日志归档隔离、`sim_data` 发送失败 10s 节流与统计、资产降级升 WARNING；配套 HunterEdge V0.5.5 / HunterCore V1.30.5；V3.12.9 修复真 SIL「走一步停一步/行人过后胡乱行驶」（`sim_lag_confirm_s` 默认 1.0s 连续确认、边控速度反馈一阶低通与油门/刹车互斥、`sudden_cross` 动态触发距离与场景事件单次锁存，配套 HunterEdge V0.5.6 / HunterCore V1.30.6）；**V3.12.10** 真 SIL 现场复测修复：边控纵向速度环改 PI 伺服（`_EDGE_SPEED_KP=0.35` / `_EDGE_SPEED_KI=0.3` / `_EDGE_SPEED_I_MAX=0.85`，连续比例刹车替代整拍硬刹，抗饱和与零指令/换挡/stale 清积分，消除低阻 plant 下自激极限环造成的「持续加减速/走走停停」），SIL 航点改按时长自适应覆盖（`_sil_waypoint_plan`：目标路线 `max(64, duration×0.85)`、点数 clamp(ceil(route/8), 8, 32)、步长 clamp [2,10] m，218s 场景 24 点×7.72m 取代旧固定 16×4m=64m，修「行人穿过后一直停在原地」），配套 HunterEdge V0.5.8 / HunterCore V1.30.6；**V3.12.11** 仿真端日志复核：确认现场 CARLA `frame/tick` 全程恒为 2.00（物理推进 ≈2× 场景时钟，trace「位移速率/指令速度」中位 2.04），航点路线改乘节奏系数覆盖整段时长（`_SIL_WAYPOINT_PACE_FACTOR=2.0`，218s→32 点×13.63m≈436m，单步上限 10→16m），`sil_completion_snapshot()` 增 `cruise_speed_ms` 且评估「终航点必达」判据覆盖速度取 `min(desired_speed_ms, cruise_speed_ms)`（无该字段保持旧行为），配套 HunterEdge V0.5.8 / HunterCore V1.30.6（无需变更）；**V3.12.12** 真 SIL 现场复测横穿触发修复（配套 HunterEdge V0.5.9 / HunterCore V1.30.7）：脚本化横穿参与者复用场景预设触发语义——按参与者 `behavior_trigger` 或场景距离逼近类事件（如 `relative_distance longitudinal < 39`）命中后才从出生点起步，命中同一 tick 即按场景速度横穿/窜入（`sudden_cross` 保持 4.5m/s），修复预设事件未命中时横穿参与者提前起步、以及 `animal_crossing` 事件已触发仍按自车距离启发式等待直至贴车碰撞的问题；新增 `trigger_matches()` 共享判定，无场景事件触发条件时保持旧行为。**V3.12.13** 真 SIL 现场复测三项修复（配套 HunterEdge V0.5.9 / HunterCore V1.30.7，无契约变更）：① 评估终态竞态——`_on_state_change`/`_persist_progress` 遇 COMPLETED/FAILED 快照不再提前写 `succeeded`/`failed`，终态只由 `_complete_instance`/`_fail_instance` 在评估与产物后落库，`_complete_instance` 对旧竞态残留（succeeded 但缺 evaluation）补评估覆写，修复 `/viz`「无评估结果」；② 行人/动物窜入——`sudden_cross`/`occluded_dash`/`child_chase_ball`/`animal_crossing` 及动物参与者忽略场景事件远距离放行（如 `longitudinal < 39m`），只在自车动态接近阈值内以 4.5m/s 窜入并记录 `source=dynamic_proximity`，事件 `trigger_reached` 仍独立记录；③ `frame/tick` 自适应纠偏——`SceneRunnerService._check_world_frame_advance` 实测每 tick 帧推进均值后把 `world.fixed_delta_seconds` 调为 `0.02/frame_per_tick`（2×→0.01s），使物理时间与场景时钟 1:1 对齐，1× 恢复自动调回 0.02s，SIL 航点路线恢复 1× 规划（218s→28×7.79m≈218m）。
- **运行环境**：Python 3.12 · CARLA 0.9.16 · Kafka 3.6 ·（可选）ROS2 Humble

---

## 1. 架构

两个进程，职责互斥：

```
huntersim carla-manager  :8090   唯一业务入口（内网、无鉴权）
├── 控制面   platform_adapter/    创建/下发/暂停/恢复/停止/进度/结果 + 画面回传
├── VIL Bridge  vil_mapper/       收帧 → 10Hz 栅格降采样 → 时间对齐插值 → 位姿/速度/舵角/灯光 → 感知叠加
├── Scene Manager  scene_runner/ + engine/ + traffic_sim/   地图/参与者/天气/脚本/事件
├── Sensor Emulator  sensor_sim/  三型传感器挂载 → FrameHub + mcap 录制 → ROS2（可选）
└── Monitor & Recorder            MJPEG/截图 + 产物 + Prometheus 指标

huntersim probes  :8080          只读探针面（/health + /metrics）

huntersim up                     一键启动（V3.1.0：预检 → 两进程 → 打开可视化客户端；V3.5.4：子进程崩溃自愈）
├── --demo                       就绪后自动建一个 SIL 冒烟场景（V3.1.1，无平台下发也能看到画面）
├── --no-restart                 关闭异常退出自动重启（V3.5.4，留给外部监控/编排器接管）
└── 可视化客户端  visualization/  /viz 单页应用：画面(MJPEG) / 传感器(ROS) / 参与者 / 事件 / 日志（只读）
```

**数据面契约不变**：

| 方向 | Topic | 内容 |
|------|-------|------|
| 消费 | `carla.{sim_id}.vil_state` | 平台转发的实车状态（位姿/速度/底盘/感知/期望控制） |
| 发布 | `carla.{sim_id}.sensor_data` | 6 类 type：`sim_status` / `sim_telemetry` / `sim_event` / `sim_metrics` / `sensor_file` / `artifact` |
| 发布 | `carla.{sim_id}.vil_constraint` | V3.11.0 下行虚拟约束（`speed_limit`/`danger_zone`，latest-wins，带 `sim_ts/step_id/calib_version/ttl_ms`；`VIL_CONSTRAINT_ENABLED` 默认 false，只发约束不发指令） |
| 死信 | `carla.{sim_id}.sensor_data.dlq` | 反序列化失败与坏消息 |

> V3.12.0（对齐 HunterCore V1.30.0 契约 1.1.0）：`sim_metrics` payload 增可选 `verdict`（`PASSED`/`FAILED`/`INVALID`）、`invalid_reasons`（九词受控词表）与 `data_quality`（qualitySummary 结构）；传感器数据信封增可选顶层 `quality`（同结构，非 None 才写）；`sim_status` payload 增可选 `verdict`/`invalid_reasons`（None 时不写键，schema 不接受 null）。旧字段一个不少，未接入质量数据（非 SIL / 旧车端）时与 1.0.0 报文一致。V3.12.1 起：INVALID 时 `grade` 写 `null`（`eval.json` / `evaluation_report` / `sim_metrics` 同源），传感器信封 `seq` 按流独立递增；`qualitySummary` 新增可选 `edge_side` 承载车端回传质量（对齐 HunterCore V1.30.1 / HunterEdge V0.5.1）。V3.12.2 起契约与信封字段不变：帧屏障改非阻塞 + 容忍窗口（新增配置 `EDGE_LINK_FRAME_BARRIER_SLACK_STEPS=10`），`/viz` 评估结论展示 `verdict`/`invalid_reasons`（`INVALID` 显式标注不计等级/通过率），场景 `elapsed` 改仿真时钟驱动。V3.12.3 起契约与信封字段不变：上行限频按采集时刻 `sim_ts`（双轴隔离）、采集端早筛（`frame_fps_map`/`edge_link_fps` 双 hook，无新增环境变量）、Lidar `sensor_tick=1/rotation_frequency_hz`、`overview` 编码忙/积压整帧跳过、`_feed_edge_link` 超龄超 5 步不上行、场景状态机 elapsed 注入仿真时钟。V3.12.4 起契约增可选 boot 帧 `meta.waypoints`（HunterCore V1.30.4：≤32 项 `{x,y,z,yaw}`，CARLA 原始系，车端翻到 ROS 系写活动航点文件；缺省或校验不通过时车端回退静态 `sil_waypoints_<map>.yaml`），其余信封/键集不变。V3.12.5 起契约与信封字段不变：仅新增诊断日志（`EdgeLink 控制断流/控制恢复` 跃迁日志与 `HUNTER_SIM_EDGE_TRACE` 门控的 `edge_tick_trace`，默认关）。V3.12.6 起契约与信封字段不变：世界切同步两处（`ExecutionPlane._configure_world()` / `SceneRunnerService._ensure_sync_mode()`）显式 `settings.substepping = False`，不再继承服务器残留物理子步进。V3.12.7 起契约与信封字段不变：控制输出低通刹车量低于 `1e-3` 时精确置 `0.0`（修真 SIL「钉死-弹射」卡滞）；V3.12.6 两处切同步 `substepping=False` 保留，但 `elapsed/tick=0.04` 经复核也可由 `frame/tick=2` 引起。V3.12.8 起契约与信封字段不变：同一归零阈值由 `1e-3` 上调为 `3e-2`（严格小于最小有效刹车首 tick `alpha×GAIN×DEADBAND = 0.042`）。同版真 SIL 全量修复仍保持契约不变：`meta` 增附加可选键 `carla_ts`（CARLA 绝对时间，`sim_ts` 为场景时钟），`meta` 未设 `additionalProperties: false` 故不影响校验；默认上行 fps 调整为 rgb 5 / depth 2 / lidar 5 / imu 30 / ego_state 20（可由 `EDGE_LINK_*_FPS` 覆盖）。V3.12.9 起契约与信封字段不变：`edge_link` sim 滞后改连续确认（`sim_lag_confirm_s` 默认 1.0s 墙钟，超限需连续持续该秒数才判 stale，0=旧即时判，修车端控制帧 `sim_ts` 短时回落被首判即强刹的「走一步停一步」，现场一轮 148 次 `active->sim_lag`）；真 SIL 边控速度反馈加一阶低通（`_EDGE_SPEED_FEEDBACK_ALPHA=0.4`）且油门/刹车互斥（去双通道残留）；`sudden_cross` 触发距离按自车车速×横穿时长动态 `max(4.0, min(20.0, ego_speed*cross_time*0.8+1.0))`；`EventDetector` 场景事件单次锁存（同 `event_id` 条件满足只触发一次，`reset()` 重武装）。V3.12.10 起契约与信封字段不变：真 SIL 边控纵向映射由「纯 P + 死区 + 整拍硬刹」改 PI 伺服（连续比例刹车、积分上下限与抗饱和），SIL 航点点数/步长随场景时长自适应（仍受 `meta.waypoints` `maxItems=32` 约束）。

**画面出口**：`GET /api/v1/instances/{id}/stream.mjpg`（MJPEG，V3.5.5 起默认 20fps，受 `ADAPTER_STREAM_FPS` 与 `overview_camera.fps` 取小者约束）与 `/screenshot`（单帧 JPEG）；可视化客户端 `http://127.0.0.1:8090/viz` 直接复用这两个出口，不新增第二套业务面。画面降级（名额已满 / 首帧超时）后不再永久停在单帧轮询，会按计划回探并自动切回图像流。

**CARLA 访问线程模型（V3.6.0/V3.6.1）**：LibCarla 的 Python `Client / World / Actor` **不是线程安全的**，两个线程并发操作同一连接会直接把进程带进无 traceback 的原生退出（`0xC0000409` / `0xC00000FD` / `0xC0000005`）。因此本版本把访问收敛为**单线程信箱**（`engine/carla_mailbox.py`）：按端点 `host:rpc_port` 归一一个 **owner 线程**（即场景 tick 线程），owner 内联执行、其他线程入队由 owner **每 tick `drain()` 串行代执行**、等不到结果才降级读缓存，装配类长事务（`load_map` / `spawn` / 收尾）不允许排队而直接失败重试。V3.6.1 补丁修复：场景 cleanup 后在 `relinquish()` 前等待 LibCarla 内部传感器回调排空（避免 5s 后必现的 `0xC0000409`）并修正 `follow_condition_unmet` 偏移日志中的占位原点误读。V3.6.2 补丁修复另一类与并发无关的原生崩溃：行人/动物横穿场景把平台下发的任意坐标喂给 `controller.ai.walker.go_to_location`，off-mesh 时触发 RecastNavigation 深层递归→`0xC00000FD` 栈溢出；本版默认改走脚本化横穿（`set_transform` 逐帧推进、不碰原生导航），原生 AI 控制器改由 `SCENE_WALKER_AI_CONTROLLER=1` 显式开启。详见 [`release.md`](release.md) 的 V3.6.0 / V3.6.1 / V3.6.2 章节。

---

## 2. 模块职责

| 模块 | 职责 |
|------|------|
| `platform_adapter/` | 控制平面骨架：10 个实例端点 + `/health` + `/metrics`、单世界串行队列、SQLite 实例注册表（重启恢复/幂等）、看门狗、VIL / 真 SIL（EdgeLink）运行时装配、评估与产物回传、mcap 录制与上传；`sim_node` 负责 node 模式注册/心跳（IP 漂移自愈） |
| `vil_mapper/` | 遥测环形缓冲、`FrameAligner`（10Hz 栅格 + 最短弧插值/外推）、位姿外推、坐标标定、灯光与转向写入、感知叠加、Kafka 消费自愈与 DLQ |
| `scene_runner/` | 场景契约与校验、状态机、事件检测、内置场景（含传感器挂载）、ScenarioRunner 适配 |
| `sensor_sim/` | 传感型号剖面（`profiles.py`）、蓝图工厂、安装位、数据转换、`FrameHub` 帧汇聚、`McapRecorder` 录制、ROS2 桥接（可选） |
| `traffic_sim/` | 交通流、Actor 行为、行为树、行人、触发条件 |
| `engine/` | CARLA 原子能力：地图/天气/自车/蓝图/坐标/OpenDRIVE/控制器/服务端配置/本地进程自愈；`carla_mailbox` 提供每端点唯一 owner 线程的单线程信箱（V3.6.0） |
| `execution/` | 引擎端点库存与独占租约（`engine_pool`）、装配与释放（`plane`）、地图亲和选端、泄漏与僵尸租约回收 |
| `cloud/` | `SimDataProducer`（有界队列 + DLQ）、`sim_data_mapper`、`vil_state_parser`、`BagUploader`；`edge_link` 真 SIL 边缘链路运行时（V3.9.0：Kafka 传感器上行 / 控制下行 / 会话信令 / 看门狗） |
| `eval_service/` | 轨迹/舒适/安全/覆盖率四维评估与 S/A/B/C/D 评级 |
| `probes/` | 只读探针应用：`/health` 聚合管理面快照，`/metrics` 只导出本进程注册表 |
| `visualization/` | 只读可视化客户端：`/viz` 页面 + `/viz/api/*`（状态/事件/传感器/参与者/日志 SSE）、`logbus` 日志旁路、`launcher` 一键启动编排；V3.9.0 增「SIL 链路」三方互联卡片（**未新增端点**，走既有 status 追加段） |
| `common/` | pydantic 配置模型、异常体系、日志、Prometheus 指标 |
| `cli/` | `huntersim carla-manager` / `probes` / `up` / `doctor` / `version` |

---

## 3. 目录结构

```
HunterSim/
├── src/hunter_sim/
│   ├── platform_adapter/   # 控制面：app / service / executor / vil / store / mapper / models / config / sim_node
│   ├── vil_mapper/         # VIL：frame_aligner / vil_sync_service / vil_data_consumer / telemetry_buffer / pose_extrapolator / calibration_manager / state_visualizer / perception_overlay
│   ├── scene_runner/       # 场景：scene_config / validator / state_manager / event_detector / builtin_scenario
│   ├── sensor_sim/         # 传感器：profiles / sensor_factory / sensor_mount / data_converters / frame_hub / mcap_recorder / carla_ros_bridge
│   ├── traffic_sim/        # 交通流、行为树、行人、触发条件
│   ├── engine/             # CARLA 原子能力 + 环境检查 + 进程自愈 supervisor
│   ├── execution/          # engine_pool（租约/亲和）+ plane（装配/释放/快照）
│   ├── cloud/              # sim_data_producer / sim_data_mapper / vil_state_parser / bag_uploader / connector
│   ├── eval_service/       # 评估引擎与报告
│   ├── probes/             # 只读探针面
│   ├── visualization/      # 可视化客户端：logbus / sensor_view / routes / launcher + assets(index.html/app.js/style.css)
│   ├── cli/                # 运维 CLI
│   └── common/             # 配置 / 异常 / 日志 / 指标
├── configs/                # weather_profiles / sensor_configs / scene_templates / traffic_config
├── docker/                 # Dockerfile / Dockerfile.carla / compose（主 + Windows）/ prometheus / alerts / grafana
├── k8s/                    # 单 Pod 双容器（sim-service + probes）+ CARLA GPU Pod + PVC
├── tests/                  # 单元 + 集成（覆盖率门禁 ≥80%）
├── docs/                   # 单机部署指南
├── Makefile                # doctor / up-local / manager / probes / test / coverage / typecheck / lint / image / up
├── pyproject.toml          # 依赖与工具配置（pytest / mypy / coverage / console script）
└── .env.example            # 全部环境变量与默认值（逐项中文注释）
```

---

## 4. 快速开始

### 4.1 安装

```bash
python -m venv .venv
.venv\Scripts\activate                        # Windows（Linux: source .venv/bin/activate）
pip install -e ".[dev]"
pip install carla==0.9.16                     # 不在 pyproject 依赖内，需与 server 严格同版本
```

### 4.2 预检

```bash
huntersim doctor                              # 配置/端口/磁盘/GPU/CARLA/实例库/录制目录/mcap/Kafka
huntersim doctor --json --strict               # 脚本消费 / 上线门禁（warn 提为 fail）
huntersim scene-check --input tests/fixtures/scenes/semantics_sample_v1_26.json \
  --json-out build/mapping_report.json         # 离线校验平台 scene_config 语义映射（不连 CARLA）
huntersim scene-check --input <平台样本>.json --strict   # unresolved_param / condition_unknown 即非零退出
```

未装 CARLA SDK 时服务仍可启动，但下发场景返回 `503`；未装 `mcap` 时录制降级为 no-op。

### 4.3 启动

```bash
copy .env.example .env                        # Windows（Linux: cp）
# V3.2.2 起为极简模板：接入开关代码默认已开、无凭据静默跳过，本机拷完模板可不改直接 up
# （源码直跑先改 CARLA_HOST=127.0.0.1；接入平台时再补 node_id/服务令牌/平台地址/ADAPTER_HOST，详见 §5）

huntersim up                                  # 一键：预检 → 控制面 :8090 → 探针面 :8080 → 打开 /viz
huntersim up --no-browser                     # 不起浏览器，只打印可视化地址
huntersim up --skip-doctor --no-probes        # 跳过预检 / 不拉探针面
huntersim up --no-restart                     # 子进程异常退出即退出 up，不自动重启（V3.5.4）
```

> **仿真端常驻（V3.5.4）**：`up` 默认会在子进程异常退出时按 3/5/10/30s 退避自动重启（上限 4 次），
> 其余服务不受牵连，重启后继续等待平台下发场景；场景正常跑完不会导致 `up` 退出。

需要分进程排障时仍可手工起：

```bash
huntersim carla-manager                       # 控制面 :8090（唯一业务入口）
huntersim probes                              # 只读探针面 :8080（另开终端）
```

交互式文档：<http://127.0.0.1:8090/docs>；可视化客户端：<http://127.0.0.1:8090/viz>。

> **8090 无鉴权**，只允许内网/本机访问，禁止加 Ingress/NodePort 或映射公网。CARLA 的 2000–2002 同理。

### 4.4 最小闭环

```bash
BASE=http://127.0.0.1:8090

# 1) 创建实例（立即返回，世界在后台加载）
curl -X POST $BASE/api/v1/instances -H "Content-Type: application/json" -d '{
  "scene_id": "smoke-001",
  "sim_id": "sim-local-001",
  "mode": "sil",
  "scene_config": {
    "map": {"map_id": "Town03", "spawn_point": {"x": 0, "y": 0, "z": 0.3, "yaw": 0}},
    "ego_vehicle": {"model": "hunter_se"},
    "duration": 30
  }
}'

> **Windows 下带中文 `scene_name` 请看这里**：`cmd` / PowerShell 默认按控制台代码页（GBK）把 `-d` 的字符串交给 `curl`，非 ASCII 字符会在提交端就变成 `?`，落库后页面显示 `?????`（服务端不丢字，无法还原）。
> 三种安全写法：① 直接用 `huntersim up --demo`（内部已显式 UTF-8）；② 把请求体存为 **UTF-8 文件**后 `curl.exe --data-binary @body.json`；③ PowerShell 先 `[Console]::OutputEncoding = [Text.Encoding]::UTF8`，再 `Invoke-RestMethod -ContentType 'application/json; charset=utf-8'`。

# 2) 轮询（pending → running → succeeded/failed/canceled）
curl $BASE/api/v1/instances/<ID>

# 3) 结果（非终态也返回 200 + 当前状态）
curl $BASE/api/v1/instances/<ID>/result

# 4) 实时画面
curl -o frame.jpg $BASE/api/v1/instances/<ID>/screenshot
# 浏览器：<img src="http://127.0.0.1:8090/api/v1/instances/<ID>/stream.mjpg">
# 可视化看板：http://127.0.0.1:8090/viz （画面 + 传感器 + 参与者 + 事件 + 日志）
```

### 4.5 容器化

```bash
copy .env.example .env
docker compose -f docker/docker-compose.yml up -d --build
# 服务：kafka · sim-service(:8090) · probes(:8080) · prometheus(:9090) · alertmanager(:9093) · grafana(:3000)
# Linux + NVIDIA Container Toolkit 可加 --profile carla 起容器内 CARLA 引擎
```

Windows 单机（CARLA 也在 Docker 里）：`docker compose -f docker/docker-compose.windows.yml up -d`（`carla-server` + `sim-service` + `kafka`）。

Kubernetes：`kubectl apply -f k8s/`（单 Pod 双容器，`replicas: 1`，引擎自愈由 carla-engine Pod liveness 承担）。

### 4.6 作为「仿真节点」接入平台（node 模式）

平台 `SIM_DISPATCH_MODE=node` 时，场景库下发不再依赖固定 IP：仿真机注册后，平台从
入站请求头自学习本机地址，再按该地址直推本机 CARLA 管理 API（`:8090`）。IP 漂移由下一次
心跳自愈，平台侧无需改配置。完整契约与排障见 HunterCore
[`docs/HunterSim接入清单.md`](../HunterCore/docs/HunterSim接入清单.md)。

```bash
# 平台管理员：签发节点服务令牌（同一 node_id 必须固定同一 client_id；建议同值）
curl -sS -X POST http://<平台地址>/api/v1/user/service-token \
  -H 'Content-Type: application/json' -H "Authorization: Bearer <管理员 JWT>" \
  -d '{"client_id":"sim-node-01"}'
# → data.access_token 填入 HUNTER_CORE_SIM_NODE_SERVICE_TOKEN
```

```dotenv
# 仿真机 .env（启用后控制面启动即注册，之后每 20s 心跳）
HUNTER_CORE_SIM_NODE_ENABLED=true
HUNTER_CORE_SIM_NODE_ID=sim-node-01
HUNTER_CORE_SIM_NODE_SERVICE_TOKEN=<服务令牌>
HUNTER_CORE_SIM_NODE_BASE_URL=http://<平台 web-portal>   # 空则复用 HUNTER_CORE_GATEWAY_URL
HUNTER_CORE_SIM_NODE_CAPACITY=1
HUNTER_CORE_SIM_NODE_MAPS=Town01,Town03                  # 留空 = 不做地图过滤
ADAPTER_HOST=0.0.0.0                                     # 必须允许平台回访 :8090
```

要点：

- **默认已开、无凭据静默跳过**（V3.2.2）：`HUNTER_CORE_SIM_NODE_ENABLED` 代码默认已翻转为 `true`，`.env.example` 不再预置开关。未配 `HUNTER_CORE_SIM_NODE_ID` / `_SERVICE_TOKEN` 与平台地址时不发起注册/心跳，`huntersim doctor` 记 **warn**（不拦住 `huntersim up`）；接入平台时补齐这几项即可，彻底关闭可显式置 `false`。
- **地址只能由平台自学习**：注册体只声明 `manager_port`/`protocol`/`maps`/`capacity`；
  在请求体里塞 IP 会被平台 422 拒绝（设计如此）。
- 节点走 **web-portal 80/443**，不要直连网关 `8080`：直连时平台学到的是网关容器地址，
  会登记出「在线但永远打不通」的节点（`huntersim doctor` 会针对 8080 给出 warn）。
- 平台主机需能入向访问本机 `:8090`（Windows 防火墙放行平台地址），WiFi 不得启用 AP 隔离。
- 平台日志应出现 `sim_node_dispatch_target` 且 `base_url` 指向本机；本机 `/health` 的
  `sim_node` 段可看到 `endpoint_ip`/`endpoint_source`/租约与最近一次错误。
- 失败语义：`3001`（未注册/租约过期）由客户端自动回到注册分支；`401/403` 需检查服务令牌
  是否过期/被撤销、角色是否在平台 `SIM_NODE_ROLES` 内。

---

## 5. 配置

优先级：**环境变量 > `.env` > 默认值**。全部由 `common/models.py` 的 pydantic `BaseSettings` 聚合；完整清单见 [`.env.example`](.env.example)。

| 前缀 | 组 | 关键项（默认值） |
|------|------|------------------|
| `HUNTER_SIM_` | 全局 | `env`(dev) · `log_level`(INFO) · `log_json`(false) · `log_file`(空) · `log_max_bytes` · `log_backup_count` |
| `CARLA_` | CARLA 连接 | `host` · `rpc_port`(2000) · `stream_port`(2001) · `fixed_delta_seconds`(0.02 = 50Hz) · `timeout_seconds`(10) · `supervisor_*`（本地进程自愈，仅托管回环端点） |
| `KAFKA_` | 数据总线 | `bootstrap_servers` · `telemetry_topic`(`carla.{sim_id}.vil_state`) · `sim_id` · `legacy_telemetry_topic` · `enable_self_heal`(true) · `rebuild_after_errors`(10) · `dlq_topic` · `security_protocol`(PLAINTEXT) · `sasl_mechanism`(SCRAM-SHA-512) · `username`/`password` · `ca_cert_path`/`client_cert_path`/`client_key_path`（V3.1.2 消费侧 SASL/TLS） |
| `VIL_` | 虚实映射 | `target_hz`(10.0) · `extrapolation_ms`(150) · `max_data_latency_ms`(500) · `warning_latency_ms`(50) · `buffer_max_frames`(10) · `ordering_guard_enabled`(true) · `telemetry_frequency_hz`(10.0) · `auto_buffer_depth`(true) · `overlay_enabled`(true) · `lights_enabled`(true) · `clock_offset_auto`(false) · `constraint_enabled`(**false**，V3.11.0 下行虚拟约束开关) · `constraint_hz`(10.0) · `constraint_ttl_ms`(1000) |
| `RESOURCE_` | 生命周期 | `instance_max_lifetime_seconds`(7200) · `health_check_interval_seconds`(10) |
| `EXECUTION_` | 执行面 | `engine_endpoints`(空=单引擎) · `max_engines`(8) · `max_workers`(0=与端点数一致，V3.11.0 worker 池并行) · `restore_scene_on_assemble`(true) · `lease_heartbeat_enabled`(true) · `lease_ttl_seconds`(120) |
| `ADAPTER_` | 控制面 | `host`(127.0.0.1) · `port`(8090) · `db_path` · `artifacts_dir` · `artifact_bucket` · `artifact_retention_hours`(72) · `recordings_dir` · `recording_retention_hours`(24) · `record_enabled`(true) · `record_min_free_gb`(0.5) · `upload_on_failure`(false) · `stream_fps`(20.0，V3.5.5 由 10.0 上调；主视区实际帧率取它与 `overview_camera.fps` 的较小值) · `stream_max_width`(640，V3.4.3 起仅约束 `rgb` 数据流，`overview` 主视区固定原生分辨率不降采样) · `stream_max_clients`(8；V3.5.5 起为**租约**，闲置 >30 s 的连接在下一次申请时自动回收) · `screenshot_quality`(75；`overview` 编码质量不低于它，默认档 85，V3.5.5 自适应 85→78→72) · `watchdog_factor`(3.0) · `watchdog_grace_seconds`(120) · `progress_interval_seconds`(0.5) · `default_duration_seconds`(60) · `max_scene_seconds`(7200) · `busy_timeout_seconds`(5.0) |
| `PROBE_` | 探针面 | `host`(127.0.0.1) · `port`(8080) · `adapter_url`(`http://127.0.0.1:8090`) |
| `VIZ_` | 可视化客户端 | `enabled`(true) · `auto_open_browser`(true) · `log_buffer_size`(2000) · `log_history_limit`(500) · `event_limit`(200) · `lidar_max_points`(4000) · `depth_max_width`(480) |
| `HUNTER_CORE_` | 云端接入 | `enabled`(**true**，V3.2.2 翻转) · `kafka_bootstrap` · SASL 凭据 · `sensor_data_topic_template` · `sensor_data_dlq_template` · `gateway_url` · `jwt_token` · `rosbag_bucket` · `upload_queue_max_size`(32) · `upload_max_retries`(2) · `upload_retry_backoff_s`(1.0) |
| `HUNTER_CORE_SIM_NODE_` | 仿真节点 | `enabled`(**true**，V3.2.2 翻转；无凭据静默跳过) · `node_id` · `service_token` · `base_url`(空=复用 gateway_url) · `result_enabled`(**true**，V2.0 节点级回传) · `heartbeat_interval_seconds`(20，≤30) · `request_timeout_seconds`(5) · `capacity`(1) · `maps`(空=不过滤) · `carla_version` · `protocol`(http) · `manager_port`(空=ADAPTER_PORT) · `labels` · `runtime_hint` |
| `ADAPTER_SSL_` | 下发 mTLS | `certfile`/`keyfile`（成对则 carla-manager 启用 TLS） · `ca_certfile`（信任平台 CA 校验回访证书） · `client_auth_required`(false，置 true 强制双向 TLS) · `allowed_client_cn`（仅展示提示）（V3.2.2） |
| `EDGE_LINK_` | 真 SIL 边缘链路（V3.9.0） | `enabled`(**false**，置 true 进入 SIL_EDGE) · `sensor_topic_template`(`carla.{sim_id}.edge_sensor`) · `control_topic_template`(`carla.{sim_id}.edge_control`) · `control_group_id`(`carla-edge-control`，**V3.10.5 起固定已授权组**；仅显式 `{sim_id}` 模板才按实例渲染；topic 权限 ≠ group 权限) · `rgb_fps`(5.0)/`depth_fps`(2.0)/`lidar_fps`(5.0) · `imu_fps`(30.0) · `ego_state_fps`(20.0)（V3.12.8 默认档下调：rgb 10→5 / depth 10→2 / lidar 10→5 / imu 50→30） · `watchdog_ms`(500，范围 50~5000) · `sim_lag_timeout_ms`(1000，sim-time 滞后看门狗) · `sim_lag_confirm_s`(1.0，**V3.12.9** 连续持续该墙钟秒数超限才判 stale，`0`=旧即时判；范围 0~10) · `max_payload_bytes`(4194304) · `max_record_bytes`(1048576，须 ≤ broker `message.max.bytes`) · `first_control_timeout_s`(30.0) · `frame_barrier`(**false**，V3.12.0 帧屏障开关) · `frame_barrier_slack_steps`(10，**V3.12.2** 帧屏障容忍窗口步数，0=严格模式；非阻塞判定)；V3.12.1 起 `seq` 按流独立递增、暂停恢复宽限（常量内置）；V3.12.2 起帧屏障不再阻塞 50Hz tick。V3.12.3 起上行限频按采集时刻 `sim_ts`、`ego_state` 限频丢弃计入 `限流丢弃`、producer `max_block_ms=250`（无新增变量）。**连接参数复用 `KAFKA_` 组**（SASL_SSL/SCRAM/证书），本组不重复配置；可被场景 `extra_params.edge_link` 逐实例覆盖。**建图轮减载**：`ADAPTER_RECORD_ENABLED=false` + `EDGE_LINK_DEPTH_FPS=1` + `EDGE_LINK_MAX_RECORD_BYTES=8388608`，改完必须 `huntersim down && huntersim up` |

> V3.0.0 起已移除 `API_*` / `STATE_*` / `PLATFORM_*` / `GUI_*` 前缀。V3.11.0 起 `EXECUTION_ENGINE_ENDPOINTS` 多端点恢复为受支持形态：**端点之间 worker 池并行**（`EXECUTION_MAX_WORKERS` 默认=端点数），单端点内仍单世界串行（单 owner 信箱语义不变）；端点库存留空即单引擎，行为与旧版一致。

> 上表括号里是**代码字段默认值**（V3.2.2 起两个接入开关默认已翻转为 `true`）；`.env.example` 已收敛为极简模板、不再逐条预置。未配服务令牌/`node_id`/Kafka 凭据时，`huntersim doctor` 对 `sim_node` 只记 **warn**（不再 `fail`），遥测/上传/注册心跳/节点级回传静默降级为 no-op，本机**拷完模板一行不改就能直接 `huntersim up`**。接入平台时才需补：`CARLA_HOST=127.0.0.1`（源码直跑）、`HUNTER_CORE_SIM_NODE_ID`/`_SERVICE_TOKEN`、平台地址（`HUNTER_CORE_SIM_NODE_BASE_URL` 或 `HUNTER_CORE_GATEWAY_URL`）、node 模式的 `ADAPTER_HOST=0.0.0.0`。纯本机联调想让 `doctor` 完全干净：显式把两个开关置 `false`（转 `skip`）。

---

## 6. 传感器剖面

实车型号参数固化在 [`src/hunter_sim/sensor_sim/profiles.py`](src/hunter_sim/sensor_sim/profiles.py)，与 [`configs/sensor_configs.json`](configs/sensor_configs.json) 双向对应（单测 `test_sensor_profiles.py` 逐字段断言一致）。

| 剖面 | 覆盖传感器 | 关键参数 |
|------|------------|----------|
| `helios_16p` | RS-Helios-16P LiDAR | 16 线 / 150 m / 10 Hz / 垂直 FOV ±15° / 噪声 σ=0.02 m / 131072 pts·s⁻¹ |
| `d435` | Intel D435 RGB + Depth | RGB 1280×720 / HFOV 69° / 30 fps；Depth 1280×720 / HFOV 87° / 0.2–10 m |
| `ch10x` | CH10X IMU | 100 Hz / accel σ=0.01 m/s² / gyro σ=0.001 rad/s |
| `hunter_se_full`（默认） | 上述三件套全挂 | 另含 collision / lane_invasion / obstacle 事件传感器 |

场景按剖面挂载：

```json
{
  "sensors": [
    {"profile": "hunter_se_full", "enabled": true, "ros_enabled": false, "record": true}
  ]
}
```

`ros_enabled=true` 时额外投递 ROS2 话题（需 `rclpy`，缺失自动降级为不出 ROS；桥接器装配后会调用 `initialize()` 建立发布者）；`record=true` 时写入 `ADAPTER_RECORDINGS_DIR` 下的 `.mcap`。录制还受 `ADAPTER_RECORD_ENABLED`（总开关）与 `ADAPTER_RECORD_MIN_FREE_GB`（磁盘余量闸门）约束，运行期每 5s 复查、跌破阈值主动停录；`rgb`/`depth`/`lidar`/`imu` 四路均进入 `FrameHub`（`depth` 为 `32FC1` 米制字节）。

传感器回调只做内存拷贝并入有界队列（上限 32 帧），编码/落盘/ROS 发布由 `hunter-sensor-encoder` 线程串行执行，避免把 CARLA `world.tick()` 线程拖出 50 Hz 预算；队满时丢帧并计入 `huntersim_sensor_frames_dropped_total{stream}`。环视主视区（`overview`）走独立的 `hunter-overview-encoder` 线程与小容量队列（仅保留最新帧），不与数据传感器争用编码队列，数据侧高负载时画面仍保持最新。V3.4.3 起 `overview` 固定按相机原生分辨率（默认 1920×1080）编码、不套用 `ADAPTER_STREAM_MAX_WIDTH`，启动日志会打印 `Overview camera attached: ... size=1920x1080 (native encode, jpeg 85→78→72 adaptive, no downscale)`；`ADAPTER_STREAM_MAX_WIDTH` 只影响 `rgb` 数据流。V3.4.4 起环视编码走 `encode_bgra_jpeg()` 零拷贝快路径（直接从 CARLA 的 BGRA 缓冲区编码，省掉 numpy 侧两次整帧拷贝），单帧编码超 120 ms 时限频告警 `Overview encode slow: ... ms/frame`。V3.5.5 起该告警不再只是信息：编码线程逐帧计时，**连续 8 帧超预算**则沿 85→78→72 逐档降质（只降质量不降分辨率，日志 `Overview encode adapted: jpeg quality 85→78`），**连续 150 帧宽裕**则升回一档；触底仍超预算则限频提示改 `configs/sensor_configs.json` 的 `overview_camera` 分辨率/帧率（需重建传感器，不自动做），当前档随帧 meta 下发并在面板显示为 `q85`/`q78`。同一版本的深度预览不再抢编码核：先按 `VIZ_DEPTH_MAX_WIDTH`（默认 480）跨步抽样再参与逐像素运算（1280×720 → 240×427，运算量约 1/9），并发闸非阻塞使编码不排队（已有在算则复用上一帧），同一帧重复请求零重算。mcap 写入连续失败 10 次即熔断（`RecordStats.write_errors` 上报），已写入部分仍会 `finish()` 落盘。

---

## 7. 监控

控制面 `:8090/metrics` 与探针面 `:8080/metrics` 各自导出标准 Prometheus 文本格式；探针 `/health` 通过 `PROBE_ADAPTER_URL` 向控制面聚合 `carla_connected` / `active_instance` / `vil_state` / `sensor` / `cloud`，上游不可达时返回 **200 + `status=degraded`**（避免容器 liveness 反复杀进程）。

V3.0.0 新增指标：

| 指标 | 类型 | 说明 |
|------|------|------|
| `huntersim_vil_frames_downsampled_total{mode}` | Counter | 栅格推进计数（`interpolated`/`extrapolated`/`nearest`），总和应稳定 10/s |
| `huntersim_vil_align_skew_ms` | Histogram | 栅格对齐误差，P95 < 60 ms 视为健康 |
| `huntersim_sensor_frames_total{stream}` | Counter | 传感器帧计数（`rgb`/`depth`/`lidar`/`imu`） |
| `huntersim_sensor_frames_dropped_total{stream}` | Counter | 编码队列满导致的丢帧计数（持续增长 → 磁盘/CPU 跟不上采集） |
| `huntersim_sensor_record_bytes_total` | Counter | mcap 累计写入字节（磁盘容量告警依据） |
| `huntersim_recording_events_total{event}` | Counter | 录制生命周期事件（`started`/`skipped_disabled`/`skipped_low_disk`/`stopped_low_disk`） |
| `huntersim_cloud_upload_total{result}` | Counter | bag/mcap 上传终态（自动重试耗尽才计 `failed`） |
| `huntersim_stream_clients` | Gauge | MJPEG 在线客户端数 |
| `huntersim_probe_upstream_reachable` | Gauge | 探针到控制面的可达性 |

**502 / 503 口径（V3.5.6）**：`/viz` 反向代理在控制面重启或连接被中断时返回 **503 + `Retry-After: 2`**（`detail=control plane unavailable (restarting)`，即「上游暂时不在」，调用方据此退避重试）；`502`（`detail=upstream error`）现在只可能来自代理最后兜底分支捕获的真未知异常（旧版同场景会直接冒 500），读超时仍为 `504`（`upstream timeout`）。代理另带 2 s 熔断窗口，窗口内快速失败不再逐个撞已断开的端口（日志只留 1 条 WARNING + 1 条关窗汇总 INFO）。按 `502` 关键字匹配的平台侧告警规则需改为 `50[234]` 或直接改用 `/health`。

V3.6.0 新增指标（CARLA 单线程信箱）：

| 指标 | 类型 | 说明 |
|------|------|------|
| `huntersim_carla_mailbox_tasks_total{engine,op,result}` | Counter | 信箱任务终态：`ok`（owner 内联或排队后执行成功）/ `queued`（已入队等待）/ `timeout`（等不到结果降级）/ `dropped`（owner 已退出被丢弃）。`timeout` 持续增长说明 tick 线程长时间不消费信箱 |
| `huntersim_carla_offowner_rpc_total{engine,op}` | Counter | **非 owner 线程直读 CARLA 的违规计数，长期为 `0` 是本版正确性断言**。非 0 即说明还有一条路径没收敛进信箱（正是原生崩溃的前置条件），排查入口 `CARLA RPC off owner thread` 日志行 |

排查开关：`CARLA_MAILBOX_STRICT=1`（违规直接抛 `CarlaThreadViolation` 而不降级，适用于测试/回归环境）、`HUNTER_SIM_LOG_ACCESS_POLLING=1`（恢复 `/viz` 轮询访问日志逐条输出）。

**真 SIL 链路观测（V3.9.0）**：`edge_link` **未新增 Prometheus 指标**，链路健康走 `/viz` 的「SIL 链路」卡片与 `sim_status`/`sim_telemetry` 的 `edge_link` 段（平台契约用**精简 11 键** `summary()`，完整 28 键 `stats` 只在 viz 只读端点，**不进 10Hz 上行报文**）。未装配时：`sim_status.edge_link` 为 `null`，`sim_telemetry` **不写入该键**。

卡片判读口径：`control_hz>0` 且 `watchdog_tripped=false` 为**闭环中**；`waiting_first_control=true` 说明车端未起或未绑定会话；`watchdog_tripped=true` 即控制断流 >`watchdog_ms` 已**零速刹停**；五流速率表「实际 Hz」明显低于标称多为带宽不足或限频/超限丢弃（两列分别计数）。速率窗口右端锚 `now`，**断流时衰减到 0**（不会在看门狗已刹停后仍显标称速率而掩盖断流）。

---

## 8. 开发与测试

```bash
make test          # pytest -q（含覆盖率门禁 fail_under=80）
make coverage      # pytest -q --cov=src/hunter_sim --cov-report=term-missing
make typecheck     # mypy strict
make lint          # flake8 src tests
make doctor        # 部署预检
```

当前门禁基线：

- **测试**：`2228 passed`（单元 + 集成；V3.12.13 新增 8 项真 SIL 回归守卫（`tests/test_v31213_sil_regressions.py`：终态快照不提前写终态/完成后补评估修复旧残留、路径穿越式 sudden_cross·动物动态接近触发忽略远距离事件、frame/tick=2 自适应调 `fixed_delta_seconds` 并恢复 1×、航点恢复 1× 规划）；V3.12.12 新增 17 项真 SIL 横穿触发守卫（`tests/test_v31212_sil_crossing_triggers.py`：`trigger_matches` 距离关系与不可评估返回 None、参与者自身 `behavior_trigger` 优先、逼近类距离事件优先于其它距离/时间事件、无距离事件回退时间事件、参与者不可用触发类型回退场景事件、无事件/禁用场景事件触发降级、普通横穿等待预设事件、`sudden_cross` 使用场景事件并保持 4.5m/s、无触发时保留旧行为、单次放行且条件回落不重等、`metrics=None` 保持等待、`tick()` 命中同 tick 放行并推进）、并适配 `test_v3128_sil_hardening.py` 版本断言；V3.12.11 新增 15 项 SIL 航点节奏与评估终航点判据守卫（`tests/test_v31211_sil_waypoint_pace.py`）；V3.12.10 新增 25 项真 SIL 现场复测守卫（`tests/test_v31210_sil_drive_fixes.py`：PI 速度伺服闭环收敛（3 组 plant）/稳态无刹车脉冲/目标阶跃与掉速扰动恢复/积分上下限与抗饱和/零指令·换挡·stale 清积分/参数守护、SIL 航点随时长缩放与契约上限铛位/非法时长回退/车道航点按 plan 生成），并适配 `test_v3127_brake_ema_snap.py` 连续比例刹车口径与 `test_v3128_sil_hardening.py` 版本断言；V3.12.9 新增 11 项真 SIL 闭环修复守卫（`tests/test_v3129_sil_loop_fixes.py`：`sim_lag_confirm_s` 默认 1.0/短时超限不 stale/持续确认才 stale/回落复位/`0` 回旧行为、纵向反馈低通与 stale 口径、油门刹车互斥、场景事件单次锁存/重置/多 `event_id` 各一次）；V3.12.8 新增 1 项最小有效刹车首 tick 不被归零守卫并更新阈值语义断言（`tests/test_v3127_brake_ema_snap.py`），及本版真 SIL 全量修复 20 项加固守卫（`tests/test_v3128_sil_hardening.py`：版本单一事实源与 `sim_data` 骨架、日志归档、producer 发送失败 10s 节流与统计、`AdapterService.sim_data`、`evaluate_scene` 偏道/卡滞/路由推进/航点完成判据）；V3.12.7 新增 4 项控制低通刹车残留归零守卫（`tests/test_v3127_brake_ema_snap.py`：边控/确定性两条 EMA 路径刹车脉冲后精确归零且可再次归零、正在刹车不被阈值误清、阈值语义）；V3.12.6 新增 2 项世界切同步清残留 substepping 守卫（`tests/test_v3126_substep_reset.py`：`_configure_world` 与 `_ensure_sync_mode` 对残留 `substepping=True` 均清零且保留 `sync=True`/`fixed_delta=0.02`/TM 同步调用）；V3.12.5 新增 21 项真 SIL 只增日志诊断守卫（`tests/test_v3125_edge_trace.py`：`HUNTER_SIM_EDGE_TRACE` 解析（未设/空/0/负/非法/正整数；环境变量优先，缺省回退 CWD `.env` 兜底，`.env` 缺失/非法=关）与默认关不打 trace；`edge_link` 跃迁归因 `init->waiting_first`/`waiting_first->active`/`active->watchdog_age`/`active->sim_lag`/`->grace`、连续 stale 仅 1 条、稳态不打印；`edge_tick_trace` 四类判据字段齐备、`near_world` 点名未登记 `vehicle.truck@1.0m` 且排除自车、N 采样、`rb` 取 apply 前回读（TM 覆盖可辨）、读回/世界异常降级 `n/a` 且控制照常、stale tick 零油保持行为不变）；V3.12.4 新增 13 项真 SIL 闭环修复守卫（`tests/test_v3124_sil_link_fix.py`：`set_waypoints` 过滤/截断 32/boot `meta.waypoints`/stop 帧不带；车道链生成沿当前点前进/跳过近点与 <2m/朝向异常放弃；`_publish_sil_waypoints` 登记与 sink 异常容忍；runner 透传 `edge_link_waypoints_sink`；`_cap_bundle_to_edge_fps` 收缩且不改原 bundle；SIL 首 tick 后 `set_autopilot(False)` 幂等；overview SIL 5Hz 上限；主循环低 RTF 按仿真时钟 `Timeout`/墙钟兜底 `WallTimeout`）；V3.12.3 新增 24 项真 SIL 上行吞吐/积压守卫（`tests/test_v3123_sil_throughput.py`：sim_ts 双轴限频/首帧放行/停滞回退/超频不推进/`ego_state` 计入 `_rate_drops`/`frame_fps_map`/`max_block_ms=250`；采集端早筛 sink+fps 双非空与超频不拷贝；overview 忙/积压跳过；depth 无出口；`_feed_edge_link` 超龄不上行；事件日志去重；`ego_speed_stuck` 文案与运行态 autopilot；边控物理卡滞仅诊断；`set_sim_elapsed` 注入/冻结/重置；Lidar `sensor_tick` 对齐）；V3.12.2 新增/改写 6 项现场真 SIL 修复守卫：帧屏障 slack 默认值/非阻塞判定/容忍窗口（`test_v3120_frame_barrier_verdict.py`）、场景 elapsed 跟随 sim_time（`test_builtin_scenario.py`）、verdict/invalid_reasons 透传与 `/viz` 展示（`test_v3818_panel_fixes.py` / `test_v3120...`））；V3.12.1 新增/改写 13 项审查整改守卫：屏障门控等待（H6）、发送失败计 drops 不记 seq_gap（M2）、只输出已见流与 `freeze_quality` 冻结快照（H3）、车端 `edge_side` 并入与判据（H2）、暂停恢复不判 INVALID（M1）、`step_id` 回退按实际步长（M3）、全部关键流无效才是 `stream_stalled`（H4）、`sim_metrics` INVALID 不写 grade（H5）、`builtin_scenario` 透传/省略 `step_id`；V3.12.0 新增 36 项 SIL 数据质量与三态判定守卫：帧屏障设置/运行时 7 项、data_quality 6 项、derive_invalid_reasons 9 项、evaluate_scene verdict 4 项、BatchEvaluator INVALID 汇总 2 项、sim_data_mapper 1.1.0 5 项、executor quality 透传 2 项；V3.11.0 新增 166 项三端闭环守卫：统一时钟与 sim-time 看门狗、hook 签名兼容、种子确定性、vil_constraint 发布与 schema 校验、calibration_mismatch 阻断、评估三组指标与插值对齐、worker 池并行/重排队/租约回收、回放包完整性；V3.9.0 新增 128 项真 SIL 专项守卫：控制接管/看门狗 56 项 + 边缘链路/三方互联 72 项；V3.9.1 新增 13 项：edge Topic  补建/自检 7 项 + 发送告警节流 1 项 + 评估参与度与停驶裁决 4 项 + 0 字节产物跳过 上传 1 项；V3.9.2 新增 14 项：首帧控制超时 5 项 + 记录尺寸判限 7 项 + fatal 结束场景 2 项；V3.10.0 新增 5 项：资产缓存头 1 项 + 终态链路快照 1 项 + 整页单滚动 1 项 + 分栏归属 1 项 + 2:1 比例与顶栏不冻结 1 项；V3.10.1 新增 1 项：右栏 3:1 分 配与事件/日志双区滚动 1 项（V3.10.2 将该守卫改为「事件三倍封顶 + 日志 `flex-basis` 归零」口径，条数不变；V3.10.3 新增 6 项：boot 重发周期/收到控制后停发/不重置首帧超时 3 项 + 消费组每实例隔离、已含 sim_id 与 `{sim_id}` 模板均不重复拼接 3 项；V3.10.4 新增 3 项：实例卡时间/航向与负零显示 1 项 + 终态时间/参与者/EdgeLink 一致性 1 项 + 参与者数实时同步 1 项；V3.10.5 新增 1 项：消费组 ACL 失败一次性提示（含 `GROUP READ/DESCRIBE` 与「topic 权限 ≠ group 权限」））），全仓行覆盖 **84.85%**（V3.12.0 实测，门禁 ≥80%；V3.11.0 实测 84.72%；V3.12.1 增补测试后未重测覆盖率；V3.12.3 同未重测）。
- **类型**：`mypy src/hunter_sim`（strict）**97 个源文件 0 错误**。
- **Lint**：`flake8 src tests` **0 告警**。
- **死代码**：`tests/test_no_orphan_exports.py` 断言 `__init__.py` 导出的符号在包内有生产引用（本期接入的 `StateVisualizer`/`FrameHub`/`McapRecorder`/`FrameAligner`/`CarlaRosBridge` 均有回归守卫）。
- CARLA / ROS2 / mcap 未安装的机器上，测试通过 `sys.modules` 桩注入（`tests/mocks/carla_mocks.py`）无引擎运行。

---

## 9. 容量边界

| 项 | 口径 |
|------|------|
| 控制面副本数 | **1**（`replicas: 1`；V3.11.0 起单控制面内多引擎端点间 worker 池并行，单端点内单世界串行；重启后非终态实例置 `failed`，由平台重新创建） |
| 状态库 | SQLite（WAL + 单写者），需 RWO 卷；丢失会失去幂等与历史查询 |
| 水平扩展 | **不受支持**（多副本需外置共享状态与分布式租约） |
| 录制磁盘 | 三传感器约 **1.5–3 GB/分钟**（LiDAR 为主），默认保留 24 小时；`doctor` 校验剩余 ≥ 5 GiB |
| MJPEG 带宽 | 默认 **20fps**（V3.5.5，取 `ADAPTER_STREAM_FPS` 与 `overview_camera.fps` 较小值）；`rgb` 数据流 `screenshot_quality=75` + `stream_max_width=640`；`overview` 主视区为原生 1920×1080、JPEG 默认 85（自适应可降至 78/72）、不降采样，单帧约 200–300 KB → 单客户端约 4–6 MB/s，按客户端数线性增长（`stream_max_clients=8` 封顶）；卡顿/带宽不足时的处理顺序：先看面板「推流客户端 n / 8」与 `q` 档 → 降 `overview_camera` 分辨率/帧率（而不是依赖 `ADAPTER_STREAM_FPS`）→ 关深度预览勾选项 |
| 并行 | V3.11.0 起单控制面内多端点并行（`EXECUTION_ENGINE_ENDPOINTS` + `EXECUTION_MAX_WORKERS`，无空闲端点指数退避重排队而非失败）；跨控制面副本分片仍不受支持（不共享注册表） |

---

## 10. 文档索引

| 文件 | 内容 |
|------|------|
| `README.md` | 项目总览与快速开始（本文件） |
| [`user_manual.md`](user_manual.md) | 控制面接口使用手册：实例/场景/VIL/画面/录制、状态与结果、FAQ |
| [`deployment_and_operations.md`](deployment_and_operations.md) | 部署、平台接入、监控指标、故障排查、受支持形态 |
| [`docs/单机部署指南.md`](docs/%E5%8D%95%E6%9C%BA%E9%83%A8%E7%BD%B2%E6%8C%87%E5%8D%97.md) | Windows 单机安装、启动、联调、冒烟验证、故障速查 |
| [`release.md`](release.md) | 版本发布说明（V3.0.0 含破坏性变更清单） |
| [`HunterSim.ai-rules.md`](HunterSim.ai-rules.md) | 工程约束与开发规范 |

---

## 11. 许可

本项目基于 [LICENSE](LICENSE) 发布。
