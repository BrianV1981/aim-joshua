# LoCoMo Long-Term Conversational Memory Benchmark (`#168`)

Reproducible harness and empirical measurements evaluating J.O.S.H.U.A.'s LanceDB + Tantivy BM25 + Sandwich retrieval engine on the public ACL 2024 **LoCoMo** benchmark ([`snap-research/locomo`](https://github.com/snap-research/locomo), Maharana et al., 2024).

## Quickstart

```bash
# Full 10-conversation, 1,986-question benchmark (Hybrid 768-dim + Lexical BM25 comparison)
make bench-locomo

# Zero-network Tantivy BM25 lexical-only evaluation (no embedding server required)
./joshua_os/venv/bin/python3 benchmarks/locomo/fetch_dataset.py
./joshua_os/venv/bin/python3 benchmarks/locomo/run_benchmark.py --lexical-only

# Single-conversation fast smoke run (Conversation 0)
./joshua_os/venv/bin/python3 benchmarks/locomo/run_benchmark.py --sample 0 --lexical-only
```

`fetch_dataset.py` downloads upstream `data/locomo10.json` (`SHA-256: 79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4`) into gitignored `benchmarks/locomo/.cache/locomo10.json` so external benchmark blobs never bloat repository clones.

---

## Methodology & Anti-Leakage Controls

1. **Per-Conversation Isolation:** Each of the 10 multi-session conversations (`5,882` dialogue turns total) is indexed into its own isolated LanceDB directory (`<temp_work>/<sample_id>/memory_lance`) using `VectorBackend.upsert_fragments()`.
2. **Deterministic Write Path (Zero LLM Memory Rewriting):** Sessions are formatted purely in Python as timestamp- and `dia_id`-anchored transcripts (`[<session_date_time>] [<dia_id>] <speaker>: <text>`, max `6,000` chars per sub-chunk, `299` fragments across all 10 conversations). No LLM summarizes, mutates, or filters turns during ingestion, and benchmark questions are never injected into stored prompts.
3. **Bounded Top-K (`top_k = 10`):** Retrieval runs strictly through `retriever.perform_search_internal(question, top_k=10)` (never top-50 whole-conversation stuffing). Both **Any-Evidence Recall@K** (at least one ground-truth `evidence` turn ID retrieved in top-K) and **Full-Evidence Recall@K** (every ground-truth `evidence` turn ID retrieved in top-K) are reported alongside **MRR@10** and query latency (`5` questions out of `1,986` in upstream `locomo10.json` carry empty/non-existent `evidence` labels and are counted under `skipped_missing_valid_evidence`, leaving `1,981` evaluated questions).

---

## 1. Information Retrieval (IR) Results — Current Engine (`results/locomo_ir_results.json`)

Measured across all **10 conversations (`1,981` evidence-labeled questions, `299` fragments)** with `local:nomic-embed-text` (768-dim) and Tantivy BM25 (`top_k = 10`, full 10-conversation ingestion time `25.45s`):

| Engine Mode | Recall@1 | Recall@5 | Recall@10 (Any) | Full-Evidence@10 | MRR@10 | Median Latency | p95 Latency |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Lexical (`Tantivy BM25 + Sandwich`)** | **72.79%** | **93.13%** | **96.92%** (`1,920/1,981`) | **90.46%** (`1,792/1,981`) | **0.8159** | **12.35 ms** | **13.29 ms** |
| **Hybrid (`768-dim Nomic + BM25 + RRF + Sandwich`)** | 53.36% | 86.02% | 94.85% (`1,879/1,981`) | 87.88% (`1,741/1,981`) | 0.6744 | 37.83 ms | 48.62 ms |

### Per-Category Breakdown (`Recall@10` / `MRR@10`)

| LoCoMo Category | Questions | Lexical BM25 `Recall@10` | Lexical BM25 `MRR@10` | Hybrid RRF `Recall@10` | Hybrid RRF `MRR@10` |
|---|---:|---:|---:|---:|---:|
| **Single-Hop (`cat 4`)** | 841 | **98.81%** | **0.8738** | 95.24% | 0.6787 |
| **Adversarial (`cat 5`)** | 446 | **98.88%** | **0.8684** | 95.52% | 0.6987 |
| **Temporal (`cat 2`)** | 320 | **95.63%** | **0.7884** | 93.75% | 0.6649 |
| **Multi-Hop (`cat 1`)** | 282 | 95.04% (`58.87%` full) | 0.6887 | **97.16%** (`57.80%` full) | 0.6869 |
| **Open-Domain / Inference (`cat 3`)** | 92 | 80.43% | **0.5180** | **84.78%** | 0.5127 |

### Key Architectural Takeaways & Failure Analysis
- **Why Lexical BM25 leads on Single-Hop & Temporal (`96.92%` vs `94.85%` Recall@10) while Hybrid leads on Multi-Hop & Open-Domain (`97.16%` / `84.78%`):** Within each LoCoMo conversation, all ~30 sessions feature the *same two speakers* discussing recurring life themes, compressing dense cosine distances across sessions. Tantivy BM25 + `EntityIntersectionReranker` isolates specific entities and event nouns at `12.35 ms` median latency — directly validating why `./aim recall-hook` (`#185`) defaults to lexical-first `<50ms` retrieval — while 768-dim dense embeddings lift Recall@10 on Multi-Hop (`97.16%`) and Open-Domain inference (`84.78%`) where question phrasing diverges lexically from transcript wording.
- **Remaining Misses (`~3.1%` Any-Evidence, `~41%` Multi-Hop Full-Evidence):** Multi-hop questions requiring 3–5 separate sessions scattered across a year occasionally leave one secondary session outside `top_k = 10` when one session has multiple high-scoring sub-chunks.

---

## 2. Historical Track B End-to-End Agent QA Reference (May 2026)

For historical traceability of the `89.4%` raw / `96.0%` adjusted end-to-end QA result referenced in early roadmap notes:
- **Scope & Lineage:** Evaluated on **Conversation 0 (`199` questions)** in May 2026 using an live CLI agent loop (DeepSeek V4 Flash + LanceDB + Tantivy FTS) judged by an independent forensic LLM judge (`judge.py --llm-judge` rubric).
- **Scores:** **89.4% raw (`178 / 199`)**; **96.0% adjusted (`191 / 199`)** after accounting for `7` harness SQLite polling race conditions (where intermediate `"Let me search..."` text was captured prior to `[ANSWER]`), `4` unanswerable/hypothetical items where `"I don't know"` satisfied the judge rubric, and `2` over-detailed but factually accurate responses (`8` genuine retrieval/chunk-boundary misses remained).
- Use `judge.py` (`--deterministic` token-F1/containment or `--llm-judge`) to score any QA prediction JSON produced against `locomo10.json`.

## Files
- `fetch_dataset.py`: Downloads & schema-validates upstream `locomo10.json` into `.cache/`.
- `ingest.py`: Deterministic session/turn chunker and isolated LanceDB builder.
- `run_benchmark.py`: IR Recall@1/5/10, Full-Evidence Recall@10, MRR@10, and latency evaluator.
- `judge.py`: Deterministic token-F1 / containment and optional LLM-as-a-Judge QA scorer.
- `results/locomo_ir_results.json`: Sanitized machine-readable metrics from the `make bench-locomo` run.
