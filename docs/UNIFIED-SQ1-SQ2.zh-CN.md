# SQ1 / SQ2 统一构建

标准构建输出一份 8 GiB 整盘镜像。SQ1 和 SQ2 共用 Linux 6.18.60、内核模块、initramfs 和 Android 系统切片。首次启动保留原厂设置流程，镜像不携带实验机账户或 SSH 身份。

## 启动与机型差异

- **机型选择**。GRUB 提供正常和救援入口。[EFI 路由器](../probe/virtualization/spx-model-select.c)读取机型信息，选择对应的启动文件。
- **设备树**。[机型配置生成器](../scripts/full_image_models.py)读取本轮内核导出的 DTB。SQ1 和 SQ2 的 GPU 频率上限分别为 661 MHz 和 700 MHz。CPU 高频档位及 IPA 节点差异仍需核对。
- **蜂窝网络**。LTE 和纯 Wi-Fi 机型的 MPSS 文件分别存放。启动时根据本机硬件选择，不能只看 SQ1 或 SQ2。设备校准数据留在本机。
- **固件配对**。P0 采用微软恢复包中的 Venus 00079。EL2 仍依赖显式提供的配套启动文件，详见 [EFI 输入](DEPENDENCIES.zh-CN.md#prepare-efi)。

## 构建与验收

按[标准流程](STANDARD-BUILD.zh-CN.md)构建。检查输出目录下的 `BOARD-SOURCE.json`、`FULL-IMAGE.json` 和 `disk/LAYOUT.json`。P0 已完成文件回读和离线检查。两款设备的冷启动、救援、网络和休眠仍需实机验证，见[路线图](ROADMAP.md)。
