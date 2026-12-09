# 应用进程部署、健康与回退

仅支持同一主机的本地文件卷。Docker 使用一个应用容器和一个独立的 PostgreSQL 容器。应用容器内运行四个独立进程，每种角色一个。麒麟原生部署由一个系统服务管理同一组进程。

| 角色 | 入口 | 职责 |
| --- | --- | --- |
| Web | `app.main:app`，Uvicorn workers=1 | HTTP、鉴权、查询、任务提交及下载和派发恢复 |
| Scheduler | `python -m app.scheduler` | 生产周期任务入队，使用 `scheduler` 租约 |
| Consumer | `python -m app.worker` | 执行后台任务和报表，使用固定的 `worker:consumer` 租约 |
| Automation | `python -m app.automation_worker` | 自动化计划、补偿和 SMTP，使用 `automation` 租约 |
| PostgreSQL | PostgreSQL 18.6 | 状态库、任务队列、所有权、租约与心跳 |

后台角色不开端口。自动化计划创建并关联原 `report_jobs`，Consumer 完成回调与 Automation 补偿经原 outbox 唯一约束衔接。邮件发送结果未知时保留 unknown 状态，等待核查。

## 升级门槛与顺序

从按容器或实例命名租约的版本升级时，先停止全部旧应用进程并停用旧系统服务的自动重启。等待租约释放或 30 秒到期，再按[已有 PostgreSQL 更新](OFFLINE_DOCKER部署说明.md#已有postgresql更新)启动新版。新版发现仍有效的旧 Consumer 租约时会拒绝启动。升级前备份同一时点的 PostgreSQL、配置和报表文件，沿用原命名卷。

仅从旧 `worker` 全局租约协议切换时，停机后由 `cutting_migrator` 执行以下维护操作。已应用 003 迁移且已完成协议切换的部署直接走普通更新。

```bash
docker compose run --rm migrate python scripts/manage_postgres.py schema
docker compose run --rm migrate python scripts/manage_postgres.py prepare-consumers
docker compose up -d --build --remove-orphans --wait --wait-timeout 180 app
```

003 保持已发布的 001/002 迁移校验和不变，发现有效的旧 Consumer 租约时拒绝升级。`prepare-consumers` 在事务内恢复中断的后台、报表和能耗状态，保留业务 ID 和重试计数，缺来源指纹的产线任务标为 `blocked/SOURCE_UNVERIFIED`，随后移除旧全局租约。恢复操作由维护账号显式执行。普通启动只用无 DDL 权限的 `cutting_app`。

## Docker 与麒麟原生启动

使用 Compose 重建应用并等待四个角色就绪。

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

SIGTERM后停止领取，报表执行收到取消检查，现有5秒有界等待尽量完成操作；仅在全部执行线程停止并提交完成记录后释放租约。仍有在途线程时不提前释放，进程退出/TTL与事务围栏负责接管，不能把未完成任务标成功。进程被强杀后，重启的 Consumer 在原租约失效后接管；生产禁止手工篡改租约以抢跑。

报表使用唯一report_id和owner隔离的内部HTML文件名及原子替换；旧 owner 无法覆盖新 owner 的文件或发布元数据。数据库回滚不撤销文件、SMTP或外部副作用。正常写入/替换失败会清理本owner临时文件；进程被强杀遗留的未引用文件/临时文件不视为已完成报告；停机维护时结合PG reports引用核对处理，不能按文件名猜测完成状态。

## 健康、诊断与记录保留

```bash
docker compose exec app python -m app.docker_runtime --health
docker compose exec app python -m app.scheduler --health
docker compose exec app python -m app.worker --health
docker compose exec app python -m app.automation_worker --health
```

原生环境用 `./scripts/linux/start_kylin.sh --health` 检查整个应用。聚合探针检查 Web、PostgreSQL 和 `background_ready`。Consumer 探针使用稳定租约，缺失、过期或停滞时返回失败。公开健康响应保留 `workers.consumer_instances`，其中最多一条记录，并移除配置比较指纹。

任一角色意外退出时，管理进程向其余角色发送 SIGTERM，最多等待 25 秒。Docker 或 systemd 按重启策略恢复整个应用。PostgreSQL 可继续运行。配置诊断展示当前 Consumer 的快照、版本和差异。旧实例历史保留供故障恢复，超过 30 天且没有运行任务引用的租约由保留任务清理。

## 容量与连接预算

Consumer 保留 4 个普通任务槽、10 个分析槽和 1 个报表线程。普通和分析槽分别由 `CONSUMER_OPERATION_CONCURRENCY` 和 `CONSUMER_ANALYSIS_CONCURRENCY` 配置，范围 1–32。SQL、模型和 PDF 保留各自的共享限额。四个应用进程各自复用默认上限为 4 的 PostgreSQL 连接池，合计上限为 16，另给探针及维护操作预留连接。生产 SQL、模型、SMTP 和 PDF 等外部等待位于状态库事务外。

验证与容量观测见[并发与队列容量验证](PostgreSQL并发与队列容量验证.md)。快照活动上限 64 与后台队列 pending 阈值 256 沿用现有值。

## 回退

先停止新应用，再确认旧程序、镜像和 Compose 与当前 PostgreSQL Schema 兼容。保留同一时点的数据库、配置与文件备份，核对未完成任务和未知外部结果。回退到 003 以前的版本需要匹配的数据库备份。保留升级后业务数据时需要单独制定回迁流程。
