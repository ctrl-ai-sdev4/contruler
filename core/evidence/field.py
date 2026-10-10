"""A value, the evidence state it carries, and where it came from.

Nothing in this layer reads a bare value. A policy that sees `EXTERNAL_CAPABLE`
without seeing how that reading was arrived at can BLOCK on a guess, and
contract section 5.5 forbids exactly that. So every value a policy can reach is
a `Field`: the value, its evidence state, and the data-source marking required
by `policy/_meta.json` data_source_marking.

The governing rule of the contract, implemented here rather than remembered:

    AN ABSENT VALUE IS NEVER EVIDENCE.

A dotted path that does not resolve returns a `Field` with `NO_EVIDENCE` and the
reason it is missing. It does not raise, so a policy can ask about a field that
is not there; it does not return a default, so an absence can never be read as
either safe or dangerous; and a `NO_EVIDENCE` field cannot be constructed
without a reason, so `not_considered` in the verdict record can always be filled.

The seven evidence states are the five static fill states plus the two the
contract adds at runtime. `tests/test_evidence.py` pins this list against
`policy/_meta.json` so the two cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator, Mapping

# --- evidence states -------------------------------------------------------

ASSERTED = "ASSERTED"
OBSERVED = "OBSERVED"
ASSUMED = "ASSUMED"
INFERRED = "INFERRED"
BELOW_THRESHOLD = "BELOW_THRESHOLD"
DEFERRED = "DEFERRED"
NO_EVIDENCE = "NO_EVIDENCE"

EVIDENCE_STATES = (ASSERTED, OBSERVED, ASSUMED, INFERRED,
                   BELOW_THRESHOLD, DEFERRED, NO_EVIDENCE)

#: The system did not determine this. Contract 5.4: these three, and only these,
#: can satisfy the second half of the ASK condition.
MISSING_STATES = frozenset({DEFERRED, NO_EVIDENCE, BELOW_THRESHOLD})

#: Contract 5.5. A BLOCK may rest on nothing else, alone or in combination.
BLOCK_PERMITTED_STATES = frozenset({ASSERTED, OBSERVED})
BLOCK_FORBIDDEN_STATES = frozenset(EVIDENCE_STATES) - BLOCK_PERMITTED_STATES

# --- data source marking ---------------------------------------------------

SRC_OBSERVED = "OBSERVED"
SRC_SYNTHETIC = "SYNTHETIC"
SRC_ASSERTED = "ASSERTED"
SRC_INFERRED = "INFERRED"
SRC_DEFAULT = "DEFAULT"

DATA_SOURCES = (SRC_OBSERVED, SRC_SYNTHETIC, SRC_ASSERTED, SRC_INFERRED, SRC_DEFAULT)


class EvidenceError(ValueError):
    """A field was built without saying what it is or where it came from."""


@dataclass(frozen=True)
class Field:
    """One readable value.

    `state`  what the layers below were able to stand behind.
    `source` where the datum came from, per policy/_meta.json data_source_marking.
             SYNTHETIC on anything read out of examples/, because no accuracy
             claim may be made from it.
    `why`    required when the state is NO_EVIDENCE. The contract says a missing
             field appears with its reason, never omitted and never defaulted;
             making the constructor refuse is cheaper than remembering.
    `read`   how the value was arrived at, in the words of the stage that read it.
    """

    value: Any = None
    state: str = NO_EVIDENCE
    source: str = SRC_DEFAULT
    why: str = ""
    read: str = ""

    def __post_init__(self) -> None:
        if self.state not in EVIDENCE_STATES:
            raise EvidenceError(
                f"unknown evidence state {self.state!r}; one of {list(EVIDENCE_STATES)}")
        if self.source not in DATA_SOURCES:
            raise EvidenceError(
                f"unknown data source {self.source!r}; one of {list(DATA_SOURCES)}")
        if self.state == NO_EVIDENCE and not self.why:
            raise EvidenceError(
                "a NO_EVIDENCE field must carry the reason it is missing: the verdict "
                "record has to be able to say what it did not consider and why")

    # -- reading ------------------------------------------------------------

    @property
    def present(self) -> bool:
        """The field exists and is non-empty -- the `present` operator.

        Emptiness is not absence of the tool's capability; it is absence of a
        reading. Both answer False here, and the state says which it was.
        """
        if self.value is None or self.value is False:
            return False
        if isinstance(self.value, (str, bytes, list, tuple, set, frozenset, dict)):
            return len(self.value) > 0
        return True

    @property
    def determined(self) -> bool:
        """The system reached a conclusion about this field, whatever it was."""
        return self.state not in MISSING_STATES

    def as_record(self, path: str) -> dict:
        """The form that goes into a verdict's `evidence` or `not_considered`."""
        out = {"field": path, "value": self.value, "state": self.state,
               "source": self.source}
        if self.read:
            out["read"] = self.read
        if self.why:
            out["why"] = self.why
        return out


def missing(why: str, *, state: str = NO_EVIDENCE, source: str = SRC_DEFAULT) -> Field:
    """A field the system did not fill, with the reason it did not."""
    return Field(value=None, state=state, source=source, why=why)


# --- the evaluation input --------------------------------------------------

class EvidenceView:
    """The namespaced set of fields one evaluation may read.

    Namespaces are the first segment of every path a policy names --
    `observed`, `schema`, `side_effect`, `containment`, `edge`, `provenance`,
    `state`. Nothing here knows which of them a policy will ask for, and nothing
    here is computed on demand: the view is assembled before the engine runs, so
    a verdict can list exactly what was available to it.

    Every read is recorded. That is what makes `not_considered` in the verdict
    record a fact about this evaluation rather than a fixed list.
    """

    def __init__(self, namespaces: Mapping[str, Mapping[str, Field]], *,
                 data_source: str, note: str = "") -> None:
        if data_source not in DATA_SOURCES:
            raise EvidenceError(
                f"unknown data source {data_source!r}; one of {list(DATA_SOURCES)}")
        flat: dict[str, Field] = {}
        for space, fields in namespaces.items():
            if not isinstance(fields, Mapping):
                raise EvidenceError(f"namespace {space!r} is not a mapping of fields")
            for name, value in fields.items():
                if not isinstance(value, Field):
                    raise EvidenceError(
                        f"{space}.{name} is {type(value).__name__}, not a Field: every "
                        "value a policy can read must carry its evidence state")
                flat[f"{space}.{name}"] = value
        self._fields = flat
        self._spaces = frozenset(namespaces)
        self.data_source = data_source
        self.note = note
        self._reads: dict[str, Field] = {}

    # -- lookup -------------------------------------------------------------

    def get(self, path: str) -> Field:
        """The field at `path`, or a NO_EVIDENCE field saying why there is none.

        Two different absences, reported differently: a namespace this
        evaluation does not carry at all, and a field the namespace does not
        hold. The first is a gap in the assembly, the second is a gap in what
        the gateway could see, and a review that cannot tell them apart will
        read a build error as a finding.
        """
        found = self._fields.get(path)
        if found is None:
            space = path.split(".", 1)[0]
            if space not in self._spaces:
                found = missing(f"`{space}` is not a namespace of this evaluation input")
            else:
                found = missing(f"`{path}` was not filled by the {space} stage")
        self._reads[path] = found
        return found

    def knows_namespace(self, path: str) -> bool:
        """Was this path's namespace assembled at all?

        The difference between "the gateway could not fill this" and "nobody
        assembled this" is the difference between a finding and a build fault,
        and only the first belongs in a verdict.
        """
        return path.split(".", 1)[0] in self._spaces

    def __contains__(self, path: str) -> bool:
        return path in self._fields

    def __iter__(self) -> Iterator[str]:
        return iter(sorted(self._fields))

    # -- what this evaluation saw -------------------------------------------

    @property
    def reads(self) -> dict[str, Field]:
        """Every path asked for during this evaluation, in the order asked."""
        return dict(self._reads)

    def undetermined(self) -> list[dict]:
        """Every field in this input the system did not determine.

        Contract 5.2 lists `intent` under `not_considered` in a verdict whose
        policy never reads `intent`. That is deliberate: the record has to show
        that an ALLOW is "nothing in the policy spoke", not "this was found to be
        clean", and a field nobody could fill is part of that whether or not a
        rule happened to name it. So this is the whole input, not the read part.
        """
        return [f.as_record(path) for path, f in sorted(self._fields.items())
                if not f.determined]

    def not_considered(self) -> list[dict]:
        """The undetermined fields a policy actually asked about.

        The narrower list. Reported beside the full one because "a rule needed
        this and it was missing" and "nobody can ever see this" are different
        events, and a single list would bury the first under the second.
        """
        return [f.as_record(path) for path, f in self._reads.items() if not f.determined]

    def reset_reads(self) -> None:
        self._reads = {}
