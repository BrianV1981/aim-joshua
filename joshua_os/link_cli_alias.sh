#!/usr/bin/env bash
# Shared by install-clean / install-agent / install-core (and retrofit for existing projects).
# Links a host-project shell alias → nested joshua_os CLI + optional ./aim wrapper.
#
# Usage:
#   bash joshua_os/link_cli_alias.sh [PROJECT_ROOT] [CLI_NAME]
# Defaults: PROJECT_ROOT=cwd, CLI_NAME=basename(PROJECT_ROOT)

set -euo pipefail

PROJECT_ROOT="${1:-$(pwd)}"
PROJECT_ROOT="$(cd "$PROJECT_ROOT" && pwd)"
RAW_CLI_NAME="${2:-$(basename "$PROJECT_ROOT")}"

VENV_PY="$PROJECT_ROOT/joshua_os/venv/bin/python3"
CLI_PY="$PROJECT_ROOT/joshua_os/.aim_core/aim_cli.py"

if [[ ! -f "$CLI_PY" ]]; then
  echo "[ERROR] link_cli_alias: aim_cli.py not found at $CLI_PY" >&2
  exit 1
fi
if [[ ! -f "$VENV_PY" ]]; then
  echo "[WARN] link_cli_alias: venv python not found at $VENV_PY (alias still written)"
fi

# Resolve target RC file from active $SHELL first before falling back to ~/.zshrc (#199)
case "$(basename "${SHELL:-}")" in
  zsh)
    RC_FILE="$HOME/.zshrc"
    ;;
  bash)
    RC_FILE="$HOME/.bashrc"
    ;;
  *)
    if [[ -f "$HOME/.zshrc" ]] && [[ ! -f "$HOME/.bashrc" ]]; then
      RC_FILE="$HOME/.zshrc"
    else
      RC_FILE="$HOME/.bashrc"
    fi
    ;;
esac

# Sanitize CLI_NAME and build single-quote-escaped POSIX alias atomically via Python (#199)
CLI_NAME="$(python3 - "$RC_FILE" "$RAW_CLI_NAME" "$PROJECT_ROOT" "$VENV_PY" "$CLI_PY" <<'PY'
import os
import re
import sys
import tempfile

rc_path, raw_name, proj_root, venv_py, cli_py = sys.argv[1:6]
RESERVED = {
    "aim", "test", "cd", "pwd", "ls", "rm", "cp", "mv", "cat", "echo",
    "exit", "exec", "eval", "source", "export", "alias", "unalias",
    "set", "unset", "true", "false", "python", "python3", "pip", "git",
    "gh", "bash", "sh", "zsh", "pwsh", "powershell", "cmd", "sudo",
    "if", "then", "else", "fi", "for", "while", "do", "done", "case", "esac",
}

slug = re.sub(r"[^A-Za-z0-9_-]+", "-", (raw_name or "").strip()).strip("-")
if slug and slug[0].isdigit():
    slug = f"aim-{slug}"
slug = slug[:64]

if not slug or not re.match(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$", slug) or slug.lower() in RESERVED:
    sys.stderr.write(
        f"    [WARN] Skipping shell alias registration for unsafe/reserved name {raw_name!r}; use ./aim instead.\n"
    )
    print("")
    sys.exit(0)

def sh_single_quote(val: str) -> str:
    return "'" + val.replace("'", "'\\''") + "'"

inner_cmd = f"NODE_OPTIONS=--max-old-space-size=8192 {sh_single_quote(venv_py)} {sh_single_quote(cli_py)}"
alias_line = f"alias {slug}={sh_single_quote(inner_cmd)}"
clean_proj = proj_root.replace("\r", " ").replace("\n", " ")

os.makedirs(os.path.dirname(os.path.abspath(rc_path)) or ".", exist_ok=True)
existing = ""
if os.path.isfile(rc_path):
    with open(rc_path, "r", encoding="utf-8", errors="replace") as fh:
        existing = fh.read()

pattern = re.compile(rf"^alias {re.escape(slug)}=.*$", re.MULTILINE)
if pattern.search(existing):
    updated = pattern.sub(lambda _: alias_line, existing)
    msg = f"    [OK] Alias '{slug}' already exists (updated path in {rc_path}).\n"
else:
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    updated = f"{existing}{sep}\n# A.I.M. CLI - {slug} (project: {clean_proj})\n{alias_line}\n"
    msg = f"    [SUCCESS] Alias '{slug}' added to {rc_path}\n"

fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(rc_path)) or ".", prefix=".rc_tmp_")
try:
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(updated)
    os.replace(tmp_path, rc_path)
except Exception:
    if os.path.exists(tmp_path):
        os.unlink(tmp_path)
    raise

sys.stderr.write(msg)
print(slug)
PY
)"

WRAPPER="$PROJECT_ROOT/aim"
if [[ ! -f "$WRAPPER" ]] || grep -q "aim-agy_os" "$WRAPPER" 2>/dev/null; then
  cat > "$WRAPPER" << 'WRAP'
#!/usr/bin/env bash
SOURCE="$0"
while [ -L "$SOURCE" ]; do
    DIR="$(cd -P "$(dirname "$SOURCE")" >/dev/null 2>&1 && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    case "$SOURCE" in
        /*) ;;
        *) SOURCE="$DIR/$SOURCE" ;;
    esac
done
ROOT="$(cd -P "$(dirname "$SOURCE")" >/dev/null 2>&1 && pwd)"
export NODE_OPTIONS="${NODE_OPTIONS:---max-old-space-size=8192}"

# Execute Core Engine (with worktree venv fallback)
VENV_PY="$ROOT/joshua_os/venv/bin/python3"
if [ ! -x "$VENV_PY" ] && [ -x "$ROOT/../../joshua_os/venv/bin/python3" ]; then
    VENV_PY="$ROOT/../../joshua_os/venv/bin/python3"
elif [ ! -x "$VENV_PY" ]; then
    VENV_PY="python3"
fi

"$VENV_PY" "$ROOT/joshua_os/.aim_core/aim_cli.py" "$@"
exit $?
WRAP
  chmod +x "$WRAPPER"
  echo "    [SUCCESS] Local ./aim wrapper written"
fi

# Systemic AGY folder-trust: wrap host `agy` so every spawn pre-registers cwd
TRUST_INSTALL="$PROJECT_ROOT/joshua_os/scripts/install_agy_trust_wrapper.sh"
if [[ -f "$TRUST_INSTALL" ]]; then
  bash "$TRUST_INSTALL" || echo "    [WARN] agy trust wrapper install failed (non-fatal)"
else
  if [[ -f "$PROJECT_ROOT/joshua_os/.aim_core/agy_workspace_trust.py" ]]; then
    mkdir -p "$HOME/.local/share/aim-joshua"
    cp -a "$PROJECT_ROOT/joshua_os/.aim_core/agy_workspace_trust.py" \
      "$HOME/.local/share/aim-joshua/agy_workspace_trust.py" 2>/dev/null || true
  fi
fi

# Always pre-trust this project root (exact path — parent trust does not cascade)
if [[ -f "$PROJECT_ROOT/joshua_os/.aim_core/agy_workspace_trust.py" ]]; then
  PYTHONPATH="$PROJECT_ROOT/joshua_os/.aim_core${PYTHONPATH:+:$PYTHONPATH}" \
    python3 "$PROJECT_ROOT/joshua_os/.aim_core/agy_workspace_trust.py" "$PROJECT_ROOT" \
    >/dev/null 2>&1 || true
  echo "    [OK] Registered AGY trusted workspace: $PROJECT_ROOT"
fi

if [[ -n "$CLI_NAME" ]]; then
  echo "    [ACTION] Load the alias:  source $RC_FILE"
  echo "    [ACTION] Then run:        ${CLI_NAME} doctor"
else
  echo "    [ACTION] Run locally:     ./aim doctor"
fi
