"""The MCP SDK names that differ between mcp 1.x and 2.x. Only the server imports this."""

from __future__ import annotations

import logging
import os

import mcp

log = logging.getLogger("node_fable.sdk")

try:
    from mcp.server.fastmcp import Context, FastMCP

    MCP_MAJOR = 1
except ImportError:
    log.debug("no 1.x server module, using the 2.x names")
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as FastMCP

    MCP_MAJOR = 2


def skills_extension(folder) -> tuple[list, str]:
    """``([extension], "")`` when this SDK can serve ``folder``, else ``([], why)``."""
    try:
        from mcp.extensions.skills.server import Skills

        return [Skills(folder)], ""
    except ImportError as exc:  # mcp 1.x, or 2.x without PyYAML
        return [], f"{type(exc).__name__}: {exc}"


def withhold_sdk_text() -> None:
    """The SDK's own loggers repeat what a client sent, at WARNING and above. Keep that text out of
    every line: what is left says which SDK logger spoke, at which level, and the error class."""
    folder = os.path.dirname(mcp.__file__) + os.sep

    def withhold(record: logging.LogRecord) -> bool:
        if record.pathname.startswith(folder):
            error = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else "-"
            record.msg, record.args = "sdk line, text withheld error=%s", (error,)
            record.exc_info = record.exc_text = record.stack_info = None
        return True

    for handler in logging.getLogger().handlers:
        handler.addFilter(withhold)


def build_server(name: str, instructions: str, version: str, extensions: list) -> FastMCP:
    if MCP_MAJOR == 1:
        server = FastMCP(name, instructions=instructions)
        server._mcp_server.version = version
        return server
    # 2.x logs a refused call at INFO, text and all
    logging.getLogger("mcp.server.mcpserver.server").setLevel(logging.WARNING)
    return FastMCP(name, instructions=instructions, version=version, extensions=extensions)


def low_level(server: FastMCP):
    return server._mcp_server if MCP_MAJOR == 1 else server._lowlevel_server
