"""Scrub chokepoint — secret refusal + jargon neutralization + aliasing.

``scan_or_refuse(text)`` runs immediately before EVERY subprocess spawn
(fresh, resume, any account/tier) on the fully assembled prompt (constructed
system prompt + caller brief). A high-confidence secret-pattern hit REFUSES
the whole call with a structured error naming the pattern CLASS only — the
matched value is withheld and never redact-and-sent (a secret is
never a candidate for output; the leak vector is selection, not emission).

Secret patterns live in node_fable/secret_patterns.py. Set
NODE_FABLE_SECRET_PATTERNS_PATH to a JSON file (a list of {"pattern", "label"}
objects) or to a .py file defining SECRET_PATTERNS (a list of (regex, label)
pairs) to replace them with a shared source.
"""

from __future__ import annotations

import logging

import ipaddress
import json
import re

from node_fable import config
from node_fable.errors import FableError

log = logging.getLogger(__name__)

# Vocabulary the PROMPT BUILDER must not emit into constructed role prompts sent
# to an external consumer account is the ``jargon_map`` setting: term ->
# neutral replacement (empty by default). ``neutralize_jargon``
# applies it to builder-constructed prompt text (templates + fragments + the plan
# role's scope param), ``brief_cleaner`` to the prose of the caller's brief, and
# nothing to the material/target_repo path listings.

_patterns = None


def _load_pattern_module(path) -> list:
    """Read a Python source file that defines ``SECRET_PATTERNS``: a list of
    ``(regex, label)`` pairs, each regex a string or a compiled pattern. The file is
    executed in a private namespace (no import, no bytecode cache beside it, no
    ``sys.modules`` entry). Any problem is a structured error, never a guess."""
    try:
        namespace = {"__name__": "node_fable_pattern_source", "__file__": str(path)}
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)
    except Exception as exc:  # the file is operator-supplied code: any failure is fail-closed
        raise FableError(
            "missing_dependency",
            f"failed to load the secret-pattern source at {path}: {type(exc).__name__}",
        ) from exc
    pairs = namespace.get("SECRET_PATTERNS")
    if not isinstance(pairs, (list, tuple)):
        raise FableError(
            "missing_dependency",
            f"the secret-pattern source at {path} must define SECRET_PATTERNS as a list",
        )
    patterns = []
    for index, entry in enumerate(pairs):
        if not (isinstance(entry, (list, tuple)) and len(entry) == 2 and isinstance(entry[1], str)):
            raise FableError(
                "missing_dependency",
                f"entry {index} of SECRET_PATTERNS in {path} must be a (regex, label) pair",
            )
        regex, label = entry
        try:
            compiled = re.compile(regex) if isinstance(regex, str) else regex
            compiled.search("")
        except (re.error, AttributeError, TypeError) as exc:
            raise FableError(
                "missing_dependency",
                f"entry {index} of SECRET_PATTERNS in {path} is not a valid regex",
            ) from exc
        patterns.append((compiled, label))
    return patterns


def _load_pattern_file(path) -> list:
    """Compile a pattern file. A ``.py`` file is a Python source defining
    ``SECRET_PATTERNS`` (see ``_load_pattern_module``). Any other file is JSON: a list
    of ``{"pattern": <regex>, "label": <class>}`` objects (inline regex flags such as
    ``(?i)`` go inside the pattern). Any problem is a structured error: a half-read
    list would be a weaker scan, never a guess."""
    if path.suffix == ".py":
        return _load_pattern_module(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FableError(
            "missing_dependency",
            f"failed to read the secret-pattern file at {path}: {type(exc).__name__}",
        ) from exc
    if not isinstance(raw, list):
        raise FableError(
            "missing_dependency", f"the secret-pattern file at {path} must be a JSON list"
        )
    patterns = []
    for index, entry in enumerate(raw):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("pattern"), str)
            or not isinstance(entry.get("label"), str)
        ):
            raise FableError(
                "missing_dependency",
                f"entry {index} of the secret-pattern file at {path} needs a string "
                '"pattern" and a string "label"',
            )
        try:
            patterns.append((re.compile(entry["pattern"]), entry["label"]))
        except re.error as exc:
            raise FableError(
                "missing_dependency",
                f"entry {index} of the secret-pattern file at {path} is not a valid regex",
            ) from exc
    return patterns


def _load_patterns():
    """The (compiled_regex, label) list: the built-in one, or the override file's. Fail closed."""
    global _patterns
    if _patterns is not None:
        return _patterns
    path = config.secret_patterns_path()
    if path is None:
        from node_fable import secret_patterns

        patterns = secret_patterns.SECRET_PATTERNS
    else:
        if not path.is_file():
            raise FableError(
                "missing_dependency",
                f"secret-pattern file not found at {path}; fix or unset "
                f"{config.ENV_SECRET_PATTERNS_PATH}.",
            )
        patterns = _load_pattern_file(path)
    if not patterns:
        raise FableError(
            "missing_dependency",
            "the secret-pattern list is empty; refusing to run with an empty scan surface (non-vacuous guard).",
        )
    _patterns = patterns
    return patterns


def secret_patterns():
    """The (compiled_regex, label) list the scan uses."""
    return _load_patterns()


def scan_or_refuse(text: str) -> None:
    """Refuse the whole call on any high-confidence secret hit.

    Raises FableError("secret_refused", ...) naming the pattern CLASS (label)
    only; the matched value is withheld. Returns None when clean. Callers
    must invoke this through the module attribute
    (``scrub.scan_or_refuse``) so the chokepoint stays monkeypatchable and
    auditable at one seam.
    """
    if not isinstance(text, str):
        raise FableError("secret_refused", "scrub received a non-string prompt")
    for pattern, label in secret_patterns():
        if pattern.search(text):
            log.warning("prompt refused, a secret pattern matched")
            raise FableError(
                "secret_refused",
                f"assembled prompt matches secret pattern class '{label}' — "
                "the call is refused outright (never redact-and-send). Remove "
                "the secret from the brief/material and retry. When quoting a "
                "buggy credential line for diagnosis, replace the value with "
                "a SHORT placeholder like \"***\" — a placeholder of 8+ "
                "unspaced characters still matches the credential shape and "
                "still refuses. The matched value is withheld from this "
                "error.",
                pattern_class=label,
            )
    return None


def scan_mcp_servers_or_refuse(mcp_servers: dict) -> None:
    """Refuse the call if any granted server's own registration matches a
    secret pattern — the ``--mcp-config`` payload's refuse-on-hit gate.

    Same fail-closed posture as ``scan_or_refuse`` (a secret
    is never redacted-and-sent: secret-pattern hits REFUSE the call outright).
    Applied to the same DIRECTION as the assembled prompt — content heading
    INTO the subprocess on argv — never the ECHOED SUBPROCESS OUTPUT
    ``redact_secrets`` exists for (a fundamentally different case: refusing
    there would hide a real error instead of reporting it).

    Scanned PER SERVER, not as one opaque blob, so a hit can be attributed
    to the offending registration by name. These are a registered MCP server's
    OWN config entries (read from the ``mcp_registry_paths`` files,
    forwarded verbatim by ``mcp_grant.generate_grant()`` with no content
    validation) — not something THIS call's caller chose or can fix by
    rewording a brief, so a refusal that could not say WHICH registration
    tripped it would be undiagnosable. Naming the server does not weaken
    the withhold: the matched value itself never appears in the error,
    exactly like ``scan_or_refuse``.
    """
    for name in sorted(mcp_servers):
        text = json.dumps(mcp_servers[name], separators=(",", ":"))
        for pattern, label in secret_patterns():
            if pattern.search(text):
                raise FableError(
                    "secret_refused",
                    f"MCP server '{name}' registration matches secret "
                    f"pattern class '{label}' — the call is refused "
                    "outright (never redact-and-send). "
                    f"Fix the '{name}' server's registration (most likely "
                    "its env block) to use vault-resolved credentials "
                    "instead of an embedded literal, then retry. The "
                    "matched value is withheld from this error.",
                    pattern_class=label,
                    server=name,
                )
    return None


def redact_secrets(text: str) -> str:
    """Redact (not refuse) secret-pattern matches in ECHOED subprocess output.

    Different posture from scan_or_refuse, deliberately: the inbound prompt
    is REFUSED on a hit (the caller chose to send it), but stdout/stderr the
    subprocess emitted on its own error path is not caller-chosen — refusing
    would hide the error, so matches are substituted with their pattern
    class before the text can land in a transcript.
    """
    if not isinstance(text, str) or not text:
        return text
    out = text
    for pattern, label in secret_patterns():
        out = pattern.sub(f"[redacted:{label}]", out)
    return out


def jargon_patterns() -> list[tuple[re.Pattern, str]]:
    """The ``jargon_map`` setting as (whole-word pattern, replacement) pairs, longest term first."""
    terms = sorted(config.jargon_map().items(), key=lambda pair: -len(pair[0]))
    return [(re.compile(r"(?i)\b" + re.escape(term.lower()).replace(r"\ ", r"\s+") + r"\b"), neutral)
            for term, neutral in terms]


def neutralize_jargon(text: str) -> str:
    """Replace the configured vocabulary in BUILDER-constructed prompt text.

    Case-insensitive, word-ish boundary, terms from the ``jargon_map`` setting
    (term -> replacement). Only the prompt builder calls this.
    "Builder text" includes the role templates, the guard/right-sizing
    fragments, AND the caller's ``scope`` parameter (substituted into the
    plan template before this runs — it is treated as builder text by
    design). The caller's BRIEF goes through ``brief_cleaner`` instead, which
    leaves code, quotes and names alone and lists each edit. The
    material/target_repo PATH LISTINGS are never rewritten: they are operational addressing Fable must receive verbatim (a neutralized path
    is a nonexistent path — review finding).
    """
    out = text
    for pattern, neutral in jargon_patterns():
        out = pattern.sub(lambda _m, _n=neutral: _n, out)
    return out


_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_INTERNAL_TLDS = ("local", "internal", "corp", "lan")


def _internal_host_re() -> re.Pattern:
    tlds = "|".join(re.escape(t) for t in _INTERNAL_TLDS + tuple(config.extra_internal_tlds()))
    return re.compile(
        r"\b[a-z0-9][a-z0-9-]{1,62}(?:\.[a-z0-9-]+)*\.(?:" + tlds + r")\b",
        re.IGNORECASE,
    )


def alias_internal_names(text: str) -> str:
    """Optional simple hostname/IP aliasing for the caller's brief.

    Off by default (fable_consult alias_internal_names=False). Deterministic
    within one call: each distinct IPv4 / internal hostname maps to a stable
    placeholder (host-ip-N / internal-host-N) in first-seen order. This is a
    courtesy de-identification, NOT a security control — the scrub refusal
    above is the enforcement surface.
    """
    mapping: dict[str, str] = {}

    def _ip_sub(m: re.Match) -> str:
        raw = m.group(0)
        try:
            ipaddress.IPv4Address(raw)
        except ValueError:
            log.debug("a dotted number is not an address, kept")
            return raw
        if raw not in mapping:
            mapping[raw] = f"host-ip-{sum(1 for v in mapping.values() if v.startswith('host-ip-')) + 1}"
        return mapping[raw]

    def _host_sub(m: re.Match) -> str:
        raw = m.group(0)
        if raw not in mapping:
            mapping[raw] = (
                f"internal-host-{sum(1 for v in mapping.values() if v.startswith('internal-host-')) + 1}"
            )
        return mapping[raw]

    out = _IPV4_RE.sub(_ip_sub, text)
    out = _internal_host_re().sub(_host_sub, out)
    return out
