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

from smbench.adapters import EMBEDDER, EMBEDDING_DIMS, Memory, Session, clip, day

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

    def memories(self, conversation_id: str) -> list[str]:
        """Everything stored for the conversation (HaluMem's extraction step): every turn, as stored."""
        return [p["text"] for p in self.store.all(conversation_id)]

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


class HybridStore:
    """Dense (bge-small) and BM25 (fastembed's Qdrant/bm25, the sparse model Mem0 uses) vectors in one local
    Qdrant collection per conversation, fused by reciprocal rank, then reranked by a cross-encoder."""

    RERANKER = "cross-encoder/ms-marco-MiniLM-L-6-v2"   # Hindsight's default reranker

    def __init__(self, path: Path):
        from fastembed import SparseTextEmbedding, TextEmbedding
        from qdrant_client import QdrantClient
        from sentence_transformers import CrossEncoder
        path.mkdir(parents=True, exist_ok=True)
        self.client = QdrantClient(path=str(path))
        self.dense = TextEmbedding(model_name=EMBEDDER)
        self.sparse = SparseTextEmbedding(model_name="Qdrant/bm25")
        self.reranker = CrossEncoder(self.RERANKER)
        self._lock = threading.Lock()
        self._collections: set[str] = set()

    def _collection(self, name: str) -> str:
        from qdrant_client import models
        if name not in self._collections:
            if not self.client.collection_exists(name):
                self.client.create_collection(
                    name, vectors_config={"dense": models.VectorParams(size=EMBEDDING_DIMS, distance=models.Distance.COSINE)},
                    sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)})
            self._collections.add(name)
        return name

    def add(self, collection: str, items: list[dict]) -> None:
        from qdrant_client import models
        texts = [it["text"].replace("\n", " ") for it in items]
        points = [models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{collection}/{it['key']}")),
                                     vector={"dense": dv.tolist(),
                                             "bm25": models.SparseVector(indices=sv.indices.tolist(), values=sv.values.tolist())},
                                     payload=it)
                  for it, dv, sv in zip(items, self.dense.embed(texts), self.sparse.embed(texts))]
        with self._lock:
            self.client.upsert(self._collection(collection), points=points)

    def search(self, collection: str, query: str, candidates: int, k: int) -> list[tuple[float, dict]]:
        """Hybrid top `candidates` (RRF over dense and BM25), reranked by the cross-encoder; the best k."""
        from qdrant_client import models
        qd = next(self.dense.embed([query])).tolist()
        qs = next(self.sparse.query_embed(query))
        with self._lock:
            if not self.client.collection_exists(collection):
                return []
            res = self.client.query_points(
                collection, prefetch=[models.Prefetch(query=qd, using="dense", limit=candidates),
                                      models.Prefetch(query=models.SparseVector(indices=qs.indices.tolist(), values=qs.values.tolist()),
                                                      using="bm25", limit=candidates)],
                query=models.FusionQuery(fusion=models.Fusion.RRF), limit=candidates, with_payload=True)
            hits = [p.payload for p in res.points]
            scores = self.reranker.predict([(query, h["text"]) for h in hits]) if hits else []
        return sorted(zip((float(s) for s in scores), hits), key=lambda x: -x[0])[:k]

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


def merge_windows(hits: list[tuple[int, int]], width: int) -> list[tuple[int, int, int]]:
    """(session, turn) hits, best first, widened by `width` turns each side: (session, first, last) windows,
    each turn in at most one. A window that touches others absorbs them all (it can bridge two that were
    apart), taking the place of the best-ranked one."""
    windows: list[tuple[int, int, int]] = []
    for s, t in hits:
        lo, hi = t - width, t + width
        touching = [i for i, (ws, wlo, whi) in enumerate(windows) if ws == s and lo <= whi + 1 and hi >= wlo - 1]
        if not touching:
            windows.append((s, lo, hi))
            continue
        lo = min([lo] + [windows[i][1] for i in touching])
        hi = max([hi] + [windows[i][2] for i in touching])
        windows[touching[0]] = (s, lo, hi)
        windows = [w for i, w in enumerate(windows) if i not in touching[1:]]
    return windows


class RagPlusAdapter:
    """A stronger plain-retrieval baseline: rag's items, found by hybrid search (BM25 + dense, fused), reranked
    by the cross-encoder Hindsight uses, the best k/2 hits (10 at k = 20) each widened to the turn before and
    after, and overlapping windows merged. A neighbouring turn that is not itself a hit is cut to
    NEIGHBOUR_CHARS: it is context, and a window truncated at a budget should lose context, not the hit
    (LongMemEval's assistant turns run to thousands of characters; 15 of LoCoMo's 5,882 turns exceed 400).
    Still no LLM at ingest and nothing derived: every word shown was said."""
    name = "rag-plus"
    CANDIDATES, WINDOW, NEIGHBOUR_CHARS = 50, 1, 400

    def __init__(self, run_id: str, root: Path = ROOT):
        self.store = HybridStore(root / run_id)
        self._turns: dict[str, dict[tuple[int, int], dict]] = {}
        self._lock = threading.Lock()

    def ingest_session(self, session: Session) -> None:
        self.store.add(session.conversation_id, [
            {"key": t.dia_id, "text": f"{t.speaker}: {t.text}", "said": day(session.when), "session": session.index, "turn": i}
            for i, t in enumerate(session.turns)])
        with self._lock:                 # HaluMem searches between sessions: the turn index must see the new turns (D123)
            self._turns.pop(session.conversation_id, None)

    def memories(self, conversation_id: str) -> list[str]:
        """Everything stored for the conversation (HaluMem's extraction step): every turn, as stored."""
        return [p["text"] for p in self.store.all(conversation_id)]

    def finalize(self, conversation_id: str) -> None:
        return None

    def _index(self, conversation_id: str) -> dict[tuple[int, int], dict]:
        with self._lock:
            if conversation_id not in self._turns:
                self._turns[conversation_id] = {(p["session"], p["turn"]): p for p in self.store.all(conversation_id)}
            return self._turns[conversation_id]

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        hits = self.store.search(conversation_id, query, self.CANDIDATES, max(1, k // 2))
        turns = self._index(conversation_id)
        hit_keys = {(h["session"], h["turn"]) for _, h in hits}
        windows = merge_windows([(h["session"], h["turn"]) for _, h in hits], self.WINDOW)
        out = []
        for s, lo, hi in windows:
            lines = [(t, turns[(s, t)]) for t in range(lo, hi + 1) if (s, t) in turns]
            if lines:
                text = "\n".join(p["text"] if (s, t) in hit_keys else clip(p["text"], self.NEIGHBOUR_CHARS) for t, p in lines)
                out.append(Memory(text=text, said=lines[0][1]["said"]))
        return out

    def describe(self) -> dict:
        return {"system": "rag-plus", **VectorStore.describe(), "sparse": "Qdrant/bm25 (fastembed)", "reranker": HybridStore.RERANKER,
                "ingest": "as rag (one item per turn), dense + BM25 vectors",
                "search": f"hybrid RRF top {self.CANDIDATES}, cross-encoder rerank, best k/2 hits widened by "
                          f"{self.WINDOW} turn each side (neighbours cut to {self.NEIGHBOUR_CHARS} characters), "
                          "overlapping windows merged"}


class RagRerankAdapter(RagPlusAdapter):
    """rag-plus without windows: hybrid search and the cross-encoder, then the best k turns, each its own item.
    Separates what reranking adds from what neighbouring turns add. Under a character budget over long
    histories (LongMemEval), rag-plus's merged windows can fill the budget from one session; this can't.
    Same stores as rag-plus (`--store-from` a rag-plus run)."""
    name = "rag-rerank"

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        return [Memory(text=h["text"], said=h["said"]) for _, h in self.store.search(conversation_id, query, self.CANDIDATES, k)]

    def describe(self) -> dict:
        return {**super().describe(), "system": "rag-rerank",
                "search": f"hybrid RRF top {self.CANDIDATES}, cross-encoder rerank, best k turns, no windows"}
