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
_FRAME = 512  # of the message around the answer
_SHORT = 1_000  # sent bytes: no top field is cut below this, and the short values are under it
_ROUNDS = 40
NOTE = (
    "This answer was too large to send whole. `fields` names each part that was cut, with its full "
    "count and how much is shown. Any other count in this answer was taken before the cut. Narrow a "
    "read to see the rest. Never repeat a write to see it."
)


def sent_bytes(text: str) -> int:
    """The bytes of ``text`` in the message: it goes out twice, as text and as structured content, with its quotes escaped."""
    return 2 * len(json.dumps(text, ensure_ascii=False).encode("utf-8", "surrogatepass")) + _FRAME


def fit_error(text: str) -> str:
    return text if len(text) <= ERROR_CHARS else f"{text[:ERROR_CHARS]} [cut, {len(text)} characters in all]"


def fit(text: str, note: str = NOTE, limit: int = LIMIT_BYTES) -> str:
    """``text`` itself when it fits, else the same JSON object cut to fit, with ``answer_cut``.

    The tool has done its work by now, so nothing here may raise: an error would hide how the call ended.
    """
    size = sent_bytes(text)
    if size <= limit:
        return text
    disclosure = {"note": note, "full_bytes": size, "limit_bytes": limit, "fields": {}}
    body: dict = {"result": text}
    try:
        try:
            body = json.loads(text)
        except ValueError as kept_error:
            log.debug("fit kept %s", type(kept_error).__name__)
        if not isinstance(body, dict):
            body = {"result": body}
        room = limit - _FRAME - _cost(disclosure)
        for rounds in range(1, _ROUNDS + 1):
            shorter, disclosure["fields"] = _cut_top(body, room)
            answer = json.dumps({**shorter, "answer_cut": disclosure})
            now = sent_bytes(answer)
            if now <= limit:
                log.warning("answer cut bytes=%d sent=%d fields=%d rounds=%d", size, now, len(disclosure["fields"]), rounds)
                return answer
            room = min(room - (now - limit), room * 9 // 10)  # the names of what was cut take room too
    except Exception as failed:  # noqa: BLE001 - see the docstring
        log.warning("answer cut failed %s", type(failed).__name__)
    return _short_values(body, disclosure, limit)


def _short_values(body, disclosure: dict, limit: int) -> str:
    """The fields that say how the call ended, and none of the long ones."""
    log.warning("answer cut to its short values bytes=%d", disclosure["full_bytes"])
    short, room = {}, limit // 2
    for key, value in body.items() if isinstance(body, dict) else ():
        if isinstance(value, (str, int, float, bool, type(None))) and _cost(key) + _cost(value) <= min(_SHORT, room):
            short[key] = value
            room -= _cost(key) + _cost(value) + _JOIN
    disclosure["fields"] = {"*": {"total": len(body), "shown": len(short), "of": "keys"}}
    return json.dumps({**short, "answer_cut": disclosure})


_JOIN = 8  # sent bytes of the ": " and ", " around one value


def _cost(node) -> int:
    """What ``node`` adds to ``sent_bytes`` as a part of the answer."""
    text = json.dumps(node)
    return 2 * (len(text) + text.count('"') + text.count("\\"))


def _named(path: str, key) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    if key and len(key) <= 100 and not set(key) & set('.[]"*'):
        return f"{path}.{key}" if path else key
    return f"{path}[{json.dumps(key[:100])}]"


def _cut_top(body: dict, room: int) -> tuple[dict, dict]:
    """``body`` in ``room`` sent bytes, and the name of each part that was cut.

    Every field stays and the largest are cut to one common size. When there are too many fields for
    that, the largest are left out.
    """
    costs = {key: _cost(value) for key, value in body.items()}
    left = room - sum(_cost(key) + _JOIN for key in body)
    share = 0
    for waiting, cost in zip(range(len(costs), 0, -1), sorted(costs.values())):
        share = left // waiting
        if cost > share:
            break
        left -= cost
    cuts: dict = {}
    if share < _SHORT:
        kept, left = set(), room
        for key in sorted(body, key=lambda k: costs[k] + _cost(k)):
            left -= costs[key] + _cost(key) + _JOIN
            if left < 0:
                break
            kept.add(key)
        if len(kept) < len(body):
            cuts["*"] = {"total": len(body), "shown": len(kept), "of": "keys"}
        return {key: value for key, value in body.items() if key in kept}, cuts
    shorter = {}
    for key, value in body.items():
        shorter[key], inner = _cut(value, share, _named("", key)) if costs[key] > share else (value, [])
        for path, what in inner:
            same = sum(1 for known in cuts if known == path or known.startswith(f"{path}#"))
            cuts[f"{path}#{same + 1}" if same else path] = what
    return shorter, cuts


def _cut(node, room: int, path: str) -> tuple[object, list]:
    """``node``, which costs over ``room``, cut to about that, with ``(path, counts)`` of each part cut."""
    if isinstance(node, str):
        keep = len(node) * max(room, 0) // _cost(node)
        while keep and _cost(node[:keep]) > room:
            keep = keep * 9 // 10
        return node[:keep], [(path, {"total": len(node), "shown": keep, "of": "characters"})]
    if not isinstance(node, (dict, list)) or not node:
        return node, []
    keys = list(node) if isinstance(node, dict) else list(range(len(node)))
    extra = [_JOIN + (_cost(key) if isinstance(node, dict) else 0) for key in keys]
    costs = [_cost(node[key]) + more for key, more in zip(keys, extra)]
    total, heaviest = sum(costs), max(range(len(keys)), key=costs.__getitem__)
    parts, inner = {}, {}

    def shorten(at: int, share: int) -> None:
        parts[at], inner[at] = _cut(node[keys[at]], share - extra[at], _named(path, keys[at]))
        costs[at] = _cost(parts[at]) + extra[at]

    if costs[heaviest] * 2 > total:  # one part holds most of it: cut that one and keep the rest
        shorten(heaviest, max(room - (total - costs[heaviest]), room // 2))
    if costs[0] > room and 0 not in parts:
        shorten(0, room)
    keep, left = 0, room
    for cost in costs:
        left -= cost
        if left < 0:
            break
        keep += 1
    if isinstance(node, list):
        keep = max(keep, 1)
    kept = [(key, parts.get(at, node[key])) for at, key in enumerate(keys[:keep])]
    named = [entry for at, entries in inner.items() if at < keep for entry in entries]
    if keep < len(keys):
        named.insert(0, (path, {"total": len(keys), "shown": keep, "of": "keys" if isinstance(node, dict) else "rows"}))
    return dict(kept) if isinstance(node, dict) else [value for _, value in kept], named
