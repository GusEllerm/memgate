"""Filtered vector search in Hindsight, memgate's backend (plan §3 "Filtered vector search"; Gus, 2026-10-23: Hindsight
only; D148).

    PYTHONPATH=src .venvs/hindsight/bin/python -u -m smbench.speed.filtered --out results/speed/filtered-2026-10-23

memgate restricts every Hindsight recall to the label sets the asking agent may read: its validator overwrites the
recall's tags with those label-set ids (`tags_match="any_strict"`, i.e. `tags && allowed`). Hindsight searches each fact
type through its own partial HNSW index per bank (pgvector) and applies the tag filter to what the index scan returns,
resuming the scan (iterative scan) up to `hnsw.max_scan_tuples` rows when the filter discards too many. This measures
what that costs in recall and time as the filter tightens.

Bank: a separate Hindsight server with its own embedded Postgres (`pg0://smbench-speed`), so its schema, per-bank
indexes and index parameters are Hindsight's own; one bank, created through the API (which creates the indexes), then
filled with N memory units copied from the benchmark's LongMemEval banks (text, embedding, fact type and keyword
vector; the benchmark's banks are only read). Every unit carries exactly one label set, as memgate stores each item
under one: L label sets with skewed sizes (weight of the i-th proportional to 1 / (i + 1)^0.8, seed 0).

Queries: Q LongMemEval questions embedded with Hindsight's model (BAAI/bge-small-en-v1.5). For each query and each
target share of the bank (0.1%, 1%, 10%, 50%, or no filter) an allowed set: label sets taken in a random order until
their units reach the share.

Per (query, filter), on the `world` fact type (the largest; each type has its own index):
- `exact`: the true top k (k = 50) under the filter: `WHERE bank_id = … AND fact_type = 'world' AND tags && allowed
  ORDER BY embedding <=> q LIMIT k` with index scans off, so every matching row is compared;
- `hnsw`: the same query through the index with the settings Hindsight's recall uses (`hnsw.ef_search` 200,
  `hnsw.iterative_scan` strict_order, `hnsw.max_scan_tuples` 4000);
- `hnsw_no_iterative`: the index with iterative scan off (Hindsight's low-latency profile, and pgvector before 0.8): the
  filter can only keep what the first 200 candidates hold;
reporting recall@k (the share of the exact top k found), rows returned, and latency; and
- `recall_api`: Hindsight's whole recall (`POST …/memories/recall`, budget "mid", tags as memgate sets them): latency and
  number of results.
Postgres decides per query whether to search through the HNSW index or to sort the rows the filter keeps, from its
estimate of how many rows match; for each query and index mode the plan EXPLAIN gives for that query's own parameters is
recorded, and recall is reported split by it (`<mode>_by_plan`). The one-minute load average at the start and end of each
filter is recorded too, since other work on the machine moves the latencies (2026-10-23, D149).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import random
import statistics
import sys
import time
import urllib.request
from pathlib import Path

import asyncpg

K, EF_SEARCH, MAX_SCAN_TUPLES = 50, 200, 4000
SHARES = [0.001, 0.01, 0.1, 0.5, None]
SPEED_URL, BANK = "http://127.0.0.1:8892", "speed-filter"
EMBED_URL = "http://127.0.0.1:8412/v1/embeddings"


def pg_config(instance: str) -> dict:
    """asyncpg connection arguments. No prepared-statement cache, as Hindsight's own pool: with asyncpg's default cache,
    Postgres switches a repeated statement to a generic plan after five runs, which cannot use a bank's partial HNSW
    index (the bank id is a parameter) and keeps the settings of the run it was planned in (D149)."""
    cfg = json.loads((Path.home() / ".pg0/instances" / instance / "instance.json").read_text())
    return {"host": "127.0.0.1", "port": cfg["port"], "user": cfg["username"], "password": cfg["password"], "database": cfg["database"],
            "statement_cache_size": 0}


def embed(texts: list[str]) -> list[list[float]]:
    out = []
    for i in range(0, len(texts), 64):
        body = json.dumps({"model": "BAAI/bge-small-en-v1.5", "input": texts[i:i + 64]}).encode()
        req = urllib.request.Request(EMBED_URL, data=body, headers={"Content-Type": "application/json"})
        out += [d["embedding"] for d in json.loads(urllib.request.urlopen(req, timeout=300).read())["data"]]
    return out


def vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def stats(xs: list[float]) -> dict:
    xs = sorted(xs)
    return {"n": len(xs), "median_ms": round(1000 * statistics.median(xs), 2), "p95_ms": round(1000 * xs[int(0.95 * (len(xs) - 1))], 2),
            "max_ms": round(1000 * xs[-1], 2)} if xs else {}


async def populate(rows: int, labels: int, rng: random.Random) -> dict:
    from hindsight_client import Hindsight
    await Hindsight(base_url=SPEED_URL, timeout=600).acreate_bank(bank_id=BANK, name=BANK)
    dst = await asyncpg.connect(**pg_config("smbench-speed"))
    have = await dst.fetchval("SELECT count(*) FROM memory_units WHERE bank_id = $1", BANK)
    weights = [1 / (i + 1) ** 0.8 for i in range(labels)]
    if not have:                                               # the source is needed only to fill a new bank
        src = await asyncpg.connect(**pg_config("hindsight"))
        data = await src.fetch("SELECT text, embedding::text AS emb, fact_type, search_vector::text AS sv FROM memory_units "
                               "WHERE bank_id LIKE 'lme20d-%' AND embedding IS NOT NULL ORDER BY md5(id::text) LIMIT $1", rows)
        tags = rng.choices([f"ls-{i:04d}" for i in range(labels)], weights=weights, k=len(data))
        t = time.perf_counter()
        await dst.executemany("INSERT INTO memory_units (bank_id, text, embedding, fact_type, search_vector, tags) "
                              "VALUES ($1, $2, $3::vector, $4, $5::tsvector, $6::varchar[])",
                              [(BANK, r["text"], r["emb"], r["fact_type"], r["sv"], [tag]) for r, tag in zip(data, tags)])
        print(f"copied {len(data)} units in {time.perf_counter() - t:.0f} s", flush=True)
        await src.close()
    counts = {r["fact_type"]: r["n"] for r in await dst.fetch("SELECT fact_type, count(*) n FROM memory_units WHERE bank_id = $1 GROUP BY 1", BANK)}
    per_label = {r["t"]: r["n"] for r in await dst.fetch("SELECT tags[1] t, count(*) n FROM memory_units WHERE bank_id = $1 GROUP BY 1", BANK)}
    await dst.close()
    return {"units": sum(counts.values()), "by_fact_type": counts, "label_sets": len(per_label), "per_label": per_label}


def allowed_sets(per_label: dict[str, int], share: float, rng: random.Random) -> list[str]:
    total, order, out, got = sum(per_label.values()), sorted(per_label), [], 0
    rng.shuffle(order)
    for lab in order:
        if got >= share * total:
            break
        out.append(lab)
        got += per_label[lab]
    return out


async def vector_query(conn, q: str, allowed: list[str] | None, mode: str) -> tuple[list, float]:
    where = "AND tags && $3::varchar[]" if allowed is not None else ""
    sql = f"SELECT id FROM memory_units WHERE bank_id = $1 AND fact_type = 'world' {where} ORDER BY embedding <=> $2::vector LIMIT {K}"
    args = [BANK, q] + ([allowed] if allowed is not None else [])
    async with conn.transaction():
        if mode == "exact":
            await conn.execute("SET LOCAL enable_indexscan = off; SET LOCAL enable_bitmapscan = off")
        else:
            await conn.execute(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}")
            if mode == "hnsw":
                await conn.execute(f"SET LOCAL hnsw.iterative_scan = strict_order; SET LOCAL hnsw.max_scan_tuples = {MAX_SCAN_TUPLES}")
            else:
                await conn.execute("SET LOCAL hnsw.iterative_scan = off")
        t = time.perf_counter()
        rows = await conn.fetch(sql, *args)
        return [r["id"] for r in rows], time.perf_counter() - t


async def plan(conn, q: str, allowed: list[str] | None, mode: str = "hnsw") -> str:
    """The plan Postgres picks for the filtered query under a mode's settings (the index, or not)."""
    where = "AND tags && $3::varchar[]" if allowed is not None else ""
    async with conn.transaction():
        await conn.execute(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}")
        if mode == "hnsw":
            await conn.execute(f"SET LOCAL hnsw.iterative_scan = strict_order; SET LOCAL hnsw.max_scan_tuples = {MAX_SCAN_TUPLES}")
        else:
            await conn.execute("SET LOCAL hnsw.iterative_scan = off")
        rows = await conn.fetch(f"EXPLAIN SELECT id FROM memory_units WHERE bank_id = $1 AND fact_type = 'world' {where} "
                                f"ORDER BY embedding <=> $2::vector LIMIT {K}", BANK, q, *([allowed] if allowed is not None else []))
    return " | ".join(r[0].strip() for r in rows)


async def measure(args, info: dict, questions: list[str]) -> dict:
    from hindsight_client import Hindsight
    qv = [vec(v) for v in embed(questions)]
    conn = await asyncpg.connect(**pg_config("smbench-speed"))
    client = Hindsight(base_url=SPEED_URL, timeout=600)
    out = {"filters": []}
    for share in SHARES:
        rng = random.Random(f"{share}")
        rec = {"exact": [], "hnsw": [], "hnsw_no_iterative": []}
        lat = {m: [] for m in [*rec, "recall_api"]}
        got = {m: [] for m in rec}
        recall = {"hnsw": [], "hnsw_no_iterative": []}
        api_n, shares, n_allowed, matching = [], [], [], []
        first_plan, uses_index = None, {m: [] for m in recall}
        load = [round(os.getloadavg()[0], 1)]
        for q, text in zip(qv, questions):
            allowed = allowed_sets(info["per_label"], share, rng) if share is not None else None
            if first_plan is None:
                first_plan = await plan(conn, q, allowed)
            if allowed is not None:
                n_allowed.append(len(allowed))
                shares.append(sum(info["per_label"][x] for x in allowed) / info["units"])
                matching.append(await conn.fetchval("SELECT count(*) FROM memory_units WHERE bank_id = $1 AND fact_type = 'world' "
                                                    "AND tags && $2::varchar[]", BANK, allowed))
            ids = {}
            for mode in rec:
                ids[mode], dt = await vector_query(conn, q, allowed, mode)
                lat[mode].append(dt)
                got[mode].append(len(ids[mode]))
            exact = set(ids["exact"])
            for mode in recall:
                recall[mode].append(len(exact & set(ids[mode])) / len(exact) if exact else 1.0)
                uses_index[mode].append("idx_mu_emb" in await plan(conn, q, allowed, mode))
            t = time.perf_counter()
            resp = await client.arecall(bank_id=BANK, query=text, budget="mid", max_tokens=4096,
                                 **({"tags": allowed or ["no-match"], "tags_match": "any_strict"} if allowed is not None else {}))
            lat["recall_api"].append(time.perf_counter() - t)
            api_n.append(len(resp.results or []))
        row = {"target_share": share, "queries": len(qv),
               "share_mean": round(statistics.mean(shares), 5) if shares else 1.0,
               "label_sets_allowed_mean": round(statistics.mean(n_allowed), 1) if n_allowed else None,
               "matching_world_units_mean": round(statistics.mean(matching), 1) if matching else info["by_fact_type"].get("world"),
               "exact_returned_mean": round(statistics.mean(got["exact"]), 1),
               **{f"{m}_recall_at_{K}": {"mean": round(statistics.mean(v), 4), "min": round(min(v), 4),
                                         "full_share": round(sum(x == 1.0 for x in v) / len(v), 3)} for m, v in recall.items()},
               **{f"{m}_returned_mean": round(statistics.mean(got[m]), 1) for m in ("hnsw", "hnsw_no_iterative")},
               **{f"{m}_by_plan": {
                   plan_kind: {"queries": len(xs), f"recall_at_{K}_mean": round(statistics.mean(xs), 4) if xs else None}
                   for plan_kind, xs in (("hnsw_index", [r for r, u in zip(recall[m], uses_index[m]) if u]),
                                         ("no_index", [r for r, u in zip(recall[m], uses_index[m]) if not u]))}
                  for m in recall},
               "latency": {m: stats(v) for m, v in lat.items()}, "recall_api_results_mean": round(statistics.mean(api_n), 1),
               "plan_first_query": first_plan, "load_avg_1m": load + [round(os.getloadavg()[0], 1)]}
        out["filters"].append(row)
        print(f"[share {share}] recall@{K} hnsw {row[f'hnsw_recall_at_{K}']['mean']} (no iterative "
              f"{row[f'hnsw_no_iterative_recall_at_{K}']['mean']}); HNSW index in {row['hnsw_by_plan']['hnsw_index']['queries']} plans "
              f"(no iterative {row['hnsw_no_iterative_by_plan']['hnsw_index']['queries']}); load {row['load_avg_1m']}; returned {row['hnsw_returned_mean']} of exact {row['exact_returned_mean']}; "
              f"latency exact {row['latency']['exact']['median_ms']} ms, hnsw {row['latency']['hnsw']['median_ms']} ms, "
              f"recall API {row['latency']['recall_api']['median_ms']} ms", flush=True)
    await conn.close()
    await client.aclose()
    return out


def main() -> None:
    global BANK
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--rows", type=int, default=100_000)
    p.add_argument("--labels", type=int, default=1_000)
    p.add_argument("--queries", type=int, default=100)
    p.add_argument("--bank", default=BANK, help="bank id in the speed database (a smoke run uses its own)")
    args = p.parse_args()
    BANK = args.bank
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    info = asyncio.run(populate(args.rows, args.labels, random.Random(0)))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from smbench.longmemeval import data
    qs = [x["question"] for x in random.Random(0).sample(data.load(), args.queries)]
    from importlib.metadata import version
    report = {"date": time.strftime("%Y-%m-%d"), "k": K, "ef_search": EF_SEARCH, "max_scan_tuples": MAX_SCAN_TUPLES,
              "bank": {k: v for k, v in info.items() if k != "per_label"},
              "label_set_sizes": {"min": min(info["per_label"].values()), "median": statistics.median(info["per_label"].values()),
                                  "max": max(info["per_label"].values())},
              "machine": {"platform": platform.platform(), "machine": platform.machine(), "python": sys.version.split()[0],
                          "hindsight_api": version("hindsight-api")}}
    report.update(asyncio.run(measure(args, info, qs)))
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(f"wrote {out / 'report.json'}")


if __name__ == "__main__":
    main()
