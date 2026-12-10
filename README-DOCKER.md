# Docker 部署与更新

使用项目根目录的 `compose.yaml` 启动两个常驻服务，应用 `app` 和状态库 `postgres`。应用容器运行独立的 Web、Scheduler、Consumer 和 Automation 进程，每种角色各 1 个进程，沿用原有 data/reports/logs 命名卷。需要 Docker Engine 与 Compose v2。首次源码构建需要联网，构建会安装固定版本的 pnpm。

## 首先选择现场状态

| 现场 | 唯一适用流程 |
| --- | --- |
| 全新空库、无旧业务值和状态 | 以下“全新安装”：显式停机安装 017，随后初始化并核验一份配置 |
| 有历史状态、精确 016 | “迁移已有 016”：必须基于旧运行实例取证，不能使用新装清单 |
| 已是精确 017 且配置已核验 | “更新已有部署”：普通账号只读核验，绝不执行迁移或初始化 |

缺失配置、待核验、权限不符、结构漂移或无法判断现场状态时停止。不要通过删除卷、覆盖密码或修改版本记录绕过。当前程序不会在启动时创建表、导入旧文件或默认进入演示模式。

## 全新安装

在项目根目录操作。仅全新现场在当前操作用户控制的项目目录创建部署文件（独占创建，已有文件或符号链接均会失败，不覆盖）：

```bash
(umask 077; python3 -c 'from pathlib import Path; f=Path(".env").open("xb"); f.write(Path("docs/deployment/deployment.example").read_bytes()); f.close()')
```

设置真实连接和三个互不相同的强密码；原生部署把 PG 主机改为实际地址。根 `.env.example` 是旧版演示输入，不是当前新装模板。通过 HTTPS 反向代理提供服务，按实际公开来源核对 CORS 和安全 Cookie。默认 Docker 只监听回环地址 8088。

另行准备当前操作用户拥有的两个普通文件，权限 0600，存于发布目录以外的受控目录（0700）：`business.json` 为现场确认的完整 54 字段业务清单，结构、显式开关和空值见 [P3 配置维护](docs/deployment/P3业务配置迁移维护.md)；`app-password` 是普通角色的实际密码，没有结尾换行。两者都不得写入镜像、程序包、命令行参数或日志。以下命令在 Bash 下运行，`PRIVATE_DIR` 须设为该目录的绝对路径。

```bash
# 在线二选一：源码构建。此阶段仅启动 PostgreSQL，不启动应用。
dc=(docker compose)
"${dc[@]}" build app
"${dc[@]}" up -d --wait postgres

# 离线替代上述三行：导入匹配镜像后，仅使用离线 Compose
# dc=(docker compose -f compose.yaml -f compose.offline.yaml)
# bash scripts/linux/start_offline_docker.sh --check-image
# "${dc[@]}" up -d --no-build --pull never --wait postgres
```

确认处于批准的维护窗口，所有应用角色及自动拉起均已停止。以下两个命令都必须成功；仅在清单明确为演示配置且现场要求演示时，给第二条命令附加 `--demo`。

```bash
"${dc[@]}" run --rm --no-deps -T migrate python scripts/manage_postgres.py schema --include-business-configuration --confirm-stopped
"${dc[@]}" run --rm --no-deps -T --user "$(id -u):$(id -g)" \
  -v "${PRIVATE_DIR:?}/business.json:/run/cutting-business.json:ro,Z" \
  -v "${PRIVATE_DIR:?}/app-password:/run/cutting-app-password:ro,Z" \
  migrate python scripts/manage_postgres.py config-init \
  --configuration /run/cutting-business.json --app-password-file /run/cutting-app-password
"${dc[@]}" run --rm --no-deps -T app python scripts/manage_postgres.py readiness
```

挂载前确认两个文件已存在、不是符号链接；仅对这两个专用输入应用 SELinux 私有标签。若使用用户命名空间，容器内实际 UID 必须等于所见文件属主，不能以放宽权限代替。最后在线运行 `bash scripts/linux/start_docker.sh`，离线运行 `bash scripts/linux/start_offline_docker.sh`。两者均在启动前再次用普通角色执行 readiness；成功才重建应用。首次打开页面创建本地管理员。

## 迁移已有 016

先保持旧实例运行、冻结配置保存。按 [P3 受控捕获与回退](docs/deployment/P3业务配置迁移维护.md#隔离演练与以后现场使用) 在实际 Linux 主机捕获：`config-capture` 需要旧监督器 PID、可信启动交接文件、四角色实际诊断、私有输出路径；Docker 还需要真实旧容器标识。无兼容旧基线、无可信交接或现场状态不一致则停止，不能用当前 shell、模板或新的空库替代。不要把 Docker 套接字、宿主 PID 命名空间或整个私有目录交给应用容器。

使用原捕获执行 `config-precheck --legacy-capture FILE`。停旧四角色及自动拉起，等待租约释放，同批备份并验证可恢复的 PG、旧配置、文件卷和程序/镜像。以专用维护账号执行 `schema --include-business-configuration --confirm-stopped`，再 `config-migrate --legacy-capture FILE`。这些是目标现场维护步骤，不是每次更新命令。用普通账号 `readiness` 核验精确 017、权限及已核验配置，再启动。若阻断，保留证据与备份，按 P3 文档恢复；不覆盖新增业务数据。

## 更新已有部署

仅适用于已核验 017。保留原 Compose 项目名、相同 PG 目标、卷与受保护的现场部署文件，核实近期可恢复备份。在线从新程序目录执行：

```bash
bash scripts/linux/start_docker.sh
docker compose ps
docker compose logs --tail 100 app
```

脚本构建候选镜像，在旧应用仍工作时用候选镜像中的 `cutting_app` 运行只读 `readiness`，通过才重建应用。操作期间不要并行变更镜像标签、部署参数或卷。离线使用[带停机备份的更新脚本](docs/deployment/OFFLINE_DOCKER部署说明.md#已有postgresql更新)。普通更新不运行 `schema` 或 `config-init`，结构检查 `status` 不能替代 `readiness`。现场 PG 密码不会因修改部署文件而自动轮换。

当前业务配置来自 PG，不读取 `data/settings.env`；部署参数的进程环境优先于项目根文件。热改及待重启字段以“系统设置 → 配置诊断”的各角色实际状态为准。不要用 `down -v`。若需要真实麒麟、外部设备或生产凭据验收，须另在现场验证；本流程不是现场验收证明。

## 离线部署

在可联网机器上准备与目标服务器架构匹配的镜像。以下为 AMD64 示例：

```bash
docker buildx build --platform linux/amd64 -t cutting-report:local --load .
docker save -o cutting-report-image-amd64.tar cutting-report:local
```

将镜像与程序包带入内网。导入镜像后，按 [麒麟离线 Docker 部署](docs/deployment/OFFLINE_DOCKER部署说明.md) 使用 `compose.offline.yaml` 和 Linux 启动脚本；该方式挂载当前程序文件，普通功能更新不必重新导入运行环境镜像。Python 依赖统一在构建阶段通过固定版本 uv 执行 `uv sync --locked --no-dev --extra sqlserver --no-build` 安装。运行镜像必须包含与源码包相同的 `pyproject.toml`、`uv.lock`、`.python-version` 指纹；启动脚本会预检，镜像入口也会检查。上述文件变化或旧镜像没有新格式指纹时，必须重建并重新导入配套镜像；不会静默复用旧依赖。

## 健康检查与运行依赖

`app` 的容器健康探针要求 Web、PostgreSQL 和后台角色全部就绪。HTTP 健康接口仍用 `background_ready` 单独表示后台状态。Web 或 Worker 意外退出时，应用退出，由 Docker 重启整个应用容器：

```bash
docker compose ps
docker compose logs --tail 100 app
docker compose exec app python -m app.docker_runtime --health
```

容器 healthy 不代表生产 SQL、HR、PDM、能管、模型或 SMTP 已联调成功，需核对容器到内网服务的连通性。不要分享 `.env` 或 `docker compose config` 的完整输出。

镜像已包含 ODBC Driver 18、Playwright Chromium 和中文字体，HTML/PDF 保存在 reports 卷；文件下载实体保存在 data 卷。凭据、设备仪表映射、采样规则和数据保留统一见 [配置参考](docs/deployment/配置参考.md)，页面操作与接口见 [功能与接口参考](docs/project/功能与接口参考.md)。


当前版本不再支持SQLite升级/导入；旧部署须先用历史版本工具完成迁移，不能按全新安装覆盖原数据。状态库现在是必需服务，保留 postgres_data 卷且不发布5432端口；运行账号为 cutting_app，独立 migrate 服务使用 cutting_migrator。不要执行 down -v 或把旧 P4 演练数据误当作最终数据。

消费进程探针、原生部署、容量预算和旧协议迁移见[后台部署说明](docs/deployment/WEB_WORKER进程隔离升级说明.md)。
