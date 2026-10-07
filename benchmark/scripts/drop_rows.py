#!/usr/bin/env python3
"""Remove answer rows made while the model endpoint returned garbled output, so their runs redo them (D70).

    python3 scripts/drop_rows.py results/garbled-2026-10-07.json [--only rebudget|lme]

The selection file maps LoCoMo run directories to question indices ("rebudget") and LongMemEval run ids to question
ids ("lme"). Each removed row is appended to <selection>-removed.jsonl with the file it came from. Run it only
when no process is writing those files; a LoCoMo re-cut then redoes the missing rows when run again, and a
LongMemEval shard re-asks missing questions when restarted.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


def drop(path: Path, gone, backup) -> int:
    lines = [line for line in path.read_text().splitlines() if line.strip()]
    keep = [line for line in lines if not gone(json.loads(line))]
    for line in lines:
        if gone(json.loads(line)):
            backup.write(json.dumps({"from": str(path), "row": json.loads(line)}) + "\n")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(line + "\n" for line in keep))
    os.replace(tmp, path)
    return len(lines) - len(keep)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("selection", type=Path)
    p.add_argument("--only", choices=["rebudget", "lme"])
    args = p.parse_args()
    sel = json.loads(args.selection.read_text())
    with args.selection.with_name(args.selection.stem + "-removed.jsonl").open("a") as backup:
        if args.only in (None, "rebudget"):
            for run, indices in sel.get("rebudget", {}).items():
                n = drop(Path("results/locomo") / run / "answers.jsonl", lambda r, s=set(indices): r["index"] in s, backup)
                print(f"{run}: removed {n} of {len(indices)} listed", flush=True)
        if args.only in (None, "lme"):
            for run, qids in sel.get("lme", {}).items():
                n = drop(Path("results/longmemeval") / run / "answers.jsonl", lambda r, s=set(qids): r["question_id"] in s, backup)
                print(f"{run}: removed {n} of {len(qids)} listed", flush=True)


if __name__ == "__main__":
    main()
