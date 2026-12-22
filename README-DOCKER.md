# Docker 部署与更新

使用 Docker Engine 和 Compose v2 在同一台主机上运行 `app` 与 `postgres`。`app` 容器包含 Web 和 Worker 两个进程。首次从源码构建需要联网。离线环境先[准备配套镜像](#离线部署)。

## 首先选择现场状态

在更改数据库或停止旧实例前，先确定当前数据库结构版本和业务配置的核验状态。

| 当前状态 | 操作 |
| --- | --- |
| 空库，无历史配置或运行数据 | [全新安装](#全新安装) |
| 016，有历史数据 | [迁移已有 016](#迁移已有-016)。先保留旧实例的运行证据 |
| 017、018、019、020、021 或 022，配置已核验 | [停机升级至 023](#停机升级至-023) |
| 023，配置已核验 | [更新已有部署](#更新已有部署)。只检查就绪状态 |

> [!WARNING]
> 如果无法确认版本、权限或配置状态，或实际结构与版本不符，请停止操作。不要删除卷、覆盖密码或修改迁移记录。旧 SQLite 部署需先用对应历史版本的工具完成迁移。

## 全新安装

仅对全新空库执行以下步骤。所有命令都在项目根目录的同一个 Bash 会话中运行。任一步失败时先排查原因，再继续操作。

### 1. 准备部署配置

在当前用户控制的项目目录创建 `.env`。命令遇到已有文件或符号链接时退出，不会覆盖原文件。

```bash
(umask 077; python3 -c 'from pathlib import Path; f=Path(".env").open("xb"); f.write(Path("docs/deployment/deployment.example").read_bytes()); f.close()')
```

编辑 `.env`，填写实际连接参数，为数据库管理员、维护账号和应用账号分别设置不同的强密码。新装使用 `docs/deployment/deployment.example`，根目录的 `.env.example` 提供相同的部署参数。

应用默认只监听宿主机回环地址的 `8088` 端口。通过 HTTPS 反向代理提供服务时，按对外地址配置 CORS 和安全 Cookie。

### 2. 准备初始化文件

将 `PRIVATE_DIR` 设为发布目录之外的受控目录绝对路径。目录权限设为 `0700`。以下文件须由当前用户拥有，权限为 `0600`，不能是符号链接。

| 文件 | 内容 |
| --- | --- |
| `business.json` | [完整业务配置清单](docs/deployment/业务配置迁移维护.md#全新空库) |
| `app-password` | `cutting_app` 的实际密码，末尾不加换行 |

仅为这两个文件使用 SELinux 私有标签。启用用户命名空间时，确认容器内实际 UID 与文件属主一致，不要放宽文件权限。不要将文件内容写入程序包、镜像、命令行或日志。

### 3. 启动 PostgreSQL

根据网络环境选择一组命令。此时只启动数据库。

**在线构建**

```bash
dc=(docker compose)
"${dc[@]}" build app
"${dc[@]}" up -d --wait postgres
```

**离线安装**

导入[配套镜像](docs/deployment/OFFLINE_DOCKER部署说明.md#全新安装)后运行以下命令。

```bash
dc=(docker compose -f compose.yaml -f compose.offline.yaml)
bash scripts/linux/start_offline_docker.sh --check-image
"${dc[@]}" up -d --no-build --pull never --wait postgres
```

### 4. 安装数据库结构并初始化业务配置

> [!IMPORTANT]
> 确认已进入获准的维护窗口，所有应用进程及自动重启机制均已停止。已有业务数据的数据库禁止执行 `config-init`。

使用维护账号安装 023。

```bash
"${dc[@]}" run --rm --no-deps -T migrate python scripts/manage_postgres.py schema --include-business-configuration --confirm-stopped
```

确认上一步成功后导入业务配置。仅当现场要求演示且清单明确为演示模式时，才在命令末尾追加 `--demo`。

```bash
"${dc[@]}" run --rm --no-deps -T --user "$(id -u):$(id -g)" \
  -v "${PRIVATE_DIR:?}/business.json:/run/cutting-business.json:ro,Z" \
  -v "${PRIVATE_DIR:?}/app-password:/run/cutting-app-password:ro,Z" \
  migrate python scripts/manage_postgres.py config-init \
  --configuration /run/cutting-business.json --app-password-file /run/cutting-app-password
```

### 5. 验证配置并启动应用

用普通运行账号检查数据库版本、权限和配置。

```bash
"${dc[@]}" run --rm --no-deps -T app python scripts/manage_postgres.py readiness
```

命令成功时返回 `schema` 和 `revision`。例如，配置修订号为 1 的新库会返回以下结果。

```json
{"schema": "023_access_roles", "revision": 1}
```

确认 `schema` 为 `023_access_roles`，再按部署方式选择一个启动脚本。脚本再次检查就绪状态，通过后才重建应用。

| 部署方式 | 命令 |
| --- | --- |
| 在线 | `bash scripts/linux/start_docker.sh` |
| 离线 | `bash scripts/linux/start_offline_docker.sh` |

启动后[检查运行状态](#健康检查与运行依赖)，再[创建首个本地管理员](README.md#登录系统)。

## 迁移已有 016

保持旧实例运行，冻结配置保存。按[迁移 016 业务配置](docs/deployment/业务配置迁移维护.md#迁移已有-016)完成取证、预检、停机备份和迁移。禁止向应用容器开放 Docker 套接字、宿主 PID 命名空间或整个私有目录。

迁移后以普通账号执行 `readiness`，确认精确 023、权限和已核验配置后再启动。遇到阻断时保留证据和备份，按[待核验恢复](docs/deployment/业务配置迁移维护.md#待核验记录恢复)或[回退方案](docs/deployment/业务配置迁移维护.md#回退到-016)处理，保留新增业务数据。

## 停机升级至 023

023 增加自定义角色、账号绑定和授权审计。升级不改变已有管理员和工人的权限，不需要按产线授权。

从 021 或更早版本升级时，022 给本地文件清单和派发任务增加修订号，给邮件增加独立的归档重建计数。现有清单保留，旧文件的修订号从 0 开始，无需重做首次导入。升级后首次使用旧缓存时需要从 FO 重新下载核对。

从 020 或更早版本升级时，021 还会新增首页项目问题清单。管理员共享同一份清单，升级时不预填问题。

从 019 或更早版本升级时，020 还会增加按账号和资料库保存项目选择的表，原有账号首次进入时默认显示全部项目。

从 018 或更早版本升级时，019 还会为告警报告和自动化预约记录数据来源。升级前让待生成报表及预约执行完毕。未记录来源的旧切割任务和预约无法安全续跑，需在升级后核对来源并重新提交。已生成的文件保持原样。

历史告警报告仅在所有原事件都能追溯到同一来源时自动归属。无法归属的报告保留在库中，不对任何设备开放。

> [!WARNING]
> 从 017 或更早版本升级时，018 会永久删除 `app_state.system_incidents` 和 `app_state.operations_samples` 的全部记录。业务配置、设备告警、数据库端口监控、邮件和租约保留。

### 准备升级

1. 在旧部署目录运行原版 `readiness`。确认结构为 017、018、019、020、021 或 022，配置已核验。记录当前 `revision`。
2. 在新目录沿用原 Compose 项目名、数据库、凭据和命名卷。在线环境运行 `dc=(docker compose)` 和 `"${dc[@]}" build app`。离线环境运行 `dc=(docker compose -f compose.yaml -f compose.offline.yaml)` 和 `bash scripts/linux/start_offline_docker.sh --check-image`。
3. 停止旧应用和自动重启机制，保持 PostgreSQL 运行。等待旧连接和租约释放。
4. [备份数据库、卷、旧程序及部署文件](docs/deployment/PostgreSQL状态库迁移.md#备份与回退)。确认同一时点的备份可以恢复。

### 检查并迁移数据库

在新程序目录使用准备升级时的 Bash 会话检查结构。

```bash
"${dc[@]}" run --rm --no-deps -T migrate python scripts/manage_postgres.py status
```

只有 `postgres_versions` 末项为 `017_business_configuration`、`018_remove_system_operations`、`019_report_sources`、`020_pdm_project_preferences`、`021_project_issues` 或 `022_dispatch_delivery` 时，才执行以下命令。

```bash
"${dc[@]}" run --rm --no-deps -T migrate python scripts/manage_postgres.py schema --include-business-configuration --confirm-stopped
```

确认迁移成功后检查就绪状态。不要运行 `config-init`。

```bash
"${dc[@]}" run --rm --no-deps -T app python scripts/manage_postgres.py readiness
```

确认 `schema` 为 `023_access_roles` 且 `revision` 与升级前一致，再运行[对应启动脚本](#5-验证配置并启动应用)。回退到 017、018、019、020、021 或 022 时，恢复同一批数据库和文件备份。旧程序不能直接使用 023。

## 更新已有部署

仅适用于已核验的 023。保留原 Compose 项目名、数据库地址、命名卷和现场部署文件。确认有可恢复的备份。离线环境使用[离线更新脚本](docs/deployment/OFFLINE_DOCKER部署说明.md#已有postgresql更新)。

在线环境从新程序目录启动更新。更新期间不要并行修改镜像标签、部署参数或卷。

```bash
bash scripts/linux/start_docker.sh
```

脚本在旧应用运行期间构建候选镜像，并以 `cutting_app` 执行只读 `readiness`。检查通过才重建应用。`status` 只检查结构，不能替代 `readiness`。普通更新不执行 `schema` 或 `config-init`。

部署文件的修改不会自动轮换数据库密码。重启和热加载规则见[配置参考](docs/deployment/配置参考.md#来源优先级与生效规则)。

## 离线部署

在联网机器上为目标架构构建并导出应用镜像。以下命令适用于 AMD64。

```bash
docker buildx build --platform linux/amd64 -t cutting-report:local --load .
docker save -o cutting-report-image-amd64.tar cutting-report:local
```

将应用镜像、匹配的 PostgreSQL 镜像和程序包带入内网。根据[离线部署说明](docs/deployment/OFFLINE_DOCKER部署说明.md)核对架构及依赖指纹，再导入镜像。

## 健康检查与运行依赖

在项目根目录检查容器状态、最近的应用日志和进程探针。

```bash
docker compose ps
docker compose logs --tail 100 app
docker compose exec app python -m app.docker_runtime --health
```

`app` 显示 `healthy` 且探针成功时，Web、PostgreSQL 和后台角色均已就绪。HTTP 接口将后台状态单独放在 `data.background_ready` 中。见[健康响应示例](README.md#检查运行状态)。

Web 或 Worker 意外退出时，Docker 会重启整个应用容器。排查故障时不要分享 `.env` 或 `docker compose config` 的完整输出。

镜像已包含 ODBC Driver 18、Playwright Chromium 和中文字体，HTML/PDF 保存在 reports 卷；文件下载实体保存在 data 卷。凭据、设备仪表映射、采样规则和数据保留统一见 [配置参考](docs/deployment/配置参考.md)，页面操作与接口见 [功能与接口参考](docs/project/功能与接口参考.md)。

保留 `postgres_data` 和 `data`、`reports`、`logs` 命名卷。不要运行 `docker compose down -v`。PostgreSQL 默认不向宿主机发布 `5432` 端口。

后台角色探针、原生部署、容量预算和旧协议迁移见[后台部署说明](docs/deployment/WEB_WORKER进程隔离升级说明.md)。
