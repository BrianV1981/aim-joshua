# Code-Retrieval Benchmark: `aim search` vs `grep` vs Serena (`#169`)

Fixed 50-query code-retrieval benchmark over the J.O.S.H.U.A. Python codebase (`joshua_os/**/*.py`), measuring file-level **Recall@1**, **Recall@5**, **Recall@10**, **MRR@10**, and query latency across four retrieval strategies.

## Quickstart

```bash
# Run all 4 systems (Hybrid 768-dim, Lexical BM25, grep, Serena AST symbol graph)
make bench-code

# Run offline (skips 768-dim embedding pass; runs Lexical BM25, grep, and Serena AST)
make bench-offline
```

---

## Corpus & Methodology

- **Target Corpus:** All `55` tracked Python modules under `joshua_os/` (`600` chunks via `forensic_utils.chunk_text()`). Markdown manuals, `CHANGELOG.md`, `memory-wiki/`, and `tests/` are excluded from the indexed corpus so prose changelogs cannot leak file names into code-retrieval scores.
- **Query Suite (`queries.json`):** `50` fixed queries split evenly across `5` categories (`10` queries each):
  1. `conceptual` (`Q01`–`Q10`): Natural-language architectural queries containing **zero** exact function or class identifiers.
  2. `security_failure_modes` (`Q11`–`Q20`): Security guardrails, redaction, checksums, and lock-recovery queries.
  3. `exact_symbol` (`Q21`–`Q30`): Exact class and function symbol lookups (e.g., `EntityIntersectionReranker`, `validate_loopback_host`).
  4. `workflow_mechanics` (`Q31`–`Q40`): Operational CLI, GitOps worktree, hook, and MCP registration queries.
  5. `edge_cases` (`Q41`–`Q50`): Subtle cross-platform and protocol implementation details (`LK_NBLCK`, PEP 562 `__getattr__`, RFC 8089 SQLite URIs, `>64KB` pipe draining).
- **Systems Compared (`top_k = 10` unique files):**
  - **`aim search` (Hybrid):** 768-dim `local:nomic-embed-text` vectors + Tantivy BM25 + `EntityIntersectionReranker` RRF + `expand_sandwich_context()`.
  - **`aim search` (Lexical-Only):** Zero-network Tantivy BM25 + `EntityIntersectionReranker` + `expand_sandwich_context()` (`--lexical-only`).
  - **`grep` Baseline:** Case-insensitive tokenized keyword + exact-substring ranker (`grep -i` / `git grep` coverage & term-frequency scoring).
  - **`Serena` AST Symbol & Reference Graph:** Deterministic Python `ast` symbol indexer extracting `ClassDef`, `FunctionDef`, `AsyncFunctionDef`, module/symbol docstrings, constants, imports, and call/attribute references (`find_symbol` + `find_referencing_symbols` semantics, splitting `snake_case` and `CamelCase` sub-tokens without scanning non-docstring implementation bodies).

---

## Overall Results (`results/code_retrieval_results.json`)

| Retrieval System | Recall@1 | Recall@5 | Recall@10 | MRR@10 | Hits@10 | Median Query Latency |
|---|---:|---:|---:|---:|---:|---:|
| **`aim search` (Lexical Tantivy BM25)** | **80.0%** | **98.0%** | **100.0%** | **0.8833** | `50 / 50` | 21.43 ms |
| **`aim search` (Hybrid 768-dim + BM25)** | 76.0% | **98.0%** | **100.0%** | 0.8600 | `50 / 50` | 64.74 ms (`~38ms` Ollama embed) |
| **`grep` (Keyword / Substring Ranker)** | 64.0% | 96.0% | 98.0% | 0.7735 | `49 / 50` | 5.78 ms |
| **`Serena` (AST Symbol & Reference Graph)** | 52.0% | 84.0% | 92.0% | 0.6377 | `46 / 50` | **0.07 ms** |

### Per-Category `MRR@10` (`Recall@10` in parentheses)

| Query Category (`10` queries each) | `aim search` (Hybrid) | `aim search` (Lexical) | `grep` Baseline | `Serena` AST Symbol |
|---|---:|---:|---:|---:|
| **Conceptual (`Q01`–`Q10`)** | **0.8833** (`100%`) | 0.8500 (`100%`) | 0.8143 (`100%`) | 0.4893 (`80%`) |
| **Security & Failure Modes (`Q11`–`Q20`)** | 0.9500 (`100%`) | **1.0000** (`100%`) | 0.8333 (`100%`) | 0.6700 (`90%`) |
| **Exact Symbol (`Q21`–`Q30`)** | 0.8167 (`100%`) | 0.7750 (`100%`) | 0.6667 (`100%`) | **0.9500** (`100%`) |
| **Workflow Mechanics (`Q31`–`Q40`)** | 0.9000 (`100%`) | **1.0000** (`100%`) | 0.7833 (`100%`) | 0.6550 (`100%`) |
| **Edge Cases (`Q41`–`Q50`)** | 0.7500 (`100%`) | **0.7917** (`100%`) | 0.7700 (`90%`) | 0.4244 (`90%`) |

---

## Trade-Offs & Failure Cases

1. **Where Serena AST Symbol Search Wins (`Exact Symbol` MRR `0.9500` vs `aim search` `0.8167` & `grep` `0.6667`):**
   - When an agent already knows the exact symbol name (e.g., `Q25 sanitize_fts5_query` or `Q27 load_models_config_for_db`), AST/LSP definition resolution distinguishes the *defining* module (`blackbox_vault.py`, `config_utils.py`) from *caller* modules (`retriever.py`, `cli_memory.py`). Both `aim search` and `grep` retrieve the defining file within top-3 (`100%` Recall@5), occasionally ranking a dense caller file #1 when the caller mentions the identifier repeatedly across multiple lines.
2. **Where Serena Misses (`4` misses at `top_k = 10`: `Q06`, `Q09`, `Q11`, `Q42`):**
   - Natural-language queries describing *runtime mechanics* rather than symbol names (e.g., `Q42` *"drain full stdin payload larger than 64KB before forwarding hook input"*, implemented inside `aim_router.py:main()` via inline `65536` byte reads, or `Q06` *"compile markdown and source code directory into a portable 768-dimensional Parquet cartridge"* in `aim_bake.py`) lack matching function identifiers, dropping `Serena` Recall@10 to `80%–90%` and Conceptual MRR to `0.4893` while `aim search` Hybrid scores `0.8833` MRR (`100%` Recall@10).
3. **Where `grep` Misses (`Q50` `session_naming.py`):**
   - `Q50` (*"generate deterministic human-readable session title and slug from extracted conversation turns"*) shares generic vocabulary (`session`, `title`, `conversation`, `extracted`) with larger orchestrator modules (`aim_cli.py`, `blackbox_vault.py`, `extract_signal.py`), pushing compact 90-line `session_naming.py` outside `grep`'s top-10 (`98%` Recall@10), whereas Tantivy BM25 length normalization + vector similarity rank it in top-5.
4. **Important Operational Nuance (`aim index` vs `aim bake`):**
   - By default, `./aim index` indexes architectural Markdown (`AGENTS.md`, `memory-wiki/`, `joshua_os_docs/`) rather than raw `.py` source trees so repository memory remains high-signal and compact. To enable full source-code retrieval via `aim search` / `search_lancedb` on a large codebase, compile source folders into a mounted Parquet cartridge (`./aim bake ./src code.parquet && ./aim jack-in code.parquet`) and pair `search_lancedb` (for conceptual/architectural discovery) with exact symbol/grep tools once the target module is identified.
