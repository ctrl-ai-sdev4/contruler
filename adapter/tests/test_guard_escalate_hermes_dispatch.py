"""Adapter ESCALATE through unchanged Hermes dispatch, with memory-only Tools and CLI.

Explicit isolated process required. Reuses the built-in control harness's
scripted loopback ARSF; no real Guard, CLI, terminal, file or MCP execution.
Human elapsed-time tests advance an injected clock without sleeping.
The main re-registration bypass AFTER the last hook remains outside this fix.
"""
import importlib
import json
import linecache
from contextlib import contextmanager
from pathlib import Path
import sys
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_builtin_control_hermes_dispatch as builtins  # noqa: E402

STANDALONE = __name__ == '__main__'
base, gld, gcd = builtins.base, builtins.gld, builtins.gcd
if STANDALONE:
    # Expected red tests need traceback lines without reading files under the I/O guard.
    linecache.getlines(str(Path(__file__).resolve()))
    gld.APPROVAL_SOURCE = gld.APPROVAL_PATH.read_bytes()


def synthetic_terminal(args, **kwargs):
    builtin_calls.append(('terminal', dict(args)))
    return TERMINAL_RESULT


@unittest.skipUnless(STANDALONE, 'Explicit isolated execution required')
class GuardEscalateDispatchTests(unittest.TestCase):
    url = None
    control_token, result_token = gld.CONTROL_TOKEN, gld.RESULT_TOKEN
    scripted = True
    builtin_tools = ['terminal', 'read_file', 'write_file']
    fresh_state = builtins.BuiltinLoopDispatchTests.__dict__['fresh_state']
    setUpClass = classmethod(builtins.BuiltinLoopDispatchTests.setUpClass.__func__)
    register_builtin = builtins.BuiltinLoopDispatchTests.register_builtin
    register_tool = builtins.BuiltinLoopDispatchTests.register_tool
    tearDown = builtins.BuiltinLoopDispatchTests.tearDown
    drain = builtins.BuiltinLoopDispatchTests.drain
    fake_handler = builtins.BuiltinLoopDispatchTests.fake_handler
    view = builtins.BuiltinLoopDispatchTests.view
    sent = builtins.BuiltinLoopDispatchTests.sent
    script = builtins.BuiltinLoopDispatchTests.script
    entry_handler = builtins.BuiltinLoopDispatchTests.entry_handler

    def install_adapter(self, builtin_tools):
        self.manager._middleware.clear()
        manifest = self.plugins.PluginManifest(name='ctrlai_adapter', source='user')
        context = self.plugins.PluginContext(manifest, self.manager)
        original_register = self.adapter.register

        def register(ctx):
            # Keep the existing config/Hook fixture, use Hermes' real public middleware registration.
            def register_middleware(kind, callback):
                handle = context.register_middleware(kind, callback)
                self.addCleanup(handle.dispose)
                return handle
            ctx.register_middleware = register_middleware
            original_register(ctx)

        with patch.object(self.adapter, 'register', side_effect=register):
            builtins.BuiltinLoopDispatchTests.install_adapter(self, builtin_tools)
        self.assertIsNotNone(self.router.approval_scope)

    def invoke(self, tool, args, call_id, *, session_id=None, outer=True, frame_updates=None):
        def dispatch(final_args):
            return builtins.BuiltinLoopDispatchTests.invoke(
                self, tool, final_args, call_id, session_id=session_id)
        if not outer:
            return dispatch(args)
        middleware = importlib.import_module('hermes_cli.middleware')
        # Model the Agent's ordering with Hermes' unchanged public middleware runner.
        ids = dict(task_id='synthetic_task', session_id=session_id or self.session_id,
                   tool_call_id=call_id, turn_id='synthetic_turn', api_request_id='synthetic_api')
        ids.update(frame_updates or {})
        return middleware.run_tool_execution_middleware(tool, args, dispatch, **ids)

    def setUp(self):
        builtins.BuiltinLoopDispatchTests.setUp(self)
        self.control = importlib.import_module('ctrlai_adapter.guard_control')
        self.wait = importlib.import_module('tools.approval_human_wait')
        self.enterContext(patch.object(self.wait, 'human_wait_ceiling', return_value=360.0))
        key_token = self.approval.set_current_session_key('synthetic-cli-approval-session')
        self.addCleanup(self.approval.reset_current_session_key, key_token)
        self.stop = False
        self.links.stop_requested = lambda: self.stop
        self.choice, self.on_prompt = 'once', None
        self.prompts = []

        class CLIModalMixin:
            def _approval_callback(owner, command, description, **flags):
                self.prompts.append((command, description, flags))
                pending = self.links.lookup(*self.routed_ids)
                self.assertEqual(('pending', None, None, None, 'UNDECIDED'),
                                 (pending['user_decision'], pending['permit_state'], pending['permitted'],
                                  pending['execution'], pending['callback_state']))
                self.assertGreater(self.wait._human_wait_states[self.approval.get_current_session_key()].pending, 0)
                if self.on_prompt is not None:
                    self.on_prompt()
                if isinstance(self.choice, BaseException):
                    raise self.choice
                return self.choice

        class HermesCLI(CLIModalMixin):
            pass

        class Application:
            pass

        app = Application()
        app.is_running, app.loop = True, SimpleNamespace(is_running=lambda: True)
        self.owner = HermesCLI()
        self.owner._app = app
        terminal = ModuleType('tools.terminal_tool')
        terminal.__file__ = str(base.HERMES_SOURCE / 'tools/terminal_tool.py')
        terminal.registry, terminal.builtin_calls = self.registry, self.builtin_calls
        terminal.TERMINAL_RESULT = json.dumps({'output': 'synthetic terminal'})
        terminal._handle_terminal = FunctionType(synthetic_terminal.__code__, vars(terminal), '_handle_terminal')
        terminal._get_approval_callback = Mock(return_value=self.owner._approval_callback)
        self.terminal = terminal
        self.enterContext(patch.dict(sys.modules, {
            'tools.terminal_tool': terminal,
            'cli': base.stub('cli', HermesCLI=HermesCLI),
            'hermes_cli.cli_modal_mixin': base.stub('hermes_cli.cli_modal_mixin', CLIModalMixin=CLIModalMixin),
            'prompt_toolkit.application.application': base.stub('prompt_toolkit.application.application',
                                                              Application=Application),
        }))
        self.enterContext(patch.object(self.approval, '_is_interactive_cli', return_value=True))
        self.enterContext(patch.object(self.approval, '_no_user_can_answer', return_value=False))
        self.register_builtin(terminal._handle_terminal, 'terminal', 'terminal')
        self.addCleanup(self.registry.deregister, 'terminal')
        connectors = sys.modules['tools.connectors']
        previous = connectors.is_connector_name
        self.enterContext(patch.object(connectors, 'is_connector_name',
                                       lambda name: False if name == 'terminal' else previous(name)))
        original = self.manager._hooks['pre_tool_call'][0]

        def hook(**kwargs):
            self.routed_args = kwargs['args']
            self.routed_ids = (kwargs['session_id'], kwargs['tool_call_id'])
            result = original(**kwargs)
            if self.after_router is not None:
                self.after_router(kwargs, result)
            return result

        self.manager._hooks['pre_tool_call'] = [hook]
        self.script(gcd.ready('ESCALATE'))

    def intake(self, cid):
        return self.router.store._records[(self.session_id, cid)]

    def assert_settled(self, cid, executed, calls):
        v = self.view(cid)
        self.assertEqual(('EXECUTED' if executed else 'NOT_EXECUTED', 'ACKED', calls, calls),
                         (v['execution'], v['callback_state'], v['entries'], v['exits']))
        self.assertEqual(('ESCALATE', 'REQUEST_USER_DECISION'),
                         (self.intake(cid).control_decision, self.intake(cid).control_directive))
        self.assertEqual(v['execution'], self.sent(cid)['execution'])
        self.assertEqual(cid, self.sent(cid)['call_id'])
        return v

    def use_clock(self):
        clock = SimpleNamespace(now=1000.0)
        tick = lambda: clock.now
        self.links._clock = tick
        original = self.control.run_guard_control
        self.enterContext(patch.object(self.control, 'run_guard_control',
                                       side_effect=lambda **kw: original(**kw, clock=tick)))
        return clock

    def invoke_mcp_with_approval_frame(self, args, call_id):
        """Supply TC-1's frame precondition without changing product middleware.

        Retain the stage-1 explicit-frame fixture. This test-only middleware
        binds the existing frame format; capture/active, the router, approval,
        LinkTable and HandlerProbe all remain product code. It does not test
        automatic MCP frame creation by ClassicApprovalScope.
        """
        scope = self.router.approval_scope
        manifest = self.plugins.PluginManifest(name='mcp_approval_frame_fixture', source='user')
        context = self.plugins.PluginContext(manifest, self.manager)

        def middleware(*, tool_name, args, next_call, **payload):
            ids = tuple(payload.get(key, '') for key in
                        ('task_id', 'session_id', 'tool_call_id', 'turn_id', 'api_request_id'))
            frame = (gld.threading.get_ident(), tool_name, ids)
            token = scope.current.set(frame)
            try:
                self.assertIs(frame, scope.capture(tool_name, ids))
                self.assertTrue(scope.active(frame))
                return next_call(args)
            finally:
                scope.current.reset(token)

        handle = context.register_middleware('tool_execution', middleware)
        try:
            self.assertTrue(handle.active)
            return self.invoke(gld.SEARCH, args, call_id)
        finally:
            handle.dispose()

    def assert_native_mcp_boundary(self, tool=gld.SEARCH, server=gld.SERVER, original='search_gmail_messages'):
        identity = self.hreg.observe_registered_mcp_identity(tool)
        self.assertTrue(identity.matches_at_lookup, identity.reason)
        self.assertEqual((tool, server, original),
                         (identity.registry_name, identity.server_name, identity.original_tool_name))
        gate = self.entry_handler(tool)
        self.assertIsInstance(gate, self.hreg.HandlerProbe)
        self.assertIs(self.originals[tool], gate.original)
        self.assertEqual(self.links.authorize_entry, self.hreg._GATE)

    def test_mcp_escalate_once_dispatches_once_and_is_acked(self):
        """TC-1: once flow and its MCP-only middleware registration prerequisite."""
        with self.subTest(case='native MCP approval with an active frame'):
            self.assert_mcp_once_flow()
        with self.subTest(case='MCP-only middleware registration without built-in settings'):
            self.assert_mcp_only_approval_registration()

    def assert_mcp_once_flow(self, tool=gld.SEARCH, server=gld.SERVER, original='search_gmail_messages',
                             call_id='mcp-escalate-once', args=None):
        self.assert_native_mcp_boundary(tool, server, original)
        args = {'query': 'contract', 'user_google_email': gld.ME} if args is None else args
        self.handler_result[original] = gld.SEARCH_RESULT
        before = (len(self.prompts), self.dispatch.call_count, self.post_hook.call_count,
                  len(self.server.state['posts']), len(self.server.state['result_posts']),
                  len(self.mcp_handler_calls))
        prompt_states, dispatch_states = [], []
        self.on_prompt = lambda: prompt_states.append(self.view(call_id))
        self.after_router = lambda *unused: dispatch_states.append(self.view(call_id))

        out = self.invoke(tool, args, call_id)
        state = self.view(call_id)
        self.assertEqual(before[0] + 1, len(self.prompts),
                         f"MCP approval callback missing: outcome={state['control_outcome']}, "
                         f"permit={state['permit_state']}, entries={state['entries']}")
        self.assertEqual(1, len(prompt_states))
        self.assertEqual(('pending', None, None, 0),
                         tuple(prompt_states[0][key] for key in
                               ('user_decision', 'permit_state', 'permitted', 'entries')))
        command, description, flags = self.prompts[-1]
        self.assertEqual({'allow_session': False, 'allow_permanent': False,
                          'require_complete_display': True, 'approval_title': 'CONTRULER 실행 승인 요청'}, flags)
        self.assertIn('검증 통과 시', command)
        fields = dict(line.split(': ', 1) for line in description.splitlines())
        self.assertEqual(server, json.loads(fields['MCP 서버']))
        self.assertEqual(original, json.loads(fields['Tool 이름']))
        self.assertEqual(f'{json.dumps(tool)} (origin="mcp")', fields['등록명'])
        self.assertEqual(args, json.loads(fields['실행 인자']))
        self.assertEqual(gcd.MESSAGE['title'], json.loads(fields['정책 제목']))
        self.assertEqual(gcd.MESSAGE['risks'], [json.loads(fields[f'위험 [{i}]'])
                                               for i in range(1, len(gcd.MESSAGE['risks']) + 1)])
        self.assertEqual(gcd.MESSAGE['unchecked'], json.loads(fields['미확인']))
        self.assertEqual(1, len(dispatch_states))
        self.assertEqual(('once', 'ISSUED', True, 0),
                         tuple(dispatch_states[0][key] for key in
                               ('user_decision', 'permit_state', 'permitted', 'entries')))
        self.assertEqual(self.intake(call_id).evaluation_id, dispatch_states[0]['evaluation_id'])
        self.assertEqual(self.intake(call_id).request_id, dispatch_states[0]['request_id'])
        self.assertIsNotNone(dispatch_states[0]['permit_issued_at'])
        self.assertIsNone(dispatch_states[0]['permit_consumed_at'])
        self.assertEqual(gld.SEARCH_RESULT, out)
        self.assertEqual(before[5] + 1, len(self.mcp_handler_calls))
        self.assertEqual((server, original, True), self.mcp_handler_calls[-1])
        self.assertEqual((original, args), self.handler_calls[-1])
        self.assertEqual((self.session_id, call_id), self.handler_ids[-1])
        settled = self.assert_settled(call_id, True, 1)
        self.assertEqual(('escalate', 'once', 'CONSUMED', True),
                         tuple(settled[key] for key in
                               ('control_outcome', 'user_decision', 'permit_state', 'result_delivered')))
        self.assertIsNotNone(settled['permit_consumed_at'])
        self.assertEqual(self.intake(call_id).evaluation_id, settled['evaluation_id'])
        self.assertEqual(before[1] + 1, self.dispatch.call_count)
        self.assertEqual(before[2] + 1, self.post_hook.call_count)
        self.assertEqual(before[3] + 1, len(self.server.state['posts']))
        self.assertEqual(before[4] + 1, len(self.server.state['result_posts']))
        self.assertEqual(gld.SEARCH_RESULT, self.sent(call_id)['result'])
        self.assertEqual('ALLOW', self.sent(call_id)['user_decision'])
        request = json.loads(self.server.state['posts'][-1])
        self.assertEqual({'origin': 'mcp', 'tool_name': original, 'mcp_server_id': server}, request['tool'])
        self.assertEqual(args, request['arguments'])

    def register_mcp_only_adapter(self, registration=None):
        """Use real register(), omitting only the two built-in configuration keys."""
        self.unload()
        self.manager._middleware.clear()
        original_get_config = self.context.get_config
        manifest = self.plugins.PluginManifest(name='ctrlai_adapter', source='user')
        public_context = self.plugins.PluginContext(manifest, self.manager)
        handles = []

        def get_config(key, default=None):
            if key in ('ctrlai_builtin_agent_id', 'ctrlai_builtin_tools'):
                return default
            return original_get_config(key, default)

        def register_middleware(kind, callback):
            handle = public_context.register_middleware(kind, callback)
            handles.append((kind, handle, callback))
            self.addCleanup(handle.dispose)
            return handle

        context = SimpleNamespace(get_config=get_config, register_hook=Mock(), on_unload=Mock(),
                                  register_middleware=register_middleware if registration is None else registration)
        self.adapter.register(context)
        hooks = dict(call.args for call in context.register_hook.call_args_list)
        router = hooks['pre_tool_call']
        self.assertIsNotNone(router.links)
        self.assertIsNone(router.builtin)
        unload = next(c.args[0] for c in context.on_unload.call_args_list
                      if getattr(c.args[0], '__name__', '') == 'unload')
        self.addCleanup(unload)
        self.unload = unload
        self.router, self.links = router, router.links
        def pre(**payload):
            self.routed_args = payload['args']
            self.routed_ids = (payload['session_id'], payload['tool_call_id'])
            result = router(**payload)
            if self.after_router is not None:
                self.after_router(payload, result)
            return result
        self.manager._hooks['pre_tool_call'] = [pre]
        self.post_hook = Mock(side_effect=hooks['post_tool_call'])
        self.manager._hooks['post_tool_call'] = [self.post_hook]
        return router, handles

    def assert_mcp_only_approval_registration(self):
        """Exercise register() without supplying a replacement approval scope."""
        router, handles = self.register_mcp_only_adapter()
        self.assertIsNotNone(router.approval_scope,
                             'MCP-only guard_control + LinkTable must register approval middleware')
        self.assertEqual(1, len(handles))
        kind, handle, callback = handles[0]
        self.assertEqual('tool_execution', kind)
        self.assertTrue(handle.active)
        self.assertEqual(router.approval_scope.middleware, callback)
        self.assertIn(callback, self.manager._middleware['tool_execution'])
        return router

    def test_mcp_only_middleware_forwards_and_restores_frames(self):
        router = self.assert_mcp_only_approval_registration()
        self.terminal._get_approval_callback.return_value = None
        scope = router.approval_scope
        observed = []
        original = self.control.run_guard_control

        def control(**payload):
            frame = payload.get('approval_frame')
            observed.append((payload.get('approval_scope'), frame, scope.active(frame)))
            return original(**payload)

        self.assertIsNone(scope.current.get())
        parent = object()
        token = scope.current.set(parent)
        try:
            with patch.object(self.control, 'run_guard_control', side_effect=control):
                for tool, cid in ((gld.SEARCH, 'frame-one'), (gld.READ, 'frame-two')):
                    out = self.invoke(tool, {}, cid)
                    self.assertIn('error', json.loads(out))
                    self.assertIs(scope.current.get(), parent)
                    settled = self.assert_settled(cid, False, 0)
                    self.assertEqual('user_decision_unsupported', settled['control_outcome'])
                    self.assertIsNone(settled['permit_state'])
                    self.assertIsNone(settled['permit_issued_at'])
                    self.assertIsNone(settled['permit_consumed_at'])
        finally:
            scope.current.reset(token)
        self.assertIsNone(scope.current.get())
        self.assertEqual(2, len(observed))
        for (seen_scope, frame, active), tool, cid in zip(
                observed, (gld.SEARCH, gld.READ), ('frame-one', 'frame-two')):
            self.assertIs(scope, seen_scope)
            self.assertTrue(active)
            self.assertEqual((gld.threading.get_ident(), tool,
                              ('synthetic_task', self.session_id, cid, 'synthetic_turn', 'synthetic_api')), frame)
            self.assertFalse(scope.active(frame))
        self.assertIsNot(observed[0][1], observed[1][1])
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.mcp_handler_calls)
        self.assertEqual(0, self.dispatch.call_count)

    def test_mcp_middleware_does_not_reuse_missing_or_mismatched_frames(self):
        scope = self.router.approval_scope
        parent = object()
        token = scope.current.set(parent)
        cases = [('absent', None)] + [(key, {key: 'foreign'}) for key in
                                      ('task_id', 'session_id', 'tool_call_id', 'turn_id', 'api_request_id')]
        try:
            for label, updates in cases:
                with self.subTest(case=label), patch.object(
                        self.control, 'run_guard_control', wraps=self.control.run_guard_control) as control:
                    cid = 'mcp-frame-' + label
                    self.invoke(gld.SEARCH, {}, cid, outer=updates is not None, frame_updates=updates)
                    control.assert_called_once()
                    self.assertIs(scope, control.call_args.kwargs['approval_scope'])
                    self.assertIsNone(control.call_args.kwargs['approval_frame'])
                    self.assertIs(scope.current.get(), parent)
                    settled = self.assert_settled(cid, False, 0)
                    self.assertIsNone(settled['permit_state'])
        finally:
            scope.current.reset(token)
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.mcp_handler_calls)

    def test_approval_scope_restores_on_error_and_skips_other_tools(self):
        scope = self.router.approval_scope
        parent = object()
        token = scope.current.set(parent)
        args, frames = {}, []

        def fail(final_args):
            self.assertIs(args, final_args)
            frames.append(scope.current.get())
            raise RuntimeError('synthetic downstream failure')

        try:
            with self.assertRaisesRegex(RuntimeError, 'synthetic downstream failure'):
                scope.middleware(tool_name=gld.SEARCH, args=args, next_call=fail)
            self.assertEqual((gld.threading.get_ident(), gld.SEARCH, ('', '', '', '', '')), frames[0])
            self.assertIs(scope.current.get(), parent)
            for tool in ('patch', 'plugin_tool', None):
                with self.subTest(tool=tool):
                    def next_call(final_args):
                        self.assertIs(args, final_args)
                        self.assertIs(scope.current.get(), parent)
                        return 'unchanged'
                    self.assertEqual('unchanged', scope.middleware(tool_name=tool, args=args, next_call=next_call))
        finally:
            scope.current.reset(token)
        self.assertIsNone(scope.current.get())

    def test_mcp_middleware_registration_failure_stays_blocked(self):
        session_id = self.session_id
        for n, registration in enumerate((Mock(side_effect=RuntimeError('registration failed')),
                                           Mock(return_value=None),
                                           Mock(return_value=SimpleNamespace(active=False)))):
            with self.subTest(case=n):
                router, handles = self.register_mcp_only_adapter(registration)
                self.assertIsNone(router.approval_scope)
                self.assertEqual([], handles)
                self.assertEqual([], self.manager._middleware.get('tool_execution', []))
                # Each re-registration has a fresh IntakeStore; keep ARSF session continuity valid.
                self.session_id = f'{session_id}-registration-{n}'
                cid = f'mcp-registration-failed-{n}'
                out = self.invoke(gld.SEARCH, {}, cid)
                self.assertIn('error', json.loads(out))
                settled = self.assert_settled(cid, False, 0)
                self.assertIsNone(settled['permit_state'])
                registration.assert_called_once()
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.mcp_handler_calls)

    def test_mcp_middleware_disposal_and_loop_unload(self):
        router, handles = self.register_mcp_only_adapter()
        self.assertEqual(1, len(handles))
        _, handle, callback = handles[0]
        self.assertTrue(handle.active)
        handle.dispose()
        self.assertFalse(handle.active)
        self.assertNotIn(callback, self.manager._middleware.get('tool_execution', []))
        self.unload()
        self.assertIsNone(self.hreg._GATE)
        self.assertTrue(router.links._closed)
        self.assertNotIsInstance(self.entry_handler(gld.SEARCH), self.hreg.HandlerProbe)

    def test_builtin_configuration_registers_one_approval_middleware(self):
        self.assertIsNotNone(self.router.builtin)
        self.assertEqual([self.router.approval_scope.middleware],
                         self.manager._middleware['tool_execution'])

    def test_mcp_escalate_without_cli_callback_is_not_executed_and_is_acked(self):
        """TC-2: keep the native MCP frame valid, remove only human approval input."""
        self.assert_native_mcp_boundary()
        self.terminal._get_approval_callback.return_value = None
        args = {'query': 'contract', 'user_google_email': gld.ME}
        call_id = 'mcp-escalate-no-callback'

        out = self.invoke(gld.SEARCH, args, call_id)

        settled = self.assert_settled(call_id, False, 0)
        self.assertIn('error', json.loads(out))
        self.assertEqual('user_decision_unsupported', settled['control_outcome'])
        self.assertIsNone(settled['permit_state'])
        self.assertIsNone(settled['permit_issued_at'])
        self.assertIsNone(settled['permit_consumed_at'])
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.mcp_handler_calls)
        self.assertEqual([], self.handler_calls)
        self.assertEqual(0, self.dispatch.call_count)
        self.assertEqual(1, self.post_hook.call_count)
        self.assertEqual(1, len(self.server.state['posts']))
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assertIsNone(self.sent(call_id)['result'])
        self.assertNotIn('user_decision', self.sent(call_id))

    def replace_mcp_registration(self, registry_name, server, original, *, handler=None):
        """Memory-only native registration; names are explicit, never reverse parsed."""
        self.registry.deregister(registry_name)
        if handler is None:
            handler = self.factory(server, original, 2, native_images=True)
        sys.modules['tools.mcp_tool']._mcp_tool_server_names[registry_name] = server
        self.registry.register(name=registry_name, toolset='mcp-' + server,
                               schema={'name': registry_name, 'parameters': {'type': 'object', 'properties': {}}},
                               handler=handler)
        self.originals[registry_name] = self.hreg._probe_original(handler) or handler

    def test_mcp_two_distinct_servers_use_same_once_flow(self):
        self.assert_mcp_only_approval_registration()
        connectors = sys.modules['tools.connectors']
        previous = connectors.is_connector_name
        for n, (server, original) in enumerate((('inventory-a', 'list.records'),
                                                ('archive.example.v2', 'read-record-' + 'long' * 16))):
            tool = self.hreg._mcp_registry_name(server, original)
            self.replace_mcp_registration(tool, server, original)
            self.addCleanup(self.registry.deregister, tool)
            self.hreg.guard_registered_mcp_entries()
            with self.subTest(server=server), patch.object(
                    connectors, 'is_connector_name', lambda name: False if name == tool else previous(name)):
                self.assert_mcp_once_flow(tool, server, original, f'generic-{n}', {'limit': 1})
        self.assertEqual(2, len(self.prompts))

    def test_mcp_pre_tool_must_match_current_native_identity(self):
        for n, (server, original) in enumerate(((gld.SERVER.replace('_', '-'), 'search_gmail_messages'),
                                                (gld.SERVER, 'search-gmail-messages'))):
            with self.subTest(server=server, original=original):
                self.replace_mcp_registration(gld.SEARCH, gld.SERVER, 'search_gmail_messages')
                def response(request, eid):
                    self.replace_mcp_registration(gld.SEARCH, server, original)
                    return 200, gcd.control_body(request, eid, decision='ESCALATE')
                self.script(response)
                cid = f'mcp-pre-identity-{n}'
                out = self.invoke(gld.SEARCH, {}, cid)
                identity = self.hreg.observe_registered_mcp_identity(gld.SEARCH)
                self.assertTrue(identity.matches_at_lookup, identity.reason)
                self.assertEqual((server, original), (identity.server_name, identity.original_tool_name))
                self.assertIn('error', json.loads(out))
                settled = self.assert_settled(cid, False, 0)
                self.assertEqual('user_decision_failed', settled['control_outcome'])
                self.assertIsNone(settled['permit_state'])
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.mcp_handler_calls)

    def test_mcp_registration_or_handler_changed_during_prompt_never_issues_permit(self):
        for n, kind in enumerate(('entry', 'handler', 'same-probe-new-entry', 'server-mapping', 'scope')):
            with self.subTest(kind=kind):
                self.replace_mcp_registration(gld.SEARCH, gld.SERVER, 'search_gmail_messages')
                self.hreg.guard_registered_mcp_entries()
                gate = self.entry_handler(gld.SEARCH)
                entry = self.registry.get_entry(gld.SEARCH)
                scope_patch = None
                def change():
                    nonlocal scope_patch
                    if kind == 'entry':
                        self.replace_mcp_registration(gld.SEARCH, gld.SERVER, 'search_gmail_messages')
                    elif kind == 'handler':
                        entry.handler = self.factory(gld.SERVER, 'search_gmail_messages', 2, native_images=True)
                    elif kind == 'same-probe-new-entry':
                        self.replace_mcp_registration(gld.SEARCH, gld.SERVER, 'search_gmail_messages', handler=gate)
                    elif kind == 'server-mapping':
                        sys.modules['tools.mcp_tool']._mcp_tool_server_names[gld.SEARCH] = 'different-server'
                    else:
                        scope_patch = patch.object(self.registry, 'current_scope_key', return_value='different-scope')
                        scope_patch.start()
                self.on_prompt = change
                cid = f'mcp-changed-registration-{n}'
                try:
                    self.invoke(gld.SEARCH, {}, cid)
                finally:
                    if scope_patch is not None:
                        scope_patch.stop()
                settled = self.assert_settled(cid, False, 0)
                self.assertEqual('user_decision_failed', settled['control_outcome'])
                self.assertIsNone(settled['permit_state'])
                self.assertEqual(n + 1, len(self.prompts))
        self.assertEqual([], self.mcp_handler_calls)

    def test_mcp_non_once_inputs_never_issue_permit(self):
        for n, choice in enumerate(('deny', 'display_incomplete', 'timeout', 'cancelled',
                                    'session', 'always', RuntimeError('private callback error'))):
            with self.subTest(choice=choice):
                self.choice = choice
                cid = f'mcp-non-once-{n}'
                self.invoke(gld.SEARCH, {}, cid)
                settled = self.assert_settled(cid, False, 0)
                self.assertIsNone(settled['permit_state'])
                self.assertEqual('user_denied' if choice == 'deny' else 'user_decision_failed',
                                 settled['control_outcome'])
        self.assertEqual(7, len(self.prompts))
        self.assertEqual([], self.mcp_handler_calls)

    def test_mcp_argument_change_and_cancellation_during_prompt_block(self):
        for n, kind in enumerate(('arguments', 'stop', 'post-cancelled', 'frame', 'evaluation')):
            with self.subTest(kind=kind):
                cid = f'mcp-changed-call-{n}'
                def change():
                    if kind == 'arguments':
                        self.routed_args['limit'] = 2
                    elif kind == 'stop':
                        self.stop = True
                    elif kind == 'post-cancelled':
                        self.links.on_post({'session_id': self.session_id, 'tool_call_id': cid, 'status': 'cancelled'})
                    elif kind == 'frame':
                        self.router.approval_scope.current.set(None)
                    else:
                        self.intake(cid).evaluation_id = 'foreign-evaluation'
                self.on_prompt = change
                self.invoke(gld.SEARCH, {'limit': 1}, cid)
                self.stop = False
                settled = self.assert_settled(cid, False, 0)
                self.assertIsNone(settled['permit_state'])
        self.assertEqual([], self.mcp_handler_calls)

    def test_mcp_consumed_permit_cannot_execute_again(self):
        self.assert_mcp_once_flow()
        out = self.model_tools.handle_function_call(
            gld.SEARCH, {'query': 'contract', 'user_google_email': gld.ME}, task_id='synthetic_task',
            session_id=self.session_id, tool_call_id='mcp-escalate-once', turn_id='synthetic_turn',
            api_request_id='synthetic_api', skip_pre_tool_call_hook=True,
            skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
        self.assertIn('error', json.loads(out))
        self.assertEqual(1, len(self.mcp_handler_calls))
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assert_settled('mcp-escalate-once', True, 1)

    def test_mcp_allow_deny_and_transform_regressions(self):
        for n, decision in enumerate(('ALLOW', 'DENY', 'TRANSFORM')):
            with self.subTest(decision=decision):
                self.script(gcd.ready(decision))
                cid = f'mcp-regression-{n}'
                out = self.invoke(gld.SEARCH, {}, cid)
                state = self.view(cid)
                self.assertEqual('ACKED', state['callback_state'])
                self.assertEqual(1 if decision == 'ALLOW' else 0, state['entries'])
                self.assertEqual('EXECUTED' if decision == 'ALLOW' else 'NOT_EXECUTED', state['execution'])
                if decision == 'ALLOW':
                    self.assertEqual('CONSUMED', state['permit_state'])
                else:
                    self.assertIn('error', json.loads(out))
                    self.assertIsNone(state['permit_state'])
        self.assertEqual([], self.prompts)
        self.assertEqual(1, len(self.mcp_handler_calls))

    def test_once_read_file_normal_dispatch_once_executed_and_acked(self):
        args = {'path': 'synthetic.txt', 'limit': 1}
        with patch.object(self.allow, '_parse_policy_response', side_effect=AssertionError('wrong contract')):
            out = self.invoke('read_file', args, 'once')
        self.assertEqual(builtins.READ_RESULT, out)
        self.assertEqual([('read_file', args)], self.builtin_calls)
        self.assertEqual(['callback_enter', 'callback_exit', 'dispatch'], self.events)
        v = self.assert_settled('once', True, 1)
        self.assertEqual(('escalate', 'once', 'CONSUMED', True),
                         (v['control_outcome'], v['user_decision'], v['permit_state'], v['result_delivered']))
        self.assertEqual('escalate', self.intake('once').control_outcome)
        self.assertEqual('ALLOW', self.sent('once')['user_decision'])
        self.assertEqual(builtins.READ_RESULT, self.sent('once')['result'])
        _, description, flags = self.prompts[0]
        self.assertEqual({'allow_session': False, 'allow_permanent': False,
                          'require_complete_display': True, 'approval_title': 'CONTRULER 실행 승인 요청'}, flags)
        policy, target = base.displayed_approval(description)
        self.assertEqual(gcd.MESSAGE, policy)
        self.assertEqual({'tool_name': 'read_file', 'arguments': args}, target)
        self.assertIn('Tool 유형: 내장 (origin="built_in")', description)

    def test_once_terminal_normal_dispatch_once_and_acked(self):
        out = self.invoke('terminal', {'command': 'synthetic only'}, 'terminal')
        self.assertEqual(self.terminal.TERMINAL_RESULT, out)
        self.assertEqual([('terminal', {'command': 'synthetic only'})], self.builtin_calls)
        self.assert_settled('terminal', True, 1)
        self.assertEqual('CONTRULER 실행 승인 요청', self.prompts[0][2]['approval_title'])
        policy, target = base.displayed_approval(self.prompts[0][1])
        self.assertEqual({'tool_name': 'terminal', 'arguments': {'command': 'synthetic only'}}, target)
        self.assertEqual(gcd.MESSAGE, policy)

    def test_deny_no_permit_not_executed_and_acked(self):
        self.choice = 'deny'
        out = self.invoke('read_file', {}, 'deny')
        self.assertIn('error', json.loads(out))
        v = self.assert_settled('deny', False, 0)
        self.assertEqual(('deny', None, 'user_denied'),
                         (v['user_decision'], v['permit_state'], v['control_outcome']))
        self.assertEqual([], self.builtin_calls)
        self.assertNotIn('dispatch', self.events)
        self.assertIsNone(self.sent('deny')['result'])
        self.assertNotIn('user_decision', self.sent('deny'))  # old Host: interrupt can return deny

    def test_distinct_host_denial_is_reported(self):
        modal = sys.modules['hermes_cli.cli_modal_mixin']
        with patch.object(modal, 'DISTINCT_APPROVAL_INTERRUPT', True, create=True):
            self.choice = 'deny'
            self.invoke('read_file', {}, 'explicit')
            self.assert_settled('explicit', False, 0)
            self.assertEqual('DENY', self.sent('explicit')['user_decision'])

    def test_missing_callback_and_unsupported_ui_block_without_prompt(self):
        self.terminal._get_approval_callback.return_value = None
        self.invoke('read_file', {}, 'absent')
        self.assert_settled('absent', False, 0)
        self.terminal._get_approval_callback.return_value = self.owner._approval_callback
        with patch.object(self.approval, '_is_interactive_cli', return_value=False):
            self.invoke('read_file', {}, 'ui')
        self.assert_settled('ui', False, 0)
        self.assertEqual([], self.prompts)

    def test_callback_errors_cancellation_timeout_and_non_once_block(self):
        outcomes = [RuntimeError('private message'), SystemExit(), KeyboardInterrupt(),
                    'cancelled', 'timeout', 'session', 'always', None, True]
        for n, choice in enumerate(outcomes):
            with self.subTest(choice=type(choice).__name__ if isinstance(choice, BaseException) else choice):
                self.choice = choice
                self.invoke('read_file', {}, f'failure-{n}')
                v = self.assert_settled(f'failure-{n}', False, 0)
                self.assertNotIn('user_decision', self.sent(f'failure-{n}'))
                self.assertIsNone(v['permit_state'])
        self.assertEqual([], self.builtin_calls)

    def test_guard_call_and_evaluation_id_mismatches_never_prompt(self):
        for n, field in enumerate(('request_id', 'session_id', 'call_id', 'evaluation_id')):
            def response(request, eid):
                body = gcd.control_body(request, eid, decision='ESCALATE')
                target = body['result'] if field == 'evaluation_id' else body['result']['tool_call']
                target[field] = 'another-call'
                return 200, body
            self.script(response)
            self.invoke('read_file', {}, f'mismatch-{n}')
            v = self.view(f'mismatch-{n}')
            self.assertEqual(('NOT_EXECUTED', 'ACKED', None),
                             (v['execution'], v['callback_state'], v['permit_state']))
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.builtin_calls)

    def test_current_call_context_changed_during_prompt_blocks(self):
        self.on_prompt = lambda: self.router.approval_scope.current.set(('foreign-frame',))
        self.invoke('read_file', {}, 'context')
        v = self.assert_settled('context', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_arguments_changed_during_prompt_block_before_permit(self):
        self.on_prompt = lambda: self.routed_args.update(path='different.txt')
        self.invoke('read_file', {'path': 'synthetic.txt'}, 'changed')
        v = self.assert_settled('changed', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_arguments_changed_after_approval_are_refused_at_probe(self):
        self.after_router = lambda kwargs, result: kwargs['args'].update(path='different.txt')
        self.invoke('read_file', {'path': 'synthetic.txt'}, 'dispatch-change')
        v = self.assert_settled('dispatch-change', False, 0)
        self.assertEqual('ARGS_MISMATCH', v['gate_last_reason'])

    def test_other_call_cannot_reuse_the_permit(self):
        def foreign_dispatch(kwargs, result):
            tokens = self.approval.set_current_observability_context(
                tool_call_id='foreign', session_id=self.session_id)
            try:
                out = self.registry.dispatch('read_file', {}, task_id='synthetic_task', session_id=self.session_id)
                self.assertIn('error', json.loads(out))
            finally:
                self.approval.reset_current_observability_context(tokens)
        self.after_router = foreign_dispatch
        self.invoke('read_file', {}, 'owner')
        self.assert_settled('owner', False, 0)
        self.assertEqual([], self.builtin_calls)

    def test_missing_or_mismatched_execution_frame_stays_blocked(self):
        self.invoke('read_file', {}, 'no-frame', outer=False)
        self.assert_settled('no-frame', False, 0)
        for key in ('task_id', 'session_id', 'tool_call_id', 'turn_id', 'api_request_id'):
            cid = 'wrong-' + key
            self.invoke('read_file', {}, cid, frame_updates={key: 'foreign'})
            self.assert_settled(cid, False, 0)
        self.assertEqual([], self.prompts)

    def test_approval_frame_must_still_be_active_at_handler_entry(self):
        self.after_router = lambda *args: self.router.approval_scope.current.set(None)
        self.invoke('read_file', {}, 'inactive')
        v = self.assert_settled('inactive', False, 0)
        self.assertEqual('APPROVAL_MISMATCH', v['gate_last_reason'])

    def test_evaluation_changed_during_prompt_is_refused_and_original_evaluation_acked(self):
        self.on_prompt = lambda: setattr(self.intake('evaluation'), 'evaluation_id', 'foreign')
        self.invoke('read_file', {}, 'evaluation')
        v = self.assert_settled('evaluation', False, 0)
        self.assertIsNone(v['permit_state'])
        self.assertNotEqual('foreign', v['evaluation_id'])

    def test_duplicate_dispatch_cannot_consume_once_again(self):
        self.invoke('read_file', {}, 'replay')
        out = self.model_tools.handle_function_call(
            'read_file', {}, task_id='synthetic_task', session_id=self.session_id,
            tool_call_id='replay', turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
        self.assertIn('error', json.loads(out))
        self.assert_settled('replay', True, 1)
        self.assertEqual(1, len(self.builtin_calls))
        self.assertEqual(1, len(self.prompts))

    def test_wait_window_cleanup_error_never_issues_a_permit(self):
        original = self.wait.human_wait_window
        @contextmanager
        def broken_cleanup():
            with original():
                yield
            raise RuntimeError('private callback cleanup')
        with patch.object(self.wait, 'human_wait_window', side_effect=broken_cleanup):
            self.invoke('read_file', {}, 'window-error')
        v = self.assert_settled('window-error', False, 0)
        self.assertIsNone(v['permit_state'])
        self.assertEqual(1, len(self.prompts))

    def test_duplicate_call_does_not_execute_or_prompt_again(self):
        self.invoke('read_file', {}, 'duplicate')
        self.invoke('read_file', {}, 'duplicate')
        self.assert_settled('duplicate', True, 1)
        self.assertEqual(1, len(self.prompts))
        self.assertEqual(1, len(self.builtin_calls))
        self.assertEqual(1, len(self.server.state['result_posts']))

    def test_human_wait_longer_than_control_budget_still_allows_normal_entry(self):
        clock = self.use_clock()
        self.on_prompt = lambda: setattr(clock, 'now', clock.now + 60)
        self.invoke('read_file', {}, 'slow-human')
        v = self.assert_settled('slow-human', True, 1)
        self.assertEqual(1068.0, v['permit_deadline_at'])

    def test_expired_after_approval_is_refused_before_handler_entry(self):
        clock = self.use_clock()
        self.on_prompt = lambda: setattr(clock, 'now', clock.now + 60)
        self.after_router = lambda *args: setattr(clock, 'now', clock.now + 8)
        self.invoke('read_file', {}, 'expired')
        v = self.assert_settled('expired', False, 0)
        self.assertEqual('APPROVAL_EXPIRED', v['gate_last_reason'])

    def test_guard_io_time_is_not_excluded_as_human_wait(self):
        clock = self.use_clock()
        def late_guard(request, eid):
            clock.now += 9
            return 200, gcd.control_body(request, eid, decision='ESCALATE')
        self.script(late_guard)
        self.invoke('read_file', {}, 'late-control')
        v = self.view('late-control')
        self.assertEqual(('NOT_EXECUTED', 'ACKED', None),
                         (v['execution'], v['callback_state'], v['permit_state']))
        self.assertEqual([], self.prompts)

    def test_host_human_wait_ceiling_is_enforced(self):
        clock = self.use_clock()
        self.on_prompt = lambda: setattr(clock, 'now', clock.now + 361)
        self.invoke('read_file', {}, 'over-ceiling')
        v = self.assert_settled('over-ceiling', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_thread_stop_during_prompt_prevents_permit(self):
        self.on_prompt = lambda: setattr(self, 'stop', True)
        self.invoke('read_file', {}, 'stop')
        v = self.assert_settled('stop', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_post_cancelled_during_prompt_prevents_permit_and_is_acked(self):
        self.on_prompt = lambda: self.links.on_post({'session_id': self.session_id,
                                                     'tool_call_id': 'post-cancel', 'status': 'cancelled'})
        self.invoke('read_file', {}, 'post-cancel')
        v = self.assert_settled('post-cancel', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_probe_replaced_during_prompt_blocks(self):
        self.on_prompt = lambda: self.register_builtin(self.reference)
        self.invoke('read_file', {}, 'replacement')
        v = self.assert_settled('replacement', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_execution_authority_removed_during_prompt_blocks(self):
        self.on_prompt = lambda: self.hreg.set_execution_gate(None)
        self.invoke('read_file', {}, 'no-gate')
        v = self.assert_settled('no-gate', False, 0)
        self.assertIsNone(v['permit_state'])

    def test_generic_write_once_dispatches_exact_snapshot_and_consumes_one_permit(self):
        args = {'path': 'synthetic-only.txt', 'content': '승인할 합성 내용'}
        self.invoke('write_file', args, 'generic-once')
        v = self.assert_settled('generic-once', True, 1)
        self.assertEqual([('write_file', args)], self.builtin_calls)
        self.assertEqual(('once', 'CONSUMED'), (v['user_decision'], v['permit_state']))
        self.assertEqual((1, 1), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        request = json.loads(self.intake('generic-once').payload)
        self.assertEqual({'origin': 'built_in', 'tool_name': 'write_file', 'agent_id': builtins.AGENT_ID},
                         request['tool'])
        self.assertEqual(args, request['arguments'])
        self.assertEqual(1, len(self.prompts))
        self.assertIn('"write_file"', self.prompts[0][1])
        self.assertTrue(self.prompts[0][2]['require_complete_display'])
        self.assertFalse(self.prompts[0][2]['allow_session'])
        self.assertFalse(self.prompts[0][2]['allow_permanent'])
        self.assertEqual(1, len(self.server.state['result_posts']))

    def test_generic_lambda_builtin_once_without_a_fixed_tool_list(self):
        self.unload()
        self.install_adapter(None)
        self.assertEqual((builtins.AGENT_ID, None), self.router.approval_scope.builtin)
        def hook(**kwargs):
            self.routed_args = kwargs['args']
            self.routed_ids = (kwargs['session_id'], kwargs['tool_call_id'])
            return self.router(**kwargs)
        self.manager._hooks['pre_tool_call'] = [hook]
        self.invoke('patch', {'content': 'lambda snapshot'}, 'generic-lambda')
        self.assert_settled('generic-lambda', True, 1)
        self.assertEqual([('write_file', {'content': 'lambda snapshot'})], self.builtin_calls)

    def test_generic_non_once_never_issues_a_permit(self):
        for n, choice in enumerate(('deny', 'cancelled', 'timeout', 'display_incomplete', 'session', 'always')):
            with self.subTest(choice=choice):
                self.choice = choice
                cid = 'generic-choice-' + str(n)
                self.invoke('write_file', {}, cid)
                v = self.assert_settled(cid, False, 0)
                self.assertIsNone(v['permit_state'])
                self.assertEqual('user_denied' if choice == 'deny' else 'user_decision_failed', v['control_outcome'])
        self.assertEqual([], self.builtin_calls)

    def test_generic_args_changed_during_prompt_never_issue_permit(self):
        self.on_prompt = lambda: self.routed_args.update(content='changed')
        self.invoke('write_file', {'content': 'evaluated'}, 'generic-args')
        self.assertIsNone(self.assert_settled('generic-args', False, 0)['permit_state'])

    def test_generic_args_changed_after_approval_are_refused(self):
        self.after_router = lambda kw, result: kw['args'].update(content='changed')
        self.invoke('write_file', {'content': 'evaluated'}, 'generic-final-args')
        self.assertEqual('ARGS_MISMATCH', self.assert_settled('generic-final-args', False, 0)['gate_last_reason'])

    def test_generic_registry_entry_replaced_with_same_probe_during_prompt_blocks(self):
        def replace_entry():
            self.register_builtin(self.entry_handler('write_file'), 'write_file')
        self.on_prompt = replace_entry
        self.invoke('write_file', {}, 'generic-entry')
        self.assertIsNone(self.assert_settled('generic-entry', False, 0)['permit_state'])

    def test_generic_original_changed_after_approval_is_refused_by_captured_probe(self):
        self.after_router = lambda *a: setattr(self.entry_handler('write_file'), 'original', self.lambda_reference)
        self.invoke('write_file', {}, 'generic-original')
        self.assertEqual('APPROVAL_MISMATCH', self.assert_settled('generic-original', False, 0)['gate_last_reason'])

    def test_generic_registry_entry_replaced_with_same_probe_after_approval_blocks(self):
        self.after_router = lambda *a: self.register_builtin(self.entry_handler('write_file'), 'write_file')
        self.invoke('write_file', {}, 'generic-final-entry')
        self.assertEqual('APPROVAL_MISMATCH', self.assert_settled('generic-final-entry', False, 0)['gate_last_reason'])

    def test_generic_different_handler_during_prompt_blocks(self):
        self.on_prompt = lambda: self.register_builtin(self.lambda_reference, 'write_file')
        self.invoke('write_file', {}, 'generic-new-handler')
        self.assertIsNone(self.assert_settled('generic-new-handler', False, 0)['permit_state'])

    def test_generic_evaluated_source_must_match_trusted_builtin_settings(self):
        def mismatched_source(request, eid):
            record = self.intake('generic-source')
            evaluated = json.loads(record.payload)
            evaluated['tool']['agent_id'] = 'foreign-source'
            record.payload = json.dumps(evaluated).encode('utf-8')
            return 200, gcd.control_body(request, eid, decision='ESCALATE')
        self.script(mismatched_source)
        self.invoke('write_file', {}, 'generic-source')
        self.assertIsNone(self.assert_settled('generic-source', False, 0)['permit_state'])
        self.assertEqual([], self.prompts)

    def test_generic_ids_must_match_every_execution_frame_field(self):
        for key in ('task_id', 'session_id', 'tool_call_id', 'turn_id', 'api_request_id'):
            with self.subTest(field=key):
                cid = 'generic-id-' + key
                self.invoke('write_file', {}, cid, frame_updates={key: 'foreign'})
                self.assertIsNone(self.assert_settled(cid, False, 0)['permit_state'])
        self.assertEqual([], self.prompts)

    def test_generic_once_cannot_be_replayed(self):
        self.invoke('write_file', {}, 'generic-replay')
        out = self.model_tools.handle_function_call(
            'write_file', {}, task_id='synthetic_task', session_id=self.session_id,
            tool_call_id='generic-replay', turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
        self.assertIn('error', json.loads(out))
        self.assert_settled('generic-replay', True, 1)
        self.assertEqual(1, len(self.builtin_calls))
        self.assertEqual(1, len(self.prompts))
        self.assertEqual((1, 1), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))

    def test_generic_cancel_and_expiry_prevent_entry(self):
        self.on_prompt = lambda: setattr(self, 'stop', True)
        self.invoke('write_file', {}, 'generic-stop')
        self.assertIsNone(self.assert_settled('generic-stop', False, 0)['permit_state'])

    def test_generic_expired_after_approval_prevents_entry(self):
        clock = self.use_clock()
        self.after_router = lambda *a: setattr(clock, 'now', clock.now + 9)
        self.invoke('write_file', {}, 'generic-expired')
        self.assertEqual('APPROVAL_EXPIRED', self.assert_settled('generic-expired', False, 0)['gate_last_reason'])

    def test_generic_shape_change_runtime_and_foreign_handlers_never_prompt_or_send_pre(self):
        # Pin the genuine synchronous registration before a foreign shape change.
        self.assertTrue(self.hreg.observe_builtin_identity('write_file').matches_at_lookup)
        self.registry.get_entry('write_file').is_async = True
        self.register_builtin(self.lambda_reference, 'memory')
        self.addCleanup(self.registry.deregister, 'memory')
        self.register_builtin(synthetic_terminal, 'plugin_tool')
        self.addCleanup(self.registry.deregister, 'plugin_tool')
        for name in ('write_file', 'memory', 'plugin_tool', 'patch'):
            with self.subTest(tool=name):
                out = self.invoke(name, {}, 'generic-reject-' + name)
                self.assertIn('error', json.loads(out))
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.builtin_calls)

    def test_mcp_and_generic_builtin_without_frame_stay_unsupported_without_prompt(self):
        for name, cid in ((gld.SEARCH, 'mcp'), ('write_file', 'other-builtin')):
            self.invoke(name, {}, cid, outer=False)
            v = self.assert_settled(cid, False, 0)
            self.assertEqual('user_decision_unsupported', v['control_outcome'])
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.builtin_calls)
        self.assertEqual([], self.mcp_handler_calls)


if __name__ == '__main__':
    unittest.main()
