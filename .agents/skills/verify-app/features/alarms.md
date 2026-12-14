# 告警中心

## Sub-features

从全部事件筛出仍在发生的切割机异常。

## How to get to it (user POV)

打开 `/admin/alarms?line=Cutter01`，通过管理员表单登录并回到该页面。

## Driving it with Playwright

`.agents/skills/verify-app/scripts/run alarms`

在「切割机告警事件」分组确认 E2E-OPEN 和 E2E-CLOSED 均可见。点击「当前异常（1）」，核对 incidents/page 从无 status 到 status=open，均返回 200。按钮 aria-pressed 为 true，开放事件可见，已恢复行数为零。

## Gotchas

夹具按应用时区写入最近两分钟的事件。跨日缺行时记录失败原因，不能跳过初始双行断言。
