# 切割生产智能产报系统

切割生产智能产报系统汇总激光切割、型材切割和焊接数据。工人可以确认已完成的任务。管理员可以核对产量和工时、派发切割文件、查看告警并定时发送报表。

[使用与业务](docs/README.md#使用与业务) · [部署与维护](docs/README.md#部署与维护) · [开发指南](docs/project/development.md)

## 快速启动

系统使用 PostgreSQL 保存账号、任务、报表快照和确认记录。演示环境也需要 PostgreSQL。应用只读访问生产数据源。

### 安装或更新系统

选择与运行环境对应的指南。已有部署应先[核对状态库版本](README-DOCKER.md#首先选择现场状态)，并备份数据库、部署配置和文件卷。

- [使用 Docker Compose 安装或更新](README-DOCKER.md)
- [在隔离网络中部署 Docker 镜像](docs/deployment/OFFLINE_DOCKER部署说明.md)
- [在麒麟 V10 上原生部署](docs/deployment/KYLIN原生部署说明.md)
- [在本地运行 Web、Worker 和前端开发服务器](docs/project/development.md#环境准备)

### 检查运行状态

使用默认 Docker 端口时，在部署主机上运行以下命令。

```bash
curl -sS -i http://127.0.0.1:8088/api/v1/health
```

| 响应 | 含义 | 下一步 |
| --- | --- | --- |
| HTTP 200，`data.background_ready` 为 `true` | Web、状态库和后台角色均已就绪 | 打开登录页 |
| HTTP 200，`data.background_ready` 为 `false` | Web 可用，后台尚未全部就绪 | [检查后台角色和心跳](docs/deployment/WEB_WORKER进程隔离升级说明.md#健康诊断与记录保留) |
| HTTP 503，`data.status` 为 `degraded` | 健康检查发现状态库不可用 | [检查状态库连接和账号](docs/deployment/PostgreSQL状态库迁移.md#连接与账号) |

健康检查仅反映应用和状态库的运行状态。生产数据源、魔盒和邮件服务需要[单独验证](docs/deployment/配置参考.md#上线前核对)。

### 登录系统

在部署主机上打开 [http://127.0.0.1:8088](http://127.0.0.1:8088)。使用 HTTPS 代理时，打开现场配置的地址。

如果系统还没有管理员，按登录页提示创建首个本地管理员。已有账号的用户按[登录与人员身份](docs/project/功能与接口参考.md#登录与人员身份)登录。

## 参与开发

后端使用 Python 和 FastAPI，前端使用 Vue 3、TypeScript 和 Vite。安装依赖前先阅读[开发指南](docs/project/development.md)。提交改动前按[开发规范](AGENTS.md)验证受影响的功能。

| 目录 | 内容 |
| --- | --- |
| `backend/app/` | API、业务服务、数据访问和后台任务 |
| `frontend/src/` | 页面、组件、接口和主题 |
| `backend/tests/`、`frontend/tests/` | 后端和前端测试 |
| `scripts/` | [部署、迁移、诊断和打包工具](scripts/README.md) |
| `docs/` | [项目文档](docs/README.md) |

不要提交现场配置、凭据或 `data/`、`reports/`、`logs/` 中的运行数据。
