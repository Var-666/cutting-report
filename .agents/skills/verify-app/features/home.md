# 首页

## Sub-features

从「生产总览」首页核对激光切割本月累计与面积趋势、项目问题清单、产线筛选和近 7 日趋势卡片。

## How to get to it (user POV)

打开 `/admin/home`，通过管理员表单登录并回到该页面。

## Driving it with Playwright

`.agents/skills/verify-app/scripts/run home`

核对标题「生产总览」、 Bento 卡片「项目问题清单」与产线卡「20KW切割机」可见，切换分组「按产线类型查看」中的「切割 / 全部」，再切换到深色模式，核对页面配色和浅色切换按钮。

## Gotchas

分组需要多种产线。页面滚动不能替代焦点断言。
