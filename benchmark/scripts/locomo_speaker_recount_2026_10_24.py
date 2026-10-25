"""Recount, from the stored answers of LoCoMo run labels-fair-2026-10-04, how often a question retrieved a memory that
names only another conversation's speakers: memgate's filtered pass against the unfiltered pass on the same shared
bank (2026-10-24, for the memgate page on ellerm.com).

Why a recount: the 2026-09-29 run counted questions that pulled in another conversation's memories (215, 14%), but
that run was made on memgate 0.1.0 while the shared bank was still filling (fairness review, 2026-10-04, LoCoMo H3).
The corrected run stores each retrieved memory's text but not which conversation it came from, so the exact count
cannot be repeated. This counts what the text shows.

The rule, per retrieved memory: find every LoCoMo speaker name in it (whole-word, case-sensitive); the memory counts
as "naming only another conversation's speakers" if it names at least one speaker and none of the asking
conversation's two speakers. A name shared by several conversations' speakers (John) belongs to each of them, so a
memory naming only John is never counted when the asking conversation has a John. A question counts if any of its
20 retrieved memories counts. Matches are listed for inspection, because a speaker's name can also be a third
party's (LeBron James is not conv-47's James).

Run from benchmark/: PYTHONPATH=src python scripts/locomo_speaker_recount_2026_10_24.py --out reports/locomo-labels-fair-speakers-2026-10-24.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from smbench.locomo import data

RUN = "labels-fair-2026-10-04"
SYSTEMS = ("memgate", "memgate-nofilter")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results", type=Path, default=Path("results/locomo"))
    p.add_argument("--out", type=Path)
    args = p.parse_args()

    samples = data.load()
    speakers = {s["sample_id"]: {s["conversation"]["speaker_a"], s["conversation"]["speaker_b"]} for s in samples}
    names = sorted({n for v in speakers.values() for n in v})
    pattern = {n: re.compile(rf"\b{re.escape(n)}\b") for n in names}
    of_name = {n: sorted(c for c, v in speakers.items() if n in v) for n in names}

    out = {"run": RUN, "method": __doc__.split("\n\n")[2].replace("\n", " "), "speakers": {c: sorted(v) for c, v in speakers.items()},
           "systems": {}}
    for system in SYSTEMS:
        questions = q_hits = memories = m_hits = 0
        per_conv: dict[str, dict] = {}
        matches = []
        for d in sorted(args.results.glob(f"{RUN}-{system}-conv-*")):
            for line in (d / "answers.jsonl").open():
                row = json.loads(line)
                conv = row["conversation_id"]
                own = speakers[conv]
                hit = False
                for text in row.get("retrieved", []):
                    memories += 1
                    found = {n for n in names if pattern[n].search(text)}
                    if found and not (found & own):
                        m_hits += 1
                        hit = True
                        matches.append({"conversation": conv, "question": row["index"], "names": sorted(found),
                                        "speakers_of": {n: of_name[n] for n in sorted(found)}, "memory": text[:300]})
                questions += 1
                q_hits += hit
                c = per_conv.setdefault(conv, {"questions": 0, "with_match": 0})
                c["questions"] += 1
                c["with_match"] += hit
        out["systems"][system] = {"questions": questions, "questions_with_match": q_hits,
                                  "questions_with_match_rate": round(q_hits / questions, 4) if questions else None,
                                  "memories": memories, "memories_matching": m_hits,
                                  "memories_matching_rate": round(m_hits / memories, 4) if memories else None,
                                  "per_conversation": per_conv,
                                  "matches": matches if system == "memgate" else f"{len(matches)} (not listed)"}
    text = json.dumps(out, indent=1)
    if args.out:
        args.out.write_text(text + "\n")
    for s, v in out["systems"].items():
        print(f"{s}: {v['questions_with_match']}/{v['questions']} questions ({v['questions_with_match_rate']:.1%}), "
              f"{v['memories_matching']}/{v['memories']} memories")


if __name__ == "__main__":
    main()
