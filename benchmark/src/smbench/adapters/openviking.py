"""OpenViking adapter: talks to a running openviking-server (see scripts/serve_openviking.sh) over HTTP.

The call sequence is OpenViking's own LoCoMo importer's (benchmark/locomo/vikingbot/import_to_ov.py at
volcengine/OpenViking 9d9bc85): one OpenViking session per LoCoMo session, every turn a `role=user`
message "Speaker: text" with `created_at` = session date + i seconds, memories written to a peer scope
(the conversation) rather than the user's own memory, working memory off, memory types entities, events,
preferences and profile; then commit, and wait for the commit task. Sessions are ingested in order, each
waiting for its extraction, so a session's extraction sees the memories of the sessions before it.

Search is `POST /api/v1/search/find` over the peer's memory directory, memory records only (level 2,
not the directory overviews), no score threshold (the default 0.1 cut would drop hits), no reranker
(none configured), no query planner. Event records live under events/<yyyy>/<mm>/<dd>/, the session's
date, which is rendered as when the memory was said.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta
from pathlib import Path

from smbench.adapters import Memory, Session, day

ACCOUNT = "smbench"
POLICY = {"self": {"enabled": False}, "peer": {"enabled": True}, "working_memory": {"enabled": False},
          "memory_types": ["entities", "events", "preferences", "profile"]}
_DATE_IN_URI = re.compile(r"/events/(\d{4})/(\d{2})/(\d{2})/")


class OpenVikingClient:
    """Minimal HTTP client (thread-safe: one request per call). Dev mode: identity from headers."""

    def __init__(self, base_url: str, user: str, timeout: float = 900):
        self.base_url, self.user, self.timeout = base_url.rstrip("/"), user, timeout

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", "X-OpenViking-Account": ACCOUNT,
                                              "X-OpenViking-User": self.user})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            out = json.loads(r.read() or b"{}")
        if out.get("status") not in (None, "ok"):
            raise RuntimeError(f"OpenViking {path}: {out.get('error')}")
        return out.get("result", out)

    def peer_dir(self, peer: str) -> str:
        return f"viking://user/{self.user}/peers/{peer}/memories"

    def store(self, session_id: str, peer: str, messages: list[tuple[str, str]], retries: int = 2,
              backoff: float = 60) -> dict:
        """Write (text, created_at) messages as one session into the peer's memory; wait for extraction.
        Returns the commit task (status, counts). A session ID already committed is not re-sent (that would
        append its messages again and commit a second archive); its outcome is read back (`_settled`), so a
        run restarted after a failed extraction retries it instead of counting it as stored. A failed
        extraction (e.g. the model endpoint unreachable) is retried under a new session ID, since a committed
        session can't be extracted again, after a pause that grows with each attempt; after `retries` it
        raises, so the caller never records the session as stored."""
        task: dict = {}
        for attempt in range(retries + 1):
            if attempt:
                time.sleep(backoff * attempt)
            sid = session_id if attempt == 0 else f"{session_id}-retry{attempt}"
            task = self._store_once(sid, peer, messages)
            if task.get("status") != "failed":
                return task
        raise RuntimeError(f"OpenViking extraction failed for {session_id} after {retries} retries: {task.get('error')}")

    def _store_once(self, session_id: str, peer: str, messages: list[tuple[str, str]]) -> dict:
        self.create_session(session_id)
        try:
            committed = int(self.call("GET", f"/api/v1/sessions/{session_id}").get("commit_count") or 0) > 0
        except urllib.error.HTTPError as e:
            if e.code != 404:               # any other error must raise: re-sending would commit a second archive
                raise
            committed = False
        if committed:                       # outside the try, for the same reason
            return self._settled(session_id)
        for i in range(0, len(messages), 100):
            self.call("POST", f"/api/v1/sessions/{session_id}/messages/batch",
                      {"messages": [message(m, peer) for m in messages[i:i + 100]]})
        commit = self.call("POST", f"/api/v1/sessions/{session_id}/commit", {})
        task_id = commit.get("task_id")
        if not task_id:
            return {"status": commit.get("status", "skipped")}
        while True:
            task = self.call("GET", f"/api/v1/tasks/{task_id}")
            if task.get("status") in ("completed", "failed", "cancelled"):
                return task
            time.sleep(2)

    def _settled(self, session_id: str, wait: float = 3600) -> dict:
        """The outcome of a session committed by an earlier process. Waits (up to `wait` seconds, then raises)
        while a commit task for this ID is still running (the task list is server-wide and keyed by session ID
        alone, so it is only used to wait), then reads the user's own session record: a committed session on which no LLM tokens were
        spent never had its memories extracted (the task failed, e.g. during the 2026-10-04 gateway outage)."""
        deadline = time.monotonic() + wait
        while any(t.get("status") in ("pending", "running")
                  for t in self.call("GET", f"/api/v1/tasks?resource_id={urllib.parse.quote(session_id)}") or []):
            if time.monotonic() > deadline:
                raise RuntimeError(f"OpenViking: a commit for {session_id} is still running after {wait:.0f} s")
            time.sleep(5)
        record = self.call("GET", f"/api/v1/sessions/{session_id}")
        if int((record.get("llm_token_usage") or {}).get("prompt_tokens") or 0) > 0:
            return {"status": "already committed", "memories_extracted": record.get("memories_extracted")}
        return {"status": "failed", "error": "committed earlier, but no memories were extracted (no LLM tokens spent)"}

    def create_session(self, session_id: str, attempts: int = 6) -> None:
        """Create a session; 409 (exists) is fine. A user's first sessions created concurrently race to
        create the user's directories (a lock timeout, HTTP 500), so a 500 is retried with backoff."""
        for i in range(attempts):
            try:
                self.call("POST", "/api/v1/sessions", {"session_id": session_id, "memory_policy": POLICY})
                return
            except urllib.error.HTTPError as e:
                if e.code == 409:
                    return
                if e.code != 500 or i == attempts - 1:
                    raise
                time.sleep(2 * (i + 1))

    def find(self, dirs: list[str], query: str, k: int) -> list[dict]:
        if not dirs:
            return []
        res = self.call("POST", "/api/v1/search/find", {"query": query, "target_uri": dirs, "context_type": "memory",
                                                       "limit": k, "level": [2], "score_threshold": -1.0,
                                                       "read_content": True})
        return res.get("memories", [])[:k]

    def wait(self) -> None:
        self.call("POST", "/api/v1/system/wait", {"timeout": 1800})

    def version(self) -> str | None:
        with urllib.request.urlopen(f"{self.base_url}/health", timeout=30) as r:
            return json.loads(r.read()).get("version")


def message(m: tuple, peer: str) -> dict:
    """(text, created_at) as role=user from `peer`, or (text, created_at, role, peer) as given."""
    text, at, role, from_peer = (*m, "user", peer) if len(m) == 2 else m
    return {"role": role, "content": text, "peer_id": from_peer, "created_at": at}


def summary_only(text: str) -> str:
    """An event file without the chat log OpenViking files under its summary (its own context assembler shows events at
    the overview tier, the summary, and adds the body only when budget is left, D106); other files are unchanged."""
    text = re.split(r"^# .*ChatLog:?[ \t]*$", text, flags=re.M)[0].strip()
    return re.sub(r"^# Summary\n", "", text)


def to_memory(hit: dict) -> Memory:
    m = _DATE_IN_URI.search(hit.get("uri", ""))
    said = day(f"{m.group(1)}-{m.group(2)}-{m.group(3)}") if m else None
    text = (hit.get("content") or hit.get("abstract") or "").strip()
    if os.environ.get("SMBENCH_OV_RENDER") == "summary":
        text = summary_only(text)
    return Memory(text=re.sub(r"\n{2,}", "\n", text), said=said)


class OpenVikingAdapter:
    name = "openviking"

    def __init__(self, run_id: str, base_url: str | None = None, roles: bool = False):
        """`roles`: user and assistant turns as role=user and role=assistant, each from its own peer, the way
        OpenViking's own importers replay chat logs (ingest/normalize.py); for user-assistant histories
        (LongMemEval). Without it, every turn is role=user "Speaker: text" from one peer, its LoCoMo importer's
        protocol for two people talking (D63 M4)."""
        self.ov = OpenVikingClient(base_url or os.environ.get("OPENVIKING_URL", "http://127.0.0.1:1933"),
                                   user=re.sub(r"[^A-Za-z0-9_-]", "-", run_id))
        self.roles = roles
        self.tasks: dict[str, dict[str, int]] = {}

    def _peers(self, conversation_id: str) -> list[str]:
        return [conversation_id, f"{conversation_id}-assistant"] if self.roles else [conversation_id]

    def ingest_session(self, session: Session) -> None:
        cid = session.conversation_id
        if self.roles:
            human, assistant = self._peers(cid)
            msgs = [(t.text, (session.when + timedelta(seconds=i)).isoformat(),
                     "assistant" if t.speaker == "Assistant" else "user", assistant if t.speaker == "Assistant" else human)
                    for i, t in enumerate(session.turns)]
        else:
            msgs = [(f"{t.speaker}: {t.text}", (session.when + timedelta(seconds=i)).isoformat())
                    for i, t in enumerate(session.turns)]
        task = self.ov.store(f"{cid}-s{session.index}", cid, msgs)
        counts = self.tasks.setdefault(cid, {})
        counts[task.get("status", "?")] = counts.get(task.get("status", "?"), 0) + 1

    def finalize(self, conversation_id: str) -> None:
        # Nothing to wait for: every session already waited for its commit task, which OpenViking marks
        # completed only after its own queues (extraction, embedding) have drained. The server-wide wait
        # endpoint would also wait for every other run on the server.
        return None

    def finalize_report(self, conversation_id: str) -> dict:
        return {"operations": self.tasks.get(conversation_id, {})}

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        return [to_memory(h) for h in self.ov.find([self.ov.peer_dir(p) for p in self._peers(conversation_id)], query, k)]

    def memories(self, conversation_id: str) -> list[str]:
        """Every memory OpenViking wrote for the conversation (HaluMem's extraction step), read from the workspace
        (the HTTP listing stops above the memory files). Each bullet of a list file (the profile, an entity's
        description and relations, a preference topic) is one memory, and an event is one: its summary, without the
        chat log OpenViking files under it (the source it was extracted from, as EverOS's episodes are for its facts).
        Each memory keeps the subject its file gives it, the heading or else the preference's person and topic
        ("Father: Born 1968-05-11", "johnson joseph, music: Likes jazz ..."): a bullet alone does not say whom it is
        about, and every other system's memories are whole sentences. The MEMORY_FIELDS comment is left out."""
        data = Path(os.environ.get("OPENVIKING_WORKSPACE", "results/openviking/main")) / "data" / "viking" / "smbench" / "user" / self.ov.user
        out = []
        for peer in self._peers(conversation_id):
            for f in sorted((data / "peers" / peer / "memories").rglob("*.md")):
                if f.name.startswith("."):
                    continue
                body = re.sub(r"<!--.*?-->", "", f.read_text(errors="replace"), flags=re.S).strip()
                body = re.split(r"^# .*ChatLog:?[ \t]*$", body, flags=re.M)[0].strip()
                head = re.match(r"# (.+)\n?", body)
                if head:
                    subject, body = head.group(1).strip(), body[head.end():].strip()
                elif f.parent.parent.name == "preferences":
                    subject = f"{f.parent.name}, {f.stem.replace('_', ' ')}"
                else:
                    subject = f.stem.replace("_", " ")
                prefix = "" if subject == "Summary" else f"{subject}: "
                bullets = [line[2:].strip() for line in body.splitlines() if line.startswith("- ")]
                out += [prefix + b for b in bullets if b] or ([prefix + body] if body else [])
        return [m for m in out if m]

    def describe(self) -> dict:
        if self.roles:
            return {"system": "openviking-roles", "openviking": self.ov.version(), "source": "volcengine/OpenViking 0.4.23 (pip)",
                    "ingest": "one session per conversation session; user turns role=user from peer <conversation>, assistant "
                              "turns role=assistant from peer <conversation>-assistant (OpenViking's chat-log importers), "
                              "plain text, created_at = session date + i s; working memory off; commit and wait",
                    "search": "find over both peers' memory directories, level 2 records, limit k, no threshold, no reranker"}
        return {"system": "openviking", "openviking": self.ov.version(), "source": "volcengine/OpenViking 0.4.23 (pip)",
                "ingest": "one session per LoCoMo session, turns as role=user 'Speaker: text' with created_at = session date + i s, "
                          "peer memory per conversation, working memory off, types entities/events/preferences/profile; "
                          "commit and wait for the task before the next session",
                "search": "find over the peer memory directory, level 2 records, limit k, no threshold, no reranker; "
                          "said = the events/<yyyy>/<mm>/<dd> directory",
                "render": ("events as their summary only, without the chat log beneath (SMBENCH_OV_RENDER=summary, D106)"
                           if os.environ.get("SMBENCH_OV_RENDER") == "summary" else "whole files, events with their chat log")}
