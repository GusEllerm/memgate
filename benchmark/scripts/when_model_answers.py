#!/usr/bin/env python3
"""Run a command once a model answers through the gateway twice in a row, 5 minutes apart (D136).

    python3 -u scripts/when_model_answers.py MODEL -- COMMAND ...     # as a detached job

For a step that needs a model that is down, e.g. a judge step after its run step (the judge, nemotron-3-ultra, went
off Minerva on 2026-10-19 with no other cluster running it). The command runs with bash from benchmark/.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path


def answers(model: str) -> bool:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 20}).encode()
    req = urllib.request.Request("http://127.0.0.1:8411/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json", "X-Run-Id": "outage-probe"})
    try:
        return urllib.request.urlopen(req, timeout=180).status == 200
    except OSError:
        return False


def main() -> None:
    if len(sys.argv) < 4 or sys.argv[2] != "--":
        sys.exit(__doc__)
    model, command = sys.argv[1], " ".join(sys.argv[3:])
    print(f"{datetime.now():%H:%M:%S} waiting for {model}, then: {command}", flush=True)
    ok = 0
    while ok < 2:
        ok = ok + 1 if answers(model) else 0
        if ok < 2:
            time.sleep(300)
    print(f"{datetime.now():%H:%M:%S} {model} answers", flush=True)
    os.chdir(Path(__file__).resolve().parent.parent)
    os.execv("/bin/bash", ["/bin/bash", "-c", command])


if __name__ == "__main__":
    main()
