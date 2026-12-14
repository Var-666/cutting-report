---
name: verify-app
description: 使用隔离 FastAPI、Vue 和 Playwright 桌面 Chromium 验证切割生产智能产报系统。用于首页、切割报表、焊接报表、设备管理、告警中心的交互回归、截图取证和运行时错误排查。
---

先读项目 AGENTS.md、检查 git status 与 git diff，再按 [功能索引](features/README.md) 选择一条路径。所有命令从仓库根执行，禁止接入现场、改业务逻辑或复用用户会话。

## Launch

使用 Docker Compose、lsof、Node ≥22.18、项目锁定的 pnpm 和 .venv。首次安装按 [开发指南](../../../docs/project/development.md) 准备依赖，仅在空环境执行以下初始化。

```bash
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project backend --locked --no-build --extra sqlserver
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend exec playwright install chromium
```

```bash
.agents/skills/verify-app/scripts/run alarms
```

普通开发用 `.venv/bin/python -m uvicorn app.main:app --factory --app-dir backend --reload --port 8000` 与 `pnpm --dir frontend run dev`（5173 代理到 8000）。验证时只执行 run。它沿用 scripts/test_local.sh 的 scripts/test.compose.yaml，在随机项目和本机端口启动 PostgreSQL 18、MySQL 8.4。backend/tests/e2e_server.py 在临时目录构建 Vite，初始化隔离状态库、迁移、管理员、演示切割数据、MySQL 焊接数据及快照和告警，随后由 Uvicorn 同源提供页面与 API。无需复制 .env、另起 Worker 或手工建表。每次使用新浏览器和独立数据库，可并行，勿共享服务。

## Doctor

在运行器内执行。先用 lsof 确认监听者是本次 Python PID，随后由 frontend/tests/e2e/session-fixture.ts 在真实表单登录并检查目标路径。只读探针用同一浏览器的 `page.request.get('/api/v1/auth/status')`，要求 200、data.authenticated 为 true、data.user.role 为 admin。看到 Doctor OK 才继续交互。异常先查这三项和本次启动输出，端口冲突或夹具失败即停止，勿切换到已有服务。

## Drive

按索引替换 alarms。脚本用 1440×900 Chromium，按角色、名称、行内业务值定位，等待实际响应和界面状态。只运行任务涉及的路径。需要扩展时沿用 frontend/tests/e2e 的断言，禁止注入应用状态、模拟内部接口或用固定等待替代断言。

## Evidence

保留输出中的 tmp/verify-app/功能-随机串/ 下 before.png、after.png 和 result.json。核对动作、前后状态、请求方法、路径、状态码和关键筛选条件。出现 pageerror、console.error、请求失败、HTTP 错误或断言失败均须报告，缺图、无 PASS 或退出非零不可判通过。仅记录错误类型或位置，勿保存请求头、口令、Cookie 和原始响应。设备切换检查无配置写请求。未来涉及下载需核验文件内容，写入需重新读取验证；仅在隔离环境验证副作用，外部系统只用已有边界夹具。禁止凭演示模式推断没有网络访问。

## Cleanup

正常、失败或 Ctrl-C 时 run 自动结束本次服务并等待退出，删除临时构建目录，按独立 Compose 项目 down --volumes。确认本次容器已移除、端口释放、证据仍可读。强制中断后先核对输出中的项目、端口与 PID，手工清理仅限本次资源，禁止按进程名结束程序。

## Helpers

scripts/run 是唯一入口。其内部在仓库根调用 `node .agents/skills/verify-app/scripts/drive.mjs "$1" "$port" "$out"`，三个参数由 run 提供。不要单独对外部地址运行驱动。更新页面或数据后同步维护 features 和脚本。
