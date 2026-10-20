"""Run BEAM's 100K tier against one memory system (the run step; `smbench.beam.judge` scores it).

    python -m smbench.beam.run --system mem0 --run-id beam-pilot-mem0-s0 --conversations 4 15 --shard 0 --shards 2

Per conversation (one store, "beam-<id>"): ingest its sessions in order (progress in state.json, so a run resumes at
the next session), finalize (wait for background work, or distil), then answer each of its 20 probing questions from
k = 50 retrieved memories cut to the shared 6,000-character budget (`fit_budget`), with the shared answer prompt and
answer model, dated to the question (the last session's time anchor; Hindsight's search also gets it as `as_of`, as on
LongMemEval). One JSON line per question in answers.jsonl, with the text the answer model saw (`retrieved`), its size,
and the whole ranked list when the budget cut it (`found`). A conversation whose questions are all answered is skipped.

`--shard i --shards n` takes every n-th conversation of those selected (`--conversations`, default all 20), so several
processes share the tier, each with its own run id. To stop runs cleanly, create results/jobs/pause-beam (every system)
or results/jobs/pause-beam-<system>: each runner exits with code 75 before its next session (and before each
conversation, so runs that don't ingest stop too) and resumes there when started again. `--store-from RUN` answers from
an earlier run's stores without ingesting. A run resumes only with the settings it started with (refused otherwise).

The adapter's finalize report (FALDA: passes, dead jobs, stalls) is saved after every session and, for an adapter that
keeps its counts in `reports` (FALDA), restored on resume, so a store that stalled before a pause stays stalled (D69)
and its counts carry over, as in the HaluMem runner (D106). fullcontext is not offered: the shared 6,000-character
budget would cut it to the start of the first session, and a whole conversation (404k-905k characters) exceeds the
answer model's context.

A session longer than the model's context (Sophia's gpt-oss-120b takes 65,536 tokens) fails for a system that sends it
whole: the prompt is refused, or leaves no room for the reply. Gus (2026-10-20, D141): the system fails that session.
The run records it (`failed_sessions` in state.json and summary.json, with the evidence) and goes on, and the system is
scored with what it stored; any other ingest error still stops the run (an outage is not the system's failure).
"""

from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
import time
from pathlib import Path

from openai import OpenAI

from smbench.adapters import day, fit_budget, load_adapter
from smbench.beam import data
from smbench.beam.prompts import answer_prompt

GATEWAY = "http://127.0.0.1:8411/v1"
ANSWER_MODEL = "openai/gpt-oss-120b"
SYSTEMS = ["hindsight", "mem0", "rag", "rag-plus", "rag-rerank", "openviking", "falda", "openviking-roles", "everos"]
RESULTS = Path("results/beam")


# What a session too long for the model's context leaves in the error a system raises (D141): the model refusing the
# prompt, or (OpenViking) every extraction reply cut off at the context with nothing parseable, which only a long
# session can cause (it happened on beam-10 session 2 alone: prompts of 62,900-63,038 tokens, replies cut at 65,536).
OVER_CONTEXT = re.compile(r"Input length \(\d+\) exceeds model's maximum context length \(\d+\)|maximum context length")
NO_ROOM, LONG_SESSION_CHARS = "failure_kind=empty_response", 131_072
# ALCF's code for an error the model raised (a 500 with a traceback from its vLLM wrapper). OpenViking passes its
# commit task's error on cut short (about 500 characters), before the model's own message, so on a long session this
# is the evidence there is: beam-18 session 1, refused at 83,900 tokens per OpenViking's server log, reached the runner
# as "Error code: 500 - {'error': {'code': 'internal_endpoint_error', ..." alone (D144).
MODEL_REFUSED = "internal_endpoint_error"
# Sessions whose context failure is established from the logs but which now report no cause: OpenViking committed them
# (and their two retries) on 2026-10-18, so a resumed run reads only "no memories were extracted" (D138, D141).
ESTABLISHED = {
    ("openviking", "beam-10", 2): "2026-10-18: extraction prompts of 62,900-63,038 tokens, every reply cut off at the 65,536 "
                                  "context (empty_response, 4 iterations, 3 attempts)",
    ("openviking", "beam-11", 2): "2026-10-18: Input length (71407) exceeds model's maximum context length (65536)",
    ("openviking", "beam-12", 3): "2026-10-18: Input length (97803) exceeds model's maximum context length (65536)",
    ("openviking", "beam-18", 1): "2026-10-20: Input length (83900) exceeds model's maximum context length (65536) "
                                  "(OpenViking's server log)",
    ("openviking", "beam-20", 4): "2026-10-20: Input length (88508) exceeds model's maximum context length (65536) "
                                  "(OpenViking's server log; its runner predated the internal_endpoint_error rule)",
}


def context_failure(system: str, cid: str, session, error: BaseException) -> str | None:
    """The evidence that `error` is the session being too long for the model's context, or None (D141)."""
    text, e = "", error
    while e is not None:                                  # the error and what caused it
        text += f" {e}"
        e = e.__cause__ or e.__context__
    if m := OVER_CONTEXT.search(text):
        return m.group(0)
    chars = sum(len(t.text) for t in session.turns)
    if NO_ROOM in text and chars >= LONG_SESSION_CHARS:
        return f"{NO_ROOM} on a session of {chars:,} characters (the replies had no room left in the context)"
    if MODEL_REFUSED in text and chars >= LONG_SESSION_CHARS:
        return f"{MODEL_REFUSED} on a session of {chars:,} characters (the model refused the request; its message cut short)"
    if "no memories were extracted" in text and (system, cid, session.index) in ESTABLISHED:
        return ESTABLISHED[(system, cid, session.index)]
    return None


def paused(system: str) -> bool:
    """A clean stop between sessions: results/jobs/pause-beam, or pause-beam-<system>, makes the runner exit with code
    75 before its next session; started again, it resumes there."""
    jobs = Path("results/jobs")
    return (jobs / "pause-beam").exists() or (jobs / f"pause-beam-{system}").exists()


class Runner:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.out = RESULTS / args.run_id
        self.out.mkdir(parents=True, exist_ok=True)
        self.state_path = self.out / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {"ingested": {}, "timings": {}}
        self.adapter = load_adapter(args.system, args.store_from or args.run_id, args.gateway, args.model)
        self.llm = OpenAI(base_url=args.gateway, api_key="gateway", timeout=900, max_retries=2,
                          default_headers={"X-Run-Id": args.run_id, "X-System": f"beam-{args.system}"})

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1))
        tmp.replace(self.state_path)

    def _report(self, cid: str) -> None:
        if hasattr(self.adapter, "finalize_report"):
            self.state.setdefault("finalize", {})[cid] = self.adapter.finalize_report(cid)   # FALDA's stalls, failures

    def restore(self, cid: str) -> None:
        """Give an adapter that keeps per-store counts in `reports` (FALDA) the counts saved before a pause or crash."""
        saved = self.state.get("finalize", {}).get(cid)
        if saved and hasattr(self.adapter, "reports") and cid not in self.adapter.reports:
            self.adapter.reports[cid] = dict(saved.get("operations", saved))

    def ingest(self, conv: dict) -> None:
        cid = data.store_id(conv)
        done = set(self.state["ingested"].get(cid, []))
        failed = self.state.get("failed_sessions", {}).get(cid, {})
        if done:
            self.restore(cid)
        for s in data.sessions(conv):
            if s.index in done or str(s.index) in failed:
                continue
            if paused(self.args.system):
                print(f"paused before {cid} session {s.index}", flush=True)
                sys.exit(75)
            t0 = time.monotonic()
            try:
                self.adapter.ingest_session(s)
            except Exception as e:                         # noqa: BLE001 - classified, else raised again
                reason = context_failure(self.args.system, cid, s, e)
                if reason is None:
                    raise
                failed = self.state.setdefault("failed_sessions", {}).setdefault(cid, {})
                failed[str(s.index)] = reason
                self._report(cid)
                self._save()
                print(f"  WARNING {cid} session {s.index}: longer than the model's context, recorded as failed: {reason}", flush=True)
                continue
            done.add(s.index)
            self.state["ingested"][cid] = sorted(done)
            self.state["timings"].setdefault(cid, {}).setdefault("sessions", {})[str(s.index)] = round(time.monotonic() - t0, 2)
            self._report(cid)
            self._save()
            print(f"  {cid} session {s.index}: {len(s.turns)} turns ingested", flush=True)

    def finalize(self, cid: str) -> None:
        t0 = time.monotonic()
        self.adapter.finalize(cid)
        self.state["timings"].setdefault(cid, {})["finalize_s"] = round(time.monotonic() - t0, 2)
        self._report(cid)
        self._save()

    def _chat(self, prompt: str, attempts: int = 3) -> tuple[str, int]:
        """Retry an empty reply or one cut off at max_tokens, with a larger limit."""
        text = ""
        for i in range(attempts):
            choice = self.llm.chat.completions.create(model=self.args.model, messages=[{"role": "user", "content": prompt}],
                                                      temperature=0, max_tokens=4000 * (i + 1)).choices[0]
            text = choice.message.content or ""
            if text.strip() and choice.finish_reason != "length":
                return text, i + 1
        return text, attempts

    def ask(self, conv: dict, q: dict) -> dict:
        cid = data.store_id(conv)
        when = data.question_date(conv)
        t0 = time.monotonic()
        as_of = ({"as_of": when} if not self.args.no_as_of and "as_of" in inspect.signature(self.adapter.search).parameters else {})
        found = [m.render() for m in self.adapter.search(cid, q["question"], self.args.k, **as_of)][:self.args.k]
        t_search = time.monotonic() - t0
        mems = fit_budget(found, self.args.budget) if self.args.budget else found
        t1 = time.monotonic()
        answer, attempts = self._chat(answer_prompt(mems, q["question"], day(when), self.args.answer_prompt))
        return {**{k: q[k] for k in ("key", "conversation_id", "ability", "index", "question", "gold", "rubric", "difficulty")},
                "store": cid, "question_date": day(when), "answer": answer.strip(), "answer_attempts": attempts,
                "answer_prompt": self.args.answer_prompt, "retrieved": mems, "retrieved_chars": sum(map(len, mems)),
                "found_chars": sum(map(len, found)), "k": self.args.k, "budget": self.args.budget, "as_of": bool(as_of),
                **({"found": found} if mems != found else {}),        # the whole ranked list, to re-cut at another budget
                "search_s": round(t_search, 3), "answer_s": round(time.monotonic() - t1, 3)}

    RESUME_KEYS = ("system_name", "store_from", "answer_model", "answer_prompt", "k", "budget", "as_of", "sha256")

    def check_resume(self) -> None:
        """Refuse to continue a run with settings other than those it started with (rows would mix silently)."""
        path = self.out / "settings.json"
        if not path.exists():
            return
        old, new = json.loads(path.read_text()), self.settings()
        changed = {k: (old.get(k), new[k]) for k in self.RESUME_KEYS if k in old and old.get(k) != new[k]}
        if changed:
            raise SystemExit(f"{self.out} was started with other settings {changed}: use a new run id")

    def settings(self) -> dict:
        return {"run_id": self.args.run_id, "system_name": self.args.system, "store_from": self.args.store_from,
                "system": self.adapter.describe(),
                "dataset": str(data.DATA), "sha256": data.SHA256, "answer_model": self.args.model,
                "answer_prompt": self.args.answer_prompt, "k": self.args.k, "budget": self.args.budget,
                "as_of": not self.args.no_as_of, "conversations": self.args.conversations,
                "shard": self.args.shard, "shards": self.args.shards, "skip_conversations": self.args.skip_conversations}


def answered(path: Path) -> set[str]:
    return {json.loads(line)["key"] for line in path.read_text().splitlines() if line.strip()} if path.exists() else set()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--system", required=True, choices=SYSTEMS)
    p.add_argument("--run-id", required=True)
    p.add_argument("--conversations", nargs="+", help="BEAM conversation ids (default: all 20)")
    p.add_argument("--skip-conversations", nargs="+", default=[], help="conversation ids left out, after the shard split, so "
                   "the other conversations keep their shard (conversations 1 and 2 trip Argonne's firewall, D133)")
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--k", type=int, default=50)
    p.add_argument("--budget", type=int, default=6000, help="characters of rendered memories per question, the same for every system")
    p.add_argument("--answer-prompt", choices=["beam", "shared", "authors"], default="beam",
                   help="beam: the shared dated answer prompt plus a rule to say so when memories conflict (default, D113); "
                        "shared: the shared prompt unchanged; authors: BEAM's answer_generation_for_rag")
    p.add_argument("--no-as-of", action="store_true", help="don't pass the question date to search (only Hindsight takes one)")
    p.add_argument("--skip-ingest", action="store_true")
    p.add_argument("--store-from")
    p.add_argument("--gateway", default=GATEWAY)
    p.add_argument("--model", default=ANSWER_MODEL)
    args = p.parse_args(argv)
    if args.store_from:
        args.skip_ingest = True
    runner = Runner(args)
    convs = [c for c in data.conversations(data.load(), args.conversations)[args.shard::args.shards]
             if str(c.get("conversation_id", c.get("id"))) not in set(args.skip_conversations)]
    runner.check_resume()
    (runner.out / "settings.json").write_text(json.dumps(runner.settings(), indent=1))
    path = runner.out / "answers.jsonl"
    seen = answered(path)
    for conv in convs:
        cid = data.store_id(conv)
        todo = [q for q in data.questions(conv) if q["key"] not in seen]
        if not todo:
            continue
        if paused(args.system):
            print(f"paused before {cid}", flush=True)
            sys.exit(75)
        print(f"{cid}: {len(conv['chat'])} sessions, {len(todo)} questions to answer", flush=True)
        if not args.skip_ingest:
            runner.ingest(conv)
        runner.finalize(cid)
        t0 = time.monotonic()
        for q in todo:
            row = runner.ask(conv, q)
            with path.open("a") as f:
                f.write(json.dumps(row) + "\n")
            seen.add(q["key"])
        runner.state["timings"].setdefault(cid, {})["questions_s"] = round(
            runner.state["timings"].get(cid, {}).get("questions_s", 0) + time.monotonic() - t0, 2)
        runner._save()
        print(f"  {cid}: {len(todo)} answered", flush=True)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    summary = {**runner.settings(), "answered": len(rows),
               "retrieved_chars_mean": round(sum(r["retrieved_chars"] for r in rows) / len(rows)) if rows else None,
               "timings": runner.state["timings"], "finalize": runner.state.get("finalize", {}),
               "failed_sessions": runner.state.get("failed_sessions", {})}
    (runner.out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(f"done: {len(rows)} questions answered", flush=True)


if __name__ == "__main__":
    main()
