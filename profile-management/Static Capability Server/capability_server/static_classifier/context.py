"""② Match context — defines what a rule looks at when it fires.

Normalizes one MCP tool metadata entry into the six vocabulary sets that rule
matching needs. Past this stage nothing depends on the shape of the raw metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from .tokenizer import Tokens, description_lexicon, split_identifier, tokenize_name

#: Fallback only. The list a server's permission declaration can be found under
#: is data, not code -- taxonomy/_meta.json scope_declaration_keys. These names
#: were literals here, one of them a vendor's, until an audit.
SCOPE_KEYS: tuple[str, ...] = ("_required_google_scopes", "scopes", "required_scopes")

#: MCP declares tool annotations as a typed object of behavioural hints. They are
#: read as `key=value` tokens so a rule can name one without this module holding
#: any vocabulary of its own; an unknown future hint becomes a token nothing
#: matches rather than an error.
ANNOTATION_KEYS: tuple[str, ...] = ("annotations", "toolAnnotations", "tool_annotations")


@dataclass(frozen=True)
class MatchContext:
    """Normalized context used for rule matching."""

    tool_name: str
    name: Tokens
    description: frozenset[str]
    params: frozenset[str]
    formats: frozenset[str]
    input_schema: dict
    scopes: tuple[str, ...]
    annotations: frozenset[str] = frozenset()
    param_descriptions: frozenset[str] = frozenset()

    def tokens_for(self, context_name: str) -> frozenset[str]:
        """Return the vocabulary set that corresponds to a context name."""
        if context_name == "name_prefix":
            return frozenset({self.name.prefix}) if self.name.prefix else frozenset()
        if context_name == "name_token":
            return self.name.lexicon
        if context_name == "desc_keyword":
            return self.description
        if context_name == "param_token":
            return self.params
        if context_name == "param_format":
            return self.formats
        if context_name == "annotation":
            return self.annotations
        if context_name == "param_desc":
            return self.param_descriptions
        return frozenset()


def _collect_formats(schema: dict | None) -> frozenset[str]:
    """Collect every format value found anywhere in the nested schema."""
    found: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            fmt = node.get("format")
            if isinstance(fmt, str):
                found.add(fmt.lower())
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema or {})
    return frozenset(found)


#: A parameter description is short by convention; past a couple of sentences it
#: turns into examples and edge-case notes, the same way a tool description does.
PARAM_DESC_CHARS = 300


def _collect_param_descriptions(tool: dict) -> frozenset[str]:
    """The vocabulary of the per-parameter prose, pooled into one set.

    This is the text an agent actually reads when it decides which tool to call
    and what to put in each field, so it describes the tool's use rather than its
    implementation. It is kept as its OWN channel rather than folded into
    `desc_keyword`, because the same word does not mean the same thing in the two
    places: the tool description says what the tool does, a parameter description
    says what one value is. Folding them together would silently change the
    meaning of every rule already written against the tool description -- the
    mistake that `resolve` and `user` both taught.
    """
    schema = tool.get("inputSchema") or tool.get("input_schema") or {}
    out: set[str] = set()
    for spec in (schema.get("properties") or {}).values():
        if isinstance(spec, dict) and isinstance(spec.get("description"), str):
            out |= description_lexicon(spec["description"], max_chars=PARAM_DESC_CHARS)
    return frozenset(out)


def _collect_annotations(tool: dict) -> frozenset[str]:
    """Read MCP tool annotations as `key=value` tokens.

    Only booleans are read. A hint carrying anything else (`title`, or a future
    string-valued hint) is skipped rather than stringified, because a rule
    matching on the text of a free-form field would be the description channel
    wearing a structured field's reliability.

    The MCP spec is explicit that these are hints and that a client must not
    treat them as guarantees from an untrusted server, which is why the channel
    is declared under DESCRIPTION -- the same trust root as the prose, the server
    author's own word -- and not under VENDOR_DECLARED, where an OAuth scope sits
    because an identity provider enforces it. What the channel does get is a
    higher reliability than prose: `destructiveHint: true` cannot be misread the
    way the word "resolve" was.
    """
    for key in ANNOTATION_KEYS:
        value = tool.get(key)
        if isinstance(value, dict):
            return frozenset(f"{k}={str(v).lower()}"
                             for k, v in value.items() if isinstance(v, bool))
    return frozenset()


def _collect_scopes(tool: dict, keys: "tuple[str, ...]" = SCOPE_KEYS) -> tuple[str, ...]:
    """Find the vendor permission declaration. The key name varies per server."""
    for key in keys:
        value = tool.get(key)
        if isinstance(value, (list, tuple)) and value:
            return tuple(str(v) for v in value)
    return ()


def ubiquitous_params(tools: "list[dict]", threshold: float = 0.8,
                      min_corpus: int = 5) -> frozenset[str]:
    """Find parameter tokens present in almost every tool of the corpus.

    A parameter that every tool has **carries no discriminating power.** Classifying
    on such a parameter contaminates the whole corpus with the same value.

    Observed example: all 123 tools of google_workspace_mcp take user_google_email,
    which made the 'user'/'email' tokens fire res.identity and dat.personal 122-123
    times. That parameter is plumbing describing the **caller's identity**, not the
    target of the tool.

    No parameter name is hardcoded; the set is derived from the data, the same way
    infer_namespace works.
    """
    if len(tools) < min_corpus:
        return frozenset()
    counter: dict[str, int] = {}
    for tool in tools:
        schema = tool.get("inputSchema") or tool.get("input_schema") or {}
        tokens: set[str] = set()
        for pname in (schema.get("properties") or {}):
            tokens.update(split_identifier(pname))
            tokens.add(pname.lower())
        for t in tokens:
            counter[t] = counter.get(t, 0) + 1
    need = len(tools) * threshold
    return frozenset(t for t, n in counter.items() if n >= need)


def ubiquitous_description_tokens(tools: "list[dict]", threshold: float = 0.8,
                                  min_corpus: int = 5) -> frozenset[str]:
    """Find description words that occur in almost every tool of the corpus.

    The same argument as ubiquitous_params, applied to prose. Nearly every
    description in a Google Workspace server says "user", so a rule keyed on
    that word fires everywhere and classifies nothing: res.identity was being
    asserted for a message-sending tool on the strength of the phrase "the
    user's Gmail account".

    Raising the assertion threshold cannot fix this -- it would discard the
    honest single-keyword classifications too. The token has to be recognized as
    carrying no information, which only the corpus can tell us.
    """
    if len(tools) < min_corpus:
        return frozenset()
    counter: dict[str, int] = {}
    for tool in tools:
        text = " ".join(filter(None, [tool.get("title"), tool.get("description")]))
        for token in description_lexicon(text):
            counter[token] = counter.get(token, 0) + 1
    need = len(tools) * threshold
    return frozenset(t for t, n in counter.items() if n >= need)


def ubiquitous_annotations(tools: "list[dict]", threshold: float = 0.8,
                           min_corpus: int = 5) -> frozenset[str]:
    """Find annotation values carried by almost every tool of the corpus.

    The same argument as ubiquitous_params and ubiquitous_description_tokens,
    applied to a structured field. Measured on google_workspace_mcp,
    `openWorldHint=true` holds for 122 of 123 tools: a hint every tool shares
    cannot separate the tools of that server, however meaningful the field is in
    the abstract. The rule that reads it stays declared, because on a server that
    sets it for some tools and not others it carries real information -- the
    corpus decides, not a hardcoded exception.
    """
    if len(tools) < min_corpus:
        return frozenset()
    counter: dict[str, int] = {}
    for tool in tools:
        for token in _collect_annotations(tool):
            counter[token] = counter.get(token, 0) + 1
    need = len(tools) * threshold
    return frozenset(t for t, n in counter.items() if n >= need)


def ubiquitous_param_descriptions(tools: "list[dict]", threshold: float = 0.8,
                                  min_corpus: int = 5) -> frozenset[str]:
    """Words carried by almost every tool's parameter prose.

    Measured on google_workspace_mcp, five words clear the line -- address,
    email, google, s, user -- and all five come from the one boilerplate sentence
    every tool repeats: "The user's Google email address. Required." That is the
    caller's identity, not the tool's subject, and it is the same text that made
    `res.identity` fire 122 times through the parameter-name channel.
    """
    if len(tools) < min_corpus:
        return frozenset()
    counter: dict[str, int] = {}
    for tool in tools:
        for token in _collect_param_descriptions(tool):
            counter[token] = counter.get(token, 0) + 1
    need = len(tools) * threshold
    return frozenset(t for t, n in counter.items() if n >= need)


class Suppression(NamedTuple):
    """The tokens a corpus has shown to carry no discriminating power.

    Bundled because every caller needs all of them and the sets are computed from
    the same corpus in the same way. Three separate call sites drifted apart twice
    -- analyze_corpus.py and explain_tool.py each kept reporting a rule the
    classifier had already suppressed -- which is a measurement disagreeing with
    the thing it measures.
    """
    params: frozenset[str]
    description: frozenset[str]
    annotations: frozenset[str]
    param_descriptions: frozenset[str]


def corpus_suppression(tools: "list[dict]", threshold: float = 0.8) -> Suppression:
    # The threshold reaches every channel. It used to be dropped here for the
    # parameter one, so a caller asking for 0.3 got 0.3 on three channels and
    # the default 0.8 on the fourth -- silently, because every caller today uses
    # the default and the two agree there.
    return Suppression(ubiquitous_params(tools, threshold),
                       ubiquitous_description_tokens(tools, threshold),
                       ubiquitous_annotations(tools, threshold),
                       ubiquitous_param_descriptions(tools, threshold))


def scope_keys(config) -> tuple[str, ...]:
    """Where a server may put its permission declaration, read from the taxonomy."""
    declared = (config.meta.get("scope_declaration_keys") or {}).get("keys")
    return tuple(declared) if declared else SCOPE_KEYS


def build_context(tool: dict, suppress_params: frozenset[str] = frozenset(),
                  suppress_description: frozenset[str] = frozenset(),
                  suppress_annotations: frozenset[str] = frozenset(),
                  suppress_param_descriptions: frozenset[str] = frozenset(),
                  keys: "tuple[str, ...]" = SCOPE_KEYS) -> MatchContext:
    """Normalize one MCP tool metadata entry into a MatchContext.

    suppress_params and suppress_description hold tokens with no discriminating
    power across the corpus; they are excluded from matching.
    """
    schema = tool.get("inputSchema") or tool.get("input_schema") or {}
    props = schema.get("properties") or {}

    param_tokens: set[str] = set()
    for pname in props:
        param_tokens.update(split_identifier(pname))
        param_tokens.add(pname.lower())

    desc = " ".join(filter(None, [tool.get("title"), tool.get("description")]))

    return MatchContext(
        tool_name=tool.get("name", ""),
        name=tokenize_name(tool.get("name", "")),
        description=description_lexicon(desc) - suppress_description,
        params=frozenset(param_tokens) - suppress_params,
        formats=_collect_formats(schema),
        input_schema=schema,
        scopes=_collect_scopes(tool, keys),
        annotations=_collect_annotations(tool) - suppress_annotations,
        param_descriptions=_collect_param_descriptions(tool) - suppress_param_descriptions,
    )
