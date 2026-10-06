"""Memory-system adapters. Each one stores LoCoMo sessions and returns memories for a query.

Every adapter sends its LLM traffic through the ALCF gateway and uses the same local
embedder (BAAI/bge-small-en-v1.5), so the memory system is the only thing that varies.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

EMBEDDER = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIMS = 384


@dataclass
class Turn:
    speaker: str
    text: str
    dia_id: str


@dataclass
class Session:
    conversation_id: str
    index: int
    when: datetime
    when_text: str
    speakers: tuple[str, str]
    turns: list[Turn]

    def transcript(self) -> str:
        lines = [f"Conversation between {self.speakers[0]} and {self.speakers[1]}, session {self.index}, {self.when_text}."]
        lines += [f"{t.speaker}: {t.text}" for t in self.turns]
        return "\n".join(lines)


def day(d: datetime | str | None) -> str | None:
    """A date as "8 May 2023", the one form every system's dates are rendered in."""
    if d is None or d == "":
        return None
    if isinstance(d, str):
        d = datetime.fromisoformat(d.replace("Z", "+00:00"))
    return f"{d.day} {d:%B %Y}"


def period(start: datetime | str | None, end: datetime | str | None = None) -> str | None:
    """An event's time as precisely as the system gave it: a day, "May 2022", "2022", or a range."""
    if not start:
        return day(end) if end else None
    s = datetime.fromisoformat(start.replace("Z", "+00:00")) if isinstance(start, str) else start
    e = (datetime.fromisoformat(end.replace("Z", "+00:00")) if isinstance(end, str) else end) if end else None
    if e is None or e.date() == s.date():
        return day(s)
    if (s.month, s.day, e.month, e.day) == (1, 1, 12, 31) and s.year == e.year:
        return str(s.year)
    if s.day == 1 and (s.year, s.month) == (e.year, e.month) and (e + timedelta(days=1)).month != e.month:
        return f"{s:%B %Y}"
    return f"{day(s)} to {day(e)}"


@dataclass
class Memory:
    """One retrieved memory. `said` is when what it records was said (the session it came from, as the
    system reports it or as the harness attached it); `event` is when the thing it describes happened,
    only for systems that work that out. Both are rendered the same way for every system."""
    text: str
    said: str | None = None
    event: str | None = None

    def render(self) -> str:
        parts = [f"said {self.said}"] * bool(self.said) + [f"event {self.event}"] * bool(self.event)
        return f"[{'; '.join(parts)}] {self.text}" if parts else self.text


class MemoryAdapter(Protocol):
    name: str

    def ingest_session(self, session: Session) -> None: ...

    def finalize(self, conversation_id: str) -> None:
        """Block until background processing (extraction, consolidation) has finished."""

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]: ...

    def describe(self) -> dict:
        """Versions and settings recorded with each run."""


def load_adapter(name: str, run_id: str, gateway: str, model: str) -> MemoryAdapter:
    if name == "hindsight":
        from smbench.adapters.hindsight import HindsightAdapter
        return HindsightAdapter(run_id=run_id)
    if name == "mem0":
        from smbench.adapters.mem0 import Mem0Adapter
        return Mem0Adapter(run_id=run_id, gateway=gateway, model=model)
    if name in ("memgate", "memgate-nofilter"):
        from smbench.adapters.memgate import MemgateAdapter
        return MemgateAdapter(run_id=run_id, filtered=name == "memgate")
    if name == "everos":
        from smbench.adapters.everos import EverOSAdapter
        return EverOSAdapter(run_id=run_id)
    if name == "openviking":
        from smbench.adapters.openviking import OpenVikingAdapter
        return OpenVikingAdapter(run_id=run_id)
    if name == "falda":
        from smbench.adapters.falda import FaldaAdapter
        return FaldaAdapter(run_id)
    if name == "openviking-roles":
        from smbench.adapters.openviking import OpenVikingAdapter
        return OpenVikingAdapter(run_id=run_id, roles=True)
    if name == "rag":
        from smbench.adapters.rag import RagAdapter
        return RagAdapter(run_id=run_id)
    if name == "rag-plus":
        from smbench.adapters.rag import RagPlusAdapter
        return RagPlusAdapter(run_id=run_id)
    if name == "rag-rerank":
        from smbench.adapters.rag import RagRerankAdapter
        return RagRerankAdapter(run_id)
    if name == "fullcontext":
        from smbench.adapters.rag import FullContextAdapter
        return FullContextAdapter(run_id=run_id)
    raise ValueError(f"unknown system {name!r}")


def clip(text: str, limit: int) -> str:
    """`text` cut to at most `limit` characters at a word boundary, marked "…"."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    return (cut[:space] if space > len(cut) // 2 else cut) + "…"


_DATE_PREFIX = re.compile(r"^\[[^\]\n]*\] ?")


def content_len(text: str) -> int:
    """Length of a rendered memory without the "[said …; event …]" prefix the harness adds (`Memory.render`)."""
    m = _DATE_PREFIX.match(text)
    return len(text) - (m.end() if m else 0)


def fit_budget(texts: list[str], budget: int, min_tail: int = 200, size=len) -> list[str]:
    """Rendered memories in rank order filling exactly `budget` characters: whole items while they fit, then
    the next one truncated at a word boundary (marked "…") if at least `min_tail` characters remain (or if
    nothing fits whole). Never over the budget, so systems whose items are large (an EverOS episode is about
    1,900 characters) get as much text as systems with small ones, not one item fewer. `size=content_len`
    counts content only, so the date prefixes (13–20% of a fact list, 1–4% of windows and episodes) don't
    count against the budget (D65)."""
    out, used = [], 0
    for t in texts:
        room = budget - used
        if room <= 0:
            break
        if size(t) <= room:
            out.append(t)
            used += size(t)
            continue
        if room >= min_tail or not out:
            out.append(clip(t, room + len(t) - size(t)))
        break
    return out
