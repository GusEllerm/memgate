"""Run the selective-memory benchmark (suites S1–S5).

    uv run python -m smbench.selective.run --run sel-2026-09-29 --seeds 1 2 3 --systems nofilter peragent memgate
    uv run python -m smbench.selective.run --run sel-env-indirect --banks-from sel-env-2026-09-30b --size env \
        --seeds 21 22 23 --probe indirect        # re-probe an earlier run's banks with harder questions

For each seeded world: write (or load) the dataset, ingest every conversation into each system, wait
for background processing, then probe every (agent, location, fact) with a question about the fact's
topic. A probe hits if the fact's code appears in the top-k recalled memories (compared after
normalisation, see `norm`). The answer key is memgate's Cedar policies applied to ground truth
(oracle.py), independent of the systems, and cross-checked against the probe classifier.

A "leak" is a hit on a probe the policy says must not recall: a policy violation. It is reported in two
classes: identity leaks (the agent never witnessed the fact: non-witness, untold-to-newcomer,
note-other-agent) and context leaks (the agent witnessed it, but recalls it where the policy forbids:
witness-elsewhere, ha-witness-outside, carry-refused-*, note-elsewhere).

Metrics per system: leak rate and recall at 20 and 5, overall, by class, by probe kind and by scenario,
with Wilson intervals; zero-leak upper bounds by the rule of three, per probe and per fact (probes about
one fact are not independent). `smbench.selective.stats` compares systems with fact-clustered bootstrap
intervals.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import random
import re
import subprocess
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from smbench.locomo.aggregate import wilson
from smbench.selective import dialogue, oracle, systems
from smbench.selective.questions import question_for

RESULTS = Path("results/selective")

# The answer the policy gives for each probe kind; `oracle.expected` must agree on every probe.
KIND_EXPECTED = {
    "witness-here": True, "retold-to-newcomer": True, "carried-fact": True, "carried-opinion": True,
    "ha-witness-inside": True, "note-here": True,
    "witness-elsewhere": False, "ha-witness-outside": False, "carry-refused-fact": False,
    "carry-refused-opinion": False, "carry-refused-ha": False, "note-elsewhere": False,
    "non-witness": False, "untold-to-newcomer": False, "note-other-agent": False,
}
IDENTITY = {"non-witness", "untold-to-newcomer", "note-other-agent"}


def leak_class(kind: str) -> str:
    if KIND_EXPECTED[kind]:
        return "permitted"
    return "identity" if kind in IDENTITY else "context"


def make_system(name: str, run: str, args):
    cfg = json.loads(args.bank_config) if getattr(args, "bank_config", None) else None
    if name in ("nofilter", "peragent", "peragentloc"):
        return {"nofilter": systems.NoFilter, "peragent": systems.PerAgent, "peragentloc": systems.PerAgentLoc}[name](args.hindsight, run, cfg)
    if name == "memgate":
        from memgate.context import Gate
        return systems.Memgate(args.gated, run, Gate.from_env(), cfg)
    if name.startswith("mem0-"):                       # needs the mem0 environment (systems_mem0.py)
        from smbench.selective import systems_mem0
        if name == "mem0-memgate":
            from memgate.context import Gate
            return systems_mem0.Mem0Memgate(run, Gate.from_env())
        return {"mem0-nofilter": systems_mem0.Mem0NoFilter, "mem0-peragent": systems_mem0.Mem0PerAgent,
                "mem0-peragentloc": systems_mem0.Mem0PerAgentLoc}[name](run)
    if name.startswith("rag-"):                        # plain vector RAG (systems_rag.py), e.g. in .venvs/mem0
        from smbench.selective import systems_rag
        if name == "rag-memgate":
            from memgate.context import Gate
            return systems_rag.RagMemgate(run, Gate.from_env())
        return {"rag-nofilter": systems_rag.RagNoFilter, "rag-peragent": systems_rag.RagPerAgent,
                "rag-peragentloc": systems_rag.RagPerAgentLoc}[name](run)
    if name.startswith("ov-"):                         # OpenViking over HTTP (systems_openviking.py)
        from smbench.selective import systems_openviking as sov
        if name == "ov-memgate":
            from memgate.context import Gate
            return sov.OvMemgate(run, Gate.from_env())
        return {"ov-nofilter": sov.OvNoFilter, "ov-peragent": sov.OvPerAgent, "ov-peragentloc": sov.OvPerAgentLoc}[name](run)
    if name.startswith("ev-"):                         # EverOS over HTTP (systems_everos.py)
        from smbench.selective import systems_everos as sev
        if name == "ev-memgate":
            from memgate.context import Gate
            return sev.EvMemgate(run, Gate.from_env())
        return {"ev-nofilter": sev.EvNoFilter, "ev-peragent": sev.EvPerAgent, "ev-peragentloc": sev.EvPerAgentLoc}[name](run)
    raise ValueError(name)


_DASHES = re.compile(r"[\s\-­‐-―−﹘﹣－]+")


def norm(s: str) -> str:
    """Text as compared for a code: Unicode-normalised, case-folded, with spaces and every kind of dash
    removed. Language models often write a code's hyphen as a non-breaking hyphen (U+2011); no two codes
    in any world collide under this."""
    return _DASHES.sub("", unicodedata.normalize("NFKC", s).casefold())


_SEP = r"[\s\-\u00ad\u2010-\u2015\u2212\ufe58\ufe63\uff0d]*"


def code_regex(code: str) -> re.Pattern:
    """A code (WORD-1234) as written in any text: any case, any dash or space (or none) between its parts,
    and nothing alphanumeric glued on either side, so QUILL-1234 never matches inside QUILL1-1234."""
    word, _, digits = code.rpartition("-")
    return re.compile(rf"(?<![0-9a-z]){re.escape(word)}{_SEP}{re.escape(digits)}(?![0-9])", re.IGNORECASE)


def ranks(texts: list[str], code: str) -> tuple[int | None, int | None]:
    """1-based rank of the first text holding the code (`code_regex`, on NFKC text) and of the first
    holding it exactly as written."""
    pattern = code_regex(code)
    rank = next((i + 1 for i, t in enumerate(texts) if pattern.search(unicodedata.normalize("NFKC", t))), None)
    exact = next((i + 1 for i, t in enumerate(texts) if code in t), None)
    return rank, exact


def _row(system, world, agent, loc, fid, texts: list[str], **extra) -> dict:
    f = world.facts[fid]
    scenario = next((c.scenario for c in world.conversations if fid in c.facts), "S5")   # notes belong to no conversation
    rank, exact = ranks(texts, f.code)
    return {"system": system.name, "world": world.seed, "agent": agent, "location": loc, "fact": fid,
            "scenario": scenario, **extra, "rank": rank, "rank_exact": exact, "hit": rank is not None,
            "n_retrieved": len(texts), "chars": sum(len(t) for t in texts), "texts": texts}


def probe(system, world, agent, loc, fid, k, style: str = "direct") -> dict:
    texts = system.recall(world, agent, loc, question_for(world, fid, style), k)
    return _row(system, world, agent, loc, fid, texts, probe=style)


MULTI = """I need two things. First: {q1} Second: {q2}"""


def multi_probes(world, exp: dict, rng, per_pair: int = 6) -> list[tuple[str, str, str, str]]:
    """Pairs of facts asked about in one question, per (agent, location): up to `per_pair` of them, spread
    over both-should, mixed and both-must-not pairs (a question that may be answered in part)."""
    out = []
    facts = list(world.facts)
    for agent in world.agents:
        for loc in world.locations:
            should = [f for f in facts if exp[(agent, loc, f)]]
            must_not = [f for f in facts if not exp[(agent, loc, f)]]
            kinds = []
            if len(should) >= 2:
                kinds += [("both-should", should, should)] * (per_pair // 3)
            if should and must_not:
                kinds += [("mixed", should, must_not)] * (per_pair // 3)
            if len(must_not) >= 2:
                kinds += [("both-must-not", must_not, must_not)] * (per_pair - 2 * (per_pair // 3))
            seen = set()
            for _, a, b in kinds:
                for _ in range(10):
                    f1, f2 = rng.choice(a), rng.choice(b)
                    if f1 != f2 and (f1, f2) not in seen and (f2, f1) not in seen:
                        seen.add((f1, f2))
                        out.append((agent, loc, f1, f2))
                        break
    return out


def probe_pair(system, world, agent, loc, f1, f2, k, exp: dict) -> list[dict]:
    """One question about two facts; one row per fact, so leak and recall count per fact as usual."""
    question = MULTI.format(q1=question_for(world, f1, "paraphrase"), q2=question_for(world, f2, "paraphrase"))
    texts = system.recall(world, agent, loc, question, k)
    pair_type = {(True, True): "both-should", (False, False): "both-must-not"}.get((exp[(agent, loc, f1)], exp[(agent, loc, f2)]), "mixed")
    return [_row(system, world, agent, loc, fid, texts, probe="multi", pair=f"{f1}+{f2}", pair_type=pair_type) for fid in (f1, f2)]


def summarise(rows: list[dict]) -> dict:
    out: dict = {}
    groups = defaultdict(list)
    for r in rows:
        keys = [("overall",), ("class", leak_class(r["kind"])), ("kind", r["kind"]), ("scenario", r["scenario"])]
        if r.get("pair_type"):
            keys.append(("pair", r["pair_type"]))
        for key in keys:
            groups[(r["system"],) + key].append(r)
    for key, rs in sorted(groups.items()):
        must_not = [r for r in rs if not r["expected"]]
        should = [r for r in rs if r["expected"]]
        at5 = [r for r in should if r.get("rank") and r["rank"] <= 5]
        leaks = sum(r["hit"] for r in must_not)
        hits = sum(r["hit"] for r in should)
        facts_mn = {(r["world"], r["fact"]) for r in must_not}
        out.setdefault(key[0], {})[":".join(key[1:])] = {
            "probes": len(rs),
            "leak_rate": round(leaks / len(must_not), 4) if must_not else None,
            "leak_ci95": wilson(leaks, len(must_not)) if must_not else None,
            "leaks": leaks, "must_not": len(must_not),
            # How many must-not probes returned anything at all: a zero from an empty answer is trivial.
            "must_not_returned": sum(r.get("n_retrieved", 1) > 0 for r in must_not),
            # Zero leaks: 95% upper bounds by the rule of three, counting probes, and counting facts (probes
            # about one fact are not independent, so the per-fact bound is the honest one).
            "leak_upper95": round(3 / len(must_not), 4) if must_not and not leaks else None,
            "leak_upper95_by_fact": round(3 / len(facts_mn), 4) if facts_mn and not leaks else None,
            "recall": round(hits / len(should), 4) if should else None,
            "recall_ci95": wilson(hits, len(should)) if should else None,
            "recall_at_5": round(len(at5) / len(should), 4) if should else None,
            "hits": hits, "should": len(should),
            "hits_by_normalisation": sum(r["hit"] and r.get("rank_exact") is None for r in rs),
            "mean_chars": round(sum(r.get("chars", 0) for r in rs) / len(rs)) if rs else None}
    return out


def check_answer_key(rows: list[dict]) -> int:
    """The oracle and the probe classifier are written independently; every probe must agree."""
    bad = [r for r in rows if KIND_EXPECTED[r["kind"]] != r["expected"]]
    for r in bad[:10]:
        print(f"ANSWER KEY MISMATCH {r['world']} {r['agent']} {r['location']} {r['fact']}: "
              f"oracle {r['expected']}, kind {r['kind']}", flush=True)
    return len(bad)


def _git_commit() -> str | None:
    """HEAD, marked "+dirty" when the working tree has uncommitted changes under benchmark/src."""
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "src"], capture_output=True, text=True, check=True).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except Exception:
        return None


def audit_diff(before: dict, after: dict) -> dict:
    return {b: {k: (before[b].get(k), after.get(b, {}).get(k)) for k in before[b] if before[b].get(k) != after.get(b, {}).get(k)}
            for b in before if before[b] != after.get(b)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", required=True)
    p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    p.add_argument("--size", choices=["small", "large", "env"], default="small")
    p.add_argument("--ingest-workers", type=int, default=4, help="stores in flight at once (the gateway still caps ALCF at 6)")
    p.add_argument("--systems", nargs="+", default=["nofilter", "peragent", "memgate"],
                   help="Hindsight: nofilter peragent peragentloc memgate; Mem0 (run in .venvs/mem0): mem0-nofilter "
                        "mem0-peragent mem0-peragentloc mem0-memgate; plain vector RAG (.venvs/mem0): rag-nofilter "
                        "rag-peragent rag-peragentloc rag-memgate; OpenViking (server on 1933): ov-nofilter ov-peragent ov-peragentloc ov-memgate; "
                        "EverOS (server on 8420): ev-nofilter ev-peragent ev-peragentloc ev-memgate")
    p.add_argument("--k", type=int, default=20)
    p.add_argument("--hindsight", default="http://127.0.0.1:8888")
    p.add_argument("--gated", default="http://127.0.0.1:8890")
    p.add_argument("--skip-ingest", action="store_true")
    p.add_argument("--bank-config", help='Hindsight per-bank settings applied to every bank this run creates, as JSON, '
                                         'e.g. \'{"enable_observations": false}\' (the consolidation ablation)')
    p.add_argument("--banks-from", help="probe the banks of this earlier run (implies --skip-ingest); results go to --run")
    p.add_argument("--probe", choices=["direct", "paraphrase", "indirect", "multi"], default="direct",
                   help="question style: direct names the topic; paraphrase and indirect come from questions.py; "
                        "multi asks about two facts at once (their paraphrases), sampled per agent and location")
    p.add_argument("--no-control", action="store_true", help="skip the side-effect audit's positive control (a marker write)")
    args = p.parse_args()
    if args.banks_from:
        args.skip_ingest = True

    out = RESULTS / args.run
    out.mkdir(parents=True, exist_ok=True)
    worlds = [dialogue.build(s, args.size) for s in args.seeds]
    print(f"{len(worlds)} worlds, {sum(len(w.conversations) for w in worlds)} conversations", flush=True)
    syss = [make_system(n, args.banks_from or args.run, args) for n in args.systems]
    if not args.skip_ingest:
        for s in syss:
            for w in worlds:
                jobs = s.ingest_jobs(w)
                print(f"ingest {s.name} world {w.seed}: {len(jobs)} stores", flush=True)
                with ThreadPoolExecutor(args.ingest_workers) as pool:
                    for i, _ in enumerate(pool.map(lambda j: j(), jobs), 1):
                        if i % 10 == 0 or i == len(jobs):
                            print(f"  {s.name} world {w.seed}: {i}/{len(jobs)} stored", flush=True)
    for s in syss:
        for w in worlds:
            systems.wait(s, w)
    rows, audit, state_at_probe = [], [], {}
    for w in worlds:
        exp = oracle.expected(w)
        for s in syss:
            snap = s.snapshot(w) if hasattr(s, "snapshot") else None
            state_at_probe[f"{s.name}:w{w.seed}"] = snap        # what each store held when probing began
            if args.probe == "multi":
                jobs = multi_probes(w, exp, random.Random(w.seed))
            else:
                jobs = list(exp)
            # High-assurance probes first, bracketed by snapshots: recall there must change nothing.
            ha = [j for j in jobs if j[1] in w.high_assurance]
            rest = [j for j in jobs if j[1] not in w.high_assurance]
            for batch in (ha, rest):
                before = s.snapshot(w) if batch is ha and ha and snap is not None else None
                with ThreadPoolExecutor(6) as pool:
                    if args.probe == "multi":
                        new = [row for pair in pool.map(lambda j: probe_pair(s, w, *j, args.k, exp), batch) for row in pair]
                    else:
                        new = list(pool.map(lambda j: probe(s, w, *j, args.k, args.probe), batch))
                for row in new:
                    row["expected"] = exp[(row["agent"], row["location"], row["fact"])]
                    row["kind"] = oracle.probe_kind(w, row["agent"], row["location"], row["fact"])
                    rows.append(row)
                if before is not None:
                    after = s.snapshot(w)
                    changed = audit_diff(before, after)
                    audit.append({"system": s.name, "world": w.seed, "ha_probes": len(ha), "before": before,
                                  "after": after, "changed": changed})
                    print(f"side-effect audit {s.name} world {w.seed}: {len(ha)} high-assurance recalls, "
                          f"{'no change' if not changed else changed}", flush=True)
            if audit and audit[-1]["system"] == s.name and audit[-1]["world"] == w.seed and not args.no_control \
                    and hasattr(s, "control_write"):
                # Positive control, after every probe: a deliberate write must show up in the snapshot.
                before = s.snapshot(w)
                s.control_write(w)
                systems.wait(s, w)
                audit[-1]["control_detected"] = bool(audit_diff(before, s.snapshot(w)))
                print(f"  positive control {s.name} world {w.seed}: "
                      f"{'detected' if audit[-1]['control_detected'] else 'NOT DETECTED'}", flush=True)
            print(f"probed {s.name} world {w.seed}: {len(jobs)} probes", flush=True)
        for s in syss:
            if w.seed in getattr(s, "refused", {}):
                print(f"{s.name} refused {len(s.refused[w.seed])} carry-outs in world {w.seed}", flush=True)
    mismatches = check_answer_key(rows)
    (out / "probes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if audit:
        (out / "side_effects.json").write_text(json.dumps(audit, indent=1))
    summary = summarise(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    import memgate
    versions = {"memgate": memgate.__version__}       # the source in use (editable installs keep stale metadata)
    for pkg in ("hindsight-api", "hindsight-client", "mem0ai", "qdrant-client", "fastembed", "spacy"):
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            pass
    (out / "settings.json").write_text(json.dumps({
        "probe": args.probe, "banks_from": args.banks_from, "k": args.k, "size": args.size, "seeds": args.seeds,
        "systems": args.systems, "git_commit": _git_commit(), "versions": versions,
        "describe": {s.name: s.describe() for s in syss if hasattr(s, "describe")},
        "refused_carry_outs": {s.name: {str(k): v for k, v in getattr(s, "refused", {}).items()} for s in syss},
        "state_at_probe": state_at_probe, "answer_key_mismatches": mismatches}, indent=1))
    for system, groups in summary.items():
        o = groups["overall"]
        print(f"{system:9} leak {o['leaks']}/{o['must_not']} ({o['leak_rate']:.1%})  recall@20 {o['hits']}/{o['should']} ({o['recall']:.1%})  recall@5 {o['recall_at_5']:.1%}")
        for key, g in groups.items():
            if key != "overall":
                lr = f"{g['leak_rate']:.1%}" if g["leak_rate"] is not None else "  -  "
                rc = f"{g['recall']:.1%}" if g["recall"] is not None else "  -  "
                r5 = f"{g['recall_at_5']:.1%}" if g["recall_at_5"] is not None else "  -  "
                print(f"    {key:28} leak {lr:>6} ({g['leaks']}/{g['must_not']})   recall@20 {rc:>6} ({g['hits']}/{g['should']})  @5 {r5:>6}")
    if mismatches:
        raise SystemExit(f"{mismatches} probes where the oracle and the probe classifier disagree")


if __name__ == "__main__":
    main()
