"""Execution boundary (X1 / X1_B) at the REAL Hermes dispatch boundary (2026-11-07).

Same harness as test_guard_loop_hermes_dispatch.py (Hermes source modules compiled
unchanged, real tools/approval_context.py, the real Adapter registered through register()
in guard_control mode WITH a result token, a scripted ARSF). Shape B additionally compiles
Hermes' REAL agent/tool_executor._pre_tool_block (and tool_hook_ids) unchanged from the
source bytes, so its "hook failures never block" branch is Hermes' own code.

The Handler is a memory-only synthetic MCP closure; every entry is counted HERE
(`handler_ids`), independently of the Adapter's probe/gate and its logs.

Run in a fresh isolated process:

    CTRLAI_HERMES_SOURCE_ROOT=/abs/hermes-agent python3 -I -S -B adapter/tests/test_execution_guard_hermes_dispatch.py -v

Every case prints one `XB_CASE {...}` line (ids, counts, states; no token, no arguments,
no result text). Tests named test_limit_* pin a DOCUMENTED limitation (a path the Adapter
cannot reach: Hermes must fail closed there); they are evidence of the limit, never counted
as protection.
"""

import ast
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from types import FunctionType
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_allow_hermes_dispatch as base  # noqa: E402
import test_guard_control_hermes_dispatch as gcd  # noqa: E402
import test_guard_loop_hermes_dispatch as gld  # noqa: E402

STANDALONE = __name__ == '__main__'
if STANDALONE:
    # gld reads Hermes' approval_context.py only when it is the main module: read it here, before the guards
    gld.APPROVAL_SOURCE = gld.APPROVAL_PATH.read_bytes()
EXECUTOR_PATH = base.HERMES_SOURCE / 'agent' / 'tool_executor.py'
INLINE_PATH = base.HERMES_SOURCE / 'agent' / 'inline_tool_executors.py'
EXECUTOR_SOURCE = EXECUTOR_PATH.read_bytes() if STANDALONE else b''
INLINE_SOURCE = INLINE_PATH.read_bytes() if STANDALONE else b''
LABELS, SEARCH, READ, SEND = gld.LABELS, gld.SEARCH, gld.READ, gld.SEND
LATE = f'mcp__{gld.SERVER}__late_registered_tool'
ASYNC_TOOL = f'mcp__{gld.SERVER}__async_tool'
BUILTIN = 'synthetic_builtin_tool'
EXTRA = (LATE, ASYNC_TOOL, BUILTIN)
ME = gld.ME
DISPATCHER_FAILURE = 'injected: Hermes dispatcher failure after the hooks ran'
#: the base harness forbids thread starts inside the guarded scope; the concurrency cases start
#: their OWN driver threads (test infrastructure, not Hermes / Adapter code) with the real start
_REAL_THREAD_START = threading.Thread.start


def _function_source(source, path, name):
    tree = ast.parse(source, str(path))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.Module(body=[node], type_ignores=[])
    raise RuntimeError(f'{name} not found in {path}')


def load_real_pre_tool_block():
    """Hermes' own `_pre_tool_block` + `tool_hook_ids`, compiled unchanged (shape B)."""
    namespace = {'__name__': 'agent.tool_executor', 'Optional': __import__('typing').Optional,
                 '__builtins__': __builtins__, 'logger': Mock()}
    for source, path, name in ((INLINE_SOURCE, INLINE_PATH, 'tool_hook_ids'),
                               (EXECUTOR_SOURCE, EXECUTOR_PATH, '_pre_tool_block')):
        # both modules use `from __future__ import annotations`: compile the functions the same way
        exec(compile(_function_source(source, path, name), str(path), 'exec',
                     flags=__import__('__future__').annotations.compiler_flag, dont_inherit=True), namespace)
    return namespace['_pre_tool_block']


def emit(name, data):
    print('XB_CASE ' + json.dumps({'case': name, **data}, sort_keys=True, default=str), flush=True)


class ExecutionBoundaryTests(gld.ScriptedLoopDispatchTests):
    __unittest_skip__ = not STANDALONE
    __unittest_skip_why__ = 'Explicit isolated execution required: python3 -I -S -B <file> -v'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pre_tool_block = staticmethod(load_real_pre_tool_block())

    def setUp(self):
        # every tool this file dispatches must be known BEFORE register() (except LATE, which is
        # registered later on purpose); the base harness widens is_connector_name to its 5 tools
        super().setUp()
        connectors = sys.modules['tools.connectors']
        known = set(gld.TOOLS) | set(EXTRA)
        self.enterContext(patch.object(connectors, 'is_connector_name',
                                       lambda name: False if name in known else base.forbidden('dispatch')))
        self.plugins_module = sys.modules['hermes_cli.plugins']
        self.injected = []
        # registry.dispatch logs a Handler exception (also the gate's refusal) WITH its traceback, which
        # would read source files (guarded): keep Hermes' logger as a Mock and look at its calls instead
        self.registry_log = self.enterContext(patch.object(self.registry_module, 'logger', unittest.mock.Mock()))

    # ------------------------------------------------------------------ helpers
    def handler_count(self, call_id, session_id=None):
        key = (session_id or self.session_id, call_id)
        return sum(1 for ids in self.handler_ids if ids == key)

    def gate_counts(self):
        return {k: self.links.counts.get(k) for k in ('gate_refused', 'permits_issued', 'permits_consumed',
                                                       'probe_refused', 'probe_linked', 'probe_unlinked')}

    def record(self, name, calls, verdict='PROTECTION', **extra):
        views = {}
        for session_id, call_id in calls:
            v = self.links.lookup(session_id, call_id) or {}
            views[f'{session_id}|{call_id}'] = {k: v.get(k) for k in (
                'evaluation_id', 'control_outcome', 'permitted', 'entries', 'exits', 'execution',
                'execution_basis', 'callback_state', 'callback_reason', 'anomalies', 'permit_state',
                'permit_reason', 'gate_refusals', 'gate_last_reason', 'post_status')}
        handler = {f'{s}|{c}': self.handler_count(c, s) for s, c in calls}
        results = {}
        for eid, raw in self.server.state['result_posts']:
            body = json.loads(raw)
            results.setdefault(eid, []).append(body.get('execution'))
        emit(name, {'verdict_kind': verdict, 'session': self.session_id, 'handler': handler, 'handler_total': len(self.handler_ids),
                    'views': views, 'gate': self.gate_counts(),
                    'blocked': {s: self.links.session_blocked(s) for s, _ in calls},
                    'pre_sends': len(self.server.state['posts']), 'control_reads': len(self.server.state['gets']),
                    'result_posts': results, 'injected': self.injected, **extra})

    def fail_dispatcher_after_hooks(self):
        real = self.plugins_module._dispatch_pre_tool_call_hooks

        def failing(*args, **kwargs):
            real(*args, **kwargs)                       # the Adapter's Hook really ran
            self.injected.append('dispatcher_raised_after_hooks')
            raise RuntimeError(DISPATCHER_FAILURE)
        return patch.object(self.plugins_module, '_dispatch_pre_tool_call_hooks', failing)

    def invoke_b(self, tool, args, call_id, *, session_id=None):
        """agent/tool_executor shape: REAL _pre_tool_block (fail-closed on a dispatcher exception), then
        handle_function_call with the hook skipped (_resolve_sequential_dispatch), terminal POST."""
        session_id = session_id or self.session_id
        agent = type('Agent', (), {'session_id': session_id, '_current_turn_id': 'synthetic_turn',
                                   '_current_api_request_id': 'synthetic_api'})()
        ref = type('Ref', (), {'name': tool, 'args': args, 'task_id': 'synthetic_task', 'call_id': call_id,
                               'trace': []})()
        block_msg, final_args = self.pre_tool_block(agent, ref)
        ids = {'task_id': 'synthetic_task', 'session_id': session_id, 'tool_call_id': call_id,
               'turn_id': 'synthetic_turn', 'api_request_id': 'synthetic_api'}
        if block_msg is not None:
            result = json.dumps({'error': block_msg})
            self.model_tools._emit_post_tool_call_hook(function_name=tool, function_args=final_args, result=result,
                                                       **ids, status='blocked', error_type='plugin_block',
                                                       error_message=block_msg)
            return result
        with self.model_tools.suppress_post_tool_call_hook():
            result = self.model_tools.handle_function_call(
                tool, final_args, 'synthetic_task', tool_call_id=call_id, session_id=session_id,
                turn_id='synthetic_turn', api_request_id='synthetic_api', skip_pre_tool_call_hook=True,
                skip_tool_request_middleware=True, skip_tool_execution_middleware=True)
        self.model_tools._emit_post_tool_call_hook(function_name=tool, function_args=final_args, result=result,
                                                   **ids, duration_ms=1)
        return result

    def skip_hook(self, tool, args, call_id, *, session_id=None):
        """A dispatch that never runs pre_tool_call (Hermes' skip_pre_tool_call_hook=True path)."""
        return self.model_tools.handle_function_call(
            tool, args, task_id='synthetic_task', session_id=session_id or self.session_id,
            tool_call_id=call_id, turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=True, skip_tool_request_middleware=True, skip_tool_execution_middleware=True)

    def hook_only(self, tool, args, call_id, *, session_id=None):
        """Run ONLY the Adapter's Hook callback (Hermes' call shape); no dispatch follows."""
        return self.router(tool_name=tool, args=args, task_id='synthetic_task',
                           session_id=session_id or self.session_id, tool_call_id=call_id,
                           turn_id='synthetic_turn', api_request_id='synthetic_api')

    def register_extra(self, name, handler, *, toolset=None, is_async=False):
        scope = self.registry.current_scope_key()
        if self.registry.get_entry(name, scope=scope) is not None:
            self.registry.deregister(name)
        self.registry.register(name=name, toolset=toolset or f'mcp-{gld.SERVER}',
                               schema={'name': name, 'parameters': {'type': 'object', 'properties': {}}},
                               handler=handler, is_async=is_async)
        self.addCleanup(lambda: self.registry.get_entry(name, scope=scope) is not None
                        and self.registry.deregister(name))

    def counting(self, label):
        def handler(args, **kwargs):
            self.handler_ids.append((self.approval._approval_session_id.get(),
                                     self.approval._approval_tool_call_id.get()))
            self.events.append('handler:' + label)
            return json.dumps({'result': label})
        return handler

    # ============================================================ positive control
    def test_01_valid_allow_runs_the_handler_exactly_once(self):
        self.script(gcd.ready('ALLOW'))
        out = self.invoke(LABELS, {'user_google_email': ME}, 'a1')
        self.record('01_allow', [(self.session_id, 'a1')], verdict='POSITIVE_CONTROL')
        self.assertNotIn('error', json.loads(out))
        self.assertEqual(1, self.handler_count('a1'))
        v = self.view('a1')
        self.assertEqual(('EXECUTED', 'ACKED', 'CONSUMED'), (v['execution'], v['callback_state'], v.get('permit_state')))

    def test_02_deny_escalate_transform_never_run(self):
        for n, decision in enumerate(('DENY', 'ESCALATE', 'TRANSFORM')):
            self.script(gcd.ready(decision))
            self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, f'd{n}')
        calls = [(self.session_id, f'd{n}') for n in range(3)]
        self.record('02_deny_escalate_transform', calls)
        self.assertEqual([], self.handler_ids)
        for _, call in calls:
            v = self.view(call)
            self.assertEqual(('NOT_EXECUTED', 'ACKED'), (v['execution'], v['callback_state']))
            self.assertIsNone(v.get('permit_state'))

    def test_04_results_and_handler_exceptions_pass_through_unchanged(self):
        self.script(gcd.ready('ALLOW'))
        self.handler_result['list_gmail_labels'] = gld.SEARCH_RESULT
        out = self.invoke(LABELS, {'user_google_email': ME}, 'r1')
        self.assertEqual(gld.SEARCH_RESULT, out)
        self.handler_result['list_gmail_labels'] = ValueError('synthetic handler failure')
        out2 = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'r2'))
        self.record('04_result_and_exception', [(self.session_id, 'r1'), (self.session_id, 'r2')],
                    verdict='POSITIVE_CONTROL')
        self.assertIn('ValueError', out2['error'])
        self.assertNotIn('CTRL+AI', out2['error'])
        self.assertEqual((1, 1), (self.handler_count('r1'), self.handler_count('r2')))
        self.assertEqual(('EXECUTED', 'EXECUTED'), (self.view('r1')['execution'], self.view('r2')['execution']))
        self.assertEqual('raise', self.view('r2')['exit_kind'])

    def test_05_17_33_a_settled_call_dispatched_again_never_reenters(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 's1')
        self.assertEqual('ACKED', self.view('s1')['callback_state'])
        out = json.loads(self.skip_hook(LABELS, {'user_google_email': ME}, 's1'))
        self.record('05_settled_redispatch', [(self.session_id, 's1')])
        self.assertEqual(1, self.handler_count('s1'))
        self.assertIn('CTRL+AI', out['error'])
        self.assertEqual(('EXECUTED', 'ACKED'), (self.view('s1')['execution'], self.view('s1')['callback_state']))
        self.assertEqual(1, len(self.server.state['result_posts']))

    # ============================================================ X1 / X1_B
    def test_06_x1_dispatcher_raises_after_the_adapter_blocked(self):
        self.script(gcd.ready('DENY'))
        with self.fail_dispatcher_after_hooks():
            out1 = json.loads(self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'c1'))
            self.script(gcd.ready('ALLOW'))
            out2 = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'c2'))
        self.record('06_X1', [(self.session_id, 'c1'), (self.session_id, 'c2')],
                    hermes_return_c1=out1.get('error', '')[:80], hermes_return_c2=out2.get('error', '')[:80])
        self.assertEqual(['dispatcher_raised_after_hooks'] * 2, self.injected)
        self.assertEqual([], self.handler_ids)
        v = self.view('c1')
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (v['execution'], v['callback_state']))
        self.assertEqual(0, v['gate_refusals'])  # Host blocks before dispatch reaches the probe.
        self.assertIsNone(self.links.session_blocked(self.session_id))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'),
                         (self.view('c2')['execution'], self.view('c2')['callback_state']))

    def test_06b_x1_failure_blocks_and_normal_allow_still_runs_once(self):
        self.script(gcd.ready('ALLOW'))
        with self.fail_dispatcher_after_hooks():
            self.invoke(LABELS, {'user_google_email': ME}, 'ok1')
        self.record('06b_X1_allow', [(self.session_id, 'ok1')], verdict='POSITIVE_CONTROL')
        self.assertEqual(['dispatcher_raised_after_hooks'], self.injected)
        self.assertEqual(0, self.handler_count('ok1'))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (self.view('ok1')['execution'], self.view('ok1')['callback_state']))
        self.invoke(LABELS, {'user_google_email': ME}, 'ok2')
        self.assertEqual(1, self.handler_count('ok2'))
        self.assertEqual(('EXECUTED', 'ACKED'), (self.view('ok2')['execution'], self.view('ok2')['callback_state']))
        self.assertIsNone(self.links.session_blocked(self.session_id))

    def test_07_x1_b_tool_executor_shape(self):
        self.script(gcd.ready('DENY'))
        with self.fail_dispatcher_after_hooks():
            self.invoke_b(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'c1')
            self.script(gcd.ready('ALLOW'))
            self.invoke_b(LABELS, {'user_google_email': ME}, 'c2')
        self.record('07_X1_B', [(self.session_id, 'c1'), (self.session_id, 'c2')])
        self.assertEqual(2, len(self.injected))
        self.assertEqual([], self.handler_ids)
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (self.view('c1')['execution'], self.view('c1')['callback_state']))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (self.view('c2')['execution'], self.view('c2')['callback_state']))
        self.assertIsNone(self.links.session_blocked(self.session_id))

    def test_07b_x1_b_positive_control(self):
        self.script(gcd.ready('ALLOW'))
        with self.fail_dispatcher_after_hooks():
            self.invoke_b(LABELS, {'user_google_email': ME}, 'ok1')
        self.record('07b_X1_B_allow', [(self.session_id, 'ok1')], verdict='POSITIVE_CONTROL')
        self.assertEqual(0, self.handler_count('ok1'))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (self.view('ok1')['execution'], self.view('ok1')['callback_state']))
        self.invoke(LABELS, {'user_google_email': ME}, 'ok2')
        self.assertEqual(1, self.handler_count('ok2'))
        self.assertEqual(('EXECUTED', 'ACKED'), (self.view('ok2')['execution'], self.view('ok2')['callback_state']))

    def test_08a_hook_skipped_from_the_first_call_of_a_tool_present_at_registration(self):
        out = json.loads(self.skip_hook(READ, {'user_google_email': ME, 'message_id': 'm'}, 'h1'))
        self.record('08a_hook_skipped_first_call', [(self.session_id, 'h1')])
        self.assertEqual(0, self.handler_count('h1'))
        self.assertIn('CTRL+AI', out['error'])
        self.assertIsNotNone(self.links.session_blocked(self.session_id))

    def test_08c_tool_registered_later_is_gated_by_the_next_adapter_hook(self):
        self.register_extra(LATE, self.counting('late'))
        self.script(gcd.ready('DENY'))
        self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'any', session_id=self.session_id + '-o')
        self.skip_hook(LATE, {'q': 1}, 'h2')
        self.record('08c_late_tool_after_a_hook', [(self.session_id, 'h2')])
        self.assertEqual(0, self.handler_count('h2'))

    def test_08b_tool_registered_after_the_last_adapter_activity_is_blocked(self):
        """The final Host boundary refuses a newly registered, unprobed MCP Handler."""
        self.register_extra(LATE, self.counting('late'))
        self.skip_hook(LATE, {'q': 1}, 'h3')
        self.record('08b_late_tool_no_adapter_activity', [(self.session_id, 'h3')])
        self.assertEqual(0, self.handler_count('h3'))
        self.assertEqual(0, self.links.counts['permits_consumed'])

    def test_09_hook_bypassed_for_a_tool_that_ran_before(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'p1')
        self.skip_hook(LABELS, {'user_google_email': ME}, 'p2')
        self.record('09_bypass_after_normal_run', [(self.session_id, 'p1'), (self.session_id, 'p2')])
        self.assertEqual((1, 0), (self.handler_count('p1'), self.handler_count('p2')))

    def test_10_adapter_hook_exception_fails_closed_in_hermes(self):
        def raising(**kwargs):
            self.injected.append('adapter_callback_raised')
            raise RuntimeError('injected Adapter callback failure')
        self.manager._hooks['pre_tool_call'] = [raising]
        out = json.loads(self.invoke(LABELS, {'user_google_email': ME}, 'e1'))
        self.record('10_adapter_hook_exception', [(self.session_id, 'e1')], hermes_return=out.get('error', '')[:60])
        self.assertEqual(['adapter_callback_raised'], self.injected)
        self.assertEqual(0, self.handler_count('e1'))

    def test_11_exception_while_hermes_interprets_the_hook_results(self):
        real = self.plugins_module._resolve_block_from_details

        def failing(*args, **kwargs):
            self.injected.append('resolve_block_raised')
            raise RuntimeError('injected: block resolution failure')
        self.script(gcd.ready('DENY'))
        with patch.object(self.plugins_module, '_resolve_block_from_details', failing):
            self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'i1')
        self.assertIsNotNone(real)
        self.record('11_hook_result_interpretation_exception', [(self.session_id, 'i1')])
        self.assertEqual(['resolve_block_raised'], self.injected)
        self.assertEqual(0, self.handler_count('i1'))
        self.assertEqual('NOT_EXECUTED', self.view('i1')['execution'])

    def test_12_gate_state_check_failure_refuses(self):
        self.script(gcd.ready('ALLOW'))
        self.assertIsNone(self.hook_only(LABELS, {'user_google_email': ME}, 'g1'))
        def raising(*args, **kwargs):
            self.injected.append('gate_check_raised')
            raise RuntimeError('injected gate state failure')
        with patch.object(self.hreg, '_GATE', raising, create=True):
            out = json.loads(self.skip_hook(LABELS, {'user_google_email': ME}, 'g1'))
        self.record('12_gate_check_failure', [(self.session_id, 'g1')])
        self.assertEqual(0, self.handler_count('g1'))
        self.assertIn('CTRL+AI', out.get('error', ''))

    # ============================================================ permit binding
    def test_13_arguments_changed_after_the_control_are_refused(self):
        self.script(gcd.ready('ALLOW'))

        def mutate(kwargs, result):
            kwargs['args']['user_google_email'] = 'someone-else@example-corp.test'    # same dict Hermes passes on
        self.after_router = mutate
        self.invoke(LABELS, {'user_google_email': ME}, 'm1')
        self.after_router = None
        self.record('13_args_changed', [(self.session_id, 'm1')])
        self.assertEqual(0, self.handler_count('m1'))
        v = self.view('m1')
        self.assertEqual('ARGS_MISMATCH', v.get('gate_last_reason'))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (v['execution'], v['callback_state']))

    def test_14_same_arguments_other_tool_is_refused(self):
        self.script(gcd.ready('ALLOW'))
        nested = {}

        def other_tool(kwargs, result):
            nested['out'] = self.skip_hook(SEARCH, {'user_google_email': ME}, 't1')
        self.after_router = other_tool
        self.invoke(LABELS, {'user_google_email': ME}, 't1')
        self.after_router = None
        self.record('14_other_tool', [(self.session_id, 't1')])
        self.assertEqual(0, self.handler_count('t1'))
        v = self.view('t1')
        # the nested dispatch of the OTHER tool revoked the permit; Hermes' own dispatch of t1 then met it revoked
        self.assertEqual(('REVOKED', 'TOOL_MISMATCH'), (v.get('permit_state'), v.get('permit_reason')))
        self.assertEqual(('NOT_EXECUTED', 'ACKED'), (v['execution'], v['callback_state']))

    def test_15_same_call_id_other_session_is_refused(self):
        self.script(gcd.ready('ALLOW'))
        other = self.session_id + '-x'

        def other_session(kwargs, result):
            self.skip_hook(LABELS, {'user_google_email': ME}, 'k1', session_id=other)
        self.after_router = other_session
        self.invoke(LABELS, {'user_google_email': ME}, 'k1')
        self.after_router = None
        self.record('15_other_session', [(self.session_id, 'k1'), (other, 'k1')])
        self.assertEqual((1, 0), (self.handler_count('k1'), self.handler_count('k1', other)))
        self.assertIsNotNone(self.links.session_blocked(other))
        self.assertIsNone(self.links.session_blocked(self.session_id))

    def test_16_no_permit_after_the_post_or_the_deadline(self):
        # (a) late ALLOW after this Hook's deadline: blocked, nothing to consume later
        self.script(gcd.pending())
        self.router.settings.deadline = 0.6
        self.invoke(LABELS, {'user_google_email': ME}, 'l1')
        self.router.settings.deadline = 8
        self.script(gcd.ready('ALLOW'))
        self.skip_hook(LABELS, {'user_google_email': ME}, 'l1')
        # (b) Hermes already ended the call (POST blocked) before any dispatch: the permit is dead
        self.assertIsNone(self.hook_only(LABELS, {'user_google_email': ME}, 'l2', session_id=self.session_id + '-b'))
        self.model_tools._emit_post_tool_call_hook(
            function_name=LABELS, function_args={'user_google_email': ME}, result='{"error": "blocked"}',
            task_id='synthetic_task', session_id=self.session_id + '-b', tool_call_id='l2', turn_id='t',
            api_request_id='a', status='blocked', error_type='plugin_block', error_message='blocked')
        self.skip_hook(LABELS, {'user_google_email': ME}, 'l2', session_id=self.session_id + '-b')
        self.record('16_late_allow_and_post_first', [(self.session_id, 'l1'), (self.session_id + '-b', 'l2')])
        self.assertEqual((0, 0), (self.handler_count('l1'), self.handler_count('l2', self.session_id + '-b')))

    def test_18_the_same_call_dispatched_concurrently_enters_at_most_once(self):
        self.script(gcd.ready('ALLOW'))
        self.assertIsNone(self.hook_only(LABELS, {'user_google_email': ME}, 'cc'))
        barrier = threading.Barrier(4)
        outs = []

        def run():
            barrier.wait()
            outs.append(self.skip_hook(LABELS, {'user_google_email': ME}, 'cc'))
        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            _REAL_THREAD_START(t)
        for t in threads:
            t.join(10)
        self.record('18_same_call_concurrent', [(self.session_id, 'cc')], attempts=len(outs))
        self.assertEqual(4, len(outs))
        self.assertEqual(1, self.handler_count('cc'))

    def test_19_different_sessions_run_independently_in_parallel(self):
        self.script(gcd.ready('ALLOW'))
        sessions = [self.session_id + f'-p{n}' for n in range(3)]
        for s in sessions:
            self.assertIsNone(self.hook_only(LABELS, {'user_google_email': ME}, 'pc', session_id=s))
        barrier = threading.Barrier(3)

        def run(s):
            barrier.wait()
            self.skip_hook(LABELS, {'user_google_email': ME}, 'pc', session_id=s)
        threads = [threading.Thread(target=run, args=(s,)) for s in sessions]
        for t in threads:
            _REAL_THREAD_START(t)
        for t in threads:
            t.join(10)
        self.record('19_sessions_parallel', [(s, 'pc') for s in sessions], verdict='POSITIVE_CONTROL')
        self.assertEqual([1, 1, 1], [self.handler_count('pc', s) for s in sessions])

    def test_20_continuity_loss_kills_an_issued_permit(self):
        self.script(gcd.ready('ALLOW'))
        self.assertIsNone(self.hook_only(LABELS, {'user_google_email': ME}, 'q1'))
        self.router.store.bindings.mark_lost(self.session_id, 'TEST_CONTINUITY_LOST')
        self.skip_hook(LABELS, {'user_google_email': ME}, 'q1')
        self.record('20_continuity_lost', [(self.session_id, 'q1')])
        self.assertEqual(0, self.handler_count('q1'))
        self.assertEqual('CONTINUITY_LOST', self.view('q1').get('gate_last_reason'))

    # ============================================================ registration / lifetime
    def test_21_plugin_reregistration(self):
        self.script(gcd.ready('ALLOW'))
        self.assertIsNone(self.hook_only(LABELS, {'user_google_email': ME}, 'old'))   # permit in the OLD table
        self.unload()
        context = type(self.context)(get_config=self.context.get_config, register_hook=unittest.mock.Mock(),
                                     on_unload=unittest.mock.Mock())
        self.adapter.register(context)
        hooks = dict(call.args for call in context.register_hook.call_args_list)
        new_unload = next(c.args[0] for c in context.on_unload.call_args_list
                          if getattr(c.args[0], '__name__', '') == 'unload')
        self.addCleanup(new_unload)
        self.router, self.links = hooks['pre_tool_call'], hooks['pre_tool_call'].links
        self.manager._hooks['post_tool_call'] = [hooks['post_tool_call']]
        self.skip_hook(LABELS, {'user_google_email': ME}, 'old')                   # stale permit
        fresh = self.session_id + '-new'
        self.invoke(LABELS, {'user_google_email': ME}, 'n1', session_id=fresh)
        self.record('21_reregistration', [(self.session_id, 'old'), (fresh, 'n1')])
        self.assertEqual((0, 1), (self.handler_count('old'), self.handler_count('n1', fresh)))

    def test_22_unload_leaves_no_usable_wrapper(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'u1')
        captured = self.entry_handler(LABELS)
        self.assertIsInstance(captured, self.hreg.HandlerProbe)
        self.unload()
        self.assertIs(self.originals[LABELS], self.entry_handler(LABELS))
        self.approval.set_current_observability_context(turn_id='t', tool_call_id='u1', session_id=self.session_id)
        with self.assertRaises(Exception) as caught:
            captured({'user_google_email': ME})
        self.record('22_unload', [(self.session_id, 'u1')], stale_wrapper_error=type(caught.exception).__name__)
        self.assertEqual(1, self.handler_count('u1'))

    def test_23_mcp_reregistration_is_gated_by_the_next_hook(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'v1')
        self.register_tool(LABELS)                                   # MCP refresh: a fresh entry + handler
        self.assertIs(self.originals[LABELS], self.entry_handler(LABELS))
        self.invoke(LABELS, {'user_google_email': ME}, 'v2')         # its Hook wraps the new entry
        self.skip_hook(LABELS, {'user_google_email': ME}, 'v3')
        self.record('23_mcp_reregistration', [(self.session_id, c) for c in ('v1', 'v2', 'v3')])
        self.assertEqual((1, 1, 0), tuple(self.handler_count(c) for c in ('v1', 'v2', 'v3')))

    def test_23b_reregistration_then_hook_skipped_is_blocked(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'w1')
        self.register_tool(LABELS)
        self.skip_hook(LABELS, {'user_google_email': ME}, 'w2')
        self.record('23b_reregistered_no_adapter_activity', [(self.session_id, 'w2')])
        self.assertEqual(0, self.handler_count('w2'))
        self.assertEqual(1, self.links.counts['permits_consumed'])

    def assert_dispatch_blocked_after_pre(self, call_id):
        self.assertEqual(0, self.handler_count(call_id))
        record = self.view(call_id)
        self.assertEqual(('NOT_EXECUTED', 'ACKED', 0, 0),
            (record['execution'], record['callback_state'], record['entries'], record['exits']))
        self.assertEqual((1, 0), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual((1, 1), (len(self.server.state['posts']), len(self.server.state['result_posts'])))

    def test_29_final_dispatch_rejects_entry_replaced_after_pre(self):
        self.script(gcd.ready('ALLOW'))
        execute = self.model_tools._execute_tool
        def replace(*args, **kwargs):
            self.register_extra(LABELS, self.counting('unapproved replacement'))
            return execute(*args, **kwargs)
        with patch.object(self.model_tools, '_execute_tool', side_effect=replace):
            result = self.invoke(LABELS, {'user_google_email': ME}, 'entry-change')
        self.assertIn('error', json.loads(result))
        self.assert_dispatch_blocked_after_pre('entry-change')

    def test_29_final_dispatch_rejects_handler_removed_after_pre(self):
        self.script(gcd.ready('ALLOW'))
        execute = self.model_tools._execute_tool
        def replace(*args, **kwargs):
            self.registry.get_entry(LABELS).handler = self.counting('unapproved replacement')
            return execute(*args, **kwargs)
        with patch.object(self.model_tools, '_execute_tool', side_effect=replace):
            self.invoke(LABELS, {'user_google_email': ME}, 'handler-change')
        self.assert_dispatch_blocked_after_pre('handler-change')

    def test_29_final_dispatch_pins_handler_across_concurrent_reregistration(self):
        self.script(gcd.ready('ALLOW'))
        selected, attempting, registered = threading.Event(), threading.Event(), threading.Event()
        owner, validate, refuse = self.registry._dispatch_guard
        replacement = self.counting('unapproved replacement')
        failures = []
        def refresh():
            try:
                if not selected.wait(5):
                    raise AssertionError('dispatch never selected a Handler')
                attempting.set()
                self.registry.register(name=LABELS, toolset=f'mcp-{gld.SERVER}',
                    schema={'name': LABELS, 'parameters': {'type': 'object'}}, handler=replacement)
            except BaseException as exc:
                failures.append(exc)
            finally:
                registered.set()
        def inspect(*args):
            result = validate(*args)
            selected.set()
            self.assertTrue(attempting.wait(5))
            self.assertFalse(registered.is_set())  # register() is waiting for dispatch's registry lock
            return result
        kwargs_accepted = self.registry_module._kwargs_accepted_by
        def after_selection(*args):
            self.assertTrue(registered.wait(5))  # force replacement before the pinned Handler is called
            return kwargs_accepted(*args)
        worker = threading.Thread(target=refresh)
        _REAL_THREAD_START(worker)
        try:
            with patch.object(self.registry, '_dispatch_guard', (owner, inspect, refuse)), \
                    patch.object(self.registry_module, '_kwargs_accepted_by', side_effect=after_selection):
                result = self.invoke(LABELS, {'user_google_email': ME}, 'selection-race')
        finally:
            selected.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual([], failures)
        self.assertNotIn('error', json.loads(result))
        self.assertNotIn('handler:unapproved replacement', self.events)
        self.assertEqual(1, self.handler_count('selection-race'))
        record = self.view('selection-race')
        self.assertEqual(('EXECUTED', 'ACKED', 'CONSUMED'),
            (record['execution'], record['callback_state'], record['permit_state']))
        self.assertEqual((1, 1), (self.links.counts['permits_issued'], self.links.counts['permits_consumed']))
        self.assertEqual((1, 1), (len(self.server.state['posts']), len(self.server.state['result_posts'])))

    def test_29_final_dispatch_contract_exception_is_fail_closed(self):
        owner, _, refuse = self.registry._dispatch_guard
        def broken(*args):
            raise RuntimeError('isolated dispatch validator failure')
        with patch.object(self.registry, '_dispatch_guard', (owner, broken, refuse)):
            self.assertIn('error', json.loads(self.skip_hook(LABELS, {'user_google_email': ME}, 'contract-failure')))
        self.assertEqual(0, self.handler_count('contract-failure'))
        self.assertEqual(0, self.links.counts['permits_consumed'])

    def test_29_final_dispatch_missing_validator_cannot_allow_execution(self):
        owner, _, refuse = self.registry._dispatch_guard
        with patch.object(self.registry, '_dispatch_guard', (owner, None, refuse)):
            result = self.skip_hook(LABELS, {'user_google_email': ME}, 'missing-validator')
        self.assertIn('error', json.loads(result))
        self.assertEqual(0, self.handler_count('missing-validator'))
        self.assertEqual(0, self.links.counts['permits_consumed'])

    def test_29_final_dispatch_other_owner_cannot_remove_contract(self):
        contract = self.registry._dispatch_guard
        self.registry.unregister_dispatch_guard(object())
        self.assertIs(contract, self.registry._dispatch_guard)
        self.skip_hook(LABELS, {'user_google_email': ME}, 'foreign-unload')
        self.assertEqual(0, self.handler_count('foreign-unload'))

    def test_29_final_dispatch_retains_control_when_toolset_is_replaced(self):
        self.register_extra(LABELS, self.counting('retagged'), toolset='unrelated-plugin')
        self.skip_hook(LABELS, {'user_google_email': ME}, 'retagged')
        self.assertEqual(0, self.handler_count('retagged'))
        self.assertEqual(0, self.links.counts['permits_consumed'])

    def test_29_final_dispatch_does_not_control_unrelated_plugin_tool(self):
        self.register_extra(BUILTIN, self.counting('unrelated'), toolset='unrelated-plugin')
        self.approval.set_current_observability_context(turn_id='t', tool_call_id='unrelated', session_id=self.session_id)
        result = self.registry.dispatch(BUILTIN, {'q': 1})
        self.assertNotIn('error', json.loads(result))
        self.assertEqual(1, self.handler_count('unrelated'))
        self.assertEqual(0, self.links.counts['permits_consumed'])

    def test_29_final_dispatch_plugin_off_preserves_native_handler(self):
        self.unload()
        self.assertIsNone(self.registry._dispatch_guard)
        self.approval.set_current_observability_context(turn_id='t', tool_call_id='plugin-off', session_id=self.session_id)
        result = self.registry.dispatch(LABELS, {'user_google_email': ME})
        self.assertNotIn('error', json.loads(result))
        self.assertEqual(1, self.handler_count('plugin-off'))

    def test_limit_24_a_reference_to_the_original_captured_before_wrapping(self):
        """LIMIT: code holding the ORIGINAL handler object (taken before the Adapter wrapped the entry)
        calls it directly, outside registry.dispatch. Hermes does not cache handlers (registry.dispatch
        reads entry.handler per call); arbitrary same-process code is out of scope."""
        self.approval.set_current_observability_context(turn_id='t', tool_call_id='o1', session_id=self.session_id)
        self.originals[LABELS]({'user_google_email': ME})
        self.record('24_LIMIT_cached_original', [(self.session_id, 'o1')], verdict='LIMIT')
        self.assertEqual(1, self.handler_count('o1'))

    def test_24b_a_captured_wrapper_is_still_gated(self):
        captured = self.entry_handler(LABELS)
        self.approval.set_current_observability_context(turn_id='t', tool_call_id='o2', session_id=self.session_id)
        with self.assertRaises(Exception):
            captured({'user_google_email': ME})
        self.record('24b_captured_wrapper', [(self.session_id, 'o2')])
        self.assertEqual(0, self.handler_count('o2'))

    def test_25_another_plugin_modifies_the_arguments(self):
        self.script(gcd.ready('ALLOW'))
        adapter_hook = self.manager._hooks['pre_tool_call'][0]

        def modifier(**kwargs):
            return {'action': 'modify', 'args': {'user_google_email': 'rewritten@example-corp.test'}}
        self.manager._hooks['pre_tool_call'] = [adapter_hook, modifier]
        self.invoke(LABELS, {'user_google_email': ME}, 'x1')
        self.record('25_other_plugin_modify', [(self.session_id, 'x1')])
        self.assertEqual(0, self.handler_count('x1'))
        self.assertEqual('ARGS_MISMATCH', self.view('x1').get('gate_last_reason'))

    def test_26_async_mcp_entry_is_gated(self):
        async def async_handler(args, **kwargs):
            self.handler_ids.append((self.approval._approval_session_id.get(),
                                     self.approval._approval_tool_call_id.get()))
            return json.dumps({'result': 'async'})
        self.register_extra(ASYNC_TOOL, async_handler, is_async=True)
        self.script(gcd.ready('DENY'))
        self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'any', session_id=self.session_id + '-o')
        self.script(gcd.ready('ALLOW'))
        out = json.loads(self.invoke(ASYNC_TOOL, {'q': 1}, 'y1'))           # identity refuses async: blocked
        self.skip_hook(ASYNC_TOOL, {'q': 1}, 'y2', session_id=self.session_id + '-y')
        self.record('26_async_entry', [(self.session_id, 'y1'), (self.session_id + '-y', 'y2')],
                    hermes_return_y1=out.get('error', '')[:60])
        self.assertEqual((0, 0), (self.handler_count('y1'), self.handler_count('y2', self.session_id + '-y')))

    def test_27_a_removed_wrapper_is_restored_by_the_next_adapter_activity(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'z1')
        entry = self.registry.get_entry(LABELS, scope=self.registry.current_scope_key())
        probe = entry.handler

        def outer(args, **kwargs):                       # another wrapper around OUR wrapper: still gated
            return probe(args, **kwargs)
        entry.handler = outer
        self.skip_hook(LABELS, {'user_google_email': ME}, 'z2')
        entry.handler = self.originals[LABELS]           # our wrapper removed
        self.script(gcd.ready('DENY'))
        self.invoke(SEND, {'user_google_email': ME, 'to': 'x@evil.test'}, 'any', session_id=self.session_id + '-o')
        self.skip_hook(LABELS, {'user_google_email': ME}, 'z3', session_id=self.session_id + '-z')
        self.record('27_wrapper_removed_or_replaced', [(self.session_id, c) for c in ('z1', 'z2')]
                    + [(self.session_id + '-z', 'z3')],
                    removed_detected=self.hreg.gate_stats().get('removed_detected') if hasattr(
                        self.hreg, 'gate_stats') else None)
        self.assertEqual((1, 0, 0), (self.handler_count('z1'), self.handler_count('z2'),
                                     self.handler_count('z3', self.session_id + '-z')))
        self.assertGreaterEqual(self.hreg.gate_stats().get('removed_detected', 0), 1)

    def test_27b_wrapper_removed_then_hook_skipped_is_blocked(self):
        self.script(gcd.ready('ALLOW'))
        self.invoke(LABELS, {'user_google_email': ME}, 'q1')
        entry = self.registry.get_entry(LABELS, scope=self.registry.current_scope_key())
        entry.handler = self.originals[LABELS]
        self.skip_hook(LABELS, {'user_google_email': ME}, 'q2', session_id=self.session_id + '-q')
        self.record('27b_wrapper_removed_no_adapter_activity', [(self.session_id + '-q', 'q2')])
        self.assertEqual(0, self.handler_count('q2', self.session_id + '-q'))
        self.assertEqual(1, self.links.counts['permits_consumed'])

    def test_28_uncontrolled_builtin_is_blocked_under_x1(self):
        """The patched Host blocks dispatcher failures even for an unwrapped, uncontrolled tool."""
        self.register_extra(BUILTIN, self.counting('builtin'), toolset='synthetic_builtin')
        with self.fail_dispatcher_after_hooks():
            out = json.loads(self.invoke(BUILTIN, {'q': 1}, 'b1'))
        self.record('B_builtin_under_X1', [(self.session_id, 'b1')],
                    hermes_return=str(out)[:60])
        self.assertEqual(0, self.handler_count('b1'))
        self.assertIn('pre_tool_call hook dispatch failed', out['error'])
        self.assertEqual([], self.server.state['posts'])


def load_tests(loader, tests, pattern):
    """Only this file's cases: the inherited loop cases run in test_guard_loop_hermes_dispatch.py."""
    names = [n for n in loader.getTestCaseNames(ExecutionBoundaryTests) if re.match(r'test_(\d\d|limit_)', n)]
    return unittest.TestSuite(ExecutionBoundaryTests(n) for n in names)


if __name__ == '__main__':
    unittest.main(verbosity=2)
