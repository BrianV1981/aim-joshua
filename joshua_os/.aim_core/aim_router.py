#!/usr/bin/env python3
import json
import os
import subprocess
import sys
from pathlib import Path


def find_aim_root(start_dir=None):
    """
    Discover the active workspace's `joshua_os` directory across POSIX and Windows.
    Terminates safely at filesystem/drive roots (`p.parent == p`).
    """
    start = Path(start_dir or os.getcwd()).resolve()
    for candidate in (start, *start.parents):
        nested = candidate / "joshua_os"
        if (nested / ".aim_core" / "aim_cli.py").is_file() or (nested / "setup.sh").is_file():
            return str(nested)
        if (candidate / ".aim_core" / "aim_cli.py").is_file() or (candidate / "setup.sh").is_file():
            return str(candidate)
    return None


def _resolve_python(aim_root: str) -> str:
    candidates = (
        [
            os.path.join(aim_root, "venv", "Scripts", "python.exe"),
            os.path.join(aim_root, "venv", "bin", "python3"),
            os.path.join(aim_root, "venv", "bin", "python"),
        ]
        if os.name == "nt"
        else [
            os.path.join(aim_root, "venv", "bin", "python3"),
            os.path.join(aim_root, "venv", "bin", "python"),
            os.path.join(aim_root, "venv", "Scripts", "python.exe"),
        ]
    )
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return sys.executable


def _read_stdin_bounded(
    *,
    first_byte_timeout: float = 0.25,
    chunk_timeout: float = 1.0,
    max_bytes: int = 16 * 1024 * 1024,
) -> str:
    """
    Drain piped hook stdin completely (including >64 KB payloads exceeding one OS pipe buffer)
    without hanging indefinitely if a caller leaves an empty pipe open (#198).
    """
    if sys.stdin is None or sys.stdin.closed:
        return ""
    try:
        if sys.stdin.isatty():
            return ""
    except Exception:
        pass

    if os.name != "nt":
        try:
            import select

            fd = sys.stdin.fileno()
            if not select.select([fd], [], [], first_byte_timeout)[0]:
                return ""

            chunks: list[bytes] = []
            total = 0
            while total < max_bytes:
                data = os.read(fd, min(65536, max_bytes - total))
                if not data:
                    break
                chunks.append(data)
                total += len(data)
                if not select.select([fd], [], [], chunk_timeout)[0]:
                    break
            return b"".join(chunks).decode("utf-8", errors="replace")
        except Exception:
            try:
                return sys.stdin.read() or ""
            except Exception:
                return ""

    # Windows: drain binary buffer on a daemon thread so large pipes drain fully while idle open pipes time out
    import threading

    buf_holder: list[bytes] = []

    def _win_reader():
        try:
            raw_stream = getattr(sys.stdin, "buffer", None)
            if raw_stream is not None:
                buf_holder.append(raw_stream.read(max_bytes) or b"")
            else:
                buf_holder.append((sys.stdin.read(max_bytes) or "").encode("utf-8", errors="replace"))
        except Exception:
            pass

    t = threading.Thread(target=_win_reader, daemon=True)
    t.start()
    t.join(timeout=max(2.0, chunk_timeout * 2.0))
    if not buf_holder:
        return ""
    return buf_holder[0].decode("utf-8", errors="replace")


def main():
    if len(sys.argv) < 2:
        print("{}")
        sys.exit(0)

    hook_script_name = sys.argv[1]
    aim_root = find_aim_root()
    if not aim_root:
        print("{}")
        sys.exit(0)

    script_path = os.path.join(aim_root, "hooks", hook_script_name)
    if not os.path.exists(script_path):
        print("{}")
        sys.exit(0)

    venv_python = _resolve_python(aim_root)
    input_data = _read_stdin_bounded()
    cmd = [venv_python, script_path]
    try:
        hook_timeout = float(os.environ.get("AIM_HOOK_TIMEOUT", "5"))
    except ValueError:
        hook_timeout = 5.0

    try:
        process = subprocess.run(
            cmd,
            input=input_data,
            text=True,
            capture_output=True,
            timeout=hook_timeout,
        )
        if process.stderr:
            sys.stderr.write(f"\n[A.I.M. HOOK DIAGNOSTIC] {hook_script_name} stderr:\n{process.stderr}\n")

        if process.returncode != 0:
            sys.stderr.write(
                f"[A.I.M. HOOK DIAGNOSTIC] {hook_script_name} failed with exit code {process.returncode}.\n"
            )
            print("{}")
            return

        if process.stdout:
            try:
                json.loads(process.stdout)
                print(process.stdout, end="")
            except json.JSONDecodeError:
                sys.stderr.write(
                    f"[A.I.M. HOOK DIAGNOSTIC] {hook_script_name} returned invalid JSON. Masking output.\n"
                )
                print("{}")
        else:
            print("{}")
    except subprocess.TimeoutExpired:
        sys.stderr.write(
            f"\n[A.I.M. HOOK DIAGNOSTIC] {hook_script_name} timed out after {hook_timeout}s. Returning empty response.\n"
        )
        print("{}")
    except Exception as e:
        sys.stderr.write(f"\n[A.I.M. HOOK DIAGNOSTIC] Core Router Exception executing {hook_script_name}: {e}\n")
        print("{}")


if __name__ == "__main__":
    main()
