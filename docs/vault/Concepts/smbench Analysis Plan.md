---
type: concept
status: fixed
authority: proposal
summary: "Draft analysis plan for smbench's later write-up, to be fixed before the final data are opened. It sets out the questions the write-up may answer (primary, secondary, exploratory), one reference chosen in advance (rag-rerank) with small Holm families per benchmark, the clustering unit and the tests for each benchmark, a ±3-point equivalence margin, how ingest variation limits claims, the sensitivity analyses, reporting rules, how deviations are recorded, and the decisions left to Gus. It draws no conclusions."
created: 2026-10-09
updated: 2026-10-09
tags: [benchmark, smbench, analysis-plan, statistics]
---

# smbench analysis plan

> [!abstract] What this is
> The benchmark page shows data and method only (Gus, 2026-10-09; [[2026-10-04 Benchmark breadth]] D105). Drawing inferences is a later, separate step for the team. This plan fixes in advance how those inferences will be drawn, so that comparisons, tests and thresholds are not chosen after the final numbers are seen. Claude drafted it for Gus to edit (D110). It states each choice with its reason and lists the decisions that are Gus's in section 9. **It draws no conclusion about any system.** Every number quoted here describes variance, sample size or power. None compares one system with another.

> [!success] Fixed 2026-10-11
> Gus decided the 18 open questions on 2026-10-11 (section 9, column "Decided"); this commit, with `status: fixed`, is the registration. Data seen before it: LoCoMo's first ingests and every LoCoMo view; LongMemEval's 120 questions; the BEAM pilot (conversations 4 and 15); HaluMem for rag, Mem0, OpenViking and Hindsight. Unseen at fixing, and not scored before it: HaluMem for EverOS, FALDA (both profiles), rag-rerank, rag-plus and OpenViking's summary rendering; the second LoCoMo ingests of EverOS, OpenViking and FALDA; FALDA's science profile on LongMemEval; the rest of BEAM; LongMemEval's fourth draw (O18).

Sources: [[LoCoMo Harness]], [[LongMemEval Harness]], [[HaluMem Harness]], [[Benchmark Site]], [[Memory Benchmark Landscape 2026-10]]. The validation-gate style follows [[Scientific Campaign Memory Benchmark]] (G0b, pre-registration). Code: `benchmark/src/smbench/locomo/aggregate.py`, `benchmark/src/smbench/longmemeval/aggregate.py`, `benchmark/src/smbench/halumem/aggregate.py`.

## 1. How the plan is fixed, and what has already been seen

**Fixing.** Once Gus has edited this note and set `status: fixed`, that commit (hash and date) is the registration. Until then, no final aggregate is computed for data still to come (table below). Progress lines such as sessions done, failures and stalls may be watched. Scores may not. Bootstrap seeds and resample counts are part of the plan: seed 0 and 10,000 resamples everywhere. LoCoMo currently uses 4,000, which is to be raised (appendix B).

**Earlier readings are not inherited.** The decision log and the nine reviews contain many readings of results. They were made with every pair in one Holm family, or with no family at all. The write-up re-derives every inference under this plan. An earlier reading that this plan does not support is not repeated.

**Data status when this draft was written.** The drafter could read every completed report.

| Benchmark | Seen at drafting | Still to come (unseen) |
| --- | --- | --- |
| LoCoMo (10 conversations, 1,540 questions) | Every view (6,000, 2,500, content-only 5,000, first 20 items as shipped) for all systems; full context; OpenViking's summary rendering; FALDA's science profile; second ingests of Hindsight, Mem0 and rag-plus (`rep2-2026-10-05`) | Second ingests of EverOS, OpenViking and FALDA (`rep2-2026-10-10`, D110 stage B) |
| LongMemEval-S (120 questions, 20 per type) | All 8 systems plus the variants hindsight-nodate and openviking-summary (`longmemeval-lme120-2026-10-09.json`) | FALDA's science profile on the first 60 questions (D110 stage C) |
| HaluMem-Medium (20 users, 3,467 questions) | rag, Mem0, OpenViking (`halumem-interim-2026-10-09.json`) | Hindsight, EverOS, FALDA and FALDA science (running); rag-rerank and rag-plus (stage A); OpenViking with summaries in a fresh workspace (stage B) |
| BEAM 100K (20 conversations) | Nothing | Harness built offline (D110), no run yet |

**Labels.** Every result in the write-up carries one of three labels:

- **Confirmatory:** a comparison specified here whose data were unseen when the plan was fixed.
- **Pre-specified (data seen):** specified here, but its data had already been seen. It is computed and categorised exactly as written (section 5.2) and labelled as such, so readers know it is not prospective. LoCoMo's first ingests and all of LongMemEval are in this tier.
- **Exploratory:** anything else, including any analysis added after the plan is fixed. It is reported as an estimate and interval only.

## 2. Systems, configurations and the reference

| Role | System | Configuration that enters the analysis |
| --- | --- | --- |
| Memory system | Hindsight | hindsight-api 0.10.1; the question's date is passed where the benchmark gives one (LongMemEval: the question date; HaluMem: the session's end; LoCoMo: none) |
| Memory system | Mem0 | Open-source 2.2.0 with its NLP extra (D9) |
| Memory system | OpenViking | 0.4.23; whole memory files as its search returns them |
| Memory system | EverOS | 1.4.1; "hybrid" search (no model at retrieval) |
| Memory system | FALDA | `ffbc238`, default profile, each session distilled before the next (D76); stall rule as applied on each benchmark (D69, D103, D106) |
| **Reference** | **rag-rerank** | Hybrid search (BM25 and dense), the cross-encoder Hindsight uses, the best k turns as separate items |
| Baseline | rag | Dense search over turns, no reranker |
| Baseline | rag-plus | rag-rerank with a neighbouring turn on each side of the best k/2 hits, overlapping windows merged |
| Reference (whole text) | fullcontext | The whole conversation in the prompt (LoCoMo only; LongMemEval and BEAM histories exceed the model's window) |
| Variant | hindsight-nodate, openviking-summary, FALDA science profile | Sensitivity analyses and exploratory questions only; never in a primary family |
| History | FALDA end-of-ingest schedule (`falda-2026-10-06`, `lme5`/`lme5x` FALDA) | Superseded because the harness confounded it (D76). Kept in the run history, and not used as a sensitivity analysis |
| Separate question | memgate, memgate-nofilter | The LoCoMo labels-on runs (Q12) |

**Why one reference, and why rag-rerank.** Testing every pair needs 36 to 45 tests per benchmark, and on LoCoMo that many tests cannot produce a Holm-adjusted p below 0.05 (section 4.2). Comparing each memory system with one reference fixed in advance answers the question the benchmark exists for, namely what a memory system adds over storing what was said, with five tests per benchmark. The case for rag-rerank rests on design, not results:

1. It has the same configuration on every benchmark and no mechanism specific to one benchmark. rag-plus's windows behave differently on LongMemEval's long turns, where a merged window can fill the budget from one session (D58).
2. Its ingest uses no model, so its stores are deterministic. rag-plus's stores, which rag-rerank searches, returned identical lists on all 1,540 questions on a second ingest. So any ingest variation in a comparison comes from the memory system alone.
3. It shares its reranker with Hindsight and its embedder with every system, and stores nothing derived.
4. It exists on LoCoMo (the 6,000 and content-only views) and LongMemEval, is queued on HaluMem (stage A), and can be run on BEAM.

**Caveat:** the choice is made after the LoCoMo and LongMemEval results were seen. rag, rag-plus and full context are therefore reported beside it as estimates (Q9, Q10), so the choice cannot hide a result. **Fallback:** if rag-rerank is incomplete on a benchmark, the reference there is rag, recorded as a deviation (section 8).

## 3. Questions the write-up may answer

Each question is tied to one benchmark, metric and view. "Seen" refers to the table in section 1.

| ID | Question | Benchmark, metric, view | Tier | Data |
| --- | --- | --- | --- | --- |
| **Q1** | What does each memory system score relative to plain retrieval at equal text? | LoCoMo; judge accuracy over 1,540 questions (category 5 excluded); 6,000-character view (Gus's headline, 2026-10-05); system minus rag-rerank | Primary | First ingests seen; 3 second ingests unseen |
| **Q2** | The same on long histories with distractors | LongMemEval-S, 120 questions; type-balanced judge accuracy; 6,000 characters from k = 50; system minus rag-rerank | Primary | Seen |
| **Q3** | The same, end to end, on HaluMem | HaluMem-Medium; questions Correct (all), 3,467 questions; 6,000 characters from k = 50; system minus rag-rerank | Primary | Reference and 3 of 5 systems unseen |
| **Q4** | The same on BEAM (if run) | BEAM 100K; mean score per BEAM's scorer (0 to 1, reported ×100); system minus rag-rerank | Primary | Unseen |
| Q5 | How completely and precisely does each system encode, and does it keep out planted false memories? | HaluMem stage 1: recall (all) and interference accuracy (all), all pairs among memory systems; target accuracy (all), weighted recall and F1 as estimates | Secondary | Partly seen |
| Q6 | How does each system handle updates, and how do its question errors split between hallucination and omission? | HaluMem: update Correct, Hallucination, Omission (all); questions Hallucination and Omission (all); system minus rag-rerank | Secondary | Partly seen |
| Q7 | How much does the comparison with the reference depend on the text budget? | LoCoMo: change in (system minus reference) between 6,000 and 2,500, content-only 5,000, and the first 20 items as shipped | Secondary, estimates only | Seen |
| Q8 | How much does a result move when the same system ingests again? | LoCoMo run-to-run change per system; HaluMem OpenViking extraction replicate | Secondary, estimates only | Partly unseen |
| Q9 | How far is each system from having the whole conversation? | LoCoMo 6,000: system minus fullcontext | Secondary, estimates only | Seen |
| Q10 | What do reranking and windows add to plain retrieval? | Each benchmark: rag minus rag-rerank, rag-plus minus rag-rerank | Secondary, estimates only | Partly seen |
| Q11 | How much do configuration choices matter: OpenViking's rendering, Hindsight's question date, FALDA's stall rule? | Sensitivity analyses S2 to S4, also reported as estimates | Secondary, estimates only | Mostly seen |
| Q12 | Does memgate's label filter cost answer accuracy? | LoCoMo labels-on, first 20 items: memgate minus memgate-nofilter (the filter alone, same shared bank), memgate minus isolated Hindsight (filter and shared bank together); equivalence | Secondary | Seen |
| Q13 | Results by category, type or ability | LoCoMo's 4 categories, LongMemEval's 6 types, HaluMem's 6 question types, BEAM's 10 abilities | Exploratory | Mostly seen |
| Q14 | Pairs among memory systems on answer accuracy | Every benchmark | Exploratory | Mostly seen |
| Q15 | Variants as questions of their own (FALDA science against default on LoCoMo, LongMemEval 60 and HaluMem) | As run | Exploratory | Partly unseen |
| Q16 | Does a system's difference from the reference vary between benchmarks? | Side by side; differences of differences | Exploratory | Partly seen |
| Q17 | Explanatory measures: items kept, distinct dates, characters, date-prefix share; HaluMem extraction against question outcomes across systems | Descriptive | Exploratory | Partly seen |

**Why categories are exploratory.** Results by category and type were already read in the decision log, so a category hypothesis written now would be shaped by them. Per-type samples are also small: 20 per type on LongMemEval, and only 96 open-domain questions on LoCoMo.

## 4. Primary comparisons and families

### 4.1 Families

Each family controls the family-wise error at 0.05 with Holm's step-down method (`holm_adjust`) on unrounded p values. Families are not corrected against each other, because each answers its own question and no claim combines benchmarks (rule R7).

| Family | Benchmark and outcome | Comparisons | m | Test | Smallest Holm-adjusted p possible | Tier |
| --- | --- | --- | --- | --- | --- | --- |
| **F-L** | LoCoMo, accuracy, 6,000 | Hindsight, Mem0, OpenViking, EverOS and FALDA, each minus rag-rerank | 5 | Exact sign-flip over 10 conversations (`sign_flip_p`) | 5 × 2/1024 = 0.0098 | Pre-specified (data seen) |
| **F-E** | LongMemEval, accuracy, 120 | The same five | 5 | Exact McNemar (`mcnemar`) | No practical floor | Pre-specified (data seen) |
| **F-H** | HaluMem, questions Correct (all) | The same five | 5 | Exact sign-flip over 20 users | 5 × 2/2²⁰ ≈ 1e-5 | Confirmatory (partly seen) |
| **F-B** | BEAM 100K, mean score | The same five | 5 | Exact sign-flip over 20 conversations | ≈ 1e-5 | Confirmatory |
| F-H-err | HaluMem: questions Hallucination and Omission; updates Correct, Hallucination and Omission (all) | The same five against the reference, on each of the 5 outcomes | 25 | Sign-flip over users | ≈ 5e-5 | Secondary |
| F-H-ext | HaluMem stage 1: recall (all), interference accuracy (all) | All 10 pairs of memory systems on each outcome | 20 | Sign-flip over users | ≈ 4e-5 | Secondary |
| F-M | LoCoMo labels-on | Two equivalence tests (Q12) | 2 | TOST, cluster t | n/a | Secondary (data seen) |

Q7 to Q11 are reported as estimates with intervals and carry no tests. The all-pairs tables in the current reports stay in the record as exploratory.

A missing comparison, for example a system that does not finish a benchmark, counts as p = 1 in its family. m is not reduced (rule R13).

### 4.2 LoCoMo: what ten conversations allow

- The sign-flip test enumerates all 2¹⁰ = 1,024 sign assignments, so p is a multiple of 2/1024. The smallest is 0.00195, reached only when all ten conversations favour one side.
- Under Holm over m tests, no adjusted p can fall below m × 0.00195. That is under 0.05 only if m ≤ 25. The current all-pairs reports hold 36 and 45 pairs, so none of their adjusted p values can pass 0.05 (floors 0.070 and 0.088; D108).
- With m = 5, Holm's first step needs p ≤ 0.01: at most 5 sign patterns on each side as extreme as the one observed. In practice that means at least 8 of the 10 conversations favour one side, and the others by little.
- **Power.** In the 6,000 view the cluster standard error of a paired difference, on one ingest, is 0.8 to 2.5 points across the 45 pairs (median 1.7). The difference detectable with 80% power is about 7 points at α = 0.01 (Holm's first step) at the median SE, and 3 to 10 points across pairs. At α = 0.05 it is about 5 points.
- **Recommendation (O3):** keep F-L at five tests, because a larger family loses what little power there is. Read LoCoMo mainly through estimates and intervals, and expect most differences under about 7 points to come out "not resolved". Averaging the two ingests (O4, section 5.4) lowers the SE for systems that run a model at ingest. The alternative is LoCoMo with estimates only and no tests.

### 4.3 LongMemEval

**Decided (O18):** LongMemEval goes to 240 questions (40 per type): a fourth draw of 120 (seed 3, 20 per type, drawn from the questions not in the first three), run for every system before the analysis. F-E uses all 240. The first 120 were seen (pre-specified, data seen); the fourth draw is confirmatory, and F-E is also reported on the fourth draw alone as the confirmatory test. The power figures below are for n = 120; at n = 240 the detectable difference shrinks by about √2.


- Each question is its own store and ingest, so the 120 questions are independent. Across the 45 pairs in the 120-question report, 5% to 48% of questions are discordant (median 32%).
- Power of the exact McNemar test at n = 120 (computed exactly; discordance 35% down to 15%):

| True difference | α = 0.05 | α = 0.01 (Holm's first step, m = 5) |
| --- | --- | --- |
| 5 points | 0.12 to 0.22 | 0.04 to 0.07 |
| 10 points | 0.40 to 0.79 | 0.19 to 0.55 |
| 15 points | 0.77 to 1.00 | 0.54 to 1.00 |

- For a difference near zero, the 90% interval is ±5.8 to ±8.9 points wide. Equivalence at ±3 cannot be shown at n = 120: it needs about 450 to 1,050 questions, and LongMemEval-S has 500. More questions would not change that (O18).

### 4.4 HaluMem

- 20 users, so the sign-flip floor (1.9e-6) puts no limit on family size.
- In the interim report the user-level SE of a paired difference is 0.7 to 1.1 points for questions Correct and 1.3 to 1.6 for updates Correct. The difference detectable with 80% power at α = 0.01 is 2.6 to 4.1 points for questions and 4.9 to 5.9 for updates. The 90% half-width is 1.2 to 1.9 points for questions, so equivalence at ±3 is attainable, and 2.3 to 2.7 for updates, which is marginal.

#### 4.5 BEAM

**Decided (O13):** BEAM is a primary benchmark (family F-B) over all 20 conversations of the 100K tier. Conversations 4 and 15 were seen in the pilot (D114), so F-B is labelled confirmatory with that exception stated: two of its 20 clusters were seen. As a sensitivity analysis, F-B is also computed on the 18 unseen conversations.


- Unit: the conversation. At 100K, 20 conversations with about 20 probing questions each (two per ability, per the dataset card; to be confirmed by the harness). Each conversation is one store per system.
- Score: per question, BEAM's scorer at the pinned commit `b2da22e`. That is an LLM judge's rubric score in [0, 1] for nine abilities, and normalised Kendall tau-b for event ordering, as the authors' `report_results.py` uses. Per conversation, the mean of its question scores. Overall, the mean over abilities, which equals the plain mean with two per ability.
- The survey records scorer bugs fixed on 2026-08-30 (partial credit dropped, judge not shown the question). **Before any BEAM run, confirm that `b2da22e` includes those fixes** (O13).
- Full-context reference: the draft assumed 100K-token histories exceed the answer model's window; gpt-oss-120b's context is about 128k tokens, so a full-context run may fit on the 100K tier (to check, with the prompt and gateway limits). rag-rerank must be run on BEAM for F-B to exist.
- Variance is unknown. A rough planning guess is a SE of about 2 points (twenty clusters of 20 questions), which would put the 90% half-width near ±3.5: equivalence is unlikely and differences need about 6 points or more.

## 5. Units, tests, intervals, and what counts as a difference

### 5.1 Per benchmark

| Benchmark | Unit (clusters) | Why | Estimand | Test | Interval (95%; 90% for equivalence) |
| --- | --- | --- | --- | --- | --- |
| LoCoMo | Conversation (10) | Its questions share one store and one ingest | Pooled accuracy difference (questions weighted equally, so conversations by their 81–199 questions) | Exact sign-flip on per-conversation summed differences | **Cluster-robust t on 9 df** (`cluster_t_interval`); conversation bootstrap as a check |
| LongMemEval | Question (120) | Each question is its own store and ingest | Type-balanced accuracy difference (20 per type, so equal to the plain difference) | Exact McNemar | Paired bootstrap over questions (10,000); Newcombe's score interval as a check |
| HaluMem | User (20) | A user's questions, updates and memory points come from one store | Pooled rate difference on shared items, as the authors pool | Exact sign-flip on per-user summed differences | **Cluster-robust t on 19 df**; user bootstrap (current) as a check |
| BEAM | Conversation (20) | Its questions share one store | Pooled mean-score difference | Exact sign-flip | Cluster-robust t on 19 df |

- **Why cluster t rather than the percentile bootstrap (O5).** With 10 clusters a percentile bootstrap is too narrow. In the LoCoMo 6,000 report its 95% intervals are narrower than the cluster-t ones for all 45 pairs (median width ratio 0.82). With 20 clusters the shortfall is smaller but goes the same way. The current LoCoMo code switches to cluster t only below 10 conversations.
- **Item-level tests in clustered designs.** McNemar on LoCoMo or HaluMem items, and Wilson intervals per system, treat items as independent. They stay in the reports for reference and carry no inference. Per-system intervals on clustered benchmarks are also clustered: cluster t on per-cluster accuracies, or the existing user bootstrap.
- **When the test and the interval disagree** (one excludes zero, the other does not): the comparison is "borderline", is not given a directional category, and is described as such (O7).

### 5.2 Decision categories

Each comparison in a confirmatory or pre-specified family gets exactly one category:

| Category | Condition | Words allowed |
| --- | --- | --- |
| **Difference** | Holm-adjusted test p < 0.05 within the family, the 95% interval excludes 0, and, on LoCoMo, the ingest rule in 5.4 holds | "above / below the reference by x (interval)" |
| **Difference smaller than the margin** | As above, and the equivalence test also passes | "differs by less than 3 points" |
| **Equivalent within ±3** | The equivalence test passes (5.3) and the difference test does not | "equivalent within ±3 points" |
| **Not resolved** | Neither passes, or the comparison is borderline (5.1) | "not resolved: the interval runs from a to b" |

"Tied", "level", "matches", "on par", "comparable", "no difference" and similar words are never used. Exploratory results get no category words.

### 5.3 Equivalence

- **Margin: ±3 percentage points** for accuracy-type outcomes: LoCoMo and LongMemEval accuracy, HaluMem question and update rates, BEAM mean score ×100. Reasons: it has been the margin since 2026-10-04 (D17), set before most results; and it is not smaller than the run-to-run change of a whole system measured on LoCoMo so far (0.3 to 2.5 points), so a smaller difference could not be told apart from re-running the same system.
- **Test:** TOST, two one-sided tests at 5%, which is the same as the 90% interval lying inside (−3, +3), using the interval method of 5.1.
- **Within a family**, equivalence claims are Holm-adjusted across the family on the TOST p (the larger of the two one-sided p values) (O6). Equivalence tests and difference tests form separate families of the same size.
- **Where it is attainable:** LoCoMo rarely (median 90% half-width 3.1 points on one ingest), LongMemEval never at n = 120, HaluMem questions yes, HaluMem updates marginally, BEAM unknown. The plan accepts many "not resolved" results rather than widening the margin after the fact.
- HaluMem extraction outcomes have no margin, because systems list different kinds of unit (D98). They are reported as estimates and tests (F-H-ext) without equivalence claims.

### 5.4 Ingest variation

**Where it already sits.** Every cluster has its own ingest per system: a conversation's store, a question's store, a user's store. Ingest noise that is independent across clusters is therefore part of the between-cluster spread that clustered intervals and sign-flip tests already use. On LoCoMo, re-ingesting and re-answering together give a per-conversation SD of 3.6 and 3.9 points per run for the two systems with a model at ingest that have been re-ingested. Re-answering identical lists gives 1.0 (rag-plus). The per-conversation SD of paired differences in the 6,000 view is 2.4 to 7.8 points (median 5.4). So a large part of what the clustered intervals measure is ingest noise. The reports' note "intervals condition on one ingest" is cautious wording: ingest noise within each cluster is included. What is not included is:

- a shift common to every cluster of one run, such as server state, harness version, a shared storage root or a fault window;
- the precision that replication adds.

**LoCoMo rule (the owner's rule, made operational):**

1. **Primary estimate (O4).** For a system with two ingests, the per-conversation accuracy is the mean of the two. That covers Hindsight, Mem0, EverOS, OpenViking and FALDA once `rep2-2026-10-10` is in, and rag-plus, whose two runs differ only in answers. rag and rag-rerank, whose ingest is deterministic, use their single run. Each ingest alone is a sensitivity analysis (S8).
2. **Replication.** The "difference" categories also require the sign of (system minus reference) to agree in each ingest separately.
3. **Threshold.** T_L is the largest absolute overall run-to-run change among the systems with a model at ingest: 2.5 points from the two re-ingested so far, recomputed once the three remaining second ingests are in, and fixed before the comparison table is opened. T_L uses only replicate pairs of the same system, so it does not depend on any comparison between systems. A difference with |estimate| < T_L is never called a difference on one ingest. A system whose second ingest is missing keeps a single-ingest estimate, flagged. **Fixed 2026-10-12 (D126), with all five second ingests in and before any comparison table was opened: T_L = 2.53 points** (Mem0's change; second minus first ingest: Hindsight +1.04, Mem0 −2.53, OpenViking −1.69, EverOS −0.39, FALDA −0.13; `plan_analysis.locomo_threshold`).
4. **Check for a run-level shift.** For every system with two ingests, report the overall run-to-run change with its cluster interval. If that interval excludes 0, report a possible run-level shift and flag every comparison involving the system.

Protocol differences between ingests are disclosed beside the estimate:
- EverOS's first 6,000 view was cut from stored lists of 20 (D60); its second is a fresh 50-item search.
- FALDA's second ingest runs under the re-ask rule. Its first ingest needed no stall rule because no store stalled.

**LongMemEval.** 120 independent ingests, so ingest noise is inside McNemar's variability. The three draws ran on different days (2026-10-04, 10-06 and 10-07), so the per-draw analysis (S7) also checks for a run-level shift.

**HaluMem.**
- One ingest per user.
- The OpenViking summary run (`hm-2026-10-10-ovsum`) re-ingests in a fresh workspace. Its listing is unaffected by the rendering, because events were already listed as summaries (D98). Its extraction outcomes are therefore a clean second ingest of OpenViking's stage 1, which gives T_H for extraction outcomes.
- Its update and question outcomes change rendering and ingest together and are not attributed to either.
- There is no replicate for questions, so HaluMem question differences rest on one ingest. That is stated with them.

**BEAM.** One ingest per conversation, as for HaluMem.

### 5.5 A second judge (decided, O16)

No claim is written until the primary comparisons have been checked under a second judge model:
- **Subset:** a random 20% of each benchmark's items (seed 0), stratified by category, type or ability, for every system in the primary families; on HaluMem, the question items; on BEAM, every rubric item of the sampled questions.
- **Judge:** a model from a different family than nemotron-3-ultra and gpt-oss-120b, available on the endpoint, chosen before the subset is judged and recorded here; the same prompts.
  - **Chosen (Gus, 2026-10-11, D122, before any item was judged):** `Mistral-Large-3-675B-Instruct-2512` on ALCF's Metis. Subset and runs: `benchmark/scripts/second_judge_2026_10_11.py`.
- **Reported:** agreement between the two judges per benchmark (raw and Cohen's kappa), and every primary comparison recomputed on the subset under each judge.
- **Rule:** a primary result whose category (5.2) differs between the two judges on the subset is reported as judge-sensitive wherever it is quoted.

## 6. Sensitivity analyses, fixed in advance

Each analysis is reported for every primary comparison it touches, beside the primary result: estimate, interval and category under that condition. A primary result is:
- **robust** to a condition when its category is unchanged;
- **weakened** when it moves one step towards "not resolved";
- **reversed** when the estimate changes sign and the interval excludes 0.

A weakened or reversed result is stated wherever the primary is quoted. Sensitivity analyses are robustness checks, not new claims, so they are not adjusted for multiplicity, and they never replace the primary result.

| ID | Condition | Benchmark | Primary | Sensitivity | Notes |
| --- | --- | --- | --- | --- | --- |
| S1 | Text budget | LoCoMo | 6,000 characters with date prefixes counted | 2,500; content-only 5,000 (prefixes not counted); the first 20 items as shipped (FALDA: its whole recall) | rag-rerank exists only at 6,000 and content-only. Run it at 2,500 and first-20 before analysis (O12), otherwise use rag-plus as the reference there, labelled. Budget dependence (Q7) is the paired change in (system minus reference) between views, clustered by conversation |
| S1b | Lists short of the budget | LoCoMo 6,000 | All questions | Questions where both lists reached the budget (rag-rerank fell short on 108 of 1,540, rag on 151, rag-plus on 38) | This conditions on what retrieval found, so it is read with caution |
| S2 | OpenViking rendering | LoCoMo 6,000; LongMemEval 120; HaluMem | Whole files (O8) | Summaries only (same stores searched again; on HaluMem a fresh ingest, so confounded with re-ingest) | The paired difference between renderings is also reported (Q11) |
| S3 | Hindsight's question date | LongMemEval 120 | With the date (O9) | Without (same banks) | LoCoMo passes none; HaluMem passes the session's end and has no run without it (a limitation) |
| S4 | FALDA's stall rule | LongMemEval; HaluMem; LoCoMo second ingest | As run: 3 LongMemEval stores rewound and re-asked (D103); HaluMem under the re-ask rule, 8 default-profile users rewound | LongMemEval: (a) the answers before the re-ask (`answers.before-reask.jsonl`), (b) the 3 questions excluded. HaluMem: users that ever stalled excluded (D100); stalls per user listed | LoCoMo's first FALDA ingest had no stall; any stall in its second ingest is reported |
| S5 | EverOS's lost and duplicated sessions | LoCoMo; LongMemEval; HaluMem | All items | LoCoMo: the 10 of conv-44's 123 questions whose evidence cites the lost session 6 excluded, for every system. LongMemEval: the 3 questions with a lost session excluded; separately the 35 stores with duplicated sessions excluded. HaluMem: the 12 duplicated sessions' extraction, update and question items excluded | Also exploratory: LongMemEval's 46 questions on the shared storage root against the 74 on fresh roots (D74) |
| S6 | Repaired and switch-over sessions | HaluMem | All sessions | Extraction items excluded for FALDA science's 3 rebuilt sessions, Hindsight's 5 switch-over sessions (unattributed observations) and default FALDA's 4 sessions that were partly distilled at the switch-over (D106, D107) | |
| S7 | Draw | LongMemEval | The 120 pooled | Each draw (seed 0: 30; seed 1: 30, no abstention; seed 2: 60) | Variation between draws (difference of differences) is exploratory and doubles as a check for a run-level shift |
| S8 | Ingest | LoCoMo | Mean of two ingests (O4) | Each ingest alone | Section 5.4 |
| S9 | Rows affected by faults | LongMemEval | Hindsight's original rows (D79) | The 4 re-ingested rows swapped in (D81 F6) | Rows from garbled windows were already redone (D70, D73) |
| S10 | HaluMem label rule | HaluMem | Authors' rule: "Correct Update" and unreadable verdicts count as failures in (all) | (valid) denominators; "Correct Update" read as Correct | Counts per system are in `label_counts` |
| S11 | Weighting | LoCoMo; HaluMem; BEAM | Pooled over items | Each conversation or user weighted equally | |
| S12 | Unjudged rows | All | Counted as wrong (harness rule) | Excluded | |
| S13 | Questions with sessions dated after the question | LongMemEval | All 120 | The 15 such questions excluded | |

## 7. Reporting rules

- **R1 Estimates first.** Every comparison is given as the difference (system minus reference, in points) with its 95% interval and the method named. Then n, the clusters, how many clusters favour each side, and discordant counts. Then the test's p, the Holm-adjusted p, and the family.
- **R2 Fixed order, no ranks.** Systems appear in the registry's order in every table and figure, never sorted by score. No rank numbers. "First", "last", "leads", "trails", "best" and "top" are not used. A directional word ("above the reference") is used only where the category allows it.
- **R3 No tie words without an equivalence test** (section 5.2).
- **R4 Every adjusted p names its family** (for example "Holm over F-E, 5 tests").
- **R5 Every result carries its tier label** (section 1).
- **R6 Variants.** A claim about a system is about its primary configuration (section 2). A variant's result is quoted beside the primary, never instead of it, and a variant never replaces a primary after results are seen. Variants never enter primary families.
- **R7 No pooling or ranking across benchmarks.** Benchmarks are shown side by side. A statement that a system's difference changes between benchmarks, budgets or renderings needs the estimate of that change with its interval: a difference of differences, which is paired where the questions are shared. One significant result beside one non-significant result is not evidence of a change. Such statements are exploratory unless listed in section 3.
- **R8 Conditions.** Each system's result carries its conditions (the site's C1–C25) and the faults or repairs that affect it.
- **R9 Scope.** Every conclusion is stated within the setup it was measured in:
  - one answer model (gpt-oss-120b), one judge (nemotron-3-ultra) and one embedder (bge-small-en-v1.5);
  - these system versions and adapters;
  - one ingest per cluster, or two on LoCoMo;
  - these subsets: LongMemEval 120 type-balanced, HaluMem-Medium, BEAM 100K.
- **R10 Published figures** from vendors and papers are never tested against ours. Protocol differences are listed, and "reproduces" is not used (D107).
- **R11 Exploratory results** are given as estimate and interval, with no category words and no adjusted p presented as evidence.
- **R12 Everything pre-specified is reported**, including every "not resolved".
- **R13 Missing data.** Nothing is imputed. An incomplete system leaves its family's comparison at p = 1 and m unchanged (O14).

## 8. What would change the plan, and how deviations are recorded

| Event | Pre-agreed response |
| --- | --- |
| A new memory system | It joins a separate "late additions" family per benchmark, with its own Holm, so the fixed families stay as they are. It is confirmatory only if its data arrive after the plan is fixed |
| A re-run forced by a defect | The corrected run replaces the defective one for every system the defect touches, not only the one that prompted the check. The defective run becomes a sensitivity analysis. The deviation records how the defect was found (a check, a review, a failure) and whether the affected results had been seen. A result is never the trigger for a re-run |
| A run that does not finish | Reported as incomplete; R13 applies |
| The reference is unavailable on a benchmark | rag is the reference there (section 2) |
| More LongMemEval questions | If drawn and run before the analysis, pooled (the unit is the question) and shown in S7; if after, a separate replication |
| A new benchmark, tier or view | A new family; exploratory unless added to this plan before its data are seen |
| An error in this plan (a test that cannot be computed as written) | The smallest correction, logged |

Every deviation goes in the table below and in the decision log. **An analysis added after the relevant data were seen is exploratory, whatever its merit.**

| Date | Section | Change | Reason | Data seen when changed? | Approved by | Decision log |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-10-18 | 4.5 (O13) | BEAM has 18 conversations, not 20: conversations 1 and 2 left out for every system, the pilot's 4 and 15 kept; the unseen-only sensitivity is therefore 16 conversations | Argonne's Cloudflare firewall blocks every system's extraction request carrying their sessions 3 (web-attack-looking code: `javascript:` links, `onerror=` handlers, `alert(`, shell commands, `DROP TABLE`), so they cannot be run as written | No (no BEAM score read; only where runs failed) | Gus | D133 |
| 2026-10-12 | 5.1 | LongMemEval's test is an exact sign-flip over questions with each question weighted 1 / (questions of its type), with exact McNemar reported beside it. At equal type sizes the two are identical (checked on the 120 pool) | With the fourth draw single-session preference has 30 of 230 questions, so McNemar would test the plain difference while the estimand is type-balanced; this tests the estimand itself | No (no comparison computed) | Claude, smallest correction; for Gus to confirm | D126 |
| 2026-10-11 | 4.3 (O18) | LongMemEval has 230 questions, not 240: the fourth draw (seed 3) takes 20 per type except single-session preference, of which only 10 were left (LongMemEval-S has 30). Overall stays the mean of the six types | The pool ran out of preference questions | No (the draw was made after fixing; no answers seen) | Claude, smallest correction | D116 |

## 9. Open decisions for Gus

| # | Decision | Recommendation | Why | Decided (Gus, 2026-10-11) |
| --- | --- | --- | --- | --- |
| O1 | Reference system | **rag-rerank**; rag, rag-plus and full context reported beside it | Same configuration on every benchmark, deterministic ingest, available everywhere (section 2). rag-plus has a benchmark-sensitive mechanism (windows); full context exists only on LoCoMo | rag-rerank |
| O2 | Labelling data already seen | **Keep the three tiers** (section 1) | The decision log already reads LoCoMo and LongMemEval results, so a reader cannot check those analyses were chosen blind | Three tiers |
| O3 | LoCoMo inference | **Five-test family plus estimates**; estimates only as the alternative | m ≤ 25 is needed for any rejection; m = 5 keeps the most power (about 7 points detectable) | Five-test family plus estimates |
| O4 | LoCoMo primary estimate | **Mean of the two ingests** per conversation, with the same sign required in each | Uses all the data and halves ingest noise. The alternative (first ingest primary, second as replication) wastes the replicate | Mean of the two ingests |
| O5 | Intervals with ≤ 30 clusters | **Cluster-robust t** (G − 1 df), bootstrap as a check | The percentile bootstrap is about 18% narrower at 10 clusters. Needs a small code change (appendix B) | Cluster-robust t |
| O6 | Equivalence margin and its multiplicity | **±3 points; Holm over TOST p within each family** | Margin set in advance (D17), at least the run-to-run change seen. Equivalence is a claim too, so its error is controlled | ±3 points, Holm within each family |
| O7 | Test and interval disagree | **"Borderline", no directional category** | Avoids picking whichever statistic suits | "Borderline" |
| O8 | OpenViking's primary rendering | **Whole files** (summaries as S2) | Its search output unchanged and the first recorded; choosing the better rendering after seeing both would be selection | Whole files |
| O9 | Hindsight's primary configuration | **With the question date** (without it as S3) | The harness passes a query time to any search that takes one; only Hindsight's does | With the question date |
| O10 | FALDA's primary configuration | **Per session, default profile, the stall rule as applied** (re-ask where used) | Matches D76 and D103. The end-of-ingest runs are a harness confound, not a sensitivity analysis | Default, per session, rule as run |
| O11 | HaluMem primary outcome | **Questions Correct (all) under the authors' label rule**; extraction in F-H-ext with estimates | End to end like the other benchmarks; extraction units differ by system (D98) | Questions Correct (all) |
| O12 | rag-rerank in LoCoMo's 2,500 and first-20 views | **Run it** (re-answer only, no ingest: about 3,080 answers and 3,080 judgements) | Otherwise the reference is missing from two of the four budget views | Run it |
| O13 | BEAM | **Enter as the fourth primary benchmark**, with rag-rerank run on it, and the scorer commit checked for the 2026-08-30 fixes before any run | The only benchmark wholly unseen, so the cleanest confirmatory test | **Primary on all 20 conversations** (pilot conversations 4 and 15 included; see 4.5) |
| O14 | Missing comparisons | **Count as p = 1, m unchanged** | A dropped test must not make the rest easier to pass | p = 1, m unchanged |
| O15 | Statements across benchmarks | **None beyond side-by-side**, plus differences of differences as exploratory | Different populations, metrics and judges | Side by side only |
| O16 | Robustness to the answer and judge models | **Optional and exploratory**: a second judge on a subset (`benchmark/src/smbench/locomo/regrade.py`); a second answer model if the endpoint allows | Model calls cost endpoint time. R9 limits the claims otherwise | **Required before any claim** (see 5.5) |
| O17 | memgate and the selective suite | **Q12 as a secondary equivalence question; the selective suite stays descriptive** (leaks with rule-of-three bounds per fact, D23) | The selective results are already seen and are counts of zero leaks, not comparisons | Secondary equivalence; suite descriptive |
| O18 | More LongMemEval questions | **Not for the plan's sake** | Equivalence at ±3 needs more than LongMemEval-S's 500 questions; 150 changes power little | **Go to 240 questions** (a fourth draw of 120, run before the analysis; see 4.3) |

## Appendix A. Planning numbers and where they come from

All are read from committed reports with local Python and no model calls. Each describes variance or sample size, not a comparison.

| Number | Value | Source |
| --- | --- | --- |
| LoCoMo questions per conversation | 81 to 199 (1,540 in all; categories: single-hop 841, temporal 321, multi-hop 282, open-domain 96) | `results/locomo/eqbudget6000-2026-10-04-mem0-conv-*` |
| LoCoMo cluster SE of a paired difference, 6,000 view, one ingest | 0.8 to 2.5 points, median 1.7 (45 pairs) | `benchmark/reports/locomo-ovsum6000-2026-10-09.json` (from `diff_ci95_cluster_t`) |
| Conversation bootstrap against cluster t, 95% width | Narrower in 45 of 45 pairs; median ratio 0.82 | Same |
| Per-conversation SD per run, re-ingest plus re-answer | 3.6 and 3.9 points (the two re-ingested systems with a model at ingest); 1.0 for re-answering only (rag-plus) | `locomo-rep2-2026-10-05.json` against the 6,000 view |
| Overall run-to-run change so far | 0.3 (re-answer only), 1.0 and 2.5 points in absolute value | Same; decision log, second ingest |
| LongMemEval discordant share | 5% to 48%, median 32% (45 pairs) | `longmemeval-lme120-2026-10-09.json` |
| HaluMem user-level SE | Questions Correct 0.7 to 1.1 points; updates Correct 1.3 to 1.6 | `halumem-interim-2026-10-09.json` (from the user-bootstrap intervals) |
| EverOS LoCoMo session lost | conv-44 session 6; 10 of conv-44's 123 questions cite it as evidence | `benchmark/data/locomo/locomo10.json`, D106 |

Detectable differences use the t approximation (2.262 or 3.250, plus 0.883, on 9 df; 2.861 plus 0.861 on 19 df) times the SE. McNemar power is computed exactly over the multinomial of discordant counts.

## Appendix B. Code the plan needs (not done; listed for whoever implements it)

**Status (2026-10-12, D126):** items 1, 2, 3 and 6 are implemented for LoCoMo, LongMemEval and HaluMem in `benchmark/src/smbench/plan_analysis.py`, a separate module rather than modes of the three aggregates: the five-test reference families with Holm over a fixed m (`family`), cluster-robust t intervals and TOST p (`cluster_t_interval`, `cluster_t_tost_p`), LongMemEval's type-balanced paired bootstrap within type (`lme_bootstrap`), the two-ingest mean and replication rule with T_L (`locomo_clusters`, `locomo_threshold`, `locomo_ingest_ok`), the categories of 5.2 (`categorise`), and the second judge's recomputation (`second_judge`), at 10,000 resamples and seed 0 (the LoCoMo aggregate's check bootstrap still uses 4,000). Checked against the reports: LoCoMo's cluster-t interval and sign-flip p, LongMemEval's McNemar counts and p, HaluMem's estimates and sign-flip p all reproduce. Item 5 added (S7: F-E on each draw alone). Item 4: the lists in `benchmark/datasets/exclusions/`, three sets still to reconstruct (D126). Item 7 added (F-B from `smbench.beam.judge.question_scores`, with the 18 unseen conversations as the O13 sensitivity; loads the pilot's runs correctly). Still to do: 8 (optional).

1. **A reference mode in the three aggregates**: compare each system with a named reference only, run Holm over that family, and write the family's name and m into the report's `significance`. At present Holm runs over every pair in a report.
2. **Cluster-t intervals and TOST p**:
   - LoCoMo at 10 conversations: `paired` already stores the cluster-t interval but uses the bootstrap as `diff_ci95` when there are 10 or more conversations.
   - HaluMem: the paired comparisons have no cluster-t interval yet.
   - TOST p from two one-sided cluster-t tests.
3. **Averaging two ingests on LoCoMo**: a system given as two runs, averaged per question and then per conversation, with each run's own sign recorded.
4. **Exclusion lists for S4 to S6, S9 and S13**: question IDs, sessions and users as committed JSON files, written before the analyses run.
5. **A per-draw breakdown for LongMemEval** (S7). The subsets are already separate files.
6. **10,000 resamples with seed 0 everywhere** (LoCoMo `paired` uses 4,000).
7. **A BEAM aggregate** in LoCoMo's shape, clustered by conversation. `sign_flip_p` already handles fractional scores, scaled to integers at 1e-6.
8. Optional: **a user-paired comparison of HaluMem precision** (target accuracy), whose items differ by system, so the existing item pairing does not apply.
