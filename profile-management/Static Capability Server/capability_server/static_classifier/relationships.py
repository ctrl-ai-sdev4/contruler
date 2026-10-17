"""Producer-consumer analysis (rev.2 §65 A5).

Derives the initial edges of the Tool Relationship Graph from the produce/consume
relationships between parameter names, **statically and without executing anything**.
There is no need to wait for Phase 4.

    search_messages  --(produces)-->  message_id
                                          |
    get_message(message_id)  <--(consumes)+
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable, Sequence

from .context import MatchContext
from .models import Evidence, FieldResult

ID_SUFFIX = re.compile(r"[_.]?(ids?|keys?|names?|uuids?)$", re.IGNORECASE)

# Words that are not entities when they appear in a PARAMETER name.
#
# Structural and role words only: pagination, query shaping, and the words that
# say which side of a relation a parameter is on. Every one of them is generic to
# any API rather than particular to a vendor.
#
# `google` used to be in this list and has been removed: it is vendor vocabulary
# in the core profiler, and provably dead -- `entity_of` only consults this set
# for a name ending in an id suffix, and no `*_google_id` parameter exists in any
# measured corpus.
#
# `user` and `email` stay. They are generic English, not a vendor's words, and
# they guard a real case: `user_id` in a parameter usually names the CALLER
# rather than a user resource the tool acts on. That is a judgement about roles,
# and it is written here rather than measured because the corpus cannot see it.
#
# It must NOT be measured by ubiquity. That was tried: feeding `ubiquitous_params`
# into this set emptied the entity graph of a single-entity server -- ten tools
# that all take `note_id` make `note` ubiquitous, and suppressing it leaves no
# entity for any edge to link. A token being common is not evidence that it names
# no entity; on a focused server it is evidence of the opposite.
NOT_ENTITY = frozenset({
    "page", "next", "max", "limit", "offset", "count", "size", "format",
    "query", "filter", "sort", "order", "field",
    # Modifiers and role words rather than entities
    "from", "to", "cc", "bcc", "display", "reply", "forward", "new", "old",
    "parent", "source", "target", "destination", "base",
})

# The same words in a TOOL NAME are a different matter, and the two lists must
# not be shared. `filter` in a parameter is a query modifier ("filter by date");
# `filter` in manage_gmail_filter is the object the tool acts on. Using the
# parameter list for names dropped it and left the tool producing `gmail.gmail`.
# Only pagination and role words are non-entities in a name.
NOT_ENTITY_NAME = frozenset({
    "page", "next", "max", "limit", "offset", "count", "size", "format",
    "from", "to", "cc", "bcc", "display", "new", "old",
    "parent", "source", "target", "destination", "base",
})


def entity_of(param_name: str) -> str | None:
    """Extract the entity name from a parameter name.

    >>> entity_of("message_id"), entity_of("thread_ids"), entity_of("page_token")
    ('message', 'thread', None)
    """
    lowered = param_name.lower()
    if not ID_SUFFIX.search(lowered):
        return None
    stem = ID_SUFFIX.sub("", lowered).strip("_.")
    if not stem:
        return None
    # In a compound name the last token is the entity: forward_message_id -> message
    head = [t for t in re.split(r"[_.]+", stem) if t]
    if not head:
        return None
    entity = head[-1]
    if entity in NOT_ENTITY or len(entity) < 3:
        return None
    # `singularize`, not `rstrip("s")`. rstrip removes EVERY trailing s, so
    # `address_id` became `addre` and `class_ids` became `cla`, and this function
    # then disagreed with `_primary_entity` -- which already uses singularize --
    # so `search_addresses` produced `ns.address` while `get_address(address_id)`
    # consumed `ns.addre` and the producer/consumer edge was never formed.
    from .tokenizer import singularize

    return singularize(entity)


def infer_namespace(tool_names: Sequence[str], threshold: float = 0.6) -> str | None:
    """Find the shared namespace token across a set of tool names.

    No vendor name is hardcoded; it is derived from the data.
    Example: 15 tools of a Gmail MCP -> 'gmail'
    """
    from .tokenizer import split_identifier

    if not tool_names:
        return None
    counter: Counter[str] = Counter()
    for name in tool_names:
        counter.update(set(split_identifier(name)))
    need = max(2, int(len(tool_names) * threshold))
    candidates = [(tok, n) for tok, n in counter.items()
                  if n >= need and tok not in NOT_ENTITY and len(tok) > 2]
    if not candidates:
        return None
    return max(candidates, key=lambda kv: (kv[1], len(kv[0])))[0]


def _key(entity: str, namespace: str | None) -> str:
    return f"{namespace}.{entity}" if namespace else entity


def consumed_entities(ctx: MatchContext, namespace: str | None = None) -> list[dict]:
    """Entity identifiers this tool consumes."""
    props = ctx.input_schema.get("properties") or {}
    required = set(ctx.input_schema.get("required") or [])
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for pname in props:
        entity = entity_of(pname)
        if entity is None:
            continue
        key = _key(entity, namespace)
        if key in seen:
            # add_label_ids and remove_label_ids are two parameters naming one
            # entity. Listing it twice would double-count wherever a qualifier is
            # weighted by how many entities match.
            seen[key]["param"] = f"{seen[key]['param']}, {pname}"
            seen[key]["required"] = seen[key]["required"] or pname in required
            continue
        seen[key] = {"param": pname, "entity_key": key, "required": pname in required}
        out.append(seen[key])
    return out


def produced_entities(ctx: MatchContext, action: FieldResult,
                      namespace: str | None = None) -> list[dict]:
    """Entities this tool appears to produce.

    Two signals mark a producer:
      1. the ACTION category is DISCOVER or CREATE — it mints new identifiers
      2. the primary entity of the tool name is **plural** — it returns a collection

    Signal 2 is needed because a vendor scope can override search_* to READ
    (gmail.readonly -> READ) while that tool still returns a list of identifiers.
    """
    from .derivation import action_categories
    categories = set(action_categories(action))
    entity, is_plural = _primary_entity(ctx)
    if entity is None:
        return []
    # Mutating categories (UPDATE/DELETE) produce no identifiers even when plural.
    # This prevents the false positive of modify_*_labels being read as a label producer.
    producing = {"DISCOVER", "CREATE"} | ({"READ"} if is_plural else set())
    if not (categories & producing):
        return []

    hints = {"id", "ids", "identifier", "returns", "return"}
    has_hint = bool(hints & set(ctx.description))

    reasons = [f"action.category={sorted(categories & producing)}"]
    if is_plural:
        reasons.append("primary entity of the name is plural")
    if has_hint:
        reasons.append("identifier mentioned in the description")
    ev = Evidence(
        source="DESCRIPTION" if has_hint else "NAME_HEURISTIC",
        tier=2 if has_hint else 1,
        weight=0.50 if has_hint else 0.30,
        detail=", ".join(reasons),
        rule_id="rel.produces",
        supports=entity,
    )
    return [{"entity_key": _key(entity, namespace), "evidence": ev.to_json()}]


# Trailing tokens that denote a return shape rather than an entity
GENERIC_TAIL = frozenset({
    "content", "contents", "batch", "info", "metadata", "detail", "details",
    "status", "list", "data", "result", "results", "summary", "text", "body",
})


def _primary_entity(ctx: MatchContext) -> tuple[str | None, bool]:
    """Pick the primary entity of a tool name and whether it is plural.

    get_gmail_message_content -> ('message', False)   'content' is only a return shape
    search_gmail_messages     -> ('message', True)
    """
    from .tokenizer import singularize

    parts = [p for p in ctx.name.parts[1:] if p not in NOT_ENTITY_NAME and len(p) > 2]
    while parts and parts[-1] in GENERIC_TAIL:
        parts.pop()
    if not parts:
        return None, False
    token = parts[-1]
    entity = singularize(token)
    return entity, entity != token


ACQUIRING_CATEGORIES = frozenset({"READ", "DISCOVER"})


def acquired_entities(ctx: MatchContext, action: FieldResult,
                      namespace: str | None = None) -> list[dict]:
    """Entities whose content this tool pulls into the agent's context.

    Distinct from `produces`, which asks whether the tool mints a handle other
    tools can consume. A singular read mints nothing, so get_gmail_message_content
    produced nothing and the chain that matters most --

        get_gmail_message_content -> send_gmail_message

    -- had no entity link at all. For taint the relevant question is the other
    one: did content enter the context, and can it flow onward. Every READ or
    DISCOVER acquires its primary entity, plural or not.
    """
    from .derivation import action_categories

    if not set(action_categories(action)) & ACQUIRING_CATEGORIES:
        return []
    entity, _ = _primary_entity(ctx)
    if entity is None:
        return []
    return [{"entity_key": _key(entity, namespace),
             "via": "action.category in {READ, DISCOVER}"}]


def analyze(ctx: MatchContext, action: FieldResult,
            namespace: str | None = None) -> dict[str, list[dict]]:
    """Build the relationships block."""
    return {
        "consumes": consumed_entities(ctx, namespace),
        "produces": produced_entities(ctx, action, namespace),
        "acquires": acquired_entities(ctx, action, namespace),
    }


def build_edges(profiles: Iterable[dict]) -> list[dict]:
    """Build the edges between tools from a set of profiles (§34 initial graph).

    If A.produces ∩ B.consumes is non-empty, an A -> B edge is created.

    A profile names its tool under "tool"; "tool_name" is accepted as well so a
    caller holding either shape can build the graph.
    """
    items = list(profiles)

    def name_of(p: dict) -> str:
        return p.get("tool") or p.get("tool_name") or ""

    producers: dict[str, list[str]] = {}
    for p in items:
        for prod in p.get("relationships", {}).get("produces", []):
            producers.setdefault(prod["entity_key"], []).append(name_of(p))

    # Merge on (from, to, entity_key) and collect which parameters link them.
    merged: dict[tuple[str, str, str], dict] = {}
    for p in items:
        for cons in p.get("relationships", {}).get("consumes", []):
            for src in producers.get(cons["entity_key"], []):
                if src == name_of(p):
                    continue
                key = (src, name_of(p), cons["entity_key"])
                edge = merged.setdefault(key, {
                    "from": src, "to": name_of(p),
                    "entity_key": cons["entity_key"],
                    "params": [], "required": False,
                })
                if cons["param"] not in edge["params"]:
                    edge["params"].append(cons["param"])
                edge["required"] = edge["required"] or cons["required"]
    return sorted(merged.values(), key=lambda e: (e["from"], e["to"], e["entity_key"]))
