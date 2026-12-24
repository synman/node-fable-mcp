"""What a running server writes about its own work, and what it never writes."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sys
from pathlib import Path

import pytest

from node_fable import logs, runner

SERVER = Path(__file__).resolve().parent.parent / "services" / "node-fable-mcp.py"
BRIEF = "SENTINEL-BRIEF review the locking"
ACCOUNT = "sentinel.person@example.com"

_FAKE = """\
import json, sys
argv = sys.argv[1:]
sys.stdin.read()
print(json.dumps({"session_id": argv[argv.index("--session-id") + 1], "total_cost_usd": 0.25,
                  "result": "SENTINEL-REPLY a long enough answer", "is_error": False,
                  "modelUsage": {argv[argv.index("--model") + 1]: {"costUSD": 0.25}}}))
"""


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("NODE_FABLE_LOG_SWITCH", str(tmp_path / "log-switch"))
    names = (None, "node_fable")
    before = {n: logging.getLogger(n).level for n in names}
    spec = importlib.util.spec_from_file_location("nfm_log_server", str(SERVER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.switch.interval = module.switch._next = 0  # every call re-reads the switch
    yield module
    for name, level in before.items():
        logging.getLogger(name).setLevel(level)


@pytest.fixture
def consult(server, fake_cli, tmp_path, monkeypatch):
    script = tmp_path / "fake_command.py"
    script.write_text(_FAKE)
    monkeypatch.setenv("NODE_FABLE_COMMAND", json.dumps([sys.executable, str(script)]))
    monkeypatch.setattr(runner, "_active_account_email", lambda snapshot=None: ACCOUNT)

    def call(**over):
        args = {"role": "plan", "brief": BRIEF, "model": "fallback-test-1", **over}
        return json.loads(asyncio.run(server.fable_consult(**args)))

    return call


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name.startswith("node_fable")]


def test_a_consultation_writes_its_attempt_and_its_outcome(consult, caplog):
    assert consult()["status"] == "ok"
    lines = "\n".join(_lines(caplog))
    assert "consultation start role=plan account=" + logs.account_tag(ACCOUNT) in lines
    assert "consultation end role=plan" in lines and "status=ok" in lines and "cost_usd=0.25" in lines
    assert "tool fable_consult status=ok failure=- ms=" in lines


def test_a_refused_call_is_a_warning_that_names_the_code(consult, caplog):
    assert consult(role="nonsense")["status"] != "ok"
    found = [r for r in caplog.records if r.getMessage().startswith("tool fable_consult status=")]
    assert [r.levelno for r in found] == [logging.WARNING]
    assert "failure=invalid_role" in found[0].getMessage()


def test_no_brief_reply_or_address_reaches_a_line_at_debug(consult, caplog, server):
    server.switch.path.write_text("DEBUG\n")
    consult()
    lines = "\n".join(_lines(caplog))
    assert any(r.levelno == logging.DEBUG for r in caplog.records if r.name.startswith("node_fable"))
    for word in ("SENTINEL-BRIEF", "SENTINEL-REPLY", "sentinel.person"):
        assert word not in lines, word


def test_the_switch_file_changes_a_running_server_and_removing_it_goes_back(consult, server):
    level = logging.getLogger("node_fable")
    consult(role="nonsense")
    assert level.level == logging.INFO
    server.switch.path.write_text("DEBUG\n")
    consult(role="nonsense")
    assert level.level == logging.DEBUG
    server.switch.path.unlink()
    consult(role="nonsense")
    assert level.level == logging.INFO


def test_an_internal_error_is_logged_without_its_words(server, caplog, monkeypatch):
    def boom(**_):
        raise RuntimeError("SENTINEL-WORDS")

    monkeypatch.setattr(runner, "consult", boom)
    asyncio.run(server.fable_consult(role="plan", brief="b"))
    lines = "\n".join(_lines(caplog))
    assert "tool fable_consult internal error type=RuntimeError at=test_logging.py:" in lines
    assert "SENTINEL-WORDS" not in lines


def test_the_switch_path_defaults_under_the_config_folder():
    path = logs.default_switch_path()
    assert path.parent.name == "node-fable-mcp" and path.name == "log-switch"


def test_a_broken_config_file_does_not_stop_the_setup(tmp_path, monkeypatch, caplog):
    broken = tmp_path / "config.json"
    broken.write_text("{not json")
    monkeypatch.setenv("NODE_FABLE_CONFIG", str(broken))
    before = logging.getLogger().level, logging.getLogger("node_fable").level
    try:
        logs.start()
    finally:
        logging.getLogger().setLevel(before[0])
        logging.getLogger("node_fable").setLevel(before[1])
    assert "log settings unreadable type=SettingsError" in "\n".join(_lines(caplog))
