"""Security invariants: whether a protection this system owes the user is broken.

One module:

    evaluator.py   the requirement vocabulary (MET / UNMET / UNKNOWN), the
                   outcome vocabulary (VIOLATED / NOT_VIOLATED / INDETERMINATE /
                   NOT_APPLICABLE), and SEC-INV-04

This package deliberately re-exports NOTHING. There is one spelling for every
import:

    from invariant.evaluator import evaluate     yes
    from invariant import evaluate               no -- will not work

`evidence/__init__.py` set that precedent on 2026-10-03 and this follows it.

WHY THIS IS NOT INSIDE `policy/`. It was, until 2026-10-03, and it never
belonged: `policy/__init__.py` describes that package as "a policy file, and an
engine that only reads it" and has never mentioned this module. An invariant is
not a verdict and nothing here derives one -- `evaluator.py` says so in its own
first line. The two layers answer different questions, and `config/policy/
invariants.json` is declared separately from `policies.json` for the same reason.

The declarations stay at `config/policy/invariants.json`. Moving a Python package
is not a reason to move a configuration path that a measurement record already
names.

Nothing here decides anything, and nothing here reads a payload.
"""
