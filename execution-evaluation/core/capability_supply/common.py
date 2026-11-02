"""Shared, contract-neutral helpers of the supply layer: the eight axes a
core_result carries, the keys the dynamic stage reads, and ISO-8601 timestamp
parsing. Used by the production 1.1 acceptance (`catalogue_v11`) and by the
legacy 1.0 validator (`validate`); imports nothing static and nothing legacy.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from profiler.models import AXIS_LABELS

from .errors import InvalidResponse

#: The eight axes every `static_profile` / `fill_state` / `detail` carries.
AXES: frozenset[str] = frozenset(AXIS_LABELS.values())

#: The classify_tools entry keys the dynamic stage reads. `service` is
#: optional (an inferred label); everything else is required.
CORE_RESULT_REQUIRED: frozenset[str] = frozenset({
    "tool", "server", "static_profile", "possible", "fill_state", "detail",
    "relationships", "runtime_profile"})


def timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str):
        raise InvalidResponse(f"{name} must be an ISO-8601 timestamp string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidResponse(f"{name} is not a valid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvalidResponse(f"{name} must carry a timezone")
    return parsed
