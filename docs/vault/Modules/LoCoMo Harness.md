---
type: module
status: active
authority: describes
summary: "Runs LoCoMo against one memory system through a common adapter: ingest sessions, wait for background processing, retrieve k memories per question, answer with gpt-oss-120b, grade with Nemotron 3 Ultra, and score judge accuracy and F1 per category."
created: 2026-09-28
updated: 2026-10-04
tags: [module, benchmark, locomo]
---

# LoCoMo Harness

> [!abstract] Role
> Efficacy runs where the memory system is the only thing that varies: same transcripts, same embedder, same retrieval depth, same answer prompt, same judge.

Code: `benchmark/src/smbench/locomo/run.py`, with `benchmark/src/smbench/locomo/data.py`, `benchmark/src/smbench/locomo/prompts.py` and `benchmark/src/smbench/locomo/metrics.py`. Adapters live in `benchmark/src/smbench/adapters/`. Plan in [[Benchmark Plan]]; all LLM traffic goes through the [[ALCF Gateway]].

## How a run works

1. **Load.** `load` reads LoCoMo (CC BY-NC 4.0, downloaded and hash-checked by `benchmark/scripts/get_locomo.sh`, never committed).
   - `sessions` turns each conversation into dated sessions, adding image captions to turns that share an image.
   - `questions` drops category 5 (adversarial) by convention, leaving 1,540 of 1,986 questions.
2. **Ingest.** `Runner.ingest` gives every session to the adapter's `ingest_session`, then calls `finalize`, which waits for background extraction and consolidation. Progress goes to state.json, so a run resumes where it stopped. With --skip-ingest (questions only), `finalize` still runs first.
   - What the system reports about its background work at the end is kept in state.json (`Runner._record_finalize`, since 2026-10-04): Hindsight's operation status counts, OpenViking's commit task statuses, EverOS's lost strategy events. Failures warn instead of passing silently.
   - `--store-from <run id>` answers from an earlier run's stores (banks, collections) without ingesting; `--ingest-only` ingests and stops, so a run whose store is shared (memgate's bank) can ingest every conversation before any question is asked.
3. **Answer and grade.** `Runner.questions` runs questions in parallel (3 per process in the full-run scripts); the gateway still caps ALCF at 6. For each question it:
   - retrieves k = 20 memories;
   - answers with the shared `ANSWER` prompt on gpt-oss-120b through `Runner._answer`, which retries an empty reply or one cut off at max_tokens with a larger limit;
   - grades with the `JUDGE` prompt on nemotron-3-ultra through `Runner._judge`, which retries empty or unreadable replies (`_json_label` reads INCORRECT and NOT CORRECT as WRONG); `Runner.rejudge` re-grades any row left without a label;
   - appends one line to answers.jsonl, with the rendered memories and their total size (`retrieved_chars`).
4. **Score.** `summarise` reports judge accuracy (primary) and token `f1`, overall and per category (`CATEGORIES`: multi-hop, temporal, open-domain, single-hop). An unjudged row counts as wrong. The run's settings and timings are saved in summary.json.

## What every system is given, and how its memories are shown

- **The same text.** Every system ingests the same turns, in order, with speaker names and image captions, one session at a time, with the session's date in whatever channel the system has (Hindsight's timestamp, Mem0's extraction date, OpenViking's and EverOS's per-message timestamps).
- **One date rendering** (`Memory.render`, since 2026-10-04): `[said 8 May 2023; event 2022] text`. "said" is the session a memory came from (`day`); "event" is when the thing it describes happened, only for systems that work it out (Hindsight's occurred_start/end, at the precision given: a day, a month, a year or a range, `period`). `ANSWER` resolves relative dates against "said". Before 2026-10-04 Hindsight's prefix was the event date and the others' the session date, under one prompt sentence that covered both, and coarse event dates rendered as false precise dates.
- **Judging dates.** `JUDGE` marks a date inside the gold period CORRECT and a wider period WRONG (made explicit 2026-10-04, after the judge disagreed with itself on over-precise dates).

## Adapters

`MemoryAdapter` is the protocol: `ingest_session`, `finalize`, `search`, `describe`. `load_adapter` picks the system. All use `EMBEDDER` (BAAI/bge-small-en-v1.5).

| Adapter | Setup and decisions |
| --- | --- |
| `HindsightAdapter` | Talks to hindsight-api 0.10.1 started by `benchmark/scripts/serve_hindsight.sh`, bound to 127.0.0.1 (since 2026-09-29). LLM via the gateway; LLM trace and OTel off. Setup: one bank per conversation; one synchronous retain per session transcript with its timestamp; `finalize` polls the bank's operations until every one is completed, failed or cancelled. Hindsight reports "processing"; an earlier check that looked only for pending, running or queued returned early and let questions start mid-consolidation, and was fixed 2026-09-28; recall with budget "mid", first k results. The client runs its own event loop, so there is one client per worker thread |
| `MemgateAdapter` | LoCoMo with labels on ([[memgate Hindsight Adapter]]), against the gated Hindsight on port 8890. **All ten conversations share one bank** (SMBENCH_BANK), so memgate has something to lock. Each conversation takes place at its own location (`location_id`) between its two speakers (`agent_id`), and each session is stored with memgate's remember under that location and pair, keyed by conversation and session (since 2026-10-04), so a session re-sent after an interruption replaces itself. Each question is asked by the first speaker at that location, so memgate must hide the other nine conversations and keep this one fully readable. `finalize` waits on the whole shared bank. System `memgate-nofilter` searches the same bank with no filter (the validator's internal role), to show what the filter prevents. `add_to_world` adds the LoCoMo environment (carry-out none), locations and speakers to the gate's world; the gated server must be restarted after it |
| `Mem0Adapter` | mem0ai 2.2.0 in-process with local Qdrant, fastembed and telemetry off. One add per session, speaker A as user and B as assistant, names kept in the text. Three fixes, all needed for a fair run: **max_tokens raised to 8000**, because Mem0's 2000 cut gpt-oss-120b's extraction off mid-JSON and silently stored nothing; **extraction dated to the session** via `_resolve_session_dates`, because the OSS add() anchors "yesterday" to today's wall clock (the Platform's timestamp does the same job); and since 2026-10-04 **its NLP extra is required** (`require_nlp`: spaCy and en_core_web_sm), because without it Mem0 silently skips entity extraction, linking and the entity boost (the 2026-09-28 run had none). Memories Mem0 writes about "User" or "Assistant" are rendered with the names sent in those roles; each memory carries its session's date as metadata (ISO since 2026-10-04; older stores' date text, LoCoMo's or LongMemEval's, is parsed), rendered as "said" |
| `OpenVikingAdapter` | OpenViking 0.4.23 (`benchmark/src/smbench/adapters/openviking.py`, server from `benchmark/scripts/serve_openviking.sh`, model through the gateway, embeddings from the local server). OpenViking's own LoCoMo importer's protocol: one OpenViking session per LoCoMo session, every turn a `role=user` message "Speaker: text" with `created_at` = session date + i s, memories written to a peer scope (the conversation), working memory off, memory types entities, events, preferences and profile; commit, and wait for the commit task before the next session (OpenViking completes it only after its own queues drain, so `finalize` waits for nothing more; the server-wide wait would also wait for every other run on the server). Search: `find` over the peer's memory directory, memory records only (level 2), no score threshold, no reranker; event records sit under a date directory, rendered as "said" |
| `EverOSAdapter` | EverOS 1.4.1 (`benchmark/src/smbench/adapters/everos.py`, server from `benchmark/scripts/serve_everos.sh`). EverOS's own LoCoMo protocol: one session per LoCoMo session, turns as `role=user` under each speaker's owner with timestamp + i×30 s, added in batches of 50 and flushed (`EverOSClient.add` retries a server error; EverOS de-duplicates a re-sent unflushed message); `finalize` waits until indexing and strategy runs are idle three samples in a row. Search: method "hybrid" (BM25 + dense, no LLM), top k episodes over speaker A's owner, rendered "subject: episode". Profile clustering, profile extraction and reflection are off, and its LLM timeout is raised from 60 s to 1,200 s, since time queued at the shared gateway counts against it. EverOS's vectors are fixed at 1024-d, so the embeddings server zero-pads bge-small's 384 (cosine unchanged). Its published score used "llm_multiround" (an LLM in the retrieval loop); "hybrid" keeps every system's search LLM-free. An episode is about 1,000 characters, so 20 of them give the answer model several times the text other systems return |

| `RagAdapter` | **Baseline, no memory system** (2026-10-04). Every turn is one item (`Speaker: text`, image captions kept), dated with its session's date text and embedded with the shared embedder in a local Qdrant collection (`VectorStore` in `benchmark/src/smbench/adapters/rag.py`); search returns the k nearest turns by cosine, with no reranker. It separates what a memory system adds (extraction, consolidation, ranking) from simply storing what was said. Runs in `.venvs/mem0` (fastembed, qdrant-client) |
| `RagPlusAdapter` | **Stronger baseline, no memory system** (2026-10-04). rag's items, found by hybrid search (`HybridStore`: bge-small dense and fastembed's BM25 sparse vectors in one Qdrant collection, reciprocal-rank fused, top 50), reranked by the cross-encoder Hindsight uses (ms-marco-MiniLM-L-6-v2), the best 10 hits widened by one turn each side and overlapping windows merged. No LLM at ingest, nothing derived; about the same text per question as the memory systems. Tests how much of a memory system's lead is retrieval quality ([[Memory Systems and RAG]]) |
| `FullContextAdapter` | **Reference, no retrieval** (2026-10-04). Search returns every session of the conversation in order, each dated, whatever the question (k is ignored), so the answer model reads the whole conversation |

Each system runs in its own virtual environment (benchmark/.venvs/, gitignored), with smbench installed into it.

**One embedder for every system.** `benchmark/src/smbench/embedserver.py` (`create_app`, since 2026-10-04) serves the shared embedder as an OpenAI-compatible `POST /v1/embeddings` on port 8412, so systems that only call an embeddings API use the same model as the rest, and none of those calls reach ALCF. Texts are embedded as given (no instruction prefix, newlines flattened), as Mem0's fastembed embedder does; the output matches fastembed called directly. `--pad-to N` zero-pads vectors for systems with a fixed width (EverOS, port 8413). fastembed's ONNX export and the full-precision model Hindsight loads agree to cosine ≥ 0.999998 on LoCoMo turns (top-20 overlap 99.8%), so the two count as one embedder.

## Full runs and monitoring

- `benchmark/scripts/run_locomo_full.sh` runs one process per conversation, N at a time, through `benchmark/scripts/run_locomo_one.sh`.
  - Each process gets its own run ID, so nothing is shared between processes. That matters because Mem0's session-date hook isn't thread-safe.
  - Extra flags go in SMBENCH_EXTRA_ARGS, e.g. --skip-ingest or --ingest-only; SMBENCH_STORE_FROM=<prefix> answers from that run's stores.
  - SMBENCH_VENV picks the virtual environment when it isn't named after the system (memgate runs in hindsight's).
- Runs longer than an agent session's limits go through `benchmark/scripts/jobs.py` (since 2026-10-04): it starts a command detached in its own session, logs it under results/jobs/, and keeps a registry of PIDs, commands and exit codes (`list`, `stop`, and `watch`, which prints each change of state). `benchmark/scripts/bench_env.sh` sets the shared environment (package path, memgate's gate, server state directories).
- `smbench.locomo.watch` (in `benchmark/src/smbench/locomo/watch.py`) is a live terminal view: per-conversation progress, running accuracy, gateway load. --systems picks which systems to show (default hindsight and mem0), e.g. --systems memgate memgate-nofilter.
- `benchmark/src/smbench/locomo/aggregate.py` combines per-conversation runs. It reports:
  - Wilson intervals (`wilson`);
  - for every pair of systems (`paired`): an exact McNemar test (`mcnemar`), the accuracy difference with a 95% interval from a bootstrap over conversations (questions in one conversation are not independent), and an equivalence test at ±3 points (`EQUIVALENCE_MARGIN`, the 90% interval inside the margin), since a non-significant test alone never shows two systems are equal. With fewer than 10 conversations the interval is cluster-robust t on G−1 df (`cluster_t_interval`) and no equivalence is claimed; every interval conditions on one ingest per system; a system given as SYSTEM@PREFIX comes from another run, e.g. hindsight@full-2026-09-28 against a labels-on run;
  - run-to-run variance against an earlier run of the same conversation.
- `benchmark/src/smbench/locomo/rebudget.py` (since 2026-10-04) answers again with every system's stored retrieved list cut to the same character budget or top N, re-answering only rows whose list changed, because k = 20 items is not the same amount of text for every system (an EverOS episode is about 1,900 characters, a Mem0 fact about 150). The budget is filled exactly (`fit_budget`): whole items in rank order, then the next one cut at a word boundary, never over; an earlier cut at whole items left EverOS one episode and was withdrawn (D53). Budget-cut runs are compared only with each other (`eqbudget2500-2026-10-04`, D54).
- `benchmark/src/smbench/locomo/regrade.py` re-grades existing answers with another judge model, and optionally with `JUDGE_LENIENT`, Hindsight's paper-era LoCoMo judge prompt. It writes answers.judge-<model>[-lenient].jsonl beside each run, so it measures how much a score depends on the judge without re-answering.
