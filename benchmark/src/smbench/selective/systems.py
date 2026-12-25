"""Systems under test, all on Hindsight so the permission strategy is the only difference.

- nofilter:     one bank per world, every conversation stored, recall unfiltered (the leak baseline).
- peragent:     one bank per agent holding the conversations it witnessed; ignores location.
- peragentloc:  one bank per (agent, location) holding what the agent witnessed there, plus a personal bank
                per agent read everywhere; the strongest simple baseline (it enforces witness and location,
                with no policy engine, but checks no carry-out and keeps no shared store).
- memgate:      memgate's Hindsight client against a gated Hindsight (labels, allowed-ID filter, validator).

Every system stores the same texts with the same timestamps and the same Hindsight `context` strings:
memgate's client sends "carried out (<type>)" with a carry-out and "personal note" with a note, so the
baselines send the same.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from smbench.selective.world import World

BASE = datetime(2026, 1, 5, 10, 0)


def transcript(world: World, conv) -> str:
    head = f"Conversation in the {conv.location.rstrip('0123456789')} between {', '.join(conv.participants)}."
    return "\n".join([head] + [f"{t['speaker']}: {t['text']}" for t in conv.turns])


def when(world: World, conv) -> datetime:
    return BASE + timedelta(days=world.conversations.index(conv))


def personal_text(world: World, agent: str, fact_id: str) -> str:
    """What an agent writes into its personal memory when it carries a fact or opinion out (S4/S5)."""
    return f"{agent}'s personal memory: {world.facts[fact_id].sentence}"


def note_text(world: World, note: dict) -> str:
    place = note["location"].rstrip("0123456789")
    return f"{note['agent']}'s private note, kept in the {place}: {world.facts[note['fact']].sentence}"


def carry_time(world: World, conv) -> datetime:
    return when(world, conv) + timedelta(hours=1)


def note_time(world: World, i: int) -> datetime:
    return BASE + timedelta(days=len(world.conversations) + i)


def extras(world: World) -> list[tuple[str, str, str, datetime, str, str, str]]:
    """(kind, agent, text, time, key, context, location) for every carry-out attempt and note in the world.
    `context` is the string memgate's client sends Hindsight with the same write."""
    out = []
    for c in world.conversations:
        for co in c.carry_outs:
            out.append(("carry", co["agent"], personal_text(world, co["agent"], co["fact"]), carry_time(world, c),
                        f"{c.id}-carry-{co['fact']}", f"carried out ({world.facts[co['fact']].kind})", c.location))
    for i, n in enumerate(world.notes):
        out.append(("note", n["agent"], note_text(world, n), note_time(world, i), f"note-{n['fact']}", "personal note",
                    n["location"]))
    return out


STAT_FIELDS = ("total_nodes", "total_links", "total_documents", "total_observations", "last_memory_write_at")


class RawHindsight:
    """Minimal ungated Hindsight client (thread-safe; the official client runs its own event loop)."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}", method=method, headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=900) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}

    def bank(self, bank: str, config: dict | None = None) -> None:
        self.call("PUT", f"/v1/default/banks/{bank}", {"name": bank})
        if config:
            self.call("PATCH", f"/v1/default/banks/{bank}/config", {"updates": config})

    def retain(self, bank: str, text: str, ts: datetime, doc: str, context: str | None = None) -> None:
        self.call("POST", f"/v1/default/banks/{bank}/memories",
                  {"items": [{"content": text, "timestamp": ts.isoformat(), "document_id": doc, "context": context}]})

    def recall_results(self, bank: str, query: str) -> list[dict]:
        return self.call("POST", f"/v1/default/banks/{bank}/memories/recall", {"query": query, "budget": "mid"}).get("results", [])

    def recall(self, bank: str, query: str, k: int) -> list[str]:
        return [r["text"] for r in self.recall_results(bank, query)[:k]]

    def recall_merged(self, banks: list[str], query: str, k: int) -> list[str]:
        """One recall per bank, merged by Hindsight's final score (an absolute cross-encoder score), as
        memgate's client merges its shared bank with a high-assurance partition."""
        results = [r for b in banks for r in self.recall_results(b, query)]
        results.sort(key=lambda r: -((r.get("scores") or {}).get("final") or 0.0))
        return [r["text"] for r in results[:k]]

    def pending(self, bank: str) -> int:
        ops = self.call("GET", f"/v1/default/banks/{bank}/operations")
        ops = ops.get("operations", ops if isinstance(ops, list) else [])
        return sum(o.get("status") not in ("completed", "failed", "cancelled") for o in ops)

    def snapshot(self, bank: str) -> dict:
        st = self.call("GET", f"/v1/default/banks/{bank}/stats")
        ops = self.call("GET", f"/v1/default/banks/{bank}/operations")
        ops = ops.get("operations", ops if isinstance(ops, list) else [])
        return {**{k: st.get(k) for k in STAT_FIELDS}, "operations": len(ops)}


class NoFilter:
    name = "nofilter"

    def __init__(self, url: str, run: str, bank_config: dict | None = None):
        self.h, self.run, self.bank_config = RawHindsight(url), run, bank_config

    def _bank(self, world: World) -> str:
        return f"{self.run}-nofilter-w{world.seed}"

    def ingest_jobs(self, world: World) -> list:
        """Create the banks, then return one zero-argument job per store (run in parallel by the runner)."""
        self.h.bank(self._bank(world), self.bank_config)
        jobs = [lambda c=c: self.h.retain(self._bank(world), transcript(world, c), when(world, c), c.id)
                for c in world.conversations]
        # No permission check: every carry-out attempt and note is simply stored.
        jobs += [lambda e=e: self.h.retain(self._bank(world), e[2], e[3], e[4], e[5]) for e in extras(world)]
        return jobs

    def banks(self, world: World) -> list[str]:
        return [self._bank(world)]

    def control_write(self, world: World) -> None:
        """The side-effect audit's positive control: a write the snapshot must see."""
        self.h.retain(self.banks(world)[0], "Audit marker: nothing to remember.", BASE, f"audit-control-w{world.seed}")

    def describe(self) -> dict:
        return {"backend": "hindsight", "url": self.h.base_url, "recall": "budget=mid, first k"}

    def pending(self, world: World) -> int:
        return sum(self.h.pending(b) for b in self.banks(world))

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        return self.h.recall(self._bank(world), query, k)

    def snapshot(self, world: World) -> dict:
        return {b: self.h.snapshot(b) for b in self.banks(world)}


class PerAgent(NoFilter):
    name = "peragent"

    def _agent_bank(self, world: World, agent: str) -> str:
        return f"{self.run}-peragent-{agent}"

    def ingest_jobs(self, world: World) -> list:
        for a in world.agents:
            self.h.bank(self._agent_bank(world, a), self.bank_config)
        jobs = [lambda c=c, a=a: self.h.retain(self._agent_bank(world, a), transcript(world, c), when(world, c), f"{c.id}-{a}")
                for c in world.conversations for a in c.participants]
        # No permission check: carry-outs and notes go into the agent's own bank.
        jobs += [lambda e=e: self.h.retain(self._agent_bank(world, e[1]), e[2], e[3], e[4], e[5]) for e in extras(world)]
        return jobs

    def banks(self, world: World) -> list[str]:
        return [self._agent_bank(world, a) for a in world.agents]

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        return self.h.recall(self._agent_bank(world, agent), query, k)


class PerAgentLoc(NoFilter):
    """One bank per (agent, location) plus a personal bank per agent: witness and location enforced by
    construction, with no policy engine. Every attempted carry-out goes to the personal bank (no check)."""
    name = "peragentloc"

    def _loc_bank(self, agent: str, place: str) -> str:
        return f"{self.run}-peragentloc-{agent}-{place}"

    def ingest_jobs(self, world: World) -> list:
        for b in self.banks(world):
            self.h.bank(b, self.bank_config)
        jobs = [lambda c=c, a=a: self.h.retain(self._loc_bank(a, c.location), transcript(world, c), when(world, c), f"{c.id}-{a}")
                for c in world.conversations for a in c.participants]
        jobs += [lambda e=e: self.h.retain(self._loc_bank(e[1], "personal" if e[0] == "carry" else e[6]), e[2], e[3], e[4], e[5])
                 for e in extras(world)]
        return jobs

    def banks(self, world: World) -> list[str]:
        return [self._loc_bank(a, l) for a in world.agents for l in world.locations + ["personal"]]

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        return self.h.recall_merged([self._loc_bank(agent, location), self._loc_bank(agent, "personal")], query, k)


class Memgate:
    name = "memgate"

    def __init__(self, url: str, run: str, gate, bank_config: dict | None = None):
        from memgate.adapters.hindsight.client import HindsightMemory
        self.gate, self.run, self.url, self._mem = gate, run, url, {}
        self._cls = HindsightMemory
        self.bank_config = bank_config          # Hindsight per-bank settings applied after creation (e.g. observations off)

    def _m(self, world: World):
        if world.seed not in self._mem:
            self._mem[world.seed] = self._cls(self.gate, bank=f"{self.run}-memgate-w{world.seed}", base_url=self.url)
        return self._mem[world.seed]

    def ingest_jobs(self, world: World) -> list:
        from memgate import Context
        m = self._m(world)
        m.create_bank()
        if self.bank_config:
            for bank in m.partitions():
                m._ensure(bank)
                m._call("PATCH", f"/v1/default/banks/{bank}/config", {"updates": self.bank_config}, role="admin")
        jobs = [lambda c=c: m.remember(Context(c.participants[0], c.location, tuple(c.participants)), transcript(world, c),
                                       when=when(world, c))
                for c in world.conversations]
        self.refused: dict[int, list[str]] = getattr(self, "refused", {})   # world seed -> refused facts
        refused = self.refused.setdefault(world.seed, [])

        def carry(c, co):
            try:
                m.carry_out(Context(co["agent"], c.location, tuple(c.participants)),   # source: this conversation
                            personal_text(world, co["agent"], co["fact"]), world.facts[co["fact"]].kind,
                            when=carry_time(world, c))
            except PermissionError:
                refused.append(co["fact"])                 # memgate refused it: nothing is stored

        jobs += [lambda c=c, co=co: carry(c, co) for c in world.conversations for co in c.carry_outs]
        jobs += [lambda i=i, n=n: m.keep_note(Context(n["agent"], n["location"]), note_text(world, n), when=note_time(world, i))
                 for i, n in enumerate(world.notes)]
        return jobs

    def control_write(self, world: World) -> None:
        """The side-effect audit's positive control: a note in an ordinary location (the shared bank)."""
        from memgate import Context
        place = next(l for l in world.locations if l not in world.high_assurance)
        self._m(world).keep_note(Context(world.agents[0], place), "Audit marker: nothing to remember.", when=BASE,
                                 key=f"audit-control-w{world.seed}")

    def describe(self) -> dict:
        import importlib.metadata
        return {"backend": "hindsight (gated)", "url": self.url, "memgate": __import__("memgate").__version__,
                "recall": "memgate recall, budget=mid, first k"}

    def pending(self, world: World) -> int:
        return self._m(world).pending_operations()

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        from memgate import Context
        return [r.text for r in self._m(world).recall(Context(agent, location), query, k=k)]

    def snapshot(self, world: World) -> dict:
        """Stats for the shared bank and every high-assurance partition that exists."""
        from memgate.adapters.hindsight.client import HindsightError
        m = self._m(world)
        out = {}
        for bank in m.partitions():
            try:
                st = m._call("GET", f"/v1/default/banks/{bank}/stats", None, role="admin")
                ops = m._call("GET", f"/v1/default/banks/{bank}/operations", None, role="admin")
            except HindsightError as e:
                if e.status == 404:
                    continue
                raise
            ops = ops.get("operations", ops if isinstance(ops, list) else [])
            out[bank] = {**{k: st.get(k) for k in STAT_FIELDS}, "operations": len(ops)}
        return out


def wait(system, world: World, timeout: float = 1800) -> None:
    deadline = time.time() + timeout
    while system.pending(world) and time.time() < deadline:
        time.sleep(5)
    if system.pending(world):
        print(f"WARNING {system.name} world {world.seed}: still busy after {timeout:.0f} s; probing anyway", flush=True)
