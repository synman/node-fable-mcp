"""Which files are a server's source, and a digest of them.

The census measures these files; the grant checks that they are still the files
that were measured.
"""

from __future__ import annotations

import logging

import hashlib
import os
from pathlib import Path

log = logging.getLogger(__name__)

# Directories never worth descending into: build/cache noise (never source),
# and test suites -- a test fixture's own throwaway @mcp.tool()-shaped stub
# must never be counted as a real registered tool.
_NOISE_DIR_NAMES = {
    "__pycache__", ".git", ".venv", "venv", "node_modules", ".pytest_cache",
    "tests", "test", "evals", ".mypy_cache", ".ruff_cache", "dist", "build",
    ".idea", ".vscode",
}


def iter_python_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _NOISE_DIR_NAMES and not d.startswith(".")
        )
        for fn in sorted(filenames):
            if fn.endswith(".py"):
                yield Path(dirpath) / fn


def source_digest(root: Path) -> str:
    """SHA-256 over every source file's relative path and content. A file that
    cannot be read changes the digest rather than dropping out of it."""
    digest = hashlib.sha256()
    for path in iter_python_files(root):
        try:
            content = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            log.warning("source file unreadable name=%s type=%s", path.name, type(exc).__name__)
            content = "unreadable"
        digest.update(f"{path.relative_to(root).as_posix()}\0{content}\0".encode())
    return digest.hexdigest()
