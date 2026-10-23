"""The Cedar speed suite runs end to end at its smallest size, and the compiled filter agrees with Cedar."""

import random

import pytest

pytest.importorskip("memgate")

from smbench.speed.cedar import SHAPES, build_world, label_sets, measure  # noqa: E402


def test_label_sets_are_distinct_and_realistic():
    world = build_world(*SHAPES[1000], random.Random(1))
    sets = list(label_sets(world, 500, random.Random(1)))
    assert len({ls.id for ls in sets}) == 500
    assert sum(bool(ls.withs) for ls in sets) > 300          # mostly conversations
    assert all(ls.withs or ls.selfs for ls in sets)


def test_measure_at_the_smallest_size(tmp_path):
    row = measure(1000, tmp_path, random.Random(1))
    assert row["label_sets"] == 1000 and row["compiled_matches_exact"] is True
    assert row["allowed_ids_warm"]["median_ms"] < row["allowed_ids_cold"]["median_ms"] < row["allowed_ids_exact"]["median_ms"]
    assert (tmp_path / "registry-1000.sqlite").exists()


def test_stress_variants_compile_match_exact_and_forbids_apply(tmp_path, monkeypatch):
    """The complex-policy stress (D148): operator-added forbids and wide label sets still compile, the compiled answer
    equals Cedar's exact one, and the forbids aimed at the asks remove label sets they could read."""
    from smbench.speed import stress
    monkeypatch.setattr(stress, "SIZE", 3000)
    rows = {name: stress.measure(name, change, tmp_path, 1) for name, change in stress.VARIANTS
            if name in ("baseline", "width=wide", "forbids=10")}
    assert all(r["compiled"] and r["compiled_matches_exact"] for r in rows.values())
    assert rows["forbids=10"]["removed_by_forbids"] > 0


def test_fanout_merge_recall_and_readable_counts(tmp_path):
    """The fan-out stand-in (D149): merging partitions' results keeps the k nearest overall, recall counts a tied copy of
    an exact result as found, and the partition count is memgate's own allowed_ids for each (agent, location)."""
    pytest.importorskip("asyncpg")
    from memgate.policy import Policy
    from memgate.registry import Registry
    from smbench.speed.fanout import distribution, merge, readable_counts, recall_at_k
    parts = [[{"id": "a", "d": 0.5}, {"id": "b", "d": 0.9}], [{"id": "c", "d": 0.1}], []]
    assert [r["id"] for r in merge(parts, k=2)] == ["c", "a"]
    exact = [{"id": "c", "d": 0.1}, {"id": "a", "d": 0.5}]
    assert recall_at_k([{"id": "c", "d": 0.1}, {"id": "a-copy", "d": 0.5}], exact) == 1.0
    assert recall_at_k([{"id": "c", "d": 0.1}, {"id": "b", "d": 0.9}], exact) == 0.5
    assert recall_at_k([], []) == 1.0
    rng = random.Random(1)
    world = build_world(*SHAPES[1000], rng)
    reg = Registry(tmp_path / "r.sqlite")
    for ls in label_sets(world, 300, rng):
        reg.register(ls)
    counts = readable_counts(world, reg, random.Random(2), sample=None)
    assert len(counts) == len(world.agents) * len(world.locations)
    agent, loc = sorted(world.agents)[0], sorted(world.locations)[0]
    assert counts[0] == len(Policy(world, reg).allowed_ids(agent, loc))
    assert distribution([0, 1, 2, 3])["zero_share"] == 0.25
