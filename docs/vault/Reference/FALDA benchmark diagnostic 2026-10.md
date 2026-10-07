---
type: reference
status: active
authority: reference
summary: "What the benchmark saw of FALDA (falda-hosted ffbc238, self-hosted, gpt-oss-120b): last on LoCoMo (54.0% at 6,000 characters, distilled per session; 49.2% when distilled at the end of ingest) and on LongMemEval (29 of 60), weakest on temporal and detail questions; strict candidate validation fails whole windows; provenance is per window and dates never reach the distiller. For Gus and Ryan."
created: 2026-10-07
updated: 2026-10-07
tags: [memgate, reference, benchmark, falda]
---

# FALDA benchmark diagnostic (October 2026)

*Written 2026-10-07 for Gus and Ryan Chard (FALDA's author), from the runs in [[2026-10-04 Benchmark breadth]] (D67–D78). See [[Falda]] for what FALDA is. *

## Setup

- **FALDA:** falda-hosted `ffbc238` (feat/hosted-service), self-hosted: ten servers with PGlite, default profile, no code changed. Every system in the benchmark shares the model (gpt-oss-120b through one gateway) and the embedder (bge-small, 384-d). FALDA sets temperature 0 and reasoning effort low for gpt-oss itself.
- **Protocol:** each LoCoMo conversation, and each LongMemEval question, is its own tenant. Every turn goes to `/stream/add`, with the speaker as role and the session's date as timestamp, one session id per session. The harness then asks for distillation passes until one takes no turns. Search is `/recall` at FALDA's default 6,000-character budget.
- **Comparison:** the answer model gets exactly 6,000 characters from every system. The harness labels each memory with its source sessions' dates ("said …"), the same rendering every system gets. FALDA's own renderer shows no dates.
- **Two schedules:**
  - *End of ingest* (first runs): every session sent, then distilled, so 20-turn windows crossed sessions.
  - *Per session* (since D76): each session distilled before the next is sent, as FALDA's 5-minute sweep would do in use and as every other system extracts.

  An independent review found the first schedule unfair to FALDA, so the per-session results are the ones reported.

## Results (LoCoMo, 10 conversations, 1,540 questions)

| | Per session | End of ingest |
| --- | --- | --- |
| 6,000 characters (headline) | **54.0%** (95% CI 51.5–56.5) | 49.2% |
| 5,000 content characters (date labels not counted) | 54.4% | 48.9% |
| As shipped (whole recall, uncut) | 53.2% | 48.2% |
| 2,500 characters | 51.6% | 46.3% |
| Temporal questions (6,000) | 44.2% | 32.7% |
| Single-hop (6,000) | 63.5% | 61.5% |

The other systems at 6,000 characters:

| System | Overall | Temporal |
| --- | --- | --- |
| rag-plus | 72.9 | 76.6 |
| Mem0 | 72.4 | 81.9 |
| rag-rerank | 71.4 | 74.8 |
| Hindsight | 70.0 | 77.9 |
| EverOS | 68.7 | 76.6 |
| rag | 66.3 | 72.9 |
| OpenViking | 57.3 | 71.0 |
| Full context (reference) | 74.3 | 72.9 |

FALDA is last in every view. Against OpenViking, the next system up, it is not distinguishable at 6,000 characters (3.3 points behind, CI −0.3 to 7.1) or at 2,500 (2.0, −1.1 to 5.0). It is behind in the content-only view (3.1, 0.3 to 6.2) and as shipped (4.6, 0.4 to 9.1). Its largest gap is on temporal questions.

## What we observed

1. **One invalid candidate fails the whole window.** `parseCandidates` rejects the extraction when any candidate's type is outside fact, pattern, preference, constraint, instruction. gpt-oss invents types:
   - Per session (LongMemEval): "example" 23, "challenge" 17, "lesson" 15, "prediction" 4, and others; (LoCoMo): "goal" 5, "plan" 2, "recommendation" 2, "offer" 1.
   - End of ingest (LongMemEval): "example" 20, "question" 5, "solution" 5, "opinion" 4, and others; (LoCoMo): "goal" 4, "advice" 4.

   FALDA retries the job 8 times (about 45 minutes with backoff). A job that still fails is dead, and the watermark never moves past that window, so every later turn stays undistilled until a re-ask succeeds. The sweep re-asks the same window, and gpt-oss is not fully deterministic, so a re-ask can pass: gpt4_68e94287 passed on its third attempt after a dead job. The harness gives up after two dead jobs per store and answers from what was distilled. That is stricter than FALDA in use, where the sweep would keep re-asking, and the window would change once the next session arrived. It stalled one store, 9ee3ecd6, after 16 failures on the same 12-turn session. Failure rate, over passes that took turns, with outage failures excluded:

   | | Per session | End of ingest |
   | --- | --- | --- |
   | LoCoMo | 2.4% (10 of 409) | 2.6% (8 of 307) |
   | LongMemEval | 2.5% (73 of 2,955) | 9.5% (121 of 1,277) |

   LongMemEval at the end of ingest also includes 42 "no JSON objects" failures repeating on the same windows, and malformed responses from the garbled-output window of 2026-10-06 (D70).

   FALDA's science profile rescues only its five tag names (episode, negative, best-known, coverage, hypothesis) when the model puts one in `type`, reading it as "fact" plus that tag (`validateCandidate`). None of the invented types seen here is one of them, so the science profile would fail these windows too.

   **Suggestions:**
   - Read any type outside the five as "fact" in both profiles, or drop the one invalid candidate instead of failing the window.
   - Let a dead window be skipped, with a record, rather than stopping the store.
2. **Dates never reach the distiller.** The extraction prompt shows "role: content" without timestamps, so relative dates ("yesterday", "last week") are lost and memories carry no time of their own. This is the main cause of the temporal gap that remains in the per-session run (44% against 71–82%). **Suggestion:** put each turn's timestamp, or at least the session date, in the extraction prompt, and ask for absolute dates.
3. **Provenance is per window, not per memory.** An atom's `source_turn_ids` is every turn in its window. When a window crosses sessions (end-of-ingest schedule, or a live session that spans days), the memory can only be dated with a range. A memory updated or merged later accumulates every source session, so a few are dated across months. Per session, 8.5% of retrieved memories still carry a range; at the end of ingest it was about two-thirds. **Suggestion:** have extraction return the turn ids each candidate rests on.
4. **Distillation is selective.** Atoms stored per turn: on LoCoMo, 0.23 at the end of ingest and 0.26 per session; on LongMemEval, 0.39 and 0.76. Conv-26, at the end of ingest, had 101 atoms for 419 turns, and each recall returned about 38 of them, so retrieval was not the limit. That suits a developer's working memory (preferences, constraints, patterns) more than recall of one-off events, which is what LoCoMo asks about.
5. **The recall tail.** `/recall` orders atoms, then scenes, then a core excerpt. Under the harness's 6,000-character cut (date labels count), the core excerpt is dropped in most rows and about 17% of scenes (measured on the first schedule). The uncut run scores no better, so the tail is not what holds it back.
6. **Handled well:**
   - Upstream outages: an empty or failed model reply refunds the attempt, and the breaker pauses and probes, so the ten minutes of upstream trouble on 2026-10-06 cost FALDA no dead jobs.
   - A server that crashed on a full disk recovered its stranded job on restart.

## LongMemEval (60 questions, 10 per type, per session)

| System | Correct (of 60) |
| --- | --- |
| EverOS | 50 |
| Mem0 | 49 |
| Hindsight | 48 |
| rag-rerank | 48 |
| rag | 45 |
| OpenViking | 43 |
| rag-plus | 32 |
| **FALDA** | **29** (48.3%) |

FALDA is last, significantly below Hindsight, Mem0, EverOS and rag-rerank after Holm correction. By type, it scores 4 to 6 of 10. The leaders score 9 to 10 on single-session-user, temporal and knowledge-update questions, 6 to 9 on single-session-assistant, and 6 to 8 on preference.

- **Distillation:** 59 of 60 histories distilled completely (5,782 passes; 73 failed, every one an invented type). One store (9ee3ecd6) stalled at 88 of 476 turns after two dead jobs on the same window. Only rag answered that question correctly; without it FALDA has 29 of 59.
- **Why:** these histories are about 500 turns of user–assistant chat, and the questions ask for specific details (what the assistant recommended, a number the user gave, the latest value of something). They are the same kind of detail that distillation leaves out, and the same dates that never reach the distiller.
