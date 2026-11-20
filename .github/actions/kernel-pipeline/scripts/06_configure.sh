#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=lib/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

log_group "Configure Kernel Defconfig & Module Blocklist"

DEFCONFIG_FILE="${COMMON_KERNEL_FOLDER}/arch/arm64/configs/gki_defconfig"

log_info "Appending base defconfig fragments..."
append_defconfig_fragment "tmpfs.conf" "$DEFCONFIG_FILE"
append_defconfig_fragment "storage_fs.conf" "$DEFCONFIG_FILE"
append_defconfig_fragment "net_qdisc.conf" "$DEFCONFIG_FILE"
append_defconfig_fragment "base_build.conf" "$DEFCONFIG_FILE"

if [ "${CFG_NTSYNC:-false}" = "true" ]; then
  append_defconfig_fragment "ntsync.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_BBR:-false}" = "true" ]; then
  append_defconfig_fragment "bbr.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_BBR3:-false}" = "true" ]; then
  append_defconfig_fragment "bbr3.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_TTL:-false}" = "true" ]; then
  append_defconfig_fragment "ttl.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_IP_SET:-false}" = "true" ]; then
  if [[ "${KERNEL_VER}" != "6.12" ]] && [[ "${CFG_PLATFORM}" != mt* ]]; then
    echo "CONFIG_BPF_STREAM_PARSER=y" >> "$DEFCONFIG_FILE"
  fi
  append_defconfig_fragment "ip_set.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_CONTAINERS:-false}" = "true" ]; then
  append_defconfig_fragment "containers.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_USB_GADGET:-false}" = "true" ]; then
  append_defconfig_fragment "usb_gadget.conf" "$DEFCONFIG_FILE"
fi

if [ "${CFG_RUST_BUILD:-false}" = "true" ]; then
  append_defconfig_fragment "rust.conf" "$DEFCONFIG_FILE"
fi

cd "$COMMON_KERNEL_FOLDER"

BLOCKLIST_VAL="\"${CFG_MODULE_BLOCKLIST:-}\""
log_info "Configuring built-in module blocklist: ${BLOCKLIST_VAL}"
echo "CONFIG_MODULE_BLOCKLIST=${BLOCKLIST_VAL}" >> "$DEFCONFIG_FILE"

BLOCKLIST_DIR="${KERNEL_PATCHES_FOLDER}/patches/base/module_blocklist"
if [ -f "${BLOCKLIST_DIR}/${KERNEL_VER}/0001-module-blocklist.patch" ]; then
  patch -p1 < "${BLOCKLIST_DIR}/${KERNEL_VER}/0001-module-blocklist.patch"
else
  patch -p1 < "${BLOCKLIST_DIR}/common/0001-module-blocklist.patch"
fi

log_success "Kernel configuration & module blocklist completed"
log_endgroup
