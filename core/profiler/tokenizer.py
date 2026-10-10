"""① Deterministic Parser — split tool names and descriptions into tokens (rev.2 §25).

Naming conventions differ per MCP server, so all four styles are handled.

    snake_case      send_gmail_message
    camelCase       sendGmailMessage
    kebab-case      send-gmail-message
    dotted          gmail.messages.send

No vendor vocabulary is hardcoded in this module; it does pure string processing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# camelCase boundaries. Runs of capitals (URLValue) are split too.
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SEP = re.compile(r"[_\-./:\s]+")
_WORD = re.compile(r"[a-z0-9]+")

# Tokens carrying no meaning, excluded from matching
STOPWORDS = frozenset({
    "a", "an", "the", "of", "for", "to", "in", "on", "with", "by", "from",
    "and", "or", "is", "are", "be", "this", "that", "it", "its",
})


def split_identifier(text: str) -> list[str]:
    """Split an identifier into a list of lowercase tokens.

    >>> split_identifier("sendGmailMessage")
    ['send', 'gmail', 'message']
    >>> split_identifier("gmail.messages.send")
    ['gmail', 'messages', 'send']
    """
    if not text:
        return []
    spaced = _SEP.sub(" ", _CAMEL.sub(" ", text))
    return _WORD.findall(spaced.lower())


def singularize(word: str) -> str:
    """Very naive plural stripping, only to widen the reach of rule matching.

    >>> singularize("messages"), singularize("entries"), singularize("status")
    ('message', 'entry', 'status')
    """
    if len(word) <= 3:
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("sses") or word.endswith("shes") or word.endswith("ches"):
        return word[:-2]
    if word.endswith("ss") or word.endswith("us") or word.endswith("is"):
        return word
    if word.endswith("s"):
        return word[:-1]
    return word


def base_forms(word: str) -> set[str]:
    """Add the base form of an inflected word to the matching vocabulary.

    Tool descriptions state what a tool does in gerunds and past tenses far more
    often than in the bare verb: "Manages calendar events. Supports creating,
    updating, deleting, and RSVP." A rule keyed on `create` matched none of that,
    so every consolidated manage_* tool came out unclassified on ACTION while its
    description said plainly what it did.

    The stripping is deliberately shallow. It emits candidates, never a decision:
    a spurious stem simply matches no rule. Words of five characters or fewer are
    left alone, where the ratio of real verbs to accidents is worst.

    >>> sorted(base_forms("creating"))
    ['creat', 'create', 'creating']
    >>> sorted(base_forms("setting"))
    ['set', 'sett', 'sette', 'setting']
    >>> sorted(base_forms("send"))
    ['send']
    """
    out = {word}
    if len(word) <= 5:
        return out
    for suffix in ("ing", "ed"):
        if not word.endswith(suffix):
            continue
        stem = word[: -len(suffix)]
        out.add(stem)
        out.add(stem + "e")                       # creat -> create
        if len(stem) > 2 and stem[-1] == stem[-2]:
            out.add(stem[:-1])                    # sett -> set
    return out


@dataclass(frozen=True)
class Tokens:
    """Result of splitting a tool name."""

    raw: str
    parts: tuple[str, ...]

    @property
    def prefix(self) -> str:
        """First token. Usually a verb and the primary signal for the action axis."""
        return self.parts[0] if self.parts else ""

    @property
    def suffix(self) -> str:
        return self.parts[-1] if self.parts else ""

    @property
    def lexicon(self) -> frozenset[str]:
        """Vocabulary set used for matching: both the original and singular forms,
        with stopwords removed."""
        out: set[str] = set()
        for p in self.parts:
            if p in STOPWORDS:
                continue
            out |= base_forms(p)
            out.add(singularize(p))
        return frozenset(out)

    def __contains__(self, token: str) -> bool:
        return token in self.lexicon


def tokenize_name(name: str) -> Tokens:
    """Turn a tool name into Tokens."""
    return Tokens(raw=name, parts=tuple(split_identifier(name)))


def description_lexicon(description: str | None, max_chars: int = 600) -> frozenset[str]:
    """Extract the matching vocabulary from a description.

    Long descriptions are truncated to the head: an MCP docstring puts the essentials
    in its first paragraph, while the tail is parameter notes and examples, which are
    mostly noise.
    """
    if not description:
        return frozenset()
    head = description[:max_chars]
    out: set[str] = set()
    for p in split_identifier(head):
        if p in STOPWORDS:
            continue
        out |= base_forms(p)
        out.add(singularize(p))
    return frozenset(out)


def parameter_names(input_schema: dict | None) -> tuple[str, ...]:
    """Top-level parameter names of inputSchema."""
    if not input_schema:
        return ()
    return tuple((input_schema.get("properties") or {}).keys())


def parameter_lexicon(input_schema: dict | None) -> frozenset[str]:
    """Vocabulary set built by tokenizing the parameter names."""
    out: set[str] = set()
    for name in parameter_names(input_schema):
        for p in split_identifier(name):
            if p in STOPWORDS:
                continue
            out.add(p)
            out.add(singularize(p))
    return frozenset(out)
