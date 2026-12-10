# PostgreSQL 并发与队列容量验证

现行部署方式与连接预算见[应用进程部署说明](WEB_WORKER进程隔离升级说明.md)。以下保留历史故障注入数据和 P7 双进程对照测量。

## P7 双进程资源对照

| 机制与调用方 | P6 | P7 与释放条件 |
| --- | --- | --- |
| 状态库，Web 查询与后台心跳、认领、提交 | 每进程一个池，后台健康读取分三次借用 | 每轮健康读取一次借用、一个 SQL 语句，沿用每池上限 4。事务结束归还连接，0.25 秒运维采集借用期限仍隔离低优先级采集 |
| SQL Server / MySQL，HTTP 及后台任务 | 同机全局、来源、产线及等待文件槽，MySQL 另取本地池许可 | 源配额覆盖单个 MySQL 池时省去本地许可，源配额大于单个池时继续限制每个实际池。连接或游标关闭后释放，旧 TLS 子进程继承许可，失败尝试归还部分许可 |
| HTTP，报表查询、快照、分析、PDF、认证 | 准入计数、等量信号量和各自 AnyIO 线程额度 | 准入计数兼做上限。线程提交和实际执行分开记账，断连或取消后由实际工作归还许可和配置快照。查询来源和产线准入保护线程免于被同一热点占满 |
| LLM，Web 分析、后台分析和告警 | 本地执行与后台槽，加跨进程文件槽和 PostgreSQL 交互等待标记 | 文件槽承担唯一执行上限及后台保留，保留交互等待标记和同版本任务提升。前台登记一次，准入或取消后删除一次。退避前释放执行许可，进程退出释放文件锁，过期等待标记由状态清理回收 |
| Chromium，下载及邮件正文 | 本地及文件准入各一层，本地及文件渲染锁各一层 | 正式路径共用固定文件准入槽和一个渲染锁。单独调用且没有共享路径时使用本地许可。取消、超时和进程结束沿原子进程清理路径释放 |
| Worker 执行、队列与恢复 | 4 个普通任务槽、10 个分析槽、1 个报表线程，另有自动化和邮件线程。执行器另持有与任务集合等量的信号量 | 执行器从现有任务集合判断容量，线程数量和持久队列沿原额度。租约过期触发恢复，提交保留 owner、claim token 和 attempts 围栏。未知 SMTP 或派发结果继续核对原记录 |
| Web 单实例、旧配置维护及业务状态 | 文件锁、事务锁、快照引用和业务缓存版本 | 保留防止重复 Web 启动的文件锁、旧配置封存与维护锁、热更新的服务图引用、跨进程缓存失效和业务数据的提交锁。旧配置写入器继续供维护命令使用 |

使用隔离 PostgreSQL 18.6、新建随机测试库、正式 Uvicorn 和 `app.worker` 启动入口。对 P6 合并提交 `2f164b0` 和 P7 使用同一测量用例。8 个并发客户端任务连续读取登录状态和报告状态，期间写入配置并观察全部角色热更新。两次均完成两个持久任务，三个需模型的报告正确提交为待分析。测量使用演示源，MySQL 驱动超时后的恢复由另外的真实隔离 MySQL 用例验证。

| 采样指标 | P6 | P7 |
| --- | ---: | ---: |
| Web / Worker 池连接峰值 | 4 / 4 | 4 / 4 |
| 最长后台角色心跳年龄 | 5.07 s | 5.16 s |
| 最长 Web 心跳年龄 | 6.00 s | 5.95 s |
| HTTP 请求成功数 | 360 | 336 |
| HTTP 请求吞吐 | 51.32/s | 47.17/s |
| HTTP 延迟 p50 / p95 / 最大 | 24.47 / 38.08 / 67.92 ms | 28.73 / 51.20 / 195.40 ms |

两次测量的应用连接数均由 `pg_stat_activity` 按物理进程采样，包含空闲连接。没有观察到超过 1 秒的空闲事务或租约失效，停机后两组会话及租约均退出。单次短压测提供容量及进度证据，吞吐和延迟随本机负载波动。现场源库、供应商接口、Chromium 内存和生产峰值需独立验收。双进程测量命令如下。

```bash
TEST_POSTGRES_PORT=55437 .venv/bin/python -m pytest -q -s \
  backend/tests/integration/test_two_process_resource_pressure.py
```

## API contracts CI

`api-contracts.yml` 启动与部署相同摘要的 PostgreSQL 18.6，端口只绑定 runner 的回环地址。管理员库为 `p5_test`，固定密码均标明 test-only；复用 `scripts/postgres/10-roles.sql` 创建 `cutting_migrator/cutting_app`。两者均无 SUPERUSER、CREATEDB、CREATEROLE 权限。

保留原夹具的随机测试数据库及结束删除：管理员只负责创建/清理，迁移账号安装 001～003，应用账号经原授权脚本及 `check_runtime()` 检查后执行业务。没有共享未清理的业务库，也没有放宽运行账号权限。

Python 3.12、uv 0.13.6 及 `backend/uv.lock` 保持不变；本地实际 Python 3.12.14、pytest 8.4.2、psycopg 3.3.7、psycopg-pool 3.3.3。两个契约文件实测收集 43 项，通过 43、失败 0、跳过 0。CI 输出 JUnit，并断言两个模块均收集到测试、数量大于 0、skipped/failure/error 全为 0。另以真实 XML、空集合、跳过及失败 XML 自检检查器，后面三种均被拒绝。pytest 本身失败也会使工作流失败。

## 真实 Consumer 与连接观测

使用独立 Docker PostgreSQL 18.6（本机回环端口 55437、随机测试库），并运行真实 `WorkerProcess` 子进程及各自独立池。每实例同时占用 4 个 operations、10 个 analysis、1 个 ReportWorker 槽，外部阶段保持至少 6 秒，跨越真实 5 秒心跳；租约仍为 30 秒。外部 SQL/模型/PDF 采用可控等待替身，通过真实 P3 共享容量入口，状态前后分别执行 PG 短事务；报表执行原演示数据 HTML 流程。

| Consumer 数 | 每池上限 | 每实例借出峰值 | PG 连接峰值¹ | 池累计等待 ms² | 最长 getconn ms | 最长心跳 ms | 总耗时 s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 4 | 2 | 3 | 21 | 18.826 | 16.022 | 7.298 |
| 1 | 8 | 2 | 2 | 29 | 19.305 | 21.864 | 7.499 |
| 1 | 12 | 2 | 3 | 21 | 13.306 | 15.625 | 7.364 |
| 3 | 4 | 3 | 8 | 59 | 7.169 | 17.838 | 8.257 |

¹ 通过 `pg_stat_activity` 约每 50ms 采样，同库应用连接排除当前观察连接，包含空闲池连接；每实例借出量另由池入口测量。采样峰值不是理论上限。² 各实例池 `requests_wait_ms` 总和；getconn 包含建连及等待，不能等同于纯锁等待。

上述正常场景 PoolTimeout、循环错误、错误租约过期、错误恢复和重复领取均为 0；正常采样未见行锁等待。任务结束连接全部归还、等待队列为 0，无本实例持续超过 1 秒的 idle in transaction，进程退出后其 PG backend PID 全部消失。三实例任务并行达到 45，SQL/单源/单产线峰值均为 1，模型和 PDF 峰值各 1，符合该场景全局 SQL 2、单源/产线 1、模型 2（后台保留原额度）、PDF 1 的共享限制。

表中三实例观测属于 2026-11-04 历史测试。当前部署的 Web 和 Worker 各有一个上限默认 4 的 PostgreSQL 池，总上限为 8，另预留探针和维护连接。Worker 内的 Scheduler、Consumer 和 Automation 共用 Worker 的池。

## 锁竞争与故障注入

- 在受保护事务持有 `FOR SHARE` 时执行续约 `FOR UPDATE`，通过 `pg_stat_activity`、`pg_blocking_pids` 和 `pg_locks` 确认实际 blocker、RowShareLock 及 transactionid 等待。TTL 30 秒、持锁约 1.2 秒时，续约耗时 1.232 秒，事务提交且续约成功；等待随事务结束解除。
- 同样持锁约 1.2 秒，故意将测试 TTL 缩至 1 秒：续约等待 1.228 秒后返回 False，旧事务提交前检查失败并回滚，替代 owner 合法获取租约，非法提交 0。没有移除 `FOR SHARE` 或减弱 Fencing。
- 故意借走池内全部 4 个连接，测试超时设为 1 秒，claim/renew/finish 三项均产生预期 PoolTimeout（1.004～1.005 秒）；该时段未见 PG 行锁等待。归还后 4 个连接全部可用，等待队列清空，新 owner 恢复并完成任务，旧 owner/token 写入被拒绝，非法提交 0。这是故障结果，不能计入正常性能。
- 三个实际 Consumer 同时存活，强杀持任务的一个；不手改租约时间，等待原 30 秒 TTL。约 30.593 秒后空闲实例接管，期间 266 次检查确认其余实例有效、正常任务仍为原 owner/attempts。故障任务最终 attempts=2，正常任务 attempts=1，各完成一次，错误恢复和非法提交均为 0。故障用例使用文件释放信号，避免强杀进程破坏测试自身的 multiprocessing Event。
- 原有未提交续约竞争的 background/report/energy 三类测试及同 owner 同 attempts 的旧 claim token 测试通过，覆盖接管时的提交围栏。

正常续约最长为 21.864ms；故意持锁的有效租约用例约 1.232 秒。故障注入不证明任意长事务都能安全续约：PG 写事务仍不得包含外部查询、模型、PDF、SMTP 等等待。

## 64/256 与实际调度范围

`request_snapshot_refresh()` 的 **64** 是全局 `report_snapshot_refresh` 活动数，包含 pending/running/deferred，不包含 completed/blocked。满额直接 False，不新增任务行；不能描述为“超过 64 自动 deferred”。

**256** 是所有后台任务的 pending 阈值。普通 enqueue 超额仍持久化为 deferred，按 `next_attempt` 和空位重新准入。即使快照活动数少于 64，共享 pending 已满时，成功接受的快照也会是 deferred。两道限制同时存在。

真实 PG 边界测试填满 64 个活动快照，确认拒绝无新行；释放一项后，同一 Scheduler 下一次调度可接受原申请。填入 257 个普通任务得到 pending=256/deferred=1，未释放时不超额准入，完成一项后 deferred 正常补入。既有 blocked 来源不占活动容量、参数/间隔隔离及拒绝后重试测试也通过。页面冷读/过期读后续请求仍可重新申请；Scheduler 对未创建记录继续按到期状态重试，不因拒绝永久推进期限。

当前工作区未提供有效 `PRODUCTION_LINES_JSON`，不能据此宣称现场没有积压。仓库示例目录为两条启用切割线和一条停用焊接线：切割 Provider 的通用 `refresh_plan` 为空，启用焊接且装配快照后每线生成 4 项（首页、日报公共聚合、任务、工件），设备页共用日报。切割继续独立 current/leadership 周期刷新、每日前两个月对账、告警等后台任务；有能耗配置的切割线启动时补最近 12 个月，保存在独立 `energy_history_queue`，通过去重后的 energy_sync 每次处理一项，不能直接算成 12 个通用活动快照。

页面历史日期、不同任务/工件分页筛选会增加按需任务；源库持续慢或 Consumer 停滞也可能使周期任务累积到 pending/deferred。未完成任务不会因保留期限自动删除，本轮未发现确定的拒绝后永久漏执行缺陷，但没有现场目录、队列年龄与拒绝率数据，无法排除生产容量瓶颈。

本次保持 64/256 及准入逻辑不变，不新增容量环境变量。仅在活动快照长期接近 64 且拒绝造成刷新延迟，或 pending 持续达到 256、deferred 长时间不能准入并超过业务时限时考虑调整。先检查 Consumer 就绪状态与槽容量、任务耗时和年龄、SQL Server/MySQL 延迟、SQL/LLM/PDF 配额、PG 连接/锁等待、去重/重试及消费者故障；解决消费停滞后，再依据实测确定阈值，确有必要时才配置化。

## 复现与验收边界

使用原 PostgreSQL 测试夹具，先按 CI 初始化独立 PG18 及测试角色，再执行：

```bash
TEST_POSTGRES_PORT=55437 .venv/bin/python -m pytest -q -s \
  backend/tests/integration/test_postgres_consumer_workloads.py \
  backend/tests/integration/test_postgres_consumer_recovery.py \
  backend/tests/integration/test_queue_capacity_boundaries.py
```

不得把上述端口或固定测试密码用于生产。仅在明确隔离环境开启 `TEST_POSTGRES_PORT`；夹具会创建并清理随机测试库。

历史 2026-11-04 稳定性数据来自仓库中的独立 Consumer 测试。当前部署与 P7 双进程结果以本文首节为准。
