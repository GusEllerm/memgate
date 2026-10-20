"""Pool LongMemEval runs (several subsets, several shards) into one report.

    uv run python -m smbench.longmemeval.aggregate --prefixes lme5-2026-10-04 lme5x-2026-10-06 \\
        --subsets datasets/longmemeval/subset-5per-type-seed0.json \\
                  datasets/longmemeval/subset-5per-type-seed1-excluding-5per-type-seed0.json \\
        --systems hindsight mem0 everos=lme5b-2026-10-04-everos,lme5x-2026-10-06-everos ... --out reports/...

A system is NAME (its runs are PREFIX-NAME-s* for every prefix) or NAME=RUN[,RUN...] (the runs RUN-s*, for a
system whose runs were named otherwise, e.g. a re-ingest or a re-answer). Every question of the subsets must be
answered once per system, by runs with one answer model, one judge model, one k and one budget; a missing
question is listed under `missing` and the system is left out of the pairs. Scores have the shape of
`smbench.longmemeval.run.summarise`, keyed by the benchmark's category names for the site, with Wilson
intervals. Each question is its own store, so questions are independent (the clustering unit is the question,
`clustering` in the report): pairs get an exact McNemar test, a paired bootstrap over questions for the difference,
and Holm-adjusted p values across all pairs. The Holm family (`holm_family`) is every pair of complete systems,
variants such as hindsight-nodate included; Holm runs on the unrounded p values, stored to 6 significant digits.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from smbench.locomo.aggregate import holm_adjust, mcnemar, sig, wilson
from smbench.longmemeval import data
from smbench.longmemeval.run import summarise

RESULTS = Path("results/longmemeval")
NAMES = {"overall": "overall", "single-session-user": "single-session user", "single-session-assistant": "single-session assistant",
         "single-session-preference": "preference", "multi-session": "multi-session", "temporal-reasoning": "temporal",
         "knowledge-update": "knowledge update", "abstention": "abstention"}


def runs_of(spec: str, prefixes: list[str]) -> tuple[str, list[str]]:
    name, _, runs = spec.partition("=")
    return name, runs.split(",") if runs else [f"{p}-{name}" for p in prefixes]


def load(runs: list[str]) -> tuple[list[dict], dict]:
    """Every answered row of the runs' shards, and the settings they share (raises if they differ)."""
    rows, settings = [], {}
    for run in runs:
        dirs = sorted(RESULTS.glob(f"{run}-s*")) or ([RESULTS / run] if (RESULTS / run).exists() else [])
        if not dirs:
            raise SystemExit(f"no runs named {run}-s* under {RESULTS}")
        for d in dirs:
            if (d / "answers.jsonl").exists():
                rows += [json.loads(line) for line in (d / "answers.jsonl").read_text().splitlines() if line.strip()]
            if (d / "summary.json").exists():
                s = json.loads((d / "summary.json").read_text())
                for key in ("answer_model", "judge_model", "k"):
                    settings.setdefault(key, set()).add(s.get(key))
    settings["budget"] = {r.get("budget") for r in rows}
    mixed = {k: sorted(map(str, v)) for k, v in settings.items() if len(v) > 1}
    if mixed:
        raise SystemExit(f"runs {runs} differ in {mixed}")
    return rows, {k: next(iter(v)) for k, v in settings.items() if v}


def system_report(rows: list[dict], expected: set[str]) -> dict:
    scores = {}
    for key, s in summarise(rows).items():
        if key == "task_averaged":
            continue
        group = rows if key == "overall" else [r for r in rows if (r["abstention"] if key == "abstention" else r["question_type"] == key)]
        k = sum(r["correct"] is True for r in group)
        scores[NAMES[key]] = {"n": s["n"], "judge_accuracy": s["accuracy"], "unjudged": s["unjudged"], "ci95": list(wilson(k, s["n"]))}
    per_type = [scores[NAMES[t]]["judge_accuracy"] for t in data.TYPES if NAMES[t] in scores]
    chars = [int(r["retrieved_chars"]) for r in rows if r.get("retrieved_chars") is not None]
    return {"scores": scores, "per_conversation": {},
            "task_averaged": round(sum(per_type) / len(per_type), 4) if per_type else None,
            "retrieved_chars_mean": round(sum(chars) / len(chars)) if chars else None,
            "missing": sorted(expected - {r["question_id"] for r in rows})}


def paired(a: list[dict], b: list[dict], resamples: int = 10_000, seed: int = 0) -> dict:
    ka = {r["question_id"]: r["correct"] is True for r in a}
    kb = {r["question_id"]: r["correct"] is True for r in b}
    keys = sorted(set(ka) & set(kb))
    d = [int(ka[k]) - int(kb[k]) for k in keys]
    rng = random.Random(seed)
    boot = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(resamples))
    q = lambda p: round(boot[min(len(boot) - 1, int(p * len(boot)))], 4)
    only_a, only_b = d.count(1), d.count(-1)
    return {"n": len(keys), "only_first_correct": only_a, "only_second_correct": only_b, "mcnemar_p": sig(mcnemar(only_a, only_b)),
            "diff": round(sum(d) / len(d), 4), "diff_ci95": [q(0.025), q(0.975)], "diff_ci95_method": "paired bootstrap over questions"}


def holm(pairs: list[dict]) -> None:
    """Holm's step-down adjustment of the McNemar p values across all `pairs`, in place (`mcnemar_p_holm`). It runs on
    the unrounded p (recomputed from the discordant counts; `mcnemar_p` itself is rounded for display)."""
    raw = [mcnemar(p["only_first_correct"], p["only_second_correct"]) if "only_first_correct" in p else p["mcnemar_p"] for p in pairs]
    for p, adj in zip(pairs, holm_adjust(raw)):
        p["mcnemar_p_holm"] = sig(adj)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prefixes", nargs="+", required=True)
    p.add_argument("--subsets", nargs="+", type=Path, required=True)
    p.add_argument("--systems", nargs="+", required=True, help="NAME or NAME=RUN[,RUN...]")
    p.add_argument("--out", type=Path)
    args = p.parse_args()

    expected = {qid for s in args.subsets for qid in json.loads(s.read_text())["question_ids"]}
    loaded = {}
    for spec in args.systems:
        name, runs = runs_of(spec, args.prefixes)
        rows, settings = load(runs)
        dup = len(rows) - len({r["question_id"] for r in rows})
        if dup:
            raise SystemExit(f"{name}: {dup} questions answered more than once in {runs}")
        loaded[name] = (rows, settings, runs)
    shared = {k: {n: s.get(k) for n, (_, s, _) in loaded.items()} for k in ("answer_model", "judge_model", "budget")}
    for k, v in shared.items():
        if len(set(map(str, v.values()))) > 1:
            raise SystemExit(f"systems differ in {k}: {v}")
    types = {x["question_id"]: x["question_type"] for x in data.load() if x["question_id"] in expected}
    per_type = {t: sum(v == t for v in types.values()) for t in sorted(set(types.values()))}
    overall_is = ("type-balanced (the subsets draw equally per type), not LongMemEval's official mix; prefer task_averaged"
                  if len(set(per_type.values())) == 1 else
                  f"not balanced by type ({', '.join(f'{t} {n}' for t, n in per_type.items())}: the data set runs out of some types): "
                  "overall weights each question equally, task_averaged each type equally; prefer task_averaged")
    report = {"prefixes": args.prefixes, "subsets": [str(s) for s in args.subsets], "questions": len(expected),
              "overall_is": overall_is,
              "significance": "exact McNemar, Holm-adjusted across all pairs (mcnemar_p_holm); diff_ci95 is a paired bootstrap, unadjusted",
              **{k: next(iter(v.values())) for k, v in shared.items()},
              "k": {n: s.get("k") for n, (_, s, _) in loaded.items()},
              "runs": {n: runs for n, (_, _, runs) in loaded.items()},
              "systems": {n: system_report(rows, expected) for n, (rows, _, _) in loaded.items()}}
    complete = [n for n in loaded if not report["systems"][n]["missing"]]
    pairs = [{"systems": [a, b], **paired(loaded[a][0], loaded[b][0])} for i, a in enumerate(complete) for b in complete[i + 1:]]
    holm(pairs)
    report["paired"] = pairs
    report["clustering"] = {"unit": "question", "note": "each question is its own store (one ingest per question), so questions are independent"}
    report["holm_family"] = {"tests": len(pairs), "systems": complete,
                             "note": "every pair of complete systems, variants included; a system with missing questions is left out "
                                     "of the pairs and of the family"}
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
