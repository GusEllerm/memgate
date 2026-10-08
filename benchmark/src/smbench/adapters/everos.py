"""EverOS adapter: talks to a running EverOS server (see scripts/serve_everos.sh) over HTTP.

The protocol is EverOS's own LoCoMo harness (benchmarks/run.py and benchmarks/adapters/locomo.py at
EverMind-AI/EverOS d2aa949): one EverOS session per LoCoMo session; every turn a `role=user` message
filed under its own speaker's owner (`<speaker>_<conversation>`), with the session's timestamp + i×30 s;
added in batches of 50, then flushed. Ingest is asynchronous after the flush (indexing, atomic facts);
`finalize` waits until the indexing queue is empty and no strategy run is in progress, three samples in
a row (as EverOS's harness polls its SQLite state). Each conversation gets its own project.

Search is `POST /api/v1/memory/search` with method "hybrid" (BM25 + dense, fused; no LLM in the loop),
top_k = k episodes, over speaker A's owner (EverOS's harness queries one speaker's partition; each
episode is filed under every sender in it). An episode renders as "<subject>: <episode>", as EverOS's
harness gives it to its answer model, dated with the episode's timestamp.

EverOS's published LoCoMo score used method "llm_multiround" (an LLM decider in the retrieval loop);
"hybrid" is used here because every other system is searched without an LLM.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from smbench.adapters import Memory, Session, day

APP = "smbench"
ORPHAN_MINUTES = 90     # a strategy run "running" longer than this was left by a server that stopped mid-run (D93)


def owner(speaker: str, conversation_id: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "-", f"{speaker.lower()}_{conversation_id}")


class EverOSClient:
    def __init__(self, base_url: str, root: Path, project: str, timeout: float = 3600):
        self.base_url, self.root, self.project, self.timeout = base_url.rstrip("/"), root, project, timeout

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}", method=method, headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read() or b"{}")

    def _post_retry(self, path: str, body: dict, attempts: int = 4) -> dict:
        """POST, retrying a server error (an LLM call that failed inside EverOS). Safe to re-send: EverOS
        de-duplicates a message by (session, timestamp, index) while it is unflushed, as its harness relies on."""
        for i in range(attempts):
            try:
                return self.call("POST", path, body)
            except urllib.error.HTTPError as e:
                if e.code < 500 or i == attempts - 1:
                    raise
                time.sleep(15 * (i + 1))
        return {}

    def add(self, session_id: str, messages: list[dict], batch: int = 50) -> None:
        scope = {"session_id": session_id, "app_id": APP, "project_id": self.project}
        for i in range(0, len(messages), batch):
            self._post_retry("/api/v1/memory/add", {**scope, "messages": messages[i:i + batch]})
        self._post_retry("/api/v1/memory/flush", scope)

    def search(self, user_id: str, query: str, k: int, filters: dict | None = None) -> list[dict]:
        body = {"query": query, "method": "hybrid", "top_k": k, "user_id": user_id, "app_id": APP, "project_id": self.project}
        if filters:
            body["filters"] = filters
        return (self.call("POST", "/api/v1/memory/search", body).get("data") or {}).get("episodes", [])

    def busy(self, session_prefix: str = "") -> tuple[int, int]:
        """(index jobs pending, strategy runs in progress) for this project only, and for the received-but-unextracted
        messages and running strategy runs, only for sessions starting `session_prefix`. Server-wide counts made
        concurrent runs wait for each other, and a run left "running" by a crashed server (D59) kept every
        later wait busy until it timed out (D62); messages of a conversation abandoned mid-ingest (the stop of
        2026-10-06, D74) stay in the buffer until their session is flushed, and blocked the next conversation's wait."""
        sql = self.root / ".index" / "sqlite"
        pending = running = 0
        if (sql / "system.db").exists():
            con = sqlite3.connect(f"file:{sql / 'system.db'}?mode=ro", uri=True)
            try:
                pending = con.execute("select count(*) from md_change_state where md_path like ? "
                                      "and (status not in ('done', 'failed') or (status = 'failed' and retryable = 1))",
                                      (f"{APP}/{self.project}/%",)).fetchone()[0]
                pending += con.execute("select count(*) from unprocessed_buffer where app_id = ? and project_id = ? "
                                       "and session_id like ?", (APP, self.project, session_prefix + "%")).fetchone()[0]  # received, not yet extracted
            finally:
                con.close()
        if (sql / "ome.db").exists():
            con = sqlite3.connect(f"file:{sql / 'ome.db'}?mode=ro", uri=True)
            try:
                running = con.execute("select count(*) from run_record where status = 'running' "
                                      "and json_extract(event_payload, '$.project_id') = ? "
                                      "and coalesce(json_extract(event_payload, '$.session_id'), '') like ? "
                                      "and started_at > ?",       # older is an orphan of a stopped server (D93)
                                      (self.project, session_prefix + "%",
                                       (datetime.now(timezone.utc) - timedelta(minutes=ORPHAN_MINUTES)).isoformat())).fetchone()[0]
            finally:
                con.close()
        return pending, running

    def wait(self, session_prefix: str = "", quiet_samples: int = 3, interval: float = 5.0, timeout: float = 7200) -> None:
        """Until this project's indexing and the sessions' strategy runs are quiet `quiet_samples` times in a row."""
        t0, quiet = time.time(), 0
        while quiet < quiet_samples and time.time() - t0 < timeout:
            quiet = quiet + 1 if self.busy(session_prefix) == (0, 0) else 0
            time.sleep(interval)
        if quiet < quiet_samples:
            print(f"WARNING EverOS still busy after {timeout:.0f} s", flush=True)

    def failures(self, session_prefix: str = "") -> int:
        """This project's strategy events (those of sessions starting `session_prefix`, if given) whose retries are
        spent with no successful run (EverOS's harness's loss count). Without a prefix, every conversation in the
        project inherits earlier conversations' losses (several LongMemEval questions share a shard's project)."""
        db = self.root / ".index" / "sqlite" / "ome.db"
        if not db.exists():
            return 0
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return con.execute(
                "select count(*) from (select distinct f.event_id, f.strategy_name from run_record f "
                "where f.status in ('failed','dead_letter','crashed') and f.attempt >= f.max_retries_snapshot "
                "and json_extract(f.event_payload, '$.project_id') = ? "
                "and coalesce(json_extract(f.event_payload, '$.session_id'), '') like ? "
                "and not exists (select 1 from run_record s where s.event_id = f.event_id "
                "and s.strategy_name = f.strategy_name and s.status = 'success'))",
                (self.project, session_prefix + "%")).fetchone()[0]
        finally:
            con.close()

    def version(self) -> str | None:
        return self.call("GET", "/health").get("version")


def to_memory(ep: dict) -> Memory:
    return Memory(text=f"{ep.get('subject', '')}: {ep.get('episode', '')}".strip(": "), said=day(ep.get("timestamp")))


class EverOSAdapter:
    name = "everos"

    def __init__(self, run_id: str, base_url: str | None = None):
        root = Path(os.environ.get("EVEROS_ROOT", "results/everos/main"))
        self.ev = EverOSClient(base_url or os.environ.get("EVEROS_URL", "http://127.0.0.1:8420"), root,
                               project=re.sub(r"[^A-Za-z0-9_-]", "-", run_id))
        self._speakers: dict[str, tuple[str, str]] = {}

    def ingest_session(self, session: Session) -> None:
        cid = session.conversation_id
        self._speakers[cid] = session.speakers
        base = int(session.when.replace(tzinfo=timezone.utc).timestamp() * 1000)
        msgs = [{"sender_id": owner(t.speaker, cid), "sender_name": t.speaker, "role": "user", "timestamp": base + i * 30000,
                 "content": [{"type": "text", "text": t.text}]} for i, t in enumerate(session.turns)]
        self.ev.add(f"locomo_{cid}_s{session.index}", msgs)

    def finalize(self, conversation_id: str) -> None:
        self.ev.wait(f"locomo_{conversation_id}_s")

    def finalize_report(self, conversation_id: str) -> dict:
        return {"operations": {"failed": self.ev.failures(f"locomo_{conversation_id}_s")}}

    def _speaker_a(self, conversation_id: str) -> str:
        if conversation_id not in self._speakers and not conversation_id.startswith("conv-"):
            return "User"                                # not LoCoMo (LongMemEval): the user's partition
        if conversation_id not in self._speakers:
            from smbench.locomo import data
            conv = next(s for s in data.load() if s["sample_id"] == conversation_id)["conversation"]
            self._speakers[conversation_id] = (conv["speaker_a"], conv["speaker_b"])
        return self._speakers[conversation_id][0]

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        return [to_memory(ep) for ep in self.ev.search(owner(self._speaker_a(conversation_id), conversation_id), query, k)]

    def memories(self, conversation_id: str) -> list[str]:
        """Every atomic fact EverOS extracted under speaker A's owner (HaluMem's extraction step), read from its
        Markdown store; episodes are the narratives the facts come from and search returns, so they are not counted."""
        d = self.ev.root / APP / self.ev.project / "users" / owner(self._speaker_a(conversation_id), conversation_id) / ".atomic_facts"
        facts = []
        for f in sorted(d.glob("*.md")) if d.exists() else []:
            facts += [m.strip() for m in re.findall(r"### Fact\n(.*?)(?=\n<!-- /entry)", f.read_text(errors="replace"), flags=re.S)]
        return [x for x in facts if x]

    def describe(self) -> dict:
        return {"system": "everos", "everos": self.ev.version(), "source": "EverMind-AI/EverOS 1.4.1 (pip)",
                "ingest": "one session per LoCoMo session, turns as role=user under each speaker's owner, timestamp + i*30 s, "
                          "batches of 50 then flush; profile clustering/extraction and reflection off",
                "embedder": "bge-small (384-d) zero-padded to EverOS's fixed 1024-d column",
                "search": "hybrid (BM25 + dense), top_k=k episodes over speaker A's owner, '<subject>: <episode>'"}
