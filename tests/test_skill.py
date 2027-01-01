"""The served skill states what the code does, and each SDK major serves what it can."""

from __future__ import annotations

import ast
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from node_fable import call_state, errors, runner

SERVICES = Path(__file__).resolve().parent.parent / "services"
SKILL = SERVICES / "skills" / "fable-consultations" / "SKILL.md"
TEXT = SKILL.read_text(encoding="utf-8")
URI = "skill://fable-consultations/SKILL.md"
_spec = importlib.util.spec_from_file_location("nfm_skill_server", str(SERVICES / "node-fable-mcp.py"))
ENTRY = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ENTRY)
SERVED = ENTRY.sdk.MCP_MAJOR == 2 and importlib.util.find_spec("yaml") is not None


def _classes_in_code() -> set[str]:
    found = set()
    for path in SERVICES.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "FableError":
                found |= {a.value for a in node.args[:1] if isinstance(a, ast.Constant) and isinstance(a.value, str)}
            elif isinstance(node, ast.Dict):
                found |= {v.value for k, v in zip(node.keys, node.values) if isinstance(getattr(v, "value", None), str)
                          and getattr(k, "value", "") in ("error_class", "failure_class")}
    return found


def test_the_tables_name_exactly_the_classes_the_code_returns():
    rows = [line.split("|")[1] for line in TEXT.splitlines() if line.startswith("| `")]
    named = {name for cell in rows for name in re.findall(r"`([a-z_]+)`", cell)}
    in_code = _classes_in_code()
    assert len(in_code) > 15, in_code
    assert named == in_code


@pytest.mark.parametrize("failure_class, stops", [("rate_limited", True), ("timeout", True),
                                                  ("subprocess_error", True), ("refused", False)])
def test_armed_stop_follows_the_code(failure_class, stops):
    payload = {"failure_class": failure_class}
    runner._apply_armed_stop(payload)
    assert payload.get("armed_stop", False) is stops


def test_the_resume_rules_follow_the_code(tmp_path):
    store = call_state.CallStateStore(tmp_path / "s.json")
    store.record_pending("plan-one", role="plan", account="a")
    for role in ("review_diff", "adversarial_review"):
        with pytest.raises(errors.FableError) as refusal:
            call_state.validate_resume(store, "plan-one", role)
        assert refusal.value.error_class == "self_review"
    assert call_state.validate_resume(store, "plan-one", "implement")["account"] == "a"


def _ask(tmp_path, method: str, params: dict) -> dict:
    hello = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}
    env = dict(os.environ, NODE_FABLE_STATE_DIR=str(tmp_path), PYTHONDONTWRITEBYTECODE="1")
    with subprocess.Popen([sys.executable, str(SERVICES / "node-fable-mcp.py")], env=env, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        for message in ({"id": 1, "method": "initialize", "params": hello},
                        {"method": "notifications/initialized"}, {"id": 2, "method": method, "params": params}):
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        proc.stdin.flush()
        reply = {}
        while reply.get("id") != 2:
            reply = json.loads(proc.stdout.readline())
        proc.kill()
    return reply


def test_a_2x_server_serves_the_skill_and_a_1x_server_still_starts(tmp_path):
    listed = _ask(tmp_path, "resources/list", {}).get("result", {}).get("resources", [])
    assert (URI in [r["uri"] for r in listed]) is SERVED, listed
    if SERVED:
        read = _ask(tmp_path, "resources/read", {"uri": URI})["result"]["contents"][0]["text"]
        assert read == TEXT


def test_a_server_that_cannot_serve_the_skill_says_why(tmp_path):
    env = dict(os.environ, NODE_FABLE_STATE_DIR=str(tmp_path), PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, str(SERVICES / "node-fable-mcp.py")], env=env, input="",
                          capture_output=True, text=True, timeout=60)
    assert ("skills not served (" in done.stderr) is not SERVED, done.stderr[-300:]


def test_the_instructions_name_the_skill_file_only_when_it_is_served():
    text = ENTRY.mcp.instructions
    assert (str(SKILL) in text and URI in text) is SERVED
    assert len(text) <= 2048 - 120, "leave room for a longer checkout path on another node"


def _registered_tools() -> set[str]:
    tree = ast.parse((SERVICES / "node-fable-mcp.py").read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any("mcp.tool" in ast.unparse(d) for d in node.decorator_list)}


def test_every_fable_tool_the_skill_names_is_registered_and_both_are_named():
    named = set(re.findall(r"`(fable_\w+)`", TEXT))
    assert named <= _registered_tools(), named
    assert _registered_tools() <= named, _registered_tools()


def test_the_confirmed_guard_the_skill_names_is_a_real_parameter():
    assert "Leave `confirmed` false to read only." in TEXT
    assert "confirmed" in inspect.signature(ENTRY.fable_consult).parameters


def test_the_progress_interval_the_skill_states_is_the_code_default():
    stated = re.findall(r"every (\d+) seconds", TEXT)
    assert [float(seconds) for seconds in stated] == [ENTRY.PROGRESS_EVERY_S], stated


def test_review_diff_never_resumes_as_the_skill_says_and_the_code_does(tmp_path):
    assert "- `review_diff` never resumes." in TEXT
    store = call_state.CallStateStore(tmp_path / "s.json")
    store.record_pending("plan-one", role="plan", account="a")
    with pytest.raises(errors.FableError) as refusal:
        call_state.validate_resume(store, "plan-one", "review_diff")
    assert refusal.value.error_class == "self_review"


def test_the_passed_over_mark_the_skill_names_is_the_one_the_walk_writes():
    skill = (Path(__file__).resolve().parents[1] / "services/skills/fable-consultations/SKILL.md").read_text()
    source = (Path(__file__).resolve().parents[1] / "services/node_fable/runner.py").read_text()
    assert "`model_unavailable`" in skill and 'outcome = "model_unavailable"' in source


def test_the_skill_says_when_to_name_mythos_and_when_not():
    said = " ".join(TEXT.split())
    for fact in ("same underlying model", "Only organizations that Anthropic verified", "Never a way round a decline",
                 "never climbs to Mythos by itself", "`selector_would_pick` does not speak for it", "Never invent an approval"):
        assert fact in said, fact
    for field in ("model_used", "fallback_chain", "fallback_disclosure", "safeguard_category"):
        assert f"`{field}`" in TEXT and f'"{field}"' in (SERVICES / "node_fable" / "runner.py").read_text(encoding="utf-8")


def test_the_tool_text_and_the_instructions_name_mythos():
    tool = next(t for t in ENTRY.mcp._tool_manager.list_tools() if t.name == "fable_consult")
    param = inspect.signature(ENTRY.fable_consult, eval_str=True).parameters["model"].annotation.__metadata__[0].description
    assert "never a way round a Fable decline" in tool.description and "Mythos" in param and "Mythos" in ENTRY.INSTRUCTIONS


def test_the_skill_says_what_a_caller_cannot_guess():
    text = " ".join((Path(__file__).resolve().parents[1] / "services/skills/fable-consultations/SKILL.md").read_text().split())
    for fact in ("a second Mythos call waits for the first", "`waited_s`", "running total of the session", "A tracker is never found by name", "check file"):
        assert fact in text, fact
