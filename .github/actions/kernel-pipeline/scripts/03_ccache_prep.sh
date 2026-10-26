#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=lib/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

log_group "Check and Prepare ccache"

echo "Current ccache configuration:"
ccache -p

if [ -n "${CCACHE_DIR:-}" ] && [ -d "$CCACHE_DIR" ] && find "$CCACHE_DIR" -maxdepth 2 -type f -print -quit 2>/dev/null | grep -q .; then
  log_success "Restored cache found"
  echo ""
  echo "Pre-build cache statistics:"
  ccache -s | head -n 20
else
  echo "[WARN] No existing cache - building from scratch"
  echo "Cache will be populated for future builds"
fi

ccache -z

CONFIGS_C="${COMMON_KERNEL_FOLDER}/kernel/configs.c"
if [ -f "$CONFIGS_C" ]; then
  sed -i '1i // ccache:disable' "$CONFIGS_C"

  if head -n 1 "$CONFIGS_C" | grep -q "// ccache:disable"; then
    log_success "ccache is disabled for kernel/configs.c"
  else
    log_error "Failed to inject // ccache:disable into kernel/configs.c"
    exit 1
  fi
fi

log_endgroup
