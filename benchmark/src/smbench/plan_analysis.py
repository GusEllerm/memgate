"""The analysis plan's primary comparisons (docs/vault/Concepts/smbench Analysis Plan.md, fixed in dce2efc; appendix B).

Each primary family compares Hindsight, Mem0, OpenViking, EverOS and FALDA with the reference rag-rerank on one
benchmark (section 4.1), m = 5 fixed (a missing comparison counts as p = 1, R13). Per benchmark (section 5.1):

  - LoCoMo: clusters are conversations; the pooled difference over questions; exact sign-flip over the per-conversation
    summed differences; cluster-robust t interval (G - 1 df). A system with two ingests is the mean of the two per
    question (O4); each ingest's own sign is kept for the replication rule, and the threshold T_L (5.4) applies to a
    system with one ingest.
  - LongMemEval: each question its own store; the type-balanced difference (mean over types of the per-type mean); exact
    McNemar; a paired bootstrap over questions within type (10,000, seed 0).
  - HaluMem: clusters are users; the pooled difference in questions Correct (all) on shared items; exact sign-flip over
    users; cluster-robust t (19 df).
  - BEAM: clusters are conversations; the pooled mean-score difference; sign-flip; cluster-robust t.

Equivalence (5.3): ±3 points, TOST (the 90% interval of the same method inside the margin), Holm over the family's TOST
p. Categories (5.2): "difference", "difference smaller than the margin", "equivalent within ±3", "not resolved"; a test
and interval that disagree make the comparison "borderline" (not resolved, O7).

Everything here works on per-cluster sums, so the same code serves the second judge's subset (5.5): pass its labels.
No model calls; nothing is read except answer rows and judged rows.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field

from scipy import stats

from smbench.locomo.aggregate import holm_adjust, mcnemar, sign_flip_p

MARGIN = 0.03                     # ±3 points, as a proportion (5.3)
SEED, RESAMPLES = 0, 10_000       # section 1: everywhere
MEMBERS = ["hindsight", "mem0", "openviking", "everos", "falda"]
REFERENCE = "rag-rerank"


# ------------------------------------------------------------------------------------------------ cluster statistics

def pooled(clusters: dict[str, tuple[float, int]]) -> float:
    """Pooled difference: the sum of item differences over the number of items (items weighted equally)."""
    n = sum(c[1] for c in clusters.values())
    return sum(c[0] for c in clusters.values()) / n


def cluster_se(clusters: dict[str, tuple[float, int]]) -> float:
    """Cluster-robust SE of the pooled (ratio) estimator, with the G / (G - 1) small-sample factor."""
    g, n, d = len(clusters), sum(c[1] for c in clusters.values()), pooled(clusters)
    if g < 2:
        return float("nan")
    return math.sqrt(g / (g - 1) * sum((s - d * k) ** 2 for s, k in clusters.values()) / n ** 2)


def cluster_t_interval(clusters: dict[str, tuple[float, int]], level: float = 0.95) -> tuple[float, float]:
    d, se, df = pooled(clusters), cluster_se(clusters), len(clusters) - 1
    half = float(stats.t.ppf(0.5 + level / 2, df)) * se
    return d - half, d + half


def cluster_t_tost_p(clusters: dict[str, tuple[float, int]], margin: float = MARGIN) -> float:
    """TOST p: the larger of the two one-sided t-test p values against -margin and +margin (G - 1 df)."""
    d, se, df = pooled(clusters), cluster_se(clusters), len(clusters) - 1
    if not se > 0:
        return 1.0 if abs(d) >= margin else 0.0
    return float(max(stats.t.sf((d + margin) / se, df), stats.t.sf((margin - d) / se, df)))


def cluster_sign_flip_p(clusters: dict[str, tuple[float, int]]) -> float:
    return sign_flip_p([s for s, _ in clusters.values()])


# ------------------------------------------------------------------------------------------------ LongMemEval statistics

def type_balanced(diffs: dict[str, float], types: dict[str, str]) -> float:
    by = defaultdict(list)
    for q, d in diffs.items():
        by[types[q]].append(d)
    return sum(sum(v) / len(v) for v in by.values()) / len(by)


def lme_bootstrap(diffs: dict[str, float], types: dict[str, str], resamples: int = RESAMPLES, seed: int = SEED) -> list[float]:
    """Paired bootstrap of the type-balanced difference, questions resampled within their type."""
    by = defaultdict(list)
    for q in sorted(diffs):
        by[types[q]].append(diffs[q])
    rng, out = random.Random(seed), []
    groups = [by[t] for t in sorted(by)]
    for _ in range(resamples):
        out.append(sum(sum(rng.choice(g) for _ in g) / len(g) for g in groups) / len(groups))
    return sorted(out)


def percentile(sorted_xs: list[float], p: float) -> float:
    return sorted_xs[min(len(sorted_xs) - 1, int(p * len(sorted_xs)))]


# ------------------------------------------------------------------------------------------------ one comparison

@dataclass
class Comparison:
    system: str
    benchmark: str
    estimate: float | None = None
    ci95: tuple[float, float] | None = None
    ci90: tuple[float, float] | None = None
    p: float = 1.0                      # difference test, unadjusted
    tost_p: float = 1.0
    tested: bool = True
    n: int = 0
    clusters: int = 0
    favour: tuple[int, int] = (0, 0)    # clusters (questions on LongMemEval) above / below the reference
    method: str = ""
    extra: dict = field(default_factory=dict)
    p_holm: float = 1.0
    tost_p_holm: float = 1.0
    category: str = "not resolved"

    def as_dict(self) -> dict:
        r = lambda x: None if x is None else round(100 * x, 2)          # noqa: E731
        return {"system": self.system, "reference": REFERENCE, "benchmark": self.benchmark, "tested": self.tested,
                "estimate_points": r(self.estimate), "ci95_points": None if self.ci95 is None else [r(x) for x in self.ci95],
                "ci90_points": None if self.ci90 is None else [r(x) for x in self.ci90], "method": self.method,
                "n": self.n, "clusters": self.clusters, "clusters_above_below": list(self.favour),
                "p": self.p, "p_holm": self.p_holm, "tost_p": self.tost_p, "tost_p_holm": self.tost_p_holm,
                "category": self.category, **self.extra}


def untested(system: str, benchmark: str, why: str) -> Comparison:
    return Comparison(system, benchmark, tested=False, method="not testable: p = 1, kept in m (R13)", extra={"why": why})


def clustered(system: str, benchmark: str, clusters: dict[str, tuple[float, int]]) -> Comparison:
    """LoCoMo, HaluMem and BEAM: sign-flip test, cluster t intervals, TOST on cluster t."""
    sums = [s for s, _ in clusters.values()]
    return Comparison(system, benchmark, estimate=pooled(clusters), ci95=cluster_t_interval(clusters, 0.95),
                      ci90=cluster_t_interval(clusters, 0.90), p=cluster_sign_flip_p(clusters), tost_p=cluster_t_tost_p(clusters),
                      n=sum(k for _, k in clusters.values()), clusters=len(clusters),
                      favour=(sum(s > 0 for s in sums), sum(s < 0 for s in sums)),
                      method=f"pooled difference; exact sign-flip over {len(clusters)} clusters; cluster-robust t, {len(clusters) - 1} df")


def longmemeval(system: str, sys_correct: dict[str, bool], ref_correct: dict[str, bool], types: dict[str, str]) -> Comparison:
    qs = sorted(sys_correct.keys() & ref_correct.keys())
    diffs = {q: int(sys_correct[q]) - int(ref_correct[q]) for q in qs}
    b, c = sum(d > 0 for d in diffs.values()), sum(d < 0 for d in diffs.values())
    boot = lme_bootstrap(diffs, types)
    tost = max(sum(x <= -MARGIN for x in boot), sum(x >= MARGIN for x in boot)) / len(boot)
    return Comparison(system, "longmemeval", estimate=type_balanced(diffs, types),
                      ci95=(percentile(boot, 0.025), percentile(boot, 0.975)), ci90=(percentile(boot, 0.05), percentile(boot, 0.95)),
                      p=mcnemar(b, c), tost_p=tost, n=len(qs), clusters=len(qs), favour=(b, c),
                      method=f"type-balanced difference; exact McNemar; paired bootstrap within type ({RESAMPLES:,}, seed {SEED})")


# ------------------------------------------------------------------------------------------------ families and categories

def categorise(c: Comparison, alpha: float = 0.05, ingest_ok: bool = True) -> str:
    """Section 5.2. `ingest_ok`: LoCoMo's rule in 5.4 (sign agreeing in each ingest; |estimate| >= T_L on one ingest)."""
    if not c.tested:
        return "not resolved"
    test, interval = c.p_holm < alpha, not (c.ci95[0] <= 0 <= c.ci95[1])
    equivalent = c.tost_p_holm < alpha
    if test != interval:
        return "borderline (not resolved)"
    if test and ingest_ok:
        return "difference smaller than the margin" if equivalent else "difference"
    return "equivalent within ±3" if equivalent else "not resolved"


def family(comparisons: list[Comparison], ingest_ok: dict[str, bool] | None = None) -> dict:
    """Holm over the family's difference tests and, separately, over its TOST p (O6), then a category for each."""
    assert len(comparisons) == len(MEMBERS), "m is fixed at the family's size (R13)"
    for c, adj in zip(comparisons, holm_adjust([c.p for c in comparisons])):
        c.p_holm = adj
    for c, adj in zip(comparisons, holm_adjust([c.tost_p for c in comparisons])):
        c.tost_p_holm = adj
    for c in comparisons:
        c.category = categorise(c, ingest_ok=(ingest_ok or {}).get(c.system, True))
    return {"reference": REFERENCE, "m": len(comparisons), "holm": "Holm over the family's 5 difference tests; separately over its 5 TOST p",
            "comparisons": [c.as_dict() for c in comparisons]}


# ------------------------------------------------------------------------------------------------ LoCoMo's ingest rule

def locomo_clusters(sys_runs: list[dict[tuple[str, str], bool]], ref: dict[tuple[str, str], bool]) -> dict[str, tuple[float, int]]:
    """Per conversation (summed difference, questions): the system's value per question is the mean over its ingests
    (O4), on the questions every ingest and the reference have."""
    keys = sorted(set(ref).intersection(*map(set, sys_runs)))
    out: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    for k in keys:
        v = sum(run[k] for run in sys_runs) / len(sys_runs) - ref[k]
        out[k[0]][0] += v
        out[k[0]][1] += 1
    return {conv: (s, n) for conv, (s, n) in out.items()}


def locomo_threshold(replicates: dict[str, list[dict[tuple[str, str], bool]]]) -> float:
    """T_L (5.4): the largest absolute overall change between the two ingests of a system with a model at ingest."""
    worst = 0.0
    for runs in replicates.values():
        if len(runs) == 2:
            keys = runs[0].keys() & runs[1].keys()
            worst = max(worst, abs(sum(runs[0][k] for k in keys) - sum(runs[1][k] for k in keys)) / len(keys))
    return worst


def locomo_ingest_ok(c: Comparison, sys_runs: list[dict], ref: dict, t_l: float) -> bool:
    """Replication: the sign of (system minus reference) agrees in each ingest; one ingest: |estimate| >= T_L."""
    signs = []
    for run in sys_runs:
        keys = run.keys() & ref.keys()
        d = sum(run[k] - ref[k] for k in keys)
        signs.append((d > 0) - (d < 0))                # a zero difference in one ingest is not agreement
    c.extra["ingests"] = len(sys_runs)
    c.extra["sign_per_ingest"] = signs
    if len(sys_runs) == 1:
        c.extra["T_L_points"] = round(100 * t_l, 2)
        return abs(c.estimate) >= t_l
    return len(set(signs)) == 1


# ------------------------------------------------------------------------------------------------ loading the runs of record

LOCOMO_RUNS = {"hindsight": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"], "mem0": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"],
               "openviking": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"], "everos": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"],
               "falda": ["faldaps-2026-10-07", "rep2-2026-10-10"], "rag-rerank": ["eqbudget6000-2026-10-04"]}
HALUMEM_RUNS = {"hindsight": ["hm-2026-10-08-hindsight"], "mem0": ["hm-pilot-2026-10-07-mem0", "hm-2026-10-07-mem0"],
                "openviking": ["hm-2026-10-08-openviking"], "everos": ["hm-2026-10-08-everos"], "falda": ["hm-2026-10-08-falda"],
                "rag-rerank": ["hm-2026-10-10-rag-rerank"]}
LME_REPORT = "reports/longmemeval-lme120-2026-10-09.json"


def _rows(pattern: str) -> list[dict]:
    import glob
    import json
    return [json.loads(line) for f in sorted(glob.glob(pattern)) for line in open(f) if line.strip()]


def load_locomo() -> dict[str, list[dict]]:
    """system -> one {(conversation, index): correct} per ingest (categories 1-4; category 5 is excluded, Q1)."""
    out = {}
    for system, prefixes in LOCOMO_RUNS.items():
        out[system] = [{(r["conversation_id"], str(r["index"])): r["label"] == "CORRECT"
                        for r in _rows(f"results/locomo/{pre}-{system}-conv-*/answers.jsonl") if int(r["category"]) in (1, 2, 3, 4)}
                       for pre in prefixes]
    return out


def load_longmemeval(report: str = LME_REPORT) -> tuple[dict[str, dict[str, bool]], dict[str, str]]:
    import json
    runs = json.load(open(report))["runs"]
    labels, types = {}, {}
    for system in MEMBERS + [REFERENCE]:
        labels[system] = {}
        for run in runs[system]:
            for r in _rows(f"results/longmemeval/{run}-s*/answers.jsonl"):
                labels[system][r["question_id"]] = bool(r["correct"])
                types[r["question_id"]] = r["question_type"]
    return labels, types


def load_halumem() -> dict[str, dict[str, bool]]:
    """system -> {question item key: Correct (all)}: a verdict outside the authors' labels or unreadable is not correct."""
    out = {}
    for system, prefixes in HALUMEM_RUNS.items():
        out[system] = {}
        for pre in prefixes:
            pattern = f"results/halumem/{pre}/judged.jsonl" if pre.startswith("hm-pilot") else f"results/halumem/{pre}-s*/judged.jsonl"
            for r in _rows(pattern):
                if r["kind"] == "question":
                    out[system][r["key"]] = (r.get("verdict") or {}).get("evaluation_result") == "Correct"
    return out


def halumem_clusters(sys_l: dict[str, bool], ref_l: dict[str, bool]) -> dict[str, tuple[float, int]]:
    out: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    for k in sorted(sys_l.keys() & ref_l.keys()):
        user = k.split("/")[0]
        out[user][0] += int(sys_l[k]) - int(ref_l[k])
        out[user][1] += 1
    return {u: (s, n) for u, (s, n) in out.items()}


# ------------------------------------------------------------------------------------------------ the families

def locomo_family(data: dict[str, list[dict]]) -> dict:
    ref = data[REFERENCE][0]
    t_l = locomo_threshold({s: data[s] for s in MEMBERS})
    comps, ok = [], {}
    for s in MEMBERS:
        if not data.get(s) or not all(data[s]):
            comps.append(untested(s, "locomo", "no rows"))
            continue
        c = clustered(s, "locomo", locomo_clusters(data[s], ref))
        ok[s] = locomo_ingest_ok(c, data[s], ref, t_l)
        comps.append(c)
    out = family(comps, ok)
    out["T_L_points"] = round(100 * t_l, 2)
    return out


def longmemeval_family(labels: dict[str, dict[str, bool]], types: dict[str, str]) -> dict:
    ref = labels[REFERENCE]
    return family([longmemeval(s, labels[s], ref, types) if labels.get(s) else untested(s, "longmemeval", "no rows") for s in MEMBERS])


def halumem_family(labels: dict[str, dict[str, bool]]) -> dict:
    ref = labels[REFERENCE]
    return family([clustered(s, "halumem", halumem_clusters(labels[s], ref)) if labels.get(s) else untested(s, "halumem", "no rows")
                   for s in MEMBERS])


def second_judge(path: str = "results/second-judge-2026-10-11") -> dict:
    """5.5: every primary comparison recomputed on the second judge's subset under each judge, and the results whose
    category differs between the judges (judge-sensitive)."""
    import json
    from pathlib import Path
    out = {}
    for bench in ("locomo", "longmemeval", "halumem"):
        f = Path(path) / f"{bench}.jsonl"
        if not f.exists():
            continue
        rows = [json.loads(line) for line in f.read_text().splitlines()]
        res = {}
        for judge in ("primary", "second"):
            correct = (lambda v: v == "Correct") if bench == "halumem" else (lambda v: v is True)
            if bench == "locomo":
                data: dict[str, list[dict]] = {}
                for system, prefixes in LOCOMO_RUNS.items():
                    data[system] = [{tuple(r["item"].split(":")): correct(r[judge]) for r in rows if r["system"] == system and r["run"] == pre}
                                    for pre in prefixes]
                res[judge] = locomo_family(data)
            elif bench == "longmemeval":
                labels: dict[str, dict] = defaultdict(dict)
                types = {}
                for r in rows:
                    labels[r["system"]][r["item"]] = correct(r[judge])
                    types[r["item"]] = r["stratum"]
                res[judge] = longmemeval_family(labels, types)
            else:
                labels = defaultdict(dict)
                for r in rows:
                    labels[r["system"]][r["item"]] = correct(r[judge])
                res[judge] = halumem_family(labels)
        cats = {j: {c["system"]: c["category"] for c in res[j]["comparisons"]} for j in res}
        res["judge_sensitive"] = sorted(s for s in MEMBERS if cats["primary"].get(s) != cats["second"].get(s))
        out[bench] = res
    return out


def main(argv: list[str] | None = None) -> None:
    import argparse
    import json
    from pathlib import Path
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--benchmarks", nargs="+", default=["locomo", "longmemeval", "halumem"])
    p.add_argument("--lme-report", default=LME_REPORT)
    p.add_argument("--second-judge", action="store_true", help="also recompute every family on the second judge's subset (5.5)")
    args = p.parse_args(argv)
    out = {"plan": "docs/vault/Concepts/smbench Analysis Plan.md (fixed dce2efc)", "reference": REFERENCE, "members": MEMBERS,
           "margin_points": 100 * MARGIN, "resamples": RESAMPLES, "seed": SEED, "families": {}}
    if "locomo" in args.benchmarks:
        out["families"]["F-L"] = locomo_family(load_locomo())
    if "longmemeval" in args.benchmarks:
        out["families"]["F-E"] = longmemeval_family(*load_longmemeval(args.lme_report))
    if "halumem" in args.benchmarks:
        out["families"]["F-H"] = halumem_family(load_halumem())
    if args.second_judge:
        out["second_judge"] = second_judge()
    args.out.write_text(json.dumps(out, indent=1))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
