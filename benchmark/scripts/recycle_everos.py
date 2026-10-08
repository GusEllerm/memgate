#!/usr/bin/env python3
"""Restart an EverOS server when it holds too many deleted files open, without losing work (D90).

    python3 scripts/recycle_everos.py --server everos-lme10c --runner lmc-ev --root results/everos/lme10c [--max-held-gb 8]

EverOS compacts its LanceDB tables constantly and keeps the replaced files open, so the disk space they used is not
returned until the server restarts (about 2.4 GB an hour on 2026-10-07). Every --interval seconds this reads how many
bytes of deleted files the server's processes hold (`lsof +L1`). Above --max-held-gb:
  1. stop the runner job (it resumes from its state file; unflushed messages are re-sent, and EverOS de-duplicates them);
  2. wait until no strategy run is in progress in the root (none left "running" by the restart, D62);
  3. restart the server with its recorded command, wait for /health;
  4. start the runner again with its recorded command.
Exits when the runner has finished (its .exit file exists).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

GB = 1024 ** 3


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def held(pid: int) -> int:
    out = subprocess.run(["lsof", "-a", "+L1", "-nP", "-g", str(pid), "-F", "s"], capture_output=True, text=True).stdout
    return sum(int(line[1:]) for line in out.splitlines() if line.startswith("s") and line[1:].isdigit())


def running_strategies(root: Path) -> int:
    db = root / ".index" / "sqlite" / "ome.db"
    if not db.exists():
        return 0
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute("select count(*) from run_record where status = 'running' and started_at > ?",   # not orphans (D93)
                           ((datetime.now(timezone.utc) - timedelta(minutes=90)).isoformat(),)).fetchone()[0]
    finally:
        con.close()


def pending_index(root: Path) -> int:
    db = root / ".index" / "sqlite" / "system.db"
    if not db.exists():
        return 0
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute("select count(*) from md_change_state where status not in ('done', 'failed') "
                           "or (status = 'failed' and retryable = 1)").fetchone()[0]
    finally:
        con.close()


def reap() -> None:
    """Collect exited children (the servers and runners this process started), so none lingers as a zombie."""
    import os
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server", required=True)
    p.add_argument("--runner", required=True)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--port", type=int, default=8422)
    p.add_argument("--max-held-gb", type=float, default=8)
    p.add_argument("--interval", type=float, default=600)
    args = p.parse_args()
    while not (jobs.JOBS / f"{args.runner}.exit").exists():
        reg = jobs.load()
        server = reg[args.server]
        h = held(server["pid"]) / GB if jobs.alive(server) else 0
        if h > args.max_held_gb:
            say(f"RECYCLE {args.server} holds {h:.1f} GB of deleted files: restarting")
            jobs.stop(args.runner)
            quiet = 0                                  # the server keeps extracting what was flushed: wait until it is
            for _ in range(480):                       # idle three samples in a row, or a stop orphans runs (D93)
                quiet = quiet + 1 if running_strategies(args.root) == 0 and pending_index(args.root) == 0 else 0
                if quiet >= 3:
                    break
                time.sleep(15)
            jobs.stop(args.server, wait=600)          # waits for the server itself, not only its shell (D92)
            reap()                                    # a server this process started is its child (D95)
            jobs.start(args.server, server["command"])
            healthy = False
            for _ in range(60):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{args.port}/health", timeout=5)
                    healthy = True
                    break
                except OSError:
                    time.sleep(5)
            if not healthy:
                say(f"RECYCLE FAILED: {args.server} did not come back; {args.runner} left stopped")
                return
            jobs.start(args.runner, reg[args.runner]["command"])
            say(f"RECYCLE done: {args.server} restarted, {args.runner} resumed")
        reap()
        time.sleep(args.interval)
    say(f"{args.runner} finished; recycler exits")


if __name__ == "__main__":
    main()
