---
type: reference
status: active
authority: reference
summary: "OpenViking 0.4.23 (volcengine, AGPL-3.0): a local context server whose LLM extraction writes memories as files into a scope directory and merges only within that scope; find ORs path scopes inside one vector query, so a label set can be a directory. Recall writes nothing since v0.4.22-23. Benchmarked 2026-10-04."
created: 2026-10-04
updated: 2026-10-04
tags: [memgate, reference, survey, openviking]
---

# OpenViking

*Read 2026-10-04 at volcengine/OpenViking 9d9bc85 (v0.4.23 + 11 commits) by the feasibility sweep in [[2026-10-04 Benchmark breadth]]; benchmarked from the pip release 0.4.23. Listed in [[Memory System Landscape]].*

**Verdict.** A good fit at level A of [[Permission Layer]]: each label set is a scope directory, extraction merges only into files of its own scope, and one search covers a list of scopes. Recall has no side effects since v0.4.22–23. AGPL, so we talk to it over HTTP and import none of its code.

## What it is

- **Runs:** one server per workspace (openviking-server, port 1933), fully local on a Mac: a bundled C++ vector engine, a Rust file-system layer and an SQLite queue; no external services. Dev mode (no root key, localhost only) takes identity from request headers.
- **Memory model:** sessions of messages; a commit archives the session and runs extraction in the background into typed memory files (entities, events, preferences, profile, and others) under the user's or a peer's directory, with templated directory overviews. Event files sit under a date directory (the session's date).
- **Models:** any OpenAI-compatible LLM ("vlm": base URL, model, max tokens); embeddings from an OpenAI-compatible endpoint with a configurable dimension. Extraction output is a text DSL parsed from the reply; no tool calls, no structured output.
- **Completion signal:** commit returns a task ID; the task reports completed or failed. A whole-server wait endpoint drains every queue.

## Fit with our label model

| Requirement | Fit | Why |
| --- | --- | --- |
| Label on every item | Yes | The label-set ID is the scope directory (a peer under one user) |
| List filter inside the search | Yes | find ANDs the tenant filter, an OR over path scopes for every target directory, and the level into one call; the vector engine filters before KNN |
| Consolidation within a label set | Yes | Extraction prefetches and merges into the top existing files of the write scope only; events are add-only |
| Recall without side effects | Yes (since v0.4.22–23) | The usage endpoint that fed the hotness score was removed in v0.4.22, hotness weighting in v0.4.23; nothing increments the counter |
| Lineage | Partial | Each commit archives the source messages beside the memories it changed |

**Pitfalls.**
- find drops hits scoring at or below 0.1 by default (a rerank threshold that applies without a reranker): pass a threshold explicitly.
- As ROOT (dev mode) an empty target searches every user: always pass explicit target directories.
- A user's first sessions created concurrently race to create its directories (a lock timeout, HTTP 500): create one session first.
- The recursive directory listing stops three levels below where it starts, above the memory files; count files in the workspace on disk instead.
- The server-wide wait endpoint waits for every queue on the server, including other users' work.
- Extraction runs after commit returns; if the model endpoint fails, the commit task fails and the session holds no memories. A committed session can't be extracted again (extract reads only live messages), so it has to be re-sent under a new session ID (the adapter does this, then raises).

## As benchmarked

- **LoCoMo:** OpenViking's own importer's protocol (`OpenVikingAdapter` in [[LoCoMo Harness]]): one session per LoCoMo session, turns as user messages with per-message timestamps, memories into a peer scope per conversation, working memory off; search over memory records only (level 2), no threshold, no reranker, no query planner.
- **LongMemEval:** the same protocol (every turn role=user "Speaker: text" from one peer). Real roles, the way OpenViking's chat-log importers replay Claude Code or Codex logs (`OpenVikingAdapter` with `roles=True`, system `openviking-roles`), extract nothing from role=assistant turns under the peer-only memory policy used here: in a smoke test the assistant's peer stayed empty and its recommendation was lost. Keeping assistant content with real roles needs self memory on, which is shared by every conversation under one user, so a user per question (2026-10-05, D65).
- **Selective:** four permission strategies, each scope a peer directory ([[Selective Memory Benchmark]]).
- **Measured:** about 33 s of extraction per LoCoMo session under the shared endpoint, about 7 memory files per session.

## Vendor claims

LoCoMo 80.3–82.9% (README), from agent integrations on version 0.3.22 with Doubao models, not from the in-repo harness. Not comparable to our retrieval-then-shared-answer protocol.
