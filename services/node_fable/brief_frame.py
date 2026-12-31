"""Names what a brief lacks, from facts the server can check, and never from its style.

Each note is about something the consultation will not have: a conversation it cannot see,
a granted path nobody told it to read, or nothing to read at all. A note never refuses or
changes a call. ``dry_run=True`` shows them before money is spent.
"""

from __future__ import annotations

import logging
import os
import re

log = logging.getLogger(__name__)

FILL_MARK = "<<FILL "  # what a prepared draft holds where only the caller knows the answer
UNFILLED = f"The brief still holds {FILL_MARK.strip()} marks. Fill each one, or write none where there is nothing. A paid call refuses it."
# What to do with an answer, given with each one, because a long run is easy to take on trust.
AFTER = [
    "Save the whole answer in a file. Read model_used and fallback_chain: say so if another model than the one asked for wrote it.",
    "Open a good sample of its cited lines yourself, 20 or more for a long answer, and check again every number it calls wrong.",
    "Check that every part you asked for is there, every requirement has a row, and no item needs a later one.",
    "Compare it with your own list of faults: what it missed, what you missed, and where you think it is wrong, with proof.",
    "Report the verdict, the plan, where you disagree, the cost and the choices left to the person who gave the order. Build nothing they have not agreed to.",
]

_UNSEEN_RE = re.compile(
    r"\b(?:as (?:we|I|you) (?:discussed|said|agreed|mentioned)|(?:as|the one) (?:discussed|mentioned) (?:earlier|before|above)"
    r"|(?:our|this|the) (?:conversation|chat|session) (?:above|so far|earlier)|earlier in (?:our|this|the) (?:conversation|chat|session))\b",
    re.IGNORECASE)
_READS = ("adversarial_review", "review_diff", "diagnose", "implement")


def notes(brief: str, role: str, material: list[str] | None, target_repo: str | None) -> list[str]:
    found = [UNFILLED] if FILL_MARK in brief else []
    seen = _UNSEEN_RE.search(brief)
    if seen:
        found.append(f"The brief points at \"{seen.group(0)}\". The consultation sees only the brief and the "
                     "granted paths: write out what it needs.")
    unnamed = [p for p in material or [] if (os.path.basename(p.rstrip("/")) or p) not in brief]
    if unnamed:
        found.append("The brief never names " + ", ".join(unnamed) + ". Say what each path is, in what order to "
                     "read them, and which are too large to read whole.")
    if role in _READS and not material and not target_repo and "/" not in brief:
        found.append(f"Nothing to read was granted or named for {role}. Put the paths in `material`, or the text in the brief.")
    log.debug("brief frame read notes=%d", len(found))
    return found
