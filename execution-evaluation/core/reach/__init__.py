"""Candidate reach: what a tool that has NOT been called would add to the state.

Seven modules, in the order a candidate passes through them:

    evaluator.py      `reach()`, `widens()`, and `VERDICT_KEYS` -- the frozen set
                      of keys a reach record may never hold
    transition.py     the projected successor state a candidate would produce
    candidates.py     the candidate SET: enumeration, completeness, per-candidate
                      assessment
    authorization.py  `Boundary` and `authorize()` -- whether that successor
                      state is inside C_base
    projection.py     reach + authorization -> AVAILABLE / RESTRICTED / UNKNOWN
    selection.py      what a chooser is SHOWN, and where its answer landed
    visibility.py     what the CLIENT is shown: the `tools/list` the gate relays

This list was one line long until 2026-10-03 and said "One module" while the
package held five. It is written out here because an index that lies is worse
than no index: a reader who trusts it stops looking. PHASE 8C-2 added
`visibility.py` and `tests/test_doc_consistency.py` failed the same hour, which
is the whole point of having written that check down.

`selection.py` and `visibility.py` answer the same question for two different
parties and are deliberately not one module: a chooser inside this process is
handed a candidate set, while an MCP client is handed a protocol message. Only
the second can take capability away from an agent, and only the second has to
preserve somebody else's metadata byte for byte.

This package deliberately re-exports NOTHING. There is one spelling for every
import:

    from reach.evaluator import reach     yes
    from reach import reach               no -- will not work

`evidence/__init__.py` set that precedent on 2026-10-03 and this follows it.

REACH IS NOT A VERDICT. `policy/_meta.json` reach_is_not_verdict: "A candidate
that was not called has no arguments, so its assessment is a description of the
state and carries no verdict. Merging the two would make HOLD mean both 'stop
this call' and 'this tool is now in a dangerous position'." `VERDICT_KEYS` is
asserted against every record this package builds, so the separation is checked
rather than remembered.

WHY THIS IS NOT INSIDE `runtime/`. Reach reads the runtime state but is not part
of it, and `runtime/gateway.py` calls into here. Keeping both in one package hid
that; separating them makes the direction visible -- `runtime -> reach`, and
nothing back. `evaluator.py` imports `RuntimeState` under TYPE_CHECKING for
exactly that reason: the type is needed by a checker, the module is not needed
at runtime.

Nothing here decides anything, and nothing here reads a payload.
"""
