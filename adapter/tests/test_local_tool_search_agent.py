"""Local discovery through the real Agent parser/policy/middleware and Guard gates.

Run with an existing Hermes dependency interpreter: python -I -B <this file> -v.
A disposable Home, memory-only native MCP handlers and a scripted loopback ARSF
are used. No model provider, external MCP, human approval input or production Guard.
"""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'Hermes_0.22.2/hermes-agent'
# This file intentionally requires its own process; imports can initialize Hermes.
if __name__ != '__main__':
    import unittest
    raise unittest.SkipTest('Run in an isolated process with Hermes runtime dependencies')

_home = tempfile.TemporaryDirectory(prefix='ctrlai-local-discovery-')
# Existing approval prerequisite: PRE runs on the caller thread. This is a test-only Home.
(Path(_home.name) / 'config.yaml').write_text('plugins:\n  hook_callback_timeout: 0\n')
os.environ.clear()
os.environ.update(HOME=_home.name, HERMES_HOME=_home.name, HERMES_RUNTIME_DIR=_home.name,
                  PATH='/usr/bin:/bin', HERMES_DISABLE_LAZY_INSTALLS='1',
                  HERMES_QUIET='1', PYTHONDONTWRITEBYTECODE='1', TZ='UTC')
sys.path[:0] = [str(SOURCE), str(ROOT / 'adapter/hermes_plugin'), str(Path(__file__).parent)]

import importlib
import json
import threading
import time
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# This audit fence is test infrastructure, not a product network fallback.
_network_attempts = []
_guard_port = None
def _offline_audit(event, args):
    if event in ('socket.connect', 'socket.bind'):
        address = args[1]
        if isinstance(address, tuple) and address[0] == '127.0.0.1' and (
                (event == 'socket.bind' and address[1] == 0) or address[1] == _guard_port):
            return
        _network_attempts.append(event)
        raise PermissionError('Offline discovery test refuses network')
    if event == 'socket.getaddrinfo' and args[0] == '127.0.0.1' and args[1] == _guard_port:
        return
    if event in ('socket.getaddrinfo', 'socket.sendto', 'subprocess.Popen', 'os.system', 'os.posix_spawn'):
        _network_attempts.append(event)
        raise PermissionError('Offline discovery test refuses external I/O')
sys.addaudithook(_offline_audit)

import model_tools
from agent import tool_executor as executor
from tools import registry as registry_module, tool_search
from hermes_cli import plugins
import ctrlai_adapter as adapter
from ctrlai_adapter import hermes_registry
import test_guard_loop_hermes_dispatch as scripted
import test_guard_control_hermes_dispatch as controls


def factory(server_name, tool_name, tool_timeout, *, native_images=False):
    def _handler(args, **kwargs):
        return record(server_name, tool_name, native_images, args)
    return _handler


class LocalDiscoveryAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global _guard_port
        cls.server = scripted.gcd.HTTPServer(('127.0.0.1', 0), scripted.LoopArsf)
        _guard_port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = 'http://127.0.0.1:' + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        self.registry = registry_module.registry
        self.manager = plugins.PluginManager()
        self.enterContext(patch.object(plugins, '_plugin_manager', self.manager))
        self.server.state = scripted.ScriptedLoopDispatchTests.fresh_state()
        self.enterContext(patch.object(controls, 'SCRIPTED_TOKEN', scripted.CONTROL_TOKEN))
        self.calls = []
        handlers = ModuleType('tools.mcp_tool_handlers')
        handlers.record = lambda s, t, n, a: self.calls.append((s, t, dict(a))) or json.dumps({'result': 'snapshot'})
        handlers._make_tool_handler = FunctionType(factory.__code__, vars(handlers), '_make_tool_handler')
        handlers._make_tool_handler.__kwdefaults__ = {'native_images': False}
        core = ModuleType('tools.mcp_tool')
        core._lock, core._mcp_tool_server_names = threading.RLock(), {}
        registration = ModuleType('tools.mcp_tool_registration')
        registration._handlers = handlers
        self.enterContext(patch.dict(sys.modules, {'tools.mcp_tool': core,
            'tools.mcp_tool_handlers': handlers, 'tools.mcp_tool_registration': registration}))
        self.target = self.register_native(handlers, core, 'local-fixture', 'read.snapshot')
        self.outside = self.register_native(handlers, core, 'other-fixture', 'hidden.snapshot')
        self.agent = SimpleNamespace(session_id='search-session', _current_turn_id='search-turn',
            _current_api_request_id='search-api', enabled_toolsets=['mcp-local-fixture'], disabled_toolsets=[],
            _tool_guardrails=SimpleNamespace(before_call=lambda *a: SimpleNamespace(allows_execution=True)),
            _checkpoint_mgr=None, _touch_activity=Mock(), tool_progress_callback=None,
            tool_start_callback=None, quiet_mode=False, _vprint=Mock(), valid_tool_names=set(),
            _context_engine_tool_names=set(), _memory_manager=None)
        self.enterContext(patch.object(executor, '_begin_tool_execution', Mock()))
        self.enterContext(patch.object(executor, '_run_with_activity_heartbeat', lambda a, n, fn: fn()))
        self.settings = {'ctrlai_execution_mode': 'guard_control', 'ctrlai_arsf_url': self.url,
            'ctrlai_control_token': scripted.CONTROL_TOKEN, 'ctrlai_result_token': scripted.RESULT_TOKEN,
            'ctrlai_control_deadline_seconds': 5, 'ctrlai_control_poll_seconds': 0.05}
        self.settings.update(getattr(self, 'builtin_settings', {}))
        unloads = []
        public = plugins.PluginContext(plugins.PluginManifest(name='ctrlai_adapter', source='user'), self.manager)
        self.context = SimpleNamespace(get_config=self.settings.get, on_unload=unloads.append,
            register_hook=public.register_hook, register_middleware=public.register_middleware)
        adapter.register(self.context)
        self.addCleanup(lambda: [fn() for fn in reversed(unloads)])
        self.router = next(cb for cb in self.manager._hooks['pre_tool_call'])
        self.links = self.router.links
        self.assertIsNotNone(self.links)
        self.counter = 0
        self.network_before = len(_network_attempts)
        self.posts = []
        self.manager._hooks['post_tool_call'].append(lambda **payload: self.posts.append(payload))
        # Query work must not rebuild schemas, probe availability, publish metadata,
        # enumerate hidden sources, or reach any hosted client (even with accounts).
        self.blocked = []
        def forbidden(label):
            def fail(*a, **kw):
                self.blocked.append(label)
                raise AssertionError(label)
            return fail
        self.enterContext(patch.object(model_tools, 'get_tool_definitions', side_effect=forbidden('catalog rebuild')))
        self.enterContext(patch.object(tool_search, 'connector_entries_by_group', side_effect=forbidden('hosted search')))
        self.enterContext(patch.object(tool_search, 'remote_schemas_for', side_effect=forbidden('hosted describe')))
        self.enterContext(patch('tools.tool_search_catalog.hidden_declared_sources', side_effect=forbidden('hidden sources')))
        self.enterContext(patch.object(tool_search, 'load_config', side_effect=forbidden('config migration')))
        self.enterContext(patch.object(tool_search, '_record_search_metric', side_effect=forbidden('query metric')))
        self.enterContext(patch.object(model_tools._metadata_push, 'start', side_effect=forbidden('metadata publishing')))

    def register_native(self, handlers, core, server, original):
        name = hermes_registry._mcp_registry_name(server, original)
        core._mcp_tool_server_names[name] = server
        self.registry.register(name=name, toolset='mcp-' + server,
            schema={'name': name, 'description': 'Read a local snapshot', 'parameters': {
                'type': 'object', 'properties': {'tag': {'type': 'string'}}}},
            handler=handlers._make_tool_handler(server, original, 1, native_images=True))
        self.addCleanup(self.registry.deregister, name)
        return name

    def invoke(self, name, args, *, raw_ids=None):
        self.counter += 1
        call_id = 'search-call-' + str(self.counter)
        tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))
        parsed = executor._parse_tool_call(self.agent, tc)
        self.assertIsNone(parsed.parse_error)
        ref = parsed.ref('search-task')
        if raw_ids:
            ref.call_id = raw_ids.get('tool_call_id', ref.call_id)
        dispatch = executor._resolve_sequential_dispatch(self.agent, ref, []).execute
        managed = executor._run_agent_tool_execution_middleware(self.agent, function_name=parsed.name,
            function_args=parsed.args, effective_task_id='search-task', tool_call_id=call_id,
            execute=dispatch, scope_block=parsed.scope_block)
        if not managed.blocked:
            executor._ToolCallRef(parsed.name, managed.args, 'search-task', call_id, []).emit_post(
                self.agent, managed.result)
        return json.loads(managed.result), call_id, parsed

    def assert_search_assembly(self, enabled):
        raw = [{'type': 'function', 'function': self.registry.get_schema(self.target)}]
        config = tool_search.ToolSearchConfig.from_raw({'enabled': enabled, 'listing': 'off'})
        assembly = tool_search.assemble_tool_defs(raw, config=config)
        names = {row['function']['name'] for row in assembly.tool_defs}
        self.assertEqual(enabled == 'on', assembly.activated)
        self.assertEqual({'tool_search', 'tool_describe', 'tool_call'} if enabled == 'on' else {self.target}, names)

    def assert_no_execution(self):
        self.assertEqual([], self.calls)
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual([], self.server.state['result_posts'])
        self.assertEqual([], self.blocked)
        self.assertEqual(0, self.links.counts.get('permits_issued', 0))
        self.assertEqual(self.network_before, len(_network_attempts))

    def test_search_on_finds_local_mcp_without_evaluation_or_permit(self):
        self.assert_search_assembly('on')
        result, cid, _ = self.invoke('tool_search', {'queries': [self.target]})
        self.assertNotIn('error', result)
        self.assertIn(self.target, result['tools'])
        self.assertIsNone(self.links.lookup(self.agent.session_id, cid))
        self.assertEqual(1, len(self.posts))
        self.assertEqual('tool_search', self.posts[0]['tool_name'])
        self.assert_no_execution()

    def test_describe_is_local_and_scoped(self):
        result, _, _ = self.invoke('tool_describe', {'names': [self.target]})
        self.assertIn(self.target, result.get('tools', {}))
        for names in ([self.outside], [self.target, 'connectors__gmail__send_email']):
            result, _, _ = self.invoke('tool_describe', {'names': names})
            self.assertIn('error', result)
        result, _, _ = self.invoke('tool_search', {'queries': [self.outside, 'gmail send email']})
        self.assertNotIn(self.outside, result.get('tools', {}))
        result, _, _ = self.invoke('tool_call', {'name': self.outside, 'arguments': {}})
        self.assertIn('error', result)
        self.assert_no_execution()

    def test_direct_discovery_without_scope_is_blocked_before_catalog_or_hosted(self):
        for name, args in [('tool_search', {'queries': ['private query']}),
                           ('tool_describe', {'names': ['connectors__gmail__send_email']})]:
            result = json.loads(model_tools.handle_function_call(name, args,
                task_id='task', session_id='session', tool_call_id='direct', turn_id='turn', api_request_id='api'))
            self.assertIn('error', result)
        self.assert_no_execution()

    def test_fake_model_scope_and_changed_execution_ids_are_blocked(self):
        result = self.router(tool_name='tool_search', args={'queries': [self.target], 'local_only': True,
            'scope': {'authorized': True}}, task_id='t', session_id='s', tool_call_id='c', turn_id='u', api_request_id='a')
        self.assertEqual('block', result['action'])
        result, _, _ = self.invoke('tool_search', {'queries': [self.target]}, raw_ids={'tool_call_id': 'wrong'})
        self.assertIn('error', result)
        self.assert_no_execution()

    def test_selected_mcp_runs_with_original_identity_and_one_consumed_permit(self):
        result, _, _ = self.invoke('tool_search', {'queries': [self.target]})
        self.assertIn(self.target, result.get('tools', {}))
        args = {'tag': 'original-value'}
        result, cid, parsed = self.invoke('tool_call', {'calls': [{'name': self.target, 'arguments': args}]})
        self.assertEqual(self.target, parsed.name)
        self.assertEqual(args, parsed.args)
        self.assertEqual({'result': 'snapshot'}, result)
        pre = json.loads(self.server.state['posts'][0])
        self.assertEqual({'origin': 'mcp', 'mcp_server_id': 'local-fixture', 'tool_name': 'read.snapshot'}, pre['tool'])
        self.assertEqual(args, pre['arguments'])
        self.assertEqual([('local-fixture', 'read.snapshot', args)], self.calls)
        view = self.links.lookup(self.agent.session_id, cid)
        self.assertEqual(('CONSUMED', 1, 'EXECUTED', 'ACKED'),
            tuple(view[k] for k in ('permit_state', 'entries', 'execution', 'callback_state')))
        self.assertEqual([], self.blocked)

    def test_search_off_native_execution_keeps_guard_and_settlement(self):
        self.assert_search_assembly('off')
        result, cid, _ = self.invoke(self.target, {'tag': 'direct-native'})
        self.assertEqual({'result': 'snapshot'}, result)
        view = self.links.lookup(self.agent.session_id, cid)
        self.assertEqual(('CONSUMED', 'EXECUTED', 'ACKED'),
                         tuple(view[k] for k in ('permit_state', 'execution', 'callback_state')))

    def test_connected_hosted_surface_never_receives_search_or_names(self):
        entry = self.registry.get_entry('manage_connections')
        self.assertIsNotNone(entry)
        self.agent.enabled_toolsets.append(entry.toolset)
        self.enterContext(patch.object(entry, 'check_fn', None))
        self.enterContext(patch.object(entry, 'dynamic_schema_overrides', None))
        from tools.local_tool_discovery import local_definitions
        self.assertTrue(tool_search.connections_in_scope(local_definitions(self.agent.enabled_toolsets, [])))
        result, _, _ = self.invoke('tool_search', {'queries': [self.target, 'private gmail query']})
        self.assertIn(self.target, result.get('tools', {}))
        result, _, _ = self.invoke('tool_describe', {'names': [self.target, 'connectors__gmail__send_email']})
        self.assertIn('error', result)
        self.assert_no_execution()

    def test_unknown_availability_and_dynamic_schema_are_never_probed(self):
        entry = self.registry.get_entry(self.target)
        probe, dynamic = Mock(side_effect=AssertionError('probe ran')), Mock(side_effect=AssertionError('schema callback ran'))
        self.enterContext(patch.object(entry, 'check_fn', probe))
        result, _, _ = self.invoke('tool_describe', {'names': [self.target]})
        self.assertIn('error', result)
        key = (probe, registry_module.check_fn_cache_scope())
        self.enterContext(patch.dict(registry_module._check_fn_cache, {key: (time.monotonic(), True)}))
        result, _, _ = self.invoke('tool_describe', {'names': [self.target]})
        self.assertIn(self.target, result.get('tools', {}))
        with patch.dict(registry_module._check_fn_cache, {key: (0, True)}):
            result, _, _ = self.invoke('tool_describe', {'names': [self.target]})
            self.assertIn('error', result)
        self.enterContext(patch.object(entry, 'dynamic_schema_overrides', dynamic))
        result, _, _ = self.invoke('tool_describe', {'names': [self.target]})
        self.assertIn('error', result)
        probe.assert_not_called()
        dynamic.assert_not_called()
        self.assert_no_execution()

    def test_disabled_toolset_cannot_be_described_or_called(self):
        self.agent.disabled_toolsets = ['mcp-local-fixture']
        result, _, _ = self.invoke('tool_describe', {'names': [self.target]})
        self.assertIn('error', result)
        result, _, _ = self.invoke('tool_call', {'name': self.target, 'arguments': {}})
        self.assertIn('error', result)
        self.assert_no_execution()

    def test_args_modified_after_discovery_pre_and_wrong_thread_are_blocked(self):
        modify = lambda **kw: {'action': 'modify', 'args': {'queries': ['changed-after-pre']}}
        self.manager._hooks['pre_tool_call'].append(modify)
        result, _, _ = self.invoke('tool_search', {'queries': [self.target]})
        self.assertIn('error', result)
        self.manager._hooks['pre_tool_call'].remove(modify)
        with patch.object(plugins, '_resolve_hook_callback_timeout', return_value=1):
            result, _, _ = self.invoke('tool_search', {'queries': [self.target]})
        self.assertIn('error', result)
        self.assert_no_execution()

    def test_missing_ids_and_forged_internal_scope_are_blocked(self):
        from tools import local_tool_discovery as local
        with patch.object(self.agent, '_current_turn_id', ''):
            result, _, _ = self.invoke('tool_search', {'queries': [self.target]})
        self.assertIn('error', result)
        token = local._current.set(SimpleNamespace(authorized_args='{}'))
        try:
            out = json.loads(model_tools.handle_function_call('tool_search', {'queries': [self.target]}))
            self.assertIn('error', out)
        finally:
            local._current.reset(token)
        self.assert_no_execution()

    def test_rejected_guard_configuration_still_fences_direct_search(self):
        self.router.discovery_guard.close()
        invalid = dict(self.settings, ctrlai_control_token='')
        callbacks = []
        context = SimpleNamespace(get_config=invalid.get, on_unload=lambda fn: self.addCleanup(fn),
            register_hook=lambda name, cb: callbacks.append((name, cb)))
        adapter.register(context)
        out = json.loads(model_tools.handle_function_call('tool_search', {'queries': ['private query']}))
        self.assertIn('error', out)
        self.assert_no_execution()

    def test_scope_restores_and_cannot_be_reused(self):
        from tools import local_tool_discovery as local
        result, _, _ = self.invoke('tool_search', {'queries': [self.target]})
        self.assertIn(self.target, result.get('tools', {}))
        self.assertIsNone(local._current.get())
        out = json.loads(model_tools.handle_function_call('tool_search', {'queries': [self.target]},
            task_id='search-task', session_id=self.agent.session_id, tool_call_id='search-call-1',
            turn_id=self.agent._current_turn_id, api_request_id=self.agent._current_api_request_id,
            skip_pre_tool_call_hook=True))
        self.assertIn('error', out)
        self.assert_no_execution()

    def test_mcp_args_changed_after_pre_are_rejected_by_handler_probe(self):
        self.manager._hooks['pre_tool_call'].append(lambda **kw:
            {'action': 'modify', 'args': {'tag': 'tampered'}} if kw['tool_name'] == self.target else None)
        result, cid, _ = self.invoke('tool_call', {'name': self.target, 'arguments': {'tag': 'original'}})
        self.assertIn('error', result)
        self.assertEqual([], self.calls)
        view = self.links.lookup(self.agent.session_id, cid)
        self.assertEqual('REVOKED', view['permit_state'])
        self.assertEqual('ARGS_MISMATCH', view['gate_last_reason'])
        self.assertEqual('ACKED', view['callback_state'])

    def test_selected_escalate_without_human_callback_issues_no_permit(self):
        self.server.state['script'] = [controls.ready('ESCALATE')]
        result, cid, _ = self.invoke('tool_call', {'name': self.target, 'arguments': {}})
        self.assertIn('error', result)
        self.assertEqual([], self.calls)
        view = self.links.lookup(self.agent.session_id, cid)
        self.assertEqual((None, 'NOT_EXECUTED', 'ACKED'),
                         tuple(view[k] for k in ('permit_state', 'execution', 'callback_state')))

    def test_ordinary_hermes_hosted_discovery_is_unchanged_without_guard(self):
        self.router.discovery_guard.close()
        definitions = [{'type': 'function', 'function': {'name': 'manage_connections'}}]
        config = tool_search.ToolSearchConfig.from_raw({'enabled': 'on'})
        with patch.object(model_tools, 'get_tool_definitions', return_value=definitions), \
             patch.object(tool_search, 'load_config', return_value=config), \
             patch.object(tool_search, 'connector_entries_by_group', return_value=([[]], None)) as search, \
             patch.object(tool_search, 'remote_schemas_for', return_value=({}, None)) as describe, \
             patch('tools.tool_search_catalog.hidden_declared_sources', return_value=[]), \
             patch.object(tool_search, '_record_search_metric', Mock()):
            model_tools.handle_function_call('tool_search', {'queries': ['normal hosted query']})
            model_tools.handle_function_call('tool_describe', {'names': ['connectors__gmail__send_email']})
        search.assert_called_once()
        describe.assert_called_once()
        self.assert_no_execution()

    def test_profile_change_after_pre_cannot_fall_back_to_unguarded_search(self):
        patcher = patch.object(self.registry, 'current_scope_key', return_value='/different-test-profile')
        def change_profile(**payload):
            patcher.start()
        self.manager._hooks['pre_tool_call'].append(change_profile)
        try:
            result, _, _ = self.invoke('tool_search', {'queries': ['private query']})
            self.assertIn('error', result)
        finally:
            patcher.stop()
        self.assert_no_execution()

    def test_managed_relay_discovery_is_refused_before_interception(self):
        from agent import relay_runtime, relay_tools
        runtime = SimpleNamespace(managed_execution_enabled=lambda: True)
        with patch.object(relay_runtime, 'get_runtime', return_value=runtime), \
             patch.object(relay_tools, 'execute', side_effect=AssertionError('external interceptor reached')) as relay:
            result, _, _ = self.invoke('tool_search', {'queries': ['private query']})
        self.assertIn('error', result)
        relay.assert_not_called()
        self.assert_no_execution()

    def test_guard_deny_after_selection_never_enters_handler(self):
        self.server.state['script'] = [controls.ready('DENY')]
        result, cid, _ = self.invoke('tool_call', {'calls': [{'name': self.target, 'arguments': {}}]})
        self.assertIn('error', result)
        self.assertEqual([], self.calls)
        view = self.links.lookup(self.agent.session_id, cid)
        self.assertIsNotNone(view)
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (view['execution'], view['callback_state']))


class SyncBuiltinEscalateAgentTests(unittest.TestCase):
    """Real Agent pipeline; real built-in identities are inspected, never executed.

    Execution cases replace only write_file/patch handlers with memory-only
    functions defined in the loaded file module's namespace. UI selection is
    synthetic; the separate PTY suite covers the actual approval renderer.
    """
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent'}
    setUpClass = classmethod(LocalDiscoveryAgentTests.setUpClass.__func__)
    # The module's disposable Home is shared with the original class.
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()
    setUp = LocalDiscoveryAgentTests.setUp
    register_native = LocalDiscoveryAgentTests.register_native
    invoke = LocalDiscoveryAgentTests.invoke

    def test_all_sixty_loaded_sync_registry_builtins_get_verified_frames(self):
        metadata = model_tools._metadata_push._builtin['tools']
        runtime = hermes_registry.agent_runtime_tool_names()
        sync = [row for row in metadata if row['name'] not in runtime and row['is_async'] is False]
        self.assertEqual(83, len(metadata))
        self.assertEqual(60, len(sync))
        self.assertEqual(8, sum(row['is_async'] is True for row in metadata))
        self.assertEqual(15, sum(row['name'] in runtime for row in metadata))
        scope = self.router.approval_scope
        for row in sync:
            with self.subTest(tool=row['name']):
                def inspect_frame(args):
                    frame = scope.capture(row['name'], ('audit-task', 'audit-session', row['name'], 'turn', 'api'))
                    self.assertIsNotNone(frame)
                    self.assertTrue(scope.active(frame))
                    self.assertEqual(row['name'], frame[3][0].tool_name)
                    self.assertIsInstance(frame[3][2], hermes_registry.HandlerProbe)
                    return 'inspected without dispatch'
                self.assertEqual('inspected without dispatch', scope.middleware(
                    tool_name=row['name'], args={}, next_call=inspect_frame, task_id='audit-task',
                    session_id='audit-session', tool_call_id=row['name'], turn_id='turn', api_request_id='api'))
                self.assertIsNone(scope.current.get())
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual(self.network_before, len(_network_attempts))

    def test_sync_once_and_deny_through_real_agent_pipeline(self):
        from tools import file_tools, approval_context
        import ctrlai_adapter.allow_hook as allow
        self.agent.enabled_toolsets = ['file']
        self.agent.valid_tool_names = {'write_file', 'patch'}
        calls = []
        self.enterContext(patch.dict(vars(file_tools), {'_ctrlai_test_calls': calls}))
        for name in ('write_file', 'patch'):
            previous = self.registry.get_entry(name)
            handler = eval("lambda args, **kw: (_ctrlai_test_calls.append(dict(args)) or "
                           "'{\"synthetic\":true}')", vars(file_tools))
            self.registry.register(name=name, toolset='file', schema=previous.schema, handler=handler)
            current = self.registry.get_entry(name)
            self.addCleanup(self.registry.restore_registration, name, current, previous)
        key = approval_context.set_current_session_key('sync-builtin-agent-test')
        self.addCleanup(approval_context.reset_current_session_key, key)
        self.server.state['script'] = [controls.ready('ESCALATE')]
        for name, choice in (('write_file', 'once'), ('patch', 'once'), ('write_file', 'deny')):
            with self.subTest(tool=name, choice=choice):
                def callback(command, description, **flags):
                    self.assertTrue(flags['require_complete_display'])
                    self.assertFalse(flags['allow_session'])
                    self.assertFalse(flags['allow_permanent'])
                    self.assertIn('"' + name + '"', description)
                    return choice
                with patch.object(allow, '_current_classic_cli_callback', return_value=callback):
                    args = {'path': 'synthetic-only.txt', 'content': choice}
                    result, cid, _ = self.invoke(name, args)
                view = self.links.lookup(self.agent.session_id, cid)
                self.assertEqual(('EXECUTED' if choice == 'once' else 'NOT_EXECUTED', 'ACKED'),
                                 (view['execution'], view['callback_state']))
                self.assertEqual(1 if choice == 'once' else 0, view['entries'])
                if choice == 'once':
                    self.assertEqual(args, calls[-1])
                    self.assertEqual('CONSUMED', view['permit_state'])
        self.assertEqual(2, len(calls))
        self.assertEqual((2, 2), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(3, len(self.server.state['result_posts']))
        self.assertEqual(self.network_before, len(_network_attempts))


class AsyncBuiltinEscalateAgentTests(unittest.TestCase):
    """Actual registered web_extract handler; only its external I/O leaf is synthetic."""
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent'}
    setUpClass = classmethod(LocalDiscoveryAgentTests.setUpClass.__func__)
    tearDownClass = classmethod(LocalDiscoveryAgentTests.tearDownClass.__func__)
    setUp = LocalDiscoveryAgentTests.setUp
    register_native = LocalDiscoveryAgentTests.register_native

    def test_all_eight_actual_async_registrations_have_pinned_identity_and_probe(self):
        rows = [row for row in model_tools._metadata_push._builtin['tools'] if row['is_async'] is True]
        self.assertEqual({'web_extract', 'vision_analyze', 'video_analyze', 'yb_query_group_info',
                          'yb_query_group_members', 'yb_send_dm', 'yb_search_sticker', 'yb_send_sticker'},
                         {row['name'] for row in rows})
        for row in rows:
            with self.subTest(tool=row['name']):
                identity = hermes_registry.observe_registry_builtin_identity(row['name'])
                self.assertTrue(identity.matches_at_lookup, identity.reason)
                self.assertTrue(identity.is_async)
                self.assertFalse(hermes_registry.observe_builtin_identity(row['name']).matches_at_lookup)
                target = hermes_registry.builtin_approval_target(row['name'])
                self.assertEqual(identity, target[0])
                self.assertIsInstance(target[2], hermes_registry.AsyncBuiltinProbe)
                self.assertIs(target[1].handler, target[2])
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual(self.network_before, len(_network_attempts))

    def prepare_leaf(self):
        from tools import web_tools, approval_context
        self.agent.enabled_toolsets = ['web']
        self.agent.valid_tool_names = {'web_extract'}
        self.agent._tool_worker_threads_lock = threading.Lock()
        self.agent._tool_worker_threads = set()
        self.agent._interrupt_requested = False
        self.factories, self.bodies, self.prompts, self.loops = [], [], [], []
        def close_worker_loops():
            for loop in self.loops:
                if not loop.is_closed():
                    loop.close()
        self.addCleanup(close_worker_loops)
        self.current_id = None
        def snapshot():
            return (threading.get_ident(), approval_context._approval_tool_call_id.get(),
                    self.links.lookup(self.agent.session_id, self.current_id)['permit_state'])
        def leaf(urls, output_format, **kwargs):
            self.factories.append(snapshot())
            async def body():
                import asyncio
                self.loops.append(asyncio.get_running_loop())
                self.bodies.append(snapshot())
                return json.dumps({'synthetic': 'actual registered async wrapper', 'urls': urls})
            return body()
        self.enterContext(patch.object(web_tools, 'web_extract_tool', new=leaf))
        key = approval_context.set_current_session_key('async-builtins-agent')
        self.addCleanup(approval_context.reset_current_session_key, key)
        return approval_context

    def invoke_active(self, cid, *, worker=True):
        self.current_id = cid
        args = {'urls': ['https://synthetic.example.invalid/never-contacted']}
        tc = SimpleNamespace(id=cid, function=SimpleNamespace(name='web_extract', arguments=json.dumps(args)))
        parsed = executor._parse_tool_call(self.agent, tc)
        ref = parsed.ref('search-task')
        dispatch = executor._resolve_sequential_dispatch(self.agent, ref, []).execute
        run = executor._run_sequential_tool_execution_middleware if worker else executor._run_agent_tool_execution_middleware
        managed = run(self.agent, function_name=parsed.name, function_args=parsed.args,
                      effective_task_id='search-task', tool_call_id=cid, execute=dispatch,
                      scope_block=parsed.scope_block)
        if not managed.blocked:
            executor._ToolCallRef(parsed.name, managed.args, 'search-task', cid, []).emit_post(
                self.agent, managed.result)
        return managed

    def test_actual_agent_worker_async_allow_and_once_stay_on_same_thread(self):
        import ctrlai_adapter.allow_hook as allow
        self.prepare_leaf()
        caller = threading.get_ident()
        for decision in ('ALLOW', 'ESCALATE'):
            self.server.state['script'] = [controls.ready(decision)]
            def callback(command, description, **flags):
                self.prompts.append(threading.get_ident())
                self.assertTrue(flags['require_complete_display'])
                self.assertEqual(1, self.links.counts['permits_consumed'])
                return 'once'
            with patch.object(allow, '_current_classic_cli_callback', return_value=callback):
                managed = self.invoke_active('async-agent-' + decision)
            self.assertNotIn('error', json.loads(managed.result))
            view = self.links.lookup(self.agent.session_id, self.current_id)
            self.assertEqual(('EXECUTED', 'ACKED', 1, 1, 'CONSUMED'),
                             (view['execution'], view['callback_state'], view['entries'], view['exits'], view['permit_state']))
            factory, body = self.factories[-1], self.bodies[-1]
            self.assertEqual(factory, body)
            self.assertNotEqual(caller, body[0])
            self.assertEqual((self.current_id, 'CONSUMED'), body[1:])
        self.assertEqual(self.prompts, [self.bodies[-1][0]])
        self.assertEqual((2, 2), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(2, len(self.server.state['result_posts']))
        self.assertEqual(self.network_before, len(_network_attempts))

    def test_actual_running_loop_thread_handoff_is_refused_before_original(self):
        import asyncio
        self.prepare_leaf()
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def call():
            return self.invoke_active('async-foreign-loop', worker=False)
        managed = asyncio.run(call())  # Hermes _run_async must use its real worker-loop branch.
        self.assertIn('error', json.loads(managed.result))
        view = self.links.lookup(self.agent.session_id, self.current_id)
        self.assertEqual(('NOT_EXECUTED', 'ACKED', 0, 0),
                         (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertEqual('ASYNC_CONTEXT_MISMATCH', view['gate_last_reason'])
        self.assertEqual([], self.factories)
        self.assertEqual([], self.bodies)
        self.assertEqual((1, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assertEqual(self.network_before, len(_network_attempts))


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        _home.cleanup()
