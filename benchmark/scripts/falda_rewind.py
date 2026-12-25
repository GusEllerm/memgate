#!/usr/bin/env python3
"""Rewind FALDA HaluMem users that stalled (D69) to the session where they stalled, so the run continues them under
SMBENCH_FALDA_REASK=session instead of redoing them from the start (D103).

    python scripts/falda_rewind.py hm-2026-10-08-falda [--apply]
    python scripts/falda_rewind.py lme10c-2026-10-07-falda-s0 06f04340 --lme [--apply]

For each "stalled after" warning in results/logs/<run>-s<N>.log, the session it belongs to (K) is the next session line
for that user. Sessions after K were ingested but never distilled, so the store holds K's state plus their messages:
their messages are deleted from FALDA (/stream/delete by session_id; no atom may cite them), their result lines are
moved to sessions.before-reask.jsonl, and state.json keeps sessions up to K. Session K itself is the same under both
rules (it stalled, and its questions were answered from what was distilled), so it is kept. Without --apply, prints
the plan. Run it with the run's runner stopped, from benchmark/, with SMBENCH_FALDA_SERVERS set as for the run.

RUN QID --lme: a LongMemEval store (one question). By the time it was rewound, FALDA's startup sweeps (one per server
restart) had re-asked it: each sweep's job ran one pass, which passed, and nothing asked again. So it is rewound to where
those passes had reached: the last session any atom cites (J). Those passes crossed sessions (a sweep runs one pass of up
to 20 turns), so the sessions up to J were distilled less evenly than per session (D106). Sessions after J are deleted from FALDA, state.json keeps sessions up to J, and the
question's answer moves to answers.before-reask.jsonl, so the run ingests the rest, answers and judges it again.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from smbench.adapters.falda import FaldaAdapter  # noqa: E402
from smbench.halumem import data  # noqa: E402

RESULTS = Path("results/halumem")
LOGS = Path("results/logs")


def stalls(run: str, shard: int) -> dict[str, int]:
    """uuid -> the session in which it stalled (the first stall only)."""
    out, pending = {}, None
    for line in (LOGS / f"{run}-s{shard}.log").read_text(errors="replace").splitlines():
        m = re.search(rf"WARNING FALDA {re.escape(run)}-s{shard}-([0-9a-f-]{{36}}) stalled after", line)
        if m:
            pending = m.group(1)
            continue
        m = re.match(r"\s+([0-9a-f]{8}) session (\d+):", line)
        if m and pending and pending.startswith(m.group(1)):
            out.setdefault(pending, int(m.group(2)))
            pending = None
    if pending and pending not in out:                    # stalled in a session whose line was never written
        out[pending] = -1
    return out


def rewind_lme(run: str, qid: str, apply: bool) -> None:
    out = Path("results/longmemeval") / run
    adapter = FaldaAdapter(run)
    tenant = adapter._tenant(qid)
    server, cited, offset = adapter._server(tenant), set(), 0
    while True:
        page = server.call(tenant, "/atoms/query", {"limit": 500, "offset": offset})
        cited |= {int(m.group(1)) for a in page.get("items", []) for s in (a.get("source_session_ids") or [])
                  if (m := re.search(r"-s(\d+)$", s))}
        offset += len(page.get("items", []))
        if not page.get("items") or offset >= int(page.get("total") or 0):
            break
    state = json.loads((out / "state.json").read_text())
    done = state["ingested"][qid]
    j = max(cited) if cited else 0
    print(f"{run} {qid}: {len(done)} sessions ingested, atoms cite up to session {j}; rewinding {len([s for s in done if s > j])} sessions")
    if not apply:
        return
    deleted = 0
    for s in [s for s in done if s > j]:
        res = server.call(tenant, "/stream/delete", {"session_id": f"{qid}-s{s}"})
        if res.get("affected_atom_ids"):
            raise SystemExit(f"{tenant} session {s}: atoms cite it; not an undistilled tail")
        deleted += int(res.get("deleted_count") or 0)
    rows = [json.loads(line) for line in (out / "answers.jsonl").read_text().splitlines() if line.strip()]
    with (out / "answers.before-reask.jsonl").open("a") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows if r["question_id"] == qid)
    (out / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows if r["question_id"] != qid))
    state["ingested"][qid] = [s for s in done if s <= j]
    state.get("finalize", {}).pop(qid, None)
    (out / "state.json").write_text(json.dumps(state, indent=1))
    print(f"  deleted {deleted} messages; answer moved aside; state keeps sessions up to {j}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("qid", nargs="?")
    p.add_argument("--lme", action="store_true", help="RUN is a LongMemEval run and QID its stalled question")
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    if args.lme:
        rewind_lme(args.run, args.qid, args.apply)
        return
    users = {u["uuid"]: u for u in data.load()}
    for shard in range(10):
        out = RESULTS / f"{args.run}-s{shard}"
        if not out.exists():
            continue
        adapter = FaldaAdapter(f"{args.run}-s{shard}")
        state = json.loads((out / "state.json").read_text())
        rows = [json.loads(line) for line in (out / "sessions.jsonl").read_text().splitlines() if line.strip()]
        for uuid, k in stalls(args.run, shard).items():
            done = state["done"].get(uuid, [])
            if k == -1:
                k = max(done) if done else 0               # the interrupted session is redone on resume
            later = [s for s in done if s > k]
            n_sessions = len(users[uuid]["sessions"])
            print(f"shard {shard} user {uuid[:8]}: stalled at session {k} of {n_sessions}; "
                  f"rewinding {len(later)} done sessions (and any ingested after them)")
            if not args.apply:
                continue
            tenant = adapter._tenant(uuid)
            server, deleted = adapter._server(tenant), 0
            for s in range(k + 1, n_sessions + 1):
                res = server.call(tenant, "/stream/delete", {"session_id": f"{uuid}-s{s}"})
                if res.get("affected_atom_ids"):
                    raise SystemExit(f"{tenant} session {s}: atoms cite it ({res['affected_atom_ids'][:3]}); not a stalled tail")
                deleted += int(res.get("deleted_count") or 0)
            keep = [r for r in rows if not (r["uuid"] == uuid and int(r["session"]) > k)]
            moved = [r for r in rows if r["uuid"] == uuid and int(r["session"]) > k]
            with (out / "sessions.before-reask.jsonl").open("a") as f:
                f.writelines(json.dumps(r) + "\n" for r in moved)
            (out / "sessions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in keep))
            rows = keep
            state["done"][uuid] = [s for s in done if s <= k]
            (out / "state.json").write_text(json.dumps(state, indent=1))
            print(f"  deleted {deleted} messages; moved {len(moved)} result lines; state keeps sessions 1-{k}")


if __name__ == "__main__":
    main()
