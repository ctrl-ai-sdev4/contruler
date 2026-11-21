"""Async built-ins at actual coroutine entry; stdlib-only isolated harness.

Run with CTRLAI_HERMES_SOURCE_ROOT and python3 -I -S -B <file> -v.
A pre-created local event loop avoids opening sockets under the existing strict
I/O fence. Hermes _run_async, registry, middleware, Guard and Permit remain real.
Only synthetic handlers and the classic CLI callback are used.
"""
import asyncio
import contextvars
import importlib
import linecache
import queue
from pathlib import Path
import sys
import threading
from types import FunctionType, ModuleType
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import test_guard_escalate_hermes_dispatch as sync

STANDALONE = __name__ == '__main__'
if STANDALONE:
    for path in (Path(__file__), Path(sync.__file__)):
        linecache.getlines(str(path))
    sync.gld.APPROVAL_SOURCE = sync.gld.APPROVAL_PATH.read_bytes()


async def synthetic_async(args, **kwargs):
    body_calls.append((dict(args), threading.get_ident(), view()['permit_state']))
    if body_action is not None:
        body_action()
    return '{"synthetic":"async"}'


def synthetic_factory(args, **kwargs):
    factory_calls.append(dict(args))
    return original_async(args, **kwargs)


class AsyncBuiltinDispatchTests(sync.GuardEscalateDispatchTests):
    __unittest_skip__ = not STANDALONE
    __unittest_skip_why__ = 'Explicit isolated execution required'
    builtin_tools = ['terminal', 'read_file', 'write_file', 'web_extract']
    tool = 'web_extract'

    @classmethod
    def setUpClass(cls):
        cls.loop = asyncio.new_event_loop()  # Before installing the base harness's I/O fence.
        cls.addClassCleanup(cls.loop.close)
        cls.worker_tasks = queue.Queue()
        def worker():
            while (task := cls.worker_tasks.get()) is not None:
                task()
        cls.worker = threading.Thread(target=worker, daemon=True)
        cls.worker.start()  # Before the existing harness forbids new thread creation.
        def stop_worker():
            cls.worker_tasks.put(None)
            cls.worker.join(5)
        cls.addClassCleanup(stop_worker)
        super().setUpClass()

    def setUp(self):
        super().setUp()
        self.bodies, self.factories, self.prepared = [], [], []
        self.on_prepared = None
        module = ModuleType('tools.web_tools')
        module.__file__ = str(sync.base.HERMES_SOURCE / 'tools/web_tools.py')
        module.registry, module.threading = self.registry, threading
        module.body_calls, module.factory_calls = self.bodies, self.factories
        module.body_action, module.view = None, lambda: self.view(self.routed_ids[1])
        module.original_async = FunctionType(synthetic_async.__code__, vars(module), 'original_async')
        self.module = module
        self.enterContext(patch.dict(sys.modules, {'tools.web_tools': module}))
        self.reference_async = module.original_async
        self.reference_factory = FunctionType(synthetic_factory.__code__, vars(module), 'factory')
        self.register_async(self.reference_async)
        self.addCleanup(self.registry.deregister, self.tool)
        connectors = sys.modules['tools.connectors']
        previous = connectors.is_connector_name
        self.enterContext(patch.object(connectors, 'is_connector_name',
                                      lambda name: False if name == self.tool else previous(name)))
        self.enterContext(patch.object(self.model_tools, '_get_tool_loop', return_value=self.loop))
        self.enterContext(patch.object(self.model_tools, '_get_worker_loop', return_value=self.loop))
        self.real_run_async = self.model_tools._run_async
        self.enterContext(patch.object(self.model_tools, '_run_async', side_effect=self.run_prepared))

    def register_async(self, handler):
        if self.registry.get_entry(self.tool) is not None:
            self.registry.deregister(self.tool)
        self.registry.register(name=self.tool, toolset='web', schema={
            'name': self.tool, 'parameters': {'type': 'object', 'properties': {}}},
            handler=handler, is_async=True)

    def run_prepared(self, coroutine):
        record = self.view(self.routed_ids[1]) if hasattr(self, 'routed_ids') else None
        self.prepared.append((threading.get_ident(), None if record is None else record['permit_state'],
                              len(self.bodies), len(self.factories)))
        if self.on_prepared is not None:
            self.on_prepared()
        return self.real_run_async(coroutine)

    def assert_async(self, cid, count, *, issued=None):
        record = self.view(cid)
        self.assertEqual(('EXECUTED' if count else 'NOT_EXECUTED', 'ACKED', count, count),
                         (record['execution'], record['callback_state'], record['entries'], record['exits']))
        self.assertEqual(count, len(self.bodies))
        self.assertEqual(count, self.links.counts['permits_consumed'])
        self.assertEqual(record['execution'], self.sent(cid)['execution'])
        self.assertEqual(cid, self.sent(cid)['call_id'])
        self.assertEqual(1, len(self.server.state['result_posts']))
        if issued is not None:
            self.assertEqual(issued, self.links.counts['permits_issued'])
        return record

    def test_allow_uses_real_async_dispatch_and_consumes_at_body_start(self):
        self.script(sync.gcd.ready('ALLOW'))
        self.invoke(self.tool, {'urls': ['synthetic-only']}, 'allow')
        self.assert_async('allow', 1, issued=1)
        self.assertEqual([(threading.get_ident(), 'ISSUED', 0, 0)], self.prepared)
        self.assertEqual('CONSUMED', self.bodies[0][2])
        self.assertEqual(threading.get_ident(), self.bodies[0][1])

    def test_once_uses_existing_approval_and_exact_argument_snapshot(self):
        args = {'urls': ['합성 경로'], 'limit': 1}
        self.invoke(self.tool, args, 'once')
        self.assert_async('once', 1, issued=1)
        self.assertEqual(args, self.bodies[0][0])
        self.assertEqual(1, len(self.prompts))
        self.assertTrue(self.prompts[0][2]['require_complete_display'])
        self.assertEqual('once', self.view('once')['user_decision'])

    def test_sync_factory_does_not_run_before_consumption(self):
        self.register_async(self.reference_factory)
        self.invoke(self.tool, {}, 'factory')
        self.assert_async('factory', 1, issued=1)
        self.assertEqual([(threading.get_ident(), 'ISSUED', 0, 0)], self.prepared)
        self.assertEqual([{}], self.factories)

    def test_policy_deny_never_creates_original_coroutine(self):
        self.script(sync.gcd.ready('DENY'))
        self.invoke(self.tool, {}, 'policy-deny')
        self.assert_async('policy-deny', 0, issued=0)
        self.assertEqual([], self.prepared)

    def test_user_deny(self):
        self.choice = 'deny'
        self.invoke(self.tool, {}, 'deny')
        self.assert_async('deny', 0, issued=0)

    def test_callback_absence(self):
        self.terminal._get_approval_callback.return_value = None
        self.invoke(self.tool, {}, 'no-callback')
        self.assert_async('no-callback', 0, issued=0)

    def test_user_timeout(self):
        self.choice = 'timeout'
        self.invoke(self.tool, {}, 'timeout')
        self.assert_async('timeout', 0, issued=0)

    def test_arguments_changed_during_prompt(self):
        self.on_prompt = lambda: self.routed_args.update(changed=True)
        self.invoke(self.tool, {}, 'args-prompt')
        self.assert_async('args-prompt', 0, issued=0)

    def test_handler_changed_during_prompt(self):
        self.on_prompt = lambda: self.register_async(self.reference_factory)
        self.invoke(self.tool, {}, 'handler')
        self.assert_async('handler', 0, issued=0)

    def test_entry_replaced_with_same_probe_during_prompt(self):
        self.on_prompt = lambda: self.register_async(self.entry_handler(self.tool))
        self.invoke(self.tool, {}, 'entry')
        self.assert_async('entry', 0, issued=0)

    def test_shape_changed_during_prompt(self):
        self.on_prompt = lambda: setattr(self.registry.get_entry(self.tool), 'is_async', False)
        self.invoke(self.tool, {}, 'shape')
        self.assert_async('shape', 0, issued=0)

    def test_allow_is_bound_to_original_entry_before_coroutine_creation(self):
        self.script(sync.gcd.ready('ALLOW'))
        self.after_router = lambda *a: self.register_async(self.entry_handler(self.tool))
        self.invoke(self.tool, {}, 'allow-entry')
        self.assert_async('allow-entry', 0, issued=1)

    def test_allow_requires_original_live_middleware_frame(self):
        self.script(sync.gcd.ready('ALLOW'))
        self.invoke(self.tool, {}, 'allow-no-frame', outer=False)
        self.assert_async('allow-no-frame', 0, issued=0)

    def test_allow_deadline_between_creation_and_entry(self):
        clock = self.use_clock()
        self.script(sync.gcd.ready('ALLOW'))
        self.on_prepared = lambda: setattr(clock, 'now', clock.now + 9)
        self.invoke(self.tool, {}, 'allow-late')
        self.assertEqual('APPROVAL_EXPIRED', self.assert_async('allow-late', 0, issued=1)['gate_last_reason'])

    def test_once_deadline_between_creation_and_entry(self):
        clock = self.use_clock()
        self.on_prepared = lambda: setattr(clock, 'now', clock.now + 9)
        self.invoke(self.tool, {}, 'once-late')
        self.assertEqual('APPROVAL_EXPIRED', self.assert_async('once-late', 0, issued=1)['gate_last_reason'])

    def test_post_cancelled_between_creation_and_entry(self):
        self.on_prepared = lambda: self.links.on_post({
            'session_id': self.session_id, 'tool_call_id': 'post-cancel', 'status': 'cancelled'})
        self.invoke(self.tool, {}, 'post-cancel')
        self.assert_async('post-cancel', 0, issued=1)

    def test_thread_stop_between_creation_and_entry(self):
        self.on_prepared = lambda: setattr(self, 'stop', True)
        self.invoke(self.tool, {}, 'stop')
        self.assert_async('stop', 0, issued=1)

    def test_arguments_changed_between_creation_and_entry(self):
        self.on_prepared = lambda: self.routed_args.update(changed=True)
        self.invoke(self.tool, {}, 'args-start')
        self.assertEqual('ARGS_MISMATCH', self.assert_async('args-start', 0, issued=1)['gate_last_reason'])

    def test_original_changed_between_creation_and_entry(self):
        self.on_prepared = lambda: setattr(self.entry_handler(self.tool), 'original', self.reference_factory)
        self.invoke(self.tool, {}, 'original-start')
        self.assert_async('original-start', 0, issued=1)

    def test_entry_changed_between_creation_and_entry(self):
        self.on_prepared = lambda: self.register_async(self.entry_handler(self.tool))
        self.invoke(self.tool, {}, 'entry-start')
        self.assert_async('entry-start', 0, issued=1)

    def test_probe_shape_changed_between_creation_and_entry(self):
        self.on_prepared = lambda: setattr(self.entry_handler(self.tool), 'is_async', False)
        self.invoke(self.tool, {}, 'probe-shape')
        self.assert_async('probe-shape', 0, issued=1)

    def test_async_builtin_cannot_use_the_eager_mcp_probe_shape(self):
        eager = self.hreg.HandlerProbe(self.reference_async, self.tool, is_async=True)
        entry = self.registry.get_entry(self.tool)
        entry.handler = eager
        self.hreg._PROBES[id(self.reference_async)] = (eager, entry)
        self.invoke(self.tool, {}, 'eager-probe')
        # Identity refusal precedes PRE: there is no evaluation requiring ACK.
        view = self.view('eager-probe')
        self.assertEqual(('NOT_EXECUTED', 'NOT_REQUIRED', 0, 0),
                         (view['execution'], view['callback_state'], view['entries'], view['exits']))
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])
        self.assertEqual([], self.server.state['result_posts'])
        self.assertEqual([], self.bodies)
        self.assertEqual([], self.prepared)

    def test_shape_changed_between_creation_and_entry(self):
        self.on_prepared = lambda: setattr(self.registry.get_entry(self.tool), 'is_async', False)
        self.invoke(self.tool, {}, 'shape-start')
        self.assert_async('shape-start', 0, issued=1)

    def test_inactive_approval_frame(self):
        self.on_prepared = lambda: self.router.approval_scope.current.set(None)
        self.invoke(self.tool, {}, 'frame')
        self.assert_async('frame', 0, issued=1)

    def test_foreign_call_ids_at_start(self):
        self.script(sync.gcd.ready('ALLOW'))
        def runner(coro):
            tokens = self.approval.set_current_observability_context(
                session_id=self.session_id, tool_call_id='foreign', turn_id='synthetic_turn')
            try:
                return self.real_run_async(coro)
            finally:
                self.approval.reset_current_observability_context(tokens)
        self.model_tools._run_async.side_effect = runner
        self.invoke(self.tool, {}, 'foreign-ids')
        self.assertEqual('ASYNC_CONTEXT_MISMATCH', self.assert_async('foreign-ids', 0, issued=1)['gate_last_reason'])

    def test_permit_cannot_be_consumed_by_two_prepared_coroutines(self):
        def runner(coro):
            duplicate = self.entry_handler(self.tool)(self.routed_args)
            result = self.real_run_async(coro)
            with self.assertRaises(self.hreg.ExecutionNotPermitted):
                self.real_run_async(duplicate)
            return result
        self.model_tools._run_async.side_effect = runner
        self.invoke(self.tool, {}, 'duplicate')
        self.assert_async('duplicate', 1, issued=1)

    def test_copied_context_on_foreign_thread_is_not_authority(self):
        self.script(sync.gcd.ready('ALLOW'))
        def runner(coro):
            context, errors = contextvars.copy_context(), []
            def worker():
                try:
                    context.run(self.loop.run_until_complete, coro)
                except BaseException as error:
                    errors.append(error)
            done = threading.Event()
            def task():
                try:
                    worker()
                finally:
                    done.set()
            self.worker_tasks.put(task)
            self.assertTrue(done.wait(5))
            self.assertEqual(1, len(errors))
            raise errors[0]
        self.model_tools._run_async.side_effect = runner
        self.invoke(self.tool, {}, 'thread')
        self.assertEqual('ASYNC_CONTEXT_MISMATCH', self.assert_async('thread', 0, issued=1)['gate_last_reason'])

    def test_task_cancelled_before_body_start_never_consumes(self):
        def runner(coro):
            task = self.loop.create_task(coro)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                self.loop.run_until_complete(task)
            self.links.on_post({'session_id': self.session_id, 'tool_call_id': 'task-cancel',
                                'status': 'cancelled'})
            return '{"error":"cancelled before task start"}'
        self.model_tools._run_async.side_effect = runner
        self.invoke(self.tool, {}, 'task-cancel')
        self.assert_async('task-cancel', 0, issued=1)

    def test_original_exception_is_executed_and_acked(self):
        def fail():
            raise RuntimeError('synthetic async failure')
        self.module.body_action = fail
        self.invoke(self.tool, {}, 'exception')
        self.assertEqual('raise', self.assert_async('exception', 1, issued=1)['exit_kind'])

    def test_cancellation_after_body_entry_is_executed(self):
        def cancel():
            raise asyncio.CancelledError()
        self.module.body_action = cancel
        with self.assertRaises(asyncio.CancelledError):
            self.invoke(self.tool, {}, 'cancel-entered')
        # The Host's abandonment POST, separately from the original coroutine exception.
        self.links.on_post({'session_id': self.session_id, 'tool_call_id': 'cancel-entered', 'status': 'cancelled'})
        self.assertEqual('raise', self.assert_async('cancel-entered', 1, issued=1)['exit_kind'])

    def test_removed_probe_before_start_is_not_silently_reinstalled_by_validation(self):
        self.on_prepared = lambda: setattr(self.registry.get_entry(self.tool), 'handler', self.reference_async)
        self.invoke(self.tool, {}, 'removed-probe')
        self.assert_async('removed-probe', 0, issued=1)

    def test_unloaded_probe_cannot_reinstall_itself_or_run_original(self):
        self.invoke(self.tool, {}, 'before-unload')
        self.assert_async('before-unload', 1, issued=1)
        captured = self.entry_handler(self.tool)
        self.unload()
        self.assertIs(self.registry.get_entry(self.tool).handler, self.reference_async)
        with self.assertRaises(self.hreg.ExecutionNotPermitted):
            self.loop.run_until_complete(captured({}))
        self.assertIs(self.registry.get_entry(self.tool).handler, self.reference_async)
        self.assertEqual({}, self.hreg._PROBES)
        self.assertEqual({}, self.hreg._BUILTIN_PINS)
        self.assertEqual(1, len(self.bodies))

    def test_initial_registration_sweep_blocks_pre_skipped_dispatch(self):
        self.unload()
        self.install_adapter(self.builtin_tools)
        self.assertIsInstance(self.entry_handler(self.tool), self.hreg.AsyncBuiltinProbe)
        tokens = self.approval.set_current_observability_context(
            session_id=self.session_id, tool_call_id='no-pre', turn_id='synthetic_turn')
        try:
            out = self.registry.dispatch(self.tool, {})
        finally:
            self.approval.reset_current_observability_context(tokens)
        self.assertIn('error', sync.json.loads(out))
        self.assertEqual([], self.bodies)
        self.assertEqual(0, self.links.counts['permits_issued'])
        self.assertEqual([], self.server.state['posts'])


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(AsyncBuiltinDispatchTests(name) for name in
                              sorted(n for n in AsyncBuiltinDispatchTests.__dict__ if n.startswith('test_')))


if __name__ == '__main__':
    unittest.main()
