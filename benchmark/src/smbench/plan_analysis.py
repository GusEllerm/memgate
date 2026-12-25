"""The analysis plan's primary comparisons (docs/vault/Concepts/smbench Analysis Plan.md, fixed in dce2efc; appendix B).

Each primary family compares Hindsight, Mem0, OpenViking, EverOS and FALDA with the reference rag-rerank on one
benchmark (section 4.1), m = 5 fixed. A comparison that cannot be made on the benchmark's whole item set (a system
missing items, no shared clusters) counts as p = 1 and stays in m (R13, O14). If the reference itself is incomplete,
rag is the reference there (sections 2 and 8). Per benchmark (section 5.1):

  - LoCoMo: clusters are conversations; the pooled difference over questions; exact sign-flip over the per-conversation
    summed differences; cluster-robust t (G - 1 df), the conversation bootstrap as a check. A system with two complete
    ingests is the mean of the two per question (O4), with the sign required in each ingest; a system with one complete
    ingest keeps a single-ingest estimate, flagged, and needs |estimate| >= T_L (5.4). T_L is computed once, from the
    full replicate ingests, before any comparison. Every system with two ingests also gets the run-level shift check
    (5.4, point 4).
  - LongMemEval: each question its own store; the type-balanced difference (mean over types of the per-type mean); a
    paired bootstrap over questions within type (10,000, seed 0); the test is an exact sign-flip over questions with
    each question weighted 1 / (questions of its type), which is exact McNemar when every type has the same number
    (D126: with the fourth draw single-session preference has 30 of 230); exact McNemar is reported beside it, and
    Newcombe's score interval for the plain difference as a check.
  - HaluMem: clusters are users; the pooled difference in questions Correct (all) on shared items; exact sign-flip over
    users; cluster-robust t (19 df), the user bootstrap as a check.
  - BEAM: clusters are conversations; the pooled mean-score difference over questions (BEAM's scorer: tau_norm for event
    ordering, the mean rubric score otherwise, `smbench.beam.judge.question_scores`); sign-flip; cluster-robust t; a
    question whose judging is unfinished makes its system untested (R13); conversations 1 and 2 are left out (D133);
    also on the 16 conversations the pilot did not see (O13).

Equivalence (5.3): ±3 points, TOST (the 90% interval of the same method inside the margin), Holm over the family's TOST
p. Categories (5.2): "difference", "difference smaller than the margin", "equivalent within ±3", "not resolved". A
comparison whose test and interval disagree, both read unadjusted (raw p < 0.05 against the 95% interval excluding 0),
is "borderline" (O7): category "not resolved" with the flag `borderline`. The equivalence category needs the difference
test not to pass (5.2), so a difference that fails LoCoMo's ingest rule is "not resolved" even if TOST passes.

Everything works on per-cluster sums, so the same code serves the second judge's subset (5.5). No model calls.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from scipy import stats

from smbench.locomo.aggregate import holm_adjust, mcnemar, sign_flip_p, wilson

MARGIN = 0.03                     # ±3 points, as a proportion (5.3)
SEED, RESAMPLES = 0, 10_000       # section 1: everywhere
MEMBERS = ["hindsight", "mem0", "openviking", "everos", "falda"]
REFERENCE, FALLBACK = "rag-rerank", "rag"
CATEGORIES = ("difference", "difference smaller than the margin", "equivalent within ±3", "not resolved")

Clusters = dict[str, tuple[float, int]]       # cluster -> (summed item difference, items)


# ------------------------------------------------------------------------------------------------ cluster statistics

def pooled(clusters: Clusters) -> float:
    """Pooled difference: the sum of item differences over the number of items (items weighted equally)."""
    return sum(c[0] for c in clusters.values()) / sum(c[1] for c in clusters.values())


def cluster_se(clusters: Clusters) -> float:
    """Cluster-robust (CR1) SE of the pooled estimator, with the G / (G - 1) small-sample factor."""
    g, n, d = len(clusters), sum(c[1] for c in clusters.values()), pooled(clusters)
    if g < 2:
        return float("nan")
    return math.sqrt(g / (g - 1) * sum((s - d * k) ** 2 for s, k in clusters.values()) / n ** 2)


def cluster_t_interval(clusters: Clusters, level: float = 0.95) -> tuple[float, float]:
    d, se, df = pooled(clusters), cluster_se(clusters), len(clusters) - 1
    half = float(stats.t.ppf(0.5 + level / 2, df)) * se
    return d - half, d + half


def cluster_t_tost_p(clusters: Clusters, margin: float = MARGIN) -> float:
    """TOST p: the larger of the two one-sided t-test p values against -margin and +margin (G - 1 df)."""
    d, se, df = pooled(clusters), cluster_se(clusters), len(clusters) - 1
    if not se > 0:
        return 1.0 if abs(d) >= margin else 0.0
    return float(max(stats.t.sf((d + margin) / se, df), stats.t.sf((margin - d) / se, df)))


def cluster_sign_flip_p(clusters: Clusters) -> float:
    return sign_flip_p([s for s, _ in clusters.values()])


def cluster_bootstrap(clusters: Clusters, resamples: int = RESAMPLES, seed: int = SEED) -> tuple[float, float]:
    """The check interval (5.1): percentile bootstrap of the pooled difference over clusters, 95%."""
    keys, rng, out = sorted(clusters), random.Random(seed), []
    for _ in range(resamples):
        pick = [clusters[rng.choice(keys)] for _ in keys]
        out.append(sum(s for s, _ in pick) / sum(n for _, n in pick))
    out.sort()
    return percentile(out, 0.025), percentile(out, 0.975)


def percentile(sorted_xs: list[float], p: float) -> float:
    return sorted_xs[min(len(sorted_xs) - 1, int(p * len(sorted_xs)))]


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


def type_weighted_sign_flip_p(diffs: dict[str, float], types: dict[str, str]) -> float:
    """Exact sign-flip over questions of the type-balanced statistic: each question's difference weighted by 1 / n_type
    (scaled to integers by their least common multiple, so the enumeration is exact). Equal type sizes: exact McNemar."""
    counts = defaultdict(int)
    for q in diffs:
        counts[types[q]] += 1
    lcm = math.lcm(*counts.values())
    return sign_flip_p([diffs[q] * lcm // counts[types[q]] for q in diffs if diffs[q]], scale=1)


def newcombe_paired(a: int, b: int, c: int, d: int) -> tuple[float, float]:
    """Newcombe's hybrid score interval (1998, method 10) for a paired difference p1 - p2: a both right, b only the
    first, c only the second, d neither. The check interval for LongMemEval's plain difference (5.1)."""
    n = a + b + c + d
    p1, p2 = (a + b) / n, (a + c) / n
    (l1, u1), (l2, u2) = wilson(a + b, n), wilson(a + c, n)
    den = math.sqrt((a + b) * (c + d) * (a + c) * (b + d))
    phi = (a * d - b * c) / den if den else 0.0
    delta = p1 - p2
    lo = delta - math.sqrt(max(0.0, (p1 - l1) ** 2 - 2 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2))
    hi = delta + math.sqrt(max(0.0, (u1 - p1) ** 2 - 2 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2))
    return lo, hi


# ------------------------------------------------------------------------------------------------ one comparison

@dataclass
class Comparison:
    system: str
    benchmark: str
    reference: str = REFERENCE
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
    borderline: bool = False

    def as_dict(self) -> dict:
        r = lambda x: None if x is None else round(100 * x, 2)          # noqa: E731
        return {"system": self.system, "reference": self.reference, "benchmark": self.benchmark, "tested": self.tested,
                "estimate_points": r(self.estimate), "ci95_points": None if self.ci95 is None else [r(x) for x in self.ci95],
                "ci90_points": None if self.ci90 is None else [r(x) for x in self.ci90], "method": self.method,
                "n": self.n, "clusters": self.clusters, "clusters_above_below": list(self.favour),
                "p": self.p, "p_holm": self.p_holm, "tost_p": self.tost_p, "tost_p_holm": self.tost_p_holm,
                "category": self.category, "borderline": self.borderline,
                **{k: ([r(x) for x in v] if k.endswith("_check") and v else v) for k, v in self.extra.items()}}


def untested(system: str, benchmark: str, why: str, reference: str = REFERENCE) -> Comparison:
    return Comparison(system, benchmark, reference, tested=False, method="not testable: p = 1, kept in m (R13)", extra={"why": why})


def clustered(system: str, benchmark: str, clusters: Clusters, reference: str = REFERENCE) -> Comparison:
    """LoCoMo, HaluMem and BEAM: sign-flip test, cluster t intervals, TOST on cluster t, the bootstrap as a check."""
    if len(clusters) < 2 or not sum(n for _, n in clusters.values()):
        return untested(system, benchmark, f"{len(clusters)} cluster(s) with shared items", reference)
    sums = [s for s, _ in clusters.values()]
    return Comparison(system, benchmark, reference, estimate=pooled(clusters), ci95=cluster_t_interval(clusters, 0.95),
                      ci90=cluster_t_interval(clusters, 0.90), p=cluster_sign_flip_p(clusters), tost_p=cluster_t_tost_p(clusters),
                      n=sum(k for _, k in clusters.values()), clusters=len(clusters),
                      favour=(sum(s > 0 for s in sums), sum(s < 0 for s in sums)),
                      method=f"pooled difference; exact sign-flip over {len(clusters)} clusters; cluster-robust t, {len(clusters) - 1} df",
                      extra={"ci95_bootstrap_check": list(cluster_bootstrap(clusters))})


def longmemeval(system: str, sys_correct: dict[str, bool], ref_correct: dict[str, bool], types: dict[str, str],
                reference: str = REFERENCE) -> Comparison:
    qs = sorted(sys_correct.keys() & ref_correct.keys())
    if not qs:
        return untested(system, "longmemeval", "no shared questions", reference)
    diffs = {q: int(sys_correct[q]) - int(ref_correct[q]) for q in qs}
    b, c = sum(d > 0 for d in diffs.values()), sum(d < 0 for d in diffs.values())
    a = sum(sys_correct[q] and ref_correct[q] for q in qs)
    boot = lme_bootstrap(diffs, {q: types[q] for q in qs})
    tost = max(sum(x <= -MARGIN for x in boot), sum(x >= MARGIN for x in boot)) / len(boot)
    return Comparison(system, "longmemeval", reference, estimate=type_balanced(diffs, types),
                      ci95=(percentile(boot, 0.025), percentile(boot, 0.975)), ci90=(percentile(boot, 0.05), percentile(boot, 0.95)),
                      p=type_weighted_sign_flip_p(diffs, types), tost_p=tost, n=len(qs), clusters=len(qs), favour=(b, c),
                      method=("type-balanced difference; exact sign-flip over questions weighted by type (exact McNemar at equal "
                              f"types); paired bootstrap within type ({RESAMPLES:,}, seed {SEED})"),
                      extra={"mcnemar_p": mcnemar(b, c), "plain_difference_points": round(100 * (b - c) / len(qs), 2),
                             "ci95_newcombe_plain_check": list(newcombe_paired(a, b, c, len(qs) - a - b - c))})


# ------------------------------------------------------------------------------------------------ families and categories

def categorise(c: Comparison, alpha: float = 0.05, ingest_ok: bool = True) -> tuple[str, bool]:
    """Section 5.2 and O7: (category, borderline)."""
    if not c.tested:
        return "not resolved", False
    interval = not (c.ci95[0] <= 0 <= c.ci95[1])
    if (c.p < alpha) != interval:                              # the test and the interval disagree, both unadjusted
        return "not resolved", True
    if c.p_holm < alpha and interval:                          # the difference test passes
        if not ingest_ok:
            return "not resolved", False
        return ("difference smaller than the margin" if c.tost_p_holm < alpha else "difference"), False
    return ("equivalent within ±3" if c.tost_p_holm < alpha else "not resolved"), False


def family(comparisons: list[Comparison], ingest_ok: dict[str, bool] | None = None, **meta) -> dict:
    """Holm over the family's difference tests and, separately, over its TOST p (O6), then a category for each."""
    assert len(comparisons) == len(MEMBERS), "m is fixed at the family's size (R13)"
    for c, adj in zip(comparisons, holm_adjust([c.p for c in comparisons])):
        c.p_holm = adj
    for c, adj in zip(comparisons, holm_adjust([c.tost_p for c in comparisons])):
        c.tost_p_holm = adj
    for c in comparisons:
        c.category, c.borderline = categorise(c, ingest_ok=(ingest_ok or {}).get(c.system, True))
    return {"reference": comparisons[0].reference, "m": len(comparisons),
            "holm": "Holm over the family's 5 difference tests; separately over its 5 TOST p", **meta,
            "comparisons": [c.as_dict() for c in comparisons]}


def complete(labels: dict, expected: set) -> bool:
    return bool(expected) and expected <= labels.keys()


def choose_reference(labels: dict[str, dict], expected: set) -> str | None:
    """rag-rerank if it covers the benchmark's items; otherwise rag (sections 2 and 8); otherwise none."""
    for ref in (REFERENCE, FALLBACK):
        if complete(labels.get(ref) or {}, expected):
            return ref
    return None


# ------------------------------------------------------------------------------------------------ LoCoMo's ingest rule

def complete_ingests(runs: list[dict], expected: set) -> list[dict]:
    return [r for r in runs if complete(r, expected)]


def locomo_clusters(sys_runs: list[dict[tuple[str, str], bool]], ref: dict[tuple[str, str], bool], keys: set) -> Clusters:
    """Per conversation (summed difference, questions) over `keys`: the system's value per question is the mean over
    its ingests (O4)."""
    out: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    for k in sorted(keys):
        out[k[0]][0] += sum(run[k] for run in sys_runs) / len(sys_runs) - ref[k]
        out[k[0]][1] += 1
    return {conv: (s, n) for conv, (s, n) in out.items()}


def locomo_threshold(replicates: dict[str, list[dict[tuple[str, str], bool]]], expected: set) -> float:
    """T_L (5.4): the largest absolute overall change between the two complete ingests of a system with a model at
    ingest. Computed once, from the full data, before any comparison."""
    worst = 0.0
    for runs in replicates.values():
        runs = complete_ingests(runs, expected)
        if len(runs) == 2:
            worst = max(worst, abs(sum(runs[0][k] for k in expected) - sum(runs[1][k] for k in expected)) / len(expected))
    return worst


def run_level_shift(runs: list[dict], keys: set) -> dict:
    """5.4 point 4: the overall change between a system's two ingests, with its cluster-t interval; a shift is flagged
    when the interval excludes 0."""
    cl: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    for k in keys:
        cl[k[0]][0] += runs[1][k] - runs[0][k]
        cl[k[0]][1] += 1
    cl = {c: (s, n) for c, (s, n) in cl.items()}
    lo, hi = cluster_t_interval(cl, 0.95)
    return {"second_minus_first_points": round(100 * pooled(cl), 2), "ci95_points": [round(100 * lo, 2), round(100 * hi, 2)],
            "shift_flagged": not (lo <= 0 <= hi)}


def locomo_ingest_ok(c: Comparison, sys_runs: list[dict], ref: dict, keys: set, t_l: float) -> bool:
    """Replication: the sign of (system minus reference) agrees in each ingest, on the items of the estimate; one
    ingest: |estimate| >= T_L."""
    signs = []
    for run in sys_runs:
        d = sum(run[k] - ref[k] for k in keys)
        signs.append((d > 0) - (d < 0))                       # a zero difference in one ingest is not agreement
    c.extra["ingests"] = len(sys_runs)
    c.extra["sign_per_ingest"] = signs
    if len(sys_runs) == 1:
        c.extra["single_ingest_flag"] = True
        c.extra["T_L_points"] = round(100 * t_l, 2)
        return abs(c.estimate) >= t_l
    return len(set(signs)) == 1 and signs[0] != 0


# ------------------------------------------------------------------------------------------------ the runs of record

LOCOMO_RUNS = {"hindsight": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"], "mem0": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"],
               "openviking": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"], "everos": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"],
               "falda": ["faldaps-2026-10-07", "rep2-2026-10-10"], "rag-rerank": ["eqbudget6000-2026-10-04"], "rag": ["eqbudget6000-2026-10-04"]}
HALUMEM_RUNS = {"hindsight": ["hm-2026-10-08-hindsight"], "mem0": ["hm-pilot-2026-10-07-mem0", "hm-2026-10-07-mem0"],
                "openviking": ["hm-2026-10-08-openviking"], "everos": ["hm-2026-10-08-everos"], "falda": ["hm-2026-10-08-falda"],
                "rag-rerank": ["hm-2026-10-10-rag-rerank"], "rag": ["hm-pilot-2026-10-07-rag", "hm-2026-10-07-rag"]}
LME_REPORT = "reports/longmemeval-lme120-2026-10-09.json"
LME_DRAW4 = ["lme20d-2026-10-11", "lme20dredo-2026-10-11"]          # the fourth draw, then its outage redos (D119)
LME_DRAW4_SUBSET = "datasets/longmemeval/subset-20per-type-seed3-excluding-5per-type-seed0+5per-type-seed1+10per-type-seed2.json"
LOCOMO_N, HALUMEM_N = 1540, 3467


def _rows(pattern: str) -> list[dict]:
    import glob
    import json
    return [json.loads(line) for f in sorted(glob.glob(pattern)) for line in open(f) if line.strip()]


def load_locomo() -> dict[str, list[dict]]:
    """system -> one {(conversation, index): correct} per ingest (categories 1-4; category 5 is excluded, Q1)."""
    return {system: [{(r["conversation_id"], str(r["index"])): r["label"] == "CORRECT"
                      for r in _rows(f"results/locomo/{pre}-{system}-conv-*/answers.jsonl") if int(r["category"]) in (1, 2, 3, 4)}
                     for pre in prefixes] for system, prefixes in LOCOMO_RUNS.items()}


def load_longmemeval(report: str = LME_REPORT, draw4: bool = True) -> tuple[dict[str, dict[str, bool]], dict[str, str], dict[str, set]]:
    """system -> {question: correct} over the 120-question pool and (draw4) the fourth draw, whose redo rows (D119) take
    the place of the skipped ones; also the types and each pool's expected question set."""
    import json
    runs = json.load(open(report))["runs"]
    labels: dict[str, dict[str, bool]] = defaultdict(dict)
    types: dict[str, str] = {}
    for system in MEMBERS + [REFERENCE, FALLBACK]:
        for run in runs.get(system, []):
            for r in _rows(f"results/longmemeval/{run}-s*/answers.jsonl"):
                labels[system][r["question_id"]] = bool(r["correct"])
                types[r["question_id"]] = r["question_type"]
    pools = {"pool-120": {q for f in json.load(open(report))["subsets"] for q in json.load(open(f))["question_ids"]}}
    for f in json.load(open(report))["subsets"]:                           # each draw on its own (S7)
        pools["draw:" + f.split("subset-")[-1].split("-excluding")[0].removesuffix(".json")] = set(json.load(open(f))["question_ids"])
    if draw4:
        from smbench.longmemeval import data
        d4 = json.load(open(LME_DRAW4_SUBSET))["question_ids"]
        by = {x["question_id"]: x for x in data.load()}
        types.update({q: by[q]["question_type"] for q in d4})
        for system in MEMBERS + [REFERENCE, FALLBACK]:
            for prefix in LME_DRAW4:
                for r in _rows(f"results/longmemeval/{prefix}-{system}-s*/answers.jsonl"):
                    labels[system][r["question_id"]] = bool(r["correct"])
        pools["draw-4"] = set(d4)
    return dict(labels), types, pools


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


def halumem_clusters(sys_l: dict[str, bool], ref_l: dict[str, bool], keys: set | None = None) -> Clusters:
    out: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    for k in sorted(keys if keys is not None else sys_l.keys() & ref_l.keys()):
        out[k.split("/")[0]][0] += int(sys_l[k]) - int(ref_l[k])
        out[k.split("/")[0]][1] += 1
    return {u: (s, n) for u, (s, n) in out.items()}


BEAM_PREFIX, BEAM_SEEN = "beam100k-2026-10", {"4", "15"}       # the full 100K run (D115); the pilot's conversations (D114)
BEAM_EXCLUDED = {"1", "2"}       # their sessions trip Argonne's firewall for every system: BEAM has 18 conversations (D133)


def load_beam(prefix: str = BEAM_PREFIX) -> dict[str, dict[str, tuple[str, float, bool]]]:
    """system -> {question key: (conversation, score, judging complete)} from every shard of the run."""
    import glob
    from smbench.beam.aggregate import load
    from smbench.beam.judge import question_scores
    out = {}
    for system in MEMBERS + [REFERENCE, FALLBACK]:
        runs = sorted(Path(d).name for d in glob.glob(f"results/beam/{prefix}-{system}-s*"))
        if not runs:
            continue
        try:
            rows, records, _ = load(runs)
        except SystemExit:                                     # a shard with no answers yet
            continue
        out[system] = {q["key"]: (q["conversation_id"], q["score"], q["complete"]) for q in question_scores(rows, records)}
    return out


def beam_family(scores: dict[str, dict[str, tuple[str, float, bool]]], expected: set | None = None, convs: set | None = None) -> dict:
    """F-B: each member minus the reference over the questions of `expected` (default: the reference's), optionally
    restricted to the conversations in `convs`."""
    keep = lambda k: k.split("/")[0] not in BEAM_EXCLUDED and (convs is None or k.split("/")[0] in convs)   # noqa: E731
    done = {s: {k for k, v in qs.items() if v[2] and keep(k)} for s, qs in scores.items()}
    expected = {k for k in (expected or done.get(REFERENCE, set())) if keep(k)}
    ref_name = choose_reference({s: dict.fromkeys(ks) for s, ks in done.items()}, expected)
    if ref_name is None:
        return _no_reference("beam")
    comps = []
    for s in MEMBERS:
        if not complete(dict.fromkeys(done.get(s, set())), expected):
            comps.append(untested(s, "beam", f"{len(expected & done.get(s, set()))} of {len(expected)} questions fully judged", ref_name))
            continue
        cl: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
        for k in sorted(expected):
            conv = scores[s][k][0]
            cl[conv][0] += scores[s][k][1] - scores[ref_name][k][1]
            cl[conv][1] += 1
        comps.append(clustered(s, "beam", {c: (v[0], v[1]) for c, v in cl.items()}, ref_name))
    return family(comps, items=len(expected), conversations=len({k.split("/")[0] for k in expected}))


# ------------------------------------------------------------------------------------------------ the families

def _no_reference(benchmark: str) -> dict:
    return family([untested(s, benchmark, "neither rag-rerank nor rag covers the benchmark's items", "none") for s in MEMBERS])


def locomo_family(data: dict[str, list[dict]], t_l: float, expected: set | None = None) -> dict:
    """F-L. `expected`: the items every run must cover (default: the reference's run); `t_l` fixed in advance."""
    ref_name = choose_reference({s: (runs[0] if runs else {}) for s, runs in data.items()},
                                expected or set((data.get(REFERENCE) or [{}])[0]))
    if ref_name is None:
        return _no_reference("locomo")
    ref = data[ref_name][0]
    expected = expected or set(ref)
    comps, ok, shifts = [], {}, {}
    for s in MEMBERS:
        runs = data.get(s) or []
        use = complete_ingests(runs, expected)
        if not use:
            comps.append(untested(s, "locomo", f"no ingest covers the {len(expected)} items", ref_name))
            continue
        c = clustered(s, "locomo", locomo_clusters(use, ref, expected), ref_name)
        if c.tested:
            ok[s] = locomo_ingest_ok(c, use, ref, expected, t_l)
            if len(use) < len(runs):
                c.extra["ingests_dropped"] = len(runs) - len(use)
            if len(use) == 2:
                shifts[s] = c.extra["run_level_shift"] = run_level_shift(use, expected)
        comps.append(c)
    return family(comps, ok, T_L_points=round(100 * t_l, 2), items=len(expected))


def longmemeval_family(labels: dict[str, dict[str, bool]], types: dict[str, str], expected: set, name: str = "") -> dict:
    ref_name = choose_reference(labels, expected)
    if ref_name is None:
        return _no_reference("longmemeval")
    ref = {q: labels[ref_name][q] for q in expected}
    comps = []
    for s in MEMBERS:
        if not complete(labels.get(s) or {}, expected):
            have = len(expected & (labels.get(s) or {}).keys())
            comps.append(untested(s, "longmemeval", f"{have} of {len(expected)} questions", ref_name))
        else:
            comps.append(longmemeval(s, {q: labels[s][q] for q in expected}, ref, types, ref_name))
    return family(comps, items=len(expected), pool=name)


def halumem_family(labels: dict[str, dict[str, bool]], expected: set | None = None) -> dict:
    expected = expected or set((labels.get(REFERENCE) or {}))
    ref_name = choose_reference(labels, expected)
    if ref_name is None:
        return _no_reference("halumem")
    comps = []
    for s in MEMBERS:
        if not complete(labels.get(s) or {}, expected):
            have = len(expected & (labels.get(s) or {}).keys())
            comps.append(untested(s, "halumem", f"{have} of {len(expected)} question items", ref_name))
        else:
            comps.append(clustered(s, "halumem", halumem_clusters(labels[s], labels[ref_name], expected), ref_name))
    return family(comps, items=len(expected))


def second_judge(path: str = "results/second-judge-2026-10-11", t_l: float | None = None) -> dict:
    """5.5: every primary comparison recomputed on the second judge's subset under each judge; a comparison whose
    category (the four of 5.2; the borderline flag aside) differs between the judges is judge-sensitive. LoCoMo's T_L
    comes from the full replicate ingests (computed here if not given), not from the subset."""
    import json
    from pathlib import Path
    out = {}
    for bench in ("locomo", "longmemeval", "halumem"):
        f = Path(path) / f"{bench}.jsonl"
        if not f.exists():
            continue
        rows = [json.loads(line) for line in f.read_text().splitlines()]
        correct = (lambda v: v == "Correct") if bench == "halumem" else (lambda v: v is True)
        res = {}
        for judge in ("primary", "second"):
            if bench == "locomo":
                if t_l is None:
                    full = load_locomo()
                    t_l = locomo_threshold({s: full[s] for s in MEMBERS}, set(full[REFERENCE][0]))
                data = {system: [{tuple(r["item"].split(":")): correct(r[judge]) for r in rows if r["system"] == system and r["run"] == pre}
                                 for pre in prefixes] for system, prefixes in LOCOMO_RUNS.items()}
                res[judge] = locomo_family(data, t_l)
            elif bench == "longmemeval":
                labels: dict[str, dict] = defaultdict(dict)
                types = {}
                for r in rows:
                    labels[r["system"]][r["item"]] = correct(r[judge])
                    types[r["item"]] = r["stratum"]
                res[judge] = longmemeval_family(labels, types, set(labels.get(REFERENCE, {})), "second-judge subset")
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
    p.add_argument("--benchmarks", nargs="+", default=["locomo", "longmemeval", "halumem", "beam"])
    p.add_argument("--lme-report", default=LME_REPORT)
    p.add_argument("--second-judge", action="store_true", help="also recompute every family on the second judge's subset (5.5)")
    args = p.parse_args(argv)
    out = {"plan": "docs/vault/Concepts/smbench Analysis Plan.md (fixed dce2efc)", "members": MEMBERS,
           "margin_points": 100 * MARGIN, "resamples": RESAMPLES, "seed": SEED, "families": {}}
    t_l = None
    if "locomo" in args.benchmarks:
        lo = load_locomo()
        expected = set(lo[REFERENCE][0]) if len(lo[REFERENCE][0]) == LOCOMO_N else {k for r in lo.values() for run in r for k in run}
        t_l = locomo_threshold({s: lo[s] for s in MEMBERS}, expected)
        out["families"]["F-L"] = locomo_family(lo, t_l, expected)
    if "longmemeval" in args.benchmarks:
        labels, types, pools = load_longmemeval(args.lme_report)
        everything = pools["pool-120"] | pools.get("draw-4", set())
        out["families"]["F-E"] = longmemeval_family(labels, types, everything, "all questions")
        if "draw-4" in pools:
            out["families"]["F-E (fourth draw alone, confirmatory)"] = longmemeval_family(labels, types, pools["draw-4"], "draw-4")
        out["sensitivity"] = {"S7": {name: longmemeval_family(labels, types, qs, name)                 # each draw alone
                                     for name, qs in pools.items() if name.startswith("draw")}}
    if "halumem" in args.benchmarks:
        hm = load_halumem()
        out["families"]["F-H"] = halumem_family(hm, set(hm[REFERENCE]) if len(hm[REFERENCE]) == HALUMEM_N else None)
    if "beam" in args.benchmarks:
        bm = load_beam()
        out["families"]["F-B"] = beam_family(bm)
        allc = {k.split("/")[0] for k in bm.get(REFERENCE, {})}
        out.setdefault("sensitivity", {})["F-B unseen 18"] = beam_family(bm, convs=allc - BEAM_SEEN)
    if args.second_judge:
        out["second_judge"] = second_judge(t_l=t_l)
    args.out.write_text(json.dumps(out, indent=1))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
