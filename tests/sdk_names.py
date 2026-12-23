"""MCP SDK names that differ by major. A helper raises when neither name exists."""

from __future__ import annotations

import re


def _either(obj, new: str, old: str) -> str:
    for name in (new, old):
        if hasattr(obj, name):
            return name
    raise AttributeError(f"{type(obj).__name__} has neither {new!r} nor {old!r}")


def _hint_name(annotations, wire: str) -> str:
    """``wire`` is the name the protocol uses, such as ``readOnlyHint``."""
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", wire).lower()
    return _either(annotations, snake, wire)


def schema(tool) -> dict:
    return getattr(tool, _either(tool, "input_schema", "inputSchema"))


def hint(annotations, wire: str):
    return getattr(annotations, _hint_name(annotations, wire))


def set_hint(annotations, wire: str, value) -> None:
    setattr(annotations, _hint_name(annotations, wire), value)


def low_level(server):
    return getattr(server, _either(server, "_lowlevel_server", "_mcp_server"))
