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

*Draft 2026-10-04, written for Gus. Evidence from the runs logged in [[2026-10-04 Benchmark breadth]] and [[Review Benchmark fairness 2026-10-04]]. LoCoMo comparisons are paired on all 1,540 questions; intervals are clustered by conversation. Corrected after the fourth review (D53): earlier wording overstated what the runs show.*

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

- **Some answer some cross-session questions better.** On LoCoMo, Hindsight leads both retrieval baselines on multi-hop questions (48.2% vs 39.7% for the stronger RAG and 37.2% for plain RAG) and Mem0 leads on temporal ones (80.1% vs 74.5% and 67.9%): where joining scattered pieces and resolving dates at write time should help. But each edge belongs to one system: at k = 20, Mem0 (40.8%) and OpenViking (42.5%) are no better than the stronger RAG on multi-hop (at 6,000 characters each, Mem0 does lead it on multi-hop, 50.0% vs 41.8%, uncorrected). And both edges are borderline: whether each survives correction for the eight category tests depends on the test (clustered by conversation, Hindsight's multi-hop edge fails at p = 0.011 and Mem0's temporal edge holds at p = 0.001; by McNemar, which treats questions as independent, it is the other way round). The multi-hop edge is also confounded: the stronger RAG's ten windows reach 7 distinct sessions per question, Hindsight's, Mem0's and plain RAG's twenty items 10–13, EverOS's 7–15 episodes about 9. Against plain RAG at almost the same text, Hindsight leads by 7.2 points (95% interval +2.4 to +11.3), but that includes Hindsight's own retrieval (keyword and graph search, a reranker), not only its extraction.
- **Long, user-centred histories.** On LongMemEval (about 50 sessions per question, 6,000 characters each) every memory system scored above every plain-retrieval baseline (22–28 of 30 against 15–21), with the gains on multi-session and preference questions; Hindsight's lead (28/30; 27/30 without the question date only it receives) is significant against the three baselines (Holm over those three). Small sample (30 questions).
- **Compression.** Facts carry more per token than turns full of greetings and filler, which matters once a history no longer fits in the answer model's context (LongMemEval-S histories are about 115k tokens, already too long for our endpoint's 65k window).
- **Updates and personalisation.** Knowledge updates, profiles and preferences are first-class operations, which LongMemEval tests and LoCoMo barely does.

## The case for RAG

- **Cost and speed.** Writes need no LLM: ingest is milliseconds per session. Memory systems measured here took a median 31 s (Hindsight), 41 s (Mem0), 66 s (OpenViking) and 104 s (EverOS) per LoCoMo session, on a shared endpoint, and a single LongMemEval question costs an extraction system about half a LoCoMo ingest.
- **Nothing is lost.** Extraction is a lossy, model-dependent step. OpenViking's extraction keeps durable entities and preferences but drops episodic detail: it scored 57.8% on LoCoMo against plain RAG's 62.5% (not significant once clustered by conversation, interval −10.5 to +1.0) while returning 2.6 times the text, and 5–45% of its items carry no date. In the selective benchmark OpenViking lost 8 of 174 planted codes in extraction on one ingest and 4 on another; raw turns lost none.
- **Better retrieval closes most of the gap.** A stronger plain-retrieval baseline (`RagPlusAdapter`: hybrid keyword and vector search, the reranker Hindsight uses, each hit widened to its neighbouring turns; still nothing derived) scores **71.2%** on LoCoMo: **not distinguishable from Hindsight** (69.7%; +1.5, clustered interval −2.8 to +5.7, too wide to call equivalent within ±3) and a little above Mem0 (68.5%; +2.7, interval +0.5 to +5.0), with 27% more text than Hindsight and 41% more than Mem0; at equal budgets it stays level with the best memory systems (69.2% at 2,500 characters, 72.9% at 6,000, Mem0 72.4%). It does better on single-hop lookups (82.2% vs 75%), though against Hindsight that too sits at the edge of the multiple-test correction. Mem0 and plain RAG have no reranker; Hindsight and rag-plus do. So much of the memory systems' lead over plain RAG was retrieval quality; whether write-time reasoning adds anything beyond it is not settled by these runs. EverOS has the highest raw score (73.0%) but with 4.5–6.3 times the text of the others; at 6,000 characters each it scores 68.7%, below Mem0 and rag-plus.
- **Vendors' own numbers point the same way.** In Mem0's paper ([arXiv 2504.19413](https://arxiv.org/abs/2504.19413), GPT-4o-mini answering, its own lenient judge), **full context beat Mem0** (72.9% vs 66.9%, 68.4% with its graph), though Mem0 beat RAG (best 61.0%, with only two 256-token chunks per question); the paper's case for Mem0 is cost: about 1,800 tokens and 1.4 s p95 per answer against 26,000 tokens and 17 s for full context. AWS reports its own RAG baseline (77.7%) beating AgentCore's memory (70.6%). Vendor numbers use their own judges and aren't comparable with ours. 
- **Simplicity and audit.** Every retrieved word was said, by someone identifiable, in a session that can be cited.

## What it means for memgate

- **RAG is the easy case for permissions.** An item is a source turn, so it carries its conversation's label set and nothing more; memgate's filter is then a list of label-set IDs inside the vector query. On plain RAG, memgate leaked nothing in any probe while recalling 98–100% of permitted facts (98.2% on large worlds with indirect questions).
- **Memory systems are the hard case, and the reason memgate exists.** Whenever a system combines memories (consolidation, merging, summaries, profiles), the result mixes the sources' labels; the survey's finding was that "filtering search by label is the easy part; where memories get combined is the hard part" ([[Architecture Survey]]). memgate's rules (derived items take the union of identity and location labels and the intersection of participants; no merging across label sets; lineage kept) are what make derived memory safe ([[Label and Memory Types]]). On Hindsight and OpenViking, with consolidation kept inside label sets, memgate also leaked nothing.
- **So the choice of memory layer is mostly about efficacy and cost; memgate's job is to make either safe.** If a host needs cross-session reasoning, a memory system plus memgate's derivation rules is the stronger design; if it needs exact recall cheaply, RAG plus memgate's filter is simpler and leaks nothing by construction.

## Open

- [x] How much of the LoCoMo gap a stronger RAG closes: not distinguishable from Hindsight and a little above Mem0 overall, with more text; Hindsight's multi-hop and Mem0's temporal edges are borderline. Equal-budget check running.
- [x] What full context scores on LoCoMo: 74.3% with the whole conversation (about 91,000 characters per question), only 1.4 points above rag-plus and 1.9 above Mem0 at 6,000 characters; it trails the memory systems on temporal questions (72.9% vs Mem0 81.9%).
- [x] Whether the picture holds on LongMemEval (30 questions, 6,000 characters each): it does not. There the memory systems lead plain retrieval (Hindsight 28/30, EverOS 25, Mem0 24, OpenViking 22 vs rag-rerank 21, rag 19, rag-plus 15), mostly on multi-session and preference questions; only Hindsight's lead is significant at this size, and it holds without the question date (27/30). So the case for memory systems is strongest over long, user-centred histories with many sessions, and weakest on LoCoMo-style recall of what was said.
- [x] Equal-budget comparison (LoCoMo). At 2,500 characters: rag-plus 69.2%, Hindsight 68.3%, Mem0 68.0%, EverOS 59.4%, rag 59.2%, OpenViking 53.5%. At 6,000: rag-plus 72.9%, Mem0 72.4%, rag-rerank 71.4%, Hindsight 70.0%, EverOS 68.7%, rag 66.3%, OpenViking 57.3%. On overall accuracy at matched text no memory system beats the best plain retrieval (by category, Hindsight beats it on multi-hop at 2,500). Counting content only, so the date prefixes the harness adds (13–20% of a fact list, 1–4% of windows) don't count, changes nothing: at 5,000 content characters rag-plus 73.3%, Mem0 71.6%, rag-rerank 70.5%, Hindsight 69.5%, EverOS 66.4%; EverOS's 73.0% at k = 20 came with about 19,000 characters, and at 6,000 it trails Mem0 and rag-plus. More text helps fact lists and plain retrieval as well. A second ingest moves Mem0 and Hindsight by 1–3 points (rag-plus 0.3), so the top systems' differences are within ingest noise.
