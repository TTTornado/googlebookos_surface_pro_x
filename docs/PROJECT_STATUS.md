# 项目状态

当前开发线为 `feat/stock-user-profile`。上游分叉点为 `9ded46a`，本机 P0 开发快照为 `p0-local-20261218`。下一步是 P1 机型配置审计。详见[路线图](ROADMAP.md)和[标准构建流程](STANDARD-BUILD.zh-CN.md)。

## 当前基线

- **本机 P0 里程碑**。本地 Git 标签 `p0-image-20261218`（`b19ba82`）保存实际出镜像时的源码，提交说明记录源码与三个交付文件的 SHA-256。构建时 HEAD 为 `9ded46a`，镜像内仍记录该提交。已按 `SOURCE-STATE.json` 核对 1,581 个普通文件（含 15 个 Git 换行转换），另保留原有两个子模块指针。
- **后续开发基线**。本地标签 `p0-local-20261218` 包含 Radio 隔离及记录更新。整包组装使用独立临时目录，退出后自动清理，单独运行 `full_image_radio.py` 时使用指定输出目录下的 `radio-build/`。48 项定向测试通过，目录隔离用模拟编译器验证，未重新构建整盘或 OTA。标签未推送，第二套 Linux 环境和实机验收待完成。
- **产物保留**。保留下述 Windows 交付目录及首版对照。只移除本轮 WSL 工作目录下重复的整盘、压缩镜像和 OTA。构建报告中的原始 Linux 产物路径仅供追溯。

- [prepare-runtime](DEPENDENCIES.zh-CN.md#prepare-runtime) 已接入标准入口。WSL 工作目录为 `~/.cache/spx-runtime/`。运行 `python3 scripts/build.py prepare-runtime --assemble-only` 核验已有组件。已核验 12 组共 242 个输出，生成 `runtime-base/`，含 331 个非目录条目（含 8 个固件链接、2 个字符设备）。Linux 用户空间依赖的 26 个库及解释器均能在目录内解析，BusyBox、IPTSd、iw 和 wpa_supplicant 通过 QEMU 用户态启动检查。
- 已锁定 48 个 Ubuntu ARM64 包。独立目录复建 Radio 和 SM8350 显示组件，消除编译路径造成的差异，11 个显示产物及 Radio 二进制逐字节相同。SystemUI 与 Radio RRO 改用已有高级设置密钥，签名指纹已核验，旧密钥保留。未更改触摸与显示设置的签名。
- **图形安装**。已将 7 个显示接口锁定到 Quest 2 v77，显示服务与 Mesa 共用 libdrm。用 9 个 Mica 原始文件校验替换目标。在临时目录验证 54 个文件、10 条链接、文件模式和三份校验清单。Wi-Fi HAL 静态链接 C++ 运行库。图形与 Wi-Fi 的 75 个直接依赖名称有对应文件或 APEX 引用，尚未验证 Android 链接命名空间与 APEX 内部文件。
- **源码模式**。两个工作目录复建的 17 个 HIDL/OMX 输出逐字节一致。源码 OMX 携带实际输出模式，历史输入仍检查指令。原生 hybrid 直接使用分开的路由器和 Turnip，拒绝混入旧启动组件。
- **启动组装**。从仓库生成 init、USB、HIDL、图形及 Radio 启动配置。组装时检查 ARM64、vermagic 和 modules.dep，替换旧模块树。
- **启动依赖修复**。运行 `prepare-runtime --publish` 写入标准整包输入，重复发布一致，doctor 通过。LTE 在 RMTFS 前按机型准备本机数据，视频按当前内核模块索引加载 Venus 并启动 OMX，救援网络包含 DHCP 脚本。按用户决定保留救援 SSH 固定密码，仅在可信网络使用。
- **修复版整盘与全量 OTA（2026-12-18）**。使用已发布的本地输入，`doctor --inputs` 通过。在全新 WSL 工作目录运行 `python3 scripts/build.py full-image --output "$t/full" --jobs 8 --ota-mode full`，重编内核、相机和传感器，未启用组件复用。保留 stock HSUM、FBE、首次设置和微软 Venus 00079，关闭 KernelSU。
- **当前产物**。见 `out/spx-p0-clean-u8YV9Tmu/` 下的 `SHA256SUMS`、`FULL-IMAGE.json` 和 `SOURCE-STATE.json`。整盘 8 GiB（SHA-256 前缀 `f1feef5c`），压缩版 3,581,470,369 字节（`63a7f649`），全量 OTA 3,354,020,410 字节（`91f9d733`）。沿用开发版本 `v1.0.3-pre2` 与 `9ded46a`，含未提交改动，首版仅作对照。
- **回读结果**。主备 GPT 和 gzip 全流通过。逐一回读 ESP 31 个文件，OTA 更新其中 30 个，保留 `EFI/BOOT/grub.cfg`。两个启动目录与 OTA 的 initramfs 相同，super 有效载荷 3,650,093,056 字节逐字节一致，策略 `stock-hsum-ext4-fbe-v2`。
- **启动依赖验证**。最终 initramfs 含 1,296 个条目、550 个模块，LTE 4 项校验通过。ARM64 BusyBox 离线解析 8 个模块，模拟 DHCP 获取、续租和撤销。114 项回归和 17 项 OTA 测试均通过（重叠 1 项）。见同目录 `verify.log`、`busybox.log`、`tests.log` 和 `ota-tests.log`。
- **验证边界**。出镜像时的 Radio 使用共享输出目录，另在空目录生成 207 个编译单元并重编，结果与镜像内文件一致（`radio.log`）。未从零下载所有外部输入，未实机启动、联网、解码或执行升级。
- **首次标准整盘镜像（2026-12-18）**。已补齐软件 KeyMint 的 `sq2-software-keymint.rc`、三份 VINTF 声明、`android.hardware.hardware_keystore.xml` 权限和 gatekeeper/weaver 空声明覆盖；`cf-payloads` 输出 30 项，12 组合计 241 项、`runtime-base` 330 项。已从微软恢复包 `qcipa8180.inf_arm64_2a97608c0bc6e9f9` 驱动目录取得 `ipa_fws.elf`（SHA-256 `510f1002…`，与旧 pre2 相同），并加入 `private/surface-oem-export`、`surface-prepared` 和 `build-inputs/lte`；`etc/sq2-lte` 的 IPA 固件、模块与 `runtime.sha256` 已随 runtime-base 组装。`doctor --inputs` 为 PASS；首次标准 `full-image` 构建完成，产物在 `out/p0-full-build-final/`：压缩整盘镜像 `disk/surface-pro-x-6.18-hybrid-generic.img.gz`（解压后 8 GiB，3,581,645,871 字节，SHA-256 `d0eecc0b…`，解压内容 SHA-256 `e3e4a269…`，gzip 全流回读一致；未压缩 `.img` 核验后已删除）、`ota/surface-pro-x-6.18-hybrid-ota-full.tar.gz`（3.35 GB，SHA-256 `ef2a599f…`）。GPT 主备校验通过；`hardware_validated=false`，尚未实机启动/验收。

- Venus 固件由 [统一清单](../configs/venus-firmware.json) 管理。当前本地实验输入采用微软恢复包 00079，历史硬件验证基线为 linux-surface 00042。两版均通过六项 HFI 静态证据核对、启动内存布局检查、EFI 与 Linux 启动交接模拟测试。元数据均为 7,020 字节，加载跨度均为 5 MiB，第二个加载段偏移分别为 `0x104000` 和 `0x103000`。
- 已编译 6.18.60-sq2-android1 内核及模块，两套 qebspil ARM64 EFI 和配套 Venus core/dec/enc 模块已通过链接。八种固件、EFI、核心模块组合只有两组同版通过，六组混用全部拒绝。结果保存在本机 `out/venus-evaluation/`。相关回归 89 项，通过 87 项，因缺 runtime 跳过 2 项。尚未实测 00079 的 PAS9 认证、硬件编解码及休眠唤醒。

- Quest 2 图形库继续固定 v77（`51584880050400150`）。与 v2.10.0（`52371960023100150`）分段重建的 vendor 对比，Vulkan、GSL、Adreno utils、GLNext 和 QGL 五个核心库逐字节相同。两版的 grallocutils 与 qdMetaData 哈希不同，动态导出、导入符号名及直接依赖一致。相同编译路径下，Mapper5、Allocator 和缓冲区测试程序的 ARM64 产物分别一致。SM8350 构建仍校验 v77 的 grallocutils 哈希。仅验证分区与操作哈希、静态接口和交叉链接，已接入整包，未验证 OEM 签名或真机运行。

- 接手先在 Linux/WSL 运行 `python3 scripts/doctor.py --verbose`，也可用 `python3 scripts/build.py doctor --json`。两个入口在本机的 JSON 输出一致。见[检查范围和退出码](BUILD.zh-CN.md)与[外部输入目录约定](DEPENDENCIES.zh-CN.md)。
- 自检已识别系统 ARM64 GCC、JDK 21、Android SDK 35 和 NDK r28c。工具链检查及四项 AOSP/Binder 检查通过，CMake、主机 Clang 和 Meson 仍为警告。
- 运行 `python3 scripts/build.py prepare-base --download` 准备公开基础输入。已验证 Mica 16471258 的 6 个分区、5 个框架及属性文件、两项框架 JAR 处理和 ARM64 GRUB 构建。临时 8 GiB 文件的 GPT 和精简 super 读回通过，未写设备。相关回归 108 项通过 107 项，跳过旧私有 DTS 用例（`out/p0-base-regression2.log`）。
- 默认使用内核导出的 Surface Pro X DTB。公开源码编译的 DTB 已离线验证相机、传感器、Type-C 和 GPU 频率处理。SQ1 GPU/GMU 频率与等级和历史发布样本相符。IPA 节点及 CPU 高频档位存在差异，未验收蜂窝网络、性能、休眠或实机启动。
- [prepare-camera](CAMERA-BUILD.zh-CN.md) 已使用两个 v77 片段和平台输出生成 schema 2 相机包。两次独立构建的三个 ELF 和清单哈希一致，相关回归 81 项通过（`out/p0-camera-tests.log`）。模块随内核编译，已在整盘构建中重编，尚未实机验收。
- [prepare-sensors](SENSORS.zh-CN.md) 已离线生成 schema 2 包。使用微软恢复包的 SLPI、型号配置、默认校准及 00079，未使用 pre2。三项模块在 6.18.60-sq2-android1 下重编通过，已核对 30 个安装路径的内容。相关回归 90 项全部通过（`out/p0-sensor-tests.log`）。
- 按需移植上游 `7cc9bb6` 的人脸 RRO 签名改动，保留 stock-user 和本地版本号。传感器首次构建也复用高级设置证书，两个 RRO 的 SHA-256 证书指纹一致（`out/p0-sensor-integration.log`）。未统一其他应用签名，未验证旧设备 OTA。
- [prepare-firmware](DEPENDENCIES.zh-CN.md#prepare-firmware) 已生成 `RESOURCE-MANIFEST.json`。ESP 的 ADSP、CDSP、LTE MPSS、纯 Wi-Fi 型号 MPSS、Venus 00079 和传感器包中的 SLPI 全部来自微软恢复包。两版 MPSS 保留独立路径。ADSP 与纯 Wi-Fi MPSS 不同于旧样本，仅验证来源、ELF 加载范围和配套路径，未实测认证、音频或网络。
- [prepare-efi](DEPENDENCIES.zh-CN.md#prepare-efi) 已从源码两次生成字节一致的 `start.efi`，含 SQ1/SQ2 路由和既有本机 LTE 逻辑。使用真实路由器与模拟 EL2 验证正常、救援路径（`out/p0-router-integration.log`）。回归 134 项全部通过（`out/p0-firmware-tests.log`）。
- 保留 EL2，显式导入同一构建的启动器及参数。微软恢复包 TCB 摘要前缀 `86a8c1d4` 与历史样本 `195997cf` 不同，已从本地归档还原并核对历史配套三件套（`el2launch.efi`、`kernel-options.txt`、`tcblaunch.exe`）放入 `private/el2/`，并通过 `prepare-efi --el2-inputs private/el2 --use-paired-tcb` 完成导入。当前镜像沿用这组配套文件，来源独立性与实机启动仍待验证。
- 2026-12-17 已验证 [prepare-platform](DEPENDENCIES.zh-CN.md#prepare-platform)。Windows 端校验 49 个文件和 2 个固定提交，WSL 离线从 Mica 16471258 的 `system_a` 提取 15 个库，生成 179 个相机 AIDL 对象、HIDL 与 allocator V2 头文件。两次构建的相机 provider、传感器子 HAL 与测试程序、GNSS、人脸服务及 CLI 共 6 个 AArch64 ELF 的 SHA-256 均一致。未使用 pre2 或 Quest 固件，未生成平台签名密钥。构建记录见 `~/.cache/spx-platform/PLATFORM.json` 和 `BOOTSTRAP.json`。

- SQ1/SQ2 共用镜像。保留原厂 HSUM、首次设置和登录流程，默认使用 ext4 FBE v2。旧单用户模式已从工作区构建链移除。
- 前台用户可查看状态和配置自己的应用 Vulkan 驱动。设备级写入要求管理员标志，不能按用户编号判断。触摸校准默认手动。
- [独立恢复文件导入](DEPENDENCIES.zh-CN.md)已校验 138 个条目，两次整理出的 35 个文件哈希一致。传感器 OEM 输入齐备，Wi-Fi MPSS 已通过结构检查。已准备内核源码及 GNU-EFI，已单独编译引导程序。默认使用恢复包 TCB。P0 的配套 TCB 例外见上文。
- 已修复 FBE v2 下离线 OTA 暂存问题：Android `init.rc` 会加密 `/data/ota`，因此离线暂存与 `super-stage` 统一切换至未加密目录 `/data/spx-ota/`（`0700`），并修正跨加密策略目录 `rename(2)` 保留原 inode fscrypt 策略导致冷启动 `ENOKEY` 的问题（跨目录统一复制建新 inode），同时在解锁态清理 `package_cache` 与 vendor `dalvik-cache`。
- 已在隔离 ARM64 QEMU 真实 Android FBE v2 环境中完成 6 阶段 OTA 全流程验证（`out/ota-android-e2e/e2e-results.txt`，64/64 项校验通过）：使用真实 `vold`、`keystore2`/`sq2_keymint`、`gatekeeperd`/`vendor.gatekeeper_nonsecure`、原厂 `SyntheticPasswordManager`、真实静态 ARM64 `spx-ota-tool`/`spx-ota-boot`/`spx-ota-stage` 及真实 ARM64 触控校准校验工具，依次验证 `v1` 建锁、在线与离线拒绝路径（含 `WIPE_DATA=1` 下的 `.img`/`.img.gz`、非管理员、schema 1/未知策略、错配 `super-delta`，载荷零改动）、`v1 -> v2` 全量 OTA、`v2 -> v3` 块级 `super-delta` 增量 OTA、`v3 -> v4` 在线 ESP 增量 OTA 及冷启动 `APPLIED_PENDING_REBOOT -> OK` 转换，以及锁定 FBE v2 上的 `WIPE_DATA=1` 清盘重装。全流程保留双用户（User 0 / User 10）凭据与 PIN 轮换（`5678 -> 9012`）、独立 CE/DE 加密数据、CE 策略 ID、字节级一致且通过校验的触控校准（`.profile`/`.noise`/`.tap`/`.prompted`）与设备本地 ESP / `grub.cfg` 引导配置，原始 `userdata.ext4` 明文扫描零泄露。
- **内核纯净性**。P0 镜像的 `FULL-IMAGE.json` 记录 `userspace_ksu_stripped=true`、`kernel_ksu_absent=true` 和 `ksu_enabled_options=[]`。可用 [kernel_purity_audit.py](../tools/kernel_purity_audit.py) 独立复核。隔离 ARM64 QEMU 内核检查通过 14/14 项，见 `out/kernel-purity-e2e/pure-kernel-e2e.txt`。
- 在隔离 ARM64 QEMU 中完成**原厂用户流程** 3 用户与助手隔离验证（`out/stock-user-e2e/stock-user-results.txt`，30/30 项校验通过）：验证 `User 0` + 管理员 `User 10`（`0x41a`）+ 非管理员 `User 11`（`0x410`）真实 FBE v2 建锁及冷启动逐级隔离解锁；验证 `touch-calibration-boot` 的 OOBE 门控（`device_provisioned=0` / 默认无 `sq2.calibration_autolaunch=1` / 非管理员 `User 11` 均抑制自动拉起，仅管理员完成设置后首次拉起并在 `.prompted` 后不再重弹）与非管理员写拒绝；验证 `spx-advanced-control-boot` / `spx-ota-boot` 下非管理员仅可读写状态与自身 `persist.sq2.vulkan.app.11.*`，全局 Vulkan、CPU 调频器与 OTA 请求被 `admin_only` 拒绝；并用实时 QEMU 属性通过 `tools/stock_user_status.py` 快照解析。
- 已同步整合 **TPM 2.0** 离线核查结论（`out/research/ftpm-audit/`）：两份发布 DTB（`microsoft,surface-pro-x qcom,sc8180x`）未在 6.18.60 `qcom_scm.c` QSEE 白名单中创建平台设备，`CONFIG_TCG_TPM` 与 `CONFIG_QCOM_QSEECOM` 当前均关闭且 `QCOM_TZMEM_MODE_GENERIC=y` 下 SHM Bridge 为空实现。**已决定将 TPM 2.0 实机探测延后至真机基础体验稳定后再推进**，当前继续维持软件 KeyMint 基线与隔离可恢复策略。
- 已移除同盘 Windows 双启动支持（删除 `tools/Install-GooglebookDualBoot.*`、`tests/Test-GooglebookDualBoot.ps1`、`tests/test_dual_boot_windows.py` 及 OTA `ensure_grub_boots_sq2nat` 的 `bootmgfw.efi` 分支），统一采用单系统整盘部署（外置 USB 盘或通过「写入内置硬盘」覆盖内置 NVMe，仅在 ESP 上执行单系统 GRUB 修复）。
- OTA 保留数据要求 schema 2 清单、原厂 HSUM 策略及所有用户的 ext4 FBE v2 策略匹配。系统更新、ADB 和离线阶段仅接受 OTA 清单包，旧版裸镜像 OTA 能力已取消（即使请求清盘也拒绝），USB 全新安装和救援仍可使用整盘镜像。针对早期单用户版本的升级限制与整盘全新安装迁移指引已写入 [更新日志](RELEASE-NOTES.zh-CN.md) / [Release Notes](RELEASE-NOTES.md)（暂不额外实现自动迁移机制）。完整图形 `SystemServer`/`SurfaceFlinger`/SetupWizard UI、SELinux `enforcing` 模式、P4 实机 fTPM 探针（延后）及 SQ1/SQ2 实机整套验收仍待真机完成。

## 本地检索

Codex 父工作区启用 CodeGraph 0.21.0，固定索引本仓库，使用 `--graph-only --profile core`。在其他项目工作时不要使用此索引。独立打开子仓库时若没有该工具，直接用 `rg`。本机配置和索引不随 Git 分发。
