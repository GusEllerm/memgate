"""The redesigned results page (site/template-v2.html): data and how it was produced, not conclusions (no LLM, no network).

Built from the same registry and reports as the current page, plus the registry's "v2" key. Checks: the build and its
page contract, the current page's build unchanged by the "v2" key, no claim words outside the glossary, every percentage
rounded once from its counts (in the data and, where Chrome is installed, in the rendered page), HaluMem's per-user
values for every scored system, the variants as their own rows, and the HaluMem section without a combined score or F1.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from smbench.site import build

TEMPLATE_V2 = build.SITE / "template-v2.html"
CLAIMS = ["leads", "ceiling", "floor", "keeps pace", "do not separate", "significantly behind", "significant", "significantly",
          "outperform", "outperforms", "beats", "winner", "superior", "inferior", "clearly", "dominates", "strongest", "weakest",
          "is better", "is worse", "performs best", "performs worst", "best-performing", "state of the art", "state-of-the-art",
          "no different from", "equivalent to", "on par", "ahead of", "behind", "trails", "lags", "noise", "suggests", "shows that",
          "proves", "confirms", "the best", "the worst"]
VARIANTS = {"falda-sci": "falda", "hindsight-nodate": "hindsight", "openviking-summary": "openviking"}
HALUMEM = "halumem-2026-10-09"
CHROME = next((p for p in ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome"),
                           shutil.which("chromium"), shutil.which("chromium-browser")] if p and Path(p).exists()), None)


def embedded(html: str) -> tuple[dict, int, int]:
    start = html.index("const DATA = ") + len("const DATA = ")
    end = html.index(";\nconst $ =", start)
    return json.loads(html[start:end].replace("<\\/", "</")), start, end


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return build.build(tmp_path_factory.mktemp("v2") / "smbench-v2.html", TEMPLATE_V2)


@pytest.fixture(scope="module")
def html(built) -> str:
    return built.read_text()


@pytest.fixture(scope="module")
def data(html) -> dict:
    return embedded(html)[0]


def report(name: str) -> dict:
    return json.loads((build.ROOT / "reports" / name).read_text())


def render(page: Path, view: str = "") -> str:
    """The page as Chrome renders it (the DOM after its script ran), network blocked, wrapped as the publisher does."""
    wrapped = page.with_name(f"render-{view or 'default'}.html")
    wrapped.write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n' + page.read_text())
    out = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND",
                          "--proxy-server=127.0.0.1:9", "--virtual-time-budget=4000", "--dump-dom", wrapped.as_uri() + (f"#{view}" if view else "")],
                         capture_output=True, text=True, timeout=180)
    assert 'class="dp"' in out.stdout, out.stderr[-2000:]
    return out.stdout


def number(s: str) -> float:
    return float(s.replace(",", ""))


# ---------------------------------------------------------------- build and contract

def test_v2_build_succeeds_and_keeps_the_page_contract(html, data):
    assert html.startswith("<title>smbench</title>") and "__DATA_V2__" not in html and "__DATA__" not in html
    assert {"systems", "benchmarks", "runs", "results", "conditions", "reports", "axes", "diff_axes", "glossary", "change_log"} <= set(data)
    assert not re.search(r"<script[^>]+src=", html)                                       # nothing loaded but Google Fonts
    assert set(re.findall(r'<link rel="stylesheet" href="https://([^/]+)/', html)) == {"fonts.googleapis.com"}
    css = html[:html.index("</style>")]
    assert "@media (prefers-color-scheme: dark)" in css and ':root:not([data-theme="light"])' in css and ':root[data-theme="dark"]' in css
    assert re.search(r"\nbody\{background:var\(--bg\)", css)
    assert 'target: "_blank", rel: "noopener"' in html and "window.print" not in html and "download=" not in html
    for bench in ("locomo", "longmemeval", "halumem"):
        assert f'<section id="{bench}"' in html


def test_cli_takes_template_and_out_and_keeps_its_defaults(tmp_path):
    v2 = build.main(["--template", str(TEMPLATE_V2), "--out", str(tmp_path / "v2.html")])
    assert "const DATA = " in v2.read_text() and embedded(v2.read_text())[0]["results"][HALUMEM]["format"] == "halumem"
    v1 = build.main(["--out", str(tmp_path / "v1.html")])
    assert v1.read_bytes() == build.build(tmp_path / "v1-direct.html").read_bytes()
    assert build.build.__defaults__ == (build.OUT, build.TEMPLATE)


def test_default_build_is_unchanged_by_the_v2_key(tmp_path, monkeypatch):
    """The current page built from the registry without its "v2" key is byte-identical to the one built with it."""
    registry = json.loads((build.SITE / "registry.json").read_text())
    assert "v2" in registry
    registry.pop("v2")
    site = tmp_path / "site"
    site.mkdir()
    (site / "registry.json").write_text(json.dumps(registry, indent=1, ensure_ascii=False) + "\n")
    with_key = build.build(tmp_path / "with.html").read_bytes()
    monkeypatch.setattr(build, "SITE", site)
    without_key = build.build(tmp_path / "without.html", build.TEMPLATE).read_bytes()
    assert with_key == without_key
    assert "v2" not in build.page_data()


# ---------------------------------------------------------------- no conclusions

def test_no_claim_words_outside_the_glossary(html):
    page, start, end = embedded(html)
    assert page.pop("glossary")
    rest = html[:start] + json.dumps(page, ensure_ascii=False) + html[end:]
    assert [w for w in CLAIMS if re.search(rf"\b{re.escape(w)}\b", rest, re.I)] == []
    assert not any(r.get("conclusion") for r in page["runs"]) and "findings" not in page


# ---------------------------------------------------------------- numbers

def aggregate_cells(data):
    for rid, res in data["results"].items():
        if res["format"] == "halumem":
            continue
        for s in res["systems"].values():
            yield from [s["overall"], *s["categories"].values(), *s["per_conversation"].values(), *([s["abstention"]] if s.get("abstention") else [])]
        for rows in (res.get("ingests") or {}).values():
            for r in rows:
                yield from [r["first"], r["second"]]


def halumem_cells(data):
    res = data["results"][HALUMEM]
    for s in res["systems"].values():
        rates = [*s["stage1"].values(), *s["update"]["rates"].values(), *s["questions"]["rates"].values(), *s["questions"]["by_type"].values()]
        yield from rates
        yield from s["update"]["outcomes"] + s["questions"]["outcomes"]
        for r in rates:
            for num, den, p in r["users"]:
                yield {"k": num, "n": den, "pct": p}


def test_every_percentage_is_rounded_once_from_its_counts(data):
    cells = list(aggregate_cells(data)) + list(halumem_cells(data))
    assert len(cells) > 2000 and all(c["k"] is not None for c in cells)
    assert all(c["pct"] == round(100 * c["k"] / c["n"], 1) for c in cells)
    for res in data["results"].values():
        if res["format"] == "halumem":
            continue
        for p in res["paired"]:
            if p["only_a"] is not None and p["only_b"] is not None and p["n"]:
                assert p["diff"] == round(100 * (p["only_a"] - p["only_b"]) / p["n"], 1)
        for rows in (res.get("ingests") or {}).values():
            assert all(r["diff"] == round(100 * (r["second"]["k"] - r["first"]["k"]) / r["second"]["n"], 1) for r in rows)
    # sampled cells against the reports
    r = data["results"]
    assert (r["locomo-eq6000-2026-10-04"]["systems"]["falda"]["overall"]["k"], r["locomo-eq6000-2026-10-04"]["systems"]["falda"]["overall"]["pct"]) == (832, 54.0)
    assert r["locomo-ovsum6000-2026-10-09"]["systems"]["openviking-summary"]["overall"]["k"] == 856
    hm = report("halumem-interim-2026-10-09.json")["systems"]
    q = r[HALUMEM]["systems"]["mem0"]["questions"]
    assert (q["rates"]["correct"]["k"], q["rates"]["correct"]["n"], q["rates"]["correct"]["pct"]) == (1859, 3467, 53.6)
    assert round(hm["mem0"]["question_answering"]["correct(all)"] * 100, 1) == q["rates"]["correct"]["pct"]
    for sid, s in r[HALUMEM]["systems"].items():
        for stage in ("update", "questions"):
            assert sum(o["k"] for o in s[stage]["outcomes"]) == s[stage]["n"]


def test_halumem_paired_differences_come_from_the_per_user_sums(data):
    raw = report("halumem-interim-2026-10-09.json")
    res, order = data["results"][HALUMEM], data["order"]
    assert len(res["paired"]) == len(raw["paired"]) == 27
    for p in res["paired"]:
        assert order[p["a"]] < order[p["b"]] and p["p_holm"] is not None
        ra, rb = (raw["systems"][s]["by_user"]["rates"][p["outcome"]] for s in (p["a"], p["b"]))
        assert p["diff"] == round(100 * (sum(ra["num"]) / sum(ra["den"]) - sum(rb["num"]) / sum(rb["den"])), 1)
        assert p["ci"][0] - 0.1 <= p["diff"] <= p["ci"][1] + 0.1
    assert "27 tests" in res["meta"]["significance"]["holm_family"]


@pytest.mark.skipif(CHROME is None, reason="needs headless Chrome")
def test_rendered_percentages_match_the_counts_beside_them(built):
    """Every "x.x% k/n" the rendered page shows (chart values and table cells) satisfies x.x = round(100 k / n, 1)."""
    seen = 0
    for view in ("", "locomo-budgets", "locomo-rep2-2026-10-05", "locomo-ovsum6000-2026-10-09"):
        dom = render(built, view)
        pairs = re.findall(r"(\d+\.\d)% <small>([\d,.]+)/([\d,.]+)</small>", dom) + re.findall(r'>(\d+\.\d)%<span class="iv">([\d,.]+)/([\d,.]+)</span>', dom)
        assert pairs
        bad = [(p, k, n) for p, k, n in pairs if float(p) != round(100 * number(k) / number(n), 1)]
        assert bad == []
        seen += len(pairs)
    assert seen > 1500


# ---------------------------------------------------------------- HaluMem

def test_halumem_by_user_values_for_each_scored_system(data):
    res, run = data["results"][HALUMEM], next(r for r in data["runs"] if r["id"] == HALUMEM)
    raw = report("halumem-interim-2026-10-09.json")["systems"]
    assert set(res["systems"]) == set(raw) == {"rag", "mem0", "openviking"}
    assert set(run["expected"]) - set(res["systems"]) == {"hindsight", "everos", "falda", "falda-sci"}        # shown as running
    assert len(res["users"]) == 20
    for sid, s in res["systems"].items():
        for rate in [*s["stage1"].values(), s["questions"]["rates"]["correct"], *s["questions"]["by_type"].values()]:
            assert len(rate["users"]) == 20
        assert [u[0] for u in s["questions"]["rates"]["correct"]["users"]] == raw[sid]["by_user"]["rates"]["question_answering/correct(all)"]["num"]


@pytest.mark.skipif(CHROME is None, reason="needs headless Chrome")
def test_halumem_by_user_values_render_for_each_scored_system(built, data):
    dom = render(built)
    sec = dom[dom.index('<section id="halumem"'):dom.index('<section id="published"')]
    res = data["results"][HALUMEM]
    fmt = lambda x: f"{x:,.0f}" if float(x).is_integer() else f"{x:,.4f}".rstrip("0")          # noqa: E731
    for sid, s in res["systems"].items():
        for num, den, p in s["questions"]["rates"]["correct"]["users"]:
            assert f'>{p:.1f}%<span class="iv">{fmt(num)}/{fmt(den)}</span>' in sec, sid
        assert re.search(rf'aria-label="{re.escape(next(x["name"] for x in data["systems"] if x["id"] == sid))}: Correct', sec)
    for sid in ("hindsight", "everos", "falda", "falda-sci"):
        assert "running, not scored yet" in sec


def test_halumem_has_no_combined_score_and_no_f1(data):
    template = TEMPLATE_V2.read_text()
    halumem_js = template[template.index("/* ---------------------------------------------------------------- HaluMem"):template.index("for (const id of [\"locomo\"")]
    assert not re.search(r"f1|F1|composite|combined score", halumem_js.replace("f1(", ""))
    keys = lambda o: [k for k, v in o.items() for k in [k, *keys(v)]] if isinstance(o, dict) else [k for v in o for k in keys(v)] if isinstance(o, list) else []  # noqa: E731
    assert not [k for k in keys(data["results"][HALUMEM]) if "f1" in k.lower() or "composite" in k.lower()]
    assert any(r == "rag" for r in data["results"][HALUMEM]["systems"]) and next(s for s in data["systems"] if s["id"] == "rag")["role"] == "Baseline"


# ---------------------------------------------------------------- systems, variants, conditions

def test_variants_are_their_own_rows_beneath_their_parent(data, html):
    systems = {s["id"]: s for s in data["systems"]}
    ids = [s["id"] for s in data["systems"]]
    for v, parent in VARIANTS.items():
        assert systems[v]["parent"] == parent and ids.index(v) == ids.index(parent) + 1
    for rid, v in [("locomo-faldasci-2026-10-07", "falda-sci"), ("longmemeval-lme120-2026-10-08", "hindsight-nodate"), ("locomo-ovsum6000-2026-10-09", "openviking-summary")]:
        order = data["results"][rid]["order"]
        assert order.index(v) == order.index(VARIANTS[v]) + 1
    ov = report("locomo-ovsum6000-2026-10-09.json")["systems"]
    assert data["results"]["locomo-ovsum6000-2026-10-09"]["systems"]["openviking-summary"]["overall"]["k"] == round(ov["openviking@ovsum6000-2026-10-09"]["scores"]["overall"]["judge_accuracy"] * 1540)
    assert data["results"]["locomo-ovsum6000-2026-10-09"]["systems"]["openviking"]["overall"]["k"] == round(ov["openviking"]["scores"]["overall"]["judge_accuracy"] * 1540)


def test_one_order_everywhere_by_group_then_registry(data):
    groups = [g["id"] for g in data["groups"]]
    seq = [groups.index(s["group"]) for s in data["systems"]]
    assert seq == sorted(seq)
    for res in data["results"].values():
        assert res["order"] == sorted(res["order"], key=data["order"].__getitem__)


def test_conditions_and_issues_name_known_systems_and_benchmarks(data):
    systems, benches = {s["id"] for s in data["systems"]}, {b["id"] for b in data["benchmarks"]}
    assert [c["id"] for c in data["conditions"]] == [f"C{i}" for i in range(1, len(data["conditions"]) + 1)]
    assert all(c["system"] in systems | {"all"} and c["benchmark"] in benches | {"all"} for c in data["conditions"])
    assert all(k["benchmark"] in benches | {"all"} for k in data["known_issues"])


def test_characters_per_question_agree_with_the_registry_and_reports(data):
    """LoCoMo's measured characters per question (registry) agree with the k = 20 view's stated means; LongMemEval's
    come from its reports."""
    run = next(r for r in data["runs"] if r["id"] == "locomo-k20-2026-10-04")
    stated = dict(re.findall(r"(\w[\w-]*) ([\d,]+)", run["scope"].split("Mean characters per question:")[1]))
    names = {s["name"]: s["id"] for s in data["systems"]}
    assert {names[k]: int(v.replace(",", "")) for k, v in stated.items()} == run["chars_per_question"]
    lme = report(Path(next(r for r in data["runs"] if r["id"] == "longmemeval-lme120-2026-10-08")["report"]).name)["systems"]
    assert {s: v["chars"] for s, v in data["results"]["longmemeval-lme120-2026-10-08"]["systems"].items()} == {k: v["retrieved_chars_mean"] for k, v in lme.items()}


def test_pending_and_running_are_labelled(data):
    lme = next(r for r in data["runs"] if r["id"] == "longmemeval-lme120-2026-10-08")
    assert not lme.get("pending") and "openviking-summary" in data["results"][lme["id"]]["systems"]   # FALDA's re-asks are in (D109)
    hm = next(r for r in data["runs"] if r["id"] == HALUMEM)
    assert "running" in hm["status"] and next(s for s in data["status"] if s["benchmark"] == "halumem")["state"] == "in progress"
    assert all("Not yet on this page" not in c["text"] for c in data["change_log"])


def test_every_report_file_is_listed_with_its_hash(data):
    files = sorted(p.name for p in (build.ROOT / "reports").glob("*.json"))
    assert [Path(r["path"]).name for r in data["reports"]] == files
    assert all(re.fullmatch(r"[0-9a-f]{12}", r["sha256"]) for r in data["reports"])
    shown = {r["report"] for r in data["runs"] if r.get("report")}
    assert {r["path"] for r in data["reports"] if r["runs"]} == shown
