"""Mem0 (open source) adapter: in-process Memory with local Qdrant and fastembed."""

from __future__ import annotations

import importlib.metadata
import os
import re
from pathlib import Path

os.environ.setdefault("MEM0_TELEMETRY", "false")

import mem0.configs.prompts as _mem0_prompts  # noqa: E402
from mem0 import Memory as Mem0Memory  # noqa: E402

from smbench.adapters import EMBEDDER, EMBEDDING_DIMS, Memory, Session, day  # noqa: E402


# Mem0's extraction prompt anchors relative dates ("yesterday") to a current/observation date. The
# prompt builder accepts one, but the OSS add() never passes it, so it falls back to today's wall
# clock. We supply the session date during each add(), which is what the Mem0 Platform's
# `timestamp` parameter does.
_session_date: str | None = None
_resolve_dates = _mem0_prompts._resolve_dates


def _resolve_session_dates(current_date=None, observation_date=None):
    if _session_date is not None:
        current_date = current_date or _session_date
        observation_date = observation_date or _session_date
    return _resolve_dates(current_date, observation_date)


_mem0_prompts._resolve_dates = _resolve_session_dates


class Mem0Adapter:
    name = "mem0"

    def __init__(self, run_id: str, gateway: str, model: str, root: Path = Path("results/mem0")):
        require_nlp()
        self._speakers: dict[str, tuple[str, str]] = {}
        store = root / run_id
        store.mkdir(parents=True, exist_ok=True)
        self.config = {
            "llm": {"provider": "openai", "config": {
                "model": model, "openai_base_url": gateway, "api_key": "gateway", "temperature": 0.0,
                # Mem0's default of 2000 truncates gpt-oss-120b (reasoning tokens count) on full sessions.
                "max_tokens": int(os.environ.get("SMBENCH_EXTRACT_MAX_TOKENS", "8000"))}},
            "embedder": {"provider": "fastembed", "config": {"model": EMBEDDER}},
            "vector_store": {"provider": "qdrant", "config": {
                "collection_name": "locomo", "path": str(store / "qdrant"), "embedding_model_dims": EMBEDDING_DIMS}},
            "history_db_path": str(store / "history.db"),
        }
        self.memory = Mem0Memory.from_config(self.config)

    def ingest_session(self, session: Session) -> None:
        a, b = session.speakers
        messages = [{"role": "user" if t.speaker == a else "assistant", "content": f"{t.speaker}: {t.text}"}
                    for t in session.turns]
        messages.insert(0, {"role": "user", "content": f"[{session.when_text}] New conversation session between {a} and {b}."})
        # The OSS SDK rejects `timestamp`; the session date reaches extraction via _resolve_session_dates.
        global _session_date
        _session_date = session.when.date().isoformat()
        try:
            self.memory.add(messages, user_id=session.conversation_id,
                            metadata={"session": session.index, "date": session.when_text, "said": day(session.when)})
        finally:
            _session_date = None

    def finalize(self, conversation_id: str) -> None:
        return None

    def _names(self, conversation_id: str) -> tuple[str, str]:
        if conversation_id not in self._speakers and not conversation_id.startswith("conv-"):
            return ("User", "Assistant")                 # not LoCoMo (LongMemEval): the roles are the speakers
        if conversation_id not in self._speakers:
            from smbench.locomo import data
            conv = next(s for s in data.load() if s["sample_id"] == conversation_id)["conversation"]
            self._speakers[conversation_id] = (conv["speaker_a"], conv["speaker_b"])
        return self._speakers[conversation_id]

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        a, b = self._names(conversation_id)
        res = self.memory.search(query, top_k=k, filters={"user_id": conversation_id})
        out = []
        for r in res.get("results", []):
            md = r.get("metadata") or {}
            # Speaker A was sent as "user" and B as "assistant" (ingest_session); Mem0 writes some memories
            # about "User" or "Assistant", so the names it was given are put back.
            text = re.sub(r"\bAssistant\b", b, re.sub(r"\bUser\b", a, r["memory"]))
            out.append(Memory(text=text, said=md.get("said") or _said_from_text(md.get("date"))))
        return out

    def memories(self, conversation_id: str) -> list[str]:
        """Every memory Mem0 holds for the conversation (HaluMem's extraction step)."""
        res = self.memory.get_all(filters={"user_id": conversation_id}, top_k=100_000)
        return [r["memory"] for r in res.get("results", [])]

    def describe(self) -> dict:
        return {"system": "mem0", "mem0ai": importlib.metadata.version("mem0ai"),
                "fastembed": importlib.metadata.version("fastembed"), "embedder": EMBEDDER,
                "ingest": "one add() per session (speaker A as user, B as assistant; names kept in text); "
                          "extraction's current/observation date set to the session date (as the Platform's timestamp does)",
                "llm_max_tokens": int(os.environ.get("SMBENCH_EXTRACT_MAX_TOKENS", "8000")), "nlp": f"spacy {importlib.metadata.version('spacy')} + en_core_web_sm "
                                                f"{importlib.metadata.version('en-core-web-sm')} (entity linking, BM25 lemmas)",
                "search": "search top_k=k filtered by user_id=conversation; 'User'/'Assistant' in a memory rendered as "
                          "the speaker sent in that role"}


def require_nlp() -> None:
    """Mem0 runs entity extraction and linking, and lemmatises text for BM25, only when spaCy and its
    English model load; without them it silently runs a reduced pipeline. Refuse to run that way."""
    try:
        import spacy
        spacy.load("en_core_web_sm", disable=["ner", "parser"])
    except Exception as e:      # ImportError, or OSError for a missing model
        raise RuntimeError("Mem0 needs its NLP extra: pip install 'mem0ai[nlp]' and the en_core_web_sm model") from e


def _said_from_text(text: str | None) -> str | None:
    """A session date as stored before 2026-10-04 (the dataset's own date text): LoCoMo's or LongMemEval's form."""
    if not text:
        return None
    from datetime import datetime
    for fmt in ("%I:%M %p on %d %B, %Y", "%Y/%m/%d (%a) %H:%M"):
        try:
            return day(datetime.strptime(text.strip(), fmt))
        except ValueError:
            pass
    return None
