# 项目开发规范

## 范围控制

- 单个任务只处理一项职责，发现范围外的问题单独记录。
- 预计变更超过 30 个非生成文件时，先拆分为独立小任务，再开始修改。
- 架构变更单开 PR，与功能修改和日常整理分别提交。
- 不新增需求未要求的参数、开关或页面。

## 工作范围

- 先检查 `git status` 和 `git diff`，再读 [文档入口](docs/README.md) 中与任务直接相关的章节和代码。保留已有未提交修改。
- 开发任务在当前 Git 分支上完成。仅在用户明确要求时创建新分支。
- 只修改完成需求所必需的代码。修改共享接口、认证、统计口径或后台机制前，用 `rg` 查调用方与测试。新增业务规则、入口或流程需有明确需求。
- 优先复用现有模块、组件和机制。删除兼容入口前检查源码、脚本、测试及嵌入式调用。
- 在 API、CLI 和外部 I/O 边界校验。内部依赖类型与已建立的不变量。禁止宽泛捕获异常后静默返回空值、重复判空或增加无依据的兼容兜底。Python 保留类型标注，Vue 使用 Composition API。

## 后端与数据安全

- 领域实现放在 `backend/app/modules/`，应用装配放在 `backend/app/runtime/`。依赖遵循 Routes → Service → Repository。路由负责校验、授权、容量与响应。Service 负责业务编排并显式接收依赖，独立于 HTTP 和全局状态。Repository 持有 SQL 和原子约束，依赖方向保持单向。跨模块使用公开接口。
- PostgreSQL 是唯一应用状态库。跨仓储原子写入使用 `UnitOfWork`，外部 SQL、LLM、SMTP 和文件 I/O 在状态写事务之外执行。已发布迁移只追加，不改写。普通启动不安装 Schema。
- 生产 SQL Server、MySQL、HR、PDM 和能管平台默认只读。连接通过 `DatabaseSourceRegistry` 取得。连接测试仅执行固定的 `SELECT 1`。
- 新请求和任务使用当前配置快照，在途操作保持原引用。沿用现有保存锁、原子发布与热加载白名单。配置诊断只读已发布状态。
- Web、Scheduler、Consumer、Automation 各守角色边界。保留共享容量、持久化队列、租约、提交围栏和未知外部结果的恢复保护。
- API 必须实施角色授权。设备相关请求、任务、缓存和写入显式保留设备、产线与来源身份。`X-Production-Line` 只限制能力范围。移动模块时保留已用于运维事件指纹的 logger 名称。
- 禁止提交密钥、Token、Cookie、`.env`、运行数据和原始资料。响应、日志、诊断和浏览器不得暴露凭据。禁止手工修改 `frontend/dist/`、生成的 API 类型或构建同步的 `vendor/echarts.min.js`。

## 接口、报表与前端

- HTTP 契约以 FastAPI/Pydantic 为准。保留既有字段、序列化、状态码和下载语义。修改契约时按 [API 契约说明](docs/design/API契约与迁移约定.md) 更新生成类型和调用方。
- 新写的 Markdown 接口文档按「概述 → 接口定义 → 响应说明 → 错误码说明 → 调用示例」编排并编号，按需追加「部署信息」和「安全说明」。接口定义列出 HTTP 方法、路径和请求参数，参数表包含名称、类型、必填和说明。响应按成功及实际异常场景给出状态码、响应示例和字段表。错误码表说明含义与处理建议，调用示例优先提供可直接改用的 curl 命令。
- 页面、导出、邮件和分析共享统计口径、单位、时区及区间。缺失值按业务规则保留。改变统计范围、仪表组、设备映射或告警范围前核对业务依据。
- 前端默认以桌面浏览器为开发和验收目标。手机端布局、交互适配和测试仅在需求明确要求时纳入。
- 复用现有设计系统和公共组件。表格保持单行，长文本可查看全文，超出容器宽度时在表内横向滚动。报表草稿与已应用筛选分离。表格列宽、样式和交互细节见[前端开发](docs/project/development.md#前端开发)。
- 报表交付按[展示与核对](docs/project/功能与接口参考.md#报表展示与核对)验收。统计区间、单位、数量和状态通过标题、字段、数据或状态标签表达。

## 测试与交付

- 日常开发按改动和调用关系运行最小相关用例。功能变化补同层级回归，共享能力变更覆盖实际调用方。失败后定向修复及复验，条件未变时不重复运行已通过的检查。仅在明确要求、发布门禁或局部测试不足以覆盖重大跨模块风险时执行全量测试。
- 公共测试数据与桩放测试辅助模块，pytest 公共夹具经 `conftest.py` 注册。前端用 Vue Test Utils 验证真实组件与用户可观察的结果，纯函数直接导入。禁止以源码正则或截取执行替代行为测试。UI 改动在桌面端覆盖受影响的交互及相关的空数据、加载和失败状态。
- 新测试按 [开发指南的测试分层](docs/project/development.md#测试分层) 放入对应目录。存量测试随业务改动逐步迁移，保留现有覆盖。
- 只替换外部依赖，例如 SQL Server/MySQL、能管接口、LLM、SMTP 和时钟。内部业务代码走正常入口，禁止用 `monkeypatch` 替换内部业务方法。集成测试用真实隔离状态库，数据库缺失或不可用时直接报错。
- 禁止读取源码、部署配置或文档内容来断言实现细节。部署检查执行真实命令、校验实际产物或观测服务行为。
- 前端新测试写 `.spec.ts` 并纳入 TypeScript 检查。组件和浏览器用例断言交互、无障碍属性、禁用态、行数及业务数值。禁止用中文句子正则代替状态断言。
- 新建和迁移的测试文件最多 400 行，按业务场景拆分。需求未变时保留现有断言的验收条件，失败先定位实现或夹具。发现契约变更时先核实业务依据再更新断言。
- 正式代码交付前须通过以下四项静态门禁，开发过程中无需每次修改后都跑齐四项。CI 的 Backend Tests、API contracts 和 Frontend CI 均为合并检查，覆盖范围见[开发指南](docs/project/development.md#测试与构建)。

```bash
.venv/bin/ruff check backend/app
pnpm --dir frontend exec pyright --project ../backend/pyproject.toml --pythonpath ../.venv/bin/python
pnpm --dir frontend run lint
pnpm --dir frontend run typecheck
```

禁止用 `# noqa`、`# type: ignore`、`# pyright: ignore`、`eslint-disable`、`@ts-ignore`、`@ts-expect-error` 或 `as any` 绕过门禁。外部 I/O 边界或已授权业务降级确有误报时，逐行豁免明确规则并注明原因。

## 按任务查阅技术文档

| 修改范围 | 查阅文档 |
| --- | --- |
| 模块依赖、Runtime、注册新产线、后台职责 | [系统架构](docs/project/architecture.md) |
| 配置来源、冷热字段、数据源接入 | [配置参考](docs/deployment/配置参考.md) |
| 持久化、事务、租约与停机迁移 | [事务设计](docs/design/PostgreSQL仓储与事务设计.md)、[进程部署](docs/deployment/WEB_WORKER进程隔离升级说明.md)、[状态库维护](docs/deployment/PostgreSQL状态库迁移.md) |
| 快照、缓存、焊接性能和刷新 | [报表缓存与快照](docs/project/multi-line-report-data.md)、[焊接接入](docs/project/welding-integration.md) |
| 业务统计、权限、派发与导出 | [功能与接口参考](docs/project/功能与接口参考.md) |

持久细节更新到对应技术文档，一处维护，多处引用。新共享文档同步检查文档索引、Git 跟踪和打包范围。
