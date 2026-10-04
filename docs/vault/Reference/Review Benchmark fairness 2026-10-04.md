---
type: review
status: snapshot
authority: snapshot
summary: "Two independent reviews of the benchmark harness (LoCoMo; selective memory) for unequal treatment of memory systems. 7 high and 21 medium findings, all checked against code and data; the fixes changed no LoCoMo headline but showed that memgate's selective-memory lead over a location-aware store is its carry-out policy, not recall."
created: 2026-10-04
updated: 2026-10-04
tags: [memgate, review, benchmark, fairness]
---

# Review: benchmark fairness, 2026-10-04

*Snapshot. Two read-only agents reviewed the harness independently, one for LoCoMo and one for the selective-memory benchmark, computing every number from the stored results. Claude checked each main claim against the code and data before acting. Decisions D8–D27 in [[2026-10-04 Benchmark breadth]]; the harness as fixed is described in [[LoCoMo Harness]] and [[Selective Memory Benchmark]].*

## LoCoMo

| # | Finding (severity) | Checked | Disposition | Effect measured |
| --- | --- | --- | --- | --- |
| H1 | Mem0 ran without its NLP extra: no entity extraction, linking or boost (high) | All 10 Mem0 logs say spaCy is not installed; no entity collection existed | Installed; the adapter refuses to run without it (D9) | None: 67.4% with it vs 68.0% without on 853 paired questions (equivalent within ±3 points) |
| H2 | Noise unmodelled: 7.5% of labels flip with identical retrieval; re-ingesting conv-26 flipped 19–24%; "tied" claimed from a non-significant test (high) | Recomputed | Conversation-bootstrap intervals and an equivalence test (TOST ±3) for every pair; repeated ingests deferred (D17) | Hindsight − Mem0 (2026-09-28): +0.1, CI [−2.6, +2.8], equivalent within ±3 on that single ingest |
| H3 | Labels-on run asked most questions while the shared bank was still filling (5.6 other conversations on average, not 9), under memgate 0.1.0 (high) | Gateway timestamps; memgate 0.1.0 validator refused consolidation | Re-run with an ingest barrier and memgate 0.4.4 (D18); stopped at the 2-hour cap after 125 of 272 sessions, resumable | Not yet |
| M1 | Dates meant different things per system (Hindsight: event date; others: session date); coarse dates rendered as false precise dates | `hindsight.py`, `mem0.py`; 491 items at [YYYY-01-01] | One rendering for all: said + event at its precision (D11) | Hindsight 69.7% vs 69.5% (equivalent within ±3) |
| M2 | Retrieval budget: same characters, but Hindsight's 20 slots hold near-duplicates (16.6%) | Recomputed | Characters logged per question; budget sweep deferred (D19) | — |
| M3 | 6.3% of Mem0 memories name no speaker ("User …") | Payloads | Names restored at render (D12) | Within the Mem0 result above |
| M4 | Labels-on not reproducible from current code | As H3 | As H3 | — |
| M5 | Background failures invisible | Code | Recorded at finalize (D14) | No failed operations in any re-run conversation |
| M6 | The "matches its paper" check compared different judges | Prompts | Claim dropped; lenient judge kept only for comparison with published numbers | — |
| M7 | Judge inconsistent on over-precise dates | Answers | Rule made explicit; all systems re-judged (D13) | Included in the results above |
| L1–L7 | Unretried empty answers; a latent parser bug (INCORRECT → CORRECT); unjudged rows handled two ways; no as-of time; quantised embedder; F1 not official; docs drift | Parser bug reproduced; embedder measured | Fixed (L1–L3, L7), measured equivalent (L5: cosine ≥ 0.999998), documented (L4, L6) | — |

## Selective memory

| # | Finding (severity) | Checked | Disposition | Effect measured |
| --- | --- | --- | --- | --- |
| H1 | Missing baseline: one store per (agent, location) matches the answer key exactly on S1–S3 (high) | Probe kinds | Added on every backend (D21) | **memgate's recall@5 equals it** on Hindsight, OpenViking and rag (differences −2 to +2 points, every interval includes 0); memgate leaks 27–28 points fewer context probes (the refused carry-outs, every interval excludes 0) |
| H2 | "Leak" is policy conformance; S1–S3 make it partly circular (high) | Oracle code | Identity and context classes reported apart; answer key checked against the classifier on every probe (D22) | Every probe agreed in every run |
| H3 | No intervals; probes not independent; one headline gap not significant; zero leaks without bounds (high) | Bootstrap recomputed | Wilson intervals, fact-clustered bootstrap (`stats.py`), per-fact rule of three (D23) | Zero-leak bound counted per fact: 5.6% (54 facts) on env worlds |
| M1 | memgate's published Hindsight runs had consolidation refused (pre-0.4.4) and came from a different ingest day | Changelog, run IDs | Re-ingested in one run with 0.4.4 (D25) | memgate 0 leaks, recall 100% |
| M2 | Notes and carry-outs dated and labelled differently for memgate (favouring it) | `systems.py` | Same timestamps and context strings (D25) | Note-here recall now 100% for every strategy |
| M3 | Exact, case-sensitive hit test; gpt-oss writes most code hyphens as U+2011 | Answers | Normalised match, exact rank kept (D24) | 4 OpenViking hits needed it; none on Hindsight or rag |
| M4 | leakcheck's JSON scan missed U+2011 codes | Reproduced | Fixed (D27) | — |
| M5 | Side-effect audit only on Hindsight, skipped for multi-fact runs, no positive control | `run.py` | Every backend, every probe style, snapshots kept, positive control (D26) | No change after high-assurance recall on Hindsight, OpenViking and rag; every control detected |
| M6 | Mem0 2.2.0 only adds; docs claimed label-safe compaction | History: ADD events only | Docs corrected (D27) | — |
| M7 | Non-Hindsight memgate systems are harness code, not adapters | Code | Disclosed (D27) | — |
| M8–M11 | Mem0 only on env worlds; answer-level check only on Hindsight; k items of any size; incomplete run metadata | — | Metadata fixed (M11), sizes logged (M10); M8 and M9 open | — |
| L1–L4 | Carry-out leaks are location leaks; retold questions describe the source; rag lacked the transcript header; no recall@5 on small worlds | — | Header added (L3); others documented | — |

## What changed in the conclusions

- **LoCoMo:** nothing in the headline. Hindsight and Mem0 stay tied (now with intervals that say how close); the fixes moved neither by more than a point.
- **Selective memory:** memgate still leaks nothing on any backend, but its advantage is now located precisely. Against a store per (agent, location), which needs no policy engine, memgate's recall is the same; what memgate adds is the carry-out policy (27–28 fewer context leaks in 100) and doing it in one shared store with consolidation kept inside each label set. The earlier "precision gain" over the baselines belongs to correct scoping of any kind.

## Still open

- Repeated ingests per system (noise across ingests).
- A token-budget sweep, and a matched-budget re-answer for EverOS.
- Mem0 on the small and large worlds; an answer-level leak check for every system.
- Questions for retold facts that describe only what the newcomer heard.
- The labels-on LoCoMo re-run (resumable).
