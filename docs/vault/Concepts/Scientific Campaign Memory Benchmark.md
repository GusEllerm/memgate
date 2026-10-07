---
type: concept
status: draft
authority: proposal
summary: "Proposal, stage 0: a benchmark of epistemic fidelity in scientific memory. Does a memory system keep the right knowledge state of a multi-session campaign (what is known, under which conditions, how certain, what failed, what is unexplored, what was superseded), and give it back in context? Goals, positioning, and the validation gates it must pass to be publishable, set before anything is built."
created: 2026-10-07
updated: 2026-10-07
tags: [benchmark, proposal, scientific-memory, validation]
---

# Scientific campaign memory benchmark (proposal)

*Started 2026-10-07 with Gus ([[2026-10-04 Benchmark breadth]] D83). Survey behind it: [[Memory Benchmark Landscape 2026-10]]. Nothing is built yet. This note fixes the goals and the validation gates first.*

> [!note] Moved to its own project
> On 2026-10-07 Gus judged this different enough in scope and position to stand apart. It continues in `/Users/gusellerm/Projects/scientific-benchmark-design`, whose `handover.md` carries this proposal, its provenance and what to reuse from here. This note stays as the record of where it began.

## Goal

Measure whether a memory system distils the **epistemically correct knowledge state** of a scientific campaign, and gives it back **in the context where it is needed**.

- **Encoding probability (EP):** the chance that a fact stated in the campaign ends up in the store with the right value, conditions and epistemic status.
- **Encoding precision:** the share of stored items the sources support, and the rate of *status errors*: a hypothesis stored as a result, a superseded best value kept as current, a null result stored as an effect, a result stored without its conditions.
- **Scientific recall (SR):** given a task context *x* (planning the next experiment, judging whether Y was tried, stating the best known setting), the chance the required facts are in the recalled context at a fixed budget; and the rate at which *forbidden* facts (refuted, superseded, other conditions) come back as if current.
- **Utility:** whether better EP and SR lead to better scientific decisions. Measured as regret and duplicate experiments when a fixed planner works from the recalled context.

End-to-end QA is roughly EP × SR × the answer model's use of the context. Separating the terms shows whether a domain-tuned memory, such as FALDA's science profile, wins by catching the right knowledge, by finding it, or not at all.

## Position

| Existing work | Measures | Missing for this purpose |
| --- | --- | --- |
| LoCoMo, LongMemEval, BEAM | Conversational recall, end to end | Science; encoding scored on its own; epistemic status |
| HaluMem | Encoding, updates and hallucination in personal dialogue | Science; conditions, negatives, coverage, hypotheses; licence (NC-ND) |
| Scientific Recall Bench | Recall over full papers at a fixed budget | Campaigns; encoding; status |
| DiscoveryWorld, NewtonBench, BoxingGym, MLGym | Agent task success in discovery environments | Memory measured on its own; fact ledgers |
| BioRED, Evidence Inference | Gold findings in single papers, including null results | Multi-session campaigns; hypotheses; coverage; supersession |

**Claim to make:** the first benchmark of *epistemic fidelity* in scientific memory, separating encoding from recall, over multi-session campaigns with complete, typed ground truth, run under one fixed answer model and judge. It is built on the same harness that runs LoCoMo, LongMemEval and HaluMem, so results sit beside them.

**Conflict of interest to address:** we work on memgate and with FALDA's author. Pre-registration, independent annotators, released data and code, and reporting every system under one protocol are the mitigations, and must be visible in the paper.

## Validation gates

Each gate states what must be shown and a threshold fixed now, before any system is run. A gate that fails stops or redirects the work. Thresholds are proposals for Gus to set.

### Before building

- **G0 — Need.** Name at least three scientific-memory failure modes that existing benchmarks cannot detect, and show at least one occurring in a real system on real records. Candidates: a hypothesis stored as a result; a negative result lost; a stale best-known value; a result without its conditions; repeated experiments from lost coverage. Pilot: 3–5 real campaign records (DiscoveryWorld human playlogs, a real lab notebook, an ML tuning log) through two systems, failures read by hand. *Fails if* no failure mode beyond plain fact loss appears.
- **G0b — Pre-registration.** Write down the hypotheses, the metrics, the gate thresholds and the analysis (clustering by campaign, Holm correction) before the first full run. Expected-direction hypotheses, stated as hypotheses rather than requirements, include: a science-tuned profile beats the default on EP for negatives and coverage; plain retrieval leads on raw EP but trails on status precision.

### Ground truth (pilot, then at scale)

- **G1 — Ledger correctness.** In an expert audit of a stratified sample (at least 300 facts across types and domains), at least 95% of ledger facts are supported by their session as stated, value and conditions included.
- **G1b — Ledger completeness.** Experts take notes on sample sessions independently. Of the facts they rate important, at most 10% are missing from the ledger.
- **G1c — Status reliability.** Two experts label epistemic status (result, best-known, negative, coverage, hypothesis and its later fate) on the sample. Agreement κ ≥ 0.75, and the ledger agrees with the adjudicated label in at least 90% of cases.

### Realism

- **G2 — Records look like science.** In a blinded test, domain experts tell generated sessions from real records at no better than 65% accuracy. Distributions are reported against real records: facts per session, share of speculation, failed runs, retractions.
- **G2b — Rankings transfer.** System rankings on generated campaigns agree with rankings on a small real-record set annotated by experts (Spearman ρ ≥ 0.7 over at least six system configurations). This is the main defence against "synthetic data" criticism.

### Metrics

- **G3 — Scorer agreement.** The judge that matches stored items to ledger facts, and classifies status, agrees with experts on at least 90% of a sample per system. No system's agreement is more than 5 points below the others' (no bias toward verbose or terse memories). Recall is scored deterministically wherever a fact has an ID or exact value.
- **G3b — Criterion validity.** Across systems and ablations, EP and SR correlate with downstream utility (regret, duplicate-experiment rate from a fixed planner): ρ ≥ 0.6.
- **G3c — Decomposition earns its place.** At least one pair of systems with similar end-to-end scores differs significantly in EP versus SR, or in status precision. Otherwise the separate metrics add nothing.

### Discrimination

- **G4 — Controls.** An oracle store holding the ledger scores at least 95% on EP and SR. No memory scores near the floor. Full raw transcripts score high on raw EP, and are scored correctly as low on status precision.
- **G4b — Targeted defects.** Planted defects are injected into a store: drop all negatives, relabel hypotheses as results, keep stale best values, strip conditions. Each moves its own metric by at least 80% of the expected amount, and moves every other metric by less than 5 points. This shows each metric measures what it names.

### Reliability

- **G5 — Test–retest.** Re-ingesting gives ICC ≥ 0.8 per metric, and the run-to-run spread is small against between-system differences. The same check, on re-ingests, was done for LoCoMo.
- **G5b — Power.** Enough campaigns and facts to detect a 5-point EP difference with 80% power, with intervals clustered by campaign.
- **G5c — Generator robustness.** Rankings are stable across generator seeds, and across the model that writes the sessions (ρ ≥ 0.8). The writing model is different from the systems' extraction model, or both cases are tested, so no system gains from sharing its writer.

- **G5d — Answer-model robustness.** System rankings hold (ρ ≥ 0.8) when a second answer model replaces gpt-oss-120b, on at least a subset. NeurIPS reviewers will ask whether the result is an artefact of one model.

### Shortcuts

- **G6 — Not answerable without memory.** Worlds are counterfactual (shifted laws, perturbed response surfaces), so the answer model with no memory scores near chance on recall probes.
- **G6b — No surface cues.** A classifier on wording alone (the word "hypothesis", hedges) predicts status at most 15 points above the majority class. Status markers in the text are varied.
- **G6c — Not plain lexical matching.** Probes are paraphrased; a BM25 baseline is reported and does not saturate.

### Breadth and release

- **G7 — More than one domain.** At least three domains with different shapes: optimisation of a response surface, discovery of a mechanistic law, and a literature-plus-experiment campaign. The main findings hold in at least two of the three.
- **G8 — Reproducible and open.** Generator, ledgers, sessions, probes and scorers are released under an open licence (no NC-ND inputs), with fixed model versions, the cost to run, and a harness that also runs the established benchmarks.
- **G9 — Shows something new.** At least one pre-registered finding that LoCoMo, LongMemEval and HaluMem do not reveal. Examples: system rankings that differ from conversational rankings, or a system that recalls well but loses negatives.

## Order of work

1. **G0 and G0b, before any building:** a pilot on real records, and the pre-registration document.
2. **A prototype at about 5% scale:** two domains, three campaigns each. Run G1, G4 and G6 there. Cheap failures surface here.
3. **The full build:** G2, G3, G5 and G7, then G9.
4. **Release:** G8.

## Venue and timeline

**Target: NeurIPS 2027, Datasets & Benchmarks track** (Gus, 2026-10-07). DiscoveryWorld is the closest precedent and was accepted there in 2024. The track expects:
- data available at submission, with a datasheet, Croissant metadata, an open licence, hosting and a maintenance plan (G8);
- evaluation across many systems;
- convincing validity evidence, where G2, G2b and G3 carry the paper.

The deadline is typically mid-May; confirm when the call is out.

| When | Work |
| --- | --- |
| Oct–Nov 2026 | G0 pilot on real records; pre-registration; recruit domain partners and expert annotators (the critical path) |
| Dec 2026–Jan 2027 | Generator and ledgers; prototype at 5% scale; G1, G4, G6 |
| Feb–Mar 2027 | Full build over three domains; expert audits (G1, G2); system runs |
| Apr 2027 | G3b, G5 (with G5d), analysis, G9 |
| May 2027 | Paper; public release; datasheet |

Fallbacks: an ICLR 2027 workshop (around February) for early feedback, or ICLR 2028.

## Open questions for Gus

- Gate thresholds: are these the right bars?
- Domains: which three, and can we get real records with expert annotators? Candidates: a materials or chemistry lab, ML tuning logs, DiscoveryWorld human playlogs.
- Systems: the current set plus domain-tuned configurations (FALDA science profile, Hindsight with a domain mission, tuned extraction prompts) and hybrids (domain memory with general memory).
