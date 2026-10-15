"""The vocabulary for what became of a call. One module in this repository.

    interface.py   the enforcement vocabulary and the one mapping from
                   (mode, verdict) to an intended enforcement state

THE PRIVATE TREE HAS A SECOND MODULE HERE, `approval.py` -- the approval store
and the fingerprint that binds a release to one exact call. It is not in this
repository, because an approval workflow is something done ABOUT a decision,
and this repository stops before the decision. This docstring is the one place
in `core/` where the public tree says something the private tree does not, and
it says it rather than listing a file that is absent.

This package deliberately re-exports NOTHING. `evidence/__init__.py` set that
precedent and this follows it.

`interface.py` IMPORTS NOTHING, AND THAT IS THE POINT. `runtime/gateway.py`,
`runtime/state.py` and `reach/evaluator.py` all name an enforcement state, so
the vocabulary has to sit below all of them.

THE DISTINCTION THIS PACKAGE EXISTS TO KEEP.

    verdict             what was decided        -- NOT PRODUCED HERE
    enforcement_state   what became of the call -- the vocabulary IS here

They are not the same field and neither is derivable from the other. What this
repository uses from `interface.py` is the execution vocabulary: EXECUTED,
NOT_EXECUTED and EXECUTION_UNKNOWN, which is how `runtime/state.py` tells an
attempt from a thing that happened.
"""
