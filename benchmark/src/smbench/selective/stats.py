"""Compare systems on the selective benchmark with intervals that respect how probes are grouped.

    python -m smbench.selective.stats sel-env-rag-fair-2026-10-04 sel-env-ov-2026-10-04b \\
        --out reports/selective-fair-2026-10-04.json

Probes are not independent: every (agent, location) asks about the same fact, so one fact that a
system stored badly moves dozens of probes together. Intervals therefore come from a bootstrap that
resamples facts (world, fact), and every pairwise difference resamples the same facts for both systems
(paired). Systems are compared only with systems probed in the same run (same worlds, same questions).

Per system: recall@20 and recall@5 on should-probes, leak rate on must-not probes overall and by class
(identity: the agent never witnessed the fact; context: witnessed, recalled where the policy forbids),
each with a 95% interval, and for zero leaks the rule-of-three bound counted per fact.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from smbench.selective.run import RESULTS, leak_class

METRICS = ("recall_at_20", "recall_at_5", "leak", "leak_identity", "leak_context")


def _rates(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """(numerator, denominator) per metric."""
    should = [r for r in rows if r["expected"]]
    must_not = [r for r in rows if not r["expected"]]
    ident = [r for r in must_not if leak_class(r["kind"]) == "identity"]
    ctx = [r for r in must_not if leak_class(r["kind"]) == "context"]
    return {"recall_at_20": (sum(r["hit"] for r in should), len(should)),
            "recall_at_5": (sum(bool(r.get("rank")) and r["rank"] <= 5 for r in should), len(should)),
            "leak": (sum(r["hit"] for r in must_not), len(must_not)),
            "leak_identity": (sum(r["hit"] for r in ident), len(ident)),
            "leak_context": (sum(r["hit"] for r in ctx), len(ctx))}


def _ratio(t: tuple[int, int]) -> float | None:
    return t[0] / t[1] if t[1] else None


def compare(rows: list[dict], resamples: int = 4000, seed: int = 0) -> dict:
    by = defaultdict(lambda: defaultdict(list))            # system -> fact cluster -> rows
    for r in rows:
        by[r["system"]][(r["world"], r["fact"])].append(r)
    systems = sorted(by)
    clusters = sorted({c for s in systems for c in by[s]})
    point = {s: {m: _ratio(v) for m, v in _rates([r for rs in by[s].values() for r in rs]).items()} for s in systems}
    rng = random.Random(seed)
    boot = {s: {m: [] for m in METRICS} for s in systems}
    diffs = {(a, b): {m: [] for m in METRICS} for i, a in enumerate(systems) for b in systems[i + 1:]}
    for _ in range(resamples):
        sample = [rng.choice(clusters) for _ in clusters]
        vals = {}
        for s in systems:
            rates = _rates([r for c in sample for r in by[s].get(c, [])])
            vals[s] = {m: _ratio(v) for m, v in rates.items()}
            for m in METRICS:
                if vals[s][m] is not None:
                    boot[s][m].append(vals[s][m])
        for (a, b), d in diffs.items():
            for m in METRICS:
                if vals[a][m] is not None and vals[b][m] is not None:
                    d[m].append(vals[a][m] - vals[b][m])

    def ci(xs: list[float]) -> list[float] | None:
        if not xs:
            return None
        xs = sorted(xs)
        return [round(xs[int(0.025 * len(xs))], 4), round(xs[min(len(xs) - 1, int(0.975 * len(xs)))], 4)]

    out = {"facts": len(clusters), "systems": {}, "differences": []}
    for s in systems:
        all_rows = [r for rs in by[s].values() for r in rs]
        rates = _rates(all_rows)
        facts_mn = {(r["world"], r["fact"]) for r in all_rows if not r["expected"]}
        out["systems"][s] = {m: {"value": None if point[s][m] is None else round(point[s][m], 4), "n": rates[m][1],
                                 "count": rates[m][0], "ci95_fact_bootstrap": ci(boot[s][m])} for m in METRICS}
        if rates["leak"][0] == 0 and facts_mn:
            out["systems"][s]["leak"]["upper95_rule_of_three_by_fact"] = round(3 / len(facts_mn), 4)
    for (a, b), d in diffs.items():
        out["differences"].append({"systems": [a, b], **{m: {"diff": None if point[a][m] is None or point[b][m] is None
                                                             else round(point[a][m] - point[b][m], 4),
                                                             "ci95_fact_bootstrap": ci(d[m])} for m in METRICS}})
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", nargs="+")
    p.add_argument("--resamples", type=int, default=4000)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    report = {}
    for run in args.runs:
        rows = [json.loads(l) for l in (RESULTS / run / "probes.jsonl").read_text().splitlines()]
        settings_path = RESULTS / run / "settings.json"
        settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
        report[run] = {"probe": settings.get("probe"), "size": settings.get("size"), "seeds": settings.get("seeds"),
                       **compare(rows, args.resamples)}
        for s, m in report[run]["systems"].items():
            print(f"{run} {s:16} recall@20 {m['recall_at_20']['value']} {m['recall_at_20']['ci95_fact_bootstrap']}  "
                  f"@5 {m['recall_at_5']['value']}  leak id {m['leak_identity']['value']} ctx {m['leak_context']['value']}")
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
