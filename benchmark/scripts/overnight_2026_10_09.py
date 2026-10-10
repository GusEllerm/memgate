#!/usr/bin/env python3
"""Overnight queue, 2026-10-09 (Gus: queue more benchmarking while HaluMem finishes; D110).

    python3 -u scripts/overnight_2026_10_09.py        # run as a detached job

Starts each stage when what it depends on has finished, so it never slows the HaluMem runs still going:
  A. after hm-hindsight ends: HaluMem's plain-retrieval baselines rag-rerank and rag-plus (users 0-19, 4 shards each,
     then judged); the Hindsight server is stopped (judging needs no server).
  B. after hm-everos ends: OpenViking re-run on HaluMem with events rendered as summaries (SMBENCH_OV_RENDER=summary,
     a fresh workspace, 4 shards, judged), and second LoCoMo ingests of EverOS, OpenViking and FALDA (rep2-2026-10-10,
     each its own fresh store: EverOS on port 8424 with a recycler that pauses at a session boundary, OpenViking on
     port 1934, FALDA on 5 new servers 8450-8454), answered at k 50 cut to 6,000 characters like rep2-2026-10-05.
  C. after hm-falda-sci ends: FALDA's science profile on LongMemEval's first 60 questions (two draws, 5 shards each,
     per session, re-ask rule), comparable with the default profile's lme5ps/lme5xps runs.
Each stage logs one line here; the jobs themselves log as usual.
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

USERS = " ".join(str(i) for i in range(20))
ENV = "source scripts/bench_env.sh && "
S5 = "datasets/longmemeval/subset-5per-type-seed0.json"
S5X = "datasets/longmemeval/subset-5per-type-seed1-excluding-5per-type-seed0.json"


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


RUNS = {"hm-hindsight": "hm-2026-10-08-hindsight", "hm-everos": "hm-2026-10-08-everos", "hm-falda-sci": "hm-2026-10-09-faldasci"}


def finished(name: str) -> bool:
    """The job has ended and every shard's log ends with the judge's summary line ("<run>: N judged, M earlier"):
    a runner paused by the EverOS recycler also ends its job (exit 75 per shard), but writes no such line."""
    if not (jobs.JOBS / f"{name}.exit").exists() or jobs.alive(jobs.load()[name]):
        return False
    logs = sorted(Path("results/logs").glob(f"{RUNS[name]}-s[0-9].log"))
    return bool(logs) and all(re.match(rf"{RUNS[name]}-s\d+: \d+ judged", (log.read_text(errors="replace").strip().splitlines() or [""])[-1])
                              for log in logs)


def healthy(url: str, tries: int = 120) -> bool:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except OSError:
            time.sleep(5)
    return False


def halumem(system: str, run: str, venv: str, shards: int, env: str = "") -> str:
    one = (f"(.venvs/{venv}/bin/python -m smbench.halumem.run --system {system} --run-id {run}-s$i --users {USERS} "
           f"--shard $i --shards {shards} >> results/logs/{run}-s$i.log 2>&1 && .venvs/mem0/bin/python -m smbench.halumem.judge "
           f"{run}-s$i --accuracy-sample 0.25 --workers 2 >> results/logs/{run}-s$i.log 2>&1 || echo FAILED {run} shard $i) &")
    return f"{ENV}{env + ' && ' if env else ''}for i in {' '.join(map(str, range(shards)))}; do {one} done; wait; echo done {run}"


def stage_a() -> None:
    jobs.stop("hindsight-server", wait=120)
    jobs.start("hm-rag-rerank", halumem("rag-rerank", "hm-2026-10-10-rag-rerank", "mem0", 4))
    jobs.start("hm-rag-plus", halumem("rag-plus", "hm-2026-10-10-rag-plus", "mem0", 4))
    say("A: HaluMem rag-rerank and rag-plus started; Hindsight server stopped")


def stage_b() -> None:
    for name in ("everos-hm-recycle", "everos-hm"):
        jobs.stop(name, wait=600)
    # OpenViking HaluMem re-run with summary rendering, on the default port, in a fresh workspace
    jobs.stop("openviking-server", wait=120)
    ws = "results/openviking/halumem-summary"
    jobs.start("openviking-hmsum", f"{ENV}OPENVIKING_WORKSPACE={ws} exec scripts/serve_openviking.sh")
    if healthy("http://127.0.0.1:1933/health"):
        jobs.start("hm-ovsum", halumem("openviking", "hm-2026-10-10-ovsum", "openviking", 4,
                                       f"export OPENVIKING_WORKSPACE={ws} SMBENCH_OV_RENDER=summary"))
        say("B: HaluMem OpenViking (summary rendering) started")
    else:
        say("B: OpenViking HaluMem server did not come up; hm-ovsum not started")
    # second LoCoMo ingests, each in a fresh store
    eroot = "results/everos/rep2-2026-10-10"
    jobs.start("everos-rep2", f"{ENV}EVEROS_ROOT={eroot} EVEROS_PORT=8424 scripts/serve_everos.sh")
    jobs.start("openviking-rep2", f"{ENV}OPENVIKING_WORKSPACE=results/openviking/rep2-2026-10-10 OPENVIKING_PORT=1934 exec scripts/serve_openviking.sh")
    for i in range(5):
        jobs.start(f"falda-rep2-{i}", f"SMBENCH_FALDA_PORT_BASE=8450 SMBENCH_FALDA_ROOT_DIR=results/falda/rep2-2026-10-10 exec scripts/serve_falda.sh {i}")
    ok = healthy("http://127.0.0.1:8424/health") and healthy("http://127.0.0.1:1934/health") and \
        all(healthy(f"http://127.0.0.1:{8450 + i}/healthz") for i in range(5))
    if not ok:
        say("B: a second-ingest server did not come up; LoCoMo second ingests not started")
        return
    args = 'SMBENCH_EXTRA_ARGS="--k 50 --budget 6000"'
    jobs.start("rep2-everos", f"{ENV}export EVEROS_ROOT=$PWD/{eroot} EVEROS_URL=http://127.0.0.1:8424 && {args} SMBENCH_VENV=mem0 "
                              "scripts/run_locomo_full.sh everos rep2-2026-10-10 3")
    jobs.start("everos-rep2-recycle", f"exec python3 -u scripts/recycle_everos.py --server everos-rep2 --runner rep2-everos --root {eroot} "
                                      "--port 8424 --max-held-gb 5 --pause-file results/jobs/pause-locomo-everos")
    jobs.start("rep2-openviking", f"{ENV}export OPENVIKING_URL=http://127.0.0.1:1934 OPENVIKING_WORKSPACE=results/openviking/rep2-2026-10-10 && "
                                  f"{args} SMBENCH_VENV=mem0 scripts/run_locomo_full.sh openviking rep2-2026-10-10 3")
    servers = ",".join(f"http://127.0.0.1:{8450 + i}|results/jobs/falda-rep2-{i}.log" for i in range(5))
    jobs.start("rep2-falda", f"{ENV}export SMBENCH_FALDA_SERVERS='{servers}' SMBENCH_FALDA_BUDGET=6000 SMBENCH_FALDA_REASK=session && "
                             f"{args} SMBENCH_VENV=mem0 scripts/run_locomo_full.sh falda rep2-2026-10-10 5")
    say("B: LoCoMo second ingests of EverOS, OpenViking and FALDA started")


def stage_c() -> None:
    servers = ",".join(f"http://127.0.0.1:{8440 + i}|results/jobs/falda-sci-{i}.log" for i in range(10))
    env = (f"export SMBENCH_FALDA_PROFILE=science SMBENCH_FALDA_SERVERS='{servers}' SMBENCH_FALDA_BUDGET=6000 "
           "SMBENCH_FALDA_REASK=session")
    args = 'SMBENCH_EXTRA_ARGS="--k 50 --budget 6000" SMBENCH_VENV=mem0'
    jobs.start("lme-faldasci", f"{ENV}{env} && {args} scripts/run_lme.sh falda lme5sci-2026-10-10 {S5} 5 && "
                               f"{args} scripts/run_lme.sh falda lme5xsci-2026-10-10 {S5X} 5")
    say("C: FALDA science profile on LongMemEval's first 60 questions started")


def main() -> None:
    stages = [("hm-hindsight", stage_a, "A"), ("hm-everos", stage_b, "B"), ("hm-falda-sci", stage_c, "C")]
    done = set()
    say("queue started: " + ", ".join(f"{s} after {w}" for w, _, s in stages))
    while len(done) < len(stages):
        for waits, run, name in stages:
            if name not in done and finished(waits):
                try:
                    run()
                except SystemExit as e:                       # jobs.start exits if a job is already running
                    say(f"{name}: {e}")
                done.add(name)
        time.sleep(60)
    say("queue done")


if __name__ == "__main__":
    main()
