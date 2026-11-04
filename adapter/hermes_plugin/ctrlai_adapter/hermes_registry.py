"""Read already-loaded Hermes internals; never import/discover/register Tools.

This is an internal-API bridge, not a supported PluginContext SDK interface.
It assumes Hermes initialized a trusted, unmodified module cache: normal
model_tools initialization discovers built-ins before plugins. Other entry
paths may load plugins earlier; missing/loading modules remain unavailable.
The module reference is independent of the selected Registry entry, but is
not code-integrity attestation against arbitrary same-process monkeypatching.
"""

from dataclasses import dataclass
from hashlib import sha256
import re
import sys
from types import CodeType, FunctionType, MappingProxyType, ModuleType

from .terminal_identity import (
    ScopedToolRegistration, TerminalIdentityObservation, observe_terminal_identity,
)


BUILTIN_SPECS = MappingProxyType({
    "terminal": ("terminal", "tools.terminal_tool", "_handle_terminal"),
    "read_file": ("file", "tools.file_tools", "_handle_read_file"),
})


@dataclass(frozen=True, repr=False)
class BuiltinIdentityObservation:
    """Bounded builtin lookup, not final dispatch or source-byte attestation."""

    matches_at_lookup: bool
    reason: str
    tool_name: str | None = None
    toolset: str | None = None
    scope: str | None = None


def observe_loaded_builtin_identity(tool_name):
    """Inspect terminal/read_file independently of the selected entry.

    No imports, discovery or Handler execution. The current-scope entry must
    match its loaded builtin module, expected toolset and synchronous Handler.
    Existing terminal observation remains a separate compatibility boundary.
    """
    try:
        if type(tool_name) is not str or tool_name not in BUILTIN_SPECS:
            return BuiltinIdentityObservation(False, "unsupported_builtin")
        toolset, module_name, handler_name = BUILTIN_SPECS[tool_name]
        registry_ns = _loaded_namespace("tools.registry")
        tool_ns = _loaded_namespace(module_name)
        if registry_ns is None or tool_ns is None:
            return BuiltinIdentityObservation(False, "hermes_modules_unavailable")
        registry_type, entry_type = registry_ns.get("ToolRegistry"), registry_ns.get("ToolEntry")
        registry = registry_ns.get("registry")
        reference = tool_ns.get(handler_name)
        if (not isinstance(registry_type, type) or type(registry) is not registry_type
                or not isinstance(entry_type, type) or type(reference) is not FunctionType
                or reference.__globals__ is not tool_ns or tool_ns.get("registry") is not registry):
            return BuiltinIdentityObservation(False, "reference_unavailable")
        with registry._lock:
            scope = registry.current_scope_key()
            entry = registry.get_entry(tool_name, scope=scope)
            if (type(scope) is not str or not scope.strip() or type(entry) is not entry_type
                    or type(entry.name) is not str or entry.name != tool_name
                    or type(entry.toolset) is not str or entry.toolset != toolset
                    or entry.handler is not reference or entry.is_async is not False):
                return BuiltinIdentityObservation(False, "registration_mismatch")
            scope.encode("utf-8")
            return BuiltinIdentityObservation(True, "matched_at_lookup", tool_name, toolset, scope)
    except Exception:
        return BuiltinIdentityObservation(False, "registry_read_failed")


def _loaded_namespace(name):
    """Inspect the module cache without invoking import or module __getattr__."""
    module = sys.modules.get(name)
    if type(module) is not ModuleType:
        return None
    namespace = vars(module)
    spec = namespace.get("__spec__")
    if spec is not None and getattr(spec, "_initializing", False):
        return None
    return namespace


def observe_loaded_terminal_identity() -> TerminalIdentityObservation:
    """Observe current-scope terminal registration using only loaded Hermes.

    The independent reference is tools.terminal_tool._handle_terminal, never
    entry.handler. Its defining globals and Registry alias must match the
    loaded module objects. Neither check certifies the installed source bytes.
    The short Registry RLock covers scope/entry reads and field copying only;
    get_entry keeps overlay/global fallback semantics. No live entry escapes.
    Subsequent replacement/mutation/scope changes can change actual dispatch.
    No Hook, request generation, transport or execution policy is connected.
    """
    try:
        registry_ns = _loaded_namespace("tools.registry")
        terminal_ns = _loaded_namespace("tools.terminal_tool")
        if registry_ns is None or terminal_ns is None:
            return TerminalIdentityObservation(False, "hermes_modules_unavailable")
        registry = registry_ns.get("registry")
        registry_type = registry_ns.get("ToolRegistry")
        entry_type = registry_ns.get("ToolEntry")
        if (not isinstance(registry_type, type) or type(registry) is not registry_type
                or not isinstance(entry_type, type)):
            return TerminalIdentityObservation(False, "registry_unavailable")
        reference = terminal_ns.get("_handle_terminal")
        if (type(reference) is not FunctionType or reference.__globals__ is not terminal_ns
                or terminal_ns.get("registry") is not registry):
            return TerminalIdentityObservation(False, "reference_handler_unavailable")
        if not callable(registry.current_scope_key) or not callable(registry.get_entry):
            return TerminalIdentityObservation(False, "registry_unavailable")
        with registry._lock:
            scope = registry.current_scope_key()

            def lookup_entry(name, *, scope):
                entry = registry.get_entry(name, scope=scope)
                if entry is None:
                    return None
                if type(entry) is not entry_type:
                    raise TypeError("invalid registration")
                return ScopedToolRegistration(scope, entry.name, entry.toolset, entry.handler)

            return observe_terminal_identity(
                lookup_entry=lookup_entry, scope=scope, reference_handler=reference,
            )
    except Exception:
        return TerminalIdentityObservation(False, "registry_read_failed")


@dataclass(frozen=True, repr=False)
class MCPIdentityObservation:
    """Local native-MCP identity snapshot, not a Guard contract or Decision.

    Names are separate and verbatim. Failure exposes no partial identity.
    A match does not attest source bytes, remote endpoints, accounts, or the
    historical factory invocation against arbitrary in-process code mutation.
    """

    matches_at_lookup: bool
    reason: str
    registry_name: str | None = None
    server_name: str | None = None
    original_tool_name: str | None = None
    scope: str | None = None

    @property
    def dispatch_identity_guaranteed(self) -> bool:
        return False


def _mcp_text(value):
    if type(value) is not str or not value.strip():
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _mcp_handler_names(handler, handlers_ns):
    """Inspect the loaded factory's direct code constant; never call it."""
    factory = handlers_ns.get("_make_tool_handler")
    if (type(factory) is not FunctionType or factory.__globals__ is not handlers_ns
            or type(handler) is not FunctionType or handler.__globals__ is not handlers_ns):
        return None
    codes = [code for code in factory.__code__.co_consts
             if type(code) is CodeType and code.co_name == "_handler"]
    if len(codes) != 1 or handler.__code__ is not codes[0]:
        return None
    cells = dict(zip(handler.__code__.co_freevars, handler.__closure__ or ()))
    # Read only identity cells, not transport/configuration state.
    server = cells["server_name"].cell_contents
    tool = cells["tool_name"].cell_contents
    if (cells["native_images"].cell_contents is not True
            or not _mcp_text(server) or not _mcp_text(tool)):
        return None
    return server, tool


def _mcp_registry_name(server, tool):
    """Pure forward check of the inspected Hermes naming rule; no reverse parse.

    tools/mcp_tool_schema.py: mcp_prefixed_tool_name normalizes components and
    clamps to 64 chars with an 8-hex SHA-256 suffix. Do not call that helper:
    it mutates a warning ledger for long names. This internal rule is version
    dependent; changes in Hermes require a fresh compatibility review.
    """
    full = "mcp__" + re.sub(r"[^A-Za-z0-9_]", "_", server)
    full += "__" + re.sub(r"[^A-Za-z0-9_]", "_", tool)
    if len(full) <= 64:
        return full
    return full[:55] + "_" + sha256(full.encode("utf-8")).hexdigest()[:8]


def observe_registered_mcp_identity(registry_name) -> MCPIdentityObservation:
    """Observe a current-scope native MCP entry using loaded modules only.

    No imports/discovery, configuration reads, factory/handler calls, or I/O.
    Utility handlers and unknown factory shapes are deliberately unsupported.
    get_entry preserves Hermes overlay/global fallback; the returned scope is
    the query scope, not an inferred connection owner or globally unique ID.
    Registry and MCP locks are never nested. Rechecks detect observed changes,
    but cannot pin dispatch or exclude concurrent ABA changes after snapshots.
    """
    try:
        if not _mcp_text(registry_name):
            return MCPIdentityObservation(False, "invalid_registry_name")
        registry_ns = _loaded_namespace("tools.registry")
        core_ns = _loaded_namespace("tools.mcp_tool")
        registration_ns = _loaded_namespace("tools.mcp_tool_registration")
        handlers_ns = _loaded_namespace("tools.mcp_tool_handlers")
        if any(ns is None for ns in (registry_ns, core_ns, registration_ns, handlers_ns)):
            return MCPIdentityObservation(False, "hermes_modules_unavailable")
        handlers_module = registration_ns.get("_handlers")
        if type(handlers_module) is not ModuleType or vars(handlers_module) is not handlers_ns:
            return MCPIdentityObservation(False, "registration_unavailable")
        registry = registry_ns.get("registry")
        registry_type = registry_ns.get("ToolRegistry")
        entry_type = registry_ns.get("ToolEntry")
        if (not isinstance(registry_type, type) or type(registry) is not registry_type
                or not isinstance(entry_type, type)
                or not callable(registry.current_scope_key) or not callable(registry.get_entry)):
            return MCPIdentityObservation(False, "registry_unavailable")
        with registry._lock:
            scope = registry.current_scope_key()
            if not _mcp_text(scope):
                return MCPIdentityObservation(False, "invalid_scope")
            entry = registry.get_entry(registry_name, scope=scope)
            if entry is None:
                return MCPIdentityObservation(False, "not_registered")
            if (type(entry) is not entry_type or type(entry.name) is not str
                    or entry.name != registry_name or not _mcp_text(entry.toolset)
                    or entry.is_async is not False):
                return MCPIdentityObservation(False, "invalid_registration")
            toolset, handler = entry.toolset, entry.handler
        with core_ns["_lock"]:
            mapping = core_ns.get("_mcp_tool_server_names")
            if type(mapping) is not dict:
                return MCPIdentityObservation(False, "mapping_unavailable")
            server = mapping.get(registry_name)
        if not _mcp_text(server):
            return MCPIdentityObservation(False, "server_mapping_missing")
        if toolset != "mcp-" + server:
            return MCPIdentityObservation(False, "toolset_mismatch")
        names = _mcp_handler_names(handler, handlers_ns)
        if names is None:
            return MCPIdentityObservation(False, "handler_mismatch")
        handler_server, original_tool = names
        if handler_server != server:
            return MCPIdentityObservation(False, "handler_server_mismatch")
        if _mcp_registry_name(server, original_tool) != registry_name:
            return MCPIdentityObservation(False, "registry_name_mismatch")
        with registry._lock:
            if registry.current_scope_key() != scope:
                return MCPIdentityObservation(False, "scope_changed")
            current = registry.get_entry(registry_name, scope=scope)
            if (current is not entry or current.name != registry_name
                    or current.toolset != toolset or current.handler is not handler
                    or current.is_async is not False):
                return MCPIdentityObservation(False, "registration_changed")
        with core_ns["_lock"]:
            if (core_ns.get("_mcp_tool_server_names") is not mapping
                    or mapping.get(registry_name) != server):
                return MCPIdentityObservation(False, "mapping_changed")
        return MCPIdentityObservation(
            True, "matched_at_lookup", registry_name, server, original_tool, scope,
        )
    except Exception:
        return MCPIdentityObservation(False, "identity_read_failed")
