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
        self.unloads = unloads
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

    def test_actual_running_loop_thread_handoff_allows_the_original_once(self):
        import asyncio
        self.prepare_leaf()
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def call():
            return self.invoke_active('async-foreign-loop', worker=False)
        managed = asyncio.run(call())  # Hermes _run_async must use its real worker-loop branch.
        self.assertNotIn('error', json.loads(managed.result))
        view = self.links.lookup(self.agent.session_id, self.current_id)
        self.assertEqual(('EXECUTED', 'ACKED', 1, 1),
                         (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertIsNone(view['gate_last_reason'])
        self.assertEqual(self.factories, self.bodies)
        self.assertEqual(1, len(self.bodies))
        self.assertNotEqual(threading.get_ident(), self.bodies[0][0])
        self.assertEqual((1, 1), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assertEqual(self.network_before, len(_network_attempts))


class HostAsyncHandoffAgentTests(unittest.TestCase):
    """Real Host submission/Task path with barriers; synthetic external I/O only."""
    builtin_settings = AsyncBuiltinEscalateAgentTests.builtin_settings
    setUpClass = classmethod(LocalDiscoveryAgentTests.setUpClass.__func__)
    tearDownClass = classmethod(LocalDiscoveryAgentTests.tearDownClass.__func__)
    register_native = LocalDiscoveryAgentTests.register_native
    prepare_leaf = AsyncBuiltinEscalateAgentTests.prepare_leaf
    invoke_active = AsyncBuiltinEscalateAgentTests.invoke_active

    def setUp(self):
        import asyncio
        import ctrlai_adapter.allow_hook as allow
        LocalDiscoveryAgentTests.setUp(self)
        self.prepare_leaf()
        self.choice, self.prompts = 'once', []
        self.enterContext(patch.object(allow, '_current_classic_cli_callback', return_value=self.approve))
        self.entry = self.registry.get_entry('web_extract')
        self.original = hermes_registry._probe_original(self.entry.handler)
        self.addCleanup(lambda: self.registry.register(name='web_extract', toolset='web',
            schema=self.entry.schema, handler=self.original, is_async=True))
        self.started, self.release = threading.Event(), threading.Event()
        self.job = self.record = None
        self.controller_errors = []
        self.bind_real = self.links.bind_async_handoff
        self.worker_action = None
        def barrier(job, record):
            self.job, self.record = job, record
            self.started.set()
            if not self.release.wait(10):
                raise RuntimeError('test worker barrier timed out')
            result = self.bind_real(job, record)
            if self.worker_action is not None:
                self.worker_action(job, record)
            return result
        self.enterContext(patch.object(self.links, 'bind_async_handoff', side_effect=barrier))
        self.asyncio = asyncio

    def approve(self, command, description, **flags):
        self.prompts.append(threading.get_ident())
        self.assertTrue(flags['require_complete_display'])
        self.assertEqual(0, self.links.counts['permits_consumed'])
        return self.choice

    def invoke(self, *, decision='ALLOW', action=None):
        self.server.state['script'] = [controls.ready(decision)]
        def controller():
            try:
                if not self.started.wait(5):
                    raise AssertionError('Host worker did not reach barrier')
                self.assertEqual('ISSUED', self.record.permit_state)
                self.assertEqual([], self.factories)
                self.assertEqual([], self.bodies)
                if action is not None:
                    action(self.job, self.record)
            except BaseException as error:
                self.controller_errors.append(error)
            finally:
                self.release.set()
        thread = None
        if decision != 'ESCALATE' or self.choice == 'once':
            thread = threading.Thread(target=controller)
            thread.start()
        async def call():
            return self.invoke_active('host-case', worker=False)
        try:
            result = self.asyncio.run(call())
        finally:
            self.release.set()
            if thread is not None:
                thread.join(10)
                self.assertFalse(thread.is_alive())
        if self.controller_errors:
            raise self.controller_errors[0]
        return result

    def assert_execution(self, count, *, issued=1):
        view = self.links.lookup(self.agent.session_id, 'host-case')
        self.assertEqual(('EXECUTED' if count else 'NOT_EXECUTED', 'ACKED', count, count),
            (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertEqual((issued, count),
            (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(count, len(self.factories))
        self.assertEqual(count, len(self.bodies))
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assertEqual(view['execution'], json.loads(self.server.state['result_posts'][0][1])['execution'])
        self.assertEqual({}, model_tools._async_handoff_jobs)
        self.assertEqual(self.network_before, len(_network_attempts))
        return view

    def test_allow_real_host_worker(self):
        self.invoke()
        self.assert_execution(1)
        self.assertIsNot(self.job.parent, self.job.worker)
        self.assertEqual(self.job.worker.ident, self.bodies[0][0])
        self.assertEqual('CONSUMED', self.bodies[0][2])

    def test_escalate_once_real_host_worker(self):
        self.invoke(decision='ESCALATE')
        self.assert_execution(1)
        self.assertEqual([self.job.parent.ident], self.prompts)
        self.assertEqual('once', self.links.lookup(self.agent.session_id, 'host-case')['user_decision'])

    def test_escalate_deny_never_submits(self):
        self.choice = 'deny'
        self.invoke(decision='ESCALATE')
        self.assert_execution(0, issued=0)
        self.assertIsNone(self.job)

    def test_deadline_before_worker_start(self):
        def expire(job, record):
            self.links._clock = lambda: record.permit_deadline_at + 1
        self.invoke(action=expire)
        self.assert_execution(0)

    def test_post_cancelled_before_worker_start(self):
        self.invoke(action=lambda j, r: self.links.on_post({'session_id': r.session_id,
            'tool_call_id': r.call_id, 'status': 'cancelled'}))
        self.assert_execution(0)

    def test_parent_interrupt_before_worker_start(self):
        from tools import interrupt
        def stop(job, record):
            interrupt.set_interrupt(True, job.parent.ident)
            self.addCleanup(interrupt.set_interrupt, False, job.parent.ident)
        self.invoke(action=stop)
        self.assert_execution(0)

    def test_frame_closed_before_worker_start(self):
        def close(job, record):
            scope, frame = record.permit_binding
            self.links.close_async_frame(scope, frame)
        self.invoke(action=close)
        self.assert_execution(0)

    def test_unload_before_worker_start(self):
        def unload(job, record):
            for fn in reversed(self.unloads):
                fn()
        self.invoke(action=unload)
        self.assertEqual([], self.factories)
        self.assertEqual([], self.bodies)
        self.assertEqual((1, 0),
            (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(1, self.links.counts['unsent_at_unload'])
        self.assertEqual([], self.server.state['result_posts'])
        self.assertEqual({}, model_tools._async_handoff_jobs)

    def test_id_change_inside_the_exact_host_task_is_refused(self):
        from tools import approval_context
        def change(job, record):
            job.task.get_context().run(approval_context.set_current_observability_context,
                session_id=record.session_id, tool_call_id='other-call')
        self.invoke(action=change)
        self.assert_execution(0)

    def test_wrong_coroutine_is_refused_even_on_the_bound_host_worker(self):
        def replace(job, record):
            async def wrong():
                return 'not the prepared coroutine'
            foreign = wrong()
            self.addCleanup(foreign.close)
            # Keep the real Task unchanged; only the claimed submission changes.
            job.coroutine = foreign
        self.invoke(action=replace)
        self.assert_execution(0)

    def test_duplicate_worker_binding_cannot_execute_twice(self):
        def duplicate(job, record):
            self.bind_real(job, record)
        self.worker_action = duplicate
        self.invoke()
        self.assert_execution(0)

    def test_exception_after_entry_remains_executed(self):
        from tools import web_tools
        def fail(*args, **kwargs):
            self.factories.append(('entered',))
            async def body():
                self.bodies.append(('entered',))
                raise RuntimeError('synthetic handler exception')
            return body()
        with patch.object(web_tools, 'web_extract_tool', new=fail):
            self.invoke()
        self.assertEqual('raise', self.assert_execution(1)['exit_kind'])

    def test_task_cancel_after_entry_remains_executed(self):
        from tools import web_tools
        def cancel(*args, **kwargs):
            self.factories.append(('entered',))
            async def body():
                self.bodies.append(('entered',))
                raise self.asyncio.CancelledError()
            return body()
        with patch.object(web_tools, 'web_extract_tool', new=cancel):
            with self.assertRaises(self.asyncio.CancelledError):
                self.invoke()
        self.links.on_post({'session_id': self.agent.session_id, 'tool_call_id': 'host-case', 'status': 'cancelled'})
        self.assertEqual('raise', self.assert_execution(1)['exit_kind'])

    def test_mutation_before_host_submission_is_refused(self):
        real_prepare = model_tools._prepare_async_handoff
        def mutate(coro):
            record = self.links._records[(self.agent.session_id, 'host-case')]
            record.async_call[2]['urls'].append('changed')
            return real_prepare(coro)
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def call():
            return self.invoke_active('host-case', worker=False)
        with patch.object(model_tools, '_prepare_async_handoff', side_effect=mutate):
            self.asyncio.run(call())
        self.assert_execution(0)
        self.assertIsNone(self.job)

    def test_submit_failure_revokes_unconsumed_permit(self):
        import concurrent.futures
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def call():
            return self.invoke_active('host-case', worker=False)
        with patch.object(concurrent.futures.ThreadPoolExecutor, 'submit', side_effect=RuntimeError('submit failed')):
            self.asyncio.run(call())
        self.assert_execution(0)

    def test_host_timeout_revokes_before_late_worker_release(self):
        import concurrent.futures
        real_result = concurrent.futures.Future.result
        def result(future, timeout=None):
            if timeout == 300:
                self.assertTrue(self.started.wait(5))
                raise concurrent.futures.TimeoutError('synthetic Host timeout')
            return real_result(future, timeout=timeout)
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def call():
            return self.invoke_active('host-case', worker=False)
        try:
            with patch.object(concurrent.futures.Future, 'result', new=result):
                self.asyncio.run(call())
            self.assert_execution(0)
        finally:
            self.release.set()
            if self.job is not None:
                self.job.worker.join(5)
        self.assertEqual([], self.bodies)

    def test_duplicate_coroutine_after_consumption_cannot_enter(self):
        run = model_tools._run_async
        def duplicate(coro):
            record = self.links._records[(self.agent.session_id, 'host-case')]
            another = self.entry.handler(record.async_call[2])
            result = run(coro)
            with self.assertRaises(hermes_registry.ExecutionNotPermitted):
                run(another)
            with self.assertRaises(RuntimeError):
                run(coro)  # The exact completed coroutine cannot be reused either.
            return result
        with patch.object(model_tools, '_run_async', side_effect=duplicate):
            self.invoke()
        self.assert_execution(1)

    def test_foreign_worker_cannot_claim_an_existing_host_job(self):
        from ctrlai_adapter.guard_loop import PermitRefused
        def claim(job, record):
            with self.assertRaises(PermitRefused):
                self.bind_real(job, record)  # Controller thread, not the Host worker.
        self.invoke(action=claim)
        self.assert_execution(0)

    def test_task_cancelled_before_first_step_never_consumes(self):
        self.worker_action = lambda job, record: job.task.cancel()
        with self.assertRaises(self.asyncio.CancelledError):
            self.invoke()
        self.links.on_post({'session_id': self.agent.session_id, 'tool_call_id': 'host-case', 'status': 'cancelled'})
        self.assert_execution(0)

    def test_external_task_cancellation_after_entry_retains_execution(self):
        from tools import web_tools
        entered, errors = threading.Event(), []
        def leaf(*args, **kwargs):
            self.factories.append(('entered',))
            async def body():
                self.bodies.append(('entered',))
                entered.set()
                await self.asyncio.Future()
            return body()
        def cancel():
            try:
                if not entered.wait(5):
                    raise AssertionError('original handler never entered')
                self.job.task.get_loop().call_soon_threadsafe(self.job.task.cancel)
            except BaseException as error:
                errors.append(error)
        thread = threading.Thread(target=cancel)
        thread.start()
        try:
            with patch.object(web_tools, 'web_extract_tool', new=leaf):
                with self.assertRaises(self.asyncio.CancelledError):
                    self.invoke()
        finally:
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual([], errors)
        self.links.on_post({'session_id': self.agent.session_id, 'tool_call_id': 'host-case', 'status': 'cancelled'})
        self.assertEqual('raise', self.assert_execution(1)['exit_kind'])

    def test_unmanaged_coroutine_preserves_host_behavior(self):
        async def ordinary():
            return threading.current_thread()
        async def run():
            return model_tools._run_async(ordinary())
        worker = self.asyncio.run(run())
        self.assertIsNot(threading.current_thread(), worker)
        self.assertEqual({}, model_tools._async_handoff_jobs)
        self.assertEqual((0, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))

    def run_untrusted(self, *, copied):
        import contextvars
        from tools import approval_context
        def foreign(coro):
            context = contextvars.copy_context() if copied else contextvars.Context()
            results, errors = [], []
            def run():
                if not copied:
                    approval_context.set_current_observability_context(
                        session_id=self.agent.session_id, tool_call_id='host-case')
                try:
                    results.append(self.asyncio.run(coro))
                except BaseException as error:
                    errors.append(error)
            thread = threading.Thread(target=lambda: context.run(run))
            thread.start(); thread.join(5)
            self.assertFalse(thread.is_alive())
            if errors:
                raise errors[0]
            return results[0]
        self.server.state['script'] = [controls.ready('ALLOW')]
        with patch.object(model_tools, '_run_async', side_effect=foreign):
            self.invoke_active('host-case', worker=False)
        self.assert_execution(0)

    def test_copied_context_without_host_submission_is_refused(self):
        self.run_untrusted(copied=True)

    def test_arbitrary_worker_reusing_call_ids_is_refused(self):
        self.run_untrusted(copied=False)


class AsyncHostCleanupObservations:
    """Observe real pools, Tasks and loops, including thread-local state at close."""
    def observe_host_cleanup(self):
        import asyncio
        import concurrent.futures
        self.pools, self.worker_loops, self.source_errors = [], [], []
        real_pool = concurrent.futures.ThreadPoolExecutor
        records = self.pools
        class ObservedPool(real_pool):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.shutdown_waits = []
                records.append(self)
            def shutdown(self, wait=True, **kwargs):
                self.shutdown_waits.append(wait)
                return super().shutdown(wait=wait, **kwargs)
        self.pool_type = ObservedPool
        self.enterContext(patch.object(concurrent.futures, 'ThreadPoolExecutor', ObservedPool))
        real_loop = asyncio.new_event_loop
        def loop_factory():
            loop = real_loop()
            state = {'loop': loop, 'tasks': [], 'requests': [], 'tls_at_close': 'not closed'}
            self.worker_loops.append(state)
            create_task, close, schedule = loop.create_task, loop.close, loop.call_soon_threadsafe
            def task(*args, **kwargs):
                result = create_task(*args, **kwargs)
                state['tasks'].append(result)
                return result
            def stop():
                state['tls_at_close'] = getattr(model_tools._async_handoff_worker, 'job', None)
                return close()
            def request(callback, *args, **kwargs):
                state['requests'].append(callback)
                return schedule(callback, *args, **kwargs)
            loop.create_task, loop.close, loop.call_soon_threadsafe = task, stop, request
            return loop
        self.enterContext(patch.object(asyncio, 'new_event_loop', side_effect=loop_factory))
        run = model_tools._run_async
        def source(coro):
            try:
                return run(coro)
            except BaseException as error:
                self.source_errors.append(error)
                raise
        self.enterContext(patch.object(model_tools, '_run_async', side_effect=source))

    def assert_host_cleanup(self):
        for pool in self.pools:
            self.assertTrue(pool._shutdown)
            self.assertEqual([False], pool.shutdown_waits)
            for thread in pool._threads:
                thread.join(5)
                self.assertFalse(thread.is_alive())
        for state in self.worker_loops:
            self.assertTrue(state['loop'].is_closed())
            self.assertIsNone(state['tls_at_close'])
            self.assertTrue(all(task.done() for task in state['tasks']))
        self.assertEqual({}, model_tools._async_handoff_jobs)


class HostAsyncHandoffCleanupTests(AsyncHostCleanupObservations, unittest.TestCase):
    builtin_settings = HostAsyncHandoffAgentTests.builtin_settings
    setUpClass = classmethod(LocalDiscoveryAgentTests.setUpClass.__func__)
    tearDownClass = classmethod(LocalDiscoveryAgentTests.tearDownClass.__func__)
    register_native = LocalDiscoveryAgentTests.register_native
    prepare_leaf = HostAsyncHandoffAgentTests.prepare_leaf
    invoke_active = HostAsyncHandoffAgentTests.invoke_active
    approve = HostAsyncHandoffAgentTests.approve
    invoke = HostAsyncHandoffAgentTests.invoke
    assert_execution = HostAsyncHandoffAgentTests.assert_execution

    def setUp(self):
        HostAsyncHandoffAgentTests.setUp(self)
        self.observe_host_cleanup()
        self.finalizations = []
        self.fail_reason = None
        self.finish_error = RuntimeError('injected finalizer failure')
        real_finish = self.links.finish_async_handoff
        def finish(job, record, reason):
            self.finalizations.append((job, reason))
            self.assertTrue(job.closed)
            self.assertNotIn(id(job), model_tools._async_handoff_jobs)
            if reason == self.fail_reason:
                raise self.finish_error
            return real_finish(job, record, reason)
        self.enterContext(patch.object(self.links, 'finish_async_handoff', side_effect=finish))

    def assert_finish_idempotent(self):
        before = dict(self.links.counts)
        calls = list(self.finalizations)
        for job, _ in calls:
            model_tools._finish_async_handoff(job, 'retry')
            model_tools._finish_async_handoff(job, 'retry again')
        self.assertEqual(calls, self.finalizations)
        self.assertEqual(before, self.links.counts)

    def direct(self):
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def call():
            return self.invoke_active('host-case', worker=False)
        return self.asyncio.run(call())

    def test_normal_result_and_real_cleanup(self):
        managed = self.invoke()
        self.assertNotIn('error', json.loads(managed.result))
        self.assert_execution(1)
        self.assert_host_cleanup()
        self.assertEqual(['worker_finished'], [reason for _, reason in self.finalizations])
        self.assert_finish_idempotent()

    def test_worker_finalizer_failure_still_cancels_pending_tasks_and_closes_loop(self):
        from tools import web_tools
        entered, cancelled = threading.Event(), threading.Event()
        pending_tasks = []
        def leaf(*args, **kwargs):
            self.factories.append(('entered',))
            async def background():
                entered.set()
                try:
                    await self.asyncio.Future()
                finally:
                    cancelled.set()
            async def body():
                self.bodies.append(('entered',))
                pending_tasks.append(self.asyncio.create_task(background()))
                await self.asyncio.sleep(0)
                return '{"synthetic":"finished"}'
            return body()
        self.fail_reason = 'worker_finished'
        with self.assertLogs('model_tools', level='ERROR') as logs:
            with patch.object(web_tools, 'web_extract_tool', new=leaf):
                managed = self.invoke()
        self.assertTrue(entered.is_set())
        self.assertTrue(cancelled.is_set())
        self.assertTrue(pending_tasks[0].cancelled())
        self.assertIs(self.source_errors[0], self.finish_error)
        self.assertIn('injected finalizer failure', managed.result)
        self.assertTrue(any('worker_finished' in line for line in logs.output))
        self.assertEqual('return', self.assert_execution(1)['exit_kind'])
        self.assert_host_cleanup()
        self.assert_finish_idempotent()
        # A fresh call must use its own permit, not the failed finalizer's job.
        stale = self.finalizations[0][0]
        self.fail_reason = None
        self.server.state['script'] = [controls.ready('ALLOW')]
        async def next_call():
            return self.invoke_active('after-finalizer-failure', worker=False)
        managed = self.asyncio.run(next_call())
        self.assertNotIn('error', json.loads(managed.result))
        view = self.links.lookup(self.agent.session_id, 'after-finalizer-failure')
        self.assertEqual(('EXECUTED', 'ACKED', 1, 1),
                         (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertIsNot(stale, self.job)
        self.assertEqual((2, 2), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual((2, 2), (len(self.factories), len(self.bodies)))
        self.assertEqual(2, len(self.server.state['result_posts']))
        self.assert_host_cleanup()
        self.assert_finish_idempotent()

    def test_callback_cancellation_after_normal_body_cannot_skip_cleanup(self):
        self.fail_reason = 'worker_finished'
        self.finish_error = self.asyncio.CancelledError('injected finalizer cancellation')
        with self.assertLogs('model_tools', level='ERROR'):
            with self.assertRaises(self.asyncio.CancelledError) as caught:
                self.invoke()
        self.assertIs(self.finish_error, caught.exception)
        self.links.on_post({'session_id': self.agent.session_id, 'tool_call_id': 'host-case', 'status': 'cancelled'})
        self.assertEqual('return', self.assert_execution(1)['exit_kind'])
        self.assert_host_cleanup()
        self.assert_finish_idempotent()

    def original_failure(self, marker):
        from tools import web_tools
        def leaf(*args, **kwargs):
            self.factories.append(('entered',))
            async def body():
                self.bodies.append(('entered',))
                raise marker
            return body()
        self.fail_reason = 'worker_finished'
        with self.assertLogs('model_tools', level='ERROR'):
            with patch.object(web_tools, 'web_extract_tool', new=leaf):
                if isinstance(marker, self.asyncio.CancelledError):
                    with self.assertRaises(self.asyncio.CancelledError) as caught:
                        self.invoke()
                    self.assertIs(marker, caught.exception)
                    self.links.on_post({'session_id': self.agent.session_id,
                        'tool_call_id': 'host-case', 'status': 'cancelled'})
                else:
                    managed = self.invoke()
                    self.assertIn('original handler failure', managed.result)
                    self.assertNotIn('injected finalizer failure', managed.result)
        self.assertIs(marker, self.source_errors[0])
        self.assertEqual('raise', self.assert_execution(1)['exit_kind'])
        self.assert_host_cleanup()
        self.assert_finish_idempotent()

    def test_worker_finalizer_failure_preserves_original_exception(self):
        self.original_failure(ValueError('original handler failure'))

    def test_worker_finalizer_failure_preserves_original_cancellation(self):
        self.original_failure(self.asyncio.CancelledError('original cancellation'))

    def test_callback_cancellation_cannot_replace_original_exception(self):
        self.finish_error = self.asyncio.CancelledError('injected finalizer cancellation')
        self.original_failure(ValueError('original handler failure'))

    def test_timeout_finalizer_failure_preserves_timeout_and_cancels_late_task(self):
        import concurrent.futures
        marker = concurrent.futures.TimeoutError('original Host timeout')
        result = concurrent.futures.Future.result
        def timeout(future, timeout=None):
            if timeout == 300:
                self.assertTrue(self.started.wait(5))
                raise marker
            return result(future, timeout=timeout)
        self.fail_reason = 'timeout'
        try:
            with self.assertLogs('model_tools', level='ERROR') as logs:
                with patch.object(concurrent.futures.Future, 'result', new=timeout):
                    self.direct()
            self.assertIs(marker, self.source_errors[0])
            self.assertTrue(any('reason=timeout' in line for line in logs.output))
            requests = self.worker_loops[0]['requests']
            self.assertTrue(any(getattr(fn, '__self__', None) is self.job.task
                                and getattr(fn, '__name__', '') == 'cancel' for fn in requests))
        finally:
            self.release.set()
        self.assert_host_cleanup()
        self.assertTrue(self.job.task.cancelled())
        self.assert_execution(0)
        self.assert_finish_idempotent()

    def test_parent_finalizer_failure_preserves_submit_error_and_closes_coroutine(self):
        import inspect
        marker = ValueError('original submission failure')
        self.fail_reason = 'parent_finished'
        with self.assertLogs('model_tools', level='ERROR'):
            with patch.object(self.pool_type, 'submit', side_effect=marker):
                self.direct()
        self.assertIs(marker, self.source_errors[0])
        job, reason = self.finalizations[0]
        self.assertEqual('parent_finished', reason)
        self.assertEqual(inspect.CORO_CLOSED, inspect.getcoroutinestate(job.coroutine))
        self.assertTrue(all(not pool._threads for pool in self.pools))
        self.assert_execution(0)
        self.assert_host_cleanup()
        self.assert_finish_idempotent()

    def test_parent_finalizer_failure_preserves_cancellation_and_drains_late_worker(self):
        import concurrent.futures
        marker = self.asyncio.CancelledError('original parent cancellation')
        result = concurrent.futures.Future.result
        def cancel(future, timeout=None):
            if timeout == 300:
                self.assertTrue(self.started.wait(5))
                raise marker
            return result(future, timeout=timeout)
        self.fail_reason = 'parent_finished'
        try:
            with self.assertLogs('model_tools', level='ERROR'):
                with patch.object(concurrent.futures.Future, 'result', new=cancel):
                    with self.assertRaises(self.asyncio.CancelledError) as caught:
                        self.direct()
            self.assertIs(marker, caught.exception)
            self.assertIs(marker, self.source_errors[0])
        finally:
            self.release.set()
        self.assert_host_cleanup()
        self.links.on_post({'session_id': self.agent.session_id, 'tool_call_id': 'host-case', 'status': 'cancelled'})
        self.assert_execution(0)
        self.assert_finish_idempotent()

    def test_prepare_finalizer_failure_preserves_preparation_error(self):
        import inspect
        marker = ValueError('original preparation failure')
        self.fail_reason = 'prepare_failed'
        with self.assertLogs('model_tools', level='ERROR'):
            with patch.object(self.links, 'prepare_async_handoff', side_effect=marker):
                self.direct()
        self.assertIs(marker, self.source_errors[0])
        job, _ = self.finalizations[0]
        self.assertEqual(inspect.CORO_CLOSED, inspect.getcoroutinestate(job.coroutine))
        self.assert_execution(0)
        self.assert_host_cleanup()
        self.assert_finish_idempotent()

    def test_unload_finalizer_failure_cannot_skip_adapter_teardown(self):
        self.fail_reason = 'unload'
        def unload(job, record):
            for fn in reversed(self.unloads):
                fn()
        with self.assertLogs('model_tools', level='ERROR'):
            self.invoke(action=unload)
        self.assertTrue(self.links._closed)
        self.assertIsNone(hermes_registry._GATE)
        self.assertIsNone(hermes_registry._ASYNC_PREPARE)
        self.assertEqual([], self.factories)
        self.assertEqual([], self.bodies)
        self.assertEqual((1, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual([], self.server.state['result_posts'])
        self.assert_host_cleanup()
        self.assert_finish_idempotent()


class HostAsyncBridgeCompatibilityTests(AsyncHostCleanupObservations, unittest.TestCase):
    def setUp(self):
        import asyncio
        self.asyncio = asyncio
        self.assertIsNone(model_tools._async_handoff_authority)
        self.observe_host_cleanup()
        self.network_before = len(_network_attempts)

    def test_plugin_off_running_loop_and_registry_async_tools(self):
        async def ordinary():
            return threading.current_thread()
        async def run():
            return model_tools._run_async(ordinary())
        worker = self.asyncio.run(run())
        self.assertIsNot(worker, threading.current_thread())
        for name, toolset in (('cleanup_review_async', 'review'), ('mcp__cleanup_review__async', 'mcp-review')):
            async def handler(args, **kwargs):
                return json.dumps({'synthetic': args['value']})
            self.registry = registry_module.registry
            self.registry.register(name=name, toolset=toolset, schema={'name': name}, handler=handler, is_async=True)
            try:
                async def dispatch():
                    return self.registry.dispatch(name, {'value': 42})
                self.assertEqual({'synthetic': 42}, json.loads(self.asyncio.run(dispatch())))
            finally:
                self.registry.deregister(name)
        self.assert_host_cleanup()
        self.assertEqual(self.network_before, len(_network_attempts))

    def test_plugin_off_original_exception_is_preserved(self):
        marker = ValueError('ordinary async failure')
        async def original():
            raise marker
        async def run():
            return model_tools._run_async(original())
        with self.assertRaises(ValueError) as caught:
            self.asyncio.run(run())
        self.assertIs(marker, caught.exception)
        self.assert_host_cleanup()

    def test_plugin_off_without_running_loop_reuses_persistent_loops(self):
        async def loop():
            return self.asyncio.get_running_loop()
        main = model_tools._run_async(loop())
        self.assertIs(main, model_tools._run_async(loop()))
        self.assertFalse(main.is_closed())
        # This is a persistent Host loop, not an abandoned worker loop.
        main.close()
        results = []
        def worker():
            own = model_tools._run_async(loop())
            results.append(own is model_tools._run_async(loop()) and not own.is_closed())
            own.close()
        thread = threading.Thread(target=worker)
        thread.start(); thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual([True], results)
        self.assert_host_cleanup()


class RuntimeTodoGateTests(unittest.TestCase):
    """Real sequential Host selection, real isolated TodoStore and Guard contracts."""
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent', 'ctrlai_builtin_tools': ['todo_list']}
    setUpClass = classmethod(LocalDiscoveryAgentTests.setUpClass.__func__)
    tearDownClass = classmethod(LocalDiscoveryAgentTests.tearDownClass.__func__)
    register_native = LocalDiscoveryAgentTests.register_native

    def setUp(self):
        import ctrlai_adapter.allow_hook as allow
        from agent import inline_tool_executors as inline
        from tools.todo_tool import TodoStore
        LocalDiscoveryAgentTests.setUp(self)
        self.inline, self.store = inline, TodoStore()
        self.agent._todo_store = self.store
        self.agent.enabled_toolsets = ['todo']
        self.agent.valid_tool_names = {'todo_list'}
        self.agent._tool_worker_threads_lock = threading.Lock()
        self.agent._tool_worker_threads = set()
        self.agent._interrupt_requested = False
        self.sid = self.agent.session_id
        self.writes, self.prompts, self.raw_entries = [], [], []
        self.on_prompt = self.after_pre = self.before_run = None
        self.choice = 'once'
        self.payload = None
        self.enterContext(patch.object(allow, '_current_classic_cli_callback', return_value=self.approve))
        hook = self.manager._hooks['pre_tool_call'][0]
        def pre(**payload):
            self.payload = payload
            self.host_call = self.inline.current_runtime_call('todo_list')
            result = hook(**payload)
            if self.after_pre is not None:
                self.after_pre(payload, result)
            return result
        self.manager._hooks['pre_tool_call'][0] = pre
        write_code = TodoStore.write.__code__
        raw_code = inline._RAW_INLINE_TOOL_EXECUTORS['todo_list'].__code__
        previous, threads = sys.getprofile(), threading.getprofile()
        def observe(frame, event, arg):
            if event == 'call' and frame.f_code is write_code:
                record = self.links.lookup(self.sid, 'runtime-case')
                self.writes.append((frame.f_locals['self'], None if record is None else record['permit_state']))
            if (event == 'call' and frame.f_code is raw_code
                    and frame.f_locals.get('module') == 'tools.todo_tool'):
                self.raw_entries.append(frame.f_locals['agent'])
        sys.setprofile(observe); threading.setprofile(observe)
        self.addCleanup(sys.setprofile, previous)
        self.addCleanup(threading.setprofile, threads)

    def approve(self, command, description, **flags):
        self.prompts.append((command, description, flags))
        self.assertTrue(flags['require_complete_display'])
        self.assertEqual(0, self.links.counts['permits_issued'])
        if self.on_prompt is not None:
            self.on_prompt()
        return self.choice

    def invoke(self, *, decision='ALLOW', args=None, worker=True):
        self.server.state['script'] = [controls.ready(decision)]
        args = {'todos': [{'id': '1', 'content': 'isolated runtime task', 'status': 'pending'}]} if args is None else args
        tc = SimpleNamespace(id='runtime-case', function=SimpleNamespace(name='todo_list', arguments=json.dumps(args)))
        parsed = executor._parse_tool_call(self.agent, tc)
        ref = parsed.ref('runtime-task')
        dispatch = executor._resolve_sequential_dispatch(self.agent, ref, [])
        self.selected = dispatch.execute
        if self.before_run is not None:
            self.before_run()
        runner = executor._run_sequential_tool_execution_middleware if worker else executor._run_agent_tool_execution_middleware
        managed = runner(self.agent, **ref.middleware_kwargs(), execute=dispatch.execute, scope_block=parsed.scope_block)
        if not managed.blocked:
            ref.args = managed.args
            ref.emit_post(self.agent, managed.result)
        return managed

    def assert_execution(self, count, *, issued=1):
        view = self.links.lookup(self.sid, 'runtime-case')
        self.assertEqual(('EXECUTED' if count else 'NOT_EXECUTED', 'ACKED', count, count),
            (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertEqual((issued, count), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(count, len(self.writes))
        self.assertEqual(count, len(self.raw_entries))
        self.assertEqual(count, self.store.snapshot()['revision'])
        self.assertEqual(1, len(self.server.state['result_posts']))
        result = json.loads(self.server.state['result_posts'][0][1])
        self.assertEqual((self.sid, 'runtime-case', view['execution']),
                         (result['session_id'], result['call_id'], result['execution']))
        self.assertEqual(self.network_before, len(_network_attempts))
        if count:
            self.assertEqual('CONSUMED', self.writes[0][1])
            self.assertIs(self.store, self.writes[0][0])
        else:
            self.assertEqual([], self.store.read())
        return view

    def test_allow_real_sequential_store_write_once(self):
        entry = self.registry.get_entry('todo_list')
        handler = entry.handler
        result = self.invoke()
        self.assertNotIn('error', json.loads(result.result))
        self.assert_execution(1)
        self.assertIsInstance(self.selected, self.inline.RuntimeDispatch)
        self.assertFalse(self.host_call.active)
        self.assertFalse(hermes_registry.observe_registry_builtin_identity('todo_list').matches_at_lookup)
        self.assertNotIsInstance(self.host_call.attachment, hermes_registry.HandlerProbe)
        self.assertIs(entry, self.registry.get_entry('todo_list'))
        self.assertIs(handler, entry.handler)
        self.assertEqual([], self.prompts)

    def test_read_uses_one_permit_without_a_store_write(self):
        managed = self.invoke(args={})
        self.assertEqual([], json.loads(managed.result)['todos'])
        view = self.links.lookup(self.sid, 'runtime-case')
        self.assertEqual(('EXECUTED', 'ACKED', 1, 1),
                         (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertEqual((1, 1), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual([], self.writes)
        self.assertEqual(1, len(self.raw_entries))
        self.assertEqual(0, self.store.snapshot()['revision'])
        self.assertEqual(1, len(self.server.state['result_posts']))

    def test_unverified_runtime_cannot_use_the_shared_boundary(self):
        from agent.agent_runtime_helpers import invoke_tool
        self.agent._memory_store = SimpleNamespace()
        with patch('tools.memory_tool.memory_tool') as unverified:
            result = invoke_tool(self.agent, 'memory', {'action': 'add', 'target': 'memory', 'content': 'synthetic'},
                'runtime-task', tool_call_id='unsupported-runtime', pre_tool_block_checked=True,
                skip_tool_execution_middleware=True)
        self.assertIn('error', json.loads(result))
        unverified.assert_not_called()
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])

    def test_escalate_once_reuses_approval_and_permit(self):
        self.invoke(decision='ESCALATE')
        self.assertEqual('once', self.assert_execution(1)['user_decision'])
        self.assertEqual(1, len(self.prompts))

    def test_deny(self):
        self.invoke(decision='DENY')
        self.assert_execution(0, issued=0)

    def test_user_deny(self):
        self.choice = 'deny'
        self.invoke(decision='ESCALATE')
        self.assert_execution(0, issued=0)

    def test_callback_missing(self):
        import ctrlai_adapter.allow_hook as allow
        with patch.object(allow, '_current_classic_cli_callback', return_value=None):
            self.invoke(decision='ESCALATE')
        self.assert_execution(0, issued=0)

    def test_approval_timeout(self):
        self.choice = 'timeout'
        self.invoke(decision='ESCALATE')
        self.assert_execution(0, issued=0)

    def test_approval_cancelled(self):
        self.choice = 'cancelled'
        self.invoke(decision='ESCALATE')
        self.assert_execution(0, issued=0)

    def test_arguments_changed_during_approval(self):
        self.on_prompt = lambda: self.payload['args']['todos'][0].update(content='changed')
        self.invoke(decision='ESCALATE')
        self.assert_execution(0, issued=0)

    def test_normalization_precedes_policy(self):
        todos = [{'id': '1', 'content': 'normalized task'}]
        self.invoke(args={'todos': json.dumps(todos), 'merge': 'false'})
        self.assert_execution(1)
        body = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)
        self.assertEqual({'todos': todos, 'merge': False}, body['arguments'])
        self.assertEqual({'origin': 'built_in', 'tool_name': 'todo_list', 'agent_id': 'hermes-local-agent'}, body['tool'])

    def test_deadline_before_entry(self):
        def expire(payload, result):
            record = self.links._records[(self.sid, 'runtime-case')]
            self.links._clock = lambda: record.permit_deadline_at + 1
        self.after_pre = expire
        self.invoke()
        self.assert_execution(0)

    def test_stop_before_entry(self):
        from tools import interrupt
        self.after_pre = lambda payload, result: interrupt.set_interrupt(True)
        self.invoke()
        self.assert_execution(0)

    def test_post_cancelled_before_entry(self):
        self.after_pre = lambda payload, result: self.links.on_post({
            'session_id': self.sid, 'tool_call_id': 'runtime-case', 'status': 'cancelled'})
        self.invoke()
        self.assert_execution(0)

    def test_permit_reuse_never_writes_twice(self):
        original = self.inline._execute_runtime
        duplicates = []
        def twice(*args, **kwargs):
            result = original(*args, **kwargs)
            duplicates.append(original(*args, **kwargs))
            return result
        with patch.object(self.inline, '_execute_runtime', side_effect=twice):
            self.invoke()
        self.assert_execution(1)
        self.assertIn('error', json.loads(duplicates[0]))

    def test_pre_skipped_is_refused_at_executor(self):
        self.manager._hooks['pre_tool_call'].clear()
        result = self.invoke()
        self.assertIn('error', json.loads(result.result))
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual((0, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual([], self.server.state['result_posts'])

    def test_execution_middleware_dispatch_failure_cannot_bypass_gate(self):
        with patch('hermes_cli.middleware.run_tool_execution_middleware', side_effect=RuntimeError('middleware failure')):
            with self.assertRaises(RuntimeError):
                self.invoke()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual(0, self.links.counts['permits_consumed'])

    def test_missing_approval_middleware_blocks_allow(self):
        self.manager._middleware['tool_execution'].clear()
        self.invoke()
        self.assert_execution(0, issued=0)

    def test_direct_invoke_without_pre_is_blocked(self):
        from agent.agent_runtime_helpers import invoke_tool
        result = invoke_tool(self.agent, 'todo_list', {'todos': [{'id': '1', 'content': 'blocked'}]},
            'runtime-task', tool_call_id='direct-runtime', pre_tool_block_checked=True, skip_tool_execution_middleware=True)
        self.assertIn('error', json.loads(result))
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual(0, self.links.counts['permits_issued'])

    def test_parallel_dispatch_without_bound_selection_is_blocked(self):
        from agent.agent_runtime_helpers import invoke_tool
        managed = executor._run_agent_tool_execution_middleware(self.agent, function_name='todo_list',
            function_args={'todos': [{'id': '1', 'content': 'blocked'}]}, effective_task_id='runtime-task',
            tool_call_id='parallel-runtime', execute=lambda args: invoke_tool(self.agent, 'todo_list', args,
                'runtime-task', tool_call_id='parallel-runtime', pre_tool_block_checked=True,
                skip_tool_request_middleware=True, skip_tool_execution_middleware=True))
        self.assertIn('error', json.loads(managed.result))
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual(0, self.links.counts['permits_issued'])


    def test_real_middleware_fallback_with_skipped_pre_is_blocked(self):
        def broken(**kwargs):
            raise RuntimeError('middleware failed before next_call')
        self.manager._middleware['tool_execution'] = [broken]
        self.manager._hooks['pre_tool_call'].clear()
        with patch.object(self.manager, '_report_hook_failure') as reported:
            result = self.invoke()
        self.assertTrue(result.dispatched)  # Hermes really continued after the middleware failure.
        reported.assert_called_once()
        self.assertIn('error', json.loads(result.result))
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])

    def test_missing_runtime_authority_is_fail_closed(self):
        authority = self.inline._runtime_authority
        self.inline.unregister_runtime_authority(authority)
        self.addCleanup(self.inline.register_runtime_authority, authority)
        self.invoke()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])

    def test_missing_execution_gate_is_fail_closed(self):
        hermes_registry.clear_execution_gate(hermes_registry._GATE)
        self.invoke()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])

    def test_plugin_off_preserves_ordinary_runtime_execution(self):
        for close in reversed(self.unloads):
            close()
        # This fixture replaced the registered callback with its own observer.
        self.manager._hooks['pre_tool_call'].clear()
        result = self.invoke()
        self.assertNotIn('error', json.loads(result.result))
        self.assertEqual(1, len(self.writes))
        self.assertEqual(1, self.store.snapshot()['revision'])
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])

    def test_copied_context_cannot_steal_the_permit(self):
        import contextvars
        foreign = []
        def dispatch(payload, result):
            context = contextvars.copy_context()
            thread = threading.Thread(target=lambda: foreign.append(context.run(self.selected, payload['args'])))
            thread.start(); thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual([], self.writes)
            self.assertEqual([], self.raw_entries)
            self.assertEqual(0, self.links.counts['permits_consumed'])
        self.after_pre = dispatch
        self.invoke()
        self.assert_execution(1)
        self.assertIn('error', json.loads(foreign[0]))

    def test_argument_change_after_allow_is_blocked(self):
        self.after_pre = lambda payload, result: payload['args']['todos'][0].update(content='changed after PRE')
        self.invoke()
        self.assertEqual('ARGS_MISMATCH', self.assert_execution(0)['gate_last_reason'])

    def test_execution_middleware_arguments_are_normalized_before_pre(self):
        todos = [{'id': '1', 'content': 'rewritten normalized task'}]
        def rewrite(*, next_call, **kwargs):
            return next_call({'todos': json.dumps(todos), 'merge': 'false'})
        self.manager._middleware['tool_execution'].insert(0, rewrite)
        self.invoke()
        self.assert_execution(1)
        body = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)
        self.assertEqual({'todos': todos, 'merge': False}, body['arguments'])

    def test_store_changed_after_selection_before_frame_is_not_accepted(self):
        from tools.todo_tool import TodoStore
        self.before_run = lambda: setattr(self.agent, '_todo_store', TodoStore())
        self.invoke()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual(0, self.links.counts['permits_issued'])

    def test_profile_changed_after_selection_before_frame_is_not_accepted(self):
        self.before_run = lambda: self.enterContext(patch.object(self.registry, 'current_scope_key', return_value='other-profile'))
        self.invoke()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual(0, self.links.counts['permits_issued'])

    def test_agent_changed_after_selection_before_frame_is_not_accepted(self):
        self.before_run = lambda: setattr(self.selected, 'agent', SimpleNamespace(**vars(self.agent)))
        self.invoke()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.raw_entries)
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual(0, self.links.counts['permits_issued'])



class RuntimeSequentialSettlementTests(unittest.TestCase):
    """Exercise the Agent's worker, error handling and result publisher together."""
    builtin_settings = RuntimeTodoGateTests.builtin_settings
    setUpClass = RuntimeTodoGateTests.__dict__['setUpClass']
    tearDownClass = RuntimeTodoGateTests.__dict__['tearDownClass']
    register_native = RuntimeTodoGateTests.register_native
    approve = RuntimeTodoGateTests.approve

    def setUp(self):
        from agent import inline_tool_executors as inline
        original = inline._call_tool
        self.fault = None
        self.executor_threads = []
        def execute(*args, **kwargs):
            self.executor_threads.append(threading.current_thread())
            if self.fault == 'before_write':
                raise RuntimeError('synthetic runtime executor failure')
            result = original(*args, **kwargs)
            if self.fault == 'after_write':
                raise RuntimeError('synthetic runtime executor failure')
            return result
        # Register with the injected helper already present: retain all identity checks.
        self.enterContext(patch.object(inline, '_call_tool', execute))
        RuntimeTodoGateTests.setUp(self)
        self.agent.verbose_logging = False
        self.agent.tool_progress_mode = 'off'
        self.agent._should_emit_quiet_tool_messages = lambda: False
        self.agent.tool_complete_callback = None
        self.agent.log_prefix = '[isolated-runtime]'
        self.agent._append_guardrail_observation = lambda name, args, result, **kw: result
        self.agent._record_file_mutation_result = Mock()
        self.agent._subdirectory_hints = SimpleNamespace(check_tool_call=lambda *a: None)
        self.agent._tool_result_content_for_active_model = lambda name, result: result
        self.agent._flush_messages_to_session_db = Mock(return_value=True)
        self.messages = []

    def run_call(self, decision='ALLOW', *, call_id='runtime-case', args=None):
        self.server.state['script'] = [controls.ready(decision)]
        args = {'todos': [{'id': '1', 'content': 'isolated runtime task', 'status': 'pending'}]} if args is None else args
        tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name='todo_list', arguments=json.dumps(args)))
        # No manual ref.emit_post(): this is the production sequential result publisher.
        executor.execute_tool_calls_sequential(self.agent, SimpleNamespace(tool_calls=[tc]),
                                             self.messages, 'runtime-task', finalize=False)
        return self.messages[-1]

    def assert_settled(self, *, executed, issued, writes, error, call_id='runtime-case'):
        record = self.links.lookup(self.sid, call_id)
        self.assertEqual(('EXECUTED' if executed else 'NOT_EXECUTED', 'ACKED', executed, executed),
                         (record['execution'], record['callback_state'], record['entries'], record['exits']))
        self.assertEqual((issued, executed),
                         (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(executed, len(self.raw_entries))
        self.assertEqual(executed, len(self.executor_threads))
        self.assertTrue(all(t is not threading.current_thread() for t in self.executor_threads))
        self.assertEqual(writes, len(self.writes))
        self.assertEqual(writes, self.store.snapshot()['revision'])
        if not writes:
            self.assertEqual([], self.store.read())
        posts = [p for p in self.posts if p['tool_call_id'] == call_id]
        self.assertEqual(1, len(posts))
        self.assertEqual((self.sid, call_id), (posts[0]['session_id'], posts[0]['tool_call_id']))
        self.assertEqual('blocked' if not issued else ('error' if error else 'ok'), posts[0]['status'])
        self.assertEqual(error, 'error' in json.loads(self.messages[-1]['content']))
        self.assertEqual(call_id, self.messages[-1]['tool_call_id'])
        results = [json.loads(p[1]) for p in self.server.state['result_posts']]
        self.assertEqual(1, len(results))
        self.assertEqual((self.sid, call_id, record['execution']),
                         (results[0]['session_id'], results[0]['call_id'], results[0]['execution']))
        self.assertEqual(posts[0]['result'] if executed else None, results[0]['result'])
        self.assertEqual(bool(executed), record['result_delivered'])
        if executed:
            self.assertIsNone(record['result_loss'])
        self.assertEqual(1, self.links.counts['acked'])
        self.assertEqual(1, self.links.counts['callback_attempts'])
        self.assertEqual(0, self.links.counts['post_duplicate'])
        self.assertEqual(self.network_before, len(_network_attempts))
        self.assertFalse(self.agent._tool_worker_threads)
        self.agent._flush_messages_to_session_db.assert_called_once()
        return record, posts[0]

    def test_allow_normal_result_through_agent_publisher(self):
        self.run_call()
        self.assert_settled(executed=1, issued=1, writes=1, error=False)

    def test_once_normal_result_through_agent_publisher(self):
        self.run_call('ESCALATE')
        record, _ = self.assert_settled(executed=1, issued=1, writes=1, error=False)
        self.assertEqual('once', record['user_decision'])

    def test_allow_executor_exception_before_store_write(self):
        self.fault = 'before_write'
        with self.assertLogs('agent.inline_tool_executors', level='ERROR') as logs:
            self.run_call()
        self.assertIsInstance(logs.records[0].exc_info[1], RuntimeError)
        self.assertIn('synthetic runtime executor failure', logs.output[0])
        record, post = self.assert_settled(executed=1, issued=1, writes=0, error=True)
        self.assertEqual('raise', record['exit_kind'])
        self.assertIn('synthetic runtime executor failure', json.loads(post['result'])['error'])

    def test_once_executor_exception_after_store_write(self):
        self.fault = 'after_write'
        self.run_call('ESCALATE')
        record, post = self.assert_settled(executed=1, issued=1, writes=1, error=True)
        self.assertEqual(('once', 'raise'), (record['user_decision'], record['exit_kind']))
        self.assertEqual('CONSUMED', self.writes[0][1])
        self.assertIn('synthetic runtime executor failure', json.loads(post['result'])['error'])

    def test_deny_through_agent_publisher(self):
        self.run_call('DENY')
        self.assert_settled(executed=0, issued=0, writes=0, error=True)

    def test_user_deny_through_agent_publisher(self):
        self.choice = 'deny'
        self.run_call('ESCALATE')
        self.assert_settled(executed=0, issued=0, writes=0, error=True)

    def test_tamper_before_consumption_through_agent_publisher(self):
        self.after_pre = lambda payload, result: payload['args']['todos'][0].update(content='changed')
        self.run_call()
        self.assertEqual('ARGS_MISMATCH',
            self.assert_settled(executed=0, issued=1, writes=0, error=True)[0]['gate_last_reason'])

    def test_cancel_before_consumption_through_agent_publisher(self):
        from tools import interrupt
        self.after_pre = lambda payload, result: interrupt.set_interrupt(True)
        self.run_call()
        self.assert_settled(executed=0, issued=1, writes=0, error=True)

    def test_error_preserves_normalized_final_arguments(self):
        self.fault = 'before_write'
        todos = [{'id': '1', 'content': 'rewritten task', 'status': 'pending'}]
        def rewrite(*, next_call, **kwargs):
            return next_call({'todos': json.dumps(todos), 'merge': 'false'})
        self.manager._middleware['tool_execution'].insert(0, rewrite)
        self.run_call()
        _, post = self.assert_settled(executed=1, issued=1, writes=0, error=True)
        expected = {'todos': todos, 'merge': False}
        self.assertEqual(expected, post['args'])
        body = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)
        self.assertEqual(expected, body['arguments'])

    def test_error_has_one_post_and_ack_then_next_call_succeeds(self):
        self.fault = 'before_write'
        self.run_call()
        self.assert_settled(executed=1, issued=1, writes=0, error=True)
        self.fault = None
        self.run_call(call_id='runtime-followup')
        self.assertEqual((2, 2), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(2, len(self.raw_entries))
        self.assertEqual(1, self.store.snapshot()['revision'])
        self.assertEqual(['runtime-case', 'runtime-followup'], [p['tool_call_id'] for p in self.posts])
        self.assertEqual(['error', 'ok'], [p['status'] for p in self.posts])
        self.assertEqual(2, len(self.server.state['result_posts']))
        self.assertEqual(2, self.links.counts['acked'])
        self.assertEqual(0, self.links.counts['post_duplicate'])
        for call_id in ('runtime-case', 'runtime-followup'):
            record = self.links.lookup(self.sid, call_id)
            self.assertEqual(('EXECUTED', 'ACKED', 1, 1),
                             (record['execution'], record['callback_state'], record['entries'], record['exits']))
        self.assertNotIn('error', json.loads(self.messages[-1]['content']))

    def test_plugin_off_executor_exception_keeps_legacy_propagation(self):
        for close in reversed(self.unloads):
            close()
        self.manager._hooks['pre_tool_call'].clear()
        self.fault = 'before_write'
        with self.assertRaisesRegex(RuntimeError, 'synthetic runtime executor failure'):
            self.run_call()
        self.assertEqual(1, len(self.raw_entries))
        self.assertEqual([], self.writes)
        self.assertEqual([], self.posts)
        self.assertEqual([], self.server.state['result_posts'])
        self.assertEqual((0, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertFalse(self.agent._tool_worker_threads)




class RuntimeCallbackGateTests(unittest.TestCase):
    """Real sequential execution of function-with-callback and callback-factory tools."""
    tool_definitions = {
        'clarify': ('tools.clarify_tool', 'clarify_tool', 'clarify_callback'),
        'read_terminal': ('tools.read_terminal_tool', 'read_terminal_tool', 'read_terminal_callback'),
        'read_window_below': ('tools.read_window_tool', 'read_window_below_tool', 'read_window_below_callback'),
    }
    tool_arguments = {
        'clarify': {'questions': [{'question': 'Choose isolated action', 'choices': ['yes', 'no']}]},
        'read_terminal': {'start_line': '0', 'count': '2'}, 'read_window_below': {},
    }
    tool_helpers = {'clarify': '_normalize_questions', 'read_terminal': 'read_pane', 'read_window_below': 'read_pane'}
    callback_methods = {'clarify': 'answer', 'read_terminal': 'read_terminal', 'read_window_below': 'read_window'}
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent',
                        'ctrlai_builtin_tools': ['clarify', 'read_terminal', 'read_window_below']}
    setUpClass = RuntimeTodoGateTests.__dict__['setUpClass']
    tearDownClass = RuntimeTodoGateTests.__dict__['tearDownClass']
    register_native = RuntimeTodoGateTests.register_native
    approve = RuntimeTodoGateTests.approve

    def setUp(self):
        self.modules = {name: importlib.import_module(spec[0]) for name, spec in self.tool_definitions.items()}
        self.callback_attrs = {name: spec[2] for name, spec in self.tool_definitions.items()}
        self.tool = None
        self.callback_calls, self.leaf_entries = [], []
        self.callback_fault = False
        RuntimeSequentialSettlementTests.setUp(self)
        self.agent.enabled_toolsets = ['clarify', 'desktop_ui']
        self.agent.valid_tool_names = set(self.callback_attrs)
        self.agent.platform = 'desktop'
        for name, attr in self.callback_attrs.items():
            setattr(self.agent, attr, getattr(self, self.callback_methods[name]))
        self.on_enter = None
        self.selected = None
        codes = {getattr(self.modules[name], spec[1]).__code__ for name, spec in self.tool_definitions.items()}
        raw_code = self.inline._RAW_INLINE_TOOL_EXECUTORS[next(iter(self.tool_definitions))].__code__
        previous, threads = sys.getprofile(), threading.getprofile()
        def observe(frame, event, arg):
            if event == 'call' and frame.f_code in codes:
                self.leaf_entries.append(frame.f_locals['callback'])
            if (event == 'call' and frame.f_code is raw_code and self.tool is not None
                    and frame.f_locals.get('module') == self.modules[self.tool].__name__):
                self.raw_entries.append(frame.f_locals['agent'])
        sys.setprofile(observe); threading.setprofile(observe)
        self.addCleanup(sys.setprofile, previous)
        self.addCleanup(threading.setprofile, threads)
        resolve = executor._resolve_sequential_dispatch
        def select(*args):
            dispatch = resolve(*args)
            self.selected = dispatch.execute
            if self.before_run is not None:
                self.before_run()
            return dispatch
        self.enterContext(patch.object(executor, '_resolve_sequential_dispatch', select))

    def answer(self, questions):
        self.record_callback(questions)
        return {'answers': {'q0': 'isolated answer'}, 'outcome': 'submitted'}

    def read_terminal(self, **kwargs):
        self.record_callback(kwargs)
        return json.dumps({'text': 'isolated terminal snapshot', 'total_lines': 3})

    def read_window(self):
        self.record_callback({})
        return json.dumps({'window': {'app': 'isolated fixture', 'title': 'no OS access'}})

    def record_callback(self, args):
        record = self.links.lookup(self.sid, 'runtime-case')
        self.callback_calls.append((args, None if record is None else record['permit_state']))
        if self.callback_fault:
            raise RuntimeError('synthetic callback failure')

    def run_call(self, decision='ALLOW', args=None):
        self.server.state['script'] = [controls.ready(decision)]
        args = json.loads(json.dumps(self.tool_arguments[self.tool])) if args is None else args
        tc = SimpleNamespace(id='runtime-case', function=SimpleNamespace(name=self.tool, arguments=json.dumps(args)))
        executor.execute_tool_calls_sequential(self.agent, SimpleNamespace(tool_calls=[tc]),
                                             self.messages, 'runtime-task', finalize=False)
        return self.messages[-1]

    def check(self, entered, *, issued=1, callbacks=None, error=False, settled=True, no_evaluation=False):
        callbacks = entered if callbacks is None else callbacks
        self.assertEqual(entered, len(self.raw_entries))
        self.assertEqual(callbacks, len(self.callback_calls))
        self.assertEqual((issued, entered if issued else 0),
                         (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual(0, self.store.snapshot()['revision'])
        if callbacks:
            self.assertEqual('CONSUMED' if issued else None, self.callback_calls[0][1])
        if settled:
            record = self.links.lookup(self.sid, 'runtime-case')
            self.assertEqual(('EXECUTED' if entered else 'NOT_EXECUTED', 'ACKED', entered, entered),
                             (record['execution'], record['callback_state'], record['entries'], record['exits']))
            self.assertEqual(1, len(self.posts))
            self.assertEqual((self.sid, 'runtime-case'), (self.posts[0]['session_id'], self.posts[0]['tool_call_id']))
            self.assertEqual('blocked' if not issued else ('error' if error else 'ok'), self.posts[0]['status'])
            self.assertEqual(error, 'error' in json.loads(self.messages[-1]['content']))
            results = [json.loads(p[1]) for p in self.server.state['result_posts']]
            self.assertEqual(1, len(results))
            self.assertEqual((self.sid, 'runtime-case', record['execution']),
                             (results[0]['session_id'], results[0]['call_id'], results[0]['execution']))
            self.assertEqual(self.posts[0]['result'] if entered else None, results[0]['result'])
            self.assertEqual((1, 0), (self.links.counts['acked'], self.links.counts['post_duplicate']))
        else:
            record = self.links.lookup(self.sid, 'runtime-case')
            if no_evaluation:
                self.assertEqual(('NOT_EXECUTED', 'NOT_REQUIRED', None, 'intake_not_sent'),
                    (record['execution'], record['callback_state'], record['evaluation_id'], record['control_outcome']))
                self.assertEqual((0, 0), (record['entries'], record['exits']))
            else:
                self.assertIsNone(record)
            self.assertEqual([], self.server.state['result_posts'])
            self.assertEqual(0, self.links.counts['callback_attempts'])
        self.assertEqual(self.network_before, len(_network_attempts))
        self.assertFalse(self.agent._tool_worker_threads)

    def mutate(self, kind):
        spec = self.tool_definitions[self.tool][1:]
        if kind == 'arguments':
            self.payload['args'].clear()
            self.payload['args']['changed'] = True
        elif kind == 'executor':
            self.selected.executor = lambda *a: self.fail('forged executor entered')
        elif kind == 'agent':
            self.selected.agent = SimpleNamespace(**vars(self.agent))
        elif kind == 'callback':
            setattr(self.agent, spec[1], lambda *a, **k: self.fail('replaced callback entered'))
        elif kind == 'handler':
            self.enterContext(patch.object(self.modules[self.tool], spec[0], lambda *a, **k: self.fail('replaced handler entered')))
        elif kind == 'helper':
            helper = self.tool_helpers[self.tool]
            self.enterContext(patch.object(self.modules[self.tool], helper,
                                          lambda *a, **k: self.fail('replaced helper entered')))
        elif kind == 'profile':
            self.enterContext(patch.object(self.registry, 'current_scope_key', return_value='foreign-runtime-profile'))
        elif kind == 'platform':
            self.agent.platform = 'other-surface'
        elif kind == 'call_id':
            self.selected.ctx.tool_call_id = 'foreign-call'
        else:
            self.fail('unknown target mutation: ' + kind)

    def case(self, tool, kind):
        self.tool = tool
        if kind in ('allow', 'once', 'deny', 'user_deny', 'no_approval', 'timeout', 'cancelled'):
            decision = {'allow': 'ALLOW', 'deny': 'DENY'}.get(kind, 'ESCALATE')
            self.choice = {'user_deny': 'deny', 'timeout': 'timeout', 'cancelled': 'cancelled'}.get(kind, 'once')
            if kind == 'no_approval':
                import ctrlai_adapter.allow_hook as allow
                self.enterContext(patch.object(allow, '_current_classic_cli_callback', return_value=None))
            self.run_call(decision)
            executed = int(kind in ('allow', 'once'))
            self.check(executed, issued=executed, error=not executed)
            self.assertEqual(executed, len(self.leaf_entries))
        elif kind.startswith(('approval_', 'entry_')):
            during, mutation = kind.split('_', 1)
            if during == 'approval':
                self.on_prompt = lambda: self.mutate(mutation)
            else:
                self.after_pre = lambda payload, result: self.mutate(mutation)
            self.run_call('ESCALATE' if during == 'approval' else 'ALLOW')
            self.check(0, issued=int(during == 'entry'), error=True)
            self.assertEqual([], self.leaf_entries)
        elif kind in ('callable_object', 'plain_function'):
            owner = self
            def callback(*args, **kwargs):
                return getattr(owner, owner.callback_methods[tool])(*args, **kwargs)
            class Callback:
                def __call__(self, *args, **kwargs):
                    return callback(*args, **kwargs)
            attr = self.callback_attrs[tool]
            setattr(self.agent, attr, Callback() if kind == 'callable_object' else callback)
            self.run_call('ESCALATE')
            self.check(1)
        elif kind == 'selection_changed':
            self.before_run = lambda: self.mutate('callback')
            self.run_call()
            self.check(0, issued=0, settled=False, no_evaluation=True)
        elif kind == 'middleware_failure_pre_skipped':
            def broken(**kwargs):
                raise RuntimeError('synthetic middleware failure')
            self.manager._middleware['tool_execution'] = [broken]
            self.manager._hooks['pre_tool_call'].clear()
            with patch.object(self.manager, '_report_hook_failure') as report:
                self.run_call()
            report.assert_called_once()
            self.check(0, issued=0, settled=False)
        elif kind == 'direct_table_replaced':
            from agent.agent_runtime_helpers import invoke_tool
            def forged(*args):
                self.fail('forged inline table entry executed')
            with patch.dict(self.inline.INLINE_TOOL_EXECUTORS, {tool: forged}):
                result = invoke_tool(self.agent, tool, {}, 'runtime-task', tool_call_id='runtime-case',
                    pre_tool_block_checked=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
            self.assertIn('error', json.loads(result))
            self.check(0, issued=0, settled=False)
        elif kind == 'consumed_target_stays_pinned':
            controller = self.inline._runtime_authority
            original = controller.observe_runtime
            replaced = []
            def forged(*args, **kwargs):
                replaced.append(True)
                return json.dumps({'error': 'unapproved replacement executed'})
            def observe(call, event):
                original(call, event)
                if event == 'enter':
                    self.assertEqual(1, self.links.counts['permits_consumed'])
                    attr = self.callback_attrs[tool]
                    setattr(self.agent, attr, forged)
                    function = self.tool_definitions[tool][1]
                    self.enterContext(patch.object(self.modules[tool], function, forged))
                    self.enterContext(patch.object(self.inline, '_call_tool', forged))
            with patch.object(controller, 'observe_runtime', side_effect=observe):
                self.run_call('ESCALATE')
            self.assertEqual([], replaced)
            self.check(1)
            self.assertEqual(1, len(self.leaf_entries))
        elif kind == 'deadline':
            def expire(payload, result):
                record = self.links._records[(self.sid, 'runtime-case')]
                self.links._clock = lambda: record.permit_deadline_at + 1
            self.after_pre = expire
            self.run_call()
            self.check(0, error=True)
        elif kind == 'stop':
            from tools import interrupt
            def stop(payload, result):
                tid = threading.get_ident()
                interrupt.set_interrupt(True)
                self.addCleanup(interrupt.set_interrupt, False, tid)
            self.after_pre = stop
            self.run_call()
            self.check(0, error=True)
        elif kind == 'duplicate':
            original, duplicates = self.inline._execute_runtime, []
            def twice(*a, **kw):
                result = original(*a, **kw)
                duplicates.append(original(*a, **kw))
                return result
            with patch.object(self.inline, '_execute_runtime', side_effect=twice):
                self.run_call()
            self.check(1)
            self.assertIn('error', json.loads(duplicates[0]))
        elif kind == 'executor_error':
            self.fault = 'before_write'
            with self.assertLogs('agent.inline_tool_executors', level='ERROR'):
                self.run_call('ESCALATE')
            self.check(1, callbacks=0, error=True)
            record = self.links.lookup(self.sid, 'runtime-case')
            self.assertEqual('raise', record['exit_kind'])
            self.assertEqual([], self.leaf_entries)
        elif kind == 'callback_error':
            self.callback_fault = True
            self.run_call()
            self.check(1, error=True)
            self.assertEqual(1, len(self.leaf_entries))
        elif kind == 'normalization':
            args = ({'questions': json.dumps([{'question': 'Normalize question', 'multi_select': False}])}
                    if tool == 'clarify' else {'start_line': '0', 'count': '2'} if tool == 'read_terminal' else {})
            self.run_call(args=args)
            self.check(1)
            body = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)
            self.assertEqual(body['arguments'], self.posts[0]['args'])
            if tool == 'clarify':
                self.assertIsInstance(body['arguments']['questions'], list)
                self.assertFalse(body['arguments']['questions'][0]['multi_select'])
                self.assertEqual('Normalize question', self.callback_calls[0][0][0]['question'])
            elif tool == 'read_terminal':
                self.assertEqual({'start_line': 0, 'count': 2}, body['arguments'])
                self.assertEqual({'start': 0, 'count': 2}, self.callback_calls[0][0])
            else:
                self.assertEqual({}, body['arguments'])
                self.assertEqual({}, self.callback_calls[0][0])
        elif kind in ('missing_callback', 'async_callback'):
            attr = self.callback_attrs[tool]
            async def unsupported(*a, **kw):
                self.fail('async callback entered')
            setattr(self.agent, attr, None if kind == 'missing_callback' else unsupported)
            self.run_call()
            self.check(0, issued=0, settled=False, no_evaluation=True)
        elif kind == 'plugin_off':
            for close in reversed(self.unloads):
                close()
            self.manager._hooks['pre_tool_call'].clear()
            self.run_call()
            self.check(1, issued=0, settled=False)
            self.assertNotIn('error', json.loads(self.messages[-1]['content']))
        elif kind in ('direct', 'parallel'):
            from agent.agent_runtime_helpers import invoke_tool
            def invoke(args):
                return invoke_tool(self.agent, tool, args, 'runtime-task', tool_call_id='runtime-case',
                    pre_tool_block_checked=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
            if kind == 'direct':
                result = invoke({})
            else:
                managed = executor._run_agent_tool_execution_middleware(self.agent, function_name=tool,
                    function_args={}, effective_task_id='runtime-task', tool_call_id='runtime-case', execute=invoke)
                result = managed.result
            self.assertIn('error', json.loads(result))
            self.check(0, issued=0, settled=False, no_evaluation=kind == 'parallel')
        elif kind == 'pre_skipped':
            self.manager._hooks['pre_tool_call'].clear()
            self.run_call()
            self.check(0, issued=0, settled=False)
        else:
            self.fail(kind)


def _runtime_callback_case(tool, kind):
    def test(self):
        self.case(tool, kind)
    return test


for _tool in ('clarify', 'read_terminal', 'read_window_below'):
    _cases = ('allow', 'once', 'deny', 'user_deny', 'no_approval', 'timeout', 'cancelled',
              'deadline', 'stop', 'duplicate', 'executor_error', 'callback_error', 'normalization',
              'missing_callback', 'async_callback', 'plugin_off', 'direct', 'parallel', 'pre_skipped',
              'callable_object', 'plain_function', 'selection_changed', 'middleware_failure_pre_skipped', 'direct_table_replaced', 'consumed_target_stays_pinned')
    _cases += tuple(when + '_' + target for when in ('approval', 'entry')
                    for target in ('arguments', 'executor', 'agent', 'callback', 'handler', 'helper', 'profile', 'platform', 'call_id'))
    for _case in _cases:
        setattr(RuntimeCallbackGateTests, 'test_' + _tool + '_' + _case, _runtime_callback_case(_tool, _case))




class RuntimeDesktopActionGateTests(unittest.TestCase):
    """Actual tool bodies with an in-memory renderer; no Desktop, OS or browser I/O."""
    tool_definitions = {
        'drive_preview': ('tools.drive_preview_tool', 'drive_preview_tool', 'drive_preview_callback'),
        'annotate_preview': ('tools.annotate_preview_tool', 'annotate_preview_tool', 'drive_preview_callback'),
        'gui_tour': ('tools.tour_tool', 'tour_tool', 'tour_callback'),
        'set_theme': ('tools.set_theme_tool', 'set_theme_tool', 'theme_callback'),
    }
    tool_arguments = {
        'drive_preview': {'action': 'type', 'ref': 'fixture-input', 'text': 'isolated text', 'submit': 'false'},
        'annotate_preview': {'action': 'add', 'ref': 'fixture-target', 'label': 'isolated label'},
        'gui_tour': {'action': 'show', 'selector': '#fixture-target', 'title': 'isolated tour'},
        'set_theme': {'accent': 'green', 'mode': 'dark', 'layout': 'focus'},
    }
    tool_helpers = {'drive_preview': 'passthrough_json', 'set_theme': '_accent_error'}
    callback_methods = dict.fromkeys(tool_definitions, 'desktop_action')
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent', 'ctrlai_builtin_tools': list(tool_definitions)}
    setUpClass = RuntimeTodoGateTests.__dict__['setUpClass']
    tearDownClass = RuntimeTodoGateTests.__dict__['tearDownClass']
    register_native = RuntimeCallbackGateTests.register_native
    approve = RuntimeCallbackGateTests.approve
    record_callback = RuntimeCallbackGateTests.record_callback
    run_call = RuntimeCallbackGateTests.run_call
    mutate = RuntimeCallbackGateTests.mutate

    def setUp(self):
        self.renderer_events = []
        RuntimeCallbackGateTests.setUp(self)

    def desktop_action(self, payload):
        # Deliberately record the effect before fault injection: errors must stay EXECUTED.
        self.renderer_events.append(json.loads(json.dumps(payload)))
        self.record_callback(payload)
        result = {'ok': True, 'applied': payload}
        return result if self.tool == 'set_theme' else json.dumps(result)

    def check(self, entered, *, issued=1, callbacks=None, **kwargs):
        RuntimeCallbackGateTests.check(self, entered, issued=issued, callbacks=callbacks, **kwargs)
        self.assertEqual(entered if callbacks is None else callbacks, len(self.renderer_events))
        if entered:
            # All four selected executors use the real sequential worker, except set_theme
            # which Hermes deliberately executes inline for its interactive picker.
            on_caller = all(t is threading.current_thread() for t in self.executor_threads)
            self.assertEqual(self.tool == 'set_theme', on_caller)

    def case(self, tool, kind):
        self.tool = tool
        if kind == 'normalization':
            examples = {
                'drive_preview': ({'action': 'scroll', 'amount': '2', 'max': '3'},
                    {'action': 'scroll', 'amount': 2, 'max': 3}, {'action': 'scroll', 'amount': 2, 'max': 3}),
                'annotate_preview': ({'action': ' REMOVE ', 'ref': 'fixture-target', 'label': 'isolated'},
                    {'action': ' REMOVE ', 'ref': 'fixture-target', 'label': 'isolated'},
                    {'action': 'unpin', 'ref': 'fixture-target', 'text': 'isolated'}),
                'gui_tour': ({'action': 'start', 'surface': 'preview', 'steps': '[{"title":"isolated step"}]', 'step_index': '0'},
                    {'action': 'start', 'surface': 'preview', 'steps': [{'title': 'isolated step'}], 'step_index': 0},
                    {'action': 'start', 'surface': 'preview', 'steps': [{'title': 'isolated step'}], 'step_index': 0}),
                'set_theme': ({'mode': ' dark '}, {'mode': ' dark '}, {'mode': 'dark'}),
            }
            args, evaluated, sent = examples[tool]
            self.run_call(args=args)
            self.check(1)
            body = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)
            self.assertEqual(evaluated, body['arguments'])
            self.assertEqual(evaluated, self.posts[0]['args'])
            self.assertEqual(sent, self.renderer_events[0])
        elif kind.startswith('state_'):
            _, when = kind.split('_', 1)
            def change():
                module = self.modules[tool]
                if tool == 'annotate_preview':
                    self.enterContext(patch.dict(module.WIRE, {'add': 'unpin'}))
                elif tool == 'set_theme':
                    import re
                    self.enterContext(patch.object(module, '_HEX', re.compile('.*')))
                else:
                    key = 'PRESETS' if tool == 'gui_tour' else 'ACTIONS'
                    self.enterContext(patch.object(module, key, ('changed',)))
            if when == 'approval':
                self.on_prompt = change
            else:
                self.after_pre = lambda payload, result: change()
            self.run_call('ESCALATE' if when == 'approval' else 'ALLOW')
            self.check(0, issued=int(when == 'entry'), error=True)
            self.assertEqual([], self.leaf_entries)
        elif kind == 'callback_owner_changed':
            # Same bound method function, different owner: identity must still fail.
            other = SimpleNamespace(desktop_action=None)
            callback = RuntimeDesktopActionGateTests.desktop_action.__get__(other, type(other))
            self.on_prompt = lambda: setattr(self.agent, self.callback_attrs[tool], callback)
            self.run_call('ESCALATE')
            self.check(0, issued=0, error=True)
        else:
            RuntimeCallbackGateTests.case(self, tool, kind)

    def branch(self, tool, args, expected):
        self.tool = tool
        self.run_call(args=args)
        self.check(1)
        self.assertEqual(expected, self.renderer_events[0])
        self.assertEqual(1, len(self.leaf_entries))

    def invalid(self, tool, args):
        self.tool = tool
        self.run_call(args=args)
        self.check(1, callbacks=0, error=True)
        self.assertEqual(1, len(self.leaf_entries))


def _desktop_branch(tool, args, expected):
    def test(self):
        self.branch(tool, args, expected)
    return test


for _tool in RuntimeDesktopActionGateTests.tool_definitions:
    _kinds = ('allow', 'once', 'deny', 'user_deny', 'no_approval', 'timeout', 'cancelled',
              'deadline', 'stop', 'duplicate', 'executor_error', 'callback_error', 'normalization',
              'missing_callback', 'async_callback', 'plugin_off', 'direct', 'parallel', 'pre_skipped',
              'callable_object', 'plain_function', 'selection_changed', 'middleware_failure_pre_skipped',
              'direct_table_replaced', 'consumed_target_stays_pinned', 'state_approval', 'state_entry', 'callback_owner_changed')
    _targets = ('arguments', 'executor', 'agent', 'callback', 'handler', 'profile', 'platform', 'call_id')
    if _tool in RuntimeDesktopActionGateTests.tool_helpers:
        _targets += ('helper',)
    _kinds += tuple(when + '_' + target for when in ('approval', 'entry') for target in _targets)
    for _kind in _kinds:
        setattr(RuntimeDesktopActionGateTests, 'test_' + _tool + '_' + _kind, _runtime_callback_case(_tool, _kind))


_desktop_branches = {
    'drive_preview': [
        ({'action': verb}, {'action': verb}) for verb in ('elements', 'strobe', 'back', 'forward', 'reload')
    ] + [
        ({'action': verb, 'ref': 'fixture'}, {'action': verb, 'ref': 'fixture'}) for verb in ('click', 'hover')
    ] + [({'action': 'type', 'ref': 'fixture', 'text': 'isolated', 'submit': 'true'},
          {'action': 'type', 'ref': 'fixture', 'text': 'isolated', 'submit': True}),
         ({'action': 'press', 'ref': 'fixture', 'key': 'Enter'}, {'action': 'press', 'ref': 'fixture', 'key': 'Enter'}),
         ({'action': 'scroll', 'amount': '1', 'to': 'bottom'}, {'action': 'scroll', 'amount': 1, 'to': 'bottom'})],
    'annotate_preview': [
        ({'action': 'add', 'ref': 'fixture', 'label': 'isolated'}, {'action': 'pin', 'ref': 'fixture', 'text': 'isolated'}),
        ({'action': 'remove', 'ref': 'fixture'}, {'action': 'unpin', 'ref': 'fixture'}),
        ({'action': 'hold', 'ref': 'ignored'}, {'action': 'hold'}),
        ({'action': 'clear', 'ref': 'ignored'}, {'action': 'unpin'}),
    ],
    'gui_tour': [({'action': verb}, {'action': verb, 'surface': 'app'}) for verb in ('targets', 'start', 'next', 'prev', 'stop')]
        + [({'action': 'show', 'selector': '#fixture'}, {'action': 'show', 'surface': 'app', 'selector': '#fixture'}),
           ({'action': 'start', 'preset': 'quick'}, {'action': 'start', 'surface': 'app', 'preset': 'quick'}),
           ({'action': 'start', 'preset': 'full'}, {'action': 'start', 'surface': 'app', 'preset': 'full'})],
    'set_theme': [({'mode': 'dark'}, {'mode': 'dark'}), ({'accent': '#12abcd'}, {'accent': '#12abcd'}),
                  ({'layout': 'focus'}, {'layout': 'focus'}), ({'picker': 'accent'}, {'picker': 'accent'}),
                  ({'picker': 'layout'}, {'picker': 'layout'})],
}
for _tool, _branches in _desktop_branches.items():
    for _index, (_args, _expected) in enumerate(_branches):
        setattr(RuntimeDesktopActionGateTests, 'test_' + _tool + '_branch_' + str(_index),
                _desktop_branch(_tool, _args, _expected))


def _desktop_invalid(tool, args):
    def test(self):
        self.invalid(tool, args)
    return test


for _tool, _args_list in {
    'drive_preview': [{'action': 'click'}, {'action': 'press', 'ref': 'fixture'}, {'action': 'unknown'}],
    'annotate_preview': [{'action': 'add'}, {'action': 'remove'}, {'action': 'unknown'}],
    'gui_tour': [{'action': 'show'}, {'action': 'start', 'surface': 'preview'}, {'action': 'start', 'steps': []}],
    'set_theme': [{'mode': 'invalid'}, {'accent': 'invalid'}, {'picker': 'accent', 'mode': 'dark'}],
}.items():
    for _index, _args in enumerate(_args_list):
        setattr(RuntimeDesktopActionGateTests, 'test_' + _tool + '_invalid_' + str(_index), _desktop_invalid(_tool, _args))




class RuntimeHostExecutorGateTests(unittest.TestCase):
    """Real Host bodies and publisher, isolated native leaves and real preview helpers."""
    tools = ('desktop_preview', 'setup_beat', 'manage_connections', 'manage_catalog', 'setup_mcp')
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent', 'ctrlai_builtin_tools': list(tools)}
    setUpClass = RuntimeTodoGateTests.__dict__['setUpClass']
    tearDownClass = RuntimeTodoGateTests.__dict__['tearDownClass']
    register_native = RuntimeTodoGateTests.register_native
    approve = RuntimeTodoGateTests.approve
    arguments = {
        'desktop_preview': {'action': 'read', 'start': 0, 'count': 1},
        'setup_beat': {'beat': 'name', 'value': 'isolated user'},
        'manage_connections': {'action': 'connect', 'connectors': ['fixture']},
        'manage_catalog': {'action': 'install', 'items': [{'kind': 'plugin', 'id': 'fixture'}]},
        'setup_mcp': {'action': 'install', 'server': 'fixture'},
    }

    def setUp(self):
        from run_agent import AIAgent
        from tools import desktop_ui
        import tools.read_preview_tool
        import tools.preview_tool
        import tools.setup_beat_tool as beat
        import tools.connectors as connectors
        import tools.connectors.catalog_tool as catalog
        RuntimeSequentialSettlementTests.setUp(self)
        # Use the canonical Host Agent class without constructing API clients or sessions.
        agent = AIAgent.__new__(AIAgent)
        vars(agent).update(vars(self.agent))
        self.agent = agent
        self.agent.enabled_toolsets = []
        self.agent.valid_tool_names = set(self.tools)
        self.agent.platform = 'desktop'
        class IsolatedDB(dict):
            def get_session_model_config_value(self, *args):
                return None
        self.agent._session_db = IsolatedDB(transitions=[])
        self.agent.interrupt = lambda **kw: self.end_turns.append(kw)
        self.agent.read_preview_callback = self.read
        self.agent.setup_beat_callback = self.card
        self.agent.connection_callback = self.card
        self.tool, self.selected = None, None
        self.effects, self.cards, self.end_turns, self.leaves = [], [], [], []
        self.installations, self.settings_writes = [], []
        self.fault = None
        self.on_leaf = None
        desktop_ui.set_emitter(self.emit)
        self.addCleanup(desktop_ui.set_emitter, None)
        self.enterContext(patch.dict(os.environ, {'HERMES_UI_SESSION_ID': 'isolated-window'}))
        self.enterContext(patch.object(beat, 'setup_beat_tool', self.beat))
        self.enterContext(patch.object(connectors, 'manage_connections', self.connection))
        self.enterContext(patch.object(catalog, 'manage_catalog', self.catalog))
        self.raw_tools = []
        codes = {self.inline._RAW_INLINE_TOOL_EXECUTORS[name].__code__: name for name in self.tools}
        previous, threads = sys.getprofile(), threading.getprofile()
        def observe(frame, event, arg):
            if event == 'call' and frame.f_code in codes:
                self.raw_tools.append(codes[frame.f_code])
        sys.setprofile(observe); threading.setprofile(observe)
        self.addCleanup(sys.setprofile, previous)
        self.addCleanup(threading.setprofile, threads)
        resolve = executor._resolve_sequential_dispatch
        def select(*args):
            result = resolve(*args)
            self.selected = result.execute
            return result
        self.enterContext(patch.object(executor, '_resolve_sequential_dispatch', select))

    def enter_leaf(self, args, kwargs):
        record = self.links.lookup(self.sid, 'runtime-case')
        self.leaves.append((json.loads(json.dumps(args)), kwargs,
                            None if record is None else record['permit_state']))
        if self.on_leaf is not None:
            self.on_leaf()

    def card(self, payload):
        self.cards.append(payload)
        return {'answer': {'name': 'isolated user'}}

    def read(self, **kwargs):
        self.enter_leaf(kwargs, {})
        self.effects.append(('read', kwargs))
        if self.fault:
            raise RuntimeError('isolated native callback failure')
        return json.dumps({'text': 'isolated preview', 'total_chars': 16})

    def emit(self, sid, event, payload):
        self.enter_leaf(payload, {'window': sid})
        self.effects.append((event, dict(payload)))
        if self.fault:
            raise RuntimeError('isolated native emitter failure')

    def beat(self, args, **kwargs):
        self.enter_leaf(args, kwargs)
        kwargs['db']['transitions'].append(dict(args))
        kwargs['callback']({'beat': args['beat']})
        self.settings_writes.append({'isolated': True})
        kwargs['end_turn']()
        self.effects.append(('beat', dict(args)))
        if self.fault:
            raise RuntimeError('isolated onboarding failure')
        return json.dumps({'recorded': args['beat']})

    def connection(self, args, **kwargs):
        self.enter_leaf(args, kwargs)
        kwargs['connection_callback']({'targets': args.get('connectors')})
        self.effects.append(('connection', dict(args)))
        if self.fault:
            raise RuntimeError('isolated connection failure')
        return json.dumps({'targets': [{'name': 'mcp-fixture', 'kind': 'mcp', 'state': 'connected', 'tools': ['fixture']} ]})

    def catalog(self, args, **kwargs):
        self.enter_leaf(args, kwargs)
        kwargs['connection_callback']({'items': args.get('items')})
        if args['action'] == 'install':
            self.installations.append((self.registry.current_scope_key(), list(args['items'])))
        self.effects.append(('catalog', dict(args)))
        if self.fault:
            raise RuntimeError('isolated installer failure')
        return json.dumps({'results': [], 'installed': args.get('items', [])})

    def run_call(self, decision='ALLOW', *, args=None, call_id='runtime-case'):
        self.server.state['script'] = [controls.ready(decision)]
        args = self.arguments[self.tool] if args is None else args
        tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name=self.tool, arguments=json.dumps(args)))
        executor.execute_tool_calls_sequential(self.agent, SimpleNamespace(tool_calls=[tc]),
                                             self.messages, 'runtime-task', finalize=False)
        return self.messages[-1]

    def check(self, executed, issued, *, evaluated=True, error=False, extra_posts=0):
        self.assertEqual(executed, self.raw_tools.count(self.tool))
        expected_internal = executed if self.tool == 'setup_mcp' else 0
        if self.tool == 'setup_mcp':
            self.assertEqual(expected_internal, self.raw_tools.count('manage_connections'))
        self.assertEqual(executed, len(self.effects))
        self.assertEqual(executed, len(self.leaves))
        self.assertEqual((issued, executed if issued else 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        if executed:
            self.assertEqual('CONSUMED' if issued else None, self.leaves[0][2])
        record = self.links.lookup(self.sid, 'runtime-case')
        if evaluated:
            self.assertEqual(('EXECUTED' if executed else 'NOT_EXECUTED', 'ACKED', executed, executed),
                (record['execution'], record['callback_state'], record['entries'], record['exits']))
            self.assertEqual(1, len(self.server.state['posts']))
            self.assertEqual(1, len(self.server.state['result_posts']))
            self.assertEqual((1, 0), (self.links.counts['acked'], self.links.counts['post_duplicate']))
            result = json.loads(self.server.state['result_posts'][0][1])
            self.assertEqual((self.sid, 'runtime-case', record['execution']),
                             (result['session_id'], result['call_id'], result['execution']))
        self.assertEqual(1 + extra_posts, len(self.posts))
        parent_posts = [post for post in self.posts if post['tool_call_id'] == 'runtime-case']
        self.assertEqual(1, len(parent_posts))
        self.assertEqual((self.sid, 'runtime-case'), (parent_posts[0]['session_id'], parent_posts[0]['tool_call_id']))
        self.assertEqual(error, 'error' in json.loads(self.messages[-1]['content']))
        self.assertFalse(self.agent._tool_worker_threads)
        self.assertEqual(self.network_before, len(_network_attempts))
        if self.tool == 'setup_beat':
            self.assertEqual((executed, executed, executed),
                (len(self.agent._session_db['transitions']), len(self.settings_writes), len(self.end_turns)))
        if executed and not error and self.tool in ('manage_connections', 'setup_mcp'):
            self.assertEqual(['mcp-fixture'], self.agent.enabled_toolsets)
        if self.tool == 'manage_catalog':
            installed = executed if self.leaves and self.leaves[0][0].get('action') == 'install' else 0
            self.assertEqual(installed, len(self.installations))
            if installed:
                self.assertEqual((self.selected.profile, self.leaves[0][0]['items']), self.installations[0])
        if executed and self.tool == 'setup_mcp':
            self.assertEqual({'action': 'install', 'connectors': [{'name': 'fixture', 'mcp': True}]}, self.leaves[0][0])
            if evaluated:
                evaluated_args = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)['arguments']
                self.assertEqual(self.arguments[self.tool], evaluated_args)

    def case(self, tool, kind):
        self.tool = tool
        if kind in ('allow', 'once', 'deny', 'user_deny', 'timeout', 'cancelled', 'no_approval'):
            decision = {'allow': 'ALLOW', 'deny': 'DENY'}.get(kind, 'ESCALATE')
            self.choice = {'user_deny': 'deny', 'timeout': 'timeout', 'cancelled': 'cancelled'}.get(kind, 'once')
            if kind == 'no_approval':
                import ctrlai_adapter.allow_hook as allow
                self.enterContext(patch.object(allow, '_current_classic_cli_callback', return_value=None))
            self.on_prompt = lambda: self.assertEqual([], self.raw_tools)
            self.run_call(decision)
            entered = int(kind in ('allow', 'once'))
            self.check(entered, entered, error=not entered)
            self.assertEqual(int(decision == 'ESCALATE' and kind != 'no_approval'), len(self.prompts))
        elif kind in ('exception', 'exception_once'):
            self.fault = 'after_effect'
            self.run_call('ESCALATE' if kind.endswith('once') else 'ALLOW')
            self.check(1, 1, error=True)
            self.assertEqual('error', self.posts[0]['status'])
        elif kind in ('pre_skipped', 'middleware_failure'):
            self.manager._hooks['pre_tool_call'].clear()
            if kind == 'middleware_failure':
                def broken(**kwargs):
                    raise RuntimeError('isolated middleware failure')
                self.manager._middleware['tool_execution'] = [broken]
            self.run_call()
            self.check(0, 0, evaluated=False, error=True)
            self.assertEqual([], self.server.state['posts'])
            self.assertEqual([], self.server.state['result_posts'])
        elif kind == 'deadline':
            def expire(*unused):
                record = self.links._records[(self.sid, 'runtime-case')]
                self.links._clock = lambda: record.permit_deadline_at + 1
            self.after_pre = expire
            self.run_call()
            self.check(0, 1, error=True)
        elif kind == 'stop':
            from tools import interrupt
            def stop(*unused):
                interrupt.set_interrupt(True)
                self.addCleanup(interrupt.set_interrupt, False, threading.get_ident())
            self.after_pre = stop
            self.run_call()
            self.check(0, 1, error=True)
        elif kind == 'duplicate':
            original, duplicates = self.inline._execute_runtime, []
            def twice(*args, **kwargs):
                result = original(*args, **kwargs)
                duplicates.append(original(*args, **kwargs))
                return result
            with patch.object(self.inline, '_execute_runtime', side_effect=twice):
                self.run_call()
            self.check(1, 1)
            self.assertIn('error', json.loads(duplicates[0]))
        elif kind == 'direct':
            from agent.agent_runtime_helpers import invoke_tool
            result = invoke_tool(self.agent, tool, self.arguments[tool], 'runtime-task', tool_call_id='runtime-case',
                pre_tool_block_checked=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
            self.assertIn('error', json.loads(result))
            self.assertEqual([], self.effects)
            self.assertEqual(0, self.links.counts['permits_consumed'])
        elif kind == 'raw_direct':
            ctx = self.inline.InlineToolContext('runtime-task', 'runtime-case')
            with self.assertRaisesRegex(RuntimeError, 'authorized entry'):
                self.inline._RAW_INLINE_TOOL_EXECUTORS[tool](self.agent, self.arguments[tool], ctx)
            self.assertEqual([], self.effects)
            self.assertEqual(0, self.links.counts['permits_consumed'])
        elif kind in ('independent_call', 'independent_new_id', 'copied_context'):
            from agent.agent_runtime_helpers import invoke_tool
            denied = []
            def nested():
                self.on_leaf = None
                def invoke():
                    denied.append(invoke_tool(self.agent, tool, self.arguments[tool], 'runtime-task',
                        tool_call_id='child-call' if kind == 'independent_new_id' else 'runtime-case', pre_tool_block_checked=True,
                        skip_tool_request_middleware=True, skip_tool_execution_middleware=True))
                if kind == 'copied_context':
                    from contextvars import copy_context
                    context = copy_context()
                    worker = threading.Thread(target=lambda: context.run(invoke))
                    worker.start(); worker.join(5)
                    self.assertFalse(worker.is_alive())
                else:
                    invoke()
            self.on_leaf = nested
            self.run_call()
            self.check(1, 1, extra_posts=int(kind == 'independent_new_id'))
            self.assertIn('error', json.loads(denied[0]))
            if kind == 'independent_new_id':
                self.assertEqual('child-call', self.posts[0]['tool_call_id'])
        elif kind == 'plugin_off':
            for close in reversed(self.unloads):
                close()
            self.manager._hooks['pre_tool_call'].clear()
            self.run_call()
            self.check(1, 0, evaluated=False)
            self.assertEqual([], self.server.state['posts'])
        else:
            def mutate():
                if kind == 'executor':
                    self.selected.executor = lambda *a: self.fail('forged executor')
                elif kind == 'arguments':
                    self.payload['args']['changed'] = True
                elif kind == 'call_id':
                    self.selected.ctx.tool_call_id = 'foreign-call'
                elif kind == 'agent':
                    self.selected.agent = SimpleNamespace(**vars(self.agent))
                elif kind == 'profile':
                    self.enterContext(patch.object(self.registry, 'current_scope_key', return_value='foreign-profile'))
                elif kind in ('scope', 'scope_record'):
                    self.agent.disabled_toolsets.append('foreign-scope')
                    if kind == 'scope_record':
                        self.selected.scope_snapshot = self.inline._runtime_scope_snapshot(self.agent)
                else:
                    self.fail(kind)
            self.on_prompt = mutate
            self.run_call('ESCALATE')
            self.check(0, 0, error=True)


    def test_desktop_open_uses_existing_native_emitter(self):
        self.tool = 'desktop_preview'
        self.run_call('ESCALATE', args={'action': 'open', 'url': 'https://fixture.invalid', 'label': 'isolated'})
        self.check(1, 1)
        self.assertEqual(('preview.open', {'url': 'https://fixture.invalid', 'label': 'isolated'}), self.effects[0])
        self.assertEqual('isolated-window', self.leaves[0][1]['window'])

    def test_desktop_close_uses_existing_native_emitter(self):
        self.tool = 'desktop_preview'
        self.run_call(args={'action': 'close'})
        self.check(1, 1)
        self.assertEqual('preview.close', self.effects[0][0])
        self.assertEqual('isolated-window', self.leaves[0][1]['window'])

    def test_catalog_search_does_not_install(self):
        self.tool = 'manage_catalog'
        self.run_call('ESCALATE', args={'action': 'search', 'kind': 'plugin', 'query': 'fixture'})
        self.check(1, 1)
        self.assertEqual([], self.installations)

    def test_desktop_helper_replaced_during_approval_is_blocked(self):
        self.tool = 'desktop_preview'
        def replace():
            self.enterContext(patch.object(self.inline, '_read_preview', lambda *a: self.fail('changed helper')))
        self.on_prompt = replace
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)

    def test_desktop_consumed_call_uses_pinned_helper(self):
        import ctrlai_adapter.runtime_bridge as bridge
        self.tool = 'desktop_preview'
        controller = bridge._CONTROLLER
        original = controller.observe_runtime
        def observe(call, kind):
            original(call, kind)
            if kind == 'enter':
                self.enterContext(patch.object(self.inline, '_read_preview', lambda *a: self.fail('late helper')))
        with patch.object(controller, 'observe_runtime', side_effect=observe):
            self.run_call('ESCALATE')
        self.check(1, 1)

    def test_desktop_helper_cannot_run_after_parent_return(self):
        self.tool = 'desktop_preview'
        original = self.inline._execute_runtime
        attempts = []
        def run(*args, **kwargs):
            result = original(*args, **kwargs)
            call = self.inline.current_runtime_call(self.tool)
            self.assertIsNone(call.host_entry)
            with self.assertRaisesRegex(RuntimeError, 'invocation missing'):
                self.inline._read_preview(call.agent, args[3], call.ctx)
            attempts.append('refused')
            return result
        with patch.object(self.inline, '_execute_runtime', side_effect=run):
            self.run_call()
        self.check(1, 1)
        self.assertEqual(['refused'], attempts)


    def test_setup_mcp_helper_replaced_during_approval_is_blocked(self):
        self.tool = 'setup_mcp'
        def replace():
            self.enterContext(patch.object(self.inline, '_manage_connections', lambda *a: self.fail('changed delegate')))
        self.on_prompt = replace
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)

    def test_setup_mcp_consumed_call_uses_pinned_delegate(self):
        import ctrlai_adapter.runtime_bridge as bridge
        self.tool = 'setup_mcp'
        controller = bridge._CONTROLLER
        original = controller.observe_runtime
        def observe(call, kind):
            original(call, kind)
            if kind == 'enter':
                self.enterContext(patch.object(self.inline, '_manage_connections', lambda *a: self.fail('late delegate')))
        with patch.object(controller, 'observe_runtime', side_effect=observe):
            self.run_call('ESCALATE')
        self.check(1, 1)


def _host_executor_case(tool, kind):
    def test(self):
        self.case(tool, kind)
    return test


for _tool in RuntimeHostExecutorGateTests.tools:
    for _kind in ('allow', 'once', 'deny', 'user_deny', 'timeout', 'cancelled', 'no_approval',
                  'exception', 'exception_once', 'pre_skipped', 'middleware_failure', 'deadline', 'stop',
                  'duplicate', 'direct', 'raw_direct', 'plugin_off', 'executor', 'arguments', 'call_id',
                  'agent', 'profile', 'scope', 'scope_record', 'independent_call', 'independent_new_id', 'copied_context'):
        setattr(RuntimeHostExecutorGateTests, 'test_' + _tool + '_' + _kind, _host_executor_case(_tool, _kind))


class RuntimeResourceGateTests(unittest.TestCase):
    """Real Host selection and publisher with isolated SQLite and memory files."""
    tools = ('session_search', 'memory')
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent', 'ctrlai_builtin_tools': list(tools)}
    setUpClass = RuntimeTodoGateTests.__dict__['setUpClass']
    tearDownClass = RuntimeTodoGateTests.__dict__['tearDownClass']
    register_native = RuntimeTodoGateTests.register_native
    approve = RuntimeTodoGateTests.approve
    arguments = {
        'session_search': {'session_id': 'isolated-history'},
        'memory': {'action': 'add', 'target': 'memory', 'content': 'isolated resource note'},
    }

    def setUp(self):
        from hermes_state import SessionDB
        from run_agent import AIAgent
        from tools.memory_tool import MemoryStore
        self.modules = {name: importlib.import_module(module) for name, module in (
            ('session_search', 'tools.session_search_tool'), ('memory', 'tools.memory_tool'))}
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(dir=_home.name, prefix='resources-'))
        (Path(self.tmp) / 'config.yaml').write_text('plugins:\n  hook_callback_timeout: 0\n')
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': self.tmp}))
        RuntimeSequentialSettlementTests.setUp(self)
        self.db = SessionDB(Path(self.tmp) / 'state.db')
        self.addCleanup(self.db.close)
        self.db.create_session('isolated-history', 'cli')
        self.message_id = self.db.append_message('isolated-history', 'user', 'isolated archived note')
        self.agent._session_db = self.db
        self.agent._get_session_db_for_recall = AIAgent._get_session_db_for_recall.__get__(self.agent)
        self.agent._memory_store = MemoryStore()
        # A real profile resolver and real MemoryStore; every file stays in this test Home.
        self.agent.enabled_toolsets = None
        self.agent.valid_tool_names = set(self.tools)
        self.agent.platform = 'desktop'
        self.tool, self.selected = None, None
        self.leaf_entries, self.db_reads = [], []
        leaf_codes = {getattr(self.modules[name], fn).__code__ for name, fn in (
            ('session_search', 'session_search'), ('memory', 'memory_tool'))}
        raw_codes = {self.inline._RAW_INLINE_TOOL_EXECUTORS[name].__code__ for name in self.tools}
        db_code = type(self.db).get_session.__code__
        write_code = MemoryStore._write_file.__code__
        self.memory_writes = []
        previous, threads = sys.getprofile(), threading.getprofile()
        def observe(frame, event, arg):
            if event != 'call':
                return
            if frame.f_code in raw_codes:
                self.raw_entries.append(frame.f_locals['agent'])
            if frame.f_code in leaf_codes:
                self.leaf_entries.append(frame.f_code.co_name)
            if frame.f_code is db_code:
                self.db_reads.append(frame.f_locals['self'])
            if frame.f_code is write_code:
                self.memory_writes.append(frame.f_locals['path'])
        sys.setprofile(observe); threading.setprofile(observe)
        self.addCleanup(sys.setprofile, previous)
        self.addCleanup(threading.setprofile, threads)
        resolve = executor._resolve_sequential_dispatch
        def select(*args):
            result = resolve(*args)
            self.selected = result.execute
            return result
        self.enterContext(patch.object(executor, '_resolve_sequential_dispatch', select))

    def run_call(self, decision='ALLOW', *, args=None, call_id='runtime-case'):
        self.server.state['script'] = [controls.ready(decision)]
        args = self.arguments[self.tool] if args is None else args
        tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name=self.tool, arguments=json.dumps(args)))
        executor.execute_tool_calls_sequential(self.agent, SimpleNamespace(tool_calls=[tc]),
                                             self.messages, 'runtime-task', finalize=False)
        return self.messages[-1]

    def check(self, executed, issued, *, evaluation=True, error=False, leaf=None):
        self.assertEqual(executed, len(self.raw_entries))
        self.assertEqual(executed if leaf is None else leaf, len(self.leaf_entries))
        self.assertEqual((issued, executed), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        record = self.links.lookup(self.sid, 'runtime-case')
        self.assertEqual(('EXECUTED' if executed else 'NOT_EXECUTED', 'ACKED' if evaluation else 'NOT_REQUIRED'),
                         (record['execution'], record['callback_state']))
        self.assertEqual((executed, executed), (record['entries'], record['exits']))
        self.assertEqual(1, len(self.posts))
        self.assertEqual((self.sid, 'runtime-case'), (self.posts[0]['session_id'], self.posts[0]['tool_call_id']))
        self.assertEqual(int(evaluation), len(self.server.state['posts']))
        self.assertEqual(int(evaluation), len(self.server.state['result_posts']))
        self.assertEqual(int(evaluation), self.links.counts['acked'])
        self.assertEqual(0, self.links.counts['post_duplicate'])
        if evaluation:
            result = json.loads(self.server.state['result_posts'][0][1])
            self.assertEqual((self.sid, 'runtime-case', record['execution']),
                             (result['session_id'], result['call_id'], result['execution']))
        self.assertEqual('blocked' if not issued else ('error' if error else 'ok'), self.posts[0]['status'])
        self.assertEqual(error, 'error' in json.loads(self.messages[-1]['content']))
        if self.tool == 'session_search':
            self.assertEqual(bool(executed and self.fault != 'before_write'), bool(self.db_reads))
            self.assertTrue(all(db is self.db for db in self.db_reads))
        elif self.tool == 'memory':
            self.assertEqual(executed if self.fault != 'before_write' else 0, len(self.memory_writes))
            if executed and self.fault != 'before_write':
                self.assertIn('isolated resource note', (Path(self.tmp) / 'memories/MEMORY.md').read_text())
        self.assertFalse(self.agent._tool_worker_threads)
        self.assertEqual(self.network_before, len(_network_attempts))

    def mutate(self, kind):
        if kind == 'arguments':
            self.payload['args']['unexpected'] = True
        elif kind == 'executor':
            self.selected.executor = lambda *a: self.fail('forged executor')
        elif kind == 'agent':
            self.selected.agent = SimpleNamespace(**vars(self.agent))
        elif kind == 'profile':
            self.enterContext(patch.object(self.registry, 'current_scope_key', return_value='foreign-profile'))
        elif kind == 'call_id':
            self.selected.ctx.tool_call_id = 'foreign-call'
        elif kind == 'resource':
            if self.tool == 'session_search':
                self.agent._session_db = None
            elif self.tool == 'memory':
                self.agent._memory_manager = SimpleNamespace()
        elif kind == 'state':
            if self.tool == 'session_search':
                self.addCleanup(setattr, self.db, 'db_path', self.db.db_path)
                self.db.db_path = Path(self.tmp) / 'other.db'
            elif self.tool == 'memory':
                self.agent._memory_store.memory_entries.append('changed while approving')
        elif kind == 'function':
            fn = {'session_search': 'session_search', 'memory': 'memory_tool'}[self.tool]
            self.enterContext(patch.object(self.modules[self.tool], fn, lambda **kw: self.fail('changed function')))
        else:
            self.fail(kind)

    def case(self, tool, kind):
        self.tool = tool
        if kind in ('allow', 'once', 'deny', 'user_deny', 'timeout', 'cancelled', 'no_approval'):
            decision = {'allow': 'ALLOW', 'deny': 'DENY'}.get(kind, 'ESCALATE')
            self.choice = {'user_deny': 'deny', 'timeout': 'timeout', 'cancelled': 'cancelled'}.get(kind, 'once')
            if kind == 'no_approval':
                import ctrlai_adapter.allow_hook as allow
                self.enterContext(patch.object(allow, '_current_classic_cli_callback', return_value=None))
            if decision == 'ESCALATE':
                self.on_prompt = lambda: self.assertEqual([], self.raw_entries)
            self.run_call(decision)
            executed = int(kind in ('allow', 'once'))
            self.check(executed, executed, error=not executed)
        elif kind in ('exception', 'exception_once'):
            self.fault = 'before_write'
            self.run_call('ESCALATE' if kind == 'exception_once' else 'ALLOW')
            self.check(1, 1, error=True, leaf=0)
        elif kind in ('after_exception', 'after_exception_once'):
            self.fault = 'after_write'
            self.run_call('ESCALATE' if kind == 'after_exception_once' else 'ALLOW')
            # Mutation/DB query already happened: execution evidence must survive.
            self.check(1, 1, error=True)
            self.assertEqual('raise', self.links.lookup(self.sid, 'runtime-case')['exit_kind'])
        elif kind == 'deadline':
            def expire(*unused):
                record = self.links._records[(self.sid, 'runtime-case')]
                self.links._clock = lambda: record.permit_deadline_at + 1
            self.after_pre = expire
            self.run_call()
            self.check(0, 1, error=True)
        elif kind == 'duplicate_dispatch':
            original, duplicates = self.inline._execute_runtime, []
            def twice(*args, **kwargs):
                result = original(*args, **kwargs)
                duplicates.append(original(*args, **kwargs))
                return result
            with patch.object(self.inline, '_execute_runtime', side_effect=twice):
                self.run_call()
            self.check(1, 1)
            self.assertIn('error', json.loads(duplicates[0]))
        elif kind == 'direct':
            from agent.agent_runtime_helpers import invoke_tool
            result = invoke_tool(self.agent, tool, self.arguments[tool], 'runtime-task', tool_call_id='runtime-case',
                pre_tool_block_checked=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
            self.assertIn('error', json.loads(result))
            self.assertEqual((0, 0), (len(self.raw_entries), self.links.counts['permits_consumed']))
        elif kind == 'missing_resource':
            self.mutate('resource')
            self.run_call()
            self.check(0, 0, evaluation=False, error=True)
        elif kind == 'middleware_failure':
            def broken(**kwargs):
                raise RuntimeError('isolated middleware failure')
            self.manager._middleware['tool_execution'] = [broken]
            self.manager._hooks['pre_tool_call'].clear()
            self.run_call()
            self.assertEqual((0, 0, 0), (len(self.raw_entries), self.links.counts['permits_consumed'], len(self.server.state['result_posts'])))
        elif kind == 'skip_pre':
            self.manager._hooks['pre_tool_call'].clear()
            self.run_call()
            self.assertEqual((0, 0, 0), (len(self.raw_entries), self.links.counts['permits_consumed'], len(self.server.state['result_posts'])))
        elif kind == 'cancel_before_entry':
            from tools import interrupt
            self.after_pre = lambda *a: interrupt.set_interrupt(True)
            self.run_call()
            self.check(0, 1, error=True)
        elif kind == 'replay':
            self.run_call()
            self.run_call()
            self.assertEqual((1, 1, 1), (len(self.raw_entries), self.links.counts['permits_consumed'], len(self.server.state['result_posts'])))
        elif kind == 'plugin_off':
            for close in reversed(self.unloads):
                close()
            self.manager._hooks['pre_tool_call'].clear()
            self.run_call()
            self.assertEqual(1, len(self.raw_entries))
            self.assertEqual(1, len(self.leaf_entries))
            self.assertEqual(0, self.links.counts['permits_consumed'])
            self.assertEqual([], self.server.state['posts'])
            self.assertNotIn('error', json.loads(self.messages[-1]['content']))
        else:
            self.on_prompt = lambda: self.mutate(kind)
            self.run_call('ESCALATE')
            self.check(0, 0, error=True)


    def test_session_search_cross_profile_is_not_opened(self):
        self.tool = 'session_search'
        for args in ({'profile': 'foreign', 'query': 'note'}, {'session_id': 'foreign/history'}):
            self.run_call(args=args)
            self.assertEqual([], self.raw_entries)
            self.assertEqual([], self.db_reads)
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual(0, self.links.counts['permits_consumed'])


    def test_session_search_getter_change_is_blocked(self):
        self.tool = 'session_search'
        self.on_prompt = lambda: setattr(self.agent, '_get_session_db_for_recall', lambda: self.fail('late getter'))
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)

    def test_memory_store_method_change_is_blocked(self):
        self.tool = 'memory'
        self.on_prompt = lambda: setattr(self.agent._memory_store, 'add', lambda *a: self.fail('late store method'))
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)

    def test_memory_directory_change_is_blocked(self):
        self.tool = 'memory'
        self.on_prompt = lambda: os.environ.update(HERMES_HOME=self.tmp + '/changed')
        # Return to the original Host profile for its result publisher. The approval
        # validation has already rejected the changed execution directory.
        self.after_pre = lambda *unused: os.environ.update(HERMES_HOME=self.tmp)
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)


    def test_session_search_discovery_uses_bound_database(self):
        self.tool = 'session_search'
        self.run_call(args={'query': 'archived', 'limit': '2'})
        self.check(1, 1)
        payload = json.loads(self.messages[-1]['content'])
        self.assertTrue(payload['success'])
        self.assertIn('isolated-history', json.dumps(payload))
        evaluated = json.loads(self.router.store._records[(self.sid, 'runtime-case')].payload)['arguments']
        self.assertEqual({'query': 'archived', 'limit': 2}, evaluated)
        self.assertEqual(evaluated, self.posts[0]['args'])

    def test_session_search_scroll_uses_bound_database(self):
        self.tool = 'session_search'
        self.run_call(args={'session_id': 'isolated-history', 'around_message_id': self.message_id, 'window': 1})
        self.check(1, 1)
        self.assertIn('isolated archived note', self.messages[-1]['content'])


    def test_resource_snapshot_replacement_cannot_change_approval(self):
        self.tool = 'memory'
        def replace():
            import ctrlai_adapter.runtime_bridge as bridge
            self.agent._memory_store.memory_entries.append('changed after approval')
            # Even a replacement Host capture cannot rewrite the gate's dependencies.
            controller = bridge._CONTROLLER
            self.selected.context_refs = controller.capture_runtime_context(self.selected)
        self.on_prompt = replace
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)

    def test_memory_batch_uses_bound_store_and_directory(self):
        self.tool = 'memory'
        self.run_call(args={'target': 'memory', 'operations': [
            {'action': 'add', 'content': 'isolated resource note'}, {'action': 'add', 'content': 'second note'}]})
        self.check(1, 1)
        self.assertEqual(['isolated resource note', 'second note'], self.agent._memory_store.memory_entries)


    def test_replaced_memory_resolver_is_never_invoked_by_validation(self):
        self.tool = 'memory'
        def replace():
            self.enterContext(patch.object(self.modules['memory'], 'get_memory_dir',
                                           lambda: self.fail('unapproved resolver invoked')))
        self.on_prompt = replace
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)


    def test_session_search_connection_callee_change_is_blocked(self):
        self.tool = 'session_search'
        def replace():
            self.db._conn.execute = lambda *a, **k: self.fail('unapproved database callee')
            self.addCleanup(delattr, self.db._conn, 'execute')
        self.on_prompt = replace
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)

    def test_session_search_row_factory_change_is_blocked(self):
        self.tool = 'session_search'
        def replace():
            self.addCleanup(setattr, self.db._conn, 'row_factory', self.db._conn.row_factory)
            self.db._conn.row_factory = lambda *a: self.fail('unapproved row factory')
        self.on_prompt = replace
        self.run_call('ESCALATE')
        self.check(0, 0, error=True)


def _resource_case(tool, kind):
    def test(self):
        self.case(tool, kind)
    return test


for _tool in RuntimeResourceGateTests.tools:
    for _kind in ('allow', 'once', 'deny', 'user_deny', 'timeout', 'cancelled', 'no_approval',
                  'exception', 'exception_once', 'after_exception', 'after_exception_once', 'skip_pre', 'cancel_before_entry', 'replay', 'plugin_off',
                  'deadline', 'duplicate_dispatch', 'direct', 'missing_resource', 'middleware_failure',
                  'arguments', 'executor', 'agent', 'profile', 'call_id', 'resource', 'state', 'function'):
        setattr(RuntimeResourceGateTests, 'test_' + _tool + '_' + _kind, _resource_case(_tool, _kind))


class UnboundRuntimeSequentialGateTests(unittest.TestCase):
    """Unbound special executors cannot borrow an existing Runtime permit contract."""
    tools = ('session_search', 'memory', 'desktop_preview', 'setup_beat',
             'manage_connections', 'manage_catalog', 'setup_mcp')
    builtin_settings = {'ctrlai_builtin_agent_id': 'hermes-local-agent', 'ctrlai_builtin_tools': list(tools)}
    setUpClass = RuntimeTodoGateTests.__dict__['setUpClass']
    tearDownClass = RuntimeTodoGateTests.__dict__['tearDownClass']
    register_native = RuntimeTodoGateTests.register_native
    approve = RuntimeTodoGateTests.approve

    def setUp(self):
        RuntimeSequentialSettlementTests.setUp(self)
        self.agent.enabled_toolsets = None
        self.agent.valid_tool_names = set(self.tools)
        self.agent.platform = 'desktop'
        self.raw_calls = []
        codes = {self.inline._RAW_INLINE_TOOL_EXECUTORS[name].__code__ for name in self.tools}
        previous, threads = sys.getprofile(), threading.getprofile()
        def observe(frame, event, arg):
            if event == 'call' and frame.f_code in codes:
                self.raw_calls.append(frame.f_code.co_name)
        sys.setprofile(observe); threading.setprofile(observe)
        self.addCleanup(sys.setprofile, previous)
        self.addCleanup(threading.setprofile, threads)

    def refuse(self, name, *, skip_pre):
        # This response must never be requested: these targets have no verified
        # pre-bound invocation. A ready server is not permission by itself.
        self.server.state['script'] = [controls.ready('ALLOW')]
        if skip_pre:
            self.manager._hooks['pre_tool_call'].clear()
        arguments = {
            'session_search': {'query': 'isolated fixture'},
            'memory': {'action': 'add', 'target': 'memory', 'content': 'isolated fixture'},
            'desktop_preview': {'action': 'read', 'start': 0, 'count': 1},
            'setup_beat': {'beat': 'next'},
            'manage_connections': {'action': 'status'},
            'manage_catalog': {'action': 'search', 'query': 'isolated fixture'},
            'setup_mcp': {'action': 'install', 'server': 'isolated-fixture'},
        }
        tc = SimpleNamespace(id='unbound-runtime-case',
            function=SimpleNamespace(name=name, arguments=json.dumps(arguments[name])))
        executor.execute_tool_calls_sequential(self.agent, SimpleNamespace(tool_calls=[tc]),
                                             self.messages, 'runtime-task', finalize=False)
        self.assertEqual([], self.raw_calls)
        self.assertEqual([], self.executor_threads)
        self.assertEqual([], self.prompts)
        self.assertEqual((0, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual([], self.server.state['result_posts'])
        self.assertEqual(0, self.links.counts['callback_attempts'])
        self.assertEqual(1, len(self.posts))
        self.assertEqual((self.sid, 'unbound-runtime-case'),
                         (self.posts[0]['session_id'], self.posts[0]['tool_call_id']))
        self.assertIn('error', json.loads(self.messages[-1]['content']))
        self.assertEqual('unbound-runtime-case', self.messages[-1]['tool_call_id'])
        record = self.links.lookup(self.sid, 'unbound-runtime-case')
        if skip_pre:
            self.assertIsNone(record)
        else:
            self.assertEqual(('NOT_EXECUTED', 'NOT_REQUIRED', None, 0, 0),
                (record['execution'], record['callback_state'], record['evaluation_id'], record['entries'], record['exits']))
        self.assertFalse(self.agent._tool_worker_threads)
        self.assertEqual(self.network_before, len(_network_attempts))


def _unbound_runtime_case(tool, skip_pre):
    def test(self):
        self.refuse(tool, skip_pre=skip_pre)
    return test


for _tool in UnboundRuntimeSequentialGateTests.tools:
    for _skip_pre in (False, True):
        setattr(UnboundRuntimeSequentialGateTests, 'test_' + _tool + ('_without_pre' if _skip_pre else '_unbound'),
                _unbound_runtime_case(_tool, _skip_pre))


def _runtime_todo_mutation(kind, *, during_approval):
    def test(self):
        def mutate():
            from tools.todo_tool import TodoStore
            if kind == 'executor':
                self.selected.executor = lambda agent, args, ctx: self.raw_entries.append('forged')
            elif kind == 'raw_executor':
                patcher = patch.dict(self.inline._RAW_INLINE_TOOL_EXECUTORS, {'todo_list': lambda *a: None})
                self.enterContext(patcher)
            elif kind == 'agent':
                self.selected.agent = SimpleNamespace(**vars(self.agent))
            elif kind == 'agent_session':
                self.agent.session_id = 'other-session'
            elif kind == 'store':
                self.agent._todo_store = TodoStore()
            elif kind == 'call_id':
                self.selected.ctx.tool_call_id = 'other-call'
            elif kind == 'scope':
                self.enterContext(patch.object(self.registry, 'current_scope_key', return_value='other-profile'))
        if during_approval:
            self.on_prompt = mutate
            self.invoke(decision='ESCALATE')
        else:
            self.after_pre = lambda payload, result: mutate()
            self.invoke()
        self.assert_execution(0, issued=0 if during_approval else 1)
    return test


for _mutation in ('executor', 'raw_executor', 'agent', 'agent_session', 'store', 'call_id', 'scope'):
    for _during in (True, False):
        setattr(RuntimeTodoGateTests, 'test_mutation_' + _mutation + ('_approval' if _during else '_entry'),
                _runtime_todo_mutation(_mutation, during_approval=_during))


def _host_target_mutation(kind, *, after_bind=False):
    def test(self):
        def mutate(job, record):
            if kind == 'arguments':
                record.async_call[2]['urls'].append('changed after Host prepare')
            elif kind == 'handler':
                self.entry.handler.original = lambda args, **kw: None
            elif kind == 'entry':
                self.registry.register(name='web_extract', toolset='web', schema=self.entry.schema,
                                       handler=self.entry.handler, is_async=True)
            elif kind == 'is_async':
                self.entry.is_async = False
            elif kind == 'scope':
                patcher = patch.object(self.registry, 'current_scope_key', return_value='foreign-scope')
                patcher.start()
                self.addCleanup(patcher.stop)
        if after_bind:
            self.worker_action = mutate
            self.invoke()
        else:
            self.invoke(action=mutate)
        self.assert_execution(0)
    return test


for _kind in ('arguments', 'handler', 'entry', 'is_async', 'scope'):
    setattr(HostAsyncHandoffAgentTests, 'test_host_target_change_' + _kind, _host_target_mutation(_kind))
    setattr(HostAsyncHandoffAgentTests, 'test_host_target_change_after_bind_' + _kind,
            _host_target_mutation(_kind, after_bind=True))


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        _home.cleanup()
