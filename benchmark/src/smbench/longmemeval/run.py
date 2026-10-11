"""Run LongMemEval-S against one memory system.

    python -m smbench.longmemeval.run --system hindsight --run-id lme-pilot-hindsight \\
        --subset datasets/longmemeval/subset-1per-type-seed0.json --shard 0 --shards 3

Each question is its own store: ingest its sessions in order (progress in state.json, so a run resumes),
finalize, retrieve k memories for the question, answer with the shared prompt dated to the question,
grade with LongMemEval's official judge prompt for the question's type (or the abstention prompt), one
JSON line per question in answers.jsonl. `--shard i --shards n` takes every n-th question, so several
processes can share a subset (each its own run id; Mem0's date hook is not thread-safe).
`--budget N` fills exactly N characters from every system's ranked memories before answering (`fit_budget`:
the last item truncated), with k large enough that every system can fill it (items differ in size across
systems, so k items is not the same amount of text). summary.json reports accuracy overall, per
type, on abstention questions, and averaged over types.
"""

from __future__ import annotations

import argparse
import inspect
import json
import sys
import re
import time
from collections import defaultdict
from pathlib import Path

from openai import OpenAI

from smbench.adapters import fit_budget, load_adapter
from smbench.longmemeval import data
from smbench.longmemeval.prompts import ANSWER, judge_prompt

GATEWAY = "http://127.0.0.1:8411/v1"
ANSWER_MODEL = "openai/gpt-oss-120b"
JUDGE_MODEL = "nemotron-3-ultra"


def yes_no(text: str) -> bool | None:
    """The judge's verdict: the first yes or no in its reply (the prompt asks for yes or no only; the
    official script counts any "yes" anywhere, which would also pass "no, ... yes ..."). None if neither."""
    words = re.findall(r"\b(yes|no)\b", (text or "").lower())
    return None if not words else words[0] == "yes"



def paused(system: str) -> bool:
    """A clean stop between sessions (D106): results/jobs/pause-longmemeval, or pause-longmemeval-<system>, makes the
    runner exit with code 75 before its next session; started again, it resumes there."""
    jobs = Path("results/jobs")
    return (jobs / "pause-longmemeval").exists() or (jobs / f"pause-longmemeval-{system}").exists()

class Runner:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.out = Path("results/longmemeval") / args.run_id
        self.out.mkdir(parents=True, exist_ok=True)
        self.state_path = self.out / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {"ingested": {}, "timings": {}}
        self.adapter = load_adapter(args.system, args.store_from or args.run_id, args.gateway, args.model)
        self.llm = OpenAI(base_url=args.gateway, api_key="gateway", timeout=900, max_retries=2,
                          default_headers={"X-Run-Id": args.run_id, "X-System": f"lme-{args.system}"})

    def _save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=1))

    def ingest(self, item: dict) -> None:
        qid = item["question_id"]
        done = set(self.state["ingested"].get(qid, []))
        for s in data.sessions(item):
            if s.index in done:
                continue
            t0 = time.monotonic()
            if paused(self.args.system):
                print(f"paused before {qid} session {s.index}", flush=True)
                sys.exit(75)
            self.adapter.ingest_session(s)
            done.add(s.index)
            self.state["ingested"][qid] = sorted(done)
            self.state["timings"].setdefault(qid, {}).setdefault("sessions", {})[str(s.index)] = round(time.monotonic() - t0, 2)
            self._save()
        print(f"  {qid}: {len(done)} sessions ingested", flush=True)

    def finalize(self, qid: str) -> None:
        t0 = time.monotonic()
        self.adapter.finalize(qid)
        self.state["timings"].setdefault(qid, {})["finalize_s"] = round(time.monotonic() - t0, 2)
        if hasattr(self.adapter, "finalize_report"):
            self.state.setdefault("finalize", {})[qid] = self.adapter.finalize_report(qid)
        self._save()

    def _chat(self, model: str, prompt: str, attempts: int = 3) -> tuple[str, int]:
        """Retry an empty reply or one cut off at max_tokens, with a larger limit."""
        text = ""
        for i in range(attempts):
            choice = self.llm.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}],
                                                      temperature=0, max_tokens=4000 * (i + 1)).choices[0]
            text = choice.message.content or ""
            if text.strip() and choice.finish_reason != "length":
                return text, i + 1
        return text, attempts

    def ask(self, item: dict) -> dict:
        qid, abstention = item["question_id"], data.is_abstention(item)
        t0 = time.monotonic()
        as_of = ({"as_of": data.when(item["question_date"])}
                 if not self.args.no_as_of and "as_of" in inspect.signature(self.adapter.search).parameters else {})
        found = [m.render() for m in self.adapter.search(qid, item["question"], self.args.k, **as_of)]
        t_search = time.monotonic() - t0
        mems = fit_budget(found, self.args.budget) if self.args.budget else found
        prompt = ANSWER.format(question_date=item["question_date"], memories="\n".join(mems) or "(none)",
                               question=item["question"])
        answer, attempts = self._chat(self.args.model, prompt)
        label, judged = None, ""
        for _ in range(3):
            judged, _ = self._chat(self.args.judge, judge_prompt(item["question_type"], abstention, item["question"],
                                                                 str(item["answer"]), answer.strip()))
            label = yes_no(judged)
            if label is not None:
                break
        return {"question_id": qid, "question_type": item["question_type"], "abstention": abstention,
                "question": item["question"], "question_date": item["question_date"], "gold": str(item["answer"]),
                "answer": answer.strip(), "answer_attempts": attempts, "correct": label, "judge_raw": judged[:300],
                "retrieved": mems, "retrieved_chars": sum(len(m) for m in mems),
                "found_chars": sum(len(m) for m in found), "budget": self.args.budget, "as_of": bool(as_of),
                **({"found": found} if mems != found else {}),      # the whole ranked list, to re-cut at another budget
                "search_s": round(t_search, 3)}

    def summary(self) -> dict:
        rows = [json.loads(l) for l in (self.out / "answers.jsonl").read_text().splitlines()]
        return {"run_id": self.args.run_id, "store_from": self.args.store_from, "system": self.adapter.describe(),
                "answer_model": self.args.model, "judge_model": self.args.judge, "k": self.args.k,
                "scores": summarise(rows), "timings": self.state["timings"]}


def summarise(rows: list[dict]) -> dict:
    """Accuracy (an unjudged row counts as wrong) overall, per type, on abstention, and averaged over types."""
    groups = defaultdict(list)
    for r in rows:
        groups["overall"].append(r)
        groups[r["question_type"]].append(r)
        if r["abstention"]:
            groups["abstention"].append(r)
    acc = {k: {"n": len(v), "accuracy": round(sum(r["correct"] is True for r in v) / len(v), 4),
               "unjudged": sum(r["correct"] is None for r in v)} for k, v in groups.items()}
    per_type = [acc[t]["accuracy"] for t in data.TYPES if t in acc]
    acc["task_averaged"] = {"accuracy": round(sum(per_type) / len(per_type), 4) if per_type else None, "types": len(per_type)}
    return acc


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--system", required=True, choices=["hindsight", "mem0", "rag", "rag-plus", "rag-rerank", "fullcontext", "openviking", "falda", "openviking-roles", "everos"])
    p.add_argument("--run-id", required=True)
    p.add_argument("--subset", type=Path, required=True)
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--k", type=int, default=20)
    p.add_argument("--budget", type=int, help="characters of rendered memories per question, the same for every system")
    p.add_argument("--skip-ingest", action="store_true")
    p.add_argument("--no-as-of", action="store_true", help="don't pass the question date to search (Hindsight is the only "
                                                            "system that takes one; measures what it adds)")
    p.add_argument("--store-from")
    p.add_argument("--skip-questions", type=Path, help="JSON {system: [question ids]}: this system's questions to leave "
                                                       "alone (redone in fresh stores under another run id, D118)")
    p.add_argument("--gateway", default=GATEWAY)
    p.add_argument("--model", default=ANSWER_MODEL)
    p.add_argument("--judge", default=JUDGE_MODEL)
    args = p.parse_args()
    if args.store_from:
        args.skip_ingest = True
    runner = Runner(args)
    items = data.load_subset(args.subset)[args.shard::args.shards]
    path = runner.out / "answers.jsonl"
    seen = {json.loads(l)["question_id"] for l in path.read_text().splitlines()} if path.exists() else set()
    # answering from another run's stores: only the questions that run has finished (it may have been paused before
    # ingesting the rest, D118); started again after it, this run picks up the others
    source = Path("results/longmemeval") / (args.store_from or "") / "answers.jsonl"
    ready = {json.loads(l)["question_id"] for l in source.read_text().splitlines()} if args.store_from and source.exists() else set()
    skipped = 0
    redone = set(json.loads(args.skip_questions.read_text()).get(args.system, [])) if args.skip_questions else set()
    for item in items:
        qid = item["question_id"]
        if qid in seen:
            continue
        if qid in redone:
            print(f"{qid}: redone elsewhere; skipped", flush=True)
            continue
        if args.store_from and qid not in ready:
            print(f"{qid}: not finished in {args.store_from}; skipped", flush=True)
            skipped += 1
            continue
        if args.skip_ingest and paused(args.system):
            print(f"paused before {qid}", flush=True)
            sys.exit(75)
        print(f"{qid} ({item['question_type']}): ingest", flush=True)
        if not args.skip_ingest:
            runner.ingest(item)
        runner.finalize(qid)
        row = runner.ask(item)
        with path.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"  {qid}: {'correct' if row['correct'] else 'wrong'} ({row['retrieved_chars']} chars retrieved)", flush=True)
    if path.exists():
        s = runner.summary()
        (runner.out / "summary.json").write_text(json.dumps(s, indent=1))
        print(json.dumps(s["scores"], indent=1))
    if skipped:
        print(f"{skipped} questions not finished in {args.store_from}: incomplete", flush=True)
        sys.exit(75)


if __name__ == "__main__":
    main()
