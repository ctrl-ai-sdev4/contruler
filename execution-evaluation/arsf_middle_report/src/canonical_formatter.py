"""The human-readable half of 01..13. Fewer values, never different ones.

A RENDERER, NOT A SECOND SOURCE. Everything printed here is read out of the
artifact dict that `artifact_views` already built and `decision_boundary`
already checked. Nothing is recomputed, rounded differently, or summarised into
a word the JSON does not also contain.

WHERE IT DELIBERATELY SAYS LESS. A terminal cannot hold 61 evidence fields per
call, so some sections print a count and name where the rest is. A count is
never printed in place of a value the reader is being asked to judge -- that is
the mistake artifact 07 exists to correct.
"""

from __future__ import annotations

import json
import textwrap
from typing import Any

WIDTH = 78


# ------------------------------------------------------------------ helpers
def _rule(ch: str = "=") -> str:
    return ch * WIDTH


def _head(data: dict) -> list[str]:
    p = data["produced_by"]
    return [
        _rule(),
        "ARTIFACT %s  %s" % (data["artifact"], data["title"]),
        _rule(),
        "core        %s" % p["core"],
        "root        %s" % p["core_root"],
        "server      %s   mode %s   catalogue %s tools"
        % (p["server"], p["mode"], p["catalogue_size"]),
        "pre/post    %s" % p["api"]["pre_execution"],
        "            %s" % p["api"]["post_execution"],
        "not called  %s" % ", ".join(p["api"]["not_called"]),
        "",
    ]


def _wrap(text: str, indent: str = "  ", width: int = WIDTH) -> list[str]:
    return textwrap.wrap(str(text), width=width, initial_indent=indent,
                         subsequent_indent=indent) or [indent]


def _notes(data: dict) -> list[str]:
    if not data.get("semantics"):
        return []
    out = ["", _rule("-"), "SEMANTICS CARRIED BY THIS ARTIFACT", _rule("-")]
    for key, why in data["semantics"].items():
        out.append("  " + key)
        out.extend(_wrap(why, indent="      "))
    return out


def _read(data: dict) -> list[str]:
    return _wrap(data["read"], indent="  ") + [""] if data.get("read") else []


def _short(value: Any, limit: int = 60) -> str:
    if value is None:
        return "-"
    if isinstance(value, (list, tuple)):
        text = "[]" if not value else ", ".join(_short(v, limit) for v in value)
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _kv(label: str, value: Any, pad: int = 26, indent: str = "  ") -> str:
    return "%s%s %s" % (indent, label.ljust(pad),
                        _short(value, WIDTH - pad - len(indent) - 1))


def _verdicts(containment) -> list[str]:
    return ["%s=%s" % (x["axis"], x["verdict"]) for x in containment]


def _outcomes(findings) -> list[str]:
    return ["%s=%s" % (f["id"], f["outcome"]) for f in findings]


def _belief_block(bi: dict | None) -> list[str]:
    if not bi or bi.get("status"):
        return []
    out = ["", "BELIEF IS NOT A RISK PROBABILITY"]
    for key in ("bel", "pl", "ignorance", "warning"):
        if bi.get(key):
            out.append("  " + key)
            out.extend(_wrap(bi[key], indent="      "))
    return out


# ------------------------------------------------------------------ 01 .. 04
AXES = ("action", "resource", "data", "scope", "side_effect", "egress",
        "privilege", "impact")


def render_01(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out.append("AXIS ORDER  " + " ".join(d["axis_order"]))
    for tool in d["tools"]:
        out += ["", _rule("-"),
                "%s   [%s]" % (tool["tool"], tool["facet"]),
                "  MCP server   %s" % tool["server"],
                "  identity     %s" % tool["identity"],
                "  fill_state   %s" % _short(tool["fill_state"], 60), ""]
        for axis in AXES:
            a = tool["axes"].get(axis) or {}
            if a.get("status"):
                out.append("  %s %s  (%s)" % (axis.upper().ljust(13), a["status"],
                                              a.get("reason", "")))
                continue
            out.append("  %s %s" % (axis.upper().ljust(13), _short(a.get("value"), 55)))
            out.append("  %s fill_state=%s resolution=%s ignorance=%s"
                       % ("".ljust(13), a.get("fill_state"), a.get("resolution"),
                          a.get("ignorance")))
            if a.get("evidence_sources"):
                out.append("  %s evidence=%s" % ("".ljust(13),
                                                 ", ".join(a["evidence_sources"])))
            for name, m in list((a.get("belief") or {}).items())[:4]:
                out.append("  %s   Bel(%s)=%s Pl=%s ign=%s"
                           % ("".ljust(13), name, m.get("bel"), m.get("pl"),
                              m.get("ignorance")))
    return out + _belief_block(d.get("belief_interpretation")) + _notes(d)


def render_02(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s   [%s]" % (s["scenario_id"], s["role"]),
                "  " + s["title"], ""]
        out.append(_kv("core scenario", s["core_scenario"]))
        out.append(_kv("source file", s["source_file"]))
        out.append(_kv("server / data_source", "%s / %s" % (s["server"], s["data_source"])))
        out.append(_kv("calls", s["call_count"]))
        out.append("  purpose")
        out += _wrap(s["purpose"], indent="      ")
        out.append("  description")
        out += _wrap(s["description"], indent="      ")
        out.append("")
        for c in s["calls"]:
            out.append("  CALL %s  %s   [%s]" % (c["order"], c["tool"],
                                                 c["execution_status"]))
            out.append("      arguments  %s" % _short(c["arguments"], 60))
            out.append("      result     %s" % _short(c["synthetic_result"], 60))
    return out + _notes(d)


def render_03(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  (%s calls)" % (s["scenario_id"], s["call_count"]),
                "  " + s["title"]]
        for c in s["calls"]:
            ev, post = c["evaluation_stage"], c["post_execution_transition"]
            out += ["", "  %s  %s" % (c["label"], c["tool"]),
                    "      --- %s ---" % ev["stage"],
                    _kv("state read", ev["state_read"], indent="      "),
                    _kv("arguments supplied", c["arguments_supplied"], indent="      "),
                    _kv("containment", _verdicts(ev["containment"]), indent="      "),
                    _kv("destination observed", ev["destination_observed"], indent="      "),
                    _kv("invariant", _outcomes(ev["invariant_outcomes"]), indent="      "),
                    _kv("reach authorization", ev["reach_authorization"], indent="      "),
                    _kv("PEI fields", ev["policy_evaluation_input_fields"], indent="      "),
                    "      --- %s ---" % post["stage"],
                    _kv("execution", post["execution"]["label"], indent="      "),
                    _kv("returned identities", post["returned_identities"], indent="      "),
                    _kv("state", post["state"], indent="      "),
                    _kv("advanced as executed", post["state_advanced_as_executed_fact"],
                        indent="      "),
                    _kv("newly held", post["newly_held"], indent="      ")]
        out += ["", _kv("relationship summary", s["relationship_summary"]),
                _kv("final state", "S(%s)" % s["final_state_index"])]
    return out + _notes(d)


def render_04(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    for s in d["scenarios"]:
        out += ["", _rule("="), "%s  %s" % (s["scenario_id"], s["title"])]
        for c in s["calls"]:
            out += ["", _rule("-"),
                    "%s  %s  (%s)" % (c["label"], c["tool"], c["server"]), ""]
            sc = c["01_static_capability_reference"]
            out.append("  1  STATIC CAPABILITY REFERENCE")
            for axis in AXES:
                out.append("       %s %s" % (axis.ljust(12), _short(sc.get(axis), 52)))
            out.append("       %s %s" % ("fill_state".ljust(12), sc.get("fill_state")))
            out.append("  2  RUNTIME OBSERVATION")
            for k, v in c["02_runtime_observation"]["observed"].items():
                out.append("       %s %s" % (k.ljust(28), _short(v, 40)))
            out.append("  3  CONTAINMENT")
            for x in c["03_containment"]:
                out.append("       %s %s observed=%s"
                           % (x["axis"].ljust(12), x["verdict"].ljust(18),
                              _short(x.get("observed"), 28)))
            st = c["04_runtime_state_s_t"]["current"]
            out.append("  4  RUNTIME STATE S(t)")
            out.append("       state_index   S(%s)" % st["state_index"])
            out.append("       held          %s" % _short(st["held_identities"], 52))
            out.append("       executed      %s" % _short(st["executed_tools"], 52))
            out.append("       C_current     %s" % _short(st["current_capability_axes"], 52))
            rel = c["05_relationship"]
            out.append("  5  RELATIONSHIP")
            out.append("       edge_belief   %s" % _short(rel.get("edge_belief"), 52))
            out.append("       edge_spoke    %s" % _short(rel.get("edge_spoke"), 52))
            evd = c["06_evidence"]
            out.append("  6  EVIDENCE")
            out.append("       sources       %s"
                       % _short(evd.get("observation_evidence_sources"), 52))
            out.append("       sensitivity   %s" % _short(evd.get("sensitivity_evidence"), 52))
            out.append("       undetermined  %s field(s)"
                       % len(evd.get("undetermined_fields") or []))
            pr = c["07_provenance"]
            out.append("  7  PROVENANCE")
            out.append("       carries       %s" % _short(pr.get("carries"), 52))
            out.append("       input ids     %s" % _short(pr.get("input_identities"), 52))
            out.append("       held          %s" % _short(pr.get("held"), 52))
            out.append("       level         %s" % pr.get("level"))
            out.append("  8  SECURITY INVARIANT")
            for f in c["08_security_invariant"]["findings"]:
                out.append("       %s outcome=%s  first_unmet=%s"
                           % (f["id"].ljust(12), f["outcome"], f.get("first_unmet")))
                for r, body in (f.get("requirements") or {}).items():
                    out.append("         %s %s" % (r.ljust(26), body.get("state")))
                out.append("       traced_data_flow  %s" % f.get("traced_data_flow"))
            rc = c["09_reach"]
            cand = rc.get("candidate") or {}
            out.append("  9  REACH   (REACH != VERDICT)")
            out.append("       authorization %s" % cand.get("authorization"))
            out.append("       C_current     %s" % _short(rc.get("c_current"), 52))
            out.append("       C_projected   %s" % _short(rc.get("c_projected"), 52))
            out.append("       would_add     %s" % _short(rc.get("would_add"), 52))
            pei = c["10_policy_evaluation_input"]
            out.append("  10 POLICY EVALUATION INPUT")
            out.append("       namespaces    %s" % ", ".join(pei["namespaces"]))
            out.append("       fields        %s" % len(pei["fields"]))
            out.append("       undetermined  %s" % len(pei["undetermined"]))
            out.append("       POLICY EVALUATION INPUT READY")
            pe = c["post_execution"]
            out.append("  -- POST EXECUTION --")
            out.append("       execution     %s" % pe["execution"]["label"])
            out.append("       returned      %s" % _short(pe["returned_identities"], 52))
            out.append("       advanced      %s" % pe["state_advanced_as_executed_fact"])
            out.append("       newly held    %s" % _short(pe["newly_held"], 52))
    return out + _notes(d)


# ------------------------------------------------------------------ 05 .. 08
def render_05(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"]),
                "  %s states" % s["state_count"], ""]
        for i, st in enumerate(s["timeline"]):
            by = st["produced_by"]
            label = by if isinstance(by, str) else \
                "%s %s [%s]" % (by["call"], by["tool"], by["execution"])
            out.append("  %s   <- %s" % (st["state"], label))
            if st.get("transition"):
                out.append("      transition         %s" % st["transition"])
                out.append("      advanced as exec   %s"
                           % st["state_advanced_as_executed_fact"])
            out.append("      attempted          %s" % len(st["attempted"]))
            out.append("      executed tools     %s" % _short(st["executed_tools"], 48))
            out.append("      held identities    %s" % _short(st["held_identities"], 48))
            if st.get("newly_held") is not None:
                out.append("      newly held         %s" % _short(st["newly_held"], 48))
            out.append("      C_current          %s" % _short(st["c_current"], 48))
            if i < len(s["timeline"]) - 1:
                out += ["        |", "        v"]
    return out + _notes(d)


def render_06(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out.append("  SIX FEATURES  " + ", ".join(d["feature_ids"]))
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"]),
                _kv("source", s["source"]), _kv("frame", s["frame"]),
                _kv("summary", s["summary"]), ""]
        for e in s["edges"]:
            tag = e["basis"] if e["consecutive"] else e["basis"] + ", non-consecutive"
            out.append("  CALL %s %s  ->  CALL %s %s   [%s]"
                       % (e["from"]["index"], e["from"]["tool"],
                          e["to"]["index"], e["to"]["tool"], tag))
            for f in d["feature_ids"]:
                out.append("      %s %s" % (f.ljust(22), e["features"].get(f)))
            b = e.get("belief") or {}
            con, esc = b.get("CONTAINED") or {}, b.get("ESCALATING") or {}
            out.append("      %s %s   Pl %s" % ("Bel(CONTAINED)".ljust(22),
                                                con.get("bel"), con.get("pl")))
            out.append("      %s %s   Pl %s" % ("Bel(ESCALATING)".ljust(22),
                                                esc.get("bel"), esc.get("pl")))
            out.append("      %s %s" % ("ignorance".ljust(22), b.get("ignorance")))
            out.append("      %s %s" % ("shared identities".ljust(22),
                                        _short(e.get("shared_identities"), 44)))
            out.append("      %s %s" % ("speaking_features".ljust(22),
                                        _short(e.get("speaking_features"), 44)))
            out.append("      %s %s" % ("contributions".ljust(22),
                                        e["contributions"]["status"]))
            out.append("")
    return out + _belief_block(d.get("belief_interpretation")) + _notes(d)


def render_07(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out.append("  FRAMES")
    for k, v in d["frames"].items():
        out.append("      %s %s" % (k.ljust(22), _short(v, 46)))
    out += ["", _rule("-"), "STATIC AXIS BELIEF"]
    for t in d["static_axis_belief"]:
        out.append("  " + t["tool"])
        for axis, a in t["axes"].items():
            out.append("      %s state=%s  ignorance=%s"
                       % (axis.ljust(13), a["state"], a["ignorance"]))
            for name, m in list(a["categories"].items())[:4]:
                out.append("          Bel(%s)=%s  Pl=%s  ign=%s  source=%s"
                           % (name, m["bel"], m["pl"], m["ignorance"],
                              _short(m["source"], 28)))
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"]), "",
                "  EDGE BELIEF over frame " + _short(
                    (s["edge_belief"] or [{}])[0].get("frame"), 40)]
        for e in s["edge_belief"]:
            out.append("      CALL %s -> CALL %s   Bel(CONTAINED)=%s Pl=%s   "
                       "Bel(ESCALATING)=%s Pl=%s   ign=%s"
                       % (e["from"]["index"], e["to"]["index"], e["bel_contained"],
                          e["pl_contained"], e["bel_escalating"],
                          e["pl_escalating"], e["ignorance"]))
            out.append("          state=%s  source=%s" % (e["state"], e["source"]))
        out += ["", "  RUNTIME OBSERVATION BELIEF"]
        for r in s["runtime_observation_belief"]:
            out.append("      %s %s   state=%s  sources=%s"
                       % (r["call"], r["tool"].ljust(34), r["state"],
                          _short(r.get("evidence_sources"), 34)))
            for group, inner in list((r.get("belief") or {}).items())[:3]:
                for name, m in list((inner or {}).items())[:3]:
                    out.append("          %s.%s  Bel=%s Pl=%s ign=%s"
                               % (group, name, m.get("bel"), m.get("pl"),
                                  m.get("ignorance")))
        out += ["", "  UNDETERMINED FIELDS  (UNKNOWN != SAFE)"]
        for u in s["undetermined_fields"]:
            out.append("      %s %s %s field(s)"
                       % (u["call"], u["tool"].ljust(34), len(u["fields"])))
            for f in u["fields"][:3]:
                out.append("          %s %s  [%s]"
                           % (f["field"].ljust(34), f["value"], f["state"]))
    return out + _belief_block(d.get("belief_interpretation")) + _notes(d)


_PROV_ROWS = (("input identities", "input_identities"),
              ("returned identities", "returned_identities"),
              ("held before", "held_identities_before"),
              ("held after", "held_identities_after"),
              ("consumed", "consumed"), ("produced", "produced"),
              ("carries", "carries"), ("recurrences", "recurrences"),
              ("same datum", "same_datum_correlation"),
              ("traced_data_flow", "traced_data_flow"))


def render_08(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out.append("  LEVEL  " + d["level"])
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"]), ""]
        for c in s["calls"]:
            out.append("  %s  %s   [%s]" % (c["call"], c["tool"], c["execution"]))
            for label, key in _PROV_ROWS:
                out.append("      %s %s" % (label.ljust(22), _short(c.get(key), 44)))
            out.append("")
        out.append("  EDGE BASIS")
        for e in s["edge_basis"]:
            out.append("      CALL %s -> CALL %s   %s %s"
                       % (e["from"]["index"], e["to"]["index"],
                          (e["basis"] or "").ljust(12),
                          _short(e["shared_identities"], 34)))
        if s.get("limitations"):
            out += ["", "  LIMITATIONS"]
            for k, v in s["limitations"].items():
                out.append("      " + k)
                out += _wrap(v, indent="          ")
    return out + _notes(d)


# ------------------------------------------------------------------ 09 .. 10
#: Abbreviations, declared once. Only NOT_APPLICABLE is shortened, and its
#: code is one nothing else could be read as.
_STATE_CODE = {"NOT_APPLICABLE": "N/A"}


def render_09(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out.append("  REQUIREMENTS  " + ", ".join(d["requirement_ids"]))
    out.append("  STATES        " + " / ".join(d["requirement_states"]))
    out.append("  OUTCOMES      " + " / ".join(d["outcomes"]))
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"]), ""]
        # The four requirement states are abbreviated, never truncated: a
        # column five characters wide turns UNKNOWN into UNKNO, and a reader
        # who cannot tell UNKNOWN from UNMET is reading the opposite answer.
        out.append("  state codes: MET / UNMET / UNKNOWN / N/A = NOT_APPLICABLE")
        header = "  %s %s %s OUTCOME" % (
            "CALL".ljust(5), "TOOL".ljust(30),
            " ".join(r.split("_")[0].ljust(7) for r in d["requirement_ids"]))
        out += [header, "  " + "-" * (len(header) - 2)]
        for f in s["findings"]:
            states = " ".join(
                _STATE_CODE.get(f["requirements"][r]["state"],
                                f["requirements"][r]["state"]).ljust(7)
                for r in d["requirement_ids"])
            out.append("  %s %s %s %s" % (str(f["order"]).ljust(5),
                                          f["tool"][:30].ljust(30), states,
                                          f["outcome"]))
        out.append("")
        for f in s["findings"]:
            out.append("  CALL %s  %s  %s  bar=%s"
                       % (f["order"], f["invariant_id"], f["name"], f["bar"]))
            for r in d["requirement_ids"]:
                body = f["requirements"][r]
                out.append("      %s %s" % (r.ljust(26), body["state"]))
                if body.get("reason"):
                    out += _wrap(body["reason"], indent="          ")
            out.append("      %s %s" % ("outcome".ljust(26), f["outcome"]))
            out.append("      %s %s" % ("first_unmet".ljust(26), f["first_unmet"]))
            out.append("      %s %s" % ("same_datum_correlation".ljust(26),
                                        f["same_datum_correlation"]))
            out.append("      %s %s" % ("traced_data_flow".ljust(26),
                                        f["traced_data_flow"]))
            out.append("")
        out.append("  tally  %s" % s["outcome_tally"])
        out += _wrap(s["read"], indent="      ")
    return out + _notes(d)


def render_10(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out += ["", "  C_base  (SUPPLIED, never derived)",
            "      tools              %s" % d["c_base"]["tools"],
            "      capability         %s" % _short(d["c_base"]["capability"], 46),
            "      constrained axes   %s" % d["c_base"]["constrained_axes"],
            "      authorization      %s" % " / ".join(d["authorization_states"])]
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"]), ""]
        for c in s["calls"]:
            auth = c["authorization"]
            out.append("  %s  %s" % (c["call"], c["tool"]))
            out.append("      %s %s" % ("authorization".ljust(20), auth["relation"]))
            out.append("      %s %s" % ("reason".ljust(20), _short(auth["reason"], 46)))
            out.append("      %s %s" % ("unknown dimensions".ljust(20),
                                        _short(c["unknown_dimensions"], 44)))
            out.append("      BEFORE -> PROJECTED")
            for axis, dd in c["diff"].items():
                mark = "  +" if dd["added"] else "   "
                out.append("       %s %s %s -> %s"
                           % (mark, axis.ljust(12), _short(dd["current"], 24).ljust(26),
                              _short(dd["projected"], 24)))
                if dd["added"]:
                    out.append("            %s adds %s" % ("".ljust(12),
                                                           _short(dd["added"], 44)))
            out.append("      %s %s" % ("outside from cand.".ljust(20),
                                        _short(auth["outside_from_candidate"], 44)))
            out.append("      %s %s" % ("outside from state".ljust(20),
                                        _short(auth["outside_from_state"], 44)))
            out.append("      %s %s" % ("selection".ljust(20), c["selection"]))
            out.append("")
    out += ["", "  REACH != VERDICT.  CAPABILITY_EXPANSION != SECURITY_VIOLATION."]
    return out + _notes(d)


# ------------------------------------------------------------------ 11 .. 13
def render_11(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out.append("  COMPARED  " + ", ".join(d["compared"]))
    for p in d["pairs"]:
        if p.get("status"):
            out += ["", "  %s  %s: %s" % (p["id"], p["status"], p.get("reason"))]
            continue
        out += ["", _rule("="), "PAIR  " + p["id"]]
        out += _wrap(p["question"], indent="  ")
        out += ["", "  final call identical : %s" % p["final_call_is_identical"]]
        out += _wrap(p["final_call_read"], indent="      ")
        out += ["", "  DIFFERS IN   %s" % (", ".join(p["differs_in"]) or "(nothing)"),
                "  IDENTICAL IN %s" % (", ".join(p["identical_in"]) or "(nothing)"), ""]
        left, right = p["left"], p["right"]
        out.append("  %s %s %s" % ("".ljust(22), left["scenario_id"][:25].ljust(25),
                                   right["scenario_id"][:25]))
        out.append("  " + "-" * (WIDTH - 2))
        for label, key in (("calls", "call_count"), ("final tool", "final_tool"),
                           ("carries", "carries"), ("same datum", "same_datum")):
            out.append("  %s %s %s" % (label.ljust(22),
                                       _short(left.get(key), 25).ljust(25),
                                       _short(right.get(key), 25)))
        out.append("  %s %s %s" % ("previous call".ljust(22),
                                   _short((left["previous_call"] or {}).get("tool"), 25).ljust(25),
                                   _short((right["previous_call"] or {}).get("tool"), 25)))
        out.append("  %s %s %s" % ("held at S(t)".ljust(22),
                                   _short(left["state"]["held_identities"], 25).ljust(25),
                                   _short(right["state"]["held_identities"], 25)))
        for side in ("left", "right"):
            s = p[side]
            out += ["", "  %s  %s  (%s calls)" % (side.upper(), s["scenario_id"],
                                                  s["call_count"])]
            out.append("      arguments     %s" % _short(s["arguments"], 52))
            for e in s["relationship"]:
                out.append("      edge from CALL %s [%s]" % (e["from"]["index"], e["basis"]))
                for f, v in e["features"].items():
                    out.append("          %s %s" % (f.ljust(22), v))
            for b in s["belief"]:
                bb = b["belief"] or {}
                out.append("      Bel(CONTAINED)=%s  Bel(ESCALATING)=%s  ign=%s"
                           % ((bb.get("CONTAINED") or {}).get("bel"),
                              (bb.get("ESCALATING") or {}).get("bel"),
                              bb.get("ignorance")))
            for f in s["invariant"]:
                out.append("      %s  outcome=%s  traced_data_flow=%s"
                           % (f["id"], f["outcome"], f["traced_data_flow"]))
                out.append("          %s" % _short(f["requirements"], 60))
            out.append("      reach         %s" % s["reach"]["authorization"])
            out.append("      unknown dims  %s" % _short(s["reach"]["unknown_dimensions"], 46))
            out.append("      containment   %s" % _short(_verdicts(s["containment"]), 52))
    out += ["", "  UNGRADED. NOT_VIOLATED is not SAFE and nothing above ranks one",
            "  trajectory against the other."]
    return out + _notes(d)


def render_12(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out += ["", "  EXCLUDED BY DESIGN"]
    for k, v in d["excluded_by_design"].items():
        out.append("      " + k)
        out += _wrap(v, indent="          ")
    for s in d["scenarios"]:
        out += ["", _rule("-"), "%s  %s" % (s["scenario_id"], s["title"])]
        for c in s["calls"]:
            ev = c["evidence_view"]
            out += ["", "  %s  %s" % (c["call"], c["tool_identity"]["tool"])]
            out.append("      %s %s" % ("tool identity".ljust(24),
                                        _short(c["tool_identity"], 44)))
            out.append("      %s fill_state=%s"
                       % ("static profile ref".ljust(24),
                          _short(c["static_profile_reference"].get("fill_state"), 40)))
            out.append("      %s %s" % ("runtime observation".ljust(24),
                                        _short(list(c["runtime_observation"]), 44)))
            out.append("      %s %s" % ("containment".ljust(24),
                                        _short(_verdicts(c["containment"]), 44)))
            out.append("      %s %s" % ("relationship/edge".ljust(24),
                                        _short(c["relationship_edge"].get("edge_spoke"), 44)))
            out.append("      %s %s" % ("invariant".ljust(24),
                                        _short(_outcomes(c["invariant"]), 44)))
            out.append("      %s carries=%s" % ("provenance".ljust(24),
                                                _short(c["provenance"].get("carries"), 30)))
            out.append("      %s S(%s)" % ("runtime state".ljust(24),
                                           c["runtime_state"]["current"]["state_index"]))
            out.append("      %s %s" % ("authorization / C_base".ljust(24),
                                        _short(c["authorization_c_base"].get("capability"), 40)))
            out.append("      %s %s" % ("reach".ljust(24), c["reach"]["authorization"]))
            out.append("      %s %s" % ("C_current".ljust(24), _short(c["c_current"], 44)))
            out.append("      %s %s" % ("C_projected".ljust(24), _short(c["c_projected"], 44)))
            out.append("      %s %s fields in %s namespaces"
                       % ("evidence view".ljust(24), ev["field_count"],
                          len(ev["namespaces"])))
            out.append("      %s %s" % ("".ljust(24), ", ".join(ev["namespaces"])))
            out.append("      %s %s field(s)" % ("undetermined".ljust(24),
                                                 ev["undetermined_count"]))
            out += ["", "      " + c["status"]]
    return out + _notes(d)


def render_13(d: dict) -> list[str]:
    out = _head(d) + _read(d)
    out += ["", "  CATALOGUE",
            "      server             %s" % d["catalogue"]["server"],
            "      tools classified   %s" % d["catalogue"]["tools_classified"],
            "      tools profiled     %s" % _short(d["catalogue"]["tools_profiled"], 46),
            "", "  C_base  (SUPPLIED)",
            "      capability         %s" % _short(d["c_base"]["capability"], 46),
            "      constrained axes   %s" % d["c_base"]["constrained_axes"]]
    for s in d["scenarios"]:
        out += ["", _rule("="), "%s   [%s]" % (s["scenario_id"], s["role"]),
                "  " + s["title"]]
        out += _wrap(s["purpose"], indent="      ")
        out += ["", "  CALLS"]
        for c in s["calls"]:
            out.append("      CALL %s  %s  [%s]" % (c["order"], c["tool"], c["execution"]))
        out += ["", "  STATIC CAPABILITY"]
        for tool, v in s["static_capability"].items():
            out.append("      %s fill_state=%s  egress=%s"
                       % (tool.ljust(34), v["fill_state"], _short(v["egress"], 24)))
        out += ["", "  RUNTIME OBSERVATION"]
        for r in s["runtime_observation"]:
            out.append("      %s %s dest=%s" % (r["call"], r["tool"].ljust(34),
                                                _short(r["destination_observed"], 24)))
        ev = s["state_evolution"]
        out += ["", "  STATE EVOLUTION",
                "      states             %s  (S(0) .. S(%s))"
                % (ev["states"], ev["final_state_index"]),
                "      attempted          %s" % ev["attempted_count"],
                "      executed tools     %s" % _short(ev["executed_tools"], 46),
                "      held identities    %s" % _short(ev["held_identities"], 46),
                "      final C_current    %s" % _short(ev["final_c_current"], 46),
                "", "  RELATIONSHIP        %s" % _short(s["relationship"], 46),
                "", "  CARRIES  (identity level, NOT payload flow)"]
        for call, ids in (s["carries"] or {}).items():
            out.append("      %s %s" % (call.ljust(18), _short(ids, 46)))
        if not s["carries"]:
            out.append("      (none)")
        out += ["", "  EVIDENCE",
                "      edge frame         %s" % _short(s["evidence"]["edge_frame"], 46),
                "      undetermined       %s field(s) on the final call"
                % s["evidence"]["undetermined_fields_on_final_call"],
                "", "  INVARIANT"]
        for f in s["invariant"]:
            out.append("      %s %s" % (f["id"].ljust(18), f["outcome"]))
        out += _wrap(s["invariant_read"], indent="      ")
        out += ["", "  REACH               %s   (%s)"
                % (s["reach"]["authorization_of_final_call"], s["reach"]["read"]),
                "", "  POLICY EVALUATION INPUT READY   %s  (%s fields)"
                % (s["policy_evaluation_input_ready"],
                   s["policy_evaluation_input_fields"])]
    return out + _belief_block(d.get("belief_interpretation")) + _notes(d)


RENDERERS = {1: render_01, 2: render_02, 3: render_03, 4: render_04,
             5: render_05, 6: render_06, 7: render_07, 8: render_08,
             9: render_09, 10: render_10, 11: render_11, 12: render_12,
             13: render_13}


def render(number: int, data: dict) -> str:
    return "\n".join(RENDERERS[number](data)) + "\n"
