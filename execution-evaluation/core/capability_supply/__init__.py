"""Server-supplied Static Capability Profiles: the SPS client / supply layer.

RESPONSIBILITY (2026-10-30). The Static Profile Server owns static processing
-- metadata collection and normalisation, classification, static consistency
checks, versioning and serving. This package is ARSF's side of the wire:

    catalogue_v11   PRODUCTION. Catalogue / Profile Schema 1.1: P9 ACTIVE
                    lookup, P8 whole-catalogue fetch, ACCEPTANCE for use
                    (transport, format, correspondence, completeness,
                    currency) -> `AcceptedCatalogue` (profiles + the server's
                    tool snapshot + server-issued identifiers as provenance).
                    Nothing static is recomputed or re-judged here.
    client/validate/catalogue   LEGACY resolve-1.0 (single-call contract,
                    profile schema 1.0). Depends on a locally held metadata
                    snapshot and binds each profile to it by the 1.0 contract's
                    own hashes. Selected only explicitly
                    (ARSF_PROFILE_SUPPLY_MODE=resolve-1.0); not the production path.
    hashing / hashing_v11   the contract's hash recipes. In production they
                    are NOT applied to server answers; they remain for the
                    legacy 1.0 validator, for test fixtures and for the
                    `joint_verify` diagnostic.
    errors          the failure vocabulary the Runtime API maps to fixed codes.

WHAT IT REFUSES TO DO, BY CONSTRUCTION.

  * It never falls back to local classification. A server failure, a missing
    profile, an expired record or a correspondence mismatch RAISES; it does
    not quietly produce a locally classified catalogue that looks like a
    served one. The production Core has no local path either: `Evaluator`
    without a `SuppliedCatalogue` raises. Local classification exists only
    behind the explicit development entry `evaluation_dev.local_evaluator`,
    labelled LOCAL_DEV.
  * It never imports the server's package, and it never re-derives the
    server's static content: a profile is used as the configured server
    served it. (The old "every hash recomputes here" guarantee is gone with
    the trust model; see docs/CATALOGUE_V11_CONSUMER.md for what a pass means.)
  * It does not trim, reshape or "upgrade" `core_result`. The dynamic stage
    gets the entry byte-for-byte as the server stored it.
"""

from .errors import (ProfileSupplyError, ServerUnavailable, InvalidResponse,
                     BindingMismatch, IntegrityMismatch, ExpiredProfile,
                     IncompleteCatalogue)

__all__ = ["ProfileSupplyError", "ServerUnavailable", "InvalidResponse",
           "BindingMismatch", "IntegrityMismatch", "ExpiredProfile",
           "IncompleteCatalogue", "resolve_profile", "validated_core_result",
           "fetch_catalogue"]

#: The LEGACY 1.0 entry points are exported lazily: importing this package
#: for the production 1.1 path must not load the 1.0 client, validator or
#: hash recipes.
_LEGACY = {"resolve_profile": ".client", "validated_core_result": ".validate",
           "fetch_catalogue": ".catalogue"}


def __getattr__(name):
    if name in _LEGACY:
        import importlib
        return getattr(importlib.import_module(_LEGACY[name], __name__), name)
    raise AttributeError(name)
