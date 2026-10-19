"""Fairness mechanics shared by the systems (no LLM, no servers): equal text budgets, rag-plus windows,
LongMemEval session order, judge parsing, and OpenViking's resume after a failed extraction."""

import pytest

from smbench.adapters import fit_budget
from smbench.adapters.rag import merge_windows


def test_fit_budget_fills_exactly_and_never_over():
    items = ["a" * 1900, "b" * 1900, "c" * 1900]                   # EverOS-sized episodes
    out = fit_budget(items, 3300)
    assert sum(map(len, out)) <= 3300 and sum(map(len, out)) >= 3300 - 1
    assert out[0] == items[0] and out[1].endswith("…") and len(out) == 2


def test_fit_budget_small_items_whole_and_large_first_item_truncated():
    assert fit_budget(["x" * 100] * 5, 3300) == ["x" * 100] * 5          # under budget: all whole
    out = fit_budget(["word " * 2000], 3300)                            # one item larger than the budget
    assert len(out) == 1 and len(out[0]) <= 3300 and out[0].endswith("…")


def test_fit_budget_cuts_at_a_word_and_skips_a_sliver():
    out = fit_budget(["one two three four five six seven eight nine ten"], 30)
    assert out[0].endswith("…") and " " not in out[0][-2:] and len(out[0]) <= 30
    assert fit_budget(["a" * 3200, "b" * 500], 3300) == ["a" * 3200]      # 100 chars left: below min_tail


def test_rebudget_counts_a_truncated_last_item_as_cut():
    from smbench.locomo.rebudget import cut
    items = ["a" * 1000, "b" * 1000, "c" * 1000]
    kept = cut(items, 2500, None)
    assert len(kept) == 3 and kept != items                 # same count, last one truncated: re-answered, not reused
    assert cut(items, 5000, None) == items                  # under budget: unchanged, earlier answer reused


def test_merge_windows_bridges_and_never_repeats_a_turn():
    # hits at turns 2 and 6 give windows 1-3 and 5-7; a hit at 4 (window 3-5) touches both
    windows = merge_windows([(1, 2), (1, 6), (1, 4)], 1)
    assert windows == [(1, 1, 7)]
    turns = [(s, t) for s, lo, hi in merge_windows([(1, 2), (2, 2), (1, 6), (1, 4), (2, 3)], 1) for t in range(lo, hi + 1)]
    assert len(turns) == len(set(turns))


def test_merge_windows_keeps_rank_order_and_sessions_apart():
    assert merge_windows([(3, 10), (1, 0), (3, 12)], 1) == [(3, 9, 13), (1, -1, 1)]
    assert merge_windows([(1, 5), (2, 5)], 1) == [(1, 4, 6), (2, 4, 6)]


class FakeHybridStore:
    def __init__(self, turns, hits):
        self.turns, self.hits = turns, hits

    def search(self, collection, query, candidates, k):
        return [(1.0, self.turns[h]) for h in self.hits][:k]

    def all(self, collection):
        return list(self.turns.values())


def test_rag_plus_clips_neighbours_never_the_hit():
    import threading
    from smbench.adapters.rag import RagPlusAdapter
    turns = {(1, t): {"session": 1, "turn": t, "said": "2023-05-01", "text": f"T{t}: " + "word " * 300} for t in range(5)}
    a = RagPlusAdapter.__new__(RagPlusAdapter)
    a.store, a._turns, a._lock = FakeHybridStore(turns, [(1, 2)]), {}, threading.Lock()
    [m] = a.search("c", "q", 20)
    before, hit, after = m.text.split("\n")
    assert hit == turns[(1, 2)]["text"]                                  # the hit whole
    assert len(before) <= a.NEIGHBOUR_CHARS and before.endswith("…") and len(after) <= a.NEIGHBOUR_CHARS
    a.store = FakeHybridStore(turns, [(1, 1), (1, 2)])                   # adjacent hits: both whole
    [m] = a.search("c", "q", 20)
    assert m.text.split("\n")[1:3] == [turns[(1, 1)]["text"], turns[(1, 2)]["text"]]


def test_rag_plus_hits_scale_with_k():
    import threading
    from smbench.adapters.rag import RagPlusAdapter
    turns = {(s, 0): {"session": s, "turn": 0, "said": "d", "text": f"S{s}"} for s in range(60)}
    a = RagPlusAdapter.__new__(RagPlusAdapter)
    a.store, a._turns, a._lock = FakeHybridStore(turns, list(turns)), {}, threading.Lock()
    assert len(a.search("c", "q", 20)) == 10 and len(a.search("c", "q", 50)) == 25


def test_rag_plus_sees_turns_ingested_after_a_search():
    """D123: HaluMem asks questions between sessions; rag-plus's turn index, built at the first search, missed every
    later session, so hits there returned nothing (1,293 of 3,467 HaluMem questions had no context)."""
    import threading
    from datetime import datetime
    from smbench.adapters import Session, Turn
    from smbench.adapters.rag import RagPlusAdapter

    class GrowingStore(FakeHybridStore):
        def add(self, collection, items):
            self.turns.update({(it["session"], it["turn"]): it for it in items})

    a = RagPlusAdapter.__new__(RagPlusAdapter)
    a.store, a._turns, a._lock = GrowingStore({}, []), {}, threading.Lock()
    session = lambda i: Session("u", i, datetime(2025, 1, i), "", ("User", "Assistant"), [Turn("User", f"said in {i}", f"s{i}:0")])
    a.ingest_session(session(1))
    a.store.hits = [(1, 0)]
    assert [m.text for m in a.search("u", "q", 20)] == ["User: said in 1"]
    a.ingest_session(session(2))                                         # after a search, as on HaluMem
    a.store.hits = [(2, 0)]
    assert [m.text for m in a.search("u", "q", 20)] == ["User: said in 2"]


def test_hindsight_gets_the_question_date():
    from datetime import datetime
    from types import SimpleNamespace
    from smbench.adapters.hindsight import HindsightAdapter
    seen = {}
    import threading
    a = HindsightAdapter.__new__(HindsightAdapter)
    a._local = threading.local()
    a._local.client = SimpleNamespace(recall=lambda **kw: seen.update(kw) or SimpleNamespace(results=[]))
    a._bank = lambda cid: cid
    a.search("q1", "when?", 50, as_of=datetime(2023, 5, 20, 2, 21))
    assert seen["query_timestamp"] == "2023-05-20T02:21:00"
    a.search("q1", "when?", 50)
    assert seen["query_timestamp"] is None


def _item(dates, sids=None):
    return {"question_id": "q1", "haystack_dates": dates, "haystack_session_ids": sids or [f"s{i}" for i in range(len(dates))],
            "haystack_sessions": [[{"role": "user", "content": f"file position {i}"}, {"role": "assistant", "content": "ok"}]
                                  for i, d in enumerate(dates)]}


def test_longmemeval_sessions_sorted_by_date_with_unique_keys():
    from smbench.longmemeval.data import sessions
    dates = ["2023/05/20 (Sat) 02:21", "2023/05/01 (Mon) 09:00", "2023/05/20 (Sat) 02:21", "2023/04/30 (Sun) 23:59"]
    out = sessions(_item(dates, sids=["a", "b", "a", "c"]))                 # "a" repeats, as in 13 histories
    assert [s.turns[0].text for s in out] == ["file position 3", "file position 1", "file position 0", "file position 2"]
    # (positions 0 and 2 share a date: the tie keeps file order)
    assert [s.index for s in out] == [1, 2, 3, 4]
    keys = [t.dia_id for s in out for t in s.turns]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("reply, verdict", [
    ("yes", True), ("No.", False), ("Yes. The response contains the answer; no more is needed.", True),
    ("no, the response does not say yes to the right question", False), ("", None), ("unclear", None)])
def test_yes_no_reads_the_first_verdict(reply, verdict):
    from smbench.longmemeval.run import yes_no
    assert yes_no(reply) is verdict


def test_store_from_answers_only_questions_its_source_finished(tmp_path, monkeypatch):
    """D118: a no-date or summary pass started while its source run was paused answered from stores that did not exist
    yet ("0 chars retrieved"). It now answers only what the source has finished, and ends incomplete (75) otherwise."""
    import json
    import sys
    from pathlib import Path
    from smbench.longmemeval import run

    asked = []

    class FakeRunner:
        def __init__(self, args):
            self.out = Path("results/longmemeval") / args.run_id
            self.out.mkdir(parents=True, exist_ok=True)

        def finalize(self, qid):
            pass

        def ask(self, item):
            asked.append(item["question_id"])
            return {"question_id": item["question_id"], "correct": True, "retrieved_chars": 10}

        def summary(self):
            return {"scores": {}}

    def main(run_id):
        monkeypatch.setattr(sys, "argv", ["run", "--system", "rag", "--run-id", run_id, "--subset", "x", "--store-from", "src-s0"])
        run.main()

    monkeypatch.chdir(tmp_path)
    source = tmp_path / "results/longmemeval/src-s0"
    source.mkdir(parents=True)
    (source / "answers.jsonl").write_text(json.dumps({"question_id": "a"}) + "\n")
    monkeypatch.setattr(run, "Runner", FakeRunner)
    monkeypatch.setattr(run.data, "load_subset", lambda path: [{"question_id": q, "question_type": "t"} for q in "abc"])
    with pytest.raises(SystemExit) as stop:                                # source paused after "a": "b", "c" wait
        main("dep-s0")
    assert stop.value.code == 75 and asked == ["a"]
    (source / "answers.jsonl").write_text("".join(json.dumps({"question_id": q}) + "\n" for q in "abc"))
    main("dep-s0")                                                         # source finished: the rest, and a clean end
    assert asked == ["a", "b", "c"]
    (tmp_path / "results/jobs").mkdir(parents=True)
    (tmp_path / "results/jobs/pause-longmemeval").touch()
    with pytest.raises(SystemExit) as stop:                                # a pause stops it before answering
        main("dep2-s0")
    assert stop.value.code == 75 and asked == ["a", "b", "c"]


def test_skip_questions_leaves_redone_questions_alone(tmp_path, monkeypatch):
    """D118: questions damaged by the endpoint outage are redone in fresh stores; the main run and its store-from
    passes skip them (neither ingested nor answered, nor counted as unfinished)."""
    import json
    import sys
    from pathlib import Path
    from smbench.longmemeval import run

    asked = []

    class FakeRunner:
        def __init__(self, args):
            self.out = Path("results/longmemeval") / args.run_id
            self.out.mkdir(parents=True, exist_ok=True)

        def ingest(self, item):
            pass

        def finalize(self, qid):
            pass

        def ask(self, item):
            asked.append(item["question_id"])
            return {"question_id": item["question_id"], "correct": True, "retrieved_chars": 10}

        def summary(self):
            return {"scores": {}}

    monkeypatch.chdir(tmp_path)
    (tmp_path / "skip.json").write_text(json.dumps({"rag": ["b"], "mem0": ["a"]}))
    source = tmp_path / "results/longmemeval/src-s0"
    source.mkdir(parents=True)
    (source / "answers.jsonl").write_text("".join(json.dumps({"question_id": q}) + "\n" for q in "ac"))
    monkeypatch.setattr(run, "Runner", FakeRunner)
    monkeypatch.setattr(run.data, "load_subset", lambda path: [{"question_id": q, "question_type": "t"} for q in "abc"])
    monkeypatch.setattr(sys, "argv", ["run", "--system", "rag", "--run-id", "main-s0", "--subset", "x", "--skip-questions", "skip.json"])
    run.main()
    assert asked == ["a", "c"]
    monkeypatch.setattr(sys, "argv", ["run", "--system", "rag", "--run-id", "dep-s0", "--subset", "x", "--skip-questions", "skip.json",
                                      "--store-from", "src-s0"])
    run.main()                                                             # "b" is neither required nor answered
    assert asked == ["a", "c", "a", "c"]


class FakeOpenViking:
    """Just enough of OpenViking's HTTP API for `OpenVikingClient.store`'s resume logic."""

    def __init__(self, sessions, running=0, fail_record=False):
        self.sessions = sessions                                           # id -> session record
        self.posted = []
        self.running, self.fail_record = running, fail_record              # task-list polls that show "running"

    def __call__(self, method, path, body=None):
        if path == "/api/v1/sessions" and method == "POST":
            self.sessions.setdefault(body["session_id"], {"commit_count": 0})
            return {}
        if path.startswith("/api/v1/tasks?"):
            if self.running:
                self.running -= 1
                if not self.running:                                       # the earlier commit finishes
                    for r in self.sessions.values():
                        r["llm_token_usage"] = {"prompt_tokens": 900}
                return [{"status": "running"}]
            if self.fail_record:
                import urllib.error
                raise urllib.error.HTTPError(path, 500, "boom", {}, None)
            return []
        if path.startswith("/api/v1/sessions/") and method == "GET":
            return self.sessions[path.rsplit("/", 1)[1]]
        if path.endswith("/messages/batch"):
            return {}
        if path.endswith("/commit"):
            sid = path.split("/")[-2]
            self.posted.append(sid)
            self.sessions[sid] = {"commit_count": 1, "llm_token_usage": {"prompt_tokens": 500}}
            return {"task_id": sid}
        if path.startswith("/api/v1/tasks/"):
            return {"status": "completed"}
        raise AssertionError(path)


def test_openviking_resume_retries_a_session_whose_extraction_failed():
    from smbench.adapters.openviking import OpenVikingClient
    ov = OpenVikingClient("http://fake", "u")
    ov.call = FakeOpenViking({"c-s1": {"commit_count": 1, "llm_token_usage": {"prompt_tokens": 0}},     # failed earlier
                              "c-s2": {"commit_count": 1, "llm_token_usage": {"prompt_tokens": 800}}})  # extracted
    assert ov.store("c-s2", "c", [("hi", "2023-01-01T00:00:00")], backoff=0)["status"] == "already committed"
    assert ov.store("c-s1", "c", [("hi", "2023-01-01T00:00:00")], backoff=0)["status"] == "completed"
    assert ov.call.posted == ["c-s1-retry1"]                                # re-sent under a new ID, once
    assert ov.store("c-s1", "c", [("hi", "2023-01-01T00:00:00")], backoff=0)["status"] == "already committed"
    assert ov.call.posted == ["c-s1-retry1"]                                # a second restart re-sends nothing


def test_openviking_resume_waits_for_a_commit_still_running(monkeypatch):
    import time
    from smbench.adapters.openviking import OpenVikingClient
    monkeypatch.setattr(time, "sleep", lambda s: None)
    ov = OpenVikingClient("http://fake", "u")
    ov.call = FakeOpenViking({"c-s1": {"commit_count": 1, "llm_token_usage": {"prompt_tokens": 0}}}, running=3)
    assert ov.store("c-s1", "c", [("hi", "2023-01-01T00:00:00")], backoff=0)["status"] == "already committed"
    assert ov.call.posted == []                                             # finished with tokens: not re-sent


def test_openviking_resume_error_raises_instead_of_resending():
    import urllib.error
    from smbench.adapters.openviking import OpenVikingClient
    ov = OpenVikingClient("http://fake", "u")
    ov.call = FakeOpenViking({"c-s1": {"commit_count": 1, "llm_token_usage": {"prompt_tokens": 800}}}, fail_record=True)
    with pytest.raises(urllib.error.HTTPError):
        ov.store("c-s1", "c", [("hi", "2023-01-01T00:00:00")], backoff=0)
    assert ov.call.posted == []


def test_rag_rerank_returns_turns_not_windows():
    import threading
    from smbench.adapters.rag import RagRerankAdapter
    turns = {(1, t): {"session": 1, "turn": t, "said": "d", "text": f"T{t}"} for t in range(6)}
    a = RagRerankAdapter.__new__(RagRerankAdapter)
    a.store, a._turns, a._lock = FakeHybridStore(turns, [(1, 3), (1, 4), (1, 0)]), {}, threading.Lock()
    assert [m.text for m in a.search("c", "q", 20)] == ["T3", "T4", "T0"]       # adjacent hits stay separate items


def test_content_len_ignores_only_the_date_prefix():
    from smbench.adapters import content_len
    assert content_len("[said 1 May 2023; event May 2023] Mel adopted a dog") == len("Mel adopted a dog")
    assert content_len("[said 1 May 2023] A: hi\nB: [not a prefix] hello") == len("A: hi\nB: [not a prefix] hello")
    assert content_len("no prefix here") == len("no prefix here")


def test_fit_budget_by_content_gives_small_items_their_prefix_back():
    from smbench.adapters import content_len
    facts = [f"[said {d} May 2023] " + "x" * 80 for d in range(1, 40)]      # ~19% of each item is prefix
    by_chars, by_content = fit_budget(facts, 2000), fit_budget(facts, 2000, size=content_len)
    assert sum(map(len, by_chars)) <= 2000 and sum(map(content_len, by_content)) <= 2000
    assert len(by_content) > len(by_chars)                                    # more facts fit
    assert sum(map(content_len, by_content)) >= 2000 - 1 - 80                 # filled to the budget
    assert by_content[-1].startswith("[said")                               # a truncated item keeps its date
    odd = fit_budget(facts, 2050, size=content_len)                         # 50 characters of room: below min_tail
    assert len(odd) == 25 and not odd[-1].endswith("…")
    big = [f"[said {d} May 2023] " + "word " * 100 for d in range(1, 5)]    # 500 content characters each
    cut_one = fit_budget(big, 1300, size=content_len)                       # 2 whole, 300 of room: third truncated
    assert len(cut_one) == 3 and cut_one[-1].endswith("…") and cut_one[-1].startswith("[said")
    assert 1250 <= sum(map(content_len, cut_one)) <= 1300


def test_falda_tenant_names_are_valid_and_distinct():
    import re
    from smbench.adapters.falda import tenant_name
    ok = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,127}$")
    a, b = tenant_name("Fair-2026-10-04-falda-conv-26", "conv-26"), tenant_name("fair-2026-10-04-falda-conv-30", "conv-30")
    assert ok.match(a) and ok.match(b) and a != b and a == a.lower()
    long = tenant_name("x" * 200, "q1")
    assert ok.match(long) and len(long) <= 128


def test_falda_said_renders_one_date_or_a_range():
    from datetime import datetime
    from smbench.adapters.falda import said
    assert said([]) is None
    assert said([datetime(2023, 5, 8, 13), datetime(2023, 5, 8, 18)]) == "8 May 2023"
    assert said([datetime(2023, 6, 9), datetime(2023, 5, 8)]) == "8 May 2023 to 9 June 2023"


def test_falda_pass_events_read_from_the_log(tmp_path):
    import json
    from smbench.adapters.falda import episode_id, passes_reported
    log = tmp_path / "falda.log"
    log.write_text("boot line\n" + json.dumps({"event": "distill.pass", "store_key": "a:self", "status": "done", "turns": 20}) + "\n")
    offset = log.stat().st_size
    with log.open("a") as f:
        f.write(json.dumps({"event": "distill.pass", "store_key": "b:self", "status": "done", "turns": 7}) + "\n")
        f.write(json.dumps({"event": "distill.pass", "store_key": "a:self", "status": "done", "turns": 0}) + "\n")
    assert [e["turns"] for e in passes_reported(log, "a:self", 0)] == [20, 0]
    assert [e["turns"] for e in passes_reported(log, "a:self", offset)] == [0]
    assert episode_id("conv-26-s1").startswith("episode:") and len(episode_id("conv-26-s1")) == len("episode:") + 24


def test_lme_pairs_count_disagreements_and_holm_adjusts():
    from smbench.longmemeval.aggregate import holm, paired
    row = lambda q, ok: {"question_id": q, "correct": ok}
    a = [row("q1", True), row("q2", True), row("q3", False), row("q4", None)]     # unjudged counts as wrong
    b = [row("q1", True), row("q2", False), row("q3", True), row("q4", True), row("q5", True)]
    p = paired(a, b, resamples=200)
    assert (p["n"], p["only_first_correct"], p["only_second_correct"], p["diff"]) == (4, 1, 2, -0.25)
    pairs = [{"mcnemar_p": 0.01}, {"mcnemar_p": 0.04}, {"mcnemar_p": 0.03}]
    holm(pairs)
    assert [x["mcnemar_p_holm"] for x in pairs] == [0.03, 0.06, 0.06]             # 3×0.01, max(2×0.03, ·), max(1×0.04, 0.06)


class _FakeFalda:
    """A FALDA server reduced to its distillation queue: each job ends with the next outcome in `script`
    ("dead", or a number of turns), logging a distill.pass event as the server does."""

    def __init__(self, log, script):
        from smbench.adapters.falda import FaldaClient
        self.client, self.script, self.n = FaldaClient("http://falda.invalid", log), list(script), 0
        self.client.call = self.call

    def call(self, tenant, path, body):
        import json
        if path == "/distill":
            self.n += 1
            return {"job_id": f"job-{self.n}"}
        outcome = self.script.pop(0)
        if outcome == "dead":
            return {"status": "dead", "error": "invalid candidate fields: {\"type\":\"solution\"}"}
        with self.client.log.open("a") as f:
            f.write(json.dumps({"event": "distill.pass", "store_key": f"{tenant}:self", "status": "done", "turns": outcome}) + "\n")
        return {"status": "done"}


def test_falda_asks_again_after_a_dead_job_then_finishes(tmp_path):
    log = tmp_path / "falda.log"
    log.write_text("")
    fake = _FakeFalda(log, [20, "dead", 20, 7, 0])
    assert fake.client.distill_all("t") == {"passes": 4, "turns": 47, "failed": 0, "dead": 1, "stalled": False}


def test_falda_store_left_stalled_after_repeated_dead_jobs(tmp_path):
    log = tmp_path / "falda.log"
    log.write_text("")
    fake = _FakeFalda(log, [20, "dead", "dead", 20])
    assert fake.client.distill_all("t", max_dead=2) == {"passes": 1, "turns": 20, "failed": 0, "dead": 2, "stalled": True}
    assert fake.script == [20]                                   # stopped asking


def test_rebudget_renders_a_said_range_as_one_end():
    from smbench.locomo.rebudget import one_date
    items = ["[said 20 January 2023 to 9 July 2023] Jon lost his job.", "[said 8 May 2023] Caroline went.",
             "[said 1 May 2023 to 3 May 2023; event 2 May 2023] Both.", "no prefix"]
    assert one_date(items, "first") == ["[said 20 January 2023] Jon lost his job.", "[said 8 May 2023] Caroline went.",
                                        "[said 1 May 2023; event 2 May 2023] Both.", "no prefix"]
    assert one_date(items, "last")[0] == "[said 9 July 2023] Jon lost his job."
    assert one_date(items, None) == items


def test_falda_distils_each_session_before_the_next(tmp_path, monkeypatch):
    """Every other system extracts one session at a time; FALDA's sweep would too, sessions being days apart (D76)."""
    from datetime import datetime
    from smbench.adapters import Session, Turn
    from smbench.adapters.falda import FaldaAdapter
    log = tmp_path / "falda.log"
    log.write_text("")
    monkeypatch.setenv("SMBENCH_FALDA_SERVERS", f"http://falda.invalid|{log}")
    monkeypatch.chdir(tmp_path)
    a = FaldaAdapter("run")
    fake = _FakeFalda(log, [3, 0, 2, 0, 0])                      # session 1: 3 turns then none; session 2: 2 then none; finalize: none
    a.servers, calls, distil = [fake.client], [], fake.call
    fake.client.call = lambda tenant, path, body: calls.append(path) or ({} if path == "/stream/add" else distil(tenant, path, body))
    for i, n in enumerate((3, 2)):
        a.ingest_session(Session("c1", i + 1, datetime(2023, 5, 8 + i), "", ("A", "B"), [Turn("A", f"t{j}", f"D{i}:{j}") for j in range(n)]))
    a.finalize("c1")
    adds = [i for i, c in enumerate(calls) if c == "/stream/add"]
    assert len(adds) == 2 and "/distill" in calls[adds[0]:adds[1]]   # distilled between the two sessions
    assert a.reports["c1"] == {"passes": 5, "turns": 5, "failed": 0, "dead": 0, "stalled": False, "stalls": 0, "failed_reasks": 0}


def _falda_sessions(tmp_path, monkeypatch, script, n, env):
    """Ingest n one-turn sessions (each followed by finalize, as the HaluMem runner does) against a fake FALDA."""
    from datetime import datetime
    from smbench.adapters import Session, Turn
    from smbench.adapters.falda import FaldaAdapter
    log = tmp_path / "falda.log"
    log.write_text("")
    monkeypatch.setenv("SMBENCH_FALDA_SERVERS", f"http://falda.invalid|{log}")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)
    a = FaldaAdapter("run")
    fake = _FakeFalda(log, script)
    a.servers, distil, asks = [fake.client], fake.call, []
    fake.client.call = lambda tenant, path, body: {} if path == "/stream/add" else (asks.append(path) if path == "/distill" else None) or distil(tenant, path, body)
    for i in range(n):
        a.ingest_session(Session("c1", i + 1, datetime(2023, 5, 8 + i), "", ("A", "B"), [Turn("A", "t", f"D{i}:0")]))
        a.finalize("c1")
    return a.reports["c1"], fake.script, len(asks)


@pytest.mark.parametrize("reask", [False, True])
def test_falda_stalled_store_asked_again_once_per_session_only_with_reask(tmp_path, monkeypatch, reask):
    """D69 by default: a store whose window died twice is not asked again. With SMBENCH_FALDA_REASK=session it is asked
    again once per new session, not again at that session's finalize (D103, D106)."""
    env = {"SMBENCH_FALDA_REASK": "session"} if reask else {}
    report, left, asks = _falda_sessions(tmp_path, monkeypatch, ["dead", "dead", 5, 0, 0], 2, env)
    if reask:
        # session 1: two dead jobs, then finalize does not ask; session 2: the re-ask passes (5 turns, then none); finalize: none
        assert report == {"passes": 3, "turns": 5, "failed": 0, "dead": 2, "stalled": False, "stalls": 1, "failed_reasks": 0}
        assert left == [] and asks == 5
    else:
        assert report == {"passes": 0, "turns": 0, "failed": 0, "dead": 2, "stalled": True, "stalls": 1}
        assert left == [5, 0, 0] and asks == 2                       # never asked again


def test_falda_reask_gives_up_after_the_limit(tmp_path, monkeypatch):
    """A window that keeps dying is asked again at most SMBENCH_FALDA_REASK_LIMIT sessions in a row (D106)."""
    env = {"SMBENCH_FALDA_REASK": "session", "SMBENCH_FALDA_REASK_LIMIT": "2"}
    report, left, asks = _falda_sessions(tmp_path, monkeypatch, ["dead"] * 6 + [9, 0], 5, env)
    assert report["stalled"] and report["failed_reasks"] == 2 and report["dead"] == 6
    assert left == [9, 0] and asks == 6                              # sessions 1-3 asked (2 jobs each); 4-5 not


def test_halumem_extraction_is_what_a_session_added():
    from smbench.halumem.run import new_items
    assert new_items(["a", "b"], ["a", "b", "c"]) == ["c"]
    assert new_items(["a", "a"], ["a", "a", "a", "b"]) == ["a", "b"]           # duplicates counted
    assert new_items(["a", "b"], ["a", "b2"]) == ["b2"]                        # a rewritten memory counts as extracted


def test_halumem_metrics_follow_the_authors_definitions():
    from smbench.halumem.aggregate import score
    rec = lambda kind, **kw: {"kind": kind, **kw}
    records = [
        rec("integrity", memory_source="system", importance=1.0, verdict={"score": 2}),
        rec("integrity", memory_source="system", importance=0.5, verdict={"score": 1}),
        rec("integrity", memory_source="interference", importance=0.5, verdict={"score": 0}),
        rec("accuracy", verdict={"accuracy_score": 2, "is_included_in_golden_memories": "true"}),
        rec("accuracy", verdict={"accuracy_score": 0, "is_included_in_golden_memories": "false"}),
        rec("update", verdict={"evaluation_result": "Correct"}),
        rec("question", question_type="Basic Fact Recall", verdict={"evaluation_result": "Hallucination"}),
    ]
    s = score(records)
    assert s["extraction"]["recall(all)"] == 0.5                       # only score 2 counts as captured
    assert s["extraction"]["weighted_recall(all)"] == round((1.0 + 0.25) / 1.5, 4)
    assert s["extraction"]["interference_accuracy(all)"] == 1.0          # the planted false memory was not stored
    assert s["extraction"]["target_accuracy(all)"] == 1.0 and s["extraction"]["weighted_accuracy(all)"] == 0.5
    assert s["update"]["correct(all)"] == 1.0 and s["question_answering"]["hallucination(all)"] == 1.0


def test_halumem_judge_reply_parsing():
    from smbench.halumem.prompts import json_reply
    assert json_reply('Sure.\n```json\n{"score": "2", "reasoning": "x {y}"}\n```') == {"score": "2", "reasoning": "x {y}"}
    assert json_reply("no json here") is None
    assert json_reply('```json\n{"score": "2", "reasoning": "the user said {x} and }"}\n```') == {"score": "2", "reasoning": "the user said {x} and }"}


def test_openviking_memories_keep_their_subject_and_leave_out_chat_logs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from smbench.adapters.openviking import OpenVikingAdapter
    mem = tmp_path / "data" / "viking" / "smbench" / "user" / "u" / "peers" / "c1" / "memories"
    (mem / "entities" / "person").mkdir(parents=True)
    (mem / "preferences" / "ann lee").mkdir(parents=True)
    (mem / "events" / "2025" / "09" / "04").mkdir(parents=True)
    (mem / "profile.md").write_text("# Ann Lee\n- Born 1997-05-11\n- Lives in Albi\n\n<!-- MEMORY_FIELDS\n{}\n-->\n")
    (mem / "entities" / "person" / "father.md").write_text(
        "# Father\nFather was born in 1968.\n\n## Description\n- Born 1968\n\n## Relations\n- Parent of Ann Lee\n")
    (mem / "preferences" / "ann lee" / "music.md").write_text("- Likes jazz\n")
    (mem / "events" / "2025" / "09" / "04" / "trip.md").write_text(
        "# Summary\nOn 2025-09-04, Ann Lee planned a trip.\n# 2025-09-04 (Thursday) ChatLog:\n**c1**: User: I plan a trip.\n")
    (mem / ".overview.md").write_text("an overview, not a memory")
    monkeypatch.setenv("OPENVIKING_WORKSPACE", str(tmp_path))
    a = object.__new__(OpenVikingAdapter)
    a.ov, a.roles = SimpleNamespace(user="u"), False
    assert sorted(a.memories("c1")) == sorted([
        "Ann Lee: Born 1997-05-11", "Ann Lee: Lives in Albi", "Father: Born 1968", "Father: Parent of Ann Lee",
        "ann lee, music: Likes jazz", "On 2025-09-04, Ann Lee planned a trip."])


def test_halumem_resume_takes_extraction_against_the_saved_listing_and_pauses_cleanly(tmp_path, monkeypatch):
    """D106: a session interrupted after the store took memories must count them on resume, and a pause file stops a
    runner before its next session."""
    import argparse
    import json
    from smbench.halumem import run as hrun

    class Fake:
        def __init__(self):
            self.store = []
        def ingest_session(self, s):
            self.store.append(f"fact from session {s.index}")
        def finalize(self, cid):
            pass
        def memories(self, cid):
            return list(self.store)
        def search(self, cid, query, k):
            return []
        def finalize_report(self, cid):
            return {"operations": {}}
        def describe(self):
            return {}

    fake = Fake()
    monkeypatch.setattr(hrun, "load_adapter", lambda *a: fake)
    monkeypatch.chdir(tmp_path)
    sess = lambda i: {"start_time": f"Sep 0{i}, 2025, 10:00:00", "end_time": f"Sep 0{i}, 2025, 11:00:00",
                      "dialogue": [{"role": "user", "content": "hi"}], "memory_points": [], "questions": []}
    user = {"uuid": "u1", "sessions": [sess(1), sess(2), sess(3)]}
    args = argparse.Namespace(system="fake", run_id="r", k=50, budget=6000, gateway="http://x.invalid/v1", model="m")
    (tmp_path / "results" / "jobs").mkdir(parents=True)
    pause = tmp_path / "results" / "jobs" / "pause-halumem-fake"

    runner = hrun.Runner(args)
    sessions = hrun.data.sessions(user)
    monkeypatch.setattr(hrun.data, "sessions", lambda u: sessions[:1])          # stop after session 1
    runner.user(user)
    fake.store.append("stored by an interrupted session 2")                       # then the process died mid-session
    monkeypatch.setattr(hrun.data, "sessions", lambda u: sessions)
    pause.write_text("")
    with pytest.raises(SystemExit) as stop:
        hrun.Runner(args).user(user)
    assert stop.value.code == 75
    pause.unlink()
    hrun.Runner(args).user(user)
    rows = [json.loads(l) for l in (tmp_path / "results" / "halumem" / "r" / "sessions.jsonl").read_text().splitlines()]
    assert [r["session"] for r in rows] == [1, 2, 3]
    assert rows[1]["extracted_memories"] == ["stored by an interrupted session 2", "fact from session 2"]


def test_openviking_summary_render_drops_the_chat_log(monkeypatch):
    """SMBENCH_OV_RENDER=summary shows an event as its summary, as OpenViking's own context assembler does first (D106)."""
    from smbench.adapters.openviking import to_memory
    hit = {"uri": "viking://user/u/peers/c/memories/events/2023/05/24/run.md",
           "content": "# Summary\nUser ran a 5K in 32 minutes.\n# 2023-05-24 (Wednesday) ChatLog:\n**c**: User: I ran a 5K."}
    assert "ChatLog" in to_memory(hit).text
    monkeypatch.setenv("SMBENCH_OV_RENDER", "summary")
    m = to_memory(hit)
    assert m.text == "User ran a 5K in 32 minutes." and m.said is not None
    assert to_memory({"uri": "viking://x/profile.md", "content": "# Ann\n- Born 1997"}).text == "# Ann\n- Born 1997"


@pytest.mark.parametrize("defer", [True, False])
def test_locomo_defer_judge_keeps_the_answer_unlabelled(defer):
    """With --defer-judge a judge outage leaves the answer unlabelled (for --rejudge); without it the run stops."""
    import argparse
    from types import SimpleNamespace

    import httpx
    from openai import APIError

    from smbench.locomo import data, run

    def create(model, **_):
        if model == "judge":
            raise APIError("judge down", request=httpx.Request("POST", "http://gateway"), body=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Paris"), finish_reason="stop")])

    runner = object.__new__(run.Runner)
    runner.args = argparse.Namespace(k=5, budget=0, model="answer", judge="judge", reuse_from=None, defer_judge=defer)
    runner.adapter = SimpleNamespace(search=lambda *a: [])
    runner.llm = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    runner._reuse = {}
    sample = {"conversation": {"speaker_a": "A", "speaker_b": "B"}}
    q = data.Question("conv-1", 0, "Where?", "Paris", 1, [])
    if not defer:
        with pytest.raises(APIError):
            runner._ask(sample, q)
        return
    row = runner._ask(sample, q)
    assert row["answer"] == "Paris" and row["label"] is None and row["judge_raw"].startswith("judge unavailable")


def test_locomo_rejudge_needs_no_store(tmp_path, monkeypatch):
    """--rejudge grades stored answers without building the system's adapter (its server may be gone) and keeps the
    run's system description in summary.json."""
    import argparse
    import json
    from types import SimpleNamespace

    from smbench.locomo import run

    out = tmp_path / "results/locomo/r1"
    out.mkdir(parents=True)
    row = {"conversation_id": "conv-1", "index": 0, "category": 1, "question": "Where?", "gold": "Paris", "answer": "Paris",
           "label": None, "judge_raw": "judge unavailable", "f1": 1.0}
    (out / "answers.jsonl").write_text(json.dumps(row) + "\n")
    (out / "summary.json").write_text(json.dumps({"system": {"name": "x", "version": "1"}}))
    (out / "state.json").write_text(json.dumps({"ingested": {"conv-1": [1]}, "timings": {}}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run, "load_adapter", lambda *a: (_ for _ in ()).throw(AssertionError("no adapter for --rejudge")))
    reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"label": "CORRECT"}'), finish_reason="stop")])
    monkeypatch.setattr(run, "OpenAI", lambda **kw: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: reply))))
    args = argparse.Namespace(reuse_from=None, run_id="r1", store_from=None, system="x", gateway="g", model="m", judge="j", k=5, rejudge=True)
    runner = run.Runner(args)
    assert runner.rejudge() == 1
    summary = runner.summary()
    assert summary["system"] == {"name": "x", "version": "1"}
    assert json.loads((out / "answers.jsonl").read_text())["label"] == "CORRECT"
