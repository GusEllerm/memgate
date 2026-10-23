"""AgentCore fan-out, as a local stand-in (plan §3 "AgentCore fan-out"; Gus, 2026-10-23: a local stand-in; D149).

    PYTHONPATH=src .venvs/hindsight/bin/python -u -m smbench.speed.fanout partitions --out results/speed/fanout-2026-10-23
    PYTHONPATH=src .venvs/hindsight/bin/python -u -m smbench.speed.fanout search --out results/speed/fanout-2026-10-23

AgentCore Memory keeps records under namespaces, and one retrieval searches one namespace prefix or one subtree
(bedrock-agentcore SDK: `namespace`, `namespace_path`; a Strands session configured with several namespaces makes one
retrieval per namespace). memgate's label sets do not nest: a conversation is readable by each of its participants at
its location, and an agent may read only the conversations it took part in, so no namespace tree puts exactly the label
sets one agent may read under one subtree (short of copying every record under each participant). Stored in AgentCore,
each label set is a namespace of its own, and a recall is one retrieval per label set the agent may read, merged. No AWS
service is called here: one table with its own vector index per label set stands in for one namespace per label set.

`partitions`: how many label sets an agent may read at a location (memgate's `allowed_ids`: the number of retrievals
such a recall makes), in
- the selective suite's world and memgate's registry from those runs (read from a copy), every (agent, location), and
  the pairs with at least one;
- the speed suite's generated worlds: `smbench.speed.cedar`'s shapes at 1k, 10k and 100k label sets (the realistic
  mix), and `smbench.speed.stress`'s wide label sets at 100k; every pair, or SAMPLE pairs where a world has more.

`search`: what recall costs as that number grows, in the speed database of `smbench.speed.filtered` (its bank SHARED:
100,000 units under 1,000 label sets), with no Hindsight server. Each label set's `world` units are copied into a table
of their own (schema SCHEMA: the shared unit's id and its embedding) with an HNSW index as Hindsight builds them
(`vector_cosine_ops`, pgvector's defaults). Not Hindsight banks: one bank per label set would put 3,000 partial indexes
on Hindsight's one table, which every query locks and plans over (Hindsight's own code advises against indexes for
small banks, its issue #3485), a cost of that layout rather than of fan-out. For N allowed label sets (NS, drawn at
random for each of Q queries), k = 50, with Hindsight's recall index settings (`hnsw.ef_search` 200, iterative scan
strict_order, `hnsw.max_scan_tuples` 4000) and, as Hindsight's pool, no prepared-statement cache and no settings reset
when a pooled connection is returned:
- `single`: one query on the shared bank filtered to the N label sets (memgate's way: `tags && allowed`);
- `fanout_serial`: N queries, one per label set's table, each its top k, merged by distance into the top k, on one
  connection in turn;
- `fanout_parallel`: the same N queries over a pool of POOL connections (at most POOL at a time);
- `exact`: the true top k over the N label sets on the shared bank (index scans off);
in an order that rotates from query to query, reporting recall@k against exact (a result counts when its distance is
within the exact k-th distance, so tied copies are not misses), latency, and queries made per recall; and, for the first
query at each N, Postgres's planning and execution time and the indexes its plans use. The one-minute load average at
the start and end of each N is recorded, since other work on the machine moves the latencies. Not measured: AgentCore's
own time per retrieval (no AWS call is made), and Hindsight's whole recall once per partition.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import heapq
import json
import os
import platform
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

import asyncpg

import memgate
from memgate.context import load_world
from memgate.policy import Policy
from memgate.registry import Registry

from smbench.speed import cedar, stress
from smbench.speed.filtered import EF_SEARCH, K, MAX_SCAN_TUPLES, embed, pg_config, stats, vec

GATE = Path(__file__).resolve().parents[3] / "results/selective/gate"
SHARED, SCHEMA = "speed-filter-b", "fanout"
NS = [1, 2, 5, 10, 20, 50, 100, 200]
POOL = 8
SAMPLE = 400
EPS = 1e-6
MODES = ["exact", "single", "fanout_serial", "fanout_parallel"]
TUNE = f"SET hnsw.ef_search = {EF_SEARCH}; SET hnsw.iterative_scan = strict_order; SET hnsw.max_scan_tuples = {MAX_SCAN_TUPLES}"
SQL_SHARED = (f"SELECT id::text AS id, embedding <=> $2::vector AS d FROM memory_units WHERE bank_id = $1 AND fact_type = 'world' "
              f"AND tags && $3::varchar[] ORDER BY embedding <=> $2::vector LIMIT {K}")


def table(label: str) -> str:
    return f"{SCHEMA}.p_{label.replace('-', '_')}"


def sql_part(label: str) -> str:
    return f"SELECT source AS id, embedding <=> $1::vector AS d FROM {table(label)} ORDER BY embedding <=> $1::vector LIMIT {K}"


class KeepSettings(asyncpg.Connection):
    """A pooled connection that keeps its session settings when returned, as Hindsight's pool does (asyncpg's default
    reset runs RESET ALL, which would put the HNSW settings back to pgvector's defaults)."""

    def get_reset_query(self) -> str:
        return ""


# ── partitions ───────────────────────────────────────────────────────────────

def distribution(counts: list[int]) -> dict:
    xs = sorted(counts)
    q = lambda p: xs[int(p * (len(xs) - 1))]  # noqa: E731
    return {"pairs": len(xs), "mean": round(statistics.mean(xs), 2), "median": statistics.median(xs), "p90": q(0.9),
            "p95": q(0.95), "p99": q(0.99), "max": xs[-1], "zero_share": round(xs.count(0) / len(xs), 3)}


def readable_counts(world, reg: Registry, rng: random.Random, sample: int | None = SAMPLE) -> list[int]:
    pairs = [(a, l) for a in sorted(world.agents) for l in sorted(world.locations)]
    if sample and len(pairs) > sample:
        pairs = rng.sample(pairs, sample)
    pol = Policy(world, reg)
    return [len(pol.allowed_ids(a, l)) for a, l in pairs]


def describe(name: str, world, reg: Registry, counts: list[int]) -> dict:
    row = {"world": name, "label_sets": len(reg), "agents": len(world.agents), "locations": len(world.locations),
           "environments": len(world.environments), **distribution(counts),
           "nonzero": distribution([c for c in counts if c]) if any(counts) else None,
           "histogram": dict(sorted(collections.Counter(counts).items()))}
    print(f"[{name}] {row['label_sets']} label sets: readable per (agent, location) mean {row['mean']}, median {row['median']}, "
          f"p95 {row['p95']}, max {row['max']} ({row['pairs']} pairs)", flush=True)
    return row


def copy_registry(src: Path, dst: Path) -> None:
    """memgate's registry copied with its write-ahead log and index, so the original is never opened (even a read-only
    SQLite connection writes read marks to `-shm`); consistent because nothing writes it now (the selective runs are
    done)."""
    for suffix in ("", "-wal", "-shm"):
        if Path(f"{src}{suffix}").exists():
            shutil.copy(f"{src}{suffix}", f"{dst}{suffix}")


def partitions(seed: int) -> list[dict]:
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        copy_registry(GATE / "registry.sqlite", tmp / "registry.sqlite")
        world, reg = load_world(GATE / "world.json"), Registry(tmp / "registry.sqlite")
        rows.append(describe("selective suite", world, reg, readable_counts(world, reg, random.Random(seed), sample=None)))
        for size in (1_000, 10_000, 100_000):
            rng = random.Random(seed)
            world = cedar.build_world(*cedar.SHAPES[size], rng)
            reg = Registry(tmp / f"registry-{size}.sqlite")
            for ls in cedar.label_sets(world, size, rng):
                reg.register(ls)
            rows.append(describe(f"speed, realistic mix, {size:,}", world, reg, readable_counts(world, reg, rng)))
        rng = random.Random(seed)
        world = stress.build_world(stress.BASE, rng)
        reg = Registry(tmp / "registry-wide.sqlite")
        for ls in stress.wide_label_sets(world, stress.SIZE, rng):
            reg.register(ls)
        rows.append(describe(f"speed, wide label sets, {stress.SIZE:,}", world, reg, readable_counts(world, reg, rng)))
    return rows


# ── search ───────────────────────────────────────────────────────────────────

def merge(parts: list[list], k: int = K) -> list:
    """The k nearest of the partitions' results, by distance."""
    return heapq.nsmallest(k, (r for rows in parts for r in rows), key=lambda r: r["d"])


def recall_at_k(got: list, exact: list) -> float:
    """Share of the exact top k found; a result counts when its distance is within the exact k-th distance (so a tied
    copy of an item in the exact top k is not a miss)."""
    if not exact:
        return 1.0
    kth = max(r["d"] for r in exact)
    return min(len(exact), sum(r["d"] <= kth + EPS for r in got)) / len(exact)


async def make_partitions(conn, labels: list[str]) -> dict:
    await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    made = []
    for lab in labels:
        if await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", table(lab)):
            continue
        t = time.perf_counter()
        await conn.execute(f"CREATE TABLE {table(lab)} (source text PRIMARY KEY, embedding vector(384) NOT NULL)")
        await conn.execute(f"INSERT INTO {table(lab)} SELECT id::text, embedding FROM memory_units "
                           f"WHERE bank_id = $1 AND fact_type = 'world' AND tags[1] = $2", SHARED, lab)
        await conn.execute(f"CREATE INDEX ON {table(lab)} USING hnsw (embedding vector_cosine_ops)")
        await conn.execute(f"ANALYZE {table(lab)}")
        made.append(time.perf_counter() - t)
        if len(made) % 100 == 0:
            print(f"  {len(made)} partitions made", flush=True)
    sizes = [r["n"] for r in await conn.fetch("SELECT count(*) n FROM memory_units WHERE bank_id = $1 AND fact_type = 'world' "
                                              "GROUP BY tags[1]", SHARED)]
    return {"made": len(made), "seconds_each": stats(made), "world_units_per_partition": distribution(sizes)}


def plan_nodes(node: dict) -> list[str]:
    here = node["Node Type"] + (f" ({node['Index Name']})" if "Index Name" in node else "")
    return [here] + [x for child in node.get("Plans", []) for x in plan_nodes(child)]


async def explain(conn, sql: str, *args) -> dict:
    out = json.loads(await conn.fetchval(f"EXPLAIN (ANALYZE, SUMMARY, FORMAT JSON) {sql}", *args))[0]
    nodes = plan_nodes(out["Plan"])
    return {"planning_ms": round(out["Planning Time"], 3), "execution_ms": round(out["Execution Time"], 3),
            "nodes": nodes if len(nodes) <= 6 else nodes[:6] + [f"… {len(nodes) - 6} more"]}


async def vector_level(qv: list[str], labels: list[str], seed: int) -> list[dict]:
    exact_conn = await asyncpg.connect(**pg_config("smbench-speed"))
    await exact_conn.execute("SET enable_indexscan = off; SET enable_bitmapscan = off")
    conn = await asyncpg.connect(**pg_config("smbench-speed"))
    await conn.execute(TUNE)
    pool = await asyncpg.create_pool(**pg_config("smbench-speed"), min_size=POOL, max_size=POOL, connection_class=KeepSettings,
                                     init=lambda c: c.execute(TUNE))

    async def part(lab: str, q: str):
        async with pool.acquire() as c:
            return await c.fetch(sql_part(lab), q)

    async def run(mode: str, q: str, allowed: list[str]) -> list:
        if mode == "exact":
            return await exact_conn.fetch(SQL_SHARED, SHARED, q, allowed)
        if mode == "single":
            return await conn.fetch(SQL_SHARED, SHARED, q, allowed)
        if mode == "fanout_serial":
            return merge([await conn.fetch(sql_part(lab), q) for lab in allowed])
        return merge(await asyncio.gather(*(part(lab, q) for lab in allowed)))

    rows = []
    for n in NS:
        rng = random.Random(f"{seed}-{n}")
        lat = {m: [] for m in MODES}
        recall = {m: [] for m in MODES if m != "exact"}
        matching, plans, load = [], {}, [round(os.getloadavg()[0], 1)]
        warm = rng.sample(labels, n)
        for mode in MODES:                                                       # warm-up, not recorded
            await run(mode, qv[0], warm)
        for i, q in enumerate(qv):
            allowed = rng.sample(labels, n)
            if not plans:
                plans = {"single": await explain(conn, SQL_SHARED, SHARED, q, allowed),
                         "partition": await explain(conn, sql_part(allowed[0]), q)}
            got = {}
            for mode in MODES[i % len(MODES):] + MODES[:i % len(MODES)]:         # the order rotates from query to query
                t = time.perf_counter()
                got[mode] = await run(mode, q, allowed)
                lat[mode].append(time.perf_counter() - t)
            for m in recall:
                recall[m].append(recall_at_k(got[m], got["exact"]))
            matching.append(len(got["exact"]) if len(got["exact"]) < K else
                            await conn.fetchval("SELECT count(*) FROM memory_units WHERE bank_id = $1 AND fact_type = 'world' "
                                                "AND tags && $2::varchar[]", SHARED, allowed))
        row = {"label_sets": n, "queries": len(qv), "queries_per_recall": {"single": 1, "fanout": n},
               "matching_world_units_mean": round(statistics.mean(matching), 1),
               **{f"{m}_recall_at_{K}": {"mean": round(statistics.mean(v), 4), "min": round(min(v), 4),
                                         "full_share": round(sum(x == 1.0 for x in v) / len(v), 3)} for m, v in recall.items()},
               "latency": {m: stats(v) for m, v in lat.items()}, "plans_first_query": plans,
               "load_avg_1m": load + [round(os.getloadavg()[0], 1)]}
        rows.append(row)
        print(f"[N={n}] recall@{K} single {row[f'single_recall_at_{K}']['mean']}, fan-out {row[f'fanout_parallel_recall_at_{K}']['mean']}; "
              f"median latency exact {row['latency']['exact']['median_ms']} ms, single {row['latency']['single']['median_ms']} ms, "
              f"fan-out serial {row['latency']['fanout_serial']['median_ms']} ms, parallel {row['latency']['fanout_parallel']['median_ms']} ms; "
              f"planning single {plans['single']['planning_ms']} ms, partition {plans['partition']['planning_ms']} ms; load {row['load_avg_1m']}",
              flush=True)
    await pool.close()
    await conn.close()
    await exact_conn.close()
    return rows


async def search(args) -> dict:
    conn = await asyncpg.connect(**pg_config("smbench-speed"))
    labels = [r["t"] for r in await conn.fetch("SELECT DISTINCT tags[1] t FROM memory_units WHERE bank_id = $1 ORDER BY 1", SHARED)]
    if not labels:
        raise SystemExit(f"bank {SHARED} is empty: run smbench.speed.filtered --bank {SHARED} first")
    made = await make_partitions(conn, labels)
    await conn.execute("ANALYZE memory_units")
    await conn.close()
    print(f"partitions: {made['made']} tables made", flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from smbench.longmemeval import data
    questions = [x["question"] for x in random.Random(0).sample(data.load(), args.queries)]
    qv = [vec(v) for v in embed(questions)]
    return {"shared_bank": SHARED, "label_sets": len(labels), "partitions": made, "vector": await vector_level(qv, labels, args.seed)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("part", choices=["partitions", "search"])
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--queries", type=int, default=100)
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    from importlib.metadata import version
    report = {"date": time.strftime("%Y-%m-%d"), "seed": args.seed,
              "machine": {"platform": platform.platform(), "machine": platform.machine(), "python": sys.version.split()[0],
                          "memgate": memgate.__version__, "asyncpg": version("asyncpg")}}
    if args.part == "partitions":
        report["worlds"] = partitions(args.seed)
    else:
        report.update({"k": K, "ef_search": EF_SEARCH, "max_scan_tuples": MAX_SCAN_TUPLES, "pool": POOL, **asyncio.run(search(args))})
    path = out / f"{args.part}.json"
    path.write_text(json.dumps(report, indent=1))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
