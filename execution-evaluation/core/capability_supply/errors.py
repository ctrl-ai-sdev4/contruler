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


# --- Catalogue / Profile Schema 1.1 (catalogue_v11.py) ----------------------

class CatalogueUnavailable(ProfileSupplyError):
    """1.1: the Profile Server answered 404 for the ACTIVE lookup or for the
    catalogue_id it had just named -- there is no catalogue to verify. NOT a
    transport failure, and never a reason to fall back to 1.0."""


class CataloguePending(CatalogueUnavailable):
    """P9 explicitly reports METADATA_REQUIRED / METADATA_NOT_AVAILABLE.

    Bounded preparation wait is permitted, but no profile or ALLOW is invented.
    Revocation, P8 absence and malformed responses never use this subtype.
    """


class CatalogueMismatch(BindingMismatch):
    """1.1: the catalogue-level bindings disagree -- ACTIVE vs P8 catalogue vs
    snapshot (catalogue_id, snapshot_id, source, classifier, schema version,
    tool_count), or the snapshot's recomputed metadata_hash differs from a
    reported one, or one catalogue_id was served with different content."""
