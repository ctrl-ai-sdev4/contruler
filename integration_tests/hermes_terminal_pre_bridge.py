"""One independent LIVE-format terminal PRE bridge; not Hermes authentication.

The caller MUST supply enterprise_path and ev_data_source as trusted local
initialization arguments. There is no automatic LIVE -> EV source mapping.
The meaning/evidence for the chosen EV source remains the caller's explicit
integration assumption; neither this argument nor loopback authenticates Hermes.

Reuse of TerminalPreProcessor intentionally retains TEST-ONLY local metadata,
locally classified profiles, unpublished profile/boundary references and the
full D1 Schema. Its private _build_d1 is a demo dependency, not an operating
common serializer. EV (None, terminal) is not Host identity attestation.
No policy Rule, Tool execution, retry, or POST state commit is added.

Importing starts no service/OPA/socket. Construction performs the existing real
PD/OPA readiness checks. running_bridge() opens the existing development
Receiver only when explicitly entered by a caller. No CLI starts implicitly.
"""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path

if __package__:
    from .terminal_metadata import METADATA
    from .terminal_pre_processor import IDS, TerminalPreProcessor
    from .temporary_guard_processor import load_components
else:
    from terminal_metadata import METADATA
    from terminal_pre_processor import IDS, TerminalPreProcessor
    from temporary_guard_processor import load_components


class HermesTerminalPreBridge(TerminalPreProcessor):
    """Single-use processor= callback; accepted LIVE is an unauthenticated label."""

    def __init__(self, *, enterprise_path, ev_data_source, metadata_path=METADATA):
        # Validate local configuration BEFORE constructing Evaluator/DecisionService.
        if not isinstance(enterprise_path, (str, Path)) or not str(enterprise_path).strip():
            raise ValueError("an explicit local enterprise policy path is required")
        if type(ev_data_source) is not str or not ev_data_source:
            raise ValueError("an explicit EV data source is required")
        load_components()  # Existing collision-checked imports, no service construction.
        from evidence.field import DATA_SOURCES
        if ev_data_source not in DATA_SOURCES or ev_data_source == "SYNTHETIC":
            raise ValueError("EV source must be valid and must not relabel LIVE as SYNTHETIC")
        self._ev_data_source = ev_data_source
        self.original_request = None
        # No policy default from the parent is used: the explicit path is forwarded.
        super().__init__(enterprise_path=enterprise_path, metadata_path=metadata_path)

    @property
    def ev_data_source(self):
        """Local initialization value; never read from HTTP or Tool Arguments."""
        return self._ev_data_source

    def __call__(self, request):
        with self._claim_lock:
            if self._used:
                raise RuntimeError("terminal PRE bridge accepts one independent request only")
            self._used = True
        m = self.components
        try:
            original = json.loads(m.request.serialize_request(request))
            self.original_request = deepcopy(original)
            if original["context"]["data_source"] != "LIVE":
                raise ValueError("LIVE-format terminal request required; no source rewriting")
            if original["tool"] != {"origin": "built_in", "tool_name": "terminal"}:
                raise ValueError("explicit built-in terminal identity required")
            self.argument_validator.validate(original["arguments"])
            self.ev.begin(
                data_source=self.ev_data_source,
                note="independent PRE; locally configured source assumption; unauthenticated LIVE label")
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
            raise  # ESCALATE/failures are never converted into ALLOW or DENY.
        finally:
            self.ev.abandon_call()  # Discard PRE only; never absorb_result().

    def summary(self):
        """Correct parent's synthetic label; expose no Arguments/results/errors."""
        result = super().summary()
        original = self.original_request
        result["source"] = original["context"]["data_source"] if original is not None else None
        result["ev_data_source"] = self.ev_data_source
        result["source_assumption"] = "TRUSTED_LOCAL_CONFIGURATION_NOT_AUTHENTICATION"
        result["hermes_origin_authenticated"] = False
        result["registry_identity_verified"] = False
        result["profile_boundary_status"] = "TEST_ONLY_UNPUBLISHED"
        if original is not None:
            result["ids"].update({key: original[key] for key in IDS})
        return result


@contextmanager
def running_bridge(*, enterprise_path, ev_data_source, metadata_path=METADATA):
    """Explicit local demo lifetime; yield (processor, ephemeral loopback server).

    No default policy/source, no environment settings, and no Tool execution.
    The second request is rejected even when the first was invalid. Context
    entry constructs the real PD service and starts the existing Receiver.
    """
    processor = HermesTerminalPreBridge(
        enterprise_path=enterprise_path, ev_data_source=ev_data_source,
        metadata_path=metadata_path)
    with processor.components.receiver.running_receiver(processor=processor) as server:
        yield processor, server
