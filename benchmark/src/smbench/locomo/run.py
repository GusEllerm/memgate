"""Run LoCoMo against one memory system.

    uv run python -m smbench.locomo.run --system hindsight --conversations conv-26 --run-id pilot-hs-1

Phases, all resumable from results/locomo/<run-id>/:
1. ingest: store every session of each conversation (progress in state.json);
2. finalize: wait for the system's background processing;
3. questions: retrieve k memories, answer with the answer model, grade with the judge model,
   one JSON line per question in answers.jsonl;
4. summary.json: judge accuracy and token F1, overall and per category, plus timings.

All LLM calls (the memory system's own, answers and judging) go through the ALCF gateway.
"""

from __future__ import annotations

import argparse
import json
import sys
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import APIError, OpenAI

from smbench.adapters import fit_budget, load_adapter
from smbench.locomo import data
from smbench.locomo.metrics import f1, summarise
from smbench.locomo.prompts import ANSWER, JUDGE

GATEWAY = "http://127.0.0.1:8411/v1"
ANSWER_MODEL = "openai/gpt-oss-120b"
JUDGE_MODEL = "nemotron-3-ultra"


_NEGATIVE = ("WRONG", "INCORRECT", "NOT CORRECT")


def _json_label(text: str) -> str | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if m:
        try:
            label = str(json.loads(m.group(0)).get("label", "")).strip().upper()
            if label == "CORRECT":
                return "CORRECT"
            if label in _NEGATIVE:
                return "WRONG"
        except ValueError:
            pass
    upper = (text or "").upper()
    negative = any(re.search(rf"\b{w}\b", upper) for w in _NEGATIVE)
    positive = re.search(r"(?<!IN)(?<!NOT )\bCORRECT\b", upper) is not None
    if positive and not negative:
        return "CORRECT"
    if negative and not positive:
        return "WRONG"
    return None



def paused(system: str) -> bool:
    """A clean stop between sessions (D106): results/jobs/pause-locomo, or pause-locomo-<system>, makes the runner exit
    with code 75 before its next session; started again, it resumes there. The EverOS recycler uses it."""
    jobs = Path("results/jobs")
    return (jobs / "pause-locomo").exists() or (jobs / f"pause-locomo-{system}").exists()

class Runner:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self._reuse = {}                                  # --reuse-from: judged rows of runs with the same models
        for path in Path("results/locomo").glob(f"{args.reuse_from}-conv-*/answers.jsonl") if args.reuse_from else []:
            summary = path.parent / "summary.json"
            meta = json.loads(summary.read_text()) if summary.exists() else {}
            if (meta.get("answer_model"), meta.get("judge_model")) != (args.model, args.judge):
                print(f"not reusing {path.parent.name}: other models or no summary", flush=True)
                continue
            for r in map(json.loads, path.read_text().splitlines()):
                if r.get("label"):
                    self._reuse[(r["conversation_id"], r["index"])] = r
        self.out = Path("results/locomo") / args.run_id
        self.out.mkdir(parents=True, exist_ok=True)
        self.state_path = self.out / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {"ingested": {}, "timings": {}}
        # --store-from answers from an earlier run's stores (banks, collections) without ingesting again. --rejudge only
        # grades stored answers, so it needs no store (nor the system's server).
        self.adapter = None if getattr(args, "rejudge", False) else load_adapter(args.system, args.store_from or args.run_id, args.gateway, args.model)
        headers = {"X-Run-Id": args.run_id, "X-System": f"locomo-{args.system}"}
        self.llm = OpenAI(base_url=args.gateway, api_key="gateway", timeout=600, default_headers=headers, max_retries=2)

    def _save_state(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=1))

    def ingest(self, sample: dict) -> None:
        cid = sample["sample_id"]
        done = set(self.state["ingested"].get(cid, []))
        for s in data.sessions(sample)[: self.args.max_sessions or None]:
            if s.index in done:
                continue
            if paused(self.args.system):
                print(f"paused before {cid} session {s.index}", flush=True)
                sys.exit(75)
            t0 = time.monotonic()
            self.adapter.ingest_session(s)
            dt = round(time.monotonic() - t0, 2)
            done.add(s.index)
            self.state["ingested"][cid] = sorted(done)
            self.state["timings"].setdefault(cid, {}).setdefault("sessions", {})[str(s.index)] = dt
            self._save_state()
            print(f"  ingested {cid} session {s.index} ({len(s.turns)} turns) in {dt}s", flush=True)
        t0 = time.monotonic()
        self.adapter.finalize(cid)
        self.state["timings"][cid]["finalize_s"] = round(time.monotonic() - t0, 2)
        self._record_finalize(cid)
        self._save_state()

    def _record_finalize(self, cid: str) -> None:
        """Keep what the system reports about its background work (e.g. failed operations) with the run."""
        if hasattr(self.adapter, "finalize_report"):
            report = self.adapter.finalize_report(cid)
            self.state.setdefault("finalize", {})[cid] = report
            failed = (report.get("operations") or {}).get("failed", 0)
            if failed:
                print(f"  WARNING {cid}: {failed} background operations failed", flush=True)

    def _ask(self, sample: dict, q: data.Question) -> dict:
        conv = sample["conversation"]
        t0 = time.monotonic()
        found = [m.render() for m in self.adapter.search(q.conversation_id, q.question, self.args.k)]
        t_search = time.monotonic() - t0
        kept = fit_budget(found, self.args.budget) if self.args.budget else found
        earlier = self._earlier(q)
        if earlier and earlier["retrieved"] == kept:    # the same memories: the earlier answer and label stand
            return {**earlier, "reused_from": self.args.reuse_from, "search_s": round(t_search, 3)}
        prompt = ANSWER.format(speakers=f"{conv['speaker_a']} and {conv['speaker_b']}",
                               memories="\n".join(kept) or "(none)", question=q.question)
        t1 = time.monotonic()
        answer, attempts = self._answer(prompt)
        t_answer = time.monotonic() - t1
        t2 = time.monotonic()
        if self.args.defer_judge and time.time() < getattr(self, "_judge_down_until", 0):
            judged, label = "judge unavailable (not asked: it failed within the last 10 minutes)", None
        else:
            try:
                judged, label = self._judge(q.question, q.answer, answer)
            except APIError as e:                         # --defer-judge: the judge is down; --rejudge grades it later
                if not self.args.defer_judge:
                    raise
                self._judge_down_until = time.time() + 600
                judged, label = f"judge unavailable: {e}", None
        return {
            "conversation_id": q.conversation_id, "index": q.index, "category": q.category,
            "question": q.question, "gold": q.answer, "answer": answer.strip(),
            "label": label, "judge_raw": (judged or "")[:500], "f1": round(f1(answer, q.answer), 4),
            "retrieved": kept, "retrieved_chars": sum(len(m) for m in kept),
            **({"budget": self.args.budget, "found": found, "found_chars": sum(len(m) for m in found)} if self.args.budget else {}),
            "answer_attempts": attempts,
            "search_s": round(t_search, 3), "answer_s": round(t_answer, 3), "judge_s": round(time.monotonic() - t2, 3),
        }

    def _earlier(self, q: data.Question) -> dict | None:
        """--reuse-from: this question's row in that earlier run of the same system and conversation."""
        return self._reuse.get((q.conversation_id, q.index))

    def _answer(self, prompt: str, attempts: int = 3) -> tuple[str, int]:
        """Answer with the answer model; retry an empty reply or one cut off at max_tokens (gpt-oss's
        reasoning counts against it), with a larger limit."""
        answer = ""
        for i in range(attempts):
            choice = self.llm.chat.completions.create(model=self.args.model, messages=[{"role": "user", "content": prompt}],
                                                      temperature=0, max_tokens=4000 * (i + 1)).choices[0]
            answer = choice.message.content or ""
            if answer.strip() and choice.finish_reason != "length":
                return answer, i + 1
        return answer, attempts

    def _judge(self, question: str, gold: str, answer: str, attempts: int = 3) -> tuple[str, str | None]:
        """Grade with the judge model; retry when the reply is empty or has no readable label."""
        judged = ""
        for _ in range(attempts):
            judged = self.llm.chat.completions.create(
                model=self.args.judge, temperature=0, max_tokens=4000,
                messages=[{"role": "user", "content": JUDGE.format(question=question, gold=gold, answer=answer.strip())}],
            ).choices[0].message.content or ""
            label = _json_label(judged)
            if label:
                return judged, label
        return judged, None

    def rejudge(self) -> int:
        """Re-grade rows whose label is missing (e.g. an empty judge reply)."""
        path = self.out / "answers.jsonl"
        rows = [json.loads(l) for l in path.read_text().splitlines()]
        fixed = 0
        for r in rows:
            if r.get("label") is None:
                r["judge_raw"], r["label"] = (lambda j: ((j[0] or "")[:500], j[1]))(self._judge(r["question"], r["gold"], r["answer"]))
                r["rejudged"] = True                      # audit trail: graded again after an empty or unreadable judge reply
                fixed += r["label"] is not None
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return fixed

    def questions(self, sample: dict) -> None:
        path = self.out / "answers.jsonl"
        seen = set()
        if path.exists():
            seen = {(r["conversation_id"], r["index"]) for r in map(json.loads, path.read_text().splitlines())}
        todo = [q for q in data.questions(sample) if (q.conversation_id, q.index) not in seen]
        if self.args.max_questions:
            todo = todo[: max(0, self.args.max_questions - len(seen))]
        t0 = time.monotonic()
        with ThreadPoolExecutor(self.args.workers) as pool, path.open("a") as f:
            for n, row in enumerate(pool.map(lambda q: self._ask(sample, q), todo), 1):
                f.write(json.dumps(row) + "\n")
                f.flush()
                if n % 10 == 0 or n == len(todo):
                    print(f"  {sample['sample_id']}: {n}/{len(todo)} questions, {time.monotonic() - t0:.0f}s", flush=True)
        self.state["timings"].setdefault(sample["sample_id"], {})["questions_s"] = round(time.monotonic() - t0, 2)
        self._save_state()

    def summary(self) -> dict:
        rows = [json.loads(l) for l in (self.out / "answers.jsonl").read_text().splitlines()]
        earlier = json.loads((self.out / "summary.json").read_text()) if (self.out / "summary.json").exists() else {}
        system = self.adapter.describe() if self.adapter else earlier.get("system")   # --rejudge keeps the run's description
        summary = {"run_id": self.args.run_id, "store_from": self.args.store_from, "system": system, "answer_model": self.args.model,
                   "judge_model": self.args.judge, "k": self.args.k, "scores": summarise(rows),
                   "timings": self.state["timings"]}
        (self.out / "summary.json").write_text(json.dumps(summary, indent=1))
        return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--system", required=True, choices=["hindsight", "mem0", "memgate", "memgate-nofilter", "rag", "rag-plus", "rag-rerank", "fullcontext", "openviking", "falda", "everos"])
    p.add_argument("--run-id", required=True)
    p.add_argument("--conversations", nargs="*", help="sample ids, e.g. conv-26 (default: all)")
    p.add_argument("--k", type=int, default=20, help="memories retrieved per question")
    p.add_argument("--budget", type=int, help="fill this many characters from the k retrieved (fit_budget, the last item "
                                              "truncated); every system the same. The whole list is kept in the row")
    p.add_argument("--workers", type=int, default=6, help="parallel questions (the gateway still caps ALCF at 6)")
    p.add_argument("--max-questions", type=int, default=0, help="stop after this many questions per run (0 = all)")
    p.add_argument("--max-sessions", type=int, default=0, help="ingest only the first N sessions (smoke tests)")
    p.add_argument("--skip-ingest", action="store_true")
    p.add_argument("--store-from", help="answer from this earlier run id's stores (implies --skip-ingest)")
    p.add_argument("--reuse-from", help="<prefix>-<system> of an earlier run (e.g. fair-2026-10-04-rag-plus): a question whose retrieved list is "
                                        "unchanged keeps that run's answer and label (only changed lists are answered again)")
    p.add_argument("--ingest-only", action="store_true",
                   help="ingest and finalize, ask nothing (phase one of a run whose stores are shared, e.g. memgate's bank)")
    p.add_argument("--rejudge", action="store_true", help="only re-grade unlabelled answers, then re-summarise")
    p.add_argument("--defer-judge", action="store_true",
                   help="when a judge call fails, keep the answer unlabelled (for --rejudge) instead of stopping the run")
    p.add_argument("--gateway", default=GATEWAY)
    p.add_argument("--model", default=ANSWER_MODEL)
    p.add_argument("--judge", default=JUDGE_MODEL)
    args = p.parse_args()

    if args.store_from:
        args.skip_ingest = True
    runner = Runner(args)
    if args.rejudge:
        print(f"re-graded {runner.rejudge()} answers")
        print(json.dumps(runner.summary()["scores"], indent=1))
        return
    samples = [s for s in data.load() if not args.conversations or s["sample_id"] in args.conversations]
    for sample in samples:
        print(f"{sample['sample_id']}: ingest", flush=True)
        if not args.skip_ingest:
            runner.ingest(sample)
        else:
            runner.adapter.finalize(sample["sample_id"])  # still wait for background processing
            runner._record_finalize(sample["sample_id"])
        if args.ingest_only:
            continue
        print(f"{sample['sample_id']}: questions", flush=True)
        runner.questions(sample)
    if args.ingest_only:
        return
    s = runner.summary()
    print(json.dumps(s["scores"], indent=1))


if __name__ == "__main__":
    main()
