"""Run HaluMem-Medium against one memory system (the run step; `smbench.halumem.judge` scores it).

    python -m smbench.halumem.run --system mem0 --run-id hm-2026-10-07-mem0-s0 --users 0 1 --k 50 --budget 6000

HaluMem's protocol (eval/eval_memzero.py at MemTensor/HaluMem 718f16f), with this benchmark's fixed answer model,
shared answer prompt and text budget. Per user (one store), sessions in order:
  1. ingest the session and finalize (wait for background work, or distil);
  2. extraction: list the store (`memories`) and take what is new since the previous session. The authors read
     what each system's add() returned; listing before and after does the same for systems whose ingest returns
     nothing, and counts a memory rewritten by an update as extracted in that session;
  3. update: for each updated memory point, search with its content (top 10, as the authors do);
  4. questions: answer each of the session's questions from k memories cut to the shared character budget, with
     the LongMemEval answer prompt dated to the session's end (answers change as facts are updated, so each
     question is asked at its own session).
One JSON line per session in sessions.jsonl; state.json lists the sessions done, so a run resumes at the next session.
The listing after each session is kept in listings/<user>.json, so a resumed user's next extraction is taken against
it rather than a fresh listing (which would already hold what an interrupted session stored, D106). To stop a run
cleanly, create results/jobs/pause-halumem-<system> (or pause-halumem for every system): each runner exits with code
75 before its next session, and resumes there when started again (the EverOS recycler does this, D106).
"""

from __future__ import annotations

import argparse
import inspect
import json
import sys
import time
from collections import Counter
from pathlib import Path

from openai import OpenAI

from smbench.adapters import fit_budget, load_adapter
from smbench.halumem import data
from smbench.longmemeval.prompts import ANSWER

UPDATE_K = 10


def new_items(before: list[str], after: list[str]) -> list[str]:
    """Items in `after` beyond those in `before`, counting duplicates (a multiset difference, in `after`'s order)."""
    left = Counter(before)
    out = []
    for m in after:
        if left[m]:
            left[m] -= 1
        else:
            out.append(m)
    return out


class Runner:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.out = Path("results/halumem") / args.run_id
        self.out.mkdir(parents=True, exist_ok=True)
        self.state_path = self.out / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {"done": {}, "timings": {}}
        self.adapter = load_adapter(args.system, args.run_id, args.gateway, args.model)
        if not hasattr(self.adapter, "memories"):
            raise SystemExit(f"{args.system} has no memories() listing, which HaluMem's extraction step needs")
        self.llm = OpenAI(base_url=args.gateway, api_key="gateway", timeout=900, max_retries=2,
                          default_headers={"X-Run-Id": args.run_id, "X-System": f"halumem-{args.system}"})

    def _save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=1))

    def _chat(self, prompt: str, attempts: int = 3) -> tuple[str, int]:
        text = ""
        for i in range(attempts):
            choice = self.llm.chat.completions.create(model=self.args.model, messages=[{"role": "user", "content": prompt}],
                                                      temperature=0, max_tokens=4000 * (i + 1)).choices[0]
            text = choice.message.content or ""
            if text.strip() and choice.finish_reason != "length":
                return text, i + 1
        return text, attempts

    def _search(self, cid: str, query: str, k: int, as_of) -> list[str]:
        kw = {"as_of": as_of} if "as_of" in inspect.signature(self.adapter.search).parameters else {}
        return [m.render() for m in self.adapter.search(cid, query, k, **kw)][:k]    # FALDA's /recall ignores k (D106)

    def _paused(self) -> bool:
        jobs = Path("results/jobs")
        return (jobs / "pause-halumem").exists() or (jobs / f"pause-halumem-{self.args.system}").exists()

    def user(self, user: dict) -> None:
        cid = user["uuid"]
        done = set(self.state["done"].get(cid, []))
        if len(done) >= len(user["sessions"]):
            return                                                        # finished: nothing to list or resume
        listing = self.out / "listings" / f"{cid}.json"
        saved = json.loads(listing.read_text()) if listing.exists() else None
        if not done:
            before = []
        elif saved and saved["session"] == max(done):
            before = saved["memories"]
        else:
            print(f"WARNING {cid[:8]}: no saved listing after session {max(done)}; listing the store", flush=True)
            before = self.adapter.memories(cid)
        if done and saved and saved.get("finalize") and hasattr(self.adapter, "reports"):
            self.adapter.reports[cid] = dict(saved["finalize"])          # FALDA's stall and re-ask counts (D106)
        for session, raw in zip(data.sessions(user), user["sessions"]):
            if session.index in done:
                continue
            if self._paused():
                print(f"paused before {cid[:8]} session {session.index}", flush=True)
                sys.exit(75)
            t0 = time.monotonic()
            self.adapter.ingest_session(session)
            self.adapter.finalize(cid)
            t_ingest = time.monotonic() - t0
            after = self.adapter.memories(cid)
            extracted, before = new_items(before, after), after
            end = data.when(raw["end_time"])
            updates = [{"index": mp["index"], "memories_from_system": self._search(cid, mp["memory_content"], UPDATE_K, end)}
                       for mp in raw["memory_points"] if mp["is_update"] == "True" and mp["original_memories"]]
            answers = []
            for qi, q in enumerate(raw.get("questions") or []):
                found = self._search(cid, q["question"], self.args.k, end)
                mems = fit_budget(found, self.args.budget) if self.args.budget else found
                answer, attempts = self._chat(ANSWER.format(question_date=raw["end_time"], memories="\n".join(mems) or "(none)",
                                                            question=q["question"]))
                answers.append({"index": qi, "question": q["question"], "system_response": answer.strip(),
                                "answer_attempts": attempts, "retrieved": mems, "retrieved_chars": sum(map(len, mems)),
                                "found_chars": sum(map(len, found))})
            report = self.adapter.finalize_report(cid) if hasattr(self.adapter, "finalize_report") else {}
            row = {"uuid": cid, "session": session.index, "store_size": len(after), "extracted_memories": extracted,
                   "updates": updates, "questions": answers, "ingest_s": round(t_ingest, 2),
                   "total_s": round(time.monotonic() - t0, 2), "finalize": report}
            listing.parent.mkdir(exist_ok=True)
            tmp = listing.with_suffix(".tmp")
            tmp.write_text(json.dumps({"session": session.index, "memories": after,
                                       "finalize": report.get("operations", report) if isinstance(report, dict) else None}))
            tmp.replace(listing)
            with (self.out / "sessions.jsonl").open("a") as f:
                f.write(json.dumps(row) + "\n")
            done.add(session.index)
            self.state["done"][cid] = sorted(done)
            self._save()
            print(f"  {cid[:8]} session {session.index}: {len(extracted)} extracted, {len(updates)} update searches, "
                  f"{len(answers)} questions ({t_ingest:.0f} s ingest)", flush=True)

    def describe(self) -> dict:
        return {"run_id": self.args.run_id, "system": self.adapter.describe(), "dataset": str(data.DATA), "sha256": data.SHA256,
                "answer_model": self.args.model, "k": self.args.k, "budget": self.args.budget, "update_k": UPDATE_K}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--system", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--users", type=int, nargs="*", help="user indices in the file (default: all)")
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--k", type=int, default=50)
    p.add_argument("--budget", type=int, default=6000)
    p.add_argument("--gateway", default="http://127.0.0.1:8411/v1")
    p.add_argument("--model", default="openai/gpt-oss-120b")
    args = p.parse_args()
    runner = Runner(args)
    users = data.users(data.load(), args.users)[args.shard::args.shards]
    (runner.out / "settings.json").write_text(json.dumps(runner.describe(), indent=1))
    for u in users:
        print(f"{u['uuid'][:8]}: {len(u['sessions'])} sessions", flush=True)
        runner.user(u)
    print("done", flush=True)


if __name__ == "__main__":
    main()
