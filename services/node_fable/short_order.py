"""Reads a short order such as ``have your mythos advisor attack the export tool``: who is asked, for what, about which work.

Operator order 2026-12-31: a couple of keywords and a name must be enough. A name is looked up
among the source roots, the registered servers, the skills and the folders just inside each root.
Nothing is guessed: a name with no match, or with too many, comes back with the choices.
"""

from __future__ import annotations

import difflib
import logging
import os
import re
from pathlib import Path

from node_fable import census, config, mcp_grant
from node_fable.errors import FableError

log = logging.getLogger(__name__)

SHORT_WORDS = 14  # a longer order is a text to read closely, whatever its words
OWN_WORDS = 4  # and so is one with more words left than this, once the asking words are taken out
MOST_HITS = 6
_SKILL_FOLDERS = ("skills", "services/skills")  # and "skills" inside any hidden folder of a root
_ROLE_WORDS = (  # the first that matches decides; anything else is a review
    ("review_diff", re.compile(r"\b(?:diff|commit|patch)\b", re.I)),
    ("diagnose", re.compile(r"\b(?:diagnose|debug|why|root[- ]cause)\b", re.I)),
    ("adversarial_review", re.compile(r"\b(?:review|refactor|assess|audit|critique|attack|look|check|inspect|challenge)", re.I)),
    ("implement", re.compile(r"\b(?:implement|build)\b", re.I)),
    ("plan", re.compile(r"\b(?:plan|design|roadmap)\b", re.I)),
)
_NOT_A_NAME = re.compile(
    r"^(?:a|an|the|my|your|our|its|this|that|here|of|for|on|at|in|into|over|to|and|with|from|have|has|get|let|me|us|do|please|ask|use|run|go"
    r"|take|give|look|check|see|inspect|attack|tear|apart|challenge|poke|holes|full|thorough|deep|hard"
    r"|adversarial\w*|review\w*|refactor\w*|assess\w*|audit\w*|critique|diagnose|debug|why|root|cause|root-cause|plan|design|roadmap"
    r"|diff|commit|patch|implement|build|changes|fix|fixes|improve\w*|recommend\w*|advisors?|advice|opinion|second|results?|published"
    r"|skills?|tools?|apps?|mcp|server|repo|repository|folder|directory|dir|project|tracker|topic|code|scripts?|programs?)$", re.I)
_ANY_ADVISOR = re.compile(r"^(?:best|good|new\w*|own|strong\w*|trusted|other|another)$", re.I)
_THIS_PLACE = re.compile(r"\b(?:this|here|the current)(?:\s+(?:repo|repository|app|project|folder|directory|dir|tool|skill|code|mcp|server))?\s*[.!?]*$", re.I)


def words(order: str) -> list[str]:
    return [w for w in (raw.strip(" \t,.;:!?\"'()`") for raw in order.split()) if w]


def _own_words(order: str) -> list[str]:
    """What is left of an order when the asking words and the advisors are taken out."""
    families = {config.family_word(m) for m in config.models()}
    families.add(unknown_advisor(order))
    return [w for w in words(order) if not _NOT_A_NAME.match(w) and w.lower() not in families]


def unknown_advisor(order: str) -> str | None:
    """The word an order puts before "advisor" when no configured model family has it."""
    families = {config.family_word(m) for m in config.models()}
    for found in re.finditer(r"(?<![\w-])([a-z]+)\s+advisor\b", order, re.I):
        word = found.group(1).lower()
        if word not in families and not _NOT_A_NAME.match(word) and not _ANY_ADVISOR.match(word):
            return word
    return None


def left_over(order: str, names: list[str]) -> list[str]:
    """Words of a short order that are neither an asking word, an advisor nor part of a name that was read."""
    if not is_short(order):
        return []
    used = {part for name in names for part in (name.lower(), *name.lower().split("-"))}
    return [w for w in _own_words(order) if w.lower() not in used]


def is_short(order: str) -> bool:
    """Whether an order is an advisor, a wish and a name, and not a text that spells out what it wants."""
    return len(words(order)) <= SHORT_WORDS and len(_own_words(order)) <= OWN_WORDS


def advisor(order: str) -> str | None:
    """The one configured model family the order names as the advisor, or None. A longer order must say "<name> advisor"."""
    families = {config.family_word(m) for m in config.models()}
    if is_short(order):
        named = {w.lower() for w in words(order)} & families
    else:
        named = {f for f in families if re.search(rf"\b{re.escape(f)}\s+advisor\b", order, re.I)}
    return named.pop() if len(named) == 1 else None


def asking(order: str) -> str:
    """An order without its paths and hyphenated names, so build-pipeline is never read as "build"."""
    return " ".join(w for w in words(order) if "/" not in w and ("-" not in w or w.lower() == "root-cause"))


def role(order: str) -> str:
    return role_and_word(order)[0]


def role_and_word(order: str) -> tuple[str, str | None]:
    """The role an order asks for, and the word that said so. None when no word did, which means a review."""
    said = asking(order)
    for name, asks in _ROLE_WORDS:
        found = asks.search(said)
        if found:
            return name, next(w for w in re.findall(r"[\w-]+", said[found.start():]))
    return "adversarial_review", None


NO_ROOTS = (f"No list of source roots can be read on this machine (setting {config.ENV_WORKSPACE_PATHS_PATH}), so most names find "
            "nothing here. Pass paths. ")


def has_roots() -> bool:
    return bool(census.load_workspace_registry())


def _joined(order: str) -> list[str]:
    return list(dict.fromkeys(w for w in words(order) if "/" not in w and re.search(r"\w[-_]\w", w)))


def _spelled_names(order: str, known: list[tuple[str, str, bool]]) -> list[str]:
    names = {n.lower() for n, _p, _s in known}
    whole = {os.path.realpath(p) for p in ("/", os.path.expanduser("~"))}  # "speed / accuracy" names no work
    paths = [w for w in words(order) if w.startswith(("/", "~/")) and os.path.exists(os.path.expanduser(w))
             and os.path.realpath(os.path.expanduser(w)) not in whole]
    return list(dict.fromkeys(paths + [w for w in _joined(order) if w.lower() in names]))


def unread_names(order: str) -> list[str]:
    """Words of an order that look like a name, with two hyphens or more, for a caller told that no work was found."""
    return [w for w in _joined(order) if w.count("-") > 1]


def work(order: str, known: list[tuple[str, str, bool]]) -> list[tuple[str, list[str], list[str]]]:
    """(name, paths, other choices) for what a short order is about.

    The longest run of words that names something wins, so "export tool" finds export-tool, and a
    verb nobody listed does no harm. A name inside another one, as in "alpha bench", is the inner
    one. "this repo" is the folder the server was started in. In a longer order only a path, or a
    joined word such as export-tool that is a name in full, is read."""
    if not is_short(order):
        return [(name, *find(name, known)) for name in _spelled_names(order, known)]
    said, own = words(order), set(_own_words(order))
    found, used = [], set()
    for size in range(min(len(said), OWN_WORDS), 0, -1):
        for at in range(len(said) - size + 1):
            run = range(at, at + size)
            if used & set(run) or not own & {said[i] for i in run} or (size > 1 and any("/" in said[i] for i in run)):
                continue
            name = "-".join(said[i] for i in run)
            hits, others = find(name, known)
            if size > 1 and not any(n.lower() == name.lower() for n, _p, _s in known):
                continue  # only a real name joins words together
            if hits or (others and size == 1 and len(own) == 1):
                found.append((name, hits, others))
                used |= set(run)
    if not own and _THIS_PLACE.search(order) and _is_open(os.getcwd()):
        return [("this", [os.getcwd()], [])]
    if not found and own:
        name = "-".join(w for w in said if w in own)
        return [(name, *find(name, known))]
    outer = [h[0] for _n, h, _o in found if len(h) == 1]
    for place in outer:
        inner = [(n, [p for p in h if p.startswith(place + os.sep)], o) for n, h, o in found if h != [place]]
        if any(h for _n, h, _o in inner):
            found = [(n, h, []) for n, h, _o in inner if h]
            break
    return found


def _is_open(path: str) -> bool:
    """Whether a path may be granted at all."""
    from node_fable import runner  # it imports nothing from here; late, so the two stay apart
    try:
        runner.validate_grant_path(path, "target")
    except FableError as exc:
        log.debug("a match was left out class=%s", exc.error_class)
        return False
    return True


def _children(folder: Path) -> list[Path]:
    try:
        return [c for c in folder.iterdir() if c.is_dir() and not c.name.startswith((".", "__")) and c.name != "node_modules"]
    except OSError as exc:
        log.debug("a folder was not listed type=%s", type(exc).__name__)
        return []


def catalog() -> list[tuple[str, str, bool]]:
    """(name, path, whether it is registered by name) for everything a name can mean."""
    roots = census.load_workspace_registry()
    found = [(key, str(path), True) for key, path in roots.items()]
    found += [(path.name, str(path), True) for path in roots.values()]
    for name, cfg in mcp_grant.load_server_configs().items():
        root = census.resolve_server_root(name, cfg, roots) if isinstance(cfg, dict) else None
        if root:
            found.append((name, str(root.parent if root.name == "services" else root), True))
    for root in dict.fromkeys(roots.values()):
        found += [(c.name, str(c), False) for c in _children(root)]
        hidden = [f"{c.name}/skills" for c in root.glob(".*") if c.is_dir()]
        for place in (*_SKILL_FOLDERS, *hidden):
            found += [(c.name, str(c), False) for c in _children(root / place) if (c / "SKILL.md").is_file()]
    return found


def _outermost(paths: list[str]) -> list[str]:
    real = {p: os.path.realpath(p) for p in dict.fromkeys(paths)}
    kept, seen = [], set()
    for path in real:
        inside = any(real[path].startswith(other + os.sep) for other in real.values())
        if not inside and real[path] not in seen:
            seen.add(real[path])
            kept.append(path)
    return kept


def find(name: str, known: list[tuple[str, str, bool]] | None = None) -> tuple[list[str], list[str]]:
    """The paths a name means, and other choices when it means none or too many.

    A path is itself. A name registered as a root or a server means that one. Any other name means
    what has it as a whole word: those under the folder this server was started in first, then a
    registered root or server before a folder or a skill."""
    if "/" in name or name.startswith("~"):
        return ([name], []) if os.path.exists(os.path.expanduser(name)) else ([], [])
    known = catalog() if known is None else known
    name = name.split("__")[1] if name.startswith("mcp__") and name.count("__") >= 2 else name
    want = name.lower()
    exact = [(p, sure) for n, p, sure in known if n.lower() == want]
    if any(sure for _p, sure in exact):
        hits = [p for p, _sure in exact]
    else:
        parts = set(want.split("-"))
        hits = [p for p, _s in exact] + [p for n, p, _s in known if "." not in n and parts <= set(re.split(r"[-_]", n.lower()))]
    hits = [p for p in _outermost(hits) if _is_open(p)]
    here = os.path.realpath(os.getcwd())
    near = [p for p in hits if os.path.realpath(p).startswith(here + os.sep)]
    if near and len(near) < len(hits):
        return near[:MOST_HITS], [p for p in hits if p not in near][:MOST_HITS]
    registered = {p for _n, p, sure in known if sure}
    if len(hits) > MOST_HITS and 0 < len(registered & set(hits)) <= MOST_HITS:
        return [p for p in hits if p in registered], [p for p in hits if p not in registered][:MOST_HITS]
    if len(hits) > MOST_HITS:
        return [], hits[:20]
    if not hits:
        close = difflib.get_close_matches(want, sorted({n.lower() for n, _p, _s in known}), n=5, cutoff=0.6)
        return [], [p for n, p, _s in known if n.lower() in close][:MOST_HITS]
    return hits, []
