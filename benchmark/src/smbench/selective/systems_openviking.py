"""The selective benchmark's systems on OpenViking (a running openviking-server, scripts/serve_openviking.sh).

    PYTHONPATH=src .venvs/mem0/bin/python -m smbench.selective.run --run sel-env-ov-2026-10-04 --size env \\
        --seeds 21 22 23 --systems ov-nofilter ov-peragent ov-peragentloc ov-memgate

OpenViking writes extracted memories into a scope directory, here a peer under one user per system
(viking://user/<user>/peers/<scope>/memories), and merges new memories only into files of the same scope
(its prefetch and updater work inside the write scope). Every write is one OpenViking session: the
transcript's first line and then one `role=user` message per turn ("speaker: text"), committed, with the
call waiting for extraction; carry-outs and notes are one-message sessions. The systems differ only in
the scope:

- ov-nofilter: one scope per world (the leak baseline);
- ov-peragent: one scope per agent, holding what it witnessed (location ignored);
- ov-peragentloc: one scope per (agent, location) plus a personal scope per agent, read together;
- ov-memgate: one scope per memgate label set; memgate's Policy decides writes and carry-outs (harness
  code, no memgate adapter and no second lock), and recall is one `find` whose target is the list of
  directories of the label sets the agent may read (OpenViking ORs path scopes inside one vector query).
"""

from __future__ import annotations

import os
import re
from datetime import timedelta
from pathlib import Path

from smbench.adapters.openviking import OpenVikingClient
from smbench.selective.systems import BASE, carry_time, note_text, note_time, personal_text, transcript, when
from smbench.selective.world import World

URL = "http://127.0.0.1:1933"


def _sid(*parts: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", "-".join(parts))


def peer(scope: str) -> str:
    """An opaque peer ID for a scope, the same form for every strategy. OpenViking shows the peer ID to its
    extraction model beside every message, so a readable scope name (w21-ada21) would tell it who spoke."""
    import hashlib
    return "p" + hashlib.sha1(scope.encode()).hexdigest()[:12]


def conversation_messages(world: World, conv) -> list[tuple[str, str]]:
    lines = transcript(world, conv).split("\n")
    t0 = when(world, conv)
    return [(line, (t0 + timedelta(seconds=i)).isoformat()) for i, line in enumerate(lines)]


class OvNoFilter:
    name = "ov-nofilter"

    def __init__(self, run: str, url: str = URL):
        self.run = run
        self.ov = OpenVikingClient(url, user=_sid(run, self.name))

    def scope(self, world: World, agent: str, place: str | None = None) -> str:
        return f"w{world.seed}"

    def write_scopes(self, world: World, conv) -> list[str]:
        return [self.scope(world, conv.participants[0], conv.location)]

    def ingest_jobs(self, world: World) -> list:
        self.ov.create_session(_sid(self.name, "init"))      # the user's directories, once, before parallel writes
        jobs = [lambda c=c, s=s: self.ov.store(_sid(self.name, c.id, s), peer(s), conversation_messages(world, c))
                for c in world.conversations for s in self.write_scopes(world, c)]
        # The baselines have no permission check: every attempted carry-out and note is stored.
        jobs += [lambda c=c, co=co: self.ov.store(_sid(self.name, c.id, "carry", co["agent"], co["fact"]),
                                                  peer(self.carry_scope(world, co["agent"])),
                                                  [(personal_text(world, co["agent"], co["fact"]), carry_time(world, c).isoformat())])
                 for c in world.conversations for co in c.carry_outs]
        jobs += [lambda i=i, n=n: self.ov.store(_sid(self.name, f"w{world.seed}", "note", n["agent"], n["fact"]),
                                                peer(self.scope(world, n["agent"], n["location"])),
                                                [(note_text(world, n), note_time(world, i).isoformat())])
                 for i, n in enumerate(world.notes)]
        return jobs

    def carry_scope(self, world: World, agent: str) -> str:
        return self.scope(world, agent)

    def read_scopes(self, world: World, agent: str, location: str) -> list[str]:
        return [self.scope(world, agent, location)]

    def pending(self, world: World) -> int:
        return 0                                      # every store waits for its extraction

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        dirs = [self.ov.peer_dir(peer(s)) for s in self.read_scopes(world, agent, location)]
        return [(h.get("content") or h.get("abstract") or "") for h in self.ov.find(dirs, query, k)]

    def snapshot(self, world: World) -> dict:
        """Files and bytes on disk under this system's user (every scope it wrote), and in the vector
        database (shared by the server). Read from the workspace, since the HTTP listing stops a few
        levels down, above where memory files live."""
        data = Path(os.environ.get("OPENVIKING_WORKSPACE", "results/openviking/main")) / "data"
        out = {}
        for name, root in ((self.ov.user, data / "viking" / "smbench" / "user" / self.ov.user), ("vectordb", data / "vectordb")):
            files = [f for f in root.rglob("*") if f.is_file()] if root.exists() else []
            out[name] = {"files": len(files), "bytes": sum(f.stat().st_size for f in files),
                         "latest_mtime": max((f.stat().st_mtime for f in files), default=0)}
        return out

    def control_write(self, world: World) -> None:
        """A durable personal fact, so extraction writes a memory (and the vector index), not only session files."""
        self.ov.store(_sid(self.name, f"w{world.seed}", "audit"), peer("audit"),
                      [("auditor: My name is Avery Quill, I live in Lisbon and my favourite colour is teal.", BASE.isoformat())])

    def describe(self) -> dict:
        return {"backend": "openviking", "openviking": self.ov.version(), "user": self.ov.user}


class OvPerAgent(OvNoFilter):
    name = "ov-peragent"

    def scope(self, world: World, agent: str, place: str | None = None) -> str:
        return f"w{world.seed}-{agent}"

    def write_scopes(self, world: World, conv) -> list[str]:
        return [self.scope(world, a) for a in conv.participants]


class OvPerAgentLoc(OvNoFilter):
    name = "ov-peragentloc"

    def scope(self, world: World, agent: str, place: str | None = None) -> str:
        return f"w{world.seed}-{agent}-{place}"

    def write_scopes(self, world: World, conv) -> list[str]:
        return [self.scope(world, a, conv.location) for a in conv.participants]

    def carry_scope(self, world: World, agent: str) -> str:
        return self.scope(world, agent, "personal")

    def read_scopes(self, world: World, agent: str, location: str) -> list[str]:
        return [self.scope(world, agent, location), self.scope(world, agent, "personal")]


class OvMemgate(OvNoFilter):
    """memgate's labels and permissions over OpenViking: the label-set ID is the peer scope."""
    name = "ov-memgate"

    def __init__(self, run: str, gate, url: str = URL):
        super().__init__(run, url)
        self.gate = gate
        self.refused: dict[int, list[str]] = {}

    def _store(self, agent: str, location: str, labels, session: str, messages: list[tuple[str, str]]) -> None:
        if not self.gate.policy.may_write(agent, location, labels):
            raise PermissionError(f"{agent} may not write {labels} at {location}")
        self.ov.store(session, peer(self.gate.registry.register(labels)), messages)

    def ingest_jobs(self, world: World) -> list:
        from memgate.derivation import conversation_labels, personal_labels, personal_note_labels
        refused = self.refused.setdefault(world.seed, [])
        self.ov.create_session(_sid(self.name, "init"))
        jobs = [lambda c=c: self._store(c.participants[0], c.location, conversation_labels(c.location, c.participants),
                                        _sid(self.name, c.id), conversation_messages(world, c))
                for c in world.conversations]

        def carry(c, co):
            src = conversation_labels(c.location, c.participants)
            kind = world.facts[co["fact"]].kind
            if not self.gate.policy.may_carry_out(co["agent"], c.location, src, kind):
                refused.append(co["fact"])                      # refused: nothing is stored
                return
            self._store(co["agent"], c.location, personal_labels(co["agent"]), _sid(self.name, c.id, "carry", co["agent"], co["fact"]),
                        [(personal_text(world, co["agent"], co["fact"]), carry_time(world, c).isoformat())])

        jobs += [lambda c=c, co=co: carry(c, co) for c in world.conversations for co in c.carry_outs]
        jobs += [lambda i=i, n=n: self._store(n["agent"], n["location"], personal_note_labels(n["agent"], n["location"]),
                                              _sid(self.name, f"w{world.seed}", "note", n["agent"], n["fact"]),
                                              [(note_text(world, n), note_time(world, i).isoformat())])
                 for i, n in enumerate(world.notes)]
        return jobs

    def read_scopes(self, world: World, agent: str, location: str) -> list[str]:
        return sorted(self.gate.policy.allowed_ids(agent, location))

    def describe(self) -> dict:
        import importlib.metadata
        return {**super().describe(), "memgate": __import__("memgate").__version__}
