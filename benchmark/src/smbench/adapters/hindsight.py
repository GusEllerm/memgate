"""Hindsight adapter: talks to a running hindsight-api server (see scripts/serve_hindsight.sh)."""

from __future__ import annotations

import importlib.metadata
import json
import os
import threading
import time
import urllib.request
from datetime import datetime

from hindsight_client import Hindsight

from smbench.adapters import Memory, Session, day, period


class HindsightAdapter:
    name = "hindsight"

    def __init__(self, run_id: str, base_url: str | None = None):
        self.base_url = base_url or os.environ.get("HINDSIGHT_URL", "http://127.0.0.1:8888")
        self._local = threading.local()
        self.run_id = run_id
        self._banks: set[str] = set()
        self._bank_lock = threading.Lock()
        self.op_status: dict[str, dict[str, int]] = {}      # conversation -> operation status counts at finalize

    @property
    def client(self) -> Hindsight:
        # The client drives its own event loop, so each worker thread needs its own instance.
        if not hasattr(self._local, "client"):
            self._local.client = Hindsight(base_url=self.base_url, timeout=3600)   # a BEAM session's retain can take over 15 minutes (D133)
        return self._local.client

    def _bank(self, conversation_id: str) -> str:
        bank = f"{self.run_id}-{conversation_id}"
        if bank not in self._banks:
            with self._bank_lock:
                if bank not in self._banks:
                    self.client.create_bank(bank_id=bank, name=bank)
                    self._banks.add(bank)
        return bank

    def ingest_session(self, session: Session) -> None:
        self.client.retain(
            bank_id=self._bank(session.conversation_id),
            content=session.transcript(),
            timestamp=session.when,
            context=f"Conversation between {session.speakers[0]} and {session.speakers[1]}",
            document_id=f"{session.conversation_id}-s{session.index}",
        )

    def _operations(self, bank: str) -> list[dict]:
        with urllib.request.urlopen(f"{self.base_url}/v1/default/banks/{bank}/operations", timeout=60) as r:
            data = json.loads(r.read())
        return data.get("operations", data if isinstance(data, list) else [])

    def finalize(self, conversation_id: str) -> None:
        bank = self._bank(conversation_id)
        while True:
            # Hindsight reports "pending" and "processing"; anything not finished counts as pending.
            ops = self._operations(bank)
            pending = [o for o in ops if o.get("status") not in ("completed", "failed", "cancelled")]
            if not pending:
                counts: dict[str, int] = {}
                for o in ops:
                    counts[o.get("status", "?")] = counts.get(o.get("status", "?"), 0) + 1
                self.op_status[conversation_id] = counts     # failures are recorded, not hidden
                return
            time.sleep(5)

    def finalize_report(self, conversation_id: str) -> dict:
        return {"operations": self.op_status.get(conversation_id, {})}

    def search(self, conversation_id: str, query: str, k: int, as_of: datetime | None = None) -> list[Memory]:
        """`as_of` is when the question is asked (LongMemEval gives a date): Hindsight's recall anchors recency
        and relative times ("last month") to it. No other system's search takes a query time (Mem0's
        reference_date is platform-only; OpenViking's time decay is off unless asked for; EverOS has none)."""
        resp = self.client.recall(bank_id=self._bank(conversation_id), query=query, budget="mid",
                                  query_timestamp=as_of.isoformat() if as_of else None)
        return [Memory(text=r.text, said=day(r.mentioned_at), event=period(r.occurred_start, r.occurred_end))
                for r in resp.results[:k]]

    def memories(self, conversation_id: str) -> list[str]:
        """Every memory unit in the conversation's bank that is not invalidated (HaluMem's extraction step):
        world and experience facts and consolidated observations, the units recall returns."""
        bank, out, offset = self._bank(conversation_id), [], 0
        while True:
            page = self.client.list_memories(bank_id=bank, limit=1000, offset=offset)
            out += [it.text for it in page.items if not it.invalidated_at]
            offset += len(page.items)
            if not page.items or offset >= (page.total or 0):
                return out

    def describe(self) -> dict:
        return {"system": "hindsight", "hindsight_api": importlib.metadata.version("hindsight-api"),
                "hindsight_client": importlib.metadata.version("hindsight-client"),
                "ingest": "one retain per session transcript, synchronous; default observation consolidation",
                "search": "recall budget=mid, first k results; query_timestamp = the question date when the benchmark gives one; "
                          "dated with mentioned_at (said) and occurred_start/end (event)"}
