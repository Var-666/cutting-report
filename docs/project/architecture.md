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

## 后端模块与依赖

### 职责与依赖

核心业务按领域组织在 `backend/app/modules/` 下。

| 模块 | 主要职责 |
| --- | --- |
| `cutting` | 切割查询和 SQL，领导、车间及设备统计，任务确认、报表 Provider 与刷新 |
| `welding` | MySQL 只读仓储，焊接统计、明细、快照访问、分析与导出 |
| `profile_cutting` | SQL Server 型材切割只读仓储、套料完工统计与明细 |
| `energy` | 能管接口、仪表算法、任务能耗、日/月/区间统计和历史同步 |
| `alarms` | 告警源、监测、事件归并、分析及报告生成与持久化 |
| `automation` | 配置热加载、计划认领与执行、SMTP 投递与结果核对 |
| `reports` | Provider 契约、快照和缓存、AI 分析、报告归档及 HTML/PDF 渲染 |
| `auth` | SSO 认证流程、HR 登录和会话身份复核 |
| `pdm` | 文件库查询、生产统计接口及对应的只读仓储 |
| `dispatch` | 文件派发、魔盒回调、加工状态查询及派发状态仓储 |

- 领域路由负责 HTTP 输入、角色权限、请求容量和状态映射。默认调用方向为 `Routes → Service → Repository`，跨领域调用使用公开接口。登录和共享角色校验入口位于 `api/auth.py`，SSO 和 HR 服务位于 `modules/auth/`。PDM 统计接口和查询仓储位于 `modules/pdm/`，配置入口继续使用现有目录。
- `models/`保存领域与HTTP契约，`core/`保存共享取消注册表、执行期限、进程锁和SQL容量，不放业务字段或服务定位器。
- `runtime/application.py` 装配进程共享资源，各产线的 `runtime.py` 构建对应实例。Web 通过 `runtime/web.py` 管理锁、运行时与连接清理。`api/routes.py` 注册领域和共享 API 导出的路由。`services/frontend_static.py` 负责 Web 静态资源。
- 取消、期限、进程锁统一从`app.core`导入。条件模型/校验在`models/conditions.py`，字段映射与SQL/Mock编译在`database/condition_fields.py`和`condition_query.py`，供 PDM 文件查询使用。
- 切割报表、筛选和最近生产日 SQL 位于 `modules/cutting/queries/`，由领域仓储执行。HR 查询位于 `database/hr.py`，魔盒配置查询位于 `modules/dispatch/magic_box_repository.py`。焊接 SQL 和模型等待登记分别归焊接、协调仓储，Service 保留业务编排。
- 确认归属、派发唯一性、告警归并和游标推进、报告认领和事件关联、邮件投递和计划运行状态更新各自保留同一事务。告警与自动化分别使用专属报告和投递仓储，绑定已有连接时沿用原事务。

### 兼容边界

API 和 Service 只按 `ApplicationRuntime`、`DatabaseServices` 和 `DeviceRuntime` 的声明字段访问依赖。请求首次读取时固定数据库服务快照，配置心跳只读取已发布快照的修订号和加载状态。角色相关的可选依赖在类型上标为 `Optional`，调用处显式判断。测试通过 `backend/tests/runtime_factories.py` 装配真实 dataclass，PostgreSQL 运行时集成测试沿用 `build_runtime`。仓储按账号、会话、日报和确认职责分别注入。

## Runtime与配置

`backend/app/config.py` 定义设置字段、默认值和解析规则，`deployment_configuration.py` 管理部署参数和外部依赖环境白名单。`configuration/external.py` 推导外部服务开关，`configuration/legacy.py` 供迁移和诊断读取旧配置。产线目录模型与校验位于 `device_config.py`。

- `runtime.application.build_runtime(settings, role=...)` 装配各角色共享资源，通过各领域的构建函数装配产线。所有产线实例统一登记在`DatabaseServices.lines`。
- Web 只挂载 `app.state.runtime`。API 通过 `application_state` 获取共享资源，`runtime_state` 固定请求快照，`device_state` 校验唯一有效的 `device_id`。
- 普通启动只读取部署参数和已核验 PostgreSQL 业务配置。Web 和 Worker 各自创建一个 `ApplicationRuntime` 和一个 PostgreSQL 连接池，Worker 内的 Scheduler、Consumer、Automation 共用它们。启动要求精确 019、普通角色权限和已核验的合法单行配置。
- 写入由 `BusinessConfigurationWriter` 经同一普通应用池在独立短事务中锁定配置，验证后提交。保存不等于已热生效；保留空凭据的依据是锁内读取的最新记录，写失败不推进版本。
- 每进程每五秒至多检查一次版本，只在版本升高时校验目标；一个操作固定使用同一代数据库服务和自动化/SMTP 设置。Web 租约覆盖请求和真正执行的同步工作；Scheduler 按调度轮次，Consumer 按后台任务或整份报告，Automation 按扫描或整次邮件投递固定。切换后仍在执行的旧操作继续使用旧资源。关闭时由进程所有者等实际工作退场再关闭其池。
- 角色心跳仅上报配置加载状态和已处理的修订号。LLM 更换接口、密钥或启用状态时不能把新模型发给旧供应端；已固定的 SQL 并发额度不随连接变更。报表策略采用新操作的新服务与 TTL；业务数据刷新的既有跨进程缓存失效机制保留。
- Schema、账号和业务配置由维护命令显式初始化，见[业务配置维护](../deployment/业务配置迁移维护.md)。
- 四个独立运维工具使用普通运行账号读取精确 019 下已核验的业务配置，不再从旧文件选择数据源：`scripts/check_energy.py`、`scripts/check_welding.py`、`scripts/prepare_alarm_monitor.py`、`scripts/reconcile_cutting_completion_dates.py`。前两项是只读诊断；后两项默认预览，仅由操作员核对目标库、产线及预览结果并在停机窗口显式传入 `--apply` 才写入。工具切换不代表现场已经完成验收。

### 启动读取

- `read_deployment(root, process)` 仅读项目根 `.env` 与显式传入的进程环境，进程优先；不打开 `data/settings.env`。部署输入包括环境、时区、版本、CORS、Cookie 安全属性和五项 PostgreSQL 连接参数。根文件支持按顺序插值，但部署与第三方依赖项不能借插值引用旧业务键。代理、证书、数据库驱动和浏览器等外部环境另存为只读映射，不改写当前进程。
- `read_verified_snapshot(database, deployment)` 借用调用方已经打开的连接池，以同一可重复读事务校验普通角色、完整的 019 基线与配置表权限，只读取已经核验的单条配置，返回同一行的有效设置和版本。缺行、待核验、结构漂移、权限异常或内容无效都报错，不回退文件或演示模式。生产模式和数据源验证针对完整装配后的配置执行；快照不公开明文配置表示，也不保存完整进程环境。

### 配置发布与在途操作

启动时核验起始快照，再用 `ConfigurationRuntime.from_snapshot` 装配实际业务服务；观察器借用调用者的 PostgreSQL 池，不启动角色、线程或定时器。调用 `poll()` 时，每个实例按单调时钟最多每五秒查询一次版本与核验状态。只有新版本才在同一事务中读取并校验内容。无效或回退版本不会替换当前图，后续周期仍会重试。

一次操作须在同一 `acquire()` 上下文中使用服务和自动化设置，两者对应同一发布版本。数据库、报表缓存策略以及自动化/SMTP 的既有热字段可更新；LLM 供应端不变才能切换模型。冷字段及已登记的 SQL 并发容量仍需重启。身份未变的数据源共享同一延迟构建客户端；更换密码等连接配置时创建新客户端，旧操作退出后才释放独占资源。`close()` 不关闭调用者的 PostgreSQL 池。

配置观察器只装配服务，不初始化报警同步游标。正式启用新产线的报警任务时，由持租约的 Consumer 激活阶段幂等初始化游标；候选图准备失败不得留下业务写入。

观察器的 `status.target_revision` 是最近成功解码、核验的保存版本；`status.hot_revision` 是最近一次实际替换热配置的版本。操作获得的 `publication.revision` 则是运行时已成功处理的版本。纯冷改只推进发布版本，复用同一服务图和租约；候选装配失败只更新已知目标与错误，不替换服务。无效内容不能推进已核验目标。状态只给出需要重启的设置字段名，不给出保存值、连接串或密钥；撤销变更会清除相应差异。模型因供应端变化而被保留、数据源并发额度尚被进程固定的情况也计入。

缓存策略变化时，运行时为新操作构建新报表服务，实例内旧缓存不继承；统一 TTL 按持久记录的刷新时间重新计算，不删除快照。已取得租约的操作继续使用原服务。此处不写旧角色共享的缓存版本文件，也不承诺让尚未轮询的另一进程立刻失效；四角色在各自下一次检查时采用新策略，不额外写共享配置失效标记。

## 产线、设备与权限

- `ProductionLineCatalog`从`PRODUCTION_LINES_JSON`校验稳定ID、类型、物理设备范围和`source_key`；外部连接只从`DATABASE_SOURCES_JSON`进入`DatabaseSourceRegistry`。
- `settings_for_line` 派生实例配置。同类型新实例通过配置接入并验证绑定与隔离。新类型在 `runtime/application.py` 登记构建函数。各领域的 `runtime.py` 在 `ProductionLineRuntime` 注册任务调度、执行和可选的恢复流程。切割保留月报初始化及分析调度，焊接注册换班采集和分析。报告 Provider 通过 `refresh_plan` 和 `report_snapshot_refresh` 共用快照队列。
- 数据源连接使用 `models/database_sources.py` 的配置模型与现有 SQL Server/MySQL 客户端。共享用途在 `runtime.database.source_bindings` 显式登记。装配时将当前来源客户端交给 Repository，再注入 Service。
- 切割API必须显式提供唯一有效的`device_id`，焊接API明确提供`X-Production-Line`。产线头只限制能力，不能代替管理员/工人授权；前后端权限一致。
- 任务确认以`(scope_machine_no, task_id)`隔离；日报按设备和日期保存，队列、导出、缓存、告警和分析继续保留设备/来源身份。不得凭当前默认设备猜历史归属。
- BM 船名通过可选 `bm` 数据源批量关联，匹配规则见[配置参考](../deployment/配置参考.md#bm-工程与船名关联)。工程统计键不变，确认/撤销不依赖 BM 可用性；PDM/派发船号保留原语义。
- SQL Server旧TLS只对显式启用`legacy_tls`的数据源批量只读查询使用一次性子进程；凭据走私有管道，取消/期限继续回收资源，不更改其他连接的TLS策略，不支持直接连接和流式接口。

## 后台角色、队列与恢复

| 进程 | 逻辑角色 | 职责 |
| --- | --- | --- |
| Web | Web | 同源静态资源、API、鉴权、任务提交和下载及派发恢复 |
| Worker | Scheduler | 生产周期任务与每日对账入队 |
| Worker | Consumer | 领取后台和报表任务，恢复报表与能耗状态 |
| Worker | Automation | 计划扫描、补偿、SMTP 消费及发送未知状态恢复 |

两个进程使用同一状态库和同一主机的本地文件卷。Web 使用单个 Uvicorn worker，后台循环在 Worker 内各自运行，共用配置观察器、数据源注册表、服务图。

Docker 用 `app.docker_runtime` 管理 Web 和 Worker 两个应用进程，PostgreSQL 使用独立容器。任一后台职责异常退出时，Worker 排空在途工作后退出。任一应用进程退出时，管理进程向另一个发送停机信号，并由 Docker 按重启策略恢复应用容器。麒麟原生脚本调用同一入口，由单个系统服务管理。

Scheduler保留有界monotonic到期提示，PG中的计划/队列决定真实期限与去重；`BackgroundSchedule` 是领域提交周期及每日计划的入口。耗时准备仅在到期时执行，持久化失败不推进提示。来源、计划和停用变更按新快照处理，失效的内存提醒随后移除。Consumer 每秒领取、每 5 秒心跳。延迟任务保留 `next_attempt`，通常每 5 秒及容量释放时重新检查准入。

后台使用30秒租约、5秒心跳和真实角色提交围栏。Consumer 使用固定的 `worker:consumer` 租约，每次接管获得新 owner token。任务通过`SKIP LOCKED`原子领取，完成校验owner、claim_token和attempts，报表及能耗保留各自所有权检查。

恢复只处理失效 owner 的执行态。来源缺失/不匹配的旧任务标为blocked，不猜测当前绑定。SMTP和派发结果未知时不盲目重试；数据库回滚不代表外部副作用撤销。能耗任务的待提交结果由 Consumer 写入，热重建保留同 owner 的在途认领。提交围栏和恢复校验使用实际角色的 `execution_scope`。快照期限以持久化完成时间为准。Automation 独立负责计划和 SMTP，ReportWorker 不启动自动化或邮件线程。

正式PG队列的三类周期分析入队时，仅合并同设备、同来源、同报表日期尚未执行的重复任务，原记录保留为completed/SUPERSEDED；在途轮次继续独立执行。分析失败保留原错误并短暂退避再试一次，达到两次队列执行后标为blocked，下一周期仍正常提交新任务。等待超过当前刷新间隔（至少30秒）的周期分析及Scheduler周期刷新在消费时跳过，避免恢复后补跑过期分析；历史月对账和手动刷新不套用周期刷新过期规则。既有429短重试、前台按需分析和最近成功结果保留规则不变。

Web 健康检查区分 Web/PG 可用性与 `background_ready`。Scheduler、Consumer、Automation 的持久心跳均就绪时后台才就绪。超过 30 天且无恢复引用的失效记录由原清理任务删除。

启动、探针、升级及回退见[后台部署说明](../deployment/WEB_WORKER进程隔离升级说明.md)。

## 连接、事务与资源

- PostgreSQL连接、事务、租约上下文及提交围栏统一在`database/postgres.py`；跨仓储原子操作复用`UnitOfWork`。SQL/HTTP/模型/SMTP/PDF/文件等慢操作不进入状态写事务。
- Schema通过`postgres_migrations/`追加，普通启动不建表、不迁移。详见[事务设计](../design/PostgreSQL仓储与事务设计.md)和[迁移说明](../deployment/PostgreSQL状态库迁移.md)。
- Web 和 Worker 的 SQL Server、MySQL 驱动使用同一组本机文件槽，按全局、来源和产线限制实际执行。申请失败会归还本次已取得的许可。执行期间，连接或游标关闭后才释放槽位。旧 TLS 查询的子进程继承父进程的许可描述符。
- HTTP 的准入计数同时记录派发中的工作和实际执行中的工作。查询、快照、分析、PDF、认证继续使用各自的 AnyIO 线程额度。查询的来源和产线准入让热点请求在进入线程前等待，SQL 的共享配额覆盖两个进程及实际驱动占用。
- 模型调用共享全局和后台文件槽，PostgreSQL 等待标记协调跨进程前后台优先级，按同版本合并的请求可提升原任务优先级。正式 PDF 渲染共用文件准入槽和一个渲染锁，调用结束或清理子进程后释放。容量与实测见[并发验证](../deployment/PostgreSQL并发与队列容量验证.md)。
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
- `modules/reports/generation/` 准备领导、车间和设备报表内容，并处理已入队的历史自定义报表，显式接收协作服务。`ReportPipeline`统一校验设备、取消/超时和分析交付条件，渲染后在一个UnitOfWork保存报告及完成状态。
- 生产数据刷新与模型执行分开；默认页先读同设备/来源/周期成功分析，后台按配置更新，失败保留已有结果。新报表及邮件先校验本次分析输入，匹配版本才复用，变化时重新分析，失败后才回退同范围历史成功结果；无成功结果时不发布，切割继续使用009迁移的持久等待及退避。历史分析保留原时间、版本与事实，并通过 `cache_note` 标明旧数据依据；范围隔离及交付规则见[智能分析依据](功能与接口参考.md#智能分析依据)。分析版本冲突及导出现场校验继续生效，不能用旧快照绕过业务校验。
- 系统设置中的数据库监控按管理员登记的独立 IP/端口检测 TCP 可达性，不登记业务数据源、不获取凭据或调用模型。Scheduler 每60秒提交全局 `database_monitor` 任务，Consumer复用原队列及租约串行执行，每个连接超时5秒；过期轮次丢弃，已检测过的旧轮次不补探测。目标修订号和观察版本保护在途结果；目标、故障与恢复记录由 `database_monitors/database_monitor_incidents` 保存，部署追加008迁移。规则及页面语义见[数据库端口监控](功能与接口参考.md#数据库端口监控)。

## 前端与文件生命周期

Vue 3使用Soybean Admin、Naive UI、Pinia和UnoCSS。主题经现有store与`theme/reportVariables.ts`桥接，切换主题不触发业务查询。业务API复用同源Cookie、设备/产线、请求取消、缓存和会话恢复；生成类型统一来自OpenAPI。

### 公共导航与产线范围

- 首页、报表推送、智能告警中心、PDM资料管理、系统设置为公共入口；报表推送紧跟首页，默认双栏布局的左栏同时按目录分组列出产线，设置固定底部。右栏展示当前栏目可用的子功能。焊接线在左栏直接打开生产统计报表，其他布局复用同一入口。
- 型材切割在左侧目录直接打开 `/admin/profile-cutting/reports`。当日和近 12 个月报表使用统一快照、后台刷新和请求容量。[型材切割口径](功能与接口参考.md#型材切割生产报表)
- `/admin/home` 是登录后的公共生产总览。切割产线入口为 `/admin/cutting/home`，焊接产线入口为 `/admin/welding/reports`。Logo 与固定首页标签返回公共总览。公共页面保留最近选择的产线，点击产线入口后进入对应业务页。
- 智能告警中心（`/admin/alarms`）通过管理员接口 `GET /api/v1/alarm-center` 读取已启用切割机。后端按各机来源和监控起点汇总，事件按发现时间、报告按生成时间分别倒序分页。状态和等级筛选仅影响事件列表，概况保留全部可用设备的统计。最新模型分析从各机最近 50 份报告中按完成时间选取。报告操作保留所属设备，产线概览只显示本机告警。
- 产线概览与报表链接以 `line` 查询参数固定产线。旧链接优先匹配当前同类产线，其次选择目录中可用的同类产线。显式产线失效时返回生产总览并说明原因。全局搜索可通过目录中的可用产线直接进入对应页面。
- 总览按产线展示当前自然月的生产指标。切割复用月报，焊接复用生产统计，型材切割复用近 12 个月快照中的本月数据，展示切割长度、完工原料和套料零件。请求显式指定产线并隔离缓存，最多并发读取两条产线。停用产线不查询。准备中和后台更新中沿用有界等待和轮询，离开取消，跨月清除旧月结果。
- 数据库配置页始终展示全部来源与引用，业务配置表单使用页内独立的“配置对象”，默认目录第一条切割线、没有切割线时取第一条产线。读、写及连接测试显式绑定对象，未保存修改切换前确认；来源切换和空密码保留继续由原Runtime完成。
- 数据库监控入口为`/admin/settings/database-monitors`；产线告警页只展示设备告警。报表推送入口为`/admin/automation`，旧地址`/admin/settings/automation`重定向至此；计划仍明确绑定切割产线，不因当前选中焊接而隐藏或改变归属。文件派发保留切割业务入口及现有共享数据，页面标明“切割产线共享”。

表格、查询、指标及图表复用已有公共组件，单行、自适应360px文本上限、铺满容器、拖动与悬停全文等约束统一维护在[表格规范](development.md#表格)。

文件派发的批量弹窗与专属样式由`DispatchBatchDialog`维护，派发执行与重试仍由`useCuttingDispatchBatch`协调。能耗报表的日期、路由、请求取消与激活恢复集中在`useEnergyReportQuery`，月汇总同步与有界轮询由`useEnergyReportSummary`维护；页面保留展示、导出和图表DOM生命周期。车间已有确认/更正弹窗及相关逻辑继续复用，不按行数强行拆分。

入口HTML使用`Cache-Control: no-store`，Vite哈希资源长期immutable缓存。报告、文件、任务和审计按现有保留策略清理，活动记录及待发送邮件保留；文件删除通过持久队列重试，受控路径不可越界。

## 应用日志与进程状态

Web 和 Worker 分别用有界队列向标准输出和本地 JSONL 文件写入日志。请求上下文沿用 Web 请求 ID，后台任务、报表和模型沿用各自业务 ID。日志只记录固定摘要、受控字段和安全堆栈，Worker 日志保留逻辑角色和实例身份。未处理的 Web 异常使用同一个请求 ID 写日志和返回 500，任务确认的正常冲突继续返回 409。

查询和刷新流程仍记录数据质量，包括快照新鲜度、任务数对账、能耗采样缺口及分析校验结果。日志不记录原始读数、筛选内容和模型正文。数据库端口检测和设备告警由各自的业务模块维护。

Web 和三个后台角色各自续租并上报配置加载状态与已处理修订号。部署巡检见[配置参考](../deployment/配置参考.md#应用日志与巡检)。018 迁移删除旧版系统运维事件表和采样表，保留独立的设备告警与端口监控数据。
