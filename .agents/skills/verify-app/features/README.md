# 功能验证索引

从仓库根运行 `.agents/skills/verify-app/scripts/run 功能名`。每项按下列深链接走登录回跳，范围限于所列流程。启动、取证与清理见 [SKILL.md](../SKILL.md)。

- [首页](./home.md) `home` 从生产管理门户定位本月产线总览。
- [切割报表](./cutting.md) `cutting` 按指定日期查看切割车间生产记录，刷新保留查询。
- 拼板流水线 `marking` 从管理员侧栏直接打开划线机报表，核对任务、分析、月度统计与日期切换，无需配置设备。
- [焊接报表](./welding.md) `welding` 从工件追溯到焊接作业。
- [设备管理](./devices.md) `devices` 在系统设置的数据库配置中切换设备所属产线，检查配置范围。
- [告警中心](./alarms.md) `alarms` 从全部事件筛出仍在发生的切割机异常。
- 导航验收 `navigation` 串联文件派发、系统设置、CSS资料统计（总览/按项目及深色）核对单侧栏与下划线 Tabs。
