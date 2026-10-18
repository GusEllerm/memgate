#!/usr/bin/env python3
"""Full BEAM 100K run, queued after HaluMem and the overnight stages (Gus, 2026-10-10; D115).

    python3 -u scripts/queue_beam_full.py        # run as a detached job

Waits until HaluMem's judging (EverOS, FALDA, rag-rerank, rag-plus) and every overnight stage (OpenViking summaries
on HaluMem, the LoCoMo second ingests, FALDA science on LongMemEval) have finished, and LongMemEval's fourth draw too
(so the two never run together: the Mac ran out of memory on 2026-10-11, D117), stops that draw's servers, then starts BEAM's 100K tier for all
eight systems (run prefix beam100k-2026-10), each in fresh stores, with the decisions of D113 (BEAM answer prompt,
pinned judge, malformed turns tidied, gold error corrected) and Mem0's, OpenViking's and EverOS's extraction output
limit raised to 32,000 tokens (SMBENCH_EXTRACT_MAX_TOKENS; Hindsight uses its own 64,000, FALDA its own). It also
starts rag-plus's HaluMem re-run (`hm-2026-10-12-rag-plus`, D123).
"""

from __future__ import annotations

import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

PREFIX = "beam100k-2026-10"
ENV = "source scripts/bench_env.sh && "
LIMIT = "SMBENCH_EXTRACT_MAX_TOKENS=32000"
HALUMEM = {"hm-everos": "hm-2026-10-08-everos", "hm-falda": "hm-2026-10-08-falda", "hm-rag-rerank": "hm-2026-10-10-rag-rerank",
           "hm-rag-plus": "hm-2026-10-10-rag-plus", "hm-ovsum": "hm-2026-10-10-ovsum"}
# the overnight queue itself runs under exec and leaves no exit file: wait for the jobs it started instead
OTHERS = ["rep2-everos", "rep2-openviking", "rep2-falda", "lme-faldasci"]
# LongMemEval's fourth draw (D116) runs its own servers: BEAM waits for it so the two never hold memory together (D117),
# and its servers are stopped before BEAM's start
LME_DRAW = ["lmd-hindsight", "lmd-nodate", "lmd-mem0", "lmd-ov", "lmd-ovsum", "lmd-ev", "lmd-falda", "lmd-rag"]
IDLE = ["everos-lme20d-recycle", "everos-lme20d", "openviking-server"] + [f"falda-{i}" for i in range(10)]


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def ended(name: str) -> bool:
    reg = jobs.load()
    return name in reg and (jobs.JOBS / f"{name}.exit").exists() and not jobs.alive(reg[name])


def succeeded(name: str) -> bool:
    """Ended with exit code 0: a job that failed (the model endpoint down, D118) or was paused also ends."""
    f = jobs.JOBS / f"{name}.exit"
    return ended(name) and f.read_text().strip() == "0"


def judged(name: str, run: str) -> bool:
    """Ended, and every shard's log ends with the judge's summary line (a paused runner writes none)."""
    if not ended(name):
        return False
    logs = sorted(Path("results/logs").glob(f"{run}-s[0-9].log"))
    return bool(logs) and all(re.match(rf"{run}-s\d+: \d+ judged", (l.read_text(errors="replace").strip().splitlines() or [""])[-1])
                              for l in logs)


def ready() -> bool:
    """A memory-guard pause (scripts/memguard.py) also ends jobs and leaves exit files: wait while one is held."""
    if (jobs.JOBS / "memguard-paused.json").exists() or any(jobs.JOBS.glob("pause-longmemeval*")):
        return False
    return all(judged(n, r) for n, r in HALUMEM.items()) and all(succeeded(n) for n in OTHERS + LME_DRAW)


def healthy(url: str, tries: int = 120) -> bool:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except OSError:
            time.sleep(5)
    return False


def launch() -> None:
    reg = jobs.load()
    for name in IDLE:
        if name in reg and jobs.alive(reg[name]):
            jobs.stop(name, wait=300)
    for name in ["openviking-beam", "everos-beam", "everos-beam-recycle"] + [f"falda-beam-{i}" for i in range(5)]:
        if name in reg and jobs.alive(reg[name]):
            jobs.stop(name, wait=300)
    if not jobs.alive(reg["hindsight-server"]):
        jobs.start("hindsight-server", reg["hindsight-server"]["command"])
    jobs.start("openviking-beam", f"{ENV}{LIMIT} OPENVIKING_WORKSPACE=results/openviking/beam100k OPENVIKING_PORT=1935 exec scripts/serve_openviking.sh")
    jobs.start("everos-beam", f"{ENV}{LIMIT} EVEROS_ROOT=results/everos/beam100k EVEROS_PORT=8425 scripts/serve_everos.sh")
    for i in range(5):
        jobs.start(f"falda-beam-{i}", f"SMBENCH_FALDA_PORT_BASE=8460 SMBENCH_FALDA_ROOT_DIR=results/falda/beam100k exec scripts/serve_falda.sh {i}")
    urls = ["http://127.0.0.1:8888/health", "http://127.0.0.1:1935/health", "http://127.0.0.1:8425/health"] + \
           [f"http://127.0.0.1:{8460 + i}/healthz" for i in range(5)]
    if not all(healthy(u) for u in urls):
        say("a BEAM server did not come up; full run not started")
        return
    jobs.start("beam100k-hindsight", f"{ENV}scripts/run_beam.sh hindsight {PREFIX} 5")
    # two shards, not four: a Mem0 runner holds its whole store in memory (about 7 GB each on LongMemEval, D127)
    jobs.start("beam100k-mem0", f"{ENV}export {LIMIT} && SMBENCH_VENV=mem0 scripts/run_beam.sh mem0 {PREFIX} 2")
    for s in ("rag", "rag-plus", "rag-rerank"):
        jobs.start(f"beam100k-{s}", f"{ENV}SMBENCH_VENV=mem0 scripts/run_beam.sh {s} {PREFIX} 2")
    jobs.start("beam100k-openviking", f"{ENV}export OPENVIKING_URL=http://127.0.0.1:1935 OPENVIKING_WORKSPACE=results/openviking/beam100k && "
                                      f"SMBENCH_VENV=mem0 scripts/run_beam.sh openviking {PREFIX} 4")
    jobs.start("beam100k-everos", f"{ENV}export EVEROS_ROOT=$PWD/results/everos/beam100k EVEROS_URL=http://127.0.0.1:8425 && "
                                  f"SMBENCH_VENV=mem0 scripts/run_beam.sh everos {PREFIX} 2")
    jobs.start("everos-beam100k-recycle", "exec python3 -u scripts/recycle_everos.py --server everos-beam --runner beam100k-everos "
                                          "--root results/everos/beam100k --port 8425 --max-held-gb 5 --pause-file results/jobs/pause-beam-everos")
    servers = ",".join(f"http://127.0.0.1:{8460 + i}|results/jobs/falda-beam-{i}.log" for i in range(5))
    jobs.start("beam100k-falda", f"{ENV}export SMBENCH_FALDA_SERVERS='{servers}' SMBENCH_FALDA_BUDGET=6000 SMBENCH_FALDA_REASK=session && "
                                 f"SMBENCH_VENV=mem0 scripts/run_beam.sh falda {PREFIX} 5")
    say("full BEAM 100K run started for all eight systems")
    # rag-plus's HaluMem re-run (D123: its stale turn index left 1,293 questions without context), fresh run id
    run = "hm-2026-10-12-rag-plus"
    users = " ".join(str(i) for i in range(20))
    one = (f"(.venvs/mem0/bin/python -m smbench.halumem.run --system rag-plus --run-id {run}-s$i --users {users} --shard $i "
           f"--shards 4 >> results/logs/{run}-s$i.log 2>&1 && .venvs/mem0/bin/python -m smbench.halumem.judge {run}-s$i "
           f"--accuracy-sample 0.25 --workers 2 >> results/logs/{run}-s$i.log 2>&1 || echo FAILED {run} shard $i) &")
    jobs.start("hm-rag-plus-rerun", f"{ENV}for i in 0 1 2 3; do {one} done; wait; echo done {run}")
    say("rag-plus's HaluMem re-run started")


def main() -> None:
    say("waiting for HaluMem judging and the overnight stages")
    while not ready():
        time.sleep(120)
    launch()


if __name__ == "__main__":
    main()
