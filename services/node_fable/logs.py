"""The one logging setup of this app's processes. Lines go to stderr, never stdout.

A line carries names, codes, counts and times: never a brief, a reply, a secret or an account
address. An account shows as the first eight hex digits of the SHA-256 of its address.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

from node_fable import log_switch, settings

log = logging.getLogger(__name__)


def account_tag(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()[:8]


def default_switch_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / "node-fable-mcp" / "log-switch"


def start() -> log_switch.Switch:
    """A config file that cannot be read never stops the program."""
    problem = None
    try:
        level = settings.get("log_level")
        path = settings.get_path("log_switch", default_switch_path())
    except settings.SettingsError as exc:
        problem = exc
        level = os.environ.get(settings.env_name("log_level"))
        path = os.environ.get(settings.env_name("log_switch")) or default_switch_path()
    environ = {settings.env_name("log_level"): level} if level else {}
    switch = log_switch.Switch("NODE_FABLE", path=path, environ=environ, package="node_fable").start()
    if problem is not None:
        log.warning("log settings unreadable type=%s, using the environment", type(problem).__name__)
    return switch
