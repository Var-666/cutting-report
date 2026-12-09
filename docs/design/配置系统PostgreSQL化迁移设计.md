# 配置系统专项审查与 PostgreSQL 化迁移设计方案

## 1. 审查基线与结论

- 分支 `codex/report-workflow-cleanup`，基准提交 `21ceacf836c270efea2ce403ffe986387dcf5be0`，开始审查时工作区干净。
- 当前 `Settings` 有 **67 个有效应用环境键**、**73 个无环境键的字段**。按目标划分为 10 个部署键、54 个进入 PostgreSQL 的业务键（含 4 个可空显式开关）和 3 个纯派生键。67 个键包含 3 个结构化入口。3 个入口展开为 20 个数据源字段、19 个产线目录及嵌套字段、1 个 SSO 数组及 2 个绑定字段，共 42 项，含容器并按声明位置计数，各实例的记录数由现场预检查给出。另有 `PYTHON_DOTENV_DISABLED` 控制旧加载器，60 个 `DEPRECATED_ENV_KEYS` 仅作废弃告警。部署工具、外部系统键和已有 PostgreSQL 实体另列于附录。
- 建议由一条带版本的 PostgreSQL 业务配置记录承载现有部署中可配置的业务参数。其余分别由部署环境、现有业务表、外部系统或代码提供。数据源和产线继续以既有稳定标识关联。
- 升级条件包括旧进程配置采集、类型化等价校验、受保护的同批备份，以及经过实际旧版本演练的回退路径。当前 Schema 严格核对迁移清单与结构摘要，保留旧程序仅满足回退条件的一部分。
- 第 2 节和附录记录 P1 基准行为。P2 已实施显式配置加载，当前运行入口见[系统架构](../project/architecture.md#runtime与配置)。PostgreSQL 配置表、迁移与文件配置退役按后续阶段实施。现场版本、值、路径、权限和角色状态在目标服务器核实。

## 2. 当前配置链路和问题

### 2.1 加载、优先级与角色入口

1. [config.py](../../backend/app/config.py) 模块顶层复制 `PROCESS_ENVIRONMENT`，调用 `load_environment` 和 `resolve_external_settings` 得到 `LOADED_ENVIRONMENT`、来源和解析错误，再通过 `os.environ.update` 写回全局环境。环境元数据和来自 `ContextVar` 的字段工厂决定 `Settings()` 的值。普通 import 已有文件 I/O 和全局环境修改。连接数据库发生在运行时装配或工具显式建立连接时。
2. [configuration_sources.py](../../backend/app/configuration_sources.py) 实行 `data/settings.env > 初始进程环境 > 项目根 .env > Settings 默认值`。根目录由代码路径确定，与进程工作目录是两个概念。UTF-8 dotenv 解析以最后出现的赋值为准，只有 `.env` 做变量插值，已有文件条目与进程环境共同参与，进程环境优先。裸键得到 `None` 并在合并时跳过，显式空串参与覆盖。进程中的 `PYTHON_DOTENV_DISABLED` 命中 `1/true/t/yes/y` 时不开文件，合并根 `.env` 后命中时跳过运行文件。缺文件返回空，格式错误保留其他解析成功的条目并记录行号，读或解码错误进入 `LOAD_ERRORS`。普通启动没有统一检查这份错误后再启动。
3. 构造时数值对空串用默认值，`0` 按数值解析。普通布尔仅将去空白后 `1/true/yes/on` 解析为真，其余已提供文本为假。热加载布尔有更严格的真值和假值词表，Database 路径对保存值的布尔解析不先去空白，Automation 路径会去空白。热加载数值直接转换运行文件值，空数值会失败。列表按各自模型解析，空数组、缺字段和 `null` 依据字段处理。
4. 合并后重新计算 7 个开关。HR、PDM 文件库、LLM、SMTP 仅采用 `data/settings.env` 中的显式布尔，其他来源的同名开关被忽略。能管和 SSO 由必需字段是否齐备决定，魔盒由绑定的启用 SQL Server 来源及密码决定。数据库热加载在连接或绑定变化且无显式开关时重算 HR、PDM、魔盒。SMTP 热路径在主机或发件人变化且没有显式开关时重算。各条件详见字段表。生产模式要求显式选择 `sqlserver` 或 `demo`，开发下空模式派生为 `demo`。产线目录在任何模式都须提供，演示业务不代表已有配置可以缺失。
5. [docker_runtime.main](../../backend/app/docker_runtime.py) 正常启动时 import 配置供废弃告警使用，将原始 `PROCESS_ENVIRONMENT` 传给四个子进程，各自重新解析。Docker 角色是进程而非当前 Compose 四个应用服务。Web 的 `app.main:app` 经 `__getattr__ → _process_app → create_app → web_lifespan`；[Scheduler](../../backend/app/scheduler.py)、[Consumer](../../backend/app/worker.py) 和 [Automation](../../backend/app/automation_worker.py) 在各自 `main` 构造 Settings。四者复用 [build_runtime](../../backend/app/runtime/application.py)，准备运行目录、打开 PG 池、校验 Schema 与角色、外部源目录和各角色业务装配。Web 恢复下载与派发的执行态，后台角色沿用各自租约、心跳和恢复规则。
6. Compose 的 `env_file` 和 `environment` 先形成容器实际环境，宿主用于插值的 `.env` 与容器内应用读取的 `/app/.env` 是不同来源。当前 Dockerfile、.dockerignore 与离线挂载均不将宿主 `.env` 放入 `/app/.env`；挂载的 `/app/data/settings.env` 仍可覆盖容器变量，包括 PG 连接字段。麒麟 `start_kylin.sh` 进入实际安装目录，要求根 `.env` 存在，再以系统服务环境启动相同监督器。直接启动、现场挂载与旧版本须按实际证据解析。

### 2.2 管理入口、保存和消费

| 操作及授权 | 入口与契约 | 现行保存和使用 |
| --- | --- | --- |
| 系统设置的数据库、HR、PDM 和焊接连接 | `DatabaseView.vue`、`frontend/src/api/configuration.ts` → 管理员 `GET/PUT /api/v1/database/configuration`、`PUT /welding/configuration`。模型在 `services/database_configuration.py`，响应在 `models/configuration_contracts.py` | `DatabaseRuntime.save_configuration` 按 `X-Production-Line` 选择切割或焊接线，锁内合并来源、共享开关和焊接时区。两个区块改同一来源冲突则拒绝。留空密码按保存值/可用旧快照保留 |
| 多数据源管理和试连 | `DatabaseSourcesPanel.vue` → 管理员 `/api/v1/database/sources` 列表、单项、创建、更新、启停、删除、试连。契约 `DatabaseSourceRequest/Config/View` | `save_source/set_source_enabled/delete_source/source_for_test`。后端只以固定 `SELECT 1` 做连接测试，支持暂时测试禁用来源。试连无持久化，响应只给密码配置状态。绑定来源禁止删除或换引擎 |
| 产线管理 | `api/production_lines.py` 管理员 `GET/PUT /api/v1/production-lines`，`ProductionLineCatalog` 写入，`PublicLineCatalog` 返回。前端 `api/devices.ts` 读取目录；基准前端没有该 PUT 的调用者，焊接设置经数据库页间接改产线 | `save_lines` 禁止删除已有 ID，禁止改既有类型、物理 ID、机床号。现有代码允许经目录变更其他字段，并校验引擎、设备范围和启用关系。公开能力、首页、默认展示由目录投影 |
| 报表缓存、刷新 | `ReportCacheSettings.vue` → 管理员 `GET/PUT /api/v1/database/report-cache`，`ReportCacheConfiguration` 与 `REPORT_CACHE_FIELDS` | `save_report_cache` 覆盖四个键。候选构建时为相关范围发布统计缓存失效标记。刷新与缓存粒度见字段表 |
| 模型配置 | `ModelConfiguration.vue` → 管理员 `GET/PUT /api/v1/configuration/llm`、`POST /llm/models`，`LlmConfigurationRequest/LlmCatalogRequest` | `LlmConfigurationService._saved/save/models` 直接走文件仓储，模型读取外部 `/models`。已有密钥仅用于同一已保存地址。保存前准备候选，模型 ID 只在启用状态、地址和凭据匹配启动配置时热切换。地址、密钥或启用变化留待重启；视图分别返回保存和生效状态 |
| 自动化和邮件系统设置 | `AutomationView.vue`、`useAutomationConfiguration.ts`、`api/automation.ts` → 管理员 `GET/PUT /api/v1/automation/configuration`，`AutomationConfigurationRequest` | `AutomationRuntime.save_configuration` 锁内保留密码。扫描、计划、邮件调用通过 `snapshot` 或固定的 `settings_snapshot`；异步投递和日程对象本身由现有 PostgreSQL 仓储管理 |
| 配置诊断 | `ConfigurationDiagnosticsView.vue` → 管理员 `GET /api/v1/configuration/diagnostics` | `api.runtime.runtime_state` 在诊断路径采用已发布上下文。诊断比较磁盘目标、Web 和后台心跳中已发布的字段，以及 SQL 容量待重启状态。API 使用现有生成类型 `frontend/src/api/generated/types.gen.ts` |

[数据库路由](../../backend/app/api/database.py) · [产线路由](../../backend/app/api/production_lines.py) · [模型及诊断路由](../../backend/app/api/configuration.py) · [自动化路由](../../backend/app/modules/automation/routes.py) · [前端请求](../../frontend/src/api/configuration.ts)

`runtime_settings_store` 用进程内重入锁和按文件路径重入的跨进程 `settings_file_lock`。保存读取当前文件，保留其他键，单引号转义，拒绝 CR、LF、NUL。临时文件写入、flush、fsync、设为 0600 后原子 replace。两套 Runtime 用文件 mtime_ns、size、inode 感知重写。Database 以启动 Settings 加文件覆盖构建候选，Automation 以上次快照合并文件内热字段。Web 的 `api/runtime.runtime_state/request_automation_settings` 分别向请求固定上下文。Scheduler 的 `_schedule`、Consumer 的 `_heartbeat/_execute` 及焊接报告工序入口取 `database_context`。Automation 的 `_heartbeat` 读取数据库快照，`_automation_loop` 观察自动化 revision 并重算扫描到期时间，`EmailService` 固定单次发送的设置。在途保留引用。

### 2.3 已确认问题及保留边界

| 确认事项 | 源码与影响 | 设计处理 |
| --- | --- | --- |
| import 与显式入口交叠 | `config.py:17–25,67–81`。契约脚本 import 路由会进入配置模块，即使只构建 OpenAPI；PG 维护先执行 `Settings()`，解析业务构造校验可能先于其异常处理。测试 `conftest`/夹具需要控制环境或显式构造配置，修改环境与已捕获快照的时机不同。总监督器传旧环境给角色；`sqlserver_legacy` 子进程继承当前已改写环境 | 定义、加载、装配解耦。契约生成注入无 I/O 值，PG CLI 只加载连接参数。清点库及子进程原先隐式获得的环境键 |
| 文件是跨进程提交边界 | `runtime_settings_store.py:22–72`、`core/process_lock.py:54`。仅替换文件内容原子；`DatabaseRuntime.prepare` 在落盘前发布缓存失效，`publish` 在落盘后登记容量、复制自动化字段和更新快照。失败有机会留下缓存失效标记、文件目标和进程生效状态的差异 | PostgreSQL 事务内只写业务配置与版本，事务外装配和发布。沿用失败时持有最后有效快照与只读诊断 |
| 双重加载与故障语义不同 | `runtime/database.py:188,195,374,395`、`modules/automation/runtime.py:47,87,98`。两次 stat、两套转换和版本；LLM 配置还有直接文件读取。Database 将无效版本记为已观察，I/O 类错误可重试；Automation 对已取到的无效版本等到版本变化。运行文件删除后两者的回落基础分别是启动值和最近值，同一请求可分别固定两套配置 | 新入口用同一个有效快照和版本观察。以统一有界重试、可观测失败替代按文件形态分类 |
| 发布版本不等于资源已更新 | `runtime/application.py:153,222` 按依赖重建产线，复用部分 HR/PDM/派发；每次重建仍调用 `shared_reports`。SQL Client 按指纹复用，`SqlCapacity.register_sources` 锁槽数量保留启动值，待重启单独报告。MySQL 有退池和 checkout 等待，Registry 主要在进程关闭时关闭当前 clients；热更后的旧 client 有析构兜底，缺少操作级退役时点 | 保留定向重建、锁槽上限和已持有引用。定义快照引用释放后收池，在并发验证中证明旧池排空 |
| 验证分散且模型意图不同 | `Settings.__post_init__`、`parse_database_settings`、`AutomationConfigurationRequest`、`ConfigurationDiagnostics.target/validate_values` 各自解析部分规则，启动可接受的输入可能在热更或诊断失败。诊断以原启动环境重算，且 `load_line_catalog` 和 `configured_line_catalog` 视图不同，角色诊断未覆盖魔盒缓存等实际外部状态。`consistent` 判断角色间差异和可用性，不能替代每条目状态 | 复用同一类型化业务验证；保留 API 请求校验、来源与产线关联、冷/热策略。目标和角色实际版本各自读取，诊断保持无发布副作用 |
| 保密边界有待回归 | `configuration_diagnostics.fingerprint/observed` 把按 owner 计算的字段 HMAC 放入内部心跳；API 返回脱敏摘要。owner 与心跳同处状态库。`main.safe_connection_validation` 未单列 SMTP 保存路径，默认 422 序列化及 URL 中携带认证信息需在涉及配置路径用哨兵值验证。基准表中 URL、用户名与路径的现有契约有展示场景 | 新机制不生成对外凭据摘要；沿用合法连接元数据和配置状态，校验异常、URL、日志及错误报告须确保敏感值不外发。先以行为测试确认具体泄露路径和契约，再在相应阶段修正 |
| 历史兼容确有独立调用 | `warn_deprecated_environment` 是键名告警；`scripts/migrate_production_lines.py` 仍被旧版维护流程及测试引用，支持从 v1 设备目录构建 v2。 `configured_line_catalog` 在识别指定型材数据源时隐式补产线。SQL Server `legacy_tls` 是有效兼容能力 | 按现场版本选择迁移输入。迁移时保留可观测的型材实例和身份。旧 v1 转换归迁移边界，旧 TLS 保持驱动级配置 |
| Schema 与维护身份耦合 | `manage_postgres.main` 使用完整 Settings；`postgres_migrations.validate_schema` 要求 PG 18、精确迁移版本和结构摘要。Schema 提交以后执行单独的 grant。旧版即使只遇到新增配置表也会拒绝启动 | 独立部署加载及维护身份，新增 grants 与追加 Schema 一次提交或显式阻断直至权限核对。回滚必须让旧版校验通过 |

[文件存储](../../backend/app/services/runtime_settings_store.py) · [数据库 Runtime](../../backend/app/runtime/database.py) · [自动化 Runtime](../../backend/app/modules/automation/runtime.py) · [诊断](../../backend/app/services/configuration_diagnostics.py) · [连接注册](../../backend/app/database/source_registry.py) · [MySQL 池](../../backend/app/database/mysql.py) · [Schema 校验](../../backend/app/database/postgres_migrations/__init__.py)

直接读环境及文件的边界也纳入审查。`scripts/linux/update_offline_docker.sh` 用 `dotenv_values` 比较两个宿主文件中的 PG 键，无法确认旧容器/原生进程实际连接或当前业务配置。`migrate_production_lines.py` 显式读取 `dict(os.environ)`、旧目录和运行文件。`check_energy/check_welding/prepare_alarm_monitor/reconcile_cutting_completion_dates` 使用 `Settings` 或收到显式注入值。`sqlserver_legacy.py` 传子进程环境并为其设置局部 `OPENSSL_CONF`，查询和认证材料沿用私有 stdin 协议。LLM 的 httpx 默认使用环境代理/CA，Playwright 和驱动也有运行环境依赖；迁移检查 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY/SSL_CERT_FILE/SSL_CERT_DIR` 及现场驱动、CA、浏览器路径。存在仅因旧 `os.environ.update` 注入而有效的键时，应在部署启动层补齐经证实的运行环境。SSO 与魔盒客户端显式 `trust_env=False`，文件和能管的 urllib 使用自有代理处理。测试、CI 和前端构建环境属于其入口参数。报表缓存、PDF 指纹、运维日志文件存在独立 stat/inode 调用。

## 3. 目标架构

### 3.1 存储取舍

| 方案 | 事务与关联 | 适用性 |
| --- | --- | --- |
| 单行 JSONB | 更新一条记录并递增版本，源、线、显式开关和连接一起提交。类型、跨数组引用、物理别名和角色绑定由现有模型校验 | 当前通过管理员低频更新，全量加载已有使用场景，选择此方案 |
| 少量领域表 | 数据源、产线、共享连接及参数分别管理，PK/FK 可表达基础源引用，仍需校验同类设备范围和启停状态，读取多表需同一事务快照 | 适用于独立写入量上升或领域需独立授权；目前增加依赖表、事务参与者和版本汇合成本 |
| 关系型身份加领域 JSONB | 关系型表保证唯一 ID、源 FK，嵌套仪表/告警及稀疏参数用 JSONB。要同步全局版本并协调删除顺序 | 实际历史表用文本身份或指纹，强加外键会改变现有保留、禁用及历史读取规则；有明确按 ID 查询及独立写入需求时再评估 |

### 3.2 表、约束与默认值

在 `app_state` 追加 `business_configuration`。字段为设计约定，随新迁移一并进入 `VERSIONS`、`schema.json` 和最小权限授予。

| 字段 | 类型与约束 | 用途 |
| --- | --- | --- |
| `singleton` | `smallint PRIMARY KEY CHECK (singleton = 1)` | 固定单记录 |
| `revision` | `bigint NOT NULL CHECK (revision > 0)` | 初始化为 1，语义变化时在同次事务加一，相同有效值不递增 |
| `configuration` | `jsonb NOT NULL CHECK (jsonb_typeof(configuration) = 'object')` | 已校验的类型化对象，包含 sources、line_catalog、共享绑定和领域参数。数组顺序保持原语义，PG 对象键顺序不参与业务身份 |
| `initialized_by` | `text NOT NULL CHECK (initialized_by IN ('install','legacy_import'))` | 标明初始化来源，运行角色无权修改 |
| `verified_at` | `timestamptz NULL` | 初始化后通过运行角色与部署核验的时点，非空是切换完成标识；仅维护角色可设置 |
| `initialized_at`、`updated_at` | `timestamptz NOT NULL` | 初始化及更新时点 |
| `updated_by` | `text NOT NULL` | 管理员既有用户 ID，或维护入口的固定身份。保留字符串用于历史追查，无用户删除联动 |

一张表足够，暂不建配置版本历史表。当前 P1 迁移仅承诺保存旧值和一份受保护的迁移备份。配置对象承载 PostgreSQL 原生类型所对应的 JSON 布尔、数字、字符串、数组和可空项，不再将 JSON 转义为 dotenv 字符串。现有 Pydantic 领域模型继续验证唯一 ID、引擎、端口、停用引用、默认线、仪表范围、SSO 一对一和业务开关。无表间 FK。外部引用由锁内完整候选验证，已有业务记录仍可持久引用停用产线。启停和删除规则沿用当前 API，来源可删除须解除绑定，产线历史 ID 保留；配置记录禁止删除。

`report_schedules`、`report_definitions`、`database_monitors`、账号、SSO 请求、PDM 推送快照和任务状态已存 PostgreSQL，继续走原仓储。魔盒网关、凭据与机床地址由绑定的外部 `dbo.SYS_CONFIG` 管理。保留只读引用，不复制值到新配置表。配置中只存显式的四个开关覆盖值，可空表示派生，显式 false 保留。能管、SSO、魔盒的生效开关按现有条件派生。旧值迁移后对该版带默认值的业务字段完成物化；以后新增必需字段由版本化迁移填充，保证默认值调整有清晰的上线边界。

新装显式执行 `schema → config-init → status`，`config-init` 用经确认的生产清单或明确选择的演示种子。只允许经安装流程识别的新库初始化；有旧业务状态、旧配置痕迹或升级标记时走迁移流程。应用从 PG 读取已核验记录并检查必需字段；没有配置行、未核验、类型错误或依赖缺失时启动失败。

### 3.3 启动、保存、刷新

1. **启动。** 纯配置类型与代码常量无 import 副作用。部署入口显式加载部署允许的键，Docker 用实际注入环境，原生以进程环境覆盖根 `.env` 的部署键。启动凭据及访问参数不依赖 PostgreSQL 已存配置。旧运行文件中的部署键由升级工具迁到目标部署定义。由 `build_runtime` 复用各角色已有池，检查 Schema、运行权限及初始化标记，读取并校验业务配置，再装配角色所需服务。OpenAPI 生成使用显式轻量参数，维护连接工具只加载部署配置。保留四角色、PG 池预算、角色租约与任务协议。后续 Web + Worker 可复用同一仓储及每进程刷新方法。
2. **保存。** 现有管理路由和 Pydantic 请求负责授权、类型和容量。配置仓储以事务锁定单行，读取最新 revision 和记录，合并本次字段后验证整个候选，并拒绝运行角色更新未核验记录。密码遗漏与提交空串保留锁内当前值，维护导入里的真实空值与管理请求的空密码语义分别处理。校验来源绑定、复合变更和删除约束后原子修改记录、版本和更新者，提交后本地立即尝试装配。使用一个连接；涉及现有仓储的组合写才通过 `UnitOfWork`。外部试连、路径和资源操作放事务外。`ConfigurationSaved.path` 保留原类型，用稳定的配置位置标识替代旧文件路径；保存结果按已提交与已发布分别描述，保持现有结构、状态码分工及页面交互。提交后的装配失败必须返回或显示真实待生效状态，已有 `restart_required` 只表达确需重启，热装配失败使用现有诊断及 message。相同配置重复保存的效果幂等。连接断开造成提交结果未知时读取当前版本和预期字段后再判定，避免盲重写。
3. **检测。** 每个活跃进程每 5 秒至多查询一次单行 revision，建议启动相位错开，复用 PG 池。当前四进程空闲约 0.8 次轻查询/秒，后续两进程约 0.4 次/秒，不增加持久连接。Web 用 lifespan 内有界刷新，后台用已有循环时间点驱动；慢操作不得阻止其他空闲轮次检查。仅检测到新 revision 或已知失败待重试时读取整行，整行连同 revision 同一 SELECT；在进程内单飞构建并比较上次有效值，弃用过时候选，原子交换一份可供请求和各操作固定的快照。无变化只探测版本，正常请求不访问配置表。在库正常、轮询和构建按期时，其他进程约 5 秒加构建时间可见。积压或失败向诊断报告，按 5/10/20/30 秒有界退避，下一次成功有效替换后清除失败。
4. **热/冷语义。** 按现有白名单处理数据库连接、来源及线配置、报表缓存、自动化、SMTP、同服务方模型 ID。PG 连接及部署环境变化重启；已有业务冷字段继续取进程启动有效值，LLM 地址/凭据/启用与模型使用一致元组，SQL 容量锁槽设置及其他冷参数等待相应角色重启。持久热版本前进时仍可有冷字段待重启，用生效字段投影记录差异。以同次发布快照提供 Database/Automation 部件，避免旧 SMTP 与新连接的组合。消费循环只因其相关自动化字段改变而重算到期提示，配置总体版本递增不能反复触发日程扫描。报告及队列的各自操作边界在本阶段维持。
5. **资源与失败。** 保留按相关源、线、业务字段的重建矩阵。无关保存不重建产线、PDM 文件服务和邮件资源。直接连接客户端沿用现有访问边界；共享 MySQL client 按稳定连接配置复用，发布前候选不借用可被过早关闭的独占所有权。旧快照仍可开始该操作内部的首次 checkout。最后一个持有旧快照的请求/任务结束后，仅退役已不被其他快照使用的 client；退池等所有 checkout 返回后真正关闭。刷新失败保持最后已发布快照，记录清理候选资源、原因码、已观察/已生效版本与时间，下次有界重试。启动没有可用旧快照时失败退出。老历史数据读取、统计规则、SQL 容量和在途围栏按原机制运行。
6. **诊断。** 保存目标和进程已应用字段来自版本及实际快照；心跳用现有记录表达角色、应用版本、冷字段待重启、失败代码、脱敏状态。沿用现有 API 响应字段，字段匹配需要内部比较时使用由语义变化驱动的非凭据版本信息，避免将对密码可验证的摘要写入心跳。诊断读取不触发运行时发布，过期心跳、冷参数、SQL容量待重启、更新失败分开报告。现有 `CacheRevision` 是领域缓存失效机制，配置更新后只对相关范围按版本幂等触发，失败走有界重试。已经持有旧快照的任务可完成，用现有来源身份和版本保护其结果，配置提交与缓存文件刷新不构成原子事务。

### 3.4 凭据保护

应用状态库的启动密码、bootstrap 和 migrator 密码留在受控部署环境，现有角色分离继续适用。运行角色对新表只读和更新允许列，无初始化、删除、DDL 权限；维护身份可初始化，从数据库实际角色核验授权。备份账号按既有流程与应用角色分离。业务字段包括外部数据库密码、能管密码、SSO 客户端密钥、LLM Key、SMTP 密码、文件 HTTP Authorization/Cookie。对配置对象、PG WAL、逻辑备份及升级副本按凭据材料限制访问。

基线采用现有数据库权限、主机/卷访问控制和受保护备份，不增加应用解密密钥。数据库跨主机部署时按现场既有传输和证书策略核对，备份写入受限且可恢复的加密介质。魔盒凭据沿用外部库授权和运行缓存。前端表单仅接收新提交凭据与存在性标记；数据源用户名和连接元数据按现有业务契约展示，具有凭据语义的 URL 片段、文件服务 headers、异常输入、认证码与文档附件内容不进入 API 错误、日志或诊断。迁移等价比较可在受限进程内部直接比较值，输出只含检查结果、字段名或计数。PG 详细 SQL 参数日志、shell xtrace、容器启动清单及进程环境输出均纳入现场检查。应用层加密仅在现场备份/DB 读权限模型不能接受可恢复明文时另行审定，需先建立独立密钥保存、托管恢复和轮换演练。

## 4. 现有部署无损迁移

### 4.1 现场采集与预检查

迁移输入来自目标服务器。采集分两次，首先在旧应用仍运行时预检，最终在配置入口冻结后采集并封存。使用固定现场包版本和发布文件哈希选择旧解析规则，默认支持本基准的 schema_version=2。工具读取范围限定为现场应用、维护数据库和相关运行文件。配置采集是只读操作，写入时只生成本机受保护的升级备份。

1. **确认目标。** 记录旧镜像实际 ID/摘要、启动参数、运行角色、PID 与进程启动时间、Compose project/service 标签、实际容器和用户、反向代理、监听端口、本机部署目录、绑定挂载和卷名。固定当前 PG 数据库身份、主版本、实际连接角色、Schema 版本和权限。现行 app 可能与独立旧角色服务并存于不同历史拓扑。先核实现场实际清单。
2. **捕获原始进程环境。** Docker 以旧容器 ID 获取引擎提供的实际环境，程序直接消费结构化结果。每个旧角色的初始环境从可访问的 Linux 进程启动环境读取，并按 PID、启动时间、可执行文件和代码目录确认身份；对本基准，监督器原样传初始环境，旧容器配置可用于交叉核对。若角色另经服务包装或有独立环境，逐一采集。原生使用实际服务进程和监督器的初始环境，核对服务管理器、EnvironmentFile、工作目录、部署包路径和用户。由现场授权的维护进程只读访问，数据经直接管道/内存进入采集器，绕开终端输出、shell argv 和普通日志。进程环境捕获失败时，只有实际旧启动器或可信的旧部署定义能重现且通过各角色生效校验，才能继续。正在运行的容器环境优先于宿主当前 `.env`；后者另存用于回滚和核对部署映射。
3. **捕获进程实际文件。** 从角色所见的代码根和卷读取 `.env`（有则读）、`data/settings.env` 与该版本认可的旧目录。现场 Docker 宿主 `.env` 作为 Compose 输入另存，不能补进容器内不存在的路径。对仍用 v1 的部署先用其实际旧版本和受支持的产线升级路径建立有身份核对的 v2 快照；`scripts/migrate_production_lines.py` 中生成 ID、后缀和继承只供该版本使用。已存在 v2 时禁止再次生成或用 v1 覆盖。基准应用已有 PG 状态库且不接收旧 SQLite 库。更早的 SQLite 安装需按其旧发布路线单独迁移后再进入本流程。
4. **重放旧语义。** 隔离进程用采集输入复现该旧版的合并、插值、布尔、数字、空值和类型转换，再应用旧版热/冷与派生规则。以受控方式读取现有管理员诊断和各角色实际心跳，比较已发布值及保存目标；内部可复用旧诊断比较算法，凭据和比较摘要只在工具内处理。以实际配置为生产基线。若根 `.env` 启动后已更改、运行文件无效、旧角色分歧或存在待重启值，需找回可信的启动输入并解释差异；待生效值单独保全，现场在维护窗口明确批准应用它们并重启旧版重新采集，或先修复待生效配置后重做预检查。任何无法同时解释的已保存/已生效差异阻断切换。尤其要分辨 API 返回成功的保存目标与旧 LLM 仍在使用的服务方。
5. **检查并生成计划。** 输出来源路径类别及可读状态、字段数、来源及产线分引擎/类型和启用计数、缺失项和无效项名称、关联检查计数、实际部署映射校验结果、目标 PG Schema/权限/初始化状态、是否具备执行条件。分类报告历史迁移识别的字段、已证明忽略的字段、确认为运维/第三方工具读取的变量、可能影响业务的未知变量。未知同业务前缀、历史版本不匹配、有效来源内容无法重放、当下配置无法验证、无法保留路径或数据关系时阻断。OS/CI 无关环境不阻断。值、完整连接信息、凭据摘要及带密钥文件的散列均不进入报告。
6. **关闭竞态。** 维护入口使用现行主机升级锁和受控入口维护窗口。冻结管理保存，停止接收新请求和回调，等待在途结束，记录 SMTP/派发未知结果；采集最终文件时沿用旧版文件锁或在所有旧写者停机后读稳定文件。退出旧进程前保全其原始环境，停机后核对最后文件与预检输入同一有效配置，差异触发重新评估。以旧实例 ID、部署身份和受保护备份清单绑定采集批次。任何旧进程已被重建且无法找回原环境的情况停止迁移。

### 4.2 转换及等价性门禁

| 核对项 | 比较准则 |
| --- | --- |
| 字段、类型和来源 | 用附录映射逐项生成候选。保持缺失与空串、空数组、null、数值 0、显式 false 以及取默认值的差异和业务结果。已保存有效的旧值保持原义，管理端输入的空密码只表示保留。对 v2 目录保留顺序、大小写和显式空值语义 |
| 凭据和地址 | 在受限进程比较原字段与新仓储读回的原值，验证密码、Key、Token、Cookie、SSO 密钥、服务地址、认证账号、TLS及超时。既有应用接受的边界值与新模型不兼容时给出字段原因，现场确认后重新验证。转义、非 ASCII 和复杂密码经真实 dotenv/JSONB 往返验证 |
| 业务 ID 与资源 | 对比全部来源 ID、`source_key`、线 ID、物理设备、生产组、机床号/别名、仪表、焊接设备范围、默认线，以及 HR、PDM、魔盒、BM 对应的来源。保留 `configured_line_catalog` 已合成的型材 ID；在显式线与合成条件冲突时保留旧实际选择并验证。保留原模型序列化顺序计算的 source fingerprint 和 connection_identity，避免旧快照、分析和队列因新 JSONB 键顺序或加密实现而换身份 |
| 派生和启动装配 | 对比实际选择的演示/正式模式、能力可见性、四种显式覆盖、其余三种派生、LLM active tuple、SMTP TLS、告警与能耗边界、报表缓存 0 和刷新下限、SSO 绑定和会话策略、文件模式及实体目录。按旧应用实际 PDM 有发布快照/SQL Server/Mock 投影比较查询、下载或派发所见目录 |
| 业务数据关联 | 核对候选 scope 与旧报告/任务/确认/告警/自动化计划与投递记录等样本。既有历史表中的逻辑关联、旧来源指纹和停用线可读。历史孤立项沿用旧版处置，报告新增或无法解释的不匹配；不猜新 ID、不重置任务 |
| 外部运行 | 受授权的只读探测复用已存在的 `SELECT 1` 与非写入验证，连接检查放 PG 事务外。SMTP、LLM、回调和派发需验证网络/认证时以受控应用探针或隔离测试位置进行；现有未知结果不补发生产邮件、不重派发。不通过临时调整开关来伪造迁移通过 |

### 4.3 一次性维护工具

拟扩展 `scripts/manage_postgres.py` 作为公共维护入口。采集器可以用目标服务器的 Docker/系统服务接口，旧规则解析只在独立的维护模块运行。下表命令为设计名称。

| 动作 | 事务与输出 |
| --- | --- |
| `config-precheck` | PostgreSQL 只读一致快照核对旧身份、状态及 Schema；旧输入只读。输出脱敏清单、是否允许继续和阶段码。可在旧角色运行时执行 |
| `config-init` | 仅显式全新安装；配置清单或受批准的演示、Schema 权限及业务空库条件齐备才提交待核验记录，继续用 config-verify 放行 |
| `config-migrate` | 全部业务进程停机并核验无有效租约，读取封存输入，事务内复用维护锁并检查真实角色、目标身份和标志。写入完整配置和初始版本，用同一事务的新版解码器读回并比较等价性。通过才提交待核验记录，verified_at 为 NULL，业务不可用。源输入和外部 I/O 在事务外。任一异常回滚，失败码与字段名脱敏 |
| `config-verify` | 提交后使用实际运行角色及新版解码器读取待核验记录，检查前节矩阵及部署键。通过后维护角色在同一维护锁下、按所验证 revision 条件设置 verified_at。一次失败保持未核验，所有业务进程拒绝启动。已生效记录的日常核验只读 |
| `config-export-legacy` | 回滚专用，读取冻结后的当前配置版本并生成旧版可读输入，先以旧解析器做往返等价验证。导出不应用配置，只写受保护备份。兼容性需要在切换前对目标旧版本演练 |

执行权限用数据库 `current_user` 与既有运维角色确认，输入携带旧部署身份。初始化仅允许空表。若存在待核验记录，返回其阶段和版本，继续原批次验证。命令退出区分预检拒绝、转换失败、等待验证和已核验，无凭据输出。若已核验，返回“已初始化”和当前版本，重复执行不覆盖配置。禁止用 upsert 覆盖记录。并发维护通过运维锁、PK 和事务保护。提交结果未知时先查询记录、版本和 verified_at。预检为只读。只有完整配置通过锁内比较及提交后核验才可生效。运行进程检查 Schema、核验标识、有效配置和权限，启动失败时保持数据库现有业务数据。待核验候选若确认有误，维修路径须先归档，锁内确认 verified_at 仍为 NULL、版本仍为初始化版本且无业务角色生效，再由显式维护动作移除该候选并重新预检。已核验记录适用正式回滚规则。

### 4.4 备份、切换和现场验收

1. 现场预检通过后，保留旧镜像/离线包、真实 Compose 项目与参数或原生服务定义、反向代理、实际环境、必要的外部路径与凭据依赖。备份目录 0700、文件 0600、访问受限；凭据通过本机保护的文件/介质保存。旧镜像和旧代码挂载须配套保留。
2. Docker 按现场 project 名绑定原有应用容器和 PG 服务。基准 Compose 名 `cutting-report`，含 `cutting_data:/app/data`、`cutting_reports:/app/reports`、`cutting_logs:/app/logs`、`postgres_data:/var/lib/postgresql`。实际卷默认带项目名前缀，现场用已有容器挂载核对。保持实际 DB 名、连接、端口映射、代理、文件下载/派发/报表目录及访问方式。禁止 `down -v`，保持 PG 存活。配置采集和维护容器不交给新增依赖重建 PG。
3. 冻结设置并停旧四角色，包括已有单独角色服务或原生托管服务。旧版仍运行时可准备备份；最终一致备份以停机为界，使用 `pg_dump -Fc`、`pg_restore -l` 核对，再保护 roles/grants 恢复素材和完整 data/reports/logs 及指向源文件的现场挂载/目录。验证备份能在隔离 PG 恢复。业务数据包含用户、会话、权限和审计、工人确认和生产数据引用、历史报表与文件、AI 结果、告警、能耗、PDM、派发、日程/投递、各任务及运维状态，升级对现存表使用原数据。
4. 指向原 PG 执行追加 Schema Migration，完成 ACL 并验证，再执行一次性业务配置转换与等价性校验。Bootstrap/维护角色的凭据从部署环境显式取得，避免旧 `settings.env` 对维护账号产生高优先级覆盖。确认所有新进程看到同一初始化状态；迁移失败不启新版本。
5. **在线 Docker** 构建/保留新旧镜像后用相同 Compose project 和实际挂载运行维护子命令，只启动新 app。**离线 Docker** 校验实际依赖镜像、包清单与绑定挂载后用在线等价的现场采集步骤增强 `update_offline_docker.sh`；不能只比较新旧两份 `.env`。`start_offline_docker.sh` 的 PG status 门禁要纳入配置已初始化与验证状态。**麒麟原生** 固定工作目录、旧服务用户、反代和文件所有者；以同身份核对原部署的有效运行路径，迁移后用原服务管理。便携包的 `.env.deploy` 可能成为解包后的 `.env`，不能用来覆盖旧部署源，也不能将采集文件加入打包。日常升级已经存在有效配置时只做备份、版本相关 Schema 和现有配置装载，无旧文件重导入。
6. 服务启动后检查 4 角色、PG 状态、实际配置状态和待重启提示，核对配置版本、源/线计数及一组旧身份数据。按现场启用功能核对登录/原会话、HR/SSO、切割/焊接/型材报表、能管、告警、LLM、PDM 查询和推送、文件及派发/回调、SMTP 与自动化执行。安排隔离或受控外部探针，避免重复发邮件或写生产来源。只读历史与文件完整，启停选择与现有账号关系正确后验收。归档敏感备份并按现场保留周期保护；旧文件转为受保护的备份。

## 5. 回滚与恢复

| 停在哪一步 | 回滚或恢复 |
| --- | --- |
| 采集或预检失败 | 旧角色仍以原配置运行。保全异常清单，找回可信输入并重新预检 |
| Schema 没提交 | 事务回滚，核对旧 Schema 摘要、权限和数据。应用恢复前验证旧启动状态。若 Schema 已提交而单独 GRANT 失败，保持停机并补授权、校验，或按下述兼容回退。PG 状态不明确时先判断提交结果 |
| 配置迁移失败或等价性不通过 | 事务无已提交配置时可修正输入重试；若初始化已提交而后续运行验证失败，保全整个 PG 和版本标识，修复校验、权限或装配再验证。禁止删除标记后盲目重导旧文件 |
| 新版启动失败、尚无新增业务状态 | 对比停机恢复点，包含启动恢复、计划入队和外部副作用。一致时可从同批备份恢复至经验证的旧状态；优先限定为本配置迁移的精准回退，业务表及文件原样保留 |
| 新版已写业务状态或管理员已保存 | 冻结并停所有新版角色，备份最新 PG、实体文件、配置版本和外部未知结果。导出最新可表示的业务配置，用旧解析器和启动装配验证有效值，包含空值、显式关闭、已禁用线、连接设置、现有外部绑定及部署根目录。按照旧 dotenv、实际部署和管理开关来源规则写入受保护回滚输入。保存后仍未生效的冷配置需显式核准，重启可能使其生效。新版值无法映射，或存在业务 Schema、序列化、队列协议、外部结果状态不兼容时，留在新版做前向修复，或者先完成保留增量的数据兼容方案再回退。不得无条件覆盖最新数据库或文件 |

**精确 Schema 回退门槛。** 本次配置发布独立且追加配置对象。拟由 `manage_postgres.py config-rollback-schema` 调用精确回退工具。后续交付必须为受支持的旧版提供停机、事务化且断言前置状态的独立回退工具并演练：保存新配置行及版本元数据、回滚新建的配置对象与本次专用迁移登记，保证旧业务表、其他已发布迁移和队列数据仍原样存在，最终以旧工具实测结构、校验和及权限完全匹配。降级脚本执行结果和归档批次进入维护审计记录，正常应用与数据库迁移入口不接受随意删标记。如果切换时另做了业务 Schema 升级或者旧列枚举与新版数据不兼容，此清理路径不能证明安全，采用前述兼容处理。任何线上验证失败先保持维护状态和保护最新数据。

**回退后再次升级。** PG 中原配置对象存在时沿用已提交标记，旧采集包永远不能覆盖。执行过精确回退且对象已归档时，重新升级要求新的旧应用采集及当次校验凭证；旧回滚输入可能在运行期间又被管理员更新。用新数据计算配置，保留旧归档供核对，发布工具拒绝误用前一批备份。回滚后用实际生产入口验收登录、关键查询、任务可读性和外部副作用状态，再恢复访问。

## 6. 旧机制退役与复杂度

| 机制 | 现有调用证据 | 目标 |
| --- | --- | --- |
| import 读盘、`os.environ.update`、`PROCESS_ENVIRONMENT/LOADED_ENVIRONMENT/LOADED_SOURCES/LOAD_ERRORS`、`_environment` | `config.py`、`docker_runtime.main`、两 Runtime、诊断、测试 | P2 改为入口注入，保持旧行为有独立兼容加载器。P4 删除业务进程对旧来源的依赖。进程环境仅由启动配置加载或子进程边界读取 |
| `data/settings.env` 正常读写、`runtime_settings_store.py`、`read_runtime_env/write_runtime_env/runtime_settings_lock` | 数据库 Runtime、自动化 Runtime、LLM、旧产线 CLI | P4 删除运行读写。旧版捕获与回滚可在独立维护源码使用等价读写；保留运行时线程内快照发布锁 |
| `settings_file_lock`、mtime/inode/size | `process_lock`、两 Runtime、LLM、旧产线 CLI | P4 拆除运行配置锁及两套文件版本；末个旧 CLI 调用移出应用后移除配置锁包装。保留 `FileLock` 的 SQL 容量、Web 单实例、PDF/LLM/快照、下载清理、运维日志用途。派发保护依赖原有 PG 仓储、幂等与 Web 恢复边界，随业务保留 |
| `DATABASE_SETTINGS`、`HOT_SETTINGS`、诊断重新 parse 目标 | `runtime/database.py`、`modules/automation/runtime.py`、`configuration_diagnostics.py` | 白名单的业务语义进入显式热/冷比较，去掉两种文件配置解析和互相 apply。数据库 Runtime 保留服务装配与资源管理，Automation 保留现有业务服务及 operation settings 引用 |
| 三个业务 JSON env、旧覆盖链及废弃项 | `config.py`、`configuration_sources`、`device_config`、`migrate_production_lines.py`、配置模板 | 从应用运行和新部署模板移除，类型化对象沿用关联验证。原生根 dotenv 部署加载保留；旧值合并及 v1 转换留维护边界。旧告警保留至设计支持的旧版本过渡结束 |
| 容量、旧 TLS、派生、缓存和外部恢复 | `core/sql_capacity.py`、`sqlserver_legacy.py`、`settings_for_line`、`modules/reports/cache_revision.py`、现有仓储 | 保留必要强约束、业务隐含身份和退役资源保护。配置文件版本退出后，独立报表失效与 PDF 文件版本仍服务其本职逻辑 |

旧迁移工具按仍需接入的旧发布代际保留，支持范围和版本写入升级说明。已完成现场迁移、受支持升级基线均在 PostgreSQL 配置之后且已结束回滚窗口时，移除工具中不再使用的旧解析、文件写入及旧模板。受保护备份依据现场保留要求处理。

| 维度 | 基准 | 目标 |
| --- | --- | --- |
| 权威来源 | 业务三层外部输入加代码默认值，另有派生和两个热分支 | 部署独立加载，业务一条 PG 权威记录。代码默认值用于显式初始化和有版本变更 |
| 读写路径 | 一种顶层 dotenv 合并、两种热读、LLM 直接读，三组管理写入 | 一次类型化加载和一个事务仓储写入口，保留多个领域 API |
| 一致性 | 重入线程+文件锁，两套文件 stat 版本，诊断再解析原始输入 | 一个 PG 行锁、一条版本、每进程一次有界刷新和发布；诊断用已发布快照 |
| 模块与维护 | `config.py`、解析器、文件仓储、两个持久化 Runtime、诊断与 LLM 文件路径共同维护 | 纯类型及部署入口、一个业务配置仓储、一个共享的进程快照刷新入口。文件仓储及自动化配置持久化 Runtime 可删除或缩减为调用现有快照。旧解析仅维护期使用。移除运行时文件来源复盘、锁和多个 stat；保留领域资源构建和生命周期 |

## 7. 后续分阶段实施

| 阶段 | 目标、范围与代码出入口 | 前置依赖及数据库/部署影响 | 验收与回退 |
| --- | --- | --- | --- |
| P2 配置初始化治理 | `config.py/configuration_sources.py` 去 import 读盘及环境修改，增加显式加载和来源对象，更新 `main/runtime/web/docker_runtime/scheduler/worker/automation_worker`、SQL TLS 子进程及五个维护/探测脚本、诊断与契约生成。当前文件持久化和解析语义保留。按入口和文件兼容两个子任务拆分 | 先核对依赖代理、证书、驱动和 CLI 环境，及 PG CLI 使用专用部署配置；无 Schema 变更 | 子进程 import 与角色启动行为、CLI、OpenAPI 及旧 dotenv 等价，回退该版本代码即可使用同一配置和 Schema |
| P3 PG 配置存储与维护 | `postgres_migrations` 增一版和签名，新增薄配置仓储及一次性采集/转换/验证/回滚维护模块，接入 `manage_postgres.py`、授权脚本及隔离集成用例；拆为存储/权限和迁移/回退两个任务 | 依赖 P2；P3 准备阶段在隔离库演练实际旧版，未接入正常应用升级前，生产不应用新 Schema。需现场身份采集设计评审 | 真 PG 事务、权限、全新安装、已存在库、导入幂等和精确 Schema 回退通过。P3 如单独发布维护工件，要标明只能在停机后的 P4 版本切换中应用追加版本 |
| P4 切换与退役 | `runtime/application/database`、自动化及邮件调用方、`api/runtime/database/configuration/production_lines` 和 LLM 配置走新仓储，诊断与心跳改用已应用版本。删除运行文件仓储和配置锁 wrapper（迁移 CLI 移出后）、双 stat/识别逻辑，更新三个部署入口、Docker/离线打包和文档。按服务发布与诊断、管理写入、部署切换与退役拆分 | 依赖 P3 的权限、等价校验，以及旧版本可重放与回滚经过演练。P3 Schema 与 P4 应用在同一生产停机窗口按顺序应用，四角色按原入口和数据卷运行 | 角色生效、无变化不重建、失败留旧快照、并发与在途、API 无契约变化以及三种部署实际升级通过。按第 5 节停机回退 |
| P5 完整验收 | 复用 PG 集成、契约、桌面 Vitest/Chromium、离线命令和原生演练。记录旧版升级、新装、日常升级、回滚以及业务数据校验 | 依赖 P4，使用隔离 PG 18 与结构真实的旧配置和业务数据，新引入快照的部署经过现场批准再执行 | 第 8 节门禁通过后形成版本基线；生产恢复按是否出现新增状态选择精确回退或前向修复 |

按非生成文件不超过 30 个拆交付。每个子任务先查调用方及相关回归，再应用仓库静态门禁。进程合并、重新分配 SQL/HTTP 资源预算或优化共享池不纳入配置专项。

## 8. 测试与验收

后续实现按现有 pytest、真实隔离 PG、API 契约与 Vitest/Chromium 验收。P1 是源码审查和设计交付。

| 场景 | 实际行为及扩展位置 |
| --- | --- |
| 显式加载 | 在隔离子进程以可观测的文件访问和环境前后状态验证普通 import 无业务 I/O、无环境变更、无 PG 连接；显式入口加载正确角色的部署配置。覆盖缺失、空、0、false、无效布尔、派生、插值优先级与污染。沿用 `test_settings_boundary`、`test_external_configuration`、`test_api_contract_generation` |
| 从旧版升级 | 固定实际旧版本镜像/源码和 PG 18 Schema，在旧版管理 API 逐步保存多个源、线、焊接、LLM、SMTP（含空密码）。预置旧报表、用户/确认、PDM、告警、能耗、分析、队列、自动化计划和邮件状态及可校验文件。按真实停机、备份、Schema、迁移、验证、启动执行。新 API 查原有 ID、统计、状态及文件可用性。以 `postgres_fixtures.py` 和 `test_postgres_migration` 扩展，不能只用新装 |
| 输入变体与幂等 | 独占 `.env`、仅进程、仅 settings、混合覆盖、宿主值与容器不一致、旧版本字段并存、空串、中文/特殊密码、坏格式、引用冲突、历史源身份。真实 PG 注入事务失败，保证无部分行或标记。重复迁移和管理员保存后重试均保留记录。试验旧解析与新类型结果及哈希输出脱敏 |
| 热加载与生命周期 | `test_runtime_settings_consistency`、`test_database_runtime`、`test_database_source_clients`、`test_automation_runtime`、`test_configuration_diagnostics` 扩展到同一 PG 多角色。管理员并发保存不同/相同字段，保留最新空密码值。未变化不重建，更新后新操作获得新快照，旧任务仍能首次或继续使用旧 client，排空后才退池。失败保持上次快照、控制重试频率，诊断区别观察和生效，验证冷 LLM 切换、SQL 锁槽及来源历史兼容 |
| 功能与契约 | 数据源/切割/焊接/型材、模型、自动化及 SMTP、PDM 推送与文件、SSO 和回调权限、报表历史查询及 cache 0 语义。用现有集成、契约生成及 `database-sources.spec.ts`、`settings-forms.spec.ts`、`automation-settings.spec.ts`、`configuration-diagnostics.spec.ts` 和桌面 E2E。验证禁用态和操作结果，响应、日志、心跳及导出使用哨兵秘密验证脱敏 |
| 三种部署与恢复 | 扩展 `test_deployment_commands`、`test_offline_upgrade_script`、`test_postgres_maintenance` 和现有包验证，用真实 Compose 卷、旧镜像、系统服务、PG 权限与部署产物演练。验证新装、老版升级、日常升级、启动拒绝、备份恢复及迁移后保存再回滚，旧工具真实通过 Schema 检查，且新产生的业务状态和文件仍可读取 |

代码阶段通过项目要求的 Ruff、Pyright、ESLint、TypeScript 静态门禁和涉及变更的 CI。P5 用定向跨角色集成和真实升级覆盖跨模块风险。现场生产数据仅在目标服务器以保护方式处理。

## 9. 待确认的现场条件与设计决策

- **版本跨度与标记。** 核对实际旧镜像、独立服务及 Schema 版本，确认是否均为统一 v2 目录。决定 v1 工具支持代际和退出时点。设计中的停机后版本回退必须以现场实际旧版通过结构校验为验收。
- **配置漂移。** 现场旧角色有无待重启冷参数、宿主 `.env` 是否与实际容器环境一致、代理和 CA 是否只经旧 import 获得、外部挂载路径是否随包更新。存在漂移时以现场输入和诊断证明等价后再切换。
- **边界安全。** 现场能否按方案限制 PG、WAL、备份和升级归档的访问，决定是否另行实施应用层加密；配置凭据与所有相关错误路径的脱敏由 P2–P4 行为测试核实。外部表与反向代理的权限和连通性在现场预检。
- **从保存到实际应用。** 5 秒刷新预算、失败后重试和冷字段待重启语义在 P4 负载及故障演练中验收。已停用资源继续服务在途操作的时长按现有操作期限管理。
- **分发。** 仓库文档索引收录本 P1 方案，放行 Git 白名单。现行发布 ZIP 由 `scripts/build_docker_package.py:FILES` 逐项列举，镜像排除 Markdown。待方案批准、维护命令落地后再把相应部署手册加入发布物，避免候选操作被当成线上命令。

## 附录 A　配置字段清单

### A.1 67 个应用环境键

每行默认值取 [Settings 声明](../../backend/app/config.py)，表示字段没有配置时的值，类型为实际使用类型。来源及写入列的缩写如下。

- `环境` 是部署写入，经运行文件、进程、根 dotenv 和默认值的优先级解析。目标为 **A** 的键使用现场最终值重建部署输入；目标为 **B** 的键将有效类型化值导入 PG。表中标记的页面/API 会另写入运行文件，直接手工修改也服从对应冷/热规则。
- `库页` 来自数据库/焊接连接保存，`源 API` 包括数据库页数据源面板，`线 API` 是产线 PUT 及焊接相关保存，`报表页` 是报表缓存设置，`模型页`、`邮件页` 分别保存 LLM 和 Automation/SMTP。路由和模型见第 2.2 节。
- **A** 部署，**B** 业务持久化，**C** 凭据及认证材料，**D** 内部参数，**E** 派生，**F** 旧入口。敏感性独立，表内 C 标记的字段须保护，连接元数据及内网地址也按现场访问控制管理。URL 若已有用户名、查询 Token 等内容，以敏感值处理。
- `冷` 指重启该进程生效；`热` 指新操作边界载入。结构化条目及默认项按 A.2–A.4 展开。读取简写相对 `backend/app`，同组给出直接业务消费位置。目标 B 的字段均保留现有可配置业务语义并退役旧 env 入口，目标 A 保留部署输入。只有 E 的条目重新派生，带 B/E 的条目导入显式覆盖值。

| 配置键 | 类型、默认值 | 当前读取、用途及约束 | 当前来源/写入及生效 | 目标与迁移 |
| --- | --- | --- | --- | --- |
| `APP_ENV` | string `development` | `main.create_app` 控制 API 文档；`Settings.__post_init__` 生产模式必填 | 环境，Docker 固定 production；冷 | A |
| `APP_TIMEZONE` | string `Asia/Shanghai` | `api/auth`、`scheduler`、`worker`、`automation_worker`、`modules/reports/cache_policy`；时区，Compose 也映射到 TZ | 环境；冷 | A，保留统一部署时区，产线时区仍随线迁移 |
| `APP_VERSION` | string `0.1.0` | `main.create_app/health`、`modules/reports/archive`，服务/报表版本 | 环境；冷 | A，版本沿实际发布 |
| `APP_DATA_SOURCE_MODE` | enum string `""`，缺省有效 demo | `runtime.database.validate_sources`、切割装配及 health；`demo/sqlserver`，生产显式 | 环境/库页；热 | B，有效模式原值，生产初始化需显式 |
| `APP_CORS_ORIGINS` | tuple[string] `["http://localhost:5173"]` | `main.create_app` 跨域中间件，逗号拆分去空项 | 环境；冷 | A |
| `PRODUCTION_LINES_JSON` | 目录 JSON string `""`，缺失装配失败 | `device_config.load_line_catalog`、`runtime.database.configured_line_catalog` | 环境/线 API/焊接库页；热 | B，A.3 对象迁移 |
| `WORKER_SOURCE_KEY` | string `""` | `runtime.application` HR SQL Server；绑定校验 | 环境；热加载运行文件键 | B，保留源 ID |
| `FILE_SOURCE_KEY` | string `""` | `runtime.application` PDM 文件索引和统计 SQL Server | 环境；热加载运行文件键 | B，保留源 ID |
| `DISPATCH_SOURCE_KEY` | string `""` | `runtime.application` 魔盒 SYS_CONFIG SQL Server | 环境；热加载运行文件键 | B，保留源 ID |
| `DATABASE_SOURCES_JSON` | 数据源数组 JSON string `"[]"` | `DatabaseSourceRegistry`，外部连接及配额 | 环境/源 API/库页；连接热、配额冷 | B+C，A.2 数组迁移 |
| `POSTGRES_HOST` | string `postgres` | `database/postgres.PostgresDatabase` 状态库地址 | 环境；冷 | A |
| `POSTGRES_PORT` | int `5432` | 同上，TCP 1–65535 | 环境；冷 | A |
| `POSTGRES_DATABASE` | string `cutting_report` | 同上及 Compose PG 初始数据库 | 环境；冷 | A |
| `POSTGRES_USER` | string `cutting_app` | 同上及 `manage_postgres` 维护身份守卫 | 环境/Compose 角色覆盖；冷 | A，运行与维护身份分离 |
| `POSTGRES_PASSWORD` | secret string `""` | `PostgresDatabase` 状态库认证；Compose 也用于 PG 首次运行账号初始化 | 环境；冷 | A+C |
| `LEADERSHIP_REPORT_CACHE_SECONDS` | int `600` | `modules/reports/cache_policy.report_cache_seconds`、切割领导月报；非正有效 300 秒 | 环境/报表页；热 | B，原数值 |
| `LEADERSHIP_REPORT_HISTORY_CACHE_SECONDS` | int `86400` | 同上，历史周期或快照 TTL；非正有效 86400 秒 | 环境/报表页；热 | B，原数值 |
| `LEADERSHIP_REPORT_RECONCILE_HOUR` | int `2` | `modules/cutting/leadership_refresh` 每日对账小时，诊断要求 0–23 | 环境；冷 | B |
| `REPORT_DATA_CACHE_SECONDS` | int `600` | `modules/cutting/service`、`modules/reports/snapshots`、`modules/energy/client` 等查询缓存和快照；沿用各调用方 0 值策略 | 环境/报表页；热 | B，保留 0 |
| `REPORT_BACKGROUND_REFRESH_SECONDS` | int `300` | `worker`、切割/焊接快照与调度周期；共享 `report_refresh_seconds` 下限 30 | 环境/报表页；热 | B，保留原值和各消费端下限 |
| `ENERGY_API_ENABLED` | bool `false` | `configuration_sources.resolve_external_settings` 用有效地址、账号、密码派生；`settings_for_line` 还需仪表绑定 | 经派生；冷 | E，根据迁移的连接与产线重算 |
| `ENERGY_API_BASE_URL` | string `http://10.147.0.38:10091` | `modules/energy/client` 只读接口地址，空串影响派生 | 环境；冷 | B |
| `ENERGY_API_USERNAME` | string `""` | `EnergyPlatformClient` 登录账号，trim | 环境；冷 | B+C |
| `ENERGY_API_PASSWORD` | secret string `""` | 同上，保留认证值 | 环境；冷 | B+C |
| `ENERGY_MAX_GAP_SECONDS` | int `300` | `modules/energy/tasks` 旧采样区间允许最大缺口；新采样规则另用常量 | 环境；冷 | B |
| `WORKER_DATABASE_AUTH_ENABLED` | bool `false` | `runtime.application`、`modules/auth/worker`，需有效启用且有密码的 SQL Server，或运行文件显式值 | 库页/运行文件显式，否则派生；热 | B/E，可空覆盖，保留显式 false |
| `WORKER_DATABASE_SESSION_CHECK_SECONDS` | float `60` | `modules/auth/worker` 会话复查间隔 1–3600 | 环境；冷 | B |
| `WORKER_DATABASE_AVAILABLE_VALUE` | string `"1"` | `modules/auth/worker` HR 在职状态值，trim | 环境；冷 | B |
| `FILE_DATABASE_ENABLED` | bool `false` | `runtime.application`、`modules/pdm/routes`；索引和统计，SQL Server 绑定规则与 HR 同类，已有 PG 快照优先 | 库页/运行文件显式，否则派生；热 | B/E，可空覆盖 |
| `FILE_STATUS_SENT_VALUE` | string `已派发` | `modules/pdm/repository`、`database/pdm_catalog`、`modules/dispatch/service` 文件状态映射 | 环境；冷 | B |
| `FILE_STATUS_FAILED_VALUE` | string `派发失败` | 同上，失败状态映射 | 环境；冷 | B |
| `FILE_SOURCE_MODE` | enum string `disabled` | `services/file_source.build_file_source`；disabled、local、http、mock | 环境；冷 | B |
| `FILE_SOURCE_LOCAL_ROOT` | string `""` | 同上，local 模式读取实际目录 | 环境；冷 | B，保持路径和 A 类挂载 |
| `FILE_HTTP_BASE_URL` | string `http://10.147.0.17:8800` | `HttpFileSource` 下载服务 | 环境；冷 | B |
| `FILE_HTTP_AUTHORIZATION` | secret string `""` | `HttpFileSource` Authorization 请求头 | 环境；冷 | B+C |
| `FILE_HTTP_COOKIE` | secret string `""` | `HttpFileSource` Cookie 请求头 | 环境；冷 | B+C |
| `FILE_SERVER_HOST` | string `10.147.0.33` | `modules/dispatch/service` 派发文件服务元数据 | 环境；冷 | B |
| `FILE_SERVER_PHYSICAL_ROOT` | string `D:\File` | 同上，服务端物理根目录，区别于项目下载及本地来源目录 | 环境；冷 | B，路径保持原值 |
| `MAGIC_BOX_ENABLED` | bool `false` | `runtime.database`、`modules/dispatch/magic_box`；派生于启用、带密码的 SQL Server 来源 | 启动派生，来源变化热重算 | E |
| `MAGIC_BOX_CALLBACK_ENABLED` | bool `false` | `modules/dispatch/routes.require_callback_source`，显式授权开关 | 环境；冷 | B |
| `MAGIC_BOX_CALLBACK_ALLOWED_IPS` | tuple[string] `[]` | 同上，具体 IP，启用必非空；按网络对端匹配 | 环境；冷 | B |
| `LLM_ENABLED` | bool `false` | `modules/reports/analysis/llm`、告警、型材分析等；派生要求 base_url、api_key、model 非空 | 模型页/运行文件显式，否则派生；冷 | B/E，可空覆盖 |
| `LLM_API_KEY` | secret string `""` | 分析 HTTP Bearer、模型列表。旧保存空串保留已有参数 | 环境/模型页；冷 | B+C |
| `LLM_BASE_URL` | string `""` | 分析与模型列表，页面模型校验 URL、凭据与路径 | 环境/模型页；冷 | B |
| `LLM_MODEL` | string `""` | 分析请求和使用量，`parse_database_settings` 比较启用、地址、密钥 | 环境/模型页；同连接热 | B，保留服务方及对应模型 |
| `ALARM_MONITOR_ENABLED` | bool `false` | `modules/alarms/worker`、切割 Runtime；显式启用，设备范围及起点依产线 | 环境；冷 | B |
| `AUTOMATION_ENABLED` | bool `true` | `modules/automation/schedules` 扫描/计划执行和状态 | 环境/邮件页；热 | B |
| `AUTOMATION_SCAN_SECONDS` | float `15` | `automation_worker` 扫描间隔 1–3600 | 环境/邮件页；热 | B |
| `EMAIL_RETRY_BASE_SECONDS` | int `60` | `modules/automation/delivery` 自动重试基数 1–86400 | 环境/邮件页；热 | B |
| `SMTP_ENABLED` | bool `false` | `modules/automation/email`；启动派生需要 host、from_email，运行文件显式优先 | 邮件页/运行文件显式，否则派生；热 | B/E，可空覆盖 |
| `SMTP_HOST` | string `""` | `EmailService` 邮件服务器，启用必填 | 环境/邮件页；热 | B |
| `SMTP_PORT` | int `587` | `EmailService` 邮件端口 1–65535 | 环境/邮件页；热 | B |
| `SMTP_USERNAME` | string `""` | `EmailService` 认证用户名，存在时登录 | 环境/邮件页；热 | B+C |
| `SMTP_PASSWORD` | secret string `""` | `EmailService` 登录，表单空串或省略保留当前 | 环境/邮件页；热 | B+C |
| `SMTP_FROM_EMAIL` | string `""` | `EmailService` 发件人地址，启用时必须有效 | 环境/邮件页；热 | B |
| `SMTP_FROM_NAME` | string `切割生产智能产报系统` | `EmailService` 显示名 | 环境/邮件页；热 | B |
| `SMTP_USE_TLS` | bool `true` | `EmailService` STARTTLS，和 SSL 互斥 | 环境/邮件页；热 | B |
| `SMTP_USE_SSL` | bool `false` | `EmailService` 直接 SSL，和 STARTTLS 互斥 | 环境/邮件页；热 | B |
| `SMTP_TIMEOUT_SECONDS` | float `20` | `EmailService` 连接/发送超时，管理模型 1–300 | 环境/邮件页；热 | B |
| `AUTH_SESSION_HOURS` | int `12` | `api/auth` 会话 TTL，当前会话记录归原 PG 表 | 环境；冷 | B |
| `AUTH_COOKIE_SECURE` | bool `false` | `api/auth` Cookie secure，绑定现场 HTTPS 访问方式 | 环境；冷 | A |
| `SSO_ENABLED` | bool `false` | `modules/auth/sso`、`api/auth`；issuer、client_id、secret、redirect_uri 均非空后派生 | 经派生；冷 | E |
| `SSO_ISSUER` | string `""` | `SsoService` OIDC issuer 及 discovery；启用校验 http(s) 和 URL 组成 | 环境；冷 | B |
| `SSO_CLIENT_ID` | string `""` | `SsoService` OAuth 客户端标识，启用必填 | 环境；冷 | B |
| `SSO_CLIENT_SECRET` | secret string `""` | `SsoService` token exchange，启用必填 | 环境；冷 | B+C |
| `SSO_REDIRECT_URI` | string `""` | `SsoService` 回调，绑定现场可达地址 | 环境；冷 | B |
| `SSO_ACCOUNT_BINDINGS_JSON` | JSON array string `"[]"` | `models/sso.account_bindings`、`SsoService` 绑定既有用户 | 环境；冷 | B，A.4 展开 |

### A.2 数据源条目

入口 `DATABASE_SOURCES_JSON` 的默认数组为空，键优先级见 A.1。每行承接同一来源和管理写入，连接字段进入 PostgreSQL 的类型化 source 数组，保持来源 ID；编辑既有项所需的空密码保留见第 2.2 节。模型定义 [models/database_sources.py](../../backend/app/models/database_sources.py)，调用 [source_registry.py](../../backend/app/database/source_registry.py)、[sqlserver.py](../../backend/app/database/sqlserver.py)、[mysql.py](../../backend/app/database/mysql.py)。

| 字段 | 类型、默认值 | 实际读取及约束 | 生效及处理 |
| --- | --- | --- | --- |
| `id` | string 必填 | Registry 标识、绑定、容量、资源与业务指纹；小写模式，唯一且非保留名 | 热；原值及引用 |
| `name` | string 必填 | Registry view 命名；1–128、去空白 | 热；原值 |
| `engine` | enum 必填 | Registry 选择 sqlserver/mysql，绑定后不可换引擎 | 热；原值 |
| `enabled` | bool `true` | Registry/客户端准入、线与共享来源关联；支持单独 PATCH | 热；保留 false |
| `host` | string 必填，可空 | 驱动地址；启用必非空 | 热；原值 |
| `port` | int 必填 | 驱动 TCP，1–65535；管理旧连接表单 SQL Server 1433、MySQL 3306 | 热；原值 |
| `database` | string 必填，可空 | 驱动库名、型材合成条件，启用必非空 | 热；原值 |
| `username` | string 必填，可空 | 驱动账号，启用必非空 | 热；原值，C |
| `password` | SecretStr `""` | 两种驱动凭据，启用必非空；请求可省略，导入留真实空串 | 热；原值，C |
| `connect_timeout` | int `5` | 驱动连接时限 1–60 秒 | 热；原值 |
| `query_timeout` | int `120` | SQL/MySQL 执行时限 1–300 秒 | 热；原值 |
| `driver` | string `ODBC Driver 18 for SQL Server` | SQL Server ODBC 驱动 | 热；原值 |
| `encrypt` | bool `true` | SQL Server 驱动加密配置，转 yes/no | 热；原值 |
| `trust_server_certificate` | bool `true` | SQL Server 驱动证书设置，转 yes/no | 热；原值 |
| `legacy_tls` | bool `false` | 仅 SQL Server，`sqlserver_legacy` 为特定查询启独立进程 | 热；原值 |
| `pool_size` | int `4` | MySQL 本地有界池，1–4 | 热；安全排空旧池 |
| `sql_max_concurrent` | int/null `null` | `core/sql_capacity` 来源共享 SQL 槽数量，1–64 或按引擎常量默认 | 冷容量；保留 null/整数 |
| `charset` | string `utf8mb4` | MySQL 字符集 | 热；原值 |
| `readonly` | Literal[true] `true` | 模型只接收只读声明，MySQL 客户端实际固定只读事务 | 固定不变；D，类型投影维持，现行原始配置值只可能 true |
| `isolation_level` | Literal[REPEATABLE READ] | 模型只接收该声明，MySQL 客户端固定事务级别 | 固定不变；D，重新派生原字面量 |

### A.3 产线目录和设备

入口 `PRODUCTION_LINES_JSON`，写入线 API 与焊接连接页，读取 [device_config.py](../../backend/app/device_config.py)、[runtime/production_lines.py](../../backend/app/runtime/production_lines.py) 以及 `config.settings_for_line`。均随目录热加载，业务项 B 以保持身份及类型的方式迁移。空列表、null 与缺字段须按对应模型取值。

| 字段路径 | 类型、默认值 | 实际读取与约束 | 目标 |
| --- | --- | --- | --- |
| `schema_version` | Literal[2] `2` | Catalog v2；在 v1 维护工具识别代际 | D，类型仍投影 2 |
| `lines` | array 必填 | Catalog 顺序、重复/重叠与引用校验；按条生成 Line Runtime | B，保留顺序 |
| `default_line_id` | string/null `null` | `api/devices/production_lines` 投影默认设备，非空 ID 要存在 | B |
| `lines[].id` | string 必填 | 稳定业务 `device_id`、API 路由、PG 历史身份，大小写折叠唯一 | B |
| `lines[].name` | string 必填 | 发布目录与报表可见名称 | B |
| `lines[].type` | enum 必填 | cutting/welding/profile_cutting，能力和构建函数引擎约束 | B |
| `lines[].source_key` | string 必填 | Registry ID；焊接 MySQL、其他 SQL Server | B |
| `lines[].enabled` | bool `true` | 目录/运行时准入，要求关联来源启用，切割 demo 例外 | B |
| `lines[].device_id` | string/null `null` | 切割物理设备 ID 必填及唯一，区别于稳定业务 ID | B |
| `lines[].production_line_id` | string/null `null` | 切割生产分组必填，其他线可为 null，实例派生时缺失取线 ID | B |
| `lines[].machine_no` | string/null `null` | 切割机床号必填，任务确认、日报、告警关联，别名不可跨线重复 | B |
| `lines[].energy` | object/null `null` | 切割专用，决定是否有能管映射 | B |
| `lines[].energy.equipment_ids` | array[string] 必填非空 | `settings_for_line → energy/periods`，同一设备历史别名并包含机床号，不得重复 | B |
| `lines[].energy.gas_parameter_id` | UUID 必填 | 单气表，跨线不能共享 | B |
| `lines[].energy.electricity_parameter_ids` | array[UUID] 必填非空 | 电表，气/电表组合唯一，跨线不能共享 | B |
| `lines[].alarm` | object/null `null` | 切割必填，其他线不能使用 | B |
| `lines[].alarm.start_at` | string 必填 | 告警起点，`YYYY-MM-DD HH:MM:SS`，`modules/alarms/source` | B |
| `lines[].timezone` | string `Asia/Shanghai` | IANA 时区，焊接数据解释，型材固定北京时间 | B |
| `lines[].device_nos` | array[int] `[]` | 焊接设备范围，非负唯一；同源同类型范围需互斥，空表示无显式限制；切割不使用 | B |

### A.4 SSO 账号绑定

| 字段 | 类型、默认值 | 来源/写入、调用、关联 | 生效及目标 |
| --- | --- | --- | --- |
| 绑定数组本身 | array `[]` | 旧 `SSO_ACCOUNT_BINDINGS_JSON`，部署维护，`models/sso.account_bindings` 严格解析 | 冷；B，类型化数组 |
| `[].sub` | string 必填 1–255 | OIDC subject，一对一，不重复，`SsoService` 用于映射 | 冷；B，身份信息 |
| `[].user_id` | string 必填 1–128 | 本地既有账号 ID，一对一，由原用户仓储解析，不能因升级重新建用户 | 冷；B，身份信息 |

### A.5 无环境键的 73 个 Settings 字段

来源为代码定义、显式构造或实例派生，均无部署环境键或管理写入口。D 在当前角色装配或业务操作读取，作为代码参数保留，无数据迁移；E 随加载或换线/来源后派生，无重复持久化；`project_root` 由部署位置及入口决定。这里的 0、空列表和字面值仍有业务意义。默认值及声明位置见 [config.py](../../backend/app/config.py)。

| 字段 | 类型、默认值 | 分类 | 实际读取或派生依据 |
| --- | --- | --- | --- |
| `device_id` | `str` / `''` | E | 稳定业务范围取线 ID；PG 仓储、报表队列与请求绑定，保留历史标识 |
| `device_name` | `str` / `''` | E | 取目录名称；报表、焊接及分析展示 |
| `production_line_id` | `str` / `''` | E | 取生产分组，缺省线 ID；目录投影和业务引用 |
| `production_data_source` | `str` / `''` | E | 取 source_key；切割来源与告警派生 |
| `energy_connected` | `bool` / `False` | E | 取仪表绑定是否存在；能耗路由、报表及能力 |
| `project_root` | `Path` / `PROJECT_ROOT` | A/E | 由代码路径和部署目录定位，可显式注入；目录及资产路径 |
| `source_fingerprint` | `str` / `''` | E | 按 Registry 来源配置计算；队列、缓存、分析和历史隔离 |
| `alarm_source_name` | `str` / `''` | E | 切割装配由 line ID 和 connection_identity 组成；告警水位及历史 |
| `postgres_pool_min_size` | `int` / `0` | D | database/postgres.PostgresDatabase PG 池下限 |
| `postgres_pool_max_size` | `int` / `4` | D | 同上，PG 池上限 |
| `postgres_connect_timeout_seconds` | `int` / `5` | D | 同上，连接/池等待与重连时限 |
| `sql_global_max_concurrent` | `int` / `12` | D | core/sql_capacity.SqlCapacity 全部 SQL 执行槽 |
| `sql_global_max_waiters` | `int` / `32` | D | 同上，全局 SQL 等待容量 |
| `sql_queue_timeout_seconds` | `float` / `5.0` | D | 同上，排队时限；api/workloads 也使用 |
| `sqlserver_default_max_concurrent` | `int` / `6` | D | 同上，SQL Server 来源未设覆盖时的槽数量 |
| `mysql_default_max_concurrent` | `int` / `4` | D | 同上，MySQL 来源未设覆盖时的槽数量 |
| `sql_line_max_concurrent` | `int` / `2` | D | 同上，产线槽数量 |
| `http_query_max_concurrent` | `int` / `12` | D | api/workloads.build_workloads 查询容量 |
| `http_snapshot_max_concurrent` | `int` / `4` | D | 同上，快照查询容量 |
| `http_analysis_max_concurrent` | `int` / `10` | D | 同上，分析请求容量 |
| `http_pdf_max_concurrent` | `int` / `2` | D | 同上，PDF 请求容量 |
| `http_auth_max_concurrent` | `int` / `8` | D | 同上，认证容量 |
| `http_max_waiters` | `int` / `32` | D | 同上，HTTP 等待容量 |
| `report_machine_no` | `str` / `''` | E | settings_for_line 取目录机床号；切割生产查询、日报、自动化 |
| `weld_enabled` | `bool` / `False` | E | settings_for_line 取线启用；modules/welding/service |
| `weld_db_timezone` | `str` / `'Asia/Shanghai'` | E | settings_for_line 取线时区；焊接换班、查询和报表 |
| `energy_api_timeout` | `float` / `10.0` | D | modules/energy/client HTTP 时限 |
| `energy_equipment_ids` | `tuple[str, ...]` / `()` | D | modules/energy/tasks 旧式任务映射入口；线投影固定空，仍有内部代码读取 |
| `energy_gas_parameter_id` | `str` / `''` | E | 取线气表或空串；能耗任务与时段报表 |
| `energy_electricity_parameter_ids` | `tuple[str, ...]` / `()` | D | modules/energy/tasks 旧式任务映射入口；线投影固定空，仍有内部代码读取 |
| `energy_gas_unit` | `str` / `'Nm³'` | D | 能耗任务与时段单位 |
| `energy_electricity_unit` | `str` / `'kWh'` | D | 能耗任务与时段单位 |
| `energy_gas_factor` | `str` / `'1'` | D | 能耗量换算因子；保留平台已算因子口径 |
| `energy_electricity_factor` | `str` / `'1'` | D | 同上，电量 |
| `energy_allow_interpolation` | `bool` / `True` | D | modules/energy/tasks、periods 插值规则 |
| `energy_sampling_change_at` | `str` / `'2026-09-04T00:00:00+08:00'` | D | modules/energy/meter 新采样规则生效边界 |
| `energy_new_max_gap_seconds` | `int` / `180` | D | 同上，新采样最大间隔 |
| `energy_report_equipment_ids` | `tuple[str, ...]` / `()` | E | 取线仪表别名或机床号；modules/energy/periods 范围 |
| `energy_report_electricity_parameter_ids` | `tuple[str, ...]` / `()` | E | 取线电表列表；modules/energy/periods |
| `energy_report_max_gap_seconds` | `int` / `1800` | D | modules/energy/periods 报表能耗最大间隔 |
| `file_download_timeout` | `float` / `60.0` | D | services/file_source HTTP 文件传输时限 |
| `file_download_max_bytes` | `int` / `52428800` | D | services/file_source、file_download_service 文件大小上限 |
| `file_download_retention_days` | `int` / `7` | D | workers/download_cleanup_worker 和下载服务实体文件保留；0 停自动清理 |
| `magic_box_timeout` | `float` / `60.0` | D | modules/dispatch/service 魔盒 HTTP 调用时限 |
| `magic_box_operation_timeout` | `float` / `180.0` | D | 同上，派发全操作时限 |
| `magic_box_config_cache_seconds` | `int` / `60` | D | modules/dispatch/magic_box 外部 SYS_CONFIG 缓存时长 |
| `llm_timeout` | `float` / `180.0` | D | modules/reports/analysis/llm 与 alarms/analysis 请求时限 |
| `llm_max_input_chars` | `int` / `500000` | D | 同上，输入长度预算 |
| `llm_max_output_chars` | `int` / `50000` | D | 同上，输出长度预算 |
| `llm_max_concurrent` | `int` / `10` | D | llm 分析及 services/model_coordination 并发槽 |
| `llm_queue_timeout_seconds` | `float` / `120.0` | D | 分析执行和 LLM 等待时限 |
| `alarm_monitor_interval_seconds` | `int` / `300` | D | alarms/worker、cutting/runtime 轮询周期 |
| `alarm_monitor_machine_nos` | `tuple[str, ...]` / `()` | E | 取线机床号；告警查询及状态 |
| `alarm_monitor_start_at` | `str` / `''` | E | 取线告警起点；alarms/source 与 monitoring |
| `alarm_reopen_debounce_minutes` | `int` / `10` | D | alarms/monitoring 告警再次打开阈值 |
| `alarm_monitor_batch_size` | `int` / `500` | D | alarms/monitoring 每批上限 |
| `operations_log_retention_days` | `int` / `14` | D | runtime/web 与后台入口、operations_service 日志保留 |
| `operations_incident_retention_days` | `int` / `180` | D | operations_service 事件保留 |
| `report_retention_days` | `int` / `365` | D | workers/retention_worker、services/retention_service，报表 |
| `analysis_retention_days` | `int` / `90` | D | 同上，分析 |
| `alarm_retention_days` | `int` / `30` | D | 同上，告警及 alarms/monitoring 回溯 |
| `dispatch_retention_days` | `int` / `365` | D | retention_service，派发 |
| `audit_retention_days` | `int` / `730` | D | retention_service，审计 |
| `retention_cleanup_interval_hours` | `int` / `24` | D | scheduler、retention_worker 清理间隔 |
| `retention_cleanup_batch_size` | `int` / `500` | D | retention_service 批量清理 |
| `report_max_detail_rows` | `int` / `1000` | D | 报表生成/设备接口明细上限 |
| `chart_top_n` | `int` / `20` | D | cutting/pipeline 图表项上限 |
| `worker_poll_seconds` | `float` / `0.5` | D | workers/report_worker、automation_worker 内循环轮询 |
| `consumer_operation_concurrency` | `int` / `4` | D | worker 常规任务并发 |
| `consumer_analysis_concurrency` | `int` / `10` | D | worker 分析并发 |
| `worker_stall_timeout_seconds` | `float` / `900.0` | D | worker、automation_worker、report_worker 停滞判定 |
| `report_operation_timeout_seconds` | `float` / `900.0` | D | 报表工作负载与 cutting/welding pipeline 时限 |
| `pdf_render_timeout_seconds` | `float` / `120.0` | D | runtime/application、automation/email 的 PDF 时限 |

`Settings` 只读属性另计。由 `project_root` 确定 `data_dir`（data）、`cutting_downloads_dir`（data/cutting-downloads）、`runtime_settings_env_path`（data/settings.env）、`reports_dir`（reports）、`logs_dir`（logs）、`frontend_dist_dir`（frontend/dist）、`echarts_vendor_path`（vendor/echarts.min.js）；data、reports、logs 卷和下载路径按实际部署保留，运行文件路径随 P4 退役。 `effective_data_source_mode`、目录能力、密码是否配置、数据源 references 和运行状态为派生值。 `FILE_SOURCE_LOCAL_ROOT` 是外部文件读取根目录，`FILE_SERVER_PHYSICAL_ROOT` 是派发接口文件服务器元数据，与应用本地下载目录分别核对。

### A.6 部署、接入方及已有 PostgreSQL 业务对象

| 配置或参数 | 类型、默认值与优先级 | 实际写入、读取、生效及目标 |
| --- | --- | --- |
| `PYTHON_DOTENV_DISABLED` | string truth 集合，默认未设；进程后看根 dotenv | 部署/测试写；`load_environment` 显式关闭 dotenv。P2 沿用旧语义，P4 生产兼容仅留采集器，原生纯部署加载如何禁用根 dotenv 由入口明确约定 |
| `DOCKER_BIND_ADDRESS`、`DOCKER_PORT` | string `127.0.0.1`、int `8088`；Compose 插值，空取默认 | 宿主部署输入，Compose 端口映射。A，按实际容器与代理保留 |
| 应用内部 host/port、workers | Docker `0.0.0.0:8000`，原生 `127.0.0.1:8000`，1 Web worker | `docker_runtime.role_commands`，Uvicorn CLI 可直接覆盖部署参数；D 或 A，由真实部署保持 |
| `POSTGRES_BOOTSTRAP_PASSWORD`、`POSTGRES_MIGRATOR_PASSWORD` | secret string，默认空；Compose 插值 | 现场部署，PG 首次角色初始化或 migrate 容器。A+C，各账号凭据与原数据库保存；现存卷不会用新环境重设密码 |
| `POSTGRES_DB`、`POSTGRES_APP_PASSWORD`、PG 容器 `POSTGRES_USER/PASSWORD` | `POSTGRES_DATABASE/cutting_report`、应用 `POSTGRES_PASSWORD`、`postgres` 与 bootstrap 密码 | Compose 环境注入，`scripts/postgres/10-roles.sql` 与 PG 官方入口读取；A+C，只在原部署及角色恢复重放 |
| Compose project、挂载与容器权限 | name `cutting-report`、应用容器名 `cutting-report`，服务/Compose 现场可覆盖；项目卷及权限见第 4.4 节 | 部署配置与实际容器；A，保持既有值和目录，禁用包内示例替换 |
| `TZ`、`PYTHONPATH`、`PLAYWRIGHT_BROWSERS_PATH` 等启动环境 | Compose `TZ` 取 `APP_TIMEZONE` 或上海；镜像 `/app/backend`、`/opt/playwright`；原生 Python 路径由启动脚本指定 | A/E，Dockerfile、Compose、`start_kylin.sh`；随启动和工具部署，业务配置表不复制 |
| `APP_UID/GID`、`PYTHON_BIN`、`UV_BIN`、`UV_PROJECT_ENVIRONMENT`、`UV_LINK_MODE`、`UV_PYTHON_DOWNLOADS` | 构建 UID/GID 各 10001，原生安装 python3/uv，环境目录/复制方式、禁下载按 Dockerfile 或 install 脚本 | 构建/安装工具参数，A/D，无业务迁移。核对实际文件所有者、Python/ODBC/Chromium 版本依赖 |
| HTTP 代理及 CA、`PATH`、`OPENSSL_CONF` | 系统及库环境；SQL Server legacy 子进程设置自带 CNF | 主机和进程环境，A，保留实际网络/证书行为。LLM 默认环境代理，SSO/魔盒显式不继承代理，文件和能管用专用 urllib opener |
| `.env.deploy`、`.env.example`、部署路径/卷及包名单 | 代码/脚本定义打包行为，`.env.deploy` 存在会写为 ZIP `.env` | `build_docker_package.py` 读取，原生安装和 Compose 消费部署文件；A。新种子仅全新安装，原地升级以现场捕获为准 |
| 前端构建与测试环境 | `VITE_ICON_LOCAL_PREFIX`，Vite `PROD`；生成脚本 `PYTHON`，Playwright `TEST_BROWSER_PORT=4177`、`TEST_PYTHON`；后端夹具 `TEST_POSTGRES_PORT/PASSWORD`、`TEST_MYSQL_PORT` | 构建、CI 或隔离测试入口，A/D，脱离业务配置迁移。CI 标记、测试替身变量和转发环境保持其调用作用 |
| 外部魔盒 `CUTTER_GATEWAY` | string，外部必要项，无应用默认值 | SQL Server `MagicBoxConfigRepository.configuration_rows` 只读 `dbo.SYS_CONFIG`，`MagicBoxConfigProvider` 校验 http(s) 地址和按操作缓存。沿用现场外部管理员维护 |
| 外部魔盒 `CUTTER_TOKEN`、`CUTTER_SECRET` | string，各为必需 C | 同上，认证凭据不迁移到应用 PG，不在日志输出，保留 `DISPATCH_SOURCE_KEY` 指向 |
| 外部魔盒 `CUTTER01_IP`、`CUTTER02_IP` | IPv4 string 可空 | 同上，现有机床列表约束及去重，各自原值继续外部维护 |
| PDM 查询、推送、状态查询 | `FILE_SOURCE_KEY/FILE_DATABASE_ENABLED`、已有 PG PDM 快照及文件版本、FO 路径；无独立 PDM 环境认证键 | `runtime.application.file_catalog` 选择 PG 已发布快照优先，其次为 SQL Server 或 Mock。 `modules/cutting/pdm_routes` 的三条内网集成路由无独立 token 或登录依赖，现场入口访问控制与对端地址待核查。推送快照和目录/文件业务对象由 PDM 维护，PG 行和已有外部接入关系原样保留 |
| BM 数据源 | Registry 的可选固定 ID `bm`，启用 SQL Server | `runtime.application.build_ship_names` 与 `runtime.database.source_bindings`，按来源数组保留，校验工程与船名仍能对应 |
| 数据库 TCP 监控 | `name`、`ip`、`port` 必填，`enabled=true`；服务发放 monitor_id/revision | `api/database_monitors` 管理员、Scheduler 读任务状态；`008_database_monitors` 已存 PG。原表留用 |
| 自动化计划和邮件投递 | `device_id/name/report_type/recipients` 必填；frequency=daily、run_time=18:00、weekday/month_day=null、report_period=previous_day、query_window=null（窗口 start_day/end_day=0、时间必填、layout=standard）、message_body 空串、subject_template=`{report_name} - {report_date}`、chart_type=bar_line、attach_report=true、max_attempts=3、enabled=true | `modules/automation/routes.SchedulePayload` 与 `contracts.ScheduleQueryWindow`、`AutomationRepository` 已写 `report_schedules`。计划编辑/轮次查读时生效。时间、线身份和收件人按原表保留，`016_automation_report_window` 保存窗口/正文，投递收件结果与未知状态继续由原仓储持久化 |
| 报表定义、模板、查询任务、账号/角色 | `001_initial.sql` 的 `report_definitions`（code、name、query_task_id、template_id、period_type、visual_config_json、enabled 等）及 `report_templates`、`query_tasks`、`users/auth_sessions`；缺省 period_type=day、visual_config_json={}、enabled=1 | `database/definitions.DefinitionRepository`、业务查询与登录接口。原 ID、关联和已发布数据在原表；无需导入配置记录，应用 bootstrap 也不得重建用户 |

### A.7 废弃键和旧版维护识别

下面 60 键以 [config.py 的 DEPRECATED_ENV_KEYS](../../backend/app/config.py) 为准。当前可出现在旧运行文件、进程或根 dotenv，应用只作告警，作为环境入口没有有效类型、默认值或热加载。表中关联机制的实际类型、默认值和读取处见 A.5。预检按现场版本核验后报告，移除当前应用 env 入口，保留同名业务机制。

| 已废弃环境键 | 保留判断与依据 |
| --- | --- |
| `ALARM_MONITOR_BATCH_SIZE`, `ALARM_MONITOR_INTERVAL_SECONDS`, `ALARM_REOPEN_DEBOUNCE_MINUTES` | 监控批量、轮询和去抖由固定 Settings 字段工作 |
| `ALARM_RETENTION_DAYS`, `ANALYSIS_RETENTION_DAYS`, `AUDIT_RETENTION_DAYS`, `DISPATCH_RETENTION_DAYS`, `OPERATIONS_INCIDENT_RETENTION_DAYS`, `OPERATIONS_LOG_RETENTION_DAYS`, `REPORT_RETENTION_DAYS`, `RETENTION_CLEANUP_BATCH_SIZE`, `RETENTION_CLEANUP_INTERVAL_HOURS` | 保留日志和业务清理常量及实际清理任务 |
| `APP_DEMO_MODE`, `APP_HOST`, `APP_PORT` | 模式改用 `APP_DATA_SOURCE_MODE`，v1 维护工具仍识别 APP_DEMO_MODE；监听在 CLI/部署层 |
| `CHART_TOP_N`, `REPORT_MAX_DETAIL_ROWS` | 保留现有图表/明细上限 |
| `CONSUMER_ANALYSIS_CONCURRENCY`, `CONSUMER_INSTANCE_ID`, `CONSUMER_OPERATION_CONCURRENCY`, `CONSUMER_REPLICAS` | 并发是运行常量；单 Consumer 的租约身份和进程数量由运行机制决定 |
| `ENERGY_ALLOW_INTERPOLATION`, `ENERGY_API_TIMEOUT_SECONDS`, `ENERGY_ELECTRICITY_FACTOR`, `ENERGY_ELECTRICITY_UNIT`, `ENERGY_GAS_FACTOR`, `ENERGY_GAS_UNIT`, `ENERGY_NEW_MAX_GAP_SECONDS`, `ENERGY_REPORT_MAX_GAP_SECONDS`, `ENERGY_SAMPLING_CHANGE_AT` | 保留能耗计算、采样日期和固定单位/因子 |
| `FILE_DOWNLOAD_MAX_BYTES`, `FILE_DOWNLOAD_RETENTION_DAYS`, `FILE_DOWNLOAD_TIMEOUT_SECONDS` | 保留文件安全限制和清理 |
| `HTTP_ANALYSIS_MAX_CONCURRENT`, `HTTP_AUTH_MAX_CONCURRENT`, `HTTP_MAX_WAITERS`, `HTTP_PDF_MAX_CONCURRENT`, `HTTP_QUERY_MAX_CONCURRENT`, `HTTP_SNAPSHOT_MAX_CONCURRENT` | 保留 Web 工作负载容量实际值 |
| `LLM_MAX_CONCURRENT`, `LLM_MAX_INPUT_CHARS`, `LLM_MAX_OUTPUT_CHARS`, `LLM_QUEUE_TIMEOUT_SECONDS`, `LLM_TIMEOUT_SECONDS` | 保留 LLM 准入、长度和时限 |
| `MAGIC_BOX_CONFIG_CACHE_SECONDS`, `MAGIC_BOX_OPERATION_TIMEOUT_SECONDS`, `MAGIC_BOX_TIMEOUT_SECONDS` | 保留只读配置缓存及派发时限 |
| `PDF_RENDER_TIMEOUT_SECONDS`, `REPORT_OPERATION_TIMEOUT_SECONDS`, `REPORT_WORKER_POLL_SECONDS`, `REPORT_WORKER_STALL_TIMEOUT_SECONDS` | 保留渲染、操作时限、轮询及失联判断 |
| `POSTGRES_CONNECT_TIMEOUT_SECONDS`, `POSTGRES_POOL_MAX_SIZE`, `POSTGRES_POOL_MIN_SIZE` | 保留 PG 固定连接预算及超时 |
| `MYSQL_DEFAULT_MAX_CONCURRENT`, `SQLSERVER_DEFAULT_MAX_CONCURRENT`, `SQL_GLOBAL_MAX_CONCURRENT`, `SQL_GLOBAL_MAX_WAITERS`, `SQL_LINE_MAX_CONCURRENT`, `SQL_QUEUE_TIMEOUT_SECONDS` | 保留按引擎和共享 SQL 资源协调 |

[旧产线 CLI](../../scripts/migrate_production_lines.py) 支持 `DEVICE_CONFIG_PATH`（默认 backend/app/configuration/devices.json）和 schema_version=1 目录里的 `production_lines/devices/default_device_id`。该版本迁移读下列键，当前 v2 业务装配以统一目录/来源为准。现场发现其他旧字段时使用实际旧版本源码判明；旧模板或注释只作线索。

| 仅旧 CLI 或旧来源字段 | 类型、默认值及关系 | 迁移处理 |
| --- | --- | --- |
| `SQLSERVER_*`、`WORKER_SQLSERVER_*`、`FILE_SQLSERVER_*` 中 `HOST/DATABASE/USERNAME/PASSWORD` | string 空，PASSWORD 敏感。HR/PDM 前缀存在任意这四项视为独立来源，否则旧工具绑定主要 SQL Server | 只在旧 v1 转换；当前 v2 原有绑定、凭据和来源 ID 原样保留 |
| 上述三前缀的 `PORT/DRIVER/ENCRYPT/TRUST_SERVER_CERTIFICATE/CONNECT_TIMEOUT_SECONDS/QUERY_TIMEOUT_SECONDS` | 1433、主库 driver 或 ODBC 18、布尔继承主库 true、主库证书选项继承 true、连接 5，主库查询 120、独立 HR/PDM 15 | 按旧有效连接转换，保持特殊选项；优先使用已持久化 v2 数据源 |
| `WELD_ENABLED`、`WELD_DB_HOST/NAME/USER/PASSWORD/PORT/POOL_SIZE/CONNECT_TIMEOUT_SECONDS/QUERY_TIMEOUT_SECONDS/TIMEZONE` | bool false，host/user/password 空，库名 weld_production_data，3306，池 4，超时 5/120，Asia/Shanghai；PASSWORD 敏感 | v1 维护转换到 MySQL 来源及焊接线。现行 Settings 同语义由模型、产线和来源提供 |
| `APP_DEMO_MODE`、`WORKER_DATABASE_AUTH_ENABLED/FILE_DATABASE_ENABLED/MAGIC_BOX_ENABLED` | v1 工具以布尔解析 demo 默认 true、其他 false，参与启用主要源或独立来源的判断 | v2 以实际有效模式和四个页面开关、三种外部派生规则处理，不重用 v1 启用条件 |
| 旧设备能耗/起点、`ALARM_MONITOR_MACHINE_NOS/ALARM_MONITOR_START_AT` 等历史同类键 | 当前 `settings_for_line` 只从 v2 目录取对应范围；旧目录字段来自原版本 | 当现场版本仍消费旧环境键时按该版本转换。当前版本以 v2 实例为准，旧全局字段不得盖掉现有设备关联 |

[部署输入](../../compose.yaml) · [离线覆盖](../../compose.offline.yaml) · [镜像配置](../../Dockerfile) · [打包过滤](../../.dockerignore) · [PG 维护入口](../../scripts/manage_postgres.py) · [现行配置参考](../deployment/配置参考.md)
