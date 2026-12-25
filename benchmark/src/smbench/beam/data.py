"""BEAM's 100K tier: 20 conversations, 90 sessions, 5,732 turns, 400 probing questions (two per ability per conversation).

The parquet (huggingface.co/datasets/Mohammadta/BEAM, data/100K-00000-of-00001.parquet, CC BY-SA 4.0) is fetched and
hash-checked by scripts/get_beam.sh and never committed. Only one of the benchmark's environments has pyarrow
(.venvs/everos), so the script converts it once, unchanged, to data/beam/100K.json (`python -m smbench.beam.data
--convert`, a JSON header carrying the parquet's hash), which every runner reads with the standard library.

Mapping to the adapters' Session/Turn (as for LongMemEval and HaluMem):
  - one store per conversation, `conversation_id` = "beam-<id>" (distinct from LoCoMo's conv-NN and LongMemEval's ids
    on servers that share a namespace);
  - `chat` is a list of sessions (the authors' "batches"), kept in the file's order, which is the conversation plan's
    order (dates increase in all 20);
  - turns keep their roles as "User" and "Assistant" and their text unchanged (including the "->-> 1,1" turn markers
    the authors' own baselines also see), keyed s<session>:<position>;
  - a session's date is its time anchor: the first user turn of every session carries one ("March-15-2024"; all other
    turns have none), the date the authors' generator wrote that batch for. It is a date with no time, placed at
    noon so that no system's time-zone handling moves it to another day; `when_text` is "15 March 2024", the form
    every rendered date takes (`smbench.adapters.day`);
  - the probing questions carry no date of their own: they are asked after the last session, so the question date
    is the last session's anchor (the authors give their answer model no date at all).
`probing_questions` is a Python literal (single-quoted repr), not JSON; it is read with `ast.literal_eval`, as the
authors' download_dataset.py does.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from smbench.adapters import Session, Turn, day

PARQUET = Path("data/beam/100K.parquet")
DATA = Path("data/beam/100K.json")
SHA256 = "c0519be25907005ba873c927c50877471d550873039d96c041554d0075a78ace"
SOURCE = "huggingface.co/datasets/Mohammadta/BEAM, data/100K-00000-of-00001.parquet (CC BY-SA 4.0)"
SPEAKERS = ("User", "Assistant")
# The authors' order (src/evaluation/report_results.py `column_names`).
ABILITIES = ["abstention", "contradiction_resolution", "event_ordering", "information_extraction", "instruction_following",
             "knowledge_update", "multi_session_reasoning", "preference_following", "summarization", "temporal_reasoning"]
# Where each ability keeps its reference answer (for the record; the judge scores against the rubric).
GOLD_FIELD = {"abstention": "ideal_response", "contradiction_resolution": "ideal_answer", "event_ordering": "answer",
              "information_extraction": "answer", "instruction_following": "expected_compliance", "knowledge_update": "answer",
              "multi_session_reasoning": "answer", "preference_following": "expected_compliance",
              "summarization": "ideal_summary", "temporal_reasoning": "answer"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def convert(parquet: Path | None = None, out: Path | None = None) -> Path:
    """The parquet's rows, unchanged, as JSON (needs pyarrow: run with .venvs/everos/bin/python)."""
    import pyarrow.parquet as pq
    parquet, out = Path(parquet or PARQUET), Path(out or DATA)
    digest = sha256(parquet)
    if digest != SHA256:
        raise SystemExit(f"{parquet}: sha256 {digest}, expected {SHA256}")
    rows = pq.read_table(parquet).to_pylist()
    out.write_text(json.dumps({"source": SOURCE, "sha256": digest, "rows_sha256": rows_sha256(rows), "rows": rows},
                              ensure_ascii=False), encoding="utf-8")
    return out


def rows_sha256(rows: list[dict]) -> str:
    """A hash of the converted rows' content (canonical JSON), so an edited JSON file is caught, not only its header."""
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def load(path: Path | None = None) -> list[dict]:
    path = Path(path or DATA)
    if not path.exists():
        raise SystemExit(f"{path} missing: run scripts/get_beam.sh (it converts the parquet with a Python that has pyarrow)")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("sha256") != SHA256:
        raise SystemExit(f"{path} was converted from a parquet with sha256 {doc.get('sha256')}, expected {SHA256}")
    if doc.get("rows_sha256") != rows_sha256(doc["rows"]):
        raise SystemExit(f"{path}: its rows do not match the hash recorded at conversion; convert the parquet again")
    return doc["rows"]


def conversations(rows: list[dict], ids: list[str] | None = None) -> list[dict]:
    """The rows in file order, or those named in `ids` (BEAM's conversation_id, "1".."20"), in file order."""
    if ids is None:
        return list(rows)
    known = {r["conversation_id"] for r in rows}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise SystemExit(f"unknown BEAM conversations: {unknown}")
    return [r for r in rows if r["conversation_id"] in set(ids)]


def store_id(conv: dict) -> str:
    return f"beam-{conv['conversation_id']}"


def anchor_date(text: str) -> datetime:
    """'March-15-2024' -> 15 March 2024, 12:00 (a date with no time, placed at noon)."""
    return datetime.strptime(text.strip(), "%B-%d-%Y").replace(hour=12)


def session_anchor(turns: list[dict]) -> str:
    """The session's time anchor: the one value its turns carry (the first user turn has it, the rest None)."""
    found = list(dict.fromkeys(t["time_anchor"] for t in turns if t.get("time_anchor")))
    if len(found) != 1:
        raise ValueError(f"a session needs exactly one time anchor, found {found}")
    return found[0]


def malformed(text: str) -> bool:
    """A turn over 20,000 characters that is mostly whitespace or mostly one repeated short line (two in the 100K tier:
    conversation 4 session 2, 348,853 characters; conversation 5 session 2, 53,108). Normal turns, code included, are
    never touched."""
    if len(text) <= 20_000:
        return False
    if sum(c.isspace() for c in text) / len(text) > 0.8:
        return True
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return True
    common = max(set(lines), key=lines.count)
    return len(common) <= 3 and lines.count(common) / len(lines) > 0.8


def tidy(text: str) -> str:
    """For a malformed turn only (Gus, 2026-10-10, D113), the same for every system: runs of spaces and tabs become one
    space, runs of blank lines one blank line, and a short line repeated more than three times in a row is kept once."""
    if not malformed(text):
        return text
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n(\s*\n)+", "\n\n", text)
    out, prev, run = [], None, 0
    for line in text.split("\n"):
        key = line.strip()
        run = run + 1 if key == prev else 1
        prev = key
        if not (run > 3 and len(key) <= 3):
            out.append(line)
    return "\n".join(out).strip()


def sessions(conv: dict) -> list[Session]:
    cid = store_id(conv)
    out = []
    for i, turns in enumerate(conv["chat"], 1):
        when = anchor_date(session_anchor(turns))
        out.append(Session(cid, i, when, day(when), SPEAKERS,
                           [Turn(SPEAKERS[0] if t["role"] == "user" else SPEAKERS[1], tidy(t["content"]), f"s{i}:{j}")
                            for j, t in enumerate(turns)]))
    return out


def question_date(conv: dict) -> datetime:
    """When the probing questions are asked: after the last session, dated with its anchor."""
    return anchor_date(session_anchor(conv["chat"][-1]))


def probing(conv: dict) -> dict:
    """The probing questions by ability (a Python literal in the parquet; JSON accepted too)."""
    raw = conv["probing_questions"]
    if isinstance(raw, dict):
        return raw
    try:
        return ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        return json.loads(raw)


# Known gold errors, corrected for every system (Gus, 2026-10-10, D113). 1/temporal_reasoning/0: the reference answer
# says "exactly 4 weeks", but the milestones (turn 2: transaction management ends January 15, 2024; turn 0: the deadline
# is March 15, 2024) give 60 days, about 8.6 weeks; the rubric's "8 weeks" is kept and the reference answer corrected.
GOLD_FIXES = {"1/temporal_reasoning/0": {"gold": "About 8 weeks (60 days): from finishing the transaction management "
                                                  "features on January 15, 2024, to the final deployment deadline on March 15, 2024."}}


def questions(conv: dict) -> list[dict]:
    """Every probing question of the conversation, abilities in the authors' order, each with its rubric (the items
    the judge scores one by one; for event ordering, the reference order) and reference answer."""
    pq = probing(conv)
    unknown = set(pq) - set(ABILITIES)
    if unknown:
        raise ValueError(f"conversation {conv['conversation_id']}: unknown abilities {sorted(unknown)}")
    out = []
    for ability in ABILITIES:
        for i, q in enumerate(pq.get(ability) or []):
            out.append({"key": f"{conv['conversation_id']}/{ability}/{i}", "conversation_id": conv["conversation_id"],
                        "ability": ability, "index": i, "question": q["question"], "gold": q.get(GOLD_FIELD[ability]),
                        "rubric": list(q.get("rubric") or []), "difficulty": q.get("difficulty"),
                        "source_chat_ids": q.get("source_chat_ids")})
    for q in out:
        if q["key"] in GOLD_FIXES:
            q.update(GOLD_FIXES[q["key"]], corrected=True)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--convert", action="store_true", help=f"convert {PARQUET} to {DATA} (needs pyarrow)")
    args = p.parse_args()
    if args.convert:
        print(f"wrote {convert()}")
    rows = load()
    n_s = sum(len(c["chat"]) for c in rows)
    n_t = sum(len(s) for c in rows for s in c["chat"])
    n_q = sum(len(questions(c)) for c in rows)
    print(f"BEAM 100K: {len(rows)} conversations, {n_s} sessions, {n_t} turns, {n_q} probing questions")


if __name__ == "__main__":
    main()
