#!/usr/bin/env python3
import os
import sys
import argparse
import json
from pathlib import Path

# Fix python path for local and wheel imports (#193)
current_dir = os.path.dirname(os.path.abspath(__file__))
core_dir = os.path.dirname(os.path.dirname(current_dir))
for _cand in (current_dir, core_dir):
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.insert(0, _cand)

def bake_cartridge(target_dir, output_file, author="Unknown", version="1.0.0", description="No description provided."):
    print(f"\n--- A.I.M. DATAJACK FOUNDRY (Native Parquet ROM) ---")

    try:
        from plugins.datajack.forensic_utils import (
            _resolve_active_embedding_settings,
            chunk_text,
            get_active_embed_model_id,
            get_embedding,
        )
    except ImportError:
        from forensic_utils import (
            _resolve_active_embedding_settings,
            chunk_text,
            get_active_embed_model_id,
            get_embedding,
        )
    import urllib.parse
    import urllib.request

    provider_type, _, provider_endpoint = _resolve_active_embedding_settings()
    if provider_type == "local":
        parsed_ep = urllib.parse.urlparse(provider_endpoint or "http://127.0.0.1:11434/api/embeddings")
        probe_url = f"{parsed_ep.scheme or 'http'}://{parsed_ep.netloc or '127.0.0.1:11434'}/"
        try:
            urllib.request.urlopen(probe_url, timeout=2)
        except Exception:
            print(f"[ERROR] Ollama is not running or unreachable at {probe_url}")
            print("        You must start Ollama before baking a cartridge with local embeddings.")
            print("        Run `ollama serve` in a separate terminal and try again.")
            sys.exit(1)

    if not os.path.isdir(target_dir):
        print(f"[ERROR] Target directory not found: {target_dir}")
        sys.exit(1)

    if output_file.endswith(".engram"):
        output_file = output_file.replace(".engram", ".parquet")
    elif not output_file.endswith(".parquet"):
        output_file += ".parquet"

    output_path = os.path.abspath(output_file)

    import pyarrow as pa
    import pyarrow.parquet as pq
    from datetime import datetime, timezone

    print(f"[*] Ingesting raw materials from: {target_dir}")
    fragments_added = 0
    records = []
    target_abs = os.path.abspath(target_dir)
    active_embed_model = get_active_embed_model_id()

    for root, _, files in sorted(os.walk(target_dir)):
        for file in sorted(files):
            if file.endswith(('.md', '.markdown', '.txt', '.py', '.rs', '.js', '.ts', '.rst')):
                file_path = os.path.join(root, file)
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        text = f.read()
                except Exception:
                    continue

                if not text.strip():
                    continue

                chunks = chunk_text(text)
                rel_path = os.path.relpath(os.path.abspath(file_path), target_abs).replace("\\", "/")
                session_id = f"factory-{rel_path}"
                now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

                for chunk_idx, chunk in enumerate(chunks):
                    vec = get_embedding(chunk)
                    if not vec or len(vec) != 768 or not any(float(v) != 0.0 for v in vec):
                        print(
                            f"[ERROR] Embedding failed for chunk {chunk_idx + 1}/{len(chunks)} in '{rel_path}'. "
                            "Aborting cartridge bake fail-closed so no chunks are silently dropped.",
                            file=sys.stderr,
                        )
                        sys.exit(1)
                    records.append({
                        "fragment_id": fragments_added + 1,
                        "session_id": session_id,
                        "type": "factory_export",
                        "content": chunk,
                        "timestamp": now_iso,
                        "metadata": json.dumps(
                            {
                                "author": author,
                                "version": version,
                                "description": description,
                                "source": rel_path,
                                "chunk": chunk_idx,
                                "total": len(chunks),
                                "embed_model": active_embed_model,
                                "embed_dim": 768,
                            }
                        ),
                        "parent_id": None,
                        "source_db": os.path.basename(output_path),
                        "vector": [float(x) for x in vec],
                    })
                    fragments_added += 1
                        
    if fragments_added == 0:
        print("[ERROR] No valid documentation files found in target directory.")
        sys.exit(1)
        
    print(f"[*] Calculated embeddings for {fragments_added} semantic chunks.")
    print(f"[*] Compiling Native Parquet ROM...")
    try:
        schema = pa.schema([
            pa.field("fragment_id", pa.int64()),
            pa.field("session_id", pa.string()),
            pa.field("type", pa.string()),
            pa.field("content", pa.string()),
            pa.field("timestamp", pa.string()),
            pa.field("metadata", pa.string()),
            pa.field("parent_id", pa.int64()),
            pa.field("source_db", pa.string()),
            pa.field("vector", pa.list_(pa.float32(), 768))
        ])
        
        table = pa.Table.from_pylist(records, schema=schema)
        pq.write_table(table, output_path)
        print(f"[SUCCESS] Native Parquet ROM forged successfully: {output_path}")
    except Exception as e:
        print(f"[ERROR] Failed to compile cartridge: {e}")
        sys.exit(1)

def main():
    parser = argparse.ArgumentParser(description="Bake an isolated atomic .parquet ROM cartridge.")
    parser.add_argument("directory", help="The raw documentation directory to vectorize")
    parser.add_argument("output", help="The name of the resulting .parquet file (e.g. pytest.parquet)")
    parser.add_argument("--author", help="Author of the cartridge", default="Unknown")
    parser.add_argument("--version", help="Version of the cartridge", default="1.0.0")
    parser.add_argument("--description", help="Description of the cartridge", default="No description provided.")
    args = parser.parse_args()
    bake_cartridge(args.directory, args.output, args.author, args.version, args.description)

if __name__ == "__main__":
    main()
