# 镜像策略、布局与触摸校准

默认构建为 Hybrid，SQ1/SQ2 共用 Linux `6.18.60-sq2-android1`。构建命令见 [BUILD](BUILD.zh-CN.md)。

## 首次启动策略

首次开机保留 Android 原厂设置和登录流程。触摸校准默认手动启动。仅显式指定 `sq2.calibration_autolaunch=1` 时，系统才会在前台管理员完成设置后检查是否需要提示校准。

镜像清除继承的账户、Wi-Fi 和 SSH 凭据，使用新的 `userdata` 和 `metadata`。正常启动默认关闭 SSH 并锁定 root 密码。救援模式另行启用固定密码的 SSH，仅在可信网络中使用。

`PRIVACY.json` 记录 `first_setup_preserved=true` 和 `first_setup_skipped=false`。

## 触摸校准向导

向导从 `probe/touch-calibration/` 源码构建，包含中英双语界面，保留滑动、静置、单指点击、坐标和拇指检测流程及确认/撤销行为。默认不自动循环优化：零意外触点与残余信号分开报告，无参数改动不强制复测，坐标与拇指为按需专项；学习到的配置按设备+屏幕+描述符派生键存储。

仅向导 Java/Manifest 变化时，`full_image_reuse.prepared_runtime` 会使旧 APK 失效并重编，图形适配库与 `userdata` 扩容工具继续复用。

## 分区布局与校验

P0 默认整盘为 8 GiB，分区大小以本次构建的 `disk/LAYOUT.json` 为准。

- `super`：4 GiB，含 6 个 `_a` EROFS 切片
- `metadata`：64 MiB
- `misc`：4 MiB
- `SQ2PROBE`：1 GiB
- `userdata`：约 2.93 GiB，首次启动按目标盘空间扩容

校验压缩镜像完整性：

```sh
gzip -t surface-pro-x-6.18-hybrid-generic.img.gz
```
