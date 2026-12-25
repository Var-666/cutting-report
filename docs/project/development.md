# 开发指南

本指南适用于 macOS 和 Linux 源码开发。完成配置后，可在本机运行 Web、Worker 和前端开发服务器。生产环境按[部署指南](../README.md#部署与维护)安装。

## 环境准备

| 依赖 | 版本 | 版本来源或安装说明 |
| --- | --- | --- |
| Python | 3.12.14 | [`backend/.python-version`](../../backend/.python-version) |
| uv | 0.13.6 | [`required-version`](../../backend/pyproject.toml)、[安装 uv](https://docs.astral.sh/uv/getting-started/installation/) |
| Node.js | 22.18 或更高 | [`engines`](../../frontend/package.json) |
| pnpm | 10.34.9 | [`packageManager`](../../frontend/package.json) |
| PostgreSQL | 18 | [配置账号和安装数据库结构](../deployment/PostgreSQL状态库迁移.md) |

演示模式使用模拟生产数据，仍需 PostgreSQL 保存账号、会话、快照和任务记录。

## 安装与配置

在项目根目录执行以下步骤。已有 `.venv` 时，先确认它属于本项目。`uv sync` 会移除环境中未声明的额外依赖。

1. 安装后端依赖。保留 `--extra sqlserver`，以便 Pyright 检查 `pyodbc` 类型。

   ```bash
   UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project backend --locked --no-build --extra sqlserver
   ```

2. 安装指定版本的 pnpm 和前端依赖。

   ```bash
   npm install --global pnpm@10.34.9
   pnpm --dir frontend install --frozen-lockfile
   ```

3. 如果没有 `.env`，从部署模板创建本地配置文件。

   ```bash
   test -e .env || (umask 077 && cp docs/deployment/deployment.example .env)
   ```

4. 编辑 `.env`，将 `APP_ENV` 设为 `development`，根据 HTTP 或 HTTPS 环境设置 `AUTH_COOKIE_SECURE`。配置 `POSTGRES_HOST`、`POSTGRES_PORT`、`POSTGRES_DATABASE`、`POSTGRES_USER` 和 `POSTGRES_PASSWORD`。在宿主机运行时，将 Compose 服务名 `postgres` 替换为宿主机能访问的数据库地址。

5. 使用 `cutting_app` 运行应用。新库先用 `cutting_migrator` [初始化并核验业务配置](../deployment/业务配置迁移维护.md#全新空库)。已有数据库按[配置来源与生效规则](../deployment/配置参考.md#来源优先级与生效规则)检查配置。

## 本地启动

在三个终端中分别进入项目根目录。Web 与 Worker 必须使用同一份配置和状态库。

1. 启动 Web API。

   ```bash
   .venv/bin/python -m uvicorn app.main:app --factory --app-dir backend --reload --port 8000
   ```

2. 启动 Worker。报表刷新、任务处理和邮件发送由该进程执行。

   ```bash
   PYTHONPATH=backend .venv/bin/python -m app.worker
   ```

3. 启动前端开发服务器。

   ```bash
   pnpm --dir frontend run dev
   ```

4. 打开 [Vite 显示的本地地址](http://127.0.0.1:5173)。默认端口为 `5173`，Vite 将 `/api` 和 `/reports` 代理到 `8000` 端口。

### 检查本地服务

```bash
curl -sS -i http://127.0.0.1:8000/api/v1/health
```

确认 HTTP 状态码为 `200` 且 `data.background_ready` 为 `true`。其他响应见[运行状态说明](../../README.md#检查运行状态)。

### 可选依赖

- 连接真实 SQL Server 还需安装 Microsoft ODBC Driver 18，见 [SQL Server 配置](../deployment/配置参考.md#切换-sql-server)。macOS 驱动安装参阅 [Microsoft 官方说明](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/install-microsoft-odbc-driver-sql-server-macos)，可通过 `./.venv/bin/python -c "import pyodbc; print(pyodbc.drivers())"` 检查加载结果。
- 生成 PDF 需要 Playwright Chromium 和中文字体，安装步骤见 [PDF 运行环境](../deployment/配置参考.md#pdf-运行环境)。

## 前端开发

`frontend/src/components/` 按业务域归类。通用控件放 `common/`，跨产线报表组件放 `reports/`。Pinia 状态放 `store/modules/`，会话、设备和预加载生命周期由 `state/` 管理。组合函数放 `composables/`。Vue 组件文件名与组件名统一使用 PascalCase，目录入口保留 `index.vue`。

界面使用 shadcn-vue 的 New York 组件、Neutral 配色、Tailwind CSS 4 和 Lucide 图标，配置见 `frontend/components.json`。优先复用 `components/ui/` 的默认样式和尺寸，业务交互放在 `components/common/` 或业务域。路径别名由 `frontend/tsconfig.json` 统一配置，Vite 和 Vitest 复用同一份映射。

### Design Token 维护规范

先检查现有组件和样式的调用方，再按基础值、业务语义、组件差异三层选择变量。CSS 变量用小写连字符，按用途命名，例如 `--font-table-head`。同一用途只维护一处。跨页面重复且需要一起调整的值才进入共享层。单页差异放在最近的 scoped 容器，用组件前缀限定作用域，避免改写全局值。

KPI 迷你趋势图用 `--kpi-trend-width` 和 `--kpi-trend-height`，图例圆点用 `--legend-dot-size` 或 `--legend-dot-large`。弹窗内容可用高度扣除 `--dialog-chrome-height`，操作行间距用 `--action-row-gap`，宽松表单标签间距用 `--form-label-gap-wide`。领导报表打印表头继承工业报表的 `--blue` 等配色，纸张尺寸和分页规则留在打印模板。

派工历史和窄屏报表趋势图高度使用 `--trend-chart-height`。小弹窗宽度上限用 `--dialog-width-small`，保留容器或视口约束。大弹窗两侧各留 24px 时共用 `--overlay-width-roomy`。设置表单的常规字段最小列宽用 `--settings-field-min-width`。在居中对齐的 flex 行用 `.status-indicator` 绘制状态点，直径通过 `--status-dot-size` 调整。图标宽高和对应网格列需要同步时，在最近的共同容器设定尺寸，断点只覆盖该尺寸。

| 来源 | 职责与用法 |
| --- | --- |
| `assets/application.css`、`store/modules/theme/` | 明暗配色使用 shadcn-vue 语义变量。主题状态保存在浏览器中，根元素的 `dark` 类驱动页面和浮层。 |
| `theme/reportVariables.ts` | 为 ECharts 提供可用于画布和渐变计算的明暗色值。状态、涨跌和多序列颜色按业务含义区分。 |
| `assets/style.css` | 业务几何尺寸使用 4px 间距刻度。新组件直接用 Tailwind 的 `gap-2`、`p-4` 等标准类，已有业务样式可用对应的 `--space-2`、`--space-4`。 |
| `assets/production-report.css`、组件 scoped 样式 | 报表布局和 KPI 局部覆盖。图表高度、视口扣减、SVG、焦点热区、固定列和图片遮罩可保留专用值。不要用全局覆盖处理单个页面的几何约束。 |

- 相邻图标、操作项、表单组可分别使用 `--gap-icon/action/form`（5/7/15px）。原有紧凑和宽松内边距分别使用 `--inset-compact/roomy`（14/18px）。新增组件优先采用基础刻度。仅在同类元素需要同步调整时扩充语义变量。
- 页面标题、区块标题、正文分别用 `--font-page-title`、`--font-section-title`、`--font-body`。管理端为 22/15/14px，其他页面默认为 28/16/14px。标准控件字号为 14px。辅助说明和指标标签使用 12px。
- 紧凑标注、强调正文、引导文字和次级标题依次使用 `--font-caption/emphasis/lead/title`（11/14/18/20px），批量操作计数用 `--font-batch-count`。KPI 图标和列宽共用 `--kpi-icon-size`。列表、图表和骨架切换时，优先让尺寸取自同一变量。局部容器断点可覆盖图标变量，让图标与所在列一起调整。
- 查询控件默认高度为 36px，圆角使用 `rounded-md`。普通卡片和报表面板使用 `rounded-xl`，避免重复嵌套。
- 匹配已有原生操作控件时，`--control-height-xs/compact/sm/md/lg` 分别为 30/32/34/36/42px。普通分隔线用 `--border-width`，焦点轮廓用 `--focus-ring-width` 和 `--focus-ring-offset`，原生表单的半透明轮廓用 `--focus-outline`。弹窗和长文本浮层以 `--overlay-width-limit`（两侧各 16px）或 `--overlay-width-compact`（两侧各 12px）限制宽度。挂载到 body 的浮层只能依赖它能继承的变量。
- `AppReportTable` 与报表明细共用 `assets/table-layout.css` 的字号、表头和行高。桌面端默认表头 41px、数据行 43px，随表格容器宽度调整。工人端和含操作控件的表格保留所需的最小行高。列宽、单行和全文交互见下方表格规范。
- 生产趋势图复用 `productionTrendTheme` 的坐标轴、网格和悬停提示，月图共用 `--trend-height` 和 `--trend-padding`。图表用 `useReportChartTheme` 或`useChartPalette` 计算选项，轴线、网格、提示框、字体跟随主题，ECharts 数字字号复用 `chartLabelSize`。切换主题时重绘，保留指标色、图例辨识度和绘图参数。独立 HTML、PDF 在 `backend/app/templates/` 各模板域定义变量，静态图表沿用 `modules/reports/charts.py` 的指标常量。工业报告和综合报告的图例、坐标轴从各自模板样式表读取完整颜色值。印刷间距和字级保留 mm 和 pt，页面尺寸与分页规则直接在打印样式维护。邮件保留内联值，均不读取在线根变量。
- `assets/application.css` 将 `style.css` 放在 `business` 层，其中保留表格容器的横向滚动规则。普通未分层规则优先，重要声明的层顺序相反。先核对层、媒体条件、简写和 scoped 选择器，确需 `!important` 时限制范围并说明原因。检查浅色和深色模式，覆盖加载、空数据、失败、禁用与键盘焦点。

### 文案与排版

- 界面沿用 shadcn-vue 组件。管理端参考 Linear，侧栏、工作区和卡片使用相邻中性色，选中项通过底色和字重区分。用对齐、留白和字重区分层级。按钮用短动词，删除重复标题、装饰标签和能从当前界面看懂的辅助说明。保留完成操作或理解异常所需的提示。
- 全中文界面禁止添加英文装饰小标题、眉题和标签。业务缩写、型号与技术名称按实际含义保留。
- 标题、正文和操作控件统一沿用现有无衬线字体栈。禁止衬线体与黑体混排。
- 页面级更新已经覆盖的区域，统一从该入口更新。

### 布局与组件

- 用布局、层级和操作位置表达含义，保留必要的错误状态和数据依据。必要依据可在详情或悬停内容中查看，涉及操作的内容支持键盘和触屏。通用反馈及表单行为见[前端交互规范](frontend-interactions.md)。
- 表格、查询、日期、指标和趋势分别优先复用 `AppReportTable`、`StandardReportQuery`、`ReportPeriodPicker`、`HomeKpiCard` 和 `ReportTrendPanel`。

- 普通页面复用 `page-heading`、`page-heading__title` 和 `page-heading__actions`。生产报表采用 `production-report` 的 16px 区块间距，页头统一使用 `report-hero--query`，标题使用 `ReportHeading`，按业务选择切割机、焊接臂或图纸插图。筛选放在 `report-hero-query`。指标卡放在 `report-kpi-grid`，五项指标用 `report-kpi-grid--five`。同一指标在卡片与趋势图中使用一致颜色，数量用蓝色、长度用青色、作业时长用紫色、等待用琥珀色，保留名称和单位。
- `StandardReportQuery` 按查询容器宽度排列控件，报表页头采用 32px 控件；`ReportTrendPanel` 在窄屏保留时间范围和更新提示。`HomeKpiCard` 区分真实零值、加载骨架和无数据，失败和快照状态由页面反馈说明。`AppReportTable` 允许分页换行，表头、数据和汇总仍保持单行。

报表复杂筛选与标题组成同一查询区域，按报表容器的实际宽度切换并排或堆叠。筛选展开、布局和主题切换不得重新提交已应用条件或触发额外请求。

### 表格

- 所有页面表格，包括管理页、弹窗与图表附属表格，表头、数据与汇总单元格均保留单行。名称与编号、状态与阶段等信息横向展示，需要时拆列。操作按钮、选择控件保留完整可用宽度，窄屏由表内横向滚动承载。
- 报表和业务列表复用 `AppReportTable`。页面负责查询、行键、列定义和业务插槽。轻量设置表用 `Table` 系列，内部已有滚动容器。PDM 合并表头和跨行分组继续由 `PdmSummaryTable` 维护。
- `AppReportTable` 统一使用稳定布局。每张表指定独立的 `table-id`，列定义用稳定的 `key`，同时提供最小宽度 `min`、自动上限 `max` 和伸缩权重 `grow`。优先复用 `utils/resolveTableWidths.ts` 的 `columnWidths` 预设。定宽列设相同的上下限和零权重。吸附方向由 `fixed` 单独控制。
- `@tanstack/vue-table` 管理可见列、行模型和列宽。自动宽度作为列定义的默认值，表头拖动用 `getResizeHandler()`，键盘调整和复位通过同一套列宽状态生效。
- 表头和操作控件可提高最小宽度。弹性列优先按权重满足正文所需宽度，再按权重分配剩余空间，均受自动上限约束。分页表复用每列首次有数据时测得的正文宽度，避免翻页跳动。截断的正文保留全文提示。文字与操作共用一格时，可用 `data-truncate` 标明可截断区域，确保按钮仍能完整操作。
- 手动宽度按表和视图分别保留。超出自动上限后表格居中，空间不足时表内横滚。派发历史十列自动宽度 1560–1960px，常用六列 864–1160px。
- 服务端分页或父级已切片时只传本页数据、实际页码、每页条数和总数。页面使用外部分页器时设置 `:paginate="false"`。业务页码从 1 开始，仅在 TanStack 适配层转为从 0 开始。排序回调交给数据所属页面，表格不再排序或切片。
- 表格键盘操作见[前端交互规范](frontend-interactions.md#页签和表格)。修改时覆盖长文本、多状态、错误提示、窄容器、分页和手动调宽。

## 测试与构建

从[业务规则](../README.md#使用与业务)选取需要验证的行为。先确定具体输入、预期结果和出错后果，再选择能观察该结果的最小用例。覆盖率用于发现遗漏，不设补齐行数的目标。范围与交付门禁见[开发规范](../../AGENTS.md#测试与交付)。

- 用业务结果命名。任务被两名工人同时认领时，检查最终归属和审计记录。参阅 [Google 行为测试指南](https://testing.googleblog.com/2014/04/testing-on-toilet-test-behaviors-not.html)。
- 同一规则的边界输入使用具名参数。不同业务结果分别写用例，预期值从需求和原始数据推算。参阅 [Apple 参数化测试指南](https://developer.apple.com/documentation/testing/parameterizedtesting)。
- 在外部协议边界提供受控响应。对照 [OpenAI Python SDK](https://github.com/openai/openai-python/blob/main/tests/test_client.py) 和 [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python/blob/main/tests/test_client.py) 的示例，验证请求参数、响应状态和错误类型。涉及写入时再核对持久化结果。

以下示例均从项目根目录执行。后端可在文件路径后追加 `::用例名`，前端可用 `-t` 筛选用例。

```bash
.venv/bin/python -m pytest backend/tests/unit/test_production_reports.py
pnpm --dir frontend test tests/components/reports/period.spec.ts
pnpm --dir frontend run typecheck:tests
```

涉及真实数据库的测试需要本机回环地址的隔离服务。PostgreSQL 使用 `TEST_POSTGRES_PORT` 和可选的 `TEST_POSTGRES_PASSWORD`，MySQL 使用 `TEST_MYSQL_PORT`。夹具缺少配置或连不上库时直接报错。隔离库与测试账号见源码仓库的 `backend/tests/site.py`、`backend/tests/welding_source.py` 和 `scripts/test.compose.yaml`。部署包不含测试环境。

`pnpm --dir frontend run build` 包含类型检查、前端测试、ECharts 资源同步和 Vite 打包。Frontend CI 另跑 ESLint、覆盖率和 Chromium 回归。Backend Tests 使用隔离 PostgreSQL 18 和 MySQL 8.4。契约、生成类型与后端静态检查见[契约检查](../design/API契约与迁移约定.md#契约检查)。

### Codex 自动审查

使用 Git、Python 3.9+ 和已登录、支持本地 App Server 分页读取会话的 Codex CLI。在项目根目录用 `/hooks` 核对并分别信任 [PreToolUse、PostToolUse 和 Stop](../../.codex/hooks.json)，也可在此停用。换机器或配置变更后重新核对，并新开项目会话加载。

- 首次 Bash 或编辑前记录工作区和索引。只审查本轮在 `backend/app`、`backend/tests`、`frontend/src`、`frontend/tests`、`scripts` 和 `frontend/scripts` 下的代码及测试差异。纯文档、生成的 API 类型、vendor 和 Vue 纯样式跳过。同一工作区的并发变更无法按作者区分，并行开发用独立 worktree。
- 验证命令单独执行。通过同轮工具 ID 核对 pytest、Vitest、项目测试脚本及静态检查等命令的退出状态和代码版本。需要逐例证据时将新 JUnit XML 写入仓库内，例如 `.venv/bin/python -m pytest -q backend/tests/contracts/test_codex_review.py --junitxml=tmp/test-results/review.xml`。复合命令或未知脚本不计，旧报告、跳过、变更前的结果和仅暂存差异不能证明最终测试通过。
- 有差异才启动只读 `codex exec`。先从本轮文本和追加消息提取有原文出处的验收条件。出现历史指代时最多回看前四轮和本会话同项目计划，跨会话计划需有明确路径。再独立检查根因、简洁性、过度设计、技术债务、废弃代码、测试有效性和需求完整性。两次调用均消耗 Codex 用量。确证问题最多续做一次，仅补丁改变后复验，来源未变时复用条件。
- 源消息、必要历史、相关计划、补丁和验证摘要会提供给模型，常见敏感值做遮盖，勿在材料中放入凭据。最近审查见 `cat "$(git rev-parse --absolute-git-dir)/codex-review/latest.json"`，按轮次保留条件、来源定位、证据、逐项结论和问题。普通无变更轮次不覆盖。仅 `pass` 表示通过，`inconclusive`（如会话未持久化、授权歧义或证据不足）、`error` 和 `unresolved` 均需人工核对。

### 测试分层

| 目录 | 范围 |
| --- | --- |
| `backend/tests/unit/` | 纯计算、统计口径、模型校验。禁止连库和启动子进程 |
| `backend/tests/integration/` | 仓储、事务、迁移、真实 PostgreSQL/MySQL 查询和 HTTP 行为 |
| `backend/tests/contracts/` | OpenAPI、生成类型、响应及关键安全或部署行为 |
| `frontend/tests/components/` | 按业务域放置 Vitest 与 Vue Test Utils 用例（`.spec.ts`）和专用夹具，跨域夹具放 `frontend/tests/fixtures/` |
| `frontend/tests/e2e/` | Playwright 桌面 Chromium，通过实际页面调用应用及隔离状态库 |

后端测试用例放入上述分层目录，公共夹具与测试辅助模块仍放在 `backend/tests/`。编写规则见[开发规范](../../AGENTS.md#测试与交付)。

### 一键回归

安装本节前面列出的锁定依赖，启动 Docker。按当前平台安装 Python Playwright 和前端 Playwright 的 Chromium，并准备 PDF 中文字体。

```bash
.venv/bin/python -m playwright install chromium
pnpm --dir frontend exec playwright install chromium
./scripts/test_local.sh
```

脚本为每次运行启动独立的 PostgreSQL 与 MySQL 容器，动态分配本机端口，退出时清理测试容器与专属卷。`backend` 参数只跑后端，`e2e` 参数只跑浏览器回归及其类型检查。浏览器用例连接隔离的 PostgreSQL 状态库和 MySQL 焊接数据源。使用其他已同步的 Python 环境时可传绝对路径 `TEST_PYTHON`。覆盖率只收集和上传，测试失败仍返回非零退出码。后端报告在 `tmp/test-results/`，前端覆盖率在 `frontend/coverage/`，浏览器失败跟踪在 `frontend/test-results/`。

Backend Tests 在一个任务中运行后端回归，`pytest-xdist` 最多使用 4 个进程。每个站点使用独立的 PostgreSQL 库，焊接测试另建只读账号及隔离的 MySQL 源库。CI 检查 JUnit 报告，关键集成模块缺失、测试跳过、失败或出错均会阻止通过。

## 依赖维护

后端以 `backend/pyproject.toml` 和 `backend/uv.lock` 为唯一依赖清单与锁文件，不维护 requirements 导出文件。项目根目录的 `.venv` 是专用开发环境，显式设置 `UV_PROJECT_ENVIRONMENT`，避免与 uv 默认的 `backend/.venv` 混用。

```bash
uv lock --project backend
uv lock --project backend --check
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project backend --locked --no-build
```

主动升级单个依赖使用 `uv lock --project backend --upgrade-package 包名`；清单与锁文件一起提交。开发包含 dev 依赖组，生产安装使用 `--no-dev --extra sqlserver`。安装加 `--no-build`，缺少当前平台的二进制包时明确失败。麒麟 Python 3.11/3.12 的平台要求见 [原生部署说明](../deployment/KYLIN原生部署说明.md)。

前端只使用 pnpm 和 `frontend/pnpm-lock.yaml`。新增、移除依赖使用 `pnpm add` / `pnpm remove`，连同清单和锁文件提交；日常安装使用 `pnpm install --frozen-lockfile`。上面的 npm 命令只用于安装 pnpm 工具，不在项目中生成另一份锁文件。

CI 与 Docker 使用固定工具版本和锁文件。镜像基础依赖与离线更新校验见 [Docker 部署说明](../../README-DOCKER.md#离线部署)；依赖、Python 版本或锁文件变化时，重新构建配套运行镜像。
