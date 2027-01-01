"""The free dry run, and the notes on what a brief lacks."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))

from node_fable import brief_frame, runner  # noqa: E402
from node_fable.errors import FableError  # noqa: E402

pytestmark = pytest.mark.usefixtures("fake_cli")
SKILL = (Path(__file__).resolve().parents[1] / "services/skills/fable-consultations/SKILL.md").read_text()


@pytest.mark.parametrize("text", ["Fix it as we discussed.", "Judge the chat above.", "Do what you said earlier in this session."])
def test_a_brief_that_points_at_an_unseen_conversation_is_named(text):
    assert any("sees only the brief" in n for n in brief_frame.notes(text, "plan", None, None))


def test_a_granted_path_the_brief_never_names_is_named():
    got = brief_frame.notes("Read a.md first.", "plan", ["/w/a.md", "/w/repo/"], None)
    assert len(got) == 1 and "/w/repo/" in got[0] and "/w/a.md" not in got[0]


def test_a_review_with_nothing_to_read_is_named_and_a_plan_is_not():
    assert any("Nothing to read" in n for n in brief_frame.notes("Review it.", "adversarial_review", None, None))
    assert brief_frame.notes("Plan a garden.", "plan", None, None) == []


def test_a_sound_brief_gets_no_note():
    assert brief_frame.notes("Read a.md, then the discussion of the earlier design.", "adversarial_review", ["/w/a.md"], None) == []


def test_a_dry_run_shows_what_would_be_sent_and_launches_nothing(monkeypatch, tmp_path):
    def never(*_a, **_k):
        raise AssertionError("a dry run may not launch, pick an account or record a session")
    for name in ("_consult_one", "_consult_ladder", "_active_account_email"):
        monkeypatch.setattr(runner, name, never)
    monkeypatch.setattr(runner.accounts, "account_rows", never)
    monkeypatch.setattr(runner.call_state, "CallStateStore", never)
    monkeypatch.setattr(runner.subprocess, "Popen", never)
    out = runner.consult(role="adversarial_review", brief="Judge the zorbx as we discussed.", material=[str(tmp_path)], dry_run=True)
    assert out["dry_run"] is True and out["brief_sent"] == "Judge the neutral one as we discussed."
    assert "adversarial reviewer" in out["role_text"] and str(tmp_path) in out["role_text"]
    assert len(out["brief_notes"]) == 2 and out["brief_changes"][0]["from"] == "zorbx"


@pytest.mark.parametrize("args, wanted", [
    ({"role": "nope", "brief": "x"}, "invalid_role"),
    ({"role": "plan", "brief": " "}, "invalid_brief"),
    ({"role": "plan", "brief": "x", "model": "nope"}, "invalid_model"),
    ({"role": "plan", "brief": "x", "effort": "nope"}, "invalid_effort"),
    ({"role": "plan", "brief": "x", "material": ["/no/such/path"]}, None),
    ({"role": "plan", "brief": "key AKIA" + "ABCDEFGHIJKLMNOP"}, "secret_refused"),
])
def test_a_dry_run_refuses_what_a_real_call_refuses(args, wanted):
    with pytest.raises(FableError) as caught:
        runner.consult(dry_run=True, **args)
    assert wanted in (None, caught.value.error_class)


def test_the_template_and_the_rules_a_caller_needs_are_in_the_skill():
    for part in ("have your mythos advisor attack", "`fable_prepare(order=", "`missing`", "`ready`", "`check_answer`", "Keep your suspicions out", "the operator named a model", "`dry_run=True`"):
        assert part in SKILL, part


def test_a_dry_run_refuses_a_resume_of_an_unknown_session():
    with pytest.raises(FableError) as refusal:
        runner.consult(role="adversarial_review", brief="Read a/b.", session_id="no-such-session", dry_run=True)
    assert refusal.value.error_class == "unknown_session"


def test_the_check_leaves_a_file_before_anything_is_reported():
    said = " ".join(brief_frame.AFTER)
    assert "Before you report or change anything, write a check file" in said and "every choice it leaves" in said
