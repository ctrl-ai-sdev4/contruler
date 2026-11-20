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
