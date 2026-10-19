#!/usr/bin/env python3
"""Run D120's and D121's checks for Minerva's gpt-oss-120b (2026-10-19; D136).

    python3 scripts/launch_minerva_check_2026_10_19.py          # registers and starts the jobs, then exits
    python3 -u scripts/launch_minerva_check_2026_10_19.py --wait  # as a detached job: first waits for Minerva (below)
    python3 scripts/launch_minerva_check_2026_10_19.py --stop   # stops the check's servers (after its runners end)
    python3 scripts/launch_minerva_check_2026_10_19.py --rerun SYSTEM CONV   # one conversation again, judge deferred
    python3 -u scripts/launch_minerva_check_2026_10_19.py --rerun-stopped   # as a job: does that for each one stopped
    python3 -u scripts/launch_minerva_check_2026_10_19.py --score   # as a job: judges and summarises once the judge is back

Sophia is under maintenance (every model stopped). Gus: if Sophia is down, move to another machine serving
gpt-oss-120b; per D122 the benchmark moves only if the end-to-end check passes. Metis failed it (D121); Minerva
now serves the model too (vLLM's response shape, the same chat template as Sophia's: 70 prompt tokens for the probe
on both; JSON mode, JSON schema, tool calls, a 128,000-token prompt and 32,000 output tokens all work). The gateway
calls it `minerva/gpt-oss-120b` (Metis's is `gpt-oss-120b`).

The same two checks, criteria unchanged and fixed before the runs:
- answering (D120): `deployment-check-minerva`, Sophia's stored answers re-answered twice on Minerva, all judged now;
  interchangeable when the 90% interval of the paired difference lies within ±3 points. 4 workers, beside the runs.
- end-to-end (D121, the one that decides): Hindsight, Mem0, OpenViking, EverOS and FALDA ingest LoCoMo conv-44 and
  conv-48 afresh with every model call on Minerva, run id prefix `minervacheck-2026-10-19`, in the settings of the
  Metis check; interchangeable when the 90% t interval of the mean over the 10 cells of Minerva minus the mean of the
  cell's Sophia ingests lies within ±3 points.
Each server has its own store and port (Hindsight on 8889 with its own embedded database, so BEAM's on 8888 is
untouched; OpenViking 1937; EverOS 8427; FALDA 8480-8481). Each runner command sets its environment before starting
both conversations (D121's launch error put the exports in one conversation's subshell only).

First launch, 09:13: Minerva stopped answering as the runners started (504 `failed_to_get_cluster_jobs`, Metis too);
every call failed, nothing was ingested, the jobs were stopped at 09:18. Its run id (`minervacheck-2026-10-19`) keeps
its empty stores; the check runs under `minervacheck2-2026-10-19`. With `--wait` it starts once Minerva's gpt-oss-120b
answers twice in a row (5 minutes apart) while Sophia's does not; if Sophia answers first it exits without starting
(BEAM resumes on Sophia: `beam-resume`).

The judge (nemotron-3-ultra) went off Minerva at 10:30 with no other cluster running it. A runner that reaches its
questions while it is down stops at the first one; `--rerun` starts that conversation again (it resumes from its
state: the store is kept, nothing is ingested again) with `--defer-judge`, which keeps the answers unlabelled for
`--rejudge` once the judge is back. Labels count only after that. `--rerun-stopped` (job `minervacheck-reruns`) does
this by itself: every 2 minutes, a conversation with no summary, no process and a judge error at the end of its log
is started again once; it exits when every conversation has its summary. `--score` (job `minervacheck-score`) waits
for that and for the judge to answer twice in a row (5 minutes apart), grades the unlabelled answers (`--rejudge`, the
ten conversations at once, a second pass for any reply without a label), judges the answering check's kept answers,
writes both summaries (`results/deployment-check-2026-10-19-minerva/summary.json`,
`results/extraction-check-2026-10-19-minerva.json`), and stops the check's servers (their stores stay).
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

MODEL, RUN = "minerva/gpt-oss-120b", "minervacheck2-2026-10-19"
FALDA_SERVERS = "http://127.0.0.1:8480|results/jobs/falda-minerva-0.log,http://127.0.0.1:8481|results/jobs/falda-minerva-1.log"
SERVERS = {
    "hindsight-minerva": f"SMBENCH_MODEL={MODEL} HINDSIGHT_PORT=8889 HINDSIGHT_API_DATABASE_URL=pg0://smbench-minervacheck:5447 "
                         "exec scripts/serve_hindsight.sh",
    "openviking-minerva": f"source scripts/bench_env.sh && SMBENCH_MODEL={MODEL} OPENVIKING_WORKSPACE=results/openviking/{RUN} "
                          "OPENVIKING_PORT=1937 exec scripts/serve_openviking.sh",
    "everos-minerva": f"source scripts/bench_env.sh && SMBENCH_MODEL={MODEL} EVEROS_ROOT=results/everos/{RUN} EVEROS_PORT=8427 "
                      "scripts/serve_everos.sh",
    **{f"falda-minerva-{i}": f"SMBENCH_MODEL={MODEL} SMBENCH_FALDA_PORT_BASE=8480 SMBENCH_FALDA_ROOT_DIR=results/falda/{RUN} "
                             f"exec scripts/serve_falda.sh {i}" for i in range(2)},
}
HEALTH = ["http://127.0.0.1:8889/health", "http://127.0.0.1:1937/health", "http://127.0.0.1:8427/health",
          "http://127.0.0.1:8480/healthz", "http://127.0.0.1:8481/healthz"]
ENV = {   # what each system's runner needs before both conversations start
    "hindsight": "export HINDSIGHT_URL=http://127.0.0.1:8889",
    "mem0": "true",
    "openviking": f"export OPENVIKING_URL=http://127.0.0.1:1937 OPENVIKING_WORKSPACE=results/openviking/{RUN} SMBENCH_VENV=mem0",
    "everos": f"export EVEROS_ROOT=$PWD/results/everos/{RUN} EVEROS_URL=http://127.0.0.1:8427 SMBENCH_VENV=mem0",
    "falda": f"export SMBENCH_FALDA_SERVERS='{FALDA_SERVERS}' SMBENCH_FALDA_BUDGET=6000 SMBENCH_FALDA_REASK=session SMBENCH_VENV=mem0",
}
RUNNERS = {f"minervacheck-{s}": (f"source scripts/bench_env.sh; {env}; export SMBENCH_EXTRA_ARGS=\"--k 50 --budget 6000 --model {MODEL}\"; "
                                 f"scripts/run_locomo_one.sh {s} {RUN} conv-44 & scripts/run_locomo_one.sh {s} {RUN} conv-48 & wait")
           for s, env in ENV.items()}
def rerun_command(system: str, conv: str) -> str:
    return (f"source scripts/bench_env.sh; {ENV[system]}; export SMBENCH_EXTRA_ARGS=\"--k 50 --budget 6000 --model {MODEL} "
            f"--defer-judge\"; scripts/run_locomo_one.sh {system} {RUN} {conv}")


ANSWERING = {"deployment-check-minerva": f"exec .venvs/mem0/bin/python -u scripts/deployment_check_2026_10_11.py --model {MODEL} "
                                         "--name minerva --date 2026-10-19 --workers 4"}


def healthy(url: str, tries: int = 120) -> bool:
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except OSError:
            time.sleep(5)
    return False


def answers(model: str) -> bool:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 20}).encode()
    req = urllib.request.Request("http://127.0.0.1:8411/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json", "X-Run-Id": "outage-probe"})
    try:
        return urllib.request.urlopen(req, timeout=180).status == 200
    except OSError:
        return False


def wait_for_minerva() -> bool:
    """True once Minerva answers twice in a row while Sophia does not; False as soon as Sophia answers."""
    ok = 0
    while ok < 2:
        if answers("openai/gpt-oss-120b"):
            print(f"{datetime.now():%H:%M:%S} Sophia answers: not starting the check", flush=True)
            return False
        ok = ok + 1 if answers(MODEL) else 0
        print(f"{datetime.now():%H:%M:%S} Minerva {'answers' if ok else 'not answering'}", flush=True)
        if ok < 2:
            time.sleep(300)
    return True


def rerun_stopped() -> None:
    import subprocess
    tried: set[tuple[str, str]] = set()
    while True:
        pending = 0
        for system in ENV:
            for conv in ("conv-44", "conv-48"):
                run = f"{RUN}-{system}-{conv}"
                if (jobs.ROOT / "results/locomo" / run / "summary.json").exists():
                    continue
                pending += 1
                if (system, conv) in tried or subprocess.run(["pgrep", "-f", f"run-id {run} "], capture_output=True).returncode == 0:
                    continue
                with (jobs.ROOT / "results/logs" / f"{run}.log").open("rb") as f:
                    f.seek(max(0, f.seek(0, 2) - 4000))
                    tail = f.read().decode(errors="replace")
                if "nemotron-3-ultra" in tail and "Traceback" in tail:
                    tried.add((system, conv))
                    print(f"{datetime.now():%H:%M:%S} {run} stopped on the judge: started again", flush=True)
                    jobs.start(f"minervacheck-{system}-{conv.removeprefix('conv-')}", rerun_command(system, conv))
        if not pending:
            print(f"{datetime.now():%H:%M:%S} every conversation has its summary", flush=True)
            return
        time.sleep(120)


def score() -> None:
    import subprocess
    convs = [(s, c) for s in ENV for c in ("conv-44", "conv-48")]
    say = lambda text: print(f"{datetime.now():%H:%M:%S} {text}", flush=True)   # noqa: E731
    while (reg := jobs.load()).get("minervacheck-reruns") and jobs.alive(reg["minervacheck-reruns"]) or \
            not all((jobs.ROOT / f"results/locomo/{RUN}-{s}-{c}/summary.json").exists() for s, c in convs):
        time.sleep(120)
    say("every conversation answered; waiting for the judge")
    ok = 0
    while ok < 2:
        ok = ok + 1 if answers("nemotron-3-ultra") else 0
        if ok < 2:
            time.sleep(300)
    say("the judge answers; grading")

    def unlabelled() -> dict[tuple[str, str], int]:
        out = {}
        for s, c in convs:
            rows = [json.loads(l) for l in (jobs.ROOT / f"results/locomo/{RUN}-{s}-{c}/answers.jsonl").read_text().splitlines()]
            out[(s, c)] = sum(r.get("label") is None for r in rows)
        return out

    for attempt in (1, 2):
        todo = [k for k, n in unlabelled().items() if n]
        procs = [subprocess.Popen(["/bin/bash", "-c", f"source scripts/bench_env.sh; {ENV[s]}; export SMBENCH_EXTRA_ARGS=\"--rejudge "
                                   f"--model {MODEL}\"; scripts/run_locomo_one.sh {s} {RUN} {c}"], cwd=jobs.ROOT) for s, c in todo]
        for proc in procs:
            proc.wait()
        say(f"pass {attempt}: unlabelled now {sum(unlabelled().values())}")
    subprocess.run(["/bin/bash", "-c", ANSWERING["deployment-check-minerva"].removeprefix("exec ")], cwd=jobs.ROOT)
    subprocess.run([".venvs/mem0/bin/python", "scripts/extraction_check_2026_10_11.py", "summarise", "minerva"], cwd=jobs.ROOT)
    for name in SERVERS:
        jobs.stop(name)
    say("scored; servers stopped")


def main() -> None:
    if sys.argv[1:] == ["--stop"]:
        for name in SERVERS:
            jobs.stop(name)
        return
    if sys.argv[1:] == ["--wait"] and not wait_for_minerva():
        return
    if sys.argv[1:] == ["--score"]:
        return score()
    if sys.argv[1:] == ["--rerun-stopped"]:
        return rerun_stopped()
    if sys.argv[1:2] == ["--rerun"]:
        system, conv = sys.argv[2:4]
        jobs.start(f"minervacheck-{system}-{conv.removeprefix('conv-')}", rerun_command(system, conv))
        return
    for name, command in SERVERS.items():
        jobs.start(name, command)
    down = [u for u in HEALTH if not healthy(u)]
    if down:
        sys.exit(f"not starting the runners: no answer from {down}")
    for name, command in (RUNNERS | ANSWERING).items():
        jobs.start(name, command)


if __name__ == "__main__":
    main()
