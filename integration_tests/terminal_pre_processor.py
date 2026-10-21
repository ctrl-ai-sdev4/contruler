"""One SYNTHETIC built-in terminal PRE only; no HTTP, Handler or State commit.

The unlabelled EV catalogue (None, terminal) is NOT proof of a built-in Host
identity. The caller supplies a synthetic identity, and this demo binds it to
one isolated local metadata entry. This is not a production serializer/gate.
"""
from copy import deepcopy
import json
from pathlib import Path
import threading
from uuid import uuid4

from jsonschema import Draft202012Validator

if __package__:
    from .temporary_guard_processor import DEMO_POLICY, PD_ROOT, load_components
    from .terminal_metadata import METADATA, load_terminal_metadata
else:
    from temporary_guard_processor import DEMO_POLICY, PD_ROOT, load_components
    from terminal_metadata import METADATA, load_terminal_metadata

ROOT = Path(__file__).parent
POLICIES = {"demo": DEMO_POLICY,
            "allow-test": ROOT / "fixtures/terminal_allow_policy.json",
            "deny-test": ROOT / "fixtures/terminal_deny_policy.json"}
IDS = ("request_id", "session_id", "call_id")
PROFILE = {"profile_id": "test-only-local-classification:built_in/terminal",
           "profile_version": "unpublished-source-defaults-v1"}


class TerminalPreProcessor:
    def __init__(self, *, enterprise_path=DEMO_POLICY, metadata_path=METADATA):
        self.metadata = load_terminal_metadata(metadata_path)
        self.components = load_components()
        m = self.components
        self.boundary = m.authorization.Boundary(
            capability={"action": ["DISCOVER", "READ"],
                        "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]},
            note="test-only terminal PRE; same capability limits as MCP integration fixture")
        self.ev = m.evaluation.Evaluator(self.metadata["tools"], boundary=self.boundary)
        if set(self.ev.gateway.profiles) != {(None, "terminal")}:
            raise ValueError("isolated unlabelled terminal catalogue required")
        self.argument_validator = Draft202012Validator(self.metadata["tools"][0]["inputSchema"])
        self.d1_validator = Draft202012Validator(json.loads(
            (PD_ROOT / "docs/contract/pei-1.1.schema.json").read_text()))
        self.service = m.service.DecisionService(m.service.Settings(
            enterprise_path=Path(enterprise_path), opa_timeout=10.0))
        self._claim_lock, self._used = threading.Lock(), False
        self.before_state = self.evaluation = self.d1_request = None
        self.pd_result = self.control_result = self.failure_type = None

    def _build_d1(self, original, evaluation):
        # D1Context currently requires an MCP server. Do not invent one, even
        # temporarily: reuse the public evidence helper + full D1 Schema.
        return {"request_id": original["request_id"], "policy_evaluation_input": {
            "schema_version": "1.1", "evaluation_id": "test-terminal-eval-" + uuid4().hex,
            "session_id": original["session_id"], "call_id": original["call_id"],
            "trajectory_index": evaluation["call_index"], "tool": deepcopy(original["tool"]),
            "static_profile_ref": deepcopy(PROFILE),
            "authorization": {"boundary_id": "test-only-terminal-read-boundary",
                              "boundary_version": "unpublished-v1", "c_base": self.boundary.as_record()},
            "reach": deepcopy(evaluation["reach"]),
            "evidence_view": self.components.pei.evidence_view_of(deepcopy(
                evaluation["policy_evaluation_input"]["fields"])),
        }}

    def __call__(self, request):
        with self._claim_lock:
            if self._used:
                raise RuntimeError("terminal PRE processor accepts one independent request only")
            self._used = True
        m = self.components
        try:
            original = json.loads(m.request.serialize_request(request))
            if original["context"]["data_source"] != "SYNTHETIC":
                raise ValueError("synthetic PRE only; LIVE provenance is not authenticated")
            if original["tool"] != {"origin": "built_in", "tool_name": "terminal"}:
                raise ValueError("explicit synthetic built-in terminal identity required")
            self.argument_validator.validate(original["arguments"])
            self.ev.begin(data_source="SYNTHETIC", note="independent synthetic PRE; no Tool or result")
            self.before_state = deepcopy(self.ev.state())
            self.evaluation = self.ev.evaluate_call("terminal", deepcopy(original["arguments"]))
            if (self.evaluation["stage"] != "PRE_EXECUTION"
                    or self.evaluation["identity"] != [None, "terminal"]):
                raise ValueError("evaluation target does not match the isolated catalogue")
            self.d1_request = self._build_d1(original, self.evaluation)
            self.d1_validator.validate(self.d1_request)
            self.pd_result = self.service.decide_for_enforcement(self.d1_request)
            self.control_result = m.en.build_allow_deny_result(
                original_call=original, pd_response=self.pd_result)
            return deepcopy(self.control_result)
        except Exception as error:
            self.failure_type = type(error)
            raise  # No manufactured Decision/directive for errors or ESCALATE.
        finally:
            self.ev.abandon_call()  # No attempt/EXECUTED record; no absorb_result.

    def summary(self):
        """Whitelist static categories, IDs and policy labels; never args/result."""
        ev, pd = self.evaluation or {}, self.pd_result or {}
        pei = (self.d1_request or {}).get("policy_evaluation_input", {})
        side = pei.get("evidence_view", {}).get("side_effect", {})
        return {"source": "SYNTHETIC", "tool": {"origin": "built_in", "tool_name": "terminal"},
                "ev_identity": ev.get("identity"), "stage": ev.get("stage"),
                "classification_source": self.ev.gateway.classification_source,
                "static_action": ev.get("static_capability", {}).get("action"),
                "side_effect": {key: {part: side[key].get(part) for part in ("value", "state", "source")}
                                for key in ("execution_effect", "reversibility") if key in side},
                "reach": {key: ev.get("reach", {}).get(key) for key in
                          ("selection", "c_current", "c_projected", "would_add")},
                "ids": {"request_id": (self.d1_request or {}).get("request_id"),
                        "session_id": pei.get("session_id"), "call_id": pei.get("call_id"),
                        "evaluation_id": pei.get("evaluation_id"), "decision_id": pd.get("decision_id")},
                "decision": pd.get("decision"), "reason_code": pd.get("reason_code"),
                "policy_version": pd.get("policy_version"),
                "matched_rule_ids": pd.get("matched_rule_ids"),
                "rules": {key: {part: value.get(part) for part in
                                ("status", "candidate", "reason_code", "capped") if part in value}
                          for key, value in pd.get("detail", {}).get("rule_results", {}).items()},
                "directive": (self.control_result or {}).get("directive"),
                "failure_type": self.failure_type.__name__ if self.failure_type else None,
                "state_committed": False}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Synthetic terminal PRE only; no command execution")
    parser.add_argument("--policy", choices=POLICIES, default="demo")
    parser.add_argument("--command", default="pwd", help="synthetic argument text, never executed or printed")
    args = parser.parse_args(argv)
    processor = None
    try:
        processor = TerminalPreProcessor(enterprise_path=POLICIES[args.policy])
        request = processor.components.request.build_request(
            session_id="test-terminal-session-" + uuid4().hex, call_id="test-terminal-call-" + uuid4().hex,
            tool={"origin": "built_in", "tool_name": "terminal"},
            arguments={"command": args.command}, data_source="SYNTHETIC")
        processor(request)
    except Exception as error:
        output = processor.summary() if processor else {"source": "SYNTHETIC", "failure_type": type(error).__name__}
        print(json.dumps(output, ensure_ascii=False))
        return 2
    print(json.dumps(processor.summary(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
