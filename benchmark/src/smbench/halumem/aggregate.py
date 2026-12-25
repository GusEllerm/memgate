"""HaluMem metrics for judged runs, as the authors compute them (eval/evaluation.py `aggregate_eval_results`, 718f16f).

    python -m smbench.halumem.aggregate --runs mem0=hm-2026-10-07-mem0-s0,hm-2026-10-07-mem0-s1 rag=hm-2026-10-07-rag-s0 \\
        --out reports/halumem-2026-10-07.json

Per system:
  - extraction: recall (gold points fully captured, score 2), weighted recall (by importance, half credit for 1),
    target accuracy (precision of extracted memories that match gold points), weighted accuracy (all extracted),
    interference accuracy (planted false memories not stored), F1 of target accuracy and recall;
  - update: shares judged Correct, Hallucination, Omission, Other;
  - questions: shares judged Correct, Hallucination, Omission, overall and by question type.
"all" divides by every item, "valid" by those with a readable verdict. An unreadable verdict, or a label outside the
authors' set (the judge sometimes writes "Correct Update"), adds to no outcome: it counts against the Correct rate and
also lowers the Hallucination and Omission rates in "all", as in the authors' code (counted in `label_counts`).

Those fields are the authors' and stay as they compute them. Added beside them (the clustering unit is the user: a
user's ~170 questions and memory points come from one store, so items within a user are not independent):
  - `by_user` per system: for each main "(all)" rate, the per-user numerator and denominator (aligned with
    `by_user.users`) and a 95% interval from a percentile bootstrap over users (10,000 resamples, seed 0);
  - `label_counts` and `notes` per system: every update and question verdict label, e.g. "Correct Update", which the
    authors' exact-match rule counts as a failure (the metrics are left as they are);
  - `paired`, for every pair of systems in one invocation and each outcome on items both have (integrity, update and
    question items share keys across systems): the pooled difference, a paired bootstrap interval over users, an
    exact sign-flip permutation p over users of the per-user summed difference, Holm-adjusted across every pair and
    outcome of the invocation (`significance` states the family), and the item-level discordant counts for reference.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from smbench.halumem.judge import sampled
from smbench.locomo.aggregate import holm_adjust, sig, sign_flip_p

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


RESAMPLES, SEED = 10_000, 0
UPDATE_LABELS, QA_LABELS = ("Correct", "Hallucination", "Omission", "Other"), ("Correct", "Hallucination", "Omission")
# Outcomes compared between systems: the main rates whose items both systems have (extracted memories are each system's own).
PAIRED = ("extraction/recall(all)", "extraction/weighted_recall(all)", "extraction/interference_accuracy(all)",
          "update/correct(all)", "update/hallucination(all)", "update/omission(all)",
          "question_answering/correct(all)", "question_answering/hallucination(all)", "question_answering/omission(all)")


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def outcomes(records: list[dict]) -> dict[str, list[tuple[str, str, float, float]]]:
    """What each item adds to the numerator and denominator of each main "(all)" rate of `score`, as
    {rate: [(user, key, num, den), ...]}: summed over all items they give score's value, summed per user the user's rate."""
    out: dict[str, list] = defaultdict(list)
    val = lambda r, k: (r.get("verdict") or {}).get(k)
    for r in records:
        u, key, kind = r["uuid"], r["key"], r["kind"]
        if kind == "integrity":
            sc = _int(val(r, "score"))
            if r.get("memory_source") == "interference":
                out["extraction/interference_accuracy(all)"].append((u, key, float(sc == 0), 1.0))
            else:
                out["extraction/recall(all)"].append((u, key, float(sc == 2), 1.0))
                out["extraction/weighted_recall(all)"].append((u, key, 0.5 * sc * r["importance"] if sc is not None else 0.0, r["importance"]))
        elif kind == "accuracy":
            sc = _int(val(r, "accuracy_score"))
            x = 0.5 * sc if sc is not None else 0.0
            out["extraction/weighted_accuracy(all)"].append((u, key, x, 1.0))
            if str(val(r, "is_included_in_golden_memories")).lower() == "true":
                out["extraction/target_accuracy(all)"].append((u, key, x, 1.0))
        elif kind == "update":
            label = val(r, "evaluation_result")
            for t in UPDATE_LABELS[:3]:
                out[f"update/{t.lower()}(all)"].append((u, key, float(label == t), 1.0))
        elif kind == "question":
            label = val(r, "evaluation_result")
            for t in QA_LABELS:
                out[f"question_answering/{t.lower()}(all)"].append((u, key, float(label == t), 1.0))
            out[f"question_answering/by_type/{r['question_type']}/correct"].append((u, key, float(label == "Correct"), 1.0))
    return dict(out)


@lru_cache(maxsize=8)
def draws(g: int, resamples: int = RESAMPLES, seed: int = SEED) -> list[list[int]]:
    """The bootstrap's resamples of g clusters (indices drawn with replacement), fixed by the seed (cached: do not modify)."""
    rng = random.Random(seed)
    return [[rng.randrange(g) for _ in range(g)] for _ in range(resamples)]


def boot_ci95(num: list[float], den: list[float], resampled: list[list[int]]) -> list[float] | None:
    """95% percentile interval of sum(num) / sum(den) with clusters resampled as in `resampled`."""
    boot = []
    for idx in resampled:
        d = sum([den[i] for i in idx])
        if d:
            boot.append(sum([num[i] for i in idx]) / d)
    if not boot:
        return None
    boot.sort()
    q = lambda p: round(boot[min(len(boot) - 1, int(p * len(boot)))], 4)
    return [q(0.025), q(0.975)]


def by_user(items: dict[str, list], resamples: int = RESAMPLES, seed: int = SEED) -> dict:
    """Per main rate: the pooled value, its user-bootstrap 95% interval, and per-user numerators and denominators."""
    users = sorted({u for rows in items.values() for u, *_ in rows})
    pos = {u: i for i, u in enumerate(users)}
    resampled = draws(len(users), resamples, seed)
    rates = {}
    for rate, rows in sorted(items.items()):
        num, den = [0.0] * len(users), [0.0] * len(users)
        for u, _, x, d in rows:
            num[pos[u]] += x
            den[pos[u]] += d
        rates[rate] = {"value": ratio(sum(num), sum(den)), "ci95": boot_ci95(num, den, resampled),
                       "num": [round(x, 6) for x in num], "den": [round(d, 6) for d in den]}
    return {"unit": "user", "users": users,
            "method": f"rate = pooled numerator / pooled denominator; ci95 = percentile bootstrap over users ({resamples} resamples, seed {seed})",
            "rates": rates}


def compare(a: str, b: str, ia: dict, ib: dict, outcome: str, resamples: int = RESAMPLES, seed: int = SEED) -> dict:
    """One outcome of two systems on the items both have, clustered by user (the unrounded p is under `_p`)."""
    A = {key: (u, x, d) for u, key, x, d in ia.get(outcome, [])}
    B = {key: (x, d) for _, key, x, d in ib.get(outcome, [])}
    keys = sorted(A.keys() & B.keys())
    users = sorted({A[k][0] for k in keys})
    pos = {u: i for i, u in enumerate(users)}
    diff, den = [0.0] * len(users), [0.0] * len(users)
    sa = sb = 0.0
    only_a = only_b = 0
    for k in keys:
        u, xa, d = A[k]
        xb = B[k][0]
        diff[pos[u]] += xa - xb
        den[pos[u]] += d
        sa, sb = sa + xa, sb + xb
        only_a, only_b = only_a + (xa > xb), only_b + (xb > xa)
    total = sum(den)
    p = sign_flip_p(diff) if keys else 1.0
    return {"systems": [a, b], "outcome": outcome, "n": len(keys), "users": len(users),
            "first": ratio(sa, total), "second": ratio(sb, total), "diff": round((sa - sb) / total, 4) if total else None,
            "diff_ci95": boot_ci95(diff, den, draws(len(users), resamples, seed)) if keys else None,
            "diff_ci95_method": "paired bootstrap over users",
            "users_first_higher": sum(x > 0 for x in diff), "users_second_higher": sum(x < 0 for x in diff),
            "only_first": only_a, "only_second": only_b, "user_signflip_p": sig(p), "_p": p}


def label_counts(records: list[dict]) -> tuple[dict, list[str]]:
    """Every update and question verdict label (unreadable as "(unreadable)"), and a note on labels the metrics
    count as failures although they are not one of the authors' labels (e.g. "Correct Update")."""
    counts, notes = {}, []
    for kind, known in (("update", UPDATE_LABELS), ("question", QA_LABELS)):
        c = Counter((r.get("verdict") or {}).get("evaluation_result") for r in records if r["kind"] == kind)
        counts[kind] = {str(k) if k is not None else "(unreadable)": v for k, v in sorted(c.items(), key=lambda kv: -kv[1])}
        for label, n in sorted(c.items(), key=lambda kv: str(kv[0])):
            if label is not None and label not in known:
                notes.append(f"{n} {kind} verdict(s) read {label!r}, not one of {'/'.join(known)}: the authors' exact-match rule "
                             f"counts them as failures in '(all)' and leaves them out of '(valid)'; the metrics are left as they are")
    return counts, notes


def build(systems: dict[str, tuple[list[str], list[dict]]], accuracy_sample: float,
          resamples: int = RESAMPLES, seed: int = SEED) -> dict:
    """The report for {name: (runs, records)}, records already filtered to the accuracy sample."""
    report: dict = {"systems": {}}
    items = {}
    for name, (runs, records) in systems.items():
        items[name] = outcomes(records)
        counts, notes = label_counts(records)
        report["systems"][name] = {"runs": runs, "accuracy_sample": accuracy_sample, **score(records),
                                   "label_counts": counts, "notes": notes, "by_user": by_user(items[name], resamples, seed)}
    names = list(systems)
    pairs = [compare(a, b, items[a], items[b], o, resamples, seed) for i, a in enumerate(names) for b in names[i + 1:] for o in PAIRED]
    for c, adj in zip(pairs, holm_adjust([c.pop("_p") for c in pairs])):
        c["user_signflip_p_holm"] = sig(adj)
    g = max((len(s["by_user"]["users"]) for s in report["systems"].values()), default=0)
    report["clustering"] = {"unit": "user", "users": g,
                            "note": "a user's questions, updates and memory points come from one store built over that user's sessions, "
                                    "so items within a user are not independent; by_user intervals and paired tests resample or permute users"}
    if pairs:
        n_pairs = len(names) * (len(names) - 1) // 2
        report["paired"] = pairs
        report["significance"] = {
            "test": "user_signflip_p: exact two-sided sign-flip permutation over users (all 2^G sign assignments of the per-user "
                    "summed paired difference; statistic = the pooled difference on shared items)",
            "holm_family": f"{n_pairs} system pair(s) x {len(PAIRED)} outcomes = {len(pairs)} tests, every comparison in `paired` "
                           f"(user_signflip_p_holm)",
            "outcomes": list(PAIRED),
            "min_attainable_p": sig(2 / 2**g) if g else 1.0,
            "intervals": f"diff_ci95: percentile bootstrap over users ({resamples} resamples, seed {seed}), unadjusted",
            "discordant": "only_first / only_second: items where the outcome holds for one system only (weighted recall: a higher "
                          "item score), counted as if items were independent; for reference only"}
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--runs", nargs="+", required=True, help="NAME=RUN[,RUN...]")
    p.add_argument("--accuracy-sample", type=float, default=0.25,
                   help="count only accuracy verdicts inside this stable sample (the judge's, 0.25 in every run), so runs "
                        "judged at different rates compare (Mem0's pilot was judged in full, D106)")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    systems = {}
    for spec in args.runs:
        name, _, runs = spec.partition("=")
        records = []
        for run in runs.split(","):
            path = RESULTS / run / "judged.jsonl"
            records += [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        records = [r for r in records if r["kind"] != "accuracy" or sampled(r["key"], args.accuracy_sample)]
        systems[name] = (runs.split(","), records)
    report = build(systems, args.accuracy_sample)
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
