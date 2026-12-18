#!/bin/sh
# One-click ADB upgrade for Surface Pro X Googlebook OS (Linux / macOS).
# Supports legacy v0.7.0 (39-partition) and newer 5-partition devices.
# Accepts full or incremental manifest OTA archives (.tar.gz).
# Supports keeping user data (default) or clean install (--wipe-data).
set -eu

ADB="${ADB:-adb}"
SERIAL=""
PACKAGE=""
WIPE_DATA=0
NO_REBOOT=0
DRY_RUN=0
ASSUME_YES=0
FORCE_LEGACY_DELTA=0
VERSION_OVERRIDE=""

usage() {
    cat <<'EOF'
Usage:
  sh tools/upgrade-googlebook-via-adb.sh --package <path> [options]

Options:
  -p, --package PATH     OTA archive (.tar.gz) [required]
  -s, --serial SERIAL    Target ADB device serial (when multiple devices connected)
      --adb PATH         Path to adb executable (default: adb)
      --keep-data        Preserve user data, apps, Wi-Fi & touch calibration (default)
      --wipe-data        Clean install: wipe userdata, metadata & misc after updating
      --version VER      Override display version written to pending metadata
      --no-reboot        Stage update & bootstrap ESP without rebooting automatically
      --dry-run          Inspect package and device compatibility only; make no changes
      --force            Allow ESP-only delta archive even if super baseline cannot be verified
  -y, --yes              Skip interactive confirmation prompts (including --wipe-data)
  -h, --help             Show this help

Examples:
  # Preserve data on a compatible stock HSUM / FBE v2 installation:
  sh tools/upgrade-googlebook-via-adb.sh -p surface-pro-x-6.18-hybrid-ota-full.tar.gz

  # Clean install (wipe user data):
  sh tools/upgrade-googlebook-via-adb.sh -p surface-pro-x-6.18-hybrid-ota-full.tar.gz --wipe-data

  # Fast incremental update on devices already on 5-partition layout:
  sh tools/upgrade-googlebook-via-adb.sh -p surface-pro-x-6.18-hybrid-ota-esp.tar.gz
EOF
}

log() {
    printf '[spx-upgrade] %s\n' "$*"
}

die() {
    printf '[spx-upgrade] ERROR: %s\n' "$*" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        -p|--package) [ "$#" -ge 2 ] || die "Missing value for $1"; PACKAGE="$2"; shift 2 ;;
        -s|--serial) [ "$#" -ge 2 ] || die "Missing value for $1"; SERIAL="$2"; shift 2 ;;
        --adb) [ "$#" -ge 2 ] || die "Missing value for $1"; ADB="$2"; shift 2 ;;
        --keep-data) WIPE_DATA=0; shift ;;
        --wipe-data) WIPE_DATA=1; shift ;;
        --version) [ "$#" -ge 2 ] || die "Missing value for $1"; VERSION_OVERRIDE="$2"; shift 2 ;;
        --no-reboot) NO_REBOOT=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        --force) FORCE_LEGACY_DELTA=1; shift ;;
        -y|--yes) ASSUME_YES=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown argument: $1 (use --help)" ;;
    esac
done

[ -n "$PACKAGE" ] || { usage >&2; die "--package is required"; }
[ -f "$PACKAGE" ] || die "Package file not found: $PACKAGE"
command -v "$ADB" >/dev/null 2>&1 || die "adb not found: $ADB"
command -v gzip >/dev/null 2>&1 || die "gzip is required"
command -v tar >/dev/null 2>&1 || die "tar is required"
command -v od >/dev/null 2>&1 || die "od is required"
command -v awk >/dev/null 2>&1 || die "awk is required"

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print tolower($1)}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print tolower($1)}'
    else
        die "sha256sum or shasum is required"
    fi
}

file_size_bytes() {
    if stat -c '%s' "$1" >/dev/null 2>&1; then
        stat -c '%s' "$1"
    else
        stat -f '%z' "$1"
    fi
}

adb_cmd() {
    if [ -n "$SERIAL" ]; then
        "$ADB" -s "$SERIAL" "$@"
    else
        "$ADB" "$@"
    fi
}

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/spx-adb-upgrade.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

# ---- 1. Local Package Inspection ----

detect_header_kind() {
    # Reads the first 1024 bytes to distinguish gzip and tar.
    od -An -tx1 -v -N 1024 | awk '
    {
        for (i = 1; i <= NF; i++) b[n++] = tolower($i)
    }
    END {
        if (n >= 2 && b[0] == "1f" && b[1] == "8b") { print "gzip"; exit }
        if (n >= 263 && b[257] == "75" && b[258] == "73" && b[259] == "74" &&
            b[260] == "61" && b[261] == "72") {
            print "tar"; exit
        }
        print "unknown"
    }'
}

log "Inspecting package: $PACKAGE"
PKG_BYTES="$(file_size_bytes "$PACKAGE")"
OUTER_KIND="$(detect_header_kind < "$PACKAGE")"
[ "$OUTER_KIND" = gzip ] && [ "$(gzip -dc "$PACKAGE" 2>/dev/null | detect_header_kind)" = tar ] ||
    die "Unsupported package format (expected OTA .tar.gz)"

log "Computing package SHA-256 ($PKG_BYTES bytes)..."
PKG_SHA256="$(sha256_file "$PACKAGE")"
log "Package kind: manifest | SHA-256: $PKG_SHA256"

SUPER_INCLUDED=0
SUPER_MODE=""
SUPER_DELTA_TSV=""
SUPER_BYTES=0
REQ_SUPER_SHA=""
PKG_VERSION=""
ESP_MODE=""

mkdir -p "$WORK_DIR/meta"
tar -xzf "$PACKAGE" -C "$WORK_DIR/meta" ota-manifest.kv ota-files.tsv 2>/dev/null || die "Archive is missing ota-manifest.kv or ota-files.tsv"
while IFS='=' read -r _k _v; do
    _v="$(printf '%s' "$_v" | tr -d '\r')"
    case "$_k" in
        SCHEMA) [ "$_v" = "2" ] || [ "$_v" = "1" ] || die "Unsupported OTA manifest schema: $_v" ;;
        VERSION) PKG_VERSION="$_v" ;;
        SUPER_INCLUDED) SUPER_INCLUDED="$_v" ;;
        SUPER_MODE) SUPER_MODE="$_v" ;;
        SUPER_DELTA_TSV) SUPER_DELTA_TSV="$_v" ;;
        SUPER_BYTES) SUPER_BYTES="$_v" ;;
        REQUIRED_SUPER_SHA256) REQ_SUPER_SHA="$_v" ;;
        ESP_MODE) ESP_MODE="$_v" ;;
    esac
done < "$WORK_DIR/meta/ota-manifest.kv"
if [ "$SUPER_MODE" = "delta" ]; then
    SUPER_INCLUDED=1
fi
if [ "$WIPE_DATA" = 0 ]; then
    awk '/^SCHEMA=/{s++; if ($0!="SCHEMA=2") bad=1}
         /^DATA_POLICY=/{p++; if ($0!="DATA_POLICY=stock-hsum-ext4-fbe-v2") bad=1}
         END {exit (s!=1 || p!=1 || bad)}' "$WORK_DIR/meta/ota-manifest.kv" ||
        die "incompatible_data_policy: unsupported OTA target"
fi
log "Manifest parsed: version=${PKG_VERSION:-unknown} super_included=$SUPER_INCLUDED super_mode=${SUPER_MODE:-auto} esp_mode=${ESP_MODE:-unknown}"

if [ -n "$VERSION_OVERRIDE" ]; then
    PKG_VERSION="$VERSION_OVERRIDE"
fi

# ---- 2. ADB Connection & Root Verification ----

log "Checking ADB device connection..."
if [ -z "$SERIAL" ]; then
    DEVS="$(adb_cmd devices | awk 'NR>1 && $2=="device"{print $1}')"
    DEV_CNT="$(printf '%s\n' "$DEVS" | awk 'NF{c++} END{print c+0}')"
    [ "$DEV_CNT" -ge 1 ] || die "No authorized ADB device found. Connect Surface Pro X lower USB-C port and enable USB debugging."
    [ "$DEV_CNT" -le 1 ] || die "Multiple ADB devices connected; pass --serial <SERIAL>."
    SERIAL="$(printf '%s\n' "$DEVS" | awk 'NF{print; exit}')"
fi
log "Target ADB device: $SERIAL"

ROOT_MODE=""
UID_DIRECT="$(adb_cmd shell 'id -u' 2>/dev/null | tr -d '\r\n' || true)"
if [ "$UID_DIRECT" = "0" ]; then
    ROOT_MODE="direct"
else
    adb_cmd root >/dev/null 2>&1 || true
    sleep 1
    adb_cmd wait-for-device >/dev/null 2>&1 || true
    UID_AFTER="$(adb_cmd shell 'id -u' 2>/dev/null | tr -d '\r\n' || true)"
    if [ "$UID_AFTER" = "0" ]; then
        ROOT_MODE="direct"
    else
        UID_SU="$(adb_cmd shell "su -c 'id -u'" 2>/dev/null | tr -d '\r\n' || true)"
        if [ "$UID_SU" = "0" ]; then
            ROOT_MODE="su"
        else
            die "Root ADB access required. Grant root permission to Shell in KernelSU Next Manager (or run adb root) and retry."
        fi
    fi
fi
log "Root mode: $ROOT_MODE"

run_root() {
    if [ "$ROOT_MODE" = "direct" ]; then
        adb_cmd shell "$1"
    else
        adb_cmd shell "su -c '$1'"
    fi
}

# ---- 3. Device-side Helper Script ----

cat > "$WORK_DIR/spx-adb-helper.sh" <<'DEVICE_EOF'
#!/system/bin/sh
set -eu

CMD="$1"
shift

# Use the installed initramfs helper, never a binary supplied by the upload.
check_keep_data() {
    for _info in /etc/spx-ota-info /proc/[0-9]*/root/etc/spx-ota-info; do
        [ -r "$_info" ] || continue
        _root="${_info%/etc/spx-ota-info}"
        if [ -n "$_root" ]; then
            _proc="${_root%/root}"
            [ "$(awk '/^Uid:/{print $2}' "$_proc/status" 2>/dev/null)" = 0 ] || continue
            [ "$(readlink "$_proc/exe" 2>/dev/null)" = /bin/busybox ] || continue
        fi
        [ -x "$_root/bin/spx-ota-tool" ] || continue
        if [ "$#" = 0 ]; then
            "$_root/bin/spx-ota-tool" check-source "$_info" /data
        else
            "$_root/bin/spx-ota-tool" check-data "$_info" "$1" /data
        fi
        return $?
    done
    echo "ERR:incompatible_data_policy" >&2
    return 1
}

is_preserved_esp() {
    case "$1" in
        EFI/BOOT/grub.cfg|SPX-USERDATA-GROWN.txt|SPX-BOOT-SOURCE.txt|SPX-OTA-*|EFI/SPX/LTE/*) return 0 ;;
        *) return 1 ;;
    esac
}

get_blk_bytes() {
    _gb_d="$1"
    if [ -b "$_gb_d" ]; then
        if command -v blockdev >/dev/null 2>&1; then
            _gb_b="$(blockdev --getsize64 "$_gb_d" 2>/dev/null || true)"
            case "$_gb_b" in ''|*[!0-9]*) ;; *) [ "$_gb_b" != "0" ] && { printf '%s\n' "$_gb_b"; return 0; } ;; esac
        fi
        _gb_r="$(readlink -f "$_gb_d" 2>/dev/null || printf '%s' "$_gb_d")"
        _gb_n="${_gb_r##*/}"
        if [ -r "/sys/class/block/$_gb_n/size" ]; then
            _gb_s="$(cat "/sys/class/block/$_gb_n/size")"
            awk -v s="$_gb_s" 'BEGIN { printf "%.0f\n", s * 512 }'
            return 0
        fi
    fi
    echo 0
}

sha256_dev() {
    sha256sum "$1" | awk '{print tolower($1)}'
}

mount_esp() {
    _me_mp="/data/local/tmp/spx-adb-esp"
    mkdir -p "$_me_mp"
    umount "$_me_mp" 2>/dev/null || true
    mount -t vfat -o sync /dev/block/by-name/SQ2PROBE "$_me_mp"
    printf '%s\n' "$_me_mp"
}

umount_esp() {
    _ue_mp="/data/local/tmp/spx-adb-esp"
    sync 2>/dev/null || true
    umount "$_ue_mp" 2>/dev/null || true
    rmdir "$_ue_mp" 2>/dev/null || true
}

backup_sq2nat_if_space() {
    _bk_esp="$1"
    [ -d "$_bk_esp/EFI/SQ2Nat" ] || return 0
    _bk_free_kb="$(df -k "$_bk_esp" | awk 'NR==2{print $4+0}')"
    # Require >= 650 MiB free on ESP before creating backup copy (leaves >= 350 MiB for atomic initramfs .spxtmp)
    if [ "$_bk_free_kb" -ge 665600 ]; then
        rm -rf "$_bk_esp/EFI/SQ2Bak" 2>/dev/null || true
        cp -r "$_bk_esp/EFI/SQ2Nat" "$_bk_esp/EFI/SQ2Bak" 2>/dev/null || rm -rf "$_bk_esp/EFI/SQ2Bak" 2>/dev/null || true
        sync 2>/dev/null || true
    fi
}

verify_initramfs_has_ota() {
    _vi_initrd="$1"
    [ -f "$_vi_initrd" ] || { echo "ERR:missing_new_initramfs" >&2; return 1; }
    if ! gzip -dc "$_vi_initrd" 2>/dev/null | tr '\0' '\n' | grep -Fq 'bin/spx-ota-stage'; then
        echo "ERR:new_initramfs_missing_spx_ota_stage" >&2
        return 1
    fi
    if ! gzip -dc "$_vi_initrd" 2>/dev/null | tr '\0' '\n' | grep -Fq 'bin/spx-ota-tool'; then
        echo "ERR:new_initramfs_missing_spx_ota_tool" >&2
        return 1
    fi
    return 0
}

copy_esp_atomic() {
    _ca_src="$1"
    _ca_esp="$2"
    _ca_rel="$3"
    _ca_exp_sha="${4:-}"
    if is_preserved_esp "$_ca_rel"; then
        return 0
    fi
    _ca_dst="$_ca_esp/$_ca_rel"
    mkdir -p "${_ca_dst%/*}"
    _ca_tmp="$_ca_dst.spxtmp"
    rm -f "$_ca_tmp" 2>/dev/null || true
    cp "$_ca_src" "$_ca_tmp"
    sync 2>/dev/null || true
    if [ -n "$_ca_exp_sha" ]; then
        _ca_got="$(sha256_dev "$_ca_tmp")"
        [ "$_ca_got" = "$_ca_exp_sha" ] || { rm -f "$_ca_tmp"; echo "ERR:esp_verify_mismatch:$_ca_rel" >&2; return 1; }
    fi
    mv -f "$_ca_tmp" "$_ca_dst"
    sync 2>/dev/null || true
}

write_standard_grub_cfg() {
    _wg_dst="$1"
    _wg_src="${2:-}"
    if [ -n "$_wg_src" ] && [ -f "$_wg_src" ]; then
        cp "$_wg_src" "$_wg_dst.spxtmp" && mv -f "$_wg_dst.spxtmp" "$_wg_dst"
    else
        cat > "$_wg_dst.spxtmp" <<'GRUBEOF'
set timeout=5
set default=spx-googlebook

menuentry 'Surface Pro X Linux 6.18 - Googlebook OS' --id spx-googlebook {
 chainloader /EFI/SQ2Nat/start.efi
}
menuentry 'Surface Pro X Linux 6.18 - rescue (SSH / Wi-Fi / USB)' --id spx-rescue {
 chainloader /EFI/SQ2Res/start.efi
}
menuentry 'Power off' { halt }
GRUBEOF
        mv -f "$_wg_dst.spxtmp" "$_wg_dst"
    fi
    sync 2>/dev/null || true
}

ensure_grub_boots_sq2nat() {
    _eg_esp="$1"
    _eg_src_cfg="${2:-}"
    _eg_cfg="$_eg_esp/EFI/BOOT/grub.cfg"
    _eg_env="$_eg_esp/EFI/BOOT/grubenv"

    # Clear stale one-shot grubenv (e.g. trial next_entry) so reboot enters SQ2Nat.
    if [ -f "$_eg_env" ]; then
        cp "$_eg_env" "$_eg_env.ota-bak" 2>/dev/null || true
        rm -f "$_eg_env" 2>/dev/null || true
    fi

    mkdir -p "$_eg_esp/EFI/BOOT" 2>/dev/null || true

    if [ ! -f "$_eg_cfg" ]; then
        write_standard_grub_cfg "$_eg_cfg" "$_eg_src_cfg"
        echo "GRUB_ACTION=installed_missing"
        return 0
    fi

    # Preserve grub.cfg only if it already defaults to SQ2Nat (spx-googlebook, spx-single-user, spx-stock-user, or 0).
    if grep -q '/EFI/SQ2Nat/start\.efi' "$_eg_cfg" 2>/dev/null && \
       tr -d '\r' < "$_eg_cfg" | grep -qE '^[[:space:]]*set[[:space:]]+default=(spx-googlebook|"spx-googlebook"|'\''spx-googlebook'\''|spx-single-user|"spx-single-user"|'\''spx-single-user'\''|spx-stock-user|"spx-stock-user"|'\''spx-stock-user'\''|0)[[:space:]]*$'; then
        echo "GRUB_ACTION=preserved_sq2nat"
        return 0
    fi

    # Legacy/trial grub.cfg (e.g. SQ2N19 / SQ2KSU / SQ2AU10): back up and install standard SQ2Nat menu.
    cp "$_eg_cfg" "$_eg_cfg.ota-bak" 2>/dev/null || true
    write_standard_grub_cfg "$_eg_cfg" "$_eg_src_cfg"
    echo "GRUB_ACTION=replaced_legacy_grub"
}

move_file_safe() {
    # Only rename within the same directory; rename() out of an fscrypt dir
    # preserves the source inode's encryption key on the moved file.
    if [ "${1%/*}" = "${2%/*}" ]; then
        mv -f "$1" "$2" && return 0
    fi
    rm -f "$2.tmp" 2>/dev/null || true
    cp "$1" "$2.tmp" || { rm -f "$2.tmp" 2>/dev/null || true; return 1; }
    sync 2>/dev/null || true
    mv -f "$2.tmp" "$2" || { rm -f "$2.tmp" 2>/dev/null || true; return 1; }
    rm -f "$1" 2>/dev/null || true
    return 0
}

refresh_unlocked_package_caches() {
    if [ -d /data/system/package_cache ] && [ ! -L /data/system/package_cache ]; then
        find /data/system/package_cache -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
    fi
    for _ru_dc in /data/dalvik-cache /data/misc/apexdata/com.android.art/dalvik-cache; do
        [ -d "$_ru_dc" ] && [ ! -L "$_ru_dc" ] || continue
        for _ru_isa in "$_ru_dc"/*; do
            [ -d "$_ru_isa" ] && [ ! -L "$_ru_isa" ] || continue
            for _ru_f in "$_ru_isa"/vendor@app@* "$_ru_isa"/vendor@overlay@*; do
                [ -e "$_ru_f" ] || [ -L "$_ru_f" ] || continue
                rm -rf "$_ru_f" 2>/dev/null || true
            done
        done
    done
    sync 2>/dev/null || true
}

case "$CMD" in
    probe)
        [ -b /dev/block/by-name/super ] || { echo "ERR:missing_super_block" >&2; exit 1; }
        [ -b /dev/block/by-name/SQ2PROBE ] || { echo "ERR:missing_sq2probe_block" >&2; exit 1; }
        _super_sz="$(get_blk_bytes /dev/block/by-name/super)"
        _esp_sz="$(get_blk_bytes /dev/block/by-name/SQ2PROBE)"
        _data_free_bytes="$(df -k /data | awk 'NR==2{printf "%.0f\n", $4 * 1024}')"
        _has_ota_info=0
        _cur_super_sha=""
        if [ -r /etc/spx-ota-info ]; then
            _has_ota_info=1
            _cur_super_sha="$(awk -F= '$1=="SPX_OTA_SUPER_SHA256"{print $2; exit}' /etc/spx-ota-info 2>/dev/null || true)"
        elif [ -r /data/user_de/0/org.surface.advancedcontrol/files/ota-state ]; then
            _has_ota_info=1
            _cur_super_sha="$(awk -F= '$1=="current_super_sha256"{print $2; exit}' /data/user_de/0/org.surface.advancedcontrol/files/ota-state 2>/dev/null || true)"
        else
            for _p in /proc/[0-9]*/root/etc/spx-ota-info; do
                if [ -r "$_p" ]; then
                    _has_ota_info=1
                    _cur_super_sha="$(awk -F= '$1=="SPX_OTA_SUPER_SHA256"{print $2; exit}' "$_p" 2>/dev/null || true)"
                    break
                fi
            done
        fi
        if check_keep_data 2>/dev/null; then echo DATA_COMPATIBLE=1; else echo DATA_COMPATIBLE=0; fi
        _krel="$(uname -r 2>/dev/null || true)"
        printf 'SUPER_BYTES=%s\n' "$_super_sz"
        printf 'ESP_BYTES=%s\n' "$_esp_sz"
        printf 'DATA_FREE_BYTES=%s\n' "$_data_free_bytes"
        printf 'HAS_OTA_INFO=%s\n' "$_has_ota_info"
        printf 'CURRENT_SUPER_SHA256=%s\n' "$_cur_super_sha"
        printf 'KERNEL=%s\n' "$_krel"
        ;;

    check-staged-pkg)
        _exp_sha="$1"
        _exp_sz="$2"
        if [ -f /data/spx-ota/pending.pkg ]; then
            _cur_sz="$(stat -c '%s' /data/spx-ota/pending.pkg 2>/dev/null || echo 0)"
            if [ "$_cur_sz" = "$_exp_sz" ]; then
                _got="$(sha256_dev /data/spx-ota/pending.pkg)"
                if [ "$_got" = "$_exp_sha" ]; then
                    echo "HIT=$_got"
                    exit 0
                fi
            fi
        fi
        echo "MISS"
        ;;

    stage-pkg)
        _exp_sha="$1"
        mkdir -p /data/spx-ota
        chmod 700 /data/spx-ota
        [ -f /data/local/tmp/spx-ota-upload.pkg ] || { echo "ERR:upload_missing" >&2; exit 1; }
        move_file_safe /data/local/tmp/spx-ota-upload.pkg /data/spx-ota/pending.pkg || { echo "ERR:stage_move_failed" >&2; exit 1; }
        chmod 600 /data/spx-ota/pending.pkg
        _got="$(sha256_dev /data/spx-ota/pending.pkg)"
        [ "$_got" = "$_exp_sha" ] || { rm -f /data/spx-ota/pending.pkg; echo "ERR:pkg_sha_mismatch:$_got" >&2; exit 1; }
        echo "OK_STAGED=$_got"
        ;;

    apply-manifest)
        _exp_sha="$1"
        _apply_super="$2"
        _wipe_data="$3"
        _version="$4"
        _stage="/data/spx-ota/adb-stage"
        rm -rf "$_stage"
        mkdir -p "$_stage/meta" "$_stage/esp"
        tar -xzf /data/spx-ota/pending.pkg -C "$_stage/meta" ota-manifest.kv ota-files.tsv
        case "$_wipe_data" in
            0) check_keep_data "$_stage/meta/ota-manifest.kv" || exit 1 ;;
            1) ;;
            *) exit 1 ;;
        esac
        tar -xzf /data/spx-ota/pending.pkg -C "$_stage/esp" payload/esp

        while IFS='	' read -r _act _dst _blob _sha _sz; do
            [ -n "$_act" ] || continue
            if [ "$_act" = "PUT" ]; then
                _got="$(sha256_dev "$_stage/esp/$_blob")"
                [ "$_got" = "$_sha" ] || { rm -rf "$_stage"; echo "ERR:blob_sha_mismatch:$_dst" >&2; exit 1; }
            fi
        done < "$_stage/meta/ota-files.tsv"

        if [ "$_apply_super" = "1" ] || [ "$_wipe_data" = "1" ]; then
            _initrd_blob="$(awk -F '\t' '$1=="PUT" && $2=="EFI/SQ2Nat/initramfs.cpio.gz"{print $3; exit}' "$_stage/meta/ota-files.tsv")"
            if [ -n "$_initrd_blob" ]; then
                verify_initramfs_has_ota "$_stage/esp/$_initrd_blob" || { rm -rf "$_stage"; exit 1; }
            fi
        fi

        _m_super_mode="$(awk -F= '$1=="SUPER_MODE"{print $2; exit}' "$_stage/meta/ota-manifest.kv" | tr -d '\r')"
        _m_delta_tsv="$(awk -F= '$1=="SUPER_DELTA_TSV"{print $2; exit}' "$_stage/meta/ota-manifest.kv" | tr -d '\r')"
        if [ "$_m_super_mode" = "delta" ]; then
            [ -n "$_initrd_blob" ] || { rm -rf "$_stage"; echo "ERR:delta_missing_initramfs" >&2; exit 1; }
            if ! gzip -dc "$_stage/esp/$_initrd_blob" 2>/dev/null | tr '\0' '\n' | grep -Fq 'SPXDLT01'; then
                rm -rf "$_stage"
                echo "ERR:new_initramfs_missing_super_delta" >&2
                exit 1
            fi
            tar -xzf /data/spx-ota/pending.pkg -C "$_stage/meta" "$_m_delta_tsv" || { rm -rf "$_stage"; echo "ERR:delta_tsv_extract_failed" >&2; exit 1; }
            _delta_tool=""
            mkdir -p "$_stage/tool"
            if ( cd "$_stage/tool" && gzip -dc "$_stage/esp/$_initrd_blob" 2>/dev/null | cpio -id bin/spx-ota-tool 2>/dev/null ) && [ -x "$_stage/tool/bin/spx-ota-tool" ]; then
                _delta_tool="$_stage/tool/bin/spx-ota-tool"
            elif [ -x /bin/spx-ota-tool ] && /bin/spx-ota-tool capabilities 2>/dev/null | grep -qx 'slice-sha256'; then
                _delta_tool="/bin/spx-ota-tool"
            fi
            if [ -n "$_delta_tool" ]; then
                _dev_super_sz="$(get_blk_bytes /dev/block/by-name/super)"
                while IFS='	' read -r _sn _do _db _sb _ss _ds _da _sc; do
                    [ -n "$_sn" ] || continue
                    _cand_ok=0
                    for _co in $(printf '%s\n' "$_sc" | tr ',' ' '); do
                        case "$_co" in ''|*[!0-9]*) continue ;; esac
                        _fits="$(awk -v o="$_co" -v l="$_sb" -v m="$_dev_super_sz" 'BEGIN { print (o + l <= m) ? 1 : 0 }')"
                        [ "$_fits" = "1" ] || continue
                        _gsha="$("$_delta_tool" slice-sha256 /dev/block/by-name/super "$_co" "$_sb" 2>/dev/null || true)"
                        if [ "$_gsha" = "$_ss" ]; then
                            _cand_ok=1
                            break
                        fi
                    done
                    if [ "$_cand_ok" != "1" ]; then
                        rm -rf "$_stage"
                        echo "ERR:super_delta_source_mismatch:$_sn" >&2
                        exit 1
                    fi
                done < "$_stage/meta/$_m_delta_tsv"
            fi
        fi

        _esp="$(mount_esp)"
        trap 'umount_esp; rm -rf "$_stage"' EXIT
        backup_sq2nat_if_space "$_esp"

        while IFS='	' read -r _act _dst _blob _sha _sz; do
            [ -n "$_act" ] || continue
            case "$_act" in
                PUT) copy_esp_atomic "$_stage/esp/$_blob" "$_esp" "$_dst" "$_sha" ;;
                DEL)
                    if ! is_preserved_esp "$_dst"; then
                        rm -f "$_esp/$_dst" 2>/dev/null || true
                    fi
                    ;;
            esac
        done < "$_stage/meta/ota-files.tsv"

        ensure_grub_boots_sq2nat "$_esp" "$_stage/esp/payload/esp/EFI/BOOT/grub.cfg"
        if [ "$_wipe_data" = "0" ]; then
            refresh_unlocked_package_caches
        fi

        if [ "$_apply_super" = "1" ] || [ "$_wipe_data" = "1" ]; then
            _ptmp="$_esp/SPX-OTA-PENDING.tmp"
            {
                printf 'PACKAGE_REL=spx-ota/pending.pkg\n'
                printf 'PACKAGE_SHA256=%s\n' "$_exp_sha"
                printf 'PACKAGE_KIND=manifest\n'
                printf 'APPLY_SUPER=%s\n' "$_apply_super"
                printf 'WIPE_DATA=%s\n' "$_wipe_data"
                printf 'VERSION=%s\n' "$_version"
            } > "$_ptmp"
            sync 2>/dev/null || true
            mv -f "$_ptmp" "$_esp/SPX-OTA-PENDING"
            sync 2>/dev/null || true
            echo "OK_OFFLINE_STAGED"
        else
            rm -f /data/spx-ota/pending.pkg /data/ota/pending.pkg 2>/dev/null || true
            _rtmp="$_esp/SPX-OTA-RESULT.txt.tmp"
            {
                printf 'STATUS=APPLIED_PENDING_REBOOT\n'
                printf 'VERSION=%s\n' "$_version"
                printf 'PACKAGE_KIND=manifest\n'
                printf 'APPLY_SUPER=0\n'
                printf 'WIPE_DATA=0\n'
                printf 'ERROR=\n'
            } > "$_rtmp"
            sync 2>/dev/null || true
            mv -f "$_rtmp" "$_esp/SPX-OTA-RESULT.txt"
            sync 2>/dev/null || true
            echo "OK_ONLINE_APPLIED"
        fi
        ;;

    reboot)
        sync 2>/dev/null || true
        rm -f /data/local/tmp/spx-adb-helper.sh 2>/dev/null || true
        svc power reboot >/dev/null 2>&1 || setprop sys.powerctl reboot >/dev/null 2>&1 || reboot
        ;;

    *)
        echo "ERR:unknown_cmd:$CMD" >&2
        exit 2
        ;;
esac
DEVICE_EOF

adb_cmd push "$WORK_DIR/spx-adb-helper.sh" /data/local/tmp/spx-adb-helper.sh >/dev/null
run_root "chmod 755 /data/local/tmp/spx-adb-helper.sh"

# ---- 4. Probe Device Compatibility ----

PROBE_OUT="$(run_root "sh /data/local/tmp/spx-adb-helper.sh probe" | tr -d '\r')" || die "Device probe failed"
DEV_SUPER_BYTES="$(printf '%s\n' "$PROBE_OUT" | awk -F= '$1=="SUPER_BYTES"{print $2; exit}')"
DEV_ESP_BYTES="$(printf '%s\n' "$PROBE_OUT" | awk -F= '$1=="ESP_BYTES"{print $2; exit}')"
DEV_DATA_FREE="$(printf '%s\n' "$PROBE_OUT" | awk -F= '$1=="DATA_FREE_BYTES"{print $2; exit}')"
DEV_HAS_OTA_INFO="$(printf '%s\n' "$PROBE_OUT" | awk -F= '$1=="HAS_OTA_INFO"{print $2; exit}')"
DEV_SUPER_SHA="$(printf '%s\n' "$PROBE_OUT" | awk -F= '$1=="CURRENT_SUPER_SHA256"{print $2; exit}')"
DEV_KERNEL="$(printf '%s\n' "$PROBE_OUT" | awk -F= '$1=="KERNEL"{print $2; exit}')"

log "Device: kernel=$DEV_KERNEL super=${DEV_SUPER_BYTES}B esp=${DEV_ESP_BYTES}B data_free=${DEV_DATA_FREE}B has_ota_info=$DEV_HAS_OTA_INFO"

if [ "$SUPER_INCLUDED" = "1" ] && [ "$(awk -v s="$SUPER_BYTES" 'BEGIN { print (s > 0) ? 1 : 0 }')" = "1" ]; then
    SUPER_FITS="$(awk -v d="$DEV_SUPER_BYTES" -v s="$SUPER_BYTES" 'BEGIN { print (d >= s) ? 1 : 0 }')"
    if [ "$SUPER_FITS" != "1" ]; then
        die "Device super partition ($DEV_SUPER_BYTES B) is smaller than package super ($SUPER_BYTES B)"
    fi
fi

if [ "$SUPER_INCLUDED" = "0" ] && [ "$FORCE_LEGACY_DELTA" != "1" ]; then
    if [ "$DEV_HAS_OTA_INFO" != "1" ]; then
        die "Device appears to be on a legacy build (e.g. v0.7.0 without OTA info / 5-partition super). Keep-data upgrades require a verified stock FBE v2 installation. An ESP-only archive cannot migrate legacy data."
    fi
    if [ -n "$REQ_SUPER_SHA" ] && [ -n "$DEV_SUPER_SHA" ] && [ "$REQ_SUPER_SHA" != "$DEV_SUPER_SHA" ]; then
        die "Delta package requires super SHA-256 $REQ_SUPER_SHA, but device has $DEV_SUPER_SHA. Use a compatible full OTA archive instead."
    fi
fi

if [ "$WIPE_DATA" = 0 ]; then
    printf '%s\n' "$PROBE_OUT" | grep -qx 'DATA_COMPATIBLE=1' || die "incompatible_data_policy: cannot verify installed FBE v2 data"
fi
if [ "$SUPER_MODE" = "delta" ]; then
    NEED_BYTES=$(( PKG_BYTES * 2 + SUPER_BYTES + 268435456 ))
else
    NEED_BYTES=$(( PKG_BYTES + 268435456 ))
fi
[ "$DEV_DATA_FREE" -ge "$NEED_BYTES" ] || die "Insufficient free space on /data (need $NEED_BYTES bytes, available $DEV_DATA_FREE bytes)"

# ---- 5. Confirmation ----

log "Upgrade plan:"
log "  Package     : $PACKAGE (manifest)"
log "  Version     : ${PKG_VERSION:-unknown}"
log "  Super update: $([ "$SUPER_INCLUDED" = "1" ] && echo "YES (offline in initramfs)" || echo "NO (unchanged)")"
log "  User data   : $([ "$WIPE_DATA" = "1" ] && echo "WIPE ALL DATA (CLEAN INSTALL)" || echo "KEEP USER DATA & TOUCH CALIBRATION")"
log "  Reboot      : $([ "$NO_REBOOT" = "1" ] && echo "NO (--no-reboot)" || echo "AUTOMATIC")"

if [ "$DRY_RUN" = "1" ]; then
    log "Dry run complete; no changes made."
    exit 0
fi

if [ "$ASSUME_YES" != "1" ]; then
    if [ "$WIPE_DATA" = "1" ]; then
        printf '\nWARNING: --wipe-data will ERASE all user apps, accounts, Wi-Fi, files, and touch calibration!\n'
        printf 'Type WIPE to confirm clean install: '
        read -r _ans
        [ "$_ans" = "WIPE" ] || die "Aborted by user."
    else
        printf 'Proceed with upgrade? [y/N]: '
        read -r _ans
        case "$_ans" in y|Y|yes|YES) ;; *) die "Aborted by user." ;; esac
    fi
fi

# ---- 6. Push Package & Verify SHA-256 on Device ----

STAGED_HIT="$(run_root "sh /data/local/tmp/spx-adb-helper.sh check-staged-pkg $PKG_SHA256 $PKG_BYTES" 2>/dev/null | tr -d '\r' || true)"
if [ "$STAGED_HIT" = "HIT=$PKG_SHA256" ]; then
    log "Reusing already-staged verified package on device (/data/spx-ota/pending.pkg)."
else
    log "Pushing package to device (/data/local/tmp/spx-ota-upload.pkg)..."
    adb_cmd push "$PACKAGE" /data/local/tmp/spx-ota-upload.pkg
    log "Verifying package SHA-256 on device..."
    STAGE_OUT="$(run_root "sh /data/local/tmp/spx-adb-helper.sh stage-pkg $PKG_SHA256")" || die "Failed to verify staged package on device"
    log "$STAGE_OUT"
fi

# ---- 7. Apply ESP Bootstrap & Arm Offline OTA ----

log "Applying manifest ESP update and scheduling offline stage if needed..."
APPLY_OUT="$(run_root "sh /data/local/tmp/spx-adb-helper.sh apply-manifest $PKG_SHA256 $SUPER_INCLUDED $WIPE_DATA $PKG_VERSION")" || die "Failed to apply manifest update"
log "$APPLY_OUT"

# ---- 8. Reboot ----

if [ "$NO_REBOOT" = "1" ]; then
    log "Update staged successfully (--no-reboot). Reboot the device manually to complete installation."
    exit 0
fi

log "Triggering device reboot..."
run_root "sh /data/local/tmp/spx-adb-helper.sh reboot" || true
if [ "$SUPER_INCLUDED" = "1" ] || [ "$WIPE_DATA" = "1" ]; then
    log "DONE! Keep power connected: the device will automatically install the offline update and reboot into the new system."
else
    log "DONE! Device is rebooting into the updated system."
fi
