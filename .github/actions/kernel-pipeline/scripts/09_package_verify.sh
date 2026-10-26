#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=lib/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

log_group "Validate Kernel Image & Collect Build Stats"

IMG="${COMMON_KERNEL_FOLDER}/out/arch/arm64/boot/Image"

if [ -f "${COMMON_KERNEL_FOLDER}/build.log" ]; then
  WARNINGS_COUNT="$(grep -ciE '\bwarning:' "${COMMON_KERNEL_FOLDER}/build.log" || true)"
  [ -n "$WARNINGS_COUNT" ] || WARNINGS_COUNT="0"
else
  WARNINGS_COUNT="0"
fi

if [ ! -f "$IMG" ]; then
  log_error "Kernel Image not found at: $IMG"
  exit 1
fi

if ! file "$IMG" | grep -qi 'ARM64'; then
  log_error "Image is not ARM64 format"
  file "$IMG"
  exit 1
fi

IMG_SIZE=$(stat -c %s "$IMG")
MIN_SIZE="${MIN_KERNEL_IMAGE_SIZE:-6102400}"
if [ "$IMG_SIZE" -lt "$MIN_SIZE" ]; then
  log_error "Image size too small: $(numfmt --to=iec-i --suffix=B "$IMG_SIZE")"
  exit 1
fi

IMG_SHA256=$(sha256sum "$IMG" | awk '{print $1}')
BUILD_TIME="${BUILD_TIME:-0}"

KERNEL_UNAME=$(strings "$IMG" | grep -E 'Linux version.*#' | tail -n1 || echo "unknown")
echo "Kernel Uname: $KERNEL_UNAME"

export_env "KERNEL_UNAME" "$KERNEL_UNAME"
export_env "WARNINGS_COUNT" "$WARNINGS_COUNT"
export_env "IMG_SHA256" "$IMG_SHA256"

log_success "Validation passed:"
echo "   - Warnings: $WARNINGS_COUNT"
echo "   - Image size: $(numfmt --to=iec-i --suffix=B "$IMG_SIZE")"
echo "   - SHA256: $IMG_SHA256"
echo "   - Build time: ${BUILD_TIME}s"
log_endgroup

log_group "Create AnyKernel3 Flashable ZIP"

cp "$IMG" "${AK3_FOLDER}/Image"
cd "$AK3_FOLDER"

TAG="${ARTIFACT_TAG:-$CFG_MODEL}"
ZIP_NAME="AK3_${TAG}_${CFG_OS_VERSION}_${KERNEL_FULL_VER}.zip"
mkdir -p "$ARTIFACTS_FOLDER"

echo "Creating flashable ZIP: $ZIP_NAME"

if ! zip -r9 "$ZIP_NAME" ./* \
     -x "*.git*" \
     -x "$ZIP_NAME" \
     -x "README.md" 2>&1 | tee "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/zip.log"; then
  log_error "Failed to create ZIP package"
  exit 1
fi

mv "$ZIP_NAME" "${ARTIFACTS_FOLDER}/"

ZIP_SIZE=$(stat -c%s "${ARTIFACTS_FOLDER}/${ZIP_NAME}")
ZIP_SHA256=$(sha256sum "${ARTIFACTS_FOLDER}/${ZIP_NAME}" | awk '{print $1}')

export_env "ZIP_NAME" "$ZIP_NAME"
export_env "ZIP_SHA256" "$ZIP_SHA256"

log_success "Kernel ZIP created successfully:"
echo "   - Name: $ZIP_NAME"
echo "   - Size: $(numfmt --to=iec-i --suffix=B "$ZIP_SIZE")"
echo "   - SHA256: $ZIP_SHA256"
log_endgroup
