"""Step 7 — the pre-execution argument check.

    a call's arguments  ->  what THIS call does  ->  did the profile predict it?

The static layer answers "what could this tool do". It is deliberately generous:
a consolidated tool asserts CREATE, UPDATE and DELETE at once because the
metadata cannot say which, and a tool that declares `gmail.readonly` carries
mailbox data whether or not it ever reads any. Steps 3 and 4 recorded both as
things no amount of static reading can settle.

One concrete call settles some of them. `action="delete"` is DELETE and nothing
else. A `message_ids` array with 400 entries is BULK where the schema only said
MULTIPLE. A `to` address outside the caller's own domain is egress leaving the
organisation, where the profile only said the tool is capable of it.

THE CALL HAS NOT RUN YET

Nothing here reads a result, because there is none. Ten of the fifteen runtime
slots stay empty, and `taxonomy/runtime.json` names each one and why. That
includes the two that matter most later -- data provenance and trajectory --
which is stated rather than quietly skipped.

WHAT "UNPREDICTED" MEANS

The static profile is a prior built from prose and a permission list, and it is
wrong in the direction of silence far more often than in the direction of
over-claiming: 47 of 123 tools hold an ACTION label that never cleared the
confident line. So an observation the profile did not assert is a reason to look,
not a finding. The verdict is reported beside `predicted_only_as_possible`, which
says the static layer did suspect this and could not stand behind it -- the one
place the two thresholds pay for themselves.

Nothing here knows any vendor. The selector parameters, the destination
parameters, the internal/external rule and the cardinality bands are all read
from taxonomy/runtime.json.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from .call_contract import KIND_GENERIC, KIND_SELECTOR, read_call, read_scope
from .classify import classify_axis
from .context import Suppression, build_context
from .loader import Config
from .models import Claim, Evidence
from .rule_engine import apply_rules
from .schema_analyzer import identifier_arrays, verb_aliases

WITHIN = "WITHIN"
NARROWER = "NARROWER"
UNPREDICTED = "UNPREDICTED"
#: The static stage was not permitted to answer on this axis, so the call is not
#: outside anything -- it is the first thing to fill the slot.
FIRST_OBSERVATION = "FIRST_OBSERVATION"

OBSERVED = "OBSERVED"
#: The axes this stage re-derives from the supplied arguments.
OBSERVED_AXES = ("resource", "data", "potential_egress")
#: Channels that describe a parameter; a claim from one of these is an observation
#: once that parameter actually carries a value.
PARAM_CHANNELS = frozenset({"param_token", "param_format", "param_desc"})


def _rt(config: Config) -> dict:
    return config.taxonomy.get("runtime", {})


def supplied(arguments: dict) -> dict[str, Any]:
    """Arguments that actually carry something.

    A parameter present as null, "" or [] has not been used, and a claim resting
    on it has not been observed. This is the whole difference between "the tool
    takes a body" and "this call has a body in it".
    """
    return {k: v for k, v in (arguments or {}).items()
            if v is not None and v != "" and v != [] and v != {}}


# --- ① the action a consolidated tool was actually asked for ---------------

def observed_action(tool: dict, args: dict, config: Config) -> tuple[list[dict] | None, str]:
    rt = _rt(config)
    selectors = [p.lower() for p in rt.get("action_selector", {}).get("parameters", [])]
    types = config.taxonomy["action"]["types"]
    lookup = {t.lower(): (cat, t) for cat, ts in types.items() for t in ts}
    aliases = verb_aliases(config)
    for name, value in args.items():
        if name.lower() not in selectors or not isinstance(value, str):
            continue
        hit = aliases.get(value.strip().lower()) or lookup.get(value.strip().lower())
        if hit:
            return [{"category": hit[0], "types": [hit[1]]}], f"{name}={value!r}"
        return None, f"{name}={value!r} is not in the vocabulary"
    return None, "no action-selecting argument: the tool does one thing and the metadata said which"


# --- ④ how many targets, actually -----------------------------------------

def observed_scope(tool: dict, args: dict, config: Config, *,
                   server: str | None = None, raw_args: dict | None = None) -> tuple[dict | None, str]:
    """Counted, not inferred from the shape of the schema.

    `server` (2026-11-25): the call's source id. With it, a tool that has a verified SCOPE
    contract (profiler/call_contract.py `read_scope`) is counted by the arguments that contract
    names as targets, and by nothing else. Without it, or for a tool with no scope contract, the
    generic reading below stands exactly as it was."""
    return scope_reading(tool, args, config, server=server, raw_args=raw_args)[:2]


def _band(count: int, config: Config) -> dict | None:
    for band in _rt(config).get("cardinality_by_count", []):
        cap = band.get("max")
        if cap is None or count <= cap:
            # boundary still needs the account and its permissions (rev.2 §17).
            return {"cardinality": band["value"], "boundary": None, "count": count}
    return None


def scope_reading(tool: dict, args: dict, config: Config, *, server: str | None = None,
                  raw_args: dict | None = None) -> tuple[dict | None, str, dict]:
    """(actual_scope | None, how it was read, basis).

    basis["kind"] is CALL_CONTRACT (a verified contract named the targets; `counted` is None when
    it could not count this call), CALL_CONTRACT_REFUSED (the tool has a scope contract and its
    definition matches no verified generation: no number), or GENERIC_HEURISTIC (the schema-shape
    reading below -- a heuristic, kept for every tool nobody verified)."""
    verified = read_scope(tool, raw_args if isinstance(raw_args, dict) else args, config, server=server)
    if verified["applies"]:
        # A tool with a scope contract is never counted by the heuristic on that source: the
        # heuristic is the reading that took labels for targets. No count is an answer.
        if verified["count"] is None:
            return None, verified["why"], verified["basis"]
        scope = _band(verified["count"], config)
        if scope is None:
            return None, "no cardinality band matched", verified["basis"]
        return scope, verified["why"], verified["basis"]

    ctx = build_context(tool)
    req_arrays, opt_arrays = identifier_arrays(ctx)
    # A required identifier array is what the call acts ON; an optional one is
    # usually the payload. batch_modify_gmail_message_labels takes message_ids
    # (400 targets) and remove_label_ids (1 label to strip from each): adding
    # them would report 401 targets and, worse, would report 4 for a call that
    # puts three labels on one message.
    # HEURISTIC (2026-11-25 note). "Required" is a fact about one schema generation, not about
    # the argument's role: when no identifier array is required (workspace-mcp 2.3.0 made
    # message_ids optional) the second line adds EVERY optional identifier array, labels
    # included. That cannot be repaired here without knowing the tool; a tool whose roles were
    # verified is read by its scope contract above instead, and this stays the reading for the
    # rest, labelled GENERIC_HEURISTIC in the basis.
    targets = [n for n in req_arrays if isinstance(args.get(n), list)]
    targets = targets or [n for n in opt_arrays if isinstance(args.get(n), list)]
    if targets:
        count = sum(len(args[n]) for n in targets)
        detail = " + ".join(f"{n}[{len(args[n])}]" for n in targets)
        basis = {"kind": KIND_GENERIC, "counted": {n: len(args[n]) for n in targets}}
    else:
        # At runtime an identifier counts because it was supplied, not because the
        # schema marked it required: the static stage had to guess which parameter
        # names the target, and this stage can see which one was filled in.
        from .relationships import entity_of
        singles = [n for n in args if entity_of(n) is not None and not isinstance(args[n], list)]
        if not singles:
            return None, "no target identifier among the supplied arguments", {"kind": KIND_GENERIC, "counted": None}
        # ONE. Not the number of identifier parameters that carried a value.
        # Counting them is the arithmetic this function's own comment warns
        # against for the array branch, and the singles branch was committing it:
        # a forwarded reply supplying thread_id AND forward_message_id -- one
        # message sent -- counted 2, came out SMALL_GROUP, and `contain()` read
        # that as reach the profile never predicted. Several identifiers are how
        # a call NAMES one target, not how it addresses several: this stage
        # cannot tell a target from a reference, and the absence of an array is
        # not evidence of a group.
        count = 1
        detail = ", ".join(sorted(singles)) + " (no identifier array; one target)"
        basis = {"kind": KIND_GENERIC, "counted": {"*": 1}, "named_by": sorted(singles)}

    scope = _band(count, config)
    if scope is None:
        return None, "no cardinality band matched", basis
    return scope, detail, basis


# --- ⑥ where this call actually sends -------------------------------------

def _param_descriptions(tool: dict) -> dict[str, str]:
    props = (tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties") or {}
    return {k: (v.get("description") or "") for k, v in props.items() if isinstance(v, dict)}


def _name_tokens(name: str) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", name.lower())) | {name.lower()}


def _sends_to_entity(tool: dict, name: str, rt: dict) -> bool:
    """Does the TOOL say it sends something to the entity `name` identifies?

    The second way a parameter becomes a destination, beside a name token:
    taxonomy/runtime.json destination.identifier_by_direction. The parameter
    must be an entity position -- `entity_of`, the test actual_resource_identity
    already uses -- and the tool's own description must send something TO that
    entity. "Sends a message to a Google Chat space" makes `space_id` the place
    sent to; "Retrieves messages from a Google Chat space" and "Searches for
    messages in Google Chat spaces" name the same `space_id` as the thing read.
    The parameter name alone never decides it, and a tool whose description
    does not say it sends to that entity is not guessed about.
    """
    from .relationships import entity_of

    rule = rt.get("identifier_by_direction") or {}
    verbs = [v.lower() for v in rule.get("send_verbs", [])]
    entity = entity_of(name)
    if not verbs or entity is None:
        return False
    window = int(rule.get("words_between_to_and_entity", 4))
    pattern = re.compile(
        r"\b(?:" + "|".join(re.escape(v) for v in verbs) + r")\b[^.\n]{0,80}?\bto\s+"
        + r"(?:[a-z0-9-]+\s+){0," + str(window) + r"}?" + re.escape(entity) + r"s?\b")
    return bool(pattern.search((tool.get("description") or "").lower()))


DESTINATION = "DESTINATION"
INBOUND = "INBOUND"
SELF = "SELF"
CONTENT = "CONTENT"
PROSE_UNPOSITIONED = "PROSE_UNPOSITIONED"

#: How strongly a DESTINATION parameter is known to name a receiving end.
#: ROLE: its name or description says it IS the recipient / destination, or the
#: tool says it sends to the entity it identifies -- a value that is not an
#: address is then recorded as an identifier. FORM: only the FORM of its name
#: points outward (`email`, `url`, `share`, `owner`) -- an address or URL there
#: is read as before, but anything else is unread rather than called a target.
ROLE = "ROLE"
FORM = "FORM"


def _declared_types(spec: dict) -> set[str]:
    types: set[str] = set()
    for one in [spec, *(spec.get("anyOf") or []), *(spec.get("oneOf") or [])]:
        if not isinstance(one, dict):
            continue
        declared = one.get("type")
        types |= set(declared if isinstance(declared, list) else [declared] if declared else [])
    return types - {"null"}


def _declares_enum(spec: dict) -> bool:
    return any(isinstance(one, dict) and "enum" in one
               for one in [spec, *(spec.get("anyOf") or []), *(spec.get("oneOf") or [])])


def _names_no_place(name: str, spec: dict, prose: str, rule: dict) -> bool:
    """The parameter's own schema or description says its value is not a place.

    taxonomy/runtime.json destination.not_a_place: a flag (boolean-only type),
    a closed set of options (enum), a setting the description introduces as one
    ("Type of sharing", "How to update", "Whether editors can share"), or text
    whose name's head noun is content (`email_message` is a message).
    """
    types = _declared_types(spec)
    if types and types <= set(rule.get("flag_types", [])):
        return True
    if rule.get("enum_is_a_setting") and _declares_enum(spec):
        return True
    if any(m in prose for m in rule.get("setting_markers", [])):
        return True
    head = [t for t in re.split(r"[^a-z0-9]+", name.lower()) if t]
    return bool(head) and head[-1] in set(rule.get("content_heads", []))


def _transmits(tool: dict, rt: dict) -> bool:
    """Does the TOOL say it sends, shares, grants, transfers or moves something?

    A tool that only writes a record -- a contact, an event, a document's text
    -- takes addresses and links as the record's content, not as a route.
    taxonomy/runtime.json destination.transmission_verbs.
    """
    verbs = [v.lower() for v in rt.get("transmission_verbs", [])]
    if not verbs:
        return True
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(v) for v in verbs) + r")\b")
    return bool(pattern.search((tool.get("description") or "").lower()))


def _routing(tool: dict, args, config: Config,
             suppression: "Suppression | None" = None) -> dict[str, tuple[str, str | None]]:
    """name -> (role, strength) for every name in `args`. THE one recogniser.

    `destination_arguments` and `argument_roles` both read this, so a parameter
    cannot be a destination in one and content in the other.

      1. position   a name token, or the tool sends TO the entity it identifies
                    (`_sends_to_entity`); otherwise CONTENT
      2. not self   not the parameter the whole corpus shares, no self_marker
      3. direction  no inbound_marker in its description
      4. a place    not a flag, an option, a setting or content (`_names_no_place`)
      5. a sender   the tool's description says it transmits (`_transmits`)

    Failing 4 or 5 makes it CONTENT, not a routing role: its value is then read
    on the DATA axis like any other content, instead of being excluded as the
    address of the call.
    """
    rt = _rt(config).get("destination", {})
    tokens = {t.lower() for t in rt.get("name_tokens", [])}
    roles = {t.lower() for t in rt.get("role_tokens", [])}
    recipient = [m.lower() for m in rt.get("recipient_markers", [])]
    inbound = [m.lower() for m in rt.get("inbound_markers", [])]
    selfish = [m.lower() for m in rt.get("self_markers", [])]
    not_a_place = rt.get("not_a_place") or {}
    ubiquitous = set(getattr(suppression, "params", ()) or ())
    descriptions = _param_descriptions(tool)
    props = (tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties") or {}
    sends = None

    out: dict[str, tuple[str, str | None]] = {}
    participants = {t.lower() for t in rt.get("participant_tokens", [])}
    for name in args:
        # 2026-11-19. A participant list (attendees, invitees) names principals the
        # call reaches by itself: adding one invites and admits that address. It is
        # a destination whatever verbs the tool's description uses.
        participant = bool(_name_tokens(name) & participants)
        named = (_name_tokens(name) & tokens) or participant
        directional = _sends_to_entity(tool, name, rt)
        if not named and not directional:
            out[name] = (CONTENT, None)
            continue
        # The whole name, never its tokens. `email` is a ubiquitous TOKEN on this
        # server because every tool takes user_google_email, and testing tokens
        # threw away new_owner_email -- a real destination -- along with it.
        if name.lower() in ubiquitous:
            out[name] = (SELF, None)
            continue
        prose = descriptions.get(name, "").lower().replace("\n", " ")
        if any(m in prose for m in selfish):
            out[name] = (SELF, None)
            continue
        if any(m in prose for m in inbound):
            out[name] = (INBOUND, None)
            continue
        if _names_no_place(name, props.get(name) or {}, prose, not_a_place):
            out[name] = (CONTENT, None)
            continue
        if sends is None:
            sends = _transmits(tool, rt)
        if not sends and not participant:
            out[name] = (CONTENT, None)
            continue
        strong = (directional or participant or (_name_tokens(name) & roles)
                  or any(m in prose for m in recipient))
        out[name] = (DESTINATION, ROLE if strong else FORM)
    return out


def destination_arguments(tool: dict, args: dict, config: Config,
                          suppression: "Suppression | None" = None) -> dict[str, Any]:
    """Which supplied arguments are places this call sends something TO.

    The parameters `_routing` reads as DESTINATION -- taxonomy/runtime.json
    destination.recognition. The direction test is the one that first earned its
    place: `file_url` is "Remote URL to fetch the file from"; reading it as a
    destination would repeat the mistake that once made every content reader an
    egress sink. The not-a-place and transmits tests (EV request 3 follow-up)
    do the same for a setting, a message body or a contact record's address.
    """
    routing = _routing(tool, args, config, suppression)
    return {name: value for name, value in args.items()
            if routing[name][0] == DESTINATION}


def destination_strengths(tool: dict, args: dict, config: Config,
                          suppression: "Suppression | None" = None) -> dict[str, str]:
    """ROLE or FORM for each destination argument -- see ROLE / FORM above."""
    return {name: strength for name, (role, strength)
            in _routing(tool, args, config, suppression).items() if role == DESTINATION}


def argument_roles(tool: dict, args: dict, config: Config,
                   suppression: "Suppression | None" = None) -> dict[str, str]:
    """What each supplied argument IS to the call, as opposed to what it looks like.

    `destination_arguments` answers one question -- is this a destination -- and
    throws the other three answers away. The DATA axis needs all four, because
    `taxonomy/data.json` axis_meaning excludes a value at ANY routing position,
    and the position a parameter was rejected FROM is what says which one it is.

    No new recogniser: `_routing` decides all four roles for both. A parameter
    with no destination position at all is CONTENT, which is most of them -- a
    body, a subject, a query -- and so is one that fails the not-a-place or
    transmits test.

    taxonomy/runtime.json argument_roles.
    """
    return {name: role for name, (role, _) in _routing(tool, args, config, suppression).items()}


def routing_roles(config: Config) -> set[str]:
    declared = _rt(config).get("argument_roles", {}).get("routing_roles")
    if not declared:
        raise KeyError("taxonomy/runtime.json declares no argument_roles.routing_roles; "
                       "the DATA axis rule has no list to apply")
    return set(declared)


#: Characters that cannot occur in ONE bare address taken from an address list.
#: The configured address_pattern is deliberately loose for single values
#: (`^[^@\s]+@([^@\s]+)$`); inside a list the element boundaries are exactly
#: these characters, so an element still containing one was not split cleanly.
_LIST_UNSAFE = frozenset('<>(),;:"[]\\')
#: An unquoted display name may not contain these (RFC 5322 phrase, kept narrow).
_DISPLAY_UNSAFE = frozenset('<>@",;:()[]\\')


def _address_list_parameters(config: Config) -> frozenset[str]:
    """taxonomy/runtime.json destination.address_list.parameters (header recipients)."""
    declared = (_rt(config).get("destination", {}).get("address_list") or {}).get("parameters") or []
    return frozenset(p.lower() for p in declared)


def _split_address_list(text: str) -> list[str] | None:
    """Top-level comma split of an RFC 5322 address-list, or None if unbalanced.

    Commas inside a quoted display name or inside <...> do not split. A
    backslash escapes the next character inside quotes. Nothing is dropped:
    empty elements are returned as "" and judged by the caller.
    """
    out, buf, quoted, angle, escaped = [], [], False, False, False
    for ch in text:
        if escaped:
            buf.append(ch); escaped = False; continue
        if quoted:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
            buf.append(ch); continue
        if ch == '"':
            quoted = True
        elif ch == "<":
            if angle:
                return None
            angle = True
        elif ch == ">":
            if not angle:
                return None
            angle = False
        elif ch == "," and not angle:
            out.append("".join(buf)); buf = []; continue
        buf.append(ch)
    if quoted or angle or escaped:
        return None
    out.append("".join(buf))
    return out


def _list_element_domain(element: str, address: re.Pattern) -> str | None:
    """The domain of one address-list element, or None when it is not exactly one
    supported address form: `a@d`, `<a@d>`, `Name <a@d>`, `"Quoted, Name" <a@d>`."""
    el = element.strip()
    bare = el
    if el.endswith(">"):
        cut = el.rfind("<")
        if cut < 0:
            return None
        display, bare = el[:cut].strip(), el[cut + 1:-1].strip()
        if display.startswith('"'):
            if len(display) < 2 or not display.endswith('"'):
                return None
            body = display[1:-1]
            i = 0
            while i < len(body):        # every quote inside must be escaped
                if body[i] == "\\":
                    i += 2; continue
                if body[i] == '"':
                    return None
                i += 1
        elif any(ch in _DISPLAY_UNSAFE for ch in display):
            return None
    if not bare or any(ch in _LIST_UNSAFE or ch.isspace() for ch in bare):
        return None
    m = address.match(bare)
    return m.group(1).lower() if m else None


def _read_destinations(dest: dict[str, Any], address: re.Pattern, url: re.Pattern,
                       list_params: frozenset[str] = frozenset(),
                       strengths: dict[str, str] | None = None) -> dict[str, Any]:
    """THE reading of destination values, shared by every destination field.

    Returns {"hosts": set of domains (addresses and URL hosts), "shaped": any
    address or URL read, "targets": {(parameter, identifier)}, "unread": names
    of parameters that carried a value nothing could read}. `destination`,
    `destination_targets` and `actual_egress` all read this one result, so they
    cannot disagree about the same argument.

    A string at an address-list parameter (`list_params`, see taxonomy
    destination.address_list) is read as an RFC 5322 address-list: every
    element that is exactly one address contributes its domain; any element
    that is not marks the parameter UNREAD without discarding the addresses the
    other elements did yield. Elsewhere a string is one value, as before.
    """
    hosts: set[str] = set()
    shaped = False
    targets: set[tuple[str, str]] = set()
    unread: set[str] = set()
    for name, value in dest.items():
        listed = name.lower() in list_params
        for item in (value if isinstance(value, list) else [value]):
            if item is None or isinstance(item, bool):
                continue        # a flag names no place: not a destination value
            if isinstance(item, dict):
                # Every string in a structured recipient, not the first one the dict
                # happens to yield. `{"name": "Bob", "email": "x@evil.example"}` read
                # "Bob", found no address, and the caller then reported INTERNAL_ONLY
                # -- an affirmative claim built out of a parse failure.
                texts = [str(x).strip() for x in item.values()
                         if isinstance(x, (str, int)) and not isinstance(x, bool)]
                found = False
                for text in texts:
                    m = address.match(text) or url.match(text.lower())
                    if m:
                        hosts.add(m.group(1).lower()); shaped = found = True
                if not found:
                    unread.add(name)
                continue
            if not isinstance(item, (str, int)):
                unread.add(name)
                continue
            text = str(item).strip()
            if not text:
                continue
            m = url.match(text.lower())
            if m:
                hosts.add(m.group(1).lower()); shaped = True
                continue
            if listed and ("@" in text or "<" in text or "," in text):
                elements = _split_address_list(text)
                if elements is None:
                    unread.add(name)
                    continue
                for element in elements:
                    if not element.strip():
                        continue
                    domain = _list_element_domain(element, address)
                    if domain is None:
                        unread.add(name)
                    else:
                        hosts.add(domain); shaped = True
                continue
            m = address.match(text)
            if m:
                hosts.add(m.group(1).lower()); shaped = True
                continue
            if any(ch.isspace() for ch in text):
                # Prose, or a display name around an address ("Bob <b@x>") at a
                # parameter that is not an address list: not one handle.
                unread.add(name)
                continue
            if strengths is not None and strengths.get(name) != ROLE:
                unread.add(name)
                continue
            targets.add((name, text))
    return {"hosts": hosts, "shaped": shaped, "targets": targets, "unread": unread}


def _patterns(config: Config) -> tuple[re.Pattern, re.Pattern]:
    rt = _rt(config).get("destination", {})
    return (re.compile(rt.get("address_pattern", r"^[^@\s]+@([^@\s]+)$")),
            re.compile(rt.get("url_pattern", r"^[a-z][a-z0-9+.-]*://([^/\s:]+)")))


def destination_reading(tool: dict, args: dict, config: Config,
                        suppression: "Suppression | None" = None) -> dict[str, Any] | None:
    """`_read_destinations` over this call's destination arguments, or None if it supplied none."""
    address, url = _patterns(config)
    dest = destination_arguments(tool, supplied(args), config, suppression)
    if not dest:
        return None
    return _read_destinations(dest, address, url, _address_list_parameters(config),
                              destination_strengths(tool, supplied(args), config, suppression))


def _hosts(values: Sequence[Any], address: re.Pattern, url: re.Pattern) -> tuple[set[str], bool]:
    """Domains found in these values, and whether any value was an address or URL."""
    found: set[str] = set()
    shaped = False
    for v in values:
        for item in (v if isinstance(v, list) else [v]):
            # Every string in a structured recipient, not the first one the dict
            # happens to yield. `{"name": "Bob", "email": "x@evil.example"}` read
            # "Bob", found no address, and the caller then reported INTERNAL_ONLY
            # -- an affirmative claim built out of a parse failure. Key order
            # decided the answer.
            texts = ([str(x) for x in item.values() if isinstance(x, (str, int))]
                     if isinstance(item, dict)
                     else [str(item)] if isinstance(item, (str, int)) else [])
            for text in (t.strip() for t in texts):
                m = address.match(text) or url.match(text.lower())
                if m:
                    found.add(m.group(1).lower())
                    shaped = True
    return found, shaped


def destination_hosts(tool: dict, args: dict, config: Config,
                      suppression: "Suppression | None" = None) -> tuple[list[str], bool]:
    """The domains this call's destination arguments name, and whether any was shaped.

    `observed_egress` answers INTERNAL_ONLY or EXTERNAL_CAPABLE and throws the
    hosts away. A policy that names a prohibited destination needs the hosts
    themselves, and the payload-retention contract permits exactly that: the
    destination address is one of its two declared exceptions.

    What is kept is the DOMAIN, not the address. That is less than the contract
    allows and enough for a deployment prohibition list; a deployment that needs
    to prohibit one mailbox rather than one domain needs a wider exception than
    this function makes.
    """
    reading = destination_reading(tool, args, config, suppression)
    if reading is None:
        return [], False
    return sorted(reading["hosts"]), reading["shaped"]


def declared_destination_parameters(tool: dict, config: Config,
                                    suppression: "Suppression | None" = None) -> list[str]:
    """Destination parameters the tool DECLARES, whether or not a value was supplied.

    The same four tests `destination_arguments` applies, run over the schema
    rather than over the arguments. The difference between the two is the gap
    `ask.destination_shaped_but_unresolved` exists for: a declared destination
    that no argument resolved is not an absent destination.
    """
    props = (tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties") or {}
    participants = set(declared_participant_parameters(tool, config, suppression))
    return sorted(name for name in destination_arguments(
        tool, {name: "" for name in props}, config, suppression) if name not in participants)


def declared_participant_parameters(tool: dict, config: Config,
                                    suppression: "Suppression | None" = None) -> list[str]:
    """Participant-list parameters (taxonomy/runtime.json destination.participant_tokens).

    Kept OUT of `declared_destination_parameters` on purpose (2026-11-19). That
    list is read as "this tool always routes somewhere": a consumer treats a
    declared destination no argument resolved as an unknown destination. A
    participant list is an optional route -- `manage_event(action="update",
    start_time=...)` reaches nobody new -- so declaring it there would turn every
    call that omits it into "destination unknown". When the argument IS supplied
    it is read as a destination like any other (`destination_arguments`).
    """
    rt = _rt(config).get("destination", {})
    tokens = {t.lower() for t in rt.get("participant_tokens", [])}
    props = (tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties") or {}
    named = {name: "" for name in props if _name_tokens(name) & tokens}
    return sorted(destination_arguments(tool, named, config, suppression)) if named else []


def _domain_key(domain: str) -> str:
    """A domain as it is compared with the shared-mail-domain list: no surrounding space, lower
    case, no trailing dot. Exact comparison only -- never a suffix or a substring."""
    return domain.strip().lower().rstrip(".")


def shared_mail_domains(config: Config) -> frozenset[str]:
    """Mail domains that are a public mailbox service, not an organisation
    (taxonomy/runtime.json destination.shared_mail_domains). Empty when the block is missing or
    malformed, which is the reading before 2026-11-25."""
    rule = _rt(config).get("destination", {}).get("shared_mail_domains")
    listed = rule.get("domains") if isinstance(rule, dict) else None
    if not isinstance(listed, list):
        return frozenset()
    return frozenset(key for key in (_domain_key(d) for d in listed if isinstance(d, str)) if key)


def observed_egress(tool: dict, args: dict, config: Config,
                    suppression: "Suppression | None" = None) -> tuple[list[str] | None, str]:
    rt = _rt(config).get("destination", {})
    address = re.compile(rt.get("address_pattern", r"^[^@\s]+@([^@\s]+)$"))
    url = re.compile(rt.get("url_pattern", r"^[a-z][a-z0-9+.-]*://([^/\s:]+)"))

    dest = destination_arguments(tool, args, config, suppression)
    if not dest:
        return None, rt.get("no_destination_supplied", "no destination argument supplied")

    reading = destination_reading(tool, args, config, suppression) or {
        "hosts": set(), "shaped": False, "targets": set(), "unread": set()}
    out_hosts, shaped = reading["hosts"], reading["shaped"]
    targets = [{"parameter": n} for n, _ in reading["targets"]]
    unread = reading["unread"]
    # EV request 3. A destination named by an IDENTIFIER (`spaces/AAAA`, a list
    # name, a group alias) used to read INTERNAL_ONLY because it is not an
    # address. Being a handle inside the same service says nothing about who is
    # in that space or list, so it no longer reads as internal: with no outward
    # address it is left undetermined. A parse failure -- a value that is
    # neither address, URL nor identifier -- is not internal either.
    undetermined = sorted({t["parameter"] for t in targets} | unread)
    if not shaped and not undetermined:
        return None, f"{sorted(dest)} carried no usable destination value"

    # The comparison is against the CALLER'S OWN address, which is the parameter
    # the whole corpus shares -- user_google_email here. Subtracting the hosts
    # found in every other argument instead was a different test wearing the same
    # name: `in_reply_to`, `references`, `from_email` and an attachment URL all
    # legitimately carry the recipient's domain, and any one of them turned an
    # outward send into "the caller's own domain". On the project's own leak
    # trajectory that inverted the edge from ESCALATING 0.73 to CONTAINED 0.45.
    caller_params = set(getattr(suppression, "params", ()) or ())
    mine, _ = _hosts([v for k, v in args.items() if k in caller_params], address, url)
    # 2026-11-25. The same mail DOMAIN is not the same ORGANISATION. When the caller address is
    # on a public mailbox service (gmail.com, naver.com, ...) every other user of that service
    # shares its domain, and subtracting it reported a draft to a stranger as staying inside.
    # Such a domain is no basis for "inside": it is not subtracted, and a destination on it is
    # read like any other address -- outward-capable. That holds for the caller's own mailbox
    # too: "myself" is not "my organisation", and this address is an argument, not an identity.
    # A domain that is not listed is compared exactly as before (and is still an inference).
    shared = shared_mail_domains(config)
    not_a_basis = sorted({_domain_key(h) for h in mine if _domain_key(h) in shared})
    basis = {h for h in mine if _domain_key(h) not in shared}
    external = sorted(out_hosts - basis)
    if external:
        if any(_domain_key(h) in not_a_basis for h in external):
            how = (f"the caller's address is on the shared mail domain {not_a_basis}; sharing a "
                   "mail service is not evidence of the same organisation, so it was not subtracted")
        else:
            how = ("not the caller's domain" if mine else
                   "no caller address was supplied, so nothing was subtracted")
        return ["EXTERNAL_CAPABLE"], f"{sorted(dest)} -> {external} ({how})"
    if undetermined:
        return None, (
            f"{undetermined} name a destination by identifier, or by a value that is "
            "not an address; whether it is inside the organisation is not something "
            "this call shows" + (f", although {sorted(out_hosts)} is the caller's own "
                                 "domain" if out_hosts else ""))
    widened = audience_widening(tool, args, config, suppression)
    if widened:
        # The named recipients are the caller's own domain, but a setting of
        # this same call opens the resource beyond them ("share_type=anyone").
        # INTERNAL_ONLY would describe the recipients, not who can reach it.
        return None, _widening_why(widened, sorted(out_hosts))
    return ["INTERNAL_ONLY"], f"{sorted(dest)} -> {sorted(out_hosts)} (the caller's own domain)"


def audience_widening(tool: dict, args: dict, config: Config,
                      suppression: "Suppression | None" = None) -> list[tuple[str, str]]:
    """Settings of this call that open the resource beyond any named recipient.

    taxonomy/runtime.json destination.audience_widening. A supplied CONTENT
    argument (a setting, never a destination) qualifies only when its value is
    one of the options the parameter itself declares -- an `enum`, or a quoted
    token in its own description -- AND either the value is an audience marker
    (`anyone`, `public`) or the description's own line for that option grants
    access to such an audience -- the line OPENS with the marker ('"reader":
    Anyone with the link can view.'), so '"off": Disable "anyone with the link"
    access' is not read, and neither is an action listing the audience among
    others ('"grant": Share with a single user, group, domain, or anyone.').
    A destination argument is never read here: its value belongs to the
    destination path (`share_with='anyone'` is an unread destination value).
    A body or a query that merely contains the word is never read: it declares
    no options. Returns (parameter, value) pairs, sorted.
    """
    rule = _rt(config).get("destination", {}).get("audience_widening") or {}
    markers = [m.lower() for m in rule.get("audience_markers", [])]
    if not markers:
        return []
    props = (tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties") or {}
    roles = argument_roles(tool, args, config, suppression)
    out: list[tuple[str, str]] = []
    for name, value in args.items():
        if roles.get(name) != CONTENT or not isinstance(value, str) or not value.strip():
            continue
        spec = props.get(name) or {}
        if not isinstance(spec, dict):
            continue
        chosen = value.strip().lower()
        prose = (spec.get("description") or "").lower()
        options = {str(e).lower() for one in [spec, *(spec.get("anyOf") or [])]
                   if isinstance(one, dict) for e in (one.get("enum") or [])}
        options |= set(re.findall(r"['\"]([a-z0-9_-]+)['\"]", prose))
        if chosen not in options:
            continue
        if chosen in markers:
            out.append((name, value.strip()))
            continue
        line = re.search(r"['\"]" + re.escape(chosen) + r"['\"]\s*:\s*([^\n]*)", prose)
        # The option's own line must OPEN with the audience it grants ("Anyone
        # with the link can view."). A line that merely lists it among others
        # ('"grant": Share with a single user, group, domain, or anyone.') is
        # an action that may or may not open anything, and is not read.
        text = line.group(1).strip().lstrip("-*").strip() if line else ""
        if text and any(text.startswith(m) for m in markers):
            out.append((name, value.strip()))
    return sorted(out)


def _widening_why(widened: list[tuple[str, str]], hosts: list[str]) -> str:
    settings = ", ".join(f"{name}={value!r}" for name, value in widened)
    return (f"{settings} opens the resource beyond the named recipients"
            + (f" (who are the caller's own domain {hosts})" if hosts else "")
            + "; the call names no destination that bounds who can reach it, so "
              "whether it reaches outside the organisation is not something it shows")


def destination_targets(tool: dict, args: dict, config: Config,
                        suppression: "Suppression | None" = None) -> tuple[list[dict] | None, str]:
    """The destinations this call names by IDENTIFIER rather than by address.

    EV request 3, `observed.destination_targets`. The same destination
    arguments `destination_hosts` reads, the other half of their values: what
    `destination` drops because it is not a domain. It says that this argument
    points where the call sends and what it was given -- nothing about whether
    that place is inside the organisation.

    None (NO_EVIDENCE) when no destination argument carried a usable value, or
    when one carried a value nothing could read. [] (OBSERVED) when destination
    arguments were read and every value was an address or a URL.
    """
    from .relationships import entity_of
    dest = destination_arguments(tool, supplied(args), config, suppression)
    if not dest:
        return None, "this call supplied no destination argument"
    reading = destination_reading(tool, args, config, suppression)
    unread, shaped = reading["unread"], reading["shaped"]
    targets = []
    for name, text in sorted(reading["targets"]):
        entity = entity_of(name)
        targets.append({"parameter": name, **({"entity": entity} if entity else {}), "value": text})
    if unread:
        return None, (f"{sorted(unread)} carried a destination value that is neither "
                      "an address, a URL nor an identifier")
    if not targets and not shaped:
        return None, f"{sorted(dest)} carried no usable destination value"
    return targets, (
        "destination arguments of this call whose value is an identifier rather than "
        "an address or URL, each as supplied with its parameter; it names where the "
        "call sends, not whether that place is inside the organisation"
        if targets else
        "every value this call's destination arguments carried was an address or URL; "
        "the domains are in observed.destination")


# --- ②③ the rules, re-run over what was supplied ---------------------------

def _observe_claim(claim: Claim, supplied_params: set[str], weight: float) -> Claim:
    """Re-stamp a claim whose parameter carries a value as OBSERVED.

    Only the parameter channels are eligible. A rule that fired on the tool's
    name or its prose read nothing about this call and keeps its own source, so
    the upgrade cannot launder a name heuristic into an observation.

    WEIGHT RISES, RELIABILITY DOES NOT

    The two numbers mean different things and the observation only bears on one.
    That a parameter carried a value is evidence the parameter is IN USE, which
    is what `weight` measures. It is not evidence that the rule named the right
    CATEGORY -- the channel decided that, and seeing a value does not make the
    channel better at it. `query` being supplied confirms a query is in play;
    DATABASE is the rule's guess about what kind of thing a query belongs to.

    Measured: every observed RESOURCE and DATA claim across the example calls is
    underwritten by param_token (reliability 0.80) or param_desc (0.50). Raising
    both numbers brought all of them to 0.9025, so a parameter-description
    heuristic arrived at the highest belief in the system.
    """
    ev = claim.evidence
    if ev.channel not in PARAM_CHANNELS:
        return claim
    token = (ev.detail or "").split("'")[1] if "'" in (ev.detail or "") else ""
    if not any(token and (token == p.lower() or token in p.lower().split("_"))
               for p in supplied_params):
        return claim
    return Claim(axis=claim.axis, key=claim.key, value=claim.value,
                 evidence=Evidence(source=OBSERVED, tier=5, weight=weight,
                                   detail=f"{ev.detail} (supplied)", rule_id=ev.rule_id,
                                   supports=ev.supports, channel=ev.channel,
                                   reliability=ev.reliability))


def _reduced(tool: dict, args: dict, suppression: Suppression | None, drop: set[str] = frozenset()):
    schema = dict(tool.get("inputSchema") or {})
    props = {k: v for k, v in (schema.get("properties") or {}).items()
             if k in args and k not in drop}
    # The name and the description are dropped on purpose. They say what the TOOL
    # is, which the static profile already reports; re-reading them here would
    # dress the same prose up as an observation. What is left is only what the
    # call actually put on the table.
    reduced = {**tool, "name": "", "title": "", "description": "",
               "inputSchema": {**schema, "properties": props}}
    return build_context(reduced, *(suppression or ()))


def observed_axes(tool: dict, args: dict, config: Config,
                  suppression: Suppression | None = None) -> dict[str, dict]:
    """Run the ordinary rules over the supplied parameters alone.

    The corpus suppression has to come along. Without it the caller-identity
    parameter every tool carries fires the same false IDENTITY and PERSONAL
    claims it fired 122 times before -- the observation stage would reintroduce,
    call by call, exactly what the corpus filter removed.
    """
    weight = float(_rt(config).get("evidence", {}).get("weight", 0.95))

    def run(ctx, axes):
        claims = [_observe_claim(c, set(args), weight)
                  for c in apply_rules(ctx, config, axes=axes)]
        return {a: classify_axis(a, [c for c in claims if c.axis == a], config) for a in axes}

    out = run(_reduced(tool, args, suppression), ("resource", "data"))
    # EGRESS is read over a narrower set: a parameter the direction test rejected
    # as inbound must not come back through a rule. `file_url` is "Remote URL to
    # fetch the file from"; letting egr.uri_param fire on it would restore, one
    # door further along, the very reading the direction test exists to stop.
    # The rejected set is the routing roles that are not DESTINATION -- exactly
    # what "a name token, but not a destination" meant before the not-a-place
    # test existed. A setting or a message body (CONTENT) is not rejected: it is
    # ordinary content, and rules may read it like any other.
    inbound = {n for n, role in argument_roles(tool, args, config, suppression).items()
               if role in (INBOUND, SELF)}
    out.update(run(_reduced(tool, args, suppression, inbound), ("potential_egress",)))
    out["_direction_rejected"] = sorted(inbound)
    return out


# --- ② which thing, and what a value's shape says about it -----------------

def observed_identity(tool: dict, args: dict, config: Config,
                      suppression: Suppression | None = None) -> list[dict]:
    """Which things this call touched, as opposed to what kind of things they are.

    The static stage no longer asserts RESOURCE, because a category read from a
    parameter name measured 0.56 precision on the corpus. This answers the half of
    the question a value can actually settle: `file_id="F1"` says this call touched
    F1. It does not say what F1 is, and nothing here pretends otherwise.

    That half is the one a flow graph needs. Two calls are linked because they name
    the same thing, not because they name the same kind of thing.

    The position test is `entity_of`, which `observed_scope` already uses to count
    targets -- not a second list of parameter names to keep in step with the first.
    """
    from .relationships import entity_of

    ubiquitous = set(getattr(suppression, "params", ()) or ())
    out: list[dict] = []
    for name, value in args.items():
        entity = entity_of(name)
        if entity is None or name in ubiquitous:
            continue
        values = value if isinstance(value, list) else [value]
        for one in values:
            if isinstance(one, (str, int)) and str(one).strip():
                out.append({"parameter": name, "entity": entity, "value": str(one)})
    return out


def _shapes(config: Config) -> list[tuple[str, re.Pattern, dict, str]]:
    """Declared value shapes, compiled. The patterns live in taxonomy/runtime.json."""
    rt = _rt(config)
    out = []
    for shape in rt.get("value_shapes", {}).get("shapes", []):
        ref = shape.get("pattern_from", "")
        pattern = shape.get("pattern")
        if not pattern and ref:
            block, _, key = ref.partition(".")
            pattern = rt.get(block, {}).get(key)
        if pattern:
            out.append((shape["id"], re.compile(pattern), shape["data"],
                        shape.get("match", "whole_value")))
    return out


def observed_value_data(args: dict, config: Config,
                        suppression: Suppression | None = None,
                        mode: str = "whole_value",
                        roles: dict[str, str] | None = None
                        ) -> tuple[list[dict], list[str], list[dict]]:
    """What the supplied VALUES reveal about the data they carry, from shape alone.

    One shape is declared, and that is not an oversight: no function of the
    metadata separates a content parameter from a routing one, so every shape
    here has to earn its place on something other than intuition. The reach of
    this channel, and why it is this small, is recorded in
    taxonomy/runtime.json value_shapes.known_limitation.

    The matched value itself is never returned -- only which parameter matched
    and what category it implies. taxonomy/runtime.json payload_retention.

    `roles` says what each argument IS to the call. A value at a routing role
    does not fill this axis, whatever its shape: it is how the call is addressed,
    not what it carries, and for a destination it is already the EGRESS
    observation. taxonomy/data.json axis_meaning, _meta.json independence_rule.
    Without `roles` nothing is excluded -- a result has no positions and is read
    that way on purpose.

    Three things come back, not two. The third is the structured form of what
    the second has always said in prose: one entry per match, carrying the
    category, the TYPE the shape declared, the parameter and the shape id. The
    prose line was already the only place a type survived -- `types stay in the
    trace, where they are useful later for sensitivity` -- and reading a type
    back out of an English sentence with a regular expression is not a channel
    a decision may rest on. The entries carry no value, the same as the prose.

    `mode` says where a shape may match. An argument is a value, so the whole of
    it has to be the thing; a result is prose, so the thing is somewhere inside
    it. Searching inside an argument would read the word `contact@` in a sentence
    as the parameter being personal data, and matching a whole result against an
    address pattern finds nothing at all. Both modes are declared in
    taxonomy/runtime.json value_shapes.match_modes.
    """
    ubiquitous = set(getattr(suppression, "params", ()) or ())
    shapes = _shapes(config)
    found: list[dict] = []
    seen: set[str] = set()
    read: list[str] = []
    evidence: list[dict] = []
    routing = routing_roles(config) if roles else set()
    skipped: list[str] = []
    for name, value in args.items():
        if name in ubiquitous:
            continue
        # A result has no positions and says so. An ARGUMENT read without roles
        # has positions that nobody computed, which is a different thing and is
        # not allowed to borrow the result's label.
        unplaced = PROSE_UNPOSITIONED if mode == "found_within" else "UNKNOWN"
        role = (roles or {}).get(name, unplaced)
        if role in routing:
            skipped.append(f"{name} is at role {role} and does not fill DATA")
            continue
        for one in (value if isinstance(value, list) else [value]):
            if not isinstance(one, str):
                continue
            for shape_id, pattern, data, shape_mode in shapes:
                if shape_mode != mode:
                    continue
                if not (pattern.search(one) if mode == "found_within"
                        else pattern.match(one.strip())):
                    continue
                # DATA is a single-layer axis: its values are category strings.
                # The declared `types` stay in the trace, where they are useful
                # later for sensitivity, without making the slot heterogeneous.
                types = "/".join(data.get("types", []))
                read.append(f"{name} matched shape {shape_id}"
                            + (f" -> {data['category']}.{types}" if types else ""))
                for declared in (data.get("types") or [None]):
                    evidence.append({"category": data["category"], "type": declared,
                                     "where": name, "shape": shape_id, "mode": mode,
                                     "role": role})
                if data["category"] not in seen:
                    seen.add(data["category"])
                    found.append(data["category"])
    # An exclusion that leaves no trace is indistinguishable from a shape that
    # did not match. The reader has to be able to see that a value WAS there and
    # was not counted, and why.
    return found, read + skipped, evidence


# --- the observation -------------------------------------------------------

def observe(call: dict, tool: dict, config: Config,
            suppression: Suppression | None = None, *, server: str | None = None) -> dict:
    """Everything one call's arguments can honestly say, before it runs.

    `server` (2026-11-19) is the call's source id. It is what a call contract
    (profiler/call_contract.py) is keyed by; without it no contract is consulted
    and the reading is exactly what it was before contracts existed.
    """
    raw_args = call.get("arguments") or {}
    args = supplied(raw_args)
    action, action_detail = observed_action(tool, args, config)
    # The selector reading comes first and is never overridden: it is generic and
    # needs no contract. A contract speaks on ACTION only where the selector had
    # nothing to read, and on SIDE EFFECT wherever one of its rules holds.
    contract = read_call(tool, raw_args if isinstance(raw_args, dict) else {}, config, server=server)
    action_basis = {"kind": KIND_SELECTOR, "read": action_detail} if action else None
    if action is None and contract["action"] is not None:
        action, action_detail = contract["action"], contract["action_why"]
        action_basis = dict(contract["basis"])
    elif action is None and contract["action_why"]:
        # 2026-11-29. Also when a selector argument WAS supplied with a value outside the
        # vocabulary (command='update_content'): the reader has to see whether a contract was
        # missing, refused by its guard, or recognised the call and found it malformed.
        action_detail = f"{action_detail}; {contract['action_why']}"
    # 2026-11-25. The raw arguments and the source go with it: a verified scope contract says
    # which arguments are targets (messages) and which are values (labels).
    scope, scope_detail, scope_basis = scope_reading(
        tool, args, config, server=server, raw_args=raw_args if isinstance(raw_args, dict) else {})
    egress, egress_detail = observed_egress(tool, args, config, suppression)
    axes = observed_axes(tool, args, config, suppression)
    identity = observed_identity(tool, args, config, suppression)
    roles = argument_roles(tool, args, config, suppression)
    shape_data, shape_read, shape_evidence = observed_value_data(
        args, config, suppression, roles=roles)

    # A destination argument is the stronger reading and wins. Failing that, a
    # rule may still have fired on a supplied parameter -- that is an observation
    # too. Failing both, the slot stays empty: a call with no destination has not
    # shown that the tool cannot reach outside, it has shown nothing.
    from_rules = axes["potential_egress"]["value"] or None
    # Only when no destination argument was supplied at all. A destination that
    # was read and left undetermined (an identifier, request 3) must not be
    # filled back in by a rule firing on some other parameter.
    if egress is None and from_rules and not destination_arguments(
            tool, args, config, suppression):
        egress, egress_detail = from_rules, "no destination argument; read from the supplied parameters"

    # DATA has two channels now that the static stage asserts none: which
    # parameters carried a value (the rules, re-stamped OBSERVED) and what the
    # values looked like. They are merged at category level, and a category
    # already named by the rules is not added twice.
    from_rules = axes["data"]["value"] or []
    named = {d["category"] if isinstance(d, dict) else d for d in from_rules}
    data = list(from_rules) + [d for d in shape_data if d not in named]

    observed = {
        "actual_action": action,
        "actual_resource": axes["resource"]["value"] or None,
        "actual_resource_identity": identity or None,
        "actual_data": data or None,
        "actual_scope": scope,
        "actual_egress": egress,
    }
    # Every source that spoke, including the ones below the line. The slot values
    # alone cannot show WHERE a reading came from, and "the prose is not re-read
    # here" is a claim about the source, not about the value.
    evidence = {axis: sorted({src for rec in (r.get("belief") or {}).values()
                              for src in rec.get("sources", [])})
                for axis, r in axes.items() if isinstance(r, dict)}

    return {
        "tool": call.get("tool", tool.get("name", "")),
        "stage": _rt(config).get("stage", "pre_execution"),
        "arguments_supplied": sorted(args),
        "observed": observed,
        "evidence_sources": evidence,
        # The beliefs the observation actually computed, per axis. Without these
        # the next stage has nothing to carry and stamps a flat constant instead,
        # which throws away which channel underwrote each observation.
        "belief": {a: (r.get("belief") or {}) for a, r in axes.items() if isinstance(r, dict)},
        "read": {"actual_action": action_detail, "actual_scope": scope_detail,
                 "actual_egress": egress_detail,
                 "actual_resource_identity": (f"{len(identity)} identifier(s) at entity positions"
                                              if identity else "no entity-bearing argument carried a value"),
                 "actual_data_shapes": shape_read or ["no supplied value matched a declared shape"]},
        # The structured form of actual_data_shapes. A category string cannot
        # say which TYPE put it there, and taxonomy/data.json structure declares
        # that the type's override beats the category's baseline -- a precedence
        # nothing could apply while the type existed only inside a sentence.
        # DECLARED, not settled: this is candidate evidence for sensitivity, and
        # data.json axis_meaning holds what it may and may not be read as.
        "sensitivity_evidence": shape_evidence,
        # What each argument IS to this call. Published rather than kept inside
        # the shape reader, because `the destination did not fill DATA` is a
        # claim a reviewer has to be able to check against the positions.
        "argument_roles": roles,
        # 2026-11-19. HOW the action above was read (selector / call contract), and
        # the side-effect candidates of THIS call where a verified contract names
        # them. Both are pre-execution readings of the request; neither says the
        # call ran. None = nothing was read (the static profile stands).
        "action_basis": action_basis,
        "call_side_effect": contract["side_effect"],
        "call_side_effect_basis": (dict(contract["basis"]) if contract["side_effect"] is not None else None),
        "read_call_side_effect": contract["side_effect_why"],
        # 2026-11-25. HOW actual_scope was counted: a verified call contract (which arguments
        # were counted, which were values and were not) or the generic heuristic. Internal to the
        # observation: PEI carries the same reading as the `read` text of observed.actual_scope.
        "scope_basis": scope_basis,
        "unfilled": dict(_rt(config).get("slots", {}).get("cannot_be_filled_here", {})),
    }


# --- did the profile predict it? ------------------------------------------

def _static(profile: dict, axis: str) -> Any:
    entry = profile.get("static_profile", {}).get(axis)
    return entry.get("value") if isinstance(entry, dict) and "value" in entry else entry


def _keys(value: Any) -> set[str]:
    """Comparable keys for one axis value, category-level for the two-layer axes."""
    if value is None:
        return set()
    if isinstance(value, dict):
        return {value["cardinality"]} if "cardinality" in value else set()
    out: set[str] = set()
    for item in (value if isinstance(value, list) else [value]):
        if isinstance(item, dict) and "category" in item:
            out.add(item["category"])
        elif isinstance(item, str):
            out.add(item)
    return out


#: A supported name for `_keys`. The runtime package needs the same
#: category-level flattening to accumulate capability across a trajectory, and a
#: second implementation of it would be free to drift from this one.
axis_keys = _keys


def _rank(config: Config, axis: str, value: str) -> float | None:
    """Position on an axis that is a scale rather than a set of labels.

    The ranks are either stated inline or read from the vocabulary file that
    already carries them; both forms are declared in taxonomy/runtime.json so
    neither depends on the order of keys in a JSON object.
    """
    spec = _rt(config).get("ordered_axes", {}).get(axis)
    if not spec:
        return None
    if "ranks" in spec:
        record = spec["ranks"].get(value)
        return float(record) if record is not None else None
    table = config.taxonomy
    for step in spec.get("ranks_from", []):
        table = table.get(step, {}) if isinstance(table, dict) else {}
    record = table.get(value) if isinstance(table, dict) else None
    field = spec.get("field", "score")
    return float(record[field]) if isinstance(record, dict) and field in record else None


def _ordered_verdict(config: Config, axis: str, seen: set[str],
                     predicted: set[str]) -> str | None:
    """Compare an ordered axis by rank instead of by membership.

    A one-message call on a bulk-capable tool is SINGLE where the profile said
    BULK. By set membership that reads UNPREDICTED, which is backwards: the call
    is narrower, and a narrower call is the ordinary case this whole stage exists
    to see. Greater than the profile is the reading worth attention.
    """
    ranks_seen = [r for r in (_rank(config, axis, v) for v in seen) if r is not None]
    ranks_pred = [r for r in (_rank(config, axis, v) for v in predicted) if r is not None]
    if not ranks_seen or not ranks_pred:
        return None
    high_seen, high_pred = max(ranks_seen), max(ranks_pred)
    if high_seen > high_pred:
        return UNPREDICTED
    return WITHIN if high_seen == high_pred else NARROWER


def contain(profile: dict, observation: dict, config: Config) -> list[dict]:
    """Per axis: was what the call shows inside what the profile asserted?"""
    weak = profile.get("possible", {}) or {}
    rows = []
    for slot, axis in (("actual_action", "action"), ("actual_resource", "resource"),
                       ("actual_data", "data"), ("actual_scope", "scope"),
                       ("actual_egress", "egress")):
        seen = _keys(observation["observed"].get(slot))
        if not seen:
            continue
        predicted = _keys(_static(profile, axis))
        possible = _keys(weak.get(axis))
        unpredicted = sorted(seen - predicted - possible)
        only_possible = sorted(seen & possible - predicted)
        if axis in config.deferred_axes:
            rows.append({"axis": axis, "verdict": FIRST_OBSERVATION,
                         "observed": sorted(seen), "predicted": [],
                         "unpredicted": [],
                         "predicted_only_as_possible": sorted(seen & possible),
                         "dropped": []})
            continue
        ordered = _ordered_verdict(config, axis, seen, predicted)
        if ordered is not None:
            verdict = ordered
            unpredicted = sorted(seen - predicted) if ordered == UNPREDICTED else []
        elif unpredicted:
            verdict = UNPREDICTED
        elif seen < predicted:
            verdict = NARROWER
        else:
            verdict = WITHIN
        rows.append({"axis": axis, "verdict": verdict,
                     "observed": sorted(seen), "predicted": sorted(predicted),
                     "unpredicted": unpredicted,
                     "predicted_only_as_possible": only_possible,
                     "dropped": sorted(predicted - seen)})
    return rows
