"""Score a HaluMem run with the authors' four prompts (eval/evaluation.py at 718f16f) and the benchmark's judge model.

    python -m smbench.halumem.judge hm-2026-10-07-mem0-s0 [--accuracy-sample 1.0] [--workers 8]

For each session in results/halumem/<run>/sessions.jsonl:
  - integrity: every gold memory point that is not an update with system memories found (interference points
    included, scored apart in aggregate) against the session's extracted memories; empty extraction scores 0;
  - accuracy: every extracted memory against the session's dialogue and gold points (`--accuracy-sample` judges a
    stable fraction of them, for systems that store every turn);
  - update: every updated memory point with the memories the update search found;
  - questions: every question, with its reference answer and evidence points.
Writes judged.jsonl (one line per judged item, with its kind, keys and the parsed verdict); resumable.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import OpenAI

from smbench.halumem import data
from smbench.halumem.prompts import json_reply, prompts
from smbench.halumem.run import UPDATE_K

RESULTS = Path("results/halumem")


def dialogue_text(session: dict) -> str:
    lines = []
    for t in session["dialogue"]:
        lines.append(f'[{t["timestamp"]}]{t["role"]}: {t["content"]}')
        if t["role"] == "assistant":
            lines.append("")
    return "\n".join(lines)


def sampled(key: str, fraction: float) -> bool:
    return fraction >= 1 or int(hashlib.sha1(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < fraction


def items(run_rows: list[dict], users: dict[str, dict], accuracy_sample: float) -> list[dict]:
    """Every judgement the run needs, as {key, kind, prompt, meta}."""
    P = prompts()
    out = []
    for row in run_rows:
        raw = users[row["uuid"]]["sessions"][row["session"] - 1]
        base = {"uuid": row["uuid"], "session": row["session"]}
        found = {u["index"]: u["memories_from_system"][:UPDATE_K] for u in row["updates"]}   # FALDA returned more (D106)
        extracted = "\n".join(row["extracted_memories"])
        for mp in raw["memory_points"]:
            if mp["is_update"] == "True" and found.get(mp["index"]):
                out.append({"key": f"{row['uuid']}/{row['session']}/u{mp['index']}", "kind": "update",
                            "prompt": P["EVALUATION_PROMPT_FOR_UPDATE_MEMORY"].format(
                                memories="\n".join(found[mp["index"]]), updated_memory=mp["memory_content"],
                                original_memory="\n".join(mp["original_memories"])),
                            "meta": {**base, "index": mp["index"], "memory_type": mp["memory_type"], "importance": mp["importance"]}})
            else:
                out.append({"key": f"{row['uuid']}/{row['session']}/i{mp['index']}", "kind": "integrity",
                            "prompt": None if not extracted.strip() else P["EVALUATION_PROMPT_FOR_MEMORY_INTEGRITY"].format(
                                memories=extracted, expected_memory_point=mp["memory_content"]),
                            "meta": {**base, "index": mp["index"], "memory_type": mp["memory_type"], "importance": mp["importance"],
                                     "memory_source": mp["memory_source"]}})
        golden = "\n".join(m["memory_content"] for m in raw["memory_points"] if m["memory_source"] != "interference")
        dialogue = dialogue_text(raw)
        for j, m in enumerate(row["extracted_memories"]):
            key = f"{row['uuid']}/{row['session']}/a{j}"
            if sampled(key, accuracy_sample):
                out.append({"key": key, "kind": "accuracy",
                            "prompt": P["EVALUATION_PROMPT_FOR_MEMORY_ACCURACY"].format(dialogue=dialogue, golden_memories=golden, candidate_memory=m),
                            "meta": base})
        for a in row["questions"]:
            q = raw["questions"][a["index"]]
            out.append({"key": f"{row['uuid']}/{row['session']}/q{a['index']}", "kind": "question",
                        "prompt": P["EVALUATION_PROMPT_FOR_QUESTION"].format(
                            question=q["question"], reference_answer=q["answer"],
                            key_memory_points="\n".join(e["memory_content"] for e in q["evidence"]), response=a["system_response"]),
                        "meta": {**base, "index": a["index"], "question_type": q["question_type"], "difficulty": q["difficulty"]}})
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_id")
    p.add_argument("--accuracy-sample", type=float, default=1.0)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--gateway", default="http://127.0.0.1:8411/v1")
    p.add_argument("--judge", default="nemotron-3-ultra")
    args = p.parse_args()
    out = RESULTS / args.run_id
    rows = [json.loads(line) for line in (out / "sessions.jsonl").read_text().splitlines() if line.strip()]
    users = {u["uuid"]: u for u in data.load()}
    path = out / "judged.jsonl"
    done = {json.loads(line)["key"] for line in path.read_text().splitlines()} if path.exists() else set()
    todo = [it for it in items(rows, users, args.accuracy_sample) if it["key"] not in done]
    llm = OpenAI(base_url=args.gateway, api_key="gateway", timeout=900, max_retries=2,
                 default_headers={"X-Run-Id": f"{args.run_id}-judge", "X-System": "halumem-judge"})

    def judge(it: dict) -> dict:
        if it["prompt"] is None:                            # nothing extracted: the authors score integrity 0
            return {"key": it["key"], "kind": it["kind"], **it["meta"], "verdict": {"score": 0}, "raw": "", "attempts": 0}
        reply, verdict = "", None
        for attempt in range(1, 4):
            reply = llm.chat.completions.create(model=args.judge, temperature=0, max_tokens=4000 * attempt,   # an empty reply ran out (D106)
                                                messages=[{"role": "user", "content": it["prompt"]}]).choices[0].message.content or ""
            verdict = json_reply(reply)
            if verdict:
                break
        return {"key": it["key"], "kind": it["kind"], **it["meta"], "verdict": verdict, "raw": reply[:400], "attempts": attempt}

    with ThreadPoolExecutor(args.workers) as pool, path.open("a") as f:
        for n, r in enumerate(pool.map(judge, todo), 1):
            f.write(json.dumps(r) + "\n")
            f.flush()
            if n % 200 == 0:
                print(f"{n}/{len(todo)} judged", flush=True)
    print(f"{args.run_id}: {len(todo)} judged, {len(done)} earlier", flush=True)


if __name__ == "__main__":
    main()
