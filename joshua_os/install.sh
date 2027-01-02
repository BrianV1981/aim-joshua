#!/bin/bash
# A.I.M. Clean OS Installer (Default)
# curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install.sh | bash

set -euo pipefail
echo "--- J.O.S.H.U.A. CLEAN INSTALLER ---"

CURRENT_DIR=$(pwd)
if [ "$CURRENT_DIR" = "$HOME" ] || [ "$CURRENT_DIR" = "/" ]; then
    echo "[ERROR] Refusing to install directly in $CURRENT_DIR." >&2
    echo "Please create and cd into a dedicated project directory first:" >&2
    echo "  mkdir -p ~/my-project && cd ~/my-project" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 (3.10+) is required on PATH." >&2
    exit 1
fi

TEMP_CLONE=""
cleanup() {
    local rc=$?
    if [ -n "$TEMP_CLONE" ] && [ -d "$TEMP_CLONE" ]; then
        rm -rf "$TEMP_CLONE"
    fi
    exit "$rc"
}
trap cleanup EXIT

if [ -n "${AIM_INSTALL_SOURCE:-}" ] && [ -f "$AIM_INSTALL_SOURCE/joshua_os/.aim_core/bootstrap_install.py" ]; then
    SOURCE_ROOT="$AIM_INSTALL_SOURCE"
else
    TEMP_CLONE="$CURRENT_DIR/.aim_temp_clone"
    rm -rf "$TEMP_CLONE"
    INSTALL_REF="${AIM_INSTALL_REF:-}"
    if [ -z "$INSTALL_REF" ]; then
        INSTALL_REF=$(python3 -c 'import json,urllib.request;req=urllib.request.Request("https://api.github.com/repos/BrianV1981/aim-joshua/releases/latest",headers={"User-Agent":"aim-joshua-installer"});print(json.loads(urllib.request.urlopen(req,timeout=5).read().decode()).get("tag_name",""))' 2>/dev/null || true)
    fi
    if [ -n "$INSTALL_REF" ]; then
        echo "[*] Step 1: Cloning J.O.S.H.U.A. Operating System ($INSTALL_REF)..."
        git clone --depth 1 --branch "$INSTALL_REF" https://github.com/BrianV1981/aim-joshua.git "$TEMP_CLONE"
    elif [ "${AIM_ALLOW_MAIN:-0}" = "1" ]; then
        echo "[WARN] Release tag lookup failed; cloning unpinned main (AIM_ALLOW_MAIN=1)..." >&2
        git clone --depth 1 https://github.com/BrianV1981/aim-joshua.git "$TEMP_CLONE"
    else
        echo "[ERROR] Could not resolve latest J.O.S.H.U.A. release tag. Set AIM_INSTALL_REF=<tag> or AIM_ALLOW_MAIN=1." >&2
        exit 1
    fi
    SOURCE_ROOT="$TEMP_CLONE"
fi

EXTRA_ARGS=()
[ "${AIM_SKIP_DEPS:-0}" = "1" ] && EXTRA_ARGS+=("--skip-deps")
[ -n "${AIM_HOME_OVERRIDE:-}" ] && EXTRA_ARGS+=("--home" "$AIM_HOME_OVERRIDE")
[ "${AIM_SKIP_SHELL_RC:-0}" = "1" ] && EXTRA_ARGS+=("--skip-shell-rc")

if [ "$#" -gt 0 ]; then
    python3 "$SOURCE_ROOT/joshua_os/.aim_core/bootstrap_install.py" \
        --source "$SOURCE_ROOT" --target "$CURRENT_DIR" "${EXTRA_ARGS[@]}" "$@"
elif [ -t 1 ] && [ "${AIM_HEADLESS:-0}" != "1" ] && [ -z "${CI:-}" ] && [ -z "${AIM_INSTALL_MODE:-}" ] && [ -r /dev/tty ]; then
    python3 "$SOURCE_ROOT/joshua_os/.aim_core/bootstrap_install.py" \
        --wizard --source "$SOURCE_ROOT" --target "$CURRENT_DIR" "${EXTRA_ARGS[@]}" < /dev/tty
else
    python3 "$SOURCE_ROOT/joshua_os/.aim_core/bootstrap_install.py" \
        --mode clean --source "$SOURCE_ROOT" --target "$CURRENT_DIR" "${EXTRA_ARGS[@]}"
fi
