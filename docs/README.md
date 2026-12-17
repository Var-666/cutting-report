# 项目文档

## 使用与业务

- [项目简介与快速启动](../README.md) · [当前状态与待办](project/progress.md)
- [功能与接口](project/功能与接口参考.md)涵盖统计口径、工人确认、权限、派发、分析和导出。
- [焊接接入](project/welding-integration.md)说明数据源、专属指标和现场核对。[综合报表版式](design/生产综合报表新版式设计.md)说明班次、分析和附件。
- PDM 对接分为[清单首次导入](design/PDM对接接口.md)和[加工状态查询、文件新增与换版](design/PDM增量对接接口.md)。

## 部署与维护

| 任务 | 查阅 |
| --- | --- |
| 选择新装、迁移或更新 | [部署路径判断](../README-DOCKER.md#首先选择现场状态) · [离线 Docker](deployment/OFFLINE_DOCKER部署说明.md) · [麒麟原生部署](deployment/KYLIN原生部署说明.md) |
| 配置与诊断 | [配置来源、数据源与生效规则](deployment/配置参考.md) · [维护脚本与打包](../scripts/README.md) |
| 维护数据库 | [状态库、备份和恢复](deployment/PostgreSQL状态库迁移.md) · [业务配置初始化、016 迁移与回退](deployment/业务配置迁移维护.md) |
| 排查后台问题 | [进程、租约与恢复](deployment/WEB_WORKER进程隔离升级说明.md) · [连接和队列容量](deployment/PostgreSQL并发与队列容量验证.md) |

## 开发与设计

- [开发规范](../AGENTS.md) · [环境、测试与构建](project/development.md) · [前端反馈与交互](project/frontend-interactions.md)
- [系统架构](project/architecture.md) · [仓储与事务](design/PostgreSQL仓储与事务设计.md) · [报表缓存与快照](project/multi-line-report-data.md)
- [API 契约与迁移](design/API契约与迁移约定.md)

## 维护约定

同一规则只在对应文档维护，其他页面链接引用。进度页只记当前状态和待办。报表原型、邮件演示和设计复审资料保存在源码仓库 `archive/design/`，不随部署包分发。临时产物放本地 `output/`。

新增共享文档时同步检查本页、`.gitignore` 和打包清单。内部原稿、凭据和现场资料不得提交。隔离测试结果不能代替现场验收。
