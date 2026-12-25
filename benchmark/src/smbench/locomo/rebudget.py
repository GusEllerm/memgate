"""Answer LoCoMo again with every system's retrieved memories cut to the same size.

    python -m smbench.locomo.rebudget fair-2026-10-04 --to budget3300-2026-10-04 --budget 3300 \\
        --systems hindsight mem0 rag openviking everos
    python -m smbench.locomo.rebudget fair-2026-10-04 --to topk10-2026-10-04 --top-k 10 --systems everos

k = 20 items is not the same amount of text for every system (an EverOS episode is about 1,900
characters, a Mem0 fact about 150), so a system returning more text hands the answer model more to
work with. This keeps each stored retrieved list (answers.jsonl) in rank order filling a character budget exactly
(whole items, then the next one truncated; never over) or the first N items, and answers and grades again with the same prompts; a row
whose list is unchanged keeps its earlier answer and label. Output goes to <to>-<system>-<conv>/
answers.jsonl, so aggregate.py reads it like any run. Resumable: rows already written are skipped.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import OpenAI

import re

from smbench.adapters import content_len, fit_budget
from smbench.locomo import data
from smbench.locomo.prompts import ANSWER, JUDGE
from smbench.locomo.run import ANSWER_MODEL, GATEWAY, JUDGE_MODEL, _json_label
from smbench.locomo.metrics import f1

RESULTS = Path("results/locomo")


_SAID_RANGE = re.compile(r"^\[said ([^\]\n;]+?) to ([^\]\n;]+?)([;\]])")


def one_date(items: list[str], which: str | None) -> list[str]:
    """Render a "said A to B" range as one of its ends (`which`: "first" or "last"); other items unchanged. FALDA
    dates a memory with every session behind it (D68), so this tests how much the ranges themselves cost."""
    if not which:
        return items
    return [_SAID_RANGE.sub(lambda m: f"[said {m.group(1) if which == 'first' else m.group(2)}{m.group(3)}", x, count=1) for x in items]


def cut(items: list[str], budget: int | None, top_k: int | None, content: bool = False) -> list[str]:
    """The first N items, or the items filling `budget` characters exactly (`fit_budget`: the last one truncated;
    with `content`, the date prefixes don't count)."""
    if top_k:
        return items[:top_k]
    return fit_budget(items, budget, size=content_len if content else len)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="run prefix to read (e.g. fair-2026-10-04)")
    p.add_argument("--to", required=True, help="run prefix to write")
    p.add_argument("--systems", nargs="+", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--budget", type=int, help="characters of rendered memories per question")
    g.add_argument("--top-k", type=int, help="first N memories per question")
    p.add_argument("--content", action="store_true", help="count only content against --budget, not the date prefixes")
    p.add_argument("--lists-from", help="take each question's ranked list from this run prefix's rows (their \"found\" list "
                                         "if kept, else \"retrieved\"); default: the source rows' own")
    p.add_argument("--said", choices=["first", "last"], help="render a said-range as its first or last date (a FALDA sensitivity check)")
    p.add_argument("--workers", type=int, default=6)
    args = p.parse_args()
    llm = OpenAI(base_url=GATEWAY, api_key="gateway", timeout=900, max_retries=2,
                 default_headers={"X-Run-Id": args.to, "X-System": "locomo-rebudget"})
    speakers = {s["sample_id"]: f"{s['conversation']['speaker_a']} and {s['conversation']['speaker_b']}" for s in data.load()}

    def chat(model: str, prompt: str) -> str:
        text = ""
        for i in range(3):
            choice = llm.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}],
                                                 temperature=0, max_tokens=4000 * (i + 1)).choices[0]
            text = choice.message.content or ""
            if text.strip() and choice.finish_reason != "length":
                break
        return text

    def redo(row: dict, ranked: list[str]) -> dict:
        kept = cut(one_date(ranked, args.said), args.budget, args.top_k, args.content)
        out = {**row, "retrieved": kept, "retrieved_chars": sum(len(m) for m in kept),
               "retrieved_content_chars": sum(content_len(m) for m in kept),
               "source_retrieved_chars": row.get("retrieved_chars", sum(len(m) for m in row["retrieved"])),
               "cut": kept != row["retrieved"]}
        out.pop("found", None)
        if not out["cut"]:
            return out                                   # same memories: the earlier answer and label stand
        answer = chat(ANSWER_MODEL, ANSWER.format(speakers=speakers[row["conversation_id"]], memories="\n".join(kept) or "(none)",
                                                  question=row["question"])).strip()
        label, judged = None, ""
        for _ in range(3):
            judged = chat(JUDGE_MODEL, JUDGE.format(question=row["question"], gold=row["gold"], answer=answer))
            label = _json_label(judged)
            if label:
                break
        return {**out, "answer": answer, "label": label, "judge_raw": judged[:500], "f1": round(f1(answer, row["gold"]), 4)}

    for system in args.systems:
        for src in sorted(RESULTS.glob(f"{args.source}-{system}-conv-*")):
            if not (src / "answers.jsonl").exists():
                continue
            dst = RESULTS / src.name.replace(args.source, args.to, 1)
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "state.json").write_text(json.dumps({"ingested": {}, "timings": {}, "rebudget": {
                "source": src.name, "budget": args.budget, "top_k": args.top_k, "content": args.content,
                "lists_from": args.lists_from, "said": args.said}}))
            path = dst / "answers.jsonl"
            done = {(r["conversation_id"], r["index"]) for r in map(json.loads, path.read_text().splitlines())} if path.exists() else set()
            todo = [r for r in map(json.loads, (src / "answers.jsonl").read_text().splitlines())
                    if (r["conversation_id"], r["index"]) not in done]
            lists = {}
            if args.lists_from:
                other = RESULTS / src.name.replace(args.source, args.lists_from, 1) / "answers.jsonl"
                lists = {(r["conversation_id"], r["index"]): r.get("found", r["retrieved"])
                         for r in map(json.loads, other.read_text().splitlines())}
            ranked = [lists[(r["conversation_id"], r["index"])] if lists else r.get("found", r["retrieved"]) for r in todo]
            with ThreadPoolExecutor(args.workers) as pool, path.open("a") as f:
                for row in pool.map(redo, todo, ranked):
                    f.write(json.dumps(row) + "\n")
                    f.flush()
            print(f"{dst.name}: {len(todo)} rows", flush=True)


if __name__ == "__main__":
    main()
