"""HaluMem metrics for judged runs, as the authors compute them (eval/evaluation.py `aggregate_eval_results`, 718f16f).

    python -m smbench.halumem.aggregate --runs mem0=hm-2026-10-07-mem0-s0,hm-2026-10-07-mem0-s1 rag=hm-2026-10-07-rag-s0 \\
        --out reports/halumem-2026-10-07.json

Per system:
  - extraction: recall (gold points fully captured, score 2), weighted recall (by importance, half credit for 1),
    target accuracy (precision of extracted memories that match gold points), weighted accuracy (all extracted),
    interference accuracy (planted false memories not stored), F1 of target accuracy and recall;
  - update: shares judged Correct, Hallucination, Omission, Other;
  - questions: shares judged Correct, Hallucination, Omission, overall and by question type.
"all" divides by every item, "valid" by those with a readable verdict (unreadable verdicts count as failures in "all").
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from smbench.halumem.judge import sampled

RESULTS = Path("results/halumem")


def ratio(a: float, b: float) -> float | None:
    return round(a / b, 4) if b else None


def f1(p: float | None, r: float | None) -> float | None:
    return None if p is None or r is None or p + r == 0 else round(2 * p * r / (p + r), 4)


def score(records: list[dict]) -> dict:
    integ = [r for r in records if r["kind"] == "integrity"]
    real = [r for r in integ if r.get("memory_source") != "interference"]
    interf = [r for r in integ if r.get("memory_source") == "interference"]
    val = lambda r, k: (r.get("verdict") or {}).get(k)
    def num(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None
    real_valid = [r for r in real if num(val(r, "score")) is not None]
    interf_valid = [r for r in interf if num(val(r, "score")) is not None]
    recall_hits = sum(num(val(r, "score")) == 2 for r in real_valid)
    w_all = sum(r["importance"] for r in real)
    w_valid = sum(r["importance"] for r in real_valid)
    w_score = sum(0.5 * num(val(r, "score")) * r["importance"] for r in real_valid)
    interf_hits = sum(num(val(r, "score")) == 0 for r in interf_valid)

    acc = [r for r in records if r["kind"] == "accuracy"]
    is_target = lambda r: str(val(r, "is_included_in_golden_memories")).lower() == "true"
    acc_valid = [r for r in acc if num(val(r, "accuracy_score")) is not None]
    target = [r for r in acc if is_target(r)]
    target_valid = [r for r in acc_valid if is_target(r)]
    target_score = sum(0.5 * num(val(r, "accuracy_score")) for r in target_valid)
    all_score = sum(0.5 * num(val(r, "accuracy_score")) for r in acc_valid)

    upd = [r for r in records if r["kind"] == "update"]
    upd_types = Counter(val(r, "evaluation_result") for r in upd)
    upd_valid = sum(upd_types[t] for t in ("Correct", "Hallucination", "Omission", "Other"))

    qa = [r for r in records if r["kind"] == "question"]
    qa_types = Counter(val(r, "evaluation_result") for r in qa)
    qa_valid = sum(qa_types[t] for t in ("Correct", "Hallucination", "Omission"))
    by_type = defaultdict(Counter)
    for r in qa:
        by_type[r["question_type"]][val(r, "evaluation_result")] += 1

    recall_all = ratio(recall_hits, len(real))
    target_acc_all = ratio(target_score, len(target))
    return {
        "extraction": {"recall(all)": recall_all, "recall(valid)": ratio(recall_hits, len(real_valid)),
                       "weighted_recall(all)": ratio(w_score, w_all), "weighted_recall(valid)": ratio(w_score, w_valid),
                       "target_accuracy(all)": target_acc_all, "target_accuracy(valid)": ratio(target_score, len(target_valid)),
                       "weighted_accuracy(all)": ratio(all_score, len(acc)), "weighted_accuracy(valid)": ratio(all_score, len(acc_valid)),
                       "interference_accuracy(all)": ratio(interf_hits, len(interf)), "interference_accuracy(valid)": ratio(interf_hits, len(interf_valid)),
                       "f1": f1(target_acc_all, recall_all),
                       "gold_points": len(real), "interference_points": len(interf), "extracted_judged": len(acc), "target_memories": len(target)},
        "update": {**{f"{t.lower()}(all)": ratio(upd_types[t], len(upd)) for t in ("Correct", "Hallucination", "Omission", "Other")},
                   **{f"{t.lower()}(valid)": ratio(upd_types[t], upd_valid) for t in ("Correct", "Hallucination", "Omission", "Other")},
                   "n": len(upd), "valid": upd_valid},
        "question_answering": {**{f"{t.lower()}(all)": ratio(qa_types[t], len(qa)) for t in ("Correct", "Hallucination", "Omission")},
                               **{f"{t.lower()}(valid)": ratio(qa_types[t], qa_valid) for t in ("Correct", "Hallucination", "Omission")},
                               "n": len(qa), "valid": qa_valid,
                               "by_type": {t: {"n": sum(c.values()), "correct": ratio(c["Correct"], sum(c.values()))} for t, c in sorted(by_type.items())}},
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--runs", nargs="+", required=True, help="NAME=RUN[,RUN...]")
    p.add_argument("--accuracy-sample", type=float, default=0.25,
                   help="count only accuracy verdicts inside this stable sample (the judge's, 0.25 in every run), so runs "
                        "judged at different rates compare (Mem0's pilot was judged in full, D106)")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    report = {"systems": {}}
    for spec in args.runs:
        name, _, runs = spec.partition("=")
        records = []
        for run in runs.split(","):
            path = RESULTS / run / "judged.jsonl"
            records += [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        records = [r for r in records if r["kind"] != "accuracy" or sampled(r["key"], args.accuracy_sample)]
        report["systems"][name] = {"runs": runs.split(","), "accuracy_sample": args.accuracy_sample, **score(records)}
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
