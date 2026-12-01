# 当前系统架构

本文件描述现行实现。开发约束见[AGENTS.md](../../AGENTS.md)，业务字段与统计口径见[功能与接口参考](功能与接口参考.md)，运维操作从[文档入口](../README.md)选择。

## 总体结构

```text
Vue 3 / Soybean Admin / Naive UI
  ↓ 同源HTTP、Cookie会话、明确的设备/产线上下文
FastAPI API → Service → Repository / 外部客户端
                        ├─ PostgreSQL：应用状态、任务、快照、确认与审计
                        ├─ SQL Server：切割生产、HR、PDM、可选BM
                        ├─ MySQL：焊接生产
                        └─ 能管、魔盒、SMTP、LLM及受控文件
```

外部生产库只读；PostgreSQL是唯一应用自有状态库。旧SQLite升级/导入代码已退役，正式运行及维护不访问SQLite。报告与下载实体放同机共享文件卷，元数据和处理状态保存在PostgreSQL。

## P01 后端边界与后续治理（2026-11-02）

### 职责与依赖

核心业务按领域组织在 `backend/app/modules/` 下。

| 模块 | 主要职责 |
| --- | --- |
| `cutting` | 切割查询和 SQL，领导、车间及设备统计，确认、派发、报表 Provider 与刷新 |
| `welding` | MySQL 只读仓储，焊接统计、明细、快照访问、分析与导出 |
| `energy` | 能管接口、仪表算法、任务能耗、日/月/区间统计和历史同步 |
| `alarms` | 告警源、监测、事件归并、分析及报告生成与持久化 |
| `automation` | 配置热加载、计划认领与执行、SMTP 投递与结果核对 |
| `reports` | Provider 契约、快照和缓存、AI 分析、报告归档及 HTML/PDF 渲染 |

- 领域路由负责 HTTP 输入、角色权限、请求容量和状态映射。默认调用方向为 `Routes → Service → Repository`，跨领域调用使用公开接口。认证、PDM、配置和运维入口继续使用现有目录。
- `models/`保存领域与HTTP契约，`core/`保存共享取消注册表、执行期限、进程锁和SQL容量，不放业务字段或服务定位器。
- `runtime/application.py` 是 Composition Root，切割及焊接的模块内 `runtime.py` 构建各自实例。Web 和后台入口复用同一套装配。`services/frontend_static.py`仅供Web提供静态资源。
- 取消、期限、进程锁统一从`app.core`导入。条件模型/校验在`models/conditions.py`，字段映射与SQL/Mock编译在`database/condition_fields.py`和`condition_query.py`；`condition_service.py`只提供公开schema。
- 切割报表、筛选和最近生产日 SQL 位于 `modules/cutting/queries/`，由领域仓储执行；HR与魔盒配置查询分别归`database/hr.py`、`magic_box.py`。焊接SQL和模型等待登记分别归已有焊接、协调仓储，Service保留业务编排。
- 确认归属、派发唯一性、告警归并和游标推进、报告认领和事件关联、邮件投递和计划运行状态更新各自保留同一事务。告警与自动化分别使用专属报告和投递仓储，绑定已有连接时沿用原事务。

### 兼容边界

API 和 Service 只按 `ApplicationRuntime`、`DatabaseServices` 和 `DeviceRuntime` 的声明字段访问依赖。请求首次读取时固定数据库服务快照，配置诊断读取已发布快照。角色相关的可选依赖在类型上标为 `Optional`，调用处显式判断。测试通过 `backend/tests/runtime_factories.py` 装配真实 dataclass，PostgreSQL 运行时集成测试沿用 `build_runtime`。仓储按账号、会话、日报和确认职责分别注入。

## Runtime与配置

- `runtime.application.build_runtime(settings, role=...)` 装配各角色共享资源，通过 `build_cutting_line` 和 `build_welding_line` 构建产线。所有产线实例统一登记在`DatabaseServices.lines`。
- Web只挂载`app.state.runtime`。API通过`application_state`获取共享资源，`runtime_state`固定单请求的数据库服务快照，`device_state`校验唯一有效的`device_id`；Worker在新操作边界固定快照。在途操作继续使用原服务引用。
- `DatabaseRuntime`和`AutomationRuntime`管理不可变配置快照。保存复用进程锁、锁内读改写、空密码保留、候选校验及原子文件发布；失败保留旧快照，不关闭仍被在途请求引用的连接池。
- 请求期配置只通过 `request_settings` 获取；进程入口构造 `Settings` 并显式注入；禁止模块级 `Settings` 单例。
- 独立热加载的自动化与 SMTP 配置通过 `request_automation_settings` 固定到当前请求。
- 配置解析由`configuration_sources`统一维护，优先级为`data/settings.env > 进程环境 > .env > 默认值`；业务使用传入Settings，不另读环境。
- 产线目录、连接、自动化/SMTP及模型 ID 按现有白名单热加载。SQL容量、PG连接和其他冷参数按[配置参考](../deployment/配置参考.md)重启生效。只读诊断使用`inspect()`，不触发配置发布；比较四角色实际快照，不把目标值冒充已生效值。

数据库配置的请求转换及脱敏位于 `services/database_configuration.py`，自动化配置契约位于 `modules/automation/configuration.py`。保存分别调用 `DatabaseRuntime.save_configuration` 和 `AutomationRuntime.save_configuration`。空密码优先保留锁内读到的最新文件值，文件无有效值时保留当前快照。路由负责调用 Runtime，锁、配置合并和发布由 Runtime 负责。

配置字段在 `Settings` 声明环境键和默认值。热加载白名单在 `runtime.database.DATABASE_SETTINGS` 和 `modules.automation.runtime.HOT_SETTINGS`，新字段只有获得明确授权才纳入白名单与管理契约。具体可热加载的值以[配置参考](../deployment/配置参考.md#来源优先级与生效诊断)为准。

## 产线、设备与权限

- `ProductionLineCatalog`从`PRODUCTION_LINES_JSON`校验稳定ID、类型、物理设备范围和`source_key`；外部连接只从`DATABASE_SOURCES_JSON`进入`DatabaseSourceRegistry`。
- `settings_for_line` 派生实例配置。同类型新实例通过配置接入并验证绑定与隔离。新类型在 `runtime/production_lines.py` 的 `ProductionLineRuntime` 接入可选能力，在 `runtime/application.py` 登记构建函数并实现领域 Repository、Service 和 Provider。通用 Worker 通过 `refresh_plan` 和 `report_snapshot_refresh` 服务各产线。切割月报沿用专属 bootstrap 与 AI 调度。
- 数据源连接使用 `models/database_sources.py` 的配置模型与现有 SQL Server/MySQL 客户端。共享用途在 `runtime.database.source_bindings` 显式登记。装配时将当前来源客户端交给 Repository，再注入 Service。
- 切割API必须显式提供唯一有效的`device_id`，焊接API明确提供`X-Production-Line`。产线头只限制能力，不能代替管理员/工人授权；前后端权限一致。
- 任务确认以`(scope_machine_no, task_id)`隔离；日报按设备和日期保存，队列、导出、缓存、告警和分析继续保留设备/来源身份。不得凭当前默认设备猜历史归属。
- BM 船名通过可选 `bm` 数据源批量关联，匹配规则见[配置参考](../deployment/配置参考.md#bm-工程与船名关联)。工程统计键不变，确认/撤销不依赖 BM 可用性；PDM/派发船号保留原语义。
- SQL Server旧TLS只对显式启用`legacy_tls`的数据源批量只读查询使用一次性子进程；凭据走私有管道，取消/期限继续回收资源，不更改其他连接的TLS策略，不支持直接连接和流式接口。

## 后台角色、队列与恢复

| 角色 | 数量与职责 |
| --- | --- |
| Web | 单实例，同源静态资源、API、鉴权和任务提交；保留下载/派发恢复 |
| Scheduler | 单实例，生产周期任务与每日对账入队，不执行业务任务 |
| Consumer | 默认1个，可同机扩至N个；领取后台/报表任务及恢复报表、能耗状态 |
| Automation | 单实例，计划扫描、补偿、SMTP消费及发送未知状态恢复 |

四角色共享同一PG及本机文件卷，各复用一个有界PG池，不支持跨主机或网络共享卷。Web不启动后台消费者，不用多个Uvicorn workers替代Worker。

Scheduler保留有界monotonic到期提示，PG中的计划/队列决定真实期限与去重；`BackgroundSchedule` 是领域提交周期及每日计划的入口。耗时准备仅在到期时执行，持久化失败不推进提示。来源、计划和停用变更按新快照处理，失效的内存提醒随后移除。Consumer 每秒领取、每 5 秒心跳。延迟任务保留 `next_attempt`，通常每 5 秒及容量释放时重新检查准入。

后台使用30秒租约、5秒心跳和真实角色提交围栏。Consumer使用`worker:实例ID`租约，实例ID与每次获得的owner token分开；原生必须显式配置唯一`CONSUMER_INSTANCE_ID`，Docker使用容器身份。任务通过`SKIP LOCKED`原子领取，完成校验owner、claim_token和attempts，报表及能耗保留各自所有权检查。

恢复只处理失效owner，不重置其他正常实例；来源缺失/不匹配的旧任务标为blocked，不猜测当前绑定。SMTP和派发结果未知时不盲目重试；数据库回滚不代表外部副作用撤销。能耗任务的待提交结果由 Consumer 写入，热重建保留同 owner 的在途认领。提交围栏和恢复校验使用实际角色的 `execution_scope`。快照期限以持久化完成时间为准。Automation 独立负责计划和 SMTP，ReportWorker 不启动自动化或邮件线程。

正式PG队列的三类周期分析入队时，仅合并同设备、同来源、同报表日期尚未执行的重复任务，原记录保留为completed/SUPERSEDED；在途轮次继续独立执行。分析失败保留原错误并短暂退避再试一次，达到两次队列执行后标为blocked，下一周期仍正常提交新任务。等待超过当前刷新间隔（至少30秒）的周期分析及Scheduler周期刷新在消费时跳过，避免恢复后补跑过期分析；历史月对账和手动刷新不套用周期刷新过期规则。既有429短重试、前台按需分析和最近成功结果保留规则不变。

Web健康检查区分Web/PG可用性与`background_ready`；后台状态读取持久心跳，Consumer按`CONSUMER_REPLICAS`最小期望容量汇总。历史lost/stopped实例不降低健康容量，当前停滞及数量不足仍报告异常。配置诊断仅展示当前运行/停滞Consumer；超过30天且无恢复引用的失效记录由原清理任务删除。

启动、扩缩容、探针及回退见[后台部署说明](../deployment/WEB_WORKER进程隔离升级说明.md)。

## 连接、事务与资源

- PostgreSQL连接、事务、租约上下文及提交围栏统一在`database/postgres.py`；跨仓储原子操作复用`UnitOfWork`。SQL/HTTP/模型/SMTP/PDF/文件等慢操作不进入状态写事务。
- Schema通过`postgres_migrations/`追加，普通启动不建表、不迁移。详见[事务设计](../design/PostgreSQL仓储与事务设计.md)和[迁移说明](../deployment/PostgreSQL状态库迁移.md)。
- SQL Server/MySQL驱动统一通过`core/sql_capacity.py`获取全局、来源和产线配额；四角色共享本机固定文件锁槽。等待不持有部分配额，不向PG写配额状态。HTTP、SQL、LLM、Chromium容量分别管理，资源计数是进程本地观测。
- HR缓存命中免鉴权执行池；必要HR复核、本地密码校验及账号创建仍有界。同步操作结束才释放请求名额，取消不能提前放宽实际并发；会话/角色校验不因繁忙跳过。

## 报表、缓存与智能分析

- 设备报表与任务能耗共用任务区间校验、累计表差值及分表聚合；两条路径分别保留已配置的仪表范围和采样间隔。
- 页面、HTML/PDF导出与分析共用统计口径、时区和区间。管理员车间/设备报表默认当天，无数据展示空状态，不回退到旧生产日；工人任务日期规则独立保留。
- 日报同步更新已有任务的生产字段并追加新任务，保留日报/任务身份、确认及审计；不因字段变化拒绝整页。字段修订及旧页面确认保护见[功能参考](功能与接口参考.md#账号与车间确认)。
- 查询复用有界`QueryCache`，跨进程失效复用`CacheRevision`，持久快照复用`ReportSnapshotService/ReportKey`及原队列。切割领导月报与能耗保留专属快照，焊接聚合和分页快照规则见[缓存与快照](multi-line-report-data.md)。
- 前端保留当前设备的领导、车间、设备报表，返回时先展示匹配条件的已有数据并静默更新；跨日期/设备不混用，首次无缓存仍需加载。失活取消轮询和在途订阅，重新激活不叠加监听。
- `modules/reports/analysis/` 按三类切割报表构建权威事实、候选及完整业务关联，模型仅接收带覆盖说明的必要样本和汇总；`common.py`共享规范化和业务版本算法；`ReportAnalysisService`处理源版本、缓存/单飞、期限、模型及持久化。
- 提示词和版本统一在`modules/reports/analysis/prompts.py`。`analysis/llm.py`保留请求、限流、重试、取消/期限、用量和JSON校验；焊接与告警保留独立单位及输出契约。
- 焊接分析由 `WeldingService` 复用 `MetadataRepository` 的持久成功缓存和009迁移；同范围更新失败保留原分析、时间与事实，页面重开只读缓存，HTML/PDF同样复用。隔离和首次无缓存规则见[焊接集成](welding-integration.md#api)。
- 切割分析新增可选 `brief`，模型只返回结论、事实ID、候选发现和跟进动作；后端校验引用、数字/日期及变化方向，再绑定原产线/周期内的真实业务对象。完整关联保存在既有分析JSON中，前端预览3项并按页查看全部；任务通过车间区间接口的精确 `task_id` 筛选定位。旧四字段由确定性适配保留，历史JSON无需迁移；焊接四段契约及告警专用契约独立保留。输入、输出和示例见[智能分析依据](功能与接口参考.md#智能分析依据)。
- `modules/reports/generation/` 按领导、车间、设备和自定义报表准备内容，显式接收协作服务。`ReportPipeline`统一校验设备、取消/超时和分析交付条件，渲染后在一个UnitOfWork保存报告及完成状态。
- 生产数据刷新与模型执行分开；默认页先读同设备/来源/周期成功分析，后台按配置更新，失败保留已有结果。新报表及邮件先校验本次分析输入，匹配版本才复用，变化时重新分析，失败后才回退同范围历史成功结果；无成功结果时不发布，切割继续使用009迁移的持久等待及退避。历史分析保留原时间、版本与事实，并通过 `cache_note` 标明旧数据依据；范围隔离及交付规则见[智能分析依据](功能与接口参考.md#智能分析依据)。分析版本冲突及导出现场校验继续生效，不能用旧快照绕过业务校验。
- 系统设置中的数据库监控按管理员登记的独立 IP/端口检测 TCP 可达性，不登记业务数据源、不获取凭据或调用模型。Scheduler 每60秒提交全局 `database_monitor` 任务，Consumer复用原队列及租约串行执行，每个连接超时5秒；过期轮次丢弃，已检测过的旧轮次不补探测。目标修订号和观察版本保护在途结果；目标、故障与恢复记录由 `database_monitors/database_monitor_incidents` 保存，部署追加008迁移。规则及页面语义见[数据库端口监控](功能与接口参考.md#数据库端口监控)。

## 前端与文件生命周期

Vue 3使用Soybean Admin、Naive UI、Pinia和UnoCSS。主题经现有store与`theme/reportVariables.ts`桥接，切换主题不触发业务查询。业务API复用同源Cookie、设备/产线、请求取消、缓存和会话恢复；生成类型统一来自OpenAPI。

### 公共导航与产线范围

- 首页、报表推送、PDM资料管理、系统设置为公共入口；报表推送紧跟首页，默认双栏布局的左栏同时按目录分组列出产线，设置固定底部。右栏展示当前栏目可用的子功能。焊接线在左栏直接打开生产统计报表，其他布局复用同一入口。
- `/admin/home` 是登录后的公共生产总览。切割产线入口为 `/admin/cutting/home`，焊接产线入口为 `/admin/welding/reports`。Logo 与固定首页标签返回公共总览。公共页面保留最近选择的产线，点击产线入口后进入对应业务页。
- 总览按产线展示当前自然月的任务/作业次数、长度及工时，不跨类型合计。切割复用月报、焊接复用生产统计，显式固定请求产线并隔离缓存，最多并发读取两条产线；停用产线不查询。保留各线更新时间、统计时区和过期/准备/失败状态，缺失快照不显示零产量；仅准备中或后台更新中执行既有有界等待/轮询，离开取消，跨月清除旧月结果。
- 数据库配置页始终展示全部来源与引用，业务配置表单使用页内独立的“配置对象”，默认目录第一条切割线、没有切割线时取第一条产线。读、写及连接测试显式绑定对象，未保存修改切换前确认；来源切换和空密码保留继续由原Runtime完成。
- 数据库监控入口为`/admin/settings/database-monitors`；产线告警页只展示设备告警。报表推送入口为`/admin/automation`，旧地址`/admin/settings/automation`重定向至此；计划仍明确绑定切割产线，不因当前选中焊接而隐藏或改变归属。文件派发保留切割业务入口及现有共享数据，页面标明“切割产线共享”。

表格、查询、指标及图表复用已有公共组件，单行、自适应360px文本上限、铺满容器、拖动与悬停全文等约束统一维护在[表格规范](development.md#表格)。

文件派发的批量弹窗与专属样式由`DispatchBatchDialog`维护，派发执行与重试仍由`useCuttingDispatchBatch`协调。能耗报表的日期、路由、请求取消与激活恢复集中在`useEnergyReportQuery`，月汇总同步与有界轮询由`useEnergyReportSummary`维护；页面保留展示、导出和图表DOM生命周期。车间已有确认/更正弹窗及相关逻辑继续复用，不按行数强行拆分。

入口HTML使用`Cache-Control: no-store`，Vite哈希资源长期immutable缓存。报告、文件、任务和审计按现有保留策略清理，活动记录及待发送邮件保留；文件删除通过持久队列重试，受控路径不可越界。

## 系统运维

四个进程入口使用标准库日志收集器。请求上下文沿用 Web 请求 ID，后台任务、报表和模型沿用各自业务 ID。显式记录采用代码内固定摘要、受控字段和安全堆栈。每进程由有界队列写标准输出及实例独立的 JSONL 文件，管理员可以跨实例合并检索。

日志采集线程将标记为故障的样本放进单独的有界队列。运维采集线程通过本进程的 PostgreSQL 池低频写入，与生产任务的事务和执行租约隔离。Web 与 Scheduler 都能读取角色租约、后台任务、报表、邮件、自动化运行及 TCP 监控结果。状态采样在状态库内去重，TCP 故障与恢复沿用专业监控原记录。运维概览直接读取这些状态，不发起源库查询、TCP 探测或模型调用。

运维仓储使用同一连接池，等待连接最多 250 毫秒。每个事件批次最多提交三次，写入异常期间仍尝试心跳和状态采集。超过重试上限的批次通过本地日志保留痕迹。

管理员后台顶栏每 60 秒查询是否存在待处理异常，标签页不可见时暂停。提示直接进入异常事件的待处理列表。这项查询只检查状态库中的事件索引。

异常事件页面默认使用 `min_level=ERROR`，由仓储在总数和分页查询中统一筛选 ERROR、CRITICAL；可主动选择其他级别或清空级别查看全部，运行日志不受此默认值影响。详情先展示异常含义、业务影响及处理建议，产线和处理阶段使用可读名称，内部编号及原始代码放入默认收起的技术详情。数据质量异常的关联任务完成不代表数据已恢复，恢复仍以同一范围的有效校验为准。

同一 API、产线和数据源在 60 秒内连续出现三次通用 503 或 504 时开始记录异常事件。成功响应会重置连续计数。已有独立错误代码的 SQL 配额和执行超时继续沿用原事件。按 Consumer 实例筛选时先定位该实例的日志段，再计算扫描额度。

历史查询优先读取最后写入时间接近查询结束时间的日志段，续页以游标时间为准。结果按实际事件时间排序，超过读取额度时提示覆盖不全。

未处理的 Web 异常使用同一个请求 ID 写日志和返回 500，包括进入业务路由前的运行快照读取异常。任务确认的正常冲突继续返回 409。

报表失败按任务完成时间进入近 24 小时统计。报表、后台任务、自动化、邮件和 TCP 监控分别限量采集。已经收录且状态与时间均未变化的记录让出下一轮额度。超过 24 小时的阻塞任务和结果未知邮件仍参与采集。

能耗历史同步在同一来源和月份重复失败时建立事件，并记录当次后台任务 ID。状态库中对应月份的成功完成记录可恢复该事件。

查询和刷新流程同时报告数据质量。能耗日查询和两条任务能耗路径按受影响的仪表来源和统计范围观察旧快照、到期采样缺口及累计表回退。领导和焊接报表观察快照新鲜度及同范围任务数对账。车间和设备报表在切割源查询时验证任务编号和日期。智能分析观察输出校验和报表版本，焊接分析将显式的整期和分日数值引用与对应口径核对，正常的版本冲突提示只写日志。事件附带适用的统计期间、数据截至时间、覆盖数量或版本，不记录原始读数、筛选内容和模型正文。

`013_operations_data_quality` 复用运维采样表保存每个数据范围最近的有效观测时间。Web 和 Consumer 的相同故障更新同一事件，超时或重复观测不会增加故障次数。来自同一范围且更新的成功校验证据才能恢复事件，迟到的旧观测不会覆盖它。能耗读数缓存可继续参与计算，只有整批重新取数才产生新读数证据。数据质量采集复用业务已有查询和刷新结果。

文件上传和指派异常由同一派发记录已提交的发送时间恢复。结果待核对、状态更新或其他派发成功均不会恢复原事件。完成日志与故障共用派发 ID。

`012_database_monitor_evidence` 在原 TCP 监控事件中保存故障周期的累计失败次数和最近失败时间，历史记录按现有证据回填。连续失败和连续成功依旧用于确认故障与恢复。运维中心收齐原监控周期的失败证据后，才应用该周期的恢复时间。

状态库在线但就绪 Consumer 数量不足时，运维中心分别显示容量缺口和各实例状态。容量事件由集群恢复所需实例数解除，单实例租约失效事件则等待同一实例连续两次就绪。

运维中心从各角色的有效心跳读取配置加载状态。连续两次明确失败能生成对应角色或实例的异常，连续两次加载成功才能恢复，中间缺失快照会重置计数。加载状态与角色就绪分别显示，配置值比较和待重启项继续由配置诊断页面提供。

`010_operations` 增加事件和采样状态，`011_operations_projection` 建立按关联业务记录索引。事件以错误代码、来源模块、运行角色、产线、数据源和资源标识计算指纹。事务内每个指纹只有一个未恢复周期。确认会记录操作者及处理备注。恢复证据必须覆盖最近一次故障，邮件人工核对还须对应本次发送的 Message-ID。恢复后再次发生生成新周期。全站不可用时由[独立健康巡检](../deployment/配置参考.md#系统运维日志与保留)补足观测。
