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

from .classifier import classify_tool, classify_tools, readable, with_belief
from .models import AXES, Claim, Evidence

__all__ = ["AXES", "Claim", "Evidence",
           "classify_tool", "classify_tools", "readable", "with_belief"]
