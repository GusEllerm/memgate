"""Build the benchmark results page.

    uv run python -m smbench.site.build        # writes site/build/smbench.html
    uv run python -m smbench.site.build --template site/template-v2.html --out site/build/smbench-v2.html

Inputs: site/registry.json (systems, variants, benchmarks, runs, published results, protocol, change log,
glossary) and the run reports it names (reports/*.json). Output: one HTML file with the data embedded,
published as the benchmark artifact. To add a memory system or benchmark, edit the registry; to add
results, add a report and a run entry; then rebuild and republish to the same artifact URL.

The page shows data and how it was produced, not conclusions. What this module guarantees:
- percentages are computed once, from the number graded correct and the number asked
  (k = round(accuracy × n) when a report stores only the accuracy, which it does to 4 decimals, so k is exact);
- every system keeps the registry's order, never a report's (reports list systems by score);
- report keys "system@prefix" map to the system before the "@", unless a registry `variants` entry
  maps them to a variant (e.g. FALDA's science profile); two keys landing on one system is an error;
- paired comparisons are kept in either report form (a list of pairs, or one dict), oriented by registry order.

The redesigned page (site/template-v2.html, whose placeholder is __DATA_V2__) is built by `page_data_v2`: the same
data with the registry's "v2" key merged over it (system groups, plain benchmark introductions, conditions with the
variants they also apply to, characters per question, HaluMem, glossary and protocol edits), HaluMem reports
(`normalise_halumem`) and provenance (report hashes and git state). `page_data` drops the "v2" key, so the current
page is unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]          # benchmark/
SITE = ROOT / "site"
TEMPLATE = SITE / "template.html"
OUT = SITE / "build" / "smbench.html"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - r) / d, (c + r) / d)


def pct(x: float | None) -> float | None:
    """A fraction as a percentage, rounded once to one decimal."""
    return None if x is None else round(100 * x, 1)


def count(acc: float | None, n: int | None, k: int | None = None) -> int | None:
    """Questions graded correct: the report's count if it has one, else accuracy × n when that is a whole count."""
    if k is not None or acc is None or not n:
        return k
    k = round(acc * n)
    return k if abs(k / n - acc) <= 6e-5 else None      # accuracies are stored to 4 decimals


def cell(acc: float | None, n: int | None, k: int | None = None, ci: list | None = None, f1: float | None = None) -> dict:
    k = count(acc, n, k)
    if k is not None:
        lo, hi = wilson(k, n)
        return {"k": k, "n": n, "pct": pct(k / n), "ci": [pct(lo), pct(hi)], "f1": f1}
    return {"k": None, "n": n, "pct": pct(acc), "ci": [pct(ci[0]), pct(ci[1])] if ci else None, "f1": f1}


def _score(s: dict) -> dict:
    return cell(s.get("judge_accuracy"), s.get("n"), s.get("correct"), s.get("ci95"), s.get("f1"))


def system_id(key: str, variants: list[dict]) -> str:
    for v in variants:
        if key.startswith(v["match"]):
            return v["system"]
    return key.split("@")[0]


def pairs(raw, resolve, rank, n_default: int | None) -> list[dict]:
    """Paired comparisons from a report, as a list oriented so that A comes before B in the registry."""
    if isinstance(raw, dict):           # one pair, or a mapping of pairs
        raw = [raw] if "systems" in raw else list(raw.values())
    entries = raw if isinstance(raw, list) else []
    out = []
    for e in entries:
        names = e.get("systems") if isinstance(e, dict) else None
        if not names or len(names) != 2:
            continue
        a, b = (resolve(x) for x in names)
        oa, ob, n = e.get("only_first_correct"), e.get("only_second_correct"), e.get("n") or n_default
        ca, cb = e.get("convs_first_better"), e.get("convs_second_better")
        diff, ci = e.get("diff"), e.get("diff_ci95")
        if rank(b) < rank(a):
            a, b, oa, ob, ca, cb = b, a, ob, oa, cb, ca
            diff = None if diff is None else -diff
            ci = None if not ci else [-ci[1], -ci[0]]
        exact = oa is not None and ob is not None and n
        out.append({"a": a, "b": b, "n": n, "only_a": oa, "only_b": ob,
                    "diff": pct((oa - ob) / n) if exact else pct(diff),
                    "ci": [pct(ci[0]), pct(ci[1])] if ci else None, "method": e.get("diff_ci95_method"),
                    "p": e.get("mcnemar_p"), "p_holm": e.get("mcnemar_p_holm"),
                    "p_cluster": e.get("conv_signflip_p"), "p_cluster_holm": e.get("conv_signflip_p_holm"),
                    "units_a": ca, "units_b": cb,
                    "conversations": e.get("conversations"), "note": e.get("note")})
    return sorted(out, key=lambda p: (rank(p["a"]), rank(p["b"])))


def normalise(run: dict, benchmark: dict, variants: list[dict] | None = None, order: dict[str, int] | None = None) -> dict:
    report = json.loads((ROOT / run["report"]).read_text())
    variants, order = variants or [], order or {}
    rank = lambda sid: order.get(sid, len(order))                         # noqa: E731
    by_name = {c["name"].lower(): str(c["id"]) for c in benchmark.get("categories", [])}
    conv_n = benchmark.get("conversation_questions", {})
    if run["format"] == "aggregate":
        ids: dict[str, str] = {}
        for key in report["systems"]:
            sid = system_id(key, variants)
            if sid in ids.values():
                clash = next(k for k, v in ids.items() if v == sid)
                raise ValueError(f"run {run['id']}: report keys {clash!r} and {key!r} both map to {sid!r}; add a registry variant")
            ids[key] = sid
        systems = {ids[k]: (v["scores"], v.get("per_conversation") or {}) for k, v in report["systems"].items()}
        raw_paired = report.get("paired")
    elif run["format"] == "beam":
        return normalise_beam(report, run, variants, rank)
    elif run["format"] == "pilot":
        ids = {sid: sid for sid in ("hindsight", "mem0") if sid in report}
        systems = {sid: (report[sid]["scores"], {}) for sid in ids}
        p = report.get("paired") or {}
        raw_paired = {"systems": ["hindsight", "mem0"], "n": report.get("questions"), "only_first_correct": p.get("hindsight_only_correct"),
                      "only_second_correct": p.get("mem0_only_correct"), "mcnemar_p": p.get("mcnemar_exact_p")}
    else:
        raise ValueError(f"unknown report format {run['format']!r} for run {run['id']}")
    out = {}
    for sid, (scores, per_conv) in systems.items():
        cats = {by_name[k]: _score(v) for k, v in scores.items() if k in by_name}
        convs = {cv: cell(v.get("judge_accuracy", v.get("accuracy")), v.get("n") or conv_n.get(cv), v.get("correct")) if isinstance(v, dict)
                 else cell(v, conv_n.get(cv)) for cv, v in per_conv.items()}
        out[sid] = {"overall": _score(scores["overall"]), "categories": cats, "per_conversation": convs,
                    "abstention": _score(scores["abstention"]) if "abstention" in scores else None}    # LongMemEval: within the types
    n_default = next(iter(out.values()))["overall"]["n"] if out else None
    return {"systems": out, "order": sorted(out, key=lambda s: (rank(s), s)), "paired": pairs(raw_paired, lambda x: ids.get(x) or system_id(x, variants), rank, n_default)}


def _beam_cell(v: dict | float | None, n: int | None) -> dict | None:
    """A BEAM score (a mean of graded items, 0 to 1) in percent with its 95% cluster-robust t interval over
    conversations; never a count, so no Wilson interval."""
    if v is None:
        return None
    if not isinstance(v, dict):
        return {"k": None, "n": n, "pct": pct(v), "ci": None, "f1": None}
    ci = v.get("ci95_cluster_t")
    return {"k": None, "n": n, "pct": pct(v["score"]), "ci": [pct(ci[0]), pct(ci[1])] if ci else None, "f1": None}


def normalise_beam(report: dict, run: dict, variants: list[dict], rank) -> dict:
    """A BEAM report (`smbench.beam.aggregate`): per system the overall and the ten abilities as the authors score
    them, with conversation-clustered intervals, and the per-conversation overall; the paired tests with the
    cluster-robust t interval (the analysis plan's primary for few clusters, O5) and the conversation sign-flip test."""
    ids = {key: system_id(key, variants) for key in report["systems"]}
    convs = report.get("conversations") or []
    per_ability = max(1, report.get("questions", 0) // max(1, len(convs)) // 10) * len(convs)   # 2 a conversation
    out = {}
    for key, s in report["systems"].items():
        out[ids[key]] = {"overall": _beam_cell(s["overall"], s.get("questions")),
                         "categories": {a: _beam_cell(v, per_ability) for a, v in s["abilities"].items()},
                         "per_conversation": {cv: _beam_cell(v, 20) for cv, v in (s["overall"].get("per_conversation") or {}).items()},
                         "abstention": None}
    raw = [{**e, "diff_ci95": e.get("diff_ci95_cluster_t"), "diff_ci95_method": "cluster-robust t over conversations (G − 1 df)",
            "convs_first_better": e.get("convs_first_higher"), "convs_second_better": e.get("convs_second_higher"), "n": None}
           for e in report.get("paired") or []]
    return {"systems": out, "order": sorted(out, key=lambda x: (rank(x), x)),
            "paired": pairs(raw, lambda x: ids.get(x) or system_id(x, variants), rank, None)}


def axes(registry: dict, results: dict) -> dict[str, list[float]]:
    """One x range per benchmark, in percent, covering every interval in every view of it (to the nearest 10)."""
    out = {}
    for b in registry["benchmarks"]:
        if b.get("axis"):
            out[b["id"]] = b["axis"]
            continue
        ends = [e for r in registry["runs"] if r["benchmark"] == b["id"] and r["id"] in results
                for s in results[r["id"]]["systems"].values() for c in [s["overall"], *s["categories"].values()]
                for e in (c["ci"] or [c["pct"]] if c["pct"] is not None else [])]
        if ends:
            out[b["id"]] = [max(0.0, math.floor(min(ends) / 10) * 10.0), min(100.0, math.ceil(max(ends) / 10) * 10.0)]
    return out


def page_data() -> dict:
    registry = json.loads((SITE / "registry.json").read_text())
    registry.pop("v2", None)                    # the redesigned page's additions (page_data_v2), not this page's data
    benchmarks = {b["id"]: b for b in registry["benchmarks"]}
    order = {s["id"]: i for i, s in enumerate(registry["systems"])}
    variants = registry.get("variants", [])
    results = {r["id"]: normalise(r, benchmarks[r["benchmark"]], variants, order) for r in registry["runs"] if r.get("report")}
    return {**registry, "results": results, "order": order, "axes": axes(registry, results)}


# --- the redesigned page (site/template-v2.html) -------------------------------------------------------------------

HM_STAGE1 = ("recall(all)", "weighted_recall(all)", "target_accuracy(all)", "interference_accuracy(all)")
HM_LABELS = {"update": ("Correct", "Hallucination", "Omission", "Other"), "question": ("Correct", "Hallucination", "Omission")}


def _num(x: float) -> int | float:
    """A count as a report gives it: whole counts as int, HaluMem's weighted (half-credit) sums as they are."""
    return int(x) if float(x).is_integer() else round(float(x), 4)


def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _file_state(path: str) -> dict:
    """Provenance of a file the page is built from: its SHA-256 (first 12 hex) and whether it is committed as read."""
    st = _git("status", "--porcelain", "--", path)
    git = "unknown" if st is None else "committed" if st == "" else "not committed (untracked)" if st.startswith("??") else "changed since the last commit"
    return {"path": path, "sha256": hashlib.sha256((ROOT / path).read_bytes()).hexdigest()[:12], "git": git}


def _add(entries: list[dict], adds: list[dict], key: str = "id") -> list[dict]:
    """Base entries plus the overlay's additions; an addition whose key is already in the base is merged into it
    (overlay fields win), so an entry can move to the base registry without appearing twice."""
    out = [dict(e) for e in entries]
    index = {e.get(key): i for i, e in enumerate(out)}
    for a in adds:
        if a.get(key) in index:
            out[index[a[key]]].update(a)
        else:
            out.append(dict(a))
    return out


def _merge(entries: list[dict], patch: dict) -> list[dict]:
    """Registry entries with the v2 overlay's fields for their id added (or replaced)."""
    return [{**e, **patch.get(e["id"], {})} for e in entries]


def _ordered_systems(systems: list[dict], groups: list[dict]) -> list[dict]:
    """One order everywhere: by group (the overlay's `groups` order), registry order within a group, each variant
    directly after its parent."""
    rank = {g["id"]: i for i, g in enumerate(groups)}
    parents = sorted((s for s in systems if not s.get("parent")), key=lambda s: rank.get(s.get("group"), len(rank)))
    out = [x for s in parents for x in [s, *(v for v in systems if v.get("parent") == s["id"])]]
    if sorted(s["id"] for s in out) != sorted(s["id"] for s in systems):
        raise ValueError("a variant's parent is not in the registry")
    return out


def _rate(r: dict | None) -> dict | None:
    """A HaluMem rate from its per-user numerators and denominators: pooled and rounded once, with the report's
    user-bootstrap interval and each user's own rate."""
    if not r:
        return None
    k, n = sum(r["num"]), sum(r["den"])
    return {"k": _num(k), "n": _num(n), "pct": pct(k / n) if n else None, "ci": [pct(x) for x in r["ci95"]],
            "users": [[_num(a), _num(b), pct(a / b) if b else None] for a, b in zip(r["num"], r["den"])]}


def _outcomes(counts: dict, n: int, labels: tuple) -> list[dict]:
    """Every verdict of a HaluMem stage, as segments that sum to n: the authors' labels, then the rest (a label
    outside their set, or unreadable), which their code counts against every rate."""
    segs = [{"label": lab, "k": counts.get(lab, 0), "n": n, "pct": pct(counts.get(lab, 0) / n)} for lab in labels]
    rest = {lab: k for lab, k in counts.items() if lab not in labels}
    if sum(s["k"] for s in segs) + sum(rest.values()) != n:
        raise ValueError(f"verdict counts {counts} do not sum to {n}")
    return segs + [{"label": "rest", "k": sum(rest.values()), "n": n, "pct": pct(sum(rest.values()) / n), "detail": rest}]


def hm_pairs(report: dict, resolve, rank) -> list[dict]:
    """HaluMem's paired tests (system pair x outcome), oriented by registry order. The difference is recomputed from
    the per-user sums when both systems have every item (as the report's statistic is), so it is rounded once; the
    interval bounds are the report's (stored to 4 decimals), here only converted to percent and rounded to one decimal."""
    out = []
    for e in report.get("paired") or []:
        ka, kb = e["systems"]
        a, b = resolve(ka), resolve(kb)
        ra, rb = (report["systems"][k]["by_user"]["rates"].get(e["outcome"]) for k in (ka, kb))
        diff = e.get("diff")
        if ra and rb and ra["den"] == rb["den"]:
            diff = sum(ra["num"]) / sum(ra["den"]) - sum(rb["num"]) / sum(rb["den"])
        ci, ua, ub, oa, ob = e.get("diff_ci95"), e.get("users_first_higher"), e.get("users_second_higher"), e.get("only_first"), e.get("only_second")
        if rank(b) < rank(a):
            a, b, ua, ub, oa, ob = b, a, ub, ua, ob, oa
            diff = None if diff is None else -diff
            ci = None if not ci else [-ci[1], -ci[0]]
        out.append({"a": a, "b": b, "outcome": e["outcome"], "n": e.get("n"), "users": e.get("users"), "diff": pct(diff),
                    "ci": [pct(ci[0]), pct(ci[1])] if ci else None, "method": e.get("diff_ci95_method"),
                    "users_a": ua, "users_b": ub, "only_a": oa, "only_b": ob,
                    "p": e.get("user_signflip_p"), "p_holm": e.get("user_signflip_p_holm")})
    outcomes = (report.get("significance") or {}).get("outcomes") or []
    pos = lambda o: outcomes.index(o) if o in outcomes else len(outcomes)               # noqa: E731
    return sorted(out, key=lambda p: (pos(p["outcome"]), rank(p["a"]), rank(p["b"])))


def normalise_halumem(run: dict, variants: list[dict], order: dict[str, int]) -> dict:
    """A HaluMem report: per system the three stages (stored, updates, questions) from its per-user counts, every
    verdict, the per-type and per-user rates; the paired tests; the clustering and the Holm family as stated."""
    report = json.loads((ROOT / run["report"]).read_text())
    rank = lambda sid: order.get(sid, len(order))                                       # noqa: E731
    ids: dict[str, str] = {}
    for key in report["systems"]:
        sid = system_id(key, variants)
        if sid in ids.values():
            raise ValueError(f"run {run['id']}: two report keys map to {sid!r}; add a registry variant")
        ids[key] = sid
    users = None
    systems = {}
    for key, s in report["systems"].items():
        bu = s["by_user"]
        if users is not None and bu["users"] != users:
            raise ValueError(f"run {run['id']}: {key} lists different users")
        users, rates, qa = bu["users"], bu["rates"], s["question_answering"]
        systems[ids[key]] = {
            "runs": s.get("runs", []), "accuracy_sample": s.get("accuracy_sample"),
            "judged": s["extraction"].get("extracted_judged"), "target_memories": s["extraction"].get("target_memories"),
            "stage1": {m: _rate(rates.get(f"extraction/{m}")) for m in HM_STAGE1},
            "update": {"n": s["update"]["n"], "outcomes": _outcomes(s["label_counts"]["update"], s["update"]["n"], HM_LABELS["update"]),
                       "rates": {o: _rate(rates.get(f"update/{o}(all)")) for o in ("correct", "hallucination", "omission")}},
            "questions": {"n": qa["n"], "outcomes": _outcomes(s["label_counts"]["question"], qa["n"], HM_LABELS["question"]),
                          "rates": {o: _rate(rates.get(f"question_answering/{o}(all)")) for o in ("correct", "hallucination", "omission")},
                          "by_type": {t: _rate(rates.get(f"question_answering/by_type/{t}/correct")) for t in qa.get("by_type", {})}},
            "notes": s.get("notes", [])}
    types = list(next(iter(report["systems"].values()))["question_answering"].get("by_type", {}))
    return {"format": "halumem", "systems": systems, "order": sorted(systems, key=lambda s: (rank(s), s)), "users": users or [],
            "types": types, "paired": hm_pairs(report, lambda k: ids.get(k) or system_id(k, variants), rank),
            "meta": {k: report[k] for k in ("clustering", "significance") if k in report}}


def normalise_v2(run: dict, benchmark: dict, variants: list[dict], order: dict[str, int]) -> dict:
    """`normalise`, plus what the redesigned page shows beside each system: characters per question, unjudged answers,
    the result runs it was built from, and the report's statements on clustering and multiple testing."""
    if run["format"] == "halumem":
        return normalise_halumem(run, variants, order)
    res = normalise(run, benchmark, variants, order)
    res["format"], res["meta"] = run["format"], {}
    if run["format"] == "beam":
        report = json.loads((ROOT / run["report"]).read_text())
        for key, v in report["systems"].items():
            s = res["systems"][system_id(key, variants)]
            s["chars"], s["runs"], s["missing"] = v.get("retrieved_chars_mean"), report["runs"].get(key, []), v.get("missing") or []
            s["unjudged"] = v.get("unjudged_items") or 0
            s["failed_sessions"] = (report.get("failed_sessions") or {}).get("systems", {}).get(key, {})
        res["meta"] = {k: report[k] for k in ("clustering", "significance", "reference_family", "skipped_conversations",
                                              "failed_sessions", "budget", "k", "answer_model", "judge", "conversations", "questions")
                       if k in report}
        res["meta"]["judge_model"] = report.get("judge")           # the provenance rows read judge_model
        return res
    if run["format"] != "aggregate":
        return res
    report = json.loads((ROOT / run["report"]).read_text())
    chars, prefix = run.get("chars_per_question") or {}, report.get("prefix")
    for key, v in report["systems"].items():
        s = res["systems"][system_id(key, variants)]
        s["unjudged"] = v["scores"]["overall"].get("unjudged")
        s["chars"] = v["retrieved_chars_mean"] if v.get("retrieved_chars_mean") is not None else chars.get(system_id(key, variants))
        s["missing"] = v.get("missing") or []
        if report.get("runs"):
            s["runs"] = report["runs"].get(key) or []
        elif benchmark["id"] == "locomo" and prefix:              # aggregate.py reads results/locomo/<prefix>-<system>-conv-*
            name, _, own = key.partition("@")
            s["runs"] = [f"{own or prefix}-{name}"]
    # the report's `overall_is` is left out: the registry states how the overall is computed (benchmark settings)
    res["meta"] = {k: report[k] for k in ("clustering", "significance", "holm_family", "budget", "k", "answer_model", "judge_model",
                                          "prefix", "prefixes", "subsets", "questions") if k in report}
    return res


def ingests(first: dict, second: dict) -> dict:
    """The same systems ingested twice: both ingests overall and per conversation, and the change in points from the
    counts (second minus first)."""
    out = {}
    for sid in second["order"]:
        if sid not in first["systems"]:
            continue
        a, b = first["systems"][sid], second["systems"][sid]
        rows = [("overall", a["overall"], b["overall"])] + [(cv, a["per_conversation"].get(cv), b["per_conversation"].get(cv))
                                                            for cv in sorted(b["per_conversation"])]
        out[sid] = [{"key": key, "first": x, "second": y,
                     "diff": pct((y["k"] - x["k"]) / y["n"]) if x and y and x.get("k") is not None and y.get("k") is not None and x["n"] == y["n"] else None}
                    for key, x, y in rows]
    return out


def diff_axes(runs: list[dict], results: dict) -> dict[str, list[float]]:
    """One symmetric range (points) per benchmark for paired differences, covering every interval in its views."""
    out = {}
    for b in sorted({r["benchmark"] for r in runs}):
        ends = [abs(e) for r in runs if r["benchmark"] == b and r["id"] in results and results[r["id"]]["format"] != "halumem"
                for p in results[r["id"]]["paired"] for e in (p["ci"] or [p["diff"]] if p["diff"] is not None else [])]
        if ends:
            m = max(5, math.ceil(max(ends) / 5) * 5)
            out[b] = [-float(m), float(m)]
    return out


def conditions_v2(conditions: list[dict], systems: list[dict], ran_on: dict[str, set[str]] | None = None) -> list[dict]:
    """The overlay's conditions numbered C1, C2, … in order. A condition on a system also applies to that system's
    variants, unless its `not_for` lists them or the variant has no run on the condition's benchmark (`ran_on`:
    system id -> benchmarks it is shown or expected on); `applies_to` holds every system id the condition is shown
    beside ("all" for a condition on every system, which is listed in Methods only)."""
    variants: dict[str, list[str]] = {}
    for s in systems:
        if s.get("parent"):
            variants.setdefault(s["parent"], []).append(s["id"])
    out = []
    for i, c in enumerate(conditions, 1):
        sid, skip, bench = c["system"], set(c.get("not_for", [])), c["benchmark"]
        unknown = skip - set(variants.get(sid, []))
        if unknown:
            raise ValueError(f"condition C{i}: not_for names {sorted(unknown)}, which are not variants of {sid!r}")
        ran = (lambda v: True) if ran_on is None or bench == "all" else (lambda v: bench in ran_on.get(v, set()))
        applies = "all" if sid == "all" else [sid, *(v for v in variants.get(sid, []) if v not in skip and ran(v))]
        out.append({"id": f"C{i}", **c, "applies_to": applies})
    return out


def _by_key(entries: list, edits: list, key) -> list:
    """Entries with each edit replacing the entry of the same key in place, or appended when the key is new."""
    out, index = list(entries), {key(e): i for i, e in enumerate(entries)}
    for e in edits:
        if key(e) in index:
            out[index[key(e)]] = e
        else:
            index[key(e)] = len(out)
            out.append(e)
    return out


def page_data_v2() -> dict:
    registry = json.loads((SITE / "registry.json").read_text())
    v2 = registry.pop("v2")
    systems = _ordered_systems(_merge(_add(registry["systems"], v2.get("systems_add", [])), v2.get("systems", {})), v2["groups"])
    variants = _add(registry.get("variants", []), v2.get("variants_add", []), key="match")
    benchmarks = _merge(registry["benchmarks"], v2.get("benchmarks", {}))
    runs = _merge(_add(registry["runs"], v2.get("runs_add", [])), v2.get("runs", {}))
    order = {s["id"]: i for i, s in enumerate(systems)}
    bmap = {b["id"]: b for b in benchmarks}
    results = {r["id"]: normalise_v2(r, bmap[r["benchmark"]], variants, order) for r in runs if r.get("report")}
    for r in runs:
        if r.get("compare_to"):
            results[r["id"]]["ingests"] = ingests(results[r["compare_to"]], results[r["id"]])
    change_log = [dict(c) for c in registry["change_log"]]
    for edit in v2.get("change_log_edits", []):
        hits = [c for c in change_log if edit["match"] in c["text"]]
        if len(hits) != 1:
            raise ValueError(f"change_log_edits: {edit['match'][:40]!r} matches {len(hits)} entries")
        hits[0]["text"] = edit["text"]
    notes = v2.get("report_notes", {})
    shown: dict[str, list[str]] = {}
    for r in runs:
        if r.get("report"):
            shown.setdefault(r["report"], []).append(r["id"])
    reports = []
    for path in sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "reports").glob("*.json")):
        note = notes.get(path) or next((t for k, t in notes.items() if "/" not in k and Path(path).name.startswith(k)), None)
        reports.append({**_file_state(path), "runs": shown.get(path, []), "note": note})
    ran_on: dict[str, set[str]] = {}                     # system id -> benchmarks it has results on or is expected on
    for r in runs:
        for sid in [*(results[r["id"]]["systems"] if r["id"] in results else []), *r.get("expected", [])]:
            ran_on.setdefault(sid, set()).add(r["benchmark"])
    protocol = [dict(p) for p in registry["protocol"]]
    for label, value in v2.get("protocol_edits", {}).items():
        hits = [p for p in protocol if p["label"] == label]
        if len(hits) != 1:
            raise ValueError(f"protocol_edits: {label!r} matches {len(hits)} entries")
        hits[0]["value"] = value
    extras = {k: v for k, v in v2.items() if k not in {"systems", "systems_add", "variants_add", "benchmarks", "runs", "runs_add",
                                                      "change_log_edits", "report_notes", "published", "glossary_add",
                                                      "protocol_edits", "conditions", "_note"}}
    return {**registry, **extras, "status": v2.get("status", registry["status"]), "protocol": protocol,
            "systems": systems, "variants": variants, "benchmarks": benchmarks, "runs": runs, "change_log": change_log,
            "published": [{**p, **v2.get("published", {}).get(p["source"], {})} for p in registry["published"]],
            "glossary": _by_key(registry["glossary"], v2.get("glossary_add", []), key=lambda g: g[0]),   # same term: replaced
            "conditions": conditions_v2(v2.get("conditions", []), systems, ran_on),
            "results": results, "order": order, "axes": axes({"benchmarks": benchmarks, "runs": runs}, results),
            "diff_axes": diff_axes(runs, results), "reports": reports,
            "build": {"commit": _git("rev-parse", "--short", "HEAD"), "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
                      "registry": _file_state("site/registry.json")}}


def _embed(data: dict) -> str:
    return json.dumps(data).replace("</", "<\\/")


def build(out: Path = OUT, template: Path = TEMPLATE) -> Path:
    """Write the page. The template's placeholder picks its data: __DATA_V2__ the redesigned page's (page_data_v2),
    __DATA__ the current page's (page_data)."""
    html = Path(template).read_text()
    html = html.replace("__DATA_V2__", _embed(page_data_v2())) if "__DATA_V2__" in html else html.replace("__DATA__", _embed(page_data()))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


def main(argv: list[str] | None = None) -> Path:
    p = argparse.ArgumentParser(description="Build the benchmark results page.")
    p.add_argument("--template", type=Path, default=TEMPLATE, help="page template (default: site/template.html)")
    p.add_argument("--out", type=Path, default=OUT, help="output file (default: site/build/smbench.html)")
    args = p.parse_args(argv)
    return build(args.out, args.template)


if __name__ == "__main__":
    print(f"wrote {main()}")
