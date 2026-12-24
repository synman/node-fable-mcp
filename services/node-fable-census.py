#!/usr/bin/env python3
"""node-fable-census — CLI entry point for the MCP tool census producer.

mcp_grant.py CONSUMES a census at the ``mcp_census_path`` setting (default
``~/.node-fable-mcp/mcp-tool-census.json``). This script is the producer's real,
re-runnable command -- the receipt names this command, not a memory.

Run:  python3 services/node-fable-census.py

Measures every server registered in the files named by the ``mcp_registry_paths``
setting via a safe, execution-free source read of each server's
own Python source (never a live spawn of a registered server -- see
``node_fable/census.py``'s module docstring for why), writes the result to
the exact path ``mcp_grant.build_grant()`` reads, and prints a JSON receipt
naming the real measured per-server numbers.
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

SERVICES_DIR = Path(__file__).resolve().parent
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from node_fable import census, logs  # noqa: E402

log = logging.getLogger("node_fable.census_program")  # not __name__, which is __main__ when run

if __name__ == "__main__":
    logs.start()
    began = time.monotonic()
    log.info("census program start")
    log.debug("census program script=%s", Path(__file__).name)
    code = census.main()
    log.info("census program end rc=%s ms=%d", code, (time.monotonic() - began) * 1000)
    raise SystemExit(code)
