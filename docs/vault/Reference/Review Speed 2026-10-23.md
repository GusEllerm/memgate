---
type: review
status: active
authority: reference
summary: "Speed suite's remaining parts (plan §3), 2026-10-23. Complex-policy stress at 100k label sets: every variant compiled and matched Cedar's exact answer; cold decisions 182–297 ms, warm under 0.2 ms. Hindsight's tag-filtered vector search: recall@50 0.94 at a 10% filter (0.41 without iterative scan), 0.98–1.0 elsewhere. AgentCore fan-out stand-in: agents read 9.6–30 label sets per location on average in the generated worlds; one query per label set found the exact top 50 every time and took 0.6–22.5 ms over 8 connections (0.6–70 ms in turn) for 1–200 label sets, against 0.8–9 ms and recall 0.89–1.0 for one filtered query."
created: 2026-10-23
updated: 2026-10-23
tags: [memgate, benchmark, speed, results]
---

# Review: speed suite, 2026-10-23

*Plan §3's remaining parts ([[Benchmark Plan]]), with the modules in [[Speed Suite]]: `benchmark/src/smbench/speed/stress.py`, `benchmark/src/smbench/speed/filtered.py`, `benchmark/src/smbench/speed/fanout.py`. Gus chose, 2026-10-23: filtered search on Hindsight only, AgentCore fan-out as a local stand-in (D148, D149). Summaries committed as `benchmark/reports/speed-*-2026-10-23.json`; registries, databases and raw runs in benchmark/results/speed/ (gitignored). Apple Silicon laptop, macOS 26.6.2, Python 3.12.11, cedarpy 4.12.1, pgvector 0.8.5 on PostgreSQL 18.1 (Hindsight's embedded pg0), hindsight-api 0.10.1, memgate from the repository's source at 0.4.4 (the reports say 0.4.0: the editable install's metadata is stale; the reports now read `memgate.__version__`). Seed 1.*

## Complex-policy stress (memgate decisions, no store)

100,000 label sets; baseline world 500 agents, 60 locations, 8 environments, a quarter of locations high-assurance; one dimension changed at a time; 20 timed asks per variant (medians).

| Variant | High-assurance locations | Readable per ask | Cold | Warm | Write | Compiled, equal to exact |
| --- | --- | --- | --- | --- | --- | --- |
| baseline | 18 of 60 | 9.1 | 185 ms | 0.075 ms | 1.8 ms | yes |
| 64 environments (64 locations) | 11 of 64 | 9.7 | 188 ms | 0.080 ms | 1.9 ms | yes |
| 512 environments (512 locations) | 110 of 512 | 2.3 | 192 ms | 0.175 ms | 6.5 ms | yes |
| 75% high-assurance | 46 of 60 | 9.1 | 182 ms | 0.077 ms | 1.9 ms | yes |
| 100% high-assurance | 60 of 60 | 9.1 | 201 ms | 0.078 ms | 1.9 ms | yes |
| wide label sets (6–12 participants) | 18 of 60 | 29.4 | 258 ms | 0.097 ms | 2.0 ms | yes |
| 10 forbid rules | 18 of 60 | 7.0 | 192 ms | 0.075 ms | 1.9 ms | yes (42 label sets removed over the 20 asks) |
| 100 forbid rules | 18 of 60 | 3.9 | 297 ms | 0.104 ms | 4.4 ms | yes (103 removed) |

No ask fell back to checking every label set with Cedar. memgate's world is flat (environments hold locations), so the plan's "deep hierarchies" has no counterpart.

## Filtered vector search in Hindsight

A separate Hindsight database: one bank of 100,000 units copied from the LongMemEval banks (55,915 `world`, 41,615 observations, 2,470 experiences), each under one of 1,000 label sets (16 to 6,512 units, median 45). 100 LongMemEval questions; k = 50 on the `world` fact type; Hindsight's recall index settings (`hnsw.ef_search` 200, iterative scan strict_order, `hnsw.max_scan_tuples` 4000). Run `filtered-2026-10-23d` (the reference run; see Incidents for a–c). Medians; load average 4–10 during the run.

| Filter (share of bank) | Label sets allowed | Matching `world` units | Plan (of 100 queries) | Recall@50, index | Recall@50, no iterative scan | Index query | Exact | Hindsight's whole recall |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0.18% | 2.5 | 103 | sort of filtered rows (100) | 1.0 | 1.0 | 0.87 ms | 26 ms | 307 ms |
| 1.3% | 13.2 | 747 | HNSW index (2) | 0.998 (min 0.84) | 0.985 (min 0.24) | 3.1 ms | 34 ms | 585 ms |
| 10.4% | 102.6 | 5,829 | HNSW index (100) | 0.942 (min 0.80) | 0.409 (20.5 rows returned) | 8.3 ms | 86 ms | 708 ms |
| 50.6% | 500.5 | 28,274 | HNSW index (100) | 0.979 (min 0.86) | 0.979 | 5.3 ms | 267 ms | 929 ms |
| no filter | all | 55,915 | HNSW index (100) | 0.989 (min 0.90) | 0.989 | 4.5 ms | 45 ms | 778 ms |

Exact search reads the whole table (index scans off). Hindsight's whole recall (budget "mid", the tags as memgate sets them) returned 104–110 results on average at every filter. 13 pairs of identical embeddings among the 55,915 `world` units, so ties do not move recall.

## AgentCore fan-out (local stand-in)

AgentCore Memory retrieves one namespace prefix or subtree per call; memgate's label sets do not nest, so in AgentCore each label set would be a namespace, and a recall one retrieval per label set the agent may read. No AWS service was called.

**How many label sets an agent may read at a location** (memgate's `allowed_ids`):

| World | Label sets | Agents / locations | Mean | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- | --- |
| selective suite, all 3,520 pairs (85% read none) | 174 | 80 / 44 | 0.2 | 0 | 1 | 6 |
| selective suite, the 522 pairs that read any | 174 | 80 / 44 | 1.4 | 1 | 3 | 6 |
| generated, realistic mix | 1,000 | 20 / 8 | 17.2 | 17 | 23 | 28 |
| generated, realistic mix | 10,000 | 100 / 20 | 14.0 | 14 | 20 | 25 |
| generated, realistic mix (400 pairs) | 100,000 | 500 / 60 | 9.6 | 9 | 15 | 19 |
| generated, wide label sets (400 pairs) | 100,000 | 500 / 60 | 30.0 | 30 | 40 | 50 |

The generated worlds spread label sets evenly over agents and locations; how a deployment's would spread is not measured.

**One filtered query against one query per label set.** Each of the 1,000 label sets' `world` units copied into a table of its own with an HNSW index as Hindsight builds them (26 units median, 3,708 at most); N label sets drawn at random per query, 100 queries per N, the order of the four ways rotating from query to query. Medians; load average 7.4–8.1 during the run.

| N | Matching units | Recall@50, one filtered query | Recall@50, one query per label set | One filtered query | Per label set, in turn | Per label set, 8 connections | Exact |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 48 | 1.0 | 1.0 | 0.84 ms | 0.61 ms | 0.62 ms | 24 ms |
| 2 | 124 | 0.998 | 1.0 | 0.83 ms | 1.0 ms | 0.70 ms | 22 ms |
| 5 | 240 | 0.998 | 1.0 | 2.0 ms | 2.6 ms | 1.2 ms | 26 ms |
| 10 | 484 | 0.999 | 1.0 | 2.5 ms | 4.9 ms | 2.1 ms | 28 ms |
| 20 | 1,102 | 0.989 (min 0.70) | 1.0 | 3.9 ms | 8.8 ms | 3.4 ms | 35 ms |
| 50 | 2,914 | 0.895 (min 0.70) | 1.0 | 8.2 ms | 20 ms | 6.9 ms | 59 ms |
| 100 | 5,756 | 0.942 (min 0.80) | 1.0 | 8.4 ms | 32 ms | 10.9 ms | 97 ms |
| 200 | 11,091 | 0.955 (min 0.78) | 1.0 | 9.1 ms | 70 ms | 22.5 ms | 167 ms |

The filtered query sorted the filtered rows up to N = 20 and used the HNSW index from N = 50 (first query's plan at each N); the per-label-set queries' first plans were a scan and sort of the small table. Planning took 0.02–0.6 ms. Not measured: AgentCore's own time per retrieval, and Hindsight's whole recall once per label set.

## Incidents

- **Consolidation on the speed server (D149).** The copied units carry no `consolidated_at`, so Hindsight's periodic reconcile scheduled consolidation for them five minutes after the server started: 1,166 LLM calls through the gateway (09:50–10:08) and 716 observations added to `speed-filter` before it was stopped and the operations cancelled. The server now runs with its worker off ([[Speed Suite]]).
- **Plan cache (D149).** The first three filtered runs (a–c) used asyncpg's prepared-statement cache, with which Postgres switches a repeated statement to a generic plan after five runs; that plan cannot use a bank's partial HNSW index and kept the settings it was planned under, so the index modes ran exact sorts from about the sixth query on (checked: with the cache, the no-iterative query returned 18–23 rows for five runs and then 50; without, 18–26 every time). Hindsight's pool has no statement cache. Run d and the fan-out run have none either. Run a also overlapped the consolidation; b and c ran while another session's `livedocs replay` held the load at 17–19.
- **Source database record.** Starting the LongMemEval source database with pg0's own defaults rewrote its `instance.json` (user and database `postgres`); restarted through Hindsight's `EmbeddedPostgres`, which wrote it back as Hindsight does (user and database `hindsight`). The database itself was not changed.
