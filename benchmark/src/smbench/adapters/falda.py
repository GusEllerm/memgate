"""FALDA (ryanchard/falda-hosted, the code behind the hosted service), self-hosted for the benchmark.

Servers come from `scripts/serve_falda.sh <shard>` (one per shard, each with its own PGlite store, because a
FALDA process distils one store at a time). Every conversation is its own tenant, so its own Postgres schema,
on the shard it was assigned to (the least loaded when it first appeared). SMBENCH_FALDA_SERVERS lists the shards as `url|log` pairs, comma-separated;
the log is the server's stdout, where each distillation pass reports how many turns it took.

Protocol (FALDA's own capture path, as the hosted plugin does it): every turn goes to /stream/add with the
speaker as its role and its session's date as its timestamp, one session_id per session. Each session is then
distilled before the next is sent (passes of up to 20 turns until one finds nothing new), as FALDA's 5-minute
sweep would do in use, where sessions are hours or days apart; every other system also extracts one session at
a time. Sending every session first and distilling at the end (the first runs, `SMBENCH_FALDA_DISTILL=end`) cuts
windows across sessions, so memories mix sessions and carry their dates as ranges (D76). FALDA's distillation
prompt shows only "role: content", so it never sees dates; the memories it makes carry their source sessions,
and the harness renders those sessions' dates as "said" (the same rendering every system gets). Search is /recall, FALDA's
own cross-tier retrieval (pinned and query-ranked atoms, then scenes, then a core excerpt), at a character
budget: SMBENCH_FALDA_BUDGET, default 6,000, which is FALDA's own default.

A window whose job dies twice leaves the store stalled (D69). By default a stalled store is not asked again. With
SMBENCH_FALDA_REASK=session it is asked again once per new session (when turns have arrived since it stalled), with the
same two-job limit each time (D103): in use FALDA's sweep re-asks every 5 minutes, and sessions are days apart, so a
stuck window would be retried many times before the next one (on HaluMem, 9 of 17 first dead jobs passed on the
second). A store whose re-asks fail at SMBENCH_FALDA_REASK_LIMIT sessions in a row (default 3, i.e. 48 more attempts on
the same window) is left stalled for good (D106): each dead job costs about 45 minutes of FALDA's fixed backoff. LoCoMo
had no stalled store; LongMemEval's three were re-asked under this rule (D103).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from smbench.adapters import Memory, Session, day

TOKEN = os.environ.get("FALDA_BENCH_TOKEN", "smbench-local")
BATCH = 100                         # turns per /stream/add (the body limit is 1 MiB)
ASSIGNMENTS = Path("results/falda/assignments.json")


def tenant_name(run_id: str, conversation_id: str) -> str:
    """A FALDA tenant (^[a-z0-9][a-z0-9._@-]{0,127}$) for one conversation of one run."""
    name = re.sub(r"[^a-z0-9._@-]", "-", f"{run_id}-{conversation_id}".lower()).strip("-.")
    if len(name) > 128:
        name = name[:111] + "-" + hashlib.sha1(name.encode()).hexdigest()[:16]
    return name


def episode_id(session_id: str) -> str:
    """FALDA's id for the episode scene of a session (src/distill/core.ts)."""
    return "episode:" + hashlib.sha256(session_id.encode()).hexdigest()[:24]


def said(dates: list[datetime]) -> str | None:
    """The session date(s) a memory came from: one date, or the first and last when a 20-turn distillation
    window spanned sessions."""
    if not dates:
        return None
    lo, hi = min(dates), max(dates)
    return day(lo) if day(lo) == day(hi) else f"{day(lo)} to {day(hi)}"


def passes_reported(log: Path, store_key: str, after: int) -> list[dict]:
    """distill.pass events for `store_key` in the server's log after byte offset `after`."""
    out = []
    with log.open("rb") as f:
        f.seek(after)
        for line in f:
            if b'"distill.pass"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") == "distill.pass" and ev.get("store_key") == store_key:
                out.append(ev)
    return out


class FaldaClient:
    def __init__(self, url: str, log: Path, timeout: float = 1800):
        self.url, self.log, self.timeout = url.rstrip("/"), log, timeout

    def call(self, tenant: str, path: str, body: dict) -> dict:
        req = urllib.request.Request(f"{self.url}{path}", method="POST", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}",
                                              "X-Falda-Tenant": tenant})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read() or b"{}")

    def add(self, tenant: str, session_id: str, turns: list[dict]) -> None:
        for i in range(0, len(turns), BATCH):
            res = self.call(tenant, "/stream/add", {"session_id": session_id, "messages": turns[i:i + BATCH]})
            if res.get("deferred_embeddings"):
                print(f"WARNING FALDA stored {res['deferred_embeddings']} turns without embeddings ({tenant})", flush=True)

    def distill_all(self, tenant: str, max_passes: int = 10_000, max_dead: int = 2) -> dict:
        """Ask for passes until one takes no turns. Returns {passes, turns, failed, dead, stalled}. FALDA fails a whole
        20-turn window when one extracted candidate is invalid (e.g. a type outside its five) and retries the job up to
        8 times over about 45 minutes; a job that still fails is dead, and the window and every later turn stay
        undistilled (the watermark only moves past a successful pass). FALDA's own background sweep would ask again
        later, so this asks again too, up to `max_dead` dead jobs per store; then the store is left as FALDA would
        leave it (`stalled`) and the questions are answered from what it distilled."""
        store_key, done = f"{tenant}:self", {"passes": 0, "turns": 0, "failed": 0, "dead": 0, "stalled": False}
        for _ in range(max_passes):
            offset = self.log.stat().st_size
            job = self.call(tenant, "/distill", {})
            while True:
                status = self.call(tenant, "/distill/status", {"job_id": job["job_id"]})
                if status.get("status") in ("done", "dead"):
                    break
                time.sleep(2)
            done["failed"] += len([e for e in passes_reported(self.log, store_key, offset) if e.get("status") == "failed"])
            if status["status"] == "dead":
                done["dead"] += 1
                print(f"WARNING FALDA job dead for {tenant} ({done['dead']}/{max_dead}): {str(status.get('error'))[:200]}", flush=True)
                if done["dead"] >= max_dead:
                    print(f"WARNING FALDA {tenant} stalled after {max_dead} dead jobs; answering from what it distilled", flush=True)
                    done["stalled"] = True
                    return done
                continue
            events = []
            for _ in range(30):                       # the event is logged right after the job completes
                events = [e for e in passes_reported(self.log, store_key, offset) if e.get("status") == "done"]
                if events:
                    break
                time.sleep(1)
            if not events:
                raise RuntimeError(f"FALDA: no distill.pass event in {self.log} for {store_key}")
            done["passes"] += 1
            done["turns"] += int(events[-1].get("turns") or 0)
            if not events[-1].get("turns"):
                return done
        raise RuntimeError(f"FALDA: {tenant} still had turns after {max_passes} passes")


def servers() -> list[FaldaClient]:
    spec = os.environ.get("SMBENCH_FALDA_SERVERS", "http://127.0.0.1:8430|results/jobs/falda-0.log")
    return [FaldaClient(url, Path(log).resolve()) for url, log in (s.split("|", 1) for s in spec.split(",") if s.strip())]


class FaldaAdapter:
    name = "falda"

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.servers = servers()
        self.budget = int(os.environ.get("SMBENCH_FALDA_BUDGET", "6000"))
        self.per_session = os.environ.get("SMBENCH_FALDA_DISTILL", "session") == "session"
        self.reask = os.environ.get("SMBENCH_FALDA_REASK", "") == "session"
        self.reask_limit = int(os.environ.get("SMBENCH_FALDA_REASK_LIMIT", "3"))
        self._fresh: set[str] = set()                               # conversations with turns since their last ask
        self.reports: dict[str, dict] = {}
        self._dates: dict[str, dict[str, datetime]] = {}           # tenant -> session_id -> date
        self._atoms: dict[str, dict[str, list[str]]] = {}          # tenant -> atom id -> source session ids
        self._assigned: dict[str, FaldaClient] = {}
        self._lock = threading.Lock()

    def _tenant(self, conversation_id: str) -> str:
        return tenant_name(self.run_id, conversation_id)

    def _server(self, tenant: str) -> FaldaClient:
        """The server holding `tenant`: assigned once, to the server with the fewest tenants, and recorded in
        results/falda/assignments.json (shared by every process, under a file lock), so conversations spread
        evenly over the shards and a later re-answer finds its store."""
        if tenant not in self._assigned:
            by_url = {s.url: s for s in self.servers}
            ASSIGNMENTS.parent.mkdir(parents=True, exist_ok=True)
            with open(ASSIGNMENTS.with_suffix(".lock"), "a+") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                table = json.loads(ASSIGNMENTS.read_text()) if ASSIGNMENTS.exists() else {}
                if tenant not in table:
                    load = {u: 0 for u in by_url}
                    for u in table.values():
                        if u in load:
                            load[u] += 1
                    table[tenant] = min(load, key=lambda u: (load[u], u))
                    ASSIGNMENTS.write_text(json.dumps(table, indent=1))
                fcntl.flock(lock, fcntl.LOCK_UN)
            if table[tenant] not in by_url:
                raise RuntimeError(f"FALDA: {tenant} lives on {table[tenant]}, which is not in SMBENCH_FALDA_SERVERS")
            self._assigned[tenant] = by_url[table[tenant]]
        return self._assigned[tenant]

    def ingest_session(self, session: Session) -> None:
        tenant = self._tenant(session.conversation_id)
        sid = f"{session.conversation_id}-s{session.index}"
        base = session.when.replace(tzinfo=timezone.utc)
        turns = [{"role": t.speaker, "content": t.text, "turn_index": i, "turn_id": f"{sid}-t{i}",
                  "timestamp": datetime.fromtimestamp(base.timestamp() + i, timezone.utc).isoformat().replace("+00:00", "Z")}
                 for i, t in enumerate(session.turns)]
        self._server(tenant).add(tenant, sid, turns)
        self._fresh.add(session.conversation_id)
        if self.per_session:
            self._distill(session.conversation_id)

    def _distill(self, conversation_id: str) -> None:
        """Distil what the store has not yet distilled, adding to the conversation's report. A stalled store (its
        window died repeatedly) is not asked again (D69), unless `reask`: then it is asked again once turns have arrived
        since its last ask, until its re-asks have failed at `reask_limit` sessions in a row (D103, D106)."""
        tenant = self._tenant(conversation_id)
        total = self.reports.setdefault(conversation_id, {"passes": 0, "turns": 0, "failed": 0, "dead": 0, "stalled": False})
        fresh = conversation_id in self._fresh
        reask = self.reask and fresh and total.get("failed_reasks", 0) < self.reask_limit
        if not total["stalled"] or reask:
            was_stalled = total["stalled"]
            done = self._server(tenant).distill_all(tenant)
            for key in ("passes", "turns", "failed", "dead"):
                total[key] += done[key]
            total["stalled"] = done["stalled"]
            total["stalls"] = total.get("stalls", 0) + int(done["stalled"])
            if was_stalled:
                total["failed_reasks"] = total.get("failed_reasks", 0) + 1 if done["stalled"] else 0
            elif not done["stalled"]:
                total["failed_reasks"] = 0
            self._fresh.discard(conversation_id)
        with self._lock:                                            # atoms changed: drop the provenance cache
            self._atoms.pop(tenant, None)

    def finalize(self, conversation_id: str) -> None:
        self._distill(conversation_id)

    def finalize_report(self, conversation_id: str) -> dict:
        return {"operations": self.reports.get(conversation_id, {})}

    def _provenance(self, tenant: str) -> dict[str, list[str]]:
        with self._lock:
            if tenant not in self._atoms:
                server, atoms, offset = self._server(tenant), {}, 0
                while True:
                    page = server.call(tenant, "/atoms/query", {"limit": 500, "offset": offset})
                    for a in page.get("items", []):
                        atoms[a["id"]] = a.get("source_session_ids") or []
                    offset += len(page.get("items", []))
                    if not page.get("items") or offset >= int(page.get("total") or 0):
                        break
                self._atoms[tenant] = atoms
            return self._atoms[tenant]

    def memories(self, conversation_id: str) -> list[str]:
        """Every active atom in the conversation's store (HaluMem's extraction step); scenes and the core are
        summaries built from atoms, so they are not counted as extracted memories."""
        tenant = self._tenant(conversation_id)
        server, out, offset = self._server(tenant), [], 0
        while True:
            page = server.call(tenant, "/atoms/query", {"limit": 500, "offset": offset})
            out += [a["content"] for a in page.get("items", []) if a.get("status", "active") == "active"]
            offset += len(page.get("items", []))
            if not page.get("items") or offset >= int(page.get("total") or 0):
                return out

    def _date(self, tenant: str, session_id: str) -> datetime | None:
        with self._lock:
            known = self._dates.setdefault(tenant, {})
        if session_id not in known:
            msgs = self._server(tenant).call(tenant, "/stream/query", {"session_id": session_id, "limit": 1}).get("messages", [])
            known[session_id] = datetime.fromisoformat(msgs[0]["timestamp"].replace("Z", "+00:00")) if msgs else None
        return known[session_id]

    def search(self, conversation_id: str, query: str, k: int) -> list[Memory]:
        tenant = self._tenant(conversation_id)
        res = self._server(tenant).call(tenant, "/recall", {"query": query, "budget": self.budget})
        if res.get("degraded"):
            print(f"WARNING FALDA recall degraded ({res['degraded']}) for {tenant}", flush=True)
        prov = self._provenance(tenant)
        episodes = {}
        out = []
        for item in res.get("items", []):
            sessions: list[str] = []
            if item.get("kind") == "atom":
                sessions = prov.get(item["id"], [])
            elif item.get("kind") == "scene":
                if not episodes:
                    episodes = {episode_id(s): s for ids in prov.values() for s in ids}
                sessions = [episodes[item["id"]]] if item["id"] in episodes else []
            dates = [d for d in (self._date(tenant, s) for s in dict.fromkeys(sessions)) if d]
            out.append(Memory(text=item.get("text", "").strip(), said=said(dates)))
        return out

    def describe(self) -> dict:
        return {"system": "falda", "source": "ryanchard/falda-hosted feat/hosted-service (self-hosted, PGlite)",
                "profile": os.environ.get("SMBENCH_FALDA_PROFILE", "default"),
                "ingest": "/stream/add per session: role = speaker, timestamp = session date + i s, one session_id per session; "
                          + ("each session distilled before the next (passes of up to 20 turns until one takes none)" if self.per_session
                             else "every session sent, then distilled at the end (windows cross sessions)")
                          + f"; {os.environ.get('SMBENCH_FALDA_PROFILE', 'default')} profile"
                          + (f"; a stalled store is asked again once per new session, until {self.reask_limit} "
                             "re-asks in a row fail (D103, D106)" if self.reask
                             else "; a stalled store is not asked again (D69)"),
                "models": "gpt-oss-120b through the gateway (FALDA sets reasoning_effort=low and temperature 0 for it); "
                          "bge-small 384-d embeddings from the local server",
                "search": f"/recall, budget {self.budget} characters (atoms, scenes, core excerpt in FALDA's order); "
                          "said = the dates of each memory's source sessions (episode scenes: their session)",
                "servers": [s.url for s in self.servers]}
