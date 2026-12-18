# 焊接报表

## Sub-features

从工件追溯到焊接作业。

## How to get to it (user POV)

打开 `/admin/welding/reports?start=2026-08-18&end=2026-08-18&line=welding`，通过管理员表单登录并回到该页面。

## Driving it with Playwright

`.agents/skills/verify-app/scripts/run welding`

核对 welding/workpieces 的日期和产线。确认每日等待时长为 1.50 小时，采集截至 12:00:00。定位 BROWSER-WELD-001 行，确认项目 BROWSER-WELD，按 Enter。要求 jobs 返回 200，工件焊接作业内有两条该流水号的作业。两台设备共同参与的作业只占一条。

## Gotchas

需要隔离 MySQL 工件和对应作业。列表中的同名值不能证明下钻。
