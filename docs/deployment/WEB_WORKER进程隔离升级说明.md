# 应用进程部署、健康与回退

仅支持同一主机的本地文件卷。Docker 使用一个应用容器运行 Web 和 Worker 两个应用进程，PostgreSQL 使用独立容器。麒麟原生部署由一个系统服务通过同一个管理入口启动两个应用进程。

应用入口为 `app.main:app --factory`（单个 Uvicorn worker）和 `python -m app.worker`。Worker 无监听端口，取得 `scheduler`、`worker:consumer` 和 `automation` 三个租约后启动各自循环。[角色职责](../project/architecture.md#后台角色队列与恢复)说明各进程处理哪些任务。

## 升级门槛与顺序

先按[现场状态](../../README-DOCKER.md#首先选择现场状态)确定安装、迁移或更新路径。旧版还需核对租约协议。

从按容器或实例命名租约的版本升级时，先停止全部旧应用进程并停用旧系统服务的自动重启。等待租约释放或 30 秒到期，再按[已有 PostgreSQL 更新](OFFLINE_DOCKER部署说明.md#已有postgresql更新)启动新版。新版发现仍有效的旧 Consumer 租约时会拒绝启动。升级前备份同一时点的 PostgreSQL、配置和报表文件，沿用原命名卷。

仅旧 `worker` 全局租约需要停机执行 [Consumer 协议维护](PostgreSQL状态库迁移.md#consumer协议维护)。核对 Schema 和配置后按对应部署路径启动，普通更新不重复转换。

## Docker 与麒麟原生启动

使用 Compose 重建应用并等待 Web 和 Worker 的三个逻辑职责就绪。

```bash
docker compose up -d --no-deps --force-recreate --wait --wait-timeout 180 app
docker compose ps
docker compose logs --tail 100 app
```

离线部署使用 `./scripts/linux/start_offline_docker.sh`。脚本会验证配套镜像和 PostgreSQL Schema，再启动应用。程序从只读的 `backend`、`frontend/dist`、`vendor` 挂载加载。

麒麟原生部署使用 `./scripts/linux/start_kylin.sh` 启动整个应用。脚本委托给与容器相同的 `app.docker_runtime`。使用一个 systemd 服务并配置失败重启，升级时先停用旧的单角色服务。

## 所有权、恢复与停机

三个后台角色的租约为 30 秒，心跳间隔 5 秒。Consumer 按可用执行槽领取任务，同产线同类普通任务受唯一索引限制，不同产线可并行。事务如何拒绝失效持有者的提交见[并发与租约](../project/architecture.md#并发与租约)。

Consumer启动及每5秒恢复只选择没有有效owner租约的运行任务。先锁候选行，对owner租约取不等待共享锁；续约/接管未提交的owner跳过，其余失效owner继续恢复，再以新语句快照复核并条件更新；并发领取、续约和恢复保留有效 owner 的任务。报表状态与文件元数据验证execution_owner；失败状态写入短暂失败时只重试该写入，不重跑报表或提前发失败回调，能耗保留claim_token与owner，初始化依赖既有唯一约束幂等。来源切换不改历史任务ID；告警/能耗等新任务都带来源指纹，缺失/不匹配被blocked，当前有效来源由正常调度/刷新提交新轮次；blocked不占活动容量，已确认来源的同键计划可重新入队，缺指纹旧键继续隔离。快照复用任务ID时，每次领取生成新token，旧轮次完成不能覆盖新轮次。

Worker 收到 SIGTERM 后停止新的调度、消费、自动化扫描和配置轮询。报表执行收到取消信号。在各职责收尾期间，Worker 维持在途工作的租约围栏，并将相应心跳标记为停止中。该职责退出后释放对应租约，全部运行线程退出后关闭共享资源。管理进程最多等待 25 秒，超时强制终止，Compose 保留 30 秒的停止宽限期。强制终止后由租约过期和事务围栏保证新 Worker 安全接管。

报表使用唯一report_id和owner隔离的内部HTML文件名及原子替换；旧 owner 无法覆盖新 owner 的文件或发布元数据。数据库回滚不撤销文件、SMTP或外部副作用。正常写入/替换失败会清理本owner临时文件；进程被强杀遗留的未引用文件/临时文件不视为已完成报告；停机维护时结合PG reports引用核对处理，不能按文件名猜测完成状态。

## 健康、诊断与记录保留

```bash
docker compose exec app python -m app.docker_runtime --health
docker compose exec app python -m app.scheduler --health
docker compose exec app python -m app.worker --health
docker compose exec app python -m app.automation_worker --health
```

原生环境用 `./scripts/linux/start_kylin.sh --health` 检查整个应用。容器探针检查 Web、PostgreSQL 和 `background_ready`。Worker 探针要求三个逻辑职责全部就绪，Scheduler 和 Automation 命令只提供各自探针。租约缺失、过期、停滞或停止中时对应探针失败。公开健康响应继续提供脱敏的逻辑角色状态和最多一条 `workers.consumer_instances` 记录。

任一后台职责异常退出时，Worker 排空其他职责后退出。任一应用进程退出时，管理进程向另一应用进程发送 SIGTERM。Docker 或 systemd 按重启策略恢复整个应用。后台职责共享已发布的配置快照，各角色通过心跳上报加载状态和已处理的配置修订号。Worker 在同一个日志文件内保留各逻辑角色的标识。超过 30 天且没有运行任务引用的租约由保留任务清理。

## 容量与连接预算

Web 和 Worker 默认各使用 0 到 4 个 PostgreSQL 连接。Worker 内的三个角色共用连接池。除应用的 8 个连接外，还要为探针和维护操作预留连接。

| 上限 | 计入范围 | 达到上限后的行为 |
| --- | --- | --- |
| 64 个活动快照刷新任务 | 所有处于 `pending`、`running` 或 `deferred` 的 `report_snapshot_refresh` 任务 | 拒绝新申请，不写入任务。页面可重试，Scheduler 保留到期状态 |
| 256 个待执行任务 | 所有处于 `pending` 的后台任务 | 新接受的任务以 `deferred` 状态保存。系统根据 `next_attempt` 和空位重新准入 |

两个限制同时生效。能耗补录使用独立队列。保留期限到期不会删除未完成任务。

### 排查任务积压

1. 检查 Consumer 是否就绪，查看[可用执行槽](配置参考.md#consumer-容量)。
2. 核对最早任务的等待时间、执行耗时、重试和去重情况。按[刷新规则](../project/multi-line-report-data.md#后台刷新与前端)检查提交频率和查询范围。
3. 检查外部数据库延迟、[共享资源限制](配置参考.md#sql-与-http-资源容量)、PostgreSQL 连接占用和锁等待。

隔离环境可验证超限拒绝、释放名额后的重新准入和失效持有者无法提交。生产容量需根据现场峰值、排队时间和拒绝率评估。

## 回退

先停止新应用，再确认旧程序、镜像和 Compose 与当前 PostgreSQL Schema 兼容。保留同一时点的数据库、配置与文件备份，核对未完成任务和未知外部结果。回退到 003 以前的版本需要匹配的数据库备份。保留升级后业务数据时需要单独制定回迁流程。

回退前须用目标旧版程序在隔离副本中核验对应的数据库和配置。

从 023 回退到 017、018、019、020、021 或 022 时，停止 Web 和 Worker 并确认租约已释放或到期。恢复升级前同一时点的原版本数据库、配置、文件和旧程序，核对进程健康、配置版本、待恢复任务、报表和邮件状态。迁移后的业务写入不会随旧备份恢复。
