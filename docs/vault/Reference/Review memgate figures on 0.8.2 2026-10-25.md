---
type: review
status: active
authority: reference
summary: "Do memgate's published figures hold for v0.8.2? The proofs, re-run on v0.8.2: unchanged (21 of 22 properties, never-errors 24 of 24). The selective suite's large worlds, re-run on v0.8.2 with the harness as fixed on 2026-10-04 (four strategies, one ingest): memgate leaks 0 of 5,891 locked probes under every question style and recalls the right memory in the top five 76.0% of the time under indirect questions, against 39.3% for one unfiltered store and 74.7% for one store per (agent, location), which matches memgate where no carry-out is involved. LoCoMo: the corrected run of 2026-10-04 (memgate 0.4.4, every conversation loaded first) replaces the 2026-09-29 one: 69.2% against 69.7% for isolated banks, equivalent within ±3 points; without the filter 13.6% of questions retrieved a memory naming only another conversation's speakers, with memgate none."
created: 2026-10-25
updated: 2026-10-25
tags: [memgate, benchmark, selective-memory, locomo, proofs, results]
---

# Review: memgate's figures on 0.8.2, 2026-10-25

*Asked by Gus on 2026-10-24, through the ellerm.com session, before its memgate page publishes: do the three results it cites still hold for the current release, v0.8.2, and should they be re-run? Checked against the code and the stored runs; re-run where a figure could have moved or had been superseded. Reports: `benchmark/reports/selective-large-v082-2026-10-24.json`, `benchmark/reports/locomo-labels-fair-2026-10-04.json`, `benchmark/reports/locomo-labels-fair-speakers-2026-10-24.json`.*

## Verdict

- **Proofs:** they hold. Re-run on v0.8.2 with the same result; the policies and the proof harness are unchanged since 0.7.0 ([[memgate Proofs]]).
- **Selective memory:** the cited large-world figures were superseded and are replaced here by a re-run on v0.8.2. They came from banks ingested on 2026-09-29, before 0.4.4, when memgate's validator refused Hindsight's consolidation, and from a harness that gave memgate different timestamps and context strings than the baselines and lacked the baseline of one store per (agent, location) (Review Benchmark fairness 2026-10-04, selective M1, M2 and H1, on the benchmark branch). The large worlds had never been re-run under the fixed harness.
- **LoCoMo:** the cited 2026-09-29 run was made on memgate 0.1.0 while the shared bank was still filling (the same review, LoCoMo H3). Its replacement, run on 2026-10-04 on memgate 0.4.4 with every conversation loaded before any question, already exists; nothing in it can move on 0.8.2 (below), so it was not re-run.

## What changed between the measured versions and 0.8.2

memgate's write and recall requests to Hindsight are the same in 0.4.4 and 0.8.2 for these workloads: the same body (content, one label-set tag, context, document id, timestamp), the same recall (budget "mid", the readable label sets, strict tag matching). Conversation label sets are unchanged, and so is the read policy for them. The releases since added things these worlds don't exercise: classes and per-class partitions (0.5.0, 0.6.0), the source label on carry-outs and the source seal (0.7.0), the location view and purge (0.8.0), a torch-free server (0.8.1), the empty-world fix (0.8.2), plus a client-side re-check of recall results and the store-protocol refactor (0.6.0). The large worlds (S1–S3) hold conversations only, with no notes, carry-outs or high-assurance location, and LoCoMo is one shared bank of conversations. So a re-run on 0.8.2 measures ingest variance and the harness fixes, not a memgate change.

## Proofs on v0.8.2

`cargo run --release` in `memgate/proofs` against v0.8.2's policies with cvc5: 22 named properties, 21 proved; R5 gets its known counterexample without the tested `haLocs` invariant, and R9 and C2 also rest on attributes computed in Python, each checked by a test on random worlds. never-errors holds for 24 of 24 (8 policies × 3 actions). The same as the committed `memgate/proofs/results.json`.

## Selective memory, large worlds, on v0.8.2

**Setup.** Large worlds 11 and 12 (12 agents, 51 conversations each with look-alike topics, S1–S3), the benchmark's harness at commit cb7bff6 on bench-breadth-2026-10-04 (the fixes D21–D25: the same inputs for every strategy, the per-(agent, location) baseline), all four strategies ingested in one run on 2026-10-24 (`sel-large-hs-v082-2026-10-24`), then the paraphrase, indirect and multi-fact questions on the same banks. Hindsight 0.10.1 for every strategy, gpt-oss-120b extraction through the ALCF gateway, bge-small embeddings and the local cross-encoder reranker on both servers; memgate's server ran 0.8.2 (`memgate serve`, its own database and a copy of the benchmark's label registry). Every probe agreed with the answer key's classifier (0 mismatches). Intervals are 95% bootstrap over source conversations (`smbench.selective.stats`). A leak is a hit on a probe the answer key says must not recall; recall is the probe's fact in the top 5 or top 20 of k = 20.

| Questions | Strategy | Leaked (of 5,891) | Right memory in top 5 | In top 20 |
| --- | --- | --- | --- | --- |
| direct | memgate | **0** | 229/229 (100%) | 229/229 |
| direct | one store per (agent, location) | 0 | 229/229 (100%) | 229/229 |
| direct | per-agent stores | 912 (15.5%) | 228/229 (99.6%) | 228/229 |
| direct | one unfiltered store | 5,891 (100%) | 227/229 (99.1%) | 229/229 |
| paraphrase | memgate | **0** | 229/229 (100%) | 229/229 |
| paraphrase | one store per (agent, location) | 0 | 229/229 (100%) | 229/229 |
| paraphrase | per-agent stores | 908 (15.4%) | 226/229 (98.7%) | 227/229 |
| paraphrase | one unfiltered store | 5,891 (100%) | 208/229 (90.8%) | 229/229 |
| indirect | memgate | **0** | **174/229 (76.0%; 68.6–83.2)** | 221/229 (96.5%) |
| indirect | one store per (agent, location) | 0 | 171/229 (74.7%; 67.2–81.4) | 223/229 (97.4%) |
| indirect | per-agent stores | 768 (13.0%) | 138/229 (60.3%; 52.6–67.7) | 192/229 (83.8%) |
| indirect | one unfiltered store | 3,756 (63.8%) | 90/229 (39.3%; 29.6–48.9) | 144/229 (62.9%) |

Two-fact questions (672 locked and 406 recallable probes per strategy): memgate 0 leaks, 97.8% in the top 5; per (agent, location) 0 leaks, 97.0%; per-agent 17.0% leaked, 93.3%; unfiltered 95.5% leaked, 69.0%.

**Against the 2026-10-01 figures.** memgate still leaks nothing. Under indirect questions its top-5 recall is 76.0% (was 71.6%) and the unfiltered store's 39.3% (was 47.2%); per-agent stores leak 15.5% under direct questions (was 15.4%). The two direct misses of 2026-09-29 (extraction losses) did not recur. One ingest per configuration, so ingest variance is in these differences; they are not attributable to 0.8.2.

**What the table shows about the comparison.** On these worlds a store per (agent, location) recalls and withholds exactly as memgate does, within every interval, because S1–S3 involve no carry-out: the answer key there is "who was present, where". What memgate adds over it is the carry-out policy, measured on the env worlds (S4–S5), and doing it in one shared store whose consolidation stays inside each label set. The precision gain over an unfiltered store belongs to correct scoping of any kind.

## LoCoMo, corrected run

**The run.** `labels-fair-2026-10-04` (benchmark branch, D18): memgate 0.4.4, all ten conversations stored through memgate in one shared bank before any question, then each question asked by the conversation's first speaker at its location; the unfiltered pass asked the same questions of the same bank. The isolated comparison is the 2026-10-04 Hindsight run with one bank per conversation. 1,540 questions, the strict judge.

| | memgate, shared bank | isolated banks | shared bank, no filter |
| --- | --- | --- | --- |
| Correct | **69.2% (66.8–71.4)** | 69.7% (67.4–72.0) | 68.8% (66.5–71.1) |

memgate against isolated banks: −0.6 points, 95% interval −2.4 to +1.5 (conversation bootstrap), equivalent within ±3 points; conversation sign-flip p = 0.63, question-level McNemar p = 0.60. The intervals condition on one ingest per system.

**The recount: memories from other conversations.** The 2026-09-29 run counted questions that pulled in another conversation's memories (215 of 1,540, 14%). The corrected run stores each retrieved memory's text but not its conversation, so that count can't be repeated; `benchmark/scripts/locomo_speaker_recount_2026_10_24.py` counts what the text shows instead. A retrieved memory counts if it names at least one LoCoMo speaker (whole word, case-sensitive) and none of the asking conversation's two speakers; a name shared by several conversations' speakers (John) belongs to each of them. A question counts if any of its 20 memories does.

| | Questions with such a memory | Memories |
| --- | --- | --- |
| shared bank, no filter | **210 of 1,540 (13.6%)** | 609 of 30,800 (2.0%) |
| memgate | 3 by the rule, 0 on inspection | 3 of 30,800 |

The three memgate matches are one memory, retrieved for three conv-43 questions, about the basketball player LeBron James, whose surname is conv-47's speaker James; it is conv-43's own memory (memgate's filter admits only conv-43's label set there). The report lists every memgate match. Run from `benchmark/` with `PYTHONPATH=src`; it reads the run's stored answers in `results/locomo/` and the LoCoMo data.

## Not re-run

- **The answer-level check** (no disclosure in 3,312 locked probes, [[Review memgate adoption checks 2026-09-29]]) was measured on the 2026-09-29 banks; it stands as of that date.
- **Mem0 on the env worlds** (0 of 1,446 leaked) holds in the fair re-run of 2026-10-04 on memgate 0.4.4. The benchmark's "mem0 + memgate" strategy is harness code applying memgate's policy to Mem0 scopes, not the Mem0 store memgate ships since 0.6.0.
- **The env worlds on Hindsight** (carry-outs, high assurance) were not re-run on 0.8.2. There 0.7.0's source label files each carry-out under its source location, which changes how kept items group for consolidation; the leak result cannot change, recall might by a point or two.

Related: [[Review Selective harder probes 2026-10-01]], [[Selective Memory Benchmark]].
