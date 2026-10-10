"""THE REPOSITORY BOUNDARY. The decision layer is not in this repository.

    decision.py   a boundary marker. It raises.

ARSF's private tree has a real `policy/decision.py`: a rule engine that reads
`config/policy/policies.json` and produces ALLOW / HOLD / ASK / BLOCK under a
declared precedence. Neither that engine nor those rules is published here, for
one reason: this repository answers "what happened and what does the evidence
say", and a decision answers "what should be done about it". The second
question belongs to a Policy service, and the rules it would read are a
deployment's own.

`runtime/session.py` is byte-identical to the private source and still imports
`policy.decision.decide` at module scope. Rather than edit that file, this
package stands in its place so the import resolves and the boundary is
ENFORCED BY CODE: `Session.decide()` raises here, and the module that works is
`core/evaluation.py`.
"""
