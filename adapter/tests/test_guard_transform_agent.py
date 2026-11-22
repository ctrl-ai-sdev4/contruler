"""Real Hermes AIAgent conversation loop, MOCK model/ARSF and memory-only MCP.

Run in a fresh process with Hermes runtime dependencies:
    <python> -I -B adapter/tests/test_guard_transform_agent.py -v

No real LLM, policy engine, external MCP or AWS. Optional Relay uses Hermes'
explicit NoopRelayRuntime test bootstrap; PRE, dispatch, gates and POST are real.
The scripted model returns a new tool call on its second request; assertions
inspect the actual model request to verify delivery of the revision instruction. This proves Host continuation/re-evaluation, not live model compliance.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

if __name__ != '__main__':
    raise unittest.SkipTest('Explicit isolated Hermes dependency interpreter required')

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'Hermes_0.22.2/hermes-agent'
_home = tempfile.TemporaryDirectory(prefix='ctrlai-transform-agent-')
(Path(_home.name) / 'config.yaml').write_text('plugins:\n  hook_callback_timeout: 0\n')
os.environ.clear()
os.environ.update(HOME=_home.name, HERMES_HOME=_home.name, HERMES_RUNTIME_DIR=_home.name,
                  PATH='/usr/bin:/bin', HERMES_DISABLE_LAZY_INSTALLS='1', HERMES_QUIET='1',
                  PYTHONDONTWRITEBYTECODE='1', CTRLAI_HERMES_SOURCE_ROOT=str(SOURCE))
sys.path[:0] = [str(SOURCE), str(ROOT / 'adapter/hermes_plugin'), str(Path(__file__).parent)]

# Do not permit a model, bootstrap, or tool to contact an external system.
_port = None
_io_attempts = []
def offline(event, args):
    if event in ('socket.connect', 'socket.bind'):
        address = args[1]
        if isinstance(address, tuple) and address[0] == '127.0.0.1' and (
                (event == 'socket.bind' and address[1] == 0) or address[1] == _port):
            return
        _io_attempts.append((event, str(args)[:160]))
        raise PermissionError('Only the local scripted Guard is available')
    if event == 'socket.getaddrinfo' and args[0] == '127.0.0.1' and args[1] == _port:
        return
    if event in ('socket.getaddrinfo', 'socket.sendto', 'subprocess.Popen', 'os.system', 'os.posix_spawn'):
        _io_attempts.append((event, str(args)[:160]))
        raise PermissionError('Offline TRANSFORM test refuses external I/O')
sys.addaudithook(offline)

from copy import deepcopy
from http.server import HTTPServer
import json
import threading
from types import FunctionType, ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import model_tools
from run_agent import AIAgent
from hermes_cli import plugins
from tools.registry import registry
import ctrlai_adapter as adapter
import test_guard_loop_hermes_dispatch as scripted
import test_guard_control_hermes_dispatch as controls

TOOL = 'mcp__transform_fixture__batch_modify'
ORIGINAL = {'message_ids': [f'm{i}' for i in range(150)]}
REVISED = {'message_ids': ORIGINAL['message_ids'][:50]}


def factory(server_name, tool_name, tool_timeout, *, native_images=False):
    def _handler(args, **kwargs):
        return record(server_name, tool_name, native_images, args)
    return _handler


def response(call_id=None, arguments=None):
    calls = None if call_id is None else [SimpleNamespace(id=call_id, type='function',
        function=SimpleNamespace(name=TOOL, arguments=json.dumps(arguments)))]
    return SimpleNamespace(model='offline-model', usage=None, choices=[SimpleNamespace(
        message=SimpleNamespace(content='done' if calls is None else '', tool_calls=calls),
        finish_reason='stop' if calls is None else 'tool_calls')])


class GuardTransformAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global _port
        cls.server = HTTPServer(('127.0.0.1', 0), scripted.LoopArsf)
        _port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        # Isolate the optional Relay exporter; keep Hermes' own no-Relay Host path.
        from agent import relay_runtime
        key = relay_runtime.current_profile_key()
        self.enterContext(patch.dict(relay_runtime.HOST_REGISTRY._hosts, {
            key: relay_runtime.NoopRelayRuntime(profile_key=key, reason='offline TRANSFORM fixture')}))
        self.server.state = scripted.ScriptedLoopDispatchTests.fresh_state()
        self.manager = plugins.PluginManager()
        self.enterContext(patch.object(plugins, '_plugin_manager', self.manager))
        self.enterContext(patch.object(controls, 'SCRIPTED_TOKEN', scripted.CONTROL_TOKEN))
        self.calls, self.posts, self.requests = [], [], []
        handlers = ModuleType('tools.mcp_tool_handlers')
        handlers.record = lambda server, tool, images, args: self.calls.append(deepcopy(args)) or json.dumps({'result': 'ok'})
        handlers._make_tool_handler = FunctionType(factory.__code__, vars(handlers), '_make_tool_handler')
        core = ModuleType('tools.mcp_tool')
        core._lock = threading.RLock()
        core._mcp_tool_server_names = {TOOL: 'transform_fixture'}
        registration = ModuleType('tools.mcp_tool_registration')
        registration._handlers = handlers
        self.enterContext(patch.dict(sys.modules, {'tools.mcp_tool': core,
            'tools.mcp_tool_handlers': handlers, 'tools.mcp_tool_registration': registration}))
        schema = {'name': TOOL, 'description': 'Synthetic memory-only batch operation',
            'parameters': {'type': 'object', 'properties': {'message_ids': {
                'type': 'array', 'items': {'type': 'string'}}}, 'required': ['message_ids']}}
        registry.register(name=TOOL, toolset='mcp-transform_fixture', schema=schema,
            handler=handlers._make_tool_handler('transform_fixture', 'batch_modify', 1, native_images=True))
        self.addCleanup(registry.deregister, TOOL)
        settings = {'ctrlai_execution_mode': 'guard_control',
            'ctrlai_arsf_url': f'http://127.0.0.1:{_port}',
            'ctrlai_control_token': scripted.CONTROL_TOKEN, 'ctrlai_result_token': scripted.RESULT_TOKEN,
            'ctrlai_control_deadline_seconds': 2, 'ctrlai_control_poll_seconds': 0.05}
        public = plugins.PluginContext(plugins.PluginManifest(name='ctrlai_adapter', source='user'), self.manager)
        unloads = []
        adapter.register(SimpleNamespace(get_config=settings.get, on_unload=unloads.append,
            register_hook=public.register_hook, register_middleware=public.register_middleware))
        self.addCleanup(lambda: [fn() for fn in reversed(unloads)])
        self.router = self.manager._hooks['pre_tool_call'][0]
        self.links = self.router.links
        self.manager._hooks['post_tool_call'].append(lambda **kw: self.posts.append(kw))
        self.enterContext(patch.object(model_tools, 'get_tool_definitions',
                                      return_value=[{'type': 'function', 'function': schema}]))
        self.enterContext(patch.object(model_tools, 'check_toolset_requirements', return_value={}))
        self.enterContext(patch('agent.process_bootstrap.OpenAI'))
        self.agent = AIAgent(api_key='offline-test-key', base_url='http://127.0.0.1:1/v1',
            provider='openai-compat', model='offline-model', max_iterations=5,
            enabled_toolsets=['mcp-transform_fixture'], session_id=self.id(),
            quiet_mode=True, skip_context_files=True, skip_memory=True, skip_background_review=True,
            save_trajectories=False, platform='cli')
        self.addCleanup(self.agent.close)
        self.agent.client = Mock()
        self.agent._cached_system_prompt = 'Use the synthetic tool. Follow revision instructions.'
        self.agent._use_prompt_caching = False
        self.agent.compression_enabled = False
        self.agent._disable_streaming = True
        self.io_before = len(_io_attempts)

    def run_flow(self, *, next_decision='ALLOW', followup='revise', first=None, expected_instruction=None):
        self.server.state['script'] = [first or controls.ready('TRANSFORM'), controls.ready(next_decision)]
        def model(**kwargs):
            self.requests.append(deepcopy(kwargs['messages']))
            index = len(self.requests)
            if index == 1:
                return response('original', ORIGINAL)
            if index == 2:
                if followup == 'stop':
                    return response()
                return response('original' if followup == 'reuse_id' else 'revised',
                                ORIGINAL if followup in ('repeat', 'reuse_id') else REVISED)
            return response()
        self.agent.client.chat.completions.create.side_effect = model
        result = self.agent.run_conversation('Apply the synthetic batch operation.', task_id='transform-task')
        self.assertEqual('done', result['final_response'])
        self.assertEqual(2 if followup == 'stop' else 3, len(self.requests))
        rows = [m for m in self.requests[1] if m.get('role') == 'tool']
        self.assertTrue(rows, 'Hermes must send the blocked result to the next model request')
        self.assertEqual('original', rows[-1]['tool_call_id'])
        if first is None or expected_instruction is not None:
            instruction = controls.TRANSFORM['instruction'] if first is None else expected_instruction
            self.assertIn(json.dumps({'error': instruction}, ensure_ascii=False), rows[-1]['content'])
        else:
            self.assertNotIn(controls.TRANSFORM['instruction'], rows[-1]['content'])
        self.assertEqual(self.io_before, len(_io_attempts), _io_attempts)
        return result

    def view(self, call_id):
        return self.links.lookup(self.agent.session_id, call_id)

    def assert_original_blocked(self):
        v = self.view('original')
        self.assertEqual(('NOT_EXECUTED', 'ACKED', 0, 0, None, 'revision_requested'),
            tuple(v[k] for k in ('execution', 'callback_state', 'entries', 'exits', 'permit_state', 'control_outcome')))
        post = next(p for p in self.posts if p['tool_call_id'] == 'original')
        self.assertEqual('blocked', post['status'])
        body = self.server.state['bodies'][v['evaluation_id']]
        self.assertEqual(('NOT_EXECUTED', None), (body['execution'], body['result']))
        self.assertNotIn('user_decision', body)

    def assert_fresh_pre(self, args):
        requests = [json.loads(raw) for raw in self.server.state['posts']]
        self.assertEqual(2, len(requests))
        a, b = requests
        self.assertEqual((ORIGINAL, args), (a['arguments'], b['arguments']))
        self.assertEqual(a['session_id'], b['session_id'])
        self.assertNotEqual(a['request_id'], b['request_id'])
        self.assertEqual(('original', 'revised'), (a['call_id'], b['call_id']))
        va, vb = self.view('original'), self.view('revised')
        self.assertNotEqual(va['evaluation_id'], vb['evaluation_id'])
        log = self.server.state['log']
        self.assertLess(log.index(('result', va['evaluation_id'])), log.index(('control', vb['evaluation_id'])))

    def test_tc023_revision_reaches_next_model_call_and_fresh_allow_executes_once(self):
        self.run_flow()
        self.assert_original_blocked()
        self.assert_fresh_pre(REVISED)
        self.assertEqual([REVISED], self.calls)
        v = self.view('revised')
        self.assertEqual(('EXECUTED', 'ACKED', 'CONSUMED', 1),
            tuple(v[k] for k in ('execution', 'callback_state', 'permit_state', 'entries')))
        self.assertEqual((1, 1), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))

    def test_tc024_revised_call_denied_by_independent_policy_never_executes(self):
        self.run_flow(next_decision='DENY')
        self.assert_original_blocked()
        self.assert_fresh_pre(REVISED)
        self.assertEqual([], self.calls)
        self.assertEqual(('deny', 'NOT_EXECUTED', 'ACKED'),
            tuple(self.view('revised')[k] for k in ('control_outcome', 'execution', 'callback_state')))
        self.assertEqual(0, self.links.counts['permits_issued'])

    def test_tc025_model_stops_without_revision(self):
        self.run_flow(followup='stop')
        self.assert_original_blocked()
        self.assertEqual(([], 1), (self.calls, len(self.server.state['posts'])))

    def test_tc025_same_arguments_new_call_get_independent_transform(self):
        self.run_flow(next_decision='TRANSFORM', followup='repeat')
        self.assert_original_blocked()
        self.assert_fresh_pre(ORIGINAL)
        self.assertEqual([], self.calls)
        self.assertEqual('NOT_EXECUTED', self.view('revised')['execution'])
        self.assertEqual('ACKED', self.view('revised')['callback_state'])
        self.assertEqual(0, self.links.counts['permits_issued'])

    def test_tc025_hermes_normalizes_reused_id_and_evaluates_new_call(self):
        received = []
        original_hook = self.manager._hooks['pre_tool_call'][0]
        def observe(**payload):
            received.append((payload['tool_call_id'], deepcopy(payload['args'])))
            return original_hook(**payload)
        self.manager._hooks['pre_tool_call'][0] = observe
        self.run_flow(next_decision='TRANSFORM', followup='reuse_id')
        self.assert_original_blocked()
        self.assertEqual([('original', ORIGINAL), ('original_d2', ORIGINAL)], received)
        requests = [json.loads(raw) for raw in self.server.state['posts']]
        self.assertEqual(['original', 'original_d2'], [r['call_id'] for r in requests])
        self.assertNotEqual(requests[0]['request_id'], requests[1]['request_id'])
        a, b = self.view('original'), self.view('original_d2')
        self.assertNotEqual(a['evaluation_id'], b['evaluation_id'])
        self.assertEqual(('revision_requested', 'NOT_EXECUTED', 'ACKED', None, 0),
            tuple(b[k] for k in ('control_outcome', 'execution', 'callback_state', 'permit_state', 'entries')))
        self.assertEqual(['original', 'original_d2'], [p['tool_call_id'] for p in self.posts])
        self.assertEqual(([], 0, 0),
            (self.calls, self.links.counts['permits_issued'], self.links.counts['permits_consumed']))

    def test_tc025_adapter_direct_duplicate_id_is_rejected_without_pre_or_permit(self):
        self.run_flow(followup='stop')
        self.assert_original_blocked()
        before = deepcopy(self.view('original'))
        counts = tuple(len(self.server.state[k]) for k in ('posts', 'gets', 'result_posts'))
        for args in (ORIGINAL, REVISED):
            with self.subTest(arguments=args):
                result = self.router(tool_name=TOOL, args=deepcopy(args),
                    task_id='transform-task', session_id=self.agent.session_id,
                    tool_call_id='original', turn_id='duplicate-turn', api_request_id='duplicate-api')
                self.assertEqual('block', result['action'])
                self.assertTrue(result['message'].endswith('control=loop_duplicate_call'))
                self.assertEqual(counts,
                    tuple(len(self.server.state[k]) for k in ('posts', 'gets', 'result_posts')))
                self.assertEqual(before, self.view('original'))
                self.assertEqual(([], 0, 0),
                    (self.calls, self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(1, len(self.posts))

    def test_original_stays_gated_when_dispatch_skips_pre_after_transform(self):
        self.run_flow(followup='stop')
        self.manager._hooks['pre_tool_call'].clear()
        out = model_tools.handle_function_call(TOOL, deepcopy(ORIGINAL),
            task_id='transform-task', session_id=self.agent.session_id, tool_call_id='original',
            turn_id='bypass-turn', api_request_id='bypass-api', skip_pre_tool_call_hook=True,
            skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
        self.assertIn('error', json.loads(out))
        self.assertEqual(([], 0), (self.calls, self.links.counts['permits_issued']))
        self.assertEqual('NOT_EXECUTED', self.view('original')['execution'])

    def test_result_ack_failure_blocks_revised_pre(self):
        self.server.state['result_script'] = ['401']
        # Deliberately failed settlement: original cannot be ACKED.
        self.run_flow()
        self.assertEqual(([], 1, 0), (self.calls, len(self.server.state['posts']), self.links.counts['permits_issued']))
        self.assertEqual('FAILED', self.view('original')['callback_state'])

    def assert_invalid_instruction_blocked(self, instruction):
        def invalid(request, eid):
            body = controls.control_body(request, eid, decision='TRANSFORM')
            body['result']['transform']['instruction'] = instruction
            return 200, body
        self.run_flow(first=invalid, followup='stop')
        content = next(m['content'] for m in self.requests[1] if m.get('role') == 'tool')
        self.assertIn('control=structure', content)
        if instruction:
            self.assertNotIn(instruction, content)
            self.assertNotIn(json.dumps(instruction)[1:-1], content)
        record = self.router.store._records[(self.agent.session_id, 'original')]
        self.assertIsNone(record.control_transform)
        self.assertEqual(('structure', 'NOT_EXECUTED', 'ACKED', None, 0),
            tuple(self.view('original')[k] for k in
                  ('control_outcome', 'execution', 'callback_state', 'permit_state', 'entries')))
        self.assertEqual(([], 0), (self.calls, self.links.counts['permits_issued']))

    def test_empty_instruction_is_not_delivered_to_model(self):
        self.assert_invalid_instruction_blocked('')

    def test_non_utf8_instruction_is_not_delivered_to_model(self):
        self.assert_invalid_instruction_blocked('\ud800')

    def test_unicode_instruction_is_delivered_to_model_unchanged(self):
        instruction = '대상을 50개 이하로 줄여 재요청하세요. English 😀 "quotes" \\ slash'
        def unicode_control(request, eid):
            body = controls.control_body(request, eid, decision='TRANSFORM')
            body['result']['transform']['instruction'] = instruction
            return 200, body
        self.run_flow(first=unicode_control, followup='stop', expected_instruction=instruction)
        self.assert_original_blocked()
        self.assertEqual([], self.calls)
        self.assertEqual(0, self.links.counts['permits_issued'])

    def test_malformed_transform_withholds_instruction_and_execution(self):
        def malformed(request, eid):
            body = controls.control_body(request, eid, decision='TRANSFORM')
            body['result']['transform']['max'] = True
            return 200, body
        self.run_flow(first=malformed, followup='stop')
        self.assertEqual(([], 0), (self.calls, self.links.counts['permits_issued']))
        self.assertEqual(('structure', 'NOT_EXECUTED', 'ACKED'),
            tuple(self.view('original')[k] for k in ('control_outcome', 'execution', 'callback_state')))


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        from agent import relay_runtime
        relay_runtime._reset_for_tests()
        import hermes_logging
        hermes_logging._stop_queue_listener()
        _home.cleanup()
