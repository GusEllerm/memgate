---
type: module
status: active
authority: describes
summary: "HaluMem-Medium on smbench: memory extraction, updating and QA scored separately (HaluMem's protocol and judge prompts, read unmodified from the authors' checkout), with the benchmark's fixed answer model, shared answer prompt and 6,000-character budget. Every adapter lists its store (memories) for the extraction step."
created: 2026-10-07
updated: 2026-10-08
tags: [module, benchmark, halumem]
---

# HaluMem Harness

> [!abstract] Role
> Measures **encoding** separately from recall: what each system stores after every session, whether it applies updates correctly, and whether it then answers correctly. Added 2026-10-07 at Gus's request ([[2026-10-04 Benchmark breadth]] D83); chosen in [[Memory Benchmark Landscape 2026-10]].

## Pieces

- **Data:** `benchmark/scripts/get_halumem.sh` fetches HaluMem-Medium (20 users, 1,387 sessions, 14,948 gold memory points, 3,467 questions; hash checked) and the authors' repository at a pinned commit, into `benchmark/data/halumem/`.
  - Both are CC BY-NC-ND 4.0, so nothing of theirs is committed.
  - `benchmark/src/smbench/halumem/prompts.py` reads their four evaluation prompts unmodified from the checkout with `ast`, without importing their code.
- **Sessions:** `benchmark/src/smbench/halumem/data.py`. Each user is one store (the uuid). Turns keep their roles as "User" and "Assistant", as in [[LongMemEval Harness]]; HaluMem's own memory points call the user "User".
- **Run:** `benchmark/src/smbench/halumem/run.py`, HaluMem's protocol. Per user, sessions are taken in order:
  1. **Ingest and finalize** the session.
  2. **Extraction:** list the store with the adapter's `memories` and keep what is new since the previous session (`new_items`, a multiset difference). The authors read what each system's add() returned; listing before and after does the same for systems whose ingest returns nothing, and a memory rewritten by an update counts as extracted in that session.
  3. **Update:** for each updated memory point, search with its content, top 10 as the authors do (every search is cut to k items; FALDA's /recall returns its whole budget otherwise, D106).
  4. **Questions:** answer the session's questions from k = 50 memories cut to 6,000 characters (`fit_budget`), with the shared LongMemEval answer prompt dated to the session's end.

  Results go to `results/halumem/<run>/sessions.jsonl`, with each system's finalize report; state.json makes runs resumable, and `listings/<user>.json` keeps the listing after each session, so a resumed user's next extraction is taken against it (D106). To stop runs cleanly, create `results/jobs/pause-halumem` (or `pause-halumem-<system>`): each runner exits with code 75 before its next session.
- **Judge:** `benchmark/src/smbench/halumem/judge.py` applies the authors' four prompts with the benchmark's judge model, giving integrity, accuracy, update and question verdicts. `--accuracy-sample` judges a stable fraction of extracted memories (a hash of the item's key, so a smaller sample is a subset of a larger one); the full runs use 25% for every system, and `aggregate --accuracy-sample` counts only that sample, so systems judged at different rates compare.
- **Metrics:** `benchmark/src/smbench/halumem/aggregate.py` ports the authors' `aggregate_eval_results`:
  - recall and weighted recall;
  - target and weighted accuracy;
  - interference accuracy (planted false memories not stored);
  - F1;
  - update shares Correct, Hallucination, Omission, Other;
  - question shares Correct, Hallucination, Omission, overall and by type.

## What each system lists as its memories (`memories`)

| System | Units listed |
| --- | --- |
| rag, rag-plus, rag-rerank | Every stored turn. High recall by construction; accuracy is judged on a sample |
| Mem0 | Its memories (`get_all`) |
| Hindsight | Its memory units that are not invalidated: world and experience facts and consolidated observations |
| OpenViking | Its memory files, read from the workspace. Each bullet of a list file (the profile, an entity's description and relations, a preference topic) is one memory, prefixed with the subject the file gives it (its heading, or the preference's person and topic), because a bullet alone does not say whom it is about. An event is one memory: its summary, without the chat log OpenViking files under it, which is the source it came from (as EverOS's episodes are for its facts) |
| EverOS | Its atomic facts under speaker A's owner, read from its Markdown store. Episodes, which search returns, are the narratives the facts come from |
| FALDA | Its active atoms (`/atoms/query`). Scenes and the core are summaries built from atoms |

## Limits

- The update search takes the top 10 items, which are not the same amount of text for every system (as in the authors' protocol). Questions use the equal 6,000-character budget.
- The data has known gold errors, which the authors acknowledge (their issue #5; 95.7% accuracy reported by annotators).
- A session interrupted before its result line is written is ingested again on resume.
- FALDA runs with `SMBENCH_FALDA_REASK=session`: a store whose window died twice (D69) is asked again at each new session, as FALDA's sweep would keep re-asking between sessions days apart. Users that stalled under the first rule were rewound to their stall with `benchmark/scripts/falda_rewind.py` and continued ([[2026-10-04 Benchmark breadth]] D103).
