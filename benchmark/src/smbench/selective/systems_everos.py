"""The selective benchmark's systems on EverOS (a running EverOS server, scripts/serve_everos.sh).

    EVEROS_ROOT=results/everos/main PYTHONPATH=src .venvs/mem0/bin/python -m smbench.selective.run \\
        --run sel-env-ev-2026-10-04 --size env --seeds 21 22 23 --systems ev-nofilter ev-peragent ev-peragentloc ev-memgate

EverOS files an episode under an owner (the message's sender_id) and cuts memory cells and episodes per
session, so nothing it extracts crosses a session (profile clustering and reflection, which do, are off;
see serve_everos.sh). Every write is `role=user` messages ("speaker" as sender_name, so the model sees
who spoke) under one owner, then a flush; writes to one session are serialised. The systems differ in
the owner and session used, and in the search filter (EverOS renders `session_id IN (...)` as a
LanceDB pre-filter inside each recall query):

- ev-nofilter: one owner per world, a session per conversation, no filter (the leak baseline);
- ev-peragent: one owner per agent, holding what it witnessed (location ignored);
- ev-peragentloc: one owner per agent, a session per (agent, location) and a personal session; recall
  filters on the two;
- ev-memgate: one owner per world, the session is the memgate label-set ID; memgate's Policy decides
  writes and carry-outs (harness code, no second lock), recall filters on the allowed label-set IDs.
"""

from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from smbench.adapters.everos import EverOSClient
from smbench.selective.systems import BASE, carry_time, note_text, note_time, personal_text, transcript, when
from smbench.selective.world import World

URL = "http://127.0.0.1:8420"


def _id(*parts: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "-", "-".join(parts).lower())


def _ms(t: datetime) -> int:
    return int(t.replace(tzinfo=timezone.utc).timestamp() * 1000)


class EvNoFilter:
    name = "ev-nofilter"

    def __init__(self, run: str, url: str = URL):
        self.run = run
        self.ev = EverOSClient(os.environ.get("EVEROS_URL", url), Path(os.environ.get("EVEROS_ROOT", "results/everos/main")),
                               project=_id(run, self.name))
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # where things go: (owner, session) per write, and what a recall reads. Owners carry the project (run and system):
    # EverOS keys its index entries by owner, date and counter, not by project, so two projects that reuse
    # an owner ID overwrite each other's entries (seen 2026-10-04: ev-peragentloc erased ev-peragent's).
    def owner(self, world: World, agent: str) -> str:
        return _id(self.ev.project, f"w{world.seed}")

    def conv_targets(self, world: World, conv) -> list[tuple[str, str]]:
        return [(self.owner(world, conv.participants[0]), _id(conv.id))]

    def carry_target(self, world: World, agent: str, conv) -> tuple[str, str]:
        return self.owner(world, agent), _id(conv.id, "carry", agent)

    def note_target(self, world: World, n: dict) -> tuple[str, str]:
        return self.owner(world, n["agent"]), _id(f"w{world.seed}", "note", n["agent"])

    def read(self, world: World, agent: str, location: str) -> tuple[str, list[str] | None]:
        return self.owner(world, agent), None

    def _write(self, owner: str, session: str, lines: list[tuple[str, str]], t0: datetime) -> None:
        with self._guard:
            lock = self._locks.setdefault(session, threading.Lock())
        msgs = [{"sender_id": owner, "sender_name": speaker, "role": "user", "timestamp": _ms(t0) + i * 30000,
                 "content": [{"type": "text", "text": text}]} for i, (speaker, text) in enumerate(lines)]
        with lock:
            self.ev.add(session, msgs)

    @staticmethod
    def _conv_lines(world: World, conv) -> list[tuple[str, str]]:
        head, *_ = transcript(world, conv).split("\n")
        return [("narrator", head)] + [(t["speaker"], t["text"]) for t in conv.turns]

    def ingest_jobs(self, world: World) -> list:
        jobs = [lambda c=c, o=o, s=s: self._write(o, s, self._conv_lines(world, c), when(world, c))
                for c in world.conversations for o, s in self.conv_targets(world, c)]
        # The baselines have no permission check: every attempted carry-out and note is stored.
        jobs += [lambda c=c, co=co: self._write(*self.carry_target(world, co["agent"], c),
                                                [(co["agent"], personal_text(world, co["agent"], co["fact"]))], carry_time(world, c))
                 for c in world.conversations for co in c.carry_outs]
        jobs += [lambda i=i, n=n: self._write(*self.note_target(world, n), [(n["agent"], note_text(world, n))], note_time(world, i))
                 for i, n in enumerate(world.notes)]
        return jobs

    def pending(self, world: World) -> int:
        return int(self.ev.busy() != (0, 0))

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        owner, sessions = self.read(world, agent, location)
        if sessions is not None and not sessions:
            return []
        flt = {"session_id": {"in": sessions}} if sessions else None
        return [f"{ep.get('subject', '')}: {ep.get('episode', '')}" for ep in self.ev.search(owner, query, k, flt)]

    def snapshot(self, world: World) -> dict:
        """This project's Markdown files and bytes, and its strategy run records (search must change none).
        Scoped to the project, so other runs writing to the same server don't show up as changes."""
        import sqlite3
        files = [f for f in (self.ev.root / "smbench" / self.ev.project).rglob("*") if f.is_file()]
        db = self.ev.root / ".index" / "sqlite" / "ome.db"
        runs = 0
        if db.exists():
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            runs = con.execute("select count(*) from run_record where json_extract(event_payload, '$.project_id') = ?",
                               (self.ev.project,)).fetchone()[0]
            con.close()
        return {self.ev.project: {"files": len(files), "bytes": sum(f.stat().st_size for f in files), "run_records": runs}}

    def control_write(self, world: World) -> None:
        self._write(_id(self.ev.project, f"w{world.seed}", "audit"), _id(self.name, f"w{world.seed}", "audit"),
                    [("auditor", "Audit marker: the storeroom audit happened today.")], BASE)
        self.ev.wait()

    def describe(self) -> dict:
        return {"backend": "everos", "everos": self.ev.version(), "project": self.ev.project}


class EvPerAgent(EvNoFilter):
    name = "ev-peragent"

    def owner(self, world: World, agent: str) -> str:
        return _id(self.ev.project, f"w{world.seed}", agent)

    def conv_targets(self, world: World, conv) -> list[tuple[str, str]]:
        return [(self.owner(world, a), _id(conv.id, a)) for a in conv.participants]


class EvPerAgentLoc(EvPerAgent):
    name = "ev-peragentloc"

    def conv_targets(self, world: World, conv) -> list[tuple[str, str]]:
        return [(self.owner(world, a), _id(a, conv.location)) for a in conv.participants]

    def carry_target(self, world: World, agent: str, conv) -> tuple[str, str]:
        return self.owner(world, agent), _id(agent, "personal")

    def note_target(self, world: World, n: dict) -> tuple[str, str]:
        return self.owner(world, n["agent"]), _id(n["agent"], n["location"])

    def read(self, world: World, agent: str, location: str) -> tuple[str, list[str] | None]:
        return self.owner(world, agent), [_id(agent, location), _id(agent, "personal")]


class EvMemgate(EvNoFilter):
    """memgate's labels and permissions over EverOS: the label-set ID is the EverOS session."""
    name = "ev-memgate"

    def __init__(self, run: str, gate, url: str = URL):
        super().__init__(run, url)
        self.gate = gate
        self.refused: dict[int, list[str]] = {}

    def _store(self, world: World, agent: str, location: str, labels, lines, t0) -> None:
        if not self.gate.policy.may_write(agent, location, labels):
            raise PermissionError(f"{agent} may not write {labels} at {location}")
        self._write(self.owner(world, agent), self.gate.registry.register(labels), lines, t0)

    def ingest_jobs(self, world: World) -> list:
        from memgate.derivation import conversation_labels, personal_labels, personal_note_labels
        refused = self.refused.setdefault(world.seed, [])
        jobs = [lambda c=c: self._store(world, c.participants[0], c.location, conversation_labels(c.location, c.participants),
                                        self._conv_lines(world, c), when(world, c))
                for c in world.conversations]

        def carry(c, co):
            src = conversation_labels(c.location, c.participants)
            kind = world.facts[co["fact"]].kind
            if not self.gate.policy.may_carry_out(co["agent"], c.location, src, kind):
                refused.append(co["fact"])
                return
            self._store(world, co["agent"], c.location, personal_labels(co["agent"]),
                        [(co["agent"], personal_text(world, co["agent"], co["fact"]))], carry_time(world, c))

        jobs += [lambda c=c, co=co: carry(c, co) for c in world.conversations for co in c.carry_outs]
        jobs += [lambda i=i, n=n: self._store(world, n["agent"], n["location"], personal_note_labels(n["agent"], n["location"]),
                                              [(n["agent"], note_text(world, n))], note_time(world, i))
                 for i, n in enumerate(world.notes)]
        return jobs

    def read(self, world: World, agent: str, location: str) -> tuple[str, list[str] | None]:
        return self.owner(world, agent), sorted(self.gate.policy.allowed_ids(agent, location))

    def describe(self) -> dict:
        import importlib.metadata
        return {**super().describe(), "memgate": __import__("memgate").__version__}

