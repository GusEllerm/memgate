#!/usr/bin/env python3
"""LongMemEval's fourth draw afresh on Metis, then the full BEAM run on Metis (Gus, 2026-10-11; D122).

    python3 -u scripts/launch_metis_draw_2026_10_11.py           # once; it starts jobs and exits

Refuses unless the end-to-end check met its criterion (results/extraction-check-2026-10-11.json,
"interchangeable_at_3": true; D121). Then: stops the idle servers configured for Sophia's model (OpenViking 1933,
EverOS 8422, FALDA 8430-8439) and the check's own OpenViking, EverOS and FALDA servers; keeps `hindsight-metis` (the
Hindsight server, Metis's model, port 8888); starts OpenViking (1937), EverOS (8427, with its recycler) and ten FALDA
servers (8480-8489) with `SMBENCH_MODEL=gpt-oss-120b`, each in a fresh store; and starts every system's runs of the
fourth draw (`lme20dm-2026-10-11`, the same subset, shards and passes as `lme20d-2026-10-11`: Hindsight 5 then its
no-date pass, Mem0 3, OpenViking 2 then its summary rendering, EverOS 2, FALDA 5 per session with the re-ask rule,
rag, rag-plus and rag-rerank), every runner with `--model gpt-oss-120b`. The Sophia BEAM queue is replaced by
`scripts/queue_beam_metis.py`, which starts BEAM on Metis once these runs have succeeded. `outage-resume` is not
restarted: the benchmark stays on Metis even if Sophia returns.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

PREFIX = "lme20dm-2026-10-11"
SUB = "datasets/longmemeval/subset-20per-type-seed3-excluding-5per-type-seed0+5per-type-seed1+10per-type-seed2.json"
ENV = "source scripts/bench_env.sh && "
M = "SMBENCH_MODEL=gpt-oss-120b"
ARGS = "--k 50 --budget 6000 --model gpt-oss-120b"
OV = "export OPENVIKING_URL=http://127.0.0.1:1937 OPENVIKING_WORKSPACE=results/openviking/lme20dm-2026-10-11"
EV = "export EVEROS_ROOT=$PWD/results/everos/lme20dm EVEROS_URL=http://127.0.0.1:8427"
FALDA = ",".join(f"http://127.0.0.1:{8480 + i}|results/jobs/falda-m-{i}.log" for i in range(10))
STOP = (["openviking-server", "everos-lme20d", "everos-lme20d-recycle", "openviking-metis", "everos-metis", "falda-metis-0", "falda-metis-1",
         "beam-queue", "outage-resume"] + [f"falda-{i}" for i in range(10)])


def healthy(url: str, tries: int = 120) -> bool:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except OSError:
            time.sleep(5)
    return False


def main() -> None:
    check = Path("results/extraction-check-2026-10-11.json")
    if not check.exists() or not json.loads(check.read_text()).get("interchangeable_at_3"):
        sys.exit("the end-to-end check has not met its criterion (D121): nothing switched")
    reg = jobs.load()
    for name in STOP:
        if name in reg and jobs.alive(reg[name]):
            jobs.stop(name, wait=300)
    if not jobs.alive(reg["hindsight-metis"]):
        jobs.start("hindsight-metis", f"{M} exec scripts/serve_hindsight.sh")
    jobs.start("openviking-lmdm", f"{ENV}{M} OPENVIKING_WORKSPACE=results/openviking/lme20dm-2026-10-11 OPENVIKING_PORT=1937 exec scripts/serve_openviking.sh")
    jobs.start("everos-lmdm", f"{ENV}{M} EVEROS_ROOT=results/everos/lme20dm EVEROS_PORT=8427 scripts/serve_everos.sh")
    for i in range(10):
        jobs.start(f"falda-m-{i}", f"{M} SMBENCH_FALDA_PORT_BASE=8480 SMBENCH_FALDA_ROOT_DIR=results/falda/lme20dm-2026-10-11 exec scripts/serve_falda.sh {i}")
    urls = ["http://127.0.0.1:8888/health", "http://127.0.0.1:1937/health", "http://127.0.0.1:8427/health"] + \
           [f"http://127.0.0.1:{8480 + i}/healthz" for i in range(10)]
    down = [u for u in urls if not healthy(u)]
    if down:
        sys.exit(f"no answer from {down}: runs not started")
    lme = f"scripts/run_lme.sh {{system}} {PREFIX} {SUB} {{n}}"
    jobs.start("lmdm-hindsight", f'{ENV}SMBENCH_EXTRA_ARGS="{ARGS}" ' + lme.format(system="hindsight", n=5))
    jobs.start("lmdm-mem0", f'{ENV}SMBENCH_EXTRA_ARGS="{ARGS}" ' + lme.format(system="mem0", n=3))
    jobs.start("lmdm-ov", f'{ENV}{OV} && SMBENCH_EXTRA_ARGS="{ARGS}" SMBENCH_VENV=mem0 ' + lme.format(system="openviking", n=2))
    jobs.start("lmdm-ev", f'{ENV}{EV} && SMBENCH_EXTRA_ARGS="{ARGS}" SMBENCH_VENV=mem0 ' + lme.format(system="everos", n=2))
    jobs.start("lmdm-falda", f"{ENV}export SMBENCH_FALDA_SERVERS='{FALDA}' SMBENCH_FALDA_BUDGET=6000 SMBENCH_FALDA_REASK=session && "
                             f'SMBENCH_EXTRA_ARGS="{ARGS}" SMBENCH_VENV=mem0 ' + lme.format(system="falda", n=5))
    jobs.start("lmdm-rag", f'{ENV}SMBENCH_EXTRA_ARGS="{ARGS}" SMBENCH_VENV=mem0 ' + lme.format(system="rag", n=1) +
                           f' && SMBENCH_EXTRA_ARGS="{ARGS}" SMBENCH_VENV=mem0 ' + lme.format(system="rag-plus", n=1) +
                           f' && SMBENCH_EXTRA_ARGS="{ARGS} --store-from {PREFIX}-rag-plus-s0" SMBENCH_VENV=mem0 ' + lme.format(system="rag-rerank", n=1))
    time.sleep(10)
    jobs.start("everos-lmdm-recycle", "exec python3 -u scripts/recycle_everos.py --server everos-lmdm --runner lmdm-ev --root results/everos/lme20dm "
                                      "--port 8427 --max-held-gb 5 --pause-file results/jobs/pause-longmemeval-everos")
    jobs.start("lmdm-nodate", f"while [ ! -f results/jobs/lmdm-hindsight.exit ]; do sleep 60; done; {ENV}SMBENCH_STORE_FROM={PREFIX} "
                              f'SMBENCH_EXTRA_ARGS="{ARGS} --no-as-of" scripts/run_lme.sh hindsight lme20dmnodate-2026-10-11 {SUB} 5')
    jobs.start("lmdm-ovsum", f"while [ ! -f results/jobs/lmdm-ov.exit ]; do sleep 60; done; {ENV}{OV} SMBENCH_OV_RENDER=summary && "
                             f'SMBENCH_STORE_FROM={PREFIX} SMBENCH_EXTRA_ARGS="{ARGS}" SMBENCH_VENV=mem0 scripts/run_lme.sh openviking lme20dmsum-2026-10-11 {SUB} 2')
    jobs.start("beam-queue-metis", "python3 -u scripts/queue_beam_metis.py")
    print("fourth draw on Metis started; BEAM on Metis queued after it", flush=True)


if __name__ == "__main__":
    main()
