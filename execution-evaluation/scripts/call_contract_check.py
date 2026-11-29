#!/usr/bin/env python3
"""Which call contracts apply to a tool snapshot? (2026-11-19, read-only)

    python3 scripts/call_contract_check.py --metadata <tools.json> [--server google_workspace] [--json out.json]

`--metadata` is a tools list in the shape the Core reads (a JSON array of tool definitions, or
{"tools": [...]}): the repository example, an SPS snapshot export, or a live `tools/list` capture.
For every contract of taxonomy/call_contracts.json keyed to `--server` it prints whether the tool
is in the snapshot, whether the schema guard passes (and why not), and the snapshot's
tool_schema_hash -- the value to compare with the SPS profile's `tool_schema_hash`.

A contract whose guard fails is simply not applied at run time (the static profile stands); this
tool exists so the SPS / EV owners can see that BEFORE a catalogue is activated. Exit 0 always
unless the input cannot be read (2).

2026-11-25: for a tool with a SCOPE contract (which arguments are targets, docs/CALL_CONTRACTS.md
2.5) it also prints who counts `observed.actual_scope.count`, and the snapshot's own `required`
list and declared types of the target / value parameters. A scope tool whose definition passes
no guard gets NO count at run time (NO_EVIDENCE), not the generic sum.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from profiler.call_contract import (_declared_types, _guard, _verified, contracts, schema_hash,  # noqa: E402
                                    structure_hash)
from profiler.loader import runtime_config  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--metadata", required=True, type=Path)
    ap.add_argument("--server", default="google_workspace")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    try:
        doc = json.loads(args.metadata.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read {args.metadata}: {type(exc).__name__}", file=sys.stderr)
        return 2
    tools = doc if isinstance(doc, list) else doc.get("tools") if isinstance(doc, dict) else None
    if not isinstance(tools, list):
        print("the metadata is neither a list of tools nor {'tools': [...]}", file=sys.stderr)
        return 2
    by_name = {t.get("name"): t for t in tools if isinstance(t, dict)}
    rows = []
    for contract in contracts(runtime_config()):
        applies = contract.get("applies_to") or {}
        if applies.get("source") != args.server:
            continue
        tool = by_name.get(applies.get("tool"))
        if tool is None:
            row = {"contract": contract.get("id"), "entry": contract.get("version"),
                   "tool": applies.get("tool"), "status": "TOOL_NOT_IN_SNAPSHOT"}
        else:
            guard, why = _guard(contract, tool)
            row = {"contract": contract.get("id"), "entry": contract.get("version"),
                   "tool": applies.get("tool"),
                   "status": "APPLIES" if guard else "GUARD_FAILED", "guard": guard, "why": why,
                   "tool_schema_hash": schema_hash(tool), "structure_hash": structure_hash(tool),
                   "verified_against": [v.get("version") for v in _verified(contract)]}
            scope = contract.get("scope") if isinstance(contract.get("scope"), dict) else None
            if scope:
                schema = tool.get("inputSchema") or tool.get("input_schema") or {}
                props = schema.get("properties") or {}
                row["scope"] = {"targets": scope.get("targets"), "values": scope.get("values")}
                row["snapshot_required"] = schema.get("required") or []
                row["snapshot_types"] = {n: sorted(_declared_types(props[n])) if isinstance(props.get(n), dict) else None
                                         for n in [*(scope.get("targets") or {}), *(scope.get("values") or [])]}
        rows.append(row)
        print(f"{row['status']:22} {row['contract']:44} entry v{row['entry']} "
              f"(read at {','.join(map(str, row.get('verified_against') or [])) or '-'})  {row.get('why', '')}")
    # One tool may have several entries (one per verified schema generation); the first whose
    # guard passes speaks at run time. A tool with NO passing entry falls back to static.
    by_tool: dict = {}
    for row in rows:
        by_tool.setdefault(row["tool"], []).append(row)
    print()
    for tool_name, entries in by_tool.items():
        hit = next((e for e in entries if e["status"] == "APPLIES"), None)
        verdict = (f"READ BY entry v{hit['entry']}" if hit else
                   "NOT IN SNAPSHOT" if all(e["status"] == "TOOL_NOT_IN_SNAPSHOT" for e in entries)
                   else "STATIC ONLY (no entry's guard passes)")
        print(f"TOOL {tool_name:40} {verdict}  {(hit or entries[0]).get('tool_schema_hash', '')}")
        if (hit or entries[0]).get("structure_hash"):
            print(f"     structure (prose excluded): {(hit or entries[0])['structure_hash']}")
        scoped = [e for e in entries if e.get("scope")]
        if scoped:
            counted = next((e for e in scoped if e["status"] == "APPLIES"), None)
            shown = counted or scoped[0]
            print(f"     scope count: " + (f"entry v{counted['entry']} counts {sorted(counted['scope']['targets'])}, "
                                            f"never {counted['scope']['values']}" if counted else
                                            "NO COUNT at run time (definition matches no verified entry)")
                  + f" | required={shown['snapshot_required']} types={shown['snapshot_types']}")
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
