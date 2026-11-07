"""Typed, additive merges for movement controls and execution limits."""

from __future__ import annotations

import copy

RANK = {"NONE": 0, "ESCALATE": 1, "DENY": 2}


def movement(core: dict, enterprise: dict, relax: dict, *, floor: bool) -> dict:
    out = copy.deepcopy(core)
    out.update(copy.deepcopy(enterprise))
    base = core.get("matrix", [])
    added = enterprise.get("matrix", [])
    rows = copy.deepcopy(base)
    for row in added:
        if row not in rows:
            rows.append(copy.deepcopy(row))
    levels = out["levels"]
    index = {level: i for i, level in enumerate(levels)}
    cells = relax.get("cells", [])
    if cells and not relax.get("reason", "").strip():
        raise ValueError("policy.data_movement_controls.relax.reason: required")
    seen = set()
    for cell in cells:
        destination, start, target = cell["destination"], index[cell["min_level"]], RANK[cell["control"]]
        if destination in seen:
            raise ValueError("policy.data_movement_controls.relax.cells: overlapping destination ranges")
        seen.add(destination)
        if not any(row["destination"] == destination and index[row["min_level"]] >= start for row in base):
            raise ValueError("policy.data_movement_controls.relax.cells: no Core threshold in this range")
        for row in base:
            if row["destination"] == destination and (floor or row.get("floor")) and RANK[row["control"]] > target:
                raise ValueError("policy.data_movement_controls.relax.cells: cannot weaken Core floor")
        for row in added:
            if row["destination"] == destination and RANK[row["control"]] > target:
                raise ValueError("policy.data_movement_controls.relax.cells: conflicts with Enterprise strengthening")
        # A lower threshold continues to apply above start. Reject an unrepresentable
        # decrease rather than report a relaxation which Rego would silently ignore.
        if any(row["destination"] == destination and index[row["min_level"]] < start
               and RANK[row["control"]] > target for row in rows):
            raise ValueError("policy.data_movement_controls.relax.cells: lower threshold still enforces stronger control")
        rows = [row for row in rows if not (row["destination"] == destination and index[row["min_level"]] >= start)
                or row.get("floor") or floor]
        if target and cell not in rows:
            rows.append(copy.deepcopy(cell))
    out["matrix"] = rows
    # Inferred-flow activation is additive; an empty overlay must not disable it.
    out["inferred_flow_edge_classes"] = list(dict.fromkeys(
        core.get("inferred_flow_edge_classes", []) + enterprise.get("inferred_flow_edge_classes", [])))
    return out


def limits(core: dict, enterprise: dict, relax: dict, *, floor: bool) -> dict:
    out = copy.deepcopy(core)
    replacements = relax.get("replace", {})
    if replacements and (floor or not relax.get("reason", "").strip()):
        raise ValueError("policy.limits.relax: cannot replace Core floor; reason required")
    for field in ("per_request", "cumulative"):
        if field in replacements:
            if field in enterprise:
                raise ValueError(f"policy.limits.{field}: value and relax.replace conflict")
            if field not in core:
                raise ValueError(f"policy.limits.relax.replace.{field}: no Core limits to replace")
            out[field] = copy.deepcopy(replacements[field])
            continue
        if field not in core and field not in enterprise:
            continue
        groups = {}
        for row in core.get(field, []) + enterprise.get(field, []):
            key = (tuple(sorted(row["actions"])), row.get("kind"), row.get("window"))
            count = "max_targets" if field == "per_request" else "max_items"
            if key not in groups:
                groups[key] = copy.deepcopy(row)
            else:
                groups[key][count] = min(groups[key][count], row[count])
                if row["on_unknown_count"] == "INDETERMINATE":
                    groups[key]["on_unknown_count"] = "INDETERMINATE"
        out[field] = list(groups.values())
    return out
