"""HaluMem-Medium: 20 users, 1,387 sessions of user-assistant dialogue, 14,948 gold memory points, 3,467 questions.

Each user is one store (`conversation_id` = the user's uuid); sessions are ingested in order, and a session's
questions are asked right after it (answers change as facts are updated). Turns keep their roles, as "User" and
"Assistant", the speakers the LongMemEval adapters already use; HaluMem's own memory points call the user "User".
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from smbench.adapters import Session, Turn

DATA = Path("data/halumem/HaluMem-Medium.jsonl")
SHA256 = "486fbc130a5c8781a2af27ffa508a1d7855245137aa449c193ac4d29c45634e7"
SPEAKERS = ("User", "Assistant")


def load(path: Path = DATA) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"{path} missing: run scripts/get_halumem.sh")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def when(text: str) -> datetime:
    """'Sep 04, 2025, 18:42:18' -> datetime."""
    return datetime.strptime(text, "%b %d, %Y, %H:%M:%S")


def sessions(user: dict) -> list[Session]:
    out = []
    for i, s in enumerate(user["sessions"], start=1):
        turns = [Turn("User" if t["role"] == "user" else "Assistant", t["content"], f"s{i}:{j}") for j, t in enumerate(s["dialogue"])]
        out.append(Session(user["uuid"], i, when(s["start_time"]), s["start_time"], SPEAKERS, turns))
    return out


def users(per: list[dict], indices: list[int] | None = None) -> list[dict]:
    return per if indices is None else [per[i] for i in indices]
