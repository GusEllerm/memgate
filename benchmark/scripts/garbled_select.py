#!/usr/bin/env python3
"""Find the answer rows whose model calls overlapped a window of garbled upstream output (D70, D73, D76).

    python3 scripts/garbled_select.py --from 2026-10-06T18:37:30Z --to 2026-10-06T18:46:00Z \\
        --rebudget eqbudget2500-2026-10-06 --lme lme5x-2026-10-06-everos-s1 ... [--since ...] [--order sel.json] [--margin 20]

A call runs from its arrival (`ts` in results/gateway/requests.jsonl) plus its queue wait, for its upstream time.
LongMemEval: a run's k-th answer call belongs to the row covering it in answers.jsonl, rows taking `answer_attempts`
calls each. LoCoMo re-cut (`--rebudget RUN`): the k-th answer call since `--since` belongs to the k-th re-answered
row, in the source run's file order across conversations (every row is re-answered), or, for a redo, in the order of the rows a previous
selection removed (`--order`, redone in their source file's order); `--margin` rows are added on both sides because
six workers answer out of step. Prints the calls found and writes the selection (`--out`) in drop_rows.py's format.
Run it before any row is removed or re-asked: the mapping reads the answer files as they were when the calls were made.
Checked 2026-10-07: it reproduces both re-cut selections (every call in either window lies inside the rows redone).
"""

from __future__ import annotations

import argparse
import glob
import json
from datetime import datetime
from pathlib import Path

GATEWAY_LOG = Path("results/gateway/requests.jsonl")


def utc(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def calls(run_id: str, model: str, since: float) -> list[tuple[float, float]]:
    out = []
    with GATEWAY_LOG.open() as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("run_id") == run_id and model in r.get("model", "") and r["ts"] >= since:
                start = r["ts"] + (r.get("queue_wait_s") or 0)
                out.append((start, start + (r.get("upstream_s") or 0)))
    return sorted(out)


def overlapping(cs: list[tuple[float, float]], w0: float, w1: float) -> list[int]:
    return [i for i, (a, b) in enumerate(cs) if a < w1 and b > w0]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--from", dest="w0", required=True)
    p.add_argument("--to", dest="w1", required=True)
    p.add_argument("--since", default="2026-10-06T10:00:00Z", help="count calls from here (a run's start or restart)")
    p.add_argument("--lme", nargs="*", default=[], help="LongMemEval run ids")
    p.add_argument("--rebudget", help="LoCoMo re-cut run prefix, e.g. eqbudget2500-2026-10-06")
    p.add_argument("--system", default="falda")
    p.add_argument("--order", type=Path, help="previous selection whose removed rows this redo answered, in order")
    p.add_argument("--source", default="falda-2026-10-06", help="source prefix of the re-cut, for --order")
    p.add_argument("--margin", type=int, default=20)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    w0, w1, since = utc(args.w0), utc(args.w1), utc(args.since)
    sel = {"window_utc": [args.w0, args.w1], "lme": {}, "rebudget": {}}
    for run in args.lme:
        idx = overlapping(calls(run, "gpt-oss", since), w0, w1)
        judged = overlapping(calls(run, "nemotron", since), w0, w1)
        rows = [json.loads(line) for line in (Path("results/longmemeval") / run / "answers.jsonl").read_text().splitlines()]
        cum, hit = 0, []
        for r in rows:
            a = int(r.get("answer_attempts") or 1)
            if any(cum <= i < cum + a for i in idx):
                hit.append(r["question_id"])
            cum += a
        print(f"{run}: answer calls {idx}, judge calls {len(judged)} -> {hit}")
        if hit:
            sel["lme"][run] = hit
    if args.rebudget:
        cs = calls(args.rebudget, "gpt-oss", since)
        idx = overlapping(cs, w0, w1)
        judged = overlapping(calls(args.rebudget, "nemotron", since), w0, w1)
        if args.order:
            prev = json.loads(args.order.read_text())["rebudget"]
            order = []
            for d in sorted(prev):
                src = Path("results/locomo") / d.replace(args.rebudget, args.source, 1) / "answers.jsonl"
                removed = set(prev[d])
                order += [(d, json.loads(line)["index"]) for line in src.read_text().splitlines() if json.loads(line)["index"] in removed]
        else:                                   # a first pass answers its source rows in the source file's order
            order = [(Path(d).name.replace(args.source, args.rebudget, 1), json.loads(line)["index"])
                     for d in sorted(glob.glob(f"results/locomo/{args.source}-{args.system}-conv-*"))
                     for line in (Path(d) / "answers.jsonl").read_text().splitlines()]
        lo, hi = (max(0, idx[0] - args.margin), idx[-1] + args.margin) if idx else (0, -1)
        for d, i in order[lo:hi + 1]:
            sel["rebudget"].setdefault(d, []).append(i)
        print(f"{args.rebudget}: {len(cs)} answer calls, {len(idx)} in the window ({idx[0] if idx else '-'}..{idx[-1] if idx else '-'}), "
              f"{len(judged)} judge calls; rows {lo}..{hi} -> {sum(map(len, sel['rebudget'].values()))}")
    if args.out:
        args.out.write_text(json.dumps(sel, indent=1))


if __name__ == "__main__":
    main()
