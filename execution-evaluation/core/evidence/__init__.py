"""What a value is allowed to look like when a policy reads it.

One module:

    field.py   the `Field` record, the seven evidence states, the data-source
               marking, and `EvidenceView` -- the namespaced reader a rule sees

This package deliberately re-exports NOTHING. There is one spelling for every
import:

    from evidence.field import Field          yes
    from evidence import Field                no -- will not work

Two spellings for one symbol make a dependency graph ambiguous to read and let
the same import drift into two forms across a codebase. `runtime/__init__.py`
set that precedent and this follows it.

WHY THIS IS NOT INSIDE `runtime/`. It was, until 2026-10-03. `policy/decision.py`
imported it from there, and `runtime/gateway.py` imports `policy/decision.py`, so
the two packages depended on each other while neither module did -- a cycle that
existed only because the thing they share lived inside one of them. Evidence is
what policy and runtime both read. It is below both, and now it sits there.

Nothing here decides anything, and nothing here reads a payload.
"""
