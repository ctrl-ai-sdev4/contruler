"""Test-only, one-call bridge; never install this as a Guard service.

Importing this file starts no evaluator, DecisionService, OPA or socket.
Construction explicitly loads local metadata/classification and creates a real
DecisionService (which runs OPA readiness checks). Each instance accepts ONE
synthetic MCP PRE request. No Tool result, POST commit, retry or session
continuation is implemented. Test profile/boundary references are unpublished
fixtures, not profiles resolved or authenticated by a Profile Server.

Use in a fresh test process: upstream modules have generic absolute imports.
The loader rejects incompatible cached modules instead of replacing them.
"""

from __future__ import annotations

from copy import deepcopy
import importlib
import importlib.util
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
EV_ROOT = ROOT / "execution-evaluation"
PD_ROOT = ROOT / "policy-decision"
DEMO_POLICY = PD_ROOT / "data/enterprise.demo-1.json"
METADATA = EV_ROOT / "examples/metadata/google_workspace_tools.json"
SERVER_ID = "google_workspace"
TEST_PROFILE_VERSION = "test-only-unpublished-v1"
TEST_BOUNDARY_ID = "test-only-read-boundary"


def load_components():
    """Load existing source without service construction or import-cache eviction.

    sys.path changes last only for these imports. Package __path__ and loaded
    modules support subsequent upstream imports. Never combine this harness
    with unrelated suites in one process; a conflicting name raises early.
    """
    ev_core = EV_ROOT / "core"
    expected = {
        name: ev_core / name
        for name in ("profiler", "runtime", "reach", "invariant", "evidence",
                     "enforcement", "policy")
    }
    expected.update({name: ev_core / f"{name}.py"
                     for name in ("arsf_paths", "evaluation")})
    expected.update({name: PD_ROOT / name for name in ("adapter", "audit", "resolver")})
    expected.update({name: PD_ROOT / f"{name}.py"
                     for name in ("service", "engine", "opa_client")})
    expected["ctrlai_adapter"] = ROOT / "adapter/hermes_plugin/ctrlai_adapter"
    expected["ctrlai_enforcement"] = ROOT / "enforcement/ctrlai_enforcement.py"
    expected["_ctrlai_integration_receiver"] = ROOT / "guard_api/receiver.py"
    for name, module in tuple(sys.modules.items()):
        for prefix, source in expected.items():
            if name == prefix or name.startswith(prefix + "."):
                origin = getattr(module, "__file__", None)
                if origin is None or not (
                    Path(origin).resolve() == source
                    or source in Path(origin).resolve().parents
                ):
                    raise RuntimeError(f"Import collision for {name}; use a fresh test process")

    original_path = sys.path[:]
    sys.path[:0] = [str(PD_ROOT), str(ev_core), str(ROOT / "enforcement"),
                   str(ROOT / "adapter/hermes_plugin")]
    try:
        service = importlib.import_module("service")
        evaluation = importlib.import_module("evaluation")
        pei = importlib.import_module("runtime.pei_d1")
        authorization = importlib.import_module("reach.authorization")
        en = importlib.import_module("ctrlai_enforcement")
        request = importlib.import_module("ctrlai_adapter.request")
        transport = importlib.import_module("ctrlai_adapter.policy_transport")
        name = "_ctrlai_integration_receiver"
        receiver = sys.modules.get(name)
        if receiver is None:
            spec = importlib.util.spec_from_file_location(name, expected[name])
            receiver = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(receiver)
            sys.modules[name] = receiver
        return SimpleNamespace(service=service, evaluation=evaluation, pei=pei,
                               authorization=authorization, en=en, request=request,
                               transport=transport, receiver=receiver)
    finally:
        sys.path[:] = original_path


class TemporaryGuardProcessor:
    """Callable for DevelopmentReceiver(processor=...), not an orchestrator API.

    enterprise_path is trusted test configuration, including a deliberately
    missing path for the real PD-unavailable test. No settings come from Tool
    arguments or environment variables. Trace attributes are memory-only test
    observations; they must not be exposed as an external response contract.
    """

    def __init__(self, *, enterprise_path: Path = DEMO_POLICY):
        self.components = load_components()
        modules = self.components
        self.boundary = modules.authorization.Boundary(
            capability={"action": ["DISCOVER", "READ"],
                        "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]},
            note="test-only fixture, same capability limits as the demo test",
        )
        self.ev = modules.evaluation.Evaluator(
            modules.evaluation.load_metadata(METADATA), server=SERVER_ID,
            boundary=self.boundary,
        )  # classified=None deliberately runs local classification; no HTTP.
        self.service = modules.service.DecisionService(modules.service.Settings(
            enterprise_path=Path(enterprise_path), opa_timeout=10.0,
        ))  # Explicit Settings, never Settings.from_env(). Requires opa on PATH.
        self._claim_lock = threading.Lock()
        self._used = False
        self.before_state = None
        self.evaluation = None
        self.d1_request = None
        self.pd_result = None
        self.control_result = None
        self.failure_type = None

    def __call__(self, request):
        with self._claim_lock:
            if self._used:
                raise RuntimeError("Test processor accepts one independent call only")
            self._used = True
        modules = self.components
        try:
            modules.request.validate_request(request)
            if request["context"]["data_source"] != "SYNTHETIC":
                raise ValueError("Test processor requires SYNTHETIC input")
            tool = request["tool"]
            if tool["origin"] != "mcp" or tool["mcp_server_id"] != SERVER_ID:
                raise ValueError("Test processor supports the google_workspace MCP fixture only")
            original = deepcopy(request)
            self.ev.begin(data_source="SYNTHETIC", note="independent PRE call; no Tool runs")
            self.before_state = deepcopy(self.ev.state())
            self.evaluation = self.ev.evaluate_call(
                tool["tool_name"], deepcopy(original["arguments"]), server=tool["mcp_server_id"],
            )
            context = modules.pei.D1Context(
                request_id=original["request_id"],
                evaluation_id=f"test-eval-{uuid4().hex}",
                session_id=original["session_id"], call_id=original["call_id"],
                mcp_server_id=tool["mcp_server_id"], tool_name=tool["tool_name"],
                profile_id=f"test-only-local-classification:{SERVER_ID}/{tool['tool_name']}",
                profile_version=TEST_PROFILE_VERSION, trajectory_index=0,
                boundary_id=TEST_BOUNDARY_ID, boundary_version="test-only-v1",
                c_base=self.boundary.as_record(), reach=self.evaluation["reach"],
            )  # No subject, profile_digest or evaluation_digest is invented.
            self.d1_request = modules.pei.to_d1(
                self.evaluation["policy_evaluation_input"]["fields"], context,
            )
            self.pd_result = self.service.decide_for_enforcement(self.d1_request)
            self.control_result = modules.en.build_allow_deny_result(
                original_call=original, pd_response=self.pd_result,
            )
            return self.control_result
        except Exception as error:
            self.failure_type = type(error)
            raise  # PD errors / ESCALATE / TRANSFORM remain distinct EN errors.
        finally:
            # Discard the open PRE evaluation. Never turn ALLOW into EXECUTED,
            # never absorb a synthetic result, and never advance runtime state.
            self.ev.abandon_call()
