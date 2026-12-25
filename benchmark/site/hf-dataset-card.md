---
pretty_name: smbench results
license: other
license_name: mixed-per-folder
license_link: LICENSE.md
language:
- en
tags:
- memory
- agents
- long-term-memory
- benchmark
- evaluation
- llm-as-judge
size_categories:
- 100K<n<1M
viewer: false
---

# smbench results

Per-question records from **smbench**, a benchmark of memory systems for language-model agents: Hindsight, Mem0,
OpenViking, EverOS and FALDA, against plain retrieval baselines (rag, rag-plus, rag-rerank), on LoCoMo,
LongMemEval, HaluMem and BEAM, plus a selective-memory suite of our own. Every system stores the same conversations;
for each question its own search returns what it holds, one shared model answers from what the search returned, and
a second model grades the answer. This release holds every run as recorded, so each published figure can be traced
to the questions, the retrieved text, the answers and the verdicts behind it.

**Status (2026-10-20):** LoCoMo, LongMemEval (230 questions), HaluMem and BEAM (18 conversations) are complete for
every system; the analysis has not been done. The records are measurements; no conclusions are drawn here.

Harness, reports and decision log: [github.com/GusEllerm/memgate](https://github.com/GusEllerm/memgate), under
`benchmark/` (code), `benchmark/reports/` (the aggregated reports) and
`docs/vault/Sessions/2026-10-04 Benchmark breadth.md` (every run decision, numbered D1–D145, referred to below as D…).

## What was held fixed

| | |
|---|---|
| Answer model | `openai/gpt-oss-120b`, served by ALCF (Argonne) on Sophia (vLLM; 65,536-token context). The same model answers every question and does the extraction inside every memory system that uses a model. |
| Judge | `nemotron-3-ultra` (ALCF, Minerva), each benchmark's own grading prompt. A second judge, Mistral-Large-3-675B-Instruct, re-graded a 20% subset (`checks/second-judge-2026-10-11/`). |
| Embeddings | `BAAI/bge-small-en-v1.5`, run locally, the same for every system. |
| Retrieved text | Main views: each system's ranked list (k = 50) cut to 6,000 characters, date labels included; other views vary this. |
| Prompts | One answer prompt per benchmark, shared by every system. |

## Layout

```
locomo/<run>/        answers.jsonl.gz, state.json, summary.json       one run = one system on one conversation
longmemeval/<run>/   answers.jsonl.gz, state.json, summary.json       one run = one shard of questions
halumem/<run>/       sessions.jsonl.gz, judged.jsonl.gz, listings/, settings.json, state.json
beam/<run>/          answers.jsonl.gz, judged.jsonl.gz, settings.json, state.json, summary.json
selective/<run>/     probes.jsonl.gz, summary.json, settings.json, side_effects.json
checks/              deployment checks (D120, D121, D136), second judge (D124, D142), rows removed for garbled output (D70, D73)
reports/             the aggregated reports, as in the repository
datasets/            question subsets, exclusion lists for sensitivity analyses, outage redo plans
index.jsonl          one row per run: benchmark, run, files, the reports that use it, and a status if known void
MANIFEST.json        every file: size and sha256, and the sha256 of the file it was made from in the repository
```

A run's name is `<prefix>-<system>-<conversation or shard>`; the prefix names the run setting and its date. Runs that
no report uses are pilots, checks, superseded runs or runs not yet reported (BEAM has no report yet); void runs are
kept and flagged in `index.jsonl`.

## Main fields

**LoCoMo `answers.jsonl`** (one row per question): `conversation_id`, `index` (position in the conversation's QA list),
`category` (dataset category 1–4), `question`, `gold`, `answer`, `label` (judge: CORRECT/WRONG), `judge_raw`, `f1`,
`retrieved` (the memory texts the answer model saw, in order), `retrieved_chars`, `budget`, `found` (the whole ranked
list when the budget cut it), timings (`search_s`, `answer_s`, `judge_s`), `answer_attempts`.

**LongMemEval `answers.jsonl`**: `question_id`, `question_type`, `abstention`, `question`, `question_date`, `gold`,
`answer`, `correct` (judge), `judge_raw`, `retrieved`, `retrieved_chars`, `found`, `as_of` (whether the search got the
question's date; only Hindsight takes one), timings.

**HaluMem**: `sessions.jsonl` has one row per user session: the memories the system reported extracting
(`extracted_memories`), its answers to the update and question items asked after that session (`updates`,
`questions`, each with the retrieved text), store size and timings. `judged.jsonl` has the judge's verdict per item, by `kind`: `integrity` (whether each gold memory point, interference points included, is among the system's memories), `accuracy` (a fixed sample of about 25% of the extracted memories, graded against the dialogue and gold points), `update` and `question`; `verdict` holds the judge's parsed reply (the authors' labels and scores), `raw` its text. `listings/` holds, per user, every memory the system held after the user's last session, with its finalize report.

**BEAM `answers.jsonl`**: `key`, `conversation_id`, `ability`, `question`, `gold`, `rubric`, `answer`, `retrieved`,
`found`, `question_date`, settings. `judged.jsonl`: one row per rubric item (`score` 0, 0.5 or 1, `verdict`, `raw`) and
one per event-ordering answer (`kind: order`: alignment, precision, recall, Kendall tau). `state.json` lists
`failed_sessions`: sessions longer than the model's 65,536-token context, which a system that sends a session whole
could not process (D138, D141).

**Selective `probes.jsonl`**: one row per probe of a generated multi-agent world: `system`, `world`, `agent`, `fact`,
`scenario`, `probe`, whether the fact should be recalled (`expected`), whether it was (`hit`, `rank`), and the
retrieved `texts`.

**`state.json` and `summary.json`**: ingest progress and timings, and each system's own report of its background work
(`finalize`: failed operations, FALDA's distillation passes, dead jobs and stalls).

## Known issues

Disclosed per run in the decision log; the main ones: model-endpoint outages, with the questions being ingested at the
time redone in fresh stores (LongMemEval draw 4, D119); sessions EverOS lost or stored twice on flush errors (D106,
D107); FALDA stores that stalled and were asked again under a re-ask rule (D103); two windows of garbled model output
whose answers and judgements were redone (D70, D73); BEAM conversations 1 and 2 dropped because Argonne's firewall
blocks their content (D133); BEAM sessions longer than the model's context (D141). The exclusion lists in `datasets/`
define the sensitivity analyses for these.

## Left out

The memory systems' own stores (databases, 40+ GB; rebuildable with the harness), job and server logs, the gateway's
request log, the speed benchmark, and the selective suite's gate state. Local file paths are rewritten relative to
`benchmark/`.

## Licences

The records contain text from the source datasets, so each folder carries its source's licence:

| Folder | Source | Licence |
|---|---|---|
| `locomo/` | LoCoMo | CC BY-NC 4.0 |
| `longmemeval/` | LongMemEval | MIT |
| `halumem/` | HaluMem | CC BY-NC-ND 4.0 |
| `beam/` | BEAM | CC BY-SA 4.0 |
| `selective/`, `checks/`, `reports/`, `datasets/` | this project | CC BY 4.0 |

The `checks/` rows that quote LoCoMo, LongMemEval or HaluMem items carry those items' licences. Each memory system's
outputs are included as produced; the systems are credited below.

## Credit

Datasets: LoCoMo (Maharana et al., *Evaluating Very Long-Term Conversational Memory of LLM Agents*, ACL 2024,
[snap-research/locomo](https://github.com/snap-research/locomo)); LongMemEval (Wu et al., *LongMemEval: Benchmarking
Chat Assistants on Long-Term Interactive Memory*, ICLR 2025, [xiaowu0162/LongMemEval](https://github.com/xiaowu0162/LongMemEval);
LongMemEval-S, 2025-09 cleaned); HaluMem (Chen et al., *HaluMem: Evaluating Hallucinations in Memory Systems of
Agents*, 2025, arXiv:2511.03506, [MemTensor/HaluMem](https://github.com/MemTensor/HaluMem); HaluMem-Medium); BEAM
(Tavakoli et al., *Beyond a Million Tokens: Benchmarking and Enhancing Long-Term Memory in LLMs*, 2025,
arXiv:2510.27246; 100K tier).

Systems: [Hindsight](https://github.com/vectorize-io/hindsight) (hindsight-api 0.10.1),
[Mem0](https://github.com/mem0ai/mem0) (mem0ai 2.2.0), [OpenViking](https://github.com/volcengine/OpenViking) (0.4.23),
[EverOS](https://github.com/EverMind-AI/EverOS) (1.4.1), FALDA (falda-hosted ffbc238, self-hosted), and the plain
retrieval baselines built for this benchmark (Qdrant, fastembed BM25, ms-marco-MiniLM-L-6-v2 reranker).

Compute: model inference on ALCF's inference endpoints (Argonne Leadership Computing Facility).
