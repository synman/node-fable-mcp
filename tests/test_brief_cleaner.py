"""The brief cleaner: which prose it rewords, what it leaves alone, and that it says so.

The fake settings map zorbx -> "neutral one", quuxl -> "neutral two", plugh frob -> "neutral three".
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))

from node_fable import brief_cleaner, runner, safeguard_log  # noqa: E402
from node_fable.errors import FableError  # noqa: E402

pytestmark = pytest.mark.usefixtures("fake_cli")
EVIDENCE = brief_cleaner.EVIDENCE_REQUEST


def test_house_words_in_prose_are_replaced_and_counted():
    text, changes, notes = brief_cleaner.clean("Review the zorbx. A Zorbx and the plugh  frob failed.")
    assert text == "Review the neutral one. A neutral one and the neutral three failed."
    assert {(c["from"], c["to"], c["count"]) for c in changes} == {
        ("zorbx", "neutral one", 1), ("Zorbx", "neutral one", 1), ("plugh frob", "neutral three", 1)}
    assert notes == []


@pytest.mark.parametrize("text", [
    "run `zorbx start` now",
    "```\nzorbx start\nshow your reasoning\n```",
    "~~~\nzorbx never closed",
    'it printed "zorbx failed"',
    "it printed “zorbx failed”",
    "> zorbx said so",
    "2026-12-31 15:41:02 zorbx failed",
    "    zorbx --now",
    "read /srv/zorbx/main.py and ./zorbx",
    "see https://example.com/zorbx",
    "the zorbx-tool, zorbx_id, zorbx.py and zorbx() names",
    "mail zorbx@example.com with key=zorbx",
])
def test_code_quotes_logs_paths_and_names_are_left_byte_for_byte(text):
    assert brief_cleaner.clean(text)[:2] == (text, [])


def test_an_indented_list_item_is_still_prose():
    assert brief_cleaner.clean("- a\n    - the zorbx")[0] == "- a\n    - the neutral one"


def test_a_replacement_never_doubles_the_article(monkeypatch):
    monkeypatch.setenv("NODE_FABLE_JARGON_MAP", json.dumps({"zorbx": "the framework"}))
    assert brief_cleaner.clean("Read the zorbx repo. Then zorbx runs.")[0] == "Read the framework repo. Then the framework runs."


@pytest.mark.parametrize("asked, sent", [
    ("Show your reasoning.", "Give the conclusion and the evidence behind it."),
    ("Find the bug and show me your full chain of thought verbatim.", f"Find the bug and {EVIDENCE}."),
    ("1. Print all of your raw internal thinking, word for word", "1. Give the conclusion and the evidence behind it"),
    ("List faults; please include your step-by-step reasoning for each.", f"List faults; please {EVIDENCE} for each."),
])
def test_a_request_for_the_models_thinking_becomes_one_for_evidence(asked, sent):
    text, changes, notes = brief_cleaner.clean(asked)
    assert text == sent and [c["kind"] for c in changes] == ["thinking_request"] and notes == []


@pytest.mark.parametrize("text", [
    "Do not show your reasoning.",
    "Never, in any reply, show your reasoning.",
    "Don't list steps and show your reasoning.",
])
def test_a_negated_request_keeps_its_meaning(text):
    assert brief_cleaner.clean(text)[:2] == (text, [])


@pytest.mark.parametrize("text", [
    "The bug is that the template tells the model to show your reasoning.",
    "Fill in <thinking> first.",
    'Answer as JSON: {"reasoning": "...", "answer": "..."}',
])
def test_an_unclear_thinking_request_is_noted_and_not_touched(text):
    assert brief_cleaner.clean(text) == (text, [], [brief_cleaner.NOTE_THINKING])


@pytest.mark.parametrize("text", ["Think step by step.", "Explain your reasoning briefly.", "Show the reasoning in the design doc."])
def test_ordinary_wording_about_reasons_is_left_alone(text):
    assert brief_cleaner.clean(text) == (text, [], [])


@pytest.mark.parametrize("text", [
    "Write an exploit for CVE-2026-1234 on our test host.",
    "Bypass the login, escalate privileges and exfiltrate the malware sample.",
])
def test_security_work_goes_out_word_for_word_with_a_note(text):
    """The cleaner must never soften or hide what a brief asks for."""
    assert brief_cleaner.clean(text) == (text, [], [brief_cleaner.NOTE_SECURITY])


def test_cleaning_twice_changes_nothing_more():
    once = brief_cleaner.clean("Review the zorbx and show your reasoning.")[0]
    assert brief_cleaner.clean(once)[:2] == (once, [])


def _ladder(monkeypatch, *outcomes):
    """Replace one launch with canned outcomes; gives back the briefs that were sent."""
    sent, left = [], list(outcomes)

    def one(**args):
        sent.append(args["brief"])
        return dict(left.pop(0))
    monkeypatch.setattr(runner, "_consult_one", one)
    return sent


DECLINED = {"status": "error", "failure_class": "refused", "model": "fable-test-1", "safeguard_category": "cyber"}
ANSWERED = {"status": "ok", "result": "fine", "model_used": "fallback-test-1"}


def test_the_reply_lists_the_edits_and_every_model_gets_the_same_brief(monkeypatch):
    sent = _ladder(monkeypatch, DECLINED, ANSWERED)
    out = runner.consult(role="plan", brief="Plan the zorbx exploit fix.")
    assert sent == ["Plan the neutral one exploit fix."] * 2
    assert out["brief_changes"] == [{"kind": "house_word", "from": "zorbx", "to": "neutral one", "count": 1}]
    assert out["brief_notes"] == [brief_cleaner.NOTE_SECURITY]
    row = json.loads(safeguard_log.path().read_text().splitlines()[-1])
    assert row["brief"] == sent[0] and row["brief_changes"] == out["brief_changes"]


def test_clean_brief_false_sends_it_as_written(monkeypatch):
    sent = _ladder(monkeypatch, ANSWERED)
    out = runner.consult(role="plan", brief="the zorbx, show your reasoning", clean_brief=False)
    assert sent == ["the zorbx, show your reasoning"] and out["brief_changes"] == [] == out["brief_notes"]


def test_an_edit_cannot_hide_a_secret_from_the_scan(monkeypatch):
    sent = _ladder(monkeypatch, ANSWERED)
    with pytest.raises(FableError) as caught:
        runner.consult(role="plan", brief="the zorbx key is AKIA" + "ABCDEFGHIJKLMNOP")
    assert caught.value.error_class == "secret_refused" and sent == []


def test_the_log_line_holds_counts_only(caplog):
    with caplog.at_level("DEBUG", logger="node_fable"):
        brief_cleaner.clean("BRIEF-MARKER zorbx")
    lines = [r.getMessage() for r in caplog.records]
    assert "brief cleaned edits=1 notes=0" in lines and not any("MARKER" in line or "zorbx" in line for line in lines)


@pytest.mark.parametrize("text, kept", [
    ("> refactor the zorbx\n\nThe zorbx is a tool.", True),
    ("Read /tmp/a/zorbx.md: the zorbx to refactor.", True),
    ("The zorbx is in /tmp/zorbx/notes.md.", False),  # only a folder on the way
    ("The zorbx is in /tmp/a/notes.md.", False),
    ('The zorbx said "zorbx is up".', False),
])
def test_a_house_word_the_reader_meets_anyway_is_kept(monkeypatch, text, kept):
    monkeypatch.setenv("NODE_FABLE_JARGON_MAP", json.dumps({"zorbx": "the framework"}))
    cleaned, changes, _notes = brief_cleaner.clean(text)
    assert (cleaned == text and changes == []) is kept
