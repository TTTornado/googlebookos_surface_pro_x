<div align="center">
  <img src="assets/logo.png" alt="Surface Pro X 上的 Googlebook OS" width="128" />

  <h1>Googlebook OS on Surface Pro X</h1>
  <p>
    面向 Microsoft Surface Pro X SQ1 / SQ2 的 Android 17 + Linux 6.18.60 混合模式移植系统
  </p>

  <p>
    <a href="README.md">English</a> | <strong>简体中文</strong>
    &nbsp;·&nbsp; <a href="#架构与概览">概览</a>
    &nbsp;·&nbsp; <a href="#设备兼容性与功能支持矩阵">支持状态</a>
    &nbsp;·&nbsp; <a href="#性能基准">性能基准</a>
    &nbsp;·&nbsp; <a href="#真机部署指南">安装指南</a>
    &nbsp;·&nbsp; <a href="#调试与开发">调试开发</a>
    &nbsp;·&nbsp; <a href="#从源码构建">源码构建</a>
    &nbsp;·&nbsp; <a href="#文档索引">文档</a>
  </p>

  <p>
    <img src="https://img.shields.io/badge/Target-Surface_Pro_X_SQ1%2FSQ2-0078D4?style=flat-square" alt="目标设备：Surface Pro X SQ1/SQ2" />
    <img src="https://img.shields.io/badge/Arch-ARM64-blueviolet?style=flat-square" alt="架构：ARM64" />
    <img src="https://img.shields.io/badge/Baseline-Android_17_mica_16471258-3DDC84?style=flat-square" alt="P0 系统基线：Android 17 Mica 16471258" />
    <img src="https://img.shields.io/badge/Kernel-Linux_6.18.60-FCC624?style=flat-square" alt="内核：Linux 6.18.60" />
    <img src="https://img.shields.io/badge/Graphics-Hybrid_Mesa_%2B_QTI-orange?style=flat-square" alt="图形栈：Hybrid Mesa + QTI" />
    <img src="https://img.shields.io/badge/License-MIT_%2F_Multi--SPDX-blue?style=flat-square" alt="协议：MIT / 多协议 SPDX" />
  </p>
</div>

---

## 架构与概览

**Googlebook OS on Surface Pro X** 面向 Microsoft Surface Pro X SQ1 和 SQ2。当前 P0 镜像基于 Android 17 Mica `16471258` 和 Linux `6.18.60`，保留原厂多用户、首次设置和登录流程，默认启用 ext4 FBE v2。

项目维护一套统一镜像，同时覆盖 SQ1 与 SQ2：

- **统一引导与设备路由**：SQ1 与 SQ2 共用同一套内核、模块与 initramfs。开机由 UEFI 加载定制 GRUB，并根据 SMBIOS 机型自动分发对应的 EL2 启动载荷与设备树。
- **混合图形与显示栈**：EGL / GLES 与默认桌面由 Mesa Freedreno / Turnip 驱动；Vulkan 通过双 Vulkan 路由器按应用策略在 Turnip 与高通原生 Vulkan 之间切换，并为普通应用启用 `VM_BIND`；显示合成与内存分配由 QTI Display / HWC / SDM 与 Gralloc 协同完成。
- **多媒体与硬件子系统**：集成 OMX 与 Venus 硬件视频编解码、音频路由、V4L2/CAMSS 与软件 ISP 摄像头、SLPI 传感器、IPTSd 触控与手写笔、双 Type-C 多屏输出、Wi-Fi 热点、QMI LOC GNSS、霍尔合盖休眠、OV7251 850nm 红外人脸解锁以及系统[高级设置](docs/ADVANCED-SETTINGS.zh-CN.md)。

### 当前构建与验证范围

本分支已在本地构建整盘镜像和全量 OTA，尚未完成真机验收。下方兼容性和性能数据来自历史版本，不能据此确认当前镜像的硬件支持。请使用本分支[标准构建流程](docs/STANDARD-BUILD.zh-CN.md)，旧版迁移限制见[更新说明](docs/RELEASE-NOTES.zh-CN.md)。

```mermaid
flowchart LR
    A["Windows 驱动与固件"] --> B["私有构建输入"]
    C["公开源码与上游组件"] --> D["镜像构建流水线"]
    B --> D
    D --> E["8 GiB GPT 整盘镜像"]
    E --> F["USB 移动硬盘 / 内置 NVMe"]
    F --> G["Surface Pro X Android 17"]
```

---

## 设备兼容性与功能支持矩阵

### 目标设备

| 设备型号 | SoC | 引导模式 | GPU 最高频率 | 构建配置 |
| :--- | :--- | :---: | :---: | :---: |
| **Surface Pro X 一代** | Microsoft SQ1 | EL2 | 661 MHz | hybrid |
| **Surface Pro X 二代** | Microsoft SQ2 | EL2 | 700 MHz | hybrid |

### 功能支持矩阵

图例：`✅ 可用` · `🟡 部分可用` · `❌ 不可用`

| 子系统 | SQ1 | SQ2 |
| :--- | :---: | :---: |
| **UEFI / NVMe / USB 启动与存储** | ✅ 可用 | ✅ 可用 |
| **音频：扬声器 / 麦克风 / USB-C** | ✅ 可用 | ✅ 可用 |
| **Android 桌面与图形：GLES / Vulkan** | 🟡 部分可用 | 🟡 部分可用 |
| **视频编解码：OMX / Venus** | ✅ 可用 | ✅ 可用 |
| **摄像头：前置 / 后置** | ✅ 可用 | ✅ 可用 |
| **触控屏与手写笔** | ✅ 可用 | ✅ 可用 |
| **传感器：自动亮度 / 自动旋转** | ✅ 可用 | ✅ 可用 |
| **休眠 s2idle 与电源管理** | 🟡 部分可用 | 🟡 部分可用 |
| **合盖休眠（霍尔 `SW_LID`）** | ✅ 可用 | ✅ 可用 |
| **LTE 移动数据** | ✅ 可用 | ✅ 可用 |
| **Wi-Fi / 热点 / 蓝牙 / SSH** | ✅ 可用 | ✅ 可用 |
| **GNSS / GPS（QMI LOC AIDL V4）** | 🟡 部分可用 | 🟡 部分可用 |
| **USB 存储 / Type Cover / 物理按键** | ✅ 可用 | ✅ 可用 |
| **USB-C DP / 原生多屏设置** | ✅ 可用 | ✅ 可用 |
| **下口 USB ADB** | ✅ 可用 | ✅ 可用 |
| **高级设置**（[功能说明](docs/ADVANCED-SETTINGS.zh-CN.md)） | ✅ 可用 | ✅ 可用 |
| **红外人脸解锁（Class 2，OV7251）** | 🟡 部分可用 | ✅ 可用 |
| **短信、休眠到磁盘** | ❌ 不可用 | ❌ 不可用 |

---

## 性能基准

### SQ2 @ GPU 700 MHz：Googlebook OS vs Windows 11 对比

| 基准项目 | Windows 11 ARM64 | Googlebook OS | 相对提升 |
| :--- | :--- | :--- | :---: |
| **3DMark Wild Life** | 待补充 | **6308** 分 | 待补充 |
| **Geekbench 6 CPU 单核** | **1041.4** | **1098** · [报告](https://browser.geekbench.com/v6/cpu/19492201) | **+5.4%** |
| **Geekbench 6 CPU 多核** | **3509.4** | **3387** · [报告](https://browser.geekbench.com/v6/cpu/19492201) | `-3.5%` |
| **Geekbench 6 GPU Vulkan** | **5791** | **5923** · [报告](https://browser.geekbench.com/v6/compute/6978708) | **+2.3%** |

### 其他实测指标

| 类别 | 测试项 | 实测结果 |
| :--- | :--- | :--- |
| **显示 / HWC** | `2880×1920@60` | **20/20** RGB 回读通过，**0** 次图层禁用 |
| **视频解码** | OMX H.264 / HEVC | H.264 `1080p@60` **562** 帧 / `9981 ms`，`320×240@30` **293** 帧 / `9961 ms` |
| **摄像头** | 原生 JPEG 与软件 ISP 录像 | 后置 **4224×3136**，前置 **2592×1944**；支持 480p / 720p / 1080p |
| **CPU 与温控** | 8 核 20 秒满载 | 小核 **300–1766.4 MHz**，大核 **825.6–3148.8 MHz**，峰值 **53.3 °C** |
| **休眠 s2idle** | 单次休眠唤醒 | 最长 **59.199 s**，唤醒后显示、触控与音频正常 |

---

## 真机部署指南

使用本分支构建的 8 GiB 整盘镜像制作安装介质。首次正常启动时，`userdata` 会扩展到目标磁盘的剩余空间。

> [!CAUTION]
> **操作前请务必备份 Windows 系统与 BitLocker 恢复密钥。**
> - 如需保留内置 NVMe 上的 Windows，请刷入外接 USB 磁盘启动。
> - 启动时请确保只连接一块已刷入本系统的磁盘。

### 1. 前置准备

1. 校验镜像压缩包与 SHA256：
   ```sh
   sha256sum -c SHA256SUMS
   gzip -t disk/surface-pro-x-6.18-hybrid-generic.img.gz
   ```
2. 在 Surface UEFI 中关闭 **Secure Boot**；若从外置盘启动，确认已启用 **USB Storage**。

### 2. 烧录与安装

#### 方案 A：balenaEtcher
选择 `surface-pro-x-6.18-hybrid-generic.img.gz` 或解压后的 `.img`，选中外接 USB 磁盘后点击 **Flash!**。

#### 方案 B：Rufus
先解压得到 `.img` 文件，在 Rufus 中以 **DD 镜像** 模式写入外接 USB 磁盘。

#### 方案 C：Linux USB-NVMe 部署脚本
```sh
python3 tools/deploy-experimental-usb.py --manifest MANIFEST --layout LAYOUT --image IMAGE
```

#### 方案 D：USB LiveCD 模式写入内置硬盘
从外接 USB 启动并完成触控校准后，接通电源并在 **高级设置 -> 写入内置硬盘**（[ADVANCED-SETTINGS](docs/ADVANCED-SETTINGS.zh-CN.md)）中选中内置 NVMe。确认操作——此操作会清空内置盘全部现有分区含 Windows，且不迁移 USB 盘上的 `userdata`——待 5 分区 GPT 重建、SHA-256 校验与独立 UEFI 写入完成后点击 **立即关机**，**拔出 USB 盘**再开机即可。

### 3. 启动与首次开机

1. 关机后按住音量减与电源键从 USB 启动，或在 UEFI 中调整启动顺序。
2. GRUB 菜单默认启动 Android 17 桌面，也可选择救援模式或关机。
3. 首次启动请完成原厂设置并登录。触控校准默认手动启动，管理员可在 **高级设置 → 触摸 → 重新校准** 中打开向导。

### 4. 已有系统的升级（OTA 与 ADB）

- **设备端 OTA 升级**。在系统设置或高级设置中打开“系统更新”。保留数据需要新版清单（schema 2）的 `.tar.gz` 包，且设备必须能确认原厂 HSUM 和 ext4 FBE v2。旧单用户或未知策略无法保留升级。系统更新和 ADB 只接受 OTA 包，整盘镜像用于制作安装或救援介质。拒绝升级不会自动清盘。
- **电脑端 ADB 升级**仅适用于设备端有 UID 0 命令权限的调试环境，详见 [OTA-HANDOFF](docs/OTA-HANDOFF.zh-CN.md)。

---

## 调试与开发

内置的[高级设置](docs/ADVANCED-SETTINGS.zh-CN.md)提供硬件调节与调试功能。设备级写入需要当前用户具有管理员权限。

- **IP 展示与网络 ADB（`TCP 5555`）**：实时查看 LAN / VM IP，一键持久化开关网络 ADB（`adb connect <LAN_IP>:5555`，开启 `ro.adb.secure=1` 授权）；关闭时自动保留 `tcp:localhost:5555`，不影响下口有线 `adb-usb-bridge`。
- **initramfs `root` SSH（`TCP 22`）**：开关早期命名空间 Dropbear SSH（默认锁定 `root` 密码），支持应用内密码/公钥管理及 `/root/.ssh` 软链持久化（开发机可直接 `ssh-copy-id root@<LAN_IP>`）。
- **下口 USB ADB 与 GRUB 救援模式**：**下方** Type-C 接口支持有线 `adb devices`（[TYPEC](docs/TYPEC.zh-CN.md)）。若系统进桌面异常，可在 GRUB 选择 **救援模式**（`spx-rescue` / `sq2.rescue=1`）启用内置 USB 网卡驱动、`wifi-tui` 配网与端口 `22` SSH（[BUILD](docs/BUILD.zh-CN.md#7-边界)）。 **救援模式使用固定的 root SSH 密码，仅在可信网络中启用。**

---

## 从源码构建

> [!IMPORTANT]
> 专有 OEM 固件、恢复产物及第三方闭源库不随 Git 分发，需按流程采集后置于本地私有输入目录。

请按[外部依赖说明](docs/DEPENDENCIES.zh-CN.md)准备恢复包、硬件文件和本地签名密钥，再按[标准构建流程](docs/STANDARD-BUILD.zh-CN.md)生成整盘镜像和 OTA。使用 `python3 scripts/build.py doctor --inputs` 检查已制备的输入。

### 仓库目录结构

```text
.
├── assets/
├── configs/
├── docs/
├── patches/
├── probe/
├── scripts/               # 构建流水线与开发脚本
├── source-dependencies/
├── tests/
├── tools/                 # 用户侧刷机与 ADB 升级脚本
└── upstream/
```

---

## 文档索引

### 构建、依赖与部署
- [更新说明与迁移限制](docs/RELEASE-NOTES.zh-CN.md)
- [BUILD](docs/BUILD.zh-CN.md)
- [STANDARD-BUILD](docs/STANDARD-BUILD.zh-CN.md)
- [项目状态](docs/PROJECT_STATUS.md) · [开发路线图](docs/ROADMAP.md)
- [DEPENDENCIES](docs/DEPENDENCIES.zh-CN.md)
- [IMAGE](docs/IMAGE.zh-CN.md)
- [DEVELOPMENT](docs/DEVELOPMENT.zh-CN.md)
- [PROVENANCE](docs/PROVENANCE.zh-CN.md)
- [ADVANCED-SETTINGS](docs/ADVANCED-SETTINGS.zh-CN.md) — **高级设置**全部功能说明（Vulkan、性能模式、触控、调试、霍尔与红外解锁、系统更新、LiveCD 写入内置硬盘）
- [OTA-HANDOFF](docs/OTA-HANDOFF.zh-CN.md) — 设备端 OTA 与 PC ADB 一键升级指南
- [USB-NVME-DEPLOY](docs/USB-NVME-DEPLOY.zh-CN.md)
- [TODO](docs/TODO.zh-CN.md)

### 子系统与硬件适配
- [UNIFIED-SQ1-SQ2](docs/UNIFIED-SQ1-SQ2.zh-CN.md)
- [CAMERA-BUILD](docs/CAMERA-BUILD.zh-CN.md)
- [IR-HALL-FACE-UNLOCK-PLAN](docs/IR-HALL-FACE-UNLOCK-PLAN.zh-CN.md)
- [SENSORS](docs/SENSORS.zh-CN.md)
- [TOUCH-CALIBRATION](docs/TOUCH-CALIBRATION.zh-CN.md)
- [TOUCH-DEVICE-COMPAT](docs/TOUCH-DEVICE-COMPAT.zh-CN.md)
- [WILD-LIFE](docs/WILD-LIFE.zh-CN.md)
- [VIDEO-CAPABILITY-ALIGNMENT](docs/VIDEO-CAPABILITY-ALIGNMENT.zh-CN.md)
- [SPEAKER-LOUDNESS](docs/SPEAKER-LOUDNESS.zh-CN.md)
- [MICROPHONE](docs/MICROPHONE.zh-CN.md)
- [LTE-PRODUCT](docs/LTE-PRODUCT.zh-CN.md)
- [USB-FUNCTIONS](docs/USB-FUNCTIONS.zh-CN.md)
- [TYPEC](docs/TYPEC.zh-CN.md)
- [BLUETOOTH-INPUT](docs/BLUETOOTH-INPUT.zh-CN.md)
- [SUSPEND](docs/SUSPEND.zh-CN.md)
- [UNRESTRICTED-POWER](docs/UNRESTRICTED-POWER.zh-CN.md)
- [DEFAULT-DISPLAY-DENSITY](docs/DEFAULT-DISPLAY-DENSITY.zh-CN.md)
- [PAGE-MODE-NOTIFICATION](docs/PAGE-MODE-NOTIFICATION.zh-CN.md)
- [外部内核模块归档](source-dependencies/kernel-6.18/README.md)

---

## 致谢与免责声明

- 衷心感谢 **linux-surface**、**Mesa Freedreno / Turnip**、**AOSP / Googlebook**、**Cuttlefish**、**QTI CAF** 等上游开源项目与社区开发者的贡献；本项目基于上述成果构建，各组件版权与许可归原著作权人所有。
- **开源协议**：采用分目录 / SPDX 多协议模式，上游及已标注文件保留原协议，本仓未另行标注的原创脚本与工具默认采用 MIT 协议，详见 [LICENSE](LICENSE)。
