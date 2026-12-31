"""No tool answer is too large to send.

A stdio client can close a server that writes too much in one message. Each tool here is made to
answer with far more than the limit, through the real server on stdio, and the line it writes is measured.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVICES = Path(__file__).resolve().parent.parent / "services"
if str(SERVICES) not in sys.path:
    sys.path.insert(0, str(SERVICES))

from node_fable import answer_size  # noqa: E402

DRIVER = """
import importlib.util, json, sys
from pathlib import Path
services = Path(sys.argv[1])
sys.path.insert(0, str(services))
spec = importlib.util.spec_from_file_location("server_under_test", services / "node-fable-mcp.py")
server = importlib.util.module_from_spec(spec)
sys.modules["server_under_test"] = server
spec.loader.exec_module(server)
rows = [{"email": f"a{n}@example.com", "text": 'a "quoted" row ' * 8} for n in range(60_000)]
server.runner.consult = lambda **kwargs: {"status": "ok", "session_id": "s-1", "accounts": rows}
server.config.call_state_path = lambda: Path("state.json")
server.accounts.account_rows = lambda **kwargs: rows
server.accounts.select = lambda found: []
server.main()
"""


class Client:
    """One raw stdio client: a request, then the line that answers it and the bytes of that line."""

    def __init__(self, work, driver=DRIVER, env=None):
        script = work / "driver.py"
        script.write_text(driver, encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, str(script), str(SERVICES)], cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=(work / "err").open("w"), env={**os.environ, **(env or {}), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.last = 0
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _write(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def ask(self, method, params):
        self.last += 1
        self._write({"jsonrpc": "2.0", "id": self.last, "method": method, "params": params})
        for line in self.process.stdout:
            message = json.loads(line)
            if message.get("id") == self.last and "method" not in message:
                return message["result"], len(line)
        raise AssertionError("the server closed")

    def call(self, name, arguments):
        result, size = self.ask("tools/call", {"name": name, "arguments": arguments})
        return result["content"][0]["text"], size

    def end(self):
        self.process.kill()
        self.process.wait(timeout=10)


def _arguments(tool):
    """A value for each argument the tool requires, with the write confirmed: nothing behind it is real."""
    schema = tool["inputSchema"]
    sample = {"string": "a@b", "integer": 1, "array": ["x"]}
    given = {name: sample[schema["properties"][name].get("type", "string")] for name in schema.get("required", [])}
    if "confirmed" in schema["properties"]:
        given["confirmed"] = True
    return {**given, **ARGUMENTS.get(tool["name"], {})}


ARGUMENTS = {"fable_consult": {"role": "plan"}}


def test_every_tool_cuts_an_answer_that_is_too_large(tmp_path):
    client = Client(tmp_path, env={"HOME": str(tmp_path)})
    try:
        tools = client.ask("tools/list", {})[0]["tools"]
        assert len(tools) == 3
        for tool in [t for t in tools if t["name"] != "fable_prepare"]:  # its answer holds no account rows
            text, size = client.call(tool["name"], _arguments(tool))
            answer = json.loads(text)
            assert size <= answer_size.LIMIT_BYTES, (tool["name"], size)
            assert size > answer_size.LIMIT_BYTES / 2, (tool["name"], size)  # cut to fit, not emptied
            assert answer["status"] == "ok", tool["name"]
            assert answer["answer_cut"]["full_bytes"] > 16_000_000, tool["name"]
            assert "session_id" in answer["answer_cut"]["note"]
            fields = answer["answer_cut"]["fields"]
            assert fields["accounts"]["total"] == 60_000, (tool["name"], fields)
            assert fields["accounts"]["shown"] == len(answer["accounts"]) > 0, tool["name"]
    finally:
        client.end()


def _cut(body, **kwargs):
    text = answer_size.fit(json.dumps(body), **kwargs)
    assert answer_size.sent_bytes(text) <= kwargs.get("limit", answer_size.LIMIT_BYTES)
    return json.loads(text)


def test_an_answer_that_fits_is_sent_as_it_was():
    text = '{"b":  1, "a": [1,2]}'
    assert answer_size.fit(text) is text


def test_a_long_text_is_cut_and_its_neighbours_stay():
    answer = _cut({"status": "written", "id": "abc", "body": 'say "hi" \u00e9\n' * 200_000})
    assert (answer["status"], answer["id"]) == ("written", "abc")
    assert answer["answer_cut"]["fields"] == {"body": {"total": 2_200_000, "shown": len(answer["body"]), "of": "characters"}}


def test_the_text_inside_the_one_large_row_is_cut_and_every_row_stays():
    answer = _cut({"rows": [{"id": 0}, {"id": 1, "body": "x" * 3_000_000}, {"id": 2}]})
    assert [row["id"] for row in answer["rows"]] == [0, 1, 2]
    assert list(answer["answer_cut"]["fields"]) == ["rows[1].body"]


def test_a_row_that_is_cut_away_is_not_named():
    rows = [{"id": n, "body": "x" * 300} for n in range(4_000)] + [{"id": 4_000, "body": "x" * 5_000_000}]
    answer = _cut({"rows": rows})
    assert answer["answer_cut"]["fields"] == {"rows": {"total": 4_001, "shown": len(answer["rows"]), "of": "rows"}}


def test_a_part_cut_before_its_table_was_cut_is_still_named():
    big, small = "x" * 5_000_000, "x" * 300
    in_rows = _cut({"rows": [big] + [small] * 4_000})
    assert set(in_rows["answer_cut"]["fields"]) == {"rows", "rows[0]"}
    in_table = _cut({"by_name": {"big": big, **{f"s{n}": small for n in range(4_000)}}})
    assert set(in_table["answer_cut"]["fields"]) == {"by_name", "by_name.big"}


def test_first_row_larger_than_the_limit_is_shown_in_part():
    answer = _cut({"rows": [{"body": "x" * 1_000_000}] * 40})
    fields = answer["answer_cut"]["fields"]
    assert fields["rows"] == {"total": 40, "shown": 1, "of": "rows"}
    assert fields["rows[0].body"]["shown"] == len(answer["rows"][0]["body"]) > 100_000


def test_a_table_with_many_keys_loses_its_last_ones():
    answer = _cut({"ok": True, "sessions": {f"s{n}": {"at": n} for n in range(90_000)}})
    assert answer["ok"] is True
    assert answer["answer_cut"]["fields"]["sessions"] == {"total": 90_000, "shown": len(answer["sessions"]), "of": "keys"}
    assert list(answer["sessions"])[:2] == ["s0", "s1"]


def test_several_large_fields_are_each_named():
    answer = _cut({name: ["x" * 90] * 9_000 for name in "abc"})
    assert set(answer["answer_cut"]["fields"]) == set("abc")
    assert all(answer[name] for name in "abc")


@pytest.mark.parametrize("text", ["plain " * 500_000, json.dumps(["row"] * 500_000)], ids=["not json", "a list"])
def test_an_answer_that_is_no_object_is_carried_under_result(text):
    answer = json.loads(answer_size.fit(text))
    assert answer["result"] and list(answer["answer_cut"]["fields"]) == ["result"]


def test_an_answer_with_nothing_to_shorten_keeps_its_short_values():
    text = answer_size.fit(json.dumps({"status": "written", "k" * 3_000_000: 1}))
    answer = json.loads(text)
    assert answer["status"] == "written" and set(answer) == {"status", "answer_cut"}
    assert answer["answer_cut"]["fields"] == {"*": {"total": 2, "shown": 1, "of": "keys"}}
    assert answer_size.sent_bytes(text) < 10_000


def test_a_name_that_looks_like_a_path_does_not_break_the_cut():
    long = ["x" * 90] * 9_000
    for name in ("a[b]", "a[", "a.b", "a[0]", "", "*"):
        answer = _cut({"status": "ok", name: long, "a": long})
        assert answer["status"] == "ok"
        assert list(answer["answer_cut"]["fields"]) == [f'["{name}"]', "a"], name


def test_two_long_names_with_the_same_start_are_each_named():
    same = "k" * 100
    answer = _cut({f"{same}1": "x" * 1_000_000, f"{same}2": "x" * 2_000_000})
    assert sorted(part["total"] for part in answer["answer_cut"]["fields"].values()) == [1_000_000, 2_000_000]


@pytest.mark.parametrize("count", [63, 500])
def test_many_lists_of_one_size_all_stay_and_are_cut_in_a_few_rounds(count, caplog):
    with caplog.at_level("WARNING"):
        answer = _cut({"status": "ok", **{f"f{n}": ["x" * 90] * 400 for n in range(count)}})
    fields = answer["answer_cut"]["fields"]
    assert len(fields) == count and answer["status"] == "ok"
    assert all(fields[name] == {"total": 400, "shown": len(answer[name]), "of": "rows"} for name in fields)
    assert all(answer[name] for name in fields)
    assert int(caplog.messages[-1].rsplit("rounds=", 1)[1]) <= 4
    assert answer_size.sent_bytes(json.dumps(answer)) > answer_size.LIMIT_BYTES * 0.7


def test_with_too_many_fields_the_largest_go_and_how_it_ended_stays():
    answer = _cut({**{f"f{n}": "x" * 90 for n in range(20_000)}, "status": "written"})
    assert answer["status"] == "written"
    assert answer["answer_cut"]["fields"] == {"*": {"total": 20_001, "shown": len(answer) - 1, "of": "keys"}}
    assert len(answer) > 2_000


def test_a_large_first_row_beside_a_larger_one_is_cut_too():
    answer = _cut({"rows": ["x" * 2_000_000, "x" * 5_000_000]})
    assert answer["answer_cut"]["fields"]["rows[0]"]["shown"] == len(answer["rows"][0]) > 100_000


def test_one_huge_row_gives_way_to_the_many_small_ones():
    answer = _cut({"rows": [{"body": "x" * 3_000_000}] + [{"id": n, "text": "y" * 200} for n in range(1_000)]})
    assert len(answer["rows"]) == 1_001
    assert list(answer["answer_cut"]["fields"]) == ["rows[0].body"]


@pytest.mark.parametrize("error", [ValueError, RecursionError, KeyError])
def test_a_failure_in_the_cut_still_says_how_the_call_ended(monkeypatch, error):
    def fail(*args):
        raise error("planted")

    monkeypatch.setattr(answer_size, "_cut_top", fail)
    answer = _cut({"status": "written", "id": "abc", "count": 2, "rows": ["x" * 90] * 9_000, "text": "y" * 5_000})
    assert {k: v for k, v in answer.items() if k != "answer_cut"} == {"status": "written", "id": "abc", "count": 2}
    assert answer["answer_cut"]["fields"] == {"*": {"total": 5, "shown": 3, "of": "keys"}}


def test_an_answer_nested_too_deep_to_read_does_not_raise():
    text = '{"status": "ok", "a": ' + "[" * 200_000 + "]" * 200_000 + "}"
    small = json.loads(answer_size.fit(text, limit=20_000))
    assert small["answer_cut"]["full_bytes"] == answer_size.sent_bytes(text)
