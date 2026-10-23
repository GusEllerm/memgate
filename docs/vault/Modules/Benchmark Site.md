---
type: module
status: active
authority: describes
summary: "The published benchmark record (a claude.ai artifact) built from benchmark/site/registry.json and the run reports: systems, benchmarks, results with 95% intervals and paired tables, published figures apart from ours, protocol, runs and a change log; data and method only, no conclusions. Edit the registry, rebuild, republish to the same URL."
created: 2026-09-28
updated: 2026-10-09
tags: [module, benchmark, site]
---

# Benchmark Site

> [!abstract] Role
> One page that describes the benchmarking and its results. It grows as memory systems, benchmarks and runs are added.

**Published at:** https://claude.ai/artifact/4cAXRXWnBoiZGrsmfHkMNd (version 13 on 2026-10-08; shared as "Anyone with the link", changed from the page's Share menu).

Code:
- `benchmark/src/smbench/site/build.py` (`build`, `normalise`);
- the page template `benchmark/site/template.html`;
- the data `benchmark/site/registry.json`.

The built page, benchmark/site/build/smbench.html, is gitignored.

## How to update

The page shows data and how it was produced, not conclusions (Gus, 2026-10-09; D105): runs carry a descriptive `kind` and `scope`, never a verdict, and dated events go in a change log, not findings.

1. **Edit `benchmark/site/registry.json`:**
   - a memory system goes in `systems`; its position in that list is its place in every chart and table, and its `slot` (1–10, or null for grey) fixes its colour;
   - a variant of a system (a report key `system@prefix`, e.g. `falda@faldasci`) is mapped in `variants` to its own id, drawn in its parent's colour with a hollow dot; two report keys landing on one system stop the build;
   - a benchmark goes in `benchmarks`, with its categories and an optional fixed `axis` range (one range per benchmark across its views);
   - a run goes in `runs`, pointing at its report JSON (or `null` while it is running), with `kind` and `scope`, an optional `status` (a pending note) and `pending` (systems whose figures may change, marked †); `headline: true` puts it at the top;
   - vendor or paper figures go in `published`, each with a `kind` of `paper` or `vendor` and its setup; they appear only in the "Published figures" table, never on our charts;
   - dated data events (runs added, re-run, superseded, rule changes, reviews) go in `change_log`; terms in `glossary`; shared settings in `protocol`; the header status list in `status`.
2. **Rebuild:** `uv run python -m smbench.site.build` (from benchmark/, in any env with smbench installed).
3. **Republish:**
   - **In the session that first published it:** republish the same file path.
   - **From any other session:** pass the URL above as `url`, which keeps the link.

## Redesign (v2)

**v2 published (private) at:** https://claude.ai/artifact/K5VV53KGFK9P7rJmJmxnW9 (2026-10-20, data to that day: LongMemEval's 230-question view, HaluMem with rag-plus's re-run; D144). The shared page above is still v1 until Gus chooses to replace it; republish v2 from `benchmark/site/build/smbench-v2.html`.


A second template, `benchmark/site/template-v2.html`, built with `build --template site/template-v2.html --out site/build/smbench-v2.html` (defaults unchanged, so the published page builds byte-identically). It follows the three visualisation reviews (D105): status chips, plain benchmark introductions with real examples, grouped systems with what each keeps, the protocol stated once, results per benchmark with views grouped Main / Other text budgets / Checks / Earlier, labelled rows with shape by role and a fixed axis, paired differences against a chosen reference, a HaluMem section in three stages with user-clustered intervals (`normalise_halumem`, `hm_pairs`), published figures with a protocol-difference matrix, conditions with IDs, run history and provenance (report hashes, git state). Its copy and settings live under the registry's `v2` key, which the current page ignores (`page_data_v2`, `normalise_v2`); its additions merge into base entries with the same id, conditions apply to a system and its variants (`conditions_v2`), and `protocol_edits` and `glossary_add` adjust shared copy for v2 only. It goes live once HaluMem's data is complete (D109).

## Report formats

`normalise` reads three formats (and `normalise_halumem` a fourth, HaluMem's):
- **`aggregate`:** the output of `benchmark/src/smbench/locomo/aggregate.py`, and of `benchmark/src/smbench/longmemeval/aggregate.py` (same shape, scores keyed by the lowercased category names). Percentages are computed once from the correct count and n (the count recovered exactly from the 4-decimal accuracy), and Wilson intervals from them. `paired` is kept in any form (list, dict, or mapping of pairs) and shown per view as a collapsed table: A, B, only A, only B, A−B, its interval and method, p and Holm p where the report has them, with no outcome labels; where the report has the conversation sign-flip test (LoCoMo), also conversations better on each side, the sign-flip p and its Holm p.
- **`pilot`:** the early single-conversation report.
- **`beam`:** the output of `benchmark/src/smbench/beam/aggregate.py`, read by `normalise_beam` (since 2026-10-23, D148). Its scores are means of graded rubric items, so `_beam_cell` never turns them into counts: each cell is the score in percent with the report's 95% cluster-robust t interval over conversations, n the questions behind it (360 overall, 36 per ability); per-conversation values come from `overall.per_conversation`; the paired tests carry the cluster-t interval and the conversation sign-flip p with its Holm value, and no McNemar. The template draws BEAM with the accuracy view, with its own interval label, reading note and table caption, ticks per conversation as on LoCoMo, and a paired table without the McNemar and only-A/B columns; the benchmarks with a results section are the template's `BENCHES` list, and the Methods paragraph on statistics reads each benchmark's headline view.

Category scores are matched to the benchmark's categories by name. A new benchmark whose report looks different (HaluMem's stages) needs a new format branch in `normalise`.

## Design

- **Results:** a dot at each accuracy with its 95% interval, per category and system, in registry order on a fixed axis per benchmark, plus a table with the same numbers and a paired table.
- **Colours:** each system keeps one colour across every chart. Since 2026-10-05: Hindsight, Mem0, OpenViking, EverOS, rag-plus, rag-rerank, rag, full context and memgate take slots 1–9, and Falda (added 2026-10-06) slot 10 (olive), listed after EverOS; controls and checks are grey. Slots 1–4 were validated for colour-blind separation in light and dark; slots 5–10 (violet, raspberry, slate, bronze, the page accent, olive) were not.
- **Accessibility:** aqua and yellow fall below 3:1 contrast on light, so every chart has a legend, labels and a table view.
- **Tooltips:** on every dot, reachable by keyboard.
