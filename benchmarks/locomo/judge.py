#!/usr/bin/env python3
"""Deterministic token-F1, exact-match, and optional LLM-as-a-Judge scorer for LoCoMo QA predictions (#168).

Supports:
1. `--deterministic` (default): Standard ACL 2024 LoCoMo normalized token-F1 & substring containment
   (zero external API keys required; 100% reproducible across machines).
2. `--llm-judge`: Forensic semantic judge via `reasoning_utils.generate_reasoning()`, matching the
   Track B agent evaluation protocol.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import string
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

CATEGORY_NAMES = {
    1: "multi_hop",
    2: "temporal",
    3: "open_domain",
    4: "single_hop",
    5: "adversarial",
}


def normalize_answer(text: object) -> str:
    s = str(text or "").lower()
    s = "".join(ch for ch in s if ch not in string.punctuation)
    s = re.sub(r"\b(a|an|the)\b", " ", s)
    return " ".join(s.split())


def token_f1_score(prediction: object, ground_truth: object) -> float:
    pred_tokens = normalize_answer(prediction).split()
    gold_tokens = normalize_answer(ground_truth).split()
    if not pred_tokens and not gold_tokens:
        return 1.0
    if not pred_tokens or not gold_tokens:
        return 0.0
    common = Counter(pred_tokens) & Counter(gold_tokens)
    num_same = sum(common.values())
    if num_same == 0:
        return 0.0
    precision = num_same / len(pred_tokens)
    recall = num_same / len(gold_tokens)
    return (2 * precision * recall) / (precision + recall)


def evaluate_predictions(predictions: list[dict], *, use_llm_judge: bool = False) -> dict:
    """Score QA prediction items (`question`, `answer`, `prediction`, optional `category`)."""
    from reasoning_utils import generate_reasoning

    total = 0
    f1_sum = 0.0
    contains_hits = 0
    llm_yes = 0
    by_cat: dict[str, dict] = {}

    for item in predictions:
        cat_num = int(item.get("category") or 0)
        cat_label = CATEGORY_NAMES.get(cat_num, f"category_{cat_num}")
        gold = item.get("answer")
        if gold is None and cat_num == 5:
            gold = item.get("adversarial_answer") or "unanswerable"
        pred = str(item.get("prediction") or "")

        if cat_num == 5:
            # Category 5 adversarial items test abstention on unanswerable premises
            abstained = any(
                kw in pred.lower()
                for kw in ("not mentioned", "don't know", "do not know", "no information", "unanswerable", "never")
            )
            f1 = 1.0 if abstained else 0.0
            contained = abstained
        else:
            f1 = token_f1_score(pred, gold)
            norm_gold = normalize_answer(gold)
            norm_pred = normalize_answer(pred)
            contained = bool(norm_gold and (norm_gold in norm_pred or f1 >= 0.5))

        judged_ok = contained
        if use_llm_judge:
            prompt = (
                "You are an objective QA benchmark judge. Compare the Ground Truth and Prediction for the Question.\n"
                "Reply with strictly YES if the prediction accurately conveys the ground-truth fact (or rightly "
                "identifies an unanswerable premise), otherwise reply NO.\n\n"
                f"Question: {item.get('question')}\n"
                f"Ground Truth: {gold}\n"
                f"Prediction: {pred}\n"
                "Verdict (YES or NO):"
            )
            verdict = str(generate_reasoning(prompt, brain_type="default_reasoning", timeout=120) or "").strip().upper()
            judged_ok = verdict.startswith("YES")

        total += 1
        f1_sum += f1
        contains_hits += int(contained)
        llm_yes += int(judged_ok)

        bucket = by_cat.setdefault(cat_label, {"count": 0, "f1_sum": 0.0, "accuracy_hits": 0})
        bucket["count"] += 1
        bucket["f1_sum"] += f1
        bucket["accuracy_hits"] += int(judged_ok)

    cat_summary = {}
    for k, b in sorted(by_cat.items()):
        cnt = max(1, b["count"])
        cat_summary[k] = {
            "count": b["count"],
            "mean_f1": round(b["f1_sum"] / cnt, 4),
            "accuracy": round(b["accuracy_hits"] / cnt, 4),
        }

    denom = max(1, total)
    return {
        "total_questions": total,
        "judge_mode": "llm" if use_llm_judge else "deterministic",
        "mean_token_f1": round(f1_sum / denom, 4),
        "containment_accuracy": round(contains_hits / denom, 4),
        "judged_accuracy": round(llm_yes / denom, 4),
        "by_category": cat_summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score LoCoMo QA predictions (#168)")
    parser.add_argument("predictions_json", help="Path to JSON list of QA predictions")
    parser.add_argument("--llm-judge", action="store_true", help="Use configured LLM judge instead of deterministic F1")
    parser.add_argument("--out", default=None, help="Optional JSON output report path")
    args = parser.parse_args(argv)

    preds = json.loads(Path(args.predictions_json).read_text(encoding="utf-8"))
    if isinstance(preds, dict) and "predictions" in preds:
        preds = preds["predictions"]
    report = evaluate_predictions(preds, use_llm_judge=bool(args.llm_judge))
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
