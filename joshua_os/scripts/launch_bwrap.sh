#!/usr/bin/env bash
# Reusable Linux bubblewrap (bwrap) sandbox launcher for a J.O.S.H.U.A. Vessel seat (#209).
# Mounts host OS binaries (and any nested joshua_os engine directory) strictly READ-ONLY
# and grants read-write access strictly to the seat workspace (/work) and /sbox-home.

set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <seat-dir> [-- <command> [args...]]" >&2
  exit 2
fi

SEAT_DIR="$(cd "$1" && pwd)"
shift
if [ "${1:-}" = "--" ]; then
  shift
fi

SBOX_HOME="$SEAT_DIR/data/sbox_home"
mkdir -p "$SBOX_HOME"

if ! command -v bwrap >/dev/null 2>&1; then
  echo "[ERROR] bubblewrap (bwrap) is not installed on this host." >&2
  exit 1
fi

BWRAP_ARGS=(
  --unshare-pid
  --unshare-uts
  --unshare-ipc
  --die-with-parent
  --ro-bind /usr /usr
  --ro-bind /lib /lib
  --ro-bind /bin /bin
  --ro-bind /sbin /sbin
  --ro-bind /etc /etc
  --proc /proc
  --dev /dev
  --tmpfs /tmp
  --bind "$SEAT_DIR" /work
  --bind "$SBOX_HOME" /sbox-home
  --setenv HOME /sbox-home
  --chdir /work
)

if [ -d /lib64 ]; then
  BWRAP_ARGS+=(--ro-bind /lib64 /lib64)
fi

# Enforce read-only mount on nested joshua_os engine code if present inside seat
if [ -d "$SEAT_DIR/joshua_os" ]; then
  BWRAP_ARGS+=(--ro-bind "$SEAT_DIR/joshua_os" /work/joshua_os)
fi

if [ "$#" -eq 0 ]; then
  exec bwrap "${BWRAP_ARGS[@]}" -- /bin/bash
else
  exec bwrap "${BWRAP_ARGS[@]}" -- "$@"
fi
