"""The analysis plan's statistics (smbench.plan_analysis), on small constructed data: no runs are read."""

import itertools
import json
import math

import pytest

from smbench import plan_analysis as P
from smbench.locomo.aggregate import cluster_t_interval as report_cluster_t
from smbench.locomo.aggregate import mcnemar


def clusters_from(by_conv):
    return {c: (sum(v), len(v)) for c, v in by_conv.items()}


BY_CONV = {f"c{i}": [1, 0, -1, 1, 0, 1][: 3 + i % 4] + [i % 3 - 1] * (i + 2) for i in range(10)}


def test_cluster_t_matches_the_reports_interval():
    cl = clusters_from(BY_CONV)
    for level, name in ((0.95, "95"), (0.90, "90")):
        lo, hi = P.cluster_t_interval(cl, level)
        assert [round(lo, 3), round(hi, 3)] == pytest.approx([round(x, 3) for x in report_cluster_t(BY_CONV, name)], abs=1e-3)
    assert P.pooled(cl) == pytest.approx(sum(map(sum, BY_CONV.values())) / sum(map(len, BY_CONV.values())))


def test_tost_is_the_larger_one_sided_p_and_matches_the_90_interval():
    tight = {f"c{i}": (0.1 * (i % 3 - 1), 100) for i in range(10)}            # pooled 0, tiny spread
    wide = {f"c{i}": (20.0 * (-1) ** i + 3, 100) for i in range(10)}           # large spread
    assert P.cluster_t_tost_p(tight) < 0.001 and P.cluster_t_tost_p(wide) > 0.05
    for cl in (tight, wide):                                                    # TOST at 5% <=> the 90% interval inside ±3
        lo, hi = P.cluster_t_interval(cl, 0.90)
        assert (P.cluster_t_tost_p(cl) < 0.05) == (-P.MARGIN < lo and hi < P.MARGIN)
    shifted = {c: (s + 5.0, n) for c, (s, n) in tight.items()}                 # pooled +0.05: outside the margin
    assert P.cluster_t_tost_p(shifted) > 0.5


def test_sign_flip_is_exact():
    assert P.cluster_sign_flip_p({"a": (1, 5), "b": (1, 5), "c": (1, 5)}) == pytest.approx(2 / 8)
    assert P.cluster_sign_flip_p({"a": (2, 5), "b": (-2, 5)}) == 1.0


def comp(p, ci, tost, p_holm=None, tested=True):
    c = P.Comparison("x", "b", estimate=sum(ci) / 2, ci95=ci, p=p, tost_p=tost, tested=tested)
    c.p_holm, c.tost_p_holm = (p if p_holm is None else p_holm), tost
    return c


@pytest.mark.parametrize("p, p_holm, ci, tost, ok, category, borderline", [
    (0.01, None, (0.02, 0.08), 0.6, True, "difference", False),
    (0.01, None, (0.005, 0.02), 0.01, True, "difference smaller than the margin", False),
    (0.40, None, (-0.02, 0.02), 0.01, True, "equivalent within ±3", False),
    (0.40, None, (-0.05, 0.05), 0.30, True, "not resolved", False),
    (0.03, None, (-0.01, 0.06), 0.50, True, "not resolved", True),            # test and interval disagree (O7)
    (0.20, None, (0.01, 0.06), 0.50, True, "not resolved", True),
    (0.02, 0.08, (0.001, 0.02), 0.01, True, "equivalent within ±3", False),   # raw test and interval agree; Holm does not pass
    (0.01, None, (0.02, 0.08), 0.60, False, "not resolved", False),           # LoCoMo's ingest rule fails
    (0.01, None, (0.005, 0.02), 0.01, False, "not resolved", False),          # ... and the difference test passed: never "equivalent"
])
def test_categories_follow_section_5_2(p, p_holm, ci, tost, ok, category, borderline):
    assert P.categorise(comp(p, ci, tost, p_holm), ingest_ok=ok) == (category, borderline)


def test_family_keeps_m_and_counts_a_missing_comparison_as_p_1():
    cs = [comp(0.01, (0.02, 0.08), 0.6) for _ in range(4)] + [P.untested("falda", "b", "no rows")]
    for c, s in zip(cs, P.MEMBERS):
        c.system = s
    out = P.family(cs)
    assert out["m"] == 5
    assert [c["p_holm"] for c in out["comparisons"]] == pytest.approx([0.05, 0.05, 0.05, 0.05, 1.0])   # Holm over 5, not 4
    assert out["comparisons"][-1]["category"] == "not resolved" and not out["comparisons"][-1]["tested"]
    assert all(c["category"] in P.CATEGORIES for c in out["comparisons"])
    with pytest.raises(AssertionError):
        P.family(cs[:4])


def test_locomo_averages_two_ingests_per_question_and_keeps_each_sign():
    ref = {("c1", "0"): False, ("c1", "1"): True, ("c2", "0"): False, ("c2", "1"): False}
    run1 = {("c1", "0"): True, ("c1", "1"): True, ("c2", "0"): True, ("c2", "1"): False}
    run2 = {("c1", "0"): False, ("c1", "1"): True, ("c2", "0"): True, ("c2", "1"): False}
    keys = set(ref)
    cl = P.locomo_clusters([run1, run2], ref, keys)
    assert cl == {"c1": (0.5, 2), "c2": (1.0, 2)}
    assert P.locomo_threshold({"s": [run1, run2]}, keys) == pytest.approx(1 / 4)
    c = P.clustered("s", "locomo", cl)
    assert P.locomo_ingest_ok(c, [run1, run2], ref, keys, 0.25) and c.extra["sign_per_ingest"] == [1, 1]
    zero = {k: v if k[0] == "c1" else ref[k] for k, v in run2.items()} | {("c1", "0"): False}   # difference 0 in this ingest
    assert not P.locomo_ingest_ok(c, [run1, zero], ref, keys, 0.25)           # +1 against 0: not agreement
    single = P.clustered("s", "locomo", P.locomo_clusters([run1], ref, keys))
    assert P.locomo_ingest_ok(single, [run1], ref, keys, 0.2) and single.extra["single_ingest_flag"]
    assert not P.locomo_ingest_ok(single, [run1], ref, keys, 0.9)


def _locomo(convs=10, per=12):
    keys = {(f"c{i}", str(j)) for i in range(convs) for j in range(per)}
    ref = {k: int(k[1]) % 2 == 0 for k in keys}
    a = {k: int(k[1]) % 3 != 0 for k in keys}
    b = {k: int(k[1]) % 4 != 0 for k in keys}
    return keys, ref, a, b


def test_locomo_family_keeps_a_single_ingest_estimate_when_the_second_is_missing_or_partial():
    keys, ref, a, b = _locomo()
    partial = {k: v for k, v in b.items() if k[0] not in ("c8", "c9")}      # 8 of 10 conversations
    data = {"rag-rerank": [ref], "hindsight": [a, {}], "mem0": [a, partial], "openviking": [a, b], "everos": [a, b], "falda": [{}, {}]}
    t_l = P.locomo_threshold({s: data[s] for s in P.MEMBERS}, keys)           # only complete pairs count
    assert t_l == pytest.approx(abs(sum(a[k] for k in keys) - sum(b[k] for k in keys)) / len(keys))
    out = {c["system"]: c for c in P.locomo_family(data, t_l, keys)["comparisons"]}
    assert out["hindsight"]["ingests"] == 1 and out["hindsight"]["single_ingest_flag"] and out["hindsight"]["clusters"] == 10
    assert out["mem0"]["ingests"] == 1 and out["mem0"]["ingests_dropped"] == 1 and out["mem0"]["clusters"] == 10
    assert out["openviking"]["ingests"] == 2 and "run_level_shift" in out["openviking"]
    assert not out["falda"]["tested"] and out["falda"]["p_holm"] == 1.0


def test_an_incomplete_system_is_untested_not_compared_on_part_of_the_items():
    types = {f"q{i}": "ab"[i % 2] for i in range(40)}
    ref = {q: i % 3 == 0 for i, q in enumerate(types)}
    full = {q: i % 2 == 0 for i, q in enumerate(types)}
    labels = {"rag-rerank": ref, "hindsight": full, "mem0": dict(list(full.items())[:30]), "openviking": full, "everos": full, "falda": full}
    out = {c["system"]: c for c in P.longmemeval_family(labels, types, set(types))["comparisons"]}
    assert not out["mem0"]["tested"] and "30 of 40" in out["mem0"]["why"] and out["hindsight"]["tested"]
    hm = {s: {f"u{u}/1/q{q}": (u + q) % 2 == 0 for u in range(20) for q in range(5)} for s in P.MEMBERS + ["rag-rerank"]}
    hm["everos"].pop("u3/1/q0")
    out = {c["system"]: c for c in P.halumem_family(hm)["comparisons"]}
    assert not out["everos"]["tested"] and out["mem0"]["tested"]


def test_the_reference_falls_back_to_rag_and_a_missing_reference_does_not_crash():
    keys, ref, a, b = _locomo()
    data = {"rag-rerank": [{k: v for k, v in ref.items() if k[0] != "c0"}], "rag": [ref], **{s: [a, b] for s in P.MEMBERS}}
    fam = P.locomo_family(data, 0.0, keys)
    assert fam["reference"] == "rag" and all(c["reference"] == "rag" for c in fam["comparisons"])
    none = P.halumem_family({s: {"u0/1/q0": True} for s in P.MEMBERS})
    assert none["reference"] == "none" and not any(c["tested"] for c in none["comparisons"])


def test_one_cluster_or_no_shared_items_is_untested():
    assert not P.clustered("s", "b", {"c0": (1.0, 5)}).tested
    assert not P.clustered("s", "b", {}).tested
    assert not P.longmemeval("s", {"q1": True}, {"q2": True}, {"q1": "a", "q2": "a"}).tested


def test_longmemeval_is_type_balanced_with_a_stratified_bootstrap():
    types = {f"q{i}": "a" if i < 4 else "b" for i in range(6)}                # 4 of type a, 2 of type b
    sys_ = {f"q{i}": i in (0, 1, 4) for i in range(6)}
    ref = {f"q{i}": i in (0, 5) for i in range(6)}
    c = P.longmemeval("s", sys_, ref, types)
    # type a: diffs 0, +1, 0, 0 -> 0.25; type b: +1, -1 -> 0; balanced 0.125 (the plain mean would be 1/6)
    assert c.estimate == pytest.approx(0.125) and c.favour == (2, 1) and c.extra["mcnemar_p"] == pytest.approx(1.0)
    assert c.ci95[0] <= c.estimate <= c.ci95[1]
    assert P.longmemeval("s", sys_, ref, types).ci95 == c.ci95                 # seed 0: reproducible


def test_the_type_weighted_sign_flip_is_mcnemar_at_equal_types_and_exact_otherwise():
    for b, c in ((7, 2), (5, 5), (0, 6), (12, 3)):
        diffs = {f"p{i}": 1 for i in range(b)} | {f"m{i}": -1 for i in range(c)} | {f"z{i}": 0 for i in range(4)}
        types = {q: ("x" if i % 2 else "y") for i, q in enumerate(sorted(diffs))}
        counts = {t: sum(v == t for v in types.values()) for t in "xy"}
        if counts["x"] == counts["y"]:
            assert P.type_weighted_sign_flip_p(diffs, types) == pytest.approx(mcnemar(b, c))
    diffs = {"a1": 1, "a2": 1, "a3": -1, "b1": 1}                              # type a has 3, type b has 1: weights 1 and 3
    types = {"a1": "a", "a2": "a", "a3": "a", "b1": "b"}
    obs = abs(1 + 1 - 1 + 3)
    brute = sum(abs(s1 + s2 - s3 + 3 * s4) >= obs for s1, s2, s3, s4 in itertools.product((1, -1), repeat=4)) / 16
    assert P.type_weighted_sign_flip_p(diffs, types) == pytest.approx(brute)


def test_newcombe_interval_contains_the_difference_and_shrinks_with_n():
    lo, hi = P.newcombe_paired(40, 15, 5, 40)
    assert lo < 0.10 < hi and -1 <= lo and hi <= 1
    lo2, hi2 = P.newcombe_paired(400, 150, 50, 400)
    assert hi2 - lo2 < hi - lo


def test_run_level_shift_is_flagged_only_when_the_interval_excludes_0():
    keys, ref, a, b = _locomo()
    assert not P.run_level_shift([a, a], keys)["shift_flagged"]
    worse = {k: False for k in keys}
    assert P.run_level_shift([a, worse], keys)["shift_flagged"]


def test_halumem_clusters_are_users():
    s = {"u1/1/q0": True, "u1/2/q0": True, "u2/1/q0": False, "u3/1/q0": True}
    r = {"u1/1/q0": False, "u1/2/q0": True, "u2/1/q0": True}
    assert P.halumem_clusters(s, r) == {"u1": (1.0, 2), "u2": (-1.0, 1)}


def test_second_judge_recomputes_each_family_and_flags_category_changes_only(tmp_path):
    rows = []
    for system in P.MEMBERS + [P.REFERENCE]:
        for u in range(20):
            for q in range(10):
                good = system != P.REFERENCE and q < 6
                rows.append({"system": system, "run": "r", "item": f"u{u}/1/q{q}", "stratum": "t",
                             "primary": "Correct" if (good or q < 3) else "Omission",
                             "second": "Correct" if q < 3 or (system == "mem0" and good) else "Omission"})
    (tmp_path / "halumem.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = P.second_judge(str(tmp_path), t_l=0.0)["halumem"]
    prim = {c["system"]: c for c in out["primary"]["comparisons"]}
    sec = {c["system"]: c for c in out["second"]["comparisons"]}
    assert prim["hindsight"]["category"] == "difference" and sec["hindsight"]["estimate_points"] == 0
    assert sec["mem0"]["category"] == "difference"
    assert out["judge_sensitive"] == ["everos", "falda", "hindsight", "openviking"]
    assert all(math.isclose(c["estimate_points"], 30.0) for c in prim.values())


def test_judge_sensitivity_ignores_the_borderline_flag():
    a = {"comparisons": [{"system": s, "category": "not resolved", "borderline": s == "mem0"} for s in P.MEMBERS]}
    b = {"comparisons": [{"system": s, "category": "not resolved", "borderline": False} for s in P.MEMBERS]}
    cats = {j: {c["system"]: c["category"] for c in r["comparisons"]} for j, r in (("primary", a), ("second", b))}
    assert sorted(s for s in P.MEMBERS if cats["primary"][s] != cats["second"][s]) == []


def test_beam_family_pools_question_scores_by_conversation_and_requires_finished_judging():
    convs = [str(c) for c in range(1, 21)]
    keys = [f"{c}/ability{a}/{i}" for c in convs for a in range(10) for i in range(2)]
    ref = {k: (k.split("/")[0], 0.5, True) for k in keys}
    up = {k: (k.split("/")[0], 0.6 + 0.01 * (int(k.split("/")[0]) % 3), True) for k in keys}
    scores = {"rag-rerank": ref, **{s: dict(up) for s in P.MEMBERS}}
    scores["falda"] = {k: (v[0], v[1], k != keys[0]) for k, v in up.items()}     # one rubric item left unjudged
    fam = P.beam_family(scores)
    out = {c["system"]: c for c in fam["comparisons"]}
    assert fam["items"] == 360 and fam["conversations"] == 18                  # conversations 1 and 2 left out (D133)
    assert out["hindsight"]["clusters"] == 18 and out["hindsight"]["estimate_points"] == pytest.approx(11.0, abs=0.01)   # conversations 3-20: mean(c mod 3) = 1
    assert out["falda"]["tested"]                                              # its unjudged item is in conversation 1
    scores["falda"] = {k: (v[0], v[1], k != keys[-1]) for k, v in up.items()}
    out = {c["system"]: c for c in P.beam_family(scores)["comparisons"]}
    assert not out["falda"]["tested"] and "359 of 360" in out["falda"]["why"]
    unseen = P.beam_family(scores, convs=set(convs) - P.BEAM_SEEN)
    assert unseen["conversations"] == 16 and unseen["items"] == 320
