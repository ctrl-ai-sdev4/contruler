"""Opt-in, source-backed Hermes dispatch integration; no real Tool or network.

Run ONLY as a separate, isolated stdlib Python process:
    python3 -I -S -B adapter/tests/test_allow_hermes_dispatch.py -v

Normal unittest discovery skips this class and imports no Hermes code. The
standalone process installs import/I/O guards BEFORE reading Hermes modules.
Actual installed source supplies model_tools, PluginManager, Hook aggregation,
and ToolRegistry.dispatch. Config, bootstrap utilities, observers and unrelated
Tool surfaces are memory stubs. This is not a Plugin installation or Agent test.
Audit hooks cannot be removed: never embed the standalone runner in a host.
"""

from contextlib import ExitStack
import importlib
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
HERMES_SOURCE = Path('/home/yeong/.hermes/hermes-agent')
SYNTHETIC_HOME = '/__ctrlai_allow_dispatch_test_home__'
STANDALONE = __name__ == '__main__'
VIOLATIONS = []

# Full modules are compiled unchanged from these exact paths, never extracted
# functions or copied implementations. No Hermes directory is added to sys.path.
HERMES_MODULES = (
    'hermes_constants', 'registration_lifecycle', 'toolsets', 'model_tools',
    'tools.registry', 'tools.arg_coercion', 'tools.schema_sanitizer',
    'hermes_cli.middleware', 'hermes_cli.lifecycle', 'hermes_cli.plugins',
    'hermes_cli.plugins_manifest', 'hermes_cli.plugins_discovery',
    'hermes_cli.plugins_loader', 'hermes_cli.plugins_dispatch',
    'hermes_cli.plugins_ledger', 'hermes_cli.plugins_state',
    'hermes_cli.plugins_content',
    'hermes_cli.plugin_capabilities', 'hermes_cli.relay_plugin_cutover',
)
ADAPTER_MODULES = (
    'allow_hook', 'hermes_registry', 'terminal_identity', 'request', 'policy_transport',
)


def forbidden(operation):
    VIOLATIONS.append(operation)
    raise PermissionError('Isolated test forbids ' + operation)


def stub(name, *, package=False, **attributes):
    module = ModuleType(name)
    if package:
        module.__path__ = []
    module.__dict__.update(attributes)
    return module


class SourceOnlyLoader(importlib.abc.Loader):
    def __init__(self, path):
        self.path = path

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        # Avoid SourceFileLoader's bytecode cache reads and writes entirely.
        code = compile(self.path.read_bytes(), str(self.path), 'exec', dont_inherit=True)
        exec(code, module.__dict__)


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
        forbidden('unexpected import: ' + fullname)


def install_io_guard(sources):
    allowed_sources = {path.resolve() for path in sources.values()}
    allowed_sources.add(Path(__file__).resolve())
    stdlib = (Path(sys.base_prefix) / 'lib' /
              f'python{sys.version_info.major}.{sys.version_info.minor}').resolve()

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
        elif event.startswith('socket.') or event in denied_events:
            forbidden(event)

    sys.addaudithook(audit)


def prepare_sources(stack):
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise RuntimeError('Use a fresh python3 -I -S -B process; refusing unsafe startup')
    # Process-local only; do not preserve or use inherited credential values.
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
        if name != 'terminal':
            forbidden('non-terminal dispatch')
        return False

    modules = {
        'tools': stub('tools', package=True),
        'hermes_cli': stub('hermes_cli', package=True),
        'hermes_cli.config': stub('hermes_cli.config', load_config_readonly=memory_config,
                                 cfg_get=lambda *a, **k: forbidden('config lookup')),
        'utils': stub('utils', env_var_enabled=lambda *a, **k: False,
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
        'tools.approval_context': stub('tools.approval_context',
                                      set_current_observability_context=lambda **k: None,
                                      reset_current_observability_context=lambda token: None),
        'acp_adapter': stub('acp_adapter', package=True),
        'acp_adapter.edit_approval': stub('acp_adapter.edit_approval',
                                        maybe_require_edit_approval=lambda *a, **k: None),
    }
    stack.enter_context(patch.dict(sys.modules, modules))
    finder = SourceAllowlist(sources)
    sys.meta_path.insert(0, finder)
    stack.callback(sys.meta_path.remove, finder)
    # Installed before the FIRST Hermes source import, not merely before calls.
    install_io_guard(sources)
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
        self.decision = 'ALLOW'
        self.phase = 'idle'
        self.callback_result = 'not called'
        self.manager._hooks.clear()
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
            return {'tool_call': {key: request[key] for key in ('request_id', 'session_id', 'call_id')},
                    'decision': self.decision,
                    'directive': 'CONTINUE' if self.decision == 'ALLOW' else 'BLOCK'}

        def callback(**kwargs):
            self.events.append('callback_enter')
            self.phase = 'callback'
            # Dummy port satisfies the helper signature; fake_guard never opens
            # a socket. No runtime receiver configuration is created or reused.
            result = self.adapter._on_allow_pre_tool_call(port=12345, **kwargs)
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

    def invoke(self):
        args = {'command': 'pwd'}
        result = self.model_tools.handle_function_call(
            'terminal', args, task_id='synthetic_task', session_id='synthetic_session',
            tool_call_id='synthetic_call', turn_id='synthetic_turn', api_request_id='synthetic_api',
            skip_pre_tool_call_hook=False,
            skip_tool_request_middleware=True, skip_tool_execution_middleware=True,
        )
        self.assertEqual({'command': 'pwd'}, args)
        self.identity_lookup.assert_called_once_with()
        self.sender.assert_called_once()
        request = self.sender.call_args.args[0]
        self.assertEqual('terminal', request['tool']['tool_name'])
        self.assertEqual({'command': 'pwd'}, request['arguments'])
        self.assertEqual('synthetic_session', request['session_id'])
        self.assertEqual('synthetic_call', request['call_id'])
        return json.loads(result)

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

    def test_deny_blocks_before_real_registry_dispatch(self):
        self.decision = 'DENY'
        result = self.invoke()
        self.assertEqual('block', self.callback_result['action'])
        self.assertTrue(self.callback_result['message'].strip())
        self.assertEqual({'error': self.callback_result['message']}, result)
        self.assertEqual(['callback_enter', 'guard_reply', 'callback_exit'], self.events)
        self.dispatch.assert_not_called()
        self.assertEqual([], self.handler_calls)


if __name__ == '__main__':
    unittest.main()
