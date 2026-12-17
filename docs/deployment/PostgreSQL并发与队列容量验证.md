# PostgreSQL 连接与队列容量

## 运行边界

Web 与 Worker 各用一个 PostgreSQL 连接池，默认各 4 个连接。Worker 内的 Scheduler、Consumer、Automation 共用一个池。数据库预算还需预留探针和维护连接，见[进程与连接预算](WEB_WORKER进程隔离升级说明.md#容量与连接预算)。

| 限制 | 计数范围 | 达到上限时 |
| --- | --- | --- |
| 64 个活动快照刷新任务 | 全局 `report_snapshot_refresh` 的 pending、running、deferred，不含 completed 和 blocked | 拒绝新申请，不新增任务行。页面后续可重试，Scheduler 保留到期状态 |
| 256 个待执行任务 | 所有后台任务的 pending | 已接受的任务以 deferred 持久化，按 `next_attempt` 和空位重新准入。快照未满 64 时也受此限制 |

按[报表刷新规则](../project/multi-line-report-data.md#后台刷新与前端)核对启用的产线、历史查询和分页筛选。能耗补录使用独立队列，不能直接折算成通用快照任务数。未完成任务不会因保留期限到期自动删除。

若快照拒绝持续造成延迟，或 deferred 长期无法准入，先检查 Consumer 就绪与空闲槽、任务年龄及耗时、去重和重试，再查外部库延迟、SQL/LLM/PDF 配额及 PostgreSQL 连接与锁等待。评估容量需要现场的实际队列年龄、拒绝率和业务时限。

## 隔离验证结果与局限

- PostgreSQL 18.6 双进程短测使用演示源与 8 个并发客户端。Web 和 Worker 连接峰值各 4 个，含空闲连接。观测到的最大心跳年龄分别为 5.95 和 5.16 秒，未观察到超过 1 秒的空闲事务或租约失效。停机后会话与租约均释放。
- 真实状态库测试达到 64 个快照任务后拒绝新申请，释放一个名额后可重新入队。257 个普通任务中 256 个 pending、1 个 deferred，释放名额后自动补入。
- 历史故障注入覆盖行锁阻塞、续约超时、连接池耗尽和 Consumer 退出。租约失效后旧持有者不能提交。事务内仍须避免外部查询、模型、PDF 和 SMTP 等耗时操作。
- 上述结果不代表生产吞吐或延迟承诺。历史多 Consumer 接管实验不作为当前部署拓扑。现场还需核验源库、外部接口、Chromium 内存和实际峰值。

## 隔离复验

仅在开发仓库使用[测试环境](../project/development.md#测试与构建)。将 `TEST_POSTGRES_PORT` 指向独立 PostgreSQL 18 测试实例，夹具会创建并清理随机数据库。禁止指向生产库。

```bash
.venv/bin/python -m pytest -q -s \
  backend/tests/integration/test_two_process_resource_pressure.py \
  backend/tests/integration/test_postgres_consumer_workloads.py \
  backend/tests/integration/test_postgres_consumer_recovery.py \
  backend/tests/integration/test_queue_capacity_boundaries.py
```
