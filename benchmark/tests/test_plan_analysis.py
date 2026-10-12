"""The analysis plan's statistics (smbench.plan_analysis), on small constructed data: no runs are read."""

import json
import math

import pytest

from smbench import plan_analysis as P
from smbench.locomo.aggregate import cluster_t_interval as report_cluster_t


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


def comp(p, ci, tost, tested=True):
    c = P.Comparison("x", "b", estimate=sum(ci) / 2, ci95=ci, p=p, tost_p=tost, tested=tested)
    c.p_holm, c.tost_p_holm = p, tost
    return c


@pytest.mark.parametrize("p, ci, tost, ok, category", [
    (0.01, (0.02, 0.08), 0.6, True, "difference"),
    (0.01, (0.005, 0.02), 0.01, True, "difference smaller than the margin"),
    (0.40, (-0.02, 0.02), 0.01, True, "equivalent within ±3"),
    (0.40, (-0.05, 0.05), 0.30, True, "not resolved"),
    (0.03, (-0.01, 0.06), 0.50, True, "borderline (not resolved)"),            # test and interval disagree (O7)
    (0.20, (0.01, 0.06), 0.50, True, "borderline (not resolved)"),
    (0.01, (0.02, 0.08), 0.60, False, "not resolved"),                         # LoCoMo's ingest rule fails
    (0.01, (0.005, 0.02), 0.01, False, "equivalent within ±3"),
])
def test_categories_follow_section_5_2(p, ci, tost, ok, category):
    assert P.categorise(comp(p, ci, tost), ingest_ok=ok) == category


def test_family_keeps_m_and_counts_a_missing_comparison_as_p_1():
    cs = [comp(0.01, (0.02, 0.08), 0.6) for _ in range(4)] + [P.untested("falda", "b", "no rows")]
    for c, s in zip(cs, P.MEMBERS):
        c.system = s
    out = P.family(cs)
    assert out["m"] == 5
    assert [c["p_holm"] for c in out["comparisons"]] == pytest.approx([0.05, 0.05, 0.05, 0.05, 1.0])   # Holm over 5, not 4
    assert out["comparisons"][-1]["category"] == "not resolved" and not out["comparisons"][-1]["tested"]
    with pytest.raises(AssertionError):
        P.family(cs[:4])


def test_locomo_averages_two_ingests_per_question_and_keeps_each_sign():
    ref = {("c1", "0"): False, ("c1", "1"): True, ("c2", "0"): False, ("c2", "1"): False}
    run1 = {("c1", "0"): True, ("c1", "1"): True, ("c2", "0"): True, ("c2", "1"): False}
    run2 = {("c1", "0"): False, ("c1", "1"): True, ("c2", "0"): True, ("c2", "1"): False, ("c3", "0"): True}
    cl = P.locomo_clusters([run1, run2], ref)
    assert cl == {"c1": (0.5, 2), "c2": (1.0, 2)}                              # c3 is not in every run
    assert P.locomo_threshold({"s": [run1, run2]}) == pytest.approx(1 / 4)     # run1 3/4 against run2 2/4 on shared keys
    c = P.clustered("s", "locomo", cl)
    assert P.locomo_ingest_ok(c, [run1, run2], ref, 0.25) and c.extra["sign_per_ingest"] == [1, 1]
    worse = {k: (not v if k[0] == "c2" else False) for k, v in run2.items()}
    assert not P.locomo_ingest_ok(c, [run1, worse], ref, 0.25)                # +1 against 0: not agreement
    single = P.clustered("s", "locomo", P.locomo_clusters([run1], ref))
    assert P.locomo_ingest_ok(single, [run1], ref, 0.2) and not P.locomo_ingest_ok(single, [run1], ref, 0.9)


def test_longmemeval_is_type_balanced_with_a_stratified_bootstrap():
    types = {f"q{i}": "a" if i < 4 else "b" for i in range(6)}                # 4 of type a, 2 of type b
    sys_ = {f"q{i}": i in (0, 1, 4) for i in range(6)}
    ref = {f"q{i}": i in (0, 5) for i in range(6)}
    c = P.longmemeval("s", sys_, ref, types)
    # type a: diffs 0, +1, 0, 0 -> 0.25; type b: +1, -1 -> 0; balanced 0.125 (the plain mean would be 1/6)
    assert c.estimate == pytest.approx(0.125) and c.favour == (2, 1) and c.p == pytest.approx(1.0)
    assert c.ci95[0] <= c.estimate <= c.ci95[1]
    assert P.longmemeval("s", sys_, ref, types).ci95 == c.ci95                 # seed 0: reproducible


def test_halumem_clusters_are_users():
    s = {"u1/1/q0": True, "u1/2/q0": True, "u2/1/q0": False, "u3/1/q0": True}
    r = {"u1/1/q0": False, "u1/2/q0": True, "u2/1/q0": True}
    assert P.halumem_clusters(s, r) == {"u1": (1.0, 2), "u2": (-1.0, 1)}


def test_second_judge_recomputes_each_family_and_flags_category_changes(tmp_path):
    rows = []
    for system in P.MEMBERS + [P.REFERENCE]:
        for u in range(20):
            for q in range(10):
                good = system != P.REFERENCE and q < 6
                rows.append({"system": system, "run": "r", "item": f"u{u}/1/q{q}", "stratum": "t",
                             "primary": "Correct" if (good or q < 3) else "Omission",
                             "second": "Correct" if q < 3 or (system == "mem0" and good) else "Omission"})
    (tmp_path / "halumem.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = P.second_judge(str(tmp_path))["halumem"]
    prim = {c["system"]: c for c in out["primary"]["comparisons"]}
    sec = {c["system"]: c for c in out["second"]["comparisons"]}
    assert prim["hindsight"]["category"] == "difference" and sec["hindsight"]["estimate_points"] == 0
    assert sec["mem0"]["category"] == "difference"
    assert out["judge_sensitive"] == ["everos", "falda", "hindsight", "openviking"]
    assert all(math.isclose(c["estimate_points"], 30.0) for c in prim.values())
