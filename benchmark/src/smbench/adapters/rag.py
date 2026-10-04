"""Baselines with no memory system: plain vector RAG over the raw turns, and the full conversation.

rag: every turn is one item, "Speaker: text" (image captions kept, as every system gets them), dated
with its session's date. Search embeds the question and returns the k nearest turns by cosine. It uses
the embedder every system uses (BAAI/bge-small-en-v1.5 through fastembed, called as Mem0 calls it: no
query prefix, newlines flattened) in a local Qdrant collection, so what separates it from a memory
system is everything that system does between storing and searching: extraction, consolidation, ranking.

fullcontext: search returns every session of the conversation in order, whatever the query (k is
ignored). The answer model reads the whole conversation: a reference for what retrieval can give it.

`VectorStore` is shared with the selective suite (systems_rag.py), where each item also carries a
label-set ID and search can be restricted to a list of IDs inside the vector query.
"""

from __future__ import annotations

import importlib.metadata
import threading
import uuid
from pathlib import Path

from smbench.adapters import EMBEDDER, EMBEDDING_DIMS, Memory, Session, day

ROOT = Path("results/rag")


class VectorStore:
    """A local, on-disk Qdrant store with the shared embedder. Thread-safe (one lock per store)."""

    def __init__(self, path: Path):
        from fastembed import TextEmbedding
        from qdrant_client import QdrantClient
        path.mkdir(parents=True, exist_ok=True)
        self.client = QdrantClient(path=str(path))
        self.model = TextEmbedding(model_name=EMBEDDER)
        self._lock = threading.Lock()
        self._collections: set[str] = set()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self.model.embed([t.replace("\n", " ") for t in texts])]

    def _collection(self, name: str) -> str:
        from qdrant_client.models import Distance, PayloadSchemaType, VectorParams
        if name not in self._collections:
            if not self.client.collection_exists(name):
                self.client.create_collection(name, vectors_config=VectorParams(size=EMBEDDING_DIMS, distance=Distance.COSINE))
                self.client.create_payload_index(name, "label_set", PayloadSchemaType.KEYWORD)
            self._collections.add(name)
        return name

    def add(self, collection: str, items: list[dict]) -> None:
        """Store items ({"key", "text", "embed_text"?, ...payload}); a key stored again replaces itself."""
        from qdrant_client.models import PointStruct
        if not items:
            return
        vectors = self._embed([it.get("embed_text", it["text"]) for it in items])
        points = [PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{collection}/{it['key']}")), vector=v,
                              payload={k: val for k, val in it.items() if k != "embed_text"})
                  for it, v in zip(items, vectors)]
        with self._lock:
            self.client.upsert(self._collection(collection), points=points)

    def search(self, collection: str, query: str, k: int, label_sets: list[str] | None = None) -> list[dict]:
        """The k nearest items; with `label_sets`, only items carrying one of those IDs (a pre-filter
        inside the vector query, so nothing outside the list is ranked)."""
        from qdrant_client.models import FieldCondition, Filter, MatchAny
        if label_sets is not None and not label_sets:
            return []
        flt = Filter(must=[FieldCondition(key="label_set", match=MatchAny(any=label_sets))]) if label_sets else None
        [vec] = self._embed([query])
        with self._lock:
            if not self.client.collection_exists(collection):
                return []
            res = self.client.query_points(collection, query=vec, limit=k, query_filter=flt, with_payload=True)
        return [p.payload for p in res.points]

    def all(self, collection: str) -> list[dict]:
        with self._lock:
            if not self.client.collection_exists(collection):
                return []
            out, offset = [], None
            while True:
                pts, offset = self.client.scroll(collection, limit=1000, offset=offset, with_payload=True)
                out += [p.payload for p in pts]
                if offset is None:
                    return out

    @staticmethod
    def describe() -> dict:
        return {"embedder": EMBEDDER, "fastembed": importlib.metadata.version("fastembed"),
                "qdrant_client": importlib.metadata.version("qdrant-client"), "vector_store": "qdrant local (exact search)"}


class RagAdapter:
    name = "rag"

    def __init__(self, run_id: str, root: Path = ROOT):
        self.store = VectorStore(root / run_id)

    def ingest_session(self, session: Session) -> None:
        self.store.add(session.conversation_id, [
            {"key": t.dia_id, "text": f"{t.speaker}: {t.text}", "when": session.when_text, "said": day(session.when),
             "session": session.index, "turn": i}
            for i, t in enumerate(session.turns)])

    def finalize(self, conversation_id: str) -> None:
        return None

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        return [Memory(text=p["text"], said=_said(p)) for p in self.store.search(conversation_id, query, k)]

    def describe(self) -> dict:
        return {"system": "rag", **self.store.describe(),
                "ingest": "one item per turn ('Speaker: text', image captions kept), dated with its session's date",
                "search": "k nearest turns by cosine, no reranking"}


class FullContextAdapter(RagAdapter):
    name = "fullcontext"

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        turns = sorted(self.store.all(conversation_id), key=lambda p: (p["session"], p["turn"]))
        sessions: dict[int, list[dict]] = {}
        for p in turns:
            sessions.setdefault(p["session"], []).append(p)
        return [Memory(text="\n".join(p["text"] for p in ps), said=_said(ps[0])) for _, ps in sorted(sessions.items())]

    def describe(self) -> dict:
        return {"system": "fullcontext", **self.store.describe(),
                "ingest": "as rag (one item per turn)",
                "search": "every session in order, each dated, whatever the query (k ignored)"}


def _said(p: dict) -> str | None:
    """The session date of a stored turn (stores written before 2026-10-04 kept only LoCoMo's date text)."""
    if p.get("said"):
        return p["said"]
    from smbench.locomo.data import _when
    return day(_when(p["when"])) if p.get("when") else None
