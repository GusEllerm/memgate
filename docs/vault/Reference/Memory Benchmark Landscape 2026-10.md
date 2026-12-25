---
type: reference
status: active
authority: reference
summary: "Survey of agent-memory benchmarks (2024–2026) and of scientific-knowledge memory benchmarks, for extending smbench beyond LoCoMo and LongMemEval: HaluMem is the only established benchmark scoring encoding separately (recommended next), BEAM is the vendors' third standard (runner-up), and nothing existing covers scientific campaigns with epistemic status, so a purpose-built benchmark is needed."
created: 2026-10-07
updated: 2026-10-07
tags: [memgate, reference, benchmark, survey]
---

# Memory benchmark landscape (October 2026)

*Two research sweeps on 2026-10-07 for [[2026-10-04 Benchmark breadth]]: one on general agent-memory benchmarks, one on scientific-knowledge memory. Gus's aim is to generalise the benchmark set, especially toward scientific knowledge. He wants to measure **encoding probability**, the chance the correct facts are caught when memory is distilled, and **scientific recall**, the chance the correct facts are recalled in a given context. Key claims were checked against primary sources (marked ✔).*

## General agent-memory benchmarks

| Benchmark | Measures | Size | Licence | Scores encoding? | Adoption |
| --- | --- | --- | --- | --- | --- |
| **HaluMem** (Chen et al., MemTensor; arXiv 2511.03506; EMNLP 2026) | Extraction (recall, precision, false-memory resistance), updates (correct, hallucinated, omitted), end-to-end QA in six types | Medium: 20 users, 1,387 sessions, 3.2M tokens, 14,948 memory points, 3,467 questions ✔; Long: about 1M tokens per user | CC BY-NC-ND 4.0 ✔ (run it; publish no derived rows) | **Yes**, needs a memory-listing call per system | 53 citations; reported by MemOS and EverMind; authors are a vendor (MemOS) |
| **BEAM** (Tavakoli et al.; arXiv 2510.27246; ICLR 2026) | Ten abilities (abstention, contradiction resolution, event ordering, extraction, instruction following, knowledge update, multi-session, preference, summarisation, temporal) at 128K–10M tokens | 100 conversations (20 / 35 / 35 at 100K / 500K / 1M, plus 10M), 2,000 questions ✔ | CC BY-SA 4.0 ✔, code MIT | No (retrieval recall as a diagnostic) | Six vendors report it, each with different models (Hindsight 73.4 / 71.1 / 73.9 / 64.1 ✔, models unstated); official scorer had bugs (partial credit dropped before 2026-08-30; judge not shown the question) |
| MemoryAgentBench (ICLR 2026) | Accurate retrieval, test-time learning, long-range understanding, conflict resolution | 14 tasks, about 25M tokens in all | MIT | No | 253 citations; no major vendor reports it |
| PersonaMem v2, LongMemEval-V2, LoCoMo-Plus, ConvoMem, AMemGym, Memora, MemBench, MemoryBench, agent-loop benchmarks (MemoryArena, DolphinBench, MEMTRACK, Evo-Memory) | Various | — | — | Mostly no | See the sweep notes; less suited (multiple choice, per-question haystacks, agent loops, too small or too new) |

Context: MemTensor's OmniMemEval ran 14 systems under one answer model and judge, and self-reported scores fell 10–30 points. An audit found 6.4% of LoCoMo's gold answers wrong. Both support the fixed-model approach this benchmark takes.

## Scientific-knowledge memory

**Nothing existing combines multi-session scientific campaigns, gold facts typed by epistemic status, and encoding scored separately from recall.** Resources that each cover a part:

- **DiscoveryWorld** (AllenAI, NeurIPS 2024; Apache-2.0): 120 campaigns against a hidden world. Its released agent logs come with yes/no knowledge questions meant to be asked of whatever an agent accumulated. Scorecards are small, and agents rarely find the law.
- **Scientific Recall Bench** (Sheverev, Finkelstein, Nikolenko; arXiv 2607.16848, July 2026; data CC-BY, harness Apache-2.0) ✔: 81 + 252 full-text papers, 164 audited questions, eight systems compared at a fixed character budget. Hindsight, Mem0, Cognee and Graphiti are among them; on PAIM at about 30K characters, Simple RAG scores 7.25, Mem0 6.97 and Hindsight 6.53. Recall only; new.
- **HaluMem**: the encoding protocol, not scientific.
- **BoxingGym, NewtonBench**: cheap environments with exact hidden laws (ground truth for best-known values and refuted hypotheses); single episodes.
- **BioRED, Evidence Inference 2.0**: papers with every finding annotated, including null results; single papers.
- **WhatWorkedBench** (arXiv 2609.27490, September 2026) ✔: 1,248 configuration records with measured outcomes, a substrate for coverage, best-known and negative facts; licence unclear.

## Recommendation

1. **HaluMem-Medium next**, as the general encoding benchmark: it measures encoding probability outside science and explains end-to-end scores. Needs a `memories()` listing method on every adapter, which the scientific benchmark needs too. About 5–7 development days. Judging is heavy (about 25–40k calls per system), so sample the accuracy step.
2. **A purpose-built scientific-campaign benchmark**, the core of Gus's interest. A hidden world with complete ground truth (a response surface or an exact law). A scripted campaign agent writes notebook-style sessions. Each session gets a typed fact ledger: best-known with when it was superseded, negative, coverage, hypothesis with its later fate, and planted non-facts. Encoding is scored by reading each store HaluMem-style, including status errors such as a hypothesis stored as fact. Recall is scored by probes in context at a fixed budget. This reuses the selective-memory suite's planted-fact and probe machinery. About 30 campaigns × 15–20 sessions, comparable to LoCoMo in cost. Outside checks: Scientific Recall Bench and DiscoveryWorld logs.
3. **BEAM's 100K tier** later, as a cheap head-to-head with vendor claims (about 38% of the LongMemEval-60 ingest). The larger tiers are out of reach on the shared endpoint.

Sweep notes and downloaded files: the session scratchpad (research-bench/, research-sci/).
