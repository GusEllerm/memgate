"""Score a BEAM run as the authors do (src/evaluation/compute_metrics.py and run_evaluation.py at b2da22e), with the
benchmark's judge model.

    python -m smbench.beam.judge beam-pilot-mem0-s0 [--workers 4] [--judge-question shown|hidden]

Every ability (the authors' `evaluate_<ability>`): each rubric item of the question is judged separately with the
authors' `unified_llm_judge_base_prompt`, which scores 1.0, 0.5 (partial compliance) or 0.0; the question's score is
the mean over its items (`llm_judge_score`). Partial credit is kept as a float: the authors truncated each item's score
with int() until b2da22e (2026-08-30), so 0.5 counted 0; the pinned commit, and this port, use float().

Event ordering, additionally (`event_ordering_score`, align_type "llm"): the answer is split into lines; each line, in
order, is compared with each reference item not yet matched, in order, by the authors' binary "same event/fact"
classifier (`llm_equivalence`), and the first YES replaces the line by that item. Precision, recall and F1 count
matched items; Kendall tau-b compares the reference order with the answer's order over the union of both lists (an
item missing from a list is tied last in it), normalised to (tau + 1) / 2 (`tau_norm`), and final_score = tau_norm x F1.
The authors' report (report_results.py) scores event ordering by `tau_norm`; F1, final_score and the rubric judge's
score are recorded beside it.

Deviations, each where the authors' code is ambiguous or broken:
  - the judge is not shown the question, as in the authors' pinned scorer (`--judge-question hidden`, default since
    D113); `shown` restores the line their prompt had before the fix (see `smbench.beam.prompts`); `hidden`
    reproduces the pinned prompt, which drops it while still asking whether the response addresses it;
  - the verdict is the first JSON object in the reply (`verdict_json`: the whole reply, code fences stripped, else the
    first "{" that decodes; braces inside its strings are fine); a reply with no readable score (the authors fall back
    to json_repair and crash otherwise) is asked again, up to three times with more max_tokens; still unreadable, the
    item scores 0 and is counted (`unreadable`); a score outside 0..1 counts as unreadable;
  - the classifier's verdict is the first "yes" or "no" in its reply (`smbench.longmemeval.run.yes_no`, as for the
    LongMemEval judge), not "yes" anywhere in it; no verdict after three asks counts as NO, as the authors' rule does;
  - blank answer lines are dropped before alignment. The authors split on every newline, so each blank line becomes an
    unmatched item: it lowers precision, and between two items it costs order score too (a correct three-item list
    with one blank line in it scores tau_norm 0.83, not 1), through formatting alone. The authors' exact split is
    scored beside it from the same classifier calls (`authors_split`; blank lines are never sent to the classifier);
  - an empty or all-blank answer leaves nothing to rank once blank lines are dropped, so tau-b is undefined: it scores
    tau_norm 0 and is flagged (`tau_defined`). The authors' split keeps one empty line, which gives such an answer a
    small positive score (0.21 against five items); `authors_split` records that.
The answer is scored as the runner stored it, stripped of leading and trailing whitespace, so blank lines at its ends
never count, even in `authors_split`.
Writes judged.jsonl (one line per rubric item, and one per event-ordering alignment); resumable. Each record names the
judge model, whether the question was shown and the hash of the authors' templates; a run is never judged under two.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from openai import OpenAI

from smbench.beam.prompts import authors, equivalence_messages, judge_prompt
from smbench.longmemeval.run import yes_no

RESULTS = Path("results/beam")
GATEWAY = "http://127.0.0.1:8411/v1"
JUDGE_MODEL = "nemotron-3-ultra"
ATTEMPTS = 3


def verdict_json(text: str | None) -> dict | None:
    """The judge's JSON object: the whole reply (code fences stripped) if it parses, else the first "{" from which a JSON
    object decodes. Braces inside strings (a reason quoting code) are read correctly."""
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", (text or "").strip())
    try:
        whole = json.loads(text)
        if isinstance(whole, dict):
            return whole
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            obj, _ = decoder.raw_decode(text, start)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return None


def rubric_score(verdict: dict | None) -> float | None:
    """The item's score from a judge verdict ({"score": 1.0 | 0.5 | 0.0, "reason": ...}), as a float; None if unreadable."""
    try:
        score = float((verdict or {}).get("score"))
    except (TypeError, ValueError):
        return None
    return score if 0.0 <= score <= 1.0 else None


def kendall_tau_b(x: list[float], y: list[float]) -> float | None:
    """Kendall's tau-b (scipy's variant "b"): (P - Q) / sqrt((P + Q + T) (P + Q + U)), T and U the pairs tied only in x
    or only in y; None when undefined (a constant ranking)."""
    con = dis = tx = ty = 0
    for i in range(len(x)):
        for j in range(i + 1, len(x)):
            dx, dy = x[i] - x[j], y[i] - y[j]
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                tx += 1
            elif dy == 0:
                ty += 1
            elif (dx > 0) == (dy > 0):
                con += 1
            else:
                dis += 1
    denom = math.sqrt((con + dis + tx) * (con + dis + ty))
    return (con - dis) / denom if denom else None


def align(reference: list[str], lines: list[str], same) -> tuple[list[str], list[int | None], list[list]]:
    """The authors' `align_with_llm`: each line, in order, takes the first unmatched reference item that `same(item,
    line)` accepts. Returns the canonical list (matched lines replaced by their item), the matched item per line, and
    every classifier call as [line, item, verdict]. Blank lines are not sent (they stay unmatched)."""
    used: set[int] = set()
    canon, matches, calls = [], [], []
    for li, line in enumerate(lines):
        match = None
        if line.strip():
            for ri, item in enumerate(reference):
                if ri in used:
                    continue
                verdict = same(item, line)
                calls.append([li, ri, verdict])
                if verdict:
                    match = ri
                    break
        matches.append(match)
        if match is None:
            canon.append(line)
        else:
            canon.append(reference[match])
            used.add(match)
    return canon, matches, calls


def order_scores(reference: list[str], system: list[str]) -> dict:
    """The authors' `event_ordering_score` on an aligned answer (`system` = the canonical list from `align`)."""
    tp = len(set(reference) & set(system))
    fp = len([x for x in system if x not in reference])
    fn = len([x for x in reference if x not in system])
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    union = list(dict.fromkeys(list(reference) + list(system)))
    tie = len(union) + 1

    def rank(seq: list[str]) -> list[int]:
        r = {item: i + 1 for i, item in enumerate(seq)}
        return [r.get(u, tie) for u in union]

    tau = kendall_tau_b(rank(reference), rank(system))
    tau_norm = (tau + 1) / 2 if tau is not None else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "tau_norm": tau_norm, "final_score": tau_norm * f1,
            "tau_defined": tau is not None}


def tasks(rows: list[dict], question_shown: bool = True) -> list[dict]:
    """Every judgement a run needs: one per rubric item, and one alignment per event-ordering answer."""
    out = []
    for row in rows:
        meta = {"question_key": row["key"], "conversation_id": row["conversation_id"], "ability": row["ability"],
                "index": row["index"]}
        for j, item in enumerate(row["rubric"]):
            out.append({"key": f"{row['key']}/r{j}", "kind": "rubric", "item": j, "rubric_item": item, "meta": meta,
                        "prompt": judge_prompt(item, row["answer"], row["question"] if question_shown else None)})
        if row["ability"] == "event_ordering":
            out.append({"key": f"{row['key']}/order", "kind": "order", "reference": row["rubric"], "response": row["answer"],
                        "meta": meta})
    return out


class Judge:
    def __init__(self, client, model: str, question_shown: bool):
        self.client, self.model, self.question_shown = client, model, question_shown
        self.stamp = {"judge": model, "question_shown": question_shown, "prompt_sha256": authors()["sha256"]}

    def _reply(self, messages: list[dict], attempt: int) -> str:
        return self.client.chat.completions.create(model=self.model, temperature=0, max_tokens=4000 * attempt,
                                                   messages=messages).choices[0].message.content or ""

    def same(self, item: str, line: str) -> bool | None:
        for attempt in range(1, ATTEMPTS + 1):
            verdict = yes_no(self._reply(equivalence_messages(item, line), attempt))
            if verdict is not None:
                return verdict
        return None

    def rubric(self, task: dict) -> dict:
        reply, verdict, score, attempt = "", None, None, 0
        for attempt in range(1, ATTEMPTS + 1):
            reply = self._reply([{"role": "user", "content": task["prompt"]}], attempt)
            verdict = verdict_json(reply)
            score = rubric_score(verdict)
            if score is not None:
                break
        return {"key": task["key"], "kind": "rubric", **task["meta"], "item": task["item"], "rubric_item": task["rubric_item"],
                "verdict": verdict, "score": score, "raw": reply[:400], "attempts": attempt, **self.stamp}

    def order(self, task: dict) -> dict:
        raw = task["response"].split("\n")
        lines = [line for line in raw if line.strip()]
        canon, matches, calls = align(task["reference"], lines, self.same)
        kept = iter(canon)                                    # the authors' split: blank lines back in place, unmatched
        authors_split = order_scores(task["reference"], [next(kept) if line.strip() else line for line in raw])
        return {"key": task["key"], "kind": "order", **task["meta"], "lines": len(lines), "blank_lines": len(raw) - len(lines),
                "matches": matches, "calls": calls, "unreadable": sum(c[2] is None for c in calls),
                **order_scores(task["reference"], canon), "authors_split": authors_split, **self.stamp}

    def __call__(self, task: dict) -> dict:
        return self.rubric(task) if task["kind"] == "rubric" else self.order(task)


def question_scores(rows: list[dict], records: list[dict]) -> list[dict]:
    """Per answered question: `score` as the authors' report counts it (event ordering: tau_norm; every other ability:
    the mean rubric score), the rubric judge's mean (`llm_judge_score`, for every ability), and how complete the
    judging is. A rubric item not judged or unreadable scores 0 (an unjudged item counts against the system)."""
    items: dict[str, dict[int, dict]] = defaultdict(dict)
    order: dict[str, dict] = {}
    for r in records:
        if r["kind"] == "rubric":
            items[r["question_key"]][r["item"]] = r
        elif r["kind"] == "order":
            order[r["question_key"]] = r
    out = []
    for row in rows:
        got, n = items.get(row["key"], {}), len(row["rubric"])
        judge_score = sum((got[j]["score"] or 0.0) if j in got else 0.0 for j in range(n)) / n if n else 0.0
        q = {"key": row["key"], "conversation_id": row["conversation_id"], "ability": row["ability"], "index": row["index"],
             "llm_judge_score": judge_score, "rubric_items": n, "unjudged": sum(j not in got for j in range(n)),
             "unreadable": sum(j in got and got[j]["score"] is None for j in range(n)),
             "retrieved_chars": row.get("retrieved_chars")}
        if row["ability"] == "event_ordering":
            o = order.get(row["key"])
            q.update(score=o["tau_norm"] if o else 0.0, aligned=o is not None,
                     **{k: o[k] if o else None for k in ("f1", "final_score", "tau_defined")},
                     tau_norm_authors_split=(o.get("authors_split") or {}).get("tau_norm") if o else None,
                     classifier_unreadable=o["unreadable"] if o else 0)
        else:
            q["score"] = judge_score
        q["complete"] = q["unjudged"] == 0 and q.get("aligned", True)
        out.append(q)
    return out


def run_tasks(judge, todo: list[dict], path: Path, workers: int) -> None:
    """Judge `todo` concurrently, appending each record as it finishes. If a task raises, queued tasks are cancelled,
    those already running finish and are kept, and the error is raised (the run resumes from judged.jsonl)."""
    pool = ThreadPoolExecutor(workers)
    futures = [pool.submit(judge, t) for t in todo]
    written: set = set()
    with path.open("a") as f:
        def write(fut) -> None:
            f.write(json.dumps(fut.result()) + "\n")
            f.flush()
            written.add(fut)
        try:
            for n, fut in enumerate(as_completed(futures), 1):
                write(fut)
                if n % 100 == 0:
                    print(f"{n}/{len(todo)} judged", flush=True)
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            for fut in futures:
                if fut not in written and fut.done() and not fut.cancelled() and fut.exception() is None:
                    write(fut)
            raise
    pool.shutdown(wait=True)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run_id")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--judge-question", choices=["shown", "hidden"], default="hidden",
                   help="hidden: the authors' pinned scorer exactly (default, Gus 2026-10-10, D113); shown: the question shown")
    p.add_argument("--gateway", default=GATEWAY)
    p.add_argument("--judge", default=JUDGE_MODEL)
    args = p.parse_args(argv)
    out = RESULTS / args.run_id
    rows = read_jsonl(out / "answers.jsonl")
    if not rows:
        raise SystemExit(f"{out / 'answers.jsonl'}: nothing to judge")
    path = out / "judged.jsonl"
    earlier = read_jsonl(path)
    shown = args.judge_question == "shown"
    client = OpenAI(base_url=args.gateway, api_key="gateway", timeout=900, max_retries=2,
                    default_headers={"X-Run-Id": f"{args.run_id}-judge", "X-System": "beam-judge"})
    judge = Judge(client, args.judge, shown)
    stamp = tuple(judge.stamp.values())
    mixed = {tuple(r.get(k) for k in judge.stamp) for r in earlier} - {stamp}
    if mixed:
        raise SystemExit(f"{path} was judged with {sorted(map(str, mixed))}; this run asks for {stamp}")
    done = {r["key"] for r in earlier}
    todo = [t for t in tasks(rows, shown) if t["key"] not in done]
    run_tasks(judge, todo, path, args.workers)
    scores = question_scores(rows, read_jsonl(path))
    by = defaultdict(list)
    for q in scores:
        by[q["ability"]].append(q["score"])
    print(json.dumps({a: round(sum(v) / len(v), 4) for a, v in sorted(by.items())}, indent=1))
    print(f"{args.run_id}: {len(todo)} judged, {len(done)} earlier; {sum(not q['complete'] for q in scores)} questions "
          f"incomplete, {sum(q['unreadable'] for q in scores)} unreadable items", flush=True)


if __name__ == "__main__":
    main()
