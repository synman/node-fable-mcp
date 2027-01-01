"""The record of prompts a model declined, kept for later review and prompt tuning.

Operator order 2026-12-31: every prompt that trips a model's safeguards is recorded, so
future prompts can be tuned to steer the work better. The ordinary log never carries a
brief or a reply, so this is its own file: ``state_dir/safeguard-stops.jsonl``, one JSON
object a line, owner-only. A row holds the time, role, model, effort, session id, whether
the call was armed, the account's log tag (never its address), the system prompt, the
brief as it was sent, the edits that made it, and the model's own words of refusal.

A brief reaches a model only after the secret scan passed it, so a row holds no text the
scan would have refused. Rows older than ``KEEP_DAYS`` are dropped on the next write, so
the file stays bounded. Recording never raises: a record that cannot be written is one
line in the log, and the call's own result still goes back to the caller.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import time
from pathlib import Path

from node_fable import config, logs

log = logging.getLogger(__name__)

KEEP_DAYS = 90
FILE_NAME = "safeguard-stops.jsonl"


def path() -> Path:
    return config.state_dir() / FILE_NAME


def _kept(lines: list[str], cut: float) -> list[str]:
    kept = []
    for line in lines:
        try:
            ts = json.loads(line).get("ts")
        except (ValueError, AttributeError) as exc:
            log.debug("safeguard record line unread type=%s", type(exc).__name__)
            continue
        if isinstance(ts, (int, float)) and ts >= cut:
            kept.append(line)
    return kept


def append(target: Path, row: dict) -> int:
    """Add a row that holds ``ts`` to an owner-only file, drop the old rows, and return how many are left."""
    # A lock file beside the record, so the record itself can be replaced in one step.
    with open(target.with_name(target.name + ".lock"), "w", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            old = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
            lines = _kept(old, row["ts"] - KEEP_DAYS * 86400) + [json.dumps(row, ensure_ascii=False)]
            tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write("\n".join(lines) + "\n")
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, target)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return len(lines)


def record(
    *, role: str, model: str, effort: str | None, session_id: str | None, armed: bool,
    account: str | None, system_prompt: str, brief: str, reply: str | None,
    category: str | None = None, brief_changes: list[dict] | None = None,
) -> bool:
    """Add one declined prompt. True when it was written."""
    now = time.time()
    row = {
        "ts": now,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
        "role": role,
        "model": model,
        "effort": effort,
        "session_id": session_id,
        "armed": bool(armed),
        "account": logs.account_tag(account) if account else None,
        "system_prompt": system_prompt,
        "brief": brief,
        "reply": reply,
        "category": category,
        "brief_changes": brief_changes or [],
    }
    try:
        rows = append(path(), row)
    except OSError as exc:
        log.error("safeguard stop not recorded type=%s role=%s model=%s", type(exc).__name__, role, model)
        return False
    log.warning("safeguard stop recorded category=%s role=%s model=%s session=%s armed=%s rows=%d",
                category, role, model, session_id, bool(armed), rows)
    return True
