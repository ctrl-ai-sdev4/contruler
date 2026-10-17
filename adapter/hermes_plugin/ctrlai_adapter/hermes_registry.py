"""Read already-loaded Hermes internals; never import/discover/register Tools.

This is an internal-API bridge, not a supported PluginContext SDK interface.
It assumes Hermes initialized a trusted, unmodified module cache: normal
model_tools initialization discovers built-ins before plugins. Other entry
paths may load plugins earlier; missing/loading modules remain unavailable.
The module reference is independent of the selected Registry entry, but is
not code-integrity attestation against arbitrary same-process monkeypatching.
"""

import sys
from types import FunctionType, ModuleType

from .terminal_identity import (
    ScopedToolRegistration, TerminalIdentityObservation, observe_terminal_identity,
)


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
