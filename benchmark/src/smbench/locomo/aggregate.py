"""Combine per-conversation LoCoMo runs into one report.

    uv run python -m smbench.locomo.aggregate full-2026-09-28 --systems hindsight mem0 \
        --repeat conv-26:pilot-conv26 --out reports/locomo-full-2026-09-28.json

Reports, per system: judge accuracy with a 95% Wilson interval and token F1, overall and per
category; per-conversation accuracy; ingest and question timings. Across systems, for every pair: an
exact McNemar test on paired questions, the accuracy difference with a 95% interval from a bootstrap
that resamples conversations (questions within a conversation are not independent), and an
equivalence test (TOST at +/-3 points: equivalent when the bootstrap 90% interval lies inside the
margin). With fewer than 10 conversations the interval is a cluster-robust t interval on G-1 degrees of
freedom instead (a bootstrap over few clusters is too narrow) and no equivalence is claimed. Every
interval conditions on one ingest per system. A non-significant McNemar test alone never shows two
systems are equal. Unjudged rows count as wrong. A system may be given as
SYSTEM@PREFIX to take it from another run (e.g. hindsight@full-2026-09-28). `--repeat CONV:PREFIX`
compares a conversation with an earlier run of it (run-to-run variance).
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path

from smbench.locomo.data import CATEGORIES
from smbench.locomo.metrics import summarise

RESULTS = Path("results/locomo")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return round((c - r) / d, 4), round((c + r) / d, 4)


def mcnemar(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / 2**n
    return round(min(1.0, 2 * tail), 4)


def load_runs(prefix: str, system: str) -> tuple[list[dict], dict]:
    rows, timings = [], {}
    for d in sorted(RESULTS.glob(f"{prefix}-{system}-conv-*")):
        if not (d / "answers.jsonl").exists():          # a conversation still ingesting
            continue
        rows += [json.loads(l) for l in (d / "answers.jsonl").read_text().splitlines()]
        state = json.loads((d / "state.json").read_text())
        timings.update(state.get("timings", {}))
    return rows, timings


def system_report(rows: list[dict], timings: dict) -> dict:
    scores = summarise(rows)
    for name, s in scores.items():
        group = rows if name == "overall" else [r for r in rows if CATEGORIES.get(r["category"]) == name]
        s["ci95"] = wilson(sum(r.get("label") == "CORRECT" for r in group), len(group))   # unjudged count as wrong
    per_conv = defaultdict(list)
    for r in rows:
        per_conv[r["conversation_id"]].append(r)
    conv = {c: round(sum(r.get("label") == "CORRECT" for r in rs) / max(1, len(rs)), 4) for c, rs in sorted(per_conv.items())}
    ingest = sum(sum(t.get("sessions", {}).values()) + t.get("finalize_s", 0) for t in timings.values())
    questions = sum(t.get("questions_s", 0) for t in timings.values())
    return {"scores": scores, "per_conversation": conv,
            "timing_s": {"ingest_process_total": round(ingest), "questions_process_total": round(questions)}}


EQUIVALENCE_MARGIN = 0.03
# Student t quantiles (two-sided 95% and 90%) by degrees of freedom, for cluster-robust intervals.
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
        11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 20: 2.086, 30: 2.042}
T95 = {1: 6.314, 2: 2.920, 3: 2.353, 4: 2.132, 5: 2.015, 6: 1.943, 7: 1.895, 8: 1.860, 9: 1.833, 10: 1.812,
       11: 1.796, 12: 1.782, 13: 1.771, 14: 1.761, 15: 1.753, 20: 1.725, 30: 1.697}


def _t(table: dict, df: int) -> float:
    return table[max(k for k in table if k <= df)] if df >= 1 else float("nan")


def cluster_t_interval(by_conv: dict[str, list[int]], level: str = "95") -> list[float]:
    """Cluster-robust interval for the pooled mean difference (ratio estimator), t with G-1 df. With few
    conversations a percentile bootstrap is too narrow; this is the honest interval then."""
    g = len(by_conv)
    n = sum(len(v) for v in by_conv.values())
    diff = sum(sum(v) for v in by_conv.values()) / n
    var = g / (g - 1) * sum((sum(v) - diff * len(v)) ** 2 for v in by_conv.values()) / n ** 2 if g > 1 else float("nan")
    half = _t(T975 if level == "95" else T95, g - 1) * var ** 0.5
    return [round(diff - half, 4), round(diff + half, 4)]


def paired(a: list[dict], b: list[dict], resamples: int = 4000, seed: int = 0) -> dict:
    ka = {(r["conversation_id"], r["index"]): r.get("label") == "CORRECT" for r in a}
    kb = {(r["conversation_id"], r["index"]): r.get("label") == "CORRECT" for r in b}
    keys = [k for k in ka if k in kb]
    only_a = sum(ka[k] and not kb[k] for k in keys)
    only_b = sum(kb[k] and not ka[k] for k in keys)
    by_conv: dict[str, list[int]] = defaultdict(list)
    for k in keys:
        by_conv[k[0]].append(int(ka[k]) - int(kb[k]))
    convs = sorted(by_conv)
    diff = sum(sum(v) for v in by_conv.values()) / max(1, len(keys))
    rng, boot = random.Random(seed), []
    for _ in range(resamples):
        sample = [by_conv[rng.choice(convs)] for _ in convs]
        n = sum(len(v) for v in sample)
        boot.append(sum(sum(v) for v in sample) / n)
    boot.sort()
    q = lambda p: round(boot[min(len(boot) - 1, int(p * len(boot)))], 4)
    lo90, hi90 = q(0.05), q(0.95)
    t95, t90 = cluster_t_interval(by_conv, "95"), cluster_t_interval(by_conv, "90")
    few = len(convs) < 10       # a percentile bootstrap over few clusters is too narrow: report the t interval, claim no equivalence
    return {"n": len(keys), "conversations": len(convs), "only_first_correct": only_a, "only_second_correct": only_b,
            "mcnemar_p": mcnemar(only_a, only_b), "diff": round(diff, 4),
            "diff_ci95": t95 if few else [q(0.025), q(0.975)], "diff_ci95_method": "cluster t (G-1 df)" if few else "conversation bootstrap",
            "diff_ci95_conv_bootstrap": [q(0.025), q(0.975)], "diff_ci95_cluster_t": t95,
            "diff_ci90_conv_bootstrap": [lo90, hi90], "diff_ci90_cluster_t": t90,
            "equivalent_within_3pts": None if few else (-EQUIVALENCE_MARGIN < lo90 and hi90 < EQUIVALENCE_MARGIN),
            "note": "intervals condition on one ingest per system; ingest variance is not included"}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("prefix")
    p.add_argument("--systems", nargs="+", default=["hindsight", "mem0"])
    p.add_argument("--repeat", action="append", default=[], help="CONV:PREFIX of an earlier run of one conversation")
    p.add_argument("--out", type=Path)
    args = p.parse_args()

    runs = {s: load_runs(*(s.split("@")[::-1] if "@" in s else (args.prefix, s))) for s in args.systems}
    report = {"prefix": args.prefix, "systems": {s: system_report(*runs[s]) for s in args.systems}}
    pairs = [(a, b) for i, a in enumerate(args.systems) for b in args.systems[i + 1:]]
    if len(pairs) == 1:
        a, b = pairs[0]
        report["paired"] = {"systems": [a, b], **paired(runs[a][0], runs[b][0])}
    elif pairs:
        report["paired"] = [{"systems": [a, b], **paired(runs[a][0], runs[b][0])} for a, b in pairs]
    repeats = {}
    for spec in args.repeat:
        conv, old_prefix = spec.split(":")
        for s in args.systems:
            old_dir = RESULTS / f"{old_prefix}-{s}"
            if not (old_dir / "answers.jsonl").exists():
                continue
            old = [json.loads(l) for l in (old_dir / "answers.jsonl").read_text().splitlines()]
            new = [r for r in runs[s][0] if r["conversation_id"] == conv]
            acc = lambda rs: round(sum(r.get("label") == "CORRECT" for r in rs) / max(1, len(rs)), 4)
            repeats[f"{s}:{conv}"] = {"earlier": acc(old), "now": acc(new), **paired(old, new)}
    if repeats:
        report["run_to_run"] = repeats
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
