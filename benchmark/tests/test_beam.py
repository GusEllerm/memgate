"""BEAM 100K harness (no LLM, no servers): data parsing and session dating, the authors' prompts read from a checkout,
the runner's resumable state, sharding and clean pauses, the authors' scoring (partial credit, event-ordering alignment
and Kendall tau-b), resumable judging, and the aggregate's fields and clustered pairs."""

import json
import random
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from smbench.adapters import Memory
from smbench.beam import aggregate, data, judge, prompts, run

BENCH = Path(__file__).resolve().parents[1]


def conversation(cid="7", anchors=("March-15-2024", "April-02-2024"), as_json=False):
    """A record shaped like a row of BEAM's parquet: sessions of alternating turns, the first carrying the anchor."""
    chat, tid = [], 0
    for si, anchor in enumerate(anchors):
        turns = []
        for j in range(4):
            role = "user" if j % 2 == 0 else "assistant"
            turns.append({"content": f"{role} {si}.{j} ->-> {si + 1},{j // 2 + 1}" if role == "user" else f"reply {si}.{j}",
                          "id": tid, "index": f"{si + 1},{j // 2 + 1}" if role == "user" else None,
                          "question_type": "main_question" if role == "user" else None, "role": role,
                          "time_anchor": anchor if j == 0 else None})
            tid += 1
        chat.append(turns)
    pq = {a: [{"question": f"{a} question?", data.GOLD_FIELD[a]: f"gold for {a}", "difficulty": "easy",
               "rubric": ["first item", "second item", "third item"] if a == "event_ordering" else [f"{a} item"]}]
          for a in reversed(data.ABILITIES)}
    return {"conversation_id": cid, "chat": chat, "probing_questions": json.dumps(pq) if as_json else repr(pq)}


# ---------------------------------------------------------------- data

def test_beam_sessions_map_roles_dates_and_keys():
    ss = data.sessions(conversation())
    assert [s.index for s in ss] == [1, 2] and {s.conversation_id for s in ss} == {"beam-7"}
    assert ss[0].when == datetime(2024, 3, 15, 12) and ss[1].when == datetime(2024, 4, 2, 12)    # anchors at noon
    assert ss[0].when_text == "15 March 2024" and ss[0].speakers == ("User", "Assistant")
    assert [t.speaker for t in ss[0].turns] == ["User", "Assistant", "User", "Assistant"]
    assert ss[0].turns[0].text == "user 0.0 ->-> 1,1"                                             # text unchanged
    keys = [t.dia_id for s in ss for t in s.turns]
    assert len(keys) == len(set(keys)) and keys[:2] == ["s1:0", "s1:1"]


def test_beam_session_anchor_rules():
    assert data.anchor_date("November-05-2023") == datetime(2023, 11, 5, 12)
    assert data.session_anchor([{"time_anchor": None}, {"time_anchor": "May-02-2024"}]) == "May-02-2024"
    with pytest.raises(ValueError):
        data.session_anchor([{"time_anchor": None}, {"time_anchor": None}])
    with pytest.raises(ValueError):
        data.session_anchor([{"time_anchor": "May-02-2024"}, {"time_anchor": "May-03-2024"}])


@pytest.mark.parametrize("as_json", [False, True])
def test_beam_questions_in_the_authors_order_with_gold_and_rubric(as_json):
    c = conversation(as_json=as_json)
    qs = data.questions(c)
    assert [q["ability"] for q in qs] == data.ABILITIES                    # the authors' order, not the file's
    q = next(q for q in qs if q["ability"] == "summarization")
    assert q["key"] == "7/summarization/0" and q["gold"] == "gold for summarization" and q["rubric"] == ["summarization item"]
    assert data.question_date(c) == datetime(2024, 4, 2, 12)                 # asked after the last session


def test_beam_load_checks_the_parquet_hash_and_the_rows(tmp_path):
    path = tmp_path / "100K.json"
    rows = [conversation()]
    path.write_text(json.dumps({"sha256": "0" * 64, "rows_sha256": data.rows_sha256(rows), "rows": rows}))
    with pytest.raises(SystemExit):                                          # converted from another parquet
        data.load(path)
    path.write_text(json.dumps({"sha256": data.SHA256, "rows_sha256": data.rows_sha256(rows), "rows": rows}))
    assert data.load(path)[0]["conversation_id"] == "7"
    with pytest.raises(SystemExit):
        data.conversations(data.load(path), ["99"])
    edited = [{**rows[0], "conversation_id": "8"}]
    path.write_text(json.dumps({"sha256": data.SHA256, "rows_sha256": data.rows_sha256(rows), "rows": edited}))
    with pytest.raises(SystemExit):                                          # rows edited after conversion
        data.load(path)


def test_beam_real_data_has_the_published_shape():
    path = BENCH / "data" / "beam" / "100K.json"
    if not path.exists():
        pytest.skip("BEAM data not fetched (scripts/get_beam.sh)")
    rows = data.load(path)
    sessions = [data.sessions(c) for c in rows]
    assert len(rows) == 20 and sum(map(len, sessions)) == 90 and sum(len(s.turns) for ss in sessions for s in ss) == 5732
    assert all([s.when for s in ss] == sorted(s.when for s in ss) for ss in sessions)       # file order is date order
    qs = [q for c in rows for q in data.questions(c)]
    assert len(qs) == 400 and all(sum(q["ability"] == a for q in qs) == 40 for a in data.ABILITIES)
    assert sum(len(q["rubric"]) for q in qs) == 1051 and all(q["rubric"] and q["gold"] for q in qs)


# ---------------------------------------------------------------- prompts

JUDGE_SRC = '''
unified_llm_judge_base_prompt = """
## EVALUATION INPUTS
- RUBRIC CRITERION (what to check): <rubric_item>
- RESPONSE TO EVALUATE: <llm_response>
If the response does not address the QUESTION, score **0.0** and stop.
"""
answer_generation_for_rag = """CONTEXT:
<context>
QUESTION:
<question>
"""
'''
METRICS_SRC = '''
def llm_equivalence(first_paragraph, second_paragraph, llm):
    system_msg = {"role": "system", "content": """binary classifier: reply YES or NO"""}
    user_msg = {"role": "user", "content": f"""First snippet: {first_paragraph} \\n
        Second snippet: {second_paragraph}"""}
    return llm.invoke([system_msg, user_msg])
'''


def fake_checkout(root: Path, judge_src: str = JUDGE_SRC) -> Path:
    (root / "src" / "evaluation").mkdir(parents=True)
    (root / "src" / "prompts.py").write_text(judge_src)
    (root / "src" / "evaluation" / "compute_metrics.py").write_text(METRICS_SRC)
    return root


def test_beam_prompts_read_unmodified_and_the_question_shown(tmp_path):
    repo = fake_checkout(tmp_path / "repo")
    shown = prompts.judge_prompt("state: March 29", "It ends March 29.", "When does it end?", repo=repo)
    lines = shown.splitlines()
    i = lines.index("- RUBRIC CRITERION (what to check): state: March 29")
    assert lines[i - 1] == "- QUESTION (what the user asked): When does it end?"
    hidden = prompts.judge_prompt("state: March 29", "It ends March 29.", repo=repo)
    raw = prompts.authors(repo)["unified_llm_judge_base_prompt"]
    assert hidden == raw.replace("<rubric_item>", "state: March 29").replace("<llm_response>", "It ends March 29.")
    sys_msg, user_msg = prompts.equivalence_messages("Core setup", "1. Set up the core", repo=repo)
    assert sys_msg == {"role": "system", "content": "binary classifier: reply YES or NO"}
    assert user_msg["content"].startswith("First snippet: Core setup \n") and user_msg["content"].endswith("Second snippet: 1. Set up the core")
    assert prompts.answer_prompt(["m1", "m2"], "Q?", "2 April 2024", "authors", repo=repo) == "CONTEXT:\nm1\nm2\nQUESTION:\nQ?\n"
    shared = prompts.answer_prompt(["m1"], "Q?", "2 April 2024")
    assert "Today is 2 April 2024." in shared and "m1" in shared and shared.endswith("Question: Q?\nAnswer:")
    changed = fake_checkout(tmp_path / "changed", JUDGE_SRC.replace("RUBRIC CRITERION (what to check)", "CRITERION"))
    with pytest.raises(SystemExit):
        prompts.authors(changed)


def test_beam_prompts_from_the_pinned_checkout():
    repo = BENCH / "data" / "beam" / "repo"
    if not (repo / "src" / "prompts.py").exists():
        pytest.skip("BEAM checkout not fetched (scripts/get_beam.sh)")
    shown = prompts.judge_prompt("ITEM", "RESPONSE", "QUESTION TEXT", repo=repo)
    assert "- QUESTION (what the user asked): QUESTION TEXT\n- RUBRIC CRITERION (what to check): ITEM" in shown
    assert not any(t in shown for t in ("<question>", "<rubric_item>", "<llm_response>"))
    assert "QUESTION (what the user asked)" not in prompts.judge_prompt("ITEM", "RESPONSE", repo=repo)
    sys_msg, user_msg = prompts.equivalence_messages("A", "B", repo=repo)
    assert "binary classifier" in sys_msg["content"] and "First snippet: A" in user_msg["content"]


# ---------------------------------------------------------------- run

class FakeAdapter:
    def __init__(self, pause_after=None):
        self.ingested, self.searched, self.pause_after = [], [], pause_after

    def ingest_session(self, s):
        self.ingested.append((s.conversation_id, s.index))
        if self.pause_after == (s.conversation_id, s.index):
            Path("results/jobs/pause-beam-rag").write_text("")

    def finalize(self, cid):
        pass

    def finalize_report(self, cid):
        return {"operations": {"stalled": False}}

    def search(self, cid, query, k, as_of=None):
        self.searched.append(as_of)
        return [Memory(text="word " * 30, said="15 March 2024") for _ in range(k + 5)]

    def describe(self):
        return {"system": "fake"}


class FakeLLM:
    """Stands in for the OpenAI client: counts calls, answers with a fixed text or a judge verdict."""
    calls = 0

    def __init__(self, *a, **kw):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, model, messages, temperature, max_tokens):
        FakeLLM.calls += 1
        text = messages[-1]["content"]
        if "binary classifier" in messages[0]["content"]:
            reply = "YES" if text.split("First snippet: ")[1].split(" \n")[0].lower() in text.split("Second snippet:")[1].lower() else "NO"
        elif "RUBRIC CRITERION" in text:
            reply = json.dumps({"score": 0.5, "reason": "partly"})
        else:
            reply = "First item\nsecond item\n\nthird item"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply), finish_reason="stop")])


@pytest.fixture
def beam_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results" / "jobs").mkdir(parents=True)
    convs = [conversation("1"), conversation("2", ("May-01-2024", "May-20-2024", "June-03-2024")), conversation("3")]
    monkeypatch.setattr(data, "load", lambda path=None: convs)
    monkeypatch.setattr(run, "OpenAI", FakeLLM)
    monkeypatch.setattr(judge, "OpenAI", FakeLLM)
    monkeypatch.setattr(prompts, "REPO", fake_checkout(tmp_path / "repo"))
    return tmp_path


def run_args(*extra):
    return ["--system", "rag", "--run-id", "r", "--budget", "200", *extra]


def test_beam_run_pauses_before_a_session_and_resumes_there(beam_dir, monkeypatch):
    fake = FakeAdapter(pause_after=("beam-2", 1))
    monkeypatch.setattr(run, "load_adapter", lambda *a: fake)
    pause = beam_dir / "results" / "jobs" / "pause-beam"
    pause.write_text("")
    with pytest.raises(SystemExit) as stop:
        run.main(run_args("--conversations", "2", "3"))
    assert stop.value.code == 75 and fake.ingested == []                     # stopped before the first session
    pause.unlink()
    with pytest.raises(SystemExit) as stop:                                  # the adapter drops a per-system pause after session 1
        run.main(run_args("--conversations", "2", "3"))
    assert stop.value.code == 75 and fake.ingested == [("beam-2", 1)]
    state = json.loads((beam_dir / "results" / "beam" / "r" / "state.json").read_text())
    assert state["ingested"] == {"beam-2": [1]}
    (beam_dir / "results" / "jobs" / "pause-beam-rag").unlink()
    run.main(run_args("--conversations", "2", "3"))                          # resumes at session 2, nothing sent twice
    assert fake.ingested == [("beam-2", 1), ("beam-2", 2), ("beam-2", 3), ("beam-3", 1), ("beam-3", 2)]
    rows = [json.loads(l) for l in (beam_dir / "results" / "beam" / "r" / "answers.jsonl").read_text().splitlines()]
    assert len(rows) == 20 and len({r["key"] for r in rows}) == 20
    r = next(r for r in rows if r["key"] == "2/event_ordering/0")
    assert r["store"] == "beam-2" and r["question_date"] == "3 June 2024" and r["k"] == 50 and r["budget"] == 200
    assert r["retrieved_chars"] == sum(map(len, r["retrieved"])) <= 200 and len(r["found"]) == 50   # cut, whole list kept
    assert r["rubric"] == ["first item", "second item", "third item"] and r["answer"].startswith("First item")
    assert fake.searched[0] == datetime(2024, 6, 3, 12)                      # the question date reaches as_of
    n = FakeLLM.calls
    run.main(run_args("--conversations", "2", "3"))                          # everything answered: no ingest, no call
    assert FakeLLM.calls == n and len(fake.ingested) == 5
    summary = json.loads((beam_dir / "results" / "beam" / "r" / "summary.json").read_text())
    assert summary["answered"] == 20 and summary["finalize"]["beam-2"] == {"operations": {"stalled": False}}


def test_beam_run_shards_take_every_nth_conversation(beam_dir, monkeypatch):
    fake = FakeAdapter()
    monkeypatch.setattr(run, "load_adapter", lambda *a: fake)
    run.main(run_args("--shard", "1", "--shards", "2"))
    assert {cid for cid, _ in fake.ingested} == {"beam-2"}


# ---------------------------------------------------------------- scoring

def test_beam_rubric_partial_credit_is_kept_and_unreadable_scores_zero():
    assert judge.rubric_score({"score": 0.5}) == 0.5 and judge.rubric_score({"score": "1.0"}) == 1.0
    assert judge.rubric_score(None) is None and judge.rubric_score({"score": 2}) is None and judge.rubric_score({"score": "x"}) is None
    row = {"key": "1/summarization/0", "conversation_id": "1", "ability": "summarization", "index": 0, "rubric": ["a", "b", "c"]}
    rec = lambda j, s: {"kind": "rubric", "question_key": row["key"], "item": j, "score": s}
    [q] = judge.question_scores([row], [rec(0, 1.0), rec(1, 0.5), rec(2, 0.0)])
    assert q["score"] == 0.5 and q["complete"]                               # int() truncation would give 1/3
    [q] = judge.question_scores([row], [rec(0, 1.0), rec(1, None)])
    assert q["score"] == pytest.approx(1 / 3) and q["unreadable"] == 1 and q["unjudged"] == 1 and not q["complete"]


def test_beam_kendall_tau_b_matches_scipy():
    stats = pytest.importorskip("scipy.stats")
    rng = random.Random(0)
    for _ in range(200):
        n = rng.randint(2, 9)
        x, y = [rng.randint(1, 5) for _ in range(n)], [rng.randint(1, 5) for _ in range(n)]
        ours, theirs = judge.kendall_tau_b(x, y), stats.kendalltau(x, y, variant="b").statistic
        assert (ours is None and theirs != theirs) or ours == pytest.approx(theirs)


def authors_event_ordering_score(reference, system):
    """The authors' event_ordering_score after alignment, transcribed with scipy (compute_metrics.py at b2da22e)."""
    from scipy.stats import kendalltau
    tp = len(set(reference) & set(system))
    fp = len([x for x in system if x not in reference])
    fn = len([x for x in reference if x not in system])
    precision = tp / (tp + fp) if tp + fp else 0
    recall = tp / (tp + fn) if tp + fn else 0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0
    union = list(dict.fromkeys(reference + system))
    tie_rank = len(union) + 1

    def to_rank(seq):
        r = {item: i + 1 for i, item in enumerate(seq)}
        return [r.get(u, tie_rank) for u in union]

    tau_b, _ = kendalltau(to_rank(reference), to_rank(system), variant="b", method="auto")
    tau_norm = (tau_b + 1) / 2
    return dict(precision=precision, recall=recall, f1=f1, tau_norm=tau_norm, final_score=tau_norm * f1)


def test_beam_event_ordering_matches_the_authors_scoring():
    pytest.importorskip("scipy.stats")
    rng = random.Random(1)
    ref = ["A", "B", "C", "D", "E"]
    for _ in range(300):
        system = rng.sample(ref, rng.randint(0, 5)) + rng.sample(["x", "y", "", ""], rng.randint(1, 4))
        rng.shuffle(system)
        ours, theirs = judge.order_scores(ref, system), authors_event_ordering_score(ref, system)
        assert {k: ours[k] for k in theirs} == pytest.approx(theirs)


def test_beam_alignment_is_first_match_in_order_and_skips_blank_lines():
    sent = []

    def same(item, line):
        sent.append((item, line))
        return item.lower() in line.lower()

    ref = ["core setup", "error handling", "security"]
    canon, matches, calls = judge.align(ref, ["Order:", "1. Core setup", "", "2. Security", "3. Error handling"], same)
    assert canon == ["Order:", "core setup", "", "security", "error handling"] and matches == [None, 0, None, 2, 1]
    assert all(line.strip() for _, line in sent) and len(calls) == len(sent)
    assert judge.order_scores(ref, ref)["tau_norm"] == 1.0 and judge.order_scores(ref, ref)["f1"] == 1.0
    assert judge.order_scores(ref, ref[::-1])["tau_norm"] == 0.0
    preamble = judge.order_scores(ref, ["Here is the order:"] + ref)        # the authors' metric: one extra line costs half
    assert preamble["tau_norm"] == 0.5 and preamble["f1"] < 1


def test_beam_judge_resumes_and_refuses_to_mix_modes(beam_dir, monkeypatch):
    fake = FakeAdapter()
    monkeypatch.setattr(run, "load_adapter", lambda *a: fake)
    run.main(run_args("--conversations", "1"))
    FakeLLM.calls = 0
    judge.main(["r", "--workers", "2"])
    first = FakeLLM.calls
    records = judge.read_jsonl(beam_dir / "results" / "beam" / "r" / "judged.jsonl")
    assert len(records) == 13 and sum(r["kind"] == "order" for r in records) == 1   # 9 one-item rubrics + 3 EO items + 1 alignment
    assert all(not r["question_shown"] and r["judge"] == judge.JUDGE_MODEL for r in records)   # pinned scorer by default (D113)
    judge.main(["r"])
    assert FakeLLM.calls == first                                            # resumed: nothing judged twice
    with pytest.raises(SystemExit):
        judge.main(["r", "--judge-question", "shown"])
    rows = judge.read_jsonl(beam_dir / "results" / "beam" / "r" / "answers.jsonl")
    scores = {q["ability"]: q for q in judge.question_scores(rows, records)}
    eo = scores["event_ordering"]
    assert eo["score"] == 1.0 and eo["f1"] == 1.0 and eo["llm_judge_score"] == 0.5       # tau_norm is the score
    order = next(r for r in records if r["kind"] == "order")                # the blank line, as the authors' split counts it:
    assert order["blank_lines"] == 1 and order["authors_split"]["f1"] == pytest.approx(6 / 7)
    assert order["authors_split"]["tau_norm"] == pytest.approx(5 / 6) == eo["tau_norm_authors_split"]
    assert scores["abstention"]["score"] == 0.5 and all(q["complete"] for q in scores.values())


# ---------------------------------------------------------------- aggregate

def synthetic_system(convs, score_of, tau_of):
    """Rows and judged records for every ability in `convs`: one question each, two rubric items scoring score_of(c, a)."""
    rows, records = [], []
    for c in convs:
        for a in data.ABILITIES:
            key = f"{c}/{a}/0"
            rows.append({"key": key, "conversation_id": c, "ability": a, "index": 0, "rubric": ["i", "j"], "retrieved_chars": 6000})
            records += [{"kind": "rubric", "question_key": key, "item": j, "score": score_of(c, a)} for j in range(2)]
            if a == "event_ordering":
                records.append({"kind": "order", "question_key": key, "tau_norm": tau_of(c), "f1": 1.0, "final_score": tau_of(c),
                                "tau_defined": True, "unreadable": 0})
    return rows, records


def test_beam_aggregate_scores_as_the_authors_and_clusters_by_conversation():
    convs = [str(i) for i in range(1, 7)]
    settings = {"answer_model": "m", "answer_prompt": "shared", "k": 50, "budget": 6000, "judge": "j", "question_shown": True}
    a_rows, a_rec = synthetic_system(convs, lambda c, a: 1.0 if int(c) <= 3 else 0.5, lambda c: 0.8)
    b_rows, b_rec = synthetic_system(convs, lambda c, a: 0.5, lambda c: 0.6)
    c_rows, c_rec = synthetic_system(convs[:5], lambda c, a: 0.0, lambda c: 0.0)                 # misses a conversation
    expected = {r["key"] for r in a_rows}
    rep = aggregate.build({"a": (["ra"], a_rows, a_rec, settings), "b": (["rb"], b_rows, b_rec, settings),
                           "c": (["rc"], c_rows, c_rec, settings)}, expected)
    sa = rep["systems"]["a"]
    assert sa["abilities"]["summarization"]["score"] == 0.75 and sa["abilities"]["event_ordering"]["score"] == 0.8   # tau_norm
    assert sa["overall"]["score"] == pytest.approx(round((9 * 0.75 + 0.8) / 10, 4)) and sa["overall"]["abilities"] == 10
    assert sa["event_ordering_rubric_judge"]["score"] == 0.75 and sa["overall_rubric_judge_eo"]["score"] == 0.75
    lo, hi = sa["overall"]["ci95"]
    assert lo <= sa["overall"]["score"] <= hi and len(sa["overall"]["per_conversation"]) == 6
    assert sa["questions"] == 60 and sa["missing"] == [] and sa["retrieved_chars_mean"] == 6000
    assert len(rep["systems"]["c"]["missing"]) == 10 and rep["significance"]["systems_in_tests"] == ["a", "b"]
    lo_t, hi_t = sa["overall"]["ci95_cluster_t"]
    assert lo_t < sa["overall"]["score"] < hi_t
    [pair] = rep["paired"]
    assert pair["systems"] == ["a", "b"] and pair["conversations"] == 6 and pair["convs_first_higher"] == 6
    assert pair["diff"] == pytest.approx(round(sa["overall"]["score"] - rep["systems"]["b"]["overall"]["score"], 4), abs=1e-4)
    assert pair["conv_signflip_p"] == pytest.approx(2 / 2**6) and pair["conv_signflip_p_holm"] == pair["conv_signflip_p"]
    assert len(rep["paired_by_ability"]) == 10 and all("conv_signflip_p_holm" in p for p in rep["paired_by_ability"])
    assert rep["clustering"]["unit"] == "conversation" and rep["significance"]["min_attainable_p"] == pytest.approx(2 / 2**6)
    with pytest.raises(SystemExit):                                          # one judge mode per report
        aggregate.build({"a": (["ra"], a_rows, a_rec, settings), "b": (["rb"], b_rows, b_rec, {**settings, "question_shown": False})},
                        expected)


# ---------------------------------------------------------------- review follow-ups

def test_beam_prompts_checkout_must_be_at_the_pinned_commit(tmp_path):
    repo = fake_checkout(tmp_path / "repo")
    (repo / ".git").mkdir()
    (repo / ".git" / "HEAD").write_text("0" * 40 + "\n")
    with pytest.raises(SystemExit):
        prompts.authors(repo)
    other = fake_checkout(tmp_path / "packed")
    (other / ".git").mkdir()
    (other / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (other / ".git" / "packed-refs").write_text(f"# pack-refs\n{prompts.COMMIT} refs/heads/main\n")
    assert prompts.head_commit(other) == prompts.COMMIT and len(prompts.authors(other)["sha256"]) == 64


class FaldaLike(FakeAdapter):
    """Keeps per-store counts in `reports`, as FaldaAdapter does; a store stalls at session 1."""

    def __init__(self, pause_after=None):
        super().__init__(pause_after)
        self.reports, self.seen_at_ingest = {}, []

    def ingest_session(self, s):
        self.seen_at_ingest.append(dict(self.reports.get(s.conversation_id, {})))
        self.reports.setdefault(s.conversation_id, {"passes": 0, "stalled": False})
        self.reports[s.conversation_id]["passes"] += 1
        self.reports[s.conversation_id]["stalled"] = True
        super().ingest_session(s)

    def finalize_report(self, cid):
        return {"operations": dict(self.reports.get(cid, {}))}


def test_beam_falda_counts_survive_a_pause(beam_dir, monkeypatch):
    first = FaldaLike(pause_after=("beam-2", 1))
    monkeypatch.setattr(run, "load_adapter", lambda *a: first)
    with pytest.raises(SystemExit):
        run.main(run_args("--conversations", "2"))
    (beam_dir / "results" / "jobs" / "pause-beam-rag").unlink()
    second = FaldaLike()                                                     # a new process: counts only in state.json
    monkeypatch.setattr(run, "load_adapter", lambda *a: second)
    run.main(run_args("--conversations", "2"))
    assert second.seen_at_ingest[0] == {"passes": 1, "stalled": True}        # restored before session 2
    state = json.loads((beam_dir / "results" / "beam" / "r" / "state.json").read_text())
    assert state["finalize"]["beam-2"] == {"operations": {"passes": 3, "stalled": True}}


def test_beam_resume_refuses_other_settings(beam_dir, monkeypatch):
    monkeypatch.setattr(run, "load_adapter", lambda *a: FakeAdapter())
    run.main(run_args("--conversations", "1"))
    for extra in (["--k", "20"], ["--budget", "6000"], ["--answer-prompt", "authors"], ["--no-as-of"]):
        with pytest.raises(SystemExit):                                      # the last --budget wins in argparse
            run.main(run_args("--conversations", "1", *extra))
    run.main(run_args("--conversations", "1"))                               # the same settings resume


def test_beam_pause_stops_a_run_that_does_not_ingest(beam_dir, monkeypatch):
    fake = FakeAdapter()
    monkeypatch.setattr(run, "load_adapter", lambda *a: fake)
    (beam_dir / "results" / "jobs" / "pause-beam").write_text("")
    with pytest.raises(SystemExit) as stop:
        run.main(run_args("--store-from", "earlier", "--conversations", "1"))
    assert stop.value.code == 75 and fake.searched == []


def test_beam_judge_reads_json_with_braces_and_retries_unreadable():
    assert judge.verdict_json('{"score": 1.0, "reason": "quotes `if x: {` from the code"}')["score"] == 1.0
    assert judge.verdict_json("```json\n{\"score\": 0.5}\n```") == {"score": 0.5}
    assert judge.verdict_json('Verdict: {"score": 0, "reason": "r"} end') == {"score": 0, "reason": "r"}
    assert judge.verdict_json("no verdict") is None

    replies = iter(["not json", '{"score": 0.5, "reason": "{partial}"}'])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=next(replies)))]))))
    j = object.__new__(judge.Judge)
    j.client, j.model, j.question_shown, j.stamp = client, "m", True, {}
    rec = j.rubric({"key": "k/r0", "prompt": "p", "item": 0, "rubric_item": "i", "meta": {}})
    assert rec["score"] == 0.5 and rec["attempts"] == 2

    verdicts = iter(["maybe", "unclear", "hmm"])                             # never a yes or no: NO, recorded as None
    client.chat.completions.create = lambda **kw: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=next(verdicts)))])
    j.same = judge.Judge.same.__get__(j)
    monkey_messages = judge.equivalence_messages
    judge.equivalence_messages = lambda item, line: [{"role": "user", "content": f"{item}|{line}"}]
    try:
        canon, matches, calls = judge.align(["A"], ["a line"], j.same)
    finally:
        judge.equivalence_messages = monkey_messages
    assert matches == [None] and calls == [[0, 0, None]] and canon == ["a line"]


def test_beam_empty_answer_scores_zero_with_tau_undefined():
    j = object.__new__(judge.Judge)
    j.stamp, j.same = {}, lambda item, line: False
    rec = j.order({"key": "k/order", "reference": ["A", "B", "C", "D", "E"], "response": "", "meta": {}})
    assert rec["tau_norm"] == 0.0 and rec["tau_defined"] is False and rec["calls"] == []
    assert rec["authors_split"]["tau_norm"] == pytest.approx(0.2113, abs=1e-4)   # the authors' split keeps one empty line


def test_beam_order_matches_the_authors_functions_from_the_checkout():
    """Run the authors' own align_with_llm and event_ordering_score (compute_metrics.py at b2da22e) beside the port,
    with one fake classifier, on random answers with blank, whitespace-only and repeated lines."""
    import ast as _ast
    import typing
    stats = pytest.importorskip("scipy.stats")
    src = BENCH / "data" / "beam" / "repo" / "src" / "evaluation" / "compute_metrics.py"
    if not src.exists():
        pytest.skip("BEAM checkout not fetched (scripts/get_beam.sh)")
    same = lambda reference, line: reference.lower() in line.lower()
    fns = [n for n in _ast.parse(src.read_text()).body
           if isinstance(n, _ast.FunctionDef) and n.name in ("align_with_llm", "event_ordering_score")]
    ns = {"kendalltau": stats.kendalltau, "List": typing.List, "Tuple": typing.Tuple,
          "llm_equivalence": lambda first_paragraph, second_paragraph, llm: same(first_paragraph, second_paragraph)}
    exec(compile(_ast.Module(body=fns, type_ignores=[]), str(src), "exec"), ns)

    def reply(**kw):
        user = kw["messages"][1]["content"]
        ref = user.split("First snippet: ", 1)[1].split(" \n\n", 1)[0]
        line = user.split("Second snippet: ", 1)[1].rstrip()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="YES" if same(ref, line) else "NO"))])

    j = judge.Judge(SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=reply))), "m", True)
    rng = random.Random(2)
    ref = ["alpha", "bravo", "charlie", "delta", "echo"]
    for _ in range(300):
        lines = [f"{rng.randint(1, 9)}. {w}" for w in rng.sample(ref, rng.randint(0, 5))]
        lines += rng.sample(["Here is the order:", "", "   ", "alpha again", "noise"], rng.randint(0, 4))
        rng.shuffle(lines)
        response = "\n".join(lines).strip()
        theirs = ns["event_ordering_score"](reference_list=ref, system_list=response.split("\n"), align_type="llm", llm=None)
        ours = j.order({"key": "k", "reference": ref, "response": response, "meta": {}})["authors_split"]
        assert {k: ours[k] for k in theirs} == pytest.approx(theirs)


def test_beam_t_quantiles_match_scipy():
    stats = pytest.importorskip("scipy.stats")
    for df in range(1, 21):
        if df in aggregate.T975_DF:
            assert aggregate.T975_DF[df] == pytest.approx(stats.t.ppf(0.975, df), abs=6e-4)
    xs = [0.1, 0.3, 0.2, 0.5, 0.4]
    m, se = sum(xs) / 5, stats.sem(xs)
    assert aggregate.t_interval(xs) == pytest.approx([m - stats.t.ppf(0.975, 4) * se, m + stats.t.ppf(0.975, 4) * se], abs=2e-4)


def test_beam_unfinished_judging_is_kept_out_of_the_tests_and_the_reference_family_keeps_m():
    convs = [str(i) for i in range(1, 7)]
    settings = {"answer_model": "m", "answer_prompt": "shared", "k": 50, "budget": 6000, "judge": "j", "question_shown": True}
    systems = {}
    for name, s in (("ref", 0.4), ("x", 0.8), ("y", 0.6), ("half", 0.9)):
        rows, rec = synthetic_system(convs, lambda c, a, s=s: s, lambda c, s=s: s)
        if name == "half":                                                   # three conversations never judged
            rec = [r for r in rec if int(r["question_key"].split("/")[0]) <= 3]
        systems[name] = ([name], rows, rec, settings)
    rep = aggregate.build(systems, {r["key"] for r in systems["ref"][1]}, reference="ref", family=["x", "y", "half", "absent"])
    assert rep["systems"]["half"]["incomplete"] == 30 and "half" not in rep["significance"]["systems_in_tests"]
    assert all("half" not in p["systems"] for p in rep["paired"] + rep["paired_by_ability"]) and len(rep["paired"]) == 3
    fam = rep["reference_family"]
    assert fam["m"] == 4 and [t["systems"][0] for t in fam["tests"]] == ["x", "y", "half", "absent"]
    by = {t["systems"][0]: t for t in fam["tests"]}
    assert by["half"]["tested"] is False and by["absent"]["conv_signflip_p_holm"] == 1.0
    assert by["x"]["conv_signflip_p"] == pytest.approx(2 / 2**6)
    assert by["x"]["conv_signflip_p_holm"] == pytest.approx(min(1.0, 4 * 2 / 2**6))   # m stays 4 with two untestable


def test_beam_aggregate_load_merges_shards_and_refuses_mixed_settings(beam_dir, monkeypatch):
    monkeypatch.setattr(run, "load_adapter", lambda *a: FakeAdapter())
    monkeypatch.setattr(aggregate, "RESULTS", beam_dir / "results" / "beam")
    for i, extra in ((0, ["--shard", "0", "--shards", "2"]), (1, ["--shard", "1", "--shards", "2"])):
        run.main(["--system", "rag", "--run-id", f"s{i}", "--budget", "200", *extra])
        judge.main([f"s{i}"])
    rows, records, settings = aggregate.load(["s0", "s1"])
    assert len(rows) == 30 and settings["k"] == 50 and settings["question_shown"] is False and settings["unjudged_runs"] == []
    with pytest.raises(SystemExit):                                          # the same questions twice
        aggregate.load(["s0", "s0"])
    run.main(["--system", "rag", "--run-id", "s2", "--budget", "300", "--conversations", "2"])
    with pytest.raises(SystemExit):                                          # another budget in one system
        aggregate.load(["s0", "s2"])


def test_beam_judge_error_cancels_queued_work_and_keeps_finished(tmp_path):
    import time

    def flaky(task):
        time.sleep(0.05)
        if task["key"] == "t1":
            raise RuntimeError("gateway down")
        return {"key": task["key"]}

    path = tmp_path / "judged.jsonl"
    with pytest.raises(RuntimeError):
        judge.run_tasks(flaky, [{"key": f"t{i}"} for i in range(8)], path, workers=1)
    kept = [r["key"] for r in judge.read_jsonl(path)]
    assert kept[0] == "t0" and "t1" not in kept and len(kept) <= 3          # queued tasks never ran


def test_beam_decisions_of_2026_10_10():
    """D113: the BEAM answer prompt adds one conflict rule to the shared prompt; only the two malformed turns are
    normalised, keeping every word; the known gold error is corrected; the judge hides the question by default."""
    import re
    from smbench.beam import data, judge
    from smbench.beam.prompts import ANSWER, BEAM_ANSWER, CONFLICT_RULE, answer_prompt
    assert BEAM_ANSWER.replace(CONFLICT_RULE, "") == ANSWER and CONFLICT_RULE in answer_prompt(["m"], "q?", "2024-03-15")
    normal = "def f():\n        return 1\n\n\n\n" + "x" * 30_000
    assert data.tidy(normal) == normal                              # long but not malformed: untouched
    bad = "Step one.\n" + " " * 40_000 + "\n" + "/\n" * 50 + "Step two."
    out = data.tidy(bad)
    assert len(out) < 100 and re.findall(r"\w+", out) == re.findall(r"\w+", bad)
    q = {"key": "1/temporal_reasoning/0"}
    assert "8 weeks" in data.GOLD_FIXES[q["key"]]["gold"]
    assert judge.main.__code__ is not None


class TooLong(FakeAdapter):
    """Fails one session the way a session longer than the model's context does (D141); `error` sets how."""
    def __init__(self, fail, error):
        super().__init__()
        self.fail, self.error = fail, error

    def ingest_session(self, s):
        if (s.conversation_id, s.index) == self.fail:
            self.ingested.append(("failed", s.conversation_id, s.index))
            raise self.error
        super().ingest_session(s)


def test_beam_session_longer_than_the_context_is_recorded_and_the_run_goes_on(beam_dir, monkeypatch):
    cause = RuntimeError("Error code: 500 - Response text: {\"error\":{\"message\":\"Input length (76346) exceeds model's "
                         "maximum context length (65536)\"}}")
    try:
        raise RuntimeError("LLM extraction failed") from cause                # Mem0 wraps the model's error
    except RuntimeError as e:
        error = e
    fake = TooLong(("beam-2", 2), error)
    monkeypatch.setattr(run, "load_adapter", lambda *a: fake)
    run.main(run_args("--conversations", "2"))
    assert fake.ingested == [("beam-2", 1), ("failed", "beam-2", 2), ("beam-2", 3)]
    state = json.loads((beam_dir / "results" / "beam" / "r" / "state.json").read_text())
    assert state["ingested"] == {"beam-2": [1, 3]}
    assert state["failed_sessions"]["beam-2"]["2"].startswith("Input length (76346) exceeds")
    summary = json.loads((beam_dir / "results" / "beam" / "r" / "summary.json").read_text())
    assert summary["answered"] == 10 and summary["failed_sessions"] == state["failed_sessions"]
    (beam_dir / "results" / "beam" / "r" / "answers.jsonl").unlink()         # a resumed run does not send it again
    run.main(run_args("--conversations", "2"))
    assert fake.ingested.count(("failed", "beam-2", 2)) == 1


def test_beam_other_ingest_errors_still_stop_the_run(beam_dir, monkeypatch):
    outage = RuntimeError("Error code: 503 - {'error': {'code': 'cluster_under_maintenance'}}")
    monkeypatch.setattr(run, "load_adapter", lambda *a: TooLong(("beam-2", 2), outage))
    with pytest.raises(RuntimeError, match="cluster_under_maintenance"):
        run.main(run_args("--conversations", "2"))


def test_beam_context_failure_evidence():
    long = SimpleNamespace(index=2, turns=[SimpleNamespace(text="x" * 200_000)])
    short = SimpleNamespace(index=2, turns=[SimpleNamespace(text="x" * 1_000)])
    empty = RuntimeError("Final response could not be parsed as operations after 4 iterations (failure_kind=empty_response)")
    assert run.context_failure("openviking", "beam-5", long, empty).startswith("failure_kind=empty_response on a session of 200,000")
    assert run.context_failure("openviking", "beam-5", short, empty) is None   # a short session cannot run out of room
    settled = RuntimeError("OpenViking extraction failed for beam-12-s3 after 2 retries: committed earlier, but no memories "
                           "were extracted (no LLM tokens spent)")
    known = SimpleNamespace(index=3, turns=[])
    assert "97803" in run.context_failure("openviking", "beam-12", known, settled)
    assert run.context_failure("openviking", "beam-13", known, settled) is None   # not established: still stops the run
    refused = RuntimeError("OpenViking extraction failed for beam-18-s1 after 2 retries: Error code: 500 - {'error': {'code': "
                           "'internal_endpoint_error', 'message': '\\n Traceback (most recent call last):\\n   File \"/home/openinference")
    assert run.context_failure("openviking", "beam-18", long, refused).startswith("internal_endpoint_error on a session of 200,000")
    assert run.context_failure("openviking", "beam-18", short, refused) is None  # a short session: not the context
    assert "83900" in run.context_failure("openviking", "beam-18", SimpleNamespace(index=1, turns=[]), settled)


def test_beam_aggregate_drops_skipped_conversations_for_every_system():
    """D133: conversations 1 and 2 leave every system's answers and judgements before scoring, so systems that never
    answered them are not counted as missing questions."""
    from smbench.beam import aggregate
    rows = [{"conversation_id": c, "key": f"{c}/abstention/0"} for c in ("1", "2", "3")]
    recs = [{"conversation_id": c, "kind": "rubric"} for c in ("1", "3")]
    out = aggregate.drop_conversations({"rag": (["r"], rows, recs, {}), "mem0": (["m"], rows[2:], recs[1:], {})}, {"1", "2"})
    assert [r["conversation_id"] for r in out["rag"][1]] == ["3"] and [r["conversation_id"] for r in out["rag"][2]] == ["3"]
    assert out["mem0"][1] == rows[2:]
