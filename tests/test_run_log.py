"""Each launch leaves one line of counts, and a reply says how long it waited."""

import json
import stat
import threading

import pytest
from test_consult_flow import SpawnRecorder, _hold_account, _ok_stdout, _safeguard, _wire, env  # noqa: F401
from test_sdk_port import ENTRY

from node_fable import brief_prepare, config, run_log, runner

pytestmark = pytest.mark.usefixtures("fake_cli")
ONE = ("a@example.com",)


def _runs():
    return [json.loads(line) for line in (config.state_dir() / run_log.FILE_NAME).read_text().splitlines()]


def test_a_launch_leaves_one_row_of_counts_and_no_words(env, monkeypatch):  # noqa: F811
    answer = json.loads(_ok_stdout()) | {"result": "SECRET-ANSWER at app/tool.py:12 and docs/a.md:3."}
    _wire(monkeypatch, SpawnRecorder([(0, json.dumps(answer), "", False)]), rows=ONE)
    assert runner.consult(role="plan", brief="BRIEF-WORDS")["waited_s"] == 0
    row, = _runs()
    assert (row["status"], row["cost_usd"], row["turns"], row["cited_lines"], row["prepared"], row["resume"]) == ("ok", 0.5, 1, 2, False, False)
    text = json.dumps(row)
    assert not any(word in text for word in ("SECRET-ANSWER", "BRIEF-WORDS", "tool.py", ONE[0]))
    assert stat.S_IMODE((config.state_dir() / run_log.FILE_NAME).stat().st_mode) == 0o600


def test_every_model_tried_has_its_own_row(env, monkeypatch):  # noqa: F811
    _wire(monkeypatch, SpawnRecorder([_safeguard(), (0, _ok_stdout(), "", False)]), rows=ONE)
    runner.consult(role="plan", brief="x")
    assert [(r["status"], r["failure_class"]) for r in _runs()] == [("error", "refused"), ("ok", None)]


def test_a_brief_sent_as_prepared_is_told_from_one_changed_by_hand(env, monkeypatch, tmp_path):  # noqa: F811
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.txt").write_text("x")
    out = brief_prepare.prepare(order="x", role="plan", targets=[str(tmp_path / "work")], judged_by="none", about="A tool.",
                                not_here="none", their_bounds="none", my_bounds="none")
    _wire(monkeypatch, SpawnRecorder([(0, _ok_stdout(), "", False)] * 2), rows=ONE)
    runner.consult(brief=out["brief"], **out["call"])
    runner.consult(brief=out["brief"] + " more", **out["call"])
    assert [r["prepared"] for r in _runs()] == [True, False]


def test_a_row_that_cannot_be_written_never_costs_the_caller_the_answer(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(run_log.safeguard_log, "append", lambda *_a: (_ for _ in ()).throw(OSError("full")))
    _wire(monkeypatch, SpawnRecorder([(0, _ok_stdout(), "", False)]), rows=ONE)
    assert runner.consult(role="plan", brief="x")["status"] == "ok"


def test_a_wait_for_the_account_is_shown_and_counted(env, monkeypatch):  # noqa: F811
    _wire(monkeypatch, SpawnRecorder([(0, _ok_stdout(), "", False)]), rows=ONE)
    holder, call, seen = _hold_account(), runner.Call(), []

    def free():
        seen.append(call.waiting)
        holder.close()

    timer = threading.Timer(0.4, free)
    runner.bind(call)
    timer.start()
    try:
        out = runner.consult(role="plan", brief="x")
    finally:
        timer.join()
        runner.bind(None)
    assert seen == [True] and call.waiting is False
    assert out["waited_s"] >= 0.3 and _runs()[0]["waited_s"] == out["waited_s"]


@pytest.mark.parametrize("waiting, said", [(True, "waiting: another consultation is using this account"), (False, "consultation running")])
def test_progress_says_which_it_is(monkeypatch, waiting, said):
    import anyio
    monkeypatch.setattr(ENTRY, "PROGRESS_EVERY_S", 0)
    call, heard = runner.Call(), []
    call.waiting = waiting

    class Ctx:
        async def report_progress(self, _at, message):
            heard.append(message)
            raise RuntimeError("enough")

    anyio.run(ENTRY._keep_reporting, Ctx(), call)
    assert heard == [said]


def test_the_answer_is_the_last_thing_in_a_reply():
    assert list(json.loads(ENTRY._json({"status": "ok", "result": "long", "check_answer": ["x"]})))[-1] == "result"
