"""Build the benchmark results page.

    uv run python -m smbench.site.build        # writes site/build/smbench.html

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
"""

from __future__ import annotations

import json
import math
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
    benchmarks = {b["id"]: b for b in registry["benchmarks"]}
    order = {s["id"]: i for i, s in enumerate(registry["systems"])}
    variants = registry.get("variants", [])
    results = {r["id"]: normalise(r, benchmarks[r["benchmark"]], variants, order) for r in registry["runs"] if r.get("report")}
    return {**registry, "results": results, "order": order, "axes": axes(registry, results)}


def build(out: Path = OUT) -> Path:
    html = TEMPLATE.read_text().replace("__DATA__", json.dumps(page_data()).replace("</", "<\\/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


if __name__ == "__main__":
    print(f"wrote {build()}")
