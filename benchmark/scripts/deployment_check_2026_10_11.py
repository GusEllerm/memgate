#!/usr/bin/env python3
"""Is gpt-oss-120b on Metis interchangeable with gpt-oss-120b on Sophia for answering? (Gus, 2026-10-11; D120)

    .venvs/mem0/bin/python -u scripts/deployment_check_2026_10_11.py [--per-stratum 60 90] [--workers 12]
    .venvs/mem0/bin/python -u scripts/deployment_check_2026_10_11.py --model minerva/gpt-oss-120b --name minerva   # D136

The same check for another deployment (Minerva's, live from 2026-10-19): `--model` is the gateway's name for it and
`--name` labels its fields and output (`results/deployment-check-<date>-<name>/`); the defaults are Metis's run.

Sophia's deployment (vLLM, the answer and extraction model of every run so far) went down at 13:06 on 2026-10-11;
ALCF lists the same model on Metis (SambaNova) and Minerva (listed, not live). This re-answers a stratified sample of
answers Sophia gave in finished runs, from their stored prompts (the exact memories each answer saw, the same templates,
temperature 0, the same retry rule), on Metis twice, and judges all three answers now with the same judge
(nemotron-3-ultra, the runs' judge, its prompts and parsing), so judge drift falls on both sides alike.

Sample (seed 20261011): LongMemEval, 60 per question type (6 types, 360) from the 120-question pool's runs of every
system; LoCoMo, 90 per scored category (4, 360) from the 6,000-character runs (eqbudget6000-2026-10-04).

Criterion, fixed before the answers were compared: the deployments count as interchangeable for answering when the
90% interval of the paired accuracy difference (Metis's first answers minus Sophia's, both judged now) lies within
±3 points over the whole sample (two one-sided tests at 5%, the analysis plan's equivalence margin). Reported beside it,
not part of the criterion: the same per benchmark; how often the verdict differs between Sophia's and Metis's answer,
against how often it differs between Metis's two answers (the deployment's own run-to-run noise) and between Sophia's
stored and re-judged verdict (the judge's); exact-text agreement. Extraction is not tested here (its prompts are not
stored); the API features the memory systems use were probed separately (JSON mode and schema, tool calls, a
110,000-token prompt, 32,000 output tokens: all supported on Metis).
Writes results/deployment-check-2026-10-11/rows.jsonl (resumable) and summary.json.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import APIError, OpenAI

from smbench.locomo.data import CATEGORIES
from smbench.locomo.prompts import ANSWER as LOCOMO_ANSWER, JUDGE as LOCOMO_JUDGE
from smbench.locomo.run import _json_label
from smbench.longmemeval.prompts import ANSWER as LME_ANSWER, judge_prompt
from smbench.longmemeval.run import yes_no

GATEWAY = "http://127.0.0.1:8411/v1"
SOPHIA, METIS, JUDGE = "openai/gpt-oss-120b", "gpt-oss-120b", "nemotron-3-ultra"
LME_SYSTEMS = ["hindsight", "mem0", "openviking", "everos", "falda", "rag", "rag-plus", "rag-rerank"]
LME_PREFIXES = ["lme5-2026-10-04", "lme5x-2026-10-06", "lme10c-2026-10-07"]
LOCOMO_SYSTEMS = ["hindsight", "mem0", "openviking", "everos", "rag", "rag-plus", "rag-rerank"]


def sample(per_lme: int, per_locomo: int) -> list[dict]:
    rng = random.Random(20261011)
    lme, locomo = {}, {}
    for prefix in LME_PREFIXES:
        for system in LME_SYSTEMS:
            for f in sorted(glob.glob(f"results/longmemeval/{prefix}-{system}-s*/answers.jsonl")):
                for line in open(f):
                    r = json.loads(line)
                    if "retrieved" in r and r.get("answer") is not None:
                        lme.setdefault(r["question_type"], []).append({"bench": "longmemeval", "system": system, "run": f.split("/")[-2], **r})
    for system in LOCOMO_SYSTEMS:
        for f in sorted(glob.glob(f"results/locomo/eqbudget6000-2026-10-04-{system}-conv-*/answers.jsonl")):
            for line in open(f):
                r = json.loads(line)
                cat = int(r["category"])
                if cat in (1, 2, 3, 4) and "retrieved" in r and r.get("answer") is not None:
                    locomo.setdefault(CATEGORIES[cat], []).append({"bench": "locomo", "system": system, "run": f.split("/")[-2], **r})
    rows = []
    for groups, n in ((lme, per_lme), (locomo, per_locomo)):
        for stratum in sorted(groups):
            rows += [{**r, "stratum": stratum} for r in rng.sample(groups[stratum], min(n, len(groups[stratum])))]
    for i, r in enumerate(rows):
        r["key"] = f"{r['bench']}|{r['run']}|{r.get('question_id') or r['conversation_id'] + ':' + str(r['index'])}"
    return rows


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--per-stratum", type=int, nargs=2, default=[60, 90], metavar=("LONGMEMEVAL", "LOCOMO"))
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--model", default=METIS, help="the deployment checked (gateway model name)")
    p.add_argument("--name", default="metis", help="its label in the rows' fields")
    p.add_argument("--date", default="2026-10-11", help="names the output directory and run id")
    args = p.parse_args()
    name, run_id = args.name, f"deployment-check-{args.date}" + ("" if args.name == "metis" else f"-{args.name}")
    out_dir = Path("results") / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    llm = OpenAI(base_url=GATEWAY, api_key="gateway", timeout=900, max_retries=2,
                 default_headers={"X-Run-Id": run_id, "X-System": "deployment-check"})
    from smbench.locomo import data as locomo_data
    speakers = {s["sample_id"]: f"{s['conversation']['speaker_a']} and {s['conversation']['speaker_b']}" for s in locomo_data.load()}

    def chat(model: str, prompt: str) -> tuple[str, str]:
        text, finish = "", ""
        for i in range(3):                            # the runs' rule: retry an empty or cut-off reply with a larger limit
            choice = llm.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}],
                                                 temperature=0, max_tokens=4000 * (i + 1)).choices[0]
            text, finish = choice.message.content or "", choice.finish_reason
            if text.strip() and finish != "length":
                break
        return text.strip(), finish

    def judge(r: dict, answer: str) -> bool | None:
        for _ in range(3):
            if r["bench"] == "longmemeval":
                label = yes_no(chat(JUDGE, judge_prompt(r["question_type"], r["abstention"], r["question"], r["gold"], answer))[0])
            else:
                lab = _json_label(chat(JUDGE, LOCOMO_JUDGE.format(question=r["question"], gold=r["gold"], answer=answer))[0])
                label = None if lab is None else lab == "CORRECT"
            if label is not None:
                return label
        return None

    def prompt(r: dict) -> str:
        mems = "\n".join(r["retrieved"]) or "(none)"
        if r["bench"] == "longmemeval":
            return LME_ANSWER.format(question_date=r["question_date"], memories=mems, question=r["question"])
        return LOCOMO_ANSWER.format(speakers=speakers[r["conversation_id"]], memories=mems, question=r["question"])

    rows_path, lock = out_dir / "rows.jsonl", threading.Lock()
    done = {json.loads(l)["key"] for l in rows_path.read_text().splitlines()} if rows_path.exists() else set()
    todo = [r for r in sample(*args.per_stratum) if r["key"] not in done]
    print(f"{len(done)} done, {len(todo)} to do", flush=True)
    # The deployment's answers are kept as they come, so a judge outage costs none of them: a row waits to be judged by
    # a later run, and after a failed judge call no row asks the judge for 10 minutes (D136).
    answers_path = out_dir / "answers.jsonl"
    cached = {a["key"]: a for a in map(json.loads, answers_path.read_text().splitlines())} if answers_path.exists() else {}
    judge_down = {"until": 0.0, "unjudged": 0}

    def one(r: dict) -> None:
        try:
            if r["key"] not in cached:
                a1, f1_ = chat(args.model, prompt(r))
                a2, f2_ = chat(args.model, prompt(r))
                with lock, answers_path.open("a") as f:
                    cached[r["key"]] = {"key": r["key"], "answers": [a1, a2], "finish": [f1_, f2_]}
                    f.write(json.dumps(cached[r["key"]]) + "\n")
            (a1, a2), (f1_, f2_) = cached[r["key"]]["answers"], cached[r["key"]]["finish"]
            if time.time() < judge_down["until"]:
                with lock:
                    judge_down["unjudged"] += 1
                return
            judged = judge(r, r["answer"]), judge(r, a1), judge(r, a2)
        except APIError:
            with lock:
                judge_down["unjudged"] += 1
                if r["key"] in cached:                    # the answers are in, so the judge failed
                    judge_down["until"] = time.time() + 600
            return
        stored = r["correct"] if r["bench"] == "longmemeval" else r["label"] == "CORRECT"
        out = {"key": r["key"], "bench": r["bench"], "system": r["system"], "stratum": r["stratum"],
               "sophia_answer": r["answer"], f"{name}_answer_1": a1, f"{name}_answer_2": a2, f"{name}_finish": [f1_, f2_],
               "sophia_stored": stored, "sophia_now": judged[0], f"{name}_1": judged[1], f"{name}_2": judged[2]}
        with lock, rows_path.open("a") as f:
            f.write(json.dumps(out) + "\n")

    with ThreadPoolExecutor(args.workers) as pool:
        for i, _ in enumerate(pool.map(one, todo), 1):
            if i % 50 == 0:
                print(f"{i}/{len(todo)}", flush=True)
    if judge_down["unjudged"]:
        print(f"{judge_down['unjudged']} rows not finished (a model call failed; answers kept: {len(cached)}); run again", flush=True)
        return
    summarise(rows_path, name)


def summarise(rows_path: Path, name: str = "metis") -> None:
    """The summary, its keys named for Metis whichever deployment was checked (`name` picks the rows' fields)."""
    rows = [json.loads(l) for l in rows_path.read_text().splitlines()]
    if name != "metis":
        rows = [{k.replace(f"{name}_", "metis_", 1) if k.startswith(f"{name}_") else k: v for k, v in r.items()} for r in rows]

    def block(rs: list[dict]) -> dict:
        both = [r for r in rs if r["sophia_now"] is not None and r["metis_1"] is not None]
        n = len(both)
        d = [int(r["metis_1"]) - int(r["sophia_now"]) for r in both]
        mean = sum(d) / n
        sd = math.sqrt(sum((x - mean) ** 2 for x in d) / (n - 1)) if n > 1 else 0.0
        half90, half95 = 1.6449 * sd / math.sqrt(n), 1.96 * sd / math.sqrt(n)
        b, c = sum(x == 1 for x in d), sum(x == -1 for x in d)
        m2 = [r for r in both if r["metis_2"] is not None]
        sj = [r for r in rs if r["sophia_now"] is not None]
        return {"n": n, "sophia_now_acc": round(100 * sum(r["sophia_now"] for r in both) / n, 1),
                "metis_1_acc": round(100 * sum(r["metis_1"] for r in both) / n, 1),
                "metis_2_acc": round(100 * sum(r["metis_2"] for r in m2) / len(m2), 1) if m2 else None,
                "diff_points": round(100 * mean, 2), "ci90": [round(100 * (mean - half90), 2), round(100 * (mean + half90), 2)],
                "ci95": [round(100 * (mean - half95), 2), round(100 * (mean + half95), 2)],
                "only_metis_correct": b, "only_sophia_correct": c,
                "equivalent_at_3": 100 * (mean - half90) > -3 and 100 * (mean + half90) < 3,
                "verdict_differs": {"sophia_vs_metis": round(100 * (b + c) / n, 1),
                                    "metis_vs_metis": round(100 * sum(r["metis_1"] != r["metis_2"] for r in m2) / len(m2), 1) if m2 else None,
                                    "sophia_stored_vs_now": round(100 * sum(r["sophia_stored"] != r["sophia_now"] for r in sj) / len(sj), 1)},
                "same_text": {"sophia_vs_metis": round(100 * sum(r["sophia_answer"] == r["metis_answer_1"] for r in both) / n, 1),
                              "metis_vs_metis": round(100 * sum(r["metis_answer_1"] == r["metis_answer_2"] for r in rs) / len(rs), 1)},
                "unjudged": len(rs) - n}

    summary = {"overall": block(rows), **{b: block([r for r in rows if r["bench"] == b]) for b in ("longmemeval", "locomo")},
               "by_stratum": {s: block([r for r in rows if r["stratum"] == s]) for s in sorted({r["stratum"] for r in rows})},
               "by_system": {s: block([r for r in rows if r["system"] == s]) for s in sorted({r["system"] for r in rows})}}
    (rows_path.parent / "summary.json").write_text(json.dumps(summary | {"deployment": name}, indent=1))
    print(json.dumps({k: summary[k] for k in ("overall", "longmemeval", "locomo")}, indent=1))


if __name__ == "__main__":
    main()
