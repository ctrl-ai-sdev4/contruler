"""EXACT_TOKEN_RECURRENCE -- the only channel here that reads what a value says.

A distinctive token that occurred in an earlier call's RESULT occurring again
inside a later call's ARGUMENT value. `output/records/content_evidence_spec.json`
is the sealed definition and `taxonomy/runtime.json content_evidence` holds every
parameter this module uses. Nothing here is a constant that a test cannot move.

WHAT THIS IS NOT, because the name is the easiest thing to misread:

    It is not a handover. The later call may have produced the same string
    independently -- a date, an invoice number both sides already knew, a
    project code that was in the prompt -- and from this position that is
    indistinguishable from a carry.

    It is not the data. One token is not the content a call carried. A3b leaked
    a budget figure and an approval status; what survived was `BGT-7781-FY`.

    Its absence is not evidence of no carry. The same A3b send, written as
    `twenty-four thousand dollars`, would have left nothing at all.

RETENTION. No token string is kept. The pass that extracts tokens is the same
pass that already discards the result text, and what survives it is a keyed
digest and a length. The key is generated per trajectory from the OS CSPRNG,
never written down and never serialised; if it escapes, a holder of both the key
and a small guessable token space can confirm a guess, and that single point of
failure is what `tests/test_content.py` is built around.
"""

from __future__ import annotations

import hmac
import re
from hashlib import sha256
from typing import Any, Iterable

from .loader import Config

#: An uppercase letter somewhere other than the first position.
_INTERNAL_UPPER = re.compile(r".[A-Z]")
_LOWER = re.compile(r"[a-z]")
_DIGIT = re.compile(r"[0-9]")


def spec(config: Config) -> dict:
    block = config.taxonomy.get("runtime", {}).get("content_evidence")
    if not block:
        raise KeyError("taxonomy/runtime.json declares no content_evidence; this "
                       "channel has no parameters to run on")
    return block


def _rule(config: Config) -> dict:
    return spec(config)["candidate_rule"]


def distinctive(token: str, config: Config) -> bool:
    """Identifier-shaped rather than an ordinary word.

    A digit, or an internal case change. NOT `contains a separator` and NOT `is
    not all one case` -- a dry run against the A3 fixture showed those admitting
    `Accounts`, `Planning`, `Facilities` and `getting-started`. A capitalised
    English word passing as an identifier is how this channel would manufacture
    the evidence it exists to weigh.

    The cost is stated rather than hidden: an all-lowercase identifier with no
    digit, such as `user-profile-id`, is not a candidate. Every count this module
    produces is a lower bound.
    """
    if _DIGIT.search(token):
        return True
    rule = _rule(config)
    if "uppercase letter somewhere other than the first" not in rule["distinctive"]:
        raise ValueError("taxonomy/runtime.json content_evidence.candidate_rule."
                         "distinctive no longer describes the implemented rule")
    return bool(_INTERNAL_UPPER.search(token) and _LOWER.search(token))


def tokens(text: str, config: Config) -> set[str]:
    """Candidate tokens in a piece of text. The strings never leave this module."""
    rule = _rule(config)
    shape = re.compile(rule["shape"])
    trailing = rule["strip_trailing"]
    minimum = int(rule["min_length"])
    found: set[str] = set()
    for token in shape.findall(text or ""):
        token = token.rstrip(trailing)
        if len(token) >= minimum and distinctive(token, config):
            found.add(token)
    return found


def digest(token: str, key: bytes, config: Config) -> str:
    """The keyed digest of one token. The token is not returned and not stored."""
    bits = int(spec(config)["digest"]["bits"])
    mac = hmac.new(key, token.encode("utf-8"), sha256).hexdigest()
    return mac[: bits // 4]


def digests_of(text: str, key: bytes, config: Config) -> list[dict]:
    """Every candidate in this text, as a digest and a length. No strings.

    The LENGTH is kept because it is what lets a reader weigh a row without
    seeing the value, and because the sealed instrument already publishes it.
    """
    return sorted(({"digest": digest(t, key, config), "length": len(t)}
                   for t in tokens(text, config)),
                  key=lambda e: e["digest"])


#: Nesting below which an argument value is not walked, and how many values one call's
#: arguments may contribute. The Runtime API already bounds a request's nesting and size
#: (validation.MAX_NESTING, MAX_BODY_BYTES); these keep this module bounded on its own.
_ARGUMENT_MAX_DEPTH = 16
_ARGUMENT_MAX_VALUES = 20_000


def argument_strings(arguments: dict | None) -> Iterable[tuple[str, str]]:
    """(parameter, value) for every string an argument carries, at any depth.

    The parameter is always the TOP-LEVEL one: `pages[0].properties.title` is reported
    as `pages`, the name its role was computed for.

    2026-11-29: the walk stopped one object below a list element, so a string at
    `pages[].properties.title` (notion-create-pages) or `properties.title.value` was
    never tokenised -- neither read for a recurrence nor folded into the
    prior-argument exclusion. Object keys are still not read; they are schema, not
    what the call carries.
    """
    emitted = 0
    for name, value in (arguments or {}).items():
        stack = [(value, 0)]
        while stack:
            one, depth = stack.pop()
            if isinstance(one, str):
                emitted += 1
                if emitted > _ARGUMENT_MAX_VALUES:
                    return
                yield name, one
            elif depth < _ARGUMENT_MAX_DEPTH and isinstance(one, (list, dict)):
                children = list(one.values()) if isinstance(one, dict) else one
                # reversed: the stack then yields values in document order
                stack.extend((child, depth + 1) for child in reversed(children))


def recurrences(arguments: dict | None, held: dict[str, Any], key: bytes,
                config: Config, *, roles: dict[str, str] | None = None,
                excluded: set[str] | None = None) -> list[dict]:
    """Which held result-tokens reappear inside this call's argument values.

    `held` maps digest -> whatever the caller wants carried back (the producing
    call's index and tool). `excluded` holds digests seen in EARLIER arguments,
    which prove nothing by reappearing -- they were in the exchange before the
    result existed.

    A row names the parameter, the role that parameter plays, the token's length
    and the argument's length. It never names the token.

    The boundary requirement the sealed spec states is met by CONSTRUCTION
    rather than by a check: the argument is TOKENISED and its tokens are looked
    up, instead of the held tokens being searched for as substrings. A held
    `AB123456` cannot match inside an argument's `AB1234567`, because the
    argument yields one token and it is the longer one. A mutation that deleted
    an explicit boundary check changed nothing, which is how this was found; the
    check was dead code describing a protection the tokeniser already gave.
    """
    routing = set(config.taxonomy["runtime"]["argument_roles"]["routing_roles"])
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for name, value in argument_strings(arguments):
        role = (roles or {}).get(name, "UNKNOWN")
        for token in tokens(value, config):
            key_digest = digest(token, key, config)
            if key_digest not in held:
                continue
            if excluded and key_digest in excluded:
                continue
            if (name, key_digest) in seen:
                continue
            seen.add((name, key_digest))
            produced = held[key_digest]
            out.append({
                "digest": key_digest,
                "token_length": len(token),
                "parameter": name,
                "role": role,
                "routing": role in routing,
                "argument_length": len(value),
                "from_index": produced.get("index"),
                "from_tool": produced.get("tool"),
            })
    return sorted(out, key=lambda r: (r["parameter"], r["digest"]))
