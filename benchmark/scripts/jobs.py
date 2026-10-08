#!/usr/bin/env python3
"""Detached benchmark jobs: start long runs outside the agent harness and keep a registry of them.

    scripts/jobs.py start <name> -- <shell command>    # detached, in benchmark/, logged
    scripts/jobs.py list                               # every job: running / exit code, elapsed, last log line
    scripts/jobs.py stop <name>                        # stop a job and everything it started
    scripts/jobs.py watch [--interval 60]              # print one line whenever a job's state changes; exits when none run

The registry is results/jobs/jobs.json (one entry per job: name, pid, command, log, started); each job's
output goes to results/jobs/<name>.log and its exit code to results/jobs/<name>.exit when it ends.
Jobs run in their own session, so they outlive the shell that started them.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "results" / "jobs"
REGISTRY = JOBS / "jobs.json"


def load() -> dict:
    return json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {}


def save(reg: dict) -> None:
    JOBS.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=1))
    tmp.replace(REGISTRY)


def alive(job: dict) -> bool:
    """The job's own process is still running: its pid exists and was not taken over by a later process (macOS
    reuses pids; a reused one made a job finished two days earlier read as running, 2026-10-06)."""
    try:
        os.kill(job["pid"], 0)
    except OSError:
        return False
    stat = subprocess.run(["ps", "-o", "stat=", "-p", str(job["pid"])], capture_output=True, text=True).stdout.strip()
    if not stat or stat.startswith("Z"):                # exited but not yet reaped by the process that started it (D95)
        return False
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(job["pid"])], capture_output=True, text=True,
                         env={**os.environ, "LC_ALL": "C"}).stdout.split()
    for fmt in ("%a %b %d %H:%M:%S %Y", "%a %d %b %H:%M:%S %Y"):     # C locale, or day before month
        try:
            began = datetime.strptime(" ".join(out), fmt)
        except ValueError:
            continue
        return abs((began - datetime.fromisoformat(job["started"])).total_seconds()) < 60
    return True                                                       # unreadable start time: trust the pid


def state(name: str, job: dict) -> str:
    exit_file = JOBS / f"{name}.exit"
    if exit_file.exists():
        code = exit_file.read_text().strip()
        return "done" if code == "0" else f"failed ({code})"
    return "running" if alive(job) else "gone (no exit code)"


def last_line(name: str) -> str:
    log = JOBS / f"{name}.log"
    if not log.exists():
        return ""
    lines = [l for l in log.read_text(errors="replace").splitlines() if l.strip()]
    return lines[-1][:140] if lines else ""


def start(name: str, command: str) -> None:
    reg = load()
    if name in reg and state(name, reg[name]) == "running":
        sys.exit(f"{name} is already running (pid {reg[name]['pid']})")
    JOBS.mkdir(parents=True, exist_ok=True)
    (JOBS / f"{name}.exit").unlink(missing_ok=True)
    wrapped = f"{command}; echo $? > {JOBS / (name + '.exit')}"
    with (JOBS / f"{name}.log").open("a") as log:
        proc = subprocess.Popen(["/bin/bash", "-c", wrapped], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    reg[name] = {"pid": proc.pid, "command": command, "log": str(JOBS / f"{name}.log"),
                 "started": datetime.now().isoformat(timespec="seconds")}
    save(reg)
    print(f"started {name} (pid {proc.pid})")


def stop(name: str, wait: float = 120) -> None:
    """SIGTERM the job's whole session and wait (up to `wait` s) until every process in it has exited, so a restart
    under the same name isn't refused while the old one shuts down (the gateway drains requests for a while;
    starting too early left it down for half a minute, 2026-10-05, D61)."""
    job = load()[name]
    if not alive(job):
        print(f"{name}: not running")
        return
    try:
        os.killpg(job["pid"], signal.SIGTERM)          # the job's whole session
    except OSError as e:
        print(f"{name}: {e}")
        return
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.killpg(job["pid"], 0)                   # any process left in the session (a server still shutting
        except OSError:                               # down behind its exited shell keeps its port, 2026-10-07, D92)
            print(f"stopped {name}")
            return
        time.sleep(0.5)
    print(f"{name}: still running after {wait:.0f} s")


def show() -> None:
    for name, job in load().items():
        elapsed = datetime.now() - datetime.fromisoformat(job["started"])
        print(f"{name:34} {state(name, job):22} {str(elapsed).split('.')[0]:>9}  {last_line(name)}")


def watch(interval: float) -> None:
    seen: dict[str, str] = {}
    while True:
        reg = load()
        for name, job in reg.items():
            s = state(name, job)
            if seen.get(name) not in (None, s):
                print(f"{name}: {seen[name]} -> {s}", flush=True)
            seen[name] = s
        if not any(v == "running" for v in seen.values()):
            print("no jobs running", flush=True)
            return
        time.sleep(interval)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("name")
    s.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("list")
    t = sub.add_parser("stop")
    t.add_argument("name")
    w = sub.add_parser("watch")
    w.add_argument("--interval", type=float, default=60)
    a = p.parse_args()
    if a.cmd == "start":
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        start(a.name, " ".join(cmd))
    elif a.cmd == "list":
        show()
    elif a.cmd == "stop":
        stop(a.name)
    else:
        watch(a.interval)


if __name__ == "__main__":
    main()
