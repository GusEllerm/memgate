#!/usr/bin/env python3
"""Restart the benchmark when ALCF's gpt-oss-120b answers again (Gus, 2026-10-11: restart after the endpoint outage; D118, D119).

    python3 -u scripts/resume_after_outage_2026_10_11.py        # run as a detached job

Every 5 minutes it sends one short request through the gateway. Once the model answers twice in a row (5 minutes
apart), it restarts, in this order: the embedding, OpenViking, EverOS and FALDA servers (stopped while waiting, to spare memory) and the Hindsight server; the jobs of
LongMemEval's fourth draw whose sources nothing waits on (each now skips the questions redone in fresh stores, then
redoes them); EverOS's recycler; the passes that wait for a source's exit file (Hindsight's no-date pass, OpenViking's
summary rendering), after their sources, so they wait for the restarted ones; rag-rerank's LoCoMo views. Servers that
are still running (FALDA, OpenViking, EverOS, embeddings, gateway) are checked for health first. Each step is one line.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

SOURCES = ["lmd-hindsight", "lmd-mem0", "lmd-ov", "lmd-ev", "lmd-falda", "lmd-rag"]
WAITERS = ["lmd-nodate", "lmd-ovsum"]
SERVERS = ["embed-8412", "embed-8413", "openviking-server", "everos-lme20d"] + [f"falda-{i}" for i in range(10)]
HEALTH = ["http://127.0.0.1:1933/health", "http://127.0.0.1:8422/health"] + [f"http://127.0.0.1:{8430 + i}/healthz" for i in range(10)]


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def answers() -> bool:
    body = json.dumps({"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 20}).encode()
    req = urllib.request.Request("http://127.0.0.1:8411/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json", "X-Run-Id": "outage-probe"})
    try:
        return urllib.request.urlopen(req, timeout=180).status == 200
    except (urllib.error.URLError, OSError) as e:
        say(f"model not answering: {str(e)[:100]}")
        return False


def healthy(url: str, tries: int = 60) -> bool:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except OSError:
            time.sleep(5)
    return False


def start(name: str) -> None:
    reg = jobs.load()
    if jobs.alive(reg[name]):
        say(f"{name} already running")
        return
    jobs.start(name, reg[name]["command"])


def memory_ok(swap_gb: float) -> bool:
    import re
    import subprocess
    swap = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
    used = float(re.search(r"used = ([\d.]+)M", swap).group(1)) / 1024
    free = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
    pct = float(re.search(r"free percentage: (\d+)%", free).group(1))
    return used < swap_gb and pct > 35


def main() -> None:
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--wait-swap-gb", type=float, help="also wait until swap in use is under this (a full pause for memory, D127)")
    args = p.parse_args()
    if args.wait_swap_gb:
        say(f"waiting for swap under {args.wait_swap_gb} GB and memory over 35% free")
        ok = 0
        while ok < 10:                                # ten calm minutes in a row, as the memory guard
            ok = ok + 1 if memory_ok(args.wait_swap_gb) else 0
            time.sleep(60)
        for f in ["memguard-paused.json", "pause-longmemeval", "pause-beam"]:
            (jobs.JOBS / f).unlink(missing_ok=True)
        reg = jobs.load()
        if not jobs.alive(reg["memguard"]):
            jobs.start("memguard", reg["memguard"]["command"])
        say("memory calm; pause files removed, memory guard started")
    say("waiting for gpt-oss-120b")
    ok = 0
    while ok < 2:
        ok = ok + 1 if answers() else 0
        if ok < 2:
            time.sleep(300)
    say("gpt-oss-120b answers; restarting")
    while (jobs.JOBS / "memguard-paused.json").exists() or any(jobs.JOBS.glob("pause-longmemeval*")):
        time.sleep(60)                                # a memory-guard pause would stop the runners as they start (D117)
    for name in SERVERS:                          # stopped while waiting to spare memory (D126)
        start(name)
    start("hindsight-server")
    down = [u for u in ["http://127.0.0.1:8888/health"] + HEALTH if not healthy(u)]
    if down:
        say(f"not restarting: no answer from {down}")
        return
    for name in SOURCES:
        start(name)
    time.sleep(10)
    start("everos-lme20d-recycle")
    for name in WAITERS:
        start(name)
    start("locomo-rerank-views")
    say("restarted: " + ", ".join(SOURCES + ["everos-lme20d-recycle"] + WAITERS + ["locomo-rerank-views"]))


if __name__ == "__main__":
    main()
