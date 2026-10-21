"""Two-builtin demo PRE bridge, with one Policy/DecisionService/Receiver lifetime.

Each request uses a NEW EV trajectory. PD's own decision history persists in the
one DecisionService; it is not EV executed state. No Tool/result/absorb_result,
EXECUTED record or POST commit is produced. LIVE is only an unauthenticated
Adapter label. Source semantics must be supplied by trusted local initialization.

Raw metadata is classified by the real EV for each request. Profile/Boundary
references remain unpublished TEST-ONLY local fixtures. D1 outer assembly is a
demo seam using evidence_view_of plus the full PD Schema, not a common serializer.
Imports start no OPA/server. Explicit construction does OPA readiness checks.
"""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import threading
from uuid import uuid4

from jsonschema import Draft202012Validator

if __package__:
    from .two_tool_metadata import load_demo_metadata
    from .temporary_guard_processor import PD_ROOT, load_components
else:
    from two_tool_metadata import load_demo_metadata
    from temporary_guard_processor import PD_ROOT, load_components

IDS = ("request_id", "session_id", "call_id")


class TwoToolPreBridge:
    def __init__(self, *, enterprise_path, request_source, ev_data_source, log_sink=None):
        if not isinstance(enterprise_path, (str, Path)) or not str(enterprise_path).strip():
            raise ValueError("explicit enterprise policy path required")
        if type(request_source) is not str or request_source not in ("LIVE", "SYNTHETIC"):
            raise ValueError("explicit request source required")
        self.components = load_components()
        from evidence.field import DATA_SOURCES
        if type(ev_data_source) is not str or ev_data_source not in DATA_SOURCES:
            raise ValueError("explicit valid EV source required")
        if ((request_source == "LIVE" and ev_data_source == "SYNTHETIC")
                or (request_source == "SYNTHETIC" and ev_data_source != "SYNTHETIC")):
            raise ValueError("source relabeling is not supported")
        if log_sink is not None and not callable(log_sink):
            raise ValueError("log sink must be callable")
        self.request_source, self.ev_data_source = request_source, ev_data_source
        self.enterprise_path = Path(enterprise_path)
        self.metadata = load_demo_metadata()
        self.validators = {t["name"]: Draft202012Validator(t["inputSchema"])
                           for t in self.metadata["tools"]}
        self.d1_validator = Draft202012Validator(json.loads(
            (PD_ROOT / "docs/contract/pei-1.1.schema.json").read_text()))
        m = self.components
        self.boundary = m.authorization.Boundary(
            capability={"action": ["DISCOVER", "READ"],
                        "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]},
            note="test-only read Boundary; same limits as existing terminal PRE fixture")
        self.service = m.service.DecisionService(m.service.Settings(
            enterprise_path=self.enterprise_path, opa_timeout=10.0))
        self._lock, self._sequence = threading.Lock(), 0
        self._id_key = os.urandom(32)
        self._sink = log_sink if log_sink is not None else self._print_event
        self.last_trace = None

    @staticmethod
    def _print_event(event):
        print(json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)

    def _build_d1(self, original, evaluation):
        name = original["tool"]["tool_name"]
        return {"request_id": original["request_id"], "policy_evaluation_input": {
            "schema_version": "1.1", "evaluation_id": "demo-eval-" + uuid4().hex,
            "session_id": original["session_id"], "call_id": original["call_id"],
            "trajectory_index": evaluation["call_index"], "tool": deepcopy(original["tool"]),
            "static_profile_ref": {
                "profile_id": "test-only-local-classification:built_in/" + name,
                "profile_version": "unpublished-source-defaults-v1"},
            "authorization": {"boundary_id": "test-only-read-boundary",
                              "boundary_version": "unpublished-v1", "c_base": self.boundary.as_record()},
            "reach": deepcopy(evaluation["reach"]),
            "evidence_view": self.components.pei.evidence_view_of(deepcopy(
                evaluation["policy_evaluation_input"]["fields"]))}}

    def _evaluate(self, trace, original, name):
        m = self.components
        trace["stage"] = "ev_initialization"
        ev = m.evaluation.Evaluator(deepcopy(self.metadata["tools"]), boundary=self.boundary)
        ev.begin(data_source=self.ev_data_source, note="independent demo PRE; no Tool result/POST")
        trace["before_state"] = deepcopy(ev.state())
        trace["classification_source"] = ev.gateway.classification_source
        try:
            trace["stage"] = "ev_evaluate"
            trace["evaluation"] = ev.evaluate_call(name, deepcopy(original["arguments"]))
            evaluation = trace["evaluation"]
            if evaluation["stage"] != "PRE_EXECUTION" or evaluation["identity"] != [None, name]:
                raise ValueError("evaluation identity/stage mismatch")
            trace["beliefs"] = deepcopy(ev.gateway.beliefs[(None, name)]["static_profile"])
            trace["stage"] = "d1_schema"
            trace["d1"] = self._build_d1(original, evaluation)
            self.d1_validator.validate(trace["d1"])
            trace["stage"] = "pd_decide"
            trace["pd"] = self.service.decide_for_enforcement(trace["d1"])
            trace["stage"] = "en_build"
            trace["control"] = m.en.build_allow_deny_result(
                original_call=original, pd_response=trace["pd"])
        finally:
            prior_stage = trace["stage"]
            trace["stage"] = "pending_cleanup"
            ev.abandon_call()
            trace["after_state"] = deepcopy(ev.state())
            trace["pending_cleared"] = ev.pending_call is None
            if trace["before_state"] != trace["after_state"] or not trace["pending_cleared"]:
                raise RuntimeError("independent PRE cleanup failed")
            trace["stage"] = prior_stage

    def __call__(self, request):
        with self._lock:
            self._sequence += 1
            trace = {"sequence": self._sequence, "stage": "request_validation", "tool": None}
            try:
                original = json.loads(self.components.request.serialize_request(request))
                trace["original"] = original
                if original["context"]["data_source"] != self.request_source:
                    raise ValueError("request source does not match local configuration")
                trace["stage"] = "tool_identity"
                tool = original["tool"]
                if (tool.get("origin") != "built_in" or set(tool) != {"origin", "tool_name"}
                        or tool["tool_name"] not in self.validators):
                    raise ValueError("unsupported builtin identity")
                name = trace["tool"] = tool["tool_name"]
                trace["stage"] = "arguments_schema"
                self.validators[name].validate(original["arguments"])
                self._evaluate(trace, original, name)
                trace["stage"] = "complete"
            except Exception as error:
                trace["error"] = {"stage": trace["stage"], "type": type(error).__name__}
                raise  # No manufactured Policy DENY or continuation.
            finally:
                self.last_trace = trace
                self._sink(self.event(trace))
            return deepcopy(trace["control"])

    def event(self, trace):
        """Whitelisted categories and HMAC identifiers; no input/results/error text."""
        def token(value):
            if type(value) is not str:
                return None
            return hmac.new(self._id_key, value.encode("utf-8"), sha256).hexdigest()[:12]

        original, ev = trace.get("original", {}), trace.get("evaluation", {})
        d1, pd = trace.get("d1", {}), trace.get("pd", {})
        pei = d1.get("policy_evaluation_input", {})
        side = pei.get("evidence_view", {}).get("side_effect", {})
        belief = {}
        for axis, detail in trace.get("beliefs", {}).items():
            if axis in ("action", "scope", "side_effect"):
                belief[axis] = {
                    key: {part: value.get(part) for part in ("bel", "pl", "ignorance")}
                    for key, value in detail.get("belief", {}).items()}
        capability = {}
        for label in ("c_current", "c_projected", "would_add"):
            value = ev.get("reach", {}).get(label) or {}
            capability[label] = {axis: value[axis] for axis in ("action", "scope", "side_effect")
                                 if axis in value}
        return {"sequence": trace["sequence"], "tool": trace["tool"], "origin": "built_in" if trace["tool"] is not None else None,
                "request_source": original.get("context", {}).get("data_source"),
                "ev_source": self.ev_data_source, "hermes_origin_authenticated": False,
                "evaluation_scope": "INDEPENDENT_PRE_NO_POST",
                "profile_boundary": "TEST_ONLY_UNPUBLISHED",
                "ids": {**{key: token(original.get(key)) for key in IDS},
                        "evaluation_id": token(pei.get("evaluation_id")),
                        "decision_id": token(pd.get("decision_id"))},
                "stage": ev.get("stage"), "classification_source": trace.get("classification_source"),
                "static_action": ev.get("static_capability", {}).get("action"),
                "static_fill_state": ev.get("static_capability", {}).get("fill_state"),
                "side_effect": {key: {part: value.get(part) for part in ("value", "state", "source")}
                                for key, value in side.items() if not key.endswith("_candidates")},
                "reach_selection": ev.get("reach", {}).get("selection"),
                "capability": capability, "reach_counts": ev.get("reach", {}).get("counts"),
                "static_belief": belief, "belief_meaning": "CLASSIFICATION_EVIDENCE_NOT_RISK_PROBABILITY",
                "runtime_edge_belief": ev.get("relationship", {}).get("edge_belief"),
                "policy_version": pd.get("policy_version"), "decision": pd.get("decision"),
                "reason_code": pd.get("reason_code"), "matched_rule_ids": pd.get("matched_rule_ids"),
                "rules": {key: {part: value.get(part) for part in
                                 ("status", "candidate", "reason_code", "capped") if part in value}
                          for key, value in pd.get("detail", {}).get("rule_results", {}).items()},
                "en_directive": (trace.get("control") or {}).get("directive"),
                "error": trace.get("error"), "pd_error_code": pd.get("error", {}).get("code"),
                "state_unchanged": (trace.get("before_state") == trace.get("after_state")
                                    if "before_state" in trace else None),
                "state_committed": False, "execution_status": "NOT_OBSERVED_BY_BRIDGE"}


@contextmanager
def running_two_tool_bridge(**configuration):
    processor = TwoToolPreBridge(**configuration)
    with processor.components.receiver.running_receiver(processor=processor) as server:
        yield processor, server


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Two builtin Tools; independent PRE only")
    parser.add_argument("--enterprise-policy", type=Path, required=True)
    parser.add_argument("--request-source", choices=("LIVE", "SYNTHETIC"), required=True)
    parser.add_argument("--ev-data-source", required=True,
                        help="explicit local assumption, never authentication")
    args = parser.parse_args(argv)
    processor = TwoToolPreBridge(enterprise_path=args.enterprise_policy,
                                request_source=args.request_source, ev_data_source=args.ev_data_source)
    with processor.components.receiver.DevelopmentReceiver(processor=processor) as server:
        print(json.dumps({"event": "ready", "host": "127.0.0.1", "port": server.server_port,
                          "scope": "TWO_BUILTINS_INDEPENDENT_PRE_TEST_ONLY"}), flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
