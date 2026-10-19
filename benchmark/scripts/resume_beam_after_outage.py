#!/usr/bin/env python3
"""Resume BEAM and rag-plus's HaluMem re-run when Sophia's gpt-oss-120b answers again (2026-10-18; D134).

    python3 -u scripts/resume_beam_after_outage.py        # run as a detached job

Every 5 minutes one short request through the gateway; once the model answers twice in a row it starts the servers
(Hindsight, OpenViking on 1935, EverOS on 8425, FALDA 8460-8464) with their registry commands, waits for their health,
removes the pause files (pause-beam, pause-halumem), and starts the BEAM runners (with conversations 1 and 2 skipped,
D133), EverOS's recycler and the HaluMem re-run. Each runner resumes from its state; one waiting for the memory guard is
not started until the guard holds no pause; a system's own pause file (pause-beam-<system>) stays, so its runner stops at
its first session (OpenViking and Mem0 from 2026-10-19: sessions longer than Sophia's context, D138). If Minerva's check (D136) is still running when the model answers, BEAM
waits for its runners to end and then stops its servers, so the two never share the memory.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402
import launch_minerva_check_2026_10_19 as minerva  # noqa: E402

SERVERS = ["hindsight-server", "openviking-beam", "everos-beam"] + [f"falda-beam-{i}" for i in range(5)]
HEALTH = ["http://127.0.0.1:8888/health", "http://127.0.0.1:1935/health", "http://127.0.0.1:8425/health"] + \
         [f"http://127.0.0.1:{8460 + i}/healthz" for i in range(5)]
# Sophia's second maintenance (2026-10-19 14:20) interrupted EverOS's flush of beam-13 session 5 (D138)
BEFORE_RUNNERS = ["source scripts/bench_env.sh; EVEROS_ROOT=$PWD/results/everos/beam100k EVEROS_URL=http://127.0.0.1:8425 "
                  ".venvs/mem0/bin/python scripts/everos_finish_flush_2026_10_19.py"]
# (the HaluMem re-run's run step finished on 2026-10-19; its judge step is `hm-rag-plus-judge`)
RUNNERS = ["beam100k-hindsight", "beam100k-mem0", "beam100k-openviking", "beam100k-everos", "beam100k-falda"]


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


def healthy(url: str, tries: int = 120) -> bool:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except OSError:
            time.sleep(5)
    return False


def start(name: str) -> None:
    reg = jobs.load()
    if not jobs.alive(reg[name]):
        jobs.start(name, reg[name]["command"])


def check_running() -> list[str]:
    """Minerva's check jobs still running, or stopped by the memory guard (which will restart them): wait while any
    is, after waiting out any guard pause, so the check's servers are stopped only once its runners are done."""
    while (jobs.JOBS / "memguard-paused.json").exists():
        time.sleep(60)
    reg = jobs.load()   # the waiter exits once Sophia answers; minervacheck-* includes one-conversation reruns
    names = ["minerva-check-wait", *minerva.ANSWERING,      # scoring needs no server and little memory: not waited for
             *(n for n in reg if n.startswith("minervacheck-") and n != "minervacheck-score")]
    return [n for n in names if n in reg and jobs.alive(reg[n])]


def main() -> None:
    say("waiting for gpt-oss-120b")
    ok = 0
    while ok < 2:
        ok = ok + 1 if answers() else 0
        if ok < 2:
            time.sleep(300)
    while checking := check_running():
        say(f"waiting for Minerva's check: {', '.join(checking)}")
        time.sleep(300)
    for name in minerva.SERVERS:
        if name in (reg := jobs.load()) and jobs.alive(reg[name]):
            jobs.stop(name)
    say("gpt-oss-120b answers; restarting BEAM")
    for name in SERVERS:
        start(name)
    down = [u for u in HEALTH if not healthy(u)]
    if down:
        say(f"not restarting: no answer from {down}")
        return
    for f in ("pause-beam", "pause-halumem"):
        (jobs.JOBS / f).unlink(missing_ok=True)
    for step in BEFORE_RUNNERS:                      # one-off repairs, each a no-op once done
        say(f"before the runners: {step}")
        subprocess.run(["/bin/bash", "-c", step], cwd=jobs.ROOT)
    for name in RUNNERS:
        start(name)
    time.sleep(10)
    start("everos-beam100k-recycle")
    say("restarted: " + ", ".join(RUNNERS + ["everos-beam100k-recycle"]))


if __name__ == "__main__":
    main()
