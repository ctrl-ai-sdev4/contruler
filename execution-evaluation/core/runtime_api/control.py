"""Final CONTROL result for one evaluation: D1 -> Decision source -> Enforcement.

This is the Contruler-side link the Guard loop was missing (stage 2, 2026-10-30):
once an evaluation is PEI_READY, its D1 is handed to a Decision source, the
Decision is handed to the REAL Enforcement module, and the resulting control
directive is kept here and served by `GET .../{evaluation_id}/control`.

What this module is NOT
- It does not change the evaluation state machine, the PEI, the D1 or the
  result callback. The control record is a SEPARATE object with its own
  lifecycle (PENDING -> READY | FAILED), held next to the evaluation.
- The Decision source is a pluggable interface. ARSF_DECISION_SOURCE picks
  it at startup (`control_from_environment`): `unconfigured` (the default --
  every control read is FAILED DECISION_SOURCE_UNCONFIGURED, no tool is ever
  allowed by default) or `pd-inprocess` (the REAL Policy Decision service in
  this process, runtime_api/pd_inprocess.py, 2026-10-30). A synthetic source
  exists for tests ONLY and cannot be selected by configuration; there is no
  fallback from the real source to it.
- Memory-only, single-process: "exactly once" below means once per process,
  never across a restart (after a restart the evaluation itself is gone: 404).

Guarantees (single process)
- No Decision is requested before the evaluation is PEI_READY (or
  RESULT_RECORDED: the D1 describes S(t) and does not change afterwards).
- A FAILED evaluation never gets an ALLOW: its control is FAILED with the
  evaluation's failure code.
- One Decision/Enforcement run per evaluation_id: the first reader computes it
  under a per-evaluation lock; concurrent readers wait for that same result;
  later readers get the stored result unchanged.
- The body is the versioned control envelope (stage 5, 2026-11-02,
  `control_schema_version` "1.0"): {control_schema_version, evaluation_id,
  control_status, result, failure}. READY carries EN's NORMAL control result in
  `result` -- ALLOW/CONTINUE, DENY/BLOCK, ESCALATE/REQUEST_USER_DECISION +
  message, TRANSFORM/REQUEST_REVISION + transform, each with tool_call,
  decision_id and evaluation_id. PENDING and FAILED carry no result. ESCALATE
  and TRANSFORM are delivered as what they are -- never rewritten as DENY or
  BLOCK. This replaces the 9-key body (incompatible change; see
  `CONTROL_SCHEMA_VERSION`).
- Nothing here executes, re-executes or schedules a tool, asks a user or
  revises a call: a REQUEST_USER_DECISION / REQUEST_REVISION result is an
  instruction for the caller.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import logging
import math
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from .d1 import D1ContextError, build_d1
from .store import EvaluationStore, UnknownEvaluation

logger = logging.getLogger("arsf.runtime_api")

CONTROL_PENDING, CONTROL_READY, CONTROL_FAILED = "PENDING", "READY", "FAILED"
DIRECTIVE_CONTINUE, DIRECTIVE_BLOCK = "CONTINUE", "BLOCK"
DIRECTIVE_REQUEST_USER_DECISION, DIRECTIVE_REQUEST_REVISION = "REQUEST_USER_DECISION", "REQUEST_REVISION"

#: Version of the /control body (stage 5, 2026-11-02). "1.0" = the envelope
#: {control_schema_version, evaluation_id, control_status, result, failure}.
#: The earlier 9-key body had no version field; it is no longer served.
CONTROL_SCHEMA_VERSION = "1.0"
CONTROL_BODY_KEYS = ("control_schema_version", "evaluation_id", "control_status", "result", "failure")
#: decision -> (directive, conditional object or None). The ONLY normal results.
RESULT_SHAPES = {
    "ALLOW": (DIRECTIVE_CONTINUE, None),
    "DENY": (DIRECTIVE_BLOCK, None),
    "ESCALATE": (DIRECTIVE_REQUEST_USER_DECISION, "message"),
    "TRANSFORM": (DIRECTIVE_REQUEST_REVISION, "transform"),
}
RESULT_COMMON_KEYS = ("tool_call", "decision_id", "evaluation_id", "decision", "directive")
#: Largest /control body served (JSON bytes, as rendered). The Adapter reads at
#: most 16 KiB; a larger normal result is FAILED here, never cut.
MAX_CONTROL_BODY_BYTES = 16 * 1024
CONTROL_RESULT_INVALID = "EV_CONTROL_RESULT_INVALID"
CONTROL_RESULT_TOO_LARGE = "EV_CONTROL_RESULT_TOO_LARGE"

#: Where the real Enforcement module lives relative to this repository
#: (`C:\guard\enforcement\ctrlai_enforcement.py`, a sibling of
#: execution-evaluation). Override with ARSF_ENFORCEMENT_PATH (a file path).
ENV_ENFORCEMENT_PATH = "ARSF_ENFORCEMENT_PATH"
_DEFAULT_ENFORCEMENT = Path(__file__).resolve().parents[3] / "enforcement" / "ctrlai_enforcement.py"


#: What the control record keeps of the Decision Engine's result (server-side
#: only; never served). PD's `detail` (full rule results) is NOT kept.
PD_RECORD_KEYS = ("request_id", "evaluation_id", "session_id", "call_id", "decision",
                  "decision_id", "evaluation_digest", "reason", "reason_code",
                  "policy_version", "matched_rule_ids", "policy", "decided_at", "error")


class DecisionSourceError(RuntimeError):
    """The Decision source could not answer (transport, timeout, malformed)."""

    def __init__(self, code: str, message: str = "", *, retryable: bool = False):
        self.code, self.retryable = code, retryable
        super().__init__(message or code)


class DecisionSource:
    """Pluggable supplier of ONE Decision for ONE D1 body.

    `decide(d1)` receives the D1 v1.1 request body exactly as `/d1` serves it
    and must return the Decision in the Decision Engine's RESULT shape, i.e.
    what `policy-decision/service.py::decide_for_enforcement()` returns:
    {request_id, evaluation_id, session_id, call_id, decision: ALLOW|DENY|
    ESCALATE|TRANSFORM, decision_id?, evaluation_digest?, reason?, policy?,
    ...} or {..., decision: None, error: {code, message, ...}}. A bare HTTP
    202 ACK is NOT a Decision and must not be returned here. Raise
    DecisionSourceError when no Decision could be obtained.
    """

    name = "abstract"
    configured = False

    def decide(self, d1: Mapping[str, Any]) -> Mapping[str, Any]:  # pragma: no cover
        raise DecisionSourceError("DECISION_SOURCE_UNCONFIGURED")


class UnconfiguredDecisionSource(DecisionSource):
    """The normal-operation default until a real PD link is agreed: never
    answers, so no evaluation can ever be allowed by default."""

    name = "unconfigured"

    def decide(self, d1):
        raise DecisionSourceError("DECISION_SOURCE_UNCONFIGURED",
                                  "no Decision source is configured for this server")


class SyntheticDecisionSource(DecisionSource):
    """TEST-ONLY source: a caller-supplied function maps a D1 to a Decision in
    the real DecisionResult shape (ids are filled from the D1). It is
    constructed explicitly by test code; no environment setting selects it."""

    name = "synthetic"
    configured = True

    def __init__(self, choose: Callable[[Mapping[str, Any]], Any]):
        self._choose = choose
        self.calls = 0

    def decide(self, d1):
        self.calls += 1
        pei = d1["policy_evaluation_input"]
        chosen = self._choose(d1)
        if isinstance(chosen, Mapping):
            # A fully formed DecisionResult-like object (ids may be overridden by the test).
            base = {"request_id": d1["request_id"], "evaluation_id": pei["evaluation_id"],
                    "session_id": pei["session_id"], "call_id": pei["call_id"]}
            return {**base, **dict(chosen)}
        if chosen is None:
            return {"request_id": d1["request_id"], "evaluation_id": pei["evaluation_id"],
                    "session_id": pei["session_id"], "call_id": pei["call_id"],
                    "decision": None,
                    "error": {"code": "DECISION_TIMEOUT", "message": "synthetic", "retryable": True}}
        return {"request_id": d1["request_id"], "evaluation_id": pei["evaluation_id"],
                "session_id": pei["session_id"], "call_id": pei["call_id"],
                "decision": str(chosen), "decision_id": f"dec-synthetic-{self.calls}",
                "evaluation_digest": None}


_EN_LOCK = threading.Lock()


def load_enforcement(path: str | os.PathLike | None = None):
    """Import the REAL Enforcement module (read-only, no bytecode written into
    its folder) under the name `ctrlai_enforcement`. This is the server's ONE
    EN loader (the /control path and PD's `enforce` share the module it loads).

    Returns the module or raises DecisionSourceError: ENFORCEMENT_UNAVAILABLE
    when the file is missing; ENFORCEMENT_CONFLICT (2026-11-01) when a module of
    that name is already loaded from a DIFFERENT file (compared as real paths)
    -- it is neither re-used nor replaced. (Before 2026-11-01 such a module was
    silently replaced.)"""
    candidate = Path(path or os.environ.get(ENV_ENFORCEMENT_PATH) or _DEFAULT_ENFORCEMENT)
    if not candidate.is_file():
        raise DecisionSourceError("ENFORCEMENT_UNAVAILABLE",
                                  "the Enforcement module was not found")
    real = candidate.resolve()
    key = "ctrlai_enforcement"
    with _EN_LOCK:
        module = sys.modules.get(key)
        if module is not None:
            origin = getattr(module, "__file__", None)
            if origin and Path(origin).resolve() == real:
                return module
            raise DecisionSourceError("ENFORCEMENT_CONFLICT",
                                      "a different module named ctrlai_enforcement is already loaded")
        spec = importlib.util.spec_from_file_location(key, real)
        module = importlib.util.module_from_spec(spec)
        saved = sys.dont_write_bytecode
        sys.dont_write_bytecode = True        # never leave __pycache__ in the owner's folder
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = saved
        sys.modules[key] = module
        return module


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class ControlRecord:
    """The control result of one evaluation. Only `view()` leaves the process."""

    __slots__ = ("evaluation_id", "request_id", "session_id", "call_id", "status",
                 "decision", "directive", "result", "failure", "pd", "en", "decided_at",
                 "stage")

    def __init__(self, record):
        self.evaluation_id = record.evaluation_id
        self.request_id, self.session_id, self.call_id = record.request_id, record.session_id, record.call_id
        self.status = CONTROL_PENDING
        self.decision = self.directive = None    # internal copies of result.decision / .directive
        self.result: dict | None = None      # the normal control result served (READY only)
        self.failure: dict | None = None
        self.pd: dict | None = None          # server-side copy of the original Decision (ids, decision, decision_id, digest, reason, error)
        # The EN result exactly as EN returned it (`result`), kept apart from the
        # served `self.result`, plus provenance: which ids were taken from the
        # same call's PD result (`supplemented_from_pd_result`), rejections and
        # failure details -- never mixed into `pd`, never served.
        self.en: dict | None = None
        self.decided_at = None
        self.stage = None                   # "evaluation" | "decision" | "enforcement"

    def view(self) -> dict:
        """The /control body (schema 1.0). PENDING: no result, no failure.
        READY: the normal result. FAILED: the failure, no result."""
        return {"control_schema_version": CONTROL_SCHEMA_VERSION,
                "evaluation_id": self.evaluation_id,
                "control_status": self.status,
                "result": copy.deepcopy(self.result) if self.status == CONTROL_READY else None,
                "failure": dict(self.failure) if self.status == CONTROL_FAILED and self.failure else None}


class ControlCoordinator:
    """Computes and keeps control results; one computation per evaluation."""

    def __init__(self, source: DecisionSource | None = None, *,
                 enforced=None,
                 enforcement_path: str | os.PathLike | None = None,
                 decision_timeout: float = 5.0):
        """`source`: a DecisionSource (returns a PD DecisionResult; EV runs EN).
        `enforced`: an EN-result supply (pd_enforce.PDEnforcementBoundary: PD runs
        EN inside decide_and_enforce(); EV must NOT run EN again). Exactly one path
        is used per coordinator; with `enforced`, `source` is the PD source that
        owns the DecisionService (readiness, diagnostics, close) and its
        `decide()` is never called."""
        if enforced is not None:
            owner = getattr(enforced, "source", None)
            if source is not None and source is not owner:
                raise ValueError("enforced supply and source must share one PD service")
            if not callable(getattr(enforced, "enforce", None)) or not isinstance(owner, DecisionSource):
                raise TypeError("enforced must be an EN-result supply (PDEnforcementBoundary)")
            source = owner
        elif source is not None and not isinstance(source, DecisionSource):
            raise TypeError("source must be a DecisionSource (PD DecisionResult); an EN-result "
                            "supply goes in `enforced`")
        self.enforced = enforced
        self.source = source if source is not None else UnconfiguredDecisionSource()
        self.enforcement_path = enforcement_path
        self.decision_timeout = float(decision_timeout)
        self._records: dict[str, ControlRecord] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._registry = threading.Lock()
        self.computations = 0            # diagnostics: Decision/Enforcement runs

    @property
    def configured(self) -> bool:
        return bool(self.source.configured)

    @property
    def mode(self) -> str:
        return self.enforced.name if self.enforced is not None else self.source.name

    @property
    def source_state(self) -> str:
        """/readyz diagnostic: UNCONFIGURED, READY or NOT_READY. With the
        EN-result supply READY needs PD ready AND the verified enforce/EN
        modules still in place (an import alone is not READY)."""
        if not self.source.configured:
            return "UNCONFIGURED"
        ready = bool(getattr(self.source, "ready", True))
        if self.enforced is not None:
            ready = ready and self.enforced.modules.bindings_intact()
        return "READY" if ready else "NOT_READY"

    def describe(self) -> dict:
        """--print-config view of the Decision source (local; no secrets)."""
        if self.enforced is not None:
            body = self.enforced.describe()
        else:
            describe = getattr(self.source, "describe", None)
            body = describe() if callable(describe) else {"mode": self.source.name}
        return {**body, "decision_timeout_seconds": self.decision_timeout}

    def close(self) -> None:
        close = getattr(self.source, "close", None)
        if callable(close):
            close()

    def _lock_for(self, evaluation_id: str) -> threading.Lock:
        with self._registry:
            lock = self._locks.get(evaluation_id)
            if lock is None:
                lock = self._locks[evaluation_id] = threading.Lock()
            return lock

    def read(self, store: EvaluationStore, evaluation_id: str) -> dict:
        """The control view for an evaluation; computes it the first time the
        evaluation is PEI_READY/RESULT_RECORDED. Raises UnknownEvaluation."""
        record = store.get(evaluation_id)      # raises UnknownEvaluation
        with self._lock_for(evaluation_id):
            control = self._records.get(evaluation_id)
            if control is not None and control.status != CONTROL_PENDING:
                return control.view()           # confirmed: never recomputed
            if control is None:
                control = self._records[evaluation_id] = ControlRecord(record)
            record = store.get(evaluation_id)  # re-read under the lock
            if record.status == "FAILED":
                failure = dict(record.failure or {"code": "EVALUATION_FAILED", "retryable": False})
                self._fail(control, "evaluation", failure["code"], retryable=bool(failure.get("retryable")))
            elif record.status in ("PEI_READY", "RESULT_RECORDED") and record.pei is not None:
                self._compute(control, record)
            # else: still in flight -> PENDING
            return control.view()

    def get(self, evaluation_id: str) -> ControlRecord | None:
        with self._registry:
            return self._records.get(evaluation_id)

    # ----------------------------------------------------------------- internals

    def _fail(self, control: ControlRecord, stage: str, code: str, *, retryable: bool = False) -> None:
        control.status, control.stage = CONTROL_FAILED, stage
        control.decision = control.directive = control.result = None
        control.failure = {"code": code, "retryable": retryable, "stage": stage}
        control.decided_at = _now()

    def _compute(self, control: ControlRecord, record) -> None:
        self.computations += 1
        try:
            d1 = build_d1(record)
        except D1ContextError:
            self._fail(control, "evaluation", "D1_CONTEXT_INCOMPLETE")
            return
        if self.enforced is not None:
            self._compute_enforced(control, d1)
            return
        # --- Decision -------------------------------------------------------
        started = time.monotonic()
        try:
            pd_response = self.source.decide(d1)
        except DecisionSourceError as exc:
            self._fail(control, "decision", exc.code, retryable=exc.retryable)
            return
        except Exception:  # noqa: BLE001 -- a broken source is a FAILED control, never an allow
            logger.exception("Decision source raised for evaluation %s", control.evaluation_id)
            self._fail(control, "decision", "DECISION_SOURCE_ERROR")
            return
        if time.monotonic() - started > self.decision_timeout:
            self._fail(control, "decision", "DECISION_TIMEOUT", retryable=True)
            return
        if not isinstance(pd_response, Mapping):
            self._fail(control, "decision", "DECISION_RESPONSE_INVALID")
            return
        control.pd = {k: copy.deepcopy(pd_response.get(k)) for k in PD_RECORD_KEYS
                      if k in pd_response}
        # A Decision for another evaluation/session/call is never applied here.
        for key, expected in (("evaluation_id", control.evaluation_id),
                              ("session_id", control.session_id), ("call_id", control.call_id)):
            if key in pd_response and pd_response[key] != expected:
                self._fail(control, "decision", "DECISION_CORRELATION_MISMATCH")
                return
        # --- Enforcement (the real module) ----------------------------------
        try:
            en = load_enforcement(self.enforcement_path)
        except DecisionSourceError as exc:
            self._fail(control, "enforcement", exc.code)
            return
        original_call = {"request_id": control.request_id, "session_id": control.session_id,
                         "call_id": control.call_id}
        decision = pd_response.get("decision")
        # The SAME Decision -> EN builder dispatch PD's enforce.py uses (EN README
        # "Decision별 처리 범위"); EV only picks the EN function, EN builds the result.
        name = EN_BUILDER_FOR.get(decision, EN_DEFAULT_BUILDER) if type(decision) is str \
            else EN_DEFAULT_BUILDER
        builder = getattr(en, name, None)
        if not callable(builder):
            self._fail(control, "enforcement", "ENFORCEMENT_UNAVAILABLE")
            return
        try:
            result = builder(original_call=original_call, pd_response=pd_response)
        except en.PDDecisionError:
            code = None
            error = pd_response.get("error")
            if isinstance(error, Mapping) and isinstance(error.get("code"), str):
                code = error["code"][:64]
            self._fail(control, "decision", "DECISION_UNAVAILABLE" if code is None else code,
                       retryable=bool(isinstance(error, Mapping) and error.get("retryable")))
            return
        except en.DecisionLinkError:
            self._fail(control, "enforcement", "DECISION_LINK_ERROR")
            return
        except en.UnsupportedEnforcementDecision:
            self._fail(control, "enforcement", "ENFORCEMENT_RESULT_INVALID")
            return
        except Exception:  # noqa: BLE001
            logger.exception("Enforcement raised for evaluation %s", control.evaluation_id)
            self._fail(control, "enforcement", "ENFORCEMENT_ERROR")
            return
        control.en = {"result": copy.deepcopy(result) if isinstance(result, Mapping) else None,
                      "builder": name}
        self._accept_normal(control, result, pd_response,
                            invalid_code="ENFORCEMENT_RESULT_INVALID",
                            mismatch_code="DECISION_CORRELATION_MISMATCH")

    def _accept_normal(self, control: ControlRecord, en_result: Any, pd: Any, *,
                       invalid_code: str, mismatch_code: str) -> None:
        """Both modes: EN result -> checks -> the served normal result. Nothing is
        corrected; any problem is FAILED (stage enforcement)."""
        en = copy.deepcopy(en_result) if isinstance(en_result, Mapping) else en_result
        if isinstance(en, Mapping) and type(en) is not dict:
            en = dict(en)
        problem, code = check_en_result(en, control), invalid_code
        if problem is None:
            problem, code = check_pd_correspondence(pd, en, control), mismatch_code
        if problem is None:
            result, supplemented = control_result_from_en(en, pd)
            problem, code = check_control_result(result, control), CONTROL_RESULT_INVALID
        if problem is not None:
            logger.warning("control result rejected for evaluation %s: %s (%s)",
                           control.evaluation_id, problem, code)
            control.en = {**(control.en or {}), "rejected": problem}
            self._fail(control, "enforcement", code)
            return
        control.en = {**(control.en or {}), "supplemented_from_pd_result": supplemented}
        control.result = result
        control.status, control.stage = CONTROL_READY, "enforcement"
        if _body_size(control.view()) > MAX_CONTROL_BODY_BYTES:
            control.en["rejected"] = "control body too large"
            self._fail(control, "enforcement", CONTROL_RESULT_TOO_LARGE)
            return
        control.decision, control.directive = result["decision"], result["directive"]
        control.decided_at = _now()


#: pd-inprocess mode only: the EN function for each Decision (EN README; the same
#: mapping as policy-decision/enforce.py). Anything else (incl. decision None)
#: goes to build_allow_deny_result, which raises EN's own PDDecisionError /
#: DecisionLinkError.
EN_BUILDER_FOR = {"ESCALATE": "build_escalate_adapter_result",
                  "TRANSFORM": "build_transform_adapter_result"}
EN_DEFAULT_BUILDER = "build_allow_deny_result"


def _body_size(body: Mapping[str, Any]) -> int:
    """Bytes of the body as Starlette's JSONResponse renders it."""
    return len(json.dumps(body, ensure_ascii=False, allow_nan=False, indent=None,
                          separators=(",", ":")).encode("utf-8"))


# ------------------------------------------------- EN-result path (2026-11-01)

#: Stage 5 (2026-11-02): EN's result is served as the normal control result
#: (`result`), not mapped to BLOCK; the stage-3 compatibility reasons
#: (USER_DECISION_/REVISION_WORKFLOW_NOT_SUPPORTED_YET) are gone.
#: Upper bound of a stored EN result (JSON bytes); larger is rejected, not truncated.
MAX_EN_RESULT_BYTES = 64 * 1024
EN_RESULT_INVALID = "EV_EN_RESULT_INVALID"
_EN_SHAPES = {
    "ALLOW": ("CONTINUE", frozenset({"tool_call", "decision", "directive"})),
    "DENY": ("BLOCK", frozenset({"tool_call", "decision", "directive"})),
    "ESCALATE": ("REQUEST_USER_DECISION",
                 frozenset({"tool_call", "decision_id", "evaluation_id", "decision", "directive", "message"})),
    "TRANSFORM": ("REQUEST_REVISION",
                  frozenset({"tool_call", "decision_id", "evaluation_id", "decision", "directive", "transform"})),
}
#: Which stage an EV boundary failure belongs to (PD side vs the PD->EN call).
_DECISION_STAGE_CODES = frozenset({"EV_DECISION_SOURCE_NOT_READY", "EV_DECISION_SOURCE_CLOSED",
                                   "EV_PD_DECISION_UNAVAILABLE", "EV_DECISION_INPUT_MUTATED"})


def _text(value) -> bool:
    """An identifier: non-blank text (EN's own rule for ids)."""
    return type(value) is str and bool(value.strip())


def _nonempty(value) -> bool:
    """Message / instruction text: at least one character (EN's rule)."""
    return type(value) is str and len(value) >= 1


def check_en_result(en: Any, control: "ControlRecord") -> str | None:
    """Minimal acceptance of an EN result for THIS evaluation. Returns None when
    acceptable, else a short reason (never corrects anything). ALLOW is held to
    the exact shape: any extra or missing key, wrong directive or id fails."""
    if type(en) is not dict:
        return "not an object"
    decision = en.get("decision")
    shape = _EN_SHAPES.get(decision) if type(decision) is str else None
    if shape is None:
        return "unknown decision"
    directive, keys = shape
    if set(en) != keys:
        return "unexpected keys"
    if en.get("directive") != directive:
        return "decision/directive mismatch"
    call = en.get("tool_call")
    expected = {"request_id": control.request_id, "session_id": control.session_id,
                "call_id": control.call_id}
    if type(call) is not dict or call != expected or not all(type(v) is str for v in call.values()):
        return "tool_call does not match this call"
    if "evaluation_id" in en and en["evaluation_id"] != control.evaluation_id:
        return "evaluation_id does not match this evaluation"
    if "decision_id" in en and not _text(en["decision_id"]):
        return "decision_id is not text"
    if decision == "ESCALATE" and message_problem(en["message"]):
        return "message structure: " + message_problem(en["message"])
    if decision == "TRANSFORM" and transform_problem(en["transform"]):
        return "transform structure: " + transform_problem(en["transform"])
    try:
        size = len(json.dumps(en, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError):
        return "not JSON"
    if size > MAX_EN_RESULT_BYTES:
        return "too large"
    return None


def _count(value) -> bool:
    """A JSON integer meaning (EN's rule): int, or a finite float without a
    fractional part; never bool; >= 0."""
    if type(value) is int:
        return value >= 0
    if type(value) is float:
        return math.isfinite(value) and value.is_integer() and value >= 0
    return False


def message_problem(m: Any) -> str | None:
    """ESCALATE `message` (PD wording, never rewritten): title non-empty text;
    risks / unchecked lists of non-empty text, not both empty. Extra fields are
    kept (EN keeps them)."""
    if type(m) is not dict:
        return "not an object"
    if not _nonempty(m.get("title")):
        return "title"
    for key in ("risks", "unchecked"):
        items = m.get(key)
        if type(items) is not list or not all(_nonempty(i) for i in items):
            return key
    if not (m["risks"] or m["unchecked"]):
        return "risks and unchecked both empty"
    return None


def transform_problem(t: Any) -> str | None:
    """TRANSFORM `transform` (PD data, never applied by EV): operation
    TARGETS_REDUCE; `target` key present, text or null; max a count; current
    absent, null or a count; instruction non-empty text. Extra fields kept."""
    if type(t) is not dict:
        return "not an object"
    if t.get("operation") != "TARGETS_REDUCE":
        return "operation"
    if "target" not in t or not (t["target"] is None or type(t["target"]) is str):
        return "target"
    if not _count(t.get("max")):
        return "max"
    if t.get("current") is not None and not _count(t["current"]):
        return "current"
    if not _nonempty(t.get("instruction")):
        return "instruction"
    return None


def control_result_from_en(en: Mapping[str, Any], pd: Mapping[str, Any]) -> tuple[dict, list]:
    """The served normal result, built from a CHECKED EN result (a new object;
    EN's result is not changed). ESCALATE / TRANSFORM: EN's own decision_id /
    evaluation_id. ALLOW / DENY (EN gives no trace ids today): the two ids are
    taken from the SAME call's PD result, after check_pd_correspondence() --
    returned as `supplemented` so the record says where they came from. Nothing
    else of the PD result is used."""
    supplemented = []
    result = {"tool_call": copy.deepcopy(en["tool_call"])}
    for key in ("decision_id", "evaluation_id"):
        if key in en:
            result[key] = en[key]
        else:
            result[key] = pd[key]
            supplemented.append(key)
    result["decision"], result["directive"] = en["decision"], en["directive"]
    extra = RESULT_SHAPES[en["decision"]][1]
    if extra is not None:
        result[extra] = copy.deepcopy(en[extra])
    return result, supplemented


def check_control_result(result: Any, control: "ControlRecord") -> str | None:
    """The served normal result (schema 1.0) for THIS evaluation: exact keys
    (5 common + message for ESCALATE / transform for TRANSFORM, never both),
    decision/directive pair, tool_call = this call's three ids, evaluation_id =
    this evaluation, decision_id text, message / transform structure, JSON
    without NaN / Infinity. The Adapter applies the same rules."""
    if type(result) is not dict:
        return "not an object"
    decision = result.get("decision")
    shape = RESULT_SHAPES.get(decision) if type(decision) is str else None
    if shape is None:
        return "unknown decision"
    directive, extra = shape
    if set(result) != set(RESULT_COMMON_KEYS) | ({extra} if extra else set()):
        return "unexpected keys"
    if result["directive"] != directive:
        return "decision/directive mismatch"
    call = result["tool_call"]
    expected = {"request_id": control.request_id, "session_id": control.session_id,
                "call_id": control.call_id}
    if type(call) is not dict or call != expected or not all(_text(v) for v in call.values()):
        return "tool_call does not match this call"
    if not _text(result["decision_id"]):
        return "decision_id is not text"
    if type(result["evaluation_id"]) is not str or result["evaluation_id"] != control.evaluation_id:
        return "evaluation_id does not match this evaluation"
    if extra == "message" and message_problem(result["message"]):
        return "message structure"
    if extra == "transform" and transform_problem(result["transform"]):
        return "transform structure"
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError):
        return "not JSON"
    return None


#: PD audit kept per control record (the existing `pd` record keys; PD's `detail`
#: is never kept). Above this size only the minimal keys are kept, marked truncated.
MAX_PD_RECORD_BYTES = 16 * 1024
_PD_MINIMAL_KEYS = ("request_id", "evaluation_id", "session_id", "call_id", "decision",
                    "decision_id", "reason_code", "policy_version", "error")
PD_RESULT_MISMATCH = "EV_PD_RESULT_MISMATCH"


def pd_audit_record(pd: Mapping[str, Any] | None) -> dict | None:
    """Server-side audit copy of PD's DecisionResult for one call (memory only,
    same lifetime as the control record -- not an Audit store)."""
    if not isinstance(pd, Mapping):
        return None
    record = {k: copy.deepcopy(pd[k]) for k in PD_RECORD_KEYS if k in pd}
    try:
        size = len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        size = MAX_PD_RECORD_BYTES + 1
    if size > MAX_PD_RECORD_BYTES:
        record = {k: copy.deepcopy(pd[k]) for k in _PD_MINIMAL_KEYS if k in pd}
        record["truncated"] = True
    return record


def check_pd_correspondence(pd: Any, en: Mapping[str, Any], control: "ControlRecord") -> str | None:
    """Is `pd` THIS call's Decision and is `en` built from it? (Correspondence
    only -- the PD result is never re-judged.) Required: PD request / evaluation
    / session / call ids equal this evaluation's, a decision_id (text), no
    error, the same decision as EN; EN decision_id / evaluation_id, when EN
    provides them, equal PD's. Both modes; in pd-inprocess `pd` is the
    DecisionResult EV received."""
    if not isinstance(pd, Mapping):
        return "no pd_result"
    expected = {"request_id": control.request_id, "evaluation_id": control.evaluation_id,
                "session_id": control.session_id, "call_id": control.call_id}
    if any(pd.get(k) != v for k, v in expected.items()):
        return "pd_result ids do not match this evaluation"
    if not _text(pd.get("decision_id")):
        return "pd_result has no decision_id"
    if pd.get("error") is not None:
        return "pd_result carries an error"
    if pd.get("decision") != en.get("decision"):
        return "pd_result and en_result decisions differ"
    if "decision_id" in en and en["decision_id"] != pd["decision_id"]:
        return "en decision_id is not pd decision_id"
    if "evaluation_id" in en and en["evaluation_id"] != pd["evaluation_id"]:
        return "en evaluation_id is not pd evaluation_id"
    return None


def _compute_enforced(self, control: ControlRecord, d1: Mapping[str, Any]) -> None:
    """EN-result path: ONE decide_and_enforce() per evaluation (inside PD: PD
    decides, EN builds). EV splits the return, checks correspondence and the EN
    result, keeps both (`pd` = audit, `en` = EN result) and serves the EN result
    as the normal control result (stage 5; ALLOW / DENY get the two trace ids of
    the same call's PD result, recorded as supplemented). It does not call PD
    again, does not call any EN builder and derives no directive from the PD
    result."""
    from .pd_enforce import EnforcedResult, EnforcementBoundaryError
    started = time.monotonic()
    try:
        enforced = self.enforced.enforce(d1)
    except EnforcementBoundaryError as exc:
        stage = "decision" if exc.code in _DECISION_STAGE_CODES else "enforcement"
        # External failure (`failure` of the schema-1.0 body, no `result`): PD's
        # ORIGINAL code when PD gave one, else the EV boundary code. `retryable` must be a boolean there: PD's
        # True stays True; False AND "not provided" (None) are both answered false
        # (conservative) -- the internal record keeps which one it was.
        external_code = exc.pd_error_code if exc.pd_error_code else exc.code
        control.en = {"failure": {"code": exc.code, "origin": exc.origin,
                                  "pd_error_code": exc.pd_error_code,
                                  "pd_retryable": exc.retryable,      # True / False / None
                                  "pd_ids": dict(exc.pd_ids)}}
        control.pd = pd_audit_record(exc.pd_result)
        self._fail(control, stage, external_code, retryable=exc.retryable is True)
        return
    except Exception:  # noqa: BLE001 -- never an allow
        logger.exception("EN-result supply raised for evaluation %s", control.evaluation_id)
        self._fail(control, "enforcement", "EV_PD_ENFORCE_ERROR")
        return
    if time.monotonic() - started > self.decision_timeout:
        # a late result (even ALLOW) is not applied; the call itself has finished
        self._fail(control, "decision", "DECISION_TIMEOUT", retryable=True)
        return
    if type(enforced) is not EnforcedResult:
        self._fail(control, "enforcement", EN_RESULT_INVALID)
        return
    en = enforced.en_result
    pd = enforced.pd_result
    control.pd = pd_audit_record(pd)
    control.en = {"result": en, "requested": enforced.requested,
                  "returned_decision_id": enforced.returned_decision_id,
                  "returned_evaluation_id": enforced.returned_evaluation_id}
    self._accept_normal(control, en, pd, invalid_code=EN_RESULT_INVALID,
                        mismatch_code=PD_RESULT_MISMATCH)
    if control.status != CONTROL_READY:
        return
    logger.info("control (EN result): evaluation %s -> %s/%s, decision_id %s (%s)",
                control.evaluation_id, control.decision, control.directive,
                control.result["decision_id"],
                "from the same call's PD result" if control.en["supplemented_from_pd_result"]
                else "from EN")


ControlCoordinator._compute_enforced = _compute_enforced


def control_from_environment(environ: Mapping[str, str] | None = None, *,
                             enforcement_path: str | os.PathLike | None = None
                             ) -> ControlCoordinator:
    """The coordinator the server starts with. ARSF_DECISION_SOURCE selects:
    `unconfigured` (default; every control FAILED), `pd-inprocess` (PD
    DecisionResult via decide_for_enforcement(); EV runs EN) or
    `pd-inprocess-enforce` (2026-11-01: PD's decide_and_enforce(); EN runs inside
    PD, EV does not run EN). Anything else is a configuration error
    (ValueError). There is no fallback between modes and the synthetic source
    is not selectable."""
    from .pd_inprocess import (SOURCE_PD_INPROCESS_ENFORCE, decision_source_from_environment,
                               decision_source_mode)
    if decision_source_mode(environ) == SOURCE_PD_INPROCESS_ENFORCE:
        from .pd_enforce import enforced_supply_from_environment
        enforced = enforced_supply_from_environment(environ, enforcement_path=enforcement_path)
        coordinator = ControlCoordinator(enforced=enforced, enforcement_path=enforcement_path)
        source = enforced.source
    else:
        source = decision_source_from_environment(environ)
        coordinator = ControlCoordinator(source, enforcement_path=enforcement_path)
    worst = getattr(source, "worst_case_seconds", None)
    if worst is not None and worst >= coordinator.decision_timeout:
        logger.warning("decision source: PD's worst case (DECISION_OPA_QUEUE_WAIT + "
                       "DECISION_OPA_TIMEOUT = %.1fs) reaches the control decision "
                       "timeout (%.1fs); slow Decisions will be FAILED DECISION_TIMEOUT",
                       worst, coordinator.decision_timeout)
    return coordinator
