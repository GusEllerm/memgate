#!/usr/bin/env python3
"""Full BEAM 100K run on Metis's gpt-oss-120b, after LongMemEval's fourth draw on Metis (Gus, 2026-10-11; D115, D122).

    python3 -u scripts/queue_beam_metis.py        # run as a detached job (started by launch_metis_draw_2026_10_11.py)

The run D115 queued, with every model call on Metis (servers `SMBENCH_MODEL=gpt-oss-120b`, runners
`--model gpt-oss-120b`; run prefix `beam100km-2026-10`) instead of Sophia, which went down on 2026-10-11. It waits until
every job of the fourth draw on Metis (`lmdm-*`) has succeeded (exit 0; a paused or failed job also ends, so ending is
not enough) and the memory guard holds no pause, so BEAM and the draw never hold memory together (D117); stops the
draw's servers; then starts BEAM's 100K tier for all eight systems in fresh stores, with D113's decisions (BEAM answer
prompt, pinned judge, malformed turns tidied, gold error corrected) and Mem0's, OpenViking's and EverOS's extraction
output limit at 32,000 tokens. Hindsight runs on `hindsight-metis` (8888).
"""

from __future__ import annotations

import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

PREFIX = "beam100km-2026-10"
ENV = "source scripts/bench_env.sh && "
LIMIT = "SMBENCH_EXTRACT_MAX_TOKENS=32000"
M = "SMBENCH_MODEL=gpt-oss-120b"
ARGS = 'SMBENCH_EXTRA_ARGS="--model gpt-oss-120b"'
DRAW = ["lmdm-hindsight", "lmdm-nodate", "lmdm-mem0", "lmdm-ov", "lmdm-ovsum", "lmdm-ev", "lmdm-falda", "lmdm-rag"]
IDLE = ["everos-lmdm-recycle", "everos-lmdm", "openviking-lmdm"] + [f"falda-m-{i}" for i in range(10)]


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def succeeded(name: str) -> bool:
    reg, f = jobs.load(), jobs.JOBS / f"{name}.exit"
    return name in reg and f.exists() and not jobs.alive(reg[name]) and f.read_text().strip() == "0"


def ready() -> bool:
    if (jobs.JOBS / "memguard-paused.json").exists() or any(jobs.JOBS.glob("pause-longmemeval*")):
        return False
    return all(succeeded(n) for n in DRAW)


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
    for name in IDLE + ["openviking-beam", "everos-beam", "everos-beam-recycle"] + [f"falda-beam-{i}" for i in range(5)]:
        if name in reg and jobs.alive(reg[name]):
            jobs.stop(name, wait=300)
    if not jobs.alive(reg["hindsight-metis"]):
        jobs.start("hindsight-metis", f"{M} exec scripts/serve_hindsight.sh")
    jobs.start("openviking-beam", f"{ENV}{LIMIT} {M} OPENVIKING_WORKSPACE=results/openviking/beam100km OPENVIKING_PORT=1935 exec scripts/serve_openviking.sh")
    jobs.start("everos-beam", f"{ENV}{LIMIT} {M} EVEROS_ROOT=results/everos/beam100km EVEROS_PORT=8425 scripts/serve_everos.sh")
    for i in range(5):
        jobs.start(f"falda-beam-{i}", f"{M} SMBENCH_FALDA_PORT_BASE=8460 SMBENCH_FALDA_ROOT_DIR=results/falda/beam100km exec scripts/serve_falda.sh {i}")
    urls = ["http://127.0.0.1:8888/health", "http://127.0.0.1:1935/health", "http://127.0.0.1:8425/health"] + \
           [f"http://127.0.0.1:{8460 + i}/healthz" for i in range(5)]
    if not all(healthy(u) for u in urls):
        say("a BEAM server did not come up; full run not started")
        return
    jobs.start("beam100km-hindsight", f"{ENV}{ARGS} scripts/run_beam.sh hindsight {PREFIX} 5")
    jobs.start("beam100km-mem0", f"{ENV}export {LIMIT} && {ARGS} SMBENCH_VENV=mem0 scripts/run_beam.sh mem0 {PREFIX} 4")
    for s in ("rag", "rag-plus", "rag-rerank"):
        jobs.start(f"beam100km-{s}", f"{ENV}{ARGS} SMBENCH_VENV=mem0 scripts/run_beam.sh {s} {PREFIX} 2")
    jobs.start("beam100km-openviking", f"{ENV}export OPENVIKING_URL=http://127.0.0.1:1935 OPENVIKING_WORKSPACE=results/openviking/beam100km && "
                                       f"{ARGS} SMBENCH_VENV=mem0 scripts/run_beam.sh openviking {PREFIX} 4")
    jobs.start("beam100km-everos", f"{ENV}export EVEROS_ROOT=$PWD/results/everos/beam100km EVEROS_URL=http://127.0.0.1:8425 && "
                                   f"{ARGS} SMBENCH_VENV=mem0 scripts/run_beam.sh everos {PREFIX} 2")
    jobs.start("everos-beam100km-recycle", "exec python3 -u scripts/recycle_everos.py --server everos-beam --runner beam100km-everos "
                                           "--root results/everos/beam100km --port 8425 --max-held-gb 5 --pause-file results/jobs/pause-beam-everos")
    servers = ",".join(f"http://127.0.0.1:{8460 + i}|results/jobs/falda-beam-{i}.log" for i in range(5))
    jobs.start("beam100km-falda", f"{ENV}export SMBENCH_FALDA_SERVERS='{servers}' SMBENCH_FALDA_BUDGET=6000 SMBENCH_FALDA_REASK=session && "
                                  f"{ARGS} SMBENCH_VENV=mem0 scripts/run_beam.sh falda {PREFIX} 5")
    say("full BEAM 100K run on Metis started for all eight systems")


def main() -> None:
    say("waiting for the fourth draw on Metis")
    while not ready():
        time.sleep(120)
    launch()


if __name__ == "__main__":
    main()
