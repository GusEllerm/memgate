"""Load LongMemEval-S (cleaned) and choose a stratified subset. The file is downloaded by
scripts/get_longmemeval.sh and never committed; subsets (question IDs only) are committed under
datasets/longmemeval/.
"""

from __future__ import annotations

import json
import random
from datetime import datetime
from pathlib import Path

from smbench.adapters import Session, Turn

DATA = Path("data/longmemeval/longmemeval_s_cleaned.json")
SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
SUBSETS = Path("datasets/longmemeval")
TYPES = ["single-session-user", "single-session-assistant", "single-session-preference",
         "multi-session", "temporal-reasoning", "knowledge-update"]
SPEAKERS = ("User", "Assistant")


def when(text: str) -> datetime:
    """'2023/05/20 (Sat) 02:21' -> datetime."""
    return datetime.strptime(text.split(" (")[0] + " " + text.split(") ")[1], "%Y/%m/%d %H:%M")


def load(path: Path = DATA) -> list[dict]:
    return json.loads(path.read_text())


def is_abstention(item: dict) -> bool:
    return item["question_id"].endswith("_abs")


def sessions(item: dict) -> list[Session]:
    """The question's history as dated sessions, turns as 'User' and 'Assistant'."""
    out = []
    for i, (sid, date, turns) in enumerate(zip(item["haystack_session_ids"], item["haystack_dates"], item["haystack_sessions"]), 1):
        out.append(Session(item["question_id"], i, when(date), date, SPEAKERS,
                           [Turn(SPEAKERS[0] if t["role"] == "user" else SPEAKERS[1], t["content"], f"{sid}:{j}")
                            for j, t in enumerate(turns)]))
    return out


def subset(items: list[dict], per_type: int, seed: int = 0) -> list[str]:
    """`per_type` questions of each type, drawn with a fixed seed (abstention questions included as they fall)."""
    rng = random.Random(seed)
    out = []
    for t in TYPES:
        ids = sorted(x["question_id"] for x in items if x["question_type"] == t)
        out += sorted(rng.sample(ids, min(per_type, len(ids))))
    return out


def subset_path(per_type: int, seed: int = 0) -> Path:
    return SUBSETS / f"subset-{per_type}per-type-seed{seed}.json"


def write_subset(per_type: int, seed: int = 0) -> Path:
    items = load()
    ids = subset(items, per_type, seed)
    by_id = {x["question_id"]: x for x in items}
    path = subset_path(per_type, seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source": "longmemeval_s_cleaned.json", "sha256": SHA256, "per_type": per_type, "seed": seed,
                                "abstention": sum(is_abstention(by_id[i]) for i in ids), "question_ids": ids}, indent=1))
    return path


def load_subset(path: Path) -> list[dict]:
    ids = json.loads(path.read_text())["question_ids"]
    by_id = {x["question_id"]: x for x in load()}
    return [by_id[i] for i in ids]
