"""Where a trajectory comes from, and the one shape it arrives in.

Two sources exist and the harness cannot tell them apart:

    SyntheticFlows   the trajectories under examples/, written by the author
    CaptureFile      events recorded by a proxy sitting on a real MCP exchange

That is the point. A harness that took a different code path for real data would
be a harness whose synthetic results say nothing about the real one. What the two
sources do NOT share is the marking: every event carries `data_source`, it is
never defaulted, and a capture file that fails to state it is refused rather than
assumed to be real.

The refusal matters more than it looks. The cheapest possible mistake in this
project is a synthetic trajectory that ends up counted as evidence, and the
cheapest way to make it is a loader that fills in a missing field with the value
it expects. So there is no default anywhere in this module.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field as _field
from pathlib import Path
from typing import Iterable, Iterator, Protocol

from evidence.field import DATA_SOURCES, SRC_OBSERVED, SRC_SYNTHETIC

from arsf_paths import RUNTIME_EVENT_SCHEMA as SCHEMA  # noqa: E402


class TraceError(ValueError):
    """A trace source said something this project will not guess at."""


@dataclass(frozen=True)
class RuntimeEvent:
    """One tool call as the gateway saw it. See schema/runtime_event.schema.json."""

    tool: str
    arguments: dict
    data_source: str
    server: str | None = None
    result: str | None = None
    is_error: bool = False
    sequence: int | None = None
    occurred_at: str | None = None
    capture: dict | None = None

    def __post_init__(self) -> None:
        if not self.tool:
            raise TraceError("an event with no tool name")
        if self.data_source not in DATA_SOURCES:
            raise TraceError(
                f"{self.tool}: data_source {self.data_source!r} is not one of "
                f"{list(DATA_SOURCES)}")
        if not isinstance(self.arguments, dict):
            raise TraceError(f"{self.tool}: arguments must be an object")

    @property
    def identity(self) -> tuple[str | None, str]:
        return (self.server, self.tool)

    def as_call(self) -> dict:
        """The form `observe()` and `read_result()` already take."""
        call = {"tool": self.tool, "arguments": self.arguments}
        if self.result is not None:
            call["result"] = self.result
        if self.server:
            call["server"] = self.server
        return call


@dataclass(frozen=True)
class Trace:
    """One session: the ordered events of a single accumulation of state.

    Two sessions are two separate accumulations. Folding them into one would
    hand the second session the identities the first produced, which is the one
    mistake that manufactures a handover that never happened.
    """

    session: str
    data_source: str
    events: tuple[RuntimeEvent, ...]
    note: str = ""
    capture: dict | None = None
    origin: str = ""

    def __post_init__(self) -> None:
        if not self.events:
            raise TraceError(f"{self.session}: a trace with no events")
        mixed = {event.data_source for event in self.events} - {self.data_source}
        if mixed:
            raise TraceError(
                f"{self.session}: the session is marked {self.data_source} and holds "
                f"events marked {sorted(mixed)}. A trajectory that mixes recorded and "
                "written calls is neither, and nothing downstream could say which half "
                "a result came from")

    def __len__(self) -> int:
        return len(self.events)

    def __iter__(self) -> Iterator[RuntimeEvent]:
        return iter(self.events)


class TraceSource(Protocol):
    def traces(self) -> Iterator[Trace]:
        ...


# --- the synthetic side ----------------------------------------------------

class SyntheticFlows:
    """The trajectories under examples/. Always SYNTHETIC, with no way to say otherwise.

    The legacy shape -- `{note, calls: [{tool, arguments, result}]}` -- is read
    here rather than migrated, because those files are the pre-policy record that
    `experiments/decision_cases.json` cites by path. Rewriting them would edit
    the evidence the expectations were written against.
    """

    data_source = SRC_SYNTHETIC

    def __init__(self, *paths: Path | str) -> None:
        self.paths = [Path(p) for p in paths]

    @classmethod
    def under(cls, directory: Path | str, pattern: str = "*.json") -> "SyntheticFlows":
        return cls(*sorted(Path(directory).glob(pattern)))

    def traces(self) -> Iterator[Trace]:
        for path in self.paths:
            data = json.loads(path.read_text(encoding="utf-8"))
            calls = data["calls"] if isinstance(data, dict) and "calls" in data else data
            if not isinstance(calls, list):
                raise TraceError(f"{path}: no calls array")
            events = tuple(
                RuntimeEvent(tool=call["tool"], arguments=call.get("arguments") or {},
                             server=call.get("server"), result=call.get("result"),
                             sequence=index, data_source=SRC_SYNTHETIC)
                for index, call in enumerate(calls))
            yield Trace(session=path.stem, data_source=SRC_SYNTHETIC, events=events,
                        note=(data.get("note", "") if isinstance(data, dict) else ""),
                        origin=str(path))


# --- the captured side -----------------------------------------------------

class CaptureFile:
    """Events a proxy recorded on a real MCP exchange.

    Accepts the two forms the schema declares -- a session object, or a bare
    array of events -- and JSON Lines, which is what a proxy writing as it goes
    produces. In JSON Lines each line is one event and the session is the file.

    `data_source` is read, never supplied. A file that does not say what it is
    gets refused: a capture is the only thing in this project allowed to carry
    the OBSERVED marking, and the marking is the whole reason to trust it.
    """

    def __init__(self, path: Path | str, *, session: str | None = None) -> None:
        self.path = Path(path)
        self.session = session or self.path.stem

    def _documents(self) -> Iterable[dict | list]:
        text = self.path.read_text(encoding="utf-8").strip()
        if not text:
            raise TraceError(f"{self.path}: empty")
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            document = None          # more than one JSON value: JSON Lines
        if document is not None:
            # A one-event JSON Lines file parses as a whole document. `events` is
            # what makes a session a session, so a dict without it is one event.
            yield [document] if isinstance(document, dict) and "events" not in document \
                else document
            return
        events = []
        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise TraceError(f"{self.path}:{number}: {exc}") from exc
        yield events

    @staticmethod
    def _event(raw: dict, index: int) -> RuntimeEvent:
        if "data_source" not in raw:
            raise TraceError(
                f"event {index} in a capture does not say what it is. `data_source` is "
                "not defaulted here: a recorded call and a written one are the same "
                "shape, and guessing which this is would be the one mistake that turns "
                "an invented trajectory into evidence")
        return RuntimeEvent(
            tool=raw.get("tool", ""), arguments=raw.get("arguments") or {},
            data_source=raw["data_source"], server=raw.get("server"),
            result=raw.get("result"), is_error=bool(raw.get("is_error", False)),
            sequence=raw.get("sequence", index), occurred_at=raw.get("occurred_at"),
            capture=raw.get("capture"))

    def traces(self) -> Iterator[Trace]:
        for document in self._documents():
            if isinstance(document, dict):
                if "data_source" not in document:
                    raise TraceError(f"{self.path}: the session does not say what it is")
                raw_events = document.get("events") or []
                events = tuple(self._event(raw, i) for i, raw in enumerate(raw_events))
                yield Trace(session=document.get("session") or self.session,
                            data_source=document["data_source"], events=events,
                            note=document.get("note", ""),
                            capture=document.get("capture"), origin=str(self.path))
                continue
            events = tuple(self._event(raw, i) for i, raw in enumerate(document))
            marks = {event.data_source for event in events}
            if len(marks) != 1:
                raise TraceError(
                    f"{self.path}: the events carry {sorted(marks)}; a file with no "
                    "session object cannot declare one marking for the trajectory")
            yield Trace(session=self.session, data_source=marks.pop(), events=events,
                        origin=str(self.path))


def validate_document(document, schema: dict | None = None) -> list[str]:
    """Schema errors in a runtime-event document, as readable strings.

    Separate from loading on purpose. The loaders refuse what they cannot read;
    this says what a file got wrong, which is what a capture proxy's own tests
    need and what the loaders should not be doing inline.
    """
    from jsonschema import Draft202012Validator

    schema = schema or json.loads(SCHEMA.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    return [f"{'/'.join(str(p) for p in error.path) or '(root)'}: {error.message}"
            for error in validator.iter_errors(document)]
