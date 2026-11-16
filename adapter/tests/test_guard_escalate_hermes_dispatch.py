"""Adapter ESCALATE through unchanged Hermes dispatch, with memory-only Tools and CLI.

Explicit isolated process required. Reuses the built-in control harness's
scripted loopback ARSF; no real Guard, CLI, terminal, file or MCP execution.
Human elapsed-time tests advance an injected clock without sleeping.
The main re-registration bypass AFTER the last hook remains outside this fix.
"""
import importlib
import json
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
                          'require_complete_display': True}, flags)
        self.assertTrue(description.startswith('Policy:\n'))
        policy, target = description.split('\n\nTool request:\n', 1)
        shown = json.loads(policy.removeprefix('Policy:\n'))
        self.assertEqual(gcd.MESSAGE, shown)
        self.assertEqual({'tool_name': 'read_file', 'arguments': args}, json.loads(target))

    def test_once_terminal_normal_dispatch_once_and_acked(self):
        out = self.invoke('terminal', {'command': 'synthetic only'}, 'terminal')
        self.assertEqual(self.terminal.TERMINAL_RESULT, out)
        self.assertEqual([('terminal', {'command': 'synthetic only'})], self.builtin_calls)
        self.assert_settled('terminal', True, 1)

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

    def test_native_mcp_and_other_builtin_stay_unsupported_without_prompt(self):
        for name, cid in ((gld.SEARCH, 'mcp'), ('write_file', 'other-builtin')):
            self.invoke(name, {}, cid)
            v = self.assert_settled(cid, False, 0)
            self.assertEqual('user_decision_unsupported', v['control_outcome'])
        self.assertEqual([], self.prompts)
        self.assertEqual([], self.builtin_calls)
        self.assertEqual([], self.mcp_handler_calls)


if __name__ == '__main__':
    unittest.main()
