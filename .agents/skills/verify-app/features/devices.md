# 设备管理

## Sub-features

在系统设置的数据库配置中切换设备所属产线，检查配置范围。

## How to get to it (user POV)

打开 `/admin/settings/database`，通过管理员表单登录并回到该页面。

## Driving it with Playwright

`.agents/skills/verify-app/scripts/run devices`

确认「生产数据模式」可见。打开「配置对象」组合框，选择「小组立焊接线」。要求 database/configuration 的 X-Production-Line 为 welding、返回 200，切割模式消失且「启用焊接产线」可见。

## Gotchas

当前没有独立设备管理路由。只读切换，禁止保存、接入设备或测试连接。检查网络记录无配置写入。
