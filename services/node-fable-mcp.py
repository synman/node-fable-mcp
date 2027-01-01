#!/usr/bin/env python3
"""node-fable-mcp — one-shot headless Fable consultations through a configured command.

FastMCP stdio server exposing exactly three tools: `fable_prepare` (turn an order
into a brief), `fable_consult` (launch or resume a consultation) and
`fable_headroom` (read-only account eligibility).
Layout: entry file + `node_fable` package under services/. Everything that
depends on the machine is a setting (see the README's settings table).
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import logging
import os
import re
import signal
import sys
import time
import traceback
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated

SERVICES_DIR = Path(__file__).resolve().parent
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

import anyio
from mcp.server.stdio import stdio_server
from mcp.types import ToolAnnotations
from pydantic import Field

import fable_sdk as sdk
from fable_sdk import Context
from node_fable import accounts, answer_size, brief_prepare, call_state, config, logs, runner
from node_fable.errors import FableError

switch = logs.start()  # before the SDK builds its server, which would set logging up itself
sdk.withhold_sdk_text()
log = logging.getLogger("node_fable.server")  # not __name__, which is __main__ when run

__version__ = "2.9.2"

INSTRUCTIONS = """\
SPEND AND WRITE RISK: `fable_consult` costs real money on a real account on every call, and `confirmed=True` arms it to edit and write files on the granted directories. Set `confirmed` only on explicit operator approval.
node-fable-mcp is your advisor: one-shot headless consultations with Fable, Mythos, Opus or another configured model. Search for it when an order names one, or asks for an adversarial review, a diff review, a plan, a root-cause diagnosis or a scoped implementation from one. Not for back-and-forth.
A SHORT ORDER IS ENOUGH: "have your mythos advisor attack <name>", "have your opus advisor take a look at <name>", "fable refactor <name>". Any configured model family can be the advisor. The name is an app, repository, server, skill, folder or tracker. Such an order approves one paid, read-only run: do not ask again.
START WITH `fable_prepare(order=<their words>)`, free. It finds the work, picks the model and the answer's parts, writes the whole brief and names what you must gather yourself. Repeat until it says ready, then pass its brief and call to `fable_consult`.
Models: omit `model` for the newest Fable. Mythos: model="mythos" gives its newest version. Use it when the operator names it, or for security or life-sciences work its account is verified for.
Tools: `fable_consult` runs one role-framed consultation (adversarial_review, review_diff, plan, diagnose, implement). Unarmed, the default, it only reads. `fable_headroom` shows, free, which account has capacity.
A secret found in a brief refuses the call outright.
"""

SKILLS_DIR = SERVICES_DIR / "skills"
_SKILLS, SKILLS_NOT_SERVED = sdk.skills_extension(SKILLS_DIR)
if _SKILLS:  # a client can refuse to load a served skill; both reads below stay open to it
    INSTRUCTIONS += (
        "Skill: `fable-consultations`, for the whole path: order, brief, model, results, resuming. If loading it is refused, read "
        "skill://fable-consultations/SKILL.md as a resource, or the file "
        f"{SKILLS_DIR}/fable-consultations/SKILL.md. Either read is sanctioned.\n"
    )

mcp = sdk.build_server("node-fable-mcp", INSTRUCTIONS, __version__, _SKILLS)

PROGRESS_EVERY_S = 60.0  # far inside a client's limit on a silent stdio call


def _server_build_sha() -> str | None:
    """Short git SHA of this checkout's HEAD, read once at import time.

    This is a long-running stdio server: a fixed source-tree bug lands the
    moment it's committed but the RUNNING process keeps serving the old code
    until something restarts it.
    Two callers independently reading the same real bug and the same real
    fix reached opposite conclusions on 2026-09-09/10 because the answer
    depended on which of four concurrently-running server generations
    happened to serve the call, and nothing in the payload disclosed which
    one that was. Stamping the build lets a caller tell "genuinely still
    broken" from "this process just hasn't restarted yet" without needing
    to cross-reference `ps` and `git log` by hand.

    Pure file read (loose-ref HEAD only, no packed-refs fallback — this
    app's own checkout has never packed its refs) — no subprocess, matching
    the fork-cost hierarchy even where the app's core purpose is spawning
    one. Never raises; an unreadable checkout yields None rather than
    breaking every payload over a diagnostics-only field.
    """
    try:
        git_dir = SERVICES_DIR.parent / ".git"
        if git_dir.is_file():  # a linked worktree: the file names the real git directory
            git_dir = git_dir.parent / git_dir.read_text().strip().removeprefix("gitdir: ")
        head = (git_dir / "HEAD").read_text().strip()
        if head.startswith("ref:"):
            common = git_dir / "commondir"  # branch refs live in the main git directory
            refs_dir = git_dir / common.read_text().strip() if common.is_file() else git_dir
            sha = (refs_dir / head.split(" ", 1)[1]).read_text().strip()
        else:
            sha = head
        return sha[:12] or None
    except Exception as exc:
        log.warning("build sha unreadable type=%s", type(exc).__name__)
        return None


_SERVER_BUILD_SHA = _server_build_sha()


def _json(payload: dict) -> str:
    payload.setdefault("server_build", _SERVER_BUILD_SHA)
    if "result" in payload:  # last, because a client may show only the start of a long reply
        payload["result"] = payload.pop("result")
    return json.dumps(payload, ensure_ascii=False, default=str)


_CODE = re.compile(r"[A-Za-z0-9_]{1,40}")


def _code(value) -> str:
    """A status or failure code for a line. Anything that is not a short code is not written."""
    if value is None:
        return "-"
    return value if isinstance(value, str) and _CODE.fullmatch(value) else "other"


def _ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def _where(exc: BaseException) -> str:
    """File and line of a raise, without the exception's own words."""
    frames = traceback.extract_tb(exc.__traceback__)
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "-"


def _outcome(name: str, result: str, start: float) -> None:
    """One line a call: the tool, its status and its failure code, never the brief or the reply."""
    try:
        payload = json.loads(result)
        status = payload.get("status")
        failure = payload.get("failure_class") or payload.get("error_class")
    except (ValueError, TypeError, AttributeError) as exc:
        log.debug("tool %s result unread type=%s", name, type(exc).__name__)
        status, failure = "unread", None
    log.log(logging.INFO if status == "ok" else logging.WARNING,
            "tool %s status=%s failure=%s ms=%d", name, _code(status), _code(failure), _ms(start))


ANSWER_NOTE = answer_size.NOTE + (
    " The whole reply of a consultation stays in the transcript of its `session_id`, under the account that ran it."
)


def _logged(fn):
    """Log every call of a tool, read the log switch before it, and cut an answer too large to send."""
    name = fn.__name__

    @contextlib.contextmanager
    def timed():
        switch.check()
        start = time.monotonic()
        try:
            yield start
        except BaseException as exc:
            log.warning("tool %s failed type=%s ms=%d", name, type(exc).__name__, _ms(start))
            raise

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def run(*args, **kwargs):
            with timed() as start:
                result = await fn(*args, **kwargs)
            _outcome(name, result, start)
            return answer_size.fit(result, ANSWER_NOTE)
    else:
        @functools.wraps(fn)
        def run(*args, **kwargs):
            with timed() as start:
                result = fn(*args, **kwargs)
            _outcome(name, result, start)
            return answer_size.fit(result, ANSWER_NOTE)
    return run


async def _keep_reporting(ctx: Context, call: runner.Call) -> None:
    """Send progress while a consultation runs: a client may drop a stdio call that
    stays silent. The SDK sends nothing when the caller asked for no progress."""
    started = anyio.current_time()
    try:
        while True:
            await anyio.sleep(PROGRESS_EVERY_S)
            await ctx.report_progress(anyio.current_time() - started, message=(
                "waiting: another consultation is using this account" if call.waiting else "consultation running"))
    except Exception as exc:  # a failed report never takes the consultation down
        log.warning("progress reports stopped type=%s", type(exc).__name__)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Fable Consult",
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)
@_logged
async def fable_consult(
    role: Annotated[str, Field(description=(
        "adversarial_review: find what is wrong with a work, or list the changes it needs. "
        "review_diff: judge one set of changes. plan: how to build something. diagnose: the "
        "cause of a fault. implement: a scoped change. Sets the role text, which sits above "
        "the brief, and the effort default. Read the role text free with dry_run."
    ))],
    brief: Annotated[str, Field(description=(
        "All the consultation knows: it cannot see your conversation or ask you anything. "
        "Take it from fable_prepare, which writes it from the order and the paths. By hand: "
        "State (1) the order, copied in its giver's own words; (2) what the answer must hold, "
        "part by part; (3) what the work is judged by, as a file or quotes; (4) what the work "
        "is, in a few sentences; (5) what to read, in what order, what is too large, what is "
        "missing; (6) the bounds: what must not change, what is closed, what a run may cost. "
        "Mark which rules are the giver's and which are yours. Leave out what you suspect is "
        "wrong, also as a question: it steers the answer. A secret "
        "refuses the call. Its prose is cleaned first (see clean_brief)."
    ))],
    material: Annotated[list[str] | None, Field(description=(
        "Local paths to grant read access to (directory-grant roots; a file grants its parent "
        "directory). Name each one in the brief. Keep your own list of suspected faults out of "
        "them: a file marked read last is still found early. They must exist, be readable and fall inside the granted roots; "
        "the configured forbidden roots are never grantable, directly or via an "
        "ancestor directory (granting $HOME is refused when a forbidden root lies under it)."
    ))] = None,
    confirmed: Annotated[bool, Field(description=(
        "False = unarmed read-only; True = armed writes (the configured armed tools on "
        "the granted directories, a real immediate mutation). Set True only on explicit "
        "operator approval you can cite (see WRITE GUARD)."
    ))] = False,
    session_id: Annotated[str | None, Field(description=(
        "Resume a prior Fable-minted session (pitfalls 4/5/7). Unknown ids are refused "
        "fail-closed. Omit it to mint a FRESH session: the server assigns and records "
        "that id BEFORE spawning, so it comes back in the result even on a timeout or "
        "any other failure, not only on success."
    ))] = None,
    model: Annotated[str | None, Field(description=(
        "One of the configured model ids, or a family's own word such as \"mythos\" for its newest "
        "version (the configured default when omitted); anything else is rejected before launch. `fable_headroom` lists them, and "
        "which ones are pinned to one account. When the operator names a model, such as \"your "
        "mythos advisor\", pass it, whatever the work. Else omit it for ordinary work, and name a Mythos "
        "id only for security or life-sciences work that the pinned account's "
        "organization is verified for: it is the same model as the Fable of its version, "
        "without some of Fable's cyber and biology safeguards, so it is no stronger elsewhere."
    ))] = None,
    effort: Annotated[str | None, Field(description=(
        "low/medium/high/xhigh/max; default per role; raising it costs real time, "
        "lowering it risks an unflagged shallower answer (pitfall 11)."
    ))] = None,
    scope: Annotated[str | None, Field(description=(
        "plan role only: granularity of the plan (free text, e.g. \"phases\" or "
        "\"per-file edits\"); default \"standard\"."
    ))] = None,
    target_repo: Annotated[str | None, Field(description=(
        "diagnose/implement: the repository path to grant."
    ))] = None,
    git_write_override: Annotated[bool, Field(description=(
        "Drops the git-write deny for this one call. Operator-authorized use only, "
        "with a citable current-turn operator instruction (see WRITE GUARD)."
    ))] = False,
    alias_internal_names: Annotated[bool, Field(description=(
        "When True, applies simple hostname/IP aliasing to the brief before sending. "
        "Default False."
    ))] = False,
    dry_run: Annotated[bool, Field(description=(
        "True returns the role text, the brief as it would be sent and brief_notes on what it "
        "lacks. Starts nothing and spends nothing. Use it before every paid call you have not "
        "made in this shape before. Default False."
    ))] = False,
    clean_brief: Annotated[bool, Field(description=(
        "Default True: plain words for the configured house words, and a request to print "
        "the model's thinking becomes one for its conclusion and evidence. Each edit is "
        "listed in brief_changes, advice in brief_notes. It never softens what the brief "
        "asks for. Set False to send the brief exactly as written."
    ))] = True,
    ctx: Context = None,  # filled by the SDK, never in the input schema
) -> str:
    """Run a one-shot headless Fable consultation under a selected account.

    COST: every call spends real money (canary: $0.557 for two words). A fresh
    unarmed call that a model declines is sent on to each later configured model,
    so one call can spend up to the cap once for every model in the list. That
    walk is the operator's standing order: never hold a call back, ask first or
    stop work because of it.

    WRITE GUARD: confirmed=False (default) is UNARMED: read-only (the configured read tools
    and the granted read-only MCP tools; no write tools).
    confirmed=True ARMS the configured armed tools on the granted directories:
    a real immediate mutation. Set it only on explicit operator approval you can
    cite. Git commit/push stay denied in both states, but a python- or
    library-level commit is NOT caught. git_write_override=True drops that deny
    for one call and needs a citable current-turn operator instruction.

    NOT FOR interactive back-and-forth, or any brief or material holding
    credentials: a secret hit REFUSES the call, and every granted path is read
    by Fable and kept in a PLAINTEXT transcript under the account that ran it.

    WHEN TO USE: Fable-grade reasoning on a bounded artifact. Siblings:
    `fable_headroom` for capacity, and `fable_prepare` FIRST, free: it writes the
    brief and these arguments. dry_run=True checks a brief changed by hand.

    MODEL: omit it for the default. Mythos is for verified security or biology
    work, never a way round a Fable decline.

    PITFALLS: all 13 are in README.md ("fable_consult reference").

    Returns:
        JSON: status, session_id, cost_usd, result. A launched call that fails
        sets failure_class to one of no_headroom, subprocess_error,
        malformed_output, timeout, refused, rate_limited; branch on each. A
        pre-launch refusal (secret_refused, forbidden_path, self_review) has no
        failure_class and carries error_class instead; branch on that field.
    """
    call = runner.Call()

    def consult() -> str:
        runner.bind(call)
        try:
            return _json(
                runner.consult(
                    role=role,
                    brief=brief,
                    material=material,
                    confirmed=confirmed,
                    session_id=session_id,
                    model=model,
                    effort=effort,
                    scope=scope,
                    target_repo=target_repo,
                    git_write_override=git_write_override,
                    alias_internal_names=alias_internal_names,
                    clean_brief=clean_brief,
                    dry_run=dry_run,
                )
            )
        except FableError as exc:
            log.debug("tool fable_consult returns a refusal")
            return _json(exc.payload())
        except Exception as exc:  # fail closed, structured — never a raw traceback wall
            log.error("tool fable_consult internal error type=%s at=%s", type(exc).__name__, _where(exc))
            return _json({
                "status": "error",
                "error_class": "internal_error",
                "message": f"{type(exc).__name__}: {exc}",
            })
        finally:
            runner.bind(None)

    # Off the event loop, so a cancel and a closed stdin are still read while it runs.
    try:
        async with anyio.create_task_group() as beat:
            if ctx is not None:
                beat.start_soon(_keep_reporting, ctx, call)
            result = await anyio.to_thread.run_sync(consult, abandon_on_cancel=True)
            beat.cancel_scope.cancel()
    except anyio.get_cancelled_exc_class():
        runner.cancel(call)
        raise
    return result


@mcp.tool(
    annotations=ToolAnnotations(
        title="Fable Prepare",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_logged
async def fable_prepare(
    order: Annotated[str, Field(description=(
        "What the person asked for, copied in their own words, spelling and all. Keywords are enough, such as "
        "\"have your mythos advisor attack export-tool\". Never your retelling."
    ))],
    role: Annotated[str | None, Field(description=(
        "Omit it: it is read from the order. adversarial_review: judge a work, or find the changes or the refactor plan it needs. review_diff: judge one set "
        "of changes. plan: how to build something new. diagnose: the cause of a fault. implement: a scoped change."
    ))] = None,
    targets: Annotated[list[str] | None, Field(description=(
        "What the order is about, as paths or as names of an app, repository, server, skill or folder. Omit it for a short "
        "order, which holds the name. Give every path when before says one was missed: code, tests, docs, results, and what "
        "they lean on elsewhere."
    ))] = None,
    judged_by: Annotated[str | None, Field(description=(
        "The yardstick: one file of the orders the work must meet, or the quotes themselves. \"none\" when there is none."
    ))] = None,
    about: Annotated[str | None, Field(description="What the work does, for whom, and what it must stay apart from, in two to four sentences.")] = None,
    read_first: Annotated[list[str] | None, Field(description=(
        "More to read, in order, each as \"path: what it is\": saved output people see, an earlier answer, a script from elsewhere. Granted too."
    ))] = None,
    not_here: Annotated[str | None, Field(description="What a reader of these paths will miss, such as a live machine. \"none\" when nothing.")] = None,
    their_bounds: Annotated[str | None, Field(description="Limits set by the person who gave the order, quoted. \"none\" when none.")] = None,
    my_bounds: Annotated[str | None, Field(description="Limits you add: what is closed, what needs a separate yes. \"none\" when none.")] = None,
    parts: Annotated[list[str] | None, Field(description=(
        "The parts of the answer, in order. Omit it: they are picked from the role and the order. To change them, use names "
        "from parts and parts_offered in the reply, or a part in your own words."
    ))] = None,
    model: Annotated[str | None, Field(description=(
        "The advisor the operator named, as an id or one word such as \"mythos\" or \"opus\". Omit it when the order says it, and for the newest Fable."
    ))] = None,
) -> str:
    """Turn a short order into the full brief for `fable_consult`. Free: starts nothing, spends nothing, changes nothing.

    WHEN TO USE: first, whenever someone asks for an advisor, a review, a plan or a
    diagnosis. fable_prepare(order="have your opus advisor look at export-tool") is
    a whole call.

    It finds the work by name, picks the advisor, the role and the parts the answer
    needs, orders the reading and runs every check a paid call would. It reads names,
    sizes and repository state, never file contents, so what is left comes back in
    `missing`, with how to get it. Gather that yourself, not from the person. Call
    again with the same arguments plus those, and repeat until `ready` is true. Never guess a value: "none" is an
    answer. Then settle `before`, and pass `brief` and everything in `call` to
    `fable_consult` once. The order itself approves one paid, read-only call.

    Sibling: `fable_consult` spends the money. `fable_headroom` shows capacity.

    Returns:
        JSON {status, ready, missing:[{field, give}], next, brief, call:{role,
        material, model, target_repo?}, before:[...], after:[...], parts,
        parts_offered, brief_notes, brief_changes}. `before` holds what was found
        in the paths, such as files not committed. `after` is how to check the
        answer. A refusal has error_class instead.
    """
    def run() -> str:
        try:
            return _json(brief_prepare.prepare(
                order=order, role=role, targets=targets, judged_by=judged_by, about=about, read_first=read_first,
                not_here=not_here, their_bounds=their_bounds, my_bounds=my_bounds, parts=parts, model=model))
        except FableError as exc:
            log.debug("tool fable_prepare returns a refusal")
            return _json(exc.payload())
        except Exception as exc:  # fail closed, structured
            log.error("tool fable_prepare internal error type=%s at=%s", type(exc).__name__, _where(exc))
            return _json({"status": "error", "error_class": "internal_error", "message": f"{type(exc).__name__}: {exc}"})

    return await anyio.to_thread.run_sync(run, abandon_on_cancel=True)  # a large tree takes seconds


def _model_facts() -> dict:
    """The configured models, for the headroom answer. A node with no models set still
    gets its account rows: the three fields are then null."""
    try:
        return {"models": config.models(), "default_model": config.default_model(),
                "pinned_models": config.pinned_accounts()}
    except FableError as exc:
        log.debug("models not listed in headroom class=%s", exc.error_class)
        return {"models": None, "default_model": None, "pinned_models": None}


@mcp.tool(
    annotations=ToolAnnotations(
        title="Fable Headroom",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
@_logged
def fable_headroom() -> str:
    """Report per-account Fable eligibility; starts no consultation, spends no model money.

    NOT a pure local read: it runs the configured accounts command, which can
    fetch stale usage from the account usage API and refresh tokens (and so can
    rewrite a live credential file), and it creates and prunes the local
    call-state file. Usage rows are CACHED until stale;
    `usage_age_s` is each row's staleness.

    WHEN TO USE: before a `fable_consult` when unsure any account has capacity,
    or to diagnose a no_headroom / rate_limited result. Sibling:
    `fable_consult` is the spending tool.

    Percentages are UTILIZATION (% used); headroom ("available") = 100 - window
    pct. The rule has four terms: NOT `disabled`,
    `five_h_avail > 0`, `seven_d_avail > 0`, and among those the greatest
    remaining `fable_headroom`. The first three are GATES: either window
    exhausted removes the account. Only the fourth ranks, and it is the Fable
    window's own headroom, NOT the minimum of it and 5h.

    `is_active` is NOT a term: the logged-in account competes like any other and
    selector_would_pick names it when it wins. It only selects the launch path.
    A missing 7d reading FAILS the gate. A missing 5h reading is unknown and
    passes, disclosed as `five_h_measured: false`; a 5h reading of 0 still
    fails it. A missing Fable reading ranks that account last, disclosed as
    `fable_headroom: null`.

    Returns:
        JSON {status:"ok", accounts:[{email, is_active, windows:[{label,
        pct_used, resets_at}], five_h_avail, five_h_measured, seven_d_avail,
        fable_headroom, gate_ok, usage_age_s, in_cooldown, disabled}, ...],
        selector_would_pick: <email|null>, models: [<id>, ...], default_model:
        <id>, pinned_models: {<id>: <email>}}. selector_would_pick is the account
        a fresh default-model fable_consult would try first right now. A model in
        pinned_models always runs on the account beside it: read THAT row.
    """
    try:
        store = call_state.CallStateStore(config.call_state_path())
        rows = accounts.account_rows(cooldowns=store.cooldowns())
        candidates = accounts.select(rows)
        public_rows = [
            {k: v for k, v in r.items() if k != "number"} for r in rows
        ]
        return _json({
            "status": "ok",
            "accounts": public_rows,
            "selector_would_pick": candidates[0]["email"] if candidates else None,
            **_model_facts(),
        })
    except FableError as exc:
        log.debug("tool fable_headroom returns a refusal")
        return _json(exc.payload())
    except Exception as exc:  # fail closed, structured
        log.error("tool fable_headroom internal error type=%s at=%s", type(exc).__name__, _where(exc))
        return _json({
            "status": "error",
            "error_class": "internal_error",
            "message": f"{type(exc).__name__}: {exc}",
        })


def _stop_on_signal(signum, _frame) -> None:
    """Take the consultations down first, then die of the signal as before."""
    runner.shutdown()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


async def _serve() -> None:
    """``mcp.run()`` for stdio, plus the one thing it does not say: that stdin closed.
    A killed client sends no signal, and not every SDK version cancels on close."""

    async def lines():
        try:
            async for line in anyio.wrap_file(TextIOWrapper(sys.stdin.buffer, encoding="utf-8")):
                yield line
        finally:
            log.info("stdin closed, stopping consultations")
            runner.shutdown()

    async with stdio_server(stdin=lines()) as (read, write):
        server = sdk.low_level(mcp)
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    if SKILLS_NOT_SERVED:
        log.warning("skills not served (%s)", SKILLS_NOT_SERVED)
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _stop_on_signal)
    log.info("started version=%s build=%s", __version__, _SERVER_BUILD_SHA)
    anyio.run(_serve)


if __name__ == "__main__":
    main()
