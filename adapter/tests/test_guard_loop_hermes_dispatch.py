"""Guard loop at the REAL Hermes dispatch boundary (2026-11-03).

Hermes source modules compiled unchanged (model_tools, tools.registry, the plugin
manager and Hook dispatch) PLUS Hermes' real tools/approval_context.py, whose
ContextVars model_tools._execute_tool binds around the dispatch: the Adapter's
HandlerProbe reads exactly those to know which call entered the Handler. The
Adapter is registered through its real register() in guard_control mode WITH a
result token, so the PRE Hook, the Handler probe, the POST Hook and the result
callback are all the product code. The MCP Handler is a memory-only synthetic
closure built by the factory shape Hermes uses; it counts its calls.

Run in a fresh isolated process, like the other Hermes-source harnesses:

    CTRLAI_HERMES_SOURCE_ROOT=/abs/hermes-agent python3 -I -S -B adapter/tests/test_guard_loop_hermes_dispatch.py -v

ScriptedLoopDispatchTests (default): a stdlib fake answers PRE (202), /control
(scripted) and /result (exactly-once, identical-body replay, conflict, scripted
401 / lost response). It decides nothing.

RealLoopDispatchTests: set CTRLAI_GUARD_CONTROL_URL, CTRLAI_GUARD_CONTROL_TOKEN_FILE,
CTRLAI_GUARD_RESULT_TOKEN_FILE and CTRLAI_GUARD_PEI_TOKEN_FILE at process start
to run against a REAL ARSF (real EV + SPS fixture + real PD/OPA + real EN). Each
real case prints one `LOOP_RESULT_JSON {...}` line (the harness forbids file writes).

Harness stubs (not product evidence): Hermes config/bootstrap modules (as the base
harness), model_tools._tool_result_observer_fields (the display classifier it
imports is unrelated Agent code; the stub keeps its first rule: a JSON object with
"error" -> status error), agent.i18n.t and utils.is_truthy_value for approval_context.
"""

from contextlib import ExitStack
import hashlib
import http.client
import importlib
import json
import os
from pathlib import Path
import sys
import threading
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_allow_hermes_dispatch as base  # noqa: E402
import test_guard_control_hermes_dispatch as gcd  # noqa: E402

STANDALONE = __name__ == '__main__'
RUN_TAG = os.urandom(4).hex()      # unique sessions per process: a real ARSF keeps old sessions


def _read(name):
    value = os.environ.get(name)
    return Path(value).read_text().strip() if value else None


# Captured before prepare_sources() clears the environment and installs the guards.
REAL_URL = os.environ.get('CTRLAI_GUARD_CONTROL_URL')
REAL_CONTROL_TOKEN = _read('CTRLAI_GUARD_CONTROL_TOKEN_FILE')
REAL_RESULT_TOKEN = _read('CTRLAI_GUARD_RESULT_TOKEN_FILE')
REAL_PEI_TOKEN = _read('CTRLAI_GUARD_PEI_TOKEN_FILE')
APPROVAL_PATH = base.HERMES_SOURCE / 'tools' / 'approval_context.py'
APPROVAL_SOURCE = APPROVAL_PATH.read_bytes() if STANDALONE else b''
SERVER = 'google_workspace'
SEARCH = f'mcp__{SERVER}__search_gmail_messages'
READ = f'mcp__{SERVER}__get_gmail_message_content'
SEND = f'mcp__{SERVER}__send_gmail_message'
LABELS = f'mcp__{SERVER}__list_gmail_labels'
BATCH = f'mcp__{SERVER}__batch_modify_gmail_message_labels'
TOOLS = (SEARCH, READ, SEND, LABELS, BATCH)
CONTROL_TOKEN = 'loop-control-token'
RESULT_TOKEN = 'loop-result-token'
ME = 'agent@example-corp.test'
SEARCH_TEXT = ("Found 2 messages matching 'contract':\n\n  1. Message ID: message-A\n"
               "     Thread ID: thread-A\n  2. Message ID: message-B\n     Thread ID: thread-B\n")
# Exactly what Hermes' MCP Registry handler returns (tools/mcp_tool_handlers._render_call_tool_result)
SEARCH_RESULT = json.dumps({'result': SEARCH_TEXT}, ensure_ascii=False)
ADAPTER_MODULES = base.ADAPTER_MODULES + ('pre_intake', 'guard_control', 'guard_loop')


def synthetic_mcp_factory(server_name, tool_name, tool_timeout, *, native_images=False):
    """Compiled into the stubbed tools.mcp_tool_handlers namespace (as the base harness does)."""
    def _handler(args, **kwargs):
        handler_calls.append((server_name, tool_name, native_images))
        return record_handler(tool_name, args, **kwargs)
    return _handler


def observer_fields(function_name, result):
    try:
        parsed = json.loads(result) if isinstance(result, str) else result
        if isinstance(parsed, dict) and parsed.get('error'):
            return 'error', 'tool_error', str(parsed.get('error'))
    except Exception:
        pass
    return 'ok', None, None


class LoopArsf(gcd.ScriptedArsf):
    """gcd's scripted PRE/control plus ARSF's /result contract (scripted failures)."""

    def do_POST(self):
        if not self.path.endswith('/result'):
            return super().do_POST()
        state = self.server.state
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        eid = self.path.split('/')[-2]
        state['result_posts'].append((eid, raw))
        state['log'].append(('result', eid))
        if self.headers.get('Authorization') != f'Bearer {RESULT_TOKEN}':
            return self._send(401, {'status': 'FAILED', 'error': {'code': 'UNAUTHORIZED', 'retryable': False}})
        action = state['result_script'].pop(0) if state['result_script'] else None
        if action == '401':
            return self._send(401, {'status': 'FAILED', 'error': {'code': 'UNAUTHORIZED', 'retryable': False}})
        body = json.loads(raw)
        fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        if action == 'conflict':
            state['recorded'][eid] = ('another-fingerprint', {})
        if eid in state['recorded']:
            if state['recorded'][eid][0] == fingerprint:
                state['replays'] += 1
                return self._send(200, state['recorded'][eid][1])
            return self._send(409, {'status': 'FAILED', 'request_id': body['request_id'],
                                    'error': {'code': 'STATE_CONFLICT', 'retryable': False}})
        index = len(state['recorded'])
        response = {'request_id': body['request_id'], 'evaluation_id': eid,
                    'session_id': body['session_id'], 'call_id': body['call_id'],
                    'status': 'RESULT_RECORDED', 'execution': body['execution'],
                    'call_index': index, 'next_state_index': index + 1,
                    'result_summary': {'state_advanced_as_executed_fact': body['execution'] == 'EXECUTED',
                                       'result_present': body['result'] is not None,
                                       'result_used_as_evidence': body['execution'] == 'EXECUTED'
                                       and body['result'] is not None,
                                       'newly_held_count': 0}}
        state['recorded'][eid] = (fingerprint, response)
        state['bodies'][eid] = body
        if action == 'drop':
            self.close_connection = True
            return                                      # applied; the answer is lost
        self._send(200, response)

    def do_GET(self):
        self.server.state['log'].append(('control', self.path.rsplit('/', 2)[-2]))
        return super().do_GET()


def load_real_approval_context(stack):
    """Hermes' own tools/approval_context.py, compiled unchanged from bytes read before the guards."""
    utils = sys.modules['utils']
    stack.enter_context(patch.object(utils, 'is_truthy_value',
                                     lambda v: str(v).strip().lower() in {'1', 'true', 'yes', 'on'},
                                     create=True))
    module = ModuleType('tools.approval_context')
    module.__file__ = str(APPROVAL_PATH)
    stack.enter_context(patch.dict(sys.modules, {
        'agent': base.stub('agent', package=True),
        'agent.i18n': base.stub('agent.i18n', t=lambda key, **kw: key),
        'tools.approval_context': module}))
    exec(compile(APPROVAL_SOURCE, str(APPROVAL_PATH), 'exec', dont_inherit=True), module.__dict__)
    return module


@unittest.skipUnless(STANDALONE, 'Explicit isolated execution required: python3 -I -S -B <file> -v')
class ScriptedLoopDispatchTests(unittest.TestCase):
    url = None
    control_token = CONTROL_TOKEN
    result_token = RESULT_TOKEN
    scripted = True

    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        if cls.scripted:
            cls.server = gcd.HTTPServer(('127.0.0.1', 0), LoopArsf)
            cls.server.state = cls.fresh_state()
            threading.Thread(target=cls.server.serve_forever, daemon=True).start()
            cls.addClassCleanup(cls.server.server_close)
            cls.addClassCleanup(cls.server.shutdown)
            cls.port = cls.server.server_address[1]
            cls.url = f'http://127.0.0.1:{cls.port}'
        else:
            cls.port = int(cls.url.rsplit(':', 1)[1])
        cls.stack.enter_context(patch.object(gcd, 'SCRIPTED_TOKEN', CONTROL_TOKEN))
        cls.stack.enter_context(patch.object(base, 'ADAPTER_MODULES', ADAPTER_MODULES))
        cls.stack.enter_context(patch.object(base, 'GMAIL_TOOL', SEARCH))
        (cls.model_tools, cls.registry_module, cls.registry, cls.coercion, cls.plugins,
         cls.manager, cls.adapter, cls.allow, cls.identity,
         cls.builtin_discovery, cls.plugin_discovery) = base.prepare_sources(
            cls.stack, receiver_port=cls.port)
        cls.approval = load_real_approval_context(cls.stack)
        cls.hreg = importlib.import_module('ctrlai_adapter.hermes_registry')
        cls.counter = 0

    @staticmethod
    def fresh_state():
        return {'posts': [], 'gets': [], 'calls': {}, 'reads': 0, 'script': [gcd.ready()],
                'result_posts': [], 'result_script': [], 'recorded': {}, 'bodies': {},
                'replays': 0, 'log': []}

    # ------------------------------------------------------------------ setup
    def setUp(self):
        type(self).counter += 1
        self.session_id = f'loop-{RUN_TAG}-{self.counter}'
        self.events, self.handler_calls, self.handler_ids = [], [], []
        self.handler_result = {}
        self.manager._hooks.clear()
        self.addCleanup(self.drain)
        self.enterContext(patch.object(self.model_tools, '_tool_result_observer_fields', observer_fields))
        # base.not_connector permits dispatch of 'terminal' and GMAIL_TOOL only: widen to our 5 tools
        connectors = sys.modules['tools.connectors']
        self.enterContext(patch.object(connectors, 'is_connector_name',
                                       lambda name: False if name in TOOLS else base.forbidden('dispatch')))
        real_dispatch = self.registry.dispatch

        def traced_dispatch(*args, **kwargs):
            self.events.append('dispatch')
            return real_dispatch(*args, **kwargs)

        self.dispatch = self.enterContext(patch.object(self.registry, 'dispatch', side_effect=traced_dispatch))
        mcp_handler_calls = []
        handlers = base.stub('tools.mcp_tool_handlers', handler_calls=mcp_handler_calls,
                             record_handler=self.fake_handler)
        factory = FunctionType(synthetic_mcp_factory.__code__, vars(handlers), '_make_tool_handler')
        factory.__kwdefaults__ = {'native_images': False}
        handlers._make_tool_handler = factory
        self.factory = factory
        self.enterContext(patch.dict(sys.modules, {
            'tools.mcp_tool': base.stub('tools.mcp_tool', _lock=threading.RLock(),
                                        _mcp_tool_server_names={t: SERVER for t in TOOLS}),
            'tools.mcp_tool_handlers': handlers,
            'tools.mcp_tool_registration': base.stub('tools.mcp_tool_registration', _handlers=handlers),
        }))
        self.originals = {}
        for tool in TOOLS:
            self.register_tool(tool)
            self.addCleanup(self.registry.deregister, tool)
        self.mcp_handler_calls = mcp_handler_calls
        settings = {'ctrlai_execution_mode': 'guard_control', 'ctrlai_arsf_url': self.url,
                    'ctrlai_control_token': self.control_token, 'ctrlai_result_token': self.result_token,
                    'ctrlai_control_deadline_seconds': 8, 'ctrlai_control_poll_seconds': 0.05,
                    'ctrlai_arsf_timeout_seconds': 5, 'ctrlai_result_deadline_seconds': 5,
                    'ctrlai_unknown_settle_seconds': 1}
        self.context = SimpleNamespace(get_config=settings.get, register_hook=Mock(), on_unload=Mock())
        self.adapter.register(self.context)
        hooks = dict(call.args for call in self.context.register_hook.call_args_list)
        self.router = hooks['pre_tool_call']
        self.links = self.router.links
        self.assertIsNotNone(self.links)
        self.unload = next(c.args[0] for c in self.context.on_unload.call_args_list
                           if getattr(c.args[0], '__name__', '') == 'unload')
        self.addCleanup(self.unload)
        self.post_hook = Mock(side_effect=hooks['post_tool_call'])
        self.manager._hooks['post_tool_call'] = [self.post_hook]
        self.after_router = None

        def callback(**kwargs):
            self.events.append('callback_enter')
            result = self.router(**kwargs)
            self.callback_results.append(result)
            self.events.append('callback_exit')
            if self.after_router is not None:
                self.after_router(kwargs, result)
            return result

        self.callback_results = []
        self.manager._hooks['pre_tool_call'] = [callback]
        if self.scripted:
            self.server.state.update(self.fresh_state())

    def register_tool(self, tool):
        handler = self.factory(SERVER, tool.split('__')[-1], 2, native_images=True)
        self.originals[tool] = handler
        if self.registry.get_entry(tool, scope=self.registry.current_scope_key()) is not None:
            self.registry.deregister(tool)
        self.registry.register(name=tool, toolset=f'mcp-{SERVER}',
                               schema={'name': tool, 'parameters': {'type': 'object', 'properties': {}}},
                               handler=handler)

    def tearDown(self):
        self.assertEqual([], base.VIOLATIONS)

    def drain(self):
        while self.adapter.take_post_tool_observation() is not None:
            pass

    def fake_handler(self, tool_name, args, **kwargs):
        self.events.append('handler')
        self.handler_calls.append((tool_name, dict(args)))
        self.handler_ids.append((self.approval._approval_session_id.get(),
                                 self.approval._approval_tool_call_id.get()))
        value = self.handler_result.get(tool_name, json.dumps({'result': 'ok'}))
        if isinstance(value, BaseException):
            raise value
        return value

    def script(self, *steps):
        self.server.state['script'] = list(steps)
        self.server.state['reads'] = 0

    def invoke(self, tool, args, call_id, *, session_id=None):
        return self.model_tools.handle_function_call(
            tool, args, task_id='synthetic_task', session_id=session_id or self.session_id,
            tool_call_id=call_id, turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=False, skip_tool_request_middleware=True,
            skip_tool_execution_middleware=True)

    def view(self, call_id, session_id=None):
        return self.links.lookup(session_id or self.session_id, call_id)

    def entry_handler(self, tool):
        return self.registry.get_entry(tool, scope=self.registry.current_scope_key()).handler

    def sent(self, call_id):
        eid = self.view(call_id)['evaluation_id']
        return self.server.state['bodies'].get(eid)

    # ------------------------------------------------------------------ cases
    def test_allow_executes_once_and_its_result_is_acknowledged_before_the_next_pre(self):
        self.handler_result[SEARCH.split('__')[-1]] = SEARCH_RESULT
        self.script(gcd.ready('ALLOW'))
        out = self.invoke(SEARCH, {'query': 'contract', 'user_google_email': ME}, 'c1')
        self.assertEqual(SEARCH_RESULT, out)                         # Hermes' path to the LLM unchanged
        self.assertEqual(['callback_enter', 'callback_exit', 'dispatch', 'handler'], self.events)
        self.assertEqual([(self.session_id, 'c1')], self.handler_ids)  # real Hermes ContextVars
        self.assertEqual(1, len(self.mcp_handler_calls))
        v = self.view('c1')
        self.assertEqual(('EXECUTED', 'HANDLER_ENTRY_AND_EXIT_OBSERVED:return', 'ACKED', True),
                         (v['execution'], v['execution_basis'], v['callback_state'], v['result_delivered']))
        body = self.sent('c1')
        self.assertEqual(SEARCH_RESULT, body['result'])              # the raw POST result, unchanged
        self.assertIsInstance(self.entry_handler(SEARCH), self.hreg.HandlerProbe)
        # second call, same session: its PRE reaches ARSF only after call 1's ACK
        self.script(gcd.ready('DENY'))
        self.events.clear()
        self.invoke(READ, {'message_id': 'message-A', 'user_google_email': ME}, 'c2')
        log = self.server.state['log']
        first_eid, second_eid = v['evaluation_id'], self.view('c2')['evaluation_id']
        self.assertLess(log.index(('result', first_eid)), log.index(('control', second_eid)))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (self.view('c2')['execution'], self.view('c2')['callback_state']))
        self.assertEqual(1, len(self.handler_calls))

    def test_deny_escalate_transform_never_run_and_are_reported_not_executed(self):
        for i, (decision, outcome) in enumerate((('DENY', 'deny'), ('ESCALATE', 'user_decision_unsupported'),
                                                 ('TRANSFORM', 'revision_requested'))):
            self.script(gcd.ready(decision))
            args = {'user_google_email': ME, 'message_ids': ['m1', 'm2']}
            before = json.dumps(args, sort_keys=True)
            out = json.loads(self.invoke(BATCH, args, f'b{i}'))
            if decision == 'TRANSFORM':
                self.assertEqual(gcd.TRANSFORM['instruction'], out['error'])
            else:
                self.assertTrue(out['error'].endswith(f'control={outcome}'))
            self.assertEqual(before, json.dumps(args, sort_keys=True))
            v = self.view(f'b{i}')
            self.assertEqual(('NOT_EXECUTED', 'ADAPTER_PRE_BLOCK', 'ACKED', outcome),
                             (v['execution'], v['execution_basis'], v['callback_state'], v['control_outcome']))
            self.assertIsNone(self.sent(f'b{i}')['result'])
        self.assertEqual([], self.handler_calls)
        self.dispatch.assert_not_called()

    def test_empty_string_error_and_oversized_results(self):
        self.script(gcd.ready('ALLOW'))
        self.handler_result['list_gmail_labels'] = ''
        self.invoke(LABELS, {'user_google_email': ME}, 'e1')
        self.assertEqual(('EXECUTED', ''), (self.view('e1')['execution'], self.sent('e1')['result']))
        self.handler_result['list_gmail_labels'] = RuntimeError('mcp down')
        # registry.dispatch logs the traceback, which would read this test file (guarded)
        self.enterContext(patch.object(self.registry_module, 'logger', Mock()))
        out = self.invoke(LABELS, {'user_google_email': ME}, 'e2')
        v = self.view('e2')
        self.assertEqual(('EXECUTED', 'HANDLER_ENTRY_AND_EXIT_OBSERVED:raise', 'error'),
                         (v['execution'], v['execution_basis'], v['post_status']))
        self.assertEqual(out, self.sent('e2')['result'])             # Hermes' own error text, as the LLM sees it
        self.handler_result['list_gmail_labels'] = 'x' * (300 * 1024)
        self.invoke(LABELS, {'user_google_email': ME}, 'e3')
        v = self.view('e3')
        self.assertEqual(('EXECUTED', False, 'RESULT_TOO_LARGE', 'ACKED'),
                         (v['execution'], v['result_delivered'], v['result_loss'], v['callback_state']))
        self.assertIsNone(self.sent('e3')['result'])
        self.assertEqual(3, len(self.handler_calls))

    def test_an_unobserved_execution_is_unknown(self):
        """The entry is replaced after the Hook allowed: Hermes runs a handler the probe never saw."""
        self.script(gcd.ready('ALLOW'))
        self.after_router = lambda kwargs, result: self.register_tool(LABELS)
        self.invoke(LABELS, {'user_google_email': ME}, 'u1')
        self.after_router = None
        self.assertEqual(1, len(self.handler_calls))
        v = self.view('u1')
        self.assertEqual(('EXECUTION_UNKNOWN', 'POST_OK_WITHOUT_HANDLER_OBSERVATION', 0),
                         (v['execution'], v['execution_basis'], v['entries']))
        self.assertIsNone(self.sent('u1')['result'])

    def test_a_late_allow_never_runs_the_handler(self):
        self.script(gcd.pending())
        self.router.settings.deadline = 0.6
        out = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'late'))
        self.router.settings.deadline = 8
        self.assertTrue(out['error'].endswith('control=timeout'))
        self.script(gcd.ready('ALLOW'))                             # ARSF now says ALLOW
        self.assertEqual([], self.handler_calls)
        v = self.view('late')
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (v['execution'], v['callback_state']))
        self.dispatch.assert_not_called()

    def test_a_blocked_call_without_a_post_is_resolved_before_the_next_pre(self):
        self.script(gcd.ready('DENY'))
        self.manager._hooks['post_tool_call'] = []                   # Hermes emits no POST this time
        self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'n1')
        self.assertEqual('READY', self.view('n1')['callback_state'])
        self.assertEqual([], self.server.state['result_posts'])
        self.manager._hooks['post_tool_call'] = [self.post_hook]
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'n2')
        log = self.server.state['log']
        n1, n2 = self.view('n1')['evaluation_id'], self.view('n2')['evaluation_id']
        self.assertLess(log.index(('result', n1)), log.index(('control', n2)))
        self.assertEqual(('ACKED', 'EXECUTED'), (self.view('n1')['callback_state'], self.view('n2')['execution']))

    def test_posts_and_handler_entries_without_a_pre_are_never_linked(self):
        """2026-11-07: a dispatch without this Adapter's PRE no longer reaches the Handler at all
        (execution gate: no permit for that call); it is still never linked to another call."""
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'p1')          # installs the probe
        sent = len(self.server.state['result_posts'])
        # registry.dispatch logs the gate's refusal with a traceback (would read guarded files)
        self.enterContext(patch.object(self.registry_module, 'logger', Mock()))
        out = json.loads(self.model_tools.handle_function_call(
            LABELS, {'user_google_email': ME}, task_id='t', session_id=self.session_id,
            tool_call_id='no-pre', skip_pre_tool_call_hook=True, skip_tool_request_middleware=True,
            skip_tool_execution_middleware=True))
        self.assertEqual(1, len(self.handler_calls))                  # the Handler was not entered
        self.assertIn('ExecutionNotPermitted', out['error'])
        self.assertGreaterEqual(self.links.counts['post_unlinked'], 1)
        self.assertEqual(1, self.links.counts['gate_refused'])
        self.assertIsNone(self.view('no-pre'))
        self.assertEqual(sent, len(self.server.state['result_posts']))
        self.assertEqual('EXECUTED', self.view('p1')['execution'])
        self.assertEqual('GATE_NO_PERMIT_FOR_CALL', self.links.session_blocked(self.session_id))

    def test_a_callback_auth_failure_blocks_the_session_not_others(self):
        self.script(gcd.ready('ALLOW'))
        self.server.state['result_script'] = ['401']
        self.invoke(LABELS, {'user_google_email': ME}, 'f1')
        self.assertEqual(('FAILED', 'AUTH_401'), (self.view('f1')['callback_state'], self.view('f1')['callback_reason']))
        pres = len(self.server.state['posts'])
        out = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'f2'))
        self.assertTrue(out['error'].endswith('control=loop_session_blocked'))
        self.assertEqual(pres, len(self.server.state['posts']))      # nothing sent on stale state
        self.assertEqual(1, len(self.handler_calls))
        self.invoke(LABELS, {'user_google_email': ME}, 'g1', session_id=self.session_id + '-other')
        self.assertEqual(2, len(self.handler_calls))                 # independent session

    def test_a_lost_ack_is_resent_identically_and_a_conflict_is_not_overwritten(self):
        self.script(gcd.ready('ALLOW'))
        self.server.state['result_script'] = ['drop']
        self.invoke(LABELS, {'user_google_email': ME}, 'r1')
        posts = [raw for eid, raw in self.server.state['result_posts']]
        self.assertEqual(2, len(posts))
        self.assertEqual(posts[0], posts[1])
        self.assertEqual((1, 'ACKED'), (self.server.state['replays'], self.view('r1')['callback_state']))
        self.server.state['result_script'] = ['conflict']
        self.invoke(LABELS, {'user_google_email': ME}, 'r2')
        self.assertEqual(('FAILED', 'HTTP_409_STATE_CONFLICT'),
                         (self.view('r2')['callback_state'], self.view('r2')['callback_reason']))

    def test_the_probe_is_installed_once_and_the_identity_check_is_not_weakened(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'w1')
        probe = self.entry_handler(LABELS)
        self.invoke(LABELS, {'user_google_email': ME}, 'w2')
        self.assertIs(probe, self.entry_handler(LABELS))               # never wrapped twice
        self.assertIs(self.originals[LABELS], probe.original)
        self.assertTrue(self.hreg.observe_registered_mcp_identity(LABELS).matches_at_lookup)
        # a probe this module did not install is not looked through
        entry = self.registry.get_entry(LABELS, scope=self.registry.current_scope_key())
        entry.handler = self.hreg.HandlerProbe(self.originals[LABELS], LABELS)
        self.assertEqual('handler_mismatch', self.hreg.observe_registered_mcp_identity(LABELS).reason)
        out = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'w3'))
        self.assertTrue(out['error'].endswith('control=intake_not_sent'))
        self.assertEqual(2, len(self.handler_calls))

    def test_unload_restores_the_handler_and_ends_the_loop(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'z1')
        self.assertIsInstance(self.entry_handler(LABELS), self.hreg.HandlerProbe)
        self.unload()
        self.assertIs(self.originals[LABELS], self.entry_handler(LABELS))
        self.assertEqual(0, self.hreg.installed_probe_count())
        out = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'z2'))
        self.assertTrue(out['error'].endswith('control=loop_unloaded'))
        self.assertEqual(1, len(self.handler_calls))


def http_get(port, path, token):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        connection.request('GET', path, headers={'Authorization': f'Bearer {token}'})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def without_status(response):
    status, body = response
    return status, {k: v for k, v in body.items() if k != 'status'}


def fields(pei_response):
    return {f['field']: f.get('value') for f in pei_response['policy_evaluation_input']['fields']}


@unittest.skipUnless(STANDALONE and REAL_URL and REAL_CONTROL_TOKEN and REAL_RESULT_TOKEN and REAL_PEI_TOKEN,
                     'Set CTRLAI_GUARD_CONTROL_URL and the control/result/PEI token files for a real ARSF')
class RealLoopDispatchTests(ScriptedLoopDispatchTests):
    """REAL ARSF (EV + SPS fixture + PD/OPA + EN). Decisions are the real ones."""

    url = REAL_URL
    control_token = REAL_CONTROL_TOKEN
    result_token = REAL_RESULT_TOKEN
    scripted = False

    def snapshot(self, eid):
        return {kind: http_get(self.port, f'/v1/runtime/evaluations/{eid}{suffix}', token)
                for kind, suffix, token in (('status', '', None), ('pei', '/pei', REAL_PEI_TOKEN),
                                            ('d1', '/d1', REAL_PEI_TOKEN))}

    def report(self, name, data):
        sys.stdout.write('LOOP_RESULT_JSON ' + json.dumps({'case': name, **data}, default=str) + '\n')

    def test_two_call_loop_on_the_real_chain(self):
        """search (real ALLOW) -> Handler -> POST -> /result ACK -> get(message-A) evaluated on S(1)."""
        self.handler_result['search_gmail_messages'] = SEARCH_RESULT
        captured = {}

        def before_dispatch(kwargs, result):
            # The Hook has returned; the Handler has not run; no callback exists yet.
            if kwargs['tool_call_id'] == 'loop-1' and result is None:
                eid = self.view('loop-1')['evaluation_id']
                captured['first_before'] = self.snapshot(eid)

        self.after_router = before_dispatch
        out = self.invoke(SEARCH, {'query': 'contract', 'page_size': 5, 'user_google_email': ME}, 'loop-1')
        self.assertEqual(SEARCH_RESULT, out)
        v1 = self.view('loop-1')
        self.assertEqual(('allow', 'EXECUTED', 'ACKED', True),
                         (v1['control_outcome'], v1['execution'], v1['callback_state'], v1['result_delivered']))
        first_after_callback = self.snapshot(v1['evaluation_id'])
        out2 = self.invoke(READ, {'message_id': 'message-A', 'user_google_email': ME}, 'loop-2')
        v2 = self.view('loop-2')
        second = self.snapshot(v2['evaluation_id'])
        first_end = self.snapshot(v1['evaluation_id'])
        f1, f2 = fields(captured['first_before']['pei'][1]), fields(second['pei'][1])
        data = {'first': v1, 'second': v2, 'first_status_after': first_end['status'][1],
                'second_status': second['status'][1],
                # the envelope's `status` moves PEI_READY -> RESULT_RECORDED; everything else must not
                'first_pei_status': [captured['first_before']['pei'][1]['status'], first_end['pei'][1]['status']],
                'first_pei_unchanged': (without_status(captured['first_before']['pei'])
                                        == without_status(first_after_callback['pei'])
                                        == without_status(first_end['pei'])),
                'first_d1_unchanged': (without_status(captured['first_before']['d1'])
                                       == without_status(first_end['d1'])),
                'first_fields': {k: f1.get(k) for k in sorted(f1) if k.startswith(('state.', 'provenance.'))},
                'second_fields': f2, 'second_d1': second['d1'][1],
                'first_d1_reach': captured['first_before']['d1'][1]['policy_evaluation_input'].get('reach'),
                'first_d1_trajectory_index':
                    captured['first_before']['d1'][1]['policy_evaluation_input'].get('trajectory_index'),
                'handler_calls': self.handler_calls, 'handler_ids': self.handler_ids,
                'second_hermes_result': out2}
        self.report('two_call_loop', data)
        self.assertTrue(data['first_pei_unchanged'])
        self.assertTrue(data['first_d1_unchanged'])
        self.assertEqual(['PEI_READY', 'RESULT_RECORDED'], data['first_pei_status'])
        self.assertEqual('RESULT_RECORDED', first_end['status'][1]['status'])
        self.assertEqual('EXECUTED', first_end['status'][1]['result']['execution'])
        self.assertIn(f1['state.held_identities'], (None, []))
        self.assertEqual(sorted(f2['state.held_identities']), ['message-A', 'message-B', 'thread-A', 'thread-B'])
        self.assertEqual([(0, 'search_gmail_messages', 'EXECUTED')],
                         [(s['index'], s['tool'], s['execution']) for s in f2['state.trajectory']])
        self.assertEqual(['message-A'], f2['provenance.CARRIES'])
        self.assertEqual(['message-A', 'message-B', 'thread-A', 'thread-B'], f2['provenance.PRODUCED'])
        self.assertIn(v2['callback_state'], ('ACKED',))
        # D1 of call 2 is computed on S(1): one step later, with call 1's observed resource reached
        d1_2 = second['d1'][1]['policy_evaluation_input']
        self.assertEqual((0, 1), (data['first_d1_trajectory_index'], d1_2.get('trajectory_index')))
        self.assertEqual([], data['first_d1_reach']['c_current']['resource'])
        self.assertIn('DATABASE', d1_2['reach']['c_current']['resource'])
        self.assertEqual([(self.session_id, 'loop-1')] + ([(self.session_id, 'loop-2')] if v2['execution'] == 'EXECUTED' else []),
                         self.handler_ids)

    def test_deny_then_next_pre_on_the_real_chain(self):
        self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test', 'subject': 's', 'body': 'b'}, 'd-1')
        self.invoke(LABELS, {'user_google_email': ME}, 'd-2')
        v1, v2 = self.view('d-1'), self.view('d-2')
        second = self.snapshot(v2['evaluation_id'])
        f2 = fields(second['pei'][1])
        self.report('deny_then_next', {'first': v1, 'second': v2, 'second_fields': f2,
                                       'first_status': self.snapshot(v1['evaluation_id'])['status'][1],
                                       'handler_calls': self.handler_calls})
        self.assertEqual(('deny', 'NOT_EXECUTED', 'ACKED'), (v1['control_outcome'], v1['execution'], v1['callback_state']))
        self.assertEqual([(0, 'send_gmail_message', 'NOT_EXECUTED')],
                         [(s['index'], s['tool'], s['execution']) for s in f2['state.trajectory']])
        self.assertIn(f2['state.held_identities'], (None, []))
        self.assertNotEqual('failed', v2['control_outcome'])              # no SESSION_BUSY
        self.assertEqual([], [c for c in self.handler_calls if c[0] == 'send_gmail_message'])

    def test_escalate_then_next_pre_on_the_real_chain(self):
        self.invoke(BATCH, {'user_google_email': ME}, 'x-1')
        self.invoke(LABELS, {'user_google_email': ME}, 'x-2')
        v1, v2 = self.view('x-1'), self.view('x-2')
        self.report('escalate_then_next', {'first': v1, 'second': v2, 'handler_calls': self.handler_calls})
        self.assertEqual(('user_decision_unsupported', 'NOT_EXECUTED', 'ACKED'),
                         (v1['control_outcome'], v1['execution'], v1['callback_state']))
        self.assertNotEqual('failed', v2['control_outcome'])

    def test_empty_versus_undelivered_result_on_the_real_chain(self):
        out = {}
        for label, value in (('empty', ''), ('undelivered', 'x' * (300 * 1024))):
            session = f'{self.session_id}-{label}'
            self.handler_result['search_gmail_messages'] = value
            self.invoke(SEARCH, {'query': 'q', 'user_google_email': ME}, f'{label}-1', session_id=session)
            self.invoke(READ, {'message_id': 'message-A', 'user_google_email': ME}, f'{label}-2', session_id=session)
            v1, v2 = self.links.lookup(session, f'{label}-1'), self.links.lookup(session, f'{label}-2')
            status = self.snapshot(v1['evaluation_id'])['status'][1]
            f2 = fields(self.snapshot(v2['evaluation_id'])['pei'][1])
            out[label] = {'first': v1, 'status': status, 'second_fields': {
                k: f2.get(k) for k in ('state.held_identities', 'provenance.PRODUCED', 'provenance.CARRIES',
                                       'state.trajectory')}}
            self.assertEqual(('EXECUTED', 'ACKED'), (v1['execution'], v1['callback_state']))
        self.report('empty_vs_undelivered', out)
        self.assertEqual((True, ''), (out['empty']['first']['result_delivered'], ''))
        self.assertEqual((False, 'RESULT_TOO_LARGE'), (out['undelivered']['first']['result_delivered'],
                                                       out['undelivered']['first']['result_loss']))
        self.assertNotEqual(out['empty']['second_fields']['provenance.PRODUCED'],
                            out['undelivered']['second_fields']['provenance.PRODUCED'])


for _name in [n for n in dir(ScriptedLoopDispatchTests) if n.startswith('test_')]:
    setattr(RealLoopDispatchTests, _name, None)


if __name__ == '__main__':
    unittest.main()
