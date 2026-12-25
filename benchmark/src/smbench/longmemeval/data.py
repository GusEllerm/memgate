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
    """The question's history as dated sessions in date order, turns as 'User' and 'Assistant'.

    The file lists 211 of 500 histories out of date order, and systems that resolve "latest" or "yesterday"
    at write time depend on order, so sessions are sorted by date (stable for the 95 histories with ties) and
    numbered in that order. Turns are keyed by that number, not the file's session ID: 13 histories repeat
    an ID, and a repeated key would overwrite the earlier session's turns in the rag stores."""
    rows = sorted(zip(item["haystack_dates"], item["haystack_sessions"]), key=lambda r: when(r[0]))
    out = []
    for i, (date, turns) in enumerate(rows, 1):
        out.append(Session(item["question_id"], i, when(date), date, SPEAKERS,
                           [Turn(SPEAKERS[0] if t["role"] == "user" else SPEAKERS[1], t["content"], f"s{i}:{j}")
                            for j, t in enumerate(turns)]))
    return out


def subset(items: list[dict], per_type: int, seed: int = 0, exclude: set[str] = frozenset()) -> list[str]:
    """`per_type` questions of each type, drawn with a fixed seed (abstention questions included as they fall),
    leaving out `exclude` (an earlier subset, so a second draw adds new questions)."""
    rng = random.Random(seed)
    out = []
    for t in TYPES:
        ids = sorted(x["question_id"] for x in items if x["question_type"] == t and x["question_id"] not in exclude)
        out += sorted(rng.sample(ids, min(per_type, len(ids))))
    return out


def _excludes(exclude: Path | list[Path] | None) -> list[Path]:
    return [] if exclude is None else [exclude] if isinstance(exclude, Path) else list(exclude)


def subset_path(per_type: int, seed: int = 0, exclude: Path | list[Path] | None = None) -> Path:
    name = f"subset-{per_type}per-type-seed{seed}"
    ex = _excludes(exclude)
    if not ex:
        return SUBSETS / f"{name}.json"
    if len(ex) == 1:
        return SUBSETS / f"{name}-excluding-{ex[0].stem.removeprefix('subset-')}.json"
    short = "+".join(e.stem.removeprefix("subset-").split("-excluding-")[0] for e in ex)
    return SUBSETS / f"{name}-excluding-{short}.json"


def write_subset(per_type: int, seed: int = 0, exclude: Path | list[Path] | None = None) -> Path:
    """Draw and save a subset; `exclude` is one earlier subset or several (a third draw excludes both earlier ones)."""
    items = load()
    ex = _excludes(exclude)
    excluded = {q for e in ex for q in json.loads(e.read_text())["question_ids"]}
    ids = subset(items, per_type, seed, excluded)
    by_id = {x["question_id"]: x for x in items}
    path = subset_path(per_type, seed, exclude)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source": "longmemeval_s_cleaned.json", "sha256": SHA256, "per_type": per_type, "seed": seed,
                                "excludes": ([e.name for e in ex] if len(ex) > 1 else ex[0].name) if ex else None,
                                "abstention": sum(is_abstention(by_id[i]) for i in ids), "question_ids": ids}, indent=1))
    return path


def load_subset(path: Path) -> list[dict]:
    ids = json.loads(path.read_text())["question_ids"]
    by_id = {x["question_id"]: x for x in load()}
    return [by_id[i] for i in ids]
