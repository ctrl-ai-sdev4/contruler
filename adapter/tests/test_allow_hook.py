"""Synthetic Hook inputs and fake senders only; no Hermes, sockets or Tools."""

import builtins
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import copy
import importlib
import io
import json
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_plugin"))
adapter = importlib.import_module("ctrlai_adapter")
allow = importlib.import_module("ctrlai_adapter.allow_hook")
trial = importlib.import_module("ctrlai_adapter.g3_trial")
transport = importlib.import_module("ctrlai_adapter.policy_transport")
identity = importlib.import_module("ctrlai_adapter.terminal_identity")


def displayed_approval(description):
    """Decode the labelled builtin prompt to compare it with the evaluated input."""
    fields = dict(line.split(': ', 1) for line in description.splitlines())
    policy = {'title': json.loads(fields['정책 제목'])}
    for field, label in (('risks', '위험'), ('unchecked', '미확인')):
        items = [json.loads(value) for key, value in fields.items() if key.startswith(label + ' [')]
        policy[field] = items if items else json.loads(fields[label])
    policy.update(json.loads(fields.get('추가 정책 정보', '{}')))
    return policy, {'tool_name': json.loads(fields['Tool 이름']), 'arguments': json.loads(fields['실행 인자'])}


def fixture():
    return {"tool_name": "terminal", "args": {"command": "pwd"},
            "session_id": " session_fixture ", "tool_call_id": " call_fixture ",
            "task_id": "task_fixture", "turn_id": "turn_fixture",
            "api_request_id": "api_fixture"}


def normal_result(request, **kwargs):
    return {"tool_call": {key: request[key] for key in allow._IDS},
            "decision_id": " 결정_fixture ", "evaluation_id": " 평가_fixture ",
            "decision": "ALLOW", "directive": "CONTINUE"}


def escalate_result(request):
    return {"tool_call": {key: request[key] for key in allow._IDS},
            "decision_id": " decision_fixture ", "evaluation_id": " evaluation_fixture ",
            "decision": "ESCALATE", "directive": "REQUEST_USER_DECISION",
            "message": {"title": " 판단 요청 ", "risks": ["risk", "risk", "  "],
                        "unchecked": ["확인 전 😀"],
                        "extra": {"nested": [None, True, {"순서": "유지\n\t"}]}}}


def transform_result(request):
    return {"tool_call": {key: request[key] for key in allow._IDS},
            "decision_id": " decision_transform ", "evaluation_id": " evaluation_transform ",
            "decision": "TRANSFORM", "directive": "REQUEST_REVISION",
            "transform": {"operation": "TARGETS_REDUCE", "target": None,
                          "max": 1.0, "current": None,
                          "instruction": " \nReduce the target list and send again. 😀\t ",
                          "extra": {"nested": [None, True, "unchanged"]}}}


def classic_cli_fixture():
    """Memory-only Host shapes; never import/instantiate a real CLI or UI."""
    state = SimpleNamespace(calls=[], choice="once", error=None)

    class CLIModalMixin:
        def _approval_callback(self, command, description, *, allow_session=True,
                               allow_permanent=True, smart_denied=False, require_complete_display=False,
                               approval_title=None):
            if approval_title != 'CONTRULER 실행 승인 요청':
                raise AssertionError('CONTRULER approval must use the common title')
            if not require_complete_display:
                raise AssertionError('CONTRULER approval must request complete display')
            state.calls.append((command, description, allow_session, allow_permanent))
            if state.error is not None:
                raise state.error
            return state.choice

    class HermesCLI(CLIModalMixin):
        pass

    class Application:
        pass

    state.app = Application()
    state.app.is_running = True
    state.app.loop = SimpleNamespace(is_running=lambda: True)
    state.owner = HermesCLI()
    state.owner._app = state.app
    state.resolver = Mock(return_value=0.0)
    state.getter = Mock(return_value=state.owner._approval_callback)
    state.interactive = Mock(return_value=True)
    state.no_human = Mock(return_value=False)
    state.gate = Mock(side_effect=AssertionError("approval gate forbidden"))
    state.cache = Mock(side_effect=AssertionError("approval cache forbidden"))
    state.modules = {}
    for name, attrs in (
        ("hermes_cli.plugins", {"_resolve_hook_callback_timeout": state.resolver}),
        ("tools.approval_context", {"_is_interactive_cli": state.interactive,
                                    "_no_user_can_answer": state.no_human}),
        ("tools.terminal_tool", {"_get_approval_callback": state.getter}),
        ("cli", {"HermesCLI": HermesCLI}),
        ("hermes_cli.cli_modal_mixin", {"CLIModalMixin": CLIModalMixin}),
        ("prompt_toolkit.application.application", {"Application": Application}),
        ("tools.approval", {"request_tool_approval": state.gate, "is_approved": state.cache}),
    ):
        module = ModuleType(name)
        vars(module).update(attrs)
        state.modules[name] = module
    return state


class AllowHookTests(unittest.TestCase):
    def setUp(self):
        self.direct_tool = Mock(side_effect=AssertionError("Tool execution forbidden"))
        self.wait = SimpleNamespace(active=False, events=[])

        @contextmanager
        def wait_window():
            self.wait.events.append(("enter", self.wait.active))
            self.wait.active = True
            try:
                yield
            finally:
                self.wait.active = False
                self.wait.events.append(("exit", self.wait.active))

        self.wait_factory = Mock(side_effect=wait_window)
        patches = [
            patch.dict(os.environ, {}, clear=True),
            patch("socket.socket", side_effect=AssertionError("network forbidden")),
            patch("subprocess.Popen", side_effect=AssertionError("process forbidden")),
            patch.dict(sys.modules, {
                "model_tools": SimpleNamespace(handle_function_call=self.direct_tool),
                "tools.registry": SimpleNamespace(registry=SimpleNamespace(dispatch=self.direct_tool)),
                "tools.terminal_tool": SimpleNamespace(_handle_terminal=self.direct_tool,
                                                       terminal_tool=self.direct_tool),
                "tools.approval_human_wait": SimpleNamespace(human_wait_window=self.wait_factory),
            }),
            patch.object(allow, "observe_loaded_terminal_identity", return_value=
                         identity.TerminalIdentityObservation(True, "matched_at_lookup")),
            patch.object(allow, "send_policy_request", side_effect=normal_result),
            patch.object(adapter, "adapter_entry", wraps=adapter.adapter_entry),
            patch.object(trial, "send_mock_request", side_effect=AssertionError("Mock send forbidden")),
        ]
        values = []
        for item in patches:
            values.append(item.start())
            self.addCleanup(item.stop)
        self.identity, self.sender, self.observer, self.mock_sender = values[4:]

    def tearDown(self):
        self.direct_tool.assert_not_called()

    def call(self, **overrides):
        inputs = fixture()
        inputs.update(overrides)
        return adapter._on_allow_pre_tool_call(port=12345, **inputs)

    def assert_block(self, result):
        self.assertEqual({"action": "block", "message": allow._BLOCK_MESSAGE}, result)
        self.assertTrue(result["message"])

    def test_allow_preserves_observation_arguments_ids_and_sends_once(self):
        inputs = fixture()
        before = copy.deepcopy(inputs)
        self.assertIsNone(adapter._on_allow_pre_tool_call(port=12345, **inputs))
        self.assertEqual(before, inputs)
        self.observer.assert_called_once_with(**inputs)
        self.assertIs(inputs["args"], self.observer.call_args.kwargs["args"])
        request = self.sender.call_args.args[0]
        self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)
        self.assertEqual({"origin": "built_in", "tool_name": inputs["tool_name"]}, request["tool"])
        self.assertEqual(inputs["args"], request["arguments"])
        self.assertIsNot(inputs["args"], request["arguments"])
        self.assertEqual(inputs["tool_call_id"], request["call_id"])
        self.assertEqual(inputs["session_id"], request["session_id"])
        self.assertNotEqual(inputs["api_request_id"], request["request_id"])
        self.assertEqual({"data_source": "LIVE"}, request["context"])
        self.mock_sender.assert_not_called()

    def test_normal_deny_blocks_without_mutating_inputs(self):
        self.sender.side_effect = lambda request, **kw: {
            **normal_result(request), "decision": "DENY", "directive": "BLOCK"}
        inputs = fixture()
        before = copy.deepcopy(inputs)
        self.assert_block(adapter._on_allow_pre_tool_call(port=12345, **inputs))
        self.assertEqual(before, inputs)
        self.assertEqual(1, self.sender.call_count)

    def test_builtin_five_field_results_preserve_ids_and_require_matching_allow(self):
        with patch.object(allow, "observe_loaded_builtin_identity", return_value=
                          allow.BuiltinIdentityObservation(True, "synthetic", "read_file", "file", "scope")):
            for tool_name, args in (("terminal", {"command": "synthetic", "nested": [True, 1]}),
                                    ("read_file", {"path": "/synthetic/input.txt", "offset": 2})):
                for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
                    replies = []

                    def sender(request, **kwargs):
                        reply = {**normal_result(request), "decision": decision, "directive": directive}
                        replies.append((reply, copy.deepcopy(reply)))
                        return reply

                    self.sender.reset_mock()
                    self.sender.side_effect = sender
                    inputs = {**fixture(), "tool_name": tool_name, "args": args}
                    before = copy.deepcopy(inputs)
                    with self.subTest(tool=tool_name, decision=decision), \
                         patch.object(allow, "_parse_policy_response", wraps=allow._parse_policy_response) as parser:
                        result = adapter._on_allow_pre_tool_call(port=12345, **inputs)
                        if decision == "ALLOW":
                            self.assertIsNone(result)
                        else:
                            self.assert_block(result)
                        parser.assert_called_once()
                        self.assertEqual(replies[0][1], json.loads(parser.call_args.args[0]))
                        request = self.sender.call_args.args[0]
                        self.assertEqual(tuple(request[key] for key in allow._IDS),
                                         parser.call_args.kwargs["expected_ids"])
                    self.assertEqual(before, inputs)
                    self.assertEqual(replies[0][1], replies[0][0])
                    self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)

    def test_substituted_builtin_sender_cannot_bypass_five_field_validation(self):
        changes = [lambda result: (result.pop("decision_id"), result.pop("evaluation_id"))]
        for field in ("tool_call", "decision_id", "evaluation_id", "decision", "directive"):
            changes.append(lambda result, field=field: result.pop(field))
        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, 1.5, [], {}, "", " \t\n", "\ud800"):
                changes.append(lambda result, field=field, value=value: result.update({field: value}))
        for field in allow._IDS:
            changes.append(lambda result, field=field: result["tool_call"].pop(field))
            changes.append(lambda result, field=field: result["tool_call"].update({field: "other"}))
        for field in ("extra", "message", "transform"):
            changes.append(lambda result, field=field: result.update({field: None}))
        changes.extend((lambda result: result.update(directive="BLOCK"),
                        lambda result: result.update(directive=None),
                        lambda result: result.update(decision="allow"),
                        lambda result: result.update(decision=True),
                        lambda result: result["tool_call"].update(extra="unexpected")))
        with patch.object(allow, "observe_loaded_builtin_identity", return_value=
                          allow.BuiltinIdentityObservation(True, "synthetic", "read_file", "file", "scope")):
            for tool_name, args in (("terminal", {"command": "synthetic"}),
                                    ("read_file", {"path": "/synthetic/input.txt"})):
                for index, change in enumerate(changes):
                    def sender(request, **kwargs):
                        result = normal_result(request)
                        change(result)
                        return result

                    self.sender.reset_mock()
                    self.sender.side_effect = sender
                    with self.subTest(tool=tool_name, case=index):
                        self.assert_block(self.call(tool_name=tool_name, args=args))
                    self.sender.assert_called_once()

    def test_transport_and_validation_errors_block_without_retry_or_disclosure(self):
        errors = [transport.PolicyResponseError(stage, processing_unknown=True)
                  for stage in ("connect_failed", "send_failed", "response_timeout",
                                "response_lost", "response_structure", "id_mismatch")]
        errors += [RuntimeError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                self.sender.reset_mock()
                self.sender.side_effect = error
                self.assert_block(self.call())
                self.assertEqual(1, self.sender.call_count)

    def test_mock_ack_and_unexpected_results_never_allow(self):
        def candidates(request):
            good = normal_result(request)
            return [None, True, [], {},
                    {"mock_received": True, **good["tool_call"]},
                    {**good, "mock_received": True},
                    {**good, "decision": "DENY"},
                    {**good, "directive": "BLOCK"},
                    {**good, "decision": "ESCALATE"},
                    {**good, "directive": "continue"},
                    {**good, "tool_call": None}]
        for index in range(11):
            with self.subTest(index=index):
                self.sender.reset_mock()
                self.sender.side_effect = lambda request, **kw: candidates(request)[index]
                self.assert_block(self.call())
                self.assertEqual(1, self.sender.call_count)

    def test_each_response_identifier_must_match(self):
        for key in allow._IDS:
            with self.subTest(key=key):
                def mismatch(request, **kwargs):
                    result = normal_result(request)
                    result["tool_call"][key] = "different_fixture"
                    return result
                self.sender.side_effect = mismatch
                self.assert_block(self.call())

    def test_response_ids_are_bound_before_sender_mutation(self):
        def mutate(request, **kwargs):
            request["call_id"] = "changed_fixture"
            return normal_result(request)
        self.sender.side_effect = mutate
        self.assert_block(self.call())

    def test_untrusted_or_missing_identity_blocks_before_send(self):
        for observation in (None, True, identity.TerminalIdentityObservation(False, "handler_mismatch"),
                            identity.TerminalIdentityObservation(1, "invalid")):
            with self.subTest(observation=observation):
                self.identity.return_value = observation
                self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_identity_lookup_errors_are_sanitized(self):
        for error in (RuntimeError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")):
            self.identity.side_effect = error
            self.assert_block(self.call())
        self.sender.assert_not_called()

    def test_unsupported_names_and_non_object_arguments_block_before_send(self):
        for overrides in ({"tool_name": "mcp__server__terminal"}, {"tool_name": " terminal "},
                          {"tool_name": "write_file"}, {"args": []}):
            with self.subTest(overrides=overrides):
                self.assert_block(self.call(**overrides))
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_terminal_json_arguments_reach_policy_without_pwd_gate(self):
        for args in ({"command": "pwd "}, {"command": "different", "workdir": "/synthetic"},
                     {"command": "data only", "extra": {"items": [1, True, None, "한글"]}}, {}):
            with self.subTest(args=args):
                self.assertIsNone(self.call(args=args))
                request = self.sender.call_args.args[0]
                self.assertEqual(args, request["arguments"])
                self.assertIsNot(args, request["arguments"])

    def test_nested_argument_type_mutation_during_identity_lookup_blocks_before_send(self):
        for replacement in (True, 1.0, 2):
            with self.subTest(replacement=replacement):
                arguments={"command": "synthetic", "payload": {"items": [1]}}
                def mutate():
                    arguments["payload"]["items"][0]=replacement
                    return identity.TerminalIdentityObservation(True, "matched_at_lookup")
                self.identity.side_effect=mutate
                self.assert_block(self.call(args=arguments))
                self.sender.assert_not_called()

    def test_invalid_source_ids_block_before_send(self):
        for key in ("session_id", "tool_call_id"):
            for value in (None, "", " ", 1):
                with self.subTest(key=key, value=value):
                    self.assert_block(self.call(**{key: value}))
        self.sender.assert_not_called()

    def test_invalid_explicit_port_blocks_before_identity_or_send(self):
        for port in (None, True, "12345", 0, 65536):
            self.assert_block(adapter._on_allow_pre_tool_call(port=port, **fixture()))
        self.identity.assert_not_called()
        self.sender.assert_not_called()

    def test_args_changed_during_lookup_cannot_expand_scope(self):
        args = {"command": "pwd"}
        def mutate():
            args["command"] = "synthetic_other_command"
            return identity.TerminalIdentityObservation(True, "matched_at_lookup")
        self.identity.side_effect = mutate
        self.assert_block(self.call(args=args))
        self.sender.assert_not_called()

    def test_each_call_sends_once_with_independent_request_id(self):
        self.assertIsNone(self.call(tool_call_id="call_a"))
        self.assertIsNone(self.call(tool_call_id="call_b"))
        first, second = [call.args[0] for call in self.sender.call_args_list]
        self.assertEqual(2, self.sender.call_count)
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(("call_a", "call_b"), (first["call_id"], second["call_id"]))

    def test_enabled_g3_cannot_bypass_policy_allow_deny_or_failure(self):
        os.environ.update(CTRLAI_ADAPTER_G3_TEST_ENABLED="1", CTRLAI_ADAPTER_G3_TEST_PORT="54321")
        with patch.object(trial, "run_terminal_trial", return_value=None) as g3:
            self.assertIsNone(self.call())
            self.sender.side_effect = lambda request, **kw: {
                **normal_result(request), "decision": "DENY", "directive": "BLOCK"}
            self.assert_block(self.call())
            self.sender.side_effect = transport.PolicyResponseError("response_timeout")
            self.assert_block(self.call())
            g3.assert_not_called()
        self.assertEqual(3, self.sender.call_count)
        self.mock_sender.assert_not_called()

    def test_registered_hook_remains_inactive_for_policy_and_preserves_g3(self):
        ctx = Mock()
        ctx.get_config.side_effect = lambda key, default=None: default
        adapter.register(ctx)
        self.assertEqual(2, ctx.register_hook.call_count)
        ctx.register_hook.assert_any_call("pre_tool_call", adapter._on_pre_tool_call)
        ctx.register_hook.assert_any_call("post_tool_call", adapter._on_post_tool_call)
        self.assertIsNone(adapter._on_pre_tool_call(**fixture()))
        self.sender.assert_not_called()
        os.environ.update(CTRLAI_ADAPTER_G3_TEST_ENABLED="1", CTRLAI_ADAPTER_G3_TEST_PORT="54321")
        with patch.object(trial, "run_terminal_trial", return_value=None) as g3:
            self.assertIsNone(adapter._on_pre_tool_call(**fixture()))
            g3.assert_called_once()
        self.sender.assert_not_called()

    def test_helper_import_errors_return_static_block_without_observation_or_send(self):
        original_import = builtins.__import__
        for error in (ImportError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")):
            def fail_import(name, *args, **kwargs):
                if name == "allow_hook":
                    raise error
                return original_import(name, *args, **kwargs)
            with patch("builtins.__import__", side_effect=fail_import):
                result = self.call()
                self.assertEqual({"action": "block",
                                  "message": "CONTRULER policy check did not permit continuation."}, result)
                self.assertTrue(result["message"])
        self.observer.assert_not_called()
        self.sender.assert_not_called()

    def test_observation_errors_return_static_block_without_send(self):
        for error in (RuntimeError("SYNTHETIC_PRIVATE_VALUE"), SystemExit("SYNTHETIC_PRIVATE_VALUE")):
            self.observer.side_effect = error
            result = self.call()
            self.assertEqual({"action": "block",
                              "message": "CONTRULER policy check did not permit continuation."}, result)
            self.assertTrue(result["message"])
        self.sender.assert_not_called()

    def test_helper_call_errors_return_static_block(self):
        with patch.object(allow, "run_terminal_allow", side_effect=RuntimeError("SYNTHETIC_PRIVATE_VALUE")):
            result = self.call()
            self.assertEqual({"action": "block",
                              "message": "CONTRULER policy check did not permit continuation."}, result)
            self.assertTrue(result["message"])
        self.observer.assert_called_once()
        self.sender.assert_not_called()

    def test_real_parser_accepts_synthetic_allow_and_deny_without_network(self):
        for decision, directive in (("ALLOW", "CONTINUE"), ("DENY", "BLOCK")):
            def parsed_sender(request, **kwargs):
                result = {**normal_result(request), "decision": decision, "directive": directive}
                return transport._parse_policy_response(
                    json.dumps(result).encode("utf-8"),
                    expected_ids=tuple(request[key] for key in allow._IDS))
            self.sender.reset_mock()
            self.sender.side_effect = parsed_sender
            result = self.call()
            if decision == "ALLOW":
                self.assertIsNone(result)
            else:
                self.assert_block(result)
            self.assertEqual(1, self.sender.call_count)

    def test_real_parser_rejects_mock_ack_mismatch_and_bad_json(self):
        for variant in ("ack", *allow._IDS, "pair", "json", "duplicate"):
            with self.subTest(variant=variant):
                def parsed_sender(request, **kwargs):
                    result = normal_result(request)
                    if variant == "ack":
                        result = {"mock_received": True, **result["tool_call"]}
                    elif variant in allow._IDS:
                        result["tool_call"][variant] = "other_fixture"
                    elif variant == "pair":
                        result["directive"] = "BLOCK"
                    raw = json.dumps(result).encode("utf-8")
                    if variant == "json":
                        raw = b"{"
                    elif variant == "duplicate":
                        raw = b'{"decision":"ALLOW","decision":"ALLOW"}'
                    return transport._parse_policy_response(
                        raw, expected_ids=tuple(request[key] for key in allow._IDS))
                self.sender.reset_mock()
                self.sender.side_effect = parsed_sender
                self.assert_block(self.call())
                self.assertEqual(1, self.sender.call_count)

    def test_transform_builtin_block_preserves_instruction_and_arguments_without_approval(self):
        resume = Mock()
        with patch.object(allow, "observe_loaded_builtin_identity", return_value=
                          allow.BuiltinIdentityObservation(True, "synthetic", "read_file", "file", "scope")), \
             patch.object(allow, "_terminal_escalate_poc") as poc, \
             patch.object(allow, "_current_classic_cli_callback") as acquire:
            for tool_name, args in (("terminal", {"command": "synthetic", "nested": [True, 1]}),
                                    ("read_file", {"path": "/synthetic", "offset": 2})):
                for instruction in (" \nReduce the target list and send again. 😀\t ", " \t\n"):
                    with self.subTest(tool=tool_name, instruction=repr(instruction)):
                        responses = []

                        def sender(request, **kw):
                            result = transform_result(request)
                            result["transform"]["instruction"] = instruction
                            responses.append((result, copy.deepcopy(result)))
                            return result

                        self.sender.side_effect = sender
                        inputs = {**fixture(), "tool_name": tool_name, "args": args}
                        before = copy.deepcopy(inputs)
                        result = adapter._on_allow_pre_tool_call(port=12345, terminal_resume=resume, **inputs)
                        self.assertEqual({"action": "block", "message": instruction}, result)
                        self.assertEqual(before, inputs)
                        self.assertEqual(responses[0][1], responses[0][0])
        poc.assert_not_called()
        acquire.assert_not_called()
        resume.prepare.assert_not_called()
        resume.approve.assert_not_called()
        self.wait_factory.assert_not_called()

    def test_transform_real_transport_parser_result_reaches_builtin_block(self):
        def sender(request, **kw):
            return transport._parse_policy_response(
                json.dumps(transform_result(request), ensure_ascii=False).encode("utf-8"),
                expected_ids=tuple(request[key] for key in allow._IDS))

        self.sender.side_effect = sender
        self.assertEqual({"action": "block", "message": " \nReduce the target list and send again. 😀\t "},
                         self.call())
        self.assertEqual(1, self.sender.call_count)

    def test_invalid_transform_from_substituted_sender_blocks_without_approval(self):
        changes = []
        for field in ("tool_call", "decision_id", "evaluation_id", "decision", "directive", "transform"):
            changes.append(lambda result, field=field: result.pop(field))
        for field in allow._IDS:
            changes.append(lambda result, field=field: result["tool_call"].pop(field))
            for value in ("different", None, True, ""):
                changes.append(lambda result, field=field, value=value: result["tool_call"].update({field: value}))
        for field in ("decision_id", "evaluation_id"):
            for value in (None, True, 1, "", " \t", "\ud800"):
                changes.append(lambda result, field=field, value=value: result.update({field: value}))
        for field, values in {
            "decision": ("ALLOW", "DENY", "transform", None),
            "directive": ("CONTINUE", "BLOCK", "REQUEST_USER_DECISION", None),
            "transform": (None, {}, [], "transform"),
        }.items():
            for value in values:
                changes.append(lambda result, field=field, value=value: result.update({field: value}))
        for field in ("operation", "target", "max", "instruction"):
            changes.append(lambda result, field=field: result["transform"].pop(field))
        for field, values in {
            "operation": ("LIMIT_REDUCE", None), "target": (True,),
            "max": (True, -1, 0.5, float("inf")), "current": (False, -1),
            "instruction": (None, "", True, "\ud800"),
            "extra": (("tuple",), {1: "nonstring key"}, {"nested": ["\ud800"]}),
        }.items():
            for value in values:
                changes.append(lambda result, field=field, value=value: result["transform"].update({field: value}))
        changes.append(lambda result: result.update(message=None))
        resume = Mock()
        with patch.object(allow, "observe_loaded_builtin_identity", return_value=
                          allow.BuiltinIdentityObservation(True, "synthetic", "read_file", "file", "scope")), \
             patch.object(allow, "_terminal_escalate_poc") as poc, \
             patch.object(allow, "_current_classic_cli_callback") as acquire:
            for tool_name, args in (("terminal", {"command": "pwd"}), ("read_file", {"path": "/synthetic"})):
                for index, change in enumerate(changes):
                    def sender(request, **kw):
                        result = transform_result(request)
                        change(result)
                        return result

                    self.sender.reset_mock()
                    self.sender.side_effect = sender
                    with self.subTest(tool=tool_name, case=index):
                        self.assert_block(self.call(tool_name=tool_name, args=args, terminal_resume=resume))
                        self.assertEqual(1, self.sender.call_count)
        poc.assert_not_called()
        acquire.assert_not_called()
        resume.prepare.assert_not_called()
        resume.approve.assert_not_called()
        self.wait_factory.assert_not_called()

    def test_transform_rechecks_ids_captured_before_sender_mutation(self):
        def sender(request, **kw):
            for field in allow._IDS:
                request[field] = "changed"
            return transform_result(request)

        self.sender.side_effect = sender
        self.assert_block(self.call())
        self.assertEqual(1, self.sender.call_count)

    def test_transform_results_and_failure_are_not_reused_across_calls(self):
        results = []

        def sender(request, **kw):
            result = transform_result(request)
            result["transform"]["instruction"] = "Revise " + request["call_id"]
            results.append(copy.deepcopy(result))
            return result

        self.sender.side_effect = sender
        self.assertEqual({"action": "block", "message": "Revise first"}, self.call(tool_call_id="first"))
        self.sender.side_effect = None
        self.sender.return_value = results[0]
        self.assert_block(self.call(tool_call_id="second"))
        self.sender.side_effect = sender
        self.assertEqual({"action": "block", "message": "Revise third"}, self.call(tool_call_id="third"))
        self.sender.side_effect = transport.PolicyResponseError("response_timeout", processing_unknown=True)
        self.assert_block(self.call(tool_call_id="fourth"))
        self.assertEqual(4, self.sender.call_count)
        self.assertEqual(4, len({item.args[0]["request_id"] for item in self.sender.call_args_list}))

    def test_escalate_is_distinct_from_deny_and_failure_but_never_allows(self):
        self.sender.side_effect = lambda request, **kw: escalate_result(request)
        with patch.object(allow, "_terminal_escalate_poc", wraps=allow._terminal_escalate_poc) as poc:
            self.assert_block(self.call())
        poc.assert_called_once()
        self.assertEqual("ESCALATE", poc.call_args.args[0]["decision"])
        self.assertEqual(1, self.sender.call_count)

    def test_real_parser_escalate_reaches_poc_without_input_activation(self):
        results = []

        def sender(request, **kwargs):
            result = transport._parse_policy_response(
                json.dumps(escalate_result(request), ensure_ascii=False).encode("utf-8"),
                expected_ids=tuple(request[key] for key in allow._IDS))
            results.append(copy.deepcopy(result))
            return result

        self.sender.side_effect = sender
        with patch.object(allow, "_terminal_escalate_poc", wraps=allow._terminal_escalate_poc) as poc:
            self.assert_block(self.call())
        request = self.sender.call_args.args[0]
        poc.assert_called_once_with(results[0], tuple(request[key] for key in allow._IDS),
                                    tool_name="terminal", arguments={"command": "pwd"})
        self.assertEqual(escalate_result(request), results[0])

    def test_escalate_requires_zero_timeout_before_current_thread_callback_lookup(self):
        for timeout in (30, -1, None, False, float("nan"), 0):
            with self.subTest(timeout=timeout):
                cli = classic_cli_fixture()
                cli.resolver.return_value = timeout
                with patch.dict(sys.modules, cli.modules), \
                        patch("builtins.input", side_effect=AssertionError("stdin forbidden")):
                    self.sender.side_effect = lambda request, **kw: escalate_result(request)
                    self.assert_block(self.call())
                cli.resolver.assert_called_once_with()
                if type(timeout) is int and timeout == 0:
                    cli.getter.assert_called_once_with()
                    self.assertEqual(1, len(cli.calls))
                else:
                    cli.getter.assert_not_called()
                    self.assertEqual([], cli.calls)
                cli.gate.assert_not_called()
                cli.cache.assert_not_called()

    def test_invalid_escalate_never_enters_cli_acquisition(self):
        for variant in (*allow._IDS, "message", "directive", "decision_id"):
            with self.subTest(variant=variant):
                def sender(request, **kwargs):
                    result = escalate_result(request)
                    if variant in allow._IDS:
                        result["tool_call"][variant] = "other"
                    elif variant == "message":
                        result["message"]["risks"] = [""]
                    elif variant == "directive":
                        result["directive"] = "CONTINUE"
                    else:
                        result["decision_id"] = " "
                    return result

                self.sender.side_effect = sender
                with patch.object(allow, "_current_classic_cli_callback") as acquire:
                    self.assert_block(self.call())
                acquire.assert_not_called()
        self.wait_factory.assert_not_called()

    def test_wait_window_excludes_send_validation_lookup_and_serialization(self):
        original_parser = allow._parse_policy_response
        original_dumps = json.dumps

        def sender(request, **kwargs):
            self.wait.events.append(("send", self.wait.active))
            return escalate_result(request)

        def parser(*args, **kwargs):
            self.wait.events.append(("validate", self.wait.active))
            return original_parser(*args, **kwargs)

        def dumps(*args, **kwargs):
            self.wait.events.append(("serialize", self.wait.active))
            return original_dumps(*args, **kwargs)

        def callback(*args, **kwargs):
            self.wait.events.append(("callback", self.wait.active))
            return "once"

        def acquire():
            self.wait.events.append(("lookup", self.wait.active))
            return callback

        self.sender.side_effect = sender
        with patch.object(allow, "_parse_policy_response", side_effect=parser), \
                patch.object(allow, "_current_classic_cli_callback", side_effect=acquire), \
                patch.object(json, "dumps", side_effect=dumps):
            self.assert_block(self.call())
        self.wait_factory.assert_called_once_with()  # Host context, no CTRL+AI key
        self.assertEqual([("enter", False), ("callback", True), ("exit", False)],
                         self.wait.events[-3:])
        for name in ("send", "validate", "lookup", "serialize"):
            self.assertIn((name, False), self.wait.events)
            self.assertNotIn((name, True), self.wait.events)
        self.assertFalse(self.wait.active)

    def test_wait_window_closes_for_input_results_and_exceptions(self):
        request = {key: key + "_fixture" for key in allow._IDS}
        outcomes = ("once", "deny", "timeout", "cancelled", "session", "always", None,
                    RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT"), SystemExit(), KeyboardInterrupt())
        for outcome in outcomes:
            with self.subTest(outcome=type(outcome).__name__):
                self.wait.events.clear()

                def callback(*args, **kwargs):
                    self.wait.events.append(("callback", self.wait.active))
                    if isinstance(outcome, BaseException):
                        raise outcome
                    return outcome

                self.assert_block(allow._terminal_escalate_poc(
                    escalate_result(request), tuple(request[key] for key in allow._IDS),
                    input_callback=callback))
                self.assertEqual([("enter", False), ("callback", True), ("exit", False)],
                                 self.wait.events)
                self.assertFalse(self.wait.active)

    def test_wait_api_missing_or_initialization_and_cleanup_errors_block(self):
        request = {key: key + "_fixture" for key in allow._IDS}
        for failure in ("module", "function", "factory", "enter", "exit"):
            with self.subTest(failure=failure):
                callback = Mock(return_value="once")
                manager = Mock()
                manager.__enter__ = Mock()
                manager.__exit__ = Mock(return_value=False)
                factory = Mock(return_value=manager)
                module = SimpleNamespace(human_wait_window=factory)
                error = RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT")
                if failure == "module":
                    module = None
                elif failure == "function":
                    module = SimpleNamespace()
                elif failure == "factory":
                    factory.side_effect = error
                elif failure == "enter":
                    manager.__enter__.side_effect = error
                else:
                    manager.__exit__.side_effect = error
                with patch.dict(sys.modules, {"tools.approval_human_wait": module}), self.assertNoLogs():
                    self.assert_block(allow._terminal_escalate_poc(
                        escalate_result(request), tuple(request[key] for key in allow._IDS),
                        input_callback=callback))
                self.assertEqual(1 if failure == "exit" else 0, callback.call_count)
                if failure == "exit":
                    manager.__exit__.assert_called_once()

    def test_cli_callback_absence_and_api_errors_block_without_disclosure(self):
        for variant in ("none", "missing_getter", "getter_error", "resolver_error", "missing_module"):
            with self.subTest(variant=variant):
                cli = classic_cli_fixture()
                if variant == "none":
                    cli.getter.return_value = None
                elif variant == "missing_getter":
                    del cli.modules["tools.terminal_tool"]._get_approval_callback
                elif variant == "getter_error":
                    cli.getter.side_effect = RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT")
                elif variant == "resolver_error":
                    cli.resolver.side_effect = RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT")
                else:
                    cli.modules["cli"] = None
                self.sender.side_effect = lambda request, **kw: escalate_result(request)
                stdout, stderr = io.StringIO(), io.StringIO()
                # The existing adapter_entry emits one metadata-only INFO.
                # Capture it while rejecting any additional/error disclosure.
                with patch.dict(sys.modules, cli.modules), self.assertLogs(level="INFO") as logs, \
                        redirect_stdout(stdout), redirect_stderr(stderr):
                    self.assert_block(self.call())
                self.assertEqual([], cli.calls)
                self.assertEqual(1, len(logs.records))
                self.assertEqual("INFO", logs.records[0].levelname)
                self.assertNotIn("SYNTHETIC_PRIVATE_PD_TEXT", "\n".join(logs.output))
                self.assertNotIn("판단 요청", "\n".join(logs.output))
                self.assertEqual("", stdout.getvalue() + stderr.getvalue())

    def test_noninteractive_and_unattended_contexts_do_not_lookup_callback(self):
        for interactive, no_human in ((False, False), (True, True), (None, False), (True, None)):
            cli = classic_cli_fixture()
            cli.interactive.return_value = interactive
            cli.no_human.return_value = no_human
            self.sender.side_effect = lambda request, **kw: escalate_result(request)
            with patch.dict(sys.modules, cli.modules):
                self.assert_block(self.call())
            cli.getter.assert_not_called()
            self.assertEqual([], cli.calls)

    def test_unsupported_callback_owner_method_and_ui_are_rejected(self):
        for variant in ("plain", "foreign_owner", "overridden", "no_app", "foreign_app",
                        "stopped_app", "no_loop", "stopped_loop", "ui_thread"):
            with self.subTest(variant=variant):
                cli = classic_cli_fixture()
                if variant == "plain":
                    cli.getter.return_value = lambda *a, **k: None
                elif variant == "foreign_owner":
                    cli.modules["cli"].HermesCLI = type("OtherCLI", (), {})
                elif variant == "overridden":
                    cli.modules["cli"].HermesCLI._approval_callback = lambda *a, **k: None
                    cli.getter.return_value = cli.owner._approval_callback
                elif variant == "no_app":
                    cli.owner._app = None
                elif variant == "foreign_app":
                    cli.owner._app = SimpleNamespace(is_running=True, loop=cli.app.loop)
                elif variant == "stopped_app":
                    cli.app.is_running = False
                elif variant == "no_loop":
                    cli.app.loop = None
                elif variant == "stopped_loop":
                    cli.app.loop.is_running = lambda: False
                self.sender.side_effect = lambda request, **kw: escalate_result(request)
                with patch.dict(sys.modules, cli.modules), patch(
                        "asyncio.get_running_loop", side_effect=None if variant == "ui_thread"
                        else RuntimeError("no loop"), return_value=cli.app.loop):
                    self.assert_block(self.call())
                self.assertEqual([], cli.calls)

    def test_acquired_cli_callback_all_results_block_and_preserve_full_message(self):
        for choice in ("once", "deny", "timeout", "cancelled", "session", "always", None, True, {}):
            with self.subTest(choice=choice):
                cli = classic_cli_fixture()
                cli.choice = choice
                results = []

                def sender(request, **kwargs):
                    result = escalate_result(request)
                    results.append(copy.deepcopy(result))
                    return result

                self.sender.side_effect = sender
                inputs = fixture()
                before = copy.deepcopy(inputs)
                with patch.dict(sys.modules, cli.modules), \
                        patch("builtins.input", side_effect=AssertionError("stdin forbidden")):
                    self.assert_block(adapter._on_allow_pre_tool_call(port=12345, **inputs))
                cli.getter.assert_called_once_with()
                self.assertEqual(1, len(cli.calls))
                command, description, session, permanent = cli.calls[0]
                self.assertIs(session, False)
                self.assertIs(permanent, False)
                self.assertEqual(allow._INPUT_POC_NOTICE, command)
                self.assertIn("검증 통과 시", command)
                self.assertLessEqual(len(command), 70)  # no extra Host 'view' choice
                policy, target = displayed_approval(description)
                self.assertEqual(results[0]["message"], policy)
                self.assertEqual({"tool_name": "terminal", "arguments": inputs["args"]}, target)
                self.assertEqual(before, inputs)
                cli.gate.assert_not_called()
                cli.cache.assert_not_called()

    def test_acquired_cli_callback_errors_are_silent_and_block(self):
        for error in (RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT"),
                      SystemExit("SYNTHETIC_PRIVATE_PD_TEXT"), KeyboardInterrupt()):
            cli = classic_cli_fixture()
            cli.error = error
            self.sender.side_effect = lambda request, **kw: escalate_result(request)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, cli.modules), self.assertLogs(level="INFO") as logs, \
                    redirect_stdout(stdout), redirect_stderr(stderr):
                self.assert_block(self.call())
            self.assertEqual(1, len(cli.calls))
            self.assertEqual(1, len(logs.records))
            self.assertEqual("INFO", logs.records[0].levelname)
            self.assertNotIn("SYNTHETIC_PRIVATE_PD_TEXT", "\n".join(logs.output))
            self.assertNotIn("판단 요청", "\n".join(logs.output))
            self.assertEqual("", stdout.getvalue() + stderr.getvalue())

    def test_escalate_rechecks_every_id_before_synthetic_input(self):
        request = {"request_id": "request_fixture", "session_id": "session_fixture",
                   "call_id": "call_fixture"}
        for key in allow._IDS:
            for value in ("different", "", None, 1):
                with self.subTest(key=key, value=value):
                    result = escalate_result(request)
                    result["tool_call"][key] = value
                    callback = Mock()
                    self.assert_block(allow._terminal_escalate_poc(
                        result, tuple(request[key] for key in allow._IDS), input_callback=callback))
                    callback.assert_not_called()

    def test_escalate_rechecks_ids_captured_before_sender_mutates_request(self):
        def sender(request, **kwargs):
            request["call_id"] = "changed_fixture"
            return escalate_result(request)

        self.sender.side_effect = sender
        self.assert_block(self.call())

    def test_invalid_escalate_payload_never_calls_synthetic_input(self):
        request = {key: key + "_fixture" for key in allow._IDS}
        good = escalate_result(request)
        bad = []
        for field in ("decision_id", "evaluation_id", "message"):
            candidate = copy.deepcopy(good)
            del candidate[field]
            bad.append(candidate)
        for field in ("decision_id", "evaluation_id"):
            for value in (None, 1, "", " ", "\ud800"):
                bad.append({**good, field: value})
        for message in (None, [], {}, {"title": "", "risks": ["r"], "unchecked": []},
                        {"title": "t", "risks": [], "unchecked": []},
                        {"title": "t", "risks": "r", "unchecked": []},
                        {"title": "t", "risks": [""], "unchecked": []},
                        {"title": "t", "risks": [1], "unchecked": []},
                        {"title": "t", "risks": ["r"], "unchecked": None},
                        {"title": "t", "risks": ["r"], "unchecked": [], "extra": (1,)},
                        {"title": "t", "risks": ["r"], "unchecked": [], "extra": {1: "v"}},
                        {"title": "t", "risks": ["r"], "unchecked": [], "extra": float("nan")},
                        {"title": "t", "risks": ["r"], "unchecked": [], "\ud800": "v"}):
            bad.append({**good, "message": message})
        cyclic = copy.deepcopy(good)
        cyclic["message"]["extra"] = cyclic
        bad.extend((cyclic, {**good, "directive": "CONTINUE"},
                    {**good, "directive": "BLOCK"}, {**good, "decision": "ALLOW"},
                    {**good, "decision": "DENY"}, {**good, "transform": {}},
                    {**good, "tool_call": {**good["tool_call"], "extra": "x"}},
                    {**good, "message": {**good["message"], "extra": "x" * 17000}}))
        for index, candidate in enumerate(bad):
            with self.subTest(index=index):
                callback = Mock()
                self.assert_block(allow._terminal_escalate_poc(
                    candidate, tuple(request[key] for key in allow._IDS), input_callback=callback))
                callback.assert_not_called()

    def test_synthetic_once_deny_timeout_cancelled_and_unknown_all_block(self):
        request = {key: key + "_fixture" for key in allow._IDS}
        for choice in ("once", "deny", "timeout", "cancelled", "session", "always", None, True, {}):
            with self.subTest(choice=choice):
                callback = Mock(return_value=choice)
                result = allow._terminal_escalate_poc(
                    escalate_result(request), tuple(request[key] for key in allow._IDS),
                    input_callback=callback)
                self.assert_block(result)
                command, description = callback.call_args.args
                callback.assert_called_once_with(command, description,
                                                 allow_session=False, allow_permanent=False,
                                                 require_complete_display=True,
                                                 approval_title="CONTRULER 실행 승인 요청")
                self.assertEqual(allow._INPUT_POC_NOTICE, command)
                policy, target = displayed_approval(description)
                self.assertEqual(escalate_result(request)["message"], policy)
                self.assertEqual({"tool_name": "terminal", "arguments": None}, target)
                self.assertIn("검증 통과 시", command)
                for identifier in request.values():
                    self.assertNotIn(identifier, command)
                    self.assertNotIn(identifier, description)
                self.assertNotIn("pwd", command)

    def test_synthetic_input_preserves_message_extras_and_original_objects(self):
        request = {key: key + "_fixture" for key in allow._IDS}
        result = escalate_result(request)
        result["message"]["title"] = " \t"
        before = copy.deepcopy((request, result))
        callback = Mock(return_value="once")
        with patch("builtins.input", side_effect=AssertionError("stdin forbidden")):
            self.assertEqual(allow._BLOCK_MESSAGE, allow._terminal_escalate_poc(
                result, tuple(request[key] for key in allow._IDS), input_callback=callback)["message"])
        displayed, target = displayed_approval(callback.call_args.args[1])
        self.assertEqual({"tool_name": "terminal", "arguments": None}, target)
        self.assertEqual(before[1]["message"], displayed)
        self.assertEqual(["risk", "risk", "  "], displayed["risks"])
        self.assertEqual(before, (request, result))

    def test_synthetic_callback_exceptions_are_silent_and_always_block(self):
        request = {key: key + "_fixture" for key in allow._IDS}
        result = escalate_result(request)
        result["message"]["title"] = "SYNTHETIC_PRIVATE_PD_TEXT"
        for error in (RuntimeError("SYNTHETIC_PRIVATE_PD_TEXT"),
                      SystemExit("SYNTHETIC_PRIVATE_PD_TEXT"), KeyboardInterrupt()):
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(error=type(error).__name__), self.assertNoLogs(), \
                    redirect_stdout(stdout), redirect_stderr(stderr):
                block = allow._terminal_escalate_poc(
                    result, tuple(request[key] for key in allow._IDS),
                    input_callback=Mock(side_effect=error))
            self.assert_block(block)
            self.assertNotIn("SYNTHETIC_PRIVATE_PD_TEXT", str(block))
            self.assertEqual("", stdout.getvalue() + stderr.getvalue())

    def test_allow_deny_and_transport_errors_do_not_enter_escalate_poc(self):
        with patch.object(allow, "_terminal_escalate_poc") as poc, \
                patch.object(allow, "_current_classic_cli_callback") as acquire:
            self.assertIsNone(self.call())
            self.sender.side_effect = lambda request, **kw: {
                **normal_result(request), "decision": "DENY", "directive": "BLOCK"}
            self.assert_block(self.call())
            self.sender.side_effect = transport.PolicyResponseError("response_timeout")
            self.assert_block(self.call())
        poc.assert_not_called()
        acquire.assert_not_called()
        self.wait_factory.assert_not_called()

    def test_previous_allow_cannot_authorize_following_escalate(self):
        self.assertIsNone(self.call(tool_call_id="first_call"))
        self.sender.side_effect = lambda request, **kw: escalate_result(request)
        self.assert_block(self.call(tool_call_id="second_call"))
        first, second = [item.args[0] for item in self.sender.call_args_list]
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(("first_call", "second_call"), (first["call_id"], second["call_id"]))


class MCPTransformHookTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("process forbidden")))
        self.inputs = {**fixture(), "tool_name": "mcp__fixture_server__read_tool",
                       "args": {"message_ids": ["synthetic-a", "synthetic-b"], "nested": [True, 1]}}
        self.observation = allow.MCPIdentityObservation(
            True, "synthetic", self.inputs["tool_name"], "fixture-server", "read-tool", "scope")
        self.lookup = self.enterContext(patch.object(
            allow, "observe_registered_mcp_identity", return_value=self.observation))
        self.sender = self.enterContext(patch.object(
            allow, "send_policy_request", side_effect=lambda request, **kw: transform_result(request)))
        self.poc = self.enterContext(patch.object(allow, "_terminal_escalate_poc"))
        self.acquire = self.enterContext(patch.object(allow, "_current_classic_cli_callback"))
        resume = importlib.import_module("ctrlai_adapter.terminal_resume").TerminalResume
        self.prepare = self.enterContext(patch.object(resume, "prepare"))
        self.approve = self.enterContext(patch.object(resume, "approve"))
        settings = {"ctrlai_execution_mode": "policy", "ctrlai_guard_port": 12345}
        ctx = SimpleNamespace(get_config=settings.get, register_hook=Mock(), on_unload=Mock())
        adapter.register(ctx)
        self.router = dict(call.args for call in ctx.register_hook.call_args_list)["pre_tool_call"]

    def tearDown(self):
        self.poc.assert_not_called()
        self.acquire.assert_not_called()
        self.prepare.assert_not_called()
        self.approve.assert_not_called()

    def invoke(self, **overrides):
        return self.router(**{**self.inputs, **overrides})

    def assert_block(self, result):
        self.assertEqual({"action": "block", "message": allow._BLOCK_MESSAGE}, result)

    def test_native_transform_policy_route_preserves_instruction_arguments_and_mapping(self):
        before = copy.deepcopy(self.inputs)
        for parsed in (False, True):
            for instruction in (" \nReduce message_ids and send again. 😀\t ", " \t\n"):
                responses = []

                def sender(request, **kw):
                    result = transform_result(request)
                    result["transform"]["instruction"] = instruction
                    responses.append((result, copy.deepcopy(result)))
                    if parsed:
                        return transport._parse_policy_response(
                            json.dumps(result, ensure_ascii=False).encode("utf-8"),
                            expected_ids=tuple(request[key] for key in allow._IDS))
                    return result

                self.sender.reset_mock()
                self.sender.side_effect = sender
                with self.subTest(parsed=parsed, instruction=repr(instruction)):
                    self.assertEqual({"action": "block", "message": instruction}, self.invoke())
                    self.assertEqual(before, self.inputs)
                    self.assertEqual(responses[0][1], responses[0][0])
                    request = self.sender.call_args.args[0]
                    self.sender.assert_called_once_with(request, host="127.0.0.1", port=12345)
                    self.assertEqual(before["args"], request["arguments"])
                    self.assertEqual({"origin": "mcp", "tool_name": "read-tool",
                                      "mcp_server_id": "fixture-server"}, request["tool"])
                    self.assertEqual(before["tool_call_id"], request["call_id"])
                    self.assertEqual(before["session_id"], request["session_id"])

    def test_native_transform_each_call_id_mismatch_and_missing_id_block(self):
        for field in allow._IDS:
            for missing in (False, True):
                def sender(request, **kw):
                    result = transform_result(request)
                    if missing:
                        del result["tool_call"][field]
                    else:
                        result["tool_call"][field] = "other"
                    return result

                self.sender.reset_mock()
                self.sender.side_effect = sender
                with self.subTest(field=field, missing=missing):
                    self.assert_block(self.invoke())
                    self.sender.assert_called_once()

    def test_native_transform_invalid_substituted_response_blocks_without_retry(self):
        changes = [lambda result: result.update(directive="CONTINUE"),
                   lambda result: result.update(directive="REQUEST_USER_DECISION"),
                   lambda result: result.update(message=None),
                   lambda result: result.pop("transform")]
        for field in ("decision_id", "evaluation_id"):
            changes.append(lambda result, field=field: result.pop(field))
            for value in (None, True, "", " \t", "\ud800"):
                changes.append(lambda result, field=field, value=value: result.update({field: value}))
        for value in (None, {}, [], True):
            changes.append(lambda result, value=value: result.update(transform=value))
        for field, values in {
            "operation": ("LIMIT_REDUCE", None), "target": (True,),
            "max": (True, -1, 0.5, float("inf")), "current": (False, -1),
            "instruction": (None, "", True, "\ud800"),
            "extra": (("tuple",), {1: "nonstring key"}, {"nested": ["\ud800"]}),
        }.items():
            for value in values:
                changes.append(lambda result, field=field, value=value: result["transform"].update({field: value}))
        for index, change in enumerate(changes):
            def sender(request, **kw):
                result = transform_result(request)
                change(result)
                return result

            self.sender.reset_mock()
            self.sender.side_effect = sender
            with self.subTest(case=index):
                self.assert_block(self.invoke())
                self.sender.assert_called_once()

    def test_native_transform_identity_rejection_precedes_policy_send(self):
        name = self.inputs["tool_name"]
        invalid = [allow.MCPIdentityObservation(False, "unverified"),
                   allow.MCPIdentityObservation(True, "synthetic", "wrong", "fixture-server", "read-tool", "scope"),
                   allow.MCPIdentityObservation(True, "synthetic", name, "", "read-tool", "scope"),
                   allow.MCPIdentityObservation(True, "synthetic", name, "fixture-server", None, "scope"),
                   allow.MCPIdentityObservation(True, "synthetic", name, "fixture-server", "read-tool", "")]
        for observation in invalid:
            self.lookup.return_value = observation
            self.assert_block(self.invoke())
        self.sender.assert_not_called()

    def test_native_transform_ids_are_captured_before_sender_mutation(self):
        def sender(request, **kw):
            for field in allow._IDS:
                request[field] = "changed"
            return transform_result(request)

        self.sender.side_effect = sender
        self.assert_block(self.invoke())
        self.sender.assert_called_once()

    def test_native_transform_does_not_reuse_another_calls_result(self):
        replies = []

        def sender(request, **kw):
            result = transform_result(request)
            result["transform"]["instruction"] = "Revise " + request["call_id"]
            replies.append(copy.deepcopy(result))
            return result

        self.sender.side_effect = sender
        self.assertEqual({"action": "block", "message": "Revise first"}, self.invoke(tool_call_id="first"))
        self.sender.side_effect = None
        self.sender.return_value = replies[0]
        self.assert_block(self.invoke(tool_call_id="second"))
        self.sender.side_effect = sender
        self.assertEqual({"action": "block", "message": "Revise third"}, self.invoke(tool_call_id="third"))
        self.assertEqual(3, len({call.args[0]["request_id"] for call in self.sender.call_args_list}))


if __name__ == "__main__":
    unittest.main()
