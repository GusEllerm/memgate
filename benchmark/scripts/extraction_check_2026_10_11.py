#!/usr/bin/env python3
"""Do memory stores built on Metis's gpt-oss-120b answer like stores built on Sophia's? (Gus, 2026-10-11; D121)

    python3 scripts/extraction_check_2026_10_11.py conversations      # the two LoCoMo conversations (seed 20261011)
    python3 scripts/extraction_check_2026_10_11.py summarise          # after the runs: results/extraction-check-2026-10-11.json
    python3 scripts/extraction_check_2026_10_11.py summarise minerva  # Minerva's deployment (D136): run id prefix
                                                                      # minervacheck2-2026-10-19, results/extraction-check-2026-10-19-minerva.json

D120 found the two deployments interchangeable for answering from the same memories; extraction (building the
stores) was not tested, as its prompts are not stored. Here each system that uses the model to build its store
(Hindsight, Mem0, OpenViking, EverOS, FALDA) ingests two LoCoMo conversations afresh with every model call on Metis
(`SMBENCH_MODEL=gpt-oss-120b` for the servers, `--model gpt-oss-120b` for the runner, so Mem0's extraction and every
answer too), run id prefix `metischeck-2026-10-11`, in the settings of the second Sophia ingests (k 50 cut to 6,000
characters; FALDA per session with the re-ask rule; extraction output limit 8,000). The judge is unchanged.

Sophia ingests of the same conversations in exactly these settings: Hindsight `eqbudget6000-2026-10-04` (stores of
`full-2026-09-28`) and `rep2-2026-10-05`; Mem0 and OpenViking `eqbudget6000-2026-10-04` (stores of `fair-2026-10-04`)
and `rep2-2026-10-05` / `rep2-2026-10-10`; EverOS and FALDA `rep2-2026-10-10` only (their other ingests used a
different list depth or schedule).

Criterion, fixed before the runs: one cell per system and conversation, its value Metis's accuracy minus the mean of
that cell's Sophia ingests (percentage points, LoCoMo categories 1-4, judged labels); the stores count as
interchangeable when the 90% t interval of the mean over the 10 cells lies within ±3 points. Reported beside it: the
same per system; for the three systems with two Sophia ingests, their difference (Sophia's own ingest-to-ingest
spread) for scale; question-level agreement.
"""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
from pathlib import Path

RESULTS = Path("results/locomo")
METIS = "metischeck-2026-10-11"
# FALDA's first conv-48 run went to the main server (Sophia's model; a launch error, D121), so its tenant there is
# taken: the rerun on the Metis servers has its own prefix
METIS_RUN = {("falda", "conv-48"): "metischeck2-2026-10-11"}
# the same check for Minerva's deployment (2026-10-19; D136), in the same settings with `--model minerva/gpt-oss-120b`
OTHER = {"minerva": ("minervacheck2-2026-10-19", "results/extraction-check-2026-10-19-minerva.json")}   # the first launch failed
SOPHIA = {"hindsight": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"], "mem0": ["eqbudget6000-2026-10-04", "rep2-2026-10-05"],
          "openviking": ["eqbudget6000-2026-10-04", "rep2-2026-10-10"], "everos": ["rep2-2026-10-10"], "falda": ["rep2-2026-10-10"]}
T90 = {1: 6.314, 2: 2.920, 3: 2.353, 4: 2.132, 5: 2.015, 6: 1.943, 7: 1.895, 8: 1.860, 9: 1.833, 10: 1.812, 11: 1.796, 12: 1.782}


def conversations() -> list[str]:
    from smbench.locomo import data
    return sorted(random.Random(20261011).sample([s["sample_id"] for s in data.load()], 2))


def labels(run: str) -> dict[tuple[str, str], bool]:
    rows = [json.loads(l) for l in (RESULTS / run / "answers.jsonl").read_text().splitlines()]
    return {(r["conversation_id"], str(r["index"])): r["label"] == "CORRECT" for r in rows if int(r["category"]) in (1, 2, 3, 4)}


def mean_ci(xs: list[float]) -> dict:
    m = statistics.mean(xs)
    half = T90[len(xs) - 1] * statistics.stdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else float("nan")
    return {"mean": round(m, 2), "ci90": [round(m - half, 2), round(m + half, 2)], "cells": len(xs)}


def summarise(name: str = "metis") -> None:
    """Keys are named for the deployment checked (`metis` by default, as in D121)."""
    if name != "metis" and name not in OTHER:
        sys.exit(f"unknown deployment {name!r}; known: metis, {', '.join(OTHER)}")
    prefix, out_path = OTHER.get(name, (METIS, "results/extraction-check-2026-10-11.json"))
    runs = METIS_RUN if name == "metis" else {}
    cells, spread, agree = [], [], {"same_label": 0, "n": 0}
    out = {"cells": {}}
    for system, sophia_prefixes in SOPHIA.items():
        for conv in conversations():
            m = labels(f"{runs.get((system, conv), prefix)}-{system}-{conv}")
            ss = [labels(f"{p}-{system}-{conv}") for p in sophia_prefixes]
            keys = sorted(set(m).intersection(*ss))
            acc = lambda d: 100 * sum(d[k] for k in keys) / len(keys)
            s_accs = [acc(s) for s in ss]
            d = acc(m) - statistics.mean(s_accs)
            cells.append(d)
            if len(ss) == 2:
                spread.append(s_accs[0] - s_accs[1])
            agree["same_label"] += sum(m[k] == ss[-1][k] for k in keys)
            agree["n"] += len(keys)
            out["cells"][f"{system}:{conv}"] = {"n": len(keys), name: round(acc(m), 1), "sophia": [round(a, 1) for a in s_accs],
                                                f"{name}_minus_sophia": round(d, 2), "missing": len(set(m) ^ set(ss[0]))}
    out[f"{name}_minus_sophia"] = mean_ci(cells)
    out["interchangeable_at_3"] = out[f"{name}_minus_sophia"]["ci90"][0] > -3 and out[f"{name}_minus_sophia"]["ci90"][1] < 3
    out["sophia_ingest_to_ingest"] = {"cells": [round(x, 2) for x in spread], "mean_abs": round(statistics.mean(abs(x) for x in spread), 2)}
    out["by_system"] = {s: round(statistics.mean(v[f"{name}_minus_sophia"] for k, v in out["cells"].items() if k.startswith(s + ":")), 2)
                        for s in SOPHIA}
    out["label_agreement_with_last_sophia_ingest"] = round(100 * agree["same_label"] / agree["n"], 1)
    Path(out_path).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    {"conversations": lambda: print(" ".join(conversations())), "summarise": summarise}[sys.argv[1]](*sys.argv[2:])
