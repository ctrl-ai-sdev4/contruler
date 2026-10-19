"""Why a served profile was refused. Every refusal is loud; none falls back."""


class ProfileSupplyError(RuntimeError):
    """A served profile could not be used. The caller decides what that means;
    this package never substitutes a locally classified result for it."""


class ServerUnavailable(ProfileSupplyError):
    """The Profile Server could not be reached, timed out, or answered with a
    transport/server error. NOT a statement about the tool or its profile."""


class InvalidResponse(ProfileSupplyError):
    """The response does not have the contract's shape: wrong envelope keys,
    wrong request_id echo, unsupported profile schema version, or a
    core_result that is not a complete classify_tools entry."""


class BindingMismatch(ProfileSupplyError):
    """The profile is well-formed but bound to something else: a different
    tool identity, a different Tool inputSchema/outputSchema, or a different
    metadata snapshot than the one this evaluation runs on."""


class IntegrityMismatch(ProfileSupplyError):
    """A recomputed hash disagrees with the one the server sent:
    profile_id, profile_version or integrity.profile_digest."""


class ExpiredProfile(ProfileSupplyError):
    """expires_at has passed; an expired profile is not a current profile."""


class IncompleteCatalogue(ProfileSupplyError):
    """The assembled catalogue does not cover the metadata snapshot exactly
    once per tool: a tool is missing, duplicated, or extra."""
