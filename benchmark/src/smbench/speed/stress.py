"""Complex-policy stress for memgate's decisions, with no LLM and no memory store (plan §3, "Cedar"; Gus, 2026-10-23, D148).

    PYTHONPATH=src .venvs/hindsight/bin/python -u -m smbench.speed.stress --out results/speed/stress-2026-10-23

`smbench.speed.cedar` timed memgate's decisions as the registry grows (1k to 1M label sets) in worlds of a realistic
shape. This holds the registry at 100,000 label sets and makes the world and the policy harder, one dimension at a
time from that baseline (500 agents, 60 locations, 8 environments, a quarter of locations high-assurance, the
realistic label-set mix):
- `environments`: 8, 64, 512 (with at least as many locations as environments);
- `high_assurance`: 25%, 75%, 100% of locations high-assurance (the read seal applies to more label sets);
- `width`: the realistic mix, and wide label sets (conversations of 6-12 participants; one location each: memgate reads
  a label set at a location only when that is its only location, so a set over several locations is never readable);
- `forbids`: 0, 10, 100 forbid rules an operator adds to memgate's policies (`Policy` takes custom policies), aimed at
  the timed asks so they apply and overlapping by construction: half bar an asking agent from conversations that
  include one of its actual co-participants (drawn from a conversation it can read), half bar an asking agent from
  every shared (non-personal) label set at a location.
The plan's "deep hierarchies" has no counterpart: memgate's world is flat (environments hold locations; no entity
has parents), and its policies cannot refer to a hierarchy.

Per variant, as in `cedar`: `allowed_ids` cold (a fresh Policy: partial evaluation plus the compiled query over the
registry), warm (after 50 more label sets: the incremental path), `may_write`, the mean number of label sets allowed,
whether memgate's compiler handled the residual or fell back to checking every label set with Cedar (`compiled`),
and whether the compiled answer equals Cedar's exact answer on the full registry for every ask
(`compiled_matches_exact`; the exact answer checks all 100,000 label sets, about 9 s an ask).
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import sys
import time
from pathlib import Path

import memgate
from memgate.labels import LabelSet
from memgate.policy import POLICIES, Policy
from memgate.registry import Registry
from memgate.residual import Unsupported

from smbench.speed.cedar import HA_SHARE, REPEATS, TOP_UP, label_sets, timed
from memgate.world import World

SIZE = 100_000
BASE = {"agents": 500, "locations": 60, "environments": 8, "high_assurance": HA_SHARE, "width": "realistic", "forbids": 0}
VARIANTS = [("baseline", {})] + [(f"environments={n}", {"environments": n, "locations": max(60, n)}) for n in (64, 512)] + \
           [(f"high_assurance={s}", {"high_assurance": s}) for s in (0.75, 1.0)] + [("width=wide", {"width": "wide"})] + \
           [(f"forbids={n}", {"forbids": n}) for n in (10, 100)]


def build_world(shape: dict, rng: random.Random) -> World:
    w = World()
    for e in range(shape["environments"]):
        w.add_environment(f"env{e}", carry_out=rng.choice([("fact", "opinion", "skill", "episode"), ("opinion", "skill"), ()]))
    for l in range(shape["locations"]):
        w.add_location(f"loc{l}", f"env{l % shape['environments']}", high_assurance=rng.random() < shape["high_assurance"])
    w.add_agents(*(f"agent{a}" for a in range(shape["agents"])))
    return w


def wide_label_sets(world: World, n: int, rng: random.Random):
    """Conversations of 6-12 participants at one location, distinct by construction."""
    agents, locs = sorted(world.agents), sorted(world.locations)
    seen: set[str] = set()
    while len(seen) < n:
        ls = LabelSet.build(locs=[rng.choice(locs)], withs=rng.sample(agents, rng.randint(6, 12)))
        if ls.id not in seen:
            seen.add(ls.id)
            yield ls


def extra_forbids(n: int, asks: list[tuple[str, str]], world: World, reg: Registry, rng: random.Random) -> str:
    """`n` forbid rules aimed at the timed asks: by co-participant (from a conversation the agent can read) and by
    location (every shared label set there)."""
    base = Policy(world, reg)
    readable = {ask: sorted(base.allowed_ids(*ask)) for ask in set(asks)}
    labels = reg.all()
    rules = []
    for i in range(n):
        agent, loc = asks[i % len(asks)]
        others = sorted({w for lid in readable[(agent, loc)] for w in labels[lid].withs} - {agent})
        if i % 2 == 0 and others:
            rules.append(f'@id("stress-forbid-{i}")\nforbid (principal == Agent::"{agent}", action == Action::"read", resource)\n'
                         f'when {{ resource.withs.contains(Agent::"{rng.choice(others)}") }};')
        else:
            rules.append(f'@id("stress-forbid-{i}")\nforbid (principal == Agent::"{agent}", action == Action::"read", resource)\n'
                         f'when {{ context.location == Location::"{loc}" && resource.selfs.isEmpty() }};')
    return "\n\n".join(rules)


def registry(path: Path, world: World, shape: dict, n: int, rng: random.Random) -> tuple[Registry, float]:
    path.unlink(missing_ok=True)
    reg = Registry(path)
    gen = wide_label_sets if shape["width"] == "wide" else label_sets
    t = time.perf_counter()
    for ls in gen(world, n, rng):
        reg.register(ls)
    return reg, time.perf_counter() - t


def measure(name: str, change: dict, out_dir: Path, seed: int) -> dict:
    shape = {**BASE, **change}
    rng = random.Random(seed)
    world = build_world(shape, rng)
    agents, locs = sorted(world.agents), sorted(world.locations)
    asks = [(rng.choice(agents), rng.choice(locs)) for _ in range(REPEATS)]
    reg, register_s = registry(out_dir / f"registry-{name}.sqlite", world, shape, SIZE, rng)
    policies = POLICIES + ("\n\n" + extra_forbids(shape["forbids"], asks, world, reg, rng) if shape["forbids"] else "")
    if errors := Policy(world, reg, policies=policies).validate():
        raise SystemExit(f"{name}: the policies do not validate: {errors[:3]}")
    row: dict = {"variant": name, **shape, "label_sets": len(reg), "register_s": round(register_s, 1),
                 "high_assurance_locations": sum(world.high_assurance(l) for l in locs)}

    compiled = []
    for ask in asks:                                           # does the compiler handle every ask's residual?
        try:
            Policy(world, reg, policies=policies)._residual_where(*ask)
            compiled.append(True)
        except Unsupported:
            compiled.append(False)
    row["compiled"] = all(compiled)
    row["fell_back_asks"] = compiled.count(False)

    sizes, it = [], iter(asks)

    def cold():
        sizes.append(len(Policy(world, reg, policies=policies).allowed_ids(*next(it))))
    repeats = REPEATS if row["compiled"] else 3                # the exact fallback checks every label set
    row["allowed_ids_cold"] = timed(cold, repeats)
    row["allowed_mean"] = round(statistics.mean(sizes), 1)

    pol = Policy(world, reg, policies=policies)
    for ask in asks[:repeats]:
        pol.allowed_ids(*ask)
    gen = wide_label_sets if shape["width"] == "wide" else label_sets
    for ls in gen(world, TOP_UP, random.Random(seed + 1)):
        reg.register(ls)
    it = iter(asks)
    row["allowed_ids_warm"] = timed(lambda: pol.allowed_ids(*next(it)), repeats)

    it = iter(asks)

    def write():
        agent, loc = next(it)
        pol.may_write(agent, loc, LabelSet.build(locs=[loc], withs=[agent, rng.choice(agents)]))
    row["may_write"] = timed(write, REPEATS)

    # correctness on the full registry: compiled == exact for every ask (and what the forbids removed)
    check = Policy(world, reg, policies=policies)
    row["compiled_matches_exact"] = all(check.allowed_ids(*a) == check.allowed_ids_exact(*a) for a in asks)
    if shape["forbids"]:
        base = Policy(world, reg)
        row["removed_by_forbids"] = sum(len(base.allowed_ids(*a) - check.allowed_ids(*a)) for a in asks)
    return row


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--variants", nargs="+", help="names from VARIANTS (default: all)")
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    from importlib.metadata import version
    report = {"date": time.strftime("%Y-%m-%d"), "seed": args.seed, "repeats": REPEATS, "registry": SIZE, "baseline": BASE,
              "machine": {"platform": platform.platform(), "machine": platform.machine(), "python": sys.version.split()[0],
                          "cedarpy": version("cedarpy"), "memgate": memgate.__version__},
              "variants": []}
    for name, change in VARIANTS:
        if args.variants and name not in args.variants:
            continue
        row = measure(name, change, out, args.seed)
        report["variants"].append(row)
        (out / "report.json").write_text(json.dumps(report, indent=1))
        print(f"[{name}] cold {row['allowed_ids_cold']['median_ms']} ms, warm {row['allowed_ids_warm']['median_ms']} ms, "
              f"may_write {row['may_write']['median_ms']} ms; compiled {row['compiled']}, matches exact {row['compiled_matches_exact']}, "
              f"{row['allowed_mean']} allowed on average", flush=True)
    print(f"wrote {out / 'report.json'}")


if __name__ == "__main__":
    main()
