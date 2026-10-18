"""Local synthetic EN -> HTTP -> Adapter tests; no PD/OPA/EV or Hermes execution."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import copy
from http.client import HTTPConnection, RemoteDisconnected
import importlib
import importlib.util
import io
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import traceback
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapter/hermes_plugin"))
transport = importlib.import_module("ctrlai_adapter.policy_transport")
requests = importlib.import_module("ctrlai_adapter.request")


def load_source(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


receiver = load_source("policy_test_guard_receiver", ROOT / "guard_api/receiver.py")
enforcement = load_source("policy_test_enforcement", ROOT / "enforcement/ctrlai_enforcement.py")
IDS = ("request_id", "session_id", "call_id")
REPLY = receiver._Handler._reply


def make_request(*, call=" call_fixture ", session=" session_fixture "):
    return requests.build_request(session_id=session, call_id=call,
                                  tool={"origin": "built_in", "tool_name": "fixture_tool"},
                                  arguments={}, data_source="SYNTHETIC")


def encode(body):
    return json.dumps(body).encode("utf-8")


def normal_result(request, decision="ALLOW"):
    # Parser fixtures only. HTTP success tests use the real EN implementation.
    return {"tool_call": {name: request[name] for name in IDS}, "decision": decision,
            "directive": "CONTINUE" if decision == "ALLOW" else "BLOCK"}


def en_processor(original):
    return enforcement.build_allow_deny_result(
        original_call=original,
        pd_response={"request_id": original["request_id"], "decision": "ALLOW"})


def wire_reply(handler, raw, *, status=200, length="auto", content_type="application/json",
               extra_headers=()):
    handler.close_connection = True
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        if length is not None:
            handler.send_header("Content-Length", str(len(raw) if length == "auto" else length))
        handler.send_header("Connection", "close")
        for name, value in extra_headers:
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(raw)
        handler.wfile.flush()
    except OSError:
        pass


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.request = make_request()
        self.ids = tuple(self.request[name] for name in IDS)

    def parse(self, result):
        return transport._parse_policy_response(encode(result), expected_ids=self.ids)

    def test_both_normal_pairs_preserve_ids_verbatim(self):
        for decision in ("ALLOW", "DENY"):
            result = normal_result(self.request, decision)
            self.assertEqual(result, self.parse(result))

    def test_each_id_mismatch_is_rejected(self):
        for name in IDS:
            result = normal_result(self.request)
            result["tool_call"][name] += "different"
            with self.subTest(field=name), self.assertRaises(transport.PolicyResponseError) as caught:
                self.parse(result)
            self.assertEqual("id_mismatch", caught.exception.stage)
            self.assertEqual(name, caught.exception.field)

    def test_missing_extra_fields_and_nonobjects_are_rejected(self):
        cases = [None, [], True, "ALLOW"]
        for field in ("tool_call", "decision", "directive"):
            result = normal_result(self.request)
            del result[field]
            cases.append(result)
        for field in IDS:
            result = normal_result(self.request)
            del result["tool_call"][field]
            cases.append(result)
        result = normal_result(self.request)
        result["tool_call"]["extra"] = "fixture"
        cases.extend((result, {**normal_result(self.request), "extra": None},
                      {**normal_result(self.request), "tool_call": []}))
        for index, result in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_invalid_id_types_blanks_and_surrogates_are_rejected(self):
        for name in IDS:
            for value in (None, True, 1, [], {}, "", " \t", "\ud800"):
                result = normal_result(self.request)
                result["tool_call"][name] = value
                with self.subTest(field=name), self.assertRaises(transport.PolicyResponseError):
                    self.parse(result)

    def test_invalid_decisions_types_and_contradictory_pairs_are_rejected(self):
        for decision, directive in (("ALLOW", "BLOCK"), ("DENY", "CONTINUE"),
                                    ("allow", "CONTINUE"), ("ESCALATE", "BLOCK"),
                                    ("TRANSFORM", "CONTINUE"), (None, "CONTINUE"),
                                    ([], "CONTINUE"), ("ALLOW", True)):
            result = {**normal_result(self.request), "decision": decision, "directive": directive}
            with self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_ack_accepted_and_failure_are_not_normal_results(self):
        ids = normal_result(self.request)["tool_call"]
        cases = ({"mock_received": True, **ids}, {"status": "ACCEPTED", **ids},
                 {"tool_call": ids, "failure": {"decision": "ALLOW"}},
                 {**normal_result(self.request), "failure": None})
        for result in cases:
            with self.assertRaises(transport.PolicyResponseError):
                self.parse(result)

    def test_invalid_json_utf8_duplicate_keys_and_nonfinite_numbers(self):
        valid = encode(normal_result(self.request))
        cases = [b"", b"{", b"null", b"[]", b"\xff", valid + b" trailing",
                 valid.replace(b'"decision": "ALLOW"', b'"decision":"ALLOW","decision":"DENY"'),
                 valid.replace(b'"tool_call": {', b'"tool_call": {"call_id":"duplicate",')]
        cases.extend(valid.replace(b'"decision": "ALLOW"', b'"decision":' + number)
                     for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"))
        for index, raw in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(transport.PolicyResponseError):
                transport._parse_policy_response(raw, expected_ids=self.ids)

    def test_oversized_parser_input_is_rejected(self):
        with self.assertRaises(transport.PolicyResponseError):
            transport._parse_policy_response(b" " * (transport._MAX_RESPONSE_BYTES + 1),
                                             expected_ids=self.ids)

    def test_response_values_do_not_appear_in_error_or_formatted_exception(self):
        secret = "SYNTHETIC_RESPONSE_VALUE_MUST_NOT_ESCAPE"
        for result in ({**normal_result(self.request), "decision": secret},
                       {"failure": {"message": secret}}):
            try:
                self.parse(result)
            except transport.PolicyResponseError as error:
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            else:
                self.fail("invalid response accepted")


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.connections = []
        owner = self

        class TrackedConnection(HTTPConnection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.responses = []
                owner.connections.append(self)

            def getresponse(self):
                response = super().getresponse()
                self.responses.append(response)
                return response

        connection_patch = patch.object(transport, "HTTPConnection", TrackedConnection)
        connection_patch.start()
        self.addCleanup(connection_patch.stop)
        self.addCleanup(self.check_closed)

    def check_closed(self):
        for connection in self.connections:
            self.assertIsNone(connection.sock)
            for response in connection.responses:
                self.assertTrue(response.isclosed())

    @contextmanager
    def server(self, reply=None, *, processor=en_processor):
        with patch.object(receiver._Handler, "_reply", reply or REPLY):
            with receiver.running_receiver(processor=processor) as server:
                yield server
            self.assertEqual(0, server.error_count)
            self.assertFalse(server.serving_thread.is_alive())
            self.assertEqual(-1, server.fileno())

    def failure(self, stage, request, server, **kwargs):
        with self.assertRaises(transport.PolicyResponseError) as caught:
            transport.send_policy_request(request, port=server.server_port, **kwargs)
        self.assertEqual(stage, caught.exception.stage)
        self.assertTrue(caught.exception.processing_unknown)
        return caught.exception

    def test_real_en_allow_and_deny_round_trip(self):
        for decision in ("ALLOW", "DENY"):
            with self.subTest(decision=decision):
                request = make_request()
                request["request_id"] = " request_" + decision + " "
                before = copy.deepcopy(request)
                pd_response = {"request_id": request["request_id"], "decision": decision}
                produced = []

                def processor(original):
                    result = enforcement.build_allow_deny_result(
                        original_call=original, pd_response=pd_response)
                    produced.append(copy.deepcopy(result))
                    return result

                with patch.object(enforcement, "build_allow_deny_result",
                                  wraps=enforcement.build_allow_deny_result) as actual_en:
                    with self.server(processor=processor) as server:
                        result = transport.send_policy_request(request, port=server.server_port)
                        self.assertEqual((1, tuple(request[name] for name in IDS)), server.receipt_snapshot())
                    actual_en.assert_called_once_with(original_call=before, pd_response=pd_response)
                self.assertEqual(produced[0], result)
                self.assertEqual(normal_result(request, decision), result)
                self.assertEqual(before, request)

    def test_other_call_result_is_not_reused(self):
        with self.server() as server:
            first = transport.send_policy_request(make_request(call="call_a"), port=server.server_port)

            def stale(handler, status, body):
                REPLY(handler, status, first)

            with patch.object(receiver._Handler, "_reply", stale):
                self.failure("id_mismatch", make_request(call="call_b"), server)
                self.failure("id_mismatch", make_request(call="call_a", session="other_session"), server)

    def test_each_wire_id_mismatch_is_rejected_after_real_en_validation(self):
        for name in IDS:
            def changed(handler, status, body):
                result = {**body, "tool_call": {**body["tool_call"], name: "other_fixture"}}
                REPLY(handler, status, result)

            with self.subTest(field=name), self.server(changed) as server:
                error = self.failure("id_mismatch", make_request(), server)
                self.assertEqual(name, error.field)

    def test_mutation_after_serialization_keeps_sent_snapshot(self):
        request = make_request()
        before = copy.deepcopy(request)

        def mutate(handler, status, body):
            for name in IDS:
                request[name] = "changed_after_send"
            REPLY(handler, status, body)

        with self.server(mutate) as server:
            result = transport.send_policy_request(request, port=server.server_port)
        self.assertEqual(normal_result(before), result)
        self.assertNotEqual(before, request)

    def test_default_mock_ack_is_rejected(self):
        with self.server(processor=None) as server:
            self.failure("response_structure", make_request(), server)

    def test_202_and_other_statuses_are_rejected_without_redirect_or_retry(self):
        for code in (202, 201, 204, 307, 400, 503):
            def changed(handler, status, body):
                wire_reply(handler, encode(body), status=code,
                           extra_headers=(("Location", "http://192.0.2.1/never-follow"),))

            before = len(self.connections)
            with self.subTest(status=code), self.server(changed) as server:
                error = self.failure("http_rejected", make_request(), server)
                self.assertEqual(code, error.http_status)
            self.assertEqual(before + 1, len(self.connections))

    def test_failure_and_mixed_results_over_200_are_rejected(self):
        for mixed in (False, True):
            def changed(handler, status, body):
                failure = {"failure": {"decision": "ALLOW", "unconfirmed_stage": "fixture"}}
                REPLY(handler, status, {**body, **failure} if mixed else failure)

            with self.server(changed) as server:
                self.failure("response_structure", make_request(), server)

    def test_invalid_json_over_http_is_rejected(self):
        for raw in (b"{", b"\xff", b'{"decision":"ALLOW","decision":"ALLOW"}'):
            def changed(handler, status, body):
                wire_reply(handler, raw)

            with self.server(changed) as server:
                self.failure("response_structure", make_request(), server)

    def test_pd_error_and_id_link_error_close_without_normal_result(self):
        for bad_id in (False, True):
            def processor(original):
                pd = ({"request_id": "different_fixture", "decision": "ALLOW"} if bad_id else
                      {"request_id": original["request_id"], "decision": None,
                       "error": {"code": "SYNTHETIC_PD_FAILURE"}})
                return enforcement.build_allow_deny_result(original_call=original, pd_response=pd)

            with self.server(processor=processor) as server:
                self.failure("response_lost", make_request(), server)

    def test_header_and_body_timeouts_are_not_retried(self):
        for send_headers in (False, True):
            release = threading.Event()

            def delayed(handler, status, body):
                if send_headers:
                    raw = encode(body)
                    wire_reply(handler, raw[:1], length=len(raw))
                release.wait(1.0)
                handler.close_connection = True

            before = len(self.connections)
            with self.server(delayed) as server:
                try:
                    self.failure("response_timeout", make_request(), server, timeout=0.02)
                finally:
                    release.set()
            self.assertEqual(before + 1, len(self.connections))

    def test_truncated_oversized_and_bad_framing_responses_are_rejected(self):
        cases = (
            ("response_lost", lambda h, b: wire_reply(h, encode(b)[:-1], length=len(encode(b)))),
            ("response_structure", lambda h, b: wire_reply(h, b" " * (transport._MAX_RESPONSE_BYTES + 1))),
            ("response_structure", lambda h, b: wire_reply(h, b" " * (transport._MAX_RESPONSE_BYTES + 1), length=None)),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), length=-1)),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), extra_headers=(("Content-Length", "1"),))),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), extra_headers=(("Transfer-Encoding", "chunked"),))),
            ("response_structure", lambda h, b: wire_reply(h, encode(b), content_type="text/plain")),
        )
        for stage, writer in cases:
            def changed(handler, status, body):
                writer(handler, body)

            with self.server(changed) as server:
                self.failure(stage, make_request(), server)

    def test_chunked_and_close_delimited_valid_results(self):
        for chunked in (False, True):
            def changed(handler, status, body):
                raw = encode(body)
                if chunked:
                    raw = f"{len(raw):x}\r\n".encode() + raw + b"\r\n0\r\n\r\n"
                wire_reply(handler, raw, length=None,
                           extra_headers=(("Transfer-Encoding", "chunked"),) if chunked else ())

            request = make_request()
            with self.server(changed) as server:
                self.assertEqual(normal_result(request),
                                 transport.send_policy_request(request, port=server.server_port))

    def test_connect_and_send_failures_are_safe_and_not_retried(self):
        for method, stage, unknown in (("connect", "connect_failed", False),
                                       ("request", "send_failed", True)):
            with patch.object(transport.HTTPConnection, method,
                              side_effect=OSError("SYNTHETIC_NETWORK_DETAIL")) as operation:
                with self.server() as server:
                    with self.assertRaises(transport.PolicyResponseError) as caught:
                        transport.send_policy_request(make_request(), port=server.server_port)
                operation.assert_called_once()
            self.assertEqual(stage, caught.exception.stage)
            self.assertIs(unknown, caught.exception.processing_unknown)
            self.assertNotIn("SYNTHETIC_NETWORK_DETAIL", str(caught.exception))

    def test_configuration_and_invalid_request_fail_before_connection(self):
        cases = ({"host": "localhost"}, {"host": "0.0.0.0"}, {"port": True}, {"port": 0},
                 {"port": 65536}, {"timeout": 0}, {"timeout": None},
                 {"timeout": float("nan")}, {"timeout": float("inf")}, {"timeout": 10 ** 999})
        with patch.object(transport, "HTTPConnection", side_effect=AssertionError("no connection")):
            for options in cases:
                with self.assertRaises(transport.PolicyResponseError):
                    transport.send_policy_request(make_request(), **{"port": 1, **options})
            request = make_request()
            del request["call_id"]
            with self.assertRaises(transport.PolicyResponseError) as caught:
                transport.send_policy_request(request, port=1)
            self.assertEqual("request", caught.exception.stage)
            self.assertFalse(caught.exception.processing_unknown)

    def test_proxy_environment_cannot_redirect_destination(self):
        request = make_request()
        with patch.dict(os.environ, {"HTTP_PROXY": "http://192.0.2.1:1", "http_proxy": "http://192.0.2.1:1"}):
            with self.server() as server:
                self.assertEqual(normal_result(request),
                                 transport.send_policy_request(request, port=server.server_port))
        self.assertEqual("127.0.0.1", self.connections[0].host)

    def test_error_body_and_network_exception_are_not_logged_or_exposed(self):
        secret = "SYNTHETIC_SERVER_DETAIL_MUST_NOT_ESCAPE"
        output, logs = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(logs)
        logging.getLogger().addHandler(handler)
        try:
            def changed(h, status, body):
                wire_reply(h, encode({"failure": {"message": secret}}), status=503)

            with redirect_stdout(output), redirect_stderr(output):
                with self.server(changed) as server:
                    error = self.failure("http_rejected", make_request(), server)
                with patch.object(transport.HTTPConnection, "getresponse",
                                  side_effect=RemoteDisconnected(secret)):
                    with self.server() as server:
                        lost = self.failure("response_lost", make_request(), server)
            for error in (error, lost):
                self.assertNotIn(secret, str(error))
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            self.assertEqual("", output.getvalue())
            self.assertEqual("", logs.getvalue())
        finally:
            logging.getLogger().removeHandler(handler)


class ImportTests(unittest.TestCase):
    def test_import_has_no_socket_or_process_side_effect(self):
        with patch.object(socket, "socket", side_effect=AssertionError("socket forbidden")), \
             patch.object(subprocess, "Popen", side_effect=AssertionError("process forbidden")):
            importlib.reload(transport)


if __name__ == "__main__":
    unittest.main()
