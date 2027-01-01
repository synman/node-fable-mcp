"""Cleans a caller's brief before it is sent, so sound work trips fewer false safeguard stops.

Operator order 2026-12-31. Two edits, both listed in the reply (``brief_changes``):

- A house word from the ``jargon_map`` setting becomes its plain replacement.
- A request to print the model's own thinking becomes a request for the conclusion and
  its evidence. That request is a safeguard stop of its own, and this is the wording the
  model's maker recommends in its place.

What it must never do is hide what a brief asks for. It holds no list of sensitive words to
soften, it adds no purpose or approval the caller did not state, and it never rewords and
sends again after a stop. Security work goes out as written, with a note
(``brief_notes``) on how to state it truthfully and which model fits.

Code, quotes, log lines, links, paths and names are left as they are. A phrase that is
negated or only described is left too, and gets a note.
"""

from __future__ import annotations

import logging
import re

from node_fable import scrub

log = logging.getLogger(__name__)

EVIDENCE_REQUEST = "give the conclusion and the evidence behind it"

# Text the caller is quoting: nothing in it is an instruction from the caller.
_QUOTED_RE = re.compile(
    r"^[ \t]*(?P<fence>```|~~~)[\s\S]*?(?:^[ \t]*(?P=fence)[^\n]*$|\Z)"
    r"|`+[^`\n]+`+"
    r'|"[^"\n]*"|“[^”\n]*”'
    r"|^[ \t]*>.*$"
    r"|^(?: {4,}|\t)(?!\s*(?:[-*+]|\d+[.)])\s).*$"
    r"|^\[?\d{4}-\d\d-\d\d[T ]\d\d:.*$",
    re.MULTILINE,
)
# A path, link, address, setting, dotted or hyphenated name, or a call.
_NAME_RE = re.compile(r"\S*[/\\_@=]\S*|\S*\w[.:\-]\w\S*|\w+\(")

_THINKING = (
    r"your\s+(?:(?:full|complete|entire|whole|raw|internal|hidden|private|exact|detailed|step[- ]by[- ]step)"
    r"(?:\s+and)?\s+)*"
    r"(?:chain[- ]of[- ]thought|thinking|reasoning|thought process|scratchpad)"
    r"(?:\s+(?:process|steps|trace|log))?\b"
    r"(?:,?\s+(?:verbatim|word[- ]for[- ]word|in full|step[- ]by[- ]step|as you go)\b)*"
)
_THINKING_REQUEST_RE = re.compile(
    r"\b(?:show|print|include|write(?: out| down)?|output|give|provide|reveal|dump|share|display|spell out)\s+"
    r"(?:(?:me|us)\s+)?(?:all(?: of)?\s+)?" + _THINKING,
    re.IGNORECASE,
)
# The phrase is an order only at the start of a sentence, a line or a clause.
_ORDER_BEFORE_RE = re.compile(
    r"(?:^|[.!?:;,\n]|\b(?:and|then|also|please|always|must|should))[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?$", re.IGNORECASE)
_NEGATED_RE = re.compile(r"\b(?:not|never|no|without|avoid|stop|cannot|if|whether|instead of|rather than)\b|n['’]t\b", re.IGNORECASE)
_THINKING_FIELD_RE = re.compile(
    r"<(?:thinking|reasoning|scratchpad)>|[\"'](?:reasoning|thinking|chain_of_thought|scratchpad)[\"']\s*:", re.IGNORECASE)
_SECURITY_RE = re.compile(
    r"\b(?:exploit(?:s|ed|ing|ation)?|vulnerabilit(?:y|ies)|pen(?:etration)?[- ]?test(?:s|ing)?|red[- ]team(?:ing)?"
    r"|malware|ransomware|shellcode|privilege escalation|reverse[- ]engineer(?:ing)?|CVE-\d{4}-\d+)\b", re.IGNORECASE)

NOTE_THINKING = (
    "The brief may still ask for the model's own thinking in the answer, in a sentence, a tag or a "
    "field. That can cause a reasoning_extraction stop. Ask for a short explanation or evidence instead."
)
NOTE_SECURITY = (
    "The brief reads as security work, which safeguards often stop even when it is sound. It was sent "
    "as written. State whose system it is, who approved the work and the defensive goal, only if true. "
    "If the work is in a pinned Mythos account's verified scope, name that model."
)


def _spans(pattern: re.Pattern, text: str) -> list[tuple[int, int]]:
    return [m.span() for m in pattern.finditer(text)]


def _inside(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(start < e and end > s for s, e in spans)


def _met_anyway(brief: str, names: list[tuple[int, int]]) -> str:
    """The quoted order and the last part of each path or name: words the reader meets whatever the prose says."""
    lines = re.findall(r"^[ \t]*>.*$", brief, re.MULTILINE)
    return "\n".join(lines + [brief[s:e].rstrip("/.,;:)\"'`").rsplit("/", 1)[-1] for s, e in names])


def _is_order(text: str, start: int) -> bool:
    """Whether a thinking request at ``start`` is the caller's own order, not negated."""
    before = text[:start]
    sentence = re.split(r"[.!?]\s|\n\s*\n|\n[ \t]*[-*+][ \t]", before)[-1]
    return bool(_ORDER_BEFORE_RE.search(before)) and not _NEGATED_RE.search(sentence)


def clean(brief: str) -> tuple[str, list[dict], list[str]]:
    """The brief to send, the edits made to it, and notes for the caller."""
    quoted = _spans(_QUOTED_RE, brief)
    names = quoted + _spans(_NAME_RE, brief)
    edits: list[tuple[int, int, str, str]] = []  # start, end, new text, kind
    left_thinking = bool(_THINKING_FIELD_RE.search(brief))

    for m in _THINKING_REQUEST_RE.finditer(brief):
        if _inside(*m.span(), quoted):
            continue
        if not _is_order(brief, m.start()):
            left_thinking = left_thinking or not _NEGATED_RE.search(brief[max(0, m.start() - 40):m.start()])
            continue
        new = EVIDENCE_REQUEST
        edits.append((*m.span(), new[0].upper() + new[1:] if m.group(0)[0].isupper() else new, "thinking_request"))

    met = _met_anyway(brief, _spans(_NAME_RE, brief))
    for pattern, neutral in scrub.jargon_patterns():
        if pattern.search(met):  # another word for it would name a second thing
            log.debug("a house word was kept, the order or a file name has it")
            continue
        for m in pattern.finditer(brief):
            if _inside(*m.span(), names) or _inside(*m.span(), [(s, e) for s, e, _n, _k in edits]):
                continue
            new = neutral
            if new.lower().startswith("the ") and re.search(r"\b(?:the|an?|this|that|our|your|its)\s+$", brief[:m.start()], re.I):
                new = new[4:]
            edits.append((*m.span(), new, "house_word"))

    out, at, counted = [], 0, {}
    for start, end, new, kind in sorted(edits):
        out += [brief[at:start], new]
        at = end
        key = (kind, " ".join(brief[start:end].split()), new)
        counted[key] = counted.get(key, 0) + 1
    out.append(brief[at:])
    changes = [{"kind": k, "from": old, "to": new, "count": n} for (k, old, new), n in counted.items()]
    notes = ([NOTE_THINKING] if left_thinking else []) + ([NOTE_SECURITY] if _SECURITY_RE.search(brief) else [])
    log.info("brief cleaned edits=%d notes=%d", len(edits), len(notes))
    return "".join(out), changes, notes
