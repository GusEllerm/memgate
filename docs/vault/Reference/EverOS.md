---
type: reference
status: active
authority: reference
summary: "EverOS 1.4.1 (EverMind-AI, Apache-2.0): local-first memory over Markdown, SQLite and LanceDB; messages are cut into per-session memory cells and episodes with atomic facts; search filters on session_id IN (...) before ranking and writes nothing. Profiles and reflection span sessions and must be off. Benchmarked 2026-10-04."
created: 2026-10-04
updated: 2026-10-04
tags: [memgate, reference, survey, everos]
---

# EverOS

*Read 2026-10-04 at EverMind-AI/EverOS d2aa949 (2026-10-01) by the feasibility sweep in [[2026-10-04 Benchmark breadth]]; benchmarked from the pip release 1.4.1. On the accepted backup shortlist ([[Architecture Survey]]); listed in [[Memory System Landscape]].*

**Verdict.** A good fit at level A of [[Permission Layer]] once the cross-session strategies are off: the label-set ID goes in the session, episodes never cross a session, and every recall path takes a "session_id IN (...)" pre-filter. Search writes nothing.

## What it is

- **Runs:** one server per root directory (everos server start), no external services: Markdown files are the source of truth, indexed into SQLite and LanceDB. Extraction and ranking live in pinned everalgo packages.
- **Memory model:** messages from senders (each sender is an owner); a boundary detector cuts a session's stream into memory cells, each written as an episode (subject, dated narrative) with atomic facts; offline strategies (atomic facts, profile clustering, profile extraction, optional foresight and reflection) run in the background.
- **Models:** any OpenAI-compatible LLM (max tokens only through an extra-parameters setting); embeddings only from an OpenAI-compatible endpoint, **fixed at 1024 dimensions** in every table.
- **Completion signal:** none in the API. EverOS's own harness polls its SQLite state (the indexing queue and running strategy jobs) until it is quiet; jobs still queued for a worker are invisible to that check.

## Fit with our label model

| Requirement | Fit | Why |
| --- | --- | --- |
| Label on every item | Yes | The label-set ID is the session (owner, app and project are injected and cannot be filtered on) |
| List filter inside the search | Yes | "session_id IN (...)" is rendered into the LanceDB query, which pre-filters by default; beyond about 130k rows (approximate index) a selective filter may return fewer than k |
| Consolidation within a label set | Yes, with two strategies off | Cells and episodes are per session. Profile clustering and extraction span every session of an owner, and reflection merges episodes across sessions (writing them with no session): both must be off |
| Recall without side effects | Yes | "The manager never writes to storage" |
| Lineage | Yes | Atomic facts point to their episode; episodes to their session |
| Isolation between projects | **No** (found 2026-10-04) | Index entries are keyed by owner, date and counter, not by project or app: two projects that reuse an owner ID overwrite each other's entries in search (one project's episodes vanished from search after another wrote the same owners). Owners must be unique across the whole store; never rely on app or project as a boundary |

## As benchmarked

- **LoCoMo:** EverOS's own harness's protocol (`EverOSAdapter` in [[LoCoMo Harness]]): one session per LoCoMo session, both speakers as user messages filed under their own owners, timestamps 30 s apart, batches of 50 then a flush; search "hybrid" (BM25 + dense, no LLM) over speaker A's owner, episodes rendered "subject: episode".
- **Embeddings:** bge-small's 384 dimensions zero-padded to 1024 by our embeddings server (cosine unchanged).
- **Selective:** four permission strategies, the session as the scope ([[Selective Memory Benchmark]]).
- **Timeouts:** EverOS's LLM timeout (60 s by default) counts time queued at a shared gateway; under our 6-request cap 22 calls timed out and failed their adds with HTTP 500, so it is raised to 1,200 s and adds are retried.
- **Budget:** an episode is about 1,000 characters, so k = 20 returns several times the text other systems return.

## Vendor claims

LoCoMo 94.42 and LongMemEval 94.00 (benchmarks/README.md), using search method "llm_multiround" (an LLM decider inside retrieval) and its own answer prompt and lenient judge. Not comparable to our LLM-free retrieval and strict judge.
