"""One line for each launched consultation, so a later reader can see whether they get better.

``state_dir/runs.jsonl``, owner-only, kept as long as ``safeguard_log`` keeps its rows. A row holds
counts and codes only: never the brief, the answer, a path or an account address. ``prepared`` is
true when the brief is one ``fable_prepare`` gave back as ready in this same server process, sent
unchanged. Recording never raises: the caller still gets the call's own result.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time

from node_fable import config, logs, safeguard_log

log = logging.getLogger(__name__)

FILE_NAME = "runs.jsonl"
_CITED = re.compile(r"[\w./-]+\.\w{1,5}:\d+")
_prepared: set[str] = set()


def _mark(brief: str) -> str:
    return hashlib.sha256(brief.encode("utf-8", "surrogatepass")).hexdigest()


def note_prepared(brief: str) -> None:
    _prepared.add(_mark(brief))


def record(payload: dict, *, role: str, model: str, effort: str | None, armed: bool, resume: bool, session_id: str,
           account: str, brief: str, ms: int, waited_s: float) -> bool:
    """Add one launch. True when it was written."""
    try:
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        answer = data.get("result") if isinstance(data.get("result"), str) else ""
        now = time.time()
        safeguard_log.append(config.state_dir() / FILE_NAME, {
            "ts": now, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
            "role": role, "model": model, "effort": effort, "armed": bool(armed), "resume": resume, "session_id": session_id,
            "account": logs.account_tag(account), "status": payload.get("status"), "failure_class": payload.get("failure_class"),
            "cost_usd": data.get("total_cost_usd"), "turns": data.get("num_turns"), "ms": ms, "waited_s": waited_s,
            "prepared": _mark(brief) in _prepared, "brief_chars": len(brief), "answer_chars": len(answer),
            "cited_lines": len(_CITED.findall(answer)), "denials": len(data.get("permission_denials") or []),
        })
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.error("run not recorded type=%s role=%s", type(exc).__name__, role)
        return False
    return True
