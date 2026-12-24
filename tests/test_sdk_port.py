"""The port to both SDK majors: progress while a consultation runs, writes at once."""

from __future__ import annotations

import functools
import importlib.util
import json
import logging
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import pytest

from node_fable import call_state

SERVER = Path(__file__).resolve().parent.parent / "services" / "node-fable-mcp.py"
_spec = importlib.util.spec_from_file_location("nfm_port_server", str(SERVER))
ENTRY = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ENTRY)

_SLOW_SERVER = """
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location("srv", sys.argv[1])
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
srv.PROGRESS_EVERY_S = 0.05
srv.runner.consult = lambda **kw: (time.sleep(0.6), {"status": "ok"})[1]
srv.main()
"""


@pytest.mark.parametrize("meta", [{"progressToken": "t1"}, {}], ids=["token", "no_token"])
def test_a_long_consultation_sends_progress_only_on_a_callers_token(tmp_path, meta):
    hello = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}
    call = {"name": "fable_consult", "arguments": {"role": "plan", "brief": "x"}, "_meta": meta}
    messages = [{"id": 1, "method": "initialize", "params": hello}, {"method": "notifications/initialized"},
                {"id": 2, "method": "tools/call", "params": call}]
    env = dict(os.environ, NODE_FABLE_STATE_DIR=str(tmp_path), PYTHONDONTWRITEBYTECODE="1")
    with subprocess.Popen([sys.executable, "-c", _SLOW_SERVER, str(SERVER)], env=env, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        for message in messages:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        proc.stdin.flush()
        seen = []
        while not seen or seen[-1].get("id") != 2:
            seen.append(json.loads(proc.stdout.readline()))
        proc.kill()
    beats = [m["params"] for m in seen if m.get("method") == "notifications/progress"]
    if meta:
        assert len(beats) >= 3 and {b["progressToken"] for b in beats} == {"t1"}, seen
        assert {b.get("message") for b in beats} == {"consultation running"}, beats
        progress = [b["progress"] for b in beats]
        assert all(a < b for a, b in zip(progress, progress[1:])), progress
        assert progress[-1] > 0, progress
    else:
        assert beats == [], seen
    assert '"status": "ok"' in seen[-1]["result"]["content"][0]["text"]


def test_the_progress_interval_defaults_to_one_minute():
    assert ENTRY.PROGRESS_EVERY_S == 60.0


def test_a_failing_progress_report_leaves_the_consultation_alone(monkeypatch):
    calls = []

    class Gone:
        async def report_progress(self, *args, **kwargs):
            calls.append(args)
            raise RuntimeError("stream gone")

    monkeypatch.setattr(ENTRY, "PROGRESS_EVERY_S", 0.01)
    monkeypatch.setattr(ENTRY.runner, "consult", lambda **kw: (time.sleep(0.2), {"status": "ok"})[1])
    out = anyio.run(functools.partial(ENTRY.fable_consult, role="plan", brief="x", ctx=Gone()))
    assert len(calls) == 1 and json.loads(out)["status"] == "ok"


def test_the_2x_sdk_does_not_log_each_refused_call():
    level = logging.getLogger("mcp.server.mcpserver.server").level
    assert ENTRY.sdk.MCP_MAJOR == 1 or level == logging.WARNING


def test_call_state_writes_at_once_all_land(tmp_path, monkeypatch):
    """Tools run on worker threads on mcp 2.x, so two calls can write together."""
    read = call_state.CallStateStore._read_locked
    # the pause holds open the gap a missing lock would lose writes in
    monkeypatch.setattr(call_state.CallStateStore, "_read_locked",
                        lambda self, fh: (read(self, fh), time.sleep(0.02))[0])
    store = call_state.CallStateStore(tmp_path / "call-state.json")
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda i: store.record_pending(f"s{i}", role="plan", account="a"), range(6)))
    assert len(json.loads(store.path.read_text())["sessions"]) == 6
