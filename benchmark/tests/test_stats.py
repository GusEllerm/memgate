"""Uncertainty and paired comparisons: Holm on unrounded p, exact sign-flip permutation over clusters, the user
bootstrap, and HaluMem's added fields leaving the authors' metrics as they were."""

import itertools
import random

import pytest

from smbench.locomo.aggregate import clustered_significance, holm_adjust, mcnemar, sig, sign_flip_p


def test_holm_runs_on_unrounded_p():
    assert holm_adjust([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert mcnemar(20, 0) == 2 / 2**20                                    # no longer rounded to 0.0
    from smbench.longmemeval.aggregate import holm
    pairs = [{"only_first_correct": a, "only_second_correct": b, "mcnemar_p": sig(mcnemar(a, b))} for a, b in [(20, 0), (10, 10), (12, 3)]]
    holm(pairs)
    assert pairs[0]["mcnemar_p_holm"] == sig(3 * 2 / 2**20) > 0             # rounding p to 4 places first gave 0.0
    assert pairs[2]["mcnemar_p_holm"] == sig(2 * mcnemar(12, 3))
    assert pairs[1]["mcnemar_p_holm"] == 1.0
    assert sig(0.69098412) == 0.690984 and sig(1.2345678e-9) == 1.23457e-09


def test_sign_flip_p_on_known_examples():
    assert sign_flip_p([1, 2, 3]) == 2 / 8                                # only all-plus and all-minus reach |6|
    assert sign_flip_p([1, 1, 1, 1]) == 2 / 16
    assert sign_flip_p([5, 1, 1]) == 2 / 8
    assert sign_flip_p([2, -1]) == 1.0                                    # every flip has |sum| >= 1
    assert sign_flip_p([3, 0]) == 1.0
    assert sign_flip_p([0.5, 0.25]) == 0.5                                # importance-weighted values
    assert sign_flip_p([0] * 4) == 1.0
    d = [3, -1, 4, 1, -5, 9, 2, 6]
    brute = sum(abs(sum(s * x for s, x in zip(signs, d))) >= abs(sum(d)) for signs in itertools.product([1, -1], repeat=len(d)))
    assert sign_flip_p(d) == brute / 2 ** len(d)


def test_locomo_pairs_get_a_conversation_sign_flip_with_holm():
    from smbench.locomo.aggregate import paired
    row = lambda c, i, ok: {"conversation_id": c, "index": i, "label": "CORRECT" if ok else "WRONG"}
    a = [row(c, i, True) for c in ("c1", "c2", "c3") for i in range(4)]
    b = [row(c, i, i < 2) for c in ("c1", "c2", "c3") for i in range(4)]       # A better by 2 in every conversation
    p = paired(a, b, resamples=200)
    assert (p["conv_signflip_p"], p["convs_first_better"], p["convs_second_better"]) == (0.25, 3, 0)
    q = paired(b, b, resamples=200)
    rep = clustered_significance([p, q])
    assert "_conv_signflip_p" not in p and p["conv_signflip_p_holm"] == 0.5 and q["conv_signflip_p_holm"] == 1.0
    assert rep["clustering"]["unit"] == "conversation"
    assert rep["significance"]["min_attainable_p"] == 0.25 and rep["significance"]["min_attainable_p_holm"] == 0.5


def _records(seed: int, users: int = 6, skill: float = 0.6) -> list[dict]:
    """A small judged run: per user, integrity (gold and planted), accuracy, update and question items."""
    rng = random.Random(seed)
    out = []
    for u in range(users):
        uid = f"user{u}"
        p = min(0.95, skill + 0.05 * u)
        for i in range(12):
            src = "interference" if i % 4 == 0 else "system"
            out.append({"key": f"{uid}/1/i{i}", "kind": "integrity", "uuid": uid, "memory_source": src, "importance": (0.75, 1.0, 0.5)[i % 3],
                        "verdict": {"score": str(rng.choice([0, 1, 2] if rng.random() < p else [0, 0, 1]))} if i != 5 else None})
        for i in range(6):
            out.append({"key": f"{uid}/1/a{i}", "kind": "accuracy", "uuid": uid,
                        "verdict": {"accuracy_score": str(rng.choice([0, 1, 2])), "is_included_in_golden_memories": rng.choice(["true", "false"])}})
        for i in range(8):
            label = "Correct" if rng.random() < p else rng.choice(["Hallucination", "Omission", "Other", "Correct Update"])
            out.append({"key": f"{uid}/2/u{i}", "kind": "update", "uuid": uid, "importance": 0.75, "verdict": {"evaluation_result": label}})
        for i in range(10):
            label = "Correct" if rng.random() < p else rng.choice(["Hallucination", "Omission"])
            out.append({"key": f"{uid}/2/q{i}", "kind": "question", "uuid": uid, "question_type": ("Basic Fact Recall", "Memory Conflict")[i % 2],
                        "verdict": {"evaluation_result": label} if i != 7 else {}})
    return out


def test_user_bootstrap_interval_contains_the_point_estimate():
    from smbench.halumem.aggregate import boot_ci95, by_user, draws, outcomes
    rates = by_user(outcomes(_records(1)), resamples=2000)["rates"]
    assert rates
    for name, r in rates.items():
        assert r["ci95"][0] <= r["value"] <= r["ci95"][1], name
        assert r["value"] == round(sum(r["num"]) / sum(r["den"]), 4)
    assert boot_ci95([5, 5, 5], [10, 10, 10], draws(3, 500)) == [0.5, 0.5]       # no spread between users, no width


def test_halumem_added_fields_leave_the_authors_metrics_unchanged():
    from smbench.halumem.aggregate import PAIRED, build, score
    systems = {"a": (["run-a"], _records(1)), "b": (["run-b"], _records(2, skill=0.4))}
    rep = build(systems, 0.25, resamples=500)
    for name, (runs, records) in systems.items():
        s = rep["systems"][name]
        assert {k: s[k] for k in ("runs", "accuracy_sample", "extraction", "update", "question_answering")} == \
            {"runs": runs, "accuracy_sample": 0.25, **score(records)}
        for rate, r in s["by_user"]["rates"].items():                           # pooled per-user sums give the headline values
            section, *rest = rate.split("/")
            head = s[section]["by_type"][rest[1]]["correct"] if rest[0] == "by_type" else s[section][rest[0]]
            assert r["value"] == head, rate
        n_cu = sum((r.get("verdict") or {}).get("evaluation_result") == "Correct Update" for r in records if r["kind"] == "update")
        assert s["label_counts"]["update"].get("Correct Update", 0) == n_cu
        assert any("Correct Update" in note for note in s["notes"]) == (n_cu > 0)
    a = score(systems["a"][1])
    assert (a["extraction"]["gold_points"], a["update"]["n"], a["question_answering"]["n"]) == (54, 48, 60)
    assert len(rep["paired"]) == len(PAIRED) and rep["clustering"]["unit"] == "user"
    assert rep["significance"]["holm_family"].startswith(f"1 system pair(s) x {len(PAIRED)} outcomes = {len(PAIRED)} tests")
    sb = rep["systems"]["b"]
    for c in rep["paired"]:
        section, rate = c["outcome"].split("/")
        assert c["first"] == a[section][rate] and c["second"] == sb[section][rate]
        assert c["user_signflip_p"] <= c["user_signflip_p_holm"] <= 1.0 and "_p" not in c
        assert c["users"] == 6 and c["diff_ci95"][0] <= c["diff"] <= c["diff_ci95"][1]
