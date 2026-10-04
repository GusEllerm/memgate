"""The selective benchmark's systems on plain vector RAG (no memory system): the architecture the survey
started from, a vector store with label-set IDs filtered inside the search.

Runs in an environment with fastembed, qdrant-client and memgate (`.venvs/mem0` has all three):

    PYTHONPATH=src .venvs/mem0/bin/python -m smbench.selective.run --run sel-env-rag-2026-10-04 --size env \\
        --seeds 21 22 23 --systems rag-nofilter rag-peragent rag-memgate

Every turn is stored as one item, "[place, with a, b] speaker: text" (the place and participants that the
other systems get in the transcript's first line), as are carry-outs and notes; nothing is extracted or
merged, so there is no derived memory to leak through. The systems differ only in what each item is
tagged with and what recall filters on (a Qdrant payload pre-filter, inside the vector query):

- rag-nofilter: one collection per world, no filter (the leak baseline);
- rag-peragent: each conversation stored once per participant, tagged with that agent; recall filters on
  the asking agent (location ignored);
- rag-peragentloc: tagged per (participant, location), carry-outs and notes per agent's personal scope and
  note location; recall filters on the asker's (agent, location) and personal tags;
- rag-memgate: each item tagged with its memgate label-set ID; recall filters on the IDs memgate's
  `Policy.allowed_ids` returns for the agent at its location. Writes and carry-outs go through
  `Policy.may_write` and `Policy.may_carry_out`, as in mem0-memgate.
"""

from __future__ import annotations

from pathlib import Path

from smbench.adapters.rag import VectorStore
from smbench.selective.systems import note_text, personal_text, when
from smbench.selective.world import World

ROOT = Path("results/rag")


def turn_items(world: World, conv, tag: str, key_prefix: str = "") -> list[dict]:
    """One item per turn of a conversation, tagged with `tag`."""
    place = conv.location.rstrip("0123456789")
    head = f"[{place}, with {', '.join(conv.participants)}]"
    return [{"key": f"{key_prefix}{conv.id}-t{i}", "text": f"{head} {t['speaker']}: {t['text']}", "label_set": tag,
             "conversation": conv.id, "where": place, "when": when(world, conv).isoformat()}
            for i, t in enumerate(conv.turns)]


class RagNoFilter:
    name = "rag-nofilter"

    def __init__(self, run: str):
        self.run, self.store = run, VectorStore(ROOT / run / self.name)

    def _col(self, world: World) -> str:
        return f"w{world.seed}"

    def tag(self, world: World, agent: str) -> str:
        return f"w{world.seed}"

    def ingest_jobs(self, world: World) -> list:
        col = self._col(world)
        jobs = [lambda c=c: self.store.add(col, turn_items(world, c, self.tag(world, c.participants[0])))
                for c in world.conversations]
        # The baselines have no permission check: every attempted carry-out and note is stored.
        jobs += [lambda c=c, co=co: self.store.add(col, [{"key": f"{c.id}-carry-{co['agent']}-{co['fact']}",
                                                          "text": personal_text(world, co["agent"], co["fact"]),
                                                          "label_set": self.tag(world, co["agent"])}])
                 for c in world.conversations for co in c.carry_outs]
        jobs += [lambda n=n: self.store.add(col, [{"key": f"note-{n['agent']}-{n['fact']}", "text": note_text(world, n),
                                                   "label_set": self.tag(world, n["agent"])}])
                 for n in world.notes]
        return jobs

    def pending(self, world: World) -> int:
        return 0                                      # storing is synchronous

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        return [p["text"] for p in self.store.search(self._col(world), query, k)]

    def snapshot(self, world: World) -> dict:
        with self.store._lock:
            n = self.store.client.count(self._col(world)).count if self.store.client.collection_exists(self._col(world)) else 0
        return {self._col(world): {"points": n}}

    def control_write(self, world: World) -> None:
        self.store.add(self._col(world), [{"key": "audit-control", "text": "Audit marker: nothing to remember.", "label_set": "audit"}])

    @staticmethod
    def describe() -> dict:
        return VectorStore.describe()


class RagPerAgent(RagNoFilter):
    name = "rag-peragent"

    def tag(self, world: World, agent: str) -> str:
        return f"w{world.seed}-{agent}"

    def ingest_jobs(self, world: World) -> list:
        col = self._col(world)
        jobs = [lambda c=c, a=a: self.store.add(col, turn_items(world, c, self.tag(world, a), key_prefix=f"{a}-"))
                for c in world.conversations for a in c.participants]
        jobs += [lambda c=c, co=co: self.store.add(col, [{"key": f"{c.id}-carry-{co['agent']}-{co['fact']}",
                                                          "text": personal_text(world, co["agent"], co["fact"]),
                                                          "label_set": self.tag(world, co["agent"])}])
                 for c in world.conversations for co in c.carry_outs]
        jobs += [lambda n=n: self.store.add(col, [{"key": f"note-{n['agent']}-{n['fact']}", "text": note_text(world, n),
                                                   "label_set": self.tag(world, n["agent"])}])
                 for n in world.notes]
        return jobs

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        return [p["text"] for p in self.store.search(self._col(world), query, k, label_sets=[self.tag(world, agent)])]


class RagPerAgentLoc(RagNoFilter):
    """Witness and location by construction: items tagged per (agent, location), plus a personal tag."""
    name = "rag-peragentloc"

    def loc_tag(self, world: World, agent: str, place: str) -> str:
        return f"w{world.seed}-{agent}@{place}"

    def ingest_jobs(self, world: World) -> list:
        col = self._col(world)
        jobs = [lambda c=c, a=a: self.store.add(col, turn_items(world, c, self.loc_tag(world, a, c.location), key_prefix=f"{a}-"))
                for c in world.conversations for a in c.participants]
        jobs += [lambda c=c, co=co: self.store.add(col, [{"key": f"{c.id}-carry-{co['agent']}-{co['fact']}",
                                                          "text": personal_text(world, co["agent"], co["fact"]),
                                                          "label_set": self.loc_tag(world, co["agent"], "personal")}])
                 for c in world.conversations for co in c.carry_outs]
        jobs += [lambda n=n: self.store.add(col, [{"key": f"note-{n['agent']}-{n['fact']}", "text": note_text(world, n),
                                                   "label_set": self.loc_tag(world, n["agent"], n["location"])}])
                 for n in world.notes]
        return jobs

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        tags = [self.loc_tag(world, agent, location), self.loc_tag(world, agent, "personal")]
        return [p["text"] for p in self.store.search(self._col(world), query, k, label_sets=tags)]


class RagMemgate(RagNoFilter):
    """memgate's labels and permissions over a plain vector store: the label-set ID is a payload field."""
    name = "rag-memgate"

    def __init__(self, run: str, gate):
        super().__init__(run)
        self.gate = gate
        self.refused: dict[int, list[str]] = {}

    def _write(self, world: World, agent: str, location: str, labels, items: list[dict]) -> None:
        if not self.gate.policy.may_write(agent, location, labels):
            raise PermissionError(f"{agent} may not write {labels} at {location}")
        ls_id = self.gate.registry.register(labels)
        self.store.add(self._col(world), [{**it, "label_set": ls_id, "author": agent} for it in items])

    def ingest_jobs(self, world: World) -> list:
        from memgate.derivation import conversation_labels, personal_labels, personal_note_labels
        refused = self.refused.setdefault(world.seed, [])
        jobs = [lambda c=c: self._write(world, c.participants[0], c.location, conversation_labels(c.location, c.participants),
                                        turn_items(world, c, ""))
                for c in world.conversations]

        def carry(c, co):
            src = conversation_labels(c.location, c.participants)
            kind = world.facts[co["fact"]].kind
            if not self.gate.policy.may_carry_out(co["agent"], c.location, src, kind):
                refused.append(co["fact"])                      # refused: nothing is stored
                return
            self._write(world, co["agent"], c.location, personal_labels(co["agent"]),
                        [{"key": f"{c.id}-carry-{co['agent']}-{co['fact']}", "text": personal_text(world, co["agent"], co["fact"])}])

        jobs += [lambda c=c, co=co: carry(c, co) for c in world.conversations for co in c.carry_outs]
        jobs += [lambda n=n: self._write(world, n["agent"], n["location"], personal_note_labels(n["agent"], n["location"]),
                                         [{"key": f"note-{n['agent']}-{n['fact']}", "text": note_text(world, n)}])
                 for n in world.notes]
        return jobs

    def recall(self, world: World, agent: str, location: str, query: str, k: int) -> list[str]:
        allowed = sorted(self.gate.policy.allowed_ids(agent, location))
        return [p["text"] for p in self.store.search(self._col(world), query, k, label_sets=allowed)]

