# 切割生产智能产报系统文档

首次使用系统，请从[安装与登录](../README.md#快速启动)开始。已部署的系统可查阅[现场状态与待办](project/progress.md)。

## 使用与业务

### 账号与车间任务

- [账号权限与登录方式](project/功能与接口参考.md#权限与会话)
- [自定义角色和人员授权接口](design/账号角色权限.md)
- [确认、撤销和改派任务](project/功能与接口参考.md#日报同步与任务归属)
- [查询我的已确认任务](project/功能与接口参考.md#我的已确认任务)

### 生产报表

| 报表 | 统计规则 |
| --- | --- |
| 激光切割 | [任务的日期归属](project/功能与接口参考.md#切割任务归属)、[指标与同期对比](project/功能与接口参考.md#指标与同期对比) |
| 型材切割 | [套料完工、零件产量和稼动率](project/功能与接口参考.md#型材切割生产报表) |
| 小组立焊接 | [作业、工件和每日等待时长](project/welding-integration.md#已确认统计口径) |
| 设备能耗 | [任务耗量、仪表读数和采样缺口](project/功能与接口参考.md#能耗统计与接口) |
| 生产综合 | [统计区间与同期比较](project/功能与接口参考.md#综合报表)、[班次等待时长](design/生产综合报表新版式设计.md#班次等待时长) |
| CSS 资料统计 | [文档范围、完成率和分组](project/功能与接口参考.md#css资料统计) |

- [核对报表数据](project/功能与接口参考.md#报表展示与核对)
- [查看智能分析的依据](project/功能与接口参考.md#智能分析依据)
- [导出 HTML 或 PDF](project/功能与接口参考.md#html--pdf-导出)
- [配置定时推送并核对投递结果](project/功能与接口参考.md#报表邮件推送)

### 文件派发与监控

- [选择文件并派发到机床](project/功能与接口参考.md#文件派发与-pdm-接口)
- [核对派发与加工完成记录](project/功能与接口参考.md#派发与完成统计)
- [查看设备告警](project/功能与接口参考.md#设备告警)
- [监控数据库端口](project/功能与接口参考.md#数据库端口监控)

## 部署与维护

| 任务 | 文档 |
| --- | --- |
| 安装或升级 | [选择部署路径](../README-DOCKER.md#首先选择现场状态)、[离线 Docker](deployment/OFFLINE_DOCKER部署说明.md)、[麒麟原生部署](deployment/KYLIN原生部署说明.md) |
| 配置应用 | [配置参数与生效条件](deployment/配置参考.md)、[焊接数据源](project/welding-integration.md#数据源与配置)、[魔盒回调](deployment/配置参考.md#魔盒加工完成回调) |
| 维护 PostgreSQL | [备份与恢复](deployment/PostgreSQL状态库迁移.md)、[初始化与迁移业务配置](deployment/业务配置迁移维护.md) |
| 排查后台故障 | [进程健康与恢复](deployment/WEB_WORKER进程隔离升级说明.md)、[连接与队列容量](deployment/WEB_WORKER进程隔离升级说明.md#容量与连接预算) |
| 打包与诊断 | [脚本参考](../scripts/README.md) |

## 开发与设计

- [开发环境、测试与构建](project/development.md) · [表格布局与分页](project/development.md#表格)
- [开发规范](../AGENTS.md)和[前端交互规范](project/frontend-interactions.md)
- [系统架构](project/architecture.md)、[仓储与事务](project/architecture.md#仓储与事务)和[缓存与快照](project/multi-line-report-data.md)
- [HTTP 契约与类型生成](design/API契约与迁移约定.md)
- [PDM 首次导入](design/PDM增量对接接口.md#首次导入清单)和[加工状态查询、文件新增与换版](design/PDM增量对接接口.md)

## 维护约定

修改功能时同步更新对应文档。同一条规则只在一处维护，其他页面链接到具体章节。进度页只记录现场状态和待办。

- 操作指南按执行顺序列出步骤，在操作前写明适用条件和风险，在操作后给出可核对的结果。参见 Google 的[操作步骤指南](https://developers.google.com/style/procedures)。
- 参考文档按业务对象组织。用表格比较取值、单位和边界条件。接口文档遵循[项目接口规范](../AGENTS.md#接口与展示)。
- 标题层级、代码块和链接遵循 Google 的 [Markdown 写作指南](https://github.com/google/styleguide/blob/gh-pages/docguide/style.md)。删除失效内容和合并重复说明时参照[文档维护指南](https://github.com/google/styleguide/blob/gh-pages/docguide/best_practices.md)。

新增共享文档时更新本目录，检查 Git 跟踪状态、`.gitignore` 和打包清单。设计原型和复审资料保存在 `archive/design/`，不随部署包分发。临时产物放在 `output/`。不要提交内部原稿、凭据或现场资料。
