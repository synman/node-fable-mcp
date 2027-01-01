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
    "Save the whole answer in a file outside the work. Say which model wrote it: read model_used, and fallback_chain when it is there.",
    "Before you report or change anything, write a check file beside it: each cited line you opened, as path:line and holds or does not, "
    "20 or more, or all when there are fewer. Each number the answer calls wrong, with the value you found. Each part you asked for that is "
    "missing. Each point you turn down, by its number, with your proof.",
    "Add to it what your own list of faults had that the answer missed, and what it had that you missed. If you wrote no list, say so.",
    "Report the verdict in the advisor's own words, the plan, every choice it leaves to the person who gave the order, each point you turned "
    "down, the cost, and the path of both files. Say so if the work changed while the run was out.",
    "Build nothing they have not agreed to.",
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
