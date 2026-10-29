"""ARSF Static Tool Profiler.

MCP Tool Metadata -> Static Capability Tool Profile.

Not tied to any particular MCP server. All server-specific knowledge (vendor names,
scope strings, resource vocabulary) exists only as data in taxonomy/*.json and
rules/*.json, never in this package.

Pipeline (rev.2 §25, §67):
    metadata -> tokenizer -> rule_engine     -> claims ┐
                          -> schema_analyzer -> claims ┼-> classify (Dempster-Shafer)
                          -> scope_enricher  -> claims ┘   -> impact
                          -> relationships                 -> Profile

There is one classifier. `classify.py` turns claims into candidate support and
`belief.py` combines that support into [Bel, Pl] plus the ignorance left over.
"""

from .models import AXES, AXIS_LABELS, Claim, Evidence
from .identity import AmbiguousTool, by_identity, identity, resolve
from .profile_forms import document, readable, with_belief

__all__ = ["AXES", "AXIS_LABELS", "Claim", "Evidence",
           "AmbiguousTool", "by_identity", "identity", "resolve",
           "document", "readable", "with_belief",
           "classify_tool", "classify_tools"]

#: The static classifier is loaded ONLY when asked for by name. Importing any
#: profiler submodule the dynamic evaluation needs (flow, runtime, result,
#: edge, ...) runs this package's __init__; an eager `from .classifier import`
#: here would pull the whole static-generation pipeline into every production
#: process. `profiler.classify_tools` still works, lazily, for development.
_STATIC_ONLY = {"classify_tool", "classify_tools"}


def __getattr__(name):
    if name in _STATIC_ONLY:
        from . import classifier
        return getattr(classifier, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
