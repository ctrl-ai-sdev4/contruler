"""Server-supplied Static Capability Profiles, verified before ARSF uses them.

WHAT THIS PACKAGE IS. The component the Gateway docstring reserved a seat for:
"a future network client" that earns the profile set. It talks to the
CTRL+AI Static Capability Profile Server over its single-call contract
(`POST /v1/capability-profiles/resolve`, profile schema 1.0), verifies every
response against this repository's own copy of the metadata snapshot, and
hands the Runtime API the `core_result` entries -- the exact
`classify_tools` shape -- which it wraps as `runtime.profiles.ProfileSet`
(`verified_profile_set(..., source=SPS_RESOLVE_1_0 | SPS_CATALOGUE_1_1)`) for
`Evaluator`/`Gateway`, so that NOTHING downstream changes.

WHAT IT REFUSES TO DO, BY CONSTRUCTION.

  * It never falls back to local classification. A server failure, a missing
    profile, an expired record or a binding mismatch RAISES; it does not
    quietly produce a locally-classified catalogue that looks like a served
    one. The production Core has no local path either: `Evaluator` without a
    `ProfileSet` raises. Local classification exists only behind the explicit
    development entry `evaluation_dev.local_evaluator`, labelled LOCAL_DEV.
  * It never imports the server's package. Every hash it checks
    (tool_schema_hash, metadata_hash, profile_id, profile_version,
    integrity.profile_digest) is recomputed HERE from the server's published
    contract (API_CONTRACT.md "해시 정의"), so a drifting server cannot
    vouch for itself.
  * It does not trim, reshape or "upgrade" `core_result`. The dynamic stage
    gets the entry byte-for-byte as the server stored it, after verification.

The single-call contract means a catalogue of N tools is N requests; see
`catalogue.fetch_catalogue` for what that costs and what it pins.
"""

from .errors import (ProfileSupplyError, ServerUnavailable, InvalidResponse,
                     BindingMismatch, IntegrityMismatch, ExpiredProfile,
                     IncompleteCatalogue)
from .client import resolve_profile
from .validate import validated_core_result
from .catalogue import fetch_catalogue

__all__ = ["ProfileSupplyError", "ServerUnavailable", "InvalidResponse",
           "BindingMismatch", "IntegrityMismatch", "ExpiredProfile",
           "IncompleteCatalogue", "resolve_profile", "validated_core_result",
           "fetch_catalogue"]
