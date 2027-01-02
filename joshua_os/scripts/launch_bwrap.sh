#!/usr/bin/env bash
# Reusable Linux bubblewrap (bwrap) sandbox launcher for a J.O.S.H.U.A. Vessel seat (#209, #212).
# Enforces:
#   - --clearenv with a minimal safe env allowlist (+ explicit AIM_BWRAP_PASS_ENV var names) (JOSH-046)
#   - --new-session controlling-TTY TIOCSTI escape mitigation (JOSH-046)
#   - Read-only mounts on host OS binaries, nested joshua_os/, and .git/hooks
#   - Isolated tmpfs mask on /work/data/backups so host snapshots are never readable in-sandbox (JOSH-045)

set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <seat-dir> [-- <command> [args...]]" >&2
  exit 2
fi

if [ -L "$1" ]; then
  echo "[ERROR] Refusing to mount symlinked seat directory: $1" >&2
  exit 1
fi

SEAT_DIR="$(cd "$1" && pwd -P)"
shift
if [ "${1:-}" = "--" ]; then
  shift
fi

SBOX_HOME="$SEAT_DIR/data/sbox_home"
if [ -L "$SEAT_DIR/data" ] || [ -L "$SBOX_HOME" ]; then
  echo "[ERROR] Refusing symlinked sandbox home inside seat: $SBOX_HOME" >&2
  exit 1
fi
mkdir -p "$SBOX_HOME"

if ! command -v bwrap >/dev/null 2>&1; then
  echo "[ERROR] bubblewrap (bwrap) is not installed on this host." >&2
  exit 1
fi

BWRAP_ARGS=(
  --unshare-pid
  --unshare-uts
  --unshare-ipc
  --new-session
  --die-with-parent
  --clearenv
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
  --setenv PATH "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
  --setenv TERM "${TERM:-xterm-256color}"
  --setenv LANG "${LANG:-C.UTF-8}"
  --chdir /work
)

if [ -n "${LC_ALL:-}" ]; then
  BWRAP_ARGS+=(--setenv LC_ALL "$LC_ALL")
fi

# Optional explicit host env pass-through allowlist (comma- or space-separated var names)
if [ -n "${AIM_BWRAP_PASS_ENV:-}" ]; then
  PASS_LIST="${AIM_BWRAP_PASS_ENV//,/ }"
  for var_name in $PASS_LIST; do
    if [[ "$var_name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && [ -n "${!var_name+x}" ]; then
      BWRAP_ARGS+=(--setenv "$var_name" "${!var_name}")
    fi
  done
fi

if [ -d /lib64 ]; then
  BWRAP_ARGS+=(--ro-bind /lib64 /lib64)
fi

# Enforce read-only mount on nested joshua_os engine code if present inside seat
if [ -d "$SEAT_DIR/joshua_os" ]; then
  BWRAP_ARGS+=(--ro-bind "$SEAT_DIR/joshua_os" /work/joshua_os)
fi

# Protect local-only pre-push git hook from sandbox tampering
if [ -d "$SEAT_DIR/.git/hooks" ]; then
  BWRAP_ARGS+=(--ro-bind "$SEAT_DIR/.git/hooks" /work/.git/hooks)
fi

# Mask any legacy in-seat data/backups folder so host backup archives are unreadable inside bwrap (JOSH-045)
if [ -d "$SEAT_DIR/data/backups" ]; then
  BWRAP_ARGS+=(--tmpfs /work/data/backups)
fi

if [ "$#" -eq 0 ]; then
  exec bwrap "${BWRAP_ARGS[@]}" -- /bin/bash
else
  exec bwrap "${BWRAP_ARGS[@]}" -- "$@"
fi
