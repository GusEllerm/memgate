#!/usr/bin/env python3
"""Keep the benchmark from running the Mac out of memory (Gus, 2026-10-11: macOS paused processes when memory ran out; D117).

    python3 -u scripts/memguard.py [--interval 60] [--compressor-pct 70] [--swap-free-gb 2] [--free-pct 20]

Every --interval seconds it reads macOS's pressure level (`kern.memorystatus_vm_pressure_level`: 1 normal, 2 warning,
4 critical), how full the memory compressor is (compressed pages against the kernel's limit, which is what runs out
when macOS pauses applications), swap (`vm.swapusage`) and the system-wide free percentage (`memory_pressure`). The
Mac is strained when swap in use exceeds --swap-used-gb (swap takes disk), or the level is critical, or warning with memory under --warn-free-pct free, or the compressor is
more than --compressor-pct full, or swap has less than --swap-free-gb free while memory is under --free-pct free. Under strain it pauses the benchmark runners
cleanly, one benchmark after 2 strained checks in a row (1 if the level is critical or the compressor too full) and one
more for every 5 further strained checks in a row, in the order BEAM, LongMemEval, LoCoMo, HaluMem: it creates the pause file the runners check before each session
(results/jobs/pause-<benchmark>) and records the live jobs whose command runs that benchmark (in results/jobs/memguard-paused.json,
which queue scripts wait on). Runners exit with code 75 at their next session boundary and lose nothing. After 10 consecutive calm checks (not strained and below critical,
compressor under 50%, memory over 35% free) it removes its pause files and starts again the jobs it recorded, with their recorded commands
(jobs that wait for another job's exit file last, so they wait for the restarted job); they resume from their state
files, and any EverOS recycler of a restarted runner. Then it removes memguard-paused.json. Each action is one line on stdout. It never stops servers, judges or anything
outside the benchmark: memory other applications hold (a Docker VM, for example) is not touched.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs  # noqa: E402

ORDER = ["beam", "longmemeval", "locomo", "halumem"]
# a job belongs to a benchmark when its command runs that benchmark's runner (directly or through its script)
RUNNER = {"beam": ("smbench.beam.run", "run_beam.sh"), "longmemeval": ("smbench.longmemeval.run", "run_lme.sh"),
          "locomo": ("smbench.locomo.run", "run_locomo"), "halumem": ("smbench.halumem.run",)}
STATE = jobs.JOBS / "memguard-paused.json"     # exists while the guard holds jobs paused; queues wait while it does


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def sysctl(*names: str) -> list[str]:
    return subprocess.run(["sysctl", "-n", *names], capture_output=True, text=True).stdout.split("\n")


def pressure_level() -> int:
    out = sysctl("kern.memorystatus_vm_pressure_level")[0].strip()
    return int(out) if out.isdigit() else 1


def compressor_pct() -> float:
    used, limit = (sysctl("vm.compressor_segment_pages_compressed", "vm.compressor_segment_pages_compressed_limit") + ["", ""])[:2]
    return 100 * int(used) / int(limit) if used.isdigit() and limit.isdigit() and int(limit) else 0.0


def swap_used_gb() -> float:
    m = re.search(r"used = ([\d.]+)M", sysctl("vm.swapusage")[0])
    return float(m.group(1)) / 1024 if m else 0.0


def swap_free_gb() -> float:
    m = re.search(r"free = ([\d.]+)M", sysctl("vm.swapusage")[0])
    return float(m.group(1)) / 1024 if m else 99.0


def free_pct() -> float:
    out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
    m = re.search(r"free percentage: (\d+)%", out)
    return float(m.group(1)) if m else 100.0


def runner_jobs(bench: str) -> list[str]:
    """Live jobs (by name) whose command runs this benchmark, including jobs still waiting to start their runner."""
    return sorted(n for n, j in jobs.load().items() if any(r in j.get("command", "") for r in RUNNER[bench]) and jobs.alive(j))


def resume(paused: dict[str, list[str]], reading: str) -> None:
    reg = jobs.load()
    for bench in paused:
        (jobs.JOBS / f"pause-{bench}").unlink(missing_ok=True)
    names = sorted({n for ns in paused.values() for n in ns}, key=lambda n: reg.get(n, {}).get("command", "").startswith("while "))
    for name in names:
        if name in reg and not jobs.alive(reg[name]):
            jobs.start(name, reg[name]["command"])
    # an EverOS recycler exits when its runner ends (a pause ends it too): start it again with its runner (D127)
    for rname, job in reg.items():
        cmd = job.get("command", "")
        if "recycle_everos.py" in cmd and any(f"--runner {n} " in cmd + " " for n in names) and not jobs.alive(job):
            jobs.start(rname, cmd)
            names.append(rname)
    STATE.unlink(missing_ok=True)
    say(f"MEMGUARD calm ({reading}): resumed {sorted(paused)}, jobs {names}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--interval", type=float, default=60)
    p.add_argument("--compressor-pct", type=float, default=70)
    p.add_argument("--swap-free-gb", type=float, default=2)
    p.add_argument("--free-pct", type=float, default=20)
    p.add_argument("--swap-used-gb", type=float, default=42, help="swap in use above this is strain (it takes disk); "
                   "42 lets the benchmark run beside Docker (Gus, 2026-10-13) with the disk about 80 GB free")
    p.add_argument("--warn-free-pct", type=float, default=30, help="the warning level counts as strain only below this free percentage")
    args = p.parse_args()
    paused: dict[str, list[str]] = json.loads(STATE.read_text()) if STATE.exists() else {}   # benchmark -> jobs it stopped
    strained = calm = 0
    say(f"memguard started; paused {sorted(paused) or 'none'}")
    while True:
        lvl, cp, sw, fp, su = pressure_level(), compressor_pct(), swap_free_gb(), free_pct(), swap_used_gb()
        reading = f"pressure level {lvl}, compressor {cp:.0f}% full, swap {su:.1f} GB used ({sw:.1f} free), memory free {fp:.0f}%"
        # swap lives on the disk: 20 GB of it on 2026-10-13 took the disk from 103 to 83 GB free; the 2026-10-11 pause
        # came at 37-40 GB used (D127)
        severe = lvl >= 4 or cp > args.compressor_pct or su > args.swap_used_gb
        # macOS's "warning" level alone is common with half the memory free (it paused the draw every 30 minutes on
        # 2026-10-13 at 50% free, compressor 23%): it counts only with little memory free (D127)
        if severe or (lvl >= 2 and fp < args.warn_free_pct) or (sw < args.swap_free_gb and fp < args.free_pct):
            calm = 0
            strained += 1
            nxt = next((b for b in ORDER if b not in paused), None)
            # one strained reading is common while swap is nearly full (it flickers back within a minute): the first
            # pause needs two in a row unless the strain is severe, and each further one five more in a row
            if nxt and strained >= (1 if severe else 2) + 5 * len(paused):
                (jobs.JOBS / f"pause-{nxt}").touch()
                paused[nxt] = runner_jobs(nxt)
                STATE.write_text(json.dumps(paused))
                say(f"MEMGUARD strain ({reading}): paused {nxt} runners {paused[nxt]}")
        else:
            strained = 0
            calm = calm + 1 if paused and lvl < 4 and cp < 50 and fp > 35 and su < args.swap_used_gb - 4 else 0
            if calm >= 10:
                resume(paused, reading)
                paused, calm = {}, 0
        if int(time.time()) % 600 < args.interval:
            say(f"memguard: {reading}; paused {sorted(paused) or 'none'}")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
