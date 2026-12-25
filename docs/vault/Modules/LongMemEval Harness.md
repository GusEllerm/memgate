---
type: module
status: active
authority: describes
summary: "Runs LongMemEval-S (2025-09 cleaned, MIT) on the same memory-system adapters as LoCoMo: one store per question (about 48 sessions, 115k tokens of history), k = 20, a shared answer prompt dated to the question, LongMemEval's official judge prompts per question type and for abstention. Seeded, stratified subsets; a 6-question pilot measures cost first."
created: 2026-10-04
updated: 2026-10-04
tags: [module, benchmark, longmemeval]
---

# LongMemEval Harness

> [!abstract] Role
> The second efficacy benchmark beside [[LoCoMo Harness]]: it tests what LoCoMo doesn't (knowledge updates, abstention, preference-aware answers, temporal reasoning over long histories full of distractors). Plan in [[Benchmark Plan]]; decisions D43–D45 in [[2026-10-04 Benchmark breadth]].

Code: `benchmark/src/smbench/longmemeval/run.py`, `benchmark/src/smbench/longmemeval/data.py`, `benchmark/src/smbench/longmemeval/prompts.py`; scripts `benchmark/scripts/get_longmemeval.sh` (download and hash check; the data is never committed) and `benchmark/scripts/run_lme.sh` (N shards in parallel, each its own run ID; logs appended on resume; `SMBENCH_STORE_FROM=<prefix>` answers from an earlier run's stores shard by shard, so the shard count must match).

## How a run works

1. **Data.** `load` reads `longmemeval_s_cleaned.json`. `subset` draws a fixed number of questions per type (`TYPES`) with a seed, optionally excluding earlier draws so a later subset adds new questions (D66: the first 30 plus 30 more make 60; D83: a third draw of 60, excluding both, makes 120); `write_subset` saves the question IDs (with the file's hash) under `benchmark/datasets/longmemeval/`, which is committed. `sessions` turns a question's history into dated sessions with turns from "User" and "Assistant" (`SPEAKERS`), sorted by date (the file lists 211 of 500 histories out of order, every temporal-reasoning and knowledge-update one) and keyed by sorted position (13 histories repeat a session ID); `is_abstention` marks questions whose ID ends in _abs.
2. **Per question:** `Runner.ingest` stores its sessions in order (resumable through state.json), `Runner.finalize` waits for background processing, `Runner.ask` retrieves k memories (passing the question date as `as_of` to an adapter whose search takes one: only Hindsight's, D57; `--no-as-of` withholds it, to measure what it adds; each row records whether it was passed), fills a common character budget from them when one is given (`fit_budget`, `--budget`: the last item truncated, never over; the row also keeps the whole ranked list, so another budget can be applied without retrieving again; LongMemEval turns are often long assistant replies, so k items is very different amounts of text across systems; the pilot saw 3.5k characters per question from Mem0 and up to 40k from rag-plus), answers with `ANSWER` (dated to the question; facts about the user only from memories, "don't know" when they're missing, advice tailored to the memories), and grades with `judge_prompt`, LongMemEval's own prompts copied verbatim, read as the first yes or no in the reply (`yes_no`).
3. **Score.** `summarise` reports accuracy overall, per type, on abstention questions, and averaged over types (unjudged rows count as wrong). Report the type average: subsets draw equally per type, so their plain overall is not weighted like the official one.
4. **Pool.** `benchmark/src/smbench/longmemeval/aggregate.py` pools several subsets per system (NAME, or NAME=RUN,... for runs named otherwise). It refuses a system whose runs differ in answer model, judge model, k or budget, systems that differ from each other in answer model, judge model or budget, and a question answered twice. It lists unanswered questions under `missing` and leaves those systems out of the pairs. Each question is its own store, so pairs use an exact McNemar test, a paired bootstrap over questions, and Holm-adjusted p values across all pairs.

**Data caveats.** 76 temporal-reasoning and knowledge-update histories include sessions dated after the question date (44 of them evidence sessions), which sits oddly with the prompt's "today"; it affects every system alike. Pilot results from before the date sort (2026-10-04 17:30) are void for questions 4dfccbf7 and 603deb26 on order-sensitive systems.

## Systems

The LoCoMo adapters, unchanged except that speaker lookups fall back to User and Assistant for non-LoCoMo conversations (`Mem0Adapter._names`, `EverOSAdapter._speaker_a`). Every question is its own store: a Hindsight bank, a Mem0 user, a rag collection, an OpenViking peer, an EverOS owner pair, a Falda tenant (since 2026-10-06).

## Cost

A question's history is about 490k characters (about 115k tokens), roughly half of all of LoCoMo, so each question costs an extraction system about half a LoCoMo ingest. The full 500 questions is out of reach under the 6-request cap; runs start with a 6-question pilot (one per type) to measure cost, then a sized subset.

**Clean stops (D110).** `results/jobs/pause-longmemeval` (or `pause-longmemeval-<system>`) makes the runner exit with code 75 before its next session; started again, it resumes there. The EverOS recycler uses it (`--pause-file`), so a recycle never stops a session half-sent (D106).
