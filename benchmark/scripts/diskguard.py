#!/usr/bin/env python3
"""Stop the benchmark before it fills the disk: Gus's drive must never run low (2026-10-06, D71).

    python3 scripts/diskguard.py [--warn-gb 100] [--floor-gb 75] [--thin-below-gb 90] [--interval 60]

Run it as a job beside every benchmark run (`scripts/jobs.py start diskguard "exec python3 scripts/diskguard.py"`).
Every interval it reads the free space on the volume holding results/. Below --warn-gb it warns, again for every
5 GB lost. Below --floor-gb it stops every running benchmark job (runners first, then servers), says what it
stopped, and exits. Below --thin-below-gb (Gus, 2026-10-07: thin local snapshots when low) it asks Time Machine to
thin its on-machine hourly snapshots (`tmutil thinlocalsnapshots / 60000000000 4`; backups on the backup disk are
untouched), at most once every --thin-every-min minutes (default 30), and reports what came back. With
--clean-lance-tmp it also deletes LanceDB's index-build scratch directories (.tmp* holding only shuffle_* files) in the
user temp folder once they are an hour old and no EverOS process has them open: EverOS's LanceDB leaves one of up to
700 MB behind per index build, and 121 GB had piled up there by 2026-10-08 (D94). Every 10 minutes it reports free space and, per running job, the bytes of files deleted but
still held open by the job's processes (`lsof +L1`): space a server keeps until it restarts. On 2026-10-06 about
123 GB came back when the servers stopped: files EverOS held open, and Time Machine snapshots macOS thinned (D74).
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import tempfile
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

GB = 1024 ** 3


def is_server(name: str) -> bool:
    return name.startswith(("gateway", "embed-")) or name.endswith("-server") or (name.startswith("falda-") and name[6:].isdigit())


def running() -> dict[str, dict]:
    reg = jobs.load()
    return {n: j for n, j in reg.items() if n != "diskguard" and jobs.state(n, j) == "running"}


def held(pid: int) -> int:
    """Bytes of deleted files still open in the job's process group."""
    out = subprocess.run(["lsof", "-a", "+L1", "-nP", "-g", str(pid), "-F", "s"], capture_output=True, text=True).stdout
    return sum(int(line[1:]) for line in out.splitlines() if line.startswith("s") and line[1:].isdigit())


SHUFFLE = {"shuffle_data.lance", "shuffle_data.spill", "shuffle_offsets.lance", "shuffle_offsets.spill"}


def clean_lance_tmp(min_age_s: float = 3600) -> tuple[int, int]:
    """Delete stale LanceDB shuffle scratch dirs in the user temp folder; returns (dirs, bytes)."""
    tmp = tempfile.gettempdir()
    in_use = set()
    for pid in subprocess.run(["pgrep", "-f", "everos server start"], capture_output=True, text=True).stdout.split():
        out = subprocess.run(["lsof", "-nP", "-p", pid, "-F", "n"], capture_output=True, text=True).stdout
        in_use |= {os.path.dirname(l[1:]) for l in out.splitlines() if l.startswith("n") and "/.tmp" in l}
    n = size = 0
    for d in glob.glob(os.path.join(tmp, ".tmp*")):
        if not os.path.isdir(d) or os.path.islink(d) or d in in_use or time.time() - os.path.getmtime(d) < min_age_s:
            continue
        names = set(os.listdir(d))
        if not names or not names <= SHUFFLE:
            continue
        size += sum(os.path.getsize(os.path.join(d, x)) for x in names)
        shutil.rmtree(d, ignore_errors=True)
        n += 1
    return n, size


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--warn-gb", type=float, default=100)
    p.add_argument("--floor-gb", type=float, default=75)
    p.add_argument("--thin-below-gb", type=float, default=0, help="thin Time Machine local snapshots below this (0: never)")
    p.add_argument("--thin-every-min", type=float, default=30, help="at most one thinning per this many minutes")
    p.add_argument("--clean-lance-tmp", action="store_true", help="delete stale LanceDB shuffle scratch dirs every 10 minutes")
    p.add_argument("--lance-min-age-min", type=float, default=60, help="a scratch dir untouched this long is stale (in-use dirs are kept)")
    p.add_argument("--interval", type=float, default=60)
    args = p.parse_args()
    warned_at, last_report, last_thin = None, 0.0, -1e9
    while True:
        free = shutil.disk_usage(jobs.ROOT).free / GB
        if free < args.floor_gb:
            say(f"DISKGUARD free {free:.1f} GB < floor {args.floor_gb:.0f} GB: stopping every benchmark job")
            live = running()
            for name in sorted(live, key=is_server):                  # runners first, then servers
                jobs.stop(name)
            say(f"DISKGUARD stopped {', '.join(sorted(live)) or 'nothing'}; free now {shutil.disk_usage(jobs.ROOT).free / GB:.1f} GB")
            return
        if free < args.thin_below_gb and time.monotonic() - last_thin >= 60 * args.thin_every_min:
            out = subprocess.run(["tmutil", "thinlocalsnapshots", "/", "60000000000", "4"], capture_output=True, text=True)
            last_thin = time.monotonic()
            after = shutil.disk_usage(jobs.ROOT).free / GB
            say(f"DISKGUARD thinned local snapshots: free {free:.1f} -> {after:.1f} GB ({(out.stdout + out.stderr).strip().splitlines()[-1:] or ['ok']})")
            free = after
        if free < args.warn_gb and (warned_at is None or free < warned_at - 5):
            say(f"DISKGUARD WARNING free {free:.1f} GB (stops everything below {args.floor_gb:.0f} GB)")
            warned_at = free
        if time.monotonic() - last_report >= 600:
            if args.clean_lance_tmp:
                n, size = clean_lance_tmp(60 * args.lance_min_age_min)
                if n:
                    say(f"DISKGUARD removed {n} stale LanceDB scratch dirs ({size / GB:.1f} GB)")
            holders = {n: held(j["pid"]) for n, j in running().items()}
            top = ", ".join(f"{n} {b / GB:.1f}" for n, b in sorted(holders.items(), key=lambda kv: -kv[1]) if b >= 0.1 * GB)
            say(f"free {free:.1f} GB; deleted-but-open GB: {top or 'none over 0.1'}")
            last_report = time.monotonic()
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
