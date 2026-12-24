# 项目开发规范

默认 Codex 负责前后端逻辑、数据库、接口、数据质量、性能、测试、部署与 CI，保留设计和交互。Gemini 负责 UI/UX，保留业务规则、口径和契约。

## 工程原则

- 开发前对照[文档](docs/README.md)和调用链明确业务目标、约束及验收条件。有状态的任务按完整生命周期分析成败、恢复及上下游影响。
- 优先复用，解决根因，不为假设需求增加复杂度。复杂通用需求先查官方文档和成熟实现。
- 审查可明确“无需修改”。报告缺陷须有证据说明触发条件、违反的约束及实际影响。
- 需求满足、验证完成且无已知交付阻碍即收口。无新证据不扩大范围或重复审查。
- 默认在当前分支查 `git status`、`git diff`，保留改动。改共享逻辑用 `rg` 查调用方和测试，删兼容入口另查脚本及嵌入调用。
- 一次一项职责，超 30 个非生成文件先拆分，架构变更单开 PR。规则只写一处，新共享文档查索引、Git 跟踪和打包范围。

## pstack 触发

按需应用 `principle-*`（下略前缀）。默认不启动 `poteto-mode`、多 Agent 或额外审查。

- 设计用 `foundational-thinking`、`model-the-domain`。
- 开发用 `subtract-before-you-add`、`boundary-discipline`，替换接口用 `migrate-callers-then-delete-legacy-apis`。
- 修复用 `fix-root-causes`，反复出现时复核前提并用 `encode-lessons-in-structure`。
- 测试用 `test-behavior-not-implementation`，交付用 `prove-it-works`。

## 生产约束

- Python 保留类型标注。`backend/app/` 下领域用 `modules/`，装配用 `runtime/`。Routes 管授权、校验、容量与响应，Service 显式接收依赖并编排业务，Repository 管 SQL 和原子约束。跨模块走公开接口。
- 按角色授权，产线头只能缩权。请求、任务、缓存和写入保留设备、产线和来源身份。凭据不得泄露或提交，运行数据和原始资料不入库。
- PostgreSQL 是唯一状态库。跨仓储写用 `UnitOfWork`，外部 I/O 在写事务外。迁移只追加，启动不装 Schema。生产源默认只读，经 `DatabaseSourceRegistry` 连接，测试连接只用 `SELECT 1`。
- 配置加锁保存、原子发布、按白名单热加载。新操作用已发布快照，在途保留原引用，诊断只读已发布状态。
- 仅重试可恢复故障，不用默认值或降级掩盖程序错误。保留进程职责、共享容量、持久队列、租约、提交围栏及外部结果未知时的恢复保护。迁移保留事件指纹所用 logger 名。

## 接口与展示

- 保持 HTTP 契约和下载语义。变更以 FastAPI/Pydantic 为准，按[契约说明](docs/design/API契约与迁移约定.md)同步类型和调用方。勿手改生成类型、`frontend/dist/` 或 `vendor/echarts.min.js`。
- 接口文档按概述、定义（方法、路径、参数表）、响应（字段、示例）、错误码、curl 示例编号，列全成功及异常状态码与处理建议。
- 按[报表规范](docs/project/功能与接口参考.md#报表展示与核对)统一计算与验收。页面、导出、邮件、分析共用口径、单位、时区和区间。保留缺失语义，改范围或映射先核实依据。
- Vue 用 Composition API，遵循[组件规范](docs/project/development.md#前端开发)。默认桌面端。表格单行、可看全文、表内横滚。筛选草稿与已应用条件分离。

## 测试与交付

- 按[测试分层](docs/project/development.md#测试分层)覆盖调用方，只替换外部依赖。公共桩放辅助模块，pytest 夹具经 `conftest.py` 注册。集成测试用真实隔离状态库，不可用时报错。
- Vue Test Utils 测真实组件的交互、状态和业务数值，纯函数直接导入。前端新测试用 `.spec.ts` 并纳入类型检查。禁止用源码或文案正则代替行为断言。部署检查验证真实命令、产物或服务。
- 新建、迁移测试文件限 400 行。失败先查实现和夹具，需求未变不削弱断言。正式代码交付须通过四项门禁。仅外部 I/O 或已授权降级的误报可逐行豁免具体规则并注明原因。

```bash
.venv/bin/ruff check backend/app
pnpm --dir frontend exec pyright --project ../backend/pyproject.toml --pythonpath ../.venv/bin/python
pnpm --dir frontend run lint
pnpm --dir frontend run typecheck
```
