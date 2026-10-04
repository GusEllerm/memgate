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


def test_merge_windows_bridges_and_never_repeats_a_turn():
    # hits at turns 2 and 6 give windows 1-3 and 5-7; a hit at 4 (window 3-5) touches both
    windows = merge_windows([(1, 2), (1, 6), (1, 4)], 1)
    assert windows == [(1, 1, 7)]
    turns = [(s, t) for s, lo, hi in merge_windows([(1, 2), (2, 2), (1, 6), (1, 4), (2, 3)], 1) for t in range(lo, hi + 1)]
    assert len(turns) == len(set(turns))


def test_merge_windows_keeps_rank_order_and_sessions_apart():
    assert merge_windows([(3, 10), (1, 0), (3, 12)], 1) == [(3, 9, 13), (1, -1, 1)]
    assert merge_windows([(1, 5), (2, 5)], 1) == [(1, 4, 6), (2, 4, 6)]


def _item(dates, sids=None):
    return {"question_id": "q1", "haystack_dates": dates, "haystack_session_ids": sids or [f"s{i}" for i in range(len(dates))],
            "haystack_sessions": [[{"role": "user", "content": f"said on {d}"}, {"role": "assistant", "content": "ok"}]
                                  for d in dates]}


def test_longmemeval_sessions_sorted_by_date_with_unique_keys():
    from smbench.longmemeval.data import sessions
    dates = ["2023/05/20 (Sat) 02:21", "2023/05/01 (Mon) 09:00", "2023/05/20 (Sat) 02:21", "2023/04/30 (Sun) 23:59"]
    out = sessions(_item(dates, sids=["a", "b", "a", "c"]))                 # "a" repeats, as in 13 histories
    assert [s.when_text for s in out] == [dates[3], dates[1], dates[0], dates[2]]   # ties keep file order
    assert [s.index for s in out] == [1, 2, 3, 4]
    keys = [t.dia_id for s in out for t in s.turns]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("reply, verdict", [
    ("yes", True), ("No.", False), ("Yes. The response contains the answer; no more is needed.", True),
    ("no, the response does not say yes to the right question", False), ("", None), ("unclear", None)])
def test_yes_no_reads_the_first_verdict(reply, verdict):
    from smbench.longmemeval.run import yes_no
    assert yes_no(reply) is verdict


class FakeOpenViking:
    """Just enough of OpenViking's HTTP API for `OpenVikingClient.store`'s resume logic."""

    def __init__(self, sessions):
        self.sessions = sessions                                           # id -> session record
        self.posted = []

    def __call__(self, method, path, body=None):
        if path == "/api/v1/sessions" and method == "POST":
            self.sessions.setdefault(body["session_id"], {"commit_count": 0})
            return {}
        if path.startswith("/api/v1/tasks?"):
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
