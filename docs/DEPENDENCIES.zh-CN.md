# Hybrid 6.18：依赖来源、Windows 采集与离线交接

适用 Surface Pro X SQ1/SQ2 共用镜像（保留摄像头、自动亮度、自动旋转与触控）。Windows 负责下载、只读采集与打包；Linux x86_64 负责 ARM64 交叉构建。

## 外部输入目录约定

以仓库的 `private/` 为本地资源根，按需创建子目录。已跟踪的依赖定义留在 `configs/`，Git 子模块留在 `upstream/`。不要将唯一原件放在 `out/` 或 Linux 临时目录。已有文件不自动迁移。

| 目录 | 用途 |
|---|---|
| `downloads/` | Windows 采集器默认读取的原始下载缓存，按清单 `file` 平铺，`-CacheDirectory` 可覆盖。下载仍写入指定采集输出 |
| `sources/` | qebspil 等源码，以及 `prepare-platform` 缓存的两个 AOSP 裸仓库 |
| `dependency-import/` | 已校验的离线依赖包，保留原始结构 |
| `surface-oem-export/`、`surface-prepared/` | 官方 OEM 导出及其整理结果 |
| `build-inputs/` | 已制备的正式输入，允许 `--private-root` 重定位 |
| `mica-ota-cache/` | Android OTA 基底缓存 |
| `toolchains/` | 可选回退位置，支持 `sdk/`、`android-ndk-r28c/` 和 `bin/` 下的交叉编译器 |

现有签名目录原位保留，不随原始依赖打包。使用 [doctor](BUILD.zh-CN.md) 检查当前环境。指定外部构建输入根时，信息性盘点查看同级目录，工具链回退位置仍相对仓库。

### 工具发现

- SDK 依次考虑 `--android-sdk`、`SQ2_ANDROID_SDK`、`ANDROID_HOME`、`ANDROID_SDK_ROOT`、常用系统目录、缓存、旧工作区和可选项目目录。支持标准 `platforms/android-35` + `build-tools/35.x` 和解压式 `android-35` + `android-15`，后者的版本来自 `source.properties`。
- NDK 依次考虑 `--android-ndk`、`SQ2_NDK_LLVM`（LLVM 目录）、`ANDROID_NDK_HOME`、`ANDROID_NDK_ROOT`、`NDK_HOME`、PATH、SDK 并列安装、系统目录、缓存与项目目录。目标为 r28c。单工具覆盖项 `SQ2_ANDROID_CC` 和 `SQ2_AIDL_BIN` 单独生效。自动发现会跳过不兼容版本，显式路径有误时请按自检提示修正。
- 内核使用 `--cross-compile`、`CROSS_COMPILE`、PATH、项目 `toolchains/bin/`、输入根的归档，按顺序选择。GNU-EFI 仍需 PATH 提供 AArch64 GCC 和 objcopy。整包与自检优先搜索 `JAVA_HOME/bin`，其他主机程序查 PATH。离线 bootstrap 和组件配方仍可单独指定隔离工作目录。

## 1. 按来源分类

| 来源 | 依赖 / 用途 | 获取渠道及准备方式 |
|---|---|---|
| 本项目公开源码 | 6.18 适配补丁、SoundWire/CAMSS/ALS/SLPI 驱动、Camera HAL/ISP、sensor SubHal、触控向导、图形/视频包装层 | [本仓库](https://github.com/lhf1a/googlebookos_surface_pro_x)固定提交。 |
| 其他公开仓库 | firmware 工具、gbos-vm 参考、minigbm、cutils/log 头、hexagonrpc、子模块与嵌套配置 | `configs/hybrid-dependencies.json.repositories` 固定 HTTPS URL 与 commit；Windows 脚本保存 Git bundle。 |
| 官方/上游下载 | Googlebook mica recovery、Cuttlefish 安全组件、Mesa、libdrm、libsepol、NDK r28c、SDK API35/build-tools35 | manifest `downloads` 固定 URL/hash（源自 `configs/sources.lock.json`、`configs/graphics-sources.lock.json`）。 |
| OEM 共用硬件资产 | ADSP 音频固件、CDSP、SLPI、GPU vendor、WLAN/BT、modem/MCFG、传感器型号配置、ALS 默认校准 | 原 Surface Windows DriverStore 或官方恢复镜像 Windows 目录，共用采集一次。 |
| OEM Windows 启动文件 | `tcblaunch.exe` | 只读复制 `Windows/System32` 对应文件；从源码构建 `start.efi` 和 `qebspilaa64.efi`，另行导入配套 EL2 文件。 |
| 第三方归档的 QTI 二进制 | Quest 2 v77 的 gralloc/metadata、libgsl/adreno_utils、原生 Vulkan/QGL 等 | 固定 OTA build `51584880050400150` 位于 `configs/quest2-full-donor-candidate.json`，使用 `-IncludeThirdParty` 启用。 |
| QTI/AOSP 公开源码构建 | Display/HWC/SDM、mapper5/allocator、OMX、HIDL、Stagefright | 配合本仓构建脚本与匹配 Android 平台头/链接库编译。 |
| 平台依赖 | Camera AIDL、HIDL、mapper 与 allocator 头文件、传感器链接库 | `prepare-platform` 使用固定 AOSP 源码与 Mica 系统库。完整相机包还需 Quest 图形库。 |
| 本仓内核重建配方 | 官方 6.18.60 + 项目 delta + 外部模块源码与 DT 覆盖 | `configs/hybrid-kernel-source.json`、`patches/kernel-6.18-surface-baseline.patch`、`source-dependencies/kernel-6.18/`。 |
| 需另行准备的输入 | Surface 启动器、固件清单、完整 Android/QTI runtime 和 HAL 组件 | 2026-12-18 已用公开来源与微软恢复包输入完成首次标准整盘构建；默认不读取 pre2 磁盘或板级 DTS。 |

Linux 6.3 的 `surface_kernel` 锁仅为历史基线，不作为 6.18 源码下载。ALS 默认光学校准仅从 `SurfaceLightSensor.sys` 提取带 CRC 的 1480 字节型号数据。

### Android/QTI 来源分工

| 分工 | 固定来源 / 配方 | 进入 Hybrid 的内容 |
|---|---|---|
| Android 基础与框架 | mica recovery `16471258`、Cuttlefish `16373615`、`quest2-hidl-build.json`（AOSP android-16.0.0_r1）、`frameworks/av` `e2f098935447ca4945946de5cb69db843fe3f003` | 基础分区、软件 KeyMint/Gatekeeper、源码 HIDL 支撑与 Stagefright/P010 路径 |
| Quest 2 v77 闭源核心 | `quest2-full-donor-candidate.json`、`quest2-v77-graphics-reference.json`（V@0819.0 / GIT@274d25476a） | `gralloc.kona`、`gralloccore`、`qdMetaData`、`qcodec2_utils`、`gsl`、`adreno_utils`、原生 QTI Vulkan/QGL（由 `build-quest2-native-vulkan.py` 重定向；桌面 EGL/GLES 由 Mesa 承担） |
| QTI CAF + AOSP 源码 HAL | SM8350 display `e9bbe9a980d408af36b52f2abaae7c35647b7425`；SM8250 media `05f3cd8dbfa66f2e79ffda3cb294697374510160`；oculus kernel 头 `6f22d8e7cb7b48f3026f72bc3dbefef787a62ecc`；mapper5 配方 | `build-sm8350-display.py`（HWC/SDM）、`build-quest2-mapper5.py`（mapper/allocator）、`build-sm8250-omx.py`（OMX） |
| Mesa / libdrm | Mesa 26.2.4、libdrm 2.4.133、NDK r28c、`gbos-vm` mapper5 patch | Freedreno EGL/GLES、Turnip、共享 `libdrm` |
| 本仓粘合层 | `probe/graphics` 与 `scripts/` | Vulkan 分流、Mesa→QTI gralloc 桥接、线性 RGB layout façade、SDM 背光重定向、dma_heap/ION 与 Vulkan 内存适配 |

### prepare-venus

统一版本清单为 [venus-firmware.json](../configs/venus-firmware.json)。每个输入目录只绑定一版固件。按目标选择一条命令。

- 微软恢复包实验构建使用 `python3 scripts/build.py prepare-venus --profile 00079`。先整理官方恢复包，输入为 `private/surface-prepared/surface-assets/firmware/qcom/msft/surface/pro-x/qcvss8180.mbn`。尚未实机验证。
- 历史验证基线使用 `python3 scripts/build.py prepare-venus --profile 00042 --download`。从固定的 linux-surface 提交下载并校验，已有 `private/downloads/venus-00042.mbn` 时可离线运行。

`--inputs` 指定原始输入父目录，`--private-root` 指定制备目录。重复运行只接受相同内容，切换版本请使用新的输入根。输出为 `PRIVATE_ROOT/kernel-6.18/firmware/qcom/venus-5.2/venus.mbn`。调用传感器构建、独立 `compile` 或 `rebuild-hybrid-venus.py` 时将这个文件传给 `--venus-firmware`。独立编译未指定固件时使用 00042。标准 `full-image` 自动选择已制备的文件并核对 EFI 元数据和内核模块摘要。更换版本必须同时重建传感器 EFI 和 Venus 驱动。

### prepare-firmware

完成微软恢复包整理、`prepare-venus` 和 `prepare-sensors` 后，运行 `python3 scripts/build.py prepare-firmware`。默认读取 `private/surface-prepared/`，可用 `--inputs` 指定其父目录。输出在 `private/build-inputs/`，可用 `--private-root` 重定位。

- `RESOURCE-MANIFEST.json` 记录 ADSP、CDSP、LTE MPSS、纯 Wi-Fi 型号 MPSS 和已选 Venus 的来源及 SHA-256。按设备树路径安装到 `kernel-6.18/firmware/`。纯 Wi-Fi 型号使用 `qcmpss8180_nm.mbn`，单独放入 `pro-x-cas/`。
- SLPI 从传感器包安装，与微软导出核对摘要。标准流程使用传感器包已编译的双型号 EFI。此步骤不生成 runtime 的 WLAN 板级配置或蓝牙文件。
- 重复运行只接受相同内容。切换固件需在新输入根重新准备。结构和来源检查不证明设备认证或运行成功。

### prepare-efi

准备 `kernel-6.18/gnu-efi/`。运行 `python3 scripts/build.py prepare-efi --router-only` 可单独构建含 SQ1/SQ2 选择及本机 LTE 支持的 `start.efi`。

完整步骤是 `python3 scripts/build.py prepare-efi --el2-inputs private/el2`。目录应包含来自同一构建的 `el2launch.efi` 和 `kernel-options.txt`。仅接受原始 SQ2Nat 路径及 `sq2.vulkan=qcom` 输入，整包阶段统一切换图形选项。检查 ARM64 PE、嵌入路径、参数一致性与救援入口。输出至 `kernel-6.18/EFI/SQ2Nat/`。不会搜索旧镜像或覆盖不同内容。

标准流程使用微软导出的 `tcblaunch.exe`。若 EL2 目录也有此文件，必须逐字节一致。没有对照文件时，`tcb_compared=false` 表示未比较。若配套的历史 EL2 启动器需搭配不同版本的已签名 `tcblaunch.exe`，可显式加 `--use-paired-tcb`，校验为已签名 AArch64 PE32+ 后一同导入 `kernel-6.18/EFI/SQ2Nat/`，禁止静默混用。文件相符或显式配套后仍需实机验证 EL2 和救援启动。

### prepare-runtime

这是 P0 的组件构建入口。先准备 Mica、平台、微软恢复包、Venus、传感器包及 ESP 固件。默认输入根为 `private/`，`--inputs` 指向包含 `downloads/`、`sources/`、`surface-prepared/` 和 `build-inputs/` 的父目录。使用 Linux 文件系统上的专用工作目录，默认 `~/.cache/spx-runtime`，可设置 `SPX_RUNTIME_ROOT` 或 `--work`。

```sh
python3 scripts/build.py prepare-runtime --fetch-only
python3 scripts/build.py prepare-runtime --work "$HOME/.cache/spx-runtime-new"
python3 scripts/build.py prepare-runtime --work "$HOME/.cache/spx-runtime-new" --publish
```

- 第一条只准备组件依赖，复用已有下载。包含第三方 Quest 2 v77 固定片段。Ubuntu Noble ARM64 包由 [版本清单](../configs/runtime-ubuntu-arm64.json) 固定，不在编译时查询最新版本。
- 第二条在新目录离线执行 Mesa、Android 基础组件和 QTI 编译，最后校验并组装。已有完整组件时用 `--assemble-only` 重新核验。单步调试使用 `--stage`，选项见 `--help`。修改源码或输入后应在新目录重建，产物哈希校验无法证明源码新鲜度。
- 高级设置、SystemUI 和 Radio 默认使用已有的 `SPX_ADVANCED_CONTROL_KEYSTORE` 或 `private/advanced-control/signing.keystore`。缺少证书即停止。组装会核对两个 RRO 的实际签名。已部署设备升级前仍须核对历史签名。
- [显示输入清单](../configs/runtime-display-inputs.json) 固定 7 个 v77 接口库和 9 个 Mica 原文件。显示服务与 Mesa 共用 libdrm。组装会核对安装文件、原文件、OMX 原生输出模式和图形、Wi-Fi 的直接依赖名称。Android 链接命名空间和 APEX 内部文件仍需开机验证。
- 第三条命令重新核验组件和启动顺序，生成 `private/build-inputs/full-image-runtime/`，包含 `RUNTIME.json`、`records.json` 和 `files/`。目标已存在时仅接受内容一致的结果。更新前先将旧目录改名保留。不要手工移除中间目录的 `BASE.json`。
- IPA 固件从微软恢复包的 `qcipa8180` 驱动目录准备，与 Venus 一同保留到 Android 启动后。整包构建从同批内核的 `lib/modules/` 加载 LTE 和视频模块，无需提前复制外部 .ko。LTE 只读取本机的 EFI 缓存，救援模式和纯 Wi-Fi 机型不初始化 LTE。
- `records.json` 保存 newc 元信息，符号链接的目标作为文件正文保存，字符设备不在宿主机创建。软件 KeyMint 仅用于实验，不代表硬件密钥保护。

复建检查会解析 Linux 用户空间 ELF 的解释器和动态库依赖。组件来源与内容校验不覆盖 Android 链接器命名空间，后者仍需在完整图形载荷中验证。

### prepare-platform

完成 `prepare-base` 后，在 Linux x86_64 上运行 `python3 scripts/build.py prepare-platform --download`。需要 Python 3.12+、Git、curl、erofs-utils、SDK Build Tools 35 和 NDK r28c。可传 `--android-sdk`、`--android-ndk` 和 `--private-root`。Windows 能联网而 WSL 需要离线时，可拆成两步。

1. Windows 运行 `python scripts/build.py prepare-platform --fetch-only`，只收集并校验输入。默认在 `private/downloads/` 存放文件，在 `private/sources/` 存放两个浅克隆裸仓库。两端可用 `--inputs` 指定这两个目录的父目录。
2. WSL 运行 `python3 scripts/build.py prepare-platform`。脚本校验 Mica 切片，仅临时解包 `system_a`，保留 15 个链接库。编译完成后，`doctor --toolchains`、GNSS 和人脸构建会自动发现平台头和 Binder 库。

默认工作目录为 `~/.cache/spx-platform`，重建前将 `SPX_PLATFORM_ROOT` 导出为新的 Linux 路径，并在后续命令中沿用。查看 `PLATFORM.json` 中的输入版本和产物哈希，逐步日志见 `BOOTSTRAP.json`。采集、离线导入及编译均按 `configs/hybrid-dependencies.json` 校验。带 `git_tree` 的 Gitiles 归档按解包内容、路径和 Git 文件模式验证，其余下载按原始哈希验证。离线包仍校验整体和逐文件 SHA-256。

此步骤不读取 pre2，不下载 Quest 固件，不生成签名密钥。传感器 RRO、RPC、EFI、内核模块和完整相机图形库需后续构建。

### Quest 2 下载与提取

[归档索引](https://cocaine.trade/Quest_2_firmware) 固定 build `51584880050400150`（ZIP SHA256 `f09e3a0de4d5c345975b0869d0049a339fba820cb178039287120e7247775e1b`）。默认仅下载 96,436 字节 prefix 与 84,162,032 字节 vendor 区段，加 `-FullDonorArchive` 才下载完整 1,172,543,128 字节归档。

Linux 侧使用 `rebuild-quest2-v77-vendor.py` 与 `extract-quest2-v77-reference.py`（donor 来源见 [PROVENANCE](PROVENANCE.zh-CN.md)），`hybrid_bootstrap.py --stage quest` 已将区段校验、vendor 重建与只读 debugfs 提取串联。

### 官方渠道

- [微软 Surface Pro 驱动](https://support.microsoft.com/en-us/surface/drivers-firmware/download-drivers-and-firmware-for-surface-pro)（Pro X 使用 Windows Update）
- [微软恢复镜像](https://support.microsoft.com/en-us/surface-recovery-image)
- [linux-surface firmware 工具](https://github.com/linux-surface/aarch64-firmware)
- [NDK 官方入口](https://developer.android.com/ndk/downloads)（本项目锁定 r28c Linux x86_64）

## 2. 原 Surface Windows：统一入口

需 Git for Windows、系统 `curl.exe`/`tar.exe` 与 PowerShell 5.1+；输出盘需 NTFS/exFAT 并预留空间（下载约 7.6 GB）。如读取 DriverStore 被拒绝，以管理员打开 PowerShell。

```powershell
# 预览清单（不联网、不创建输出）
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps -Plan

# 下载、提取并统一打包（Output 须不存在）
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps -IncludeThirdParty

# 使用本地缓存目录
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps-2 -CacheDirectory D:\spx-download-cache
```

产物为 `D:\spx-deps.tar`、`.sha256.json` 及展开目录，其中 `MANIFEST.json` 记录逐文件 SHA256、大小、来源提交与 `unresolved` 项。

离线导出设备资产：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Export-SurfaceHybridDependencies.ps1 -Output D:\spx-oem
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps-3 -SurfaceExport D:\spx-oem
# 或指定解包的官方恢复 Windows 树
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Export-SurfaceHybridDependencies.ps1 -Output D:\spx-oem-recovery -WindowsRoot E:\recovery\Windows
```

导出仅访问指定 INF 前缀的 DriverStore 包与 `tcblaunch.exe`，不读取账户、Wi-Fi、SSH 密钥、注册表或 modem NV/EFS。若新旧驱动同名文件内容冲突，Linux 导入会报错，需选定匹配版本后重新采集。

### 本地补充归档

可通过 `-LocalInputs D:\local-inputs.json` 合入明确列出的普通文件：

```json
{
  "files": [
    {
      "id": "qti-v77-vendor",
      "path": "D:\\authorized-donors\\vendor.img",
      "sha256": "填入该文件真实的64位SHA256",
      "provenance": "实际来源、版本及用途",
      "personal_state_absent": true
    }
  ]
}
```

`-SkipDownloads/-SkipRepositories/-SkipSurface` 供分段排查；下载失败保留 `.part` 供检查，重试需选新 Output。

## 3. 拷贝到构建主机并校验

Linux 主机要求 Ubuntu 24.04 x86_64、Python 3.12+、`python3-venv`、Git、`patch`、GCC/G++、`make`、`aarch64-linux-gnu` 工具链、`ninja`、`pkg-config`、`flex`/`bison`、`glslang-tools`、JDK、`patchelf` 及设备树/ELF/EROFS 工具。将 tar 与 SHA256 receipt 拷贝到 `downloads/`，构建输出放在 Linux 文件系统：

```sh
python3 scripts/import-hybrid-dependencies.py \
  --archive downloads/spx-deps.tar --sha256 SHA256 \
  --output private/dependency-import
```

导入校验外包、成员大小/hash 与下载锁后，生成 `SURFACE-PREPARATION.json`，整理 DSP/SLPI 固件、型号 sensor config 并运行 CRC 校准提取器。

恢复 Git 源码示例：

```sh
git clone private/dependency-import/repositories/hexagonrpc.bundle upstream/hexagonrpc
git -C upstream/hexagonrpc checkout --detach da7a3742ab8d5273a281b70ee11f16fb2cb6a690
```

`device_faker` 的 config 单独提供为 `device_faker_config.bundle`；其他仓库子模块须按其 gitlink 另行准备。NDK/SDK ZIP 与 Mesa tar 按 [CAMERA-BUILD](CAMERA-BUILD.zh-CN.md)、[SENSORS](SENSORS.zh-CN.md) 路径解包构建。

### 单独导入 Surface 恢复文件的导出目录

在 WSL Ubuntu 24.04 中，已有 `SURFACE-EXPORT.json` 的目录可直接导入。输出目录必须尚不存在。

```sh
sudo apt-get install python3-libfdt qemu-user patchelf ninja-build pkg-config glslang-tools
python3 scripts/import-hybrid-dependencies.py --surface-export private/surface-oem-export \
  --output private/surface-prepared
python3 scripts/import-hybrid-dependencies.py --private-root private/build-inputs \
  --cross-compile aarch64-linux-gnu-
```

导入器核对文件清单、长度及 SHA-256，生成 `SURFACE-PREPARATION.json` 和 `surface-assets/`。保留原始固件，单独验证 Wi-Fi MPSS。传感器 OEM 就绪仍需构建 HAL 等组件。不要将零散 EFI 文件直接放入构建目录，`import-private` 要求整个 EFI 目标目录不存在。

最后一条命令预检默认全新构建。省略 `--cross-compile` 时自动查找编译器。缺项返回 2，runtime 缺失文件只列前 10 个并报告总数。预检通过后仍需实际编译。

## 4. 从空构建目录到镜像

1. 克隆本仓及固定子模块，安装 Linux 构建依赖并完成 Windows 交接。
2. 在 x86_64 Linux/WSL 安装 `dpkg`、`erofs-utils` 和构建依赖。运行 `python3 scripts/build.py prepare-base --download`。默认缓存为 `private/downloads/`，也可指定 `--downloads private/dependency-import/downloads` 离线读取。缓存或已生成文件不匹配时停止，不替换已有文件。
3. 运行 [prepare-platform](#prepare-platform)。准备匹配内核、external 源码、GNU-EFI、Surface 启动器、固件及清除个人状态的 runtime。板级 DTB 由内核编译导出。标准构建直接使用微软导出的 `tcblaunch.exe` 和传感器包内的 EFI。
4. 按[相机打包说明](CAMERA-BUILD.zh-CN.md)运行 `python3 scripts/build.py prepare-camera` 生成 `camera/CAMERA.json`。显式添加 `--download` 可下载缺少的第三方 v77 片段。选择 Venus 版本后，按[传感器说明](SENSORS.zh-CN.md)运行 `python3 scripts/build.py prepare-sensors --download` 生成 `sensors/sensors-bundle.json`。
5. 运行 [prepare-firmware](#prepare-firmware) 和 [prepare-efi](#prepare-efi)。
6. 用 `python3 scripts/build.py doctor --inputs` 检查缺项。下列导入器也能检查构建输入。

`prepare-base` 核对 Mica 16471258 ZIP 和原始磁盘哈希，验证 GPT、LP 及 6 个活动分区，提取框架和属性文件。归档约 7.6 GB，解压时临时 RAW 逻辑大小约 19.2 GB，完成后只保留切片和提取结果。GRUB 来自 Ubuntu 24.04 的 `grub-common`（amd64）与 `grub-efi-arm64-bin`（arm64）2.12-1ubuntu7.3，哈希按已签名的软件包索引核对。仅在临时目录解包和运行 `grub-mkimage`，不执行宿主机引导安装。GRUB 仍需配套的 Surface EFI 启动器。

```sh
python3 scripts/import-hybrid-dependencies.py --private-root private/build-inputs
```

6. 输入齐备后启动默认 Hybrid 构建（交付规则见 [STANDARD-BUILD](STANDARD-BUILD.zh-CN.md)）：

```sh
python3 scripts/import-hybrid-dependencies.py --private-root private/build-inputs \
  --build --build-output /home/USER/spx-build/hybrid-001 --jobs 8
```

## 5. 离线 Bootstrap 阶段

导入后可直接执行或分阶段调用 `hybrid_bootstrap.py`（每次 `--work` 使用新目录）：

```sh
python3 scripts/import-hybrid-dependencies.py \
  --archive downloads/spx-deps.tar --sha256 SHA256 \
  --output private/dependency-import \
  --bootstrap-work /home/USER/spx-build/sources-001 --bootstrap-stage sources

python3 scripts/hybrid_bootstrap.py --imported private/dependency-import \
  --work /home/USER/spx-build/quest-001 --stage quest
```

| 阶段 | 执行的操作 |
|---|---|
| `sources` | 从 Windows Git bundles 离线 clone/checkout 并核对固定 commit |
| `toolchains` | 校验并解包 NDK/SDK、Mesa/libdrm 归档，保留可执行位与内部链接 |
| `kernel` | kernel.org 6.18.60 + 项目 patch + external 源码，生成 `SOURCE.json`/`source.tar.gz` |
| `platform` | 编译 AIDL、摄像头 provider、mapper/allocator、传感器 HIDL HAL 与旋转 overlay，生成 source-only camera 输入 |
| `mesa` | 使用离线 Python wheels 与 `--wrap-mode=nodownload` 编译 6 个 ARM64 库（EGL/GLES/Turnip/libdrm） |
| `quest` | 校验 prefix/vendor 区段或切分完整 ZIP，执行 131-operation 重建与只读 debugfs 提取 |
| `android` | 校验 mica ZIP/RAW 与 Cuttlefish sparse super，提取 A 槽分区及平台文件 |
| `glue` | 用 `--ndk` 从本仓源码编译两个 ARM64 粘合库并组织 `runtime-overlay/` |
| `assemble` | 显式复用已完成组件与 runtime 生成整盘镜像 |
| `all` | 顺序执行源码准备阶段；因 HWC/OMX/runtime 从零制备尚未闭合，末尾退出非零 |

通用启动载荷还需 `spx-boot-gnu-efi.bundle`：checkout 后将 `sources/spx-boot-gnu-efi` 作为 `--boot-gnu-efi` 参数或置于 `kernel-6.18/gnu-efi`（勿替换 SLPI 加载器使用的 `qebspil-gnu-efi`）。

独立验证命令示例：

```sh
python3 scripts/hybrid_bootstrap.py --stage mesa \
  --imported private/dependency-import --ndk NDK_DIRECTORY \
  --work /home/USER/spx-build/mesa-001 --jobs 8
```

## 6. 传感器提取与组件复用装配

在 SQ1 或 SQ2 原 Windows 中运行 `Prepare-HybridDependencies.ps1 -Output D:\spx-dependencies -IncludeThirdParty`（或 `Export-SurfaceHybridDependencies.ps1 -Output D:\spx-oem -RequireSensors` 仅提取 OEM 文件），默认从 `Windows\System32\DriverStore\FileRepository` 提取：

- `surfaceprox_subextscss.inf_*`：`qcslpi8180.mbn`（SLPI 固件）
- `surfaceprox_sensorsconfig.inf_*`：23 项型号配置（22 个 JSON 与 `config_list.txt`）
- `surfacelightsensor.inf_*`：`SurfaceLightSensor.sys`（Linux 导入时提取 1480 字节型号默认光学校准）

导入产物位于 `surface-assets/sensors/` 与 `surface-assets/firmware/qcom/msft/surface/pro-x/`。缺项或版本冲突时默认中止并写入 `SURFACE-EXPORT.json`，可通过 Windows Update 补齐或用 `-WindowsRoot X:\Windows` 指定完整恢复目录。

传感器运行时与整盘复用装配：

1. 使用 `scripts/build-spx-sensor-runtime.py` 传入 `--surface-assets`、`--kernel-components`、`--platform-components`、`--sources-root`（含 `hexagonrpc`、`qebspil`、`qebspil-gnu-efi`、`qebspil-dtc`）与 `--venus-firmware` 生成完整 sensors bundle（已有 RPC/EFI 可传 `--reuse-rpc`、`--reuse-efi`）。
2. 如需单独刷新 Venus，按 [SUSPEND](SUSPEND.zh-CN.md) 执行 `rebuild-hybrid-venus.py`。
3. 用 `full_image_reuse.py` 记录产物 SHA256 并构建整盘（需设置 `SQ2_ANDROID_SDK` 编译触控向导）：

```sh
python3 scripts/full_image_reuse.py --kernel KERNEL_EXPORT --camera CAMERA_COMPLETE \
  --sensors SENSOR_BUNDLE --mesa MESA_RUNTIME --glue GLUE_OVERLAY --output reuse.json
python3 scripts/build.py --reuse-components reuse.json --private-root PREPARED_INPUTS --output BUILD_OUTPUT
# 或
python3 scripts/hybrid_bootstrap.py --stage assemble --reuse-components reuse.json --private-root PREPARED_INPUTS --work BUILD_WORK
```

更多构建细节见 [BUILD](BUILD.zh-CN.md)。
