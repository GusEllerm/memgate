"""BEAM scores for judged runs, as the authors report them (src/evaluation/report_results.py at b2da22e), with intervals
and paired tests clustered by conversation.

    python -m smbench.beam.aggregate --runs mem0=beam-2026-10-10-mem0-s0,beam-2026-10-10-mem0-s1 rag=beam-2026-10-10-rag-s0 \\
        [--reference rag-rerank --family hindsight mem0 openviking everos falda] --out reports/beam-2026-10-10.json

Per system, as the authors compute it: for each conversation and ability, the mean of the question scores (event
ordering: tau_norm; every other ability: the mean rubric score with partial credit, `smbench.beam.judge`); each
ability's score is the mean over conversations. The authors' report stops at the ten abilities; `overall` is their
unweighted mean, the single figure BEAM results are quoted as (with two questions per ability in every conversation it
equals the mean over all questions). Unjudged or unreadable rubric items score 0 (counted per system).

Added beside them. The clustering unit is the conversation: its 20 questions are answered from one store built by one
ingest, so they are not independent.
  - per ability and overall: a 95% cluster-robust t interval over conversations (G - 1 df; `ci95_cluster_t`), a 95%
    percentile bootstrap over conversations (`smbench.halumem.aggregate` draws/boot_ci95: 10,000 resamples, seed 0;
    `ci95`) and the per-conversation values. With few clusters the bootstrap runs narrow; the draft analysis plan
    (smbench Analysis Plan, O5) takes the t interval as primary;
  - `event_ordering_rubric_judge` and `overall_rubric_judge_eo`: event ordering scored by the rubric judge instead of
    tau_norm (the authors compute both and report tau_norm), as a sensitivity check; `event_ordering_authors_split`:
    mean tau_norm with blank answer lines kept, as the authors' split counts them (`smbench.beam.judge`);
  - `paired`, every pair of complete systems (exploratory): the overall difference (mean over conversations of the
    per-conversation difference), an exact two-sided sign-flip permutation p over conversations
    (`smbench.locomo.aggregate.sign_flip_p`, all 2^G sign assignments), Holm-adjusted across the pairs, cluster t and
    paired bootstrap intervals; `paired_by_ability`, the same per ability, Holm-adjusted across pairs x abilities;
  - `reference_family`, with `--reference`: each system of `--family` (default: every other system) minus the reference
    on overall, Holm-adjusted over a fixed m = the family's size; a comparison that cannot be made (a system absent,
    missing questions or not fully judged) counts as p = 1 and keeps its place in m (the plan's family F-B, rule R13).
With G conversations no p can fall below 2/2^G (stated in `significance`). A system missing questions (of the
conversations any system answered) or whose judging is unfinished (an unjudged rubric item or alignment) is listed
(`missing`, `incomplete`) and left out of every test: its unfinished items would count as 0.

`--skip-conversations` drops conversations from every system's answers and judgements before anything is computed
(`skipped_conversations` in the report): BEAM conversations 1 and 2 were dropped because Argonne's firewall blocks
their content (D133), after the rag baselines had already answered them; left in, every other system would be missing
their questions and left out of the tests.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

from smbench.beam import data
from smbench.beam.judge import RESULTS, question_scores, read_jsonl
from smbench.halumem.aggregate import RESAMPLES, SEED, boot_ci95, draws
from smbench.locomo.aggregate import T975, holm_adjust, sig, sign_flip_p

# Two-sided 95% Student t quantiles; locomo.aggregate's table with the degrees of freedom BEAM's 20 conversations need.
T975_DF = {**T975, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093}
ROW_SETTINGS = ("answer_prompt", "k", "budget", "as_of")
JUDGE_SETTINGS = ("judge", "question_shown", "prompt_sha256")
SHARED = ("answer_model", "answer_prompt", "budget", "judge", "question_shown", "prompt_sha256")


def conv_order(cid: str):
    return (0, int(cid), "") if cid.isdigit() else (1, 0, cid)


def mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def r4(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def t_interval(xs: list[float]) -> list[float] | None:
    """95% t interval for the mean of per-conversation values (cluster-robust with one value per cluster), G - 1 df."""
    g = len(xs)
    if g < 2:
        return None
    m = sum(xs) / g
    half = T975_DF[max(k for k in T975_DF if k <= g - 1)] * math.sqrt(sum((x - m) ** 2 for x in xs) / (g - 1) / g)
    return [round(m - half, 4), round(m + half, 4)]


def load(runs: list[str]) -> tuple[list[dict], list[dict], dict]:
    """Every answered row and judged record of the runs, and the settings they share (raises if they differ): the answer
    model from each run's settings.json, answer prompt, k, budget and as_of from every row, the judge from every record."""
    rows, records, settings, unjudged = [], [], defaultdict(set), []
    for run in runs:
        d = RESULTS / run
        if not (d / "answers.jsonl").exists():
            raise SystemExit(f"no answers under {d}")
        rows += read_jsonl(d / "answers.jsonl")
        if not (d / "judged.jsonl").exists():
            unjudged.append(run)
        records += read_jsonl(d / "judged.jsonl")
        s = json.loads((d / "settings.json").read_text()) if (d / "settings.json").exists() else {}
        settings["answer_model"].add(json.dumps(s.get("answer_model")))
    for key in ROW_SETTINGS:
        settings[key] = {json.dumps(r.get(key)) for r in rows}
    for key in JUDGE_SETTINGS:
        settings[key] = {json.dumps(r.get(key)) for r in records}
    mixed = {k: sorted(v) for k, v in settings.items() if len(v) > 1}
    if mixed:
        raise SystemExit(f"runs {runs} differ in {mixed}")
    dup = len(rows) - len({r["key"] for r in rows})
    if dup:
        raise SystemExit(f"runs {runs}: {dup} questions answered more than once")
    return rows, records, {**{k: json.loads(next(iter(v))) for k, v in settings.items() if v}, "unjudged_runs": unjudged}


def table(qs: list[dict], field: str = "score") -> dict[str, dict[str, float]]:
    """{ability: {conversation: mean of the conversation's question scores}} (the authors' per-file means)."""
    acc: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for q in qs:
        acc[q["ability"]][q["conversation_id"]].append(q[field])
    return {a: {c: sum(v) / len(v) for c, v in by.items()} for a, by in acc.items()}


def per_conversation_overall(t: dict[str, dict[str, float]]) -> dict[str, float]:
    """Each conversation's mean over the abilities it has."""
    convs = sorted({c for by in t.values() for c in by}, key=conv_order)
    return {c: mean([t[a][c] for a in data.ABILITIES if c in t.get(a, {})]) for c in convs}


def summary(values: dict[str, float], value: float | None = None) -> dict:
    """A score (default: the mean over conversations), its conversation-clustered intervals and the per-conversation values."""
    convs = sorted(values, key=conv_order)
    xs = [values[c] for c in convs]
    return {"score": r4(mean(xs) if value is None else value), "conversations": len(convs),
            "ci95_cluster_t": t_interval(xs),
            "ci95": boot_ci95(xs, [1.0] * len(xs), draws(len(xs), RESAMPLES, SEED)) if xs else None,
            "per_conversation": {c: r4(values[c]) for c in convs}}


def system_report(rows: list[dict], records: list[dict], expected: set[str]) -> tuple[dict, dict]:
    """The system's report and its per-conversation values {outcome: {conversation: value}} for the paired tests."""
    qs = question_scores(rows, records)
    t, tj = table(qs, "score"), table(qs, "llm_judge_score")
    abilities = {a: {**summary(t[a]), "n": sum(q["ability"] == a for q in qs)} for a in data.ABILITIES if a in t}
    overall_conv = per_conversation_overall(t)
    tj_eo = {**t, **({"event_ordering": tj["event_ordering"]} if "event_ordering" in tj else {})}
    eo_judge_conv = per_conversation_overall(tj_eo)
    present = [a for a in data.ABILITIES if a in t]
    eo = [q for q in qs if q["ability"] == "event_ordering"]
    chars = [q["retrieved_chars"] for q in qs if q.get("retrieved_chars") is not None]
    report = {
        "abilities": abilities,
        "overall": {**summary(overall_conv, mean([mean(list(t[a].values())) for a in present])), "abilities": len(present)},
        "event_ordering_rubric_judge": summary(tj["event_ordering"]) if "event_ordering" in tj else None,
        "event_ordering_f1": r4(mean([q["f1"] for q in eo if q.get("f1") is not None])),
        "event_ordering_final_score": r4(mean([q["final_score"] for q in eo if q.get("final_score") is not None])),
        "event_ordering_authors_split": r4(mean([q["tau_norm_authors_split"] for q in eo
                                                 if q.get("tau_norm_authors_split") is not None])),
        "overall_rubric_judge_eo": summary(eo_judge_conv, mean([mean(list(tj_eo[a].values())) for a in present])),
        "questions": len(qs), "missing": sorted(expected - {q["key"] for q in qs}, key=lambda k: (conv_order(k.split("/")[0]), k)),
        "incomplete": sum(not q["complete"] for q in qs), "unjudged_items": sum(q["unjudged"] for q in qs),
        "unreadable_items": sum(q["unreadable"] for q in qs),
        "classifier_unreadable": sum(q.get("classifier_unreadable", 0) for q in eo),
        "tau_undefined": sum(q.get("tau_defined") is False for q in eo),
        "retrieved_chars_mean": round(sum(chars) / len(chars)) if chars else None,
    }
    per_conv = {"overall": overall_conv, **{a: t[a] for a in present}}
    return report, per_conv


def compare(a: str, b: str, va: dict[str, float], vb: dict[str, float], outcome: str,
            resamples: int = RESAMPLES, seed: int = SEED) -> dict:
    """One outcome of two systems on the conversations both have, clustered by conversation (unrounded p under `_p`)."""
    convs = sorted(va.keys() & vb.keys(), key=conv_order)
    diff = [va[c] - vb[c] for c in convs]
    p = sign_flip_p(diff) if convs else 1.0
    return {"systems": [a, b], "outcome": outcome, "conversations": len(convs),
            "first": r4(mean([va[c] for c in convs])), "second": r4(mean([vb[c] for c in convs])), "diff": r4(mean(diff)),
            "diff_ci95_cluster_t": t_interval(diff),
            "diff_ci95": boot_ci95(diff, [1.0] * len(diff), draws(len(diff), resamples, seed)) if convs else None,
            "diff_ci95_method": "paired bootstrap over conversations (diff_ci95_cluster_t: cluster t, G - 1 df)",
            "convs_first_higher": sum(d > 0 for d in diff), "convs_second_higher": sum(d < 0 for d in diff),
            "conv_signflip_p": sig(p), "_p": p}


def holm(family: list[dict]) -> None:
    for c, adj in zip(family, holm_adjust([c.pop("_p") for c in family])):
        c["conv_signflip_p_holm"] = sig(adj)


def reference_family(reference: str, members: list[str], testable: list[str], per_conv: dict) -> dict:
    """Each member minus the reference on overall, Holm over a fixed m: an untestable comparison counts as p = 1."""
    tests = []
    for m in members:
        if m in testable and reference in testable:
            tests.append(compare(m, reference, per_conv[m]["overall"], per_conv[reference]["overall"], "overall"))
        else:
            tests.append({"systems": [m, reference], "outcome": "overall", "tested": False, "conv_signflip_p": 1.0, "_p": 1.0,
                          "note": "not testable (absent, missing questions or judging unfinished): p = 1, kept in m"})
    holm(tests)
    return {"reference": reference, "members": members, "m": len(members), "tests": tests,
            "note": "m is fixed at the family's size; untestable comparisons count as p = 1 (the analysis plan's rule R13)"}


def build(systems: dict[str, tuple[list[str], list[dict], list[dict], dict]], expected: set[str],
          reference: str | None = None, family: list[str] | None = None) -> dict:
    """The report for {name: (runs, rows, records, settings)}; with `reference`, the reference family too."""
    shared = {}
    for key in SHARED:
        vals = {n: s.get(key) for n, (_, _, _, s) in systems.items() if s.get(key) is not None or key not in JUDGE_SETTINGS}
        if len({json.dumps(v) for v in vals.values()}) > 1:
            raise SystemExit(f"systems differ in {key}: {vals}")
        shared[key] = next(iter(vals.values()), None)
    report: dict = {"benchmark": "BEAM 100K (Tavakoli et al., ICLR 2026)", "dataset_sha256": data.SHA256,
                    "conversations": sorted({k.split("/")[0] for k in expected}, key=conv_order), "questions": len(expected),
                    **shared, "k": {n: s.get("k") for n, (_, _, _, s) in systems.items()},
                    "as_of": {n: s.get("as_of") for n, (_, _, _, s) in systems.items()},
                    "runs": {n: runs for n, (runs, _, _, _) in systems.items()},
                    "unjudged_runs": {n: s["unjudged_runs"] for n, (_, _, _, s) in systems.items() if s.get("unjudged_runs")},
                    "overall_is": "the unweighted mean of the ten ability scores, each the mean over conversations of the "
                                  "conversation's mean question score (event ordering: tau_norm), as the authors' report "
                                  "averages them; the authors' report itself lists the ten abilities only",
                    "systems": {}}
    per_conv = {}
    for name, (_, rows, records, _) in systems.items():
        report["systems"][name], per_conv[name] = system_report(rows, records, expected)
    testable = [n for n in systems if not report["systems"][n]["missing"] and not report["systems"][n]["incomplete"]]
    pairs = [(a, b) for i, a in enumerate(testable) for b in testable[i + 1:]]
    primary = [compare(a, b, per_conv[a]["overall"], per_conv[b]["overall"], "overall") for a, b in pairs]
    secondary = [compare(a, b, per_conv[a][o], per_conv[b][o], o) for a, b in pairs for o in data.ABILITIES
                 if o in per_conv[a] and o in per_conv[b]]
    holm(primary)
    holm(secondary)
    report["paired"], report["paired_by_ability"] = primary, secondary
    if reference:
        members = family or [n for n in systems if n != reference]
        report["reference_family"] = reference_family(reference, members, testable, per_conv)
    g = max((s["overall"]["conversations"] for s in report["systems"].values()), default=0)
    report["clustering"] = {"unit": "conversation", "conversations": g,
                            "note": "a conversation's 20 questions are answered from one store built by one ingest, so they "
                                    "are not independent; intervals and tests work on per-conversation values"}
    report["significance"] = {
        "test": "conv_signflip_p: exact two-sided sign-flip permutation over conversations (all 2^G sign assignments of the "
                "per-conversation difference; statistic = the mean difference)",
        "holm_family": (f"`paired` (exploratory): overall, all {len(primary)} pairs of testable systems; `paired_by_ability`: "
                        f"{len(secondary)} pair x ability tests; each family adjusted apart (conv_signflip_p_holm)"
                        + (f"; `reference_family`: {len(report['reference_family']['tests'])} tests against {reference}, "
                           "m fixed" if reference else "")),
        "systems_in_tests": testable,
        "left_out": {n: {"missing": len(s["missing"]), "incomplete": s["incomplete"]}
                     for n, s in report["systems"].items() if n not in testable},
        "min_attainable_p": sig(2 / 2**g) if g else 1.0,
        "intervals": f"ci95_cluster_t / diff_ci95_cluster_t: t over conversations, G - 1 df; ci95 / diff_ci95: percentile "
                     f"bootstrap over conversations ({RESAMPLES} resamples, seed {SEED}); unadjusted; they can disagree with "
                     "the sign-flip test"}
    return report


def drop_conversations(systems: dict, skip: set[str]) -> dict:
    """{name: (runs, rows, records, settings)} without the answers and judgements of the conversations in `skip`."""
    keep = lambda r: str(r.get("conversation_id")) not in skip                            # noqa: E731
    return {n: (runs, [r for r in rows if keep(r)], [r for r in records if keep(r)], settings)
            for n, (runs, rows, records, settings) in systems.items()}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--runs", nargs="+", required=True, help="NAME=RUN[,RUN...]")
    p.add_argument("--reference", help="the reference system of the pre-specified family (the plan: rag-rerank)")
    p.add_argument("--family", nargs="+", help="the systems compared with the reference (default: every other system)")
    p.add_argument("--skip-conversations", nargs="+", default=[], metavar="ID",
                   help="conversation ids left out for every system (BEAM 1 and 2: Argonne's firewall, D133)")
    p.add_argument("--out", type=Path)
    args = p.parse_args(argv)
    systems = {}
    for spec in args.runs:
        name, _, runs = spec.partition("=")
        run_ids = runs.split(",") if runs else [name]
        rows, records, settings = load(run_ids)
        systems[name] = (run_ids, rows, records, settings)
    systems = drop_conversations(systems, set(args.skip_conversations))
    answered = {r["conversation_id"] for _, rows, _, _ in systems.values() for r in rows}
    expected = {q["key"] for c in data.conversations(data.load(), sorted(answered, key=conv_order)) for q in data.questions(c)}
    report = build(systems, expected, args.reference, args.family)
    failed = {}                                     # sessions longer than the model's context, recorded by the runs (D141)
    for name, (run_ids, _, _, _) in systems.items():
        for run in run_ids:
            state = RESULTS / run / "state.json"
            for cid, sessions in (json.loads(state.read_text()).get("failed_sessions", {}) if state.exists() else {}).items():
                failed.setdefault(name, {}).setdefault(cid, {}).update(sessions)
    report["failed_sessions"] = {"note": "sessions a system could not process because they exceed the answer model's context "
                                         "(65,536 tokens); the system was scored with what it stored (D141)", "systems": failed}
    if args.skip_conversations:
        report["skipped_conversations"] = {"ids": args.skip_conversations, "why": "dropped for every system: Argonne's "
                                           "firewall blocks requests carrying their content (D133)"}
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
