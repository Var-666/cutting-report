# 应用进程部署、健康与回退

仅支持同一主机的本地文件卷。Docker 使用一个应用容器运行 Web 和 Worker 两个应用进程，PostgreSQL 使用独立容器。麒麟原生部署由一个系统服务通过同一个管理入口启动两个应用进程。

| 角色 | 入口 | 职责 |
| --- | --- | --- |
| Web | `app.main:app --factory`，Uvicorn workers=1 | HTTP、鉴权、查询、任务提交及下载和派发恢复 |
| Worker | `python -m app.worker` | Scheduler 负责周期入队，Consumer 执行后台任务和报表，Automation 负责计划、补偿与 SMTP |
| PostgreSQL | PostgreSQL 18.6 | 状态库、任务队列、所有权、租约与心跳 |

Worker 无监听端口。Worker 先获取 `scheduler`、`worker:consumer` 和 `automation` 三个租约，再启动各自的后台循环。自动化计划创建并关联 `report_jobs`，Consumer 完成回调与 Automation 补偿通过原 outbox 唯一约束衔接。SMTP 结果未知时保留 `unknown`，等待人工核查。

## 升级门槛与顺序

从 P5 升级时，先用候选程序和普通应用账号验证精确 017 就绪。停止 P5 的 Web、Scheduler、Consumer 和 Automation，确认租约释放或到期后，按[已有 PostgreSQL 更新](OFFLINE_DOCKER部署说明.md#已有postgresql更新)启动。P5 和 P6 使用同一 017 Schema、普通账号和命名卷。升级无需执行迁移、重新导入配置或调整任务协议。

从按容器或实例命名租约的版本升级时，先停止全部旧应用进程并停用旧系统服务的自动重启。等待租约释放或 30 秒到期，再按[已有 PostgreSQL 更新](OFFLINE_DOCKER部署说明.md#已有postgresql更新)启动新版。新版发现仍有效的旧 Consumer 租约时会拒绝启动。升级前备份同一时点的 PostgreSQL、配置和报表文件，沿用原命名卷。

仅从旧 `worker` 全局租约协议切换时，停机后由 `cutting_migrator` 执行以下维护操作。已应用 003 迁移且已完成协议切换的部署直接走普通更新。

```bash
docker compose run --rm migrate python scripts/manage_postgres.py schema
docker compose run --rm migrate python scripts/manage_postgres.py prepare-consumers
docker compose up -d --build --remove-orphans --wait --wait-timeout 180 app
```

003 保持已发布的 001/002 迁移校验和不变，发现有效的旧 Consumer 租约时拒绝升级。`prepare-consumers` 在事务内恢复中断的后台、报表和能耗状态，保留业务 ID 和重试计数，缺来源指纹的产线任务标为 `blocked/SOURCE_UNVERIFIED`，随后移除旧全局租约。恢复操作由维护账号显式执行。普通启动只用无 DDL 权限的 `cutting_app`。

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

三个后台角色均沿用30秒租约/5秒心跳，Consumer 使用固定的 `worker:consumer` 租约进入 `execution_scope`。事务进入和提交用PG数据库时钟及租约共享锁校验；过期owner不能续约或提交。后台任务原子SKIP LOCKED领取，完成同时核对running、owner、claim_token及attempts代际；同产线同类普通任务部分唯一索引保留，不同产线可并行。领取量受本进程可用执行槽限制，没有预取大批任务。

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

任一后台职责异常退出时，Worker 排空其他职责后退出。任一应用进程退出时，管理进程向另一应用进程发送 SIGTERM。Docker 或 systemd 按重启策略恢复整个应用。配置诊断沿用各逻辑角色的目标和实际版本，后台职责引用同一已发布快照。Worker 在同一个日志文件内保留各逻辑角色的标识。超过 30 天且没有运行任务引用的租约由保留任务清理。

## 容量与连接预算

Consumer 保留 4 个普通任务槽、10 个分析槽和 1 个报表线程。SQL、模型和 PDF 沿用各自的共享限额。Web 和 Worker 各有一个默认上限为 4 的 PostgreSQL 连接池，应用合计上限为 8，另为探针和维护操作预留连接。生产 SQL、模型、SMTP 和 PDF 等外部等待位于状态库事务外。

验证与容量观测见[并发与队列容量验证](PostgreSQL并发与队列容量验证.md)。快照活动上限 64 与后台队列 pending 阈值 256 沿用现有值。

## 回退

先停止新应用，再确认旧程序、镜像和 Compose 与当前 PostgreSQL Schema 兼容。保留同一时点的数据库、配置与文件备份，核对未完成任务和未知外部结果。回退到 003 以前的版本需要匹配的数据库备份。保留升级后业务数据时需要单独制定回迁流程。

回退到 P5 时，停止 P6 的 Web 和 Worker 并确认三个后台租约已释放或到期。用已保留的 P5 程序与匹配镜像在原 017 状态库和命名卷上验证就绪并启动。核对 P5 四个进程的健康、配置版本、待恢复任务、报表和邮件状态。该回退保留升级以来写入的业务数据。
