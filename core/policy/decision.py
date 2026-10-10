"""A BOUNDARY MARKER. NOT AN IMPLEMENTATION OF ANYTHING.

=============================================================================
THIS FILE IS NOT PART OF ARSF. IT IS THE EDGE OF WHAT THIS REPOSITORY PUBLISHES.
=============================================================================

The private tree's `policy/decision.py` is a 427-line rule engine. This file is
a stub with the same import surface and no behaviour, so that:

    1. `runtime/session.py` can stay BYTE-IDENTICAL to the private source
       rather than being edited to make the split work, and

    2. the boundary is executable. Calling `Session.decide()` in this
       repository does not silently return something that looks like a verdict;
       it raises, and the exception says where the line is and what to call
       instead.

If you are reading this file hoping to find out how ARSF decides, the answer is
that this repository does not decide. It produces the evidence a decision would
be made from. `core/evaluation.py` is the entry point, and what it returns is a
`PolicyEvaluationInput`.

DO NOT COPY THIS FILE BACK INTO A TREE THAT HAS THE REAL ONE.
"""

from __future__ import annotations


class PolicyLayerNotIncluded(NotImplementedError):
    """Raised when something asks this repository for a verdict."""


#: Kept so that `except PolicyError` in third-party code still names something.
#: It is the same class; there is no separate error hierarchy to mirror.
PolicyError = PolicyLayerNotIncluded

MESSAGE = (
    "This is the ARSF Evaluation Core. It produces evaluation evidence and "
    "stops there: no rule set, no verdict, no precedence and no enforcement is "
    "published in this repository.\n\n"
    "    Session.decide()      -> you are here. Not available.\n"
    "    evaluation.evaluate_call()  -> what to call instead. Returns every\n"
    "                                   evaluation layer plus the\n"
    "                                   PolicyEvaluationInput a decision would\n"
    "                                   be made from.\n\n"
    "A verdict is produced by a Policy service that consumes that input. "
    "Writing one is a deployment's own decision and is deliberately outside "
    "this repository."
)


def decide(view=None, policy=None, *, mode="SHADOW", call=None, overlay=None):
    """Always raises. See the module docstring."""
    raise PolicyLayerNotIncluded(MESSAGE)


def load(path=None):
    """Always raises. There is no rule file in this repository."""
    raise PolicyLayerNotIncluded(MESSAGE)
