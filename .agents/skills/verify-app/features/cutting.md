# 切割报表

## Sub-features

按指定日期查看切割车间生产记录，刷新保留查询。

## How to get to it (user POV)

打开 `/admin/reports/workshop?start=2026-08-18&end=2026-08-18&line=Cutter01`，通过管理员表单登录并回到该页面。

## Driving it with Playwright

`.agents/skills/verify-app/scripts/run cutting`

等待 workshop/range 的 start_date 和 end_date 均为 2026-08-18、产线头为 Cutter01、状态 200。看到 OP-027 后点击切割图标，核对机台列表，按 Escape 关闭并检查焦点。收起并展开生产报表分组，展开主导航并刷新，核对导航展开状态、相同请求和唯一可见的 OP-027 行。按 Ctrl+B 收起主导航，检查车间报表入口仍可见并切换深色模式。

## Gotchas

使用夹具生产日。当天空表不能证明历史查询成功。车间页会自动请求分析，运行器将流程名传给测试服务，仅 cutting 使用本机模拟模型响应。检查分析请求状态，不据此评价真实模型输出。
