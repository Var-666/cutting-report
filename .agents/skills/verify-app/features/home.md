# 首页

## Sub-features

从生产管理门户定位本月产线总览。

## How to get to it (user POV)

打开 `/admin/home`，通过管理员表单登录并回到该页面。

## Driving it with Playwright

`.agents/skills/verify-app/scripts/run home`

点击链接「查看生产总览」。核对二级标题「生产总览」获得焦点，分组「按产线类型查看」可见。切换到深色模式，核对页面配色和浅色切换按钮。

## Gotchas

分组需要多种产线。页面滚动不能替代焦点断言。
