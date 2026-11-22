"""guard_control mode at the REAL Hermes dispatch boundary (Hermes source modules compiled
unchanged, real Adapter router, real loopback HTTP), with a synthetic memory-only MCP Handler
that counts its calls.

Run in a fresh isolated process, like test_allow_hermes_dispatch.py:

    CTRLAI_HERMES_SOURCE_ROOT=/abs/hermes-agent python3 -I -S -B adapter/tests/test_guard_control_hermes_dispatch.py -v

Two servers can sit behind the Adapter:

  * ScriptedArsf (default): a stdlib fake started BEFORE the Hermes guards. It answers
    the PRE with a 202 receipt and the control read with a SCRIPTED body per test
    (ALLOW, DENY, ESCALATE, FAILED, PENDING, tampered ids). It decides nothing.
  * The REAL ARSF Runtime API when CTRLAI_GUARD_CONTROL_URL (http://127.0.0.1:<port>) and
    CTRLAI_GUARD_CONTROL_TOKEN_FILE are set at process start (RealArsfGuardControlDispatchTests):
    real EV + real Static Profile Server code (the launcher decides which) + the REAL
    Enforcement module + a TEST-ONLY synthetic Decision source chosen by the launcher from an
    argument marker. It is skipped otherwise.

What is pinned in both: ALLOW/CONTINUE -> the Handler runs exactly once through Hermes'
own registry.dispatch; DENY, ESCALATE/TRANSFORM, FAILED, PENDING-at-deadline, bad ids ->
the Handler runs zero times and Hermes reports the Adapter's block message; the Adapter
never calls the Handler itself; one call's control result cannot be applied to another.
"""

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib
import json
import os
from pathlib import Path
import sys
import threading
from types import FunctionType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_allow_hermes_dispatch as base  # noqa: E402  (captures CTRLAI_HERMES_SOURCE_ROOT; no Hermes import yet)

STANDALONE = __name__ == '__main__'
# Captured before prepare_sources() clears the process environment.
REAL_URL = os.environ.get('CTRLAI_GUARD_CONTROL_URL')
REAL_TOKEN_FILE = os.environ.get('CTRLAI_GUARD_CONTROL_TOKEN_FILE')
REAL_TOKEN = Path(REAL_TOKEN_FILE).read_text().strip() if REAL_TOKEN_FILE else None
SERVER_NAME = 'google_workspace'
TOOL = f'mcp__{SERVER_NAME}__list_gmail_labels'
SCRIPTED_TOKEN = 'ctl-dispatch-fixture-token'
ADAPTER_MODULES = base.ADAPTER_MODULES + ('pre_intake', 'guard_control')


DIRECTIVES = {'ALLOW': 'CONTINUE', 'DENY': 'BLOCK', 'ESCALATE': 'REQUEST_USER_DECISION',
              'TRANSFORM': 'REQUEST_REVISION'}
MESSAGE = {'title': 'Confirmation needed', 'risks': ['Data could leave the workspace.'], 'unchecked': []}
TRANSFORM = {'operation': 'TARGETS_REDUCE', 'target': 'message_ids', 'max': 50, 'current': 150,
             'instruction': 'Reduce message_ids to 50 or fewer and send the request again.'}


def control_body(request, evaluation_id, status='READY', decision='ALLOW', directive=None,
                 failure=None, version='1.0'):
    """ARSF control body, schema 1.0 (2026-11-02): EN's normal result in `result`."""
    result = None
    if status == 'READY':
        result = {'tool_call': {'request_id': request['request_id'], 'session_id': request['session_id'],
                                'call_id': request['call_id']},
                  'decision_id': 'dec-dispatch-1', 'evaluation_id': evaluation_id,
                  'decision': decision, 'directive': DIRECTIVES.get(decision) if directive is None else directive}
        if decision == 'ESCALATE':
            result['message'] = dict(MESSAGE)
        if decision == 'TRANSFORM':
            result['transform'] = dict(TRANSFORM)
    return {'control_schema_version': version, 'evaluation_id': evaluation_id,
            'control_status': status, 'result': result, 'failure': failure}


class ScriptedArsf(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body):
        payload = json.dumps(body).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        state = self.server.state
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        state['posts'].append(raw)
        request = json.loads(raw)
        key = (request['session_id'], request['call_id'])
        if key in state['calls'] and state['calls'][key][0] != raw:
            return self._send(409, {'request_id': request['request_id'], 'status': 'FAILED',
                                    'error': {'code': 'IDEMPOTENCY_CONFLICT', 'retryable': False}})
        new = key not in state['calls']
        _, evaluation_id = state['calls'].setdefault(key, (raw, f"eval-{len(state['calls']) + 1}"))
        receipt = {'request_id': request['request_id'], 'evaluation_id': evaluation_id,
                   'session_id': request['session_id'], 'call_id': request['call_id'],
                   'status': 'RESOLVING_PROFILE', 'status_url': f'/v1/runtime/evaluations/{evaluation_id}',
                   'state_epoch': state.setdefault('epoch', 'd' * 32)}
        # Session continuity (2026-11-05): a start for a held session / a wrong epoch is FAILED.
        continuity = request['context'].get('continuity') or {}
        started = state.setdefault('started', {})   # key -> id(raw); follows `calls` (clearing = fresh server)
        sessions = {k[0] for k, (r, _) in state['calls'].items() if started.get(k) == id(r)}
        failure = None
        if new:
            if continuity.get('session_start') is True:
                failure = {'code': 'SESSION_CONTINUITY_REQUIRED', 'retryable': False} \
                    if request['session_id'] in sessions else None
            elif request['session_id'] not in sessions or continuity.get('state_epoch') != state['epoch']:
                failure = {'code': 'SESSION_CONTINUITY_LOST', 'retryable': False}
            state.setdefault('receipts', {})[key] = failure
            if failure is None:
                started[key] = id(raw)
        else:
            failure = state.setdefault('receipts', {}).get(key)
        if failure is not None:
            receipt['status'], receipt['failure'] = 'FAILED', failure
        self._send(202, receipt)

    def do_GET(self):
        state = self.server.state
        state['gets'].append(self.path)
        evaluation_id = self.path.rsplit('/', 2)[-2]
        if self.headers.get('Authorization') != f'Bearer {SCRIPTED_TOKEN}':
            return self._send(401, {'status': 'FAILED', 'error': {'code': 'UNAUTHORIZED', 'retryable': False}})
        match = [(key, value) for key, value in state['calls'].items() if value[1] == evaluation_id]
        if not match:
            return self._send(404, {'status': 'FAILED', 'error': {'code': 'EVALUATION_NOT_FOUND', 'retryable': False}})
        (_, _), (raw, _) = match[0]
        request = json.loads(raw)
        script = state['script']
        index = min(state['reads'], len(script) - 1)
        state['reads'] += 1
        status, body = script[index](request, evaluation_id)
        self._send(status, body)


def ready(decision='ALLOW', directive=None, **kw):
    return lambda request, eid: (200, control_body(request, eid, 'READY', decision, directive, **kw))


def pending():
    return lambda request, eid: (200, control_body(request, eid, 'PENDING'))


def failed(code='DECISION_SOURCE_UNCONFIGURED', stage='decision'):
    return lambda request, eid: (200, control_body(request, eid, 'FAILED',
                                                   failure={'code': code, 'retryable': False, 'stage': stage}))


def synthetic_mcp_factory(server_name, tool_name, tool_timeout, *, native_images=False):
    """Compiled into the stubbed tools.mcp_tool_handlers namespace (as the base harness does)."""
    def _handler(args, **kwargs):
        handler_calls.append((server_name, tool_name, native_images))
        return record_handler(args, **kwargs)
    return _handler


@unittest.skipUnless(STANDALONE, 'Explicit isolated execution required: python3 -I -S -B <file> -v')
class ScriptedArsfGuardControlDispatchTests(unittest.TestCase):
    """Scripted control bodies; proves the Hermes dispatch boundary and the Adapter router."""

    url = None
    token = SCRIPTED_TOKEN
    scripted = True

    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        if cls.scripted:
            # single-threaded on purpose: after prepare_sources() no thread may start
            cls.server = HTTPServer(('127.0.0.1', 0), ScriptedArsf)
            cls.server.state = {'posts': [], 'gets': [], 'calls': {}, 'reads': 0, 'script': [ready()]}
            threading.Thread(target=cls.server.serve_forever, daemon=True).start()
            cls.addClassCleanup(cls.server.server_close)
            cls.addClassCleanup(cls.server.shutdown)
            cls.port = cls.server.server_address[1]
            cls.url = f'http://127.0.0.1:{cls.port}'
        else:
            cls.port = int(cls.url.rsplit(':', 1)[1])
        cls.stack.enter_context(patch.object(base, 'ADAPTER_MODULES', ADAPTER_MODULES))
        # the harness permits dispatch of exactly {terminal, GMAIL_TOOL}: name OUR synthetic tool
        cls.stack.enter_context(patch.object(base, 'GMAIL_TOOL', TOOL))
        (cls.model_tools, cls.registry_module, cls.registry, cls.coercion, cls.plugins,
         cls.manager, cls.adapter, cls.allow, cls.identity,
         cls.builtin_discovery, cls.plugin_discovery) = base.prepare_sources(
            cls.stack, receiver_port=cls.port)
        cls.counter = 0

    def setUp(self):
        type(self).counter += 1
        self.session_id = f'dispatch-session-{self.counter}'
        self.call_id = f'dispatch-call-{self.counter}'
        self.events = []
        self.handler_calls = []
        self.manager._hooks.clear()
        while self.adapter.take_post_tool_observation() is not None:
            pass
        self.addCleanup(self.drain)
        self.enterContext(patch.object(
            self.model_tools, '_tool_result_observer_fields', return_value=('ok', None, None)))
        self.assertIs(self.model_tools.registry, self.registry)
        real_dispatch = self.registry.dispatch

        def traced_dispatch(*args, **kwargs):
            self.events.append('dispatch')
            return real_dispatch(*args, **kwargs)

        self.dispatch = self.enterContext(patch.object(self.registry, 'dispatch', side_effect=traced_dispatch))
        # the memory-only MCP handler, registered the way Hermes registers MCP tools
        mcp_handler_calls = []
        handlers = base.stub('tools.mcp_tool_handlers', handler_calls=mcp_handler_calls,
                             record_handler=self.fake_handler)
        factory = FunctionType(synthetic_mcp_factory.__code__, vars(handlers), '_make_tool_handler')
        factory.__kwdefaults__ = {'native_images': False}
        handlers._make_tool_handler = factory
        self.enterContext(patch.dict(sys.modules, {
            'tools.mcp_tool': base.stub('tools.mcp_tool', _lock=threading.RLock(),
                                        _mcp_tool_server_names={TOOL: SERVER_NAME}),
            'tools.mcp_tool_handlers': handlers,
            'tools.mcp_tool_registration': base.stub('tools.mcp_tool_registration', _handlers=handlers),
        }))
        self.registry.register(
            name=TOOL, toolset=f'mcp-{SERVER_NAME}',
            schema={'name': TOOL, 'parameters': {'type': 'object', 'properties': {}}},
            handler=factory(SERVER_NAME, 'list_gmail_labels', 2, native_images=True),
        )
        self.addCleanup(self.registry.deregister, TOOL)
        self.mcp_handler_calls = mcp_handler_calls
        # the Adapter, registered through its real register() with guard_control settings
        settings = {'ctrlai_execution_mode': 'guard_control', 'ctrlai_arsf_url': self.url,
                    'ctrlai_control_token': self.token, 'ctrlai_control_deadline_seconds': 6,
                    'ctrlai_control_poll_seconds': 0.05, 'ctrlai_arsf_timeout_seconds': 5}
        context = SimpleNamespace(get_config=settings.get, register_hook=Mock(), on_unload=Mock())
        self.adapter.register(context)
        hooks = dict(call.args for call in context.register_hook.call_args_list)
        self.router = hooks['pre_tool_call']
        self.assertIsNot(self.adapter._on_router_block, self.router)       # settings accepted
        self.post_hook = Mock(side_effect=hooks['post_tool_call'])
        self.manager._hooks['post_tool_call'] = [self.post_hook]

        def callback(**kwargs):
            self.events.append('callback_enter')
            result = self.router(**kwargs)
            self.assertEqual([], self.handler_calls)      # never during the Hook
            self.callback_result = result
            self.events.append('callback_exit')
            return result

        self.manager._hooks['pre_tool_call'] = [callback]
        if self.scripted:
            self.server.state['calls'].clear()
            self.server.state['reads'] = 0

    def tearDown(self):
        self.assertEqual([], base.VIOLATIONS)

    def drain(self):
        while self.adapter.take_post_tool_observation() is not None:
            pass

    def fake_handler(self, args, **kwargs):
        self.events.append('handler')
        self.handler_calls.append((dict(args), dict(kwargs)))
        return json.dumps({'synthetic_handler': True})

    def script(self, *steps):
        self.server.state['script'] = list(steps)
        self.server.state['reads'] = 0

    def invoke(self, args=None, *, call_id=None, session_id=None):
        args = {'user_google_email': 'agent@example.invalid'} if args is None else args
        result = self.model_tools.handle_function_call(
            TOOL, args, task_id='synthetic_task', session_id=session_id or self.session_id,
            tool_call_id=call_id or self.call_id, turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=False,
            skip_tool_request_middleware=True, skip_tool_execution_middleware=True,
        )
        return json.loads(result)

    def assert_handler_ran_once(self, result):
        self.assertEqual({'synthetic_handler': True}, result)
        self.assertIsNone(self.callback_result)
        self.assertEqual(['callback_enter', 'callback_exit', 'dispatch', 'handler'], self.events)
        self.assertEqual(1, len(self.handler_calls))
        self.assertEqual(1, len(self.mcp_handler_calls))
        self.dispatch.assert_called_once()

    def assert_handler_never_ran(self, result, outcome):
        self.assertEqual('block', self.callback_result['action'])
        if outcome == 'revision_requested':
            self.assertEqual(TRANSFORM['instruction'], self.callback_result['message'])
        else:
            self.assertTrue(self.callback_result['message'].endswith(f'control={outcome}'), self.callback_result)
        self.assertEqual({'error': self.callback_result['message']}, result)
        self.assertEqual(['callback_enter', 'callback_exit'], self.events)
        self.assertEqual([], self.handler_calls)
        self.assertEqual([], self.mcp_handler_calls)
        self.dispatch.assert_not_called()
        # Hermes still emits the POST observation for the blocked call (status blocked)
        self.post_hook.assert_called_once()
        self.assertEqual('blocked', self.post_hook.call_args.kwargs['status'])

    # ------------------------------------------------------------------ cases

    def test_allow_runs_the_synthetic_handler_exactly_once_through_hermes_dispatch(self):
        if self.scripted:
            self.script(pending(), ready('ALLOW', 'CONTINUE'))
        self.assert_handler_ran_once(self.invoke(self.marker('ALLOW')))
        self.post_hook.assert_called_once()
        self.assertEqual('ok', self.post_hook.call_args.kwargs['status'])
        record = self.router.store._records[(self.session_id, self.call_id)]
        self.assertEqual(('READY', 'ALLOW', 'CONTINUE', 'allow'),
                         (record.control_status, record.control_decision,
                          record.control_directive, record.control_outcome))

    def test_deny_never_reaches_the_handler(self):
        if self.scripted:
            self.script(ready('DENY', 'BLOCK'))
        self.assert_handler_never_ran(self.invoke(self.marker('DENY')), 'deny')

    def test_escalate_never_reaches_the_handler_and_keeps_the_original_decision(self):
        """Schema 1.0: a normal ESCALATE/REQUEST_USER_DECISION is accepted and kept with its
        message; no approval workflow exists, so the Handler never runs. (The real-server
        variant needs a launcher whose Decision source gives a PD-shaped message.)"""
        if self.scripted:
            self.script(ready('ESCALATE'))
        self.assert_handler_never_ran(self.invoke(self.marker('ESCALATE')), 'user_decision_unsupported')
        record = self.router.store._records[(self.session_id, self.call_id)]
        self.assertEqual(('ESCALATE', 'REQUEST_USER_DECISION'), (record.control_decision, record.control_directive))
        self.assertTrue(record.control_message['title'])
        if self.scripted:
            self.assertEqual(MESSAGE, record.control_message)

    def test_failed_control_never_reaches_the_handler(self):
        if self.scripted:
            self.script(failed('DECISION_SOURCE_UNCONFIGURED'))
        self.assert_handler_never_ran(self.invoke(self.marker('UNCONFIGURED')), 'failed')

    def test_a_previous_calls_control_result_is_not_applied_to_another_call(self):
        """Call A is allowed; call B (same session) must not inherit A's result."""
        if self.scripted:
            self.script(ready('ALLOW', 'CONTINUE'))
        self.assert_handler_ran_once(self.invoke(self.marker('ALLOW')))
        self.events.clear(); self.handler_calls.clear(); self.mcp_handler_calls.clear()
        self.dispatch.reset_mock(); self.post_hook.reset_mock()
        if self.scripted:
            self.script(ready('DENY', 'BLOCK'))
            expected = 'deny'
        else:
            # Real EV: call A is still pending (no result callback in this stage), so B is
            # SESSION_BUSY -> control FAILED. A's ALLOW is not reused for B.
            expected = 'failed'
        self.assert_handler_never_ran(self.invoke(self.marker('ALLOW'), call_id=self.call_id + '-B'), expected)

    def marker(self, decision):
        """Arguments: the real launcher's synthetic source reads this marker; scripted ignores it."""
        return {'user_google_email': 'agent@example.invalid', 'ctrlai_synthetic_decision': decision}

    # ---- scripted-only cases (tampering, deadline); disabled in the real-server class

    def test_pending_until_the_deadline_never_reaches_the_handler(self):
        self.script(pending())
        settings_deadline = self.router.settings.deadline
        self.assertEqual(6.0, settings_deadline)
        self.router.settings.deadline = 0.5          # shorten for the test only
        self.assert_handler_never_ran(self.invoke(), 'timeout')
        self.assertGreaterEqual(len(self.server.state['gets']), 2)

    def test_tampered_ids_never_reach_the_handler(self):
        def tampered(request, eid):
            body = control_body(request, eid)
            body['result']['tool_call']['call_id'] = 'someone-elses-call'
            return 200, body
        self.script(tampered)
        self.assert_handler_never_ran(self.invoke(), 'structure')

    def test_contradictory_pair_never_reaches_the_handler(self):
        self.script(ready('ALLOW', 'BLOCK'))
        self.assert_handler_never_ran(self.invoke(), 'structure')

    def test_transform_never_reaches_the_handler_and_the_arguments_are_unchanged(self):
        self.script(ready('TRANSFORM'))
        args = {'user_google_email': 'agent@example.invalid', 'message_ids': [f'm{i}' for i in range(150)]}
        before = json.dumps(args, sort_keys=True)
        posts = len(self.server.state['posts'])
        self.assert_handler_never_ran(self.invoke(args), 'revision_requested')
        self.assertEqual(before, json.dumps(args, sort_keys=True))
        record = self.router.store._records[(self.session_id, self.call_id)]
        self.assertEqual(('TRANSFORM', 'REQUEST_REVISION', TRANSFORM),
                         (record.control_decision, record.control_directive, record.control_transform))
        self.assertEqual(TRANSFORM['instruction'], self.callback_result['message'])
        self.assertEqual(posts + 1, len(self.server.state['posts']))   # no new call was produced

    def test_pending_carrying_an_allow_never_reaches_the_handler(self):
        def contradictory(request, eid):
            body = control_body(request, eid)
            body['control_status'] = 'PENDING'
            return 200, body
        self.script(contradictory)
        self.assert_handler_never_ran(self.invoke(), 'structure')

    def test_a_body_of_another_version_never_reaches_the_handler(self):
        def old_9_key(request, eid):
            return 200, {'request_id': request['request_id'], 'evaluation_id': eid,
                         'session_id': request['session_id'], 'call_id': request['call_id'],
                         'control_status': 'READY', 'decision': 'ALLOW', 'directive': 'CONTINUE',
                         'block_reason': None, 'failure': None}
        self.script(old_9_key)
        self.assert_handler_never_ran(self.invoke(), 'unsupported_version')
        self.script(lambda request, eid: (200, control_body(request, eid, version='2.0')))
        self.events.clear(); self.post_hook.reset_mock()
        self.assert_handler_never_ran(self.invoke(call_id=self.call_id + '-v2'), 'unsupported_version')


@unittest.skipUnless(STANDALONE and REAL_URL and REAL_TOKEN,
                     'Set CTRLAI_GUARD_CONTROL_URL and CTRLAI_GUARD_CONTROL_TOKEN_FILE to run against a real ARSF')
class RealArsfGuardControlDispatchTests(ScriptedArsfGuardControlDispatchTests):
    """The REAL Runtime API (+ real SPS code, real Enforcement, synthetic Decision source
    chosen by the launcher from the `ctrlai_synthetic_decision` argument marker)."""

    url = REAL_URL
    token = REAL_TOKEN
    scripted = False
    test_pending_until_the_deadline_never_reaches_the_handler = None
    test_tampered_ids_never_reach_the_handler = None
    test_contradictory_pair_never_reaches_the_handler = None
    test_transform_never_reaches_the_handler_and_the_arguments_are_unchanged = None
    test_pending_carrying_an_allow_never_reaches_the_handler = None
    test_a_body_of_another_version_never_reaches_the_handler = None


if __name__ == '__main__':
    unittest.main()
