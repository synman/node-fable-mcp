"""The logging this program owes, proven on its real code. Fitted from the testing kit's template.

Carried beside `tests/log_reader.py` and `tests/log_checks.py`, each copied whole. A red here is
fixed in the product. An exemption names its reason on the same line.
"""

from __future__ import annotations

import ast
import asyncio
import functools
import importlib.util
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import log_checks
import log_reader
from node_fable import logs, runner
# >>> bounded
# No `bounded: limits` block: the program opens no log file.
# <<< bounded

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "node_fable"
LEVEL_SETTING = "NODE_FABLE_LOG_LEVEL"
SWITCH_SETTING = "NODE_FABLE_LOG_SWITCH"
# The decorators that mark an entry point, such as "tool".
ENTRY_DECORATORS = frozenset({"tool"})
# The one decorator that logs every call, so a wrapped function owes no line of its own.
LOGGED_DECORATORS = frozenset({"_logged"})
# Libraries a switch line may move, as the product's own Switch(..., libraries=...) lists them.
LISTED_LIBRARIES: tuple[str, ...] = ()
# The calls that register an entry, such as "add_tool".
REGISTRARS: frozenset[str] = frozenset()
# The call that installs the logging wrapper, such as "add_middleware", and a name among its arguments.
# The argument, or the installing function, is one of LOGGING_WRAPPERS or the install covers nothing.
INSTALL = ""
INSTALL_ARGUMENT = ""
# The functions or classes that write the line of each call they wrap.
LOGGING_WRAPPERS: frozenset[str] = frozenset()
# The project's own helpers that write a line for their caller, such as "log_event" or "logs.start".
LINE_WRITERS: frozenset[str] = frozenset({"_outcome"})  # the line of each tool call that returns
# The project's own helpers, functions or classes, that cap a log file, such as "BoundedFile".
BOUNDING_HELPERS: frozenset[str] = frozenset()
# "helper target" for a helper that is not handed its file, such as "bound LOG_PATH": the target as
# the code writes it, a module name, `self.x` or a call of the module's own.
CAPPED_BY_CALL: frozenset[str] = frozenset()

# Each allowance table is keyed "path:line name" or "path name", where name is the function, so that
# a key outlives a moved line. A finding with no name is keyed "path:line" or "path function".
# A bare "path" covers a whole file in NO_LOGGER_NEEDED, PRINTS_TO_STDOUT and SETUPS only.
# Files that may hold no logger. path: reason.
NO_LOGGER_NEEDED: dict[str, str] = {
    "evals/verify_eval.py": "a verifier run by hand, whose output is its report",
    "services/node_fable/errors.py": "it holds one exception class and does nothing",
    "services/node_fable/settings.py": "a leaf the log setup itself reads: it raises, and its callers log",
}
# Writes to stdout. path, or "path function": reason. A CLI's own output and a stdio transport's
# protocol write are the usual ones.
PRINTS_TO_STDOUT: dict[str, str] = {
    "evals/verify_eval.py": "a verifier's own report",
    "services/node_fable/census.py main": "the census command's receipt is its output",
}
# Loggers cut off from the process's handlers, such as one with its own handler.
PROPAGATE_OFF: dict[str, str] = {}
# Entry points with no line. " #2" after the name for the second of that name in a file.
UNLOGGED_ENTRIES: dict[str, str] = {"evals/verify_eval.py __main__": "a verifier run by hand"}
# Handlers that swallow an error with no line. " #2" for the second in one function.
SILENT_BY_DESIGN: dict[str, str] = {
    "evals/verify_eval.py _err_class": "the refusal's class is the value the verifier compares",
    "services/node_fable/logs.py start": "the setup is not up yet, and its WARNING is written right after",
    "services/node_fable/settings.py _file_values": "no config file is the normal case",
}
# Functions that leave the process with no line. " #2" for the second of that name.
QUIET_OUTSIDE_CALLS: dict[str, str] = {"evals/verify_eval.py _tool_surface": "a verifier run by hand"}
# The places that set logging up, when the project has more than one program: the program each sets up.
SETUPS: dict[str, str] = {}
# Files appended to with no helper, and files opened in a write mode that a stream or a child process
# holds, keyed "path target", the target as the code writes it. The reason says what bounds the file,
# such as the shipped rotation config, or that the file is not a log. An entry also takes such an open
# out of the "no log file" block, never a handler or a logging setup.
APPENDS_ALLOWED: dict[str, str] = {
    "services/node_fable/call_state.py self.path": "state, not a log: rewritten whole, and old rows are dropped",
}
# True when the product's own setup turns `logging.raiseExceptions` off, as its guard against logging's
# raw report of a line that no handler could write. The setup check then holds that line of the setup.
SETUP_TURNS_RAW_REPORT_OFF = False
# A file the rotation of a shared log leaves beside it on purpose and never writes to, such as a lock
# file. exact name: reason. The shared-file check fails when one holds a byte or is never made.
BESIDE_THE_LOG: dict[str, str] = {}

FILES = log_reader.python_files(ROOT)
# The switch's own handler, wherever the product keeps its copy.
SILENT_BY_DESIGN.update(
    {f"{f} handleError": "its line could not be written, so its report is all there is"
     for f in FILES if f.endswith("log_switch.py")}
)


def _tree(name: str) -> ast.Module:
    return log_reader._tree(ROOT, name)


def _keys(item: str) -> tuple[str, str, str]:
    """The finding, its place and its "path name": the spellings an allowance may use, the whole file left out."""
    where, _, function = item.partition(" ")
    path, _, line = where.rpartition(":")
    if not line.isdigit():  # a whole file, such as a module with no logger: keyed by its path
        return item, where, where
    if not function:
        holders = [f for f in log_reader._functions(_tree(path)) if f.lineno <= int(line) <= f.end_lineno]
        function = max(holders, key=lambda f: f.lineno).name if holders else "<module>"
    return item, where, f"{path} {function}"


def _spellings(found: list[str], counted: bool) -> list[tuple[str, set[str]]]:
    """Each finding with its keys. With `counted`, the second finding of one name in a file is
    "path name #2", so one allowance never covers both."""
    out, seen = [], {}
    for item in found:
        item_, where, name = _keys(item)
        seen[name] = seen.get(name, 0) + 1
        if counted and seen[name] > 1:
            name = f"{name} #{seen[name]}"
        out.append((item, {item_, where, name}))
    return out


def _beyond(found: list[str], allowed: dict[str, str], counted: bool = False, whole_file: bool = False) -> list[str]:
    """The findings no key of `allowed` names. Only with `whole_file` does a bare path cover its file."""
    return [
        item
        for item, keys in _spellings(found, counted)
        if not (keys | ({item.split(":")[0]} if whole_file else set())) & set(allowed)
    ]


def _stale(allowed: dict[str, str], *found: list[str], whole_file: bool = False, counted: bool = False) -> list[str]:
    """The keys of `allowed` that name none of the findings. Each list is counted on its own."""
    keys = {key for one in found for _, spelled in _spellings(one, counted) for key in spelled}
    if whole_file:
        keys |= {item.split(":")[0] for one in found for item in one}
    return sorted(set(allowed) - keys)


def _install_is_named() -> bool:
    return log_reader.install_names_wrapper(ROOT, FILES, INSTALL, INSTALL_ARGUMENT, LOGGING_WRAPPERS)


def _covered() -> list[str]:
    """The entries the wrapper installed by a call logs for."""
    if not INSTALL or not _install_is_named():
        return []
    return log_reader.covered_by_install(ROOT, FILES, ENTRY_DECORATORS, INSTALL, INSTALL_ARGUMENT)


def _unlogged_decorated() -> list[str]:
    found = log_reader.unlogged_entries(ROOT, FILES, ENTRY_DECORATORS, LOGGED_DECORATORS, line_writers=LINE_WRITERS)
    return [item for item in found if item not in _covered()]


def _unlogged_registered() -> list[str]:
    return log_reader.unlogged_registered(ROOT, FILES, REGISTRARS, LOGGING_WRAPPERS, line_writers=LINE_WRITERS)


def _unlogged_entries() -> list[list[str]]:
    """Every entry with no line, one list for each form, as its own test reads it."""
    return [
        _unlogged_decorated(),
        log_reader.unlogged_mains(ROOT, FILES, line_writers=LINE_WRITERS),
        _unlogged_registered(),
        log_reader.unlogged_http_handlers(ROOT, FILES, LOGGED_DECORATORS, line_writers=LINE_WRITERS),
    ]


def _outside_calls() -> list[str]:
    return log_reader.unlogged_outside_calls(ROOT, FILES, LOGGED_DECORATORS, line_writers=LINE_WRITERS)


def _quiet_named() -> list[str]:
    """The named line writers, wrappers and logged decorators that write no line, or are not in the project.

    A line writer writes on every call that succeeds. A wrapper or a logged decorator writes on every
    call of what it wraps, not only while it wraps. Every definition of a name must do so.
    """
    return log_reader.quiet_named(ROOT, FILES, LINE_WRITERS, LOGGING_WRAPPERS | LOGGED_DECORATORS)


@functools.cache  # one scan for each set of allowances: the allowance test asks many times
def _sinks(allowed: frozenset[str]) -> list[str]:
    return log_reader.unbounded_sinks(ROOT, FILES, bounded_by=BOUNDING_HELPERS, allowed=allowed,
                                      capped_by_call=CAPPED_BY_CALL)  # fmt: skip


# >>> static
# --- static: read from disk ---------------------------------------------------------------------


def test_the_reader_saw_the_project():
    """A scan that read nothing passes everything."""
    assert FILES, "no product file was read"
    assert any(log_reader._functions(_tree(f)) for f in FILES), "no function was read in any product file"


def test_the_product_logs_at_all():
    assert any(log_reader.log_calls(_tree(f), LINE_WRITERS) for f in FILES), "no log call in the project"


def test_every_module_has_a_logger():
    found = log_reader.modules_without_logger(ROOT, FILES, line_writers=LINE_WRITERS)
    assert _beyond(found, NO_LOGGER_NEEDED, whole_file=True) == []


def test_no_log_call_builds_its_message_early():
    """An f-string, `%`, `+` or `.format` in a log call is paid even when the level is off."""
    assert log_reader.eager_log_calls(ROOT, FILES) == []


def test_nothing_prints_to_stdout():
    assert _beyond(log_reader.prints(ROOT, FILES), PRINTS_TO_STDOUT, whole_file=True) == []


def test_nothing_turns_logging_off():
    assert log_reader.disable_calls(ROOT, FILES) == []
    assert _beyond(log_reader.propagate_off(ROOT, FILES), PROPAGATE_OFF) == []


# >>> entry: decorated
# A decorator marks the entry, such as `@mcp.tool()`.
def test_every_entry_point_writes_a_line():
    assert log_reader.entry_functions(ROOT, FILES, ENTRY_DECORATORS), "no decorated entry: check ENTRY_DECORATORS"
    assert _beyond(_unlogged_decorated(), UNLOGGED_ENTRIES, counted=True) == []


# <<< entry: decorated


# >>> entry: programs
# A program entry: an `if __name__ == "__main__":` guard.
def test_every_program_writes_a_line():
    assert log_reader.main_programs(ROOT, FILES), "no __main__ guard was found"
    found = log_reader.unlogged_mains(ROOT, FILES, line_writers=LINE_WRITERS)
    assert _beyond(found, UNLOGGED_ENTRIES, counted=True) == []


# <<< entry: programs


# No `entry: registered` block: every entry here is a decorated tool or a program.


# No `entry: installed wrapper` block: every entry here is a decorated tool or a program.


# No `entry: http` block: every entry here is a decorated tool or a program.


def test_each_named_line_writer_and_wrapper_writes_a_line():
    assert _quiet_named() == []


def test_no_error_is_swallowed_without_a_line():
    found = log_reader.unlogged_handlers(ROOT, FILES, line_writers=LINE_WRITERS)
    assert _beyond(found, SILENT_BY_DESIGN, counted=True) == []


def test_every_call_out_of_the_process_writes_a_line():
    assert _beyond(_outside_calls(), QUIET_OUTSIDE_CALLS, counted=True) == []


def test_logging_is_set_up_once_in_each_program():
    """One setup needs no allowance. With more, SETUPS names the program of each, one setup apiece."""
    found = log_reader.program_setups(ROOT, FILES)
    assert len(set(SETUPS.values())) == len(SETUPS), "SETUPS names one setup per program: two name the same one"
    if len(found) > 1:
        assert _beyond(found, SETUPS, whole_file=True) == [], "name in SETUPS the program each setup belongs to"
    for key in SETUPS:
        assert len([item for item in found if key in (*_keys(item), item.split(":")[0])]) <= 1, (key, found)


def test_no_log_file_grows_without_a_bound():
    assert _sinks(frozenset(APPENDS_ALLOWED)) == []


# >>> settings
def test_the_level_and_switch_settings_are_named_in_code():
    named = log_reader.level_settings(ROOT, FILES)
    missing = [s for s in (LEVEL_SETTING, SWITCH_SETTING) if not log_reader.names_setting(named, s)]
    assert missing == [], named


def test_the_level_and_switch_settings_are_named_in_the_readme():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert LEVEL_SETTING in readme and SWITCH_SETTING in readme, "the README must say how to flip the level"


# <<< settings


# No `library: no setup` block: this is a server, which sets its own logging up.


def test_every_allowance_is_still_true():
    modules = log_reader.modules_without_logger(ROOT, FILES, line_writers=LINE_WRITERS)
    handlers = log_reader.unlogged_handlers(ROOT, FILES, line_writers=LINE_WRITERS)
    assert _stale(NO_LOGGER_NEEDED, modules, whole_file=True) == []
    assert _stale(PRINTS_TO_STDOUT, log_reader.prints(ROOT, FILES), whole_file=True) == []
    assert _stale(PROPAGATE_OFF, log_reader.propagate_off(ROOT, FILES)) == []
    assert _stale(UNLOGGED_ENTRIES, *_unlogged_entries(), counted=True) == []
    assert _stale(SILENT_BY_DESIGN, handlers, counted=True) == []
    assert _stale(QUIET_OUTSIDE_CALLS, _outside_calls(), counted=True) == []
    assert _stale(SETUPS, log_reader.program_setups(ROOT, FILES), whole_file=True) == []
    allowed = frozenset(APPENDS_ALLOWED)
    assert [key for key in sorted(allowed) if _sinks(allowed - {key}) == _sinks(allowed)] == []
    reasons = [*NO_LOGGER_NEEDED.values(), *PRINTS_TO_STDOUT.values(), *PROPAGATE_OFF.values()]
    reasons += [*UNLOGGED_ENTRIES.values(), *SILENT_BY_DESIGN.values(), *QUIET_OUTSIDE_CALLS.values()]
    reasons += [*SETUPS.values(), *APPENDS_ALLOWED.values(), *BESIDE_THE_LOG.values()]
    assert all(reasons), "each allowance names its reason"


# <<< static


# >>> content
# --- content: one real operation, no switch -------------------------------------------------------


@pytest.fixture
def logging_set_up(tmp_path, monkeypatch):
    """The project's own setup on a fresh root logger, so lines are read as its handlers render them."""
    monkeypatch.setenv(SWITCH_SETTING, str(tmp_path / "switch"))  # no test reads a live switch
    with log_checks.fresh_root():
        _set_up_logging()
        yield


def test_no_secret_or_message_text_reaches_a_line_at_debug(logging_set_up):
    log_checks.no_canary(_operation, PACKAGE)


def test_no_single_argument_reaches_a_line_at_debug(logging_set_up):
    run, names, others = _arguments()
    log_checks.no_argument_reaches_a_line(run, names, PACKAGE, others=others)


def test_no_secret_reaches_stderr_when_a_line_cannot_be_written(logging_set_up):
    log_checks.no_canary_on_sink_failure(_operation, logger_name=PACKAGE)


def test_the_setup_itself_keeps_a_lost_line_off_stderr(tmp_path, monkeypatch):
    """The check above turns logging's raw report on after the setup ran. This one holds the setup's own guard."""
    turned_off = log_reader.raw_report_off(ROOT, FILES)
    if not SETUP_TURNS_RAW_REPORT_OFF:
        assert turned_off == [], (
            f"the product turns logging's raw report off at {turned_off}, and no test holds that line: "
            "set SETUP_TURNS_RAW_REPORT_OFF to True"
        )
        return
    monkeypatch.setenv(SWITCH_SETTING, str(tmp_path / "switch"))  # no test reads a live switch
    log_checks.setup_keeps_a_lost_line_off_stderr(_set_up_logging, PACKAGE)


def test_an_input_cannot_forge_a_log_line(logging_set_up):
    log_checks.one_record_per_input(lambda text: _operation((text,) * 4), PACKAGE)


def test_a_full_disk_does_not_fail_the_operation(logging_set_up):
    log_checks.survives_broken_sink(_quiet_operation, PACKAGE)


def test_a_real_fault_writes_a_warning_at_the_set_level(logging_set_up):
    faults = _faults()
    assert faults, "no fault is driven, so this check proves nothing"
    for what, (run, says) in faults.items():
        log_checks.fault_writes_a_warning(run, PACKAGE, says=says, what=what)


def _quiet_operation():
    _operation(("a", "b", "c", "d"))


# >>> content: stdio
# A stdio server only.
def test_stdout_holds_only_protocol_messages_at_debug(tmp_path):
    argv, stdin, env = _stdio(tmp_path / "switch")
    log_checks.stdout_is_protocol_only(argv, stdin, env, canaries=log_checks.CANARIES)


# <<< content: stdio


# >>> content: server library
# A server on the 1.x line of the protocol's python SDK, which logs what a client sent, on the root
# logger, past the product's own lines. Delete for a server that is not on the 1.x SDK, and for a
# product that is not a server.
def test_the_server_library_keeps_sent_text_off_stderr(tmp_path):
    log_checks.sdk_text_stays_out(lambda: _spawn(tmp_path / "switch"), log_checks.CANARIES[0])


# <<< content: server library
# <<< content


# >>> switch
# --- switch: the level flip on the real switch ----------------------------------------------------


@pytest.fixture
def switch(tmp_path, monkeypatch):
    """The project's own switch, pointed at a file in tmp_path. Returns (re-read call, file, advance, clock)."""
    path = tmp_path / "switch"
    monkeypatch.setenv(SWITCH_SETTING, str(path))
    with log_checks.fresh_root():
        check, advance, clock = _fit_switch(path)
        yield check, path, advance, clock


# >>> switch: running process
# The level flip, form one. A program that lives under a second leaves this out.
def test_debug_flips_on_and_off_with_no_restart(switch):
    check, path, _advance, _clock = switch
    log_checks.flips_without_restart(check, path, PACKAGE, poke=_flip_operation)


def _flip_operation():
    _operation(("a", "b", "c", "d"))


def test_a_running_process_flips_from_outside(tmp_path):
    path = tmp_path / "switch"
    start, poke = _child(path)
    log_checks.flips_in_a_child(start, poke, path)


# <<< switch: running process


# >>> switch: next start
# The level flip, form two: a hook or CLI, where each start reads the switch. A long-running service
# with no such program leaves this out.
def test_the_next_start_reads_the_switch(tmp_path):
    path = tmp_path / "switch"
    argv, env, stdin = _program(path)
    log_checks.next_start_reads_the_switch(argv, env, path, stdin=stdin)


def test_each_start_writes_one_audit_line(tmp_path):
    path = tmp_path / "switch"
    argv, env, stdin = _program(path)
    log_checks.each_start_writes_one_audit_line(argv, env, path, stdin=stdin)


# <<< switch: next start


def test_no_switch_value_silences_a_warning_or_an_error(switch):
    check, path, _advance, _clock = switch
    log_checks.never_silences_errors(check, path, PACKAGE)


def test_a_bare_switch_line_stays_in_the_package(switch):
    check, path, _advance, _clock = switch
    log_checks.bare_debug_stays_in_the_package(check, path, PACKAGE)


def test_a_switch_line_cannot_move_a_library_the_product_did_not_list(switch):
    check, path, _advance, _clock = switch
    log_checks.refuses_an_unlisted_logger(check, path, PACKAGE, LISTED_LIBRARIES)


def test_a_raised_level_reverts_by_itself(switch):
    check, path, advance, clock = switch
    log_checks.reverts_by_itself(check, path, advance, PACKAGE, clock=clock)


# <<< switch


# >>> bounded
# --- bounded: no log grows for ever ---------------------------------------------------------------
# One inner block for each way a log is bounded. Delete the ones this product does not have, their
# constants and fit functions included.
#
# A product with no log file of its own, such as a library or a stdio server whose client holds its
# stderr, deletes the other inner blocks and KEEPS "bounded: no log file". Its README then holds
# this sentence: This program writes no log file of its own.
# A product that has a log file deletes the "bounded: no log file" block.


# >>> bounded: no log file
def test_the_product_opens_no_log_file():
    found = log_reader.log_files(ROOT, FILES, frozenset(APPENDS_ALLOWED))
    assert found == [], (
        "allow a file that is not a log in APPENDS_ALLOWED with its reason, else delete this block and keep "
        f"the bounded blocks for {found}"
    )


# <<< bounded: no log file




# No `bounded: settings` block: the program opens no log file.


# No `bounded: own handler` block: the program opens no log file.


# No `bounded: shared file` block: the program opens no log file.


# No `bounded: shipped config` block: the program opens no log file.


# No `bounded: supervisor` block: the program opens no log file.


# No `bounded: per name` block: the program opens no log file.
# <<< bounded


# --- fit these to the project ----------------------------------------------------------------------
# Every consultation here runs a fake command. No accounts command is set, so a child server that is
# asked about accounts refuses, and reaches none.

SERVER = ROOT / "services" / "node-fable-mcp.py"
CENSUS = ROOT / "services" / "node-fable-census.py"
BRIEF = "please review the locking in this change"
MODEL = "fallback-test-1"

_FAKE = """\
import json, sys
argv = sys.argv[1:]
sys.stdin.read()
print(json.dumps({"session_id": argv[argv.index("--session-id") + 1], "total_cost_usd": 0.25,
                  "result": "a long enough answer from the fake command", "is_error": False,
                  "modelUsage": {argv[argv.index("--model") + 1]: {"costUSD": 0.25}}}))
"""

_world: dict = {}


@pytest.fixture(autouse=True)
def _fake_world(fake_cli, tmp_path, monkeypatch):
    script = tmp_path / "fake_command.py"
    script.write_text(_FAKE)
    monkeypatch.setenv("NODE_FABLE_COMMAND", json.dumps([sys.executable, str(script)]))
    monkeypatch.setenv("NODE_FABLE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(runner, "_active_account_email", lambda snapshot=None: "active.person@example.com")
    _world.clear()
    _world.update(monkeypatch=monkeypatch, tmp=tmp_path)


def _server():
    """The real server module, loaded afresh: its import is the program's own logging setup."""
    spec = importlib.util.spec_from_file_location("nfm_conformity_server", str(SERVER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _world["server"] = module
    return module


def _consult(**over):
    server = _world.get("server") or _server()
    arguments = {"role": "plan", "brief": BRIEF, "model": MODEL, **over}
    return asyncio.run(server.fable_consult(**arguments))


# >>> content
def _set_up_logging():
    _server()


def _operation(inputs):
    _consult(brief=" ".join(inputs))
    _consult(scope=inputs[1])


def _arguments():
    server = _world.get("server") or _server()
    names = [name for name in inspect.signature(server.fable_consult).parameters if name != "ctx"]
    return _consult, names, {"role": "plan", "brief": BRIEF, "model": MODEL}


def _faults():
    monkeypatch, tmp = _world["monkeypatch"], _world["tmp"]

    def crash():
        def boom(**_kwargs):
            raise RuntimeError("the consultation broke")

        with monkeypatch.context() as patch:
            patch.setattr(runner, "consult", boom)
            _consult()

    def command_missing():
        with monkeypatch.context() as patch:
            patch.setenv("NODE_FABLE_COMMAND", json.dumps([str(tmp / "absent-command")]))
            _consult()

    def broken_config():
        broken = tmp / "broken.json"
        broken.write_text("{not json")
        with monkeypatch.context() as patch:
            patch.setenv("NODE_FABLE_CONFIG", str(broken))
            logs.start()

    return {
        "a consultation that crashes": (crash, "RuntimeError"),
        "a command that is not there": (command_missing, "subprocess_error"),
        "a config file that will not load": (broken_config, "SettingsError"),
    }


def _child_env(switch_file: Path, **extra) -> dict:
    return log_checks.Env({**os.environ, SWITCH_SETTING: str(switch_file), **extra})


def _message(number, method, params):
    return json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n"


def _handshake() -> str:
    hello = {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "kit", "version": "0"}}
    return _message(1, "initialize", hello) + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"


def _spawn(switch_file: Path, **pipes):
    return subprocess.Popen(
        [sys.executable, str(SERVER)], env=_child_env(switch_file), start_new_session=True,
        stdin=subprocess.PIPE, stdout=pipes.get("stdout", subprocess.PIPE), stderr=subprocess.PIPE,
    )  # fmt: skip


# >>> content: stdio
def _stdio(switch_file: Path):
    planted = [*log_checks.CANARIES, log_checks.FORGED]
    text = "\n".join(planted)
    stdin = _handshake()
    stdin += _message(2, "tools/call", {"name": text, "arguments": {value: value for value in planted}})
    stdin += _message(3, "tools/call", {"name": "fable_consult", "arguments": {"role": text, "brief": text}})
    stdin += _message(4, "tools/call", {"name": "fable_headroom", "arguments": {}})
    env = _child_env(switch_file, **{LEVEL_SETTING: "DEBUG"})
    return [sys.executable, str(SERVER)], stdin, env


# <<< content: stdio
# <<< content


# >>> switch
def _fit_switch(switch_file: Path):
    switch = _server().switch
    now = [switch.clock()]
    switch.clock = lambda: now[0]

    def advance(seconds):
        now[0] += seconds

    return lambda: switch.check(force=True), advance, lambda: now[0]


# >>> switch: running process
def _child(switch_file: Path):
    child: dict = {"number": 1}

    def start():
        proc = subprocess.Popen(
            [sys.executable, str(SERVER)], env=_child_env(switch_file), start_new_session=True, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )  # fmt: skip
        proc.stdin.write(_handshake())
        proc.stdin.flush()
        child["proc"] = proc
        return proc

    def poke():
        child["number"] += 1
        call = {"name": "fable_consult", "arguments": {"role": "plan", "brief": BRIEF, "model": MODEL}}
        child["proc"].stdin.write(_message(child["number"], "tools/call", call))
        child["proc"].stdin.flush()

    return start, poke


# <<< switch: running process


# >>> switch: next start
def _program(switch_file: Path):
    tmp = _world["tmp"]
    registry = tmp / "registry.json"
    registry.write_text(json.dumps({"mcpServers": {}}))
    env = _child_env(
        switch_file,
        NODE_FABLE_MCP_REGISTRY_PATHS=json.dumps([str(registry)]),
        NODE_FABLE_MCP_CENSUS_PATH=str(tmp / "census.json"),
    )
    return [sys.executable, str(CENSUS)], env, ""


# <<< switch: next start
# <<< switch
