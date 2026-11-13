"""Source-backed native-MCP identity: the REAL Hermes registration path, no MCP SDK or server.

Run ONLY as a separate, isolated stdlib Python process with a Hermes checkout:
    CTRLAI_HERMES_SOURCE=<hermes-agent checkout> python3 -I -S -B adapter/tests/test_hermes_source_mcp_identity.py -v

Normal unittest discovery skips this module's tests and imports no Hermes code.
Compiled unchanged from CTRLAI_HERMES_SOURCE: hermes_constants, tools.registry (ToolRegistry),
tools.mcp_tool_schema (registry naming), tools.mcp_tool_registration (_tool_candidates,
_register_candidates, _track_mcp_tool_server) and the _make_tool_handler code object of
tools/mcp_tool_handlers.py. Their remaining imports are memory stubs; the handler built by the real
factory is never called. Verified against Hermes v0.22.2 (d923a5eb). A checkout whose registry
handler has no ``native_images`` closure (e.g. 61f8365, v0.21.4 canary) is reported as unsupported
by test_target_handler_shape_is_supported rather than silently accepted.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import sys
import threading
import typing
from types import CodeType, FunctionType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SOURCE = os.environ.get("CTRLAI_HERMES_SOURCE")
STANDALONE = __name__ == "__main__"
HERMES_MODULES = ("hermes_constants", "tools.registry", "tools.schema_sanitizer", "tools.mcp_tool_schema",
                  "tools.mcp_tool_registration")
ADAPTER_MODULES = ("allow_hook", "hermes_registry", "terminal_identity", "request", "policy_transport")
# Synthetic response IDs; no real PD evaluation is performed by this receiver.
DECISION_ID = "synthetic-mcp-identity-decision"
EVALUATION_ID = "synthetic-mcp-identity-evaluation"


class SourceOnlyLoader(importlib.abc.Loader):
    def __init__(self, path):
        self.path = path

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        exec(compile(self.path.read_bytes(), str(self.path), "exec", dont_inherit=True), module.__dict__)


class SourceAllowlist(importlib.abc.MetaPathFinder):
    def __init__(self, sources):
        self.sources = sources

    def find_spec(self, fullname, path=None, target=None):
        source = self.sources.get(fullname)
        if source is None:
            return None
        return importlib.util.spec_from_file_location(
            fullname, source, loader=SourceOnlyLoader(source),
            submodule_search_locations=[] if source.name == "__init__.py" else None)


def stub(name, *, package=False, **attributes):
    module = ModuleType(name)
    if package:
        module.__path__ = []
    module.__dict__.update(attributes)
    return module


def real_factory_code(hermes):
    code = compile((hermes / "tools/mcp_tool_handlers.py").read_bytes(), "mcp_tool_handlers.py", "exec")
    found = [c for c in code.co_consts if type(c) is CodeType and c.co_name == "_make_tool_handler"]
    if len(found) != 1:
        raise RuntimeError("tools/mcp_tool_handlers.py: _make_tool_handler not found exactly once")
    return found[0]


def supported_only(test):
    """Needs a checkout whose registry handler shape the Adapter supports; otherwise skip and say why.
    test_target_handler_shape_is_supported fails on such a checkout, so the run never reads as OK."""
    def wrapper(self):
        if not self.supported:
            self.skipTest("unsupported Hermes checkout: registry MCP handler has no native_images")
        return test(self)
    wrapper.__name__, wrapper.__doc__ = test.__name__, test.__doc__
    return wrapper


class Capture(BaseHTTPRequestHandler):
    """Loopback receiver: records the exact request bytes and answers a matching ALLOW/CONTINUE."""
    received = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Capture.received.append((self.path, self.headers.get("Content-Type"), raw))
        request = json.loads(raw)
        body = json.dumps({"tool_call": {key: request[key] for key in ("request_id", "session_id", "call_id")},
                           "decision_id": DECISION_ID, "evaluation_id": EVALUATION_ID,
                           "decision": "ALLOW", "directive": "CONTINUE"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(STANDALONE and SOURCE, "Run standalone with CTRLAI_HERMES_SOURCE: python3 -I -S -B <file> -v")
class SourceBackedMCPIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
            raise RuntimeError("Use a fresh python3 -I -S -B process")
        hermes = Path(SOURCE)
        os.environ.clear()
        os.environ["HERMES_HOME"] = "/__ctrlai_mcp_identity_test_home__"
        sources = {name: hermes.joinpath(*name.split(".")).with_suffix(".py") for name in HERMES_MODULES}
        adapter_root = ROOT / "adapter/hermes_plugin/ctrlai_adapter"
        sources["ctrlai_adapter"] = adapter_root / "__init__.py"
        sources.update({f"ctrlai_adapter.{name}": adapter_root / f"{name}.py" for name in ADAPTER_MODULES})
        cls.handler_calls = []
        # tools.mcp_tool: the two names the Adapter reads, plus what registration writes.
        core = stub("tools.mcp_tool", _lock=threading.Lock(), _mcp_tool_server_names={}, _server_tool_scopes={})
        # tools.mcp_tool_handlers: a namespace holding the REAL factory code object (memory globals only).
        handlers = stub("tools.mcp_tool_handlers")
        # Names the factory's own def statements evaluate (annotations); nothing is called.
        handlers.__dict__.update({name: getattr(typing, name) for name in ("Any", "Callable", "Dict", "List",
                                                                           "Optional", "Tuple")})
        handlers.__dict__.update(
            _trust_gate_check=lambda *a: cls.handler_calls.append("trust_gate") or "blocked",
            _check_circuit_breaker=lambda *a: None, _make_check_fn=lambda *a, **k: (lambda: True),
            _make_get_prompt_handler=None, _make_list_prompts_handler=None,
            _make_list_resources_handler=None, _make_read_resource_handler=None)
        code = real_factory_code(hermes)
        factory = FunctionType(code, vars(handlers), "_make_tool_handler")
        if code.co_kwonlyargcount:
            factory.__kwdefaults__ = {"native_images": False}
        cls.factory = staticmethod(factory)       # keep it unbound when read through self
        # Supported shape = the registry handler carries native_images (registration passes True).
        cls.supported = "native_images" in code.co_varnames[code.co_argcount:code.co_argcount + code.co_kwonlyargcount]
        handlers._make_tool_handler = factory
        modules = {
            "tools": stub("tools", package=True),
            "tools.ansi_strip": stub("tools.ansi_strip", strip_unicode_tags=lambda text: text),
            "tools.mcp_tool_common": stub(
                "tools.mcp_tool_common", _core=core, mcp_field=lambda obj, snake, camel, default=None:
                getattr(obj, snake, getattr(obj, camel, default)), _parse_boolish=bool,
                _resolve_tool_timeout=lambda *a, **k: 2.0, mcp_server_enabled=lambda *a, **k: True),
            "tools.mcp_tool_config": stub("tools.mcp_tool_config"),
            "tools.mcp_tool_scope": stub("tools.mcp_tool_scope", _key_name=lambda key: key[0],
                                         _key_scope=lambda key: key[1], _resolve_server_key=lambda *a, **k: None,
                                         _server_key=lambda name, scope, current=True: (name, scope)),
            "tools.mcp_tool": core, "tools.mcp_tool_handlers": handlers,
            "utils": stub("utils"), "hermes_cli": stub("hermes_cli", package=True),
        }
        cls.stack = patch.dict(sys.modules, modules)
        cls.stack.start()
        cls.addClassCleanup(cls.stack.stop)
        finder = SourceAllowlist(sources)
        sys.meta_path.insert(0, finder)
        cls.addClassCleanup(sys.meta_path.remove, finder)
        cls.registry_module = importlib.import_module("tools.registry")
        cls.schema = importlib.import_module("tools.mcp_tool_schema")
        cls.registration = importlib.import_module("tools.mcp_tool_registration")
        cls.bridge = importlib.import_module("ctrlai_adapter.hermes_registry")
        cls.allow = importlib.import_module("ctrlai_adapter.allow_hook")
        cls.core, cls.handlers = core, handlers
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Capture)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.registry = self.registry_module.ToolRegistry()
        patcher = patch.object(self.registry_module, "registry", self.registry)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.core._mcp_tool_server_names.clear()
        self.handlers._make_tool_handler = type(self).__dict__["factory"].__func__
        Capture.received.clear()
        self.handler_calls.clear()

    def register(self, server, *names):
        """The real Hermes path: _tool_candidates -> _register_candidates -> registry + server map."""
        tools = [SimpleNamespace(name=name, description=f"synthetic {name}", input_schema={"type": "object"})
                 for name in names]
        candidates = self.registration._tool_candidates(server, tools, lambda name: True, 2.0)
        return self.registration._register_candidates(
            server, candidates, check_fn=lambda: True, scope=lambda: None, lazy=False)

    def observe(self, registry_name):
        return self.bridge.observe_registered_mcp_identity(registry_name)

    def assert_rejected(self, registry_name):
        observed = self.observe(registry_name)
        self.assertFalse(observed.matches_at_lookup)
        self.assertIsNone(observed.server_name)
        self.assertIsNone(observed.original_tool_name)
        return observed

    # ---------------------------------------------------------------- target shape

    def test_target_handler_shape_is_supported(self):
        """The Adapter's provenance check reads native_images; a checkout without it is unsupported."""
        self.assertTrue(self.supported, "this Hermes checkout's _make_tool_handler has no native_images: "
                        "the Adapter's MCP identity check does not support it (see adapter README)")
        handler = self.factory("srv", "tool", 2.0, native_images=True)
        self.assertIn("native_images", handler.__code__.co_freevars)

    def test_this_checkout_never_sends_an_unverified_identity(self):
        """Any checkout: a really registered tool either yields its exact identity or sends nothing."""
        [name] = self.register("ctrlai-gmail", "list_gmail_labels")
        result = self.allow.run_mcp_allow(registry_name=name, session_id="s", tool_call_id="c",
                                          args={}, port=self.server.server_port)
        if self.supported:
            self.assertIsNone(result)
            self.assertEqual(1, len(Capture.received))
            self.assertEqual({"origin": "mcp", "tool_name": "list_gmail_labels", "mcp_server_id": "ctrlai-gmail"},
                             json.loads(Capture.received[0][2])["tool"])
        else:
            self.assertEqual("block", result["action"])
            self.assertFalse(self.observe(name).matches_at_lookup)
            self.assertEqual([], Capture.received)
        self.assertEqual([], self.handler_calls)

    @supported_only
    def test_registered_tool_yields_exact_server_and_original_name(self):
        [name] = self.register("ctrlai-gmail", "list_gmail_labels")
        self.assertEqual(self.schema.mcp_prefixed_tool_name("ctrlai-gmail", "list_gmail_labels"), name)
        observed = self.observe(name)
        self.assertTrue(observed.matches_at_lookup, observed.reason)
        self.assertEqual(("ctrlai-gmail", "list_gmail_labels", name),
                         (observed.server_name, observed.original_tool_name, observed.registry_name))
        self.assertEqual([], self.handler_calls)

    @supported_only
    def test_same_tool_name_on_two_servers_is_distinguished(self):
        first = self.register("mail-a", "list_gmail_labels")[0]
        second = self.register("mail-b", "list_gmail_labels")[0]
        self.assertNotEqual(first, second)
        self.assertEqual("mail-a", self.observe(first).server_name)
        self.assertEqual("mail-b", self.observe(second).server_name)

    @supported_only
    def test_normalized_names_keep_raw_server_and_tool(self):
        [name] = self.register("my-srv.v2", "get.labels-v1")
        self.assertEqual("mcp__my_srv_v2__get_labels_v1", name)
        observed = self.observe(name)
        self.assertTrue(observed.matches_at_lookup, observed.reason)
        self.assertEqual(("my-srv.v2", "get.labels-v1"), (observed.server_name, observed.original_tool_name))

    @supported_only
    def test_long_name_with_hash_suffix(self):
        server, tool = "workspace-" + "s" * 30, "tool_" + "t" * 40
        [name] = self.register(server, tool)
        self.assertEqual(64, len(name))
        self.assertNotIn(tool, name)
        observed = self.observe(name)
        self.assertTrue(observed.matches_at_lookup, observed.reason)
        self.assertEqual((server, tool), (observed.server_name, observed.original_tool_name))

    @supported_only
    def test_normalization_collision_is_not_registered_twice(self):
        [name] = self.register("my-srv", "labels")
        self.assertEqual([], self.register("my_srv", "labels"))     # Hermes keeps the first owner
        self.assertEqual("my-srv", self.observe(name).server_name)

    # ---------------------------------------------------------------- rejection

    def test_missing_registry_entry(self):
        self.assertEqual("not_registered", self.assert_rejected("mcp__absent__tool").reason)

    def test_server_map_mismatch(self):
        [name] = self.register("mail-a", "list_gmail_labels")
        self.core._mcp_tool_server_names[name] = "mail-b"
        self.assertEqual("toolset_mismatch", self.assert_rejected(name).reason)
        del self.core._mcp_tool_server_names[name]
        self.assertEqual("server_mapping_missing", self.assert_rejected(name).reason)

    @supported_only
    def test_replaced_handler(self):
        [name] = self.register("mail-a", "list_gmail_labels")
        other = self.factory("mail-b", "list_gmail_labels", 2.0, native_images=True)
        entry = self.registry.get_entry(name, scope=self.registry.current_scope_key())
        with patch.object(entry, "handler", other):
            self.assertEqual("handler_server_mismatch", self.assert_rejected(name).reason)
        with patch.object(entry, "handler", lambda args, **kwargs: None):
            self.assertEqual("handler_mismatch", self.assert_rejected(name).reason)

    @supported_only
    def test_direct_caller_handler_without_native_images_is_rejected(self):
        """Real factory, native_images=False: the ctx.call_mcp form, not the registry handler."""
        [name] = self.register("mail-a", "list_gmail_labels")
        direct = self.factory("mail-a", "list_gmail_labels", 2.0)
        entry = self.registry.get_entry(name, scope=self.registry.current_scope_key())
        with patch.object(entry, "handler", direct):
            self.assertEqual("handler_mismatch", self.assert_rejected(name).reason)

    @supported_only
    def test_handler_name_must_match_registry_name(self):
        [name] = self.register("mail-a", "list_gmail_labels")
        renamed = self.factory("mail-a", "delete_gmail_labels", 2.0, native_images=True)
        entry = self.registry.get_entry(name, scope=self.registry.current_scope_key())
        with patch.object(entry, "handler", renamed):
            self.assertEqual("registry_name_mismatch", self.assert_rejected(name).reason)

    def test_invalid_names(self):
        for value in ("", "   ", None, 7):
            self.assertEqual("invalid_registry_name", self.assert_rejected(value).reason)
        [name] = self.register("mail-a", "list_gmail_labels")
        self.core._mcp_tool_server_names[name] = "  "
        self.assertEqual("server_mapping_missing", self.assert_rejected(name).reason)

    # ---------------------------------------------------------------- request and HTTP

    @supported_only
    def test_request_reaches_http_with_registry_identity(self):
        [name] = self.register("ctrlai-gmail", "list_gmail_labels")
        args = {"max_results": 1}
        result = self.allow.run_mcp_allow(registry_name=name, session_id="synthetic-session",
                                          tool_call_id="synthetic-call", args=args,
                                          port=self.server.server_port)
        self.assertIsNone(result)                                   # ALLOW/CONTINUE from the receiver
        self.assertEqual(1, len(Capture.received))
        path, content_type, raw = Capture.received[0]
        self.assertEqual(("/v1/runtime/evaluations", "application/json"), (path, content_type))
        request = json.loads(raw)
        observed = self.observe(name)
        self.assertEqual({"origin": "mcp", "tool_name": observed.original_tool_name,
                          "mcp_server_id": observed.server_name}, request["tool"])
        self.assertEqual(("synthetic-session", "synthetic-call", args),
                         (request["session_id"], request["call_id"], request["arguments"]))
        self.assertEqual([], self.handler_calls)                    # identity never runs the Tool

    def test_rejected_identity_sends_nothing(self):
        [name] = self.register("ctrlai-gmail", "list_gmail_labels")
        del self.core._mcp_tool_server_names[name]
        result = self.allow.run_mcp_allow(registry_name=name, session_id="s", tool_call_id="c",
                                          args={}, port=self.server.server_port)
        self.assertEqual("block", result["action"])
        self.assertEqual([], Capture.received)


if __name__ == "__main__":
    unittest.main()
