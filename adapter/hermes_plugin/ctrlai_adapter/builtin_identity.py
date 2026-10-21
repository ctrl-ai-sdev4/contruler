"""Lookup-time builtin observations only; not Guard decisions or dispatch pins."""
from dataclasses import dataclass


@dataclass(frozen=True)
class BuiltinIdentityObservation:
    matches_at_lookup: bool
    reason: str
    tool_name: str | None = None
    toolset: str | None = None
    scope: str | None = None

    @property
    def dispatch_identity_guaranteed(self) -> bool:
        return False
