---
type: module
status: active
authority: describes
summary: "The published benchmark record (a private claude.ai artifact) built from benchmark/site/registry.json and the run reports: systems, benchmarks, results with 95% intervals, published comparisons, protocol, runs and findings. Edit the registry, rebuild, republish to the same URL."
created: 2026-09-28
updated: 2026-09-28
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

1. **Edit `benchmark/site/registry.json`:**
   - a memory system goes in `systems`; its `slot` (1–10, or null for grey) fixes its chart colour, and an optional `order` places it among the others (default: its slot);
   - a benchmark goes in `benchmarks`, with its categories;
   - a run goes in `runs`, pointing at its report JSON (or `null` while it is running); `headline: true` puts it at the top of the page; `requests` may be null when not counted;
   - vendor or paper figures go in `published`, each with a `kind` of `paper` or `vendor`. They appear inline in that benchmark's results, as a hollow ○ (paper) or ◇ (vendor claim) in the system's colour on the chart, and as indented rows under the system in the table;
   - dated lessons go in `findings`;
   - fixed settings go in `protocol`.
2. **Rebuild:** `uv run python -m smbench.site.build` (from benchmark/, in any env with smbench installed).
3. **Republish:**
   - **In the session that first published it:** republish the same file path.
   - **From any other session:** pass the URL above as `url`, which keeps the link.

## Report formats

`normalise` reads two formats:
- **`aggregate`:** the output of `benchmark/src/smbench/locomo/aggregate.py`; a system named `system@prefix` (taken from another run) is shown as the system itself. The LongMemEval report (`reports/longmemeval-lme5-2026-10-04.json`) is written in the same shape, its scores keyed by the lowercased category names; since 2026-10-06 `benchmark/src/smbench/longmemeval/aggregate.py` writes it, pooling several subsets (and reproduces that 30-question report exactly).
- **`pilot`:** the early single-conversation report.

Category scores are matched to the benchmark's categories by name. A new benchmark whose report looks different needs a new format branch in `normalise`.

## Design

- **Results:** a dot at each accuracy with its 95% interval, per category and system, plus a table with the same numbers.
- **Colours:** each system keeps one colour across every chart. Since 2026-10-05: Hindsight, Mem0, OpenViking, EverOS, rag-plus, rag-rerank, rag, full context and memgate take slots 1–9, and Falda (added 2026-10-06) slot 10 (olive), listed after EverOS; controls and checks are grey. Slots 1–4 were validated for colour-blind separation in light and dark; slots 5–10 (violet, raspberry, slate, bronze, the page accent, olive) were not.
- **Accessibility:** aqua and yellow fall below 3:1 contrast on light, so every chart has a legend, labels and a table view.
- **Tooltips:** on every dot, reachable by keyboard.
