"""Keep one tool answer small enough to send.

A stdio client can close a server that writes too much in one message, and every tool of that server
is then gone. An answer over LIMIT_BYTES loses the ends of its largest lists and texts, and its
``answer_cut`` field names each one with its full count. The rest of the answer is sent as it was.
"""

from __future__ import annotations

import json
import logging

log = logging.getLogger(__name__)

LIMIT_BYTES = 1_000_000  # of one answer as sent
ERROR_CHARS = 4_000
_MANY_KEYS = 64
_SHORT = 200  # a value this small is never cut
_ROUNDS = 200
NOTE = (
    "This answer was too large to send whole. `fields` names each part that was cut, with its full "
    "count and how much is shown. Any other count in this answer was taken before the cut. Narrow a "
    "read to see the rest. Never repeat a write to see it."
)


def sent_bytes(text: str) -> int:
    """The bytes of ``text`` in the message: it goes out twice, as text and as structured content, with its quotes escaped."""
    return 2 * len(json.dumps(text, ensure_ascii=False).encode("utf-8", "surrogatepass")) + 512


def fit_error(text: str) -> str:
    return text if len(text) <= ERROR_CHARS else f"{text[:ERROR_CHARS]} [cut, {len(text)} characters in all]"


def fit(text: str, note: str = NOTE, limit: int = LIMIT_BYTES) -> str:
    """``text`` itself when it fits, else the same JSON object cut to fit, with ``answer_cut``."""
    size = sent_bytes(text)
    if size <= limit:
        return text
    try:
        body = json.loads(text)
    except ValueError as kept_error:
        log.debug("fit kept %s", type(kept_error).__name__)
        body = text
    if not isinstance(body, dict):
        body = {"result": body}
    cut: dict = {}
    disclosure = {"note": note, "full_bytes": size, "limit_bytes": limit, "fields": cut}
    now = size
    for _ in range(_ROUNDS):
        if not _shorten(body, min(limit / now, 0.95), cut):
            break
        answer = json.dumps({**body, "answer_cut": disclosure})
        now = sent_bytes(answer)
        if now <= limit:
            log.warning("answer cut bytes=%d sent=%d fields=%d", size, now, len(cut))
            return answer
    # Nothing left to shorten: keep the short values, which say how the call ended.
    short = {k: v for k, v in body.items() if len(k) <= 100 and _size(v) <= _SHORT}
    disclosure["fields"] = {"*": {"total": len(body), "shown": min(len(short), _MANY_KEYS), "of": "keys"}}
    log.warning("answer cut to its short values bytes=%d", size)
    return json.dumps({**dict(list(short.items())[:_MANY_KEYS]), "answer_cut": disclosure})


def _size(node) -> int:
    return len(json.dumps(node))


def _shorten(body: dict, share: float, cut: dict) -> bool:
    """Cut the one part that holds most of ``body`` to about ``share`` of its size. False when none can be cut."""
    parent, key, node, path = None, None, body, ""
    while isinstance(node, (dict, list)) and node:
        items = list(node.items() if isinstance(node, dict) else enumerate(node))
        sizes = [_size(value) for _, value in items]
        heaviest = max(range(len(items)), key=sizes.__getitem__)
        few_fields = node is body and len(items) <= _MANY_KEYS
        if not few_fields and sizes[heaviest] * 2 <= _size(node):
            break  # many parts of a like size: cut their number
        parent, (key, node) = node, items[heaviest]
        path = f"{path}[{key}]" if isinstance(parent, list) else f"{path}.{key[:100]}".lstrip(".")
    if not isinstance(node, (dict, list, str)) or _size(node) <= _SHORT:
        return False
    if isinstance(node, str):
        keep, unit = int(len(node) * share), "characters"
        shorter = node[:keep]
    else:
        room, keep, unit = _size(node) * share, 0, "keys" if isinstance(node, dict) else "rows"
        for item in node.items() if isinstance(node, dict) else node:
            room -= _size(item) + 2
            if room < 0:
                break
            keep += 1
        if isinstance(node, list):
            keep = max(keep, 1)  # one row too large for the room is shortened itself next
        shorter = dict(list(node.items())[:keep]) if isinstance(node, dict) else node[:keep]
    if len(shorter) == len(node):
        return False
    first = cut.get(path, {}).get("total", len(node))
    for gone in [p for p in cut if p.startswith((f"{path}[", f"{path}."))]:
        if not _still_there(shorter, gone[len(path):]):
            del cut[gone]
    cut[path] = {"total": first, "shown": len(shorter), "of": unit}
    if parent is None:
        body.clear()
        body.update(shorter)
    else:
        parent[key] = shorter
    return True


def _still_there(node, rest: str) -> bool:
    """Whether the first step of ``rest``, such as ``[3].body``, is still inside a shortened ``node``."""
    if isinstance(node, list):
        return int(rest[1:rest.index("]")]) < len(node)
    return any(rest == f".{k[:100]}" or rest.startswith((f".{k[:100]}.", f".{k[:100]}[")) for k in node)
