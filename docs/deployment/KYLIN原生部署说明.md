# 麒麟 V10 原生部署说明

用一个原生系统服务运行 `./scripts/linux/start_kylin.sh`。脚本调用 `app.docker_runtime`，管理 Web 和 Worker 两个应用进程。Worker 内运行 Scheduler、Consumer 和 Automation。systemd 服务设置 `Restart=on-failure` 和 `RestartSec=5s`。已有单角色服务的现场先停止并停用旧服务，等待租约释放后再启动。升级与回滚见[应用进程部署](WEB_WORKER进程隔离升级说明.md)。

本方式不使用 Docker。Docker Hub 无法拉取 `hello-world` 不影响原生部署，但服务器仍需能够安装 Python 依赖和 Playwright Chromium。

## 服务器准备

- x86_64 麒麟 Linux Advanced Server V10；
- Python 3.11 或 3.12，以及 uv 0.13.6；
- `unixODBC`、`unixODBC-devel` 和 Microsoft ODBC Driver 18 for SQL Server；
- 到生产库、工人库、能管平台和文件接口的内网连通性；
- 应用监听回环地址的 8000 端口，由本机反向代理提供外部访问。

项目包已经包含构建后的前端文件，服务器不需要安装 Node.js。

Web 和 Worker 使用同一个部署账号，确保该账号能在项目 `logs/` 下创建 `operations/`，目录权限 0700、日志段权限 0600。Consumer 使用固定租约。通过 systemd 可查看整个应用的标准输出。升级前应用编号迁移，保留与巡检方式见[配置参考](配置参考.md#应用日志与巡检)。

## 安装

将 ZIP 上传到服务器并解压，例如放到 `/opt/cutting-report`，然后运行：

```bash
cd /opt/cutting-report
chmod +x scripts/linux/*.sh
./scripts/linux/install_kylin.sh
```

如果 Python 命令名为 `python3.11`：

```bash
PYTHON_BIN=python3.11 ./scripts/linux/install_kylin.sh
```

脚本要求 uv 已安装；离线携带二进制时可设置 `UV_BIN=/path/to/uv`。安装使用 `uv sync --locked --no-dev --extra sqlserver --no-build --no-python-downloads`，不会下载或替换现场 Python；已有兼容 `.venv` 沿用其解释器，不接受共享环境符号链接。安装会同步移除该专用环境中的额外包。完全离线部署优先使用配套 Docker 镜像，原生模式需另行准备 uv 缓存及 Chromium。

安装脚本保留已有现场部署文件，否则从无业务值的部署模板创建 0600 的 `.env`。程序包不含现场凭据；必须独立设置实际 PG 主机与账号。

## 启动和验证

先按[现场部署路径](../../README-DOCKER.md#首先选择现场状态)区分操作。原生环境以项目 `.venv/bin/python scripts/manage_postgres.py` 执行同名命令，不使用 Compose；仅在维护进程注入 `cutting_migrator` 及对应密码。新装的两个 0600 输入直接用宿主绝对路径，不做容器挂载。已有 017、018、019、020、021 或 022 先按[停机迁移](../../README-DOCKER.md#停机升级至-023)备份并执行同名维护命令，再用普通账号核验。已有 023 的普通更新前在候选程序目录用相同目标与普通 `cutting_app` 执行 readiness，失败不要停止旧服务；不要在运行服务使用的目录原地升级依赖。新版本启动前再核验。保留旧程序、文件与 PG 同批备份。本文没有证明真实麒麟主机的驱动、字体或外部服务已验收。

```bash
.venv/bin/python scripts/manage_postgres.py readiness
./scripts/linux/start_kylin.sh
```

执行 `./scripts/linux/start_kylin.sh --health` 检查全部角色。按实际绑定地址和端口访问以下入口。

```text
http://127.0.0.1:8000
http://127.0.0.1:8000/api/v1/health
```

若应用能启动但 PDF 导出失败，通常是 Chromium 所需的系统动态库尚未安装。先保留错误输出，再根据缺少的 `.so` 安装对应的麒麟软件包。

## Python 版本锁定

依赖由 backend/pyproject.toml + uv.lock 直接管理，不再生成 requirements 导出文件。安装脚本通过固定 uv 0.13.6 读取完整锁定版本和哈希，不在部署时重新解析范围；只接受二进制包。默认构建使用 Python 3.12.14，既有麒麟 Python 3.11/3.12 按相同锁文件的平台标记安装；若没有适配架构的 wheel，安装明确失败，不临时编译未知版本。ODBC 系统驱动仍需按本机平台安装。依赖变更后更新锁文件、验证并重新打包。
