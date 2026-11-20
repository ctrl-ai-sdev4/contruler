"""Opt-in, source-backed Hermes dispatch integration; no real Tool execution.

Legacy classes run ONLY as a separate, isolated stdlib Python process:
    python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py -v

Normal discovery skips the legacy classes. WrappedHermesDispatchTests uses
pytest with in-memory doubles and no process audit or filesystem Home. The
standalone process installs import/I/O guards BEFORE reading Hermes modules.
Actual installed source supplies model_tools, PluginManager, Hook aggregation,
and ToolRegistry.dispatch. Config, bootstrap utilities, observers and unrelated
Tool surfaces are memory stubs. This is not a Plugin installation or Agent test.
Audit hooks cannot be removed: never embed the standalone runner in a host.
Select HttpDenyHermesDispatchTests explicitly in a fresh standalone process for
the loopback HTTP cases, including pre-execution failures. Other cases retain
the original no-network guard. A failure veto is not a policy DENY Decision.
"""

from contextlib import ExitStack, contextmanager
import contextvars
from copy import deepcopy
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from types import FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def _hermes_source_root():
    """Resolve configuration only; do not inspect or load a Hermes installation."""
    value = os.environ.get("CTRLAI_HERMES_SOURCE_ROOT")
    if value is None:
        return Path.home() / ".hermes" / "hermes-agent"
    if not value.strip():
        raise ValueError("CTRLAI_HERMES_SOURCE_ROOT must not be empty")
    root = Path(value).expanduser()
    if not root.is_absolute():
        raise ValueError("CTRLAI_HERMES_SOURCE_ROOT must be an absolute source root")
    return root


ROOT = Path(__file__).resolve().parents[2]
# Capture before prepare_sources() clears the process environment.
HERMES_SOURCE = _hermes_source_root()
SYNTHETIC_HOME = '/__ctrlai_allow_dispatch_test_home__'
STANDALONE = __name__ == '__main__'
VIOLATIONS = []
GMAIL_TOOL = 'mcp__ctrlai_gmail__list_gmail_labels'
# Explicit synthetic PD trace IDs, not receipts of real policy evaluation.
SYNTHETIC_DECISION_ID = 'synthetic-dispatch-decision'
SYNTHETIC_EVALUATION_ID = 'synthetic-dispatch-evaluation'

# Full modules are compiled unchanged from these exact paths, never extracted
# functions or copied implementations. No Hermes directory is added to sys.path.
HERMES_MODULES = (
    'hermes_constants', 'registration_lifecycle', 'toolsets', 'model_tools',
    'tools.approval_context', 'tools.approval_human_wait', 'agent.deadline',
    'tools.registry', 'tools.arg_coercion', 'tools.schema_sanitizer', 'tools.local_tool_discovery',
    'hermes_cli.middleware', 'hermes_cli.lifecycle', 'hermes_cli.plugins',
    'hermes_cli.plugins_manifest', 'hermes_cli.plugins_discovery',
    'hermes_cli.plugins_loader', 'hermes_cli.plugins_dispatch',
    'hermes_cli.plugins_ledger', 'hermes_cli.plugins_state',
    'hermes_cli.plugins_content',
    'hermes_cli.plugin_capabilities', 'hermes_cli.relay_plugin_cutover',
)
ADAPTER_MODULES = (
    'allow_hook', 'hermes_registry', 'terminal_identity', 'request', 'policy_transport', 'terminal_resume',
    'owner_identity', 'runtime_bridge', 'runtime_resources',
)


def displayed_approval(description):
    """Decode the labelled builtin prompt to compare it with the evaluated input."""
    fields = dict(line.split(': ', 1) for line in description.splitlines())
    policy = {'title': json.loads(fields['정책 제목'])}
    for field, label in (('risks', '위험'), ('unchecked', '미확인')):
        items = [json.loads(value) for key, value in fields.items() if key.startswith(label + ' [')]
        policy[field] = items if items else json.loads(fields[label])
    policy.update(json.loads(fields.get('추가 정책 정보', '{}')))
    return policy, {'tool_name': json.loads(fields['Tool 이름']), 'arguments': json.loads(fields['실행 인자'])}


def forbidden(operation):
    VIOLATIONS.append(operation)
    raise PermissionError('Isolated test forbids ' + operation)


def stub(name, *, package=False, **attributes):
    module = ModuleType(name)
    if package:
        module.__path__ = []
    module.__dict__.update(attributes)
    return module


def synthetic_mcp_factory(server_name, tool_name, tool_timeout, *, native_images=False):
    """Reuse test_mcp_identity's closure-shaped double, never a live MCP client."""
    def _handler(args, **kwargs):
        handler_calls.append((server_name, tool_name, native_images))
        return record_handler(args, **kwargs)
    return _handler


class SourceOnlyLoader(importlib.abc.Loader):
    def __init__(self, path):
        self.path = path

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        # Avoid SourceFileLoader's bytecode cache reads and writes entirely.
        code = compile(self.path.read_bytes(), str(self.path), 'exec', dont_inherit=True)
        exec(code, module.__dict__)


STDLIB_DIR = (Path(sys.base_prefix) / 'lib' /
              f'python{sys.version_info.major}.{sys.version_info.minor}').resolve()
ABSENT_STDLIB_PROBES = []


def absent_stdlib_probe(fullname):
    """True only for an optional top-level import that the interpreter's OWN
    standard library attempts and that does not exist in this interpreter.

    Example: Python 3.12 platform.py runs `try: import _wmi / except ImportError`
    at import time (uuid imports platform), and 3.12 omits the Windows-only
    `_wmi` from sys.stdlib_module_names (3.13 lists it). Such a probe must fail
    the normal way (ModuleNotFoundError), not as a guard violation. Anything
    that exists, is a submodule, or is imported by non-stdlib code (Hermes,
    Adapter, this test) is still refused by SourceAllowlist.
    """
    if '.' in fullname:
        return False
    # The importer is the first frame outside the import machinery itself
    # (frozen bootstrap and the importlib package, e.g. import_module()).
    machinery = STDLIB_DIR / 'importlib'
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_code.co_filename
        if not (name.startswith('<frozen importlib') or Path(name).resolve().is_relative_to(machinery)):
            break
        frame = frame.f_back
    if frame is None:
        return False
    importer = Path(frame.f_code.co_filename).resolve()
    if (not importer.is_relative_to(STDLIB_DIR)
            or {'site-packages', 'dist-packages'}.intersection(importer.parts)):
        return False
    search = [str(STDLIB_DIR), str(STDLIB_DIR / 'lib-dynload')]
    return (importlib.machinery.BuiltinImporter.find_spec(fullname) is None
            and importlib.machinery.FrozenImporter.find_spec(fullname) is None
            and importlib.machinery.PathFinder.find_spec(fullname, search) is None)


class SourceAllowlist(importlib.abc.MetaPathFinder):
    def __init__(self, sources):
        self.sources = sources

    def find_spec(self, fullname, path=None, target=None):
        source = self.sources.get(fullname)
        if source is not None:
            return importlib.util.spec_from_file_location(
                fullname, source, loader=SourceOnlyLoader(source),
                submodule_search_locations=[] if source.name == '__init__.py' else None,
            )
        if fullname.split('.')[0] in sys.stdlib_module_names:
            return None
        if absent_stdlib_probe(fullname):
            # Normal import semantics for a module that does not exist here: the
            # standard library's own `try: import X / except ImportError` runs.
            ABSENT_STDLIB_PROBES.append(fullname)
            raise ModuleNotFoundError(f'No module named {fullname!r}', name=fullname)
        forbidden('unexpected import: ' + fullname)


def install_io_guard(sources, *, receiver_port=None):
    allowed_sources = {path.resolve() for path in sources.values()}
    allowed_sources.add(Path(__file__).resolve())
    # Resolved before SourceAllowlist: do not trigger lazy _sysconfigdata imports here.
    stdlib = STDLIB_DIR

    def code_read_allowed(value):
        if not isinstance(value, (str, bytes, os.PathLike)):
            return False
        path = Path(os.fsdecode(value)).resolve()
        if path in allowed_sources:
            return True
        # Only Python/extension code from the interpreter's stdlib. In
        # particular, site-packages, config, credentials and user data are denied.
        return (path.is_relative_to(stdlib)
                and not {'site-packages', 'dist-packages'}.intersection(path.parts)
                and (path.suffix in {'.py', '.pyc'} or '.so' in path.name))

    denied_events = {
        'subprocess.Popen', 'os.system', 'os.posix_spawn', 'os.exec',
        'os.fork', 'os.forkpty', 'ctypes.dlopen',
        'os.mkdir', 'os.remove', 'os.rename', 'os.rmdir', 'os.link',
        'os.symlink', 'os.truncate', 'os.chmod', 'os.chown', 'os.utime',
    }

    def audit(event, args):
        if event == 'open':
            path, mode, flags = args
            write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
            if (flags & write_flags or (isinstance(mode, str) and any(c in mode for c in 'wax+'))
                    or not code_read_allowed(path)):
                forbidden('file access')
        elif event in {'os.listdir', 'os.scandir'}:
            value = args[0]
            if not isinstance(value, (str, bytes, os.PathLike)):
                forbidden('directory access')
            directory = Path(os.fsdecode(value)).resolve()
            if (not directory.is_relative_to(stdlib)
                    or {'site-packages', 'dist-packages'}.intersection(directory.parts)):
                forbidden('directory access')
        elif event.startswith('socket.'):
            # The Receiver is already bound and running. No new bind, DNS name,
            # other destination, socket family, or protocol is permitted.
            if receiver_port is not None:
                if (event == 'socket.__new__' and args[1] == socket.AF_INET
                        and args[2] == socket.SOCK_STREAM
                        and args[3] in (0, socket.IPPROTO_TCP)):
                    return
                if event == 'socket.connect' and args[1] == ('127.0.0.1', receiver_port):
                    return
                if event == 'socket.getaddrinfo' and args[:2] == ('127.0.0.1', receiver_port):
                    return
            forbidden(event)
        elif event in denied_events:
            forbidden(event)

    sys.addaudithook(audit)


def prepare_sources(stack, *, receiver_port=None, pytest_mode=False):
    if not pytest_mode and not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise RuntimeError('Use a fresh python3 -I -S -B process; refusing unsafe startup')
    # Process-local only; do not preserve or use inherited credential values.
    if pytest_mode:
        # In-memory scope only: no Home directory, config or process audit setup.
        stack.enter_context(patch.dict(os.environ, {'HERMES_HOME': SYNTHETIC_HOME}))
        stack.enter_context(patch.object(sys, 'dont_write_bytecode', True))
        stack.enter_context(patch.dict(sys.modules))
        for name in tuple(sys.modules):
            if (name.split('.')[0] in {'tools', 'agent', 'hermes_cli', 'ctrlai_adapter'}
                    or name in HERMES_MODULES or name in {'utils', 'hermes_yaml'}):
                sys.modules.pop(name, None)
    else:
        os.environ.clear()
        os.environ['HERMES_HOME'] = SYNTHETIC_HOME
        sys.dont_write_bytecode = True

    sources = {name: HERMES_SOURCE.joinpath(*name.split('.')).with_suffix('.py')
               for name in HERMES_MODULES}
    adapter_root = ROOT / 'adapter/hermes_plugin/ctrlai_adapter'
    sources['ctrlai_adapter'] = adapter_root / '__init__.py'
    sources.update({f'ctrlai_adapter.{name}': adapter_root / f'{name}.py'
                    for name in ADAPTER_MODULES})
    controlled = set(sources) | {'tools', 'hermes_cli', 'utils', 'hermes_yaml'}
    if controlled.intersection(sys.modules):
        raise RuntimeError('Hermes/Adapter modules already loaded; use a fresh process')

    def memory_config():
        # Caller-thread callbacks keep timeout workers outside this test's scope.
        return {'plugins': {'hook_callback_timeout': 0}}

    def not_connector(name):
        if name not in {'terminal', 'read_file', GMAIL_TOOL}:
            forbidden('unexpected tool dispatch')
        return False

    modules = {
        'tools': stub('tools', package=True),
        # This suite isolates execution dispatch. The local Hermes fork also
        # imports its metadata bridge; exercise that separate path in its own
        # tests, without enabling filesystem/network workers in this harness.
        'tools.metadata_push': stub('tools.metadata_push',
                                    capture_builtins=lambda *a, **k: None,
                                    start=lambda *a, **k: None),
        'agent': stub('agent', package=True),
        'agent.i18n': stub('agent.i18n', t=lambda key, **kwargs: key),
        'hermes_cli': stub('hermes_cli', package=True),
        'hermes_cli.config': stub('hermes_cli.config', load_config_readonly=memory_config,
                                 cfg_get=lambda *a, **k: forbidden('config lookup')),
        'utils': stub('utils', env_var_enabled=lambda *a, **k: False, is_truthy_value=bool,
                      fast_safe_load=lambda *a, **k: forbidden('YAML read'),
                      file_signature=lambda *a, **k: forbidden('file signature')),
        'hermes_yaml': stub('hermes_yaml', safe_load=lambda *a, **k: forbidden('YAML read')),
        'hermes_cli.observability': stub('hermes_cli.observability',
                                       observe_lifecycle=lambda *a, **k: None,
                                       handles_hook=lambda *a, **k: False),
        'tools.todo_tool': stub('tools.todo_tool', TODO_LEGACY_ALIASES=('todo',),
                                TODO_SCHEMA={'name': 'todo_list'}),
        'tools.tool_search': stub('tools.tool_search', is_bridge_tool=lambda name: False),
        'tools.connectors': stub('tools.connectors', package=True, is_connector_name=not_connector,
                                dispatch_connector_call=lambda *a, **k: forbidden('connector execution')),
        'tools.connectors.gateway': stub('tools.connectors.gateway', package=True),
        'tools.connectors.gateway.names': stub('tools.connectors.gateway.names',
                                              parse_connector_name=lambda name: None),
        'tools.file_tools_read_tracking': stub('tools.file_tools_read_tracking',
                                             notify_other_tool_call=lambda *a, **k: None),
        'acp_adapter': stub('acp_adapter', package=True),
        'acp_adapter.edit_approval': stub('acp_adapter.edit_approval',
                                        maybe_require_edit_approval=lambda *a, **k: None),
    }
    stack.enter_context(patch.dict(sys.modules, modules))
    finder = SourceAllowlist(sources)
    sys.meta_path.insert(0, finder)
    stack.callback(sys.meta_path.remove, finder)
    # Installed before the FIRST Hermes source import, not merely before calls.
    if not pytest_mode:
        install_io_guard(sources, receiver_port=receiver_port)
    if receiver_port is None:
        stack.enter_context(patch.object(socket, 'socket', side_effect=lambda *a, **k: forbidden('socket')))
    stack.enter_context(patch.object(subprocess, 'Popen', side_effect=lambda *a, **k: forbidden('process')))
    stack.enter_context(patch.object(threading.Thread, 'start',
                                     side_effect=lambda *a, **k: forbidden('thread start')))

    registry_module = importlib.import_module('tools.registry')
    registry = registry_module.ToolRegistry()
    stack.enter_context(patch.object(registry_module, 'registry', registry))
    builtin_discovery = stack.enter_context(
        patch.object(registry_module, 'discover_builtin_tools', return_value=[]))
    plugins = importlib.import_module('hermes_cli.plugins')
    manager = plugins.PluginManager(scope_key=SYNTHETIC_HOME)
    manager._discovered = True
    stack.enter_context(patch.object(plugins, '_delivery_manager', return_value=manager))
    plugin_discovery = stack.enter_context(patch.object(plugins, 'discover_plugins', return_value=None))
    stack.enter_context(patch.object(manager, 'discover_and_load',
                                     side_effect=lambda *a, **k: forbidden('Plugin discovery')))
    model_tools = importlib.import_module('model_tools')
    coercion = importlib.import_module('tools.arg_coercion')
    adapter = importlib.import_module('ctrlai_adapter')
    allow = importlib.import_module('ctrlai_adapter.allow_hook')
    identity = importlib.import_module('ctrlai_adapter.terminal_identity')
    return (model_tools, registry_module, registry, coercion, plugins, manager,
            adapter, allow, identity, builtin_discovery, plugin_discovery)


@unittest.skipUnless(STANDALONE, 'Explicit isolated execution required: python3 -I -S -B <file> -v')
class AllowHermesDispatchTests(unittest.TestCase):
    guard_port = 12345

    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        (cls.model_tools, cls.registry_module, cls.registry, cls.coercion, cls.plugins,
         cls.manager, cls.adapter, cls.allow, cls.identity,
         cls.builtin_discovery, cls.plugin_discovery) = prepare_sources(cls.stack)

    def setUp(self):
        self.events = []
        self.handler_calls = []
        self.policy_results = []
        self.policy_errors = []
        self.decision = 'ALLOW'
        self.phase = 'idle'
        self.callback_result = 'not called'
        self.approval_context = importlib.import_module('tools.approval_context')
        self.human_wait = importlib.import_module('tools.approval_human_wait')
        token = self.approval_context.set_current_session_key('host_approval_session')
        self.addCleanup(self.approval_context.reset_current_session_key, token)
        self.enterContext(patch.object(self.approval_context, '_get_approval_timeout', return_value=300))
        self.enterContext(patch.dict(self.human_wait._human_wait_states, {}, clear=True))
        self.manager._hooks.clear()
        while self.adapter.take_post_tool_observation() is not None:
            pass
        self.addCleanup(self.drain_observations)
        # The display classifier imports unrelated Agent code. Supply only the
        # observer status for this success fixture, not an execution verdict.
        self.enterContext(patch.object(
            self.model_tools, '_tool_result_observer_fields', return_value=('ok', None, None)))
        self.assertIs(self.model_tools.registry, self.registry)
        self.assertIs(self.registry_module.registry, self.registry)
        self.assertIs(self.coercion.registry, self.registry)
        self.builtin_discovery.assert_called_once_with()
        self.plugin_discovery.assert_called_once_with()
        self.assertEqual(str(HERMES_SOURCE / 'model_tools.py'),
                         self.model_tools.handle_function_call.__code__.co_filename)

        def fake_handler(args, **kwargs):
            self.events.append('handler')
            self.handler_calls.append((dict(args), dict(kwargs)))
            self.assertEqual('hermes_dispatch', self.phase)
            return json.dumps({'synthetic_handler': True})

        self.fake_handler = fake_handler
        # The sole registered Tool is memory-only. No real terminal module is
        # imported; the trusted identity observation is explicitly mocked below.
        self.registry.register(
            name='terminal', toolset='terminal',
            schema={'name': 'terminal', 'parameters': {'type': 'object',
                    'properties': {'command': {'type': 'string'}}}},
            handler=fake_handler,
        )
        self.assertEqual(['terminal'], self.registry.get_all_tool_names())
        real_dispatch = self.registry.dispatch

        def traced_dispatch(*args, **kwargs):
            self.events.append('dispatch')
            self.assertEqual('after_callback', self.phase)
            self.phase = 'hermes_dispatch'
            return real_dispatch(*args, **kwargs)

        def fake_guard(request, **kwargs):
            self.assertEqual('callback', self.phase)
            self.assertEqual([], self.handler_calls)
            self.events.append('guard_reply')
            transport = importlib.import_module('ctrlai_adapter.policy_transport')
            ids = ('request_id', 'session_id', 'call_id')
            response = {'tool_call': {key: request[key] for key in ids},
                        'decision_id': SYNTHETIC_DECISION_ID,
                        'evaluation_id': SYNTHETIC_EVALUATION_ID,
                        'decision': self.decision,
                        'directive': 'CONTINUE' if self.decision == 'ALLOW' else 'BLOCK'}
            if self.decision == 'ESCALATE':
                response.update(
                    directive='REQUEST_USER_DECISION', decision_id='synthetic_decision',
                    evaluation_id='synthetic_evaluation',
                    message={'title': '합성 판단 요청', 'risks': ['risk', 'risk'],
                             'unchecked': [], 'extra': {'preserved': True}})
            result = transport._parse_policy_response(
                json.dumps(response).encode('utf-8'),
                expected_ids=tuple(request[key] for key in ids))
            # Appended only after successful parsing: an exception swallowed by
            # the Hook must not masquerade as a normally received DENY.
            self.policy_results.append(deepcopy(result))
            return result

        settings = {'ctrlai_execution_mode': 'policy', 'ctrlai_guard_port': self.guard_port}
        context = SimpleNamespace(get_config=settings.get, register_hook=Mock(), on_unload=Mock())
        self.adapter.register(context)
        self.assertEqual(2, context.register_hook.call_count)
        hooks = dict(call.args for call in context.register_hook.call_args_list)
        self.assertEqual({'pre_tool_call', 'post_tool_call'}, set(hooks))
        router = hooks['pre_tool_call']
        self.assertIs(self.adapter._on_post_tool_call, hooks['post_tool_call'])
        context.on_unload.assert_called_once()
        self.manager._hooks['post_tool_call'] = [hooks['post_tool_call']]

        def callback(**kwargs):
            self.events.append('callback_enter')
            self.phase = 'callback'
            # register() binds the in-memory port; fake_guard opens no socket.
            result = router(**kwargs)
            self.assertEqual([], self.handler_calls)
            self.callback_result = result
            self.events.append('callback_exit')
            self.phase = 'after_callback'
            return result

        self.manager._hooks['pre_tool_call'] = [callback]
        self.dispatch = self.enterContext(patch.object(self.registry, 'dispatch', side_effect=traced_dispatch))
        self.sender = self.enterContext(patch.object(self.allow, 'send_policy_request', side_effect=fake_guard))
        self.identity_lookup = self.enterContext(patch.object(
            self.allow, 'observe_loaded_terminal_identity', return_value=
            self.identity.TerminalIdentityObservation(True, 'synthetic_lookup_match')))

    def tearDown(self):
        # Broad production catches must not turn an attempted forbidden action
        # into a passing DENY test. All violations remain fatal to this test.
        self.assertEqual([], VIOLATIONS)

    def drain_observations(self):
        while self.adapter.take_post_tool_observation() is not None:
            pass

    def invoke_dispatch(self, tool_name='terminal', args=None):
        args = {'command': 'pwd'} if args is None else args
        original_args = deepcopy(args)
        result = self.model_tools.handle_function_call(
            tool_name, args, task_id='synthetic_task', session_id='synthetic_session',
            tool_call_id='synthetic_call', turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=False,
            skip_tool_request_middleware=True, skip_tool_execution_middleware=True,
        )
        self.assertEqual(original_args, args)
        if tool_name == 'terminal':
            self.identity_lookup.assert_called_once_with()
        else:
            self.identity_lookup.assert_not_called()
        self.sender.assert_called_once()
        request = self.sender.call_args.args[0]
        self.sender.assert_called_once_with(request, host='127.0.0.1', port=self.guard_port)
        self.assertEqual(original_args, request['arguments'])
        self.assertEqual('synthetic_session', request['session_id'])
        self.assertEqual('synthetic_call', request['call_id'])
        self.assertTrue(request['request_id'].strip())
        self.assertNotEqual('synthetic_api', request['request_id'])
        return json.loads(result)

    def invoke(self, tool_name='terminal', args=None):
        result = self.invoke_dispatch(tool_name, args)
        request = self.sender.call_args.args[0]
        self.assertEqual([{
            'tool_call': {key: request[key] for key in ('request_id', 'session_id', 'call_id')},
            'decision_id': SYNTHETIC_DECISION_ID,
            'evaluation_id': SYNTHETIC_EVALUATION_ID,
            'decision': self.decision,
            'directive': 'CONTINUE' if self.decision == 'ALLOW' else 'BLOCK',
        }], self.policy_results)
        return result

    def use_failure_sender(self, operation):
        """Record the real transport/parser outcome before the Adapter catches it."""
        transport = importlib.import_module('ctrlai_adapter.policy_transport')

        def traced_sender(request, **kwargs):
            try:
                result = operation(request, **kwargs)
            except transport.PolicyResponseError as error:
                self.policy_errors.append(error)
                self.events.append('guard_failure')
                raise
            # Unexpected normal results must remain visible to failure assertions.
            self.policy_results.append(deepcopy(result))
            self.events.append('guard_reply')
            return result

        self.sender.side_effect = traced_sender

    def assert_failure_not_executed(self, stage, *, tool_name='terminal', args=None,
                                   processing_unknown=True):
        # Keep real POST capture under the spy for failures as well as DENY.
        self.post_hook = Mock(side_effect=self.adapter._on_post_tool_call)
        self.manager._hooks['post_tool_call'] = [self.post_hook]
        with patch.object(self.model_tools, '_execute_tool',
                          side_effect=lambda *a, **k: forbidden('Failure entered Tool execution')) as execution:
            result = self.invoke_dispatch(tool_name, args)
        execution.assert_not_called()
        self.assert_blocked_not_executed(
            result, tool_name=tool_name,
            events=['callback_enter', 'guard_failure', 'callback_exit'])
        # BLOCK is an execution veto. Neither the Hook nor Hermes invents a
        # normal ALLOW/DENY result when no validated policy result was received.
        self.assertEqual([], self.policy_results)
        self.assertNotIn('decision', self.callback_result)
        self.assertNotIn('directive', self.callback_result)
        self.assertEqual({'error'}, set(result))
        self.assertEqual(1, len(self.policy_errors))
        transport = importlib.import_module('ctrlai_adapter.policy_transport')
        self.assertIsInstance(self.policy_errors[0], transport.PolicyResponseError)
        self.assertEqual(stage, self.policy_errors[0].stage)
        self.assertIs(processing_unknown, self.policy_errors[0].processing_unknown)
        return self.sender.call_args.args[0]

    def test_connection_refusal_blocks_before_handler_without_policy_decision(self):
        transport = importlib.import_module('ctrlai_adapter.policy_transport')
        self.use_failure_sender(transport.send_policy_request)
        # Exercise the real transport's mapping without opening any socket.
        with patch.object(transport.HTTPConnection, 'connect',
                          side_effect=ConnectionRefusedError('synthetic refusal')) as connect:
            request = self.assert_failure_not_executed('connect_failed', processing_unknown=False)
        connect.assert_called_once_with()
        self.assertEqual({'origin': 'built_in', 'tool_name': 'terminal'}, request['tool'])

    def test_response_timeout_blocks_before_handler_without_policy_decision(self):
        transport = importlib.import_module('ctrlai_adapter.policy_transport')
        self.use_failure_sender(transport.send_policy_request)
        with patch.object(transport.HTTPConnection, 'connect', return_value=None) as connect, \
                patch.object(transport.HTTPConnection, 'request', return_value=None) as send, \
                patch.object(transport.HTTPConnection, 'getresponse',
                             side_effect=TimeoutError('synthetic timeout')) as receive:
            self.assert_failure_not_executed('response_timeout')
        connect.assert_called_once_with()
        send.assert_called_once()
        receive.assert_called_once_with()

    def test_mcp_invalid_json_blocks_before_handler_without_policy_decision(self):
        lookup, handler_calls = self.prepare_mcp()
        transport = importlib.import_module('ctrlai_adapter.policy_transport')

        def malformed_response(request, **kwargs):
            return transport._parse_policy_response(
                b'{', expected_ids=tuple(request[key] for key in ('request_id', 'session_id', 'call_id')))

        self.use_failure_sender(malformed_response)
        with patch.object(transport, '_parse_policy_response',
                          wraps=transport._parse_policy_response) as parser:
            request = self.assert_failure_not_executed('response_structure', tool_name=GMAIL_TOOL, args={})
        parser.assert_called_once_with(
            b'{', expected_ids=tuple(request[key] for key in ('request_id', 'session_id', 'call_id')))
        lookup.assert_called_once_with(GMAIL_TOOL)
        self.assertEqual({'origin': 'mcp', 'tool_name': 'list_gmail_labels',
                          'mcp_server_id': 'ctrlai-gmail'}, request['tool'])
        self.assertEqual([], handler_calls)

    def test_allow_runs_fake_handler_once_through_real_registry(self):
        self.assertEqual({'synthetic_handler': True}, self.invoke())
        self.assertIsNone(self.callback_result)
        self.assertEqual(['callback_enter', 'guard_reply', 'callback_exit', 'dispatch', 'handler'], self.events)
        self.dispatch.assert_called_once()
        self.assertEqual(1, len(self.handler_calls))
        args, kwargs = self.handler_calls[0]
        self.assertEqual({'command': 'pwd'}, args)
        self.assertEqual('synthetic_task', kwargs['task_id'])
        self.assertEqual('synthetic_session', kwargs['session_id'])
        observation = self.adapter.take_post_tool_observation()
        self.assertEqual({'synthetic_handler': True}, json.loads(observation.fields['result']))
        self.assertEqual('ok', observation.fields['status'])
        self.assertEqual('synthetic_call', observation.fields['tool_call_id'])
        self.assertEqual('synthetic_session', observation.fields['session_id'])
        self.assertEqual('hermes.observer.v1', observation.fields['telemetry_schema_version'])
        # The spy proves Handler entry here; a generic POST record alone cannot.
        assessment = self.adapter.assess_post_tool_execution(observation)
        self.assertEqual('EXECUTION_UNKNOWN', assessment.execution_states['handler_entry'])
        self.assertEqual('EXECUTION_UNKNOWN', assessment.execution_states['external_effect'])
        self.assertIsNone(self.adapter.take_post_tool_observation())

    def prepare_deny(self):
        self.decision = 'DENY'
        self.post_hook = Mock(side_effect=self.adapter._on_post_tool_call)
        self.manager._hooks['post_tool_call'] = [self.post_hook]

    def assert_deny_not_executed(self, result, *, tool_name='terminal'):
        self.assert_blocked_not_executed(
            result, tool_name=tool_name,
            events=['callback_enter', 'guard_reply', 'callback_exit'])

    def assert_blocked_not_executed(self, result, *, tool_name, events):
        self.assertEqual('block', self.callback_result['action'])
        self.assertTrue(self.callback_result['message'].strip())
        self.assertEqual({'error': self.callback_result['message']}, result)
        self.assertEqual(events, self.events)
        self.dispatch.assert_not_called()
        self.assertEqual([], self.handler_calls)
        self.post_hook.assert_called_once()
        post = self.post_hook.call_args.kwargs
        self.assertEqual(tool_name, post['tool_name'])
        self.assertEqual(self.sender.call_args.args[0]['arguments'], post['args'])
        self.assertEqual('synthetic_session', post['session_id'])
        self.assertEqual('synthetic_call', post['tool_call_id'])
        self.assertEqual(result, json.loads(post['result']))
        self.assertEqual('blocked', post['status'])
        self.assertEqual('plugin_block', post['error_type'])
        self.assertEqual(self.callback_result['message'], post['error_message'])
        observation = self.adapter.take_post_tool_observation()
        self.assertEqual(post, dict(observation.fields))
        self.assertEqual('PRESENT', observation.field_states['status'])
        self.assertNotIn('execution', observation.fields)
        # assert_not_called above verifies this branch's non-entry. Those spies
        # are not part of the product record: preserve a reported block without
        # claiming independent branch verification or a policy DENY cause.
        assessment = self.adapter.assess_post_tool_execution(observation)
        self.assertIn('PRE_DISPATCH_BLOCK_REPORTED', assessment.evidence)
        self.assertIn('PRE_BLOCK_BRANCH_UNVERIFIED', assessment.unknown_reasons)
        self.assertIn('BLOCK_CAUSE_UNCONFIRMED', assessment.unknown_reasons)
        self.assertEqual('EXECUTION_UNKNOWN', assessment.execution_states['handler_entry'])
        self.assertEqual('EXECUTION_UNKNOWN', assessment.execution_states['external_request'])
        self.assertEqual('EXECUTION_UNKNOWN', assessment.execution_states['external_effect'])
        self.assertIsNone(self.adapter.take_post_tool_observation())

    def test_deny_blocks_before_real_registry_dispatch(self):
        self.prepare_deny()
        self.assert_deny_not_executed(self.invoke())
        self.assertEqual({'origin': 'built_in', 'tool_name': 'terminal'},
                         self.sender.call_args.args[0]['tool'])

    def test_escalate_blocks_without_live_cli_activation(self):
        self.prepare_deny()
        self.decision = 'ESCALATE'
        with patch.object(self.model_tools, '_execute_tool',
                          side_effect=lambda *a, **k: forbidden('ESCALATE entered execution')) as execution:
            result = self.invoke_dispatch()
        execution.assert_not_called()
        self.assert_blocked_not_executed(
            result, tool_name='terminal',
            events=['callback_enter', 'guard_reply', 'callback_exit'])
        self.assertEqual(self.allow._BLOCK_MESSAGE, self.callback_result['message'])
        self.assertEqual(1, len(self.policy_results))
        self.assertEqual('ESCALATE', self.policy_results[0]['decision'])
        self.assertEqual('REQUEST_USER_DECISION', self.policy_results[0]['directive'])
        self.assertEqual({'request_id': self.sender.call_args.args[0]['request_id'],
                          'session_id': 'synthetic_session', 'call_id': 'synthetic_call'},
                         self.policy_results[0]['tool_call'])

    def test_escalate_synthetic_once_blocks_before_tool_execution(self):
        self.prepare_deny()
        self.decision = 'ESCALATE'
        original_poc = self.allow._terminal_escalate_poc
        input_calls = []

        def input_callback(command, description, *, allow_session, allow_permanent, require_complete_display,
                           approval_title):
            input_calls.append({
                'command': command, 'description': description,
                'allow_session': allow_session, 'allow_permanent': allow_permanent,
                'require_complete_display': require_complete_display, 'approval_title': approval_title,
                'phase': self.phase, 'handler_calls': list(self.handler_calls),
                'dispatch_count': self.dispatch.call_count,
            })
            self.events.append('synthetic_input')
            return 'once'

        # Test-only injection: the real router never supplies input_callback.
        # CTRLAI-48 passes tool_name/arguments (and resume ids) as keywords;
        # the seam must forward them or the product fails closed on TypeError.
        with patch.object(self.allow, '_terminal_escalate_poc',
                          side_effect=lambda result, ids, **kw: original_poc(
                              result, ids, input_callback=input_callback, **kw)), \
                patch.object(self.model_tools, '_execute_tool',
                             side_effect=lambda *a, **k: forbidden('once entered execution')) as execution:
            result = self.invoke_dispatch()
        # Validate outside the product's callback exception handler, so an
        # assertion failure cannot be swallowed as a blocked input error.
        self.assertEqual(1, len(input_calls))
        received = input_calls[0]
        self.assertEqual('callback', received['phase'])
        self.assertEqual([], received['handler_calls'])
        self.assertEqual(0, received['dispatch_count'])
        self.assertIs(False, received['allow_session'])
        self.assertIs(False, received['allow_permanent'])
        self.assertIs(True, received['require_complete_display'])
        self.assertEqual('CONTRULER 실행 승인 요청', received['approval_title'])
        # Static notice (README): once may run only through the resume wrapper;
        # without a wrapper (this harness) every outcome still blocks.
        self.assertEqual('Allow once: 검증 통과 시 1회 실행 허용. Deny: 실행 거부.',
                         received['command'])
        self.assertEqual(self.allow._INPUT_POC_NOTICE, received['command'])
        self.assertEqual(self.policy_results[0]['message'],
                         displayed_approval(received['description'])[0])
        execution.assert_not_called()
        self.assert_blocked_not_executed(
            result, tool_name='terminal',
            events=['callback_enter', 'guard_reply', 'synthetic_input', 'callback_exit'])
        self.assertEqual(self.allow._BLOCK_MESSAGE, self.callback_result['message'])
        self.assertEqual('synthetic_decision', self.policy_results[0]['decision_id'])
        self.assertEqual('synthetic_evaluation', self.policy_results[0]['evaluation_id'])

    def test_mcp_escalate_does_not_enter_terminal_input_bridge(self):
        self.prepare_deny()
        self.decision = 'ESCALATE'
        lookup, handler_calls = self.prepare_mcp()
        with patch.object(self.allow, '_terminal_escalate_poc') as poc:
            result = self.invoke_dispatch(GMAIL_TOOL, {})
        poc.assert_not_called()
        lookup.assert_called_once_with(GMAIL_TOOL)
        self.assert_blocked_not_executed(
            result, tool_name=GMAIL_TOOL,
            events=['callback_enter', 'guard_reply', 'callback_exit'])
        self.assertEqual(self.allow._BLOCK_MESSAGE, self.callback_result['message'])
        self.assertEqual([], handler_calls)

    def test_escalate_acquires_current_thread_classic_callback_and_still_blocks(self):
        self.prepare_deny()
        self.decision = 'ESCALATE'
        input_calls = []

        class CLIModalMixin:
            def _approval_callback(owner, command, description, *, allow_session=True,
                                   allow_permanent=True, smart_denied=False, require_complete_display=False,
                                   approval_title=None):
                self.assertEqual("CONTRULER 실행 승인 요청", approval_title)
                input_calls.append((command, description, allow_session, allow_permanent,
                                    self.phase, list(self.handler_calls), self.dispatch.call_count))
                self.events.append('cli_input')
                return 'once'

        class HermesCLI(CLIModalMixin):
            pass

        class Application:
            pass

        # The real PRE dispatcher/resolver run with memory config timeout=0.
        # CLI/UI shapes and thread-local getter are synthetic; no CLI imports.
        app = Application()
        app.is_running = True
        app.loop = SimpleNamespace(is_running=lambda: True)
        owner = HermesCLI()
        owner._app = app
        callback_tls = threading.local()
        callback_tls.approval = owner._approval_callback
        getter = Mock(side_effect=lambda: getattr(callback_tls, 'approval', None))
        gate = Mock(side_effect=lambda *a, **k: forbidden('default approval gate'))
        cache = Mock(side_effect=lambda *a, **k: forbidden('approval cache'))
        context = sys.modules['tools.approval_context']
        with patch.dict(sys.modules, {
            'cli': stub('cli', HermesCLI=HermesCLI),
            'hermes_cli.cli_modal_mixin': stub('hermes_cli.cli_modal_mixin', CLIModalMixin=CLIModalMixin),
            'prompt_toolkit.application.application': stub(
                'prompt_toolkit.application.application', Application=Application),
            'tools.terminal_tool': stub('tools.terminal_tool', _get_approval_callback=getter),
            'tools.approval': stub('tools.approval', request_tool_approval=gate, is_approved=cache),
        }), patch.object(context, '_is_interactive_cli', return_value=True, create=True), \
                patch.object(context, '_no_user_can_answer', return_value=False, create=True), \
                patch.object(self.model_tools, '_execute_tool',
                             side_effect=lambda *a, **k: forbidden('CLI input entered execution')) as execution:
            result = self.invoke_dispatch()
        getter.assert_called_once_with()
        self.assertEqual(1, len(input_calls))
        command, description, session, permanent, phase, handlers, dispatch_count = input_calls[0]
        self.assertEqual(self.allow._INPUT_POC_NOTICE, command)
        self.assertEqual('Allow once: 검증 통과 시 1회 실행 허용. Deny: 실행 거부.', command)
        self.assertLessEqual(len(command), 70)
        self.assertIs(session, False)
        self.assertIs(permanent, False)
        self.assertEqual(self.policy_results[0]['message'],
                         displayed_approval(description)[0])
        self.assertEqual('callback', phase)
        self.assertEqual([], handlers)
        self.assertEqual(0, dispatch_count)
        execution.assert_not_called()
        gate.assert_not_called()
        cache.assert_not_called()
        self.assert_blocked_not_executed(
            result, tool_name='terminal',
            events=['callback_enter', 'guard_reply', 'cli_input', 'callback_exit'])
        self.assertEqual(self.allow._BLOCK_MESSAGE, self.callback_result['message'])

    def test_escalate_real_host_wait_uses_approval_key_and_closes_after_once(self):
        self.prepare_deny()
        self.decision = 'ESCALATE'
        clock = SimpleNamespace(now=100.0)
        recorded = []
        original_poc = self.allow._terminal_escalate_poc
        host_key = self.approval_context.get_current_session_key()

        def callback(*args, **kwargs):
            clock.now += 5
            recorded.append((self.human_wait.human_wait_seconds(),
                             self.human_wait.human_wait_seconds('synthetic_session'),
                             list(self.handler_calls), self.dispatch.call_count))
            return 'once'

        with patch.object(self.human_wait, 'time', SimpleNamespace(monotonic=lambda: clock.now)), \
                patch.object(self.allow, '_terminal_escalate_poc', side_effect=lambda result, ids, **kw:
                             original_poc(result, ids, input_callback=callback, **kw)):
            result = self.invoke_dispatch()
            completed = self.human_wait.human_wait_seconds()
        self.assertEqual('host_approval_session', host_key)
        self.assertEqual([(5.0, 0.0, [], 0)], recorded)
        self.assertEqual(5.0, completed)
        self.assertEqual(0, self.human_wait._human_wait_states[host_key].pending)
        self.assertIsNone(self.human_wait._human_wait_states[host_key].window_started)
        self.assert_blocked_not_executed(
            result, tool_name='terminal', events=['callback_enter', 'guard_reply', 'callback_exit'])

    def test_real_host_wait_isolates_sessions_and_coalesces_overlapping_contexts(self):
        clock = SimpleNamespace(now=0.0)
        contexts = [contextvars.copy_context() for _ in range(3)]
        for context, key in zip(contexts, ('approval_A', 'approval_A', 'approval_B')):
            context.run(self.approval_context.set_current_session_key, key)
        with patch.object(self.human_wait, 'time', SimpleNamespace(monotonic=lambda: clock.now)):
            first, second, other = [self.human_wait.human_wait_window() for _ in range(3)]
            with ExitStack() as windows:
                contexts[0].run(first.__enter__)
                windows.callback(contexts[0].run, first.__exit__, None, None, None)
                clock.now = 2
                contexts[1].run(second.__enter__)
                windows.callback(contexts[1].run, second.__exit__, None, None, None)
                clock.now = 3
                contexts[2].run(other.__enter__)
                windows.callback(contexts[2].run, other.__exit__, None, None, None)
                clock.now = 7
                active_a = self.human_wait.human_wait_seconds('approval_A')
                active_b = self.human_wait.human_wait_seconds('approval_B')
            closed_a = self.human_wait.human_wait_seconds('approval_A')
            closed_b = self.human_wait.human_wait_seconds('approval_B')
        self.assertEqual((7.0, 4.0), (active_a, active_b))
        self.assertEqual((7.0, 4.0), (closed_a, closed_b))
        self.assertEqual(0.0, self.human_wait.human_wait_seconds())
        self.assertEqual([0, 0], [self.human_wait._human_wait_states[k].pending
                                  for k in ('approval_A', 'approval_B')])

    def test_real_host_wait_ceiling_and_callback_exception_cleanup(self):
        clock = SimpleNamespace(now=0.0)
        request = {'request_id': 'request_wait', 'session_id': 'ctrlai_session', 'call_id': 'call_wait'}
        response = {'tool_call': dict(request), 'decision_id': 'decision_wait',
                    'evaluation_id': 'evaluation_wait', 'decision': 'ESCALATE',
                    'directive': 'REQUEST_USER_DECISION',
                    'message': {'title': 'wait', 'risks': ['risk'], 'unchecked': []}}
        recorded = []

        def callback(*args, **kwargs):
            clock.now = 1000
            recorded.append(self.human_wait.human_wait_seconds())
            raise RuntimeError('SYNTHETIC_PRIVATE_PD_TEXT')

        with patch.object(self.approval_context, '_get_approval_timeout', return_value=10), \
                patch.object(self.human_wait, 'time', SimpleNamespace(monotonic=lambda: clock.now)):
            ceiling = self.human_wait.human_wait_ceiling()
            result = self.allow._terminal_escalate_poc(
                response, tuple(request[k] for k in ('request_id', 'session_id', 'call_id')),
                input_callback=callback)
            closed = self.human_wait.human_wait_seconds()
        self.assertEqual(70.0, ceiling)  # Host timeout + Host margin, no Adapter limit
        self.assertEqual([ceiling], recorded)
        self.assertEqual(ceiling, closed)
        self.assertEqual(0, self.human_wait._human_wait_states['host_approval_session'].pending)
        self.assertEqual({'action': 'block', 'message': self.allow._BLOCK_MESSAGE}, result)
        self.dispatch.assert_not_called()
        self.assertEqual([], self.handler_calls)

    def test_real_host_wait_cleanup_failure_blocks_without_claiming_ledger_repair(self):
        request = {'request_id': 'request_wait', 'session_id': 'ctrlai_session', 'call_id': 'call_wait'}
        response = {'tool_call': dict(request), 'decision_id': 'decision_wait',
                    'evaluation_id': 'evaluation_wait', 'decision': 'ESCALATE',
                    'directive': 'REQUEST_USER_DECISION',
                    'message': {'title': 'wait', 'risks': ['risk'], 'unchecked': []}}
        callback = Mock(return_value='once')
        with patch.object(self.human_wait, 'human_wait_ceiling',
                          side_effect=RuntimeError('SYNTHETIC_PRIVATE_PD_TEXT')):
            result = self.allow._terminal_escalate_poc(
                response, tuple(request[k] for k in ('request_id', 'session_id', 'call_id')),
                input_callback=callback)
        callback.assert_called_once()
        self.assertEqual({'action': 'block', 'message': self.allow._BLOCK_MESSAGE}, result)
        # Host computes its ceiling before decrementing pending. A broken
        # cleanup API can leave a ledger entry; Adapter must not repair Host
        # internals or claim success. setUp's memory-only ledger patch isolates it.
        self.assertEqual(1, self.human_wait._human_wait_states['host_approval_session'].pending)
        self.dispatch.assert_not_called()
        self.assertEqual([], self.handler_calls)

    def test_gmail_deny_blocks_before_real_registry_dispatch(self):
        self.prepare_deny()
        lookup, mcp_handler_calls = self.prepare_mcp()
        self.assert_deny_not_executed(self.invoke(GMAIL_TOOL, {}), tool_name=GMAIL_TOOL)
        lookup.assert_called_once_with(GMAIL_TOOL)
        self.assertEqual({'origin': 'mcp', 'tool_name': 'list_gmail_labels',
                          'mcp_server_id': 'ctrlai-gmail'}, self.sender.call_args.args[0]['tool'])
        self.assertEqual([], mcp_handler_calls)
        # Production boundary: registry.dispatch -> _make_tool_handler._handler
        # -> _call_tool_racing_stdio_death -> session.call_tool. Zero dispatches
        # means this call cannot enter the MCP RPC path; no SDK/server is loaded.

    def prepare_mcp(self):
        """Register the same memory-only MCP handler for DENY and failure cases."""
        mcp_handler_calls = []
        handlers = stub('tools.mcp_tool_handlers', handler_calls=mcp_handler_calls,
                        record_handler=self.fake_handler)
        factory = FunctionType(synthetic_mcp_factory.__code__, vars(handlers), '_make_tool_handler')
        factory.__kwdefaults__ = {'native_images': False}
        handlers._make_tool_handler = factory
        self.enterContext(patch.dict(sys.modules, {
            'tools.mcp_tool': stub('tools.mcp_tool', _lock=threading.RLock(),
                                   _mcp_tool_server_names={GMAIL_TOOL: 'ctrlai-gmail'}),
            'tools.mcp_tool_handlers': handlers,
            'tools.mcp_tool_registration': stub('tools.mcp_tool_registration', _handlers=handlers),
        }))
        self.registry.register(
            name=GMAIL_TOOL, toolset='mcp-ctrlai-gmail',
            schema={'name': GMAIL_TOOL, 'parameters': {'type': 'object', 'properties': {}}},
            handler=factory('ctrlai-gmail', 'list_gmail_labels', 2, native_images=True),
        )
        self.addCleanup(self.registry.deregister, GMAIL_TOOL)
        lookup = self.enterContext(patch.object(
            self.allow, 'observe_registered_mcp_identity',
            wraps=self.allow.observe_registered_mcp_identity))

        return lookup, mcp_handler_calls


@unittest.skipUnless(
    STANDALONE and any(arg.startswith('HttpDenyHermesDispatchTests') for arg in sys.argv[1:]),
    'Select the HTTP class explicitly in a fresh python3 -I -S -B process')
class HttpDenyHermesDispatchTests(AllowHermesDispatchTests):
    # This class answers every Receiver request with DENY and forbids entering Tool execution
    # (setUp patches _execute_tool), so the inherited ALLOW case cannot apply here: running the
    # whole class used to fail on it. ALLOW over real loopback HTTP is covered by
    # test_hermes_source_mcp_identity.py (MCP) and AllowHermesDispatchTests (in-memory sender).
    test_allow_runs_fake_handler_once_through_real_registry = None

    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        # Reuse the source-only loader and Receiver lifecycle, before the
        # existing guards forbid new binds/threads. No Hermes is imported yet.
        for attr, path in (
            ('receiver', ROOT / 'guard_api/receiver.py'),
            ('enforcement', ROOT / 'enforcement/ctrlai_enforcement.py'),
        ):
            spec = importlib.util.spec_from_file_location(
                'http_deny_' + attr, path, loader=SourceOnlyLoader(path))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            setattr(cls, attr, module)
        cls.processor = lambda request: forbidden('unexpected Receiver request')
        cls.server = cls.stack.enter_context(cls.receiver.running_receiver(
            processor=lambda request: cls.processor(request)))
        cls.guard_port = cls.server.server_port
        (cls.model_tools, cls.registry_module, cls.registry, cls.coercion, cls.plugins,
         cls.manager, cls.adapter, cls.allow, cls.identity,
         cls.builtin_discovery, cls.plugin_discovery) = prepare_sources(
            cls.stack, receiver_port=cls.guard_port)
        # Registered before prepare_sources: checked after its patches and the
        # Receiver context have both unwound, even when a test fails.
        # addClassCleanup is LIFO, so perform the close and checks together.

    @classmethod
    def tearDownClass(cls):
        cls.stack.close()
        if hasattr(cls, 'server'):
            if cls.server.serving_thread.is_alive() or cls.server.fileno() != -1:
                raise AssertionError('Receiver socket/thread was not closed')
            if cls.server.error_count:
                raise AssertionError('Receiver reported an error')

    def setUp(self):
        # Base cases run once in the no-network class. Inheriting its ALLOW
        # case here would conflict with this class's execution-forbidden Spy.
        if self._testMethodName in AllowHermesDispatchTests.__dict__:
            self.skipTest('Non-HTTP cases run in AllowHermesDispatchTests')
        super().setUp()
        self.receipt_before = self.server.receipt_snapshot()[0]
        self.en_results = []
        self.transport_errors = []
        self.en = Mock(wraps=self.enforcement.build_adapter_result)

        def process_request(request):
            result = self.en(
                original_call=request,
                pd_response={**{key: request[key] for key in ('request_id', 'session_id', 'call_id')},
                             'decision_id': SYNTHETIC_DECISION_ID,
                             'evaluation_id': SYNTHETIC_EVALUATION_ID, 'decision': 'DENY'})
            self.en_results.append(deepcopy(result))
            return result

        self.processor = Mock(side_effect=process_request)
        type(self).processor = self.processor
        transport = importlib.import_module('ctrlai_adapter.policy_transport')
        self.parser = self.enterContext(patch.object(
            transport, '_parse_policy_response', wraps=transport._parse_policy_response))

        def traced_transport(request, **kwargs):
            try:
                result = transport.send_policy_request(request, **kwargs)
            except Exception as error:
                self.transport_errors.append(type(error).__name__)
                self.policy_errors.append(error)
                self.events.append('guard_failure')
                raise
            self.policy_results.append(deepcopy(result))
            self.events.append('guard_reply')
            return result

        # The sender Spy delegates to real HTTP; fake_guard is never used here.
        self.sender.side_effect = traced_transport
        self.execution = self.enterContext(patch.object(
            self.model_tools, '_execute_tool',
            side_effect=lambda *a, **k: forbidden('Tool execution boundary entered')))

    def tearDown(self):
        try:
            self.execution.assert_not_called()
        finally:
            super().tearDown()

    def assert_http_deny(self, tool, arguments):
        request = self.sender.call_args.args[0]
        ids = ('request_id', 'session_id', 'call_id')
        self.assertEqual(tool, request['tool'])
        self.assertEqual(arguments, request['arguments'])
        self.processor.assert_called_once_with(request)
        self.en.assert_called_once_with(
            original_call=request,
            pd_response={**{key: request[key] for key in ids},
                         'decision_id': SYNTHETIC_DECISION_ID,
                         'evaluation_id': SYNTHETIC_EVALUATION_ID, 'decision': 'DENY'})
        expected = {'tool_call': {key: request[key] for key in ids},
                    'decision_id': SYNTHETIC_DECISION_ID,
                    'evaluation_id': SYNTHETIC_EVALUATION_ID,
                    'decision': 'DENY', 'directive': 'BLOCK'}
        self.assertEqual([expected], self.en_results)
        self.assertEqual(self.en_results, self.policy_results)
        self.assertEqual([], self.transport_errors)
        self.assertEqual((self.receipt_before + 1, tuple(request[key] for key in ids)),
                         self.server.receipt_snapshot())
        self.parser.assert_called_once()
        self.assertEqual(expected, json.loads(self.parser.call_args.args[0]))
        self.assertEqual(tuple(request[key] for key in ids),
                         self.parser.call_args.kwargs['expected_ids'])

    def test_terminal_deny_over_http(self):
        super().test_deny_blocks_before_real_registry_dispatch()
        self.assert_http_deny({'origin': 'built_in', 'tool_name': 'terminal'}, {'command': 'pwd'})

    def test_gmail_deny_over_http(self):
        super().test_gmail_deny_blocks_before_real_registry_dispatch()
        self.assert_http_deny({'origin': 'mcp', 'tool_name': 'list_gmail_labels',
                               'mcp_server_id': 'ctrlai-gmail'}, {})

    def test_202_ack_over_http_blocks_before_handler_without_policy_decision(self):
        reply = self.receiver._Handler._reply

        def accepted_ack(handler, status, body):
            reply(handler, 202, body)

        # The existing Receiver emits its receipt-only ACK without calling EN.
        with patch.object(self.server, 'processor', None), \
                patch.object(self.receiver._Handler, '_reply', accepted_ack):
            request = self.assert_failure_not_executed('http_rejected')
        self.assertEqual(202, self.policy_errors[0].http_status)
        self.assertEqual(['PolicyResponseError'], self.transport_errors)
        self.assertEqual([], self.en_results)
        self.processor.assert_not_called()
        self.en.assert_not_called()
        self.parser.assert_not_called()
        self.assertEqual((self.receipt_before + 1,
                          tuple(request[key] for key in ('request_id', 'session_id', 'call_id'))),
                         self.server.receipt_snapshot())

    def test_pd_decision_not_created_over_http_blocks_without_policy_decision(self):
        pd_responses, pd_errors = [], []

        def decision_not_created(request):
            response = {'request_id': request['request_id'], 'decision': None,
                        'error': {'code': 'SYNTHETIC_PD_FAILURE'}}
            pd_responses.append(deepcopy(response))
            try:
                return self.en(original_call=request, pd_response=response)
            except self.enforcement.PDDecisionError as error:
                pd_errors.append(error)
                raise

        # PD is a failure fixture; real EN raises, and the real Receiver closes
        # without a normal response. The actual HTTP sender must observe loss.
        self.processor.side_effect = decision_not_created
        request = self.assert_failure_not_executed('response_lost')
        self.processor.assert_called_once_with(request)
        self.assertEqual([{'request_id': request['request_id'], 'decision': None,
                           'error': {'code': 'SYNTHETIC_PD_FAILURE'}}], pd_responses)
        self.assertEqual(1, len(pd_errors))
        self.assertIsInstance(pd_errors[0], self.enforcement.PDDecisionError)
        self.en.assert_called_once_with(original_call=request, pd_response=pd_responses[0])
        self.assertEqual([], self.en_results)
        self.assertEqual(['PolicyResponseError'], self.transport_errors)
        self.assertIsNone(self.policy_errors[0].http_status)
        self.parser.assert_not_called()
        self.assertEqual((self.receipt_before + 1,
                          tuple(request[key] for key in ('request_id', 'session_id', 'call_id'))),
                         self.server.receipt_snapshot())


class WrappedHermesDispatchTests(unittest.TestCase):
    """Pytest-run, in-memory public registrations and real Host dispatch code.

    Agent ordering is represented by an outer execution-middleware call around
    model_tools PRE/dispatch. No Agent, CLI, shell, network, process audit or
    filesystem Home is started. The builtin reference is a synthetic Handler.
    """

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        (self.model, self.registry_module, self.registry, _, self.plugins,
         self.manager, self.adapter, self.allow, _, _, _) = prepare_sources(
            self.stack, pytest_mode=True)
        self.calls, self.posts, self.requests = [], [], []
        self.choice, self.decision, self.interrupted = 'once', 'ESCALATE', False
        self.transform_instruction = ' \nReduce the target list and send again. 😀\t '
        self.response_change = lambda response: None
        self.on_callback = lambda: None
        self.reenter = False
        self.reentrant_result = None
        self.handler_error = None
        self.ids = dict(task_id='task', session_id='session', tool_call_id='call',
                        turn_id='turn', api_request_id='api')

        def original(args, **kw):
            self.calls.append((deepcopy(args), dict(kw)))
            if self.handler_error is not None:
                raise self.handler_error
            if self.reenter:
                self.reentrant_result = json.loads(self.registry.get_entry('terminal').handler(args, **kw))
            return json.dumps({'synthetic': 'pwd result'})

        self.original = original
        self.registry.register(
            name='terminal', toolset='terminal', handler=original,
            schema={'name': 'terminal', 'parameters': {'type': 'object',
                    'properties': {'command': {'type': 'string'}}}},
            max_result_size_chars=100_000)
        self.original_entry = self.registry.get_entry('terminal')
        self.read_calls = []

        def record_read(args, kw):
            self.read_calls.append((deepcopy(args), dict(kw)))
            return json.dumps({'synthetic_read_file': args})

        read_module = stub('tools.file_tools', registry=self.registry, _record_read=record_read)
        exec('def _handle_read_file(args, **kw):\n    return _record_read(args, kw)\n', vars(read_module))
        self.read_original = read_module._handle_read_file
        self.registry.register(name='read_file', toolset='file', handler=self.read_original,
            schema={'name': 'read_file', 'parameters': {'type': 'object', 'properties': {
                'path': {'type': 'string'}, 'offset': {'type': 'integer'}}}})
        self.read_entry = self.registry.get_entry('read_file')
        self.stack.enter_context(patch.dict(sys.modules, {
            'tools.terminal_tool': stub('tools.terminal_tool', _handle_terminal=original),
            'tools.file_tools': read_module,
            'tools.interrupt': stub('tools.interrupt', is_interrupted=lambda: self.interrupted),
        }))
        observation = importlib.import_module('ctrlai_adapter.terminal_identity').TerminalIdentityObservation(
            True, 'synthetic_builtin_reference')
        self.stack.enter_context(patch.object(self.allow, 'observe_loaded_terminal_identity', return_value=observation))
        registry_helper = importlib.import_module('ctrlai_adapter.hermes_registry')
        self.stack.enter_context(patch.object(registry_helper, 'observe_loaded_terminal_identity', return_value=observation))

        def sender(request, **kw):
            self.requests.append(deepcopy(request))
            response = {'tool_call': {key: request[key] for key in self.allow._IDS},
                        'decision_id': SYNTHETIC_DECISION_ID,
                        'evaluation_id': SYNTHETIC_EVALUATION_ID,
                        'decision': self.decision,
                        'directive': {'ALLOW': 'CONTINUE', 'DENY': 'BLOCK',
                                      'ESCALATE': 'REQUEST_USER_DECISION',
                                      'TRANSFORM': 'REQUEST_REVISION'}[self.decision]}
            if self.decision == 'ESCALATE':
                response.update(decision_id='decision', evaluation_id='evaluation',
                                message={'title': 'Decide', 'risks': ['risk'], 'unchecked': []})
            elif self.decision == 'TRANSFORM':
                response.update(decision_id='transform-decision', evaluation_id='transform-evaluation',
                                transform={'operation': 'TARGETS_REDUCE', 'target': None,
                                           'max': 1.0, 'current': None,
                                           'instruction': self.transform_instruction})
            self.response_change(response)
            return response

        self.stack.enter_context(patch.object(self.allow, 'send_policy_request', side_effect=sender))

        def callback(*args, **kw):
            self.on_callback()
            if isinstance(self.choice, BaseException):
                raise self.choice
            return self.choice

        self.callback = Mock(side_effect=callback)
        self.stack.enter_context(patch.object(self.allow, '_current_classic_cli_callback', return_value=self.callback))
        self.context = importlib.import_module('tools.approval_context')
        session_token = self.context.set_current_session_key('synthetic_approval_session')
        self.stack.callback(self.context.reset_current_session_key, session_token)
        self.stack.enter_context(patch.object(self.context, '_get_approval_timeout', return_value=300))
        config = {'plugins': {'hook_callback_timeout': 0, 'entries': {
            'ctrlai_adapter': {'allow_tool_override': True}}}}
        self.config = config
        config_module = sys.modules['hermes_cli.config']
        self.stack.enter_context(patch.object(config_module, 'load_config', return_value=config, create=True))
        self.stack.enter_context(patch.object(self.plugins, 'load_config_readonly', return_value=config))
        manifest = self.plugins.PluginManifest(name='ctrlai_adapter', source='user')
        self.ctx = self.plugins.PluginContext(manifest, self.manager)
        settings = {'ctrlai_execution_mode': 'policy', 'ctrlai_guard_port': 12345}
        self.stack.enter_context(patch.object(self.ctx, 'get_config', side_effect=settings.get))
        self.adapter.register(self.ctx)
        self.manager._hooks['post_tool_call'].append(lambda **kw: self.posts.append(kw))
        self.stack.enter_context(patch.object(self.model, '_tool_result_observer_fields',
            side_effect=lambda name, result: ('error', 'tool_error', 'blocked')
            if 'error' in json.loads(result) else ('ok', None, None)))

    def tearDown(self):
        self.assertEqual([], VIOLATIONS)

    def invoke(self, *, outer=True, dispatch_ids=None, frame_ids=None,
               tool_name='terminal', arguments=None):
        frame_ids = self.ids if frame_ids is None else frame_ids
        ids = frame_ids if dispatch_ids is None else dispatch_ids

        def dispatch(args):
            return self.model.handle_function_call(
                tool_name, args, **ids, skip_tool_request_middleware=True,
                skip_tool_execution_middleware=True)

        if outer:
            middleware = importlib.import_module('hermes_cli.middleware')
            result = middleware.run_tool_execution_middleware(
                tool_name, deepcopy({'command': 'pwd'} if arguments is None else arguments), dispatch, **frame_ids)
        else:
            result = dispatch(deepcopy({'command': 'pwd'} if arguments is None else arguments))
        return json.loads(result)

    def assert_restored(self):
        self.assertIs(self.original_entry, self.registry.get_entry('terminal'))
        self.assertEqual(100_000, self.registry.get_max_result_size('terminal'))

    def test_transform_blocks_builtin_handlers_and_preserves_instruction_and_arguments(self):
        self.decision = 'TRANSFORM'
        resume = importlib.import_module('ctrlai_adapter.terminal_resume').TerminalResume
        with patch.object(resume, 'prepare') as prepare, patch.object(resume, 'approve') as approve, \
             patch.object(self.allow, '_terminal_escalate_poc') as poc, \
             patch.object(self.allow, '_current_classic_cli_callback') as acquire, \
             patch.object(self.registry, 'dispatch', wraps=self.registry.dispatch) as dispatch:
            for tool_name, arguments in (
                ('terminal', {'command': 'synthetic', 'workdir': '/synthetic', 'nested': [True, 1]}),
                ('read_file', {'path': '/synthetic/file', 'offset': 2}),
            ):
                for outer in (True, False):
                    for instruction in (' \nReduce the target list and send again. 😀\t ', ' \t\n'):
                        with self.subTest(tool=tool_name, outer=outer, instruction=repr(instruction)):
                            self.transform_instruction = instruction
                            before = deepcopy(arguments)
                            result = self.invoke(tool_name=tool_name, arguments=arguments, outer=outer)
                            self.assertEqual({'error': instruction}, result)
                            self.assertEqual(before, arguments)
                            self.assertEqual(before, self.requests[-1]['arguments'])
                            self.assertEqual('blocked', self.posts[-1]['status'])
                            self.assertEqual('plugin_block', self.posts[-1]['error_type'])
                            self.assertEqual(instruction, self.posts[-1]['error_message'])
                            self.assertEqual(before, self.posts[-1]['args'])
                            self.assert_restored()
                            self.assertIs(self.read_entry, self.registry.get_entry('read_file'))
        self.assertEqual([], self.calls)
        self.assertEqual([], self.read_calls)
        self.assertEqual(8, len(self.posts))
        dispatch.assert_not_called()
        prepare.assert_not_called()
        approve.assert_not_called()
        poc.assert_not_called()
        acquire.assert_not_called()
        self.callback.assert_not_called()

    def test_invalid_transform_sender_results_never_dispatch_or_request_approval(self):
        self.decision = 'TRANSFORM'
        changes = [lambda response: response.update(directive='CONTINUE'),
                   lambda response: response.update(directive='REQUEST_USER_DECISION'),
                   lambda response: response.pop('transform'),
                   lambda response: response.pop('evaluation_id'),
                   lambda response: response.update(transform=None),
                   lambda response: response.update(message=None),
                   lambda response: response['transform'].update(operation='LIMIT_REDUCE'),
                   lambda response: response['transform'].update(max=True),
                   lambda response: response['transform'].update(instruction=''),
                   lambda response: response['transform'].update(extra=('tuple',))]
        for field in self.allow._IDS:
            changes.append(lambda response, field=field: response['tool_call'].update({field: 'other'}))
        resume = importlib.import_module('ctrlai_adapter.terminal_resume').TerminalResume
        with patch.object(resume, 'prepare') as prepare, patch.object(resume, 'approve') as approve, \
             patch.object(self.allow, '_terminal_escalate_poc') as poc:
            for tool_name in ('terminal', 'read_file'):
                for index, change in enumerate(changes):
                    self.response_change = change
                    arguments = {'command': 'pwd'} if tool_name == 'terminal' else {'path': '/synthetic'}
                    with self.subTest(tool=tool_name, case=index):
                        self.assertEqual({'error': self.allow._BLOCK_MESSAGE},
                                         self.invoke(tool_name=tool_name, arguments=arguments))
                        self.assertEqual('plugin_block', self.posts[-1]['error_type'])
        self.assertEqual([], self.calls)
        self.assertEqual([], self.read_calls)
        self.callback.assert_not_called()
        prepare.assert_not_called()
        approve.assert_not_called()
        poc.assert_not_called()
        self.assert_restored()

    def test_transform_stale_response_cannot_supply_another_calls_instruction(self):
        self.decision = 'TRANSFORM'
        responses = []
        self.response_change = lambda response: responses.append(deepcopy(response))
        self.assertEqual({'error': self.transform_instruction}, self.invoke())

        def stale(response):
            response.clear()
            response.update(deepcopy(responses[0]))

        self.response_change = stale
        ids = {**self.ids, 'tool_call_id': 'second'}
        self.assertEqual({'error': self.allow._BLOCK_MESSAGE}, self.invoke(dispatch_ids=ids, frame_ids=ids))
        self.response_change = lambda response: None
        self.transform_instruction = 'Revise second call'
        self.assertEqual({'error': self.transform_instruction}, self.invoke(dispatch_ids=ids, frame_ids=ids))
        self.assertEqual([], self.calls)
        self.assertEqual([], self.read_calls)
        self.assertEqual(['call', 'second', 'second'], [post['tool_call_id'] for post in self.posts])
        self.assertEqual(3, len({request['request_id'] for request in self.requests}))
        self.callback.assert_not_called()
        self.assert_restored()

    def test_transform_does_not_reuse_or_grant_escalate_approval(self):
        self.decision = 'ESCALATE'
        self.invoke()
        self.assertEqual(1, len(self.calls))
        self.decision = 'TRANSFORM'
        self.assertEqual({'error': self.transform_instruction}, self.invoke())
        self.assertEqual(1, len(self.calls))
        self.assertEqual(1, self.callback.call_count)
        self.decision = 'ESCALATE'
        self.choice = 'deny'
        self.assertEqual({'error': self.allow._BLOCK_MESSAGE}, self.invoke())
        self.assertEqual(1, len(self.calls))
        self.assertEqual(2, self.callback.call_count)
        self.assert_restored()

    def prepare_native_mcp(self):
        """Reuse the closure-shaped MCP double; no SDK, RPC or server is loaded."""
        handler_calls = []
        body = Mock(return_value=json.dumps({'synthetic_mcp': True}))
        handlers = stub('tools.mcp_tool_handlers', handler_calls=handler_calls, record_handler=body)
        factory = FunctionType(synthetic_mcp_factory.__code__, vars(handlers), '_make_tool_handler')
        factory.__kwdefaults__ = {'native_images': False}
        handlers._make_tool_handler = factory
        core = stub('tools.mcp_tool', _lock=threading.RLock(),
                    _mcp_tool_server_names={GMAIL_TOOL: 'ctrlai-gmail'})
        self.stack.enter_context(patch.dict(sys.modules, {
            'tools.mcp_tool': core,
            'tools.mcp_tool_handlers': handlers,
            'tools.mcp_tool_registration': stub('tools.mcp_tool_registration', _handlers=handlers),
        }))
        self.registry.register(
            name=GMAIL_TOOL, toolset='mcp-ctrlai-gmail',
            schema={'name': GMAIL_TOOL, 'parameters': {'type': 'object', 'properties': {}}},
            handler=factory('ctrlai-gmail', 'list_gmail_labels', 2, native_images=True))
        lookup = self.stack.enter_context(patch.object(
            self.allow, 'observe_registered_mcp_identity', wraps=self.allow.observe_registered_mcp_identity))
        return lookup, handler_calls, body, core

    def test_native_transform_blocks_before_registry_and_mcp_handler(self):
        self.decision = 'TRANSFORM'
        lookup, handler_calls, body, _ = self.prepare_native_mcp()
        arguments = {'message_ids': ['synthetic-a', 'synthetic-b'], 'nested': [True, 1]}
        before = deepcopy(arguments)
        responses = []
        self.response_change = lambda response: responses.append((response, deepcopy(response)))
        resume = importlib.import_module('ctrlai_adapter.terminal_resume').TerminalResume
        with patch.object(resume, 'prepare') as prepare, patch.object(resume, 'approve') as approve, \
             patch.object(self.allow, '_terminal_escalate_poc') as poc, \
             patch.object(self.allow, '_current_classic_cli_callback') as acquire, \
             patch.object(self.registry, 'dispatch', wraps=self.registry.dispatch) as dispatch:
            for outer in (True, False):
                for instruction in (' \nReduce message_ids and send again. 😀\t ', ' \t\n'):
                    self.transform_instruction = instruction
                    with self.subTest(outer=outer, instruction=repr(instruction)):
                        result = self.invoke(tool_name=GMAIL_TOOL, arguments=arguments, outer=outer)
                        self.assertEqual({'error': instruction}, result)
                        self.assertEqual(before, arguments)
                        self.assertEqual(before, self.requests[-1]['arguments'])
                        self.assertEqual({'origin': 'mcp', 'tool_name': 'list_gmail_labels',
                                          'mcp_server_id': 'ctrlai-gmail'}, self.requests[-1]['tool'])
                        self.assertEqual('blocked', self.posts[-1]['status'])
                        self.assertEqual('plugin_block', self.posts[-1]['error_type'])
                        self.assertEqual(instruction, self.posts[-1]['error_message'])
                        self.assertEqual(before, self.posts[-1]['args'])
        self.assertEqual([], handler_calls)
        body.assert_not_called()
        dispatch.assert_not_called()
        self.assertEqual(4, lookup.call_count)
        self.assertEqual(4, len(self.requests))
        self.assertEqual(4, len(self.posts))
        for response, snapshot in responses:
            self.assertEqual(snapshot, response)
        prepare.assert_not_called()
        approve.assert_not_called()
        poc.assert_not_called()
        acquire.assert_not_called()
        self.callback.assert_not_called()

    def test_native_transform_invalid_responses_never_enter_mcp_handler(self):
        self.decision = 'TRANSFORM'
        _, handler_calls, body, _ = self.prepare_native_mcp()
        changes = [lambda response: response.update(directive='CONTINUE'),
                   lambda response: response.update(directive='REQUEST_USER_DECISION'),
                   lambda response: response.pop('transform'),
                   lambda response: response.pop('decision_id'),
                   lambda response: response.update(evaluation_id=' '),
                   lambda response: response.update(transform=None),
                   lambda response: response.update(message=None),
                   lambda response: response['transform'].update(operation='LIMIT_REDUCE'),
                   lambda response: response['transform'].update(max=True),
                   lambda response: response['transform'].update(instruction=''),
                   lambda response: response['transform'].update(extra=('tuple',))]
        for field in self.allow._IDS:
            changes.append(lambda response, field=field: response['tool_call'].update({field: 'other'}))
        with patch.object(self.registry, 'dispatch', wraps=self.registry.dispatch) as dispatch, \
             patch.object(self.allow, '_terminal_escalate_poc') as poc:
            for index, change in enumerate(changes):
                self.response_change = change
                with self.subTest(case=index):
                    self.assertEqual({'error': self.allow._BLOCK_MESSAGE},
                                     self.invoke(tool_name=GMAIL_TOOL, arguments={}))
        self.assertEqual([], handler_calls)
        body.assert_not_called()
        dispatch.assert_not_called()
        poc.assert_not_called()
        self.callback.assert_not_called()

    def test_native_transform_real_identity_rejects_wrong_mapping_and_handler(self):
        self.decision = 'TRANSFORM'
        lookup, handler_calls, body, core = self.prepare_native_mcp()
        with patch.dict(core._mcp_tool_server_names, {GMAIL_TOOL: 'wrong-server'}):
            self.assertEqual({'error': self.allow._BLOCK_MESSAGE}, self.invoke(tool_name=GMAIL_TOOL, arguments={}))
        entry = self.registry.get_entry(GMAIL_TOOL)
        with patch.object(entry, 'toolset', 'mcp-wrong-server'):
            self.assertEqual({'error': self.allow._BLOCK_MESSAGE}, self.invoke(tool_name=GMAIL_TOOL, arguments={}))
        foreign = Mock(side_effect=AssertionError('foreign handler forbidden'))
        with patch.object(entry, 'handler', foreign):
            self.assertEqual({'error': self.allow._BLOCK_MESSAGE}, self.invoke(tool_name=GMAIL_TOOL, arguments={}))
        self.assertEqual(3, lookup.call_count)
        self.assertEqual([], self.requests)
        self.assertEqual([], handler_calls)
        body.assert_not_called()
        foreign.assert_not_called()
        self.callback.assert_not_called()

    def test_native_transform_stale_response_cannot_supply_another_calls_instruction(self):
        self.decision = 'TRANSFORM'
        _, handler_calls, body, _ = self.prepare_native_mcp()
        responses = []
        self.response_change = lambda response: responses.append(deepcopy(response))
        self.assertEqual({'error': self.transform_instruction}, self.invoke(tool_name=GMAIL_TOOL, arguments={}))

        def stale(response):
            response.clear()
            response.update(deepcopy(responses[0]))

        self.response_change = stale
        ids = {**self.ids, 'tool_call_id': 'second'}
        self.assertEqual({'error': self.allow._BLOCK_MESSAGE},
                         self.invoke(tool_name=GMAIL_TOOL, arguments={}, dispatch_ids=ids, frame_ids=ids))
        self.response_change = lambda response: None
        self.transform_instruction = 'Revise second MCP call'
        self.assertEqual({'error': self.transform_instruction},
                         self.invoke(tool_name=GMAIL_TOOL, arguments={}, dispatch_ids=ids, frame_ids=ids))
        self.assertEqual([], handler_calls)
        body.assert_not_called()
        self.assertEqual(['call', 'second', 'second'], [post['tool_call_id'] for post in self.posts])
        self.assertEqual(3, len({request['request_id'] for request in self.requests}))
        self.callback.assert_not_called()

    def test_native_decisions_keep_allow_deny_and_unsupported_escalate_behavior(self):
        _, handler_calls, body, _ = self.prepare_native_mcp()
        resume = importlib.import_module('ctrlai_adapter.terminal_resume').TerminalResume
        with patch.object(resume, 'prepare') as prepare, patch.object(resume, 'approve') as approve, \
             patch.object(self.allow, '_terminal_escalate_poc') as poc:
            for decision in ('ALLOW', 'TRANSFORM', 'DENY', 'ESCALATE', 'TRANSFORM'):
                self.decision = decision
                result = self.invoke(tool_name=GMAIL_TOOL, arguments={})
                if decision == 'ALLOW':
                    self.assertEqual({'synthetic_mcp': True}, result)
                else:
                    message = self.transform_instruction if decision == 'TRANSFORM' else self.allow._BLOCK_MESSAGE
                    self.assertEqual({'error': message}, result)
        self.assertEqual([('ctrlai-gmail', 'list_gmail_labels', True)], handler_calls)
        body.assert_called_once()
        prepare.assert_not_called()
        approve.assert_not_called()
        poc.assert_not_called()
        self.callback.assert_not_called()
        self.assert_restored()

    def test_once_executes_original_once_and_emits_one_post(self):
        result = self.invoke()
        self.assertEqual({'synthetic': 'pwd result'}, result)
        self.callback.assert_called_once()
        self.assertEqual(1, len(self.calls))
        self.assertEqual(self.requests[0]['arguments'], self.calls[0][0])
        self.assertEqual({'command': 'pwd'}, self.calls[0][0])
        self.assertEqual(1, len(self.posts))
        self.assertEqual('call', self.posts[0]['tool_call_id'])
        self.assert_restored()

    def test_other_choices_errors_and_missing_callback_block(self):
        for choice in ('deny', 'timeout', None, 'session', 'always', 'Once', '', True, {},
                       RuntimeError('synthetic'), SystemExit(), KeyboardInterrupt()):
            with self.subTest(choice=type(choice).__name__):
                self.choice = choice
                self.assertIn('error', self.invoke())
                self.assertEqual([], self.calls)
                self.assert_restored()
        with patch.object(self.allow, '_current_classic_cli_callback', return_value=None):
            self.assertIn('error', self.invoke())
        self.assertEqual([], self.calls)
        self.assertEqual(13, len(self.posts))

    def test_modify_after_approval_is_rejected_at_wrapper(self):
        for args in ({'command': 'different'}, {'command': 'pwd', 'extra': True}):
            with self.subTest(args=args):
                modifier = lambda **kw: {'action': 'modify', 'args': args}
                self.manager._hooks['pre_tool_call'].append(modifier)
                try:
                    self.assertIn('CONTRULER execution validation', self.invoke()['error'])
                    self.assertEqual([], self.calls)
                    self.assertEqual('error', self.posts[-1]['status'])
                    self.assert_restored()
                finally:
                    self.manager._hooks['pre_tool_call'].remove(modifier)
        self.assertEqual(2, self.callback.call_count)
        self.assertEqual(2, len(self.posts))

    def test_other_hook_block_before_or_after_contruler_stays_blocked(self):
        hooks = self.manager._hooks['pre_tool_call']
        original = list(hooks)
        blocker = lambda **kw: {'action': 'block', 'message': 'other veto'}
        for order in ([blocker] + original, original + [blocker]):
            hooks[:] = order
            self.assertIn('error', self.invoke())
            self.assertEqual([], self.calls)
            self.assert_restored()
        self.assertEqual(2, len(self.posts))

    def test_response_id_mismatch_blocks_before_approval(self):
        for key in self.allow._IDS:
            self.response_change = lambda response: response['tool_call'].update({key: 'other'})
            self.assertIn('error', self.invoke())
            self.callback.assert_not_called()
            self.assertEqual([], self.calls)
            self.assert_restored()

    def test_dispatch_call_id_mismatch_blocks_approval_link(self):
        for key in ('tool_call_id', 'session_id', 'task_id', 'turn_id', 'api_request_id'):
            with self.subTest(key=key):
                self.assertIn('error', self.invoke(dispatch_ids={**self.ids, key: 'other'}))
                self.callback.assert_not_called()
                self.assertEqual([], self.calls)
                self.assert_restored()

    def test_changed_execution_context_ids_block_at_wrapper(self):
        @contextmanager
        def changed_context(ids):
            tokens = self.context.set_current_observability_context(
                session_id='session', tool_call_id='different_call', turn_id='turn')
            try:
                yield
            finally:
                self.context.reset_current_observability_context(tokens)

        with patch.object(self.model, '_approval_observability', changed_context):
            self.assertIn('CONTRULER execution validation', self.invoke()['error'])
        self.callback.assert_called_once()
        self.assertEqual([], self.calls)
        self.assertEqual(1, len(self.posts))
        self.assert_restored()

    def test_original_handler_reference_change_blocks_at_wrapper(self):
        def change_reference():
            sys.modules['tools.terminal_tool']._handle_terminal = lambda *a, **k: None

        self.on_callback = change_reference
        self.assertIn('CONTRULER execution validation', self.invoke()['error'])
        self.callback.assert_called_once()
        self.assertEqual([], self.calls)
        self.assert_restored()

    def test_direct_dispatch_has_no_approval_frame(self):
        self.assertIn('error', self.invoke(outer=False))
        self.callback.assert_not_called()
        self.assertEqual([], self.calls)
        self.assert_restored()

    def test_override_permission_missing_blocks_without_replacing_handler(self):
        self.config['plugins']['entries']['ctrlai_adapter']['allow_tool_override'] = False
        self.assertIn('error', self.invoke())
        self.callback.assert_not_called()
        self.assertEqual([], self.calls)
        self.assert_restored()

    def test_approval_consumed_once_and_next_call_cannot_reuse(self):
        self.reenter = True
        self.invoke()
        self.assertIn('error', self.reentrant_result)
        self.assertEqual(1, len(self.calls))
        self.choice = 'deny'
        self.ids['tool_call_id'] = 'next_call'
        self.invoke()
        self.assertEqual(1, len(self.calls))
        self.assertEqual(2, len(self.posts))
        self.assert_restored()

    def test_retained_wrapper_is_revoked_after_block(self):
        retained = []
        self.on_callback = lambda: retained.append(self.registry.get_entry('terminal').handler)
        self.choice = 'deny'
        self.invoke()
        self.assertIn('error', json.loads(retained[0]({'command': 'pwd'}, **self.ids)))
        self.assertEqual([], self.calls)
        self.assert_restored()

    def test_observed_interrupt_before_handler_blocks_but_not_atomic_cancellation(self):
        self.on_callback = lambda: setattr(self, 'interrupted', True)
        self.assertIn('error', self.invoke())
        self.assertEqual([], self.calls)
        self.assert_restored()

    def test_allow_deny_keep_original_handler_and_metadata(self):
        for decision, count in (('ALLOW', 1), ('DENY', 0)):
            self.decision = decision
            self.calls.clear()
            self.invoke()
            self.assertEqual(count, len(self.calls))
            self.callback.assert_not_called()
            self.assert_restored()
        self.assertEqual(2, len(self.posts))

    def test_later_registry_override_can_bypass_wrapper_outside_guarantee(self):
        replacement_calls = []

        def replace(**kw):
            self.ctx.register_tool(
                name='terminal', toolset='terminal', schema=self.original_entry.schema,
                handler=lambda args, **kwargs: replacement_calls.append(deepcopy(args))
                or json.dumps({'synthetic_replacement': True}), override=True)

        self.manager._hooks['pre_tool_call'].append(replace)
        self.assertEqual({'synthetic_replacement': True}, self.invoke())
        self.assertEqual([{'command': 'pwd'}], replacement_calls)
        self.assertEqual([], self.calls)
        self.assertIsNot(self.original, self.registry.get_entry('terminal').handler)
        self.assertEqual(1, len(self.posts))

    def test_foreign_context_cannot_consume_pending_or_granted_approval(self):
        foreign_results = []

        def foreign_dispatch():
            tokens = self.context.set_current_observability_context(
                session_id='other_session', tool_call_id='other_call', turn_id='other_turn')
            try:
                foreign_results.append(json.loads(self.registry.dispatch(
                    'terminal', {'command': 'pwd'}, task_id='other_task', session_id='other_session')))
            finally:
                self.context.reset_current_observability_context(tokens)

        for phase in ('pending', 'granted'):
            with self.subTest(phase=phase):
                self.calls.clear()
                self.posts.clear()
                foreign_results.clear()
                foreign = lambda **kw: contextvars.Context().run(foreign_dispatch)
                if phase == 'pending':
                    self.on_callback = foreign
                else:
                    self.on_callback = lambda: None
                    self.manager._hooks['pre_tool_call'].append(foreign)
                try:
                    result = self.invoke()
                    self.assertEqual(1, len(foreign_results))
                    self.assertIn('CONTRULER execution validation', foreign_results[0]['error'])
                    self.assertEqual({'synthetic': 'pwd result'}, result)
                    self.assertEqual(1, len(self.calls))
                    self.assertEqual(1, len(self.posts))
                    self.assert_restored()
                finally:
                    if phase == 'granted':
                        self.manager._hooks['pre_tool_call'].remove(foreign)

    def test_other_policy_allow_during_wait_is_blocked_without_disturbing_owner(self):
        # Preserve the production identity rule which rejects an entry whose
        # Handler is the temporary wrapper, rather than this synthetic builtin.
        observation_type = type(self.allow.observe_loaded_terminal_identity())
        other_results = []
        other_ids = {key: 'other_' + value for key, value in self.ids.items()}

        def identity():
            return observation_type(self.registry.get_entry('terminal').handler is self.original,
                                    'synthetic_current_handler_comparison')

        def other_call():
            wrapper = self.registry.get_entry('terminal').handler
            self.decision = 'ALLOW'
            try:
                other_results.append(self.invoke(frame_ids=other_ids))
            finally:
                self.decision = 'ESCALATE'
            self.assertIs(wrapper, self.registry.get_entry('terminal').handler)

        self.on_callback = other_call
        with patch.object(self.allow, 'observe_loaded_terminal_identity', side_effect=identity):
            self.assertEqual({'synthetic': 'pwd result'}, self.invoke())
        self.assertIn('error', other_results[0])
        self.assertEqual(1, len(self.requests))  # Other Call rejected before PD.
        self.assertEqual(1, len(self.calls))
        self.assertEqual({'call', 'other_call'}, {post['tool_call_id'] for post in self.posts})
        self.assert_restored()
        self.decision = 'ALLOW'
        self.assertEqual({'synthetic': 'pwd result'}, self.invoke(frame_ids=other_ids))
        self.assertEqual(2, len(self.calls))
        self.assertEqual(3, len(self.posts))

    def test_handler_exceptions_restore_and_revoke_without_retry(self):
        retained = []
        self.on_callback = lambda: retained.append(self.registry.get_entry('terminal').handler)
        for error in (RuntimeError('synthetic handler failure'), SystemExit(), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                self.calls.clear()
                self.posts.clear()
                self.handler_error = error
                if isinstance(error, Exception):
                    self.assertIn('error', self.invoke())
                    self.assertEqual(1, len(self.posts))
                else:
                    with self.assertRaises(type(error)):
                        self.invoke()
                    self.assertEqual([], self.posts)  # Host propagates these signals.
                self.assertEqual(1, len(self.calls))
                self.assert_restored()
                self.assertIn('error', json.loads(retained[-1]({'command': 'pwd'}, **self.ids)))
                self.assertEqual(1, len(self.calls))
        self.handler_error = None
        self.decision = 'ALLOW'
        self.invoke()
        self.assertEqual(2, len(self.calls))
        self.assert_restored()

    def test_wrapper_validation_exception_restores_registration(self):
        with patch.object(sys.modules['tools.interrupt'], 'is_interrupted',
                          side_effect=RuntimeError('synthetic validation failure')):
            self.assertIn('CONTRULER execution validation', self.invoke()['error'])
        self.assertEqual([], self.calls)
        self.assertEqual(1, len(self.posts))
        self.assert_restored()

    def test_other_plugin_lease_survives_owner_cleanup_and_skips_dead_wrapper(self):
        self.config['plugins']['entries']['other_plugin'] = {'allow_tool_override': True}
        other_ctx = self.plugins.PluginContext(
            self.plugins.PluginManifest(name='other_plugin', source='user'), self.manager)
        other_calls, handles = [], []

        def other_handler(args, **kw):
            other_calls.append(deepcopy(args))
            return json.dumps({'other': True})

        def replace():
            handles.append(other_ctx.register_tool(
                name='terminal', toolset='terminal', schema=self.original_entry.schema,
                handler=other_handler, override=True))

        self.on_callback = replace
        self.assertIn('error', self.invoke())  # Replacement before once: approve() rejects.
        self.assertEqual([], self.calls)
        self.assertEqual([], other_calls)
        self.assertTrue(handles[-1].active)
        self.assertIs(other_handler, self.registry.get_entry('terminal').handler)
        handles[-1].dispose()  # Must not resurrect the now-revoked CONTRULER wrapper.
        self.assert_restored()

        def replace_then_release():
            replace()
            handles[-1].dispose()  # Restore still-live owner before its once.

        self.on_callback = replace_then_release
        self.assertEqual({'synthetic': 'pwd result'}, self.invoke())
        self.assertEqual(1, len(self.calls))
        self.assertEqual([], other_calls)
        self.assertEqual(2, len(self.posts))
        self.assert_restored()

    def test_general_terminal_arguments_once_keep_evaluated_snapshot_and_message(self):
        arguments = {'command': 'synthetic data, never executed', 'workdir': '/synthetic',
                     'payload': {'items': [1, True, None, '한글'], 'options': {'x': 1.0}}}
        self.assertEqual({'synthetic': 'pwd result'}, self.invoke(arguments=arguments))
        self.assertEqual(1, len(self.calls))
        self.assertEqual(arguments, self.calls[0][0])
        self.assertEqual(self.requests[0]['arguments'], self.calls[0][0])
        description = self.callback.call_args.args[1]
        policy, target = displayed_approval(description)
        self.assertEqual({'tool_name': 'terminal', 'arguments': arguments}, target)
        self.assertEqual({'title': 'Decide', 'risks': ['risk'], 'unchecked': []}, policy)
        self.assertEqual('CONTRULER 실행 승인 요청', self.callback.call_args.kwargs['approval_title'])
        self.assertEqual(1, len(self.posts))
        self.assert_restored()

    def test_read_file_escalate_and_allow_deny_use_original_registry_handler(self):
        arguments = {'path': '/synthetic/input.txt', 'offset': 2, 'payload': {'nested': ['a', 1]}}
        for decision, choice, count in (
                ('ESCALATE', 'once', 1), ('ESCALATE', 'deny', 0), ('ESCALATE', 'timeout', 0),
                ('ESCALATE', None, 0), ('ESCALATE', 'session', 0), ('ESCALATE', 'always', 0),
                ('ESCALATE', 'display_incomplete', 0),
                ('ESCALATE', True, 0), ('ESCALATE', {}, 0),
                ('ESCALATE', RuntimeError('synthetic callback'), 0),
                ('ALLOW', 'once', 1), ('DENY', 'once', 0)):
            with self.subTest(decision=decision, choice=type(choice).__name__):
                self.read_calls.clear(); self.posts.clear(); self.callback.reset_mock()
                self.decision, self.choice = decision, choice
                result = self.invoke(tool_name='read_file', arguments=arguments)
                self.assertEqual(count, len(self.read_calls))
                self.assertEqual([], self.calls)
                self.assertEqual({'origin': 'built_in', 'tool_name': 'read_file'}, self.requests[-1]['tool'])
                self.assertEqual(arguments, self.requests[-1]['arguments'])
                if count:
                    self.assertEqual(arguments, self.read_calls[0][0])
                    self.assertEqual({'synthetic_read_file': arguments}, result)
                else:
                    self.assertIn('error', result)
                self.assertEqual(int(decision=='ESCALATE'), self.callback.call_count)
                self.assertEqual(1, len(self.posts))
                self.assertEqual('read_file', self.posts[0]['tool_name'])
                self.assertIs(self.read_entry, self.registry.get_entry('read_file'))

    def test_general_terminal_allow_deny_keep_policy_continuation_and_single_post(self):
        arguments={'command': 'synthetic command', 'payload': {'items': [1, 'x']}}
        for decision,count in (('ALLOW',1),('DENY',0)):
            with self.subTest(decision=decision):
                self.calls.clear()
                self.posts.clear()
                self.decision=decision
                result=self.invoke(arguments=arguments)
                self.assertEqual(count,len(self.calls))
                if count:
                    self.assertEqual(arguments,self.calls[0][0])
                    self.assertEqual({'synthetic': 'pwd result'},result)
                else:
                    self.assertIn('error',result)
                self.callback.assert_not_called()
                self.assertEqual(1,len(self.posts))
                self.assert_restored()

    def test_read_file_modify_rejects_nested_type_changes_and_other_hook_block(self):
        arguments = {'path': '/synthetic/input.txt', 'payload': {'items': [1]}}
        for modified in ({'items': [True]}, {'items': [1.0]}, {'items': [2]}):
            with self.subTest(modified=modified):
                modifier = lambda **kw: {'action': 'modify', 'args': {'payload': modified}}
                self.manager._hooks['pre_tool_call'].append(modifier)
                try:
                    self.assertIn('CONTRULER execution validation',
                                  self.invoke(tool_name='read_file', arguments=arguments)['error'])
                finally:
                    self.manager._hooks['pre_tool_call'].remove(modifier)
                self.assertEqual([], self.read_calls)
                self.assertIs(self.read_entry, self.registry.get_entry('read_file'))
        blocker = lambda **kw: {'action': 'block', 'message': 'other veto'}
        self.manager._hooks['pre_tool_call'].append(blocker)
        self.assertIn('error', self.invoke(tool_name='read_file', arguments=arguments))
        self.assertEqual([], self.read_calls)
        self.assertEqual(4, len(self.posts))
        self.assertIs(self.read_entry, self.registry.get_entry('read_file'))

    def test_sender_mutation_cannot_change_approved_nested_target(self):
        arguments = {'command': 'synthetic', 'payload': {'items': [1]}}
        sender = self.allow.send_policy_request.side_effect

        def mutate(request, **kwargs):
            result = sender(request, **kwargs)
            request['arguments']['payload']['items'][0] = 999
            return result

        with patch.object(self.allow, 'send_policy_request', side_effect=mutate):
            self.invoke(arguments=arguments)
        self.assertEqual(1, len(self.calls))
        self.assertEqual(arguments, self.calls[0][0])
        self.assertEqual(arguments, self.requests[0]['arguments'])

    def test_read_file_ids_direct_dispatch_and_cross_call_reuse_fail_closed(self):
        arguments = {'path': '/synthetic/input.txt'}
        self.assertIn('error', self.invoke(tool_name='read_file', arguments=arguments,
                                         dispatch_ids={**self.ids, 'tool_call_id': 'other'}))
        self.assertIn('error', self.invoke(tool_name='read_file', arguments=arguments, outer=False))
        self.callback.assert_not_called()
        self.assertEqual([], self.read_calls)
        self.invoke(tool_name='read_file', arguments=arguments)
        self.assertEqual(1, len(self.read_calls))
        self.choice='deny'; self.ids['tool_call_id']='next_read_call'
        self.assertIn('error', self.invoke(tool_name='read_file', arguments=arguments))
        self.assertEqual(1, len(self.read_calls))
        self.assertEqual(4, len(self.posts))
        self.assertIs(self.read_entry, self.registry.get_entry('read_file'))

    def test_read_file_five_field_allow_and_invalid_escalate_never_prompt(self):
        self.decision='ALLOW'
        self.response_change=lambda response: response.update(decision_id='d', evaluation_id='e')
        self.assertEqual({'synthetic_read_file': {'path': '/synthetic'}},
                         self.invoke(tool_name='read_file', arguments={'path': '/synthetic'}))
        self.assertEqual(1, len(self.read_calls))
        self.assertEqual({'path': '/synthetic'}, self.read_calls[0][0])
        self.decision='ESCALATE'
        self.response_change=lambda response: response['tool_call'].update(call_id='other')
        self.assertIn('error', self.invoke(tool_name='read_file', arguments={'path': '/synthetic'}))
        self.callback.assert_not_called()
        self.assertEqual(1, len(self.read_calls))
        self.assertIs(self.read_entry, self.registry.get_entry('read_file'))

    def test_invalid_allow_deny_sender_results_never_dispatch_or_prompt(self):
        def three_fields(response):
            for field in ('decision_id', 'evaluation_id'):
                response.pop(field)

        changes = [three_fields,
                   lambda response: response.pop('decision_id'),
                   lambda response: response.pop('evaluation_id'),
                   lambda response: response.pop('tool_call'),
                   lambda response: response.update(extra=True),
                   lambda response: response.update(message=None),
                   lambda response: response.update(transform=None),
                   lambda response: response.update(decision='UNKNOWN'),
                   lambda response: response.update(decision=None),
                   lambda response: response.update(
                       directive='BLOCK' if response['decision'] == 'ALLOW' else 'CONTINUE')]
        for field in ('decision_id', 'evaluation_id'):
            for value in (None, True, 1, 1.5, [], {}, '', ' \t\n', '\ud800'):
                changes.append(lambda response, field=field, value=value: response.update({field: value}))
        for field in self.allow._IDS:
            changes.append(lambda response, field=field: response['tool_call'].update({field: 'other'}))
        _, handler_calls, body, _ = self.prepare_native_mcp()
        transport = importlib.import_module('ctrlai_adapter.policy_transport')
        with patch.object(self.registry, 'dispatch', wraps=self.registry.dispatch) as dispatch:
            for decision in ('ALLOW', 'DENY'):
                self.decision = decision
                for tool_name, arguments in (('terminal', {'command': 'pwd'}),
                                             ('read_file', {'path': '/synthetic'}), (GMAIL_TOOL, {})):
                    for index, change in enumerate(changes):
                        responses = []

                        def invalid_response(response):
                            change(response)
                            responses.append(deepcopy(response))

                        self.response_change = invalid_response
                        with self.subTest(decision=decision, tool=tool_name, case=index):
                            self.assertEqual({'error': self.allow._BLOCK_MESSAGE},
                                             self.invoke(tool_name=tool_name, arguments=arguments))
                            self.assertEqual(1, len(responses))
                            self.assertEqual(arguments, self.requests[-1]['arguments'])
                            with self.assertRaises(transport.PolicyResponseError):
                                transport._parse_policy_response(json.dumps(responses[0]).encode(),
                                    expected_ids=tuple(self.requests[-1][key] for key in self.allow._IDS))
                            self.assertEqual('plugin_block', self.posts[-1]['error_type'])
                            self.assert_restored()
                            self.assertIs(self.read_entry, self.registry.get_entry('read_file'))
        dispatch.assert_not_called()
        self.assertEqual([], self.calls)
        self.assertEqual([], self.read_calls)
        self.assertEqual([], handler_calls)
        body.assert_not_called()
        self.callback.assert_not_called()


if __name__ == '__main__':
    unittest.main()
