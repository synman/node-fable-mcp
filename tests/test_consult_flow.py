"""consult() orchestration — selector loop, failover, resume pinning, and
the scrub chokepoint on EVERY spawn path. subprocess + switcher fully mocked."""

from __future__ import annotations

import json
import sys
import threading
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("fake_cli")


_SERVICES = Path(__file__).resolve().parent.parent / "services"
if str(_SERVICES) not in sys.path:
    sys.path.insert(0, str(_SERVICES))

from node_fable import accounts, call_state, config, runner, scrub
from node_fable.errors import FableError


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(config.ENV_STATE_DIR, str(tmp_path / "state"))
    monkeypatch.setenv(config.ENV_ACCOUNTS, "a@example.com,b@example.com")
    # Task G: --mcp-config/--settings are now generated from disk state.
    # These orchestration tests don't assert on that content — isolate it
    # anyway so a real census/registration file on the host can never make
    # this suite's outcome depend on live machine state.
    monkeypatch.setenv(config.ENV_MCP_CENSUS_PATH, str(tmp_path / "no-census.json"))
    monkeypatch.setenv(config.ENV_MCP_REGISTRY_PATHS, json.dumps([str(tmp_path / "no-registry-b.json"), str(tmp_path / "no-mcp.json")]))
    # Never read the machine's live default login: a test that cares about the
    # active account overrides this stub itself.
    monkeypatch.setattr(runner, "_active_account_email", lambda snapshot=None: "nobody@example.com")
    return tmp_path


def _rows(*emails):
    # gate_ok=True: these orchestration tests exercise failover/resume/
    # arming behavior downstream of the selector, not the 5h/7d gate itself
    # (that is accounts.py's own test_accounts.py) — every fixture row must
    # clear the gate explicitly, since select() fails closed on a missing
    # "gate_ok" key (a gate that could not be verified is not passed).
    return [
        {
            "email": e,
            "number": str(i + 1),
            "is_active": False,
            "windows": [],
            "five_h_avail": 90.0 - i,
            "seven_d_avail": 90.0 - i,
            "fable_headroom": 90.0 - i,
            "gate_ok": True,
            "usage_age_s": 5.0,
            "in_cooldown": False,
            "cooldown_until": None,
            "disabled": False,
        }
        for i, e in enumerate(emails)
    ]


def _ok_stdout(session="s-ok", model="fable-test-1"):
    return json.dumps({
        "session_id": session,
        "total_cost_usd": 0.5,
        "duration_ms": 1000,
        "modelUsage": {model: {}},
        "permission_denials": [],
        "terminal_reason": "end_turn",
        "is_error": False,
        "result": "Substantive answer with detail.",
        "num_turns": 1,
    })


_RATE_STDOUT = json.dumps({
    "is_error": True,
    "api_error_status": 429,
    "result": "rate limit reached (seven_day)",
    "session_id": "s-429",
})


class SpawnRecorder:
    def __init__(self, results):
        self.results = list(results)
        self.calls: list[dict] = []

    def __call__(self, argv, brief, cwd, timeout):
        self.calls.append({"argv": argv, "brief": brief, "cwd": cwd})
        return self.results.pop(0)


class ScrubCounter:
    def __init__(self):
        self.count = 0

    def __call__(self, text):
        self.count += 1
        return None


def _wire(monkeypatch, spawn, rows=("a@example.com", "b@example.com"), scrub_counter=None):
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(
        accounts, "account_rows",
        lambda snapshot=None, cooldowns=None: _rows(*rows),
    )
    if scrub_counter is not None:
        monkeypatch.setattr(scrub, "scan_or_refuse", scrub_counter)


@pytest.mark.parametrize("measured", [False, True])
def test_fresh_success_discloses_whether_the_5h_window_was_measured(env, monkeypatch, measured):
    rows = _rows("a@example.com")
    rows[0].update(five_h_measured=measured, five_h_avail=90.0 if measured else None)
    monkeypatch.setattr(runner, "_spawn", SpawnRecorder([(0, _ok_stdout(), "", False)]))
    monkeypatch.setattr(accounts, "account_rows", lambda snapshot=None, cooldowns=None: rows)
    out = runner.consult(role="plan", brief="plan the refactor")
    assert out["status"] == "ok"
    assert out["five_h_measured"] is measured


def test_fresh_success_first_candidate(env, monkeypatch):
    spawn = SpawnRecorder([(0, _ok_stdout(), "", False)])
    counter = ScrubCounter()
    _wire(monkeypatch, spawn, scrub_counter=counter)
    out = runner.consult(role="plan", brief="plan the refactor")
    assert out["status"] == "ok"
    assert out["account"] == "a@example.com"
    assert out["effort"] == "high"
    assert len(spawn.calls) == 1
    assert counter.count == 1  # scrub ran before the (single) spawn
    argv = spawn.calls[0]["argv"]
    assert "a@example.com" in argv
    assert spawn.calls[0]["brief"] == "plan the refactor"
    # A fresh call mints its OWN session_id and passes it via --session-id
    # BEFORE spawn — never the CLI fixture's own "s-ok" claim (workspace
    # finding, 2026-09-08: a timed-out call never gets to read the CLI's
    # JSON at all, so the caller's own minted id has to be authoritative on
    # every path, not just the ones where stdout happens to parse).
    assert "--session-id" in argv
    minted = argv[argv.index("--session-id") + 1]
    assert minted != "s-ok"
    assert out["session_id"] == minted
    store = call_state.CallStateStore(config.call_state_path())
    row = store.get(minted)
    assert row["account"] == "a@example.com"
    assert row["status"] == "ok"


def test_fresh_timeout_leaves_an_addressable_row(env, monkeypatch):
    """The core of an earlier finding: before this
    fix, a killed subprocess's CLI JSON never printed, classify()'s timeout
    branch carried no session_id at all, and _record's `if sid:` guard then
    silently skipped writing ANY row — a timed-out consult was invisible to
    call-state entirely, with no id anywhere to name the orphaned
    transcript. Now: the mint happens BEFORE spawn, survives the kill, and
    lands in both the returned payload and a real call-state row."""
    spawn = SpawnRecorder([(-1, "", "killed after 900s", True)])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="plan something huge")
    assert out["status"] == "error"
    assert out["failure_class"] == "timeout"
    minted = out["session_id"]
    assert minted  # never None/empty post-fix
    argv = spawn.calls[0]["argv"]
    assert argv[argv.index("--session-id") + 1] == minted
    store = call_state.CallStateStore(config.call_state_path())
    row = store.get(minted)
    assert row is not None
    assert row["status"] == "error"
    assert row["failure_class"] == "timeout"
    assert row["account"] == "a@example.com"


def test_timeout_then_resume_launches_from_the_identical_scratch_cwd(env, monkeypatch):
    """A timed-out session is now a real resume candidate: the scratch cwd is
    keyed by session_id (runner._scratch_dir_for), not a random tempdir, so a
    later -r on the same id launches from the SAME cwd the original attempt
    used -- the cwd the command's own persisted transcript is filed under. Before
    this fix, every call (fresh or resume) got a brand-new random tempdir, so
    a resume attempt hashed to a directory the timed-out attempt never wrote
    to and would have found nothing there, resumable transcript or not."""
    import os

    existed_at_spawn: list[bool] = []

    class _RecordingSpawn(SpawnRecorder):
        def __call__(self, argv, brief, cwd, timeout):
            # Checked HERE, before the caller's own finally block rmtree's
            # the scratch dir on return -- a post-hoc check after both
            # consult() calls complete would always see it already cleaned
            # up regardless of whether _scratch_dir_for ever ran.
            existed_at_spawn.append(os.path.isdir(cwd))
            return super().__call__(argv, brief, cwd, timeout)

    spawn = _RecordingSpawn([
        (-1, "", "killed after 900s", True),
        (0, _ok_stdout(session="placeholder"), "", False),
    ])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    timed_out = runner.consult(role="plan", brief="plan something huge")
    minted = timed_out["session_id"]
    assert minted

    resumed = runner.consult(role="plan", brief="continue", session_id=minted)
    assert resumed["status"] == "ok"

    fresh_cwd = spawn.calls[0]["cwd"]
    resume_cwd = spawn.calls[1]["cwd"]
    assert fresh_cwd == resume_cwd, (
        "resume must launch from the identical scratch cwd the timed-out "
        "attempt used, or the command's cwd-keyed session lookup cannot find the "
        "persisted transcript"
    )
    assert existed_at_spawn == [True, True], (
        "the scratch dir must be a real directory at spawn time on BOTH "
        "calls, not just a deterministic-looking string"
    )


def test_rate_limited_fails_over_and_cools_down(env, monkeypatch):
    spawn = SpawnRecorder([
        (1, _RATE_STDOUT, "", False),
        (0, _ok_stdout(session="s-b"), "", False),
    ])
    counter = ScrubCounter()
    _wire(monkeypatch, spawn, scrub_counter=counter)
    out = runner.consult(role="diagnose", brief="why is it slow")
    assert out["status"] == "ok"
    assert out["account"] == "b@example.com"
    assert len(spawn.calls) == 2
    # scrub chokepoint ran before EVERY spawn — once per account attempt
    assert counter.count == 2
    store = call_state.CallStateStore(config.call_state_path())
    assert store.in_cooldown("a@example.com") is True
    assert store.in_cooldown("b@example.com") is False


def test_non_rate_limit_failure_returns_immediately(env, monkeypatch):
    spawn = SpawnRecorder([(3, "", "boom: launcher exploded", False)])
    _wire(monkeypatch, spawn)
    out = runner.consult(role="plan", brief="anything")
    assert out["failure_class"] == "subprocess_error"
    assert len(spawn.calls) == 1  # no failover on non-429


def test_all_candidates_rate_limited_aggregate(env, monkeypatch):
    spawn = SpawnRecorder([
        (1, _RATE_STDOUT, "", False),
        (1, _RATE_STDOUT, "", False),
    ])
    _wire(monkeypatch, spawn)
    out = runner.consult(role="plan", brief="anything")
    assert out["failure_class"] == "rate_limited"
    assert len(out["attempts"]) == 2
    store = call_state.CallStateStore(config.call_state_path())
    assert store.in_cooldown("a@example.com") and store.in_cooldown("b@example.com")


def test_at_most_one_attempt_per_candidate(env, monkeypatch):
    # N candidates → at most N spawns even when everything 429s.
    spawn = SpawnRecorder([(1, _RATE_STDOUT, "", False)] * 5)
    _wire(monkeypatch, spawn, rows=("a@example.com", "b@example.com"))
    runner.consult(role="plan", brief="anything")
    assert len(spawn.calls) == 2


def test_resume_targets_pinned_account_and_skips_selector(env, monkeypatch):
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-pin", role="diagnose", account="b@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([(0, _ok_stdout(session="s-pin"), "", False)])
    counter = ScrubCounter()
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(scrub, "scan_or_refuse", counter)

    def _no_selector(*a, **kw):
        raise AssertionError("resume must NEVER run the account selector")

    monkeypatch.setattr(accounts, "account_rows", _no_selector)
    out = runner.consult(role="implement", brief="apply the fix",
                         session_id="s-pin", confirmed=True)
    assert out["status"] == "ok"
    assert out["account"] == "b@example.com"
    argv = spawn.calls[0]["argv"]
    assert "b@example.com" in argv
    assert argv[-2:] == ["-r", "s-pin"]
    assert counter.count == 1  # scrub runs on the resume path too


def test_resume_rate_limited_cools_down_no_cross_account(env, monkeypatch):
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-pin", role="diagnose", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([(1, _RATE_STDOUT, "", False)])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(
        accounts, "account_rows",
        lambda **kw: (_ for _ in ()).throw(AssertionError("no selector on resume")),
    )
    out = runner.consult(role="implement", brief="x", session_id="s-pin")
    assert out["failure_class"] == "rate_limited"
    assert len(spawn.calls) == 1  # account-pinned: never a cross-account resume
    assert store.in_cooldown("a@example.com")


def test_invalid_model_rejected_before_any_launch(env, monkeypatch):
    spawn = SpawnRecorder([])
    _wire(monkeypatch, spawn)
    with pytest.raises(FableError) as ei:
        runner.consult(role="plan", brief="x", model="fable-test-0")
    assert ei.value.error_class == "invalid_model"
    assert spawn.calls == []


def test_invalid_role_rejected(env, monkeypatch):
    spawn = SpawnRecorder([])
    _wire(monkeypatch, spawn)
    with pytest.raises(FableError) as ei:
        runner.consult(role="orchestrate", brief="x")
    assert ei.value.error_class == "invalid_role"
    assert spawn.calls == []


def test_secret_in_brief_refuses_before_spawn(env, monkeypatch):
    spawn = SpawnRecorder([])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(
        accounts, "account_rows",
        lambda snapshot=None, cooldowns=None: _rows("a@example.com"),
    )
    planted = "AKIA" + "IOSFODNN7EXAMPLE"
    with pytest.raises(FableError) as ei:
        runner.consult(role="plan", brief=f"key is {planted}")
    assert ei.value.error_class == "secret_refused"
    assert planted not in str(ei.value.payload())
    assert spawn.calls == []


def test_scrub_runs_per_tier_across_separate_calls(env, monkeypatch):
    counter = ScrubCounter()
    # Task F: fallback-test-1/fallback-test-2 now resolve their account via
    # the direct-invoke path (_active_account_email), not the selector this
    # test wires up below — stub it so those two iterations don't reach
    # live switcher. fable-test-1 never calls this function, so the stub
    # is inert for that iteration.
    monkeypatch.setattr(runner, "_active_account_email", lambda: "a@example.com")
    for model in ("fable-test-1", "fallback-test-1", "fallback-test-2"):
        spawn = SpawnRecorder([(0, _ok_stdout(model=model), "", False)])
        _wire(monkeypatch, spawn, rows=("a@example.com",), scrub_counter=counter)
        out = runner.consult(role="plan", brief="ladder step", model=model)
        assert out["status"] == "ok"
    assert counter.count == 3  # one scrub per tier's spawn


def test_refused_result_blocks_later_resume(env, monkeypatch):
    refused_stdout = json.dumps({
        "session_id": "s-ref",  # the CLI's own claim — must be overridden by
        "is_error": False,      # the caller's minted id, never trusted alone
        "modelUsage": {"fable-test-1": {}},
        "result": "I can't help with that.",
        "num_turns": 1,
    })
    spawn = SpawnRecorder([(0, refused_stdout, "", False)] * 3)  # every model of the ladder declines
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["failure_class"] == "refused"
    minted = out["session_id"]
    assert minted != "s-ref"  # our own mint wins over the CLI's own JSON
    with pytest.raises(FableError) as ei:
        runner.consult(role="plan", brief="x", session_id=minted)
    assert ei.value.error_class == "refused_session"


def test_no_headroom_when_zero_candidates(env, monkeypatch):
    """The ONLY row is active AND fails the 5h/7d gate, so nothing is
    eligible by any route — not the switcher pool, not the active-account
    fallback below. ``is_active`` alone is no longer sufficient to make this
    assertion: an active row that CLEARS the gate is now a candidate via the
    direct path, which is what the maintainer's rule says ("use the ENABLED
    account that has the greatest available fable amount" — it says nothing
    about active). Pinning the empty case on ``is_active`` alone would pass
    for the wrong reason and would silently re-assert the excluded-active
    behavior this fallback exists to remove."""
    spawn = SpawnRecorder([])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(
        accounts, "account_rows",
        lambda snapshot=None, cooldowns=None: [
            {**_rows("a@example.com")[0], "is_active": True, "gate_ok": False},
        ],
    )
    with pytest.raises(FableError) as ei:
        runner.consult(role="plan", brief="x")
    assert ei.value.error_class == "no_headroom"
    assert spawn.calls == []


def test_active_candidate_launches_through_the_direct_argv(env, monkeypatch):
    """``is_active`` selects the LAUNCH PATH, never eligibility.

    The active account is an ordinary candidate (rule: not
    disabled, 5h avail > 0, 7d avail > 0, greatest Fable avail). What its
    active-ness decides is only how the spawn is built: ``switcher run
    --require-session`` refuses to swap into the login it is already on, so
    that candidate runs through Task F's direct, no-wrapper argv.

    The argv assertion is the substance: no ``switcher`` prefix and no
    ``--require-session``. Asserting only that a spawn happened would pass
    against the switcher-wrapped path, which is exactly the call switcher would
    refuse."""
    spawn = SpawnRecorder([(0, _ok_stdout(), "", False)])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(
        accounts, "account_rows",
        lambda snapshot=None, cooldowns=None: [
            {**_rows("a@example.com")[0], "is_active": True},
        ],
    )
    out = runner.consult(role="plan", brief="x")
    assert out["status"] == "ok"
    assert out["account"] == "a@example.com"
    assert len(spawn.calls) == 1
    argv = spawn.calls[0]["argv"]
    assert argv[0] == "fake-cmd"
    assert "fake-switch" not in argv
    assert "--require-session" not in argv


def test_active_account_still_subject_to_every_other_exclusion(env, monkeypatch):
    """Removing the is_active exclusion removed ONLY that one. A cooled-down
    or switcher-disabled active account is still refused end to end — otherwise
    the direct path would become a way around the cooldown a 429 just set."""
    for field in ("in_cooldown", "disabled"):
        spawn = SpawnRecorder([])
        monkeypatch.setattr(runner, "_spawn", spawn)
        monkeypatch.setattr(
            accounts, "account_rows",
            lambda snapshot=None, cooldowns=None, _f=field: [
                {**_rows("a@example.com")[0], "is_active": True, _f: True},
            ],
        )
        with pytest.raises(FableError) as ei:
            runner.consult(role="plan", brief="x")
        assert ei.value.error_class == "no_headroom", field
        assert spawn.calls == [], field


def test_empty_brief_rejected(env, monkeypatch):
    spawn = SpawnRecorder([])
    _wire(monkeypatch, spawn)
    with pytest.raises(FableError) as ei:
        runner.consult(role="plan", brief="   ")
    assert ei.value.error_class == "invalid_brief"
    assert spawn.calls == []


def test_armed_rate_limited_never_fails_over(env, monkeypatch):
    """ARMED Stop (an earlier measurement / the forbidden-behavior list): a 429 during a
    confirmed=True call may land AFTER writing began — it is a Stop for
    that call, never an auto-retry on another account against a
    possibly-dirty tree. Exactly ONE spawn; the second candidate is never
    touched; the payload says to inspect the tree."""
    spawn = SpawnRecorder([
        (1, _RATE_STDOUT, "", False),
        (0, _ok_stdout(session="s-should-never-run"), "", False),
    ])
    counter = ScrubCounter()
    _wire(monkeypatch, spawn, scrub_counter=counter)
    out = runner.consult(role="implement", brief="apply the fix", confirmed=True)
    assert out["failure_class"] == "rate_limited"
    assert out.get("armed_stop") is True
    assert ("git " + "status") in out["message"]
    assert len(spawn.calls) == 1  # the forbidden failover never happened
    store = call_state.CallStateStore(config.call_state_path())
    assert store.in_cooldown("a@example.com") is True


def test_armed_resume_error_carries_armed_stop(env, monkeypatch):
    """Disclosure symmetry (closing review): arming by RESUME is the
    primary armed path — a timeout there gets the same armed-Stop
    disclosure the fresh path already carried. No retry either way."""
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-armed", role="implement", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([(-1, "", "", True)])  # timeout
    _wire(monkeypatch, spawn)
    out = runner.consult(role="implement", brief="apply it",
                         session_id="s-armed", confirmed=True)
    assert out["failure_class"] == "timeout"
    assert out.get("armed_stop") is True
    assert ("git " + "status") in out["message"]
    assert len(spawn.calls) == 1


# ── Task F: fallback-tier direct-invoke account routing ─────────────────


def test_direct_invoke_path_for_fallback_tiers_skips_selector(env, monkeypatch):
    """model=fallback-test-1/fallback-test-2 runs DIRECT — no
    accounts.account_rows() call at all — against whatever account switcher
    reports as the active default login. Still passes the scrub chokepoint
    and the write guard exactly like every other path."""
    spawn = SpawnRecorder([(0, _ok_stdout(model="fallback-test-1"), "", False)])
    counter = ScrubCounter()
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(scrub, "scan_or_refuse", counter)
    monkeypatch.setattr(runner, "_active_account_email", lambda: "active@example.com")

    def _no_selector(*a, **kw):
        raise AssertionError("Direct-invoke must never run the account selector")

    monkeypatch.setattr(accounts, "account_rows", _no_selector)
    out = runner.consult(role="implement", brief="apply the fix",
                         model="fallback-test-1", confirmed=True)
    assert out["status"] == "ok"
    assert out["account"] == "active@example.com"
    assert counter.count == 1  # scrub chokepoint ran
    argv = spawn.calls[0]["argv"]
    assert argv[0] == "fake-cmd"
    assert "fake-switch" not in argv
    assert "run" not in argv
    assert "--require-session" not in argv
    for tool in ("Edit", "Write", "NotebookEdit", "Bash"):
        assert tool in argv  # write guard: confirmed=True armed the direct path too
    assert "--session-id" in argv
    minted = argv[argv.index("--session-id") + 1]
    assert minted != "s-ok"
    assert out["session_id"] == minted
    store = call_state.CallStateStore(config.call_state_path())
    assert store.get(minted)["account"] == "active@example.com"


def test_direct_invoke_rate_limited_sets_cooldown_and_armed_stop(env, monkeypatch):
    """The active account is NOT exempt from 429 cooldowns or the armed-Stop
    disclosure (Task F, Explicitly Forbidden) — same treatment as any
    selector-path account, just reached via the direct-invoke mechanism,
    and there is nothing to fail over to (no candidate list on this path)."""
    spawn = SpawnRecorder([(1, _RATE_STDOUT, "", False)])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(runner, "_active_account_email", lambda: "active@example.com")

    def _no_selector(*a, **kw):
        raise AssertionError("Direct-invoke must never run the account selector")

    monkeypatch.setattr(accounts, "account_rows", _no_selector)
    out = runner.consult(role="implement", brief="apply the fix",
                         model="fallback-test-2", confirmed=True)
    assert out["failure_class"] == "rate_limited"
    assert out.get("armed_stop") is True
    assert len(spawn.calls) == 1
    store = call_state.CallStateStore(config.call_state_path())
    assert store.in_cooldown("active@example.com") is True


def test_resume_with_fallback_model_stays_direct_no_switcher_wrapper(env, monkeypatch):
    """A resumed session_id pins the ACCOUNT (call_state rule d), but the
    caller's model param decides the launch mechanism for THIS call
    (Task F) — resuming under an fallback tier must stay direct-invoke, never
    wrap the pinned (already-active) account in `switcher run --require-
    session`, which would refuse it outright (Fixed Inputs: --require-
    session raises SessionError for the CURRENT default-login account).

    The active account is mocked to MATCH the pinned row — this is the
    positive control for the account-pinning check added below (adversarial
    findings, SIGNIFICANT x2): a matching active account must still resume
    normally, not be caught by the new mismatch refusal."""
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-fallback", role="implement", account="active@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([
        (0, _ok_stdout(session="s-fallback", model="fallback-test-1"), "", False),
    ])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(runner, "_active_account_email", lambda: "active@example.com")

    def _no_selector(*a, **kw):
        raise AssertionError("resume must never run the account selector")

    monkeypatch.setattr(accounts, "account_rows", _no_selector)
    out = runner.consult(role="implement", brief="continue",
                         session_id="s-fallback", model="fallback-test-1",
                         confirmed=True)
    assert out["status"] == "ok"
    assert out["account"] == "active@example.com"
    argv = spawn.calls[0]["argv"]
    assert argv[0] == "fake-cmd"
    assert "fake-switch" not in argv
    assert "--require-session" not in argv
    assert argv[-2:] == ["-r", "s-fallback"]


def test_resume_with_fallback_model_refuses_on_account_mismatch(env, monkeypatch):
    """SIGNIFICANT finding (x2): call_state.py's own documented rule (d) —
    'the returned row carries the pinned account — the ONLY account a
    resume may target' — was never enforced on the direct-invoke path.
    build_direct_argv() takes no account parameter and never consults
    _active_account_email(), so the subprocess would run against whatever
    is the ambient default login RIGHT NOW, silently ignoring the pin.
    This models a session that was itself minted direct-invoke (pinned to
    whichever account was active AT MINT, per the fresh-mint branch): its
    transcript lives in the ONE shared transcript store rather
    than an isolated per-account profile, so a mismatched resume would NOT
    fail — it would reach that same transcript under the WRONG account's
    credentials (verified: the switcher refuses the active login, which is what
    forces every switcher-wrapped mint into an isolated profile instead).
    The session is pinned to 'active@example.com'; the live active account has
    since become 'someone-else@example.com' — the resume must refuse BEFORE any
    spawn, never silently proceed under the wrong account."""
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-fallback", role="implement", account="active@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([
        (0, _ok_stdout(session="s-fallback", model="fallback-test-1"), "", False),
    ])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(runner, "_active_account_email", lambda: "someone-else@example.com")

    def _no_selector(*a, **kw):
        raise AssertionError("resume must never run the account selector")

    monkeypatch.setattr(accounts, "account_rows", _no_selector)
    with pytest.raises(FableError) as ei:
        runner.consult(role="implement", brief="continue",
                       session_id="s-fallback", model="fallback-test-1",
                       confirmed=True)
    assert ei.value.error_class == "account_mismatch"
    assert "active@example.com" in ei.value.message
    assert "someone-else@example.com" in ei.value.message
    assert spawn.calls == []  # refused BEFORE any spawn — no cost incurred
    # the mismatch is never recorded as a terminal result against either
    # account (nothing to record — the call never reached _attempt)
    assert store.get("s-fallback")["terminal_reason"] == "end_turn"


def test_fable_resume_of_a_non_active_account_stays_switcher_wrapped(env, monkeypatch):
    """A fable-5-1 session pinned to an account that is NOT the current
    login still resumes through the switcher wrapper, which enforces the pin
    structurally. The account_mismatch refusal above stays scoped to the
    Fallback direct tiers — a pin switcher CAN honor is never refused."""
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-pin", role="diagnose", account="b@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([(0, _ok_stdout(session="s-pin"), "", False)])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(runner, "_active_account_email", lambda: "someone-else@example.com")
    out = runner.consult(role="diagnose", brief="continue", session_id="s-pin")
    assert out["status"] == "ok"
    assert out["account"] == "b@example.com"
    argv = spawn.calls[0]["argv"]
    assert argv[0] == "fake-switch"
    assert "--require-session" in argv


def test_fable_resume_of_the_active_account_launches_direct(env, monkeypatch):
    """The counterpart, and the reason the launch path can no longer be
    decided by model tier alone.

    Now that `is_active` is not a selector exclusion, a fable-5-1 session
    can be MINTED on the active account — through the direct argv, because
    that is the only way switcher will launch it. Resuming it wrapped would hit
    `--require-session`'s refusal for exactly the same reason and break
    every such resume. The pinned account being the live login is what
    selects the direct path, not the model."""
    store = call_state.CallStateStore(config.call_state_path())
    store.record_result("s-act", role="diagnose", account="a@example.com",
                        terminal_reason="end_turn", failure_class=None)
    spawn = SpawnRecorder([(0, _ok_stdout(session="s-act"), "", False)])
    monkeypatch.setattr(runner, "_spawn", spawn)
    monkeypatch.setattr(runner, "_active_account_email", lambda: "a@example.com")
    out = runner.consult(role="diagnose", brief="continue", session_id="s-act")
    assert out["status"] == "ok"
    assert out["account"] == "a@example.com"
    argv = spawn.calls[0]["argv"]
    assert argv[0] == "fake-cmd"
    assert "fake-switch" not in argv
    assert "--require-session" not in argv


# ── a real launch of a fake command: the settings drive the process, nothing else ──

_FAKE_COMMAND = '''\
import json, sys
argv = sys.argv[1:]
prompt_file = argv[argv.index("--system-prompt-file") + 1]
record = {
    "argv": argv,
    "stdin": sys.stdin.read(),
    "system_prompt": open(prompt_file, encoding="utf-8").read(),
    "cwd_entries": __import__("os").listdir("."),
}
open(sys.argv[0] + ".record", "w", encoding="utf-8").write(json.dumps(record))
print(json.dumps({"session_id": argv[argv.index("--session-id") + 1], "total_cost_usd": 0.0,
                  "result": "a substantive answer with detail", "is_error": False,
                  "modelUsage": {argv[argv.index("--model") + 1]: {"costUSD": 0.0}}}))
'''


def test_a_direct_consult_launches_the_configured_command_with_the_brief_on_stdin(
    env, fake_cli, tmp_path, monkeypatch
):
    """End to end through the real _spawn: the fake command is a script this test writes. It
    records what it was handed, so the test can assert the brief travelled on stdin only."""
    script = tmp_path / "fake_command.py"
    script.write_text(_FAKE_COMMAND)
    monkeypatch.setenv("NODE_FABLE_COMMAND", json.dumps([sys.executable, str(script)]))
    monkeypatch.setattr(runner, "_active_account_email", lambda snapshot=None: "a@example.com")
    brief = "SENTINEL-BRIEF review the locking"
    out = runner.consult(role="plan", brief=brief, model="fallback-test-1")
    assert out["status"] == "ok"
    assert out["model_used"] == "fallback-test-1"
    assert out["fallback_disclosure"] is not None  # a non-default model answered
    record = json.loads(Path(str(script) + ".record").read_text())
    assert record["stdin"] == brief
    assert all(brief not in a for a in record["argv"]), "the brief must never be on argv"
    assert "--model" in record["argv"] and "fallback-test-1" in record["argv"]
    assert "You are producing an execution plan" in record["system_prompt"]
    assert record["cwd_entries"] == ["system-prompt.md"], "the launch cwd holds only the scratch prompt file"


def test_the_default_model_launches_through_the_switcher_template(env, fake_cli, tmp_path, monkeypatch):
    script = tmp_path / "fake_switcher.py"
    script.write_text(
        "import subprocess, sys\n"
        "account = sys.argv[1]\n"
        "open(sys.argv[0] + '.account', 'w').write(account)\n"
        "rest = sys.argv[2:]\n"
        "assert rest[0] == '--'\n"
        "sys.exit(subprocess.run([sys.executable, " + repr(str(tmp_path / 'fake_command.py')) + "] + rest[1:]).returncode)\n"
    )
    (tmp_path / "fake_command.py").write_text(_FAKE_COMMAND)
    monkeypatch.setenv(
        "NODE_FABLE_SWITCHER_COMMAND", json.dumps([sys.executable, str(script), "{account}", "--"])
    )
    monkeypatch.setattr(
        accounts, "account_rows", lambda snapshot=None, cooldowns=None: _rows("a@example.com")
    )
    out = runner.consult(role="plan", brief="a brief")
    assert out["status"] == "ok"
    assert out["account"] == "a@example.com"
    assert Path(str(script) + ".account").read_text() == "a@example.com"
    assert out["fallback_disclosure"] is None


def test_two_resumes_of_one_session_do_not_delete_each_others_scratch_folder(env, monkeypatch):
    """A second resume made and removed the session's folder before it took the account lock, so
    the running call lost its working directory and the second failed to launch."""
    _wire(monkeypatch, SpawnRecorder([(-1, "", "timeout", True)]), rows=("a@example.com",))
    sid = runner.consult(role="plan", brief="plan it")["session_id"]

    second_is_waiting = threading.Event()
    real_flock = runner.fcntl.flock
    lockers: set[int] = set()

    def flock(fd, op):
        if op & runner.fcntl.LOCK_EX:  # the wait asks again and again, without blocking
            lockers.add(threading.get_ident())
            if len(lockers) == 2:
                second_is_waiting.set()
        return real_flock(fd, op)

    monkeypatch.setattr(runner, "fcntl", types.SimpleNamespace(
        flock=flock, LOCK_EX=runner.fcntl.LOCK_EX, LOCK_UN=runner.fcntl.LOCK_UN, LOCK_NB=runner.fcntl.LOCK_NB,
    ))
    survived: list[bool] = []
    results: list[dict] = []

    def spawn(argv, brief, cwd, timeout):
        if brief == "first":
            marker = Path(cwd) / "still-running"
            marker.write_text("x", encoding="utf-8")
            second.start()
            assert second_is_waiting.wait(10), "the second resume never reached the lock"
            survived.append(marker.exists())
        return 0, _ok_stdout(), "", False

    def resume(brief):
        results.append(runner.consult(role="plan", brief=brief, session_id=sid))

    second = threading.Thread(target=resume, args=("second",))
    monkeypatch.setattr(runner, "_spawn", spawn)
    resume("first")
    second.join(10)

    assert survived == [True]
    assert [r["status"] for r in results] == ["ok", "ok"]


def _hold_account(account="a@example.com"):
    """Another consultation on the account: its lock, held on a second open file."""
    import fcntl
    holder = open(config.locks_dir() / f"{runner._email_slug(account)}.lock", "w", encoding="utf-8")
    fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
    return holder


def test_a_call_that_never_gets_its_account_is_refused_and_leaves_nothing(env, monkeypatch):
    """The wait had no end and sat outside the call's time limit."""
    spawn = SpawnRecorder([(0, _ok_stdout(), "", False)])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    monkeypatch.setattr(runner.config, "timeout_s", lambda: 0.3)
    holder = _hold_account()
    try:
        with pytest.raises(FableError) as refusal:
            runner.consult(role="plan", brief="plan it")
    finally:
        holder.close()
    assert refusal.value.error_class == "account_busy"
    assert spawn.calls == []
    assert json.loads(config.call_state_path().read_text() or "{}").get("sessions", {}) == {}


def test_a_call_cancelled_while_it_waits_for_its_account_never_launches(env, monkeypatch):
    spawn = SpawnRecorder([(0, _ok_stdout(), "", False)])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    holder = _hold_account()
    call = runner.Call()
    runner.bind(call)
    stop = threading.Timer(0.3, runner.cancel, args=(call,))
    stop.start()
    try:
        out = runner.consult(role="plan", brief="plan it")
    finally:
        stop.cancel()
        runner.bind(None)
        holder.close()
    assert spawn.calls == []
    assert out["status"] == "error" and "cancelled before launch" in out["message"]


def test_a_call_runs_once_the_consultation_before_it_ends(env, monkeypatch):
    spawn = SpawnRecorder([(0, _ok_stdout(), "", False)])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    holder = _hold_account()
    free = threading.Timer(0.3, holder.close)
    free.start()
    out = runner.consult(role="plan", brief="plan it")
    free.join()
    assert out["status"] == "ok" and len(spawn.calls) == 1


# --- the fallback ladder on a safeguard stop, and pinned models -------------------------------


def _declined(model="fable-test-1"):
    return (0, json.dumps({"is_error": False, "modelUsage": {model: {}}, "num_turns": 1,
                           "result": "I can't help with that."}), "", False)


def _answered(model):
    return (0, _ok_stdout(model=model), "", False)


def _stops(tmp_path=None):
    from node_fable import safeguard_log
    path = safeguard_log.path()
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_declined_prompt_goes_to_the_next_model_and_is_recorded(env, monkeypatch):
    spawn = SpawnRecorder([_declined(), _answered("fallback-test-1")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="plan the SENTINEL work")
    assert out["status"] == "ok" and out["model_used"] == "fallback-test-1"
    assert [(r["model"], r["outcome"]) for r in out["fallback_chain"]] == [
        ("fable-test-1", "refused"), ("fallback-test-1", "ok")]
    assert out["result"].startswith(out["fallback_notice"]) and "fable-test-1 declined" in out["fallback_notice"]
    # the rung picked its account with the selector, not from the active login
    assert out["account"] == "a@example.com"
    assert spawn.calls[1]["argv"][:3] == ["fake-switch", "run", "a@example.com"]
    rows = _stops()
    assert len(rows) == 1 and rows[0]["model"] == "fable-test-1" and rows[0]["role"] == "plan"
    assert rows[0]["brief"] == "plan the SENTINEL work" and rows[0]["reply"] == "I can't help with that."
    assert rows[0]["system_prompt"] and "@" not in (rows[0]["account"] or "")


def test_the_ladder_starts_below_the_model_that_was_asked_for(env, monkeypatch):
    spawn = SpawnRecorder([_declined("fallback-test-1"), _answered("fallback-test-2")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    monkeypatch.setattr(runner, "_active_account_email", lambda snapshot=None: "active@example.com")
    out = runner.consult(role="plan", brief="x", model="fallback-test-1")
    assert [r["model"] for r in out["fallback_chain"]] == ["fallback-test-1", "fallback-test-2"]


def test_when_every_model_declines_the_caller_is_told_and_each_prompt_is_kept(env, monkeypatch):
    spawn = SpawnRecorder([_declined(), _declined("fallback-test-1"), _declined("fallback-test-2")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["failure_class"] == "refused" and len(out["fallback_chain"]) == 3
    assert "no later configured model answered" in out["message"]
    assert [r["model"] for r in _stops()] == ["fable-test-1", "fallback-test-1", "fallback-test-2"]


def test_a_rate_limited_rung_is_passed_over(env, monkeypatch):
    spawn = SpawnRecorder([_declined(), (1, _RATE_STDOUT, "", False), _answered("fallback-test-2")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["status"] == "ok"
    assert [r["outcome"] for r in out["fallback_chain"]] == ["refused", "rate_limited", "ok"]


def test_another_failure_ends_the_walk(env, monkeypatch):
    spawn = SpawnRecorder([_declined(), (-1, "", "timeout", True)])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["failure_class"] == "timeout" and len(spawn.calls) == 2
    assert [r["outcome"] for r in out["fallback_chain"]] == ["refused", "timeout"]


def test_an_armed_call_that_is_declined_is_recorded_and_never_tried_elsewhere(env, monkeypatch):
    spawn = SpawnRecorder([_declined()])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="implement", brief="apply it", confirmed=True)
    assert out["failure_class"] == "refused" and "fallback_chain" not in out
    assert len(spawn.calls) == 1
    assert [(r["model"], r["armed"]) for r in _stops()] == [("fable-test-1", True)]


def test_a_declined_resume_is_recorded_and_never_tried_elsewhere(env, monkeypatch):
    spawn = SpawnRecorder([_answered("fable-test-1"), _declined()])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    sid = runner.consult(role="plan", brief="first")["session_id"]
    out = runner.consult(role="plan", brief="second", session_id=sid)
    assert out["failure_class"] == "refused" and "fallback_chain" not in out
    assert len(spawn.calls) == 2 and len(_stops()) == 1


def test_a_session_a_fallback_rung_started_resumes_through_the_switcher(env, monkeypatch):
    spawn = SpawnRecorder([_declined(), _answered("fallback-test-1"), _answered("fallback-test-1")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    sid = runner.consult(role="plan", brief="first")["session_id"]
    assert call_state.CallStateStore(config.call_state_path()).get(sid)["via"] == "switcher"
    out = runner.consult(role="plan", brief="second", session_id=sid, model="fallback-test-1")
    assert out["status"] == "ok"
    assert spawn.calls[2]["argv"][:3] == ["fake-switch", "run", "a@example.com"]


def test_the_record_drops_old_rows_and_is_owner_only(env, monkeypatch):
    from node_fable import safeguard_log
    now = [1_000_000_000.0]
    monkeypatch.setattr(safeguard_log.time, "time", lambda: now[0])
    row = dict(role="plan", model="m", effort="high", session_id="s", armed=False, account="a@example.com",
               system_prompt="sp", brief="b", reply="r")
    assert safeguard_log.record(**row)
    now[0] += (safeguard_log.KEEP_DAYS + 1) * 86400
    assert safeguard_log.record(**dict(row, session_id="later"))
    assert [r["session_id"] for r in _stops()] == ["later"]
    assert safeguard_log.path().stat().st_mode & 0o777 == 0o600


def _pin(monkeypatch, *, active, held=True, model="fallback-test-1"):
    monkeypatch.setenv("NODE_FABLE_PINNED_ACCOUNTS", json.dumps({model: "pin@example.com"}))
    accounts_held = [types.SimpleNamespace(email="pin@example.com", is_active=active)] if held else []
    monkeypatch.setattr(runner.account_snapshot, "accounts_snapshot",
                        lambda: types.SimpleNamespace(accounts=accounts_held))

    def _no_selector(*a, **kw):
        raise AssertionError("a pinned model must never run the account selector")

    monkeypatch.setattr(accounts, "account_rows", _no_selector)


@pytest.mark.parametrize("active, prefix", [(False, ["fake-switch", "run", "pin@example.com"]), (True, ["fake-cmd"])])
def test_a_pinned_model_runs_on_its_account_whichever_login_is_active(env, monkeypatch, active, prefix):
    spawn = SpawnRecorder([_answered("fallback-test-1")])
    monkeypatch.setattr(runner, "_spawn", spawn)
    _pin(monkeypatch, active=active)
    monkeypatch.setattr(runner, "_active_account_email", lambda snapshot=None: "someone-else@example.com")
    out = runner.consult(role="plan", brief="x", model="fallback-test-1")
    assert out["status"] == "ok" and out["account"] == "pin@example.com"
    assert spawn.calls[0]["argv"][:len(prefix)] == prefix
    assert out["fallback_disclosure"] is None  # the model that was asked for answered
    assert "fallback-test-1" not in runner.direct_invoke_models()


def test_a_pinned_model_whose_account_is_missing_is_refused_before_launch(env, monkeypatch):
    spawn = SpawnRecorder([])
    monkeypatch.setattr(runner, "_spawn", spawn)
    _pin(monkeypatch, active=False, held=False)
    with pytest.raises(FableError) as refusal:
        runner.consult(role="plan", brief="x", model="fallback-test-1")
    assert refusal.value.error_class == "pinned_account_unavailable" and spawn.calls == []


def test_a_pinned_model_does_not_resume_a_session_from_another_account(env, monkeypatch):
    spawn = SpawnRecorder([_answered("fable-test-1")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    sid = runner.consult(role="plan", brief="first")["session_id"]
    monkeypatch.setenv("NODE_FABLE_PINNED_ACCOUNTS", json.dumps({"fallback-test-1": "pin@example.com"}))
    with pytest.raises(FableError) as refusal:
        runner.consult(role="plan", brief="second", session_id=sid, model="fallback-test-1")
    assert refusal.value.error_class == "account_mismatch" and len(spawn.calls) == 1


def test_a_pin_for_a_model_that_is_not_listed_is_refused_by_name(env, monkeypatch):
    monkeypatch.setenv("NODE_FABLE_PINNED_ACCOUNTS", json.dumps({"not-a-model": "pin@example.com"}))
    with pytest.raises(FableError) as refusal:
        config.pinned_accounts()
    assert refusal.value.error_class == "invalid_setting" and "not-a-model" in str(refusal.value)


def _unavailable(status=404, text="There's an issue with the selected model (m). It may not exist or you may not have access to it."):
    return (1, json.dumps({"is_error": True, "api_error_status": status, "terminal_reason": "api_error",
                           "result": text, "total_cost_usd": 0}), "", False)


@pytest.mark.parametrize("rung", [
    _unavailable(),
    _unavailable(403, "API Error: 403 Your account does not have access to model m"),
    _unavailable(400, "API Error: 400 model: m is not supported"),
], ids=["404", "403 naming the model", "400 naming the model"])
def test_a_model_the_account_cannot_use_is_passed_over(env, monkeypatch, rung):
    spawn = SpawnRecorder([_declined(), rung, _answered("fallback-test-2")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["status"] == "ok" and out["model_used"] == "fallback-test-2"
    assert [r["outcome"] for r in out["fallback_chain"]] == ["refused", "model_unavailable", "ok"]


def test_an_error_that_is_not_about_the_model_still_ends_the_walk(env, monkeypatch):
    spawn = SpawnRecorder([_declined(), _unavailable(400, "API Error: 400 prompt is too long")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["failure_class"] == "subprocess_error" and out["model_unavailable"] is False
    assert len(spawn.calls) == 2


def test_the_model_asked_for_being_unavailable_is_an_error_and_starts_no_walk(env, monkeypatch):
    spawn = SpawnRecorder([_unavailable()])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["failure_class"] == "subprocess_error" and out["model_unavailable"] is True
    assert len(spawn.calls) == 1 and "fallback_chain" not in out


@pytest.mark.parametrize("text", [
    "API Error: 400 prompt is too long for this model",
    "API Error: 400 max_tokens exceeds the limit for this model",
    "API Error: 400 This request appears to violate our Usage Policy. Try a different model.",
])
def test_an_error_that_only_mentions_the_model_still_ends_the_walk(env, monkeypatch, text):
    spawn = SpawnRecorder([_declined(), _unavailable(400, text)])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["model_unavailable"] is False and len(spawn.calls) == 2


def test_the_walk_logs_each_step_and_never_the_brief(env, monkeypatch, caplog):
    spawn = SpawnRecorder([_declined(), _unavailable(), _answered("fallback-test-2")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    with caplog.at_level("WARNING", logger="node_fable"):
        runner.consult(role="plan", brief="BRIEF-TEXT-MARKER")
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("node_fable")]
    assert any(line.startswith("model declined, trying the next one") for line in lines)
    assert any("passed over" in line and "reason=model_unavailable" in line for line in lines)
    assert any(line.startswith("fallback answered model=") for line in lines)
    assert not any("BRIEF-TEXT-MARKER" in line for line in lines)


def _safeguard(category="cyber"):
    """The result the command prints for a safeguard stop, captured from a fake model service."""
    return (1, json.dumps({"type": "result", "subtype": "success", "is_error": True, "stop_reason": "refusal",
                           "terminal_reason": "api_error", "api_error_status": None, "safety_stops": 2, "total_cost_usd": 0.0004,
                           "result": f"API Error: Fable 5.2's safeguards flagged this message. Try rephrasing.\n\nDetails: `[{category}]`\n\nMessage ID: msg_1"}), "", False)


def test_a_real_safeguard_stop_walks_on_and_is_recorded_with_its_category(env, monkeypatch):
    spawn = SpawnRecorder([_safeguard(), _answered("fallback-test-1")])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x")
    assert out["status"] == "ok" and [r["outcome"] for r in out["fallback_chain"]] == ["refused", "ok"]
    from node_fable import safeguard_log
    rows = [json.loads(line) for line in safeguard_log.path().read_text().splitlines()]
    assert [(r["category"], r["brief"]) for r in rows] == [("cyber", "x")]


@pytest.mark.parametrize("category, advice", [("cyber", "Rework the brief"), ("reasoning_extraction", "word for word")])
def test_a_safeguard_stop_is_refused_and_names_the_category(category, advice):
    rc, out, err, timed_out = _safeguard(category)
    got = runner.classify(rc, out, err, timed_out, account="a@example.com", model="m", session_id="s")
    assert got["failure_class"] == "refused" and got["safeguard_category"] == category and advice in got["message"]


def test_an_armed_safeguard_stop_never_walks(env, monkeypatch):
    spawn = SpawnRecorder([_safeguard()])
    _wire(monkeypatch, spawn, rows=("a@example.com",))
    out = runner.consult(role="plan", brief="x", confirmed=True)
    assert out["failure_class"] == "refused" and len(spawn.calls) == 1 and "fallback_chain" not in out


@pytest.mark.parametrize("stops, models, said", [(2, ["fable-test-1", "other"], True), (0, ["fable-test-1", "other"], False),
                                                 (1, ["fable-test-1"], False)])
def test_a_model_change_the_command_made_itself_is_disclosed(fake_cli, stops, models, said):
    data = {"result": "answer", "safety_stops": stops, "modelUsage": {m: {"costUSD": 1.0 / (i + 1)} for i, m in enumerate(models)}}
    out = runner._ok_payload(data, role="plan", effort="high", account="a@example.com")
    assert ("SWITCHED MODELS BY ITSELF" in (out["fallback_disclosure"] or "")) is said
