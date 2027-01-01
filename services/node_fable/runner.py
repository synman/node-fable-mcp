"""Subprocess runner for one-shot headless Fable consultations.

A consultation is one launch of the configured command. Its argv is built from
settings, never from literals in this file:

  <switcher_command with {account}>  or  <command>     # the launch prefix
  + command_args        (base flags: model, effort, mcp config, settings, budget)
  + allowed_tools_args  (the guard-state tool set plus one entry per granted server)
  + builtin_tools_args  (the command's own tools it may offer; omitted when builtin_tools is unset)
  + disallowed_tools_args  (the git-write deny; omitted when git_write_override)
  + add_dir_args        (one group per granted directory)
  + system_prompt_args  (the role system prompt is a scratch FILE; only its path travels)
  + resume_args | new_session_args

Each setting is a JSON argv-list template. An element may carry ``{name}`` tokens
(replaced by a value) and the list-valued tokens ``{tools}`` (one element per tool
name) as a whole element. See the README settings table. When the command, the
templates, or the models are not configured the consult refuses with a clear
"not configured" error before anything launches.

``--mcp-config``/``--settings`` equivalents are GENERATED, not literals.
mcp_grant.py wires a read-only grant of every registered MCP server's tools
EXCEPT the servers named in the ``excluded_servers`` setting (excluded wholesale)
— a tool with no measured readOnlyHint is unclassified and denied exactly like a
write tool (fail-closed). Absent a measured census, both generate to an empty
server set plus the always-on exclusion deny.

NOTE on the allowed-tools group and the grant: a server present in the generated
MCP config and absent from the generated deny list is still UNREACHABLE in a
headless run unless something also ALLOWS it. allowed_tools() therefore appends
one bare server-name entry (``mcp__<server>``) per key in
``grant["mcpServers"]`` — sourced from mcp_grant.build_grant()'s own output,
never a hand-typed list. This is SAFE against re-admitting a denied tool because
the permission engine applies deny-overrides-allow — two live results, of
DIFFERENT strengths, both real evidence for the same claim:

  (a) n=1, invocation-based (2026-09-08, matched positive/negative control on a
  document-extraction server): a server-level allow entry made the server's
  read-only tools callable while its one bare-exact-name-denied tool stayed NOT
  VISIBLE, identical to having no allow entry at all — confirmed by the
  harness's own ``permission_denials`` array on an actual call attempt, the
  strongest signal available per-tool.

  (b) breadth, across the FULL real deny set (2026-09-08, a live probe that
  spent real money and is not shipped in this repository): one live call asked
  the subprocess to both (i) attempt an actual invocation of one denied tool
  and report SUCCEEDED/DENIED, and (ii) enumerate every tool it could see
  (checked by substring match against the real, independently re-derived
  275-name denied set and 340-name granted set). Result, real cost
  total_cost_usd=0.838607: 0 of 275 denied tool-level names appeared in the
  enumeration, 340 of 340 granted read-only names appeared (the mandatory
  negative control — an empty denied-intersection from a broken grant showing
  no MCP tools at all would look identical to a genuine pass). The enumeration
  method is weaker per-name than (a) — it is the model's free-text self-report
  of what it can see, not a call the harness itself refused — but it is the
  only method that has ever exercised the other 274 real deny entries,
  including a git server's push/commit/reset/rebase tools, a ticketing
  server's create/update/approve/batch tools, a CDN server's purge tool and a
  certificate server's approve tool — none of which appeared.
  DISCLOSED, not smoothed over: the invocation attempt itself did NOT reach the
  (a)-grade signal for this tool — the model self-reported
  ``CACHE-CLEAR-RESULT: DENIED`` but the harness's own ``permission_denials``
  array came back empty for the call. Read together with the 0/275 enumeration
  result, the likely explanation is that a per-tool deny inside an
  otherwise-allowed server removes the tool's definition from what the model is
  ever offered, rather than offering it and rejecting the call at invocation
  time — which would make ``permission_denials`` structurally silent for
  exactly this shape, not merely unlucky this one run. The self-report remains
  real, disclosed, corroborating evidence (consistent with the independent
  enumeration result), but this docstring does not claim it reached the
  (a)-grade signal it did not reach.

A server mcp_grant.py denies WHOLESALE (bare server name, tools_total shortfall)
never appears in grant["mcpServers"] in the first place, so it can never earn a
server-level allow entry either — but allowed_tools() also filters any
grant["mcpServers"] name whose bare form appears in grant["deny"] as a second,
defense-in-depth layer on top of that producer-side invariant, never trusting it
alone.

Launched with cwd = a FRESH EMPTY scratch dir, minimal env (only what the
``child_env_*`` settings name), its own process group (start_new_session=True),
the BRIEF on stdin (NEVER argv), and the constructed role system prompt in a
scratch temp FILE whose PATH goes on argv through ``system_prompt_args``.

NOTE on directory grants: they are NOT a sandbox — the launch cwd tree is fully
readable regardless of grants. That is exactly WHY cwd is a fresh empty scratch
dir: an empty cwd means "readable regardless" reads nothing.

NOTE on the forbidden roots (closing a gap a review flagged as blocking — two
prior probes measured Read escaping the directory grant at /tmp and $HOME and
generalized to a configuration tree without testing it directly): live-measured,
not inferred. 2026-09-08, tests/test_live_reach_forbidden_root.py
(total_cost_usd=0.6193764999999999): an unarmed consultation granted ONLY a fresh
empty scratch dir as material read a sentinel planted at a top-level path of the
configuration tree and returned its exact marker content verbatim, alongside a
/tmp positive control in the same reply. The claim that such a path is "denied by
tool-level scope" is REFUTED for this path class, exactly as it already was for
/tmp and $HOME: a directory grant governs what a headless run may reach WITHOUT
an interactive permission prompt, not what the Read tool's own path argument may
resolve to once Read itself is allowed. This does not change the
containment_not_worsened verdict's reasoning below (a granted arbitrary-path MCP
tool still adds no NEW capability class beyond what Read already had) — it
replaces the one premise that reasoning rested on without direct evidence for
this class. The sentinel was created fresh, contained only a random marker, and
was removed and verified gone in the same test run; no pre-existing file in that
tree was read, moved, or modified.

NOTE on flag persistence: flags/grants re-bind from argv on EVERY resume;
nothing but conversation history persists. A resume call therefore re-passes the
FULL flag set — tool grants, deny list, budget, system-prompt file, everything.

Kill discipline: on timeout OR any cancellation/exception the ENTIRE process
group is killed (SIGTERM, grace, then os.killpg SIGKILL) in a finally block —
an orphaned Fable call bills real dollars.
"""

from __future__ import annotations

import logging

import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid

from node_fable import account_snapshot, accounts, brief_cleaner, brief_frame, call_state, config, logs, mcp_grant, prompts, run_log, safeguard_log, scrub
from node_fable.errors import FableError

log = logging.getLogger(__name__)

# The valid model ids are the ``models`` setting (a JSON list), and the default
# is the newest version of the ``default_model`` family (``config.default_model``). A caller-supplied
# model outside the list is REJECTED before any subprocess launch.
#
# The tiers other than the default run DIRECT — no account switcher, no account
# selector, no draw against the isolated account pool. The default tier always
# uses the switcher-managed pool.


def direct_invoke_models() -> tuple[str, ...]:
    """The configured models other than the default and the pinned ones, derived from
    the one list so they cannot silently diverge. A pinned model has its own account
    (the ``pinned_accounts`` setting), so it does not follow the active login."""
    default = config.default_model()
    pinned = config.pinned_accounts()
    return tuple(m for m in config.models() if m != default and m not in pinned)


def _pinned_launch(account: str, model: str, snapshot=None) -> bool:
    """Whether a model pinned to ``account`` launches direct (True: that account is the
    active login, which the switcher refuses) or through the switcher (False). An
    account the accounts snapshot does not hold is refused before anything launches.
    A ``disabled`` account still runs: that flag holds an account out of automatic
    selection, and a pin is not a selection."""
    if snapshot is None:
        snapshot = account_snapshot.accounts_snapshot()
    for acct in snapshot.accounts:
        if acct.email == account:
            return bool(acct.is_active)
    raise FableError(
        "pinned_account_unavailable",
        f"model '{model}' is pinned to an account the accounts snapshot does not hold. "
        "Nothing was launched. The operator adds that account to the switcher, or "
        "corrects the 'pinned_accounts' setting.",
    )


# Unarmed (confirmed=False): the ``allowed_tools`` setting, read-only file tools
# only. Git reads reach the subprocess through the generated tool grant (a git
# tools server's read-only tools, classified by readOnlyHint), never through the
# shell. Command-prefix allow rules for shell git never worked from an empty
# scratch cwd: the only shapes that could reach a repo (`cd <repo> && git ...`,
# `git -C` inside a compound command) are exactly the shapes the headless engine
# refuses without a prompt. Measured: 4 of 4 shell git reads denied inside one
# unarmed call, none of them by the allow list. What the shell still admits
# unarmed is the command's own built-in read-only set, a property of that
# command this list neither grants nor promises.
#
# Armed (confirmed=True) adds the ``armed_tools`` setting: write tools and the
# full shell (tests need it).
#
# ALWAYS passed (armed or unarmed, every role) unless git_write_override: the
# ``git_write_deny_tools`` setting, the git-write deny. This is an ARGV-PATTERN
# deny on the literal shell command the shell tool receives, CONFIRMED undefended
# for one shape: a python-level or library-level commit (a one-line interpreter
# call that spawns the version-control binary, a git library calling commit
# directly, or any other way to spell the same call) carries no
# `git commit`/`git push` argv shape for these patterns to match, and is not
# caught.
#
# This is NOT closable by enumerating more patterns: once a call is armed, the
# shell is otherwise fully granted, so a finite pattern list only ever catches
# the shapes its author thought of, never the unbounded remainder. It is a speed
# bump against the literal/naive form a cooperative model produces when merely
# asked, not a boundary against a deliberate bypass.
# tests/test_argv.py::test_git_write_deny_has_no_python_or_library_coverage_disclosed_gap
# pins the absence so a future silent "closure" claim is caught immediately.
#
# What actually bounds this risk: arming requires a citable, current-turn
# operator confirmed=True before anything reaches the shell at all; implement's
# own design intent already routes committing back to the CALLER, never Fable,
# which is WHY this deny exists; the deny still stops the literal form; and
# git_write_override remains the one sanctioned, operator-only path to a
# Fable-side commit.


def _setting_list(key: str) -> list[str]:
    return config.string_list(key)


# SIGTERM → SIGKILL grace for process-group teardown.
_KILL_GRACE_S = 5.0


def validate_model(model: str | None) -> str:
    allowed = config.models()
    if model is None:
        return config.default_model()
    if model not in allowed:
        newest = config.newest_of(model)
        if newest:
            return newest
        raise FableError(
            "invalid_model",
            f"model '{model}' is not a valid Fable-consult model — the "
            f"configured ids are: {', '.join(allowed)}. A family's own word, such as "
            f"'{config.family_word(allowed[0])}', gives its newest version.",
        )
    return model


def validate_effort(role: str, effort: str | None) -> str:
    if effort is None:
        return prompts.ROLE_EFFORT_DEFAULT[role]
    if effort not in prompts.EFFORTS:
        raise FableError(
            "invalid_effort",
            f"effort '{effort}' invalid — one of: {', '.join(prompts.EFFORTS)}",
        )
    return effort


def _forbidden_roots() -> list[str]:
    return [os.path.realpath(os.path.expanduser(r)) for r in config.forbidden_roots()]


def validate_grant_path(path: str, kind: str) -> str:
    """Validate a material/target path; return its resolved form.

    Must exist and be readable; must NOT resolve under (or contain) any root in the
    ``forbidden_roots`` setting. Resolution uses realpath so a symlink cannot
    smuggle a forbidden tree in.
    """
    expanded = os.path.expanduser(path)
    if not os.path.exists(expanded):
        raise FableError(
            "invalid_material",
            f"{kind} path does not exist: {path}",
        )
    if not os.access(expanded, os.R_OK):
        raise FableError(
            "invalid_material",
            f"{kind} path is not readable: {path}",
        )
    resolved = os.path.realpath(expanded)
    _assert_not_forbidden(resolved, kind, path)
    return resolved


def _assert_not_forbidden(resolved: str, kind: str, original: str) -> None:
    """Refuse a path that IS, falls UNDER, or CONTAINS a forbidden root.

    Both directions matter: a descendant of a forbidden root leaks the tree
    directly, and an ANCESTOR (e.g. $HOME itself, or "/") leaks it by
    containment the moment it becomes a directory-grant root. The containment
    direction was a review finding — granting a parent of a forbidden root
    is the same First-Law-grade exposure as granting the root.
    """
    for root in _forbidden_roots():
        if (
            resolved == root
            or resolved.startswith(root + os.sep)
            or root.startswith(os.path.join(resolved, ""))  # join, so "/" does not become "//"
        ):
            raise FableError(
                "forbidden_path",
                f"{kind} path {original} resolves to {resolved}, which is, "
                f"falls under, or CONTAINS a forbidden root ({root}) — a "
                "forbidden root is never granted to a consultation, directly "
                "or by ancestor containment.",
            )


def add_dir_roots(material: list[str] | None, target_repo: str | None, role: str) -> list[str]:
    """Directory-grant roots: material paths + target_repo (diagnose/implement).

    A file path grants its parent directory (grants take directories);
    a directory path grants itself. Deduplicated, first-seen order.
    """
    roots: list[str] = []
    entries: list[tuple[str, str]] = [(p, "material") for p in (material or [])]
    if target_repo and role in prompts.REPO_ROLES:
        entries.append((target_repo, "target_repo"))
    for raw, kind in entries:
        resolved = validate_grant_path(raw, kind)
        root = resolved if os.path.isdir(resolved) else os.path.dirname(resolved)
        # The dirname widening above is where a file-in-$HOME becomes a grant
        # of $HOME itself — re-validate the DERIVED root, not just the input.
        _assert_not_forbidden(root, f"{kind} (derived grant root)", raw)
        if root not in roots:
            roots.append(root)
    return roots


def allowed_tools(
    confirmed: bool,
    granted_servers: list[str] | None = None,
    denied: list[str] | None = None,
) -> list[str]:
    """The base guard-state tool set (the ``allowed_tools`` setting, plus the
    ``armed_tools`` setting when armed) PLUS one bare ``mcp__<server>`` allow
    entry per granted MCP server — the piece that makes the grant reachable,
    and the ONLY git read path an unarmed call has (see the note above).

    ``granted_servers``/``denied`` are the caller's own already-computed
    grant (``mcp_grant.build_grant()["mcpServers"].keys()`` /
    ``["deny"]``) — never re-derived here, so this function cannot
    silently disagree with the MCP-config/settings payloads built
    from the same grant. A server whose bare name is ALSO present in
    ``denied`` (mcp_grant.py's own wholesale-shortfall-denial path) is
    excluded from the allow entries too — defense in depth on top of
    mcp_grant.py's existing guarantee that such a server never reaches
    ``mcpServers`` in the first place, never trusted alone (see the
    module docstring's NOTE on the allowed-tools group for the live-verified
    deny-overrides-allow evidence this design relies on).
    """
    base = _setting_list("allowed_tools")
    if confirmed:
        base = base + _setting_list("armed_tools")
    if not granted_servers:
        return base
    denied_set = set(denied or [])
    server_allows = [
        f"mcp__{name}" for name in sorted(granted_servers)
        if f"mcp__{name}" not in denied_set
    ]
    return base + server_allows


def builtin_tools(confirmed: bool) -> list[str]:
    """The command's OWN tools a launch may offer at all: the ``builtin_tools`` setting,
    plus ``armed_tools`` when armed. Empty when the setting is unset, and the launch then
    says nothing about them.

    The allow list does not do this job: it only says what runs without asking. Measured
    2026-12-31 against a fake model service, an unarmed launch with no such list was still
    offered every built-in tool. File edits were refused, but making a worktree and a branch,
    scheduling a prompt and messaging another live session all went through."""
    offered = _setting_list("builtin_tools")
    if offered and confirmed:
        offered = offered + [t for t in _setting_list("armed_tools") if t not in offered]
    return offered


_TOKEN = re.compile(r"\{([a-z_]+)\}")


def render_template(
    template: list[str],
    scalars: dict[str, str],
    lists: dict[str, list[str]] | None = None,
    *,
    setting: str,
) -> list[str]:
    """Expand an argv template. An element that is exactly a list token
    (``{tools}``) becomes one element per value; any ``{name}`` inside an element
    is replaced by the scalar of that name. A token the call does not supply is a
    configuration error, never an empty string."""
    out: list[str] = []
    for element in template:
        whole = _TOKEN.fullmatch(element)
        if whole and lists and whole.group(1) in lists:
            out.extend(lists[whole.group(1)])
            continue

        def _sub(match: re.Match) -> str:
            name = match.group(1)
            if name not in scalars:
                raise FableError(
                    "invalid_setting",
                    f"setting '{setting}' uses the token {{{name}}}, which this launch does not supply.",
                )
            return scalars[name]

        out.append(_TOKEN.sub(_sub, element))
    return out


def require_launch_configured(direct: bool, git_write_override: bool = False) -> None:
    """Raise FableError("not_configured") when a setting every launch needs is
    missing. Called before anything is recorded or created, so a consult on an
    unconfigured node refuses cleanly and spends nothing."""
    config.command() if direct else config.switcher_command()
    config.args_template()
    config.excluded_servers()
    config.denied_tools()
    if not git_write_override:
        config.git_write_deny_tools()
    config.template("system_prompt_args", "the group that passes the system-prompt file path.")
    config.payload_template("mcp_config_template", "the JSON template of the MCP-config payload.")
    config.payload_template("settings_template", "the JSON template of the settings payload.")


def _group(key: str, what: str, scalars: dict[str, str], lists: dict[str, list[str]] | None = None) -> list[str]:
    return render_template(config.template(key, what), scalars, lists, setting=key)


def _command_argv(
    *,
    model: str,
    effort: str,
    budget_usd: str,
    confirmed: bool,
    add_dirs: list[str],
    system_prompt_file: str,
    session_id: str | None = None,
    mint_session_id: str | None = None,
    git_write_override: bool = False,
) -> list[str]:
    """The command-side arguments, shared verbatim by every launch path: the
    switcher-wrapped pool path (``build_argv``) and the direct-invoke path
    (``build_direct_argv``). Callers prepend whatever precedes them — the
    switcher prefix, or the command itself. Duplicating this construction across
    the two paths is exactly how they would silently diverge later — every
    invariant below (the guard-state tool set, the git-write deny, directory
    grants, the budget cap, and the system-prompt-file/resume mechanics) is a
    property of THIS assembled argument set, not of the switcher.

    The effort is ALWAYS passed explicitly, even when it equals the role
    default: an implicit default is a fact about the command's mood, an explicit
    flag is a fact about this call.

    The MCP-config/settings payloads and the allowed-tools group's granted-server
    entries are all GENERATED on every call from whatever census + registration
    files ``mcp_grant`` finds on disk right now — computed ONCE per call
    (a single ``mcp_grant.build_grant()``) so all three describe the
    IDENTICAL grant, never independently-read snapshots that could
    disagree with each other.

    Both payloads are refused on a secret-pattern hit, never redacted-and-
    sent — the SAME ``scan_or_refuse`` posture the assembled prompt gets in
    ``_attempt()``, not the ``redact_secrets`` posture ``classify()`` uses
    on echoed subprocess output. The distinction that governs which posture
    applies is DIRECTION, not which side happens to carry the risk today:
    the payloads are INPUT heading to the subprocess on
    argv (visible to every process on the host via ``ps``, unlike stdin) —
    exactly like the prompt — while ``classify()``'s targets are subprocess
    OUTPUT already produced (stdout/stderr this caller never chose); refuse-
    and-hide would bury a real error there, so redact-and-send is sanctioned
    only for that direction (secret-pattern hits REFUSE the call
    outright, never redact-and-send). A hit here IS a leak in a registered MCP
    server's OWN registration, forwarded verbatim by
    ``mcp_grant.generate_grant()`` with no content validation, rather than
    something THIS call's caller chose — that changes WHO must act on the
    refusal (the operator, fixing the named registration — never this call's
    caller by rewording a brief), not whether one is owed.
    ``scrub.scan_mcp_servers_or_refuse`` scans each granted server's
    registration individually so the refusal NAMES the offending server (the
    matched value itself stays withheld) instead of pointing at an opaque
    blob. It covers the MCP-config payload (the payload that forwards
    registration content — including any ``env`` block — verbatim) and, by
    construction, the settings payload too: that payload's ``deny`` list is
    built entirely from server/tool NAMES (this function's own
    ``excluded``/census inputs), never registration content, so it carries
    nothing this scan does not already cover by scanning the registrations
    those names are drawn from — no separate scan of the settings text
    itself is a distinct check, only a redundant one. No current
    registration on this node embeds a literal secret (vault-only auth is
    the convention here); this refusal exists for a future
    violation of that convention, not a response to a live one.
    """
    grant = mcp_grant.build_grant()
    scrub.scan_mcp_servers_or_refuse(grant["mcpServers"])
    mcp_config = mcp_grant.mcp_config_json(grant)
    settings_payload = mcp_grant.settings_json(grant)
    argv = render_template(
        config.args_template(),
        {
            "model": model,
            "effort": effort,
            "mcp_config": mcp_config,
            "settings": settings_payload,
            "budget_usd": budget_usd,
        },
        setting="command_args",
    )
    tools = allowed_tools(
        confirmed,
        granted_servers=list(grant["mcpServers"].keys()),
        denied=grant["deny"],
    )
    if tools:
        argv += _group("allowed_tools_args", "the group that passes the allowed tool names.", {}, {"tools": tools})
    offered = builtin_tools(confirmed)
    if offered:
        argv += _group("builtin_tools_args", "the group that limits the command's own tools.", {}, {"tools": offered})
    if not git_write_override:
        deny = config.git_write_deny_tools()
        if deny:
            argv += _group(
                "disallowed_tools_args", "the group that passes the denied tool names.", {}, {"tools": deny}
            )
    for d in add_dirs:
        argv += _group("add_dir_args", "the group that grants one directory.", {"dir": d})
    argv += _group(
        "system_prompt_args", "the group that passes the system-prompt file path.", {"file": system_prompt_file}
    )
    if session_id:
        argv += _group("resume_args", "the group that resumes a session.", {"session_id": session_id})
    elif mint_session_id:
        # Fresh call: assign OUR OWN id rather than let the command generate one
        # invisibly. A new-session id is mutually exclusive with resume above,
        # never both. This is what makes a killed/timed-out consultation
        # still addressable: the id is known and call-state-recorded BEFORE
        # spawn, so a kill leaves a resumable handle instead of an orphaned
        # transcript nobody can name.
        argv += _group(
            "new_session_args", "the group that assigns a new session id.", {"session_id": mint_session_id}
        )
    return argv


def build_argv(
    *,
    account: str,
    model: str,
    effort: str,
    budget_usd: str,
    confirmed: bool,
    add_dirs: list[str],
    system_prompt_file: str,
    session_id: str | None = None,
    mint_session_id: str | None = None,
    git_write_override: bool = False,
) -> list[str]:
    """Exact switcher-wrapped consultation argv. The brief is NEVER here — it
    goes on stdin. This is the account-selector path's argv (the default model);
    the other configured tiers use ``build_direct_argv`` instead, reusing the
    identical arguments via ``_command_argv``.
    """
    prefix = render_template(
        config.switcher_command(), {"account": account}, setting="switcher_command"
    )
    return prefix + _command_argv(
        model=model,
        effort=effort,
        budget_usd=budget_usd,
        confirmed=confirmed,
        add_dirs=add_dirs,
        system_prompt_file=system_prompt_file,
        session_id=session_id,
        mint_session_id=mint_session_id,
        git_write_override=git_write_override,
    )


def build_direct_argv(
    *,
    model: str,
    effort: str,
    budget_usd: str,
    confirmed: bool,
    add_dirs: list[str],
    system_prompt_file: str,
    session_id: str | None = None,
    mint_session_id: str | None = None,
    git_write_override: bool = False,
) -> list[str]:
    """Direct-invoke argv — NO switcher wrapper: this path runs on whatever
    account is already the active default login in the calling session's own
    scope, so there is no account to swap into and no switcher-internal gate to
    pass. Every other invariant is identical to ``build_argv`` because both
    share ``_command_argv``.
    """
    return config.command() + _command_argv(
        model=model,
        effort=effort,
        budget_usd=budget_usd,
        confirmed=confirmed,
        add_dirs=add_dirs,
        system_prompt_file=system_prompt_file,
        session_id=session_id,
        mint_session_id=mint_session_id,
        git_write_override=git_write_override,
    )


def _minimal_env() -> dict[str, str]:
    """Minimal subprocess env: only what the ``child_env_passthrough`` and
    ``child_env_set`` settings name. Deliberately NOT a copy of os.environ — the
    parent MCP server's env can carry tokens this call must never see.

    A command that resolves stored credentials through an OS keychain needs the
    variable that lookup is keyed on in ``child_env_passthrough``. Without it such
    a command does not error on the keychain — it reports a well-formed
    "not logged in" result whose cost is 0, which reads as an account problem
    rather than a missing environment variable. Measured by bisecting the parent
    env against a live probe: of every candidate group (proxy and certificate
    variables, session variables, locale variables), only the user-name variable
    restored an authenticated call, and a login-name variable carrying the same
    value did NOT substitute.
    """
    return config.child_env()


class Call:
    """One tool call's handle on whatever it launches, so the call can be stopped
    from a thread other than the one waiting on it."""

    def __init__(self) -> None:
        self.cancelled = False
        self.waiting = False  # for an account that another consultation holds


# Every consultation now running, with the call that launched it. The lock covers
# launch-and-register as one step, so a stop never misses a child being started.
# Reentrant because a signal handler can interrupt the thread that holds it.
_CHILD_LOCK = threading.RLock()
_LIVE: dict[subprocess.Popen, "Call | None"] = {}
_shutting_down = False
_current = threading.local()


def bind(call: Call | None) -> None:
    """Attribute whatever this thread launches from now on to ``call``."""
    _current.call = call


def cancel(call: Call) -> None:
    """Stop what ``call`` launched and let it launch nothing more."""
    with _CHILD_LOCK:
        call.cancelled = True
        procs = [p for p, owner in _LIVE.items() if owner is call]
    log.info("consultation cancelled running=%d", len(procs))
    for proc in procs:
        _kill_process_group(proc)


def shutdown() -> None:
    """The server is going away: kill every consultation at once and launch nothing
    more. No grace period, because a client that ends a session kills the server
    well under half a second after its first signal."""
    global _shutting_down
    with _CHILD_LOCK:
        _shutting_down = True
        for proc in list(_LIVE):
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError) as exc:
                    log.debug("shutdown kill skipped type=%s", type(exc).__name__)


def _kill_process_group(proc: subprocess.Popen) -> None:
    """SIGTERM the whole group, grace, then SIGKILL. Never raises."""
    if proc.returncode is not None:
        return  # reaped: its id may already name something else
    pgid = proc.pid  # start_new_session makes the child its own group leader
    log.info("stopping consultation process group=%d", pgid)
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError) as exc:
        log.debug("process group=%d not signalled type=%s", pgid, type(exc).__name__)
        return
    deadline = time.time() + _KILL_GRACE_S
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError) as exc:
        log.debug("process group=%d not killed type=%s", pgid, type(exc).__name__)
    # Reap the direct child after a hard kill — a long-lived MCP server
    # process would otherwise accumulate one zombie per hard-killed
    # consultation (review finding).
    try:
        proc.wait(timeout=1.0)
    except Exception as exc:
        log.warning("process group=%d not reaped type=%s", pgid, type(exc).__name__)


def _spawn(argv: list[str], brief: str, cwd: str, timeout: float) -> tuple[int, str, str, bool]:
    """Launch the consultation subprocess. Returns (rc, stdout, stderr,
    timed_out). The finally block guarantees the process GROUP is dead on
    every exit path — timeout or any exception. Stopping it from outside this
    thread is ``cancel()`` and ``shutdown()``, because an orphaned Fable call
    keeps billing real dollars."""
    call = getattr(_current, "call", None)
    proc = None
    try:
        with _CHILD_LOCK:
            if _shutting_down or (call is not None and call.cancelled):
                log.info("consultation cancelled before launch")
                return -1, "", "cancelled before launch", False
            try:
                proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=cwd,
                    env=_minimal_env(),
                    start_new_session=True,
                    text=True,
                )
            except OSError as exc:
                log.warning("consultation command did not launch type=%s", type(exc).__name__)
                return 127, "", f"failed to launch the consultation command: {exc}", False
            _LIVE[proc] = call
        try:
            stdout, stderr = proc.communicate(input=brief, timeout=timeout)
            log.debug("consultation command exit rc=%s", proc.returncode)
            return proc.returncode, stdout, stderr, False
        except subprocess.TimeoutExpired:
            log.warning("consultation command timed out after_s=%s", timeout)
            return -1, "", f"timeout after {timeout}s", True
    finally:
        if proc is not None:
            if proc.poll() is None:
                _kill_process_group(proc)
            with _CHILD_LOCK:
                _LIVE.pop(proc, None)


_RATE_LIMIT_RE = re.compile(
    r"rate[ _-]?limit|too many requests|\b429\b|usage limit|quota exceeded",
    re.IGNORECASE,
)
# Window attribution markers for a 429 body. Only an explicit 7d marker
# attributes to the weekly window; anything else stays honest about not
# knowing (never assumed 7d).
_SEVEN_DAY_RE = re.compile(r"seven[ _-]?day|\b7[ -]?d(?:ay)?\b|weekly", re.IGNORECASE)
_FIVE_HOUR_RE = re.compile(r"five[ _-]?hour|\b5[ -]?h(?:our)?\b", re.IGNORECASE)

# Refusal heuristic (conservative): a NON-error JSON result whose text is
# short and OPENS with a first-person refusal formula, with no code fence.
# Known risks (documented, accepted):
#   false positive — a terse legitimate answer that happens to open with
#     "I can't reproduce this..." is misclassified as refused;
#   false negative — a refusal phrased without a first-person opener (or
#     buried after preamble) is misclassified as ok.
# Callers are told (pitfall 9) that refused detection is heuristic.
_REFUSAL_OPENER_RE = re.compile(
    r"^\s*(i['’]m sorry|i can(?:no|['’])t\b|i cannot\b|i won['’]t\b|"
    r"i am (?:unable|not able)\b|i['’]m (?:unable|not able)\b|i must decline\b)",
    re.IGNORECASE,
)
_REFUSAL_MAX_LEN = 600


def _looks_refused(result_text: str | None) -> bool:
    if not isinstance(result_text, str):
        return False
    text = result_text.strip()
    if not text or len(text) > _REFUSAL_MAX_LEN or "```" in text:
        return False
    return bool(_REFUSAL_OPENER_RE.search(text))


# The command prints the policy area of a safeguard stop as: Details: `[cyber]`
_SAFEGUARD_CATEGORY_RE = re.compile(r"Details:\s*`?\[([a-z][a-z0-9_]{1,40})\]")


def _safeguard_stop(data: dict) -> bool:
    """Whether the service's own safeguards ended the turn. Measured 2026-12-31 with
    the command against a fake model service: such a stop is an ERROR result
    (exit 1, ``is_error`` true, no ``api_error_status``) whose ``stop_reason`` is
    ``refusal``. Read as a plain error, it ended the fallback walk and was never
    recorded. ``_looks_refused`` still catches a model that declines in its own words."""
    return data.get("stop_reason") == "refusal"


def _command_switched_models(data: dict) -> bool:
    """Whether the command itself moved to another model after a safeguard stop, and that
    one answered. The reply is then not from the model the call named, and the costliest
    model in ``modelUsage`` can still be the one that declined."""
    usage = data.get("modelUsage")
    return bool(data.get("safety_stops")) and isinstance(usage, dict) and len(usage) > 1


# The word "model" alone is not enough: a prompt too long "for this model", or a
# policy message that suggests another model, is about the request.
_MODEL_UNAVAILABLE_RE = re.compile(
    r"\b(?:invalid|unknown|unsupported) model\b"
    r"|\bmodel\b.{0,80}?\b(?:not (?:found|supported|available|allowed)|(?:does|may) not exist)\b"
    r"|\b(?:access to|(?:allowed|permitted) to use) (?:the |this )?(?:selected )?model\b",
    re.IGNORECASE,
)


def _model_unavailable(data: dict) -> bool:
    """Whether an error result says the MODEL is not there or not allowed, as against
    the prompt or the account being at fault. Measured 2026-12-31 against a fake model
    service: a 404 comes back as an error result with ``api_error_status`` 404 and the
    command's own "issue with the selected model" text, at no cost; a 400 or a 403
    carries the service's message, which is read for words that say the model cannot
    be used. The fallback
    ladder passes such a rung over. Nothing else reads this."""
    status = data.get("api_error_status")
    if status == 404:
        return True
    return status in (400, 403) and bool(_MODEL_UNAVAILABLE_RE.search(str(data.get("result") or "")))


def _rate_limited_payload(blob: str, account: str) -> dict:
    if _SEVEN_DAY_RE.search(blob):
        attribution = "7d"
    elif _FIVE_HOUR_RE.search(blob):
        attribution = "5h"
    else:
        attribution = "unattributable"
    # Attributable-to-7d IS reactive-failover-eligible; an UNATTRIBUTABLE
    # 429 is ALSO reactive-failover-eligible on the current account — it is
    # simply never recorded as a 7d fact.
    return {
        "status": "error",
        "failure_class": "rate_limited",
        "account": account,
        "window_attribution": attribution,
        "failover_eligible": True,
        "message": "consultation hit a rate limit on this account",
    }


def classify(
    rc: int, stdout: str, stderr: str, timed_out: bool, *, account: str,
    model: str = "", session_id: str = "",
) -> dict:
    """Classify a finished attempt into EXACTLY one of the six failure
    classes (no_headroom lives in the selector, not here) or an ok payload:
    subprocess_error, malformed_output, timeout, refused, rate_limited.

    ``model`` is the REQUESTED tier — every error payload carries it, and
    the refused message NAMES it, because the caller-driven ladder depends
    on the caller knowing which tier just refused (closing-review finding:
    a default call never states a model, so an unnamed refusal strands the
    caller guessing where on the ladder it stands).

    ``session_id`` is the id the CALLER already knows before this subprocess
    ever ran — either the resume target, or the fresh id ``_attempt`` minted
    and passed via ``--session-id`` before spawn (an earlier finding
    2026-09-08 23:19 EDT: a timeout previously returned NO session_id at
    all, because the CLI's own JSON — the only place a resume-only reading
    ever came from — never prints when the process is killed mid-run,
    leaving an unaddressable transcript on disk with no handle back to it).
    It is attached to EVERY branch below, including the three that return
    before any stdout is parsed (timeout, the non-JSON subprocess_error, and
    malformed_output) — those are exactly the branches the old
    ``data.get("session_id")`` read could never reach, since there was no
    ``data`` yet to read it from."""
    if timed_out:
        return {
            "status": "error",
            "failure_class": "timeout",
            "account": account,
            "model": model,
            "session_id": session_id or None,
            "message": stderr or "consultation timed out",
        }
    blob = f"{stdout}\n{stderr}"
    data = None
    try:
        data = json.loads(stdout) if stdout and stdout.strip() else None
    except (ValueError, TypeError) as exc:
        log.debug("command output is not JSON type=%s", type(exc).__name__)
        data = None
    if not isinstance(data, dict):
        if _RATE_LIMIT_RE.search(blob):
            payload = _rate_limited_payload(blob, account)
            payload["model"] = model
            payload["session_id"] = session_id or None
            return payload
        if rc != 0:
            return {
                "status": "error",
                "failure_class": "subprocess_error",
                "account": account,
                "model": model,
                "session_id": session_id or None,
                "returncode": rc,
                # Echoed subprocess output is secret-redacted before it can
                # land in the caller's transcript (review finding) — the
                # inbound scrub covers the prompt, not what the switcher or
                # the command emit on their own error paths.
                "message": scrub.redact_secrets(
                    (stderr or stdout or "no output").strip()[-2000:]
                ),
            }
        # Zero exit, non-JSON stdout: malformed. No strip-and-retry — the
        # contract is one JSON object; anything else is a defect upstream.
        return {
            "status": "error",
            "failure_class": "malformed_output",
            "account": account,
            "model": model,
            "session_id": session_id or None,
            "message": "stdout is not a JSON object",
            "stdout_prefix": scrub.redact_secrets((stdout or "")[:400]),
        }
    # The CLI's own reported id should equal what we told it to use via
    # --session-id/-r; prefer the CALLER's known id regardless, so a
    # divergence (which would itself be a CLI-behavior regression worth
    # surfacing, not silently swallowing) never produces a payload with no
    # id at all.
    session_id = session_id or data.get("session_id")
    if _safeguard_stop(data):
        reply = scrub.redact_secrets(str(data.get("result") or "").strip()[-2000:])
        found = _SAFEGUARD_CATEGORY_RE.search(reply)
        category = found.group(1) if found else None
        advice = ("Take out any request to print its reasoning word for word, then start fresh."
                  if category == "reasoning_extraction" else "Rework the brief and start fresh.")
        return {
            "status": "error",
            "failure_class": "refused",
            "account": account,
            "model": model,
            "refused_tier": model or "(unknown tier)",
            "safeguard_category": category,
            "session_id": session_id,
            "message": (f"the safeguards of {model or 'the model'} stopped this request "
                        f"(category: {category or 'not named'}). Do not resume this session. {advice}"),
            "result": reply,
        }
    if rc != 0 or data.get("is_error"):
        # api_error_status == 429 is the precise signal; the regex fallback
        # runs over STDERR ONLY on this branch — a JSON result whose TEXT
        # merely discusses rate limits (plausible when that is the
        # consultation's subject) must not be misclassified (review finding).
        if data.get("api_error_status") == 429 or _RATE_LIMIT_RE.search(stderr or ""):
            payload = _rate_limited_payload(blob, account)
            payload["session_id"] = session_id
            payload["model"] = model
            return payload
        return {
            "status": "error",
            "failure_class": "subprocess_error",
            "account": account,
            "model": model,
            "returncode": rc,
            "session_id": session_id,
            "terminal_reason": data.get("terminal_reason"),
            "api_error_status": data.get("api_error_status"),
            "model_unavailable": _model_unavailable(data),
            "message": scrub.redact_secrets(
                str(data.get("result") or stderr or "error result").strip()[-2000:]
            ),
        }
    result_text = data.get("result")
    if _looks_refused(result_text):
        tier = model or "(unknown tier)"
        return {
            "status": "error",
            "failure_class": "refused",
            "account": account,
            "model": model,
            "refused_tier": tier,
            "session_id": session_id,
            "message": (
                f"the {tier} tier declined the request (heuristic "
                "classification — see pitfall 9). Do not resume this "
                "session; rework the brief and retry THIS tier once fresh "
                "before escalating to the next ladder tier (pitfall 12)."
            ),
            "result": result_text,
        }
    # Force the caller's known id onto the ok payload too, so an "ok" result
    # can never disagree with every error branch above about which id this
    # attempt used — a real CLI mismatch would otherwise pass through
    # silently as data['session_id'] rather than surface as the regression
    # it would be.
    data["session_id"] = session_id
    return {"status": "ok", "data": data, "account": account}


def _model_used(data: dict) -> str | None:
    """The PRIMARY model that answered — the modelUsage entry with the
    largest costUSD, never merely the first key: an earlier measurement measured that
    real fallback-tier calls list a small side-call model (~$0.001, title
    generation) FIRST, so first-key would banner the wrong model on exactly
    the fallback calls the loud disclosure exists for (closing-review
    finding)."""
    usage = data.get("modelUsage")
    if isinstance(usage, dict) and usage:
        def _cost(v: object) -> float:
            if isinstance(v, dict):
                c = v.get("costUSD")
                if isinstance(c, (int, float)):
                    return float(c)
            return 0.0
        return max(usage.items(), key=lambda kv: _cost(kv[1]))[0]
    return None


def _fallback_disclosure(model_used: str | None, pinned_model: str | None = None) -> str | None:
    """``pinned_model`` is the model the caller named when it is a pinned one: a reply
    from that very model is what was asked for, not a fallback."""
    if model_used is None or model_used.startswith(config.primary_model_prefix()):
        return None
    if pinned_model and model_used.startswith(pinned_model):
        return None
    return (
        f"⚠️ FALLBACK MODEL ANSWERED: {model_used} — this is NOT Fable. "
        "Treat depth-of-reasoning claims accordingly; re-run on "
        f"{config.default_model()} when its headroom returns if a Fable-grade "
        "answer is required."
    )


def _ok_payload(
    data: dict, *, role: str, effort: str, account: str, five_h_measured: bool | None = None,
    pinned_model: str | None = None,
) -> dict:
    """``five_h_measured`` is the selector's reading for the account that ran: False says the
    accounts command reported no 5h window and the gate passed it on the 7d window alone. None is
    a path with no selector reading (a resume, or the direct fallback tiers)."""
    model_used = _model_used(data)
    disclosure = _fallback_disclosure(model_used, pinned_model)
    if _command_switched_models(data):
        used = list(data["modelUsage"])
        log.warning("command switched models by itself after a safeguard stop models=%s", ",".join(used))
        disclosure = (
            f"⚠️ THE COMMAND SWITCHED MODELS BY ITSELF after a safeguard stop (models used: "
            f"{', '.join(used)}). A weaker model may have written this. The operator turns that "
            "off in the 'settings_template' setting, so the 'models' list decides the order."
        )
    result_text = data.get("result")
    if disclosure and isinstance(result_text, str):
        result_text = f"{disclosure}\n\n{result_text}"
    return {
        "status": "ok",
        "role": role,
        "model_used": model_used,
        "session_id": data.get("session_id"),
        "cost_usd": data.get("total_cost_usd"),
        "duration_ms": data.get("duration_ms"),
        "num_turns": data.get("num_turns"),
        "effort": effort,
        "account": account,
        "five_h_measured": five_h_measured,
        "result": result_text,
        "fallback_disclosure": disclosure,
        "permission_denials": data.get("permission_denials"),
    }


def _email_slug(email: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", email)


def _active_account_email(snapshot=None) -> str:
    """Whichever account the accounts snapshot reports as the live default login RIGHT NOW.

    Deliberately reads the FULL accounts snapshot rather than the
    allowlist-filtered ``accounts.account_rows()``: the direct-invoke
    path runs on whatever is already active in the calling
    session's own scope, which need not be a member of the Fable
    pool at all — there is no selector here to intersect against an
    allowlist. ``snapshot`` is injectable for tests (mirrors
    ``accounts.account_rows(snapshot=None, ...)``'s own DI pattern); the
    default is the real, live snapshot read.
    """
    if snapshot is None:
        snapshot = account_snapshot.accounts_snapshot()
    for acct in snapshot.accounts:
        if acct.is_active:
            return acct.email
    raise FableError(
        "no_active_account",
        "the accounts snapshot reports no account as the active default login — the "
        "direct-invoke path has no account to run the consultation "
        "against.",
    )


def _apply_armed_stop(payload: dict) -> None:
    """Attach the armed-Stop disclosure to an error payload of a
    confirmed=True call whose failure may have landed after writing began
    (rate_limited / timeout / subprocess_error). The refusal class is
    excluded — a refusal produced no mutation attempt. Appends rather than
    overwrites, so class-specific detail survives."""
    if payload.get("failure_class") not in {"rate_limited", "timeout", "subprocess_error"}:
        return
    payload["armed_stop"] = True
    note = (
        "ARMED Stop — not retried anywhere: the target tree may carry a "
        "partial mutation. Inspect it (git status / git diff) before any "
        "further implement attempt, armed or unarmed."
    )
    prior = payload.get("message")
    payload["message"] = f"{prior} | {note}" if prior else note


def _scratch_dir_for(session_id: str) -> str:
    """Deterministic, session-keyed scratch cwd -- the SAME absolute path on
    a fresh mint and any later resume of that same session_id.

    The command persists a conversation incrementally (verified empirically,
    2026-09-10: real historical consult transcripts up to ~400KB exist in a
    per-account transcript store, keyed by a hash of the working directory and
    the session id, even for calls whose JSON result was never printed) -- but
    that project key is derived from the subprocess's CWD, not just the session
    id. The prior behavior minted a brand-new random tempdir
    (tempfile.mkdtemp) on EVERY call, so a resume attempt hashed to a
    DIFFERENT project key than the original call ever wrote to and would find
    nothing there regardless of whether the command had genuinely persisted
    turns. Keying the scratch path off the session id (instead of a random
    suffix) is the fix: a resume on a later call now launches from the
    identical cwd the first attempt used, so the command's own lookup resolves
    to the transcript it already wrote.

    Recreated EMPTY on every call (the caller's finally still rmtree's it
    after each attempt) -- the security property the module docstring
    states ("an empty cwd means 'readable regardless' reads nothing") is
    about emptiness, not path unpredictability, so a stable path satisfies
    it identically to a random one.
    """
    d = config.state_dir() / "scratch" / session_id
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return str(d)


_LOCK_POLL_S = 0.25


def _wait_for_account(lock_fh, account: str) -> bool:
    """Take the account's lock, waiting for a consultation already on it. True once it
    is held. False when this call was cancelled, or the server is stopping, while it
    waited: nothing is launched then. The wait ends after ``timeout_s`` with a refusal,
    because a consultation holds the lock for at most that long, so a longer wait means
    several calls are queued on one account and this one has spent a whole call's time
    without starting."""
    call = getattr(_current, "call", None)
    limit = config.timeout_s()
    began = time.monotonic()
    waited = False
    while True:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not waited:  # one line for the whole wait, not one per try
                waited = True
                if call is not None:
                    call.waiting = True
                log.info("waiting for a consultation on the same account account=%s", logs.account_tag(account))
        else:
            if waited:
                if call is not None:
                    call.waiting = False
                _current.waited_s = getattr(_current, "waited_s", 0.0) + time.monotonic() - began
                log.info("account free after a wait account=%s waited_s=%d",
                         logs.account_tag(account), time.monotonic() - began)
            return True
        if _shutting_down or (call is not None and call.cancelled):
            log.info("consultation cancelled while it waited for its account")
            return False
        if time.monotonic() - began >= limit:
            log.warning("gave up waiting for the account account=%s after_s=%d", logs.account_tag(account), limit)
            raise FableError(
                "account_busy",
                f"another consultation held this account for {int(limit)} seconds, the whole "
                "time one call may take, and this call never started. Nothing was launched "
                "or spent. Try again later, or check fable_headroom for another account.",
            )
        time.sleep(_LOCK_POLL_S)


def _attempt(
    *,
    account: str,
    system_prompt: str,
    brief: str,
    model: str,
    effort: str,
    confirmed: bool,
    add_dirs: list[str],
    session_id: str | None,
    git_write_override: bool,
    role: str,
    store: call_state.CallStateStore,
    direct: bool = False,
) -> dict:
    """One subprocess attempt on one account. Scrub chokepoint runs HERE,
    immediately before the spawn, on the fully assembled prompt — every
    path (fresh, resume, any account/tier, switcher-wrapped or direct) funnels
    through this function. ``direct=True`` builds the direct-invoke argv
    instead of the switcher-wrapped one; ``account``
    is still required either way — it labels the per-account lock and the
    call-state row, and the active account is NOT exempt from those
    (self-review rejection, refused-resume rejection, 429
    cooldowns all still apply to it).

    ``session_id`` here is the RESUME target (or None for a fresh call) —
    same parameter as before. On a fresh call this function mints its own
    id, records a ``pending`` call-state row for it BEFORE the subprocess
    spawns, passes it through the new-session group, and hands the SAME
    id to ``classify()`` so every returned payload — including a timeout,
    which never gets to read the command's own JSON — carries a real
    session_id (an earlier finding). A resume call's
    own target is never re-recorded as pending here; that row already
    exists and is left alone until ``consult()``'s ``_record`` overwrites it
    with this attempt's outcome.

    A timed-out consult IS now a real resume candidate, corrected
    2026-09-10 -- see ``_scratch_dir_for``'s docstring for the mechanism
    (the command persists incrementally; the scratch cwd is what makes the
    persisted transcript findable again) and its own caveat: this is
    unverified against a genuine live timeout as of this commit, since
    confirming it costs real account spend. Report back whether a real
    resume of a timed-out session_id actually continues from prior turns."""
    scrub.scan_or_refuse(system_prompt + "\n\n" + brief)
    # Not configured is refused here, before any call-state row, scratch dir or
    # lock exists: nothing has been recorded and nothing can be spent.
    require_launch_configured(direct, git_write_override)
    mint_id = session_id or str(uuid.uuid4())
    lock_path = config.locks_dir() / f"{_email_slug(account)}.lock"
    # Per-account file lock held from before the scratch folder is made until after
    # it is removed: two server processes (one per CC session) must not run
    # concurrent consultations on the same account, and two resumes of one session
    # share one folder, which the later one would otherwise empty under the first.
    waited_before = getattr(_current, "waited_s", 0.0)
    with open(lock_path, "w", encoding="utf-8") as lock_fh:
        if not _wait_for_account(lock_fh, account):
            return classify(-1, "", "cancelled before launch", False,
                            account=account, model=model, session_id=mint_id)
        try:
            if not session_id:  # after the wait, so a call that never got its turn leaves no row
                store.record_pending(mint_id, role=role, account=account,
                                     via="direct" if direct else "switcher")
            scratch = _scratch_dir_for(mint_id)
            try:
                prompt_file = os.path.join(scratch, "system-prompt.md")
                with open(prompt_file, "w", encoding="utf-8") as fh:
                    fh.write(system_prompt)
                argv_kwargs = dict(
                    model=model,
                    effort=effort,
                    budget_usd=config.max_budget_usd(),
                    confirmed=confirmed,
                    add_dirs=add_dirs,
                    system_prompt_file=prompt_file,
                    session_id=session_id,
                    mint_session_id=None if session_id else mint_id,
                    git_write_override=git_write_override,
                )
                argv = (
                    build_direct_argv(**argv_kwargs)
                    if direct
                    else build_argv(account=account, **argv_kwargs)
                )
                line = "role=%s account=%s session=%s armed=%s" % (
                    role, logs.account_tag(account), mint_id, confirmed,
                )
                log.info("consultation start %s model=%s effort=%s git_write=%s direct=%s resume=%s",
                         line, model, effort, git_write_override, direct, bool(session_id))
                began = time.monotonic()
                rc, out, err, timed_out = _spawn(argv, brief, scratch, config.timeout_s())
                payload = classify(
                    rc, out, err, timed_out, account=account, model=model, session_id=mint_id,
                )
                data = payload.get("data")
                cost = data.get("total_cost_usd") if isinstance(data, dict) else None
                log.log(logging.INFO if payload.get("status") == "ok" else logging.WARNING,
                        "consultation end %s rc=%s status=%s failure=%s cost_usd=%s ms=%d",
                        line, rc, payload.get("status"), payload.get("failure_class"),
                        cost if isinstance(cost, (int, float)) else "-", (time.monotonic() - began) * 1000)
                run_log.record(payload, role=role, model=model, effort=effort, armed=confirmed, resume=bool(session_id),
                               session_id=mint_id, account=account, brief=brief, ms=int((time.monotonic() - began) * 1000),
                               waited_s=round(getattr(_current, "waited_s", 0.0) - waited_before, 1))
                return payload
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


# A rung of the ladder that could not run at all is passed over, like one that declined.
_RUNG_PASSED_OVER = frozenset({"no_headroom", "no_active_account", "pinned_account_unavailable", "account_busy"})


def _record_safeguard_stop(payload: dict, *, role, brief, material, confirmed, scope, target_repo,
                           effort, alias_internal_names, brief_changes) -> None:
    """Keep the prompt a model declined (``safeguard_log``). Never raises."""
    try:
        sent = scrub.alias_internal_names(brief) if alias_internal_names else brief
        system_prompt = prompts.build_prompt(
            role, confirmed=confirmed, material=material, scope=scope, target_repo=target_repo)
        safeguard_log.record(
            role=role, model=payload.get("model") or "", effort=effort or prompts.ROLE_EFFORT_DEFAULT.get(role),
            session_id=payload.get("session_id"), armed=confirmed, account=payload.get("account"),
            system_prompt=system_prompt, brief=sent, reply=payload.get("result"),
            category=payload.get("safeguard_category"), brief_changes=brief_changes,
        )
    except Exception as exc:  # the caller still gets the call's own result
        log.error("safeguard stop not recorded type=%s", type(exc).__name__)


def _dry_run(*, role: str, brief: str, material=None, confirmed=False, session_id=None, model=None,
             effort=None, scope=None, target_repo=None, git_write_override=False,
             alias_internal_names=False) -> dict:
    """What a call would send, after every check that needs no account. Nothing launches,
    no account is read and no session is recorded, so it spends nothing."""
    if role not in prompts.ROLES:
        raise FableError("invalid_role", f"unknown role '{role}' — valid roles: {', '.join(prompts.ROLES)}")
    if not isinstance(brief, str) or not brief.strip():
        raise FableError("invalid_brief", EMPTY_BRIEF)
    resolved = validate_model(model)
    if session_id:  # the stored row decides this, so it needs no account
        call_state.validate_resume(call_state.CallStateStore(config.call_state_path()), session_id, role)
    add_dir_roots(material, target_repo, role)
    sent = scrub.alias_internal_names(brief) if alias_internal_names else brief
    system_prompt = prompts.build_prompt(role, confirmed=confirmed, material=material, scope=scope,
                                         target_repo=target_repo)
    scrub.scan_or_refuse(system_prompt + "\n\n" + sent)
    log.info("dry run role=%s model=%s chars=%d", role, resolved, len(sent))
    return {"status": "ok", "dry_run": True, "role": role, "model": resolved,
            "effort": validate_effort(role, effort), "armed": bool(confirmed), "resume": bool(session_id),
            "role_text": system_prompt, "brief_sent": sent}


EMPTY_BRIEF = (
    "brief must be a non-empty string. State the order in its giver's own words, what the answer must "
    "hold, what the work is judged by, what to read and in what order, and the bounds."
)


def consult(*, brief: str, clean_brief: bool = True, dry_run: bool = False, **call) -> dict:
    """One consultation (``_consult_ladder``), sent with the brief ``brief_cleaner`` made.

    The brief is cleaned once, before the first launch, and every model gets the same text.
    Nothing is reworded after a stop. The reply lists each edit (``brief_changes``) and any
    advice (``brief_notes``). ``dry_run`` gives back what would be sent and stops there. The brief is scanned for secrets as the caller wrote it too, so
    an edit cannot break up a secret's shape.
    """
    changes, notes = [], []
    if clean_brief and isinstance(brief, str):
        cleaned, changes, notes = brief_cleaner.clean(brief)
        if changes:
            scrub.scan_or_refuse(brief)
            brief = cleaned
    if isinstance(brief, str):
        if brief_frame.FILL_MARK in brief and not dry_run:
            raise FableError("invalid_brief", brief_frame.UNFILLED)
        notes = brief_frame.notes(brief, call.get("role"), call.get("material"), call.get("target_repo")) + notes
    _current.waited_s = 0.0
    out = _dry_run(brief=brief, **call) if dry_run else _consult_ladder(brief=brief, brief_changes=changes, **call)
    out["brief_changes"] = changes
    out["brief_notes"] = notes
    if not dry_run:
        out["waited_s"] = round(_current.waited_s, 1)
    if out.get("status") == "ok" and not dry_run:
        out["check_answer"] = brief_frame.AFTER
    return out


def _consult_ladder(
    *,
    role: str,
    brief: str,
    material: list[str] | None = None,
    confirmed: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    scope: str | None = None,
    target_repo: str | None = None,
    git_write_override: bool = False,
    alias_internal_names: bool = False,
    brief_changes: list[dict] | None = None,
) -> dict:
    """One consultation, and the fallback ladder when a model declines (operator order
    2026-12-31).

    The ladder is the ``models`` setting, in its own order: the operator lists a model's
    versions newest first, then the next less capable model's versions, and so on. When
    the model that ran trips its safeguards (``refused``), the prompt is recorded
    (``safeguard_log``) and the next model in the list is tried, whichever model the call
    started on, until one answers. A rung that is rate limited, cannot run at all, or names a
    model the account cannot use, is passed over. Any other failure ends the walk with that failure. A rung reached by
    falling back picks its account with the account selector, as the default model does
    (operator order 2026-12-31), and not from the active login; a pinned model still
    uses its own account.

    Two calls never walk the ladder, and both still record the declined prompt. An armed
    call stops where it is: a confirmed call is never retried anywhere, because the
    target tree may hold a partial change. A resume stops too: the next model would start
    fresh, without the conversation the caller meant to continue.
    """
    args = dict(role=role, brief=brief, material=material, confirmed=confirmed, session_id=session_id,
                effort=effort, scope=scope, target_repo=target_repo,
                git_write_override=git_write_override, alias_internal_names=alias_internal_names)
    noted = dict(role=role, brief=brief, material=material, confirmed=confirmed, scope=scope,
                 target_repo=target_repo, effort=effort, alias_internal_names=alias_internal_names,
                 brief_changes=brief_changes)
    out = _consult_one(model=model, **args)
    if out.get("failure_class") != "refused":
        return out
    _record_safeguard_stop(out, **noted)
    if session_id or confirmed:
        return out
    first = out.get("model") or validate_model(model)
    ladder = config.models()
    later = ladder[ladder.index(first) + 1:] if first in ladder else []
    chain = [{"model": first, "outcome": "refused", "session_id": out.get("session_id")}]
    declined = out
    for rung in later:
        log.warning("model declined, trying the next one from=%s to=%s", chain[-1]["model"], rung)
        try:
            out = _consult_one(model=rung, selector=True, **args)
        except FableError as exc:
            if exc.error_class not in _RUNG_PASSED_OVER:
                log.warning("fallback ended by a refusal before launch model=%s", rung)
                raise
            log.warning("fallback model could not run, passed over model=%s", rung)
            chain.append({"model": rung, "outcome": exc.error_class, "session_id": None})
            continue
        outcome = "ok" if out.get("status") == "ok" else out.get("failure_class")
        if out.get("model_unavailable"):  # this account cannot use that model: not a stop
            outcome = "model_unavailable"
        chain.append({"model": rung, "outcome": outcome, "session_id": out.get("session_id")})
        if outcome == "ok":
            notice = (f"⚠️ ANSWERED BY {out.get('model_used') or rung} after {first} declined "
                      "(safeguard stop). The models tried are in fallback_chain.")
            out["fallback_chain"] = chain
            out["fallback_notice"] = notice
            log.warning("fallback answered model=%s after=%s tried=%d", rung, first, len(chain))
            if isinstance(out.get("result"), str):
                out["result"] = f"{notice}\n\n{out['result']}"
            return out
        if outcome == "refused":
            _record_safeguard_stop(out, **noted)
            declined = out
            continue
        if outcome in ("rate_limited", "model_unavailable"):
            log.warning("fallback model passed over model=%s reason=%s", rung, outcome)
            continue
        log.warning("fallback ended by a failure model=%s class=%s", rung, outcome)
        out["fallback_chain"] = chain
        return out
    log.warning("fallback found no model that answered first=%s tried=%d", first, len(chain))
    final = dict(declined)
    final["fallback_chain"] = chain
    final["message"] = (
        f"{first} declined the request, and no later configured model answered "
        f"({len(chain)} tried, see fallback_chain). Each declined prompt is recorded for "
        "review. Rework the brief and start fresh."
    )
    return final


def _consult_one(
    *,
    role: str,
    brief: str,
    material: list[str] | None = None,
    confirmed: bool = False,
    session_id: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    scope: str | None = None,
    target_repo: str | None = None,
    git_write_override: bool = False,
    alias_internal_names: bool = False,
    selector: bool = False,
) -> dict:
    """Orchestrate one consultation on one model: validate, select, attempt, classify.

    ``selector`` is set for a rung of the fallback ladder: a model that would follow the
    active login picks its account with the selector instead.

    Per call: at most ONE subprocess attempt per candidate account, at most
    N total (N = candidate count). Only a rate_limited failure moves to the
    next candidate; any other failure returns immediately. This cap is
    separate from the model ladder, which is CALLER-driven across calls.
    """
    if role not in prompts.ROLES:
        raise FableError(
            "invalid_role",
            f"unknown role '{role}' — valid roles: {', '.join(prompts.ROLES)}",
        )
    if not isinstance(brief, str) or not brief.strip():
        raise FableError("invalid_brief", EMPTY_BRIEF)
    resolved_model = validate_model(model)
    # The caller's model choice, not session_id, decides the launch
    # mechanism for THIS call — a resumed session pinned to an account that
    # was already active when minted must stay direct too, or wrapping it in
    # the switcher launch would refuse it outright (the switcher refuses the
    # CURRENT default-login account).
    direct = resolved_model in direct_invoke_models() and not selector
    # A pinned model runs on its own account, whichever login is active.
    pin = config.pinned_accounts().get(resolved_model)
    pinned_model = resolved_model if pin else None
    resolved_effort = validate_effort(role, effort)
    add_dirs = add_dir_roots(material, target_repo, role)
    if alias_internal_names:
        brief = scrub.alias_internal_names(brief)
    system_prompt = prompts.build_prompt(
        role,
        confirmed=confirmed,
        material=material,
        scope=scope,
        target_repo=target_repo,
    )
    store = call_state.CallStateStore(config.call_state_path())

    def _record(payload: dict, account: str) -> None:
        sid = payload.get("session_id") or (payload.get("data") or {}).get("session_id")
        if sid:
            store.record_result(
                sid,
                role=role,
                account=account,
                status=payload.get("status", "error"),
                terminal_reason=(payload.get("data") or {}).get("terminal_reason")
                if payload.get("status") == "ok"
                else payload.get("terminal_reason"),
                failure_class=None if payload.get("status") == "ok" else payload.get("failure_class"),
            )

    if session_id:
        # RESUME: never runs the account selector — targets the account
        # recorded for this session_id (rule d; sessions are account-pinned).
        row = call_state.validate_resume(store, session_id, role)
        account = row["account"]
        if pin and account != pin:
            raise FableError(
                "account_mismatch",
                f"session '{session_id}' ran on another account than the one model "
                f"'{resolved_model}' is pinned to. A session stays on its account, so this "
                "model cannot resume it. Resume it with the model it ran on, or start fresh.",
            )
        # A default-tier session can now be PINNED TO THE ACTIVE ACCOUNT, since
        # `is_active` stopped being a selector exclusion (accounts.py module
        # docstring). Such a session was minted through the direct argv, and
        # wrapping its resume in the switcher launch
        # would be refused outright for the same reason the mint was — the
        # switcher cannot swap into the login it is already on. So the launch path is
        # decided by BOTH the model tier and the live active account, never
        # the model alone; deciding it on the model alone is what would have
        # broken every resume of an active-account fable session.
        # A session the switcher started (a fallback rung on a pool account) lives under
        # that account's own profile, so it resumes like a default-model session and the
        # shared-store check below does not apply to it.
        by_switcher = row.get("via") == "switcher"
        direct = direct and not by_switcher
        resume_direct = direct or account == _active_account_email()
        if direct:
            # The switcher-wrapped path enforces the pin STRUCTURALLY: every
            # launch goes through the switcher, which REFUSES to launch at all
            # when `account` is already the active default login (it raises
            # rather than falling back to a plain launch) instead of silently
            # running unwrapped. So a switcher-wrapped mint's transcript is
            # ALWAYS written under that account's own isolated session
            # profile, never under the shared store a direct-invoke launch
            # reads/writes. The direct-invoke path has no such isolation:
            # build_direct_argv() never relocates the configuration directory,
            # so a direct-invoke mint AND a direct-invoke resume both always hit
            # the ONE shared store, keyed on whatever account happens
            # to be the active default login at the time — a session minted
            # this way is pinned to whichever account was active AT MINT
            # (see the fresh-mint branch below, `account =
            # _active_account_email()`), and that pin can drift from the
            # NOW-active account by resume time (e.g. an intervening
            # account switch). Verified this does NOT fail loudly on that
            # drift: the transcript file sits at the same physical path
            # regardless of which account's credentials are currently
            # active, so an unmatched-active resume would silently continue
            # the pinned session under the CURRENT account's
            # credentials/quota instead of refusing. (A session minted on
            # the switcher-wrapped path and later resumed direct cannot hit
            # this: its transcript lives under the OTHER account's isolated
            # profile dir, so the shared store has nothing at that
            # session_id and the resume fails loudly instead — "No
            # conversation found...", exit 1, no spawn cost, verified
            # empirically.) Refuse BEFORE any spawn rather than let the
            # shared, unswapped transcript store paper over the mismatch.
            active = _active_account_email()
            if active != account:
                raise FableError(
                    "account_mismatch",
                    f"session '{session_id}' is pinned to account "
                    f"'{account}', but the active default login is now "
                    f"'{active}'. The direct-invoke path runs against "
                    "whichever account is currently active, with no "
                    "account-swap mechanism of its own, so it cannot honor "
                    "this session's recorded pin. Refusing before spawn "
                    "(fail closed) rather than risk resuming under the "
                    "wrong account's credentials. Switch the active login "
                    f"back to '{account}' and retry, or start a fresh "
                    "session instead.",
                )
        payload = _attempt(
            account=account,
            system_prompt=system_prompt,
            brief=brief,
            model=resolved_model,
            effort=resolved_effort,
            confirmed=confirmed,
            add_dirs=add_dirs,
            session_id=session_id,
            git_write_override=git_write_override,
            role=role,
            store=store,
            direct=resume_direct,
        )
        if payload.get("failure_class") == "rate_limited":
            store.set_cooldown(account, config.cooldown_s())
        _record(payload, account)
        if payload["status"] == "ok":
            return _ok_payload(payload["data"], role=role, effort=resolved_effort, account=account,
                               pinned_model=pinned_model)
        if confirmed:
            # Disclosure symmetry (closing-review finding): arming by
            # resuming the unarmed session is the PRIMARY armed path, and
            # a 429/timeout/crash here may equally land after writing began.
            # The resume path never retries anyway (account-pinned, no
            # selector) — this attaches the same Stop disclosure.
            _apply_armed_stop(payload)
        return payload

    if direct or pin:
        # A pinned model: its own account, through the switcher unless that account is
        # the active login. One attempt, like the fallback tiers below, and no failover:
        # a pin names one account.
        # Fallback tiers: skip the account selector
        # entirely — no accounts.account_rows()/require_candidates() call,
        # no draw against the isolated account pool. Run ONE attempt
        # against whatever account is already the active default login in
        # the calling session's own scope. Every other invariant still
        # applies (the direct-invoke path follows the same
        # rules) — the shared call-state store still locks/records/cools
        # down this account exactly like a selector-path account; it is NOT
        # exempt from self-review rejection, refused-resume rejection, or
        # 429 cooldowns.
        if pin:
            account, launch_direct = pin, _pinned_launch(pin, resolved_model)
        else:
            account, launch_direct = _active_account_email(), True
        payload = _attempt(
            account=account,
            system_prompt=system_prompt,
            brief=brief,
            model=resolved_model,
            effort=resolved_effort,
            confirmed=confirmed,
            add_dirs=add_dirs,
            session_id=None,
            git_write_override=git_write_override,
            role=role,
            store=store,
            direct=launch_direct,
        )
        if payload.get("failure_class") == "rate_limited":
            store.set_cooldown(account, config.cooldown_s())
        _record(payload, account)
        if payload["status"] == "ok":
            return _ok_payload(payload["data"], role=role, effort=resolved_effort, account=account,
                               pinned_model=pinned_model)
        if confirmed:
            # Same armed-Stop disclosure as the selector path — a 429/crash/
            # timeout here may equally land after writing began, and there
            # is no other account to fail over to anyway (there was never a
            # candidate list on this path).
            _apply_armed_stop(payload)
        return payload

    # FRESH: selector path (the default model — the switcher-managed pool).
    rows = accounts.account_rows(cooldowns=store.cooldowns())
    candidates = accounts.require_candidates(rows)
    attempts: list[dict] = []
    for cand in candidates:
        account = cand["email"]
        # The ACTIVE account is a candidate like any other (the operator's
        # rule is enabled + 5h avail > 0 + 7d avail > 0 + greatest Fable
        # avail — `is_active` is not one of its terms). What `is_active`
        # decides is only HOW to launch it: the switcher launch
        # REFUSES the current default login and fails before anything
        # starts, so the active account runs through the direct, no-wrapper
        # argv. Same selector, same ranking, same
        # call-state locking/recording/cooldowns — only the launch mechanism
        # differs, and it differs because the switcher cannot swap into the
        # account it is already on.
        payload = _attempt(
            account=account,
            system_prompt=system_prompt,
            brief=brief,
            model=resolved_model,
            effort=resolved_effort,
            confirmed=confirmed,
            add_dirs=add_dirs,
            session_id=None,
            git_write_override=git_write_override,
            role=role,
            store=store,
            direct=bool(cand.get("is_active")),
        )
        if payload.get("failure_class") == "rate_limited":
            store.set_cooldown(account, config.cooldown_s())
            _record(payload, account)
            if confirmed:
                # ARMED Stop (never auto-retried): a 429/crash/timeout during
                # an armed call may land AFTER it began writing, and the
                # server cannot know. Failing over to another account against
                # a possibly-dirty tree is exactly the forbidden retry — the
                # caller must inspect the tree (git status/diff) first.
                _apply_armed_stop(payload)
                return payload
            # UNARMED only: rate_limited moves to the next candidate.
            attempts.append(payload)
            log.warning("rate limited, trying the next account account=%s", logs.account_tag(account))
            continue
        _record(payload, account)
        if payload["status"] == "ok":
            return _ok_payload(
                payload["data"], role=role, effort=resolved_effort, account=account,
                five_h_measured=cand.get("five_h_measured"),
            )
        if confirmed:
            _apply_armed_stop(payload)
        payload["attempts_before_this"] = attempts
        return payload
    return {
        "status": "error",
        "failure_class": "rate_limited",
        "message": (
            f"all {len(attempts)} candidate account(s) rate-limited; each is "
            "now in cooldown — retry later or check fable_headroom."
        ),
        "attempts": attempts,
    }
