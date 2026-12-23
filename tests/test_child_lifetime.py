"""A consultation must not outlive the server that launched it, or the call that asked for it.

Each case starts the real server on stdio with a fake command that ignores the polite
signals and starts a child of its own, then ends the server one way and checks that both
processes are gone. No account is used and nothing is spent.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from node_fable import runner

SERVER = Path(__file__).resolve().parent.parent / "services" / "node-fable-mcp.py"

_STUBBORN = """
import os, signal, subprocess, sys, time
for name in ("SIGINT", "SIGTERM", "SIGHUP"):
    signal.signal(getattr(signal, name), signal.SIG_IGN)
grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
with open(sys.argv[1] + ".part", "w") as fh:
    fh.write(f"{os.getpid()} {grandchild.pid}")
os.replace(sys.argv[1] + ".part", sys.argv[1])
time.sleep(120)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def _wait_until(condition, seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(0.02)


@pytest.fixture
def running(tmp_path, fake_cli, monkeypatch):
    """A server with one consultation in flight: (server process, its two child pids, send, replies)."""
    pids_file = tmp_path / "pids"
    fake = tmp_path / "stubborn.py"
    fake.write_text(_STUBBORN, encoding="utf-8")
    accounts = tmp_path / "accounts.py"
    accounts.write_text(
        'print(\'{"accounts": [{"email": "a@example.com", "is_active": true, "windows": []}]}\')\n',
        encoding="utf-8",
    )
    env = dict(
        os.environ,
        NODE_FABLE_COMMAND=json.dumps([sys.executable, str(fake), str(pids_file)]),
        NODE_FABLE_ACCOUNTS_COMMAND=json.dumps([sys.executable, str(accounts)]),
        NODE_FABLE_ACCOUNTS="a@example.com",
        NODE_FABLE_STATE_DIR=str(tmp_path / "state"),
        NODE_FABLE_MCP_CENSUS_PATH=str(tmp_path / "no-census.json"),
        NODE_FABLE_MCP_REGISTRY_PATHS=json.dumps([]),
        PYTHONDONTWRITEBYTECODE="1",
    )
    server = subprocess.Popen(
        [sys.executable, str(SERVER)], env=env, cwd=tmp_path, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    replies: dict[int, dict] = {}

    def read():
        for line in server.stdout:
            message = json.loads(line)
            if "id" in message:
                replies[message["id"]] = message

    threading.Thread(target=read, daemon=True).start()

    def send(method, params, request_id=None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        server.stdin.write(json.dumps(message) + "\n")
        server.stdin.flush()

    pids: list[int] = []
    try:
        send("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                            "clientInfo": {"name": "lifetime-test", "version": "0"}}, 1)
        _wait_until(lambda: 1 in replies, 30, "no initialize reply")
        send("notifications/initialized", {})
        send("tools/call", {"name": "fable_consult", "arguments": {
            "role": "plan", "brief": "plan it", "model": "fallback-test-1"}}, 2)
        _wait_until(lambda: pids_file.exists() or 2 in replies, 30, "the command never started")
        assert pids_file.exists(), replies[2]
        pids[:] = [int(p) for p in pids_file.read_text().split()]
        yield server, pids, send, replies
    finally:
        for pid in [server.pid, *pids]:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        server.wait(timeout=10)


def _both_die(pids, seconds: float) -> None:
    _wait_until(lambda: not any(_alive(p) for p in pids), seconds,
                f"still running: {[p for p in pids if _alive(p)]}")


# A client that ends a session sends a signal and kills the server well under half a second
# later, so the children have to die at once rather than after a grace period.
@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_a_signalled_server_takes_its_consultation_with_it(running, signum):
    server, pids, _, _ = running
    server.send_signal(signum)
    _both_die(pids, 1.0)
    server.wait(timeout=10)
    assert server.returncode == -signum


def test_a_server_whose_stdin_closes_takes_its_consultation_with_it(running):
    server, pids, _, _ = running
    server.stdin.close()
    _both_die(pids, 3.0)
    server.wait(timeout=10)


def test_a_cancelled_call_kills_its_consultation_and_leaves_the_server_up(running):
    server, pids, send, replies = running
    send("notifications/cancelled", {"requestId": 2, "reason": "test"})
    _both_die(pids, 15.0)
    send("tools/list", {}, 3)
    _wait_until(lambda: 3 in replies, 15, "the server stopped answering")
    assert server.poll() is None


def test_a_call_cancelled_before_launch_never_launches(tmp_path, fake_cli, monkeypatch):
    launched = tmp_path / "launched"
    call = runner.Call()
    runner.cancel(call)
    runner.bind(call)
    try:
        rc, _, err, timed_out = runner._spawn(
            [sys.executable, "-c", f"open({str(launched)!r}, 'w').close()"], "brief", str(tmp_path), 10,
        )
    finally:
        runner.bind(None)
    assert (rc, err, timed_out) == (-1, "cancelled before launch", False)
    assert not launched.exists()
