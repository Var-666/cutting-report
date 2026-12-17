# 开发指南

本页说明源码开发环境、常用命令和依赖维护。部署操作从 [文档目录](../README.md) 选择对应流程，业务边界与测试要求见 [开发规范](../../AGENTS.md)。

## 环境准备

- Python：默认版本见 [`backend/.python-version`](../../backend/.python-version)，当前为 3.12.14。
- uv：0.13.6，与 `backend/pyproject.toml` 的 `required-version` 一致；安装方式见 [uv 官方说明](https://docs.astral.sh/uv/getting-started/installation/)。
- Node.js：至少 22.18；pnpm 版本由 `frontend/package.json` 的 `packageManager` 固定，当前为 10.34.9。
- PostgreSQL：准备可从本机访问的 PostgreSQL 18，按 [状态库维护说明](../deployment/PostgreSQL状态库迁移.md) 创建账号并安装 Schema。

演示模式使用模拟生产数据，仍需 PostgreSQL 保存账号、会话、快照和任务记录。

## 安装与配置

以下命令在项目根目录执行，适用于 macOS/Linux。已有 `.env` 时跳过复制；已有虚拟环境时先确认其归属，uv 同步会移除该环境中未声明的额外依赖。

```bash
test -e .env || (umask 077 && cp docs/deployment/deployment.example .env)
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project backend --locked --no-build --extra sqlserver
npm install --global pnpm@10.34.9
cd frontend
pnpm install --frozen-lockfile
cd ..
```

本地开发在 `.env` 中设置 `APP_ENV=development`，根据本地 HTTP/HTTPS 配置 `AUTH_COOKIE_SECURE`。将 `POSTGRES_HOST/PORT/DATABASE/USER/PASSWORD` 配置为本机可访问的状态库。模板中的 `POSTGRES_HOST=postgres` 是 Compose 服务名，直接在宿主机运行 Python 时应改为实际地址。应用使用 `cutting_app`，结构维护使用 `cutting_migrator`；普通启动不会安装 Schema。

新建状态库需先[初始化并核验业务配置](../deployment/业务配置迁移维护.md#全新空库)。已有运行数据时参见 [配置来源与生效规则](../deployment/配置参考.md#来源优先级与生效诊断)。

## 本地启动

分别在独立终端启动下列进程。后端命令均从项目根目录执行，各进程使用同一份配置与状态库。

```bash
# Web API
./.venv/bin/python -m uvicorn app.main:app --factory --app-dir backend --reload --port 8000
```

```bash
# 后台 Worker，包含周期调度、任务消费、自动化及邮件
PYTHONPATH=backend ./.venv/bin/python -m app.worker
```

```bash
# 前端
cd frontend
pnpm run dev
```

访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)，Vite 将 `/api` 和 `/reports` 请求代理到本机 8000 端口。

开发环境通过 `--extra sqlserver` 安装 Pyright 检查所需的 `pyodbc`，后续 uv 同步时保留该参数。连接真实 SQL Server 还需安装 Microsoft ODBC Driver 18，见 [SQL Server 配置](../deployment/配置参考.md#切换-sql-server)。macOS 驱动安装参阅 [Microsoft 官方说明](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/install-microsoft-odbc-driver-sql-server-macos)，可通过 `./.venv/bin/python -c "import pyodbc; print(pyodbc.drivers())"` 检查加载结果。

生成 PDF 需要 Playwright Chromium 和中文字体，安装步骤见 [PDF 运行环境](../deployment/配置参考.md#pdf-运行环境)。

## 前端开发

`frontend/src/components/` 按业务域归类。通用控件放 `common/`，跨产线报表组件放 `reports/`。Pinia 状态放 `store/modules/`，会话、设备和预加载生命周期由 `state/` 管理。组合函数放 `composables/`。Vue 组件文件名与组件名统一使用 PascalCase，目录入口保留 `index.vue`。

主题默认值和选项分别放在 `theme/settings.ts` 和 `theme/options.ts`。菜单容器标识在 `layouts/menuIds.ts` 维护。路径别名在 `frontend/tsconfig.json` 的 `compilerOptions.paths` 维护，Vite 和 Vitest 复用同一份映射。

### Design Token 维护规范

先检查现有组件和样式的调用方，再按基础值、业务语义、组件差异三层选择变量。CSS 变量用小写连字符，按用途命名，例如 `--font-table-head`。同一用途只维护一处。跨页面重复且需要一起调整的值才进入共享层。单页差异放在最近的 scoped 容器，用组件前缀限定作用域，避免改写全局值。

KPI 迷你趋势图用 `--kpi-trend-width` 和 `--kpi-trend-height`，图例圆点用 `--legend-dot-size` 或 `--legend-dot-large`。弹窗内容可用高度扣除 `--dialog-chrome-height`，操作行间距用 `--action-row-gap`，宽松表单标签间距用 `--form-label-gap-wide`。领导报表打印表头继承工业报表的 `--blue` 等配色，纸张尺寸和分页规则留在打印模板。

派工历史和窄屏报表趋势图高度使用 `--trend-chart-height`。小弹窗宽度上限用 `--dialog-width-small`，保留容器或视口约束。大弹窗两侧各留 24px 时共用 `--overlay-width-roomy`。设置表单的常规字段最小列宽用 `--settings-field-min-width`。在居中对齐的 flex 行用 `.status-indicator` 绘制状态点，直径通过 `--status-dot-size` 调整。图标宽高和对应网格列需要同步时，在最近的共同容器设定尺寸，断点只覆盖该尺寸。

| 来源 | 职责与用法 |
| --- | --- |
| `frontend/src/theme/settings.ts`、`preset/`、`store/modules/theme/` | 默认值、预设和当前主题。通过 `shared.ts` 生成明暗色阶和 Naive UI overrides，保留 Info 跟随主色、圆角和辅助模式。组件优先用尺寸 props，个别差异用局部 `theme-overrides`。 |
| `theme/vars.ts`、`App.vue`、`theme/reportVariables.ts` | Soybean 颜色为 RGB 通道，写成 `rgb(var(--container-bg-color))` 或 `rgb(var(--info-color) / .1)`。App 从 Naive UI 桥接的文字、边框、悬停色是完整值，直接写 `var(--text-color-1)`、`var(--theme-border-color)`、`var(--theme-hover-color)`。状态、涨跌、品牌和多序列颜色按业务含义区分。 |
| `assets/style.css`、`frontend/uno.config.ts` | `--space-1/2/3/4/6` 分别为 4/8/12/16/24px。半档用 `--space-half`（2px），较大留白可选 `--space-5/7/8/10`（20/28/32/40px）。Uno 间距后缀 `tight/field/inset/panel` 对应前四档，如 `gap-field`、`px-panel`。已有紧凑组合与内容组可用 `--gap-compact`（6px）与 `--gap-content`（10px）。表单标签与控件间用 `--form-label-gap`（6px）。优先用标准刻度，避免就近取整。 |
| `assets/production-report.css`、组件 scoped 样式 | 报表布局和 KPI 局部覆盖。图表高度、视口扣减、SVG、焦点热区、固定列和图片遮罩可保留专用值。不要用全局覆盖处理单个页面的几何约束。 |

- 相邻图标、操作项、表单组可分别使用 `--gap-icon/action/form`（5/7/15px）。原有紧凑和宽松内边距分别使用 `--inset-compact/roomy`（14/18px）。新增组件优先采用基础刻度。仅在同类元素需要同步调整时扩充语义变量。
- 页面标题、区块标题、正文分别用 `--font-page-title`（28px）、`--font-section-title`（16px）、`--font-body`（13px）。说明、控件、表头、指标标签分别用 `--font-auxiliary`、`--font-control`、`--font-table-head`、`--font-kpi-label`（均为 12px）。Uno 的 `text-auxiliary`、`text-section` 还会设置行高，替换前核对计算样式。需保留原行高时只指定字号，如 `text-[length:var(--font-auxiliary)]`。普通 KPI 用 `--font-kpi-value`（24px），主报表局部设为 28px，首页用 `--font-home-kpi-value`（30px）。
- 紧凑标注、强调正文、引导文字和次级标题依次使用 `--font-caption/emphasis/lead/title`（11/14/18/20px），批量操作计数用 `--font-batch-count`。KPI 图标和列宽共用 `--kpi-icon-size`。列表、图表和骨架切换时，优先让尺寸取自同一变量。局部容器断点可覆盖图标变量，让图标与所在列一起调整。
- 查询控件用 `--control-height`（40px）和 `--control-radius`，保留 Naive UI 原生尺寸级别。普通卡片和报表面板用 `--card-radius`（8px）、`--report-panel-radius`（10px），复用容器背景、主题边框和 `--theme-shadow`，避免重复嵌套。
- 匹配已有原生操作控件时，`--control-height-xs/compact/sm/md/lg` 分别为 30/32/34/36/42px。普通分隔线用 `--border-width`，焦点轮廓用 `--focus-ring-width` 和 `--focus-ring-offset`，原生表单的半透明轮廓用 `--focus-outline`。弹窗和长文本浮层以 `--overlay-width-limit`（两侧各 16px）或 `--overlay-width-compact`（两侧各 12px）限制宽度。挂载到 body 的浮层只能依赖它能继承的变量。
- `AppReportTable` 采用 `--table-row-height`（44px）和 `--table-cell-padding`（6px 14px）。列宽、单行和全文交互见下方表格规范。
- 图表用 `useReportChartTheme` 或现有 `useThemeVars` 计算选项，轴线、网格、提示框、字体跟随主题，ECharts 数字字号复用 `chartLabelSize`。切换主题时重绘，保留指标色、图例辨识度和绘图参数。独立 HTML、PDF 在 `backend/app/templates/` 各模板域定义变量，静态图表沿用 `modules/reports/charts.py` 的指标常量。工业报告和综合报告的图例、坐标轴从各自模板样式表读取完整颜色值。印刷间距和字级保留 mm 和 pt，页面尺寸与分页规则直接在打印样式维护。邮件保留内联值，均不读取在线根变量。
- `assets/application.css` 将 `style.css` 放在 `legacy` 层，其中保留表格容器的横向滚动规则。普通未分层规则优先，重要声明的层顺序相反。先核对层、媒体条件、简写和 scoped 选择器，确需 `!important` 时限制范围并说明原因。检查浅色、深色、自定义主色和预设，覆盖加载、空数据、失败、禁用与键盘焦点。

### 文案与排版

- 界面采用 Apple 式的简洁与克制。用对齐、留白和字重区分层级。按钮用短动词，删除重复标题、装饰标签和能从当前界面看懂的辅助说明。保留完成操作或理解异常所需的提示。
- 全中文界面禁止添加英文装饰小标题、眉题和标签。业务缩写、型号与技术名称按实际含义保留。
- 标题、正文和操作控件统一沿用现有无衬线字体栈。禁止衬线体与黑体混排。
- 页面级更新已经覆盖的区域，统一从该入口更新。

### 布局与组件

- 用布局、层级和操作位置表达含义，保留必要的错误状态和数据依据。必要依据可在详情或悬停内容中查看，涉及操作的内容支持键盘和触屏。通用反馈及表单行为见[前端交互规范](frontend-interactions.md)。
- 表格、查询、日期、指标和趋势分别优先复用 `AppReportTable`、`StandardReportQuery`、`ReportPeriodPicker`、`HomeKpiCard` 和 `ReportTrendPanel`。

- 普通页面复用 `page-heading`、`page-heading__title` 和 `page-heading__actions`。生产报表采用 `production-report` 的 16px 区块间距，页头统一使用 `report-hero--query`，标题和筛选分别放在 `report-hero-copy` 和 `report-hero-query`，沿用桌面 28px 标题及 40px 查询控件。指标卡放在 `report-kpi-grid`，五项指标用 `report-kpi-grid--five`。页面负责指标内容、可用筛选和趋势，已有头图沿用共享样式。
- `StandardReportQuery` 按查询容器宽度排列 40px 控件；`ReportTrendPanel` 在窄屏保留时间范围和更新提示。`HomeKpiCard` 区分真实零值、加载骨架和无数据，失败和快照状态由页面反馈说明。`AppReportTable` 允许分页换行，表头、数据和汇总仍保持单行。

- 首页保持现有布局。门户按产线独立读取月累计，统计截止与统计生成时间分开显示，不跨工艺合计；切割概览按模块保留成功结果并重试失败项。焊接入口见[公共导航与产线范围](architecture.md#公共导航与产线范围)。

报表复杂筛选与标题组成同一查询区域，按报表容器的实际宽度切换并排或堆叠。筛选展开、布局和主题切换不得重新提交已应用条件或触发额外请求。

### 表格

- 所有页面表格，包括管理页、弹窗与图表附属表格，表头、数据与汇总单元格均保留单行。名称与编号、状态与阶段等信息横向展示，需要时拆列。操作按钮、选择控件保留完整可用宽度，窄屏由表内横向滚动承载。
- 默认按当前页表头、数据、汇总的最长实际显示内容测量列宽。表格铺满容器，剩余宽度按内容宽度比例分配。文本自动宽度连同单元格留白最多 360px，超出后省略并在悬停时展示全文。操作和选择列按实际控件宽度计算。
- 使用 `AppReportTable` 的列边界拖动调宽，键盘可聚焦列边界并用左右方向键调宽。分页、数据或可见性变化后重新测量，保留手动宽度。避免内层固定宽度和重复截断影响拖动与全文悬停。改表格时覆盖长文本、多状态、错误提示及窄屏。

## 测试与构建

日常修改按影响范围执行定向测试；下列路径替换为实际受影响的测试文件或用例。

```bash
# 项目根目录：单个后端用例
./.venv/bin/python -m pytest backend/tests/integration/test_operations_logs.py::test_log_instance_filter_applies_before_scan_budget
```

涉及真实数据库的测试需要本机回环地址的隔离服务。PostgreSQL 使用 `TEST_POSTGRES_PORT` 和可选的 `TEST_POSTGRES_PASSWORD`，MySQL 使用 `TEST_MYSQL_PORT`。夹具缺少配置或连不上库时直接报错。隔离库与测试账号见源码仓库的 `backend/tests/postgres_fixtures.py` 和 `scripts/test.compose.yaml`。部署包不含测试环境。

```bash
# frontend/：单个前端用例
pnpm test tests/components/operations/operations-browser.spec.ts -t 'incident log links'

# frontend/：类型检查
pnpm run typecheck
pnpm run typecheck:tests

# frontend/：正式构建，包含完整前端测试
pnpm run build
```

`pnpm run build` 依次执行类型检查、前端测试、ECharts 资源同步和 Vite 打包，失败即停止。Frontend CI 运行 ESLint、类型检查、Vitest 覆盖率和打包，并用同一隔离脚本运行 Chromium 浏览器回归。Backend Tests 在隔离 PostgreSQL 18 和 MySQL 8.4 上运行完整后端测试。事务、租约、并发等用例及断言应保留。若将耗时压力测试分层，须保留独立的自动化检查。API contracts CI 另检查隔离 PostgreSQL 响应契约和生成类型漂移，执行要求见[契约检查](../design/API契约与迁移约定.md#契约检查)。

修改接口模型后按 [API 契约说明](../design/API契约与迁移约定.md#生成类型) 更新生成类型并验证受影响的响应及调用。

API contracts CI 对整个 `backend/app` 运行 Pyright，统一使用 `basic` 检查参数、返回值和可空类型。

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

后端使用 `pytest-xdist` 并行。Backend Tests 将完整后端套件分为四组，在独立 runner 和数据库中运行。`backend` 合并检查汇总各组的 JUnit 和覆盖率，要求关键集成用例执行且零跳过。复现单组可运行 `scripts/test_local.sh backend --test-shard 1/4`。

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
