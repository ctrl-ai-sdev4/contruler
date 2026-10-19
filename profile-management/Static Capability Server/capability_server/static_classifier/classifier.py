"""Assemble one tool's Capability Static Profile from its MCP metadata.

    metadata
      -> context          normalize into the six vocabulary sets
      -> rule_engine      keyword evidence
      -> schema_analyzer  structural evidence
      -> scope_enricher   vendor permission declaration
      -> classify ACTION  (first: the fallback table keys off it)
      -> derivation       defaults for servers that declare no scopes
      -> classify rest    Dempster-Shafer over candidate frames
      -> impact           which security dimensions are in play (kind, not size)

The output carries labels only. Everything the classifier believed while
choosing them is available separately, so the readable file stays readable and
the dynamic stage still gets the numbers it needs to weight an edge.
"""

from __future__ import annotations

import copy

from dataclasses import dataclass
from typing import Any, Sequence

from . import derivation, impact, relationships, rule_engine, schema_analyzer, scope_enricher
from .classify import classify_axis, set_valued_axes
from .context import (MatchContext, build_context, corpus_suppression, scope_keys)
from .loader import Config, default_config
from .models import AXES, Claim, empty_runtime_profile

RULE_AXES = ("action", "resource", "data", "potential_egress", "side_effect")

# The readable output names the axes plainly: no circled numerals, no scores.
AXIS_LABELS = {
    "action": "action",
    "resource": "resource",
    "data": "data",
    "scope": "scope",
    "side_effect": "side_effect",
    "potential_egress": "egress",
    "required_capability": "privilege",
    "potential_impact": "impact",
}


@dataclass
class _Field:
    """Minimal stand-in so the impact module can read a classified axis."""

    axis: str
    value: Any
    confidence: float = 0.0


def collect_claims(ctx: MatchContext, config: Config,
                   drop_sources: frozenset[str] = frozenset()) -> list[Claim]:
    """Every claim the three analyzers make about this tool.

    `drop_sources` classifies the tool as if one evidence source had not spoken
    -- the ablation the layout of taxonomy-versus-rules was designed to make
    possible. Its use is measurement, not production: dropping VENDOR_DECLARED
    and comparing what is left against what the vendor declared is the only
    cross-check available while no hand-labelled answer key exists.
    """
    claims = [
        *rule_engine.apply_rules(ctx, config, axes=RULE_AXES),
        *schema_analyzer.analyze(ctx, config),
        *scope_enricher.enrich(ctx, config),
    ]
    if drop_sources:
        claims = [c for c in claims if c.evidence.source not in drop_sources]
    return claims


def _scope_value(result: dict) -> dict:
    """SCOPE reports cardinality; boundary needs the real account, so it stays empty."""
    return {"cardinality": result["value"], "boundary": None}


def _apply_default(axis: str, result: dict, derived: list, config: Config) -> None:
    """Fall back to the ACTION-derived default when nothing was observed.

    The derivation table is not evidence, it is what to assume in the absence of
    evidence, so it must not be able to out-argue an observation and must not be
    silently dropped when it is all we have. Treated as ordinary evidence it is
    discounted to roughly 0.12 and never clears the assertion threshold, which
    left every scope-less server with an empty SIDE EFFECT and PRIVILEGE axis --
    the two axes the table exists to cover.

    So it is applied here instead: only when the axis came out UNKNOWN, and
    marked DEFAULT so a consumer can tell an assumption from an observation.
    """
    if result["value"] not in (None, [], {}) or result["resolution"] != "UNKNOWN":
        return
    if result.get("possible"):
        # `resolution` is UNKNOWN whenever `value` is empty -- INCLUDING when a
        # candidate cleared assert_threshold and merely fell short of the
        # confident line. The default then replaced a real reading with an
        # ACTION-derived assumption, deleted the reading out of `possible`, and
        # attached a note saying no evidence spoke to the axis. A tool whose
        # description says it writes an ACL permission entry came out
        # `config_change: NONE` with an explicit claim that nothing was observed:
        # an absent value presented as safe, and the observation destroyed rather
        # than deferred.
        return
    mine = [c for c in derived if c.axis == axis]
    if not mine:
        return
    best = max(mine, key=lambda c: c.evidence.weight)
    # A COPY. `best.value` is a table entry inside the lru_cached Config, and
    # putting it straight into a profile made every profile that took the same
    # default share one object with `rules/derivation.json`. A caller touching
    # one profile's side_effect rewrote the rule table and every later
    # classification in the process.
    chosen = copy.deepcopy(best.value)
    result["value"] = [chosen] if axis in set_valued_axes(config) else chosen
    result["resolution"] = "DEFAULT"
    # The weak candidates were the reason the axis came out empty. Once the
    # assumption fills it, leaving them under `possible` would present the same
    # value as both an assumption and a weak contender.
    result["possible"] = []
    result["note"] = ("assumed from the ACTION category because no evidence spoke to this "
                      "axis; not an observation")


def _key(entry: Any) -> str:
    """Stable identity for a candidate, which may be a dict on a two-layer axis."""
    import json as _json
    return _json.dumps(entry, sort_keys=True, default=str)


def _defer(result: dict, reason: str) -> None:
    """Withhold the assertion on an axis this stage is not permitted to fill.

    Nothing is discarded. What the metadata suggested moves into `possible[]`
    alongside the candidates that were already weak, and the axis reports an
    empty value. The distinction that matters downstream is that this empty is
    a slot waiting for a value, not a slot with nothing in it -- which is what
    `fill_state` carries.
    """
    asserted = result["value"]
    if asserted in (None, [], {}):
        asserted = []
    elif not isinstance(asserted, list):
        asserted = [asserted]
    merged = list(result.get("possible") or [])
    # On a two-layer axis the same category can arrive twice: once asserted with
    # no type that cleared the line, and once as a weak candidate carrying types.
    # Listing both would report FILE twice, so they are folded into one entry and
    # the types are unioned.
    by_category = {e["category"]: e for e in merged
                   if isinstance(e, dict) and "category" in e}
    seen = {_key(e) for e in merged}
    for entry in asserted:
        if isinstance(entry, dict) and entry.get("category") in by_category:
            target = by_category[entry["category"]]
            target["types"] = sorted(set(target.get("types") or [])
                                     | set(entry.get("types") or []))
            continue
        if _key(entry) not in seen:
            merged.append(entry)
            seen.add(_key(entry))
            if isinstance(entry, dict) and "category" in entry:
                by_category[entry["category"]] = entry
    result["value"] = []
    result["possible"] = merged
    result["resolution"] = "DEFERRED"
    result["note"] = reason


def _fill_state(axis: str, result: dict, config: Config) -> str:
    """Which of the five fill states this axis is in. Vocabulary lives in _meta."""
    if axis in config.not_produced_here or axis in config.deferred_axes:
        return "DEFERRED"
    if result.get("resolution") == "DEFAULT":
        return "ASSUMED"
    if result["value"] not in (None, [], {}):
        return "ASSERTED"
    return "BELOW_THRESHOLD" if result.get("possible") else "NO_EVIDENCE"


def classify_tool(tool: dict, config: Config | None = None,
                  namespace: str | None = None,
                  suppress_params: frozenset[str] = frozenset(),
                  suppress_description: frozenset[str] = frozenset(),
                  suppress_annotations: frozenset[str] = frozenset(),
                  drop_sources: frozenset[str] = frozenset(),
                  suppress_param_descriptions: frozenset[str] = frozenset()) -> dict:
    """Classify one MCP tool. Returns both output forms in one structure."""
    config = config or default_config()
    ctx = build_context(tool, suppress_params, suppress_description, suppress_annotations,
                        suppress_param_descriptions, scope_keys(config))
    claims = collect_claims(ctx, config, drop_sources)

    # ACTION first: the no-scope fallback table is keyed on its category.
    results = {"action": classify_axis("action", [c for c in claims if c.axis == "action"], config)}
    action_field = _Field("action", results["action"]["value"])
    claims = claims + derivation.derive(action_field, config)


    derived = derivation.derive(action_field, config)
    for axis in AXES:
        if axis in ("action", "potential_impact"):
            continue
        results[axis] = classify_axis(axis, [c for c in claims if c.axis == axis], config)
        _apply_default(axis, results[axis], derived, config)

    # RESOURCE and DATA are recorded, not asserted. The identity of the thing a
    # call acts on is in the argument value, which does not exist yet.
    for axis, reason in config.deferred_axes.items():
        if axis in results:
            _defer(results[axis], reason)

    # IMPACT is not produced here at all. It was computed from the other axes and
    # came out filled on every tool in the corpus, 81 of them the same fallback
    # value -- an axis that is never empty is not measuring anything. It belongs
    # to the final-weight stage, as a consequence of what a flow reached.
    results["potential_impact"] = {
        "value": {"type": [], "level": None},
        "possible": [],
        "resolution": "DEFERRED",
        "belief": {},
        "ignorance": round(max(r["ignorance"] for r in results.values()), 4),
        "asserted": [],
        "note": config.not_produced_here["potential_impact"],
    }

    # --- readable form: labels only ---
    profile = {}
    possible: dict[str, Any] = {}
    fill_state: dict[str, str] = {}
    for axis in AXES:
        label = AXIS_LABELS[axis]
        profile[label] = (_scope_value(results[axis]) if axis == "scope"
                          else results[axis]["value"])
        weak = results[axis].get("possible")
        if weak:
            possible[label] = weak
        fill_state[label] = _fill_state(axis, results[axis], config)

    # --- belief form: the same labels plus what stands behind them ---
    detail = {}
    for axis in AXES:
        r = results[axis]
        detail[AXIS_LABELS[axis]] = {
            "value": profile[AXIS_LABELS[axis]],
            **({"possible": r["possible"]} if r.get("possible") else {}),
            "resolution": r["resolution"],
            "fill_state": fill_state[AXIS_LABELS[axis]],
            "ignorance": r["ignorance"],
            "belief": r["belief"],
            **({"note": r["note"]} if r.get("note") else {}),
        }

    return {
        "tool": tool.get("name", ""),
        # Provenance. `server` is GIVEN -- a collector writes it, or the CLI supplies
        # it -- and is the other half of a tool's identity, because a tool name is
        # unique only within one server: github and gitlab share eight of them, and
        # keying profiles by name alone silently dropped eight of 104. `None` means
        # not given, never "no server", so a corpus without it stays one anonymous
        # group and behaves exactly as before.
        "server": tool.get("_server"),
        # `service` is a LABEL, inferred, and deliberately not part of the identity:
        # an inferred key is unstable, which infer_namespace already demonstrates by
        # giving one tool `gmail.message` on one corpus and `message` on another.
        **({"service": tool["_service"]} if tool.get("_service") else {}),
        "static_profile": profile,
        "possible": possible,
        "fill_state": fill_state,
        "detail": detail,
        "relationships": relationships.analyze(ctx, action_field, namespace),
        "runtime_profile": empty_runtime_profile(),
        "unmapped_scopes": scope_enricher.unmapped_scopes(ctx, config),
    }


def classify_tools(tools: Sequence[dict], config: Config | None = None,
                   namespace: str | None = None,
                   drop_sources: frozenset[str] = frozenset(),
                   server: str | None = None) -> list[dict]:
    """Classify a corpus.

    `server` names the MCP server when the tools do not carry `_server` themselves,
    which is how a single-server metadata file gets an identity without one being
    inferred from its filename. Tools that do carry `_server` keep theirs.
    """
    config = config or default_config()
    if server is not None:
        tools = [{**t, "_server": t.get("_server", server)} for t in tools]
    if namespace is None:
        namespace = relationships.infer_namespace([t.get("name", "") for t in tools])
    sup = corpus_suppression(tools)
    return [classify_tool(t, config, namespace, sup.params, sup.description,
                          sup.annotations, drop_sources, sup.param_descriptions)
            for t in tools]


def identity(entry: dict) -> tuple[str | None, str]:
    """A tool's key: the server it came from and its name.

    Everything that looks a profile up must use this rather than the name. The
    name alone is unique only within one server -- `create_branch` exists on both
    github and gitlab with different classifications -- so `{p["tool"]: p}` kept
    whichever came last and answered with the wrong profile, silently.
    """
    # A profile entry carries `server`; raw tools/list metadata carries `_server`,
    # which is where a collector writes it. Both are the same fact.
    return (entry.get("server") or entry.get("_server"),
            entry.get("tool") or entry.get("name") or "")


class AmbiguousTool(LookupError):
    """A tool name that more than one connected server publishes."""


def resolve(entries: Sequence[dict], name: str, server: str | None = None) -> dict:
    """Find the entry for one call.

    A call record names a tool and, when the client recorded it, the server it was
    sent to. With the server it is an exact lookup. Without it the name is resolved
    only when it is unambiguous, and an ambiguous one RAISES rather than picking a
    side: `create_branch` exists on github with no asserted ACTION and on gitlab
    with CREATE, and answering with either is answering the wrong question. A loud
    failure is the point -- keying by name alone used to answer silently.
    """
    if server is not None:
        for e in entries:
            if identity(e) == (server, name):
                return e
        raise LookupError(f"no tool {name!r} on server {server!r}")
    hits = [e for e in entries if (e.get("tool") or e.get("name")) == name]
    if not hits:
        raise LookupError(f"no tool named {name!r}")
    if len(hits) > 1:
        servers = sorted(str(e.get("server")) for e in hits)
        raise AmbiguousTool(
            f"{name!r} is published by {len(hits)} servers ({', '.join(servers)}); "
            f"the call record must say which one it was sent to")
    return hits[0]


def by_identity(entries: Sequence[dict]) -> dict[tuple[str | None, str], dict]:
    """Index entries by `identity`, refusing to lose one to a collision."""
    out: dict[tuple[str | None, str], dict] = {}
    for e in entries:
        key = identity(e)
        if key in out:
            raise ValueError(f"two entries share the identity {key!r}: a server must "
                             f"not publish one tool name twice")
        out[key] = e
    return out


def readable(results: Sequence[dict]) -> list[dict]:
    """The file a person reads: tool name, then one entry per axis.

    `possible` appears only when an axis has a candidate the evidence supports
    but weakly. Dropping those would hide a classification the evidence does
    support; listing them beside the well-supported ones would overstate them.
    """
    out = []
    for r in results:
        entry = {"tool": r["tool"], "server": r.get("server")}
        if r.get("service"):
            entry["service"] = r["service"]
        entry["static_profile"] = r["static_profile"]
        if r.get("possible"):
            entry["possible"] = r["possible"]
        entry["fill_state"] = r["fill_state"]
        out.append(entry)
    return out


def with_belief(results: Sequence[dict]) -> list[dict]:
    """The file the dynamic stage reads: the same labels plus [Bel, Pl] and ignorance."""
    return [{"tool": r["tool"],
             "server": r.get("server"),
             **({"service": r["service"]} if r.get("service") else {}),
             "static_profile": r["detail"],
             "relationships": r["relationships"],
             "runtime_profile": r["runtime_profile"]} for r in results]


def document(entries: Sequence[dict]) -> dict:
    """Wrap the entries in an envelope that says what they are a classification OF.

    A bare array cannot answer "which server is this?", so a reader of one of these
    files had to know already, and two files from different servers were
    indistinguishable once opened. The envelope carries the identity that the
    entries are keyed on, plus the inferred service labels, which are descriptive
    only.
    """
    servers = sorted({e.get("server") for e in entries if e.get("server")})
    services = sorted({e["service"] for e in entries if e.get("service")})
    source: dict[str, Any] = {
        "server": servers[0] if len(servers) == 1 else (servers or None),
        "tools": len(entries),
    }
    if services:
        source["services"] = services
    return {"source": source, "tools": list(entries)}
