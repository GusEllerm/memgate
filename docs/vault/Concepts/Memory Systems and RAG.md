---
type: design
status: draft
authority: describes
summary: "How agent memory systems (LLM extraction and consolidation at write time) differ from plain retrieval over what was said (RAG), the case for each with this benchmark's evidence, and what the difference means for memgate: derived memory is where permissions get hard."
created: 2026-10-04
updated: 2026-10-04
tags: [memgate, concept, benchmark, rag]
---

# Memory Systems and RAG

*Draft 2026-10-04, written for Gus. Evidence from the runs logged in [[2026-10-04 Benchmark breadth]] and [[Review Benchmark fairness 2026-10-04]]; numbers marked "partial" come from runs not yet complete.*

**The distinction.** Both store an agent's past and retrieve from it when a question comes. The difference is *when an LLM does the work, and what gets stored*:
- **RAG** stores what was said, verbatim (turns or chunks), and does all the reasoning at read time: retrieve the nearest pieces, let the answer model work out the rest.
- **A memory system** runs an LLM at write time (and often in the background) to turn what was said into something else: extracted facts ([[Mem0]]), facts plus consolidated observations ([[Hindsight]]), typed memory files and profiles ([[OpenViking]]), episode narratives ([[EverOS]]), entity graphs ([[Zep and Graphiti]]). What is retrieved is that derived material.

The line is blurry in practice: Hindsight also keeps raw chunks, and an EverOS episode is a rewritten transcript at 88–97% of the original's size.

## How they differ

| | RAG | Memory system |
| --- | --- | --- |
| What is stored | What was said, word for word | What an LLM made of it: facts, observations, summaries, profiles |
| When the LLM works | At read time only | At write time (extraction, merging, conflict resolution), often in the background |
| Contradictions ("I moved to Lisbon" after "I live in Porto") | Both kept; the answer model must pick | Updated, superseded or merged at write time |
| Relative time ("yesterday") | Left as said; the reader resolves it from the session date | Resolved to a date while the context is at hand |
| Facts spread over sessions | Separate pieces; the reader must find and join them | Consolidated into one observation, entity or profile |
| Unit retrieved | A turn or chunk, filler included | A compact fact (more information per token) |
| Cost of a write | Embedding only (no LLM) | One or more LLM calls per write; here about 10M prompt tokens to ingest LoCoMo for two systems |
| Fidelity | Exact: nothing is lost or invented | Lossy: extraction can drop, merge, misattribute or invent |
| Provenance | Trivial: each item is a source turn | Needs lineage from each derived item back to its sources |
| Deletion | Delete the chunk | Find and fix everything derived from it |
| Permissions | One label per item, inherited from its source | Derived items combine sources, so their labels must be computed |

## The case for memory systems

- **They answer cross-session questions better.** On LoCoMo, Hindsight leads every retrieval baseline on multi-hop questions (48.2% vs 39.7% for the stronger RAG and 37.2% for plain RAG) and Mem0 leads on temporal ones (80.1% vs 74.5% and 67.9%): exactly where joining scattered pieces and resolving dates at write time help. Against plain RAG at almost the same text per question, Hindsight's overall lead is +7.2 points (95% interval +2.4 to +11.3).
- **Compression.** Facts carry more per token than turns full of greetings and filler, which matters once a history no longer fits in the answer model's context (LongMemEval-S histories are about 115k tokens, already too long for our endpoint's 65k window).
- **Updates and personalisation.** Knowledge updates, profiles and preferences are first-class operations, which LongMemEval tests and LoCoMo barely does.

## The case for RAG

- **Cost and speed.** Writes need no LLM: ingest is milliseconds per session. Memory systems measured here took 33 s (OpenViking) to 100–200 s (EverOS, under load) per LoCoMo session, and a single LongMemEval question costs an extraction system about half a LoCoMo ingest.
- **Nothing is lost.** Extraction is a lossy, model-dependent step. OpenViking's extraction keeps durable entities and preferences but drops episodic detail, and scored *below* plain RAG on the same LoCoMo questions (56.6% vs 60.8%, partial) while returning more text. In the selective benchmark OpenViking lost 8 of 174 planted codes in extraction; raw turns lost none.
- **Better retrieval closes the gap, overall.** A stronger plain-retrieval baseline (`RagPlusAdapter`: hybrid keyword and vector search, the reranker Hindsight uses, each hit widened to its neighbouring turns; still nothing derived) scores **71.2%** on LoCoMo, above Hindsight (69.7%, difference not significant) and Mem0 (68.5%, p = 0.02), with about 27% more text (a budget-matched check is running). It wins on single-hop lookups (82.2% vs 75%) and loses on multi-hop and temporal questions. So most of the memory systems' lead over plain RAG was retrieval quality; what remains is the cross-session reasoning above.
- **Vendors' own numbers point the same way.** In Mem0's paper ([arXiv 2504.19413](https://arxiv.org/abs/2504.19413), GPT-4o-mini answering, its own lenient judge), **full context beat Mem0** (72.9% vs 66.9%, 68.4% with its graph), though Mem0 beat RAG (best 61.0%, with only two 256-token chunks per question); the paper's case for Mem0 is cost: about 1,800 tokens and 1.4 s p95 per answer against 26,000 tokens and 17 s for full context. AWS reports its own RAG baseline (77.7%) beating AgentCore's memory (70.6%). Vendor numbers use their own judges and aren't comparable with ours. 
- **Simplicity and audit.** Every retrieved word was said, by someone identifiable, in a session that can be cited.

## What it means for memgate

- **RAG is the easy case for permissions.** An item is a source turn, so it carries its conversation's label set and nothing more; memgate's filter is then a list of label-set IDs inside the vector query. On plain RAG, memgate leaked nothing in any probe while recalling 100% of permitted facts.
- **Memory systems are the hard case, and the reason memgate exists.** Whenever a system combines memories (consolidation, merging, summaries, profiles), the result mixes the sources' labels; the survey's finding was that "filtering search by label is the easy part; where memories get combined is the hard part" ([[Architecture Survey]]). memgate's rules (derived items take the union of identity and location labels and the intersection of participants; no merging across label sets; lineage kept) are what make derived memory safe ([[Label and Memory Types]]). On Hindsight and OpenViking, with consolidation kept inside label sets, memgate also leaked nothing.
- **So the choice of memory layer is mostly about efficacy and cost; memgate's job is to make either safe.** If a host needs cross-session reasoning, a memory system plus memgate's derivation rules is the stronger design; if it needs exact recall cheaply, RAG plus memgate's filter is simpler and leaks nothing by construction.

## Open

- [x] How much of the LoCoMo gap a stronger RAG closes: all of it overall (rag-plus 71.2%), not on multi-hop or temporal questions. Budget-matched check running.
- [ ] What full context scores on LoCoMo.
- [ ] Whether the picture holds on LongMemEval, which tests updates and long histories (pilot running).
- [ ] Equal-budget comparison across every system (`smbench.locomo.rebudget`, running): EverOS's apparent lead came with six times the text.
