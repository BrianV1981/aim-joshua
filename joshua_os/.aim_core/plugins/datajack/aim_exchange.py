#!/usr/bin/env python3
"""Mount ('import') and unmount ('unplug') local Parquet ROM cartridges."""
import glob
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_CORE_DIR = os.path.dirname(os.path.dirname(_HERE))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)

from config_utils import OS_ROOT

AIM_ROOT = OS_ROOT
REQUIRED_CARTRIDGE_COLUMNS = ("fragment_id", "session_id", "type", "content", "vector")
TARGET_VECTOR_DIM = 768


def _notify_cartridge_cache_invalidation(target_path: str | None = None) -> None:
    try:
        from lance_backend import invalidate_cartridge_cache

        invalidate_cartridge_cache(target_path)
    except Exception:
        pass


def validate_cartridge_parquet(cartridge_path: str) -> tuple[bool, str]:
    """Validate that `cartridge_path` is a readable Parquet file with a 768-dim float `vector` schema (#196)."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        return False, f"PyArrow is required to validate Parquet cartridges: {exc}"

    try:
        schema = pq.read_schema(cartridge_path)
    except Exception as exc:
        return False, f"Unreadable or corrupt Parquet file: {exc}"

    names = set(schema.names)
    missing = [col for col in REQUIRED_CARTRIDGE_COLUMNS if col not in names]
    if missing:
        return False, f"Missing required cartridge column(s): {', '.join(missing)}"

    vec_field = schema.field("vector")
    vtype = vec_field.type
    if pa.types.is_fixed_size_list(vtype):
        if vtype.list_size != TARGET_VECTOR_DIM:
            return (
                False,
                f"Incompatible 'vector' dimension: expected {TARGET_VECTOR_DIM}, got {vtype.list_size}",
            )
        if not pa.types.is_floating(vtype.value_type):
            return False, f"Column 'vector' must contain floats, got {vtype.value_type}"
    elif pa.types.is_list(vtype) or pa.types.is_large_list(vtype):
        if not pa.types.is_floating(vtype.value_type):
            return False, f"Column 'vector' must contain floats, got {vtype.value_type}"
        try:
            vec_col = pq.read_table(cartridge_path, columns=["vector"])["vector"].to_pylist()
        except Exception as exc:
            return False, f"Failed reading 'vector' column: {exc}"
        for idx, row_vec in enumerate(vec_col):
            if row_vec is None or len(row_vec) != TARGET_VECTOR_DIM:
                got = 0 if row_vec is None else len(row_vec)
                return (
                    False,
                    f"Row {idx} has incompatible 'vector' length: expected {TARGET_VECTOR_DIM}, got {got}",
                )
    else:
        return False, f"Column 'vector' must be a 768-float list, got {vtype}"

    return True, "ok"


def import_cartridge(cartridge_path: str) -> None:
    print("--- A.I.M. DATAJACK: IMPORT (Native ROM) ---")
    print(f"[INFO] Mounting Parquet Cartridge: {os.path.basename(cartridge_path)}")

    if not os.path.exists(cartridge_path):
        print(f"[ERROR] Cartridge not found: {cartridge_path}", file=sys.stderr)
        sys.exit(1)

    if not cartridge_path.endswith(".parquet") and not cartridge_path.endswith(".engram"):
        print("[ERROR] Invalid Cartridge: Must be a .parquet file.", file=sys.stderr)
        sys.exit(1)

    valid, reason = validate_cartridge_parquet(cartridge_path)
    if not valid:
        print(f"[ERROR] Invalid Cartridge Schema: {reason}", file=sys.stderr)
        sys.exit(1)

    cartridges_dir = os.path.join(AIM_ROOT, "archive", "cartridges")
    os.makedirs(cartridges_dir, exist_ok=True)

    target_name = os.path.basename(cartridge_path)
    if target_name.endswith(".engram"):
        target_name = target_name[:-7] + ".parquet"
    target_path = os.path.join(cartridges_dir, target_name)

    fd, tmp_path = tempfile.mkstemp(dir=cartridges_dir, prefix=".cart_", suffix=".tmp")
    os.close(fd)
    try:
        shutil.copy2(cartridge_path, tmp_path)
        os.replace(tmp_path, target_path)
        _notify_cartridge_cache_invalidation(target_path)
        print(f"[SUCCESS] Native ROM Cartridge mounted successfully at {target_path}.")
    except Exception as e:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        print(f"[ERROR] Failed to mount cartridge: {e}", file=sys.stderr)
        sys.exit(1)


def unplug_cartridge(keyword: str, *, allow_prefix: bool = False) -> None:
    print("--- A.I.M. DATAJACK: UNPLUG (Unmount ROM) ---")
    clean_kw = os.path.basename((keyword or "").strip())
    if not clean_kw:
        print("[ERROR] Cartridge keyword or filename required.", file=sys.stderr)
        sys.exit(1)
    if clean_kw.endswith(".engram"):
        clean_kw = clean_kw[:-7] + ".parquet"

    cartridges_dir = os.path.join(AIM_ROOT, "archive", "cartridges")
    if not os.path.isdir(cartridges_dir):
        print(f"[ERROR] No mounted cartridges found in {cartridges_dir}.", file=sys.stderr)
        sys.exit(1)

    all_paths = sorted(glob.glob(os.path.join(cartridges_dir, "*.parquet")))
    exact_matches = []
    prefix_matches = []
    for path in all_paths:
        base = os.path.basename(path)
        stem = base[:-8] if base.endswith(".parquet") else base
        if clean_kw in (base, stem):
            exact_matches.append(path)
        elif base.startswith(clean_kw):
            prefix_matches.append(path)

    if exact_matches:
        targets = exact_matches
    elif prefix_matches:
        if not allow_prefix:
            matched_names = ", ".join(os.path.basename(p) for p in prefix_matches)
            print(
                f"[ERROR] Refusing non-exact prefix unplug for '{clean_kw}' (matched: {matched_names}). "
                "Specify the exact cartridge name, or pass --prefix to confirm prefix removal.",
                file=sys.stderr,
            )
            sys.exit(1)
        targets = prefix_matches
    else:
        print(f"[ERROR] No mounted cartridge matching '{clean_kw}' in {cartridges_dir}.", file=sys.stderr)
        sys.exit(1)

    for path in targets:
        os.remove(path)
        _notify_cartridge_cache_invalidation(path)
        print(f"[SUCCESS] Unplugged cartridge: {os.path.basename(path)}")


def list_cartridges() -> None:
    cartridges_dir = os.path.join(AIM_ROOT, "archive", "cartridges")
    files = sorted(glob.glob(os.path.join(cartridges_dir, "*.parquet"))) if os.path.isdir(cartridges_dir) else []
    print("--- A.I.M. DATAJACK: MOUNTED CARTRIDGES ---")
    if not files:
        print("  (none)")
        return
    for path in files:
        size_kb = os.path.getsize(path) / 1024.0
        print(f"  - {os.path.basename(path)} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: aim_exchange.py {import <file.parquet> | unplug <keyword> | list}", file=sys.stderr)
        sys.exit(1)

    sub = sys.argv[1]
    if sub == "import":
        if len(sys.argv) < 3:
            print("Usage: aim_exchange.py import <file.parquet>", file=sys.stderr)
            sys.exit(1)
        import_cartridge(sys.argv[2])
    elif sub == "unplug":
        raw_rest = sys.argv[2:]
        allow_pfx = "--prefix" in raw_rest
        kw_args = [a for a in raw_rest if a != "--prefix"]
        if not kw_args:
            print("Usage: aim_exchange.py unplug [--prefix] <keyword>", file=sys.stderr)
            sys.exit(1)
        unplug_cartridge(kw_args[0], allow_prefix=allow_pfx)
    elif sub == "list":
        list_cartridges()
    else:
        print(f"Unknown subcommand '{sub}'. Expected: import, unplug, or list.", file=sys.stderr)
        sys.exit(1)
