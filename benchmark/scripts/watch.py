#!/usr/bin/env python3
"""Watch the benchmark's detached jobs and exit, printing why, on the first event worth acting on (D129).

    python3 -u scripts/watch.py [JOB ...] [--until HH:MM] [--ignore-model MODEL ...] [--skip-logs GLOB ...]

Events: a watched job stops (by default every job running at the start; a job the EverOS recycler restarts counts only
after about 6 minutes down); an error line in a job log or in a run log written since the start (a traceback, a disk
warning, a failed recycle, a FALDA stall, a memory-guard pause that stopped jobs); 5 or more failed gateway calls in two
minutes; and, with --until, the time given (a timed wake-up: a session's scheduled callbacks do not fire while a
background task like this one runs). The watcher used to live in a session scratchpad, which macOS cleared.
--ignore-model leaves a model's failed calls out of the gateway count (a known outage, e.g. the judge's, D136);
--skip-logs leaves out logs whose name matches (runs another job already restarts when they stop); --max-403 N wakes
only on more than N firewall blocks in two minutes (FALDA's known pairs for the dropped BEAM stores, D137).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

ROOT = jobs.ROOT
FLAPPY = re.compile(r"everos|^lmd-ev$|^lmc-ev$")          # restarted by the recycler
PATTERN = re.compile(r"MEMGUARD strain|DISKGUARD WARN|DISKGUARD free .* floor|RECYCLE FAILED|Traceback|RuntimeError|still busy|"
                     r"stalled(?! after 2 dead jobs)")
QUIET = re.compile(r"MEMGUARD strain .*runners \[\]$")    # a pause that stopped nothing


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("jobs", nargs="*")
    p.add_argument("--until", help="HH:MM: also exit then")
    p.add_argument("--ignore-model", nargs="*", default=[], help="leave these models' failed calls out of the gateway count")
    p.add_argument("--skip-logs", nargs="*", default=[], help="leave out logs whose file name matches one of these globs")
    p.add_argument("--max-403", type=int, default=0, help="wake only on more than this many 403s in two minutes")
    args = p.parse_args()
    until = None
    if args.until:
        hh, mm = map(int, args.until.split(":"))
        t = datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0)
        until = (t if t > datetime.now() else t + timedelta(days=1)).timestamp()
    reg = jobs.load()
    watch = [w for w in (args.jobs or reg) if w in reg and jobs.alive(reg[w])]
    print(f"watching {len(watch)} jobs", file=sys.stderr, flush=True)
    start = time.time()
    logs = lambda: [p for p in list((ROOT / "results/jobs").glob("*.log")) + list((ROOT / "results/logs").glob("*.log"))   # noqa: E731
                    if not any(p.match(g) for g in args.skip_logs)]
    offsets = {p: p.stat().st_size for p in logs()}          # every log's size at the start: only new lines count
    down: dict[str, float] = {}
    while True:
        if until and time.time() >= until:
            print(f"TIMER: scheduled wake-up at {time.strftime('%H:%M')}; nothing else happened")
            return
        reg = jobs.load()
        for name in watch:
            if not jobs.alive(reg[name]):
                if FLAPPY.search(name):
                    down.setdefault(name, time.time())
                    if time.time() - down[name] < 360:
                        continue
                ex = jobs.JOBS / f"{name}.exit"
                print(f"JOB {name}: exit {ex.read_text().strip() if ex.exists() else 'none'} | {jobs.last_line(name)[:150]}")
                return
            down.pop(name, None)
        for path in logs():
            size, seen = path.stat().st_size, offsets.get(path, 0)
            if size > seen:
                with path.open("rb") as f:
                    f.seek(seen)
                    for line in f.read(size - seen).decode(errors="replace").splitlines():
                        if PATTERN.search(line) and not QUIET.search(line.strip()):
                            print(f"LOG {path.name}: {line.strip()[:220]}")
                            return
            offsets[path] = size
        try:
            with (ROOT / "results/gateway/requests.jsonl").open("rb") as f:
                f.seek(max(0, f.seek(0, 2) - 400_000))
                f.readline()
                recent = [r for r in (json.loads(line) for line in f if line.strip()) if r.get("model") not in args.ignore_model]
            bad = sum(r.get("status") != 200 and r["ts"] > time.time() - 120 for r in recent)
            blocked = sum(r.get("status") == 403 and r["ts"] > max(start, time.time() - 120) for r in recent)
            if blocked > args.max_403:                # Argonne's firewall: by default even one block is worth a look (D133)
                print(f"GATEWAY: {blocked} call(s) blocked (403) in the last 2 minutes")
                return
            if bad >= 5:
                print(f"GATEWAY: {bad} calls failed in the last 2 minutes")
                return
        except (OSError, ValueError):
            pass
        time.sleep(60)


if __name__ == "__main__":
    main()
