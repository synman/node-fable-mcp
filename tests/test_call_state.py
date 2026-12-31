"""Call-state store — resume rules (a)-(d), cooldowns, fail-closed reads."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_SERVICES = Path(__file__).resolve().parent.parent / "services"
if str(_SERVICES) not in sys.path:
    sys.path.insert(0, str(_SERVICES))

from node_fable import call_state
from node_fable.errors import FableError


def _store(tmp_path):
    return call_state.CallStateStore(tmp_path / "call-state.json")


def test_record_and_get_roundtrip(tmp_path):
    store = _store(tmp_path)
    store.record_result("s-1", role="implement", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None,
                        status="ok")
    row = store.get("s-1")
    assert row["role"] == "implement"
    assert row["account"] == "a@example.com"
    assert row["status"] == "ok"
    assert row["failure_class"] is None
    assert row["created_ts"] <= row["last_ts"]


def test_record_pending_then_overwritten_by_record_result(tmp_path):
    """The row a fresh mint gets BEFORE its subprocess ever spawns — status
    'pending', no terminal_reason/failure_class yet — and what happens to
    it once the real outcome lands. This is the row shape a killed/timed-
    out attempt now leaves behind instead of nothing (an earlier finding
    2026-09-08 23:19 EDT)."""
    store = _store(tmp_path)
    store.record_pending("s-mint", role="plan", account="a@example.com")
    row = store.get("s-mint")
    assert row["status"] == "pending"
    assert row["role"] == "plan"
    assert row["account"] == "a@example.com"
    assert row["terminal_reason"] is None
    assert row["failure_class"] is None
    # A timeout terminal result overwrites the SAME row rather than
    # creating a second one.
    store.record_result("s-mint", role="plan", account="a@example.com",
                        terminal_reason=None, failure_class="timeout",
                        status="error")
    row = store.get("s-mint")
    assert row["status"] == "error"
    assert row["failure_class"] == "timeout"
    assert row["created_ts"] <= row["last_ts"]


def test_record_pending_ignores_empty_session_id(tmp_path):
    store = _store(tmp_path)
    store.record_pending("", role="plan", account="a@example.com")
    assert store.get("") is None


@pytest.mark.parametrize("role", ["adversarial_review", "review_diff"])
def test_rule_a_review_role_resume_rejected_as_self_review(tmp_path, role):
    store = _store(tmp_path)
    store.record_result("s-1", role="implement", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None)
    with pytest.raises(FableError) as ei:
        call_state.validate_resume(store, "s-1", role)
    assert ei.value.error_class == "self_review"


def test_rule_b_refused_session_refused_for_resume(tmp_path):
    store = _store(tmp_path)
    store.record_result("s-2", role="plan", account="a@example.com",
                        terminal_reason=None, failure_class="refused")
    with pytest.raises(FableError) as ei:
        call_state.validate_resume(store, "s-2", "implement")
    assert ei.value.error_class == "refused_session"


def test_rule_c_unknown_session_fail_closed(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(FableError) as ei:
        call_state.validate_resume(store, "never-seen", "implement")
    assert ei.value.error_class == "unknown_session"


def test_rule_a_adversarial_review_resumes_own_prior_session(tmp_path):
    store = _store(tmp_path)
    store.record_result("s-5", role="adversarial_review", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None)
    row = call_state.validate_resume(store, "s-5", "adversarial_review")
    assert row["account"] == "a@example.com"


def test_rule_a_review_diff_still_rejects_unconditionally(tmp_path):
    store = _store(tmp_path)
    # Same stored session adversarial_review is now allowed to resume —
    # review_diff must still refuse it. Proves the scope boundary is real,
    # not merely a name that happens to differ from adversarial_review.
    store.record_result("s-6", role="adversarial_review", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None)
    with pytest.raises(FableError) as ei:
        call_state.validate_resume(store, "s-6", "review_diff")
    assert ei.value.error_class == "self_review"


def test_rule_b_refused_session_rejection_untouched_for_both_review_roles(tmp_path):
    store = _store(tmp_path)
    store.record_result("s-7", role="adversarial_review", account="a@example.com",
                        terminal_reason=None, failure_class="refused")
    # adversarial_review resuming its OWN role's refused session: same-role
    # provenance match does not bypass the refused-session gate.
    with pytest.raises(FableError) as ei:
        call_state.validate_resume(store, "s-7", "adversarial_review")
    assert ei.value.error_class == "refused_session"
    # review_diff against the identical refused row: still unconditional
    # self-review — the refused-session gate never even applies to it.
    with pytest.raises(FableError) as ei2:
        call_state.validate_resume(store, "s-7", "review_diff")
    assert ei2.value.error_class == "self_review"


def test_docstring_carries_two_part_adversarial_review_resume_criterion():
    doc = call_state.__doc__
    assert "material changes were made since it" in doc
    assert "Fable will benefit from the prior context" in doc


def test_rule_d_resume_returns_recorded_account_pin(tmp_path):
    store = _store(tmp_path)
    store.record_result("s-3", role="diagnose", account="pinned@example.com",
                        terminal_reason="end_turn", failure_class=None)
    row = call_state.validate_resume(store, "s-3", "implement")
    assert row["account"] == "pinned@example.com"


def test_cooldown_set_read_and_expiry(tmp_path):
    store = _store(tmp_path)
    store.set_cooldown("a@example.com", 600)
    assert store.in_cooldown("a@example.com") is True
    assert "a@example.com" in store.cooldowns()
    # an already-expired cooldown is pruned on read
    store.set_cooldown("b@example.com", 0.0001)
    import time
    time.sleep(0.01)
    assert store.in_cooldown("b@example.com") is False


def test_corrupt_state_file_fails_closed(tmp_path):
    path = tmp_path / "call-state.json"
    path.write_text("{not json", encoding="utf-8")
    store = call_state.CallStateStore(path)
    with pytest.raises(FableError) as ei:
        store.get("anything")
    assert ei.value.error_class == "state_corrupt"


def test_missing_account_in_row_fails_closed(tmp_path):
    store = _store(tmp_path)
    store.record_result("s-4", role="plan", account="", terminal_reason=None,
                        failure_class=None)
    # record_result with empty account still writes the row; validate refuses
    with pytest.raises(FableError) as ei:
        call_state.validate_resume(store, "s-4", "plan")
    assert ei.value.error_class == "state_corrupt"


def test_a_session_row_left_alone_for_months_is_dropped_on_the_next_write(tmp_path, monkeypatch):
    store = call_state.CallStateStore(tmp_path / "state.json")
    day = 86400.0
    now = [1_000_000_000.0]
    monkeypatch.setattr(call_state.time, "time", lambda: now[0])
    store.record_pending("old", role="plan", account="a@example.com")
    now[0] += day
    store.record_pending("recent", role="plan", account="a@example.com")
    now[0] += (call_state.SESSION_KEEP_DAYS - 1) * day + 1
    store.record_pending("new", role="plan", account="a@example.com")
    assert store.get("old") is None
    assert store.get("recent") and store.get("new")


def test_a_finished_write_drops_old_rows_too_and_keeps_a_row_with_no_time(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"sessions": {"old": {"last_ts": 1.0}, "untimed": {"role": "plan"}}, "cooldowns": {}}))
    store = call_state.CallStateStore(path)
    store.record_result("new", role="plan", account="a@example.com", terminal_reason=None, failure_class=None, status="ok")
    assert store.get("old") is None
    assert store.get("untimed") and store.get("new")


def _two_sessions(tmp_path):
    """A store with two finished writes, so the backup holds the first session."""
    store = _store(tmp_path)
    for sid in ("s-1", "s-2"):
        store.record_result(sid, role="plan", account="a@example.com", terminal_reason=None,
                            failure_class=None, status="ok")
    return store


@pytest.mark.parametrize("left_behind", ["", '{"sessions": {"s-1": {"acc'], ids=["empty", "cut short"])
def test_a_write_that_was_cut_off_does_not_lose_the_account_pins(tmp_path, left_behind):
    store = _two_sessions(tmp_path)
    store.path.write_text(left_behind, encoding="utf-8")  # what a kill between truncate and write leaves
    row = store.get("s-1")
    assert row and row["account"] == "a@example.com"
    assert call_state.validate_resume(store, "s-1", "plan")["account"] == "a@example.com"


def test_the_next_write_after_a_cut_off_one_repairs_the_file_and_keeps_the_good_copy(tmp_path):
    store = _two_sessions(tmp_path)
    good = store.backup_path.read_text(encoding="utf-8")
    store.path.write_text("{cut", encoding="utf-8")
    store.record_result("s-3", role="plan", account="b@example.com", terminal_reason=None,
                        failure_class=None, status="ok")
    assert store.backup_path.read_text(encoding="utf-8") == good  # the damaged text never replaced it
    repaired = json.loads(store.path.read_text(encoding="utf-8"))
    assert {"s-1", "s-3"} <= set(repaired["sessions"])


def test_a_state_file_moved_aside_starts_empty_whatever_the_backup_holds(tmp_path):
    store = _two_sessions(tmp_path)
    store.path.unlink()
    assert store.get("s-1") is None
    assert store.get("s-1") is None  # the first read leaves an empty file behind


def test_damaged_text_with_a_damaged_backup_still_refuses(tmp_path):
    store = _two_sessions(tmp_path)
    store.path.write_text("{not json", encoding="utf-8")
    store.backup_path.write_text("{nor this", encoding="utf-8")
    with pytest.raises(FableError) as ei:
        store.get("s-1")
    assert ei.value.error_class == "state_corrupt"


def test_the_backup_is_owner_only_and_holds_the_state_before_the_last_write(tmp_path):
    store = _two_sessions(tmp_path)
    assert store.backup_path.stat().st_mode & 0o777 == 0o600
    before_last = json.loads(store.backup_path.read_text(encoding="utf-8"))
    assert set(before_last["sessions"]) == {"s-1"}
    assert not list(tmp_path.glob("*.tmp"))
