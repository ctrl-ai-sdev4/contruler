"""Runtime state, the trace it is built from, and the loop that walks it.

In dependency order:

    trace.py      the recorded exchange, as events with arguments and results
    state.py      what the gateway knows after N calls
    gateway.py    the loop: observe, evaluate, decide, advance
    session.py    one trajectory advanced call by call -- the replay loop and the
                  live gate share it, so neither can drift from the other
    pei_d1.py     a pure serialization seam: the fields[] this package already
                  produced, re-spelled as the Decision Engine's D1 request
                  shape with caller-supplied identifiers; it computes no
                  evidence, no digest, and is wired into no execution path

    supplied.py   the supplied catalogue (`SuppliedCatalogue`): the Static
                  Profile Server's profiles AND tool snapshot, as served, the
                  ONLY form in which static input enters `Gateway`/`Evaluator`.
                  It names its source (SPS_CATALOGUE_1_1, the legacy
                  SPS_RESOLVE_1_0, or the development-only LOCAL_DEV) and
                  refuses an empty, duplicated or non-covering set. Nothing is
                  classified or re-verified here: the server is trusted.
                  `Gateway(catalogue)` is required; there is no local
                  classification fallback and no local metadata file.

THE PRIVATE TREE HAS TWO MORE MODULES HERE, `precomputed.py` and
`precomputed_cache.py`. They turn an already-classified artifact set into the
list the Gateway accepts, and cache whole prepared catalogues in memory.
Neither is on the evaluation path -- they belong to the Capability Service,
which this repository does not publish -- so they are absent rather than
shipped unused.

Two modules left this package on 2026-10-03, each because it was something both
this package and another one read rather than something this package owns:

    evidence.py   -> evidence/field.py      removed the policy <-> runtime cycle
    candidate.py  -> reach/evaluator.py     removed a runtime <-> reach cycle
                                            before it could be created

The list above now names every module here. Until this edit it named two of
four, which is what a list maintained only when something is added looks like.

None of them decides anything. `policy/decision.py` is the only module that
produces a verdict, and it produces one only from `policy/policies.json`.
"""
