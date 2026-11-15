"""PD -> EN in one call: a SEPARATE supply boundary for `DecisionService.decide_and_enforce(d1)`.

Transition stages 1-4 (2026-11-01); EN common entry since PD 508bc62 (2026-11-03). Selected with ARSF_DECISION_SOURCE=
pd-inprocess-enforce (stage 3): `control.control_from_environment()` builds it
at server start (`enforced_supply_from_environment`) and `ControlCoordinator`
uses it for /control instead of `DecisionSource.decide()` + EV's own
Enforcement call. The `pd-inprocess` mode (PD DecisionResult, EV hands it to
EN's common entry) stays a separate mode. Stage 4 follows PD 1bc012c (return /
failure / loading / close); PD 508bc62 makes PD call EN's `build_adapter_result`
for every Decision, so every EN result carries decision_id / evaluation_id.

Why a separate interface (not `DecisionSource.decide()`)
`DecisionSource.decide(d1)` promises a PD **DecisionResult** and its caller
runs Enforcement on it. `decide_and_enforce(d1)` returns the EN result that
Enforcement already produced inside PD (plus the PD result it came from).
Returning that from `decide()` would make the control layer run EN a second
time. So it has its own method (`enforce`), result type (`EnforcedResult`)
and failure type (`EnforcementBoundaryError`); none of them is a DecisionSource.

PD contract consumed (PD 1bc012c + 508bc62, `policy-decision/enforce.py`)
- return: exactly `{"pd_result": <this call's DecisionResult>, "en_result": <the
  EN result built from it>}`. Any other outer shape is refused
  (EV_PD_ENFORCE_RETURN_INVALID) -- no older "EN result only" shape is accepted.
  `en_result` drives control; `pd_result` is server-side audit only (never
  re-judged, never turned into a directive, never put into PEI/D1, /control,
  the status read or the Adapter).
- failures: `enforce.DecisionUnavailable` (subclass of EN PDDecisionError) when
  PD produced no Decision -- carries PD's `code`, `retryable` (True / False /
  None = not provided), ids and `pd_result`; EN `DecisionLinkError` for id /
  input-shape problems; other EN errors. Classified by the REAL classes of the
  verified modules (type identity, DecisionUnavailable before PDDecisionError),
  never by class-name strings.

What the boundary does
- Reuses the server's ONE `DecisionService` (owned by a
  `PDInProcessDecisionSource`: lifetime, history, retry cache, readiness,
  close). Exactly one `decide_and_enforce()` per `enforce()`; never calls
  `decide_for_enforcement()` or an EN builder itself; D1 passed as a private
  deep copy and checked unchanged afterwards.
- Splits the return into `EnforcedResult` (deep copies): `en_result`,
  `pd_result`, `requested` (ids EV put into its D1 -- caller context),
  returned trace ids (from the EN result only; None when EN does not carry
  them, which the control layer rejects -- the PD result's ids are kept apart
  as `pd_ids` and are never used to fill them), provenance.
  Correspondence of ids (PRE, evaluation, PD result, EN tool_call, EN ids) is
  checked by the control layer (control.check_en_result /
  control.check_pd_correspondence). Nothing is looked up
  by (session_id, call_id), nothing is generated.

Loading (stage 2, updated for PD 1bc012c in stage 4)
The constructor loads PD's `enforce` with the product loader
(`pd_inprocess.load_pd_enforce`): PD finder only, PD itself loads EN from its
file; EV checks the EN file is the one it is configured with, refuses other
loaded copies and verifies the wiring BY IDENTITY (EN's build_adapter_result in
the expected EN file and referred to by enforce.decide_and_enforce,
PDDecisionError, DecisionUnavailable; since PD 508bc62 the former
build_allow_deny_result alias / BUILDERS map are not required). Any
problem is a PDLoadError at construction. Before and after every call the
boundary checks the verified objects are still in place (else
EV_PD_ENFORCE_CONFLICT, result discarded). Construct it before serving.

Local check (no server):  python -B -m runtime_api.pd_enforce   (from core/)
"""

from __future__ import annotations

import copy
import logging
import sys
from typing import Any, Mapping

from .pd_inprocess import (PDEnforceModules, PDInProcessDecisionSource, PDLoadError,
                           load_pd_enforce)

logger = logging.getLogger("arsf.runtime_api")

#: EV-internal failure codes of this boundary (not PD or EN codes).
EV_DECISION_SOURCE_NOT_READY = "EV_DECISION_SOURCE_NOT_READY"
EV_DECISION_SOURCE_CLOSED = "EV_DECISION_SOURCE_CLOSED"
EV_PD_ENFORCE_IMPORT_ERROR = "EV_PD_ENFORCE_IMPORT_ERROR"
EV_PD_ENFORCE_CONFLICT = "EV_PD_ENFORCE_CONFLICT"
EV_PD_DECISION_UNAVAILABLE = "EV_PD_DECISION_UNAVAILABLE"      # enforce.DecisionUnavailable / EN PDDecisionError
EV_EN_LINK_ERROR = "EV_EN_LINK_ERROR"                          # EN DecisionLinkError
EV_EN_UNSUPPORTED_DECISION = "EV_EN_UNSUPPORTED_DECISION"      # EN UnsupportedEnforcementDecision
EV_PD_ENFORCE_ERROR = "EV_PD_ENFORCE_ERROR"                    # anything else raised
EV_DECISION_INPUT_MUTATED = "EV_DECISION_INPUT_MUTATED"
EV_PD_ENFORCE_RETURN_INVALID = "EV_PD_ENFORCE_RETURN_INVALID"  # outer shape not {pd_result, en_result}
#: kept as an alias for stage-1..3 callers
EV_EN_RESULT_NOT_A_MAPPING = EV_PD_ENFORCE_RETURN_INVALID

_IDS = ("request_id", "evaluation_id", "session_id", "call_id")


class EnforcementBoundaryError(RuntimeError):
    """`decide_and_enforce()` produced no usable EN result. Never an ALLOW/DENY.

    code            EV-internal code (EV_*)
    origin          class of the original exception, e.g. "enforce.DecisionUnavailable"
                    (None if EV raised it)
    pd_error_code   PD's original error code (from DecisionUnavailable) or None
                    when PD did not provide one / the failure was not PD's
    retryable       PD's value: True / False, or None = not provided
    pd_ids          request_id / evaluation_id / decision_id PD reported (or None)
    pd_result       PD's DecisionResult for this call (server-side only; may hold
                    an internal error message -- never sent out)
    decision        set only for EN UnsupportedEnforcementDecision
    The original exception is `__cause__`.
    """

    def __init__(self, code: str, message: str, *, origin: str | None = None,
                 decision: str | None = None, pd_error_code: str | None = None,
                 retryable: bool | None = None, pd_ids: Mapping[str, Any] | None = None,
                 pd_result: Mapping[str, Any] | None = None):
        super().__init__(f"{code}: {message}")
        self.code, self.origin, self.decision = code, origin, decision
        self.pd_error_code = pd_error_code if isinstance(pd_error_code, str) else None
        self.retryable = retryable if isinstance(retryable, bool) else None
        self.pd_ids = dict(pd_ids or {})
        self.pd_result = copy.deepcopy(dict(pd_result)) if isinstance(pd_result, Mapping) else None


class EnforcedResult:
    """What `DecisionService.decide_and_enforce()` RETURNED, split: the EN result
    (drives control) and this call's PD result (audit only). Read-only; every
    accessor returns a copy."""

    kind = "en_result"
    __slots__ = ("_en", "_pd", "_requested", "_provenance")

    def __init__(self, en_result: Mapping[str, Any], requested: Mapping[str, Any],
                 provenance: Mapping[str, Any], pd_result: Mapping[str, Any] | None = None):
        self._en = copy.deepcopy(dict(en_result))
        self._pd = copy.deepcopy(dict(pd_result)) if pd_result is not None else None
        self._requested = dict(requested)
        self._provenance = dict(provenance)

    @property
    def en_result(self) -> dict:
        """The EN result exactly as returned (deep copy)."""
        return copy.deepcopy(self._en)

    @property
    def pd_result(self) -> dict | None:
        """This call's PD DecisionResult (deep copy) -- audit only, never sent out."""
        return copy.deepcopy(self._pd)

    @property
    def requested(self) -> dict:
        """Ids EV put into the D1 it sent (caller context, NOT returned by EN or PD)."""
        return dict(self._requested)

    @property
    def provenance(self) -> dict:
        """Files of the `enforce` / EN modules that produced the result."""
        return dict(self._provenance)

    @property
    def keys(self) -> list[str]:
        return sorted(self._en)

    @property
    def decision(self) -> Any:
        return self._en.get("decision")

    @property
    def directive(self) -> Any:
        return self._en.get("directive")

    @property
    def tool_call(self) -> Any:
        return copy.deepcopy(self._en.get("tool_call"))

    @property
    def returned_decision_id(self) -> Any:
        """Only what the EN result carries; None when absent (then the control
        layer rejects the result -- it is never filled from the PD result)."""
        return self._en.get("decision_id")

    @property
    def returned_evaluation_id(self) -> Any:
        return self._en.get("evaluation_id")

    @property
    def pd_ids(self) -> dict:
        """The ids in this call's PD result (request/evaluation/session/call/decision)."""
        pd = self._pd or {}
        return {k: pd.get(k) for k in _IDS + ("decision_id",)}

    def __repr__(self) -> str:  # ids and keys only
        return (f"EnforcedResult(decision={self.decision!r}, directive={self.directive!r}, "
                f"keys={self.keys})")


def _requested_ids(d1: Mapping[str, Any]) -> dict:
    pei = d1.get("policy_evaluation_input")
    pei = pei if isinstance(pei, Mapping) else {}
    return {"request_id": d1.get("request_id"), "evaluation_id": pei.get("evaluation_id"),
            "session_id": pei.get("session_id"), "call_id": pei.get("call_id")}


class PDEnforcementBoundary:
    """`decide_and_enforce()` on the server's existing PD service (see module doc)."""

    name = "pd-inprocess-enforce"

    def __init__(self, source: PDInProcessDecisionSource, *,
                 enforcement_path: str | None = None,
                 environ: Mapping[str, str] | None = None):
        if not isinstance(source, PDInProcessDecisionSource):
            raise TypeError("PDEnforcementBoundary needs the server's PDInProcessDecisionSource")
        self.source = source            # owns the DecisionService and its lifecycle
        # Product loader; raises PDLoadError (configuration error) -- see module doc.
        self.modules: PDEnforceModules = load_pd_enforce(source.root, enforcement_path, environ)
        self.calls = 0

    @property
    def service(self):
        return self.source.service

    def _check_bindings(self, when: str) -> None:
        if not self.modules.bindings_intact():
            raise EnforcementBoundaryError(
                EV_PD_ENFORCE_CONFLICT,
                f"'enforce' / 'ctrlai_enforcement' are no longer the verified modules ({when} the call)")

    def _provenance(self) -> dict:
        return {"enforce_file": str(self.modules.enforce_file),
                "en_file": str(self.modules.en_file)}

    def describe(self) -> dict:
        """Local diagnostics: PD root, enforce / EN files, readiness (no tokens,
        no policy text). Full local paths -- not for a public HTTP endpoint."""
        return {"mode": self.name, "status": "READY" if self.source.ready else "NOT_READY",
                "loaded": self.modules.bindings_intact(), **self.modules.describe(),
                "policy_version": self.source.readiness.get("policy_version"),
                "checks": dict(self.source.readiness.get("checks") or {}),
                "opa_version": self.source.opa_version}

    def _classify(self, exc: BaseException, requested: Mapping[str, Any]) -> EnforcementBoundaryError:
        """By the REAL classes of the verified modules; DecisionUnavailable first."""
        en = self.modules.en
        origin = f"{type(exc).__module__}.{type(exc).__name__}"
        unavailable = getattr(self.modules, "decision_unavailable", None)
        if isinstance(unavailable, type) and isinstance(exc, unavailable):
            return EnforcementBoundaryError(
                EV_PD_DECISION_UNAVAILABLE, "Policy Decision produced no Decision",
                origin=origin, pd_error_code=getattr(exc, "code", None),
                retryable=getattr(exc, "retryable", None),
                pd_ids={"request_id": getattr(exc, "request_id", None),
                        "evaluation_id": getattr(exc, "evaluation_id", None),
                        "decision_id": getattr(exc, "decision_id", None)},
                pd_result=getattr(exc, "pd_result", None))
        for attr, code in (("PDDecisionError", EV_PD_DECISION_UNAVAILABLE),
                           ("DecisionLinkError", EV_EN_LINK_ERROR),
                           ("UnsupportedEnforcementDecision", EV_EN_UNSUPPORTED_DECISION)):
            cls = getattr(en, attr, None)
            if isinstance(cls, type) and isinstance(exc, cls):
                return EnforcementBoundaryError(code, f"decide_and_enforce raised {origin}",
                                                origin=origin, decision=getattr(exc, "decision", None))
        if isinstance(exc, ImportError):
            return EnforcementBoundaryError(
                EV_PD_ENFORCE_IMPORT_ERROR,
                f"importing for decide_and_enforce failed ({type(exc).__name__}: {getattr(exc, 'name', None)})",
                origin=origin)
        return EnforcementBoundaryError(EV_PD_ENFORCE_ERROR, f"decide_and_enforce raised {origin}",
                                        origin=origin)

    def enforce(self, d1: Mapping[str, Any]) -> EnforcedResult:
        """D1 -> `DecisionService.decide_and_enforce()` -> EnforcedResult, or raise
        EnforcementBoundaryError. Exactly one PD call per invocation."""
        if self.source._closed:
            raise EnforcementBoundaryError(EV_DECISION_SOURCE_CLOSED, "the PD source was closed")
        if not self.source.ready:
            raise EnforcementBoundaryError(EV_DECISION_SOURCE_NOT_READY,
                                           "Policy Decision was not ready at start")
        self._check_bindings("before")
        snapshot = copy.deepcopy(dict(d1))
        body = copy.deepcopy(snapshot)                 # PD gets its own copy
        requested = _requested_ids(snapshot)
        self.calls += 1
        try:
            result = self.service.decide_and_enforce(body)
        except Exception as exc:  # noqa: BLE001 -- nothing raised here is a Decision
            err = self._classify(exc, requested)
            # ids and codes only -- never PD's error message or the D1
            logger.warning("pd-inprocess-enforce: evaluation %s failed %s (%s, pd code %s, retryable %s)",
                           requested["evaluation_id"], err.code, err.origin, err.pd_error_code,
                           err.retryable)
            raise err from exc
        self._check_bindings("after")
        if body != snapshot or dict(d1) != snapshot:
            raise EnforcementBoundaryError(EV_DECISION_INPUT_MUTATED,
                                           "the D1 changed during decide_and_enforce")
        if (not isinstance(result, Mapping) or set(result) != {"pd_result", "en_result"}
                or not isinstance(result.get("pd_result"), Mapping)
                or not isinstance(result.get("en_result"), Mapping)):
            raise EnforcementBoundaryError(EV_PD_ENFORCE_RETURN_INVALID,
                                           "decide_and_enforce did not return {pd_result, en_result}")
        enforced = EnforcedResult(result["en_result"], requested, self._provenance(),
                                  pd_result=result["pd_result"])
        logger.info("pd-inprocess-enforce: evaluation %s -> %s/%s keys=%s en_decision_id=%s pd_decision_id=%s",
                    requested["evaluation_id"], enforced.decision, enforced.directive,
                    enforced.keys, enforced.returned_decision_id, enforced.pd_ids.get("decision_id"))
        return enforced


def enforced_supply_from_environment(environ: Mapping[str, str] | None = None, *,
                                     enforcement_path: str | None = None) -> "PDEnforcementBoundary":
    """ARSF_DECISION_SOURCE=pd-inprocess-enforce at server start: ONE PD source
    (one DecisionService) + the boundary over it, loaded with the product
    loader. A PDLoadError (ValueError) is a configuration error; the PD source's
    own resources are released if the boundary cannot be built."""
    source = PDInProcessDecisionSource(environ=environ)
    try:
        return PDEnforcementBoundary(source, enforcement_path=enforcement_path, environ=environ)
    except BaseException:
        source.close()
        raise


def main(argv=None) -> int:
    """`python -B -m runtime_api.pd_enforce` (from core/): load PD + `enforce` + EN with
    the product loader using this environment (ARSF_PD_ROOT, ARSF_ENFORCEMENT_PATH,
    DECISION_*), print the diagnostics as JSON and exit. Serves nothing, calls no
    Decision. Exit 0 = loaded (see "status" for PD readiness), 2 = configuration error."""
    import json
    import os
    try:
        source = PDInProcessDecisionSource(environ=os.environ)
    except PDLoadError as exc:
        print(f"pd_enforce: configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        boundary = PDEnforcementBoundary(source)
    except PDLoadError as exc:
        print(f"pd_enforce: configuration error: {exc}", file=sys.stderr)
        source.close()
        return 2
    report = boundary.describe()
    report["sys_path_has_enforcement_dir"] = str(boundary.modules.en_file.parent) in sys.path
    source.close()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
