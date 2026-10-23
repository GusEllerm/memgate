---
type: module
status: active
authority: describes
summary: "benchmark/src/smbench/speed: plan §3. cedar.py times memgate's decisions from 1k to 1M label sets; stress.py makes the world and policy harder at 100k; filtered.py measures Hindsight's tag-filtered vector search against exact search; fanout.py stands in for AgentCore's one retrieval per namespace (partition counts, and one filtered query against one query per label set's bank)."
created: 2026-10-04
updated: 2026-10-23
tags: [memgate, benchmark, speed]
---

# Speed Suite

Plan §3 of the [[Benchmark Plan]]: how fast memgate decides, and what its filtering costs in the store. Results: [[Review Speed Cedar 2026-10-01]], [[Review Speed 2026-10-23]].

## What it is

- **`benchmark/src/smbench/speed/cedar.py`**, run as `python -m smbench.speed.cedar --out results/speed/<run> [--sizes ...]` in an environment with memgate and cedarpy (`.venvs/hindsight`, with `PYTHONPATH=src`).
- `SHAPES` maps a registry size (1k, 10k, 100k, 1M label sets) to a world (agents, locations, environments); `build_world` builds it with a quarter of locations high-assurance, and `label_sets` yields a realistic, distinct mix (80% conversations with 2 to 4 participants, 10% personal memory, 10% notes).
- `measure` registers the label sets in a fresh on-disk `Registry`, then times, for 20 random (agent, location) asks: `Policy.allowed_ids` on a fresh `Policy` (**cold**: partial evaluation plus the compiled query over the whole registry), the same `Policy` again after `TOP_UP` more label sets (**warm**: the incremental path), `Policy.allowed_ids_exact` up to `EXACT_LIMIT` (the reference answer, compared with the compiled one and reported as `compiled_matches_exact`), and `Policy.may_write`.
- `timed` reports median, p95, min and max in milliseconds. The report (`report.json`) records the machine, Python, cedarpy and memgate versions.
- `benchmark/tests/test_speed.py` runs `measure` at the smallest size and checks the compiled filter agrees with Cedar.

- **`benchmark/src/smbench/speed/stress.py`** (complex-policy stress, D148): holds the registry at `SIZE` (100,000) label sets and changes one dimension at a time from `BASE` (`VARIANTS`): more environments, more high-assurance locations, wide label sets (`wide_label_sets`: 6 to 12 participants at one location), and operator-added forbid rules (`extra_forbids`, aimed at the timed asks so they apply). Per variant, `measure` reports whether memgate's compiler handled every residual (`compiled`, via `Policy._residual_where` raising `Unsupported`), the cold, warm and `may_write` timings, `compiled_matches_exact` on the full registry, and `removed_by_forbids`. memgate's world is flat, so the plan's "deep hierarchies" has no counterpart.
- **`benchmark/src/smbench/speed/filtered.py`** (filtered vector search, Hindsight only, D148): a separate Hindsight server on its own embedded Postgres (`pg0://smbench-speed`, port 8892); `populate` creates a bank through the API and copies 100,000 units from the LongMemEval banks, each under one of 1,000 label sets with skewed sizes. For each query and each target share of the bank (`SHARES`), `vector_query` runs the `world` search exactly (index scans off), through the HNSW index with Hindsight's recall settings (`EF_SEARCH`, iterative scan, `MAX_SCAN_TUPLES`), and with iterative scan off; recall@k against exact, latency, the plan each query got (`plan`, split by whether it used the HNSW index), the load average, and Hindsight's whole recall with the tags as memgate sets them.
- **`benchmark/src/smbench/speed/fanout.py`** (AgentCore fan-out as a local stand-in, D149): AgentCore retrieves one namespace prefix or subtree per call, and memgate's label sets do not nest, so in AgentCore each label set would be a namespace and a recall one retrieval per readable label set. `partitions` counts readable label sets per (agent, location) with memgate's `allowed_ids` (`readable_counts`, `distribution`, `describe`) in a copy of the selective suite's registry (`copy_registry`) and in the speed suite's generated worlds. `search` needs only the speed database: `make_partitions` copies each label set's `world` units of `SHARED` into a table of its own in schema `SCHEMA` with an HNSW index (not Hindsight banks: 1,000 banks would put 3,000 partial indexes on Hindsight's one table, which every query locks and plans over). As the allowed count grows (`NS`), `vector_level` compares one filtered query on the shared bank with one query per label set merged by distance (`merge`), in turn and over a pool of `POOL` connections that keep their settings (`KeepSettings`), against exact, in a rotating order; `recall_at_k` counts a result within the exact k-th distance.
- `benchmark/tests/test_speed.py` also runs the stress variants at a small size, and checks the fan-out merge, its recall with ties, and partition counts.
- Database connections (`pg_config` in filtered.py) have no prepared-statement cache, as Hindsight's pool: with asyncpg's default cache Postgres switches a repeated statement to a generic plan after five runs, which cannot use a bank's partial HNSW index (D149).

## Running the speed server

Start it with the worker off: `HINDSIGHT_API_WORKER_ENABLED=false`, `HINDSIGHT_API_ENABLE_AUTO_CONSOLIDATION=false`, `HINDSIGHT_API_CONSOLIDATION_RECONCILE_INTERVAL_SECONDS=0`. The copied units have no `consolidated_at`, so Hindsight's periodic reconcile otherwise schedules consolidation for them, and that calls the LLM (2026-10-23: about 1,170 calls through the gateway before it was stopped, 716 observations added to `speed-filter`; D149). Timing runs also need a quiet machine; each report records the load average.
