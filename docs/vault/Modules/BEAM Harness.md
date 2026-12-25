---
type: module
status: draft
authority: describes
summary: "BEAM's 100K tier on smbench (20 conversations, 90 sessions, 5,732 turns, 400 probing questions over ten memory abilities): one store per conversation, k = 50 cut to the shared 6,000 characters, the shared answer prompt and answer model, and BEAM's own scoring (a rubric judge per item with partial credit; event ordering by Kendall tau-b after LLM alignment), with the authors' prompts read unmodified from their checkout. Built offline with tests and reviewed; no run yet."
created: 2026-10-09
updated: 2026-10-09
tags: [module, benchmark, beam]
---

# BEAM Harness

> [!abstract] Role
> The vendors' third standard benchmark ([[Memory Benchmark Landscape 2026-10]]: "BEAM's 100K tier later, as a cheap head-to-head with vendor claims"). It tests abilities LoCoMo and LongMemEval don't: contradiction resolution, event ordering, instruction and preference following over long histories, and summarisation. Only the 100K tier: the 500K, 1M and 10M tiers are out of reach on the shared endpoint. Built as a background task in [[2026-10-04 Benchmark breadth]] D110; its analysis follows family F-B of [[smbench Analysis Plan]] (draft).

## Pieces

- **Data:** `benchmark/scripts/get_beam.sh` fetches the 100K parquet and the dataset card from Hugging Face (Mohammadta/BEAM; the parquet's sha256 checked) and the authors' repository at b2da22e, into `benchmark/data/beam/` (gitignored).
  - Only `.venvs/everos` has pyarrow, so the script then converts the parquet once, unchanged, to `benchmark/data/beam/100K.json` (`python -m smbench.beam.data --convert`). The JSON carries the parquet's hash and a hash of its rows (`rows_sha256`), both checked by `load`.
  - The authors' repository holds the same 20 conversations under `chats/100K/`; their messages and probing questions are identical to the parquet's.
- **Sessions:** `benchmark/src/smbench/beam/data.py`.
  - Each conversation is one store, "beam-<id>" (`store_id`), distinct from LoCoMo's and LongMemEval's IDs on servers that share a namespace.
  - Sessions are the parquet's `chat` lists (the authors' "batches"), in file order, which is the conversation plan's order; dates increase in all 20.
  - Turns keep their roles as "User" and "Assistant" (as in [[LongMemEval Harness]] and [[HaluMem Harness]]) and their text unchanged, including the "->-> 1,1" turn markers the authors' own baselines also see.
  - **Session dates:** the first user turn of every session carries a time anchor ("March-15-2024"), and no other turn has one (90 of 90 sessions). That anchor is the date the authors' generator wrote the batch for, so it dates the session (`session_anchor`, `anchor_date`). It is a date with no time, so it is placed at noon, where no system's time-zone handling can move it to another day. `when_text` is "15 March 2024", the form every rendered date takes.
  - **Question date:** probing questions carry no date. They are asked after the last session, so they are dated with its anchor (`question_date`). The authors give their answer model no date.
  - `questions` lists each conversation's 20 probing questions (two per ability) in the authors' ability order, with the rubric and the reference answer. The reference answer's field differs by ability (`GOLD_FIELD`).
  - `probing_questions` is a Python literal, not JSON; it is read with `ast.literal_eval`, as the authors' download script does.
- **Run:** `benchmark/src/smbench/beam/run.py`. Per conversation:
  1. Ingest its sessions in order. state.json records progress, so a run resumes at the next session.
  2. Finalize.
  3. Answer each probing question from k = 50 memories cut to 6,000 characters (`fit_budget`), with the shared answer prompt dated to the question. Hindsight's search also gets the date (`as_of`), as on LongMemEval; `--no-as-of` withholds it.

  Results go to `answers.jsonl`, one line per question, with the text the answer model saw, its size, and the whole ranked list when the budget cut it.
  - **Options:** `--shard i --shards n` splits the conversations; `--conversations` picks some (the pilot); `--store-from` answers from earlier stores. A run resumes only with the settings it started with.
  - **Pausing:** to stop runs cleanly, create `results/jobs/pause-beam` (or `pause-beam-<system>`). Each runner exits with code 75 before its next session and before each conversation.
  - **Finalize reports:** the adapter's finalize report is saved after every session. FALDA's counts are restored on resume, so a store that stalled before a pause stays stalled (D69), as in the HaluMem runner (D106).
  - **fullcontext is not offered.** The budget would cut it to the start of the first session, and a whole conversation (404k–905k characters) exceeds the answer model's context.
  - `benchmark/scripts/run_beam.sh` runs N shards in parallel and judges each shard once its answers are in. It exits 1 if a shard failed, 75 if shards only paused.
- **Prompts:** `benchmark/src/smbench/beam/prompts.py` reads three things unmodified from the checkout, with `ast` and without importing the authors' code:
  - their rubric judge (`unified_llm_judge_base_prompt`);
  - their "same event/fact" classifier (the system and user messages inside `llm_equivalence`);
  - their retrieval baselines' answer prompt (`answer_generation_for_rag`).

  The checkout must be at the pinned commit, and `authors()["sha256"]` hashes the templates. Answers use the shared prompt (`ANSWER` from LongMemEval, as for HaluMem); `--answer-prompt authors` uses theirs instead.
- **Judge:** `benchmark/src/smbench/beam/judge.py`, the authors' `evaluate_<ability>` with the benchmark's judge model.
  - **Every ability:** each rubric item is judged on its own (1.0, 0.5 or 0.0). The question scores the mean over its items, with partial credit kept as a float.
  - **Event ordering, additionally:** the answer's non-blank lines are aligned with the reference order by the classifier: each line, in order, takes the first unmatched reference item the classifier calls the same. Then precision, recall, F1 and Kendall tau-b are computed over the union of both lists, and tau-b is normalised to (tau + 1) / 2 (`tau_norm`). The authors' report scores event ordering by `tau_norm`, so the harness does too. F1, `final_score`, the rubric judge's score and the authors' exact line split (`authors_split`) are kept beside it.
  - **Output:** `judged.jsonl`, one line per rubric item and one per alignment; resumable. Each record names the judge model, whether the question was shown and the templates' hash, and a run is never judged under two. If a task fails, queued tasks are cancelled and finished ones kept.
- **Metrics:** `benchmark/src/smbench/beam/aggregate.py` follows the authors' `report_results.py`:
  - per conversation and ability, the mean question score;
  - each ability, the mean over conversations;
  - **overall**, the unweighted mean of the ten. The authors' report stops at the ten abilities; vendors quote one number.

  Beside those:
  - **Intervals:** 95% cluster-t intervals over conversations on 19 df (the plan's primary interval, O5), with the conversation bootstrap (`draws`, `boot_ci95`) as a check.
  - **Sensitivity checks:** event ordering scored by the rubric judge, and with the authors' exact line split.
  - **`--reference rag-rerank --family ...`:** the plan's family F-B. Each memory system is compared with the reference on overall: an exact sign-flip test over conversations (`sign_flip_p`), Holm over a fixed m. A comparison that cannot be made counts as p = 1 and stays in m (rule R13).
  - **All pairs, exploratory:** overall, Holm across pairs; per ability, Holm across pairs and abilities.
  - **Who is tested:** a system missing questions, or whose judging is unfinished, is kept out of every test.
  - With 20 conversations no p can fall below 2/2^20.

## Protocol and deviations from the authors

| Point | The authors (b2da22e) | This harness | Why |
| --- | --- | --- | --- |
| Partial credit | Float since b2da22e (2026-08-30). Before, int() made 0.5 count as 0 | Float | The authors' fix; numbers scored before it undercount |
| Question shown to the judge | Not shown. The "<question>" placeholder was never filled, and b2da22e removed the line. The prompt still says to score 0.0 a response that "does not address the QUESTION" | Shown, using the line the authors' prompt had before b2da22e; the prompt is otherwise the pinned one. `--judge-question hidden` reproduces theirs | The prompt's responsiveness rule needs the question |
| Reading the judge's JSON | `json.loads`, else json_repair, else a crash | The whole reply, else the first "{" that decodes (braces inside strings are fine). An unreadable reply is asked again up to 3 times; then the item scores 0 and is counted | An unjudged item counts against the system, as everywhere in smbench |
| Classifier verdict | "yes" anywhere in the reply | The first yes or no (`yes_no`, as for LongMemEval). No verdict after 3 asks counts as NO and is recorded | As D55 |
| Blank answer lines (event ordering) | Each is an unmatched item. It lowers precision and, between items, the order score (a correct three-item list with one blank line scores 0.83) | Dropped before alignment. The authors' split is scored beside it (`authors_split`) from the same classifier calls | Formatting, not memory |
| Empty answer (event ordering) | One empty line, scored 0.21 against five items | 0, flagged as undefined tau | Nothing to rank |
| Answer prompt | Their own: undated, "be direct and concise" | The shared prompt, dated; theirs as an option | One prompt for every system and benchmark |
| Retrieval | Their RAG baselines and LIGHT | Each system's own search, k = 50, cut to 6,000 characters | The equal budget (D54, D56) |

## Limits

- **The shared prompt says to prefer the most recent memory when memories conflict.** BEAM's contradiction-resolution rubric rewards noticing the conflict and asking which statement is right. The shared prompt will lower that ability for every system alike. Decision for Gus: keep the shared prompt for consistency across benchmarks, answer BEAM with the authors' prompt (`--answer-prompt authors`), or write a BEAM variant.
- **Event ordering is sensitive to formatting.** A preamble line ("Here is the order:") halves `tau_norm`, and a one-line answer can match at most one item. The effect is the same for every system (one answer model and prompt); the rubric judge's score is kept as a check.
- **Gold errors:** some reference answers disagree with their own rubric. In conversation 1, a temporal-reasoning answer says "4 weeks" and its rubric "8 weeks". The judge scores the rubric, as the authors' judge does.
- **Two malformed source turns, kept as they are** (the authors' baselines see them too):
  - conversation 4, `s2:27`: 348,853 characters, 4,714 after collapsing whitespace (an ASCII diagram padded with spaces);
  - conversation 5, `s2:55`: 53,108 characters, mostly lines holding a single "/".

  Systems that extract a whole session in one call (Mem0's `add`, Hindsight's `retain`) may fail on them or truncate them differently. A retrieved rag item for such a turn fills the budget with padding. Decision for Gus: keep them, or apply one documented normalisation for every system (collapsing runs of whitespace fixes the first, not the second). The pilot includes conversation 4.
- **Sessions are long:** 136k characters on average (LongMemEval's are about 10k), so per-session extraction calls are large.
- **Power:** with twenty conversations the clustered tests have little power, and differences of a few points will not separate.
- **Vendor figures are context, not a like-for-like comparison.** Vendors' published BEAM figures used their own answer models and prompts and, before 2026-08-30, the truncating scorer.

## Pilot cost

The tier's size against what LongMemEval cost. Ingest rates come from the LongMemEval state files: seconds per 1,000 characters and per turn, by system.

| | BEAM 100K | LongMemEval 120 | Ratio |
| --- | --- | --- | --- |
| Sessions | 90 | 5,769 | 1.6% |
| Turns | 5,732 | 59,778 | 9.6% |
| Characters ingested | 12.2M (11.9M without the padding) | 58.6M | 21% (42% of LongMemEval 60) |
| Questions (answer calls) | 400 | 120 | 3.3x |
| Judge calls | 1,051 rubric items, plus the event-ordering classifier (about 400–1,200 short calls) | 120 | about 12–19x |

Ingest process time, summed over shards. The low figure uses the per-turn rate, the high one the per-character rate:

| System | Full tier | Pilot (2 conversations) |
| --- | --- | --- |
| Hindsight | 23–50 h | 1.9–4.6 h |
| FALDA | 20–42 h | 1.6–3.8 h |
| EverOS | 9–20 h | 0.8–1.8 h |
| Mem0 | 6–14 h | 0.5–1.3 h |
| OpenViking | 6–13 h | 0.5–1.2 h |
| rag, rag-plus, rag-rerank | minutes | minutes |

**Proposed pilot:** conversations 4 and 15 (`SMBENCH_EXTRA_ARGS="--conversations 4 15"`, 2 shards).
- **Size:** 8 sessions, 484 turns, 1.1M characters (9% of the tier), 40 questions, 105 rubric items.
- **Why these two:** conversation 4 is a three-session math conversation that holds the largest session and the padded turn. Conversation 15 is a five-session recommendation conversation.
- **Per system:** 40 answer calls and about 150–250 judge calls.
- **Full tier:** shards are conversations, so the full tier takes 4–5 shards per system. Hindsight is the long pole, as on LongMemEval.
- **Disk:** watch EverOS's disk use (LanceDB churn) under the disk guard.
- **The analysis plan's family F-B needs rag-rerank run on BEAM.**

## Licence

- **Dataset:** CC BY-SA 4.0 (attribution; adaptations shared alike).
- **Authors' code:** MIT.

Neither is committed: `benchmark/data/` is gitignored, and the prompts are read from the checkout at run time. Reports carry scores only. Cite Tavakoli, Salemi, Ye, Abdalla, Zamani and Mitchell, "Beyond a Million Tokens: Benchmarking and Enhancing Long-Term Memory in LLMs", ICLR 2026, arXiv 2510.27246.

## Decisions (Gus, 2026-10-10; D113)

- **Answer prompt:** `beam` (default): the shared answer prompt plus one rule, "If the memories conflict on what is asked, say so: give each version with when it was said, rather than silently choosing one", so the contradiction-resolution rubric can be met while every other instruction stays as on LoCoMo and LongMemEval (`BEAM_ANSWER`, `CONFLICT_RULE`). `shared` and `authors` remain options.
- **Malformed turns:** normalised for every system (`malformed`, `tidy`): a turn over 20,000 characters that is mostly whitespace or one repeated short line. Exactly two qualify: conversation 4 session 2 turn 27 (348,853 → 1,442 characters) and conversation 5 session 2 turn 55 (53,108 → 1,458); both keep every word (227 and 264 word tokens, same sequence).
- **Judge:** the authors' pinned scorer exactly, question not shown (`--judge-question hidden`, now the default).
- **Event ordering headline:** the authors' order score (Kendall tau-b after their alignment); the rubric judge's score recorded beside it.
- **Gold error corrected for every system** (`GOLD_FIXES`): 1/temporal_reasoning/0's reference answer said "exactly 4 weeks"; the milestones (January 15 to March 15, 2024: 60 days) agree with the rubric's "8 weeks", so the reference answer was corrected and the rubric kept.
- **Pilot started 2026-10-10 10:00:** conversations 4 and 15, all eight systems (`beam-pilot-2026-10-10`), each in its own stores (EverOS on 8425 with a recycler pausing at session boundaries, OpenViking on 1935, FALDA on two servers 8460–8461).
