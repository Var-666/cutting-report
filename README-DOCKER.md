# Docker 部署与更新

使用项目根目录的 `compose.yaml` 启动两个常驻服务，应用 `app` 和状态库 `postgres`。应用容器运行独立的 Web、Scheduler、Consumer 和 Automation 进程，默认有 1 个 Consumer，沿用原有 data/reports/logs 命名卷。需要 Docker Engine 与 Compose v2。首次源码构建需要联网，构建会安装固定版本的 pnpm。

## 首次部署

将源码包解压到固定目录，在项目根目录执行：

```bash
cp .env.example .env
```

已有 `.env` 时跳过复制，保留原配置。按 [配置参考](docs/deployment/配置参考.md) 填写生产数据源和只读连接；模板默认显式演示模式。

源码包生成前执行前端类型检查和测试。部署时 Docker 构建直接执行前端打包。

```bash
docker compose build app
docker compose up -d --wait postgres
docker compose run --rm --no-deps migrate python scripts/manage_postgres.py schema
docker compose up -d --wait --wait-timeout 180 app
docker compose ps
docker compose logs --tail 100 app
```

默认地址为 `http://127.0.0.1:8088`，首次打开创建本地管理员。如需内网访问，在 `.env` 设置 `DOCKER_BIND_ADDRESS=0.0.0.0`，由管理员限制防火墙来源；正式环境由反向代理提供 HTTPS。端口由 `DOCKER_PORT` 控制。

## 更新已有部署

首次从旧单进程或旧设备结构升级，先备份 `.env`、完整 data/reports 卷并停止旧服务，按 [Web/Worker 升级与回滚](docs/deployment/WEB_WORKER进程隔离升级说明.md) 和 [PostgreSQL迁移](docs/deployment/PostgreSQL状态库迁移.md) 核对迁移条件。不能直接启动第二套实例或猜测历史数据归属。

保留原 Compose 项目名及卷配置。从旧分容器部署切换时，先用旧目录的 Compose 执行 `docker compose stop app scheduler worker automation`，再更新程序。确认数据库已按对应版本的维护步骤准备完成后，构建并重建应用容器：

```bash
docker compose up -d --no-deps --build --remove-orphans --wait --wait-timeout 180 app
```

只修改应用的宿主机 `.env` 时，重新创建应用容器以更新注入的环境变量：

```bash
docker compose up -d --no-deps --force-recreate --wait --wait-timeout 180 app
```

`docker compose restart` 不会重新注入环境变量。管理员保存的 `data/settings.env` 优先于进程环境和 `.env`；产线、数据库连接及自动化/SMTP按新操作热加载；SQL容量、PG连接、模型等冷配置需重启四个应用进程，具体范围以[配置参考](docs/deployment/配置参考.md)为准。在“系统设置 → 配置诊断”核对来源、保存目标与四个应用进程的实际状态。

停止服务可使用 `docker compose down`，保留命名卷；不要使用 `down -v`，它会删除运行数据。回滚条件与操作见后台进程升级文档。

## 离线部署

在可联网机器上准备与目标服务器架构匹配的镜像。以下为 AMD64 示例：

```bash
docker buildx build --platform linux/amd64 -t cutting-report:local --load .
docker save -o cutting-report-image-amd64.tar cutting-report:local
```

将镜像与程序包带入内网。导入镜像后，按 [麒麟离线 Docker 部署](docs/deployment/OFFLINE_DOCKER部署说明.md) 使用 `compose.offline.yaml` 和 Linux 启动脚本；该方式挂载当前程序文件，普通功能更新不必重新导入运行环境镜像。Python 依赖统一在构建阶段通过固定版本 uv 执行 `uv sync --locked --no-dev --extra sqlserver --no-build` 安装。运行镜像必须包含与源码包相同的 `pyproject.toml`、`uv.lock`、`.python-version` 指纹；启动脚本会预检，镜像入口也会检查。上述文件变化或旧镜像没有新格式指纹时，必须重建并重新导入配套镜像；不会静默复用旧依赖。

## 健康检查与运行依赖

`app` 的容器健康探针要求 Web、PostgreSQL 和后台角色全部就绪。HTTP 健康接口仍用 `background_ready` 单独表示后台状态。任一角色进程意外退出时，应用退出，由 Docker 重启整个应用容器：

```bash
docker compose ps
docker compose logs --tail 100 app
docker compose exec app python -m app.docker_runtime --health
```

容器 healthy 不代表生产 SQL、HR、PDM、能管、模型或 SMTP 已联调成功，需核对容器到内网服务的连通性。不要分享 `.env` 或 `docker compose config` 的完整输出。

镜像已包含 ODBC Driver 18、Playwright Chromium 和中文字体，HTML/PDF 保存在 reports 卷；文件下载实体保存在 data 卷。凭据、设备仪表映射、采样规则和数据保留统一见 [配置参考](docs/deployment/配置参考.md)，页面操作与接口见 [功能与接口参考](docs/project/功能与接口参考.md)。


当前版本不再支持SQLite升级/导入；旧部署须先用历史版本工具完成迁移，不能按全新安装覆盖原数据。状态库现在是必需服务，保留 postgres_data 卷且不发布5432端口；运行账号为 cutting_app，独立 migrate 服务使用 cutting_migrator。不要执行 down -v 或把旧 P4 演练数据误当作最终数据。

Consumer 默认 1 个进程。通过 `CONSUMER_REPLICAS` 调整数量并重建应用容器。实例探针、原生部署、容量预算和旧协议迁移见[后台部署说明](docs/deployment/WEB_WORKER进程隔离升级说明.md)。
