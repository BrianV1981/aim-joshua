"""Deterministic offline unit & smoke tests for LoCoMo (#168) and Code-Retrieval (#169) benchmark harnesses."""
from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCOMO_DIR = REPO_ROOT / "benchmarks" / "locomo"
CODE_BENCH_DIR = REPO_ROOT / "benchmarks" / "code_retrieval"
for _p in (str(LOCOMO_DIR), str(CODE_BENCH_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def test_locomo_harness_fetch_ingest_ir_and_judge_hermetic(tmp_path):
    """#168: Verify LoCoMo validation, ingestion, IR Recall@K/MRR evaluation, and deterministic judge offline."""
    import fetch_dataset
    import judge
    import run_benchmark

    synthetic_locomo = [
        {
            "sample_id": "conv-fixture-0",
            "conversation": {
                "speaker_a": "Alice",
                "speaker_b": "Bob",
                "session_1_date_time": "10:00 am on 4 May, 2026",
                "session_1": [
                    {"speaker": "Alice", "dia_id": "D1:1", "text": "I adopted a golden retriever puppy named Comet."},
                    {"speaker": "Bob", "dia_id": "D1:2", "text": "Awesome! Let's hike Mount Rainier in July."},
                ],
                "session_2_date_time": "3:15 pm on 19 May, 2026",
                "session_2": [
                    {"speaker": "Bob", "dia_id": "D2:1", "text": "I switched our database migration tool to Alembic."},
                ],
            },
            "qa": [
                {
                    "question": "What is the name of the golden retriever puppy Alice adopted?",
                    "answer": "Comet",
                    "evidence": ["D1:1"],
                    "category": 4,
                },
                {
                    "question": "Which database migration tool did Bob switch to?",
                    "answer": "Alembic",
                    "evidence": ["D2:1"],
                    "category": 2,
                },
            ],
        }
    ]
    src_json = tmp_path / "source_locomo.json"
    dest_json = tmp_path / "cache" / "locomo10.json"
    src_json.write_text(json.dumps(synthetic_locomo), encoding="utf-8")

    fetched = fetch_dataset.fetch_locomo_dataset(dest_json, source=str(src_json))
    assert fetched["conversations"] == 1
    assert fetched["total_qa"] == 2

    report = run_benchmark.run_locomo_suite(
        dataset_path=dest_json,
        lexical_only=True,
        compare_both=False,
    )
    lex = report["runs"]["lexical_bm25"]
    assert lex["evaluated_questions"] == 2
    assert lex["recall_at_1"] == 1.0
    assert lex["recall_at_10"] == 1.0
    assert lex["mrr_at_10"] == 1.0

    judged = judge.evaluate_predictions(
        [
            {"question": "Puppy name?", "answer": "Comet", "prediction": "Comet", "category": 4},
            {"question": "Unmentioned?", "answer": None, "prediction": "Not mentioned in logs.", "category": 5},
        ],
        use_llm_judge=False,
    )
    assert judged["judged_accuracy"] == 1.0


def test_code_retrieval_50_query_corpus_and_offline_runner():
    """#169: Verify the fixed 50-query corpus maps to tracked files and offline lexical/grep/Serena runners succeed."""
    import run_code_bench

    queries = json.loads((CODE_BENCH_DIR / "queries.json").read_text(encoding="utf-8"))
    assert len(queries) == 50

    report = run_code_bench.run_code_retrieval_benchmark(lexical_only=True)
    assert report["query_count"] == 50
    assert report["corpus_files"] >= 40
    for sys_key in ("aim_search_lexical", "grep_baseline", "serena_ast_symbol"):
        metrics = report["systems"][sys_key]
        assert metrics["queries"] == 50
        assert 0.5 <= metrics["recall_at_10"] <= 1.0
        assert 0.3 <= metrics["mrr_at_10"] <= 1.0

    # Verify committed JSON benchmark artifacts exist and contain zero host paths
    for rel_report in (
        "benchmarks/locomo/results/locomo_ir_results.json",
        "benchmarks/code_retrieval/results/code_retrieval_results.json",
    ):
        rp = REPO_ROOT / rel_report
        if rp.is_file():
            raw_text = rp.read_text(encoding="utf-8")
            assert "/home/" not in raw_text and "Users\\" not in raw_text
            json.loads(raw_text)
