"""Agent-level ("inline") tool executors shared by the sequential and concurrent tool paths.

These tools need live ``AIAgent`` state (stores, callbacks, session DB) and therefore
bypass the tool registry. Each executor is ``fn(agent, args, ctx) -> result``; the
table replaces two hand-maintained if/elif chains (``invoke_tool`` and
``execute_tool_calls_sequential``) that had drifted apart. Tool modules are imported
lazily at call time so ``patch("tools.x.y")`` in tests keeps working.
"""

from __future__ import annotations

import json
import logging
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from threading import current_thread
from dataclasses import dataclass
from importlib import import_module
from typing import Any, Callable, Dict, Optional, Tuple

from tools.arg_coercion import coerce_tool_args


def tool_hook_ids(agent, effective_task_id: str, tool_call_id: Optional[str]) -> dict[str, str]:
    """Identity kwargs every tool hook/middleware call carries (all coerced to ``""``)."""
    return {
        "task_id": effective_task_id or "",
        "session_id": getattr(agent, "session_id", "") or "",
        "tool_call_id": tool_call_id or "",
        "turn_id": getattr(agent, "_current_turn_id", "") or "",
        "api_request_id": getattr(agent, "_current_api_request_id", "") or "",
    }


def emit_terminal_post_tool_call(
    agent,
    *,
    function_name: str,
    function_args: dict,
    result: Any,
    effective_task_id: str,
    tool_call_id: Optional[str],
    duration_ms: int = 0,
    status: Optional[str] = None,
    error_type: Optional[str] = None,
    error_message: Optional[str] = None,
    middleware_trace: Optional[list] = None,
    hook_ids_override: Optional[dict] = None,
) -> None:
    """Emit the one terminal ``post_tool_call`` hook for a tool_call_id (best-effort)."""
    call = _runtime_current.get()
    if (type(call) is RuntimeCall and call.active and call.host_entry is not None
            and hook_ids_override is None):
        ids = tool_hook_ids(agent, effective_task_id, tool_call_id)
        if (ids.get("session_id"), ids.get("tool_call_id")) == call.ids[1:3]:
            # The sequential publisher owns the frozen ID (and supplies its override).
            # A refused nested invoke, including a copied context, cannot settle its parent.
            logging.getLogger(__name__).debug("Ignoring nested terminal POST for active Host call")
            return
    try:
        from model_tools import _emit_post_tool_call_hook
        _emit_post_tool_call_hook(
            function_name=function_name,
            function_args=function_args,
            result=result,
            **(hook_ids_override or runtime_post_ids(function_name)
               or tool_hook_ids(agent, effective_task_id, tool_call_id)),
            duration_ms=duration_ms,
            status=status,
            error_type=error_type,
            error_message=error_message,
            middleware_trace=list(middleware_trace or []),
        )
    except Exception:
        pass


def apply_transform_tool_result(
    agent,
    *,
    function_name: str,
    function_args: dict,
    result: Any,
    effective_task_id: str,
    tool_call_id: Optional[str],
    duration_ms: int = 0,
) -> Any:
    """Apply ``transform_tool_result`` to an inline-dispatched tool's result.

    Registry tools get this inside ``handle_function_call``; inline executors never
    reach it, so the agent paths call the same helper (after the terminal
    ``post_tool_call``) to keep the hook's "every tool" contract. Fail-open."""
    try:
        from model_tools import _CallIds, _apply_transform_tool_result_hook
        return _apply_transform_tool_result_hook(
            function_name, function_args, result, duration_ms,
            _CallIds(**tool_hook_ids(agent, effective_task_id, tool_call_id)),
        )
    except Exception:
        return result


@dataclass
class InlineToolContext:
    """Per-call state an inline executor may need beyond its arguments."""

    effective_task_id: str
    tool_call_id: Optional[str] = None
    messages: Optional[list] = None


InlineToolExecutor = Callable[[Any, dict, InlineToolContext], Any]

# ``(kwarg, args_key)`` → ``args.get(key)``; ``(kwarg, args_key, default)`` → ``args.get(key, default)``.
_ArgSpec = tuple[Any, ...]


def _call_tool(module: str, func: str, args: dict, arg_specs: tuple[_ArgSpec, ...],
               *, _runtime_function=None, **fixed: Any) -> Any:
    """Import ``module.func`` lazily and call it with args mapped per ``arg_specs`` plus ``fixed``."""
    fn = _runtime_function if _runtime_function is not None else getattr(import_module(module), func)
    return fn(**{spec[0]: args.get(*spec[1:]) for spec in arg_specs}, **fixed)


def _tool(
    module: str, func: str, *arg_specs: _ArgSpec, **fixed: Callable[[Any, InlineToolContext], Any],
) -> InlineToolExecutor:
    """Executor calling ``module.func`` with mapped args plus ``fixed`` kwargs computed from ``(agent, ctx)``."""
    def _exec(agent, args: dict, ctx: InlineToolContext) -> Any:
        call = _runtime_current.get()
        if _runtime_required():
            if _host_helper_active(call, _exec, agent, args, ctx):
                return call.host_entry.caller(module, func, args, arg_specs,
                                             **{key: value(agent, ctx) for key, value in fixed.items()})
            if (type(call) is not RuntimeCall or call.raw is not _exec
                    or not call.valid() or call.invocation is None):
                raise RuntimeError("Runtime invocation missing or changed")
            invocation = call.invocation
            bound = dict(invocation.fixed)
            if bound.keys() != fixed.keys():
                raise RuntimeError("Runtime invocation dependencies do not match selected executor")
            return invocation.caller(module, func, args, arg_specs,
                                     _runtime_function=invocation.function, **bound)
        return _call_tool(module, func, args, arg_specs, **{k: f(agent, ctx) for k, f in fixed.items()})
    return _exec


def _callback_tool(module: str, func: str, callback_attr: str, *arg_specs: _ArgSpec) -> InlineToolExecutor:
    """Executor for a GUI-callback tool: mapped args plus ``callback=getattr(agent, callback_attr, None)``."""
    return _tool(module, func, *arg_specs, callback=lambda agent, ctx: getattr(agent, callback_attr, None))


def _bound_runtime_invocation(executor):
    """Only the selected executor may use the already authorized, frozen plan."""
    if not _runtime_required():
        return None
    call = _runtime_current.get()
    if (type(call) is not RuntimeCall or not call.valid() or call.raw is not executor
            or call.invocation is None):
        raise RuntimeError("Runtime resource invocation missing or changed")
    invocation = call.invocation
    # Do not expose a reusable route to a second raw invocation inside a callback.
    call.invocation = None
    return invocation


def _session_search(agent, args: dict, ctx: InlineToolContext) -> Any:
    invocation = _bound_runtime_invocation(_session_search)
    # Do not open a DB while preparing a guarded call. The plan owns an existing DB.
    session_db = dict(invocation.fixed)["db"] if invocation else agent._get_session_db_for_recall()
    if not session_db:
        from hermes_state import format_session_db_unavailable

        return json.dumps({"success": False, "error": format_session_db_unavailable()})
    caller = invocation.caller if invocation else _call_tool
    return caller(
        "tools.session_search_tool", "session_search", args,
        (
            ("query", "query", ""), ("role_filter", "role_filter"), ("limit", "limit", 3),
            ("session_id", "session_id"), ("around_message_id", "around_message_id"),
            ("window", "window", 5), ("sort", "sort"), ("profile", "profile"),
            ("detail", "detail", "adaptive"), ("after", "after"), ("before", "before"),
            ("exclude_session_ids", "exclude_session_ids"),
        ),
        **(dict(invocation.fixed) if invocation else
           {"db": session_db, "current_session_id": agent.session_id}),
        _runtime_function=invocation.function if invocation else None,
    )


def _memory(agent, args: dict, ctx: InlineToolContext) -> Any:
    invocation = _bound_runtime_invocation(_memory)
    caller = invocation.caller if invocation else _call_tool
    result = caller(
        "tools.memory_tool", "memory_tool", args,
        (
            ("action", "action"), ("target", "target"), ("content", "content"),
            ("old_text", "old_text"), ("new_text", "new_text"), ("operations", "operations"),
        ),
        **(dict(invocation.fixed) if invocation else {"store": agent._memory_store}),
        _runtime_function=invocation.function if invocation else None,
    )
    # Mirror built-in memory writes to external providers; gating lives in
    # MemoryManager.notify_memory_tool_write.
    if invocation is None and agent._memory_manager:
        agent._memory_manager.notify_memory_tool_write(
            result,
            args,
            build_metadata=lambda: agent._build_memory_write_metadata(
                task_id=ctx.effective_task_id,
                tool_call_id=ctx.tool_call_id,
            ),
        )
    return result


_read_preview = _callback_tool(
    "tools.read_preview_tool", "read_preview_tool", "read_preview_callback",
    ("start", "start"), ("count", "count"),
)


def _desktop_preview(agent, args: dict, ctx: InlineToolContext) -> Any:
    _require_host_entry("desktop_preview", _RUNTIME_REFERENCES["desktop_preview"][1], agent, args, ctx)
    # action=read needs the GUI callback (agent-level); open/close go through the
    # registry handler like any other tool.
    if (args.get("action") or "").strip() == "read":
        call = current_runtime_call("desktop_preview")
        helper = call.host_entry.helpers[0] if call is not None and call.host_entry is not None else _read_preview
        return helper(agent, args, ctx)
    from tools.preview_tool import _handle_preview

    return _handle_preview(args)


def _manage_connections(agent, args: dict, ctx: InlineToolContext) -> Any:
    _require_host_entry("manage_connections", _RUNTIME_REFERENCES["manage_connections"][1], agent, args, ctx)
    # The GUI callback lives on the agent; registry dispatch never forwards it.
    from tools.connectors import manage_connections
    from tools.connectors.gateway import config as gateway_config

    result = manage_connections(
        args, session_id=getattr(agent, "session_id", None), tool_call_id=ctx.tool_call_id,
        turn_id=getattr(agent, "_current_turn_id", None) or None,
        connection_callback=getattr(agent, "connection_callback", None),
        connectors_available=gateway_config.connectors_available,
        card_surface=getattr(agent, "platform", None) == "desktop",
    )
    _scope_in_connected_mcp_servers(agent, result)
    return result


def _scope_in_connected_mcp_servers(agent, result: Any) -> None:
    """Add the MCP servers this call connected to the agent's toolset selection.

    ``tool_describe``/``tool_call`` resolve names inside that selection, and it was fixed when the
    agent was built, so a server registered a moment ago is otherwise "not found" for the rest of
    the turn the result calls it available in. Only the selection changes; ``agent.tools`` does
    not, so the sent tool schema bytes stay the same."""
    enabled = getattr(agent, "enabled_toolsets", None)
    if enabled is None or "no_mcp" in enabled:  # None already means every toolset
        return
    try:
        targets = json.loads(result).get("targets") or []
    except (AttributeError, TypeError, ValueError):
        return
    connected = [str(t.get("name")) for t in targets if isinstance(t, dict)
                 and t.get("kind") == "mcp" and t.get("state") == "connected" and t.get("tools")]
    added = [name for name in connected if name not in enabled]
    if added:
        agent.enabled_toolsets = [*enabled, *added]


def _manage_catalog(agent, args: dict, ctx: InlineToolContext) -> Any:
    _require_host_entry("manage_catalog", _RUNTIME_REFERENCES["manage_catalog"][1], agent, args, ctx)
    # The card callback lives on the agent; only a desktop chat draws catalog rows.
    from tools.connectors.catalog_tool import manage_catalog

    return manage_catalog(
        args, session_id=getattr(agent, "session_id", None), tool_call_id=ctx.tool_call_id,
        connection_callback=getattr(agent, "connection_callback", None),
        card_surface=getattr(agent, "platform", None) == "desktop",
    )


def _setup_beat(agent, args: dict, ctx: InlineToolContext) -> Any:
    _require_host_entry("setup_beat", _RUNTIME_REFERENCES["setup_beat"][1], agent, args, ctx)
    # The run record lives on the session row and the card callback on the agent. A card the user wrote
    # past ends the turn as a new message does: setup_beat runs inline (never parallel), so its result is
    # kept and the loop stops before the next model call.
    from agent.interrupt_control import _REASON_NEW_MESSAGE
    from tools.setup_beat_tool import setup_beat_tool

    return setup_beat_tool(
        args, db=getattr(agent, "_session_db", None), session_id=getattr(agent, "session_id", None) or "",
        tool_call_id=ctx.tool_call_id or "", callback=getattr(agent, "setup_beat_callback", None),
        end_turn=lambda: agent.interrupt(tool_reason=_REASON_NEW_MESSAGE),
    )


def _setup_mcp_shim(agent, args: dict, ctx: InlineToolContext) -> Any:
    _require_host_entry("setup_mcp", _RUNTIME_REFERENCES["setup_mcp"][1], agent, args, ctx)
    # Replay shim for conversations whose cached prompt still names setup_mcp.
    # Not in _LEGACY_TOOL_ALIASES: inline tools bypass handle_function_call.
    call = current_runtime_call("setup_mcp")
    delegate = call.host_entry.helpers[0] if call is not None and call.host_entry is not None else _manage_connections
    return delegate(agent, {
        "action": args.get("action", "install"),
        "connectors": [{"name": args.get("server", ""), "mcp": True}],
    }, ctx)


# Order is the historical if/elif order of ``execute_tool_calls_sequential``.
_RAW_INLINE_TOOL_EXECUTORS: dict[str, InlineToolExecutor] = {
    "todo_list": _tool(
        "tools.todo_tool", "todo_tool", ("todos", "todos"), ("merge", "merge", False),
        store=lambda agent, ctx: agent._todo_store,
    ),
    # Bot Mode teammate DM is injected, not registered: only a canonical Bot
    # Chat session carries the schema, and the tool re-gates on the title.
    "message_agent": _tool(
        "tools.bot_mode_dm", "message_agent_tool", ("target", "target", ""), ("message", "message", ""),
        task_id=lambda agent, ctx: ctx.effective_task_id, agent=lambda agent, ctx: agent,
    ),
    "session_search": _session_search,
    "memory": _memory,
    "clarify": _tool(
        "tools.clarify_tool", "clarify_tool", ("questions", "questions"),
        callback=lambda agent, ctx: agent.clarify_callback,
    ),
    "read_terminal": _callback_tool(
        "tools.read_terminal_tool", "read_terminal_tool", "read_terminal_callback",
        ("start_line", "start_line"), ("count", "count"),
    ),
    "desktop_preview": _desktop_preview,
    "drive_preview": _callback_tool(
        "tools.drive_preview_tool", "drive_preview_tool", "drive_preview_callback",
        ("action", "action", ""), ("ref", "ref"), ("selector", "selector"), ("text", "text"),
        ("key", "key"), ("submit", "submit"), ("amount", "amount"), ("to", "to"), ("limit", "max"),
    ),
    "annotate_preview": _callback_tool(
        "tools.annotate_preview_tool", "annotate_preview_tool", "drive_preview_callback",
        ("action", "action", "add"), ("ref", "ref"), ("selector", "selector"), ("label", "label"),
    ),
    "read_window_below": _callback_tool(
        "tools.read_window_tool", "read_window_below_tool", "read_window_below_callback",
    ),
    "gui_tour": _callback_tool(
        "tools.tour_tool", "tour_tool", "tour_callback",
        ("action", "action", ""), ("surface", "surface"), ("selector", "selector"), ("title", "title"),
        ("text", "text"), ("side", "side"), ("steps", "steps"), ("step_index", "step_index"),
        ("preset", "preset"),
    ),
    "set_theme": _callback_tool(
        "tools.set_theme_tool", "set_theme_tool", "theme_callback",
        ("accent", "accent"), ("mode", "mode"), ("layout", "layout"), ("picker", "picker"),
    ),
    "setup_beat": _setup_beat,
    "manage_connections": _manage_connections,
    "manage_catalog": _manage_catalog,
    "setup_mcp": _setup_mcp_shim,
    "delegate_task": lambda agent, args, ctx: agent._dispatch_delegate_task(args),
}


def _coerced(name: str, executor: InlineToolExecutor) -> InlineToolExecutor:
    def _exec(agent, args: dict, ctx: InlineToolContext) -> Any:
        normalized = coerce_tool_args(name, args)
        if name in _RUNTIME_GATE_NAMES or _runtime_required():
            return _execute_runtime(name, executor, agent, normalized, ctx)
        return executor(agent, normalized, ctx)
    return _exec


INLINE_TOOL_EXECUTORS: dict[str, InlineToolExecutor] = {
    name: _coerced(name, executor) for name, executor in _RAW_INLINE_TOOL_EXECUTORS.items()
}


# Only wired tools enter this boundary. The executor references are Host-owned,
# captured when this module constructs its real table, not inferred from a name.
_RUNTIME_GATE_NAMES = frozenset({
    "todo_list", "clarify", "read_terminal", "read_window_below",
    "drive_preview", "annotate_preview", "gui_tour", "set_theme",
    "session_search", "memory",
    "desktop_preview", "setup_beat", "manage_connections", "manage_catalog", "setup_mcp",
})
_HOST_EXECUTOR_NAMES = frozenset({"desktop_preview", "setup_beat", "manage_connections", "manage_catalog", "setup_mcp"})
_RUNTIME_REFERENCES = {name: (INLINE_TOOL_EXECUTORS[name], _RAW_INLINE_TOOL_EXECUTORS[name])
                       for name in _RUNTIME_GATE_NAMES}
_RUNTIME_RESOURCE_MODULES = {
    "session_search": ("tools.session_search_tool", "hermes_state"),
    "memory": ("tools.memory_tool", "tools.memory_tool_store"),
}
_runtime_authority = None
_runtime_current = ContextVar("hermes_runtime_execution", default=None)
_RUNTIME_IDS = ("task_id", "session_id", "tool_call_id", "turn_id", "api_request_id")


def register_runtime_authority(authority):
    global _runtime_authority
    if _runtime_authority is not None and _runtime_authority is not authority:
        raise RuntimeError("Runtime execution authority already registered")
    _runtime_authority = authority


def unregister_runtime_authority(authority):
    global _runtime_authority
    if _runtime_authority is authority:
        _runtime_authority = None


def _runtime_required():
    from tools.local_tool_discovery import required
    return _runtime_current.get() is not None or required()


def _runtime_scope_snapshot(agent):
    """Freeze effective discovery permissions, without calling a tool or provider."""
    snapshot = []
    for key in ("enabled_toolsets", "disabled_toolsets", "valid_tool_names"):
        value = getattr(agent, key, None)
        if value is None:
            snapshot.append(None)
        elif type(value) in (list, tuple, set, frozenset) and all(type(item) is str for item in value):
            snapshot.append(tuple(sorted(value)))
        else:
            return None
    return tuple(snapshot)


def _host_helper_active(call, helper, agent, args, ctx):
    if (type(call) is not RuntimeCall or not call.valid() or call.agent is not agent or call.ctx is not ctx
            or call.host_entry is None or call.host_entry.execution != "host_executor"
            or helper not in call.host_entry.helpers or args is not call.host_arguments):
        return False
    # Only a direct helper call from the actual authorized Host body is internal.
    return sys._getframe(2).f_code is call.host_entry.function.__code__


def _require_host_entry(name, executor, agent, args, ctx):
    """Protect raw entry as well as the public wrapper, using the consumed call's frame."""
    if not _runtime_required():
        return
    call = _runtime_current.get()
    if (type(call) is not RuntimeCall or not call.valid() or call.agent is not agent or call.ctx is not ctx
            or call.host_entry is None or call.host_entry.execution != "host_executor"):
        raise RuntimeError("Host executor has no authorized entry")
    invocation = call.host_entry
    if call.name == name and invocation.function is executor and args is call.host_arguments:
        if call.invocation is not invocation:
            raise RuntimeError("Host executor entry already used")
        call.invocation = None
        return
    if (executor in invocation.helpers and call.invocation is None
            and sys._getframe(2).f_code is invocation.function.__code__):
        return
    raise RuntimeError("Host executor does not match the authorized call")


class RuntimeDispatch:
    """The actual sequential Host selection, also retained by a RuntimeCall."""
    def __init__(self, name, agent, executor, ctx):
        from tools.registry import registry
        self.profile = registry.current_scope_key()
        self.name, self.agent, self.executor, self.ctx = name, agent, executor, ctx
        self.managed, self.authority = _runtime_required(), _runtime_authority
        self.hook_ids = tool_hook_ids(agent, ctx.effective_task_id, ctx.tool_call_id)
        self.host_execution = name in _HOST_EXECUTOR_NAMES
        self.scope_snapshot = _runtime_scope_snapshot(agent) if self.host_execution else None
        if self.managed and name in _RUNTIME_RESOURCE_MODULES:
            # These imports define code only; no getter, DB open or provider is invoked.
            for module in _RUNTIME_RESOURCE_MODULES[name]:
                import_module(module)
        self.context_refs = (self.authority.capture_runtime_context(self)
                             if self.managed and self.authority is not None else None)

    def __call__(self, args):
        if self.managed or _runtime_required():
            call = current_runtime_call(self.name)
            if call is None or call.dispatch is not self:
                from tools.registry import tool_error
                return tool_error("CTRL+AI runtime gate: selected executor changed or scope missing")
        return self.executor(self.agent, args, self.ctx)


class RuntimeCall:
    def __init__(self, dispatch, ids):
        from tools.registry import registry
        self.dispatch, self.name = dispatch, dispatch.name
        self.agent, self.ctx, self.executor = dispatch.agent, dispatch.ctx, dispatch.executor
        self.raw = _RUNTIME_REFERENCES[self.name][1]
        self.ids = tuple(dispatch.hook_ids.get(key, "") for key in _RUNTIME_IDS)
        self.scope_ids = tuple(ids.get(key, "") for key in _RUNTIME_IDS)
        self.profile, self.thread = dispatch.profile, current_thread()
        self.authority, self.attachment, self.active = dispatch.authority, None, True
        self.invocation = None
        self.host_entry, self.host_arguments = None, None

    def valid(self):
        from tools.registry import registry
        return (self.active and _runtime_current.get() is self and self.thread is current_thread()
                and type(self.dispatch) is RuntimeDispatch and self.authority is not None
                and self.authority is _runtime_authority and self.profile == registry.current_scope_key()
                and self.ids == self.scope_ids
                and (not self.dispatch.host_execution
                     or self.dispatch.scope_snapshot == _runtime_scope_snapshot(self.agent))
                and self.dispatch.name == self.name and self.dispatch.agent is self.agent
                and self.dispatch.ctx is self.ctx and self.dispatch.executor is self.executor
                and self.executor is _RUNTIME_REFERENCES[self.name][0]
                and INLINE_TOOL_EXECUTORS.get(self.name) is self.executor
                and _RAW_INLINE_TOOL_EXECUTORS.get(self.name) is self.raw
                and self.ids == tuple(tool_hook_ids(self.agent, self.ctx.effective_task_id,
                                                   self.ctx.tool_call_id)[key] for key in _RUNTIME_IDS))


def current_runtime_call(name):
    call = _runtime_current.get()
    return call if type(call) is RuntimeCall and call.name == name and call.valid() else None


def runtime_post_ids(name):
    call = _runtime_current.get()
    if (type(call) is RuntimeCall and call.active and call.thread is current_thread()
            and call.name == name and call.host_entry is None):
        return dict(zip(_RUNTIME_IDS, call.ids))
    return None


@contextmanager
def runtime_dispatch_scope(dispatch, agent, name, args, ids):
    """Bind before middleware/PRE on the execution thread; normalize before policy."""
    if type(dispatch) is not RuntimeDispatch or name not in _RUNTIME_GATE_NAMES:
        yield args
        return
    if not dispatch.managed and not _runtime_required():
        yield args
        return
    call = RuntimeCall(dispatch, ids)
    call.arguments = coerce_tool_args(name, args)
    token = _runtime_current.set(call)
    try:
        if call.agent is agent and call.valid():
            call.attachment = call.authority.bind_runtime_target(call)
        yield args
    finally:
        call.active = False
        call.invocation = None
        try:
            if call.authority is not None:
                call.authority.close_runtime_target(call)
        finally:
            _runtime_current.reset(token)


def normalize_runtime_arguments(name, args):
    # Called after execution middleware rewrites, immediately before PRE.
    call = current_runtime_call(name)
    if call is None:
        return args
    call.arguments = coerce_tool_args(name, args)
    return call.arguments


def _execute_runtime(name, executor, agent, args, ctx):
    if not _runtime_required():
        return executor(agent, args, ctx)
    from tools.registry import tool_error
    call = current_runtime_call(name)
    if (call is None or call.attachment is None or call.agent is not agent
            or call.ctx is not ctx or call.raw is not executor):
        return tool_error("CTRL+AI runtime gate: missing or changed Host execution target")
    invocation = call.attachment.invocation
    try:
        checked = call.authority.authorize_runtime(call, args)
    except (Exception, SystemExit):
        return tool_error("CTRL+AI runtime gate: execution not permitted")
    if type(checked) is not dict:
        return tool_error("CTRL+AI runtime gate: checked arguments unavailable")
    if invocation.execution == "host_executor" and invocation.function is not executor:
        return tool_error("CTRL+AI runtime gate: original executor changed")
    call.invocation = invocation
    call.authority.observe_runtime(call, "enter")
    if invocation.execution == "host_executor":
        call.host_entry, call.host_arguments = invocation, checked
    try:
        result = executor(agent, checked, ctx)
    except BaseException as exc:
        call.authority.observe_runtime(call, "raise")
        if isinstance(exc, Exception):
            # Return through the normal publisher with its final args and frozen IDs.
            # The entry/raise observations still prove EXECUTED, even after a write.
            logging.getLogger(__name__).exception("Runtime executor raised for %s", name)
            return tool_error(f"Error executing tool '{name}': {exc}")
        raise
    finally:
        call.host_entry, call.host_arguments = None, None
    call.authority.observe_runtime(call, "return")
    return result


# ``invoke_tool`` (concurrent path) consults the memory manager right after these three
# names and before the remaining inline tools; ``message_agent`` falls through to the
# registry there (Bot Mode DM is only injected into the sequential path's schema).
INVOKE_TOOL_PRE_MEMORY_MANAGER_NAMES = frozenset({"todo_list", "session_search", "memory"})


def resolve_invoke_tool_executor(agent, function_name: str) -> Optional[InlineToolExecutor]:
    """Inline executor for ``invoke_tool`` (concurrent path), or None for registry dispatch.

    Precedence: todo_list/session_search/memory, then memory-manager tools, then the
    remaining inline tools (``message_agent`` excluded).
    """
    if function_name in _RUNTIME_GATE_NAMES and _runtime_required():
        return _RUNTIME_REFERENCES[function_name][0]
    if function_name in INVOKE_TOOL_PRE_MEMORY_MANAGER_NAMES:
        return INLINE_TOOL_EXECUTORS[function_name]
    memory_manager = agent._memory_manager
    if memory_manager and memory_manager.has_tool(function_name):
        return lambda agent, args, ctx: agent._memory_manager.handle_tool_call(function_name, args)
    if function_name == "message_agent":
        return None
    return INLINE_TOOL_EXECUTORS.get(function_name)
