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
import json
import re
import sys
import threading
from types import CodeType, FunctionType, MappingProxyType, ModuleType

from .request import RequestError, _json_value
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
    is_async: bool = False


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
            # 2026-11-11: this Adapter's own execution gate around the
            # reference Handler (builtin_handler_gate) is the same registration; any other wrapper is not.
            if (type(scope) is not str or not scope.strip() or type(entry) is not entry_type
                    or type(entry.name) is not str or entry.name != tool_name
                    or type(entry.toolset) is not str or entry.toolset != toolset
                    or (entry.handler is not reference and _probe_original(entry.handler) is not reference)
                    or entry.is_async is not False):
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
    """Inspect the loaded factory's direct code constant; never call it.

    A HandlerProbe installed by THIS module (guard loop, 2026-11-03) is looked
    through to the handler it wraps, which must pass the same checks as an
    unwrapped handler: the probe must be the exact type defined here and the
    one this module recorded for that original. Nothing else is unwrapped.
    """
    original = _probe_original(handler)
    if original is not None:
        handler = original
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


# -- execution probe (guard loop, 2026-11-03) -> execution gate (2026-11-07) ---
#
# Hermes gives no Handler-entry signal: post_tool_call's status is derived from
# the result text, execution middleware may short-circuit, and registry.dispatch
# turns Handler exceptions into error JSON. The only point where "this Handler
# was entered / left" is observable without changing Hermes is the registry
# entry's handler itself. A HandlerProbe replaces entry.handler of a native-MCP
# entry. Which call it serves is read from Hermes' own approval observability
# ContextVars (tools.approval_context), which model_tools._execute_tool binds
# around the dispatch.
#
# 2026-11-07 (X1/X1_B): the probe is no longer observation-only. Hermes'
# pre_tool_call dispatch fails OPEN when the dispatcher itself raises
# (model_tools._pre_dispatch_guards, agent/tool_executor._pre_tool_block):
# the Adapter's block is then never consulted and the Handler runs. The probe
# therefore asks the execution gate (set_execution_gate: guard loop's
# LinkTable.authorize_entry) BEFORE calling the original: only a call holding
# a one-time permit -- issued by this Adapter's PRE Hook after a verified
# ALLOW/CONTINUE, bound to the exact (session_id, call_id), THIS wrapper (the
# verified registry entry), the evaluated arguments and the session's
# continuity -- calls the original, exactly once, with the checked arguments.
# Anything else raises ExecutionNotPermitted WITHOUT calling the original
# (registry.dispatch turns it into Hermes' ordinary tool error). The probe
# never decides policy, never retries and never runs a Tool on another path.
# Without a gate (unloaded, or never configured) it refuses.
# Every native-MCP entry of the current scope is wrapped when the loop is
# registered and again on every PRE / POST Hook (guard_registered_mcp_entries),
# so a Tool whose Hook was skipped or ignored is still gated. The final Host
# dispatch contract also refuses entries (re)registered since the last sweep.

_PROBE_LOCK = threading.Lock()
_PROBES = {}          # id(original) -> (probe, entry); strong refs keep ids stable
_PROBE_SINKS = ()     # callables(kind, ids, registry_name); set by the guard loop
_ASYNC_PREPARE = None  # memory-only call/coroutine association; never consumes a permit
_GATE = None          # callable(ids, probe, args) -> (call_args, None) | (None, reason)
_GATE_STATS = {"wrapped": 0, "removed_detected": 0, "pruned": 0, "refused": 0}
_MAX_REASON = 64
#: an argument object larger than a whole PRE request (pre_intake._MAX_REQUEST_BYTES) can never
#: equal the arguments a permit was issued for
MAX_ARGUMENT_BYTES = 256 * 1024


def canonical_arguments(value):
    """(detached copy, canonical bytes) of a Tool argument object, or None (2026-11-07).

    Only exact JSON types (request._json_value: dict with str keys, list, str, int, finite
    float, bool, None; no tuples, subclasses, NaN or cycles) are supported. The copy is
    rebuilt from the encoding, so what was checked is what the original receives; key order
    is kept in the copy and sorted in the canonical bytes. Nothing is stringified or coerced:
    1, 1.0 and true stay different. The input is never modified.
    """
    if type(value) is not dict:
        return None
    try:
        _json_value(value, set())
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(raw) > MAX_ARGUMENT_BYTES:
            return None
        copy = json.loads(raw)
        canonical = json.dumps(copy, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
                               sort_keys=True).encode("utf-8")
    except (RequestError, TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        return None
    if type(copy) is not dict:
        return None
    return copy, canonical


class ExecutionNotPermitted(Exception):
    """Raised by a gated Handler INSTEAD of calling the original (2026-11-07).

    The message carries a reason code only: no arguments, ids, result or token.
    """

    def __init__(self, reason):
        reason = reason if type(reason) is str and reason and len(reason) <= _MAX_REASON else "REFUSED"
        self.reason = reason
        super().__init__(f"CTRL+AI execution gate: Handler not entered ({reason})")


def set_execution_gate(gate):
    """Install the authority every probe consults (the guard loop's LinkTable)."""
    global _GATE
    with _PROBE_LOCK:
        _GATE = gate


def clear_execution_gate(gate):
    """Remove `gate` if it is still the installed one; probes then refuse."""
    global _GATE
    with _PROBE_LOCK:
        if _GATE is gate:
            _GATE = None


def gate_stats():
    with _PROBE_LOCK:
        return dict(_GATE_STATS)


def set_async_call_preparer(preparer):
    global _ASYNC_PREPARE
    with _PROBE_LOCK:
        _ASYNC_PREPARE = preparer


def clear_async_call_preparer(preparer):
    global _ASYNC_PREPARE
    with _PROBE_LOCK:
        if _ASYNC_PREPARE == preparer:
            _ASYNC_PREPARE = None


class HandlerProbe:
    """Execution gate + observation wrapper of one registered MCP handler (see above)."""

    __slots__ = ("original", "registry_name", "is_async", "__signature__")

    def __init__(self, original, registry_name, *, is_async=False):
        import inspect
        self.original = original
        self.registry_name = registry_name
        self.is_async = bool(is_async)
        try:
            # registry._kwargs_accepted_by() inspects the handler's signature:
            # present the original's so Hermes passes exactly the same kwargs.
            self.__signature__ = inspect.signature(original)
        except (TypeError, ValueError):
            self.__signature__ = None

    def __repr__(self):
        return "<CTRL+AI HandlerProbe>"

    def _refuse(self, ids, reason):
        with _PROBE_LOCK:
            _GATE_STATS["refused"] += 1
        _emit_probe("refused", ids, self.registry_name)
        raise ExecutionNotPermitted(reason)

    def _authorize(self, ids, args):
        """The checked (detached) arguments to call the original with, or raise -- the
        original is NOT called. The gate consumes the call's one-time permit.

        A wrapper other code puts around this probe is wrapped again by the next sweep; the
        MCP identity check never looks through a foreign wrapper, so no permit is issued for
        such an entry and the probes refuse (fail closed)."""
        gate = _GATE
        reason, call_args = "GATE_UNAVAILABLE", None
        if gate is not None:
            try:
                call_args, reason = gate(ids, self, args)
            except Exception:
                call_args, reason = None, "GATE_CHECK_FAILED"
        if reason is not None or type(call_args) is not dict:
            self._refuse(ids, reason if reason is not None else "GATE_CHECK_FAILED")
        return call_args

    def __call__(self, args, **kwargs):
        ids = current_call_ids()
        call_args = self._authorize(ids, args)      # sync for both shapes: no coroutine on refusal
        if self.is_async:
            return self._acall(ids, call_args, kwargs)
        _emit_probe("enter", ids, self.registry_name)
        try:
            result = self.original(call_args, **kwargs)
        except BaseException:
            _emit_probe("raise", ids, self.registry_name)
            raise
        _emit_probe("return", ids, self.registry_name)
        return result

    async def _acall(self, ids, args, kwargs):
        _emit_probe("enter", ids, self.registry_name)
        try:
            result = await self.original(args, **kwargs)
        except BaseException:
            _emit_probe("raise", ids, self.registry_name)
            raise
        _emit_probe("return", ids, self.registry_name)
        return result


class AsyncBuiltinProbe(HandlerProbe):
    """Only verified async built-ins defer consumption until actual coroutine entry.

    Preparation captures an execution witness, not an approval or another permit.
    The ordinary sync/MCP HandlerProbe call path stays unchanged.
    """
    __slots__ = ()

    def __call__(self, args, **kwargs):
        context = (threading.get_ident(), current_call_ids(), async_builtin_target(self))
        coroutine = self._start(args, kwargs, context)
        preparer = _ASYNC_PREPARE
        if preparer is not None:
            try:
                preparer(context[1], self, args, context, coroutine)
            except BaseException:
                coroutine.close()
                raise
        return coroutine

    def entry_refusal(self, ids, context, binding, *, handoff=None):
        """Called by LinkTable under its consumption lock; no user code is invoked."""
        if (type(context) is not tuple or len(context) != 3
                or context[1] != ids or current_call_ids() != ids
                or (context[0] != threading.get_ident() if handoff is None else
                    context[0] != handoff.parent.ident or handoff.worker is not threading.current_thread())):
            return "ASYNC_CONTEXT_MISMATCH"
        if binding is None or not binding[0].execution_active(binding[1], handoff):
            return "ASYNC_TARGET_CHANGED"
        current, before = async_builtin_target(self), context[2]
        if (current is None or before is None or current[0] != before[0]
                or current[2] is not self or self.is_async is not True
                or any(now is not old for now, old in zip(current[1:], before[1:]))):
            return "ASYNC_TARGET_CHANGED"
        return None

    async def _start(self, args, kwargs, context):
        ids, gate = context[1], _GATE
        call_args, reason = None, "GATE_UNAVAILABLE"
        if gate is not None:
            try:
                call_args, reason = gate(ids, self, args, async_context=context)
            except Exception:
                call_args, reason = None, "GATE_CHECK_FAILED"
        if reason is not None or type(call_args) is not dict:
            self._refuse(ids, reason or "GATE_CHECK_FAILED")
        _emit_probe("enter", ids, self.registry_name)
        try:
            # A synchronous factory returning an awaitable is called only here too.
            result = await self.original(call_args, **kwargs)
        except BaseException:
            _emit_probe("raise", ids, self.registry_name)
            raise
        _emit_probe("return", ids, self.registry_name)
        return result


def _probe_original(handler):
    """The wrapped original iff `handler` is a probe THIS module installed."""
    if type(handler) not in (HandlerProbe, AsyncBuiltinProbe):
        return None
    original = handler.original
    held = _PROBES.get(id(original))
    if held is None or held[0] is not handler:
        return None
    return original


def current_call_ids():
    """(session_id, tool_call_id) bound by Hermes for the running dispatch, or None."""
    try:
        from contextvars import ContextVar
        namespace = _loaded_namespace("tools.approval_context")
        if namespace is None:
            return None
        session_var = namespace.get("_approval_session_id")
        call_var = namespace.get("_approval_tool_call_id")
        if type(session_var) is not ContextVar or type(call_var) is not ContextVar:
            return None
        session_id, call_id = session_var.get(), call_var.get()
        if not _mcp_text(session_id) or not _mcp_text(call_id):
            return None
        return session_id, call_id
    except Exception:
        return None


def _emit_probe(kind, ids, registry_name):
    for sink in _PROBE_SINKS:
        try:
            sink(kind, ids, registry_name)
        except Exception:
            pass        # observation never changes the Handler's outcome


def add_probe_sink(sink):
    global _PROBE_SINKS
    with _PROBE_LOCK:
        if sink not in _PROBE_SINKS:
            _PROBE_SINKS = _PROBE_SINKS + (sink,)


def remove_probe_sink(sink):
    global _PROBE_SINKS
    with _PROBE_LOCK:
        _PROBE_SINKS = tuple(s for s in _PROBE_SINKS if s is not sink)


def handler_gate(identity):
    """The HandlerProbe wrapping the entry `identity` (a matched MCPIdentityObservation)
    names -- installed now if needed -- or None. Idempotent.

    Under the Registry lock: same scope, same entry name, sync handler, and the
    handler (or the probe already wrapping it) must still be the factory closure
    for the same server / original tool. Any doubt -> None, nothing changed.
    The returned object is what a permit is bound to (2026-11-07): a later
    re-registration installs a NEW entry (and probe), which no permit names.
    """
    try:
        if (type(identity) is not MCPIdentityObservation or identity.matches_at_lookup is not True):
            return None
        registry_ns = _loaded_namespace("tools.registry")
        handlers_ns = _loaded_namespace("tools.mcp_tool_handlers")
        if registry_ns is None or handlers_ns is None:
            return None
        registry = registry_ns.get("registry")
        entry_type = registry_ns.get("ToolEntry")
        registry_type = registry_ns.get("ToolRegistry")
        if (not isinstance(registry_type, type) or type(registry) is not registry_type
                or not isinstance(entry_type, type)):
            return None
        with registry._lock:
            if registry.current_scope_key() != identity.scope:
                return None
            entry = registry.get_entry(identity.registry_name, scope=identity.scope)
            if (type(entry) is not entry_type or entry.name != identity.registry_name
                    or entry.is_async is not False):
                return None
            handler = entry.handler
            if _mcp_handler_names(handler, handlers_ns) != (identity.server_name,
                                                            identity.original_tool_name):
                return None
            if _probe_original(handler) is not None:
                return handler                     # already ours: never wrap twice
            return _wrap(entry, handler)
    except Exception:
        return None


def mcp_approval_target(registry_name):
    """Snapshot a verified native MCP identity, entry, probe and original for approval.

    Reuse the ordinary identity/gate checks; keep entry identity as well so a
    replacement that reuses the same probe cannot inherit a pending approval.
    Registry/MCP locks are never nested. These remain point-in-time checks,
    not protection against a replacement after the last check or an ABA race.
    """
    try:
        identity = observe_registered_mcp_identity(registry_name)
        gate = handler_gate(identity)
        if gate is None:
            return None
        namespace = _loaded_namespace("tools.registry")
        registry = namespace["registry"]
        with registry._lock:
            if registry.current_scope_key() != identity.scope:
                return None
            entry = registry.get_entry(registry_name, scope=identity.scope)
            original = _probe_original(gate)
            if (type(entry) is not namespace["ToolEntry"] or entry.handler is not gate
                    or original is None):
                return None
        if observe_registered_mcp_identity(registry_name) != identity:
            return None
        return identity, entry, gate, original
    except Exception:
        return None


#: 2026-11-12 (product): Tools Hermes runs INSIDE the agent loop or through a provider object, never
#: through the Registry Handler this module gates (agent/inline_tool_executors.INLINE_TOOL_EXECUTORS,
#: model_tools._AGENT_LOOP_TOOLS, agent/agent_runtime_helpers.AGENT_RUNTIME_POST_HOOK_TOOL_NAMES of
#: Hermes d923a5eb). A probe on their Registry entry would not stop them, so they are never treated
#: as controllable built-ins (their PRE is not sent; guard_control blocks them as before). The loaded
#: Hermes tables are read too (no import) and only ADD names.
AGENT_RUNTIME_TOOL_NAMES = frozenset({
    "todo_list", "message_agent", "session_search", "memory", "clarify", "read_terminal",
    "desktop_preview", "drive_preview", "annotate_preview", "read_window_below", "gui_tour",
    "set_theme", "setup_beat", "manage_connections", "manage_catalog", "setup_mcp", "delegate_task",
})
_AGENT_RUNTIME_TABLES = (("agent.inline_tool_executors", "INLINE_TOOL_EXECUTORS"),
                         ("model_tools", "_AGENT_LOOP_TOOLS"),
                         ("agent.agent_runtime_helpers", "AGENT_RUNTIME_POST_HOOK_TOOL_NAMES"))
_BUILTIN_SHAPES = {}      # (scope, name) -> (toolset, is_async), pinned with the Handler
_BUILTIN_PINS = {}        # (scope, tool name) -> the Handler first verified for it (strong refs)
_BUILTIN_PIN_LOCK = threading.Lock()
_BUILTIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def agent_runtime_tool_names():
    """AGENT_RUNTIME_TOOL_NAMES plus whatever the loaded Hermes tables name (never imports)."""
    names = set(AGENT_RUNTIME_TOOL_NAMES)
    for module_name, attr in _AGENT_RUNTIME_TABLES:
        try:
            namespace = _loaded_namespace(module_name)
            value = namespace.get(attr) if namespace is not None else None
            if isinstance(value, (dict, set, frozenset, tuple, list)):
                names.update(name for name in value if type(name) is str)
        except Exception:
            continue
    return frozenset(names)


def _registry_parts(registry_ns):
    if registry_ns is None:
        return None
    registry, registry_type = registry_ns.get("registry"), registry_ns.get("ToolRegistry")
    entry_type = registry_ns.get("ToolEntry")
    if (not isinstance(registry_type, type) or type(registry) is not registry_type
            or not isinstance(entry_type, type)):
        return None
    return registry, entry_type


def _tools_package_dir(registry_ns):
    import os
    path = registry_ns.get("__file__")
    if type(path) is not str or not path:
        return None
    return os.path.dirname(os.path.realpath(path))


def _builtin_reference_of(name, entry, registry, entry_type, registry_ns, runtime_names, *, is_async=False):
    """The verified built-in Handler of `entry` (the function itself, never this module's probe), or a
    reason string. Caller holds the Registry lock. Generic for EVERY Registry-dispatched Hermes
    built-in (2026-11-12), not a fixed list:

    - the name is not a native-MCP name (`mcp__...`) and not an agent-loop / provider Tool;
    - the entry is this Registry's ToolEntry with the requested exact sync/async shape
      and a non-MCP toolset; async is selected only by the Registry-aware interface;
    - the Handler (or the original inside this module's probe) is a plain function whose defining
      module is a LOADED `tools.*` module of the SAME Hermes source directory as tools.registry,
      whose globals are that module's namespace and whose `registry` is this Registry -- a plugin or
      any other module's callable is not a built-in;
    - names in BUILTIN_SPECS must additionally be the spec'd module function (stricter, unchanged).
    Model input never reaches this decision: only the Registry name the Hook was called for."""
    import os
    if type(name) is not str or not _BUILTIN_NAME.fullmatch(name) or name.startswith("mcp__"):
        return "unsupported_name"
    if name in runtime_names:
        return "agent_runtime_tool"
    if (type(entry) is not entry_type or entry.name != name or type(entry.toolset) is not str
            or not entry.toolset or entry.toolset.startswith("mcp-") or entry.is_async is not is_async
            or (is_async and name in BUILTIN_SPECS)):
        return "registration_mismatch"
    handler = entry.handler
    original = _probe_original(handler)
    if original is not None:
        probe_type = AsyncBuiltinProbe if is_async else HandlerProbe
        if type(handler) is not probe_type or handler.is_async is not is_async:
            return "registration_mismatch"
    reference = original if original is not None else handler
    if type(reference) is not FunctionType:
        return "handler_not_a_function"
    module_name = reference.__module__
    if type(module_name) is not str or not module_name.startswith("tools.") or module_name == "tools.registry":
        return "handler_not_a_builtin_module"
    tool_ns = _loaded_namespace(module_name)
    tools_dir = _tools_package_dir(registry_ns)
    module_path = tool_ns.get("__file__") if tool_ns is not None else None
    if (tool_ns is None or reference.__globals__ is not tool_ns or tool_ns.get("registry") is not registry
            or tools_dir is None or type(module_path) is not str
            or not os.path.realpath(module_path).startswith(tools_dir + os.sep)):
        return "handler_not_a_builtin_module"
    spec = BUILTIN_SPECS.get(name)
    if spec is not None and (entry.toolset != spec[0] or module_name != spec[1]
                             or tool_ns.get(spec[2]) is not reference):
        return "registration_mismatch"
    return reference


def _pin(scope, name, reference, *, shape):
    """Pin the Handler, toolset and exact execution shape at first sight in this scope.
    Later changes are refused; unloading clears the pin with the installed probes."""
    with _BUILTIN_PIN_LOCK:
        held = _BUILTIN_PINS.get((scope, name))
        if held is None:
            _BUILTIN_PINS[(scope, name)] = reference
            _BUILTIN_SHAPES[(scope, name)] = shape
            return True
        return held is reference and _BUILTIN_SHAPES.get((scope, name)) == shape


def _observe_builtin_identity(tool_name, *, is_async=False):
    """Generic built-in identity (2026-11-12): matched only for a Registry-dispatched Hermes built-in
    whose current-scope Handler passes `_builtin_reference_of` and is the Handler pinned for that name.
    No import, discovery or Handler execution."""
    try:
        registry_ns = _loaded_namespace("tools.registry")
        parts = _registry_parts(registry_ns)
        if parts is None:
            return BuiltinIdentityObservation(False, "hermes_modules_unavailable")
        registry, entry_type = parts
        runtime_names = agent_runtime_tool_names()
        with registry._lock:
            scope = registry.current_scope_key()
            if type(scope) is not str or not scope.strip():
                return BuiltinIdentityObservation(False, "registration_mismatch")
            entry = registry.get_entry(tool_name, scope=scope) if type(tool_name) is str else None
            reference = _builtin_reference_of(tool_name, entry, registry, entry_type, registry_ns, runtime_names,
                                              is_async=is_async)
            if type(reference) is str:
                return BuiltinIdentityObservation(False, reference)
            if not _pin(scope, tool_name, reference, shape=(entry.toolset, entry.is_async)):
                return BuiltinIdentityObservation(False, "handler_changed")
            scope.encode("utf-8")
            return BuiltinIdentityObservation(True, "matched_at_lookup", tool_name, entry.toolset, scope, is_async)
    except Exception:
        return BuiltinIdentityObservation(False, "registry_read_failed")


def observe_builtin_identity(tool_name):
    """Existing synchronous-only identity interface, including strict builtin references."""
    return _observe_builtin_identity(tool_name)


def observe_registry_builtin_identity(tool_name):
    """Select a strict sync or async shape from the trusted Registry, never model arguments."""
    namespace = _loaded_namespace("tools.registry")
    parts = _registry_parts(namespace)
    if parts is None:
        return BuiltinIdentityObservation(False, "hermes_modules_unavailable")
    registry, entry_type = parts
    try:
        with registry._lock:
            entry = registry.get_entry(tool_name, scope=registry.current_scope_key()) if type(tool_name) is str else None
            is_async = type(entry) is entry_type and entry.is_async is True
        # The selected shape is revalidated under the observation's own lock.
        return (_observe_builtin_identity(tool_name, is_async=True) if is_async
                else observe_builtin_identity(tool_name))
    except Exception:
        return BuiltinIdentityObservation(False, "registry_read_failed")


def builtin_handler_gate(identity):
    """The HandlerProbe on the built-in entry `identity` (a matched BuiltinIdentityObservation)
    names -- installed now if needed -- or None. Idempotent.

    Under the Registry lock: same scope, same name and toolset, and the Handler (or this module's
    probe around it) is still the pinned built-in function. Any doubt -> None, nothing changed. The
    probe is the same execution gate as for MCP entries: only a call holding this Adapter's one-time
    permit calls the original."""
    try:
        if (type(identity) is not BuiltinIdentityObservation or identity.matches_at_lookup is not True
                or type(identity.is_async) is not bool):
            return None
        registry_ns = _loaded_namespace("tools.registry")
        parts = _registry_parts(registry_ns)
        if parts is None:
            return None
        registry, entry_type = parts
        runtime_names = agent_runtime_tool_names()
        with registry._lock:
            if registry.current_scope_key() != identity.scope:
                return None
            entry = registry.get_entry(identity.tool_name, scope=identity.scope)
            reference = _builtin_reference_of(identity.tool_name, entry, registry, entry_type, registry_ns,
                                              runtime_names, is_async=identity.is_async)
            if type(reference) is str or entry.toolset != identity.toolset:
                return None
            with _BUILTIN_PIN_LOCK:
                if (_BUILTIN_PINS.get((identity.scope, identity.tool_name)) is not reference
                        or _BUILTIN_SHAPES.get((identity.scope, identity.tool_name))
                        != (entry.toolset, entry.is_async)):
                    return None
            handler = entry.handler
            if _probe_original(handler) is reference:
                return handler                     # already ours: never wrap twice
            if handler is not reference:
                return None
            return _wrap(entry, handler, async_builtin=identity.is_async)
    except Exception:
        return None


def builtin_approval_target(tool_name):
    """Snapshot the verified Registry built-in identity, entry, probe and original.

    Reuse the ordinary identity/gate checks, including terminal/read_file's
    stricter references. An entry replacement reusing a probe is still a new
    approval target. These are point-in-time checks, not source attestation or
    protection against arbitrary same-process replacement after the last check.
    """
    try:
        identity = observe_registry_builtin_identity(tool_name)
        gate = builtin_handler_gate(identity)
        if gate is None:
            return None
        namespace = _loaded_namespace("tools.registry")
        registry = namespace["registry"]
        with registry._lock:
            if registry.current_scope_key() != identity.scope:
                return None
            entry = registry.get_entry(tool_name, scope=identity.scope)
            original = _probe_original(gate)
            if (type(entry) is not namespace["ToolEntry"] or entry.handler is not gate
                    or original is None or observe_registry_builtin_identity(tool_name) != identity):
                return None
            return identity, entry, gate, original
    except Exception:
        return None


def async_builtin_target(probe):
    """Read an already installed async probe; never reinstall a removed/stale probe."""
    if type(probe) is not AsyncBuiltinProbe or _GATE is None:
        return None
    namespace = _loaded_namespace("tools.registry")
    parts = _registry_parts(namespace)
    if parts is None:
        return None
    registry, entry_type = parts
    try:
        with registry._lock:
            entry = registry.get_entry(probe.registry_name, scope=registry.current_scope_key())
            if type(entry) is not entry_type or entry.handler is not probe or _probe_original(probe) is None:
                return None
            return builtin_approval_target(probe.registry_name)
    except Exception:
        return None


def guard_registered_builtin_entries(names=None, *, is_async=False):
    """Wrap the current-scope built-in entries this Adapter controls -- `names` (a set) or, when None,
    EVERY Registry-dispatched built-in of the selected exact `is_async` shape that passes
    `_builtin_reference_of` -- whose Handler is not yet this module's probe. The default
    remains synchronous. Returns the number wrapped now; never raises.

    A wrapped built-in can run only with this Adapter's one-time permit, so a dispatch that skips
    the Hook (another plugin, Hermes code calling the Registry directly) is refused, not run. An entry
    whose Handler fails the check is NOT wrapped here and no PRE identity matches it, so the Hook
    blocks it (no permit is ever issued)."""
    try:
        registry_ns = _loaded_namespace("tools.registry")
        parts = _registry_parts(registry_ns)
        if parts is None:
            return 0
        registry, entry_type = parts
        runtime_names = agent_runtime_tool_names()
        wrapped = 0
        with registry._lock:
            scope = registry.current_scope_key()
            if names is None:
                candidates = [(getattr(entry, "name", None), entry) for entry in registry.get_all_entries()]
            else:
                candidates = [(name, registry.get_entry(name, scope=scope)) for name in sorted(
                    n for n in names if type(n) is str)]
            for name, entry in candidates:
                reference = _builtin_reference_of(name, entry, registry, entry_type, registry_ns, runtime_names,
                                                  is_async=is_async)
                if type(reference) is str or entry.handler is not reference:
                    continue
                if not _pin(scope, name, reference, shape=(entry.toolset, entry.is_async)):
                    continue
                _wrap(entry, reference, async_builtin=is_async)
                wrapped += 1
        return wrapped
    except Exception:
        return 0


def install_handler_probe(identity) -> bool:
    """Back-compat: True iff `handler_gate(identity)` returned a probe."""
    return handler_gate(identity) is not None


def _wrap(entry, handler, *, async_builtin=False):
    """Under the Registry lock: put a probe of THIS module around `handler` on `entry`."""
    with _PROBE_LOCK:
        held = _PROBES.get(id(handler))
        probe_type = AsyncBuiltinProbe if async_builtin else HandlerProbe
        if held is not None and type(held[0]) is probe_type and held[0].original is handler and held[1] is entry \
                and held[0].registry_name == entry.name:
            probe = held[0]
        else:
            probe = probe_type(handler, entry.name, is_async=entry.is_async is True)
        _PROBES[id(handler)] = (probe, entry)
        _GATE_STATS["wrapped"] += 1
    entry.handler = probe
    return probe


def guard_registered_mcp_entries():
    """Wrap every native-MCP entry (toolset "mcp-*") of the current scope view that is not
    already wrapped by this module; detect wrappers that were removed. Returns the number of
    entries wrapped now. Never raises (2026-11-07).

    Runs when the loop is registered and on every PRE / POST Hook. It does not verify MCP
    identity (the PRE Hook does, before any permit): an entry it cannot verify is still
    wrapped, so it can never run without a permit -- and no permit is ever issued for it.
    """
    try:
        registry_ns = _loaded_namespace("tools.registry")
        if registry_ns is None:
            return 0
        registry = registry_ns.get("registry")
        entry_type = registry_ns.get("ToolEntry")
        registry_type = registry_ns.get("ToolRegistry")
        if (not isinstance(registry_type, type) or type(registry) is not registry_type
                or not isinstance(entry_type, type)):
            return 0
        wrapped = 0
        with registry._lock:
            entries = registry.get_all_entries()
            current = {id(entry) for entry in entries}
            with _PROBE_LOCK:
                held = list(_PROBES.items())
            for key, (probe, entry) in held:
                if id(entry) not in current:
                    with _PROBE_LOCK:               # deregistered / replaced entry: forget it
                        if _PROBES.get(key, (None,))[0] is probe:
                            del _PROBES[key]
                            _GATE_STATS["pruned"] += 1
                elif entry.handler is not probe and _probe_original(entry.handler) is None:
                    with _PROBE_LOCK:
                        _GATE_STATS["removed_detected"] += 1
            for entry in entries:
                if (type(entry) is not entry_type or type(entry.toolset) is not str
                        or not entry.toolset.startswith("mcp-") or type(entry.name) is not str):
                    continue
                handler = entry.handler
                if _probe_original(handler) is not None or not callable(handler):
                    continue
                _wrap(entry, handler)
                wrapped += 1
        return wrapped
    except Exception:
        return 0


class _RegistryDispatchGuard:
    """Registration evidence only. Existing probes remain the sole Permit consumers.

    The Host calls this under its registry lock, before any Handler/coroutine call.
    Remember protected slots so changing their provenance cannot make them unguarded.
    """
    def __init__(self, namespace, builtin):
        self.namespace, self.registry, self.builtin = namespace, namespace["registry"], builtin
        self.controlled = set()
        for entry in self.registry.get_all_entries():
            self._controlled(entry.name, self.registry.current_scope_key(), entry)

    def _controlled(self, name, scope, entry):
        key = (scope, name)
        protected = key in self.controlled or (None, name) in self.controlled
        mcp = type(entry.toolset) is str and entry.toolset.startswith("mcp-")
        builtin = False
        if self.builtin is not None and (self.builtin[1] is None or name in self.builtin[1]):
            reference = _builtin_reference_of(name, entry, self.registry, self.namespace["ToolEntry"],
                self.namespace, agent_runtime_tool_names(), is_async=entry.is_async)
            builtin = type(reference) is not str
        if mcp or builtin:
            slot = None if self.registry._tools.get(name) is entry else scope
            self.controlled.add((slot, name))
            protected = True
        return protected

    def refuse(self, name, args):
        # None can never match an issued permit's gate. Reuse the existing atomic
        # refusal/revocation path so POST settles a known non-entry as NOT_EXECUTED.
        # The Host invokes this only AFTER releasing its registry mutation lock.
        gate = _GATE
        if gate is not None:
            gate(current_call_ids(), None, args)
        _emit_probe("refused", current_call_ids(), name)

    def validate(self, registry, name, scope, entry, handler, is_async):
        if registry is not self.registry or type(entry) is not self.namespace["ToolEntry"] or entry.name != name:
            return False
        if not self._controlled(name, scope, entry):
            return True  # unrelated Plugin tools retain native Hermes dispatch
        if scope != registry.current_scope_key() or entry.handler is not handler or entry.is_async is not is_async:
            return False
        with _PROBE_LOCK:
            original = _probe_original(handler)
            held = None if original is None else _PROBES.get(id(original))
            if (held is None or held[0] is not handler or held[1] is not entry
                    or handler.registry_name != name or handler.is_async is not is_async):
                return False
        if type(entry.toolset) is str and entry.toolset.startswith("mcp-"):
            return observe_registered_mcp_identity(name).matches_at_lookup is True
        if self.builtin is None or (self.builtin[1] is not None and name not in self.builtin[1]):
            return False
        reference = _builtin_reference_of(name, entry, registry, self.namespace["ToolEntry"],
            self.namespace, agent_runtime_tool_names(), is_async=is_async)
        return type(reference) is not str and reference is original


def install_registry_dispatch_guard(builtin=None):
    """Bind the actual Hermes registry; a missing Host contract is an installation error."""
    namespace = _loaded_namespace("tools.registry")
    parts = _registry_parts(namespace)
    if parts is None:
        raise RuntimeError("Hermes Registry dispatch contract unavailable")
    registry, _ = parts
    with registry._lock:
        authority = _RegistryDispatchGuard(namespace, builtin)
        registry.register_dispatch_guard(authority, authority.validate, authority.refuse)
    return lambda: registry.unregister_dispatch_guard(authority)


def uninstall_handler_probes():
    """Unload: put every original back where its probe still sits; forget all probes."""
    registry_ns = _loaded_namespace("tools.registry")
    registry = registry_ns.get("registry") if registry_ns is not None else None
    with _PROBE_LOCK:
        held = list(_PROBES.values())
        _PROBES.clear()
    with _BUILTIN_PIN_LOCK:
        _BUILTIN_PINS.clear()
        _BUILTIN_SHAPES.clear()
    restored = 0
    for probe, entry in held:
        try:
            lock = registry._lock if registry is not None else None
            if lock is not None:
                with lock:
                    if entry.handler is probe:
                        entry.handler = probe.original
                        restored += 1
            elif entry.handler is probe:
                entry.handler = probe.original
                restored += 1
        except Exception:
            pass
    return restored


def installed_probe_count():
    with _PROBE_LOCK:
        return len(_PROBES)
