#!/usr/bin/env python3
"""The analysis plan's second judge (section 5.5, O16): Mistral-Large-3-675B-Instruct on Metis (Gus, 2026-10-11; D122).

    .venvs/mem0/bin/python -u scripts/second_judge_2026_10_11.py [--benchmarks locomo longmemeval halumem] [--workers 6]
    .venvs/mem0/bin/python scripts/second_judge_2026_10_11.py --summarise

Subset (5.5): a random 20% of each benchmark's items (seed 0), stratified by LoCoMo category (1-4), LongMemEval type and
HaluMem question type, the same items for every system in the primary families (Hindsight, Mem0, OpenViking, EverOS,
FALDA and the reference rag-rerank); on HaluMem the question items. Every run that enters a primary result is judged
on those items: LoCoMo's 6,000-character view and, for the systems that use a model at ingest, the second ingest
(O4); LongMemEval's 120-question pool (the runs listed in its report); HaluMem's runs of record. BEAM is added when it
has run. Each benchmark's own judge prompt and parsing, unchanged; only the judge model differs.
Writes results/second-judge-2026-10-11/<benchmark>.jsonl (resumable: one row per system, run and item, with both judges'
labels) and, with --summarise, summary.json: agreement per benchmark (raw and Cohen's kappa) and each system's
accuracy on the subset under each judge. Recomputing the primary comparisons on the subset is the analysis's job.
"""

from __future__ import annotations

import argparse
import glob
import json
import random
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import OpenAI

JUDGE2 = "Mistral-Large-3-675B-Instruct-2512"
GATEWAY = "http://127.0.0.1:8411/v1"
OUT = Path("results/second-judge-2026-10-11")
LOCOMO_RUNS = {"hindsight": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"], "mem0": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"],
               "openviking": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"], "everos": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"],
               "falda": ["faldaps-2026-10-07", "rep2-2026-10-10"], "rag-rerank": ["eqbudget6000-2026-10-04"]}
HALUMEM_RUNS = {"hindsight": "hm-2026-10-08-hindsight", "mem0": "hm-2026-10-07-mem0", "openviking": "hm-2026-10-08-openviking",
                "everos": "hm-2026-10-08-everos", "falda": "hm-2026-10-08-falda", "rag-rerank": "hm-2026-10-10-rag-rerank"}
HALUMEM_PILOT = {"mem0": "hm-pilot-2026-10-07-mem0"}     # Mem0's first user's 65 sessions were run as the pilot
LME_REPORT = "reports/longmemeval-lme120-2026-10-09.json"
SYSTEMS = list(HALUMEM_RUNS)


def subset(items: dict[str, str]) -> set[str]:
    """20% of the items in each stratum, seed 0 (items: key -> stratum)."""
    rng, out = random.Random(0), set()
    by = defaultdict(list)
    for k, s in items.items():
        by[s].append(k)
    for s in sorted(by):
        keys = sorted(by[s])
        out |= set(rng.sample(keys, round(0.2 * len(keys))))
    return out


def locomo_tasks() -> list[dict]:
    from smbench.locomo.prompts import JUDGE
    rows = lambda pre: [json.loads(l) for f in sorted(glob.glob(f"results/locomo/{pre}-conv-*/answers.jsonl")) for l in open(f)]
    key = lambda r: f"{r['conversation_id']}:{r['index']}"
    ref = {key(r): str(r["category"]) for r in rows("eqbudget6000-2026-10-04-rag-rerank") if int(r["category"]) in (1, 2, 3, 4)}
    keep = subset(ref)
    tasks = []
    for system, prefixes in LOCOMO_RUNS.items():
        for pre in prefixes:
            for r in rows(f"{pre}-{system}"):
                if key(r) in keep:
                    tasks.append({"bench": "locomo", "system": system, "run": pre, "item": key(r), "stratum": ref[key(r)],
                                  "primary": r["label"] == "CORRECT",
                                  "prompt": JUDGE.format(question=r["question"], gold=r["gold"], answer=r["answer"])})
    return tasks


def lme_tasks() -> list[dict]:
    from smbench.longmemeval.prompts import judge_prompt
    runs = json.load(open(LME_REPORT))["runs"]
    rows = lambda run: [json.loads(l) for f in sorted(glob.glob(f"results/longmemeval/{run}-s*/answers.jsonl")) for l in open(f)]
    ref = {r["question_id"]: r["question_type"] for run in runs["rag-rerank"] for r in rows(run)}
    keep = subset(ref)
    tasks = []
    for system in SYSTEMS:
        for run in runs[system]:
            for r in rows(run):
                if r["question_id"] in keep:
                    tasks.append({"bench": "longmemeval", "system": system, "run": run, "item": r["question_id"], "stratum": r["question_type"],
                                  "primary": r["correct"], "prompt": judge_prompt(r["question_type"], r["abstention"], r["question"],
                                                                                   r["gold"], r["answer"])})
    return tasks


def halumem_tasks() -> list[dict]:
    from smbench.halumem import data
    from smbench.halumem.judge import items
    users = {u["uuid"]: u for u in data.load()}
    ref = {}
    for f in sorted(glob.glob(f"results/halumem/{HALUMEM_RUNS['rag-rerank']}-s*/judged.jsonl")):
        for l in open(f):
            r = json.loads(l)
            if r["kind"] == "question":
                ref[r["key"]] = r["question_type"]
    keep = subset(ref)
    tasks = []
    for system, pre in HALUMEM_RUNS.items():
        for d in sorted(glob.glob(f"results/halumem/{pre}-s*")) + ([f"results/halumem/{HALUMEM_PILOT[system]}"] if system in HALUMEM_PILOT else []):
            judged = {}
            for l in open(f"{d}/judged.jsonl"):
                r = json.loads(l)
                if r["kind"] == "question":
                    judged[r["key"]] = (r.get("verdict") or {}).get("evaluation_result")
            rows = [json.loads(l) for l in open(f"{d}/sessions.jsonl") if l.strip()]
            for it in items(rows, users, 0.0):
                if it["kind"] == "question" and it["key"] in keep:
                    tasks.append({"bench": "halumem", "system": system, "run": d.split("/")[-1], "item": it["key"],
                                  "stratum": it["meta"]["question_type"], "primary": judged.get(it["key"]), "prompt": it["prompt"]})
    return tasks


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--benchmarks", nargs="+", default=["locomo", "longmemeval", "halumem"])
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--summarise", action="store_true")
    args = p.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.summarise:
        return summarise()
    from smbench.halumem.prompts import json_reply
    from smbench.locomo.run import _json_label
    from smbench.longmemeval.run import yes_no
    llm = OpenAI(base_url=GATEWAY, api_key="gateway", timeout=900, max_retries=2,
                 default_headers={"X-Run-Id": "second-judge-2026-10-11", "X-System": "second-judge"})

    def label(bench: str, prompt: str) -> tuple[object, str]:
        text = ""
        for attempt in range(1, 4):                         # the runs' rule: retry an unreadable reply, a larger limit each time
            text = llm.chat.completions.create(model=JUDGE2, temperature=0, max_tokens=4000 * attempt,
                                               messages=[{"role": "user", "content": prompt}]).choices[0].message.content or ""
            if bench == "locomo":
                lab = _json_label(text)
                value = None if lab is None else lab == "CORRECT"
            elif bench == "longmemeval":
                value = yes_no(text)
            else:
                value = (json_reply(text) or {}).get("evaluation_result")
            if value is not None:
                return value, text[:300]
        return None, text[:300]

    build = {"locomo": locomo_tasks, "longmemeval": lme_tasks, "halumem": halumem_tasks}
    for bench in args.benchmarks:
        path, lock = OUT / f"{bench}.jsonl", threading.Lock()
        key = lambda r: (r["system"], r["run"], r["item"])     # LoCoMo runs share a prefix across systems
        tasks = build[bench]()
        for attempt in range(1, 4):                         # an item whose call fails (the endpoint's 504) is left for the next pass
            done = {key(json.loads(l)) for l in path.read_text().splitlines()} if path.exists() else set()
            todo = [t for t in tasks if key(t) not in done]
            print(f"{bench}: {len(done)} done, {len(todo)} to judge (pass {attempt})", flush=True)
            if not todo:
                break

            def one(t: dict) -> bool:
                try:
                    value, raw = label(bench, t["prompt"])
                except Exception as e:                      # noqa: BLE001
                    print(f"  {bench}: {t['system']} {t['item']}: {type(e).__name__}; left for the next pass", flush=True)
                    return False
                row = {k: v for k, v in t.items() if k != "prompt"} | {"second": value, "second_raw": raw}
                with lock, path.open("a") as f:
                    f.write(json.dumps(row) + "\n")
                return True

            with ThreadPoolExecutor(args.workers) as pool:
                for i, _ in enumerate(pool.map(one, todo), 1):
                    if i % 200 == 0:
                        print(f"  {bench}: {i}/{len(todo)}", flush=True)
    summarise()


def kappa(pairs: list[tuple[object, object]]) -> float | None:
    n = len(pairs)
    if not n:
        return None
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n ** 2
    return round((po - pe) / (1 - pe), 3) if pe < 1 else None


def summarise() -> None:
    out = {"judge": JUDGE2}
    for path in sorted(OUT.glob("*.jsonl")):
        rows = [json.loads(l) for l in path.read_text().splitlines()]
        correct = (lambda v: v == "Correct") if path.stem == "halumem" else (lambda v: v is True)
        both = [r for r in rows if r["primary"] is not None and r["second"] is not None]
        bench = {"rows": len(rows), "items": len({r["item"] for r in rows}), "unreadable_second": sum(r["second"] is None for r in rows),
                 "agreement_correct": round(100 * sum(correct(r["primary"]) == correct(r["second"]) for r in both) / len(both), 1),
                 "kappa_correct": kappa([(correct(r["primary"]), correct(r["second"])) for r in both]),
                 "by_system": {}}
        if path.stem == "halumem":
            bench["kappa_three_way"] = kappa([(r["primary"], r["second"]) for r in both])
        for s in SYSTEMS:
            rs = [r for r in both if r["system"] == s]
            if rs:
                bench["by_system"][s] = {"n": len(rs), "primary_judge": round(100 * sum(correct(r["primary"]) for r in rs) / len(rs), 1),
                                         "second_judge": round(100 * sum(correct(r["second"]) for r in rs) / len(rs), 1)}
        out[path.stem] = bench
    (OUT / "summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
