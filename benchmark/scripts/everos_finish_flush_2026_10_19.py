#!/usr/bin/env python3
"""Finish the EverOS flush that Sophia's maintenance interrupted (2026-10-19; D138).

    source scripts/bench_env.sh; EVEROS_ROOT=... EVEROS_URL=... .venvs/mem0/bin/python scripts/everos_finish_flush_2026_10_19.py

BEAM's EverOS shard 0 had added every message of beam-13 session 5 and called flush; the flush failed at 14:21:06
(an LLM error inside EverOS: Sophia under maintenance from 14:20) after three of the session's memory cells had their
atomic facts extracted, and the runner was stopped a second later, before it recorded the session. The adapter's own
rule on a failed flush is to send the flush again, not the messages (`EverOSClient.add` retries the flush); sending
the session again would add its flushed messages twice (EverOS de-duplicates only unflushed ones). So this sends the
flush again (all the runner's ingest of a session does after adding) and records the session, as the runner would
have.
Run once, with the EverOS server up, before BEAM's EverOS runner restarts; it does nothing if the session is recorded.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from smbench.adapters.everos import APP, EverOSAdapter

RUN, CID, SESSION = "beam100k-2026-10-everos-s0", "beam-13", 5


def main() -> None:
    state_path = Path("results/beam") / RUN / "state.json"
    state = json.loads(state_path.read_text())
    if SESSION in state["ingested"].get(CID, []):
        print(f"{RUN}: {CID} session {SESSION} already recorded")
        return
    adapter = EverOSAdapter(RUN)
    t0 = time.monotonic()
    adapter.ev._post_retry("/api/v1/memory/flush", {"session_id": f"locomo_{CID}_s{SESSION}", "app_id": APP,
                                                     "project_id": adapter.ev.project})
    state["ingested"][CID] = sorted(set(state["ingested"][CID]) | {SESSION})
    state["timings"].setdefault(CID, {}).setdefault("sessions", {})[str(SESSION)] = round(time.monotonic() - t0, 2)
    state.setdefault("notes", []).append(f"{CID} session {SESSION}: flush sent again on 2026-10-19 after Sophia's "
                                         "maintenance interrupted it (D138)")
    state_path.write_text(json.dumps(state, indent=1))
    print(f"{RUN}: {CID} session {SESSION} flushed again and recorded")


if __name__ == "__main__":
    main()
