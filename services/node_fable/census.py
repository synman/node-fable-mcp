"""node_fable.census — measures the census mcp_grant.py's load_census() reads.

mcp_grant.generate_grant() is a CONSUMER of a per-server tool census; this module
is its PRODUCER, so a census file can be measured and re-measured by a command
(``services/node-fable-census.py``). The census is bound to "the live per-server
tools/list annotations measured by this packet itself" — never a figure carried
over from another effort's measurement at another time.

Two measurement methods, both real and both tested, used for different
reasons:

  source_read  -- statically parse a server's OWN Python source for
                  ``@<obj>.tool(...)`` decorated functions and read each
                  one's ``annotations`` keyword (a literal dict, a
                  ``ToolAnnotations(...)`` call, a reference to a
                  module-level constant, or a ``{**CONST, ...}`` spread --
                  the conventions actually in use across MCP servers, see
                  the classification contract below).
                  Zero execution, zero subprocess, zero network -- reading
                  a file cannot trigger a credential prompt.

  tools_list   -- a REAL MCP initialize + tools/list handshake over stdio,
                  the same JSON-RPC shape evals/verify_eval.py already uses
                  safely against this app's own server. Genuine and unit-
                  tested against a scratch fixture server in this module's
                  own test file -- not vaporware -- but NOT the method this
                  module chooses by default for a registered server.

``method`` alone ("source_read" vs "tools_list") is NOT a uniform reliability
label -- it collapses two structurally different guarantees for the
``source_read`` rows, which is why every row also carries a second field,
``source_kind`` ("local_stdio" vs "remote_proxy_snapshot"), naming which one
applies. For a LOCAL STDIO registration, ``source_read`` reads the exact code
that will run when this node spawns the process for a granted call -- airtight
by construction, same guarantee either method gives. For an HTTP/remote
registration, this module has no local process to read at all: the caller
never chose a directory-grant root the way it does for stdio, so
``resolve_server_root()`` falls back to the source-roots file lookup and
scans whatever checkout happens to live there -- a snapshot of the
SOURCE that presumably informed the deployed service, not a measurement of
the process actually answering that URL at call/grant time. That checkout
can be stale, on a different branch, or (in principle) a different
deployment than what runs behind the registered endpoint, and this module
has no way to detect any of those. ``source_kind`` names this basis
explicitly per row so a reader (or a future gating decision) never mistakes
a remote row's ``source_read`` for the same airtight guarantee a local
stdio row's carries.

Why source_read is the default for every registered server (deliberate,
disclosed, not an oversight): a bulk MCP-server health-check spawn once resolved
a vault key from a subprocess that could not see the key file and raised an
OS keychain dialog whose default button resets the login keychain. That
is exactly the shape of "spawn a fresh subprocess for a server this module
does not control and cannot fully audit in advance." This module cannot
prove ahead of time that a GIVEN server's own import-time code never
touches a credential, so the safe default is never to guess: build_census()
never spawns a registered server. ``tools_list`` stays available as a
tested capability for a caller that has independently vetted one specific
server as safe (``live_servers=frozenset({"some-server"})``), never as this
module's own default.

FAIL-CLOSED classification contract: ``readOnlyHint: True`` -> read-only;
``readOnlyHint: False`` -> write; anything else -- absent, unresolved, or a
non-boolean value -- is UNCLASSIFIED and named in ``unclassified_tool_names``
exactly like a write tool. Undeclared is never read-only. A classification
MISS in this module (a scope this static reader cannot resolve -- a locally
-scoped annotation constant, a dynamically-computed annotations expression)
always fails toward unclassified, never toward a guessed read-only grant --
the one direction that matters for safety.

A registration this reader cannot READ refuses the whole server.
Classification only covers the tools the scan can see; a tool it cannot see is
neither denied by name nor counted in ``tools_total``, so it would be granted.
``unreadable_registrations()`` names the shapes. A refused server is listed in
``servers_failed`` with the file and line, and is never granted.

Output shape matches exactly what ``mcp_grant.load_census()`` consumes:
``{"servers_reached": [{"name", "tools_total", "read_only", "write",
"unclassified", "write_tool_names", "unclassified_tool_names", "method",
"registrations_checked", "files_scanned", "source_root", "source_digest"}, ...], "servers_failed": [...]}`` -- ``servers_failed`` is
kept a plain list[str] (mcp_grant.py sorts it directly) with a PARALLEL
``failure_reasons`` dict for per-server disclosure, so richer disclosure
never breaks the schema mcp_grant.py already reads. ``measured_at``,
``method_by_server``, and each row's ``source_kind`` extend the schema;
mcp_grant.py ignores unknown keys, so this is additive, not a contract
change -- it does not gate any grant decision, per this lane's own bound
(a disclosure fix, not a policy change).
"""

from __future__ import annotations

import logging

import ast
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from node_fable import config, mcp_grant, settings
from node_fable.source_files import iter_python_files as _iter_python_files, source_digest

log = logging.getLogger(__name__)

ENV_WORKSPACE_PATHS = settings.env_name("workspace_paths_path")

# The two values a row's ``source_kind`` field can carry -- see the module
# docstring's "method alone is NOT a uniform reliability label" paragraph
# for what each one means and why the distinction exists.
SOURCE_KIND_LOCAL_STDIO = "local_stdio"
SOURCE_KIND_REMOTE_PROXY = "remote_proxy_snapshot"

def workspace_paths_file() -> Path:
    """The source-roots file: ``key=/abs/path`` lines naming where a server's source lives."""
    return config.source_roots_path()


def load_workspace_registry() -> dict[str, Path]:
    """repo-key -> absolute local Path, from the plain ``key=/abs/path``
    lines only. Metadata lines (``key_tier=project``, ``key_owner=...``)
    never carry a value starting with ``/`` so they are excluded by
    construction, not by matching on the ``_suffix`` in the key name --
    a key can legitimately contain no underscore at all (e.g.
    ``alpha-server``) so filtering on the VALUE shape is the only reliable
    discriminator. Missing/malformed file fails SAFE: empty registry,
    never a crash (mirrors mcp_grant.py's own disk-read posture)."""
    registry: dict[str, Path] = {}
    try:
        text = workspace_paths_file().read_text(encoding="utf-8")
    except OSError as exc:
        log.debug("workspace paths file unread type=%s", type(exc).__name__)
        return registry
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if key and value.startswith("/"):
            registry[key] = Path(value)
    return registry


def resolve_server_root(
    name: str, cfg: dict, registry: dict[str, Path]
) -> Optional[Path]:
    """Best-effort local source directory to scan for a registered server.

    A stdio registration already carries its own entrypoint path in
    ``args`` -- the most reliable signal available, used first. Walk up
    from it to the nearest ancestor literally named ``services`` (a common
    layout: an entrypoint script at ``services/<name>.py``
    importing sibling logic from ``services/<pkg>/*.py``) so the scan
    reaches tool registrations that live in a DIFFERENT file than the
    entrypoint (e.g. a server that registers its tools from
    ``services/<pkg>/tools.py``, not from the entrypoint named in ``args``). No such ancestor -- fall back to the entrypoint's
    own parent directory.

    An http/remote registration (or a stdio entry whose file is not
    actually on this disk) carries no local path at all; resolve one from
    the source-roots file instead, by exact name match or by a UNIQUE
    ``-<name>`` key suffix (e.g. ``tools-ticketing-mcp`` for server
    ``ticketing-mcp``). An ambiguous
    suffix match (more than one candidate) is treated the same as no
    match -- never guessed at; a wrong guess would silently attribute one
    server's tool surface to another server's grant decision.
    """
    args = cfg.get("args") or []
    if cfg.get("command") and args:
        entry = Path(os.path.expanduser(str(args[-1])))
        if entry.is_file():
            for ancestor in (entry.parent, *entry.parents):
                if ancestor.name == "services":
                    return ancestor
            return entry.parent
    if name in registry:
        return registry[name]
    suffix = f"-{name}"
    candidates = sorted({p for k, p in registry.items() if k.endswith(suffix)})
    if len(candidates) == 1:
        return candidates[0]
    return None


# --------------------------------------------------------------------------
# Static (source_read) classification.
# --------------------------------------------------------------------------

def _call_func_name(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _decorator_is_tool(dec: ast.AST) -> bool:
    """Matches ``@<anything>.tool(...)`` or bare ``@<anything>.tool`` --
    deliberately indifferent to the FastMCP instance's variable name
    (``mcp``, ``app``, ``server``, ...), which varies from server to server."""
    if isinstance(dec, ast.Call):
        return _call_func_name(dec.func) == "tool"
    return _call_func_name(dec) == "tool"


def _decorator_annotations_kwarg(dec: ast.AST) -> Optional[ast.AST]:
    if not isinstance(dec, ast.Call):
        return None
    for kw in dec.keywords:
        if kw.arg == "annotations":
            return kw.value
    return None


def _decorator_name_kwarg(dec: ast.AST) -> Optional[str]:
    if not isinstance(dec, ast.Call):
        return None
    for kw in dec.keywords:
        if kw.arg == "name":
            try:
                value = ast.literal_eval(kw.value)
            except (ValueError, TypeError):
                log.debug("tool name is not a literal")
                return None
            return value if isinstance(value, str) else None
    return None


def _build_module_level_assigns(tree: ast.Module) -> dict[str, ast.AST]:
    """name -> assigned-value AST node, MODULE-LEVEL ONLY (``tree.body``
    direct children). Deliberately not a whole-file walk: a name assigned
    inside a function body could collide with an unrelated same-named
    module constant, and resolving the wrong one is a wrong-direction
    miss (could manufacture a false read-only grant). Restricting to
    module scope means a locally-scoped annotations constant is simply
    unresolved -- which fails CLOSED (unclassified), the safe direction."""
    assigns: dict[str, ast.AST] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            assigns[node.targets[0].id] = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assigns[node.target.id] = node.value
    return assigns


def _resolve_dict_like(
    node: Optional[ast.AST], assigns: dict[str, ast.AST], seen: frozenset[str]
) -> Optional[dict]:
    """Best-effort static evaluation of an ``annotations=`` expression to a
    plain dict, handling the conventions actually observed across MCP servers:
    a ``ToolAnnotations(...)`` call, a literal dict, a spread
    (``{**CONST, "title": ...}`` -- order-preserving, later keys win,
    matching Python's own dict-literal construction), and a Name reference
    to a module-level constant of any of those shapes (resolved
    recursively; ``seen`` guards against a self-referential cycle).
    Anything genuinely unresolvable returns ``None`` -- the caller then
    finds no boolean ``readOnlyHint`` and classifies unclassified, never
    guesses read-only."""
    if node is None:
        return None
    if isinstance(node, ast.Name):
        if node.id in seen or node.id not in assigns:
            return None
        return _resolve_dict_like(assigns[node.id], assigns, seen | {node.id})
    if isinstance(node, ast.Call):
        func_name = _call_func_name(node.func)
        if func_name and func_name.endswith("ToolAnnotations"):
            result: dict = {}
            for kw in node.keywords:
                if kw.arg is None:
                    continue
                try:
                    result[kw.arg] = ast.literal_eval(kw.value)
                except (ValueError, TypeError):
                    log.debug("value is not a literal")
            return result
        return None
    if isinstance(node, ast.Dict):
        result = {}
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:  # **spread -- merge in encounter order,
                spread = _resolve_dict_like(value_node, assigns, seen)
                if spread:
                    result.update(spread)
                continue
            try:
                key = ast.literal_eval(key_node)
            except (ValueError, TypeError):
                log.debug("key is not a literal")
                continue
            try:
                result[key] = ast.literal_eval(value_node)
            except (ValueError, TypeError):
                log.debug("value is not a literal, resolving")
                nested = _resolve_dict_like(value_node, assigns, seen)
                if nested is not None:
                    result[key] = nested
        return result
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError):
        log.debug("node is not a literal")
        return None
    return value if isinstance(value, dict) else None


# Calls that register tools the decorator scan never sees.
_REGISTERING_NAMES = {"add_tool", "add_tools"}
_TOOL_CLASSES = {"Tool", "FunctionTool"}
_COMPOSING_CALLS = {
    "mount", "import_server", "add_provider", "as_proxy", "create_proxy", "from_openapi", "from_fastapi",
}


def _keeps_the_wrapped_name(applied: ast.AST, decorate: ast.FunctionDef) -> bool:
    """True when what gets registered carries the decorated function's own name: the function
    itself, or a local one marked ``@functools.wraps`` with it."""
    if not isinstance(applied, ast.Name) or not decorate.args.args:
        return False
    original = decorate.args.args[0].arg
    if applied.id == original:
        return True
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == applied.id
        and any(
            isinstance(dec, ast.Call)
            and _call_func_name(dec.func) == "wraps"
            and [getattr(a, "id", None) for a in dec.args] == [original]
            for dec in node.decorator_list
        )
        for node in decorate.body
    )


def _wrapper_factories(tree: ast.Module) -> dict[str, ast.AST]:
    """name -> its ``.tool`` reference, for each module-level function of the one shape the
    scan can follow::

        def NAME(server, **kwargs):
            def decorate(fn):
                ...
                return server.tool(**kwargs)(fn or a functools.wraps(fn) wrapper)
            return decorate

    ``@NAME(server, ...)`` then registers exactly what the decorator says."""
    factories: dict[str, ast.AST] = {}
    for fn in tree.body:
        if not (isinstance(fn, ast.FunctionDef) and fn.args.kwarg):
            continue
        inner = [n for n in fn.body if isinstance(n, ast.FunctionDef)]
        returned = fn.body[-1]
        if not (
            len(inner) == 1
            and isinstance(returned, ast.Return)
            and isinstance(returned.value, ast.Name)
            and returned.value.id == inner[0].name
        ):
            continue
        last = inner[0].body[-1]
        applied = last.value if isinstance(last, ast.Return) else None
        if not (isinstance(applied, ast.Call) and len(applied.args) == 1 and not applied.keywords):
            continue
        register = applied.func
        if (
            isinstance(register, ast.Call)
            and isinstance(register.func, ast.Attribute)
            and register.func.attr == "tool"
            and not register.args
            and len(register.keywords) == 1
            and register.keywords[0].arg is None
            and getattr(register.keywords[0].value, "id", None) == fn.args.kwarg.arg
            and _keeps_the_wrapped_name(applied.args[0], inner[0])
        ):
            factories[fn.name] = register.func
    return factories


def _through_factory(dec: ast.AST, factories: dict) -> bool:
    return isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id in factories


def _literal_str(node: ast.AST) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _unreadable_decorator(dec: ast.AST, factory: bool = False) -> Optional[str]:
    """Why a registering decorator does not say which tool it registers, or None. A wrapper
    function's first argument is the server, so only ``x.tool`` takes a name there."""
    if not isinstance(dec, ast.Call):
        return None
    if factory:
        if len(dec.args) > 1:
            return "a tool name that is not a literal string"
    elif len(dec.args) > 1 or (dec.args and _literal_str(dec.args[0]) is None):
        return "a tool name that is not a literal string"
    for kw in dec.keywords:
        if kw.arg is None:
            return "tool arguments spread from a variable"
        if kw.arg == "name" and _literal_str(kw.value) is None:
            return "a tool name that is not a literal string"
    return None


def _passes_positional_on(call: ast.Call, fn: ast.FunctionDef) -> bool:
    """True when ``call`` drops nothing the caller of ``fn`` gave by position: ``*args`` goes on
    whole, and a wrapper that takes no positional argument passes none."""
    if fn.args.vararg is None:
        return not call.args
    return (
        [a.arg for a in fn.args.posonlyargs + fn.args.args] == ["self"]
        and len(call.args) == 1
        and isinstance(call.args[0], ast.Starred)
        and isinstance(call.args[0].value, ast.Name)
        and call.args[0].value.id == fn.args.vararg.arg
    )


def _forwarded_registrations(tree: ast.Module) -> set[int]:
    """The ``.tool`` references inside a ``def tool(..., **kwargs)`` that pass the caller's own
    arguments straight on, with its ``*args`` when it takes them: a wrapper server's ``@x.tool(...)``, which the scan reads at the
    decorator."""
    found: set[int] = set()
    for fn in ast.walk(tree):
        if not (isinstance(fn, ast.FunctionDef) and fn.name == "tool" and fn.args.kwarg):
            continue
        for node in ast.walk(fn):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "tool"
                and _passes_positional_on(node, fn)
                and len(node.keywords) == 1
                and node.keywords[0].arg is None
                and isinstance(node.keywords[0].value, ast.Name)
                and node.keywords[0].value.id == fn.args.kwarg.arg
            ):
                found.add(id(node.func))
    return found


def _unreadable_node(node: ast.AST, readable: set[int]) -> Optional[str]:
    name = _call_func_name(node)
    if name in _REGISTERING_NAMES and isinstance(getattr(node, "ctx", None), ast.Load):
        return f"'{name}'"
    if isinstance(node, ast.Attribute) and name == "tool":
        if isinstance(node.ctx, ast.Load) and id(node) not in readable:
            return "'.tool' used outside a decorator"
        return None
    if not isinstance(node, ast.Call):
        return None
    called = _call_func_name(node.func)
    if called == "getattr" and len(node.args) > 1 and _literal_str(node.args[1]) in {"tool", *_REGISTERING_NAMES}:
        return "a registration fetched with getattr"
    owner = _call_func_name(node.func.value) if isinstance(node.func, ast.Attribute) else None
    if called in _TOOL_CLASSES or (called == "from_function" and owner in _TOOL_CLASSES):
        return "a tool object built in code"
    if called in _COMPOSING_CALLS:
        first = _literal_str(node.args[0]) if node.args else None
        # An HTTP client or web app mounts a URL or a path; a server is never named that way.
        if not (called == "mount" and first is not None and first.startswith(("/", "http://", "https://"))):
            return f"'{called}' adds tools from another source"
    return None


def unreadable_registrations(path: Path) -> list[str]:
    """``["file:line reason", ...]`` for every place this file registers a tool in a way
    ``classify_file`` cannot read, including a file that does not parse."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError) as exc:
        log.debug("source unparsed name=%s type=%s", path.name, type(exc).__name__)
        return [f"{path.name}:{getattr(exc, 'lineno', None) or 0} a file that cannot be parsed"]
    readable = _forwarded_registrations(tree)
    factories = _wrapper_factories(tree)
    readable.update(id(ref) for ref in factories.values())
    as_decorator: set[int] = set()
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            if _call_func_name(target) == "list_tools":
                found.append((dec.lineno, "a hand-written tool list"))
            through_factory = _through_factory(dec, factories)
            if through_factory or _decorator_is_tool(dec):
                readable.add(id(target))
                as_decorator.add(id(target))
                reason = _unreadable_decorator(dec, through_factory)
                if reason:
                    found.append((dec.lineno, reason))
    for node in ast.walk(tree):
        reason = _unreadable_node(node, readable)
        if (
            isinstance(node, ast.Name)
            and node.id in factories
            and isinstance(node.ctx, ast.Load)
            and id(node) not in as_decorator
        ):
            reason = f"'{node.id}' registers tools and is used outside a decorator"
        if reason:
            found.append((node.lineno, reason))
    return [f"{path.name}:{line} {reason}" for line, reason in sorted(set(found))]


def _factory_uses_elsewhere(files: list[Path]) -> list[str]:
    """A wrapper function is followed only inside the file that defines it, so an import of
    it, or an ``x.NAME`` reference, in another file is a registration the scan cannot read."""
    trees: dict[Path, ast.Module] = {}
    for path in files:
        try:
            trees[path] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
            log.debug("source unparsed name=%s", path.name)
            continue  # unreadable_registrations() already names it
    names = {name for tree in trees.values() for name in _wrapper_factories(tree)}
    found = []
    for path, tree in trees.items():
        own = _wrapper_factories(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                used = [a.name for a in node.names if a.name in names - set(own)]
            elif isinstance(node, ast.Attribute) and node.attr in names:
                used = [node.attr]
            else:
                continue
            found.extend(
                f"{path.name}:{node.lineno} '{name}' registers tools and is used from another file"
                for name in used
            )
    return found


def classify_file(path: Path) -> list[tuple[str, Optional[bool]]]:
    """[(tool_name, readOnlyHint), ...] for every ``@<obj>.tool(...)``
    decorated function found ANYWHERE in the file (``ast.walk``, not just
    module top-level function defs) -- a common registration
    pattern defines tools inside a ``register_tools(mcp)`` function
    body, not at module scope. ``readOnlyHint`` is
    ``True``/``False`` when resolved to an actual boolean, else ``None``
    (fail-closed: absent annotations kwarg, no resolvable dict, or a
    non-boolean value all land here). A syntax error or unreadable file
    yields an empty list -- disclosed by the caller as a failed server,
    never raised past this function."""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError) as exc:
        log.warning("source unparsed name=%s type=%s", path.name, type(exc).__name__)
        return []
    assigns = _build_module_level_assigns(tree)
    factories = _wrapper_factories(tree)
    results: list[tuple[str, Optional[bool]]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        tool_decs = [
            d for d in node.decorator_list if _through_factory(d, factories) or _decorator_is_tool(d)
        ]
        if not tool_decs:
            continue
        dec = tool_decs[0]
        positional = (
            _literal_str(dec.args[0]) if isinstance(dec, ast.Call) and dec.args else None
        )
        name = _decorator_name_kwarg(dec) or positional or node.name
        ann_node = _decorator_annotations_kwarg(dec)
        resolved = _resolve_dict_like(ann_node, assigns, frozenset())
        hint = resolved.get("readOnlyHint") if isinstance(resolved, dict) else None
        results.append((name, hint if isinstance(hint, bool) else None))
    return results


def source_kind_for(cfg: dict) -> str:
    """``SOURCE_KIND_LOCAL_STDIO`` or ``SOURCE_KIND_REMOTE_PROXY``, from the
    server's OWN registration -- the same ``type`` check
    ``measure_server_live()`` already uses to decide whether a live
    handshake is even attempted (``cfg.get("type") not in (None, "stdio")``
    means remote/http). Ties the disclosure to what the operator actually
    registered, which is the direct, cold-reader-legible fact the reliability
    gap in the module docstring is about -- not to which branch of
    ``resolve_server_root()`` happened to resolve a scan root, which is an
    implementation detail of HOW the root was found rather than WHAT is
    being measured."""
    return (
        SOURCE_KIND_REMOTE_PROXY
        if cfg.get("type") not in (None, "stdio")
        else SOURCE_KIND_LOCAL_STDIO
    )


def measure_server(name: str, cfg: dict, registry: dict[str, Path]) -> dict:
    """One census row via ``source_read`` -- the default, safe method.
    Never executes anything; every input is a file read.

    Counts by UNIQUE TOOL NAME, never by raw decorator-occurrence event --
    a scan root can genuinely contain more than one file that registers a
    tool of the same name (an app with a legacy/duplicate implementation
    left in its tree, as opposed to one file importing sibling logic from
    another; both shapes occur). Deduping per-classification-
    bucket-only (dropping the classification once a name repeats within
    the SAME bucket) is not enough: a name seen as write in one file and
    unclassified in another would then appear in BOTH the write and
    unclassified name lists while ``tools_total`` stayed an event count
    -- an internal inconsistency in THIS module's own numbers (event
    count vs. deduped name-set sizes disagreeing) that mcp_grant.py's
    tools_total reconciliation would then flag as a shortfall it did not
    cause and cannot explain. Building one name->hint map up front makes
    ``tools_total`` exactly ``len(by_name)`` by construction, so that
    reconciliation can never fire from THIS module's own counting. A
    genuine cross-file conflict (same name, different resolved hint) is
    real ambiguity in the scanned source, not a producer bug -- resolved
    fail-closed (unclassified, denied) and named in
    ``conflicting_tool_names`` rather than silently picking either
    reading."""
    root = resolve_server_root(name, cfg, registry)
    if root is None or not root.is_dir():
        return {"name": name, "failed": True, "reason": "no_local_source_resolved"}
    files = list(_iter_python_files(root))
    unreadable = [hit for f in files for hit in unreadable_registrations(f)]
    unreadable += _factory_uses_elsewhere(files)
    if unreadable:
        more = f" (+{len(unreadable) - 1} more)" if len(unreadable) > 1 else ""
        return {"name": name, "failed": True, "reason": f"unreadable_registration: {unreadable[0]}{more}"}
    by_name: dict[str, Optional[bool]] = {}
    conflicting: set[str] = set()
    for f in files:
        for tool_name, hint in classify_file(f):
            if tool_name not in by_name:
                by_name[tool_name] = hint
            elif by_name[tool_name] != hint:
                conflicting.add(tool_name)
                by_name[tool_name] = None  # ambiguous across sources -> fail closed
    if not by_name:
        return {"name": name, "failed": True, "reason": "no_tools_found_in_source"}
    write_names = sorted(n for n, h in by_name.items() if h is False)
    unclassified_names = sorted(n for n, h in by_name.items() if h is None)
    row = {
        "name": name,
        "tools_total": len(by_name),
        "read_only": sum(1 for h in by_name.values() if h is True),
        "write": len(write_names),
        "unclassified": len(unclassified_names),
        "write_tool_names": write_names,
        "unclassified_tool_names": unclassified_names,
        "method": "source_read",
        "registrations_checked": True,
        "source_kind": source_kind_for(cfg),
        "files_scanned": len(files),
        "source_root": str(root),
        "source_digest": source_digest(root),
    }
    if conflicting:
        row["conflicting_tool_names"] = sorted(conflicting)
    return row


# --------------------------------------------------------------------------
# Live (tools_list) classification -- real, tested, not the default.
# --------------------------------------------------------------------------

def _list_tools(proc: "subprocess.Popen[str]", timeout: float) -> Optional[list]:
    """The server's ``tools/list`` result, ``[]`` when it sent none, ``None`` on a timeout.

    stdin stays open until the answer arrives: an SDK may drop a request that is
    still in flight when stdin closes, as mcp 2.x does.
    """
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "node-fable-census", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    deadline = time.monotonic() + timeout
    try:
        try:
            proc.stdin.write("\n".join(json.dumps(m) for m in msgs) + "\n")
            proc.stdin.flush()
        except OSError as exc:  # it may have exited before reading
            log.debug("server took no request type=%s", type(exc).__name__)
        while True:
            try:
                line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                log.warning("live tools list timed out")
                proc.kill()
                return None
            if line is None:
                return []
            try:
                obj = json.loads(line)
            except ValueError:
                log.debug("skipped a line that is not JSON")
                continue
            if isinstance(obj, dict) and obj.get("id") == 2:
                result = obj.get("result")
                return (result.get("tools") or []) if isinstance(result, dict) else []
    finally:
        try:
            proc.stdin.close()
        except OSError as exc:
            log.debug("server input not closed type=%s", type(exc).__name__)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            log.warning("server did not exit, killing it")
            proc.kill()
            proc.wait()


def measure_server_live(name: str, cfg: dict, timeout: float = 20.0) -> dict:
    """A REAL MCP initialize + tools/list handshake over stdio -- the same
    JSON-RPC shape evals/verify_eval.py already uses safely against this
    app's own server. Only usable for a stdio (command-based) local
    registration; an http/remote server has no local process to spawn and
    is reported failed rather than attempted over the network (out of
    this method's scope -- source_read is the only path for those).

    Spawns with a MINIMAL explicit env (PATH only -- never the caller's
    inherited environment), communicates over stdin/stdout only, and is
    killed unconditionally in a ``finally``. NOT invoked by
    ``build_census()`` for any registered server by default -- see the
    module docstring for why. This function exists so the capability is
    real and tested (this module's own test file spawns a scratch fixture
    server with it), available to a caller that has independently vetted
    ONE specific server as safe via ``build_census(live_servers=...)``.
    """
    if cfg.get("type") not in (None, "stdio") or not cfg.get("command"):
        return {"name": name, "failed": True, "reason": "not_a_local_stdio_server"}
    command = str(cfg["command"])
    args = [str(a) for a in (cfg.get("args") or [])]
    log.info("live tools list server=%s", name)
    try:
        proc = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    except OSError as exc:
        log.warning("live tools list spawn failed server=%s type=%s", name, type(exc).__name__)
        return {"name": name, "failed": True, "reason": f"spawn_failed:{exc}"}
    tools = _list_tools(proc, timeout)
    if tools is None:
        return {"name": name, "failed": True, "reason": "timeout"}
    if not tools:
        return {"name": name, "failed": True, "reason": "no_tools_in_response"}

    read_only = write = unclassified = 0
    write_names: list[str] = []
    unclassified_names: list[str] = []
    for t in tools:
        hint = (t.get("annotations") or {}).get("readOnlyHint")
        if hint is True:
            read_only += 1
        elif hint is False:
            write += 1
            write_names.append(t["name"])
        else:
            unclassified += 1
            unclassified_names.append(t["name"])
    return {
        "name": name,
        "tools_total": read_only + write + unclassified,
        "read_only": read_only,
        "write": write,
        "unclassified": unclassified,
        "write_tool_names": sorted(set(write_names)),
        "unclassified_tool_names": sorted(set(unclassified_names)),
        "method": "tools_list",
        "registrations_checked": True,  # the server's own list: nothing is hidden from it
        # Always local_stdio: the guard at the top of this function already
        # refused any cfg whose type is not None/"stdio" before spawning --
        # a tools_list row is never reached for a remote registration.
        "source_kind": SOURCE_KIND_LOCAL_STDIO,
    }


# --------------------------------------------------------------------------
# Whole-set orchestration + persistence.
# --------------------------------------------------------------------------

def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def build_census(*, live_servers: frozenset[str] = frozenset()) -> dict:
    """Measure every server this node has registered (every file named
    by the ``mcp_registry_paths`` setting, via ``mcp_grant.load_server_configs()`` -- reused rather
    than re-implemented, so the merge precedence and node-fable-mcp
    self-strip stay defined in exactly one place). ``live_servers`` names
    servers to measure via the real ``tools_list`` handshake instead of
    ``source_read``; empty by default -- see the module docstring for why
    that default is deliberate. Discloses what it covered: every
    registered name gets an entry in ``method_by_server``, and every one
    that could not be measured is named (never just counted) in both
    ``servers_failed`` and ``failure_reasons``. Every reached row also carries
    ``source_kind`` (``source_kind_for()``) -- for an http/remote
    registration, this function's ``source_read`` path measures the local
    git checkout as a PROXY for the tool surface actually served at the
    registered URL, never a guarantee about it (see the module docstring's
    "method alone is NOT a uniform reliability label" paragraph)."""
    registry = load_workspace_registry()
    servers = mcp_grant.load_server_configs()
    reached: list[dict] = []
    failed: list[str] = []
    failure_reasons: dict[str, str] = {}
    method_by_server: dict[str, str] = {}
    for name in sorted(servers):
        cfg = servers[name]
        row = (
            measure_server_live(name, cfg)
            if name in live_servers
            else measure_server(name, cfg, registry)
        )
        method_by_server[name] = row.get("method") or "unavailable"
        if row.get("failed"):
            failed.append(name)
            failure_reasons[name] = row["reason"]
            continue
        reached.append(row)
    return {
        "measured_at": _now_iso(),
        "servers_registered_total": len(servers),
        "servers_reached": reached,
        "servers_failed": sorted(failed),
        "failure_reasons": dict(sorted(failure_reasons.items())),
        "method_by_server": dict(sorted(method_by_server.items())),
    }


def write_census(census: Optional[dict] = None) -> Path:
    """Compute (or accept an already-built) census and persist it
    atomically to ``mcp_grant.census_path()`` -- the exact location
    ``mcp_grant.load_census()`` reads, resolved through mcp_grant's own
    env-var contract rather than a second, parallel one. Write-then-
    rename so a reader never observes a partially-written file."""
    data = census if census is not None else build_census()
    target = mcp_grant.census_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, target)
    log.info("census written reached=%d failed=%d",
             len(data.get("servers_reached", ())), len(data.get("servers_failed", ())))
    return target


def main(argv: Optional[list[str]] = None) -> int:
    """CLI: measure every registered server (source_read only -- see module docstring),
    persist the census, print a receipt naming per-server real numbers so
    the receipt is a command's output, never a memory."""
    census = build_census()
    path = write_census(census)
    reached = census["servers_reached"]
    receipt = {
        "written_to": str(path),
        "measured_at": census["measured_at"],
        "servers_registered_total": census["servers_registered_total"],
        "servers_reached": len(reached),
        "servers_failed": len(census["servers_failed"]),
        "failure_reasons": census["failure_reasons"],
        "tools_total": sum(r["tools_total"] for r in reached),
        "tools_read_only": sum(r["read_only"] for r in reached),
        "tools_write": sum(r["write"] for r in reached),
        "tools_unclassified": sum(r["unclassified"] for r in reached),
        "servers_by_source_kind": {
            kind: sum(1 for r in reached if r["source_kind"] == kind)
            for kind in (SOURCE_KIND_LOCAL_STDIO, SOURCE_KIND_REMOTE_PROXY)
        },
        "per_server": [
            {
                "name": r["name"], "tools_total": r["tools_total"],
                "read_only": r["read_only"], "write": r["write"],
                "unclassified": r["unclassified"], "method": r["method"],
                "source_kind": r["source_kind"],
                "files_scanned": r.get("files_scanned"),
            }
            for r in reached
        ],
    }
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover -- exercised via the thin CLI
    sys.exit(main())
