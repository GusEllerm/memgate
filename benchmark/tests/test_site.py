"""The results page shows data and how it was produced, not conclusions (no LLM, no network).

Builds the page data from site/registry.json and the reports it names, and checks the display rules:
paired comparisons kept in either report form, report variants kept apart, percentages rounded once from
counts, registry order, and no run conclusions or verdict words on the page outside the glossary.
"""

import json
from pathlib import Path
import re

import pytest

from smbench.site import build

BANNED = ["leads", "ceiling", "floor", "keeps pace", "do not separate", "significantly behind", "significant", "significantly"]


@pytest.fixture(scope="module")
def data():
    return build.page_data()


@pytest.fixture(scope="module")
def html(tmp_path_factory):
    return build.build(tmp_path_factory.mktemp("site") / "smbench.html").read_text()


def report(name: str) -> dict:
    return json.loads((build.ROOT / "reports" / name).read_text())


def cells(data):
    for res in data["results"].values():
        for s in res["systems"].values():
            yield from [s["overall"], *s["categories"].values(), *s["per_conversation"].values()]


def test_list_form_paired_is_kept_and_oriented_by_registry_order(data):
    raw = report("locomo-eqbudget6000-faldaps-2026-10-07.json")["paired"]
    assert isinstance(raw, list)
    pairs = data["results"]["locomo-eq6000-2026-10-04"]["paired"]
    assert len(pairs) == len(raw) == 36
    order = data["order"]
    for p in pairs:
        assert order[p["a"]] < order[p["b"]]
        assert p["diff"] == round(100 * (p["only_a"] - p["only_b"]) / p["n"], 1)
        assert p["ci"][0] - 0.1 <= p["diff"] <= p["ci"][1] + 0.1
    p = next(p for p in pairs if {p["a"], p["b"]} == {"rag-plus", "mem0"})
    first = next(e for e in raw if set(e["systems"]) == {"rag-plus", "mem0"})          # reported as rag-plus, mem0
    assert (p["a"], p["only_a"], p["only_b"]) == ("mem0", first["only_second_correct"], first["only_first_correct"])


def test_paired_normaliser_takes_a_list_or_a_dict_and_ignores_extra_keys():
    rank = {"x": 0, "y": 1}.get
    entry = {"systems": ["y", "x"], "n": 100, "only_first_correct": 10, "only_second_correct": 4, "mcnemar_p": 0.18,
             "mcnemar_p_holm": 0.5, "diff": 0.06, "diff_ci95": [0.01, 0.11], "diff_ci95_method": "m", "by_user": {"u1": [1, 2]}}
    from_list, from_dict = build.pairs([entry], lambda k: k, rank, None), build.pairs(entry, lambda k: k, rank, None)
    assert from_list == from_dict
    (p,) = from_list
    assert (p["a"], p["b"], p["only_a"], p["only_b"], p["diff"], p["ci"], p["p_holm"]) == ("x", "y", 4, 10, -6.0, [-11.0, -1.0], 0.5)
    assert build.pairs({"x|y": entry}, lambda k: k, rank, None) == from_list            # a mapping of pairs
    assert build.pairs(None, lambda k: k, rank, None) == []


def test_both_falda_profiles_survive_as_separate_rows(data):
    res = data["results"]["locomo-faldasci-2026-10-07"]
    assert {"falda", "falda-sci"} <= set(res["systems"])
    assert res["order"].index("falda-sci") == res["order"].index("falda") + 1
    systems = report("locomo-faldasci-2026-10-07.json")["systems"]
    for sid, key in [("falda", "falda@faldaps-2026-10-07"), ("falda-sci", "falda@faldasci-2026-10-07")]:
        assert res["systems"][sid]["overall"]["k"] == round(systems[key]["scores"]["overall"]["judge_accuracy"] * 1540)
    assert any({p["a"], p["b"]} == {"falda", "falda-sci"} for p in res["paired"])


def test_report_keys_that_land_on_one_system_are_an_error(tmp_path):
    scores = {"overall": {"n": 10, "judge_accuracy": 0.5}}
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"systems": {"falda@a": {"scores": scores}, "falda@b": {"scores": scores}}}))
    with pytest.raises(ValueError, match="both map to 'falda'"):
        build.normalise({"id": "t", "report": str(path), "format": "aggregate"}, {"categories": []})


def test_percentages_are_rounded_once_from_counts(data):
    v = data["results"]["locomo-k20-2026-10-04"]["systems"]["falda"]["overall"]     # FALDA as shipped: 820 of 1,540
    assert (v["k"], v["n"], v["pct"]) == (820, 1540, round(100 * 820 / 1540, 1)) and v["pct"] == 53.2
    counted = [c for c in cells(data) if c["k"] is not None]
    assert counted and all(c["pct"] == round(100 * c["k"] / c["n"], 1) for c in counted)
    assert all(c["k"] is not None for c in cells(data))       # every current report's accuracy is a whole count


def test_systems_keep_registry_order_and_each_benchmark_one_axis(data):
    for res in data["results"].values():
        assert res["order"] == sorted(res["order"], key=data["order"].__getitem__)
    assert set(data["axes"]) == {"locomo", "longmemeval"}
    for b, (lo, hi) in data["axes"].items():
        ends = [e for r in data["runs"] if r["benchmark"] == b for s in data["results"][r["id"]]["systems"].values()
                for c in [s["overall"], *s["categories"].values()] for e in c["ci"]]
        assert lo <= min(ends) and max(ends) <= hi


def test_no_run_conclusions_on_the_page(data, html):
    assert not any(r.get("conclusion") for r in data["runs"])
    assert "findings" not in data and "conclusion" not in build.TEMPLATE.read_text()
    for old in ["plain retrieval keeps pace", "Five systems lead", "the ceiling with every word", "The filter costs no recall",
                "level with its default profile", "Differences of 1–3 points"]:
        assert old not in html and json.dumps(old)[1:-1] not in html


def test_no_verdict_words_outside_the_glossary(html):
    start = html.index("const DATA = ") + len("const DATA = ")
    end = html.index(";\nconst $ =", start)
    page = json.loads(html[start:end].replace("<\\/", "</"))
    assert page.pop("glossary")
    rest = html[:start] + json.dumps(page, ensure_ascii=False) + html[end:]
    assert [w for w in BANNED if re.search(rf"\b{re.escape(w)}\b", rest, re.I)] == []


@pytest.mark.parametrize("run_id", ["longmemeval-lme120-2026-10-08", "longmemeval-lme60-2026-10-07"])
def test_longmemeval_holm_is_recomputed_from_unrounded_counts(data, run_id):
    """mcnemar_p and mcnemar_p_holm come from each pair's discordant counts, unrounded, Holm over every pair in the report
    (the family: every pair of complete systems, variants included), stored to 6 significant digits."""
    from smbench.locomo.aggregate import holm_adjust, mcnemar, sig
    rep = report(Path(next(r for r in data["runs"] if r["id"] == run_id)["report"]).name)
    raw = [mcnemar(p["only_first_correct"], p["only_second_correct"]) for p in rep["paired"]]
    assert [p["mcnemar_p"] for p in rep["paired"]] == [sig(x) for x in raw]
    assert [p["mcnemar_p_holm"] for p in rep["paired"]] == [sig(x) for x in holm_adjust(raw)]
    complete = [s for s, v in rep["systems"].items() if not v["missing"]]
    assert rep["holm_family"]["tests"] == len(rep["paired"]) == len(complete) * (len(complete) - 1) // 2
    assert rep["holm_family"]["systems"] == complete and "hindsight-nodate" in complete
    assert rep["clustering"]["unit"] == "question"
    page = {(p["a"], p["b"]): p for p in data["results"][run_id]["paired"]}
    for e, adj in zip(rep["paired"], holm_adjust(raw)):
        p = page.get(tuple(e["systems"])) or page[tuple(reversed(e["systems"]))]
        assert p["p_holm"] == sig(adj) and p["p"] == e["mcnemar_p"]
    # one value by hand: Hindsight against OpenViking on 120 questions was 0.013 when Holm ran on p rounded to 4 decimals
    if run_id.endswith("lme120-2026-10-08"):                       # in the earlier 36-pair report, kept as history
        e = next(e for e in report("longmemeval-lme120-2026-10-08.json")["paired"] if e["systems"] == ["hindsight", "openviking"])
        assert (e["only_first_correct"], e["only_second_correct"], e["mcnemar_p_holm"]) == (28, 7, 0.0132148)


def test_pending_systems_carry_the_dagger_in_paired_tables_too(data):
    template = build.TEMPLATE.read_text()
    paired = template[template.index("function pairedTable"):template.index("function typeNote")]
    assert "label(run, p.a)" in paired and "label(run, p.b)" in paired and "name(p.a)" not in paired
    assert "Conversations with higher share, A / B" in paired
    for run in (r for r in data["runs"] if r.get("pending")):       # whatever is pending carries its note
        assert all(isinstance(v, str) and v for v in run["pending"].values())
    run = next(r for r in data["runs"] if r["id"] == "longmemeval-lme120-2026-10-08")
    assert not run.get("pending") and "being answered again" not in json.dumps(data["status"])   # the re-asks are in (D109)
    assert any("falda" in (p["a"], p["b"]) for p in data["results"][run["id"]]["paired"])


def test_p_values_show_three_digits_and_types_carry_no_invented_numbers(data):
    template = build.TEMPLATE.read_text()
    assert 'p < 0.0001 ? "< 0.0001" : p.toPrecision(3)' in template
    lme = next(b for b in data["benchmarks"] if b["id"] == "longmemeval")
    assert lme["category_ids"] is False and "catLabel(b, c)" in template
    res = data["results"]["longmemeval-lme120-2026-10-08"]
    assert all(v["overall"]["f1"] is None for v in res["systems"].values())          # so the Token F1 column is left out
    assert {v["abstention"]["n"] for v in res["systems"].values()} == {7}
    assert {v["abstention"]["n"] for v in data["results"]["longmemeval-lme60-2026-10-07"]["systems"].values()} == {2}


def test_published_figures_and_halumem_numbers_stay_off_the_charts(data):
    template = build.TEMPLATE.read_text()
    chart = template[template.index("function dotChart"):template.index("function pairedTable")]
    assert "published" not in chart
    assert not any(r["benchmark"] == "halumem" and r.get("report") for r in data["runs"])
    assert 'target: "_blank", rel: "noopener"' in template
