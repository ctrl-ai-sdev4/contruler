"""Hermes built-in Tool control at the REAL Hermes dispatch boundary (product, 2026-11-12).

Same harness as test_guard_loop_hermes_dispatch.py (Hermes model_tools, tools.registry, plugin
manager, Hook dispatch and the real tools/approval_context.py compiled unchanged; the Adapter
registered through its real register() in guard_control mode with a result token; a scripted
loopback ARSF that decides nothing). Added here: the plugin setting `ctrlai_builtin_agent_id`
(optionally narrowed by `ctrlai_builtin_tools`), and a SYNTHETIC loaded built-in module
`tools.file_tools` (its `__file__` names a path inside the Hermes tools directory; nothing is read)
whose memory-only handlers count their calls and never touch a file. It is a harness stand-in for
"a loaded Hermes built-in", not Hermes' file tool.

    CTRLAI_HERMES_SOURCE_ROOT=/abs/hermes-agent python3 -I -S -B adapter/tests/test_builtin_control_hermes_dispatch.py -v

What is shown (scripted ARSF, not a real EV/PD) -- each case checks Handler entries and the
settlement record, not only the returned text:
  * a built-in sends ONE PRE with tool {origin built_in, tool_name, agent_id}; model arguments
    never change that identity;
  * ALLOW -> Handler entered once; callback EXECUTED / HANDLER_ENTRY_AND_EXIT_OBSERVED, ACKED;
  * DENY, ESCALATE -> Handler 0; callback NOT_EXECUTED, ACKED;
  * missing profile / evaluation error (control FAILED), unreachable Contruler -> Handler 0;
  * a repeated post_tool_call for a settled call sends nothing new (history not doubled);
  * built-in then MCP (and MCP then built-in) in ONE session: one continuity binding, the first
    call ACKed before the second PRE, the second PRE declares the bound epoch;
  * agent-only setting: every Registry built-in is controlled (a second built-in, a lambda handler);
    a plugin's callable, an agent-runtime name, a replaced Handler -> nothing sent, Handler 0;
  * `ctrlai_builtin_tools` narrows the set: another built-in is blocked without sending;
  * a direct Registry dispatch without this Adapter's permit never calls the original.
"""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard_loop_hermes_dispatch as gld  # noqa: E402

STANDALONE = __name__ == '__main__'
if STANDALONE:
    # gld reads Hermes' approval_context bytes only when it is __main__; this file is
    gld.APPROVAL_SOURCE = gld.APPROVAL_PATH.read_bytes()
base, gcd = gld.base, gld.gcd
AGENT_ID = 'hermes-local-agent'
BUILTIN = 'read_file'
READ_RESULT = json.dumps({'content': '1|synthetic line', 'total_lines': 1})


WRITE_RESULT = json.dumps({'bytes_written': 0})


def synthetic_read_file(args, **kwargs):
    """Compiled with the synthetic tools.file_tools globals (a harness stand-in, never a real file)."""
    builtin_calls.append(('read_file', dict(args)))
    return READ_RESULT


def synthetic_write_file(args, **kwargs):
    """Same stand-in module; memory only."""
    builtin_calls.append(('write_file', dict(args)))
    return WRITE_RESULT




@unittest.skipUnless(STANDALONE, 'Explicit isolated execution required: python3 -I -S -B <file> -v')
class BuiltinLoopDispatchTests(unittest.TestCase):
    url = None
    control_token = gld.CONTROL_TOKEN
    result_token = gld.RESULT_TOKEN
    scripted = True
    builtin_tools = [BUILTIN]          # narrowed; the agent-only cases call reinstall(None)

    @classmethod
    def setUpClass(cls):
        gld.ScriptedLoopDispatchTests.__dict__['setUpClass'].__func__(cls)
        cls.server.RequestHandlerClass = DroppingArsf

    fresh_state = gld.ScriptedLoopDispatchTests.__dict__['fresh_state']
    tearDown = gld.ScriptedLoopDispatchTests.tearDown
    drain = gld.ScriptedLoopDispatchTests.drain
    fake_handler = gld.ScriptedLoopDispatchTests.fake_handler
    script = gld.ScriptedLoopDispatchTests.script
    invoke = gld.ScriptedLoopDispatchTests.invoke
    view = gld.ScriptedLoopDispatchTests.view
    sent = gld.ScriptedLoopDispatchTests.sent
    register_tool = gld.ScriptedLoopDispatchTests.register_tool
    entry_handler = gld.ScriptedLoopDispatchTests.entry_handler

    def setUp(self):
        type(self).counter += 1
        self.session_id = f'builtin-{gld.RUN_TAG}-{self.counter}'
        self.events, self.handler_calls, self.handler_ids = [], [], []
        self.handler_result = {}
        self.manager._hooks.clear()
        self.addCleanup(self.drain)
        self.enterContext(patch.object(self.model_tools, '_tool_result_observer_fields', gld.observer_fields))
        # Hermes logs a refused dispatch with its traceback; the harness forbids the source-line reads
        self.registry_log = self.enterContext(patch.object(self.registry_module, 'logger', Mock()))
        names = set(gld.TOOLS) | {BUILTIN, 'write_file', 'patch', 'plugin_tool', 'memory', f'mcp__{gld.SERVER}__read_file'}
        connectors = sys.modules['tools.connectors']
        self.enterContext(patch.object(connectors, 'is_connector_name',
                                       lambda name: False if name in names else base.forbidden('dispatch')))
        real_dispatch = self.registry.dispatch

        def traced_dispatch(*args, **kwargs):
            self.events.append('dispatch')
            return real_dispatch(*args, **kwargs)

        self.dispatch = self.enterContext(patch.object(self.registry, 'dispatch', side_effect=traced_dispatch))
        mcp_handler_calls = []
        handlers = base.stub('tools.mcp_tool_handlers', handler_calls=mcp_handler_calls,
                             record_handler=self.fake_handler)
        factory = FunctionType(gld.synthetic_mcp_factory.__code__, vars(handlers), '_make_tool_handler')
        factory.__kwdefaults__ = {'native_images': False}
        handlers._make_tool_handler = factory
        self.factory = factory
        # the synthetic loaded built-in module (harness stand-in for tools.file_tools)
        self.builtin_calls = []
        file_tools = ModuleType('tools.file_tools')
        file_tools.__file__ = str(base.HERMES_SOURCE / 'tools' / 'file_tools.py')   # path only, never read
        file_tools.registry = self.registry
        file_tools.builtin_calls = self.builtin_calls
        file_tools.READ_RESULT = READ_RESULT
        file_tools.WRITE_RESULT = WRITE_RESULT
        self.reference = FunctionType(synthetic_read_file.__code__, vars(file_tools), '_handle_read_file')
        file_tools._handle_read_file = self.reference
        self.write_reference = FunctionType(synthetic_write_file.__code__, vars(file_tools), '_handle_write_file')
        file_tools._handle_write_file = self.write_reference
        # Hermes registers many built-ins as module-level lambdas: same module globals, no def name
        self.lambda_reference = eval("lambda args, **kw: _handle_write_file(args, **kw)", vars(file_tools))
        self.file_tools = file_tools
        self.enterContext(patch.dict(sys.modules, {
            'tools.mcp_tool': base.stub('tools.mcp_tool', _lock=gld.threading.RLock(),
                                        _mcp_tool_server_names={t: gld.SERVER for t in gld.TOOLS}),
            'tools.mcp_tool_handlers': handlers,
            'tools.mcp_tool_registration': base.stub('tools.mcp_tool_registration', _handlers=handlers),
            'tools.file_tools': file_tools,
        }))
        self.originals = {}
        for tool in gld.TOOLS:
            self.register_tool(tool)
            self.addCleanup(self.registry.deregister, tool)
        self.register_builtin(self.reference)
        self.addCleanup(self.registry.deregister, BUILTIN)
        self.register_builtin(self.write_reference, 'write_file')
        self.addCleanup(self.registry.deregister, 'write_file')
        self.register_builtin(self.lambda_reference, 'patch')
        self.addCleanup(self.registry.deregister, 'patch')
        self.mcp_handler_calls = mcp_handler_calls
        self.install_adapter(self.builtin_tools)
        self.after_router = None

        def callback(**kwargs):
            self.events.append('callback_enter')
            result = self.router(**kwargs)
            self.callback_results.append(result)
            self.events.append('callback_exit')
            return result

        self.callback_results = []
        self.manager._hooks['pre_tool_call'] = [callback]
        self.server.state.update(self.fresh_state())

    def install_adapter(self, builtin_tools):
        """Register the Adapter through its real register() with these built-in settings."""
        settings = {'ctrlai_execution_mode': 'guard_control', 'ctrlai_arsf_url': self.url,
                    'ctrlai_control_token': self.control_token, 'ctrlai_result_token': self.result_token,
                    'ctrlai_control_deadline_seconds': 8, 'ctrlai_control_poll_seconds': 0.05,
                    'ctrlai_arsf_timeout_seconds': 5, 'ctrlai_result_deadline_seconds': 5,
                    'ctrlai_unknown_settle_seconds': 1,
                    'ctrlai_builtin_agent_id': AGENT_ID}
        if builtin_tools is not None:
            settings['ctrlai_builtin_tools'] = list(builtin_tools)
        self.context = SimpleNamespace(get_config=settings.get, register_hook=Mock(), on_unload=Mock())
        self.adapter.register(self.context)
        hooks = dict(call.args for call in self.context.register_hook.call_args_list)
        self.router = hooks['pre_tool_call']
        self.assertIsNotNone(getattr(self.router, 'builtin', None), 'built-in settings were refused')
        self.links = self.router.links
        self.assertIsNotNone(self.links)
        self.unload = next(c.args[0] for c in self.context.on_unload.call_args_list
                           if getattr(c.args[0], '__name__', '') == 'unload')
        self.addCleanup(self.unload)
        self.post_hook = Mock(side_effect=hooks['post_tool_call'])
        self.manager._hooks['post_tool_call'] = [self.post_hook]

    def reinstall(self, builtin_tools):
        """Unload (restores every Handler, forgets pins) and register again with other settings."""
        self.unload()
        self.install_adapter(builtin_tools)

    def register_builtin(self, handler, name=BUILTIN, toolset='file'):
        if self.registry.get_entry(name, scope=self.registry.current_scope_key()) is not None:
            self.registry.deregister(name)
        self.registry.register(name=name, toolset=toolset,
                               schema={'name': name, 'parameters': {'type': 'object', 'properties': {}}},
                               handler=handler)

    def pre_bodies(self):
        return [json.loads(raw) for raw in self.server.state['posts']]

    # ------------------------------------------------------------------ helpers
    def assert_blocked_unsent(self, out, call_id, *, recorded=True):
        """Nothing sent for this call, no Handler entry, an error to the model. `recorded`: the
        call reached run_guard_control (a link record says why); False: the router refused it
        before any record (not a controlled built-in in this configuration)."""
        self.assertIn('error', json.loads(out))
        self.assertEqual([], self.pre_bodies())
        self.assertEqual([], self.builtin_calls)
        self.assertNotIn('dispatch', self.events)
        self.assertEqual([], self.server.state['result_posts'])
        v = self.view(call_id)
        if not recorded:
            self.assertIsNone(v)
            return
        self.assertEqual(('intake_not_sent', 0, 'NOT_EXECUTED', 'ADAPTER_PRE_BLOCK', 'NOT_REQUIRED', 'NO_EVALUATION'),
                         (v['control_outcome'], v['entries'], v['execution'], v['execution_basis'],
                          v['callback_state'], v['callback_reason']))
        self.assertEqual([], self.server.state['result_posts'])

    def assert_not_executed_acked(self, out, call_id):
        self.assertIn('error', json.loads(out))
        self.assertEqual([], self.builtin_calls)
        self.assertNotIn('dispatch', self.events)
        v = self.view(call_id)
        self.assertEqual(('NOT_EXECUTED', 'ADAPTER_PRE_BLOCK', 'ACKED'),
                         (v['execution'], v['execution_basis'], v['callback_state']))
        body = self.sent(call_id)
        self.assertEqual(('NOT_EXECUTED', None, call_id, v['evaluation_id']),
                         (body['execution'], body['result'], body['call_id'],
                          self.server.state['recorded'][v['evaluation_id']][1]['evaluation_id']))
        return v

    # ------------------------------------------------------------------ cases
    def test_allow_runs_the_builtin_once_through_the_gate_and_settles_it(self):
        self.script(gcd.ready('ALLOW'))
        out = self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'b1')
        self.assertEqual(READ_RESULT, out)
        self.assertEqual([('read_file', {'path': 'synthetic.txt'})], self.builtin_calls)
        self.assertEqual(['callback_enter', 'callback_exit', 'dispatch'], self.events)
        (pre,) = self.pre_bodies()
        self.assertEqual({'origin': 'built_in', 'tool_name': BUILTIN, 'agent_id': AGENT_ID}, pre['tool'])
        self.assertEqual({'session_start': True}, pre['context']['continuity'])
        self.assertEqual({'path': 'synthetic.txt'}, pre['arguments'])
        v = self.view('b1')
        self.assertEqual(('EXECUTED', 'HANDLER_ENTRY_AND_EXIT_OBSERVED:return', 'ACKED', True),
                         (v['execution'], v['execution_basis'], v['callback_state'], v['result_delivered']))
        body = self.sent('b1')
        self.assertEqual(('EXECUTED', 'b1', self.session_id), (body['execution'], body['call_id'], body['session_id']))
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assertIs(self.reference, self.hreg._probe_original(self.entry_handler(BUILTIN)))

    def test_deny_and_escalate_never_enter_the_builtin_and_settle_not_executed(self):
        for i, (decision, outcome) in enumerate((('DENY', 'deny'), ('ESCALATE', 'user_decision_unsupported'))):
            self.script(gcd.ready(decision))
            out = self.invoke(BUILTIN, {'path': 'synthetic.txt'}, f'b2{i}')
            self.assertTrue(json.loads(out)['error'].endswith(f'control={outcome}'))
            v = self.assert_not_executed_acked(out, f'b2{i}')
            self.assertEqual(outcome, v['control_outcome'])
        self.assertEqual(2, len(self.server.state['result_posts']))

    def test_missing_profile_or_evaluation_error_never_enters_the_builtin(self):
        # EV reports a missing built-in profile as TOOL_NOT_IN_METADATA (supply) or EVALUATION_ERROR
        # (engine); ARSF carries either as control FAILED, stage "evaluation". A body this Adapter
        # cannot read (unknown stage) is blocked as well.
        for i, (code, stage, outcome) in enumerate((('TOOL_NOT_IN_METADATA', 'evaluation', 'failed'),
                                                    ('EVALUATION_ERROR', 'evaluation', 'failed'),
                                                    ('TOOL_NOT_IN_METADATA', 'profile', 'structure'))):
            self.script(gcd.failed(code, stage))
            out = self.invoke(BUILTIN, {'path': 'synthetic.txt'}, f'f{i}')
            self.assertTrue(json.loads(out)['error'].endswith(f'control={outcome}'))
            self.assertEqual([], self.builtin_calls)
            self.assertNotIn('dispatch', self.events)
            v = self.view(f'f{i}')
            self.assertEqual(('NOT_EXECUTED', 0, outcome), (v['execution'], v['entries'], v['control_outcome']))
        self.assertEqual(3, len(self.pre_bodies()))
        self.assertEqual([], self.builtin_calls)

    def test_arguments_cannot_choose_the_origin(self):
        self.script(gcd.ready('ALLOW'))
        args = {'path': 'synthetic.txt', 'origin': 'mcp', 'mcp_server_id': 'srv-x', 'agent_id': 'someone-else',
                'tool_name': 'mcp__other__read_file'}
        self.invoke(BUILTIN, dict(args), 'o1')
        (pre,) = self.pre_bodies()
        self.assertEqual({'origin': 'built_in', 'tool_name': BUILTIN, 'agent_id': AGENT_ID}, pre['tool'])
        self.assertEqual(args, pre['arguments'])          # carried as arguments, never as identity

    def test_a_repeated_post_for_a_settled_call_sends_nothing_new(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'd1')
        self.assertEqual(1, len(self.server.state['result_posts']))
        post_kwargs = dict(self.post_hook.call_args.kwargs)
        self.post_hook(**post_kwargs)                       # the same post_tool_call again
        self.assertEqual(1, len(self.server.state['result_posts']))
        self.assertEqual(1, len(self.server.state['recorded']))
        self.assertEqual(('EXECUTED', 'ACKED'), (self.view('d1')['execution'], self.view('d1')['callback_state']))
        self.assertEqual(1, len(self.builtin_calls))

    def test_a_lost_ack_is_resent_identically_and_recorded_once(self):
        self.script(gcd.ready('ALLOW'))
        self.server.state['result_script'] = ['drop']
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'd2')
        posts = [raw for eid, raw in self.server.state['result_posts']]
        self.assertEqual(2, len(posts))
        self.assertEqual(posts[0], posts[1])
        self.assertEqual((1, 1, 'ACKED'), (self.server.state['replays'], len(self.server.state['recorded']),
                                            self.view('d2')['callback_state']))
        self.assertEqual(1, len(self.builtin_calls))

    def test_builtin_then_mcp_in_one_session_share_the_binding_and_the_order(self):
        self.handler_result[gld.SEARCH.split('__')[-1]] = gld.SEARCH_RESULT
        self.script(gcd.ready('ALLOW'), gcd.ready('ALLOW'))
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'b6')
        self.invoke(gld.SEARCH, {'query': 'contract', 'user_google_email': gld.ME}, 'm6')
        first, second = self.pre_bodies()
        self.assertEqual(('built_in', {'session_start': True}), (first['tool']['origin'], first['context']['continuity']))
        self.assertEqual('mcp', second['tool']['origin'])
        self.assertEqual({'state_epoch': self.server.state['epoch']}, second['context']['continuity'])
        self.assertEqual(first['session_id'], second['session_id'])
        log = self.server.state['log']
        b6, m6 = self.view('b6')['evaluation_id'], self.view('m6')['evaluation_id']
        # the built-in's settlement (ACKed) precedes the MCP call's PRE and every control read of it
        self.assertLess(log.index(('result', b6)), min(i for i, e in enumerate(log) if e == ('control', m6)))
        self.assertEqual(('EXECUTED', 'ACKED'), (self.view('b6')['execution'], self.view('b6')['callback_state']))
        self.assertEqual(('EXECUTED', 'ACKED'), (self.view('m6')['execution'], self.view('m6')['callback_state']))
        self.assertEqual((1, 1), (len(self.builtin_calls), len(self.mcp_handler_calls)))

    def test_a_held_builtin_then_mcp_settles_not_executed_first(self):
        self.handler_result[gld.SEARCH.split('__')[-1]] = gld.SEARCH_RESULT
        self.script(gcd.ready('ESCALATE'))
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'b7')
        self.script(gcd.ready('ALLOW'))
        self.invoke(gld.SEARCH, {'query': 'contract', 'user_google_email': gld.ME}, 'm7')
        log = self.server.state['log']
        b7, m7 = self.view('b7')['evaluation_id'], self.view('m7')['evaluation_id']
        self.assertLess(log.index(('result', b7)), min(i for i, e in enumerate(log) if e == ('control', m7)))
        self.assertEqual('NOT_EXECUTED', self.sent('b7')['execution'])
        self.assertEqual((0, 1), (len(self.builtin_calls), len(self.mcp_handler_calls)))

    def test_mcp_then_builtin_in_one_session_share_the_binding_and_the_order(self):
        self.handler_result[gld.SEARCH.split('__')[-1]] = gld.SEARCH_RESULT
        self.script(gcd.ready('ALLOW'), gcd.ready('ALLOW'))
        self.invoke(gld.SEARCH, {'query': 'contract', 'user_google_email': gld.ME}, 'm1')
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'b3')
        first, second = self.pre_bodies()
        self.assertEqual('mcp', first['tool']['origin'])
        self.assertEqual({'session_start': True}, first['context']['continuity'])
        self.assertEqual('built_in', second['tool']['origin'])
        self.assertEqual({'state_epoch': self.server.state['epoch']}, second['context']['continuity'])
        log = self.server.state['log']
        self.assertLess(log.index(('result', self.view('m1')['evaluation_id'])),
                        min(i for i, e in enumerate(log) if e == ('control', self.view('b3')['evaluation_id'])))
        self.assertEqual(('ACKED', 'ACKED'), (self.view('m1')['callback_state'], self.view('b3')['callback_state']))
        self.assertEqual(1, len(self.builtin_calls))

    def test_an_mcp_tool_with_the_same_tool_name_keeps_its_own_source(self):
        """`mcp__<server>__read_file` is an MCP call of that server, never the built-in."""
        same = f'mcp__{gld.SERVER}__read_file'
        sys.modules['tools.mcp_tool']._mcp_tool_server_names[same] = gld.SERVER
        self.register_tool(same)
        self.addCleanup(self.registry.deregister, same)
        self.script(gcd.ready('ALLOW'))
        self.invoke(same, {'path': 'synthetic.txt'}, 's1')
        (pre,) = self.pre_bodies()
        self.assertEqual('mcp', pre['tool']['origin'])
        self.assertNotIn('agent_id', pre['tool'])
        self.assertEqual([], self.builtin_calls)

    def test_a_replaced_builtin_handler_is_neither_sent_nor_run(self):
        def foreign(args, **kwargs):
            self.builtin_calls.append('foreign')
            return '{}'
        self.register_builtin(foreign)
        out = self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'b4')
        self.assert_blocked_unsent(out, 'b4')

    def test_a_handler_changed_after_the_first_call_is_refused(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'p1')          # pins the reference
        other = FunctionType(synthetic_read_file.__code__, vars(self.file_tools), '_handle_read_file')
        self.file_tools._handle_read_file = other                   # same module, a different function
        self.register_builtin(other)
        out = json.loads(self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'p2'))
        self.assertIn('error', out)
        self.assertEqual(1, len(self.pre_bodies()))
        self.assertEqual(1, len(self.builtin_calls))
        self.assertEqual(('intake_not_sent', 0, 'NOT_EXECUTED'),
                         (self.view('p2')['control_outcome'], self.view('p2')['entries'], self.view('p2')['execution']))

    def test_direct_dispatch_without_a_permit_does_not_call_the_original(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'b5')          # installs the gate
        self.assertEqual(1, len(self.builtin_calls))
        out = self.registry.dispatch(BUILTIN, {'path': 'synthetic.txt'}, task_id='t', session_id=self.session_id)
        self.assertIn('error', json.loads(out))
        self.assertEqual(1, len(self.builtin_calls))

    def test_a_builtin_outside_the_narrowed_list_is_blocked_without_sending(self):
        out = self.invoke('write_file', {'path': 'synthetic.txt'}, 'n1')
        self.assert_blocked_unsent(out, 'n1', recorded=False)
        self.assertIs(self.write_reference, self.entry_handler('write_file'))   # not wrapped


    # -------------------------------------------- agent id only: every Registry built-in
    def test_agent_only_controls_a_second_builtin_and_a_lambda_handler(self):
        self.reinstall(None)
        self.script(gcd.ready('ALLOW'), gcd.ready('ALLOW'))
        self.assertEqual(WRITE_RESULT, self.invoke('write_file', {'path': 'synthetic.txt'}, 'w1'))
        self.assertEqual(WRITE_RESULT, self.invoke('patch', {'path': 'synthetic.txt'}, 'w2'))
        tools = [body['tool'] for body in self.pre_bodies()]
        self.assertEqual([{'origin': 'built_in', 'tool_name': 'write_file', 'agent_id': AGENT_ID},
                          {'origin': 'built_in', 'tool_name': 'patch', 'agent_id': AGENT_ID}], tools)
        self.assertEqual(2, len(self.builtin_calls))
        for call_id in ('w1', 'w2'):
            self.assertEqual(('EXECUTED', 'ACKED'), (self.view(call_id)['execution'], self.view(call_id)['callback_state']))
        self.assertIs(self.lambda_reference, self.hreg._probe_original(self.entry_handler('patch')))

    def test_agent_only_deny_on_a_second_builtin_never_enters_it(self):
        self.reinstall(None)
        self.script(gcd.ready('DENY'))
        out = self.invoke('write_file', {'path': 'synthetic.txt'}, 'w3')
        self.assert_not_executed_acked(out, 'w3')

    def test_agent_only_gates_every_registered_builtin_at_the_first_hook(self):
        """The Hook wraps every eligible built-in entry, so a dispatch that skips the Hook (no permit)
        never reaches any of them."""
        self.reinstall(None)
        self.script(gcd.ready('ALLOW'))
        self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'g1')
        for name, reference in (('write_file', self.write_reference), ('patch', self.lambda_reference)):
            self.assertIs(reference, self.hreg._probe_original(self.entry_handler(name)))
            out = self.registry.dispatch(name, {'path': 'synthetic.txt'}, task_id='t', session_id=self.session_id)
            self.assertIn('error', json.loads(out))
        self.assertEqual(1, len(self.builtin_calls))
        self.unload()                                       # unload puts every original back
        for name, reference in (('write_file', self.write_reference), ('patch', self.lambda_reference),
                                (BUILTIN, self.reference)):
            self.assertIs(reference, self.entry_handler(name))

    def test_agent_only_a_plugin_callable_is_not_a_builtin(self):
        self.reinstall(None)
        plugin = ModuleType('ctrlai_test_plugin')
        plugin.__file__ = '/synthetic/plugins/ctrlai_test_plugin.py'
        plugin.registry = self.registry
        plugin.calls = self.builtin_calls
        handler = eval("lambda args, **kw: calls.append('plugin') or '{}'", vars(plugin))
        self.enterContext(patch.dict(sys.modules, {'ctrlai_test_plugin': plugin}))
        self.register_builtin(handler, 'plugin_tool', toolset='plugin')
        self.addCleanup(self.registry.deregister, 'plugin_tool')
        out = self.invoke('plugin_tool', {}, 'x1')
        self.assert_blocked_unsent(out, 'x1')

    def test_agent_only_an_agent_runtime_name_is_never_sent(self):
        """Agent-loop Tools (memory, todo_list, delegate_task, ...) never reach registry.dispatch:
        Hermes' agent loop runs them after the same pre_tool_call Hook (agent/tool_executor
        _pre_tool_block). The Hook is driven here exactly as that executor calls it."""
        self.reinstall(None)
        handler = eval("lambda args, **kw: builtin_calls.append('memory') or '{}'", vars(self.file_tools))
        self.register_builtin(handler, 'memory', toolset='memory')
        self.addCleanup(self.registry.deregister, 'memory')
        message, _ = self.plugins._dispatch_pre_tool_call_hooks(
            'memory', {'action': 'add'}, task_id='synthetic_task', session_id=self.session_id,
            tool_call_id='x2', turn_id='synthetic_turn', api_request_id='synthetic_api', middleware_trace=[])
        self.assertTrue(message)                                    # a block message: the loop does not run it
        self.assertEqual([], self.pre_bodies())
        self.assertEqual([], self.builtin_calls)
        v = self.view('x2')
        self.assertEqual(('intake_not_sent', 0, 'NOT_EXECUTED', 'NOT_REQUIRED'),
                         (v['control_outcome'], v['entries'], v['execution'], v['callback_state']))
        self.assertIs(handler, self.entry_handler('memory'))      # never wrapped
        # and Hermes' own registry path refuses it before any Hook
        out = json.loads(self.invoke('memory', {'action': 'add'}, 'x3'))
        self.assertIn('agent loop', out['error'])
        self.assertEqual([], self.builtin_calls)

    # -------------------------------------------- Contruler does not answer
    def test_a_contruler_that_drops_the_pre_never_enters_the_builtin_or_the_mcp_handler(self):
        """The PRE connection closes with no answer (the loopback stand-in for an unreachable
        Contruler; a refused connection is covered in test_builtin_control_units.py)."""
        self.server.state['pre_drop'] = True
        self.addCleanup(self.server.state.pop, 'pre_drop', None)
        out = json.loads(self.invoke(BUILTIN, {'path': 'synthetic.txt'}, 'u1'))
        self.assertTrue(out['error'].endswith('control=intake_transport_failed'))
        v = self.view('u1')
        self.assertEqual(('NOT_EXECUTED', 0, 'RECEIPT_UNRESOLVED', True, None),
                         (v['execution'], v['entries'], v['callback_state'], v['receipt_uncertain'], v['evaluation_id']))
        # the receipt may exist on the far side: the session waits. The next call (MCP) re-drives
        # u1's identical PRE only; its own PRE is never sent while u1 is unresolved.
        out = json.loads(self.invoke(gld.SEARCH, {'query': 'contract', 'user_google_email': gld.ME}, 'u2'))
        self.assertTrue(out['error'].endswith('control=loop_session_unresolved'))
        dropped = self.server.state['dropped']
        self.assertEqual({'u1'}, {call_id for call_id, _ in dropped})
        self.assertEqual(1, len({raw for _, raw in dropped}))          # the same bytes every time
        sent = len(dropped)
        self.assertEqual([], self.builtin_calls)
        self.assertEqual([], self.mcp_handler_calls)
        self.assertNotIn('dispatch', self.events)
        self.assertEqual([], self.server.state['result_posts'])
        self.assertGreaterEqual(sent, 1)


class DroppingArsf(gld.LoopArsf):
    """gld's scripted ARSF; with state['pre_drop'] a PRE is read and the connection closed unanswered."""

    def do_POST(self):
        state = self.server.state
        if state.get('pre_drop') and not self.path.endswith('/result'):
            raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            state.setdefault('dropped', []).append((json.loads(raw)['call_id'], raw))
            self.close_connection = True
            return
        return super().do_POST()


if __name__ == '__main__':
    unittest.main()
