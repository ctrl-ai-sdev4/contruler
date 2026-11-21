"""Host-selected Runtime execution targets; no Registry entries or independent permits."""
from dataclasses import dataclass
from types import FunctionType, MethodType
import os
import json
from inspect import iscoroutinefunction, isasyncgenfunction

from .hermes_registry import _loaded_namespace, _emit_probe, ExecutionNotPermitted
from .runtime_resources import resource_binding, resource_arguments_allowed

_CONTROLLER = None
_HOME_IMPORTS = tuple(("hermes_constants", key, "hermes_constants") for key in (
    "get_hermes_home", "get_hermes_home_override", "get_process_hermes_home",
    "_expand_hermes_home", "_get_platform_default_hermes_home", "_warn_profile_fallback_once"))


@dataclass(frozen=True)
class RuntimeIdentityObservation:
    matches_at_lookup: bool
    reason: str
    tool_name: str | None = None
    toolset: str | None = None
    scope: str | None = None
    is_async: bool = False
    session_id: str | None = None
    call_id: str | None = None


def _host():
    host, registry = _loaded_namespace("agent.inline_tool_executors"), _loaded_namespace("tools.registry")
    if (host is None or registry is None or type(registry.get("__file__")) is not str
            or not isinstance(host.get("RuntimeCall"), type)
            or any(not callable(host.get(key)) for key in
                   ("current_runtime_call", "register_runtime_authority", "_call_tool", "coerce_tool_args"))):
        return None
    expected = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(registry["__file__"]))),
                            "agent", "inline_tool_executors.py")
    return host if os.path.realpath(host.get("__file__", "")) == expected else None


def runtime_target(name):
    return None if _CONTROLLER is None else _CONTROLLER.target(name)


def observe_runtime_identity(name):
    target = runtime_target(name)
    return target[0] if target is not None else RuntimeIdentityObservation(False, "runtime_target_unavailable")


@dataclass(frozen=True)
class RuntimeInvocation:
    function: object
    caller: object
    fixed: tuple
    execution: str = "leaf"
    helpers: tuple = ()


class RuntimeExecutionGate:
    """A Runtime target's gate; registry_name is LinkTable's historical routing key."""
    def __init__(self, controller, call, identity, dependencies, invocation):
        self.controller, self.call, self.identity = controller, call, identity
        self.registry_name, self.dependencies = identity.tool_name, dependencies
        self.invocation = invocation

    def entry_refusal(self, ids, binding):
        target = self.controller.target(self.registry_name)
        if (target is None or target[2] is not self or ids != self.call.ids[1:3]
                or binding is None or not binding[0].active(binding[1])
                or binding[1][2] != self.call.ids):
            return "RUNTIME_TARGET_CHANGED"
        return None


@dataclass(frozen=True)
class RuntimeSpec:
    toolset: str
    module: str
    function: str
    store_type: str | None = None
    store_attr: str | None = None
    store_methods: tuple[str, ...] = ("write", "read", "snapshot")
    callback_attr: str | None = None
    platform: str | None = None
    helpers: tuple[str, ...] = ()
    imports: tuple[tuple[str, str, str], ...] = ()
    values: tuple[str, ...] = ()
    objects: tuple[str, ...] = ()
    resource: str | None = None
    execution: str = "leaf"
    internal_helpers: tuple[str, ...] = ()


def _callback_references(callback):
    """Pin injected functions, bound methods or callable objects without trusting a name."""
    if not callable(callback) or iscoroutinefunction(callback) or isasyncgenfunction(callback):
        return None
    if type(callback) is MethodType:
        return callback.__self__, callback.__func__
    if type(callback) is FunctionType:
        return (callback,)
    invoke = getattr(type(callback), "__call__", None)
    if invoke is None or iscoroutinefunction(invoke) or isasyncgenfunction(invoke):
        return None
    return callback, type(callback), invoke


class RuntimeController:
    # Each specification describes the real execution dependencies, never approval logic.
    specs = {
        "desktop_preview": RuntimeSpec("desktop_ui", "agent.inline_tool_executors", "_desktop_preview",
            execution="host_executor", internal_helpers=("_read_preview",),
            helpers=("_require_host_entry", "_host_helper_active", "_runtime_scope_snapshot")),
        "setup_beat": RuntimeSpec("onboarding", "agent.inline_tool_executors", "_setup_beat",
            execution="host_executor", helpers=("_require_host_entry", "_runtime_scope_snapshot")),
        "manage_connections": RuntimeSpec("connections", "agent.inline_tool_executors", "_manage_connections",
            execution="host_executor", helpers=("_require_host_entry", "_scope_in_connected_mcp_servers", "_runtime_scope_snapshot")),
        "manage_catalog": RuntimeSpec("catalog", "agent.inline_tool_executors", "_manage_catalog",
            execution="host_executor", helpers=("_require_host_entry", "_runtime_scope_snapshot")),
        "setup_mcp": RuntimeSpec("mcp", "agent.inline_tool_executors", "_setup_mcp_shim",
            execution="host_executor", internal_helpers=("_manage_connections",),
            helpers=("_require_host_entry", "_scope_in_connected_mcp_servers", "_runtime_scope_snapshot")),
        "session_search": RuntimeSpec("session_search", "tools.session_search_tool", "session_search", imports=_HOME_IMPORTS, resource="session"),
        "memory": RuntimeSpec("memory", "tools.memory_tool", "memory_tool", helpers=("get_memory_dir",), resource="local_memory",
            imports=_HOME_IMPORTS + (("tools.memory_tool", "get_hermes_home", "hermes_constants"),)),
        "todo_list": RuntimeSpec("todo", "tools.todo_tool", "todo_tool", "TodoStore", "_todo_store"),
        "clarify": RuntimeSpec("clarify", "tools.clarify_tool", "clarify_tool",
            callback_attr="clarify_callback",
            helpers=("_normalize_questions", "_result", "_response_status", "_clean_answer",
                     "mark_recommended", "strip_recommended")),
        "read_terminal": RuntimeSpec("desktop_ui", "tools.read_terminal_tool", "read_terminal_tool",
            callback_attr="read_terminal_callback", platform="desktop", helpers=("read_pane",),
            imports=(("tools.read_terminal_tool", "passthrough_json", "tools.desktop_ui"),)),
        "read_window_below": RuntimeSpec("desktop_ui", "tools.read_window_tool", "read_window_below_tool",
            callback_attr="read_window_below_callback", platform="desktop",
            imports=(("tools.read_window_tool", "read_pane", "tools.read_terminal_tool"),
                     ("tools.read_terminal_tool", "passthrough_json", "tools.desktop_ui"))),
        "drive_preview": RuntimeSpec("desktop_ui", "tools.drive_preview_tool", "drive_preview_tool",
            callback_attr="drive_preview_callback", platform="desktop",
            imports=(("tools.drive_preview_tool", "passthrough_json", "tools.desktop_ui"),),
            values=("ACTIONS", "SCROLL_TO", "NEEDS_TARGET")),
        "annotate_preview": RuntimeSpec("desktop_ui", "tools.annotate_preview_tool", "annotate_preview_tool",
            callback_attr="drive_preview_callback", platform="desktop", values=("ACTIONS", "WIRE")),
        "gui_tour": RuntimeSpec("desktop_ui", "tools.tour_tool", "tour_tool",
            callback_attr="tour_callback", platform="desktop", values=("ACTIONS", "SURFACES", "SIDES", "PRESETS")),
        "set_theme": RuntimeSpec("desktop_ui", "tools.set_theme_tool", "set_theme_tool",
            callback_attr="theme_callback", platform="desktop", helpers=("_accent_error",),
            values=("ACCENT_SWATCHES", "THEME_ACCENT", "MODES", "PICKERS"), objects=("_HEX",)),
    }

    def __init__(self, links, builtin):
        self.links, self.builtin = links, builtin
        self.host = _host()
        self.references = {}
        self.agent_type = None
        if self.host is not None:
            for name, spec in self.specs.items():
                functions = self._functions(spec)
                namespace = _loaded_namespace(spec.module)
                state = self._state(spec)
                if functions is None or state is None:
                    continue
                store = ()
                if spec.store_type is not None:
                    cls = namespace.get(spec.store_type)
                    if not isinstance(cls, type) or cls.__module__ != spec.module:
                        continue
                    store = (cls,) + tuple(getattr(cls, key) for key in spec.store_methods)
                self.references[name] = (functions, store,
                    (self.host["_call_tool"], self.host["coerce_tool_args"], self.host["import_module"]), state)

    def _module(self, module):
        namespace = _loaded_namespace(module)
        expected = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(self.host["__file__"]))),
                                *module.split(".")) + ".py"
        return (namespace if namespace is not None
                and os.path.realpath(namespace.get("__file__", "")) == expected else None)

    def _functions(self, spec):
        namespace = self._module(spec.module)
        if namespace is None:
            return None
        functions = tuple(namespace.get(key) for key in (spec.function,) + spec.helpers + spec.internal_helpers)
        if any(type(fn) is not FunctionType or fn.__globals__ is not namespace
               or iscoroutinefunction(fn) or isasyncgenfunction(fn) for fn in functions):
            return None
        for binding_module, key, owner_module in spec.imports:
            binding, owner = self._module(binding_module), self._module(owner_module)
            fn = None if binding is None else binding.get(key)
            if (owner is None or type(fn) is not FunctionType or fn.__globals__ is not owner
                    or fn is not owner.get(key) or iscoroutinefunction(fn) or isasyncgenfunction(fn)):
                return None
            functions += (fn,)
        return functions

    def _state(self, spec):
        """Pin branch tables by reference and content, including in-place dict edits."""
        if not spec.values and not spec.objects:
            return (), None
        namespace = self._module(spec.module)
        keys = spec.values + spec.objects
        if namespace is None or any(key not in namespace for key in keys):
            return None
        refs = tuple(namespace[key] for key in keys)
        try:
            snapshot = json.dumps({key: namespace[key] for key in spec.values},
                                  sort_keys=True, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, OverflowError):
            return None
        return refs, snapshot

    def _context(self, name, agent):
        from .hermes_registry import _GATE
        if (_GATE != self.links.authorize_entry or self is not _CONTROLLER or name not in self.references or self.builtin is None
                or (self.builtin[1] is not None and name not in self.builtin[1]) or self.host is not _host()):
            return None
        spec = self.specs[name]
        functions, store_refs, host_refs, state_refs = self.references[name]
        current = self._functions(spec)
        state = self._state(spec)
        if (state is None or state[1] != state_refs[1] or len(state[0]) != len(state_refs[0])
                or any(now is not old for now, old in zip(state[0], state_refs[0]))):
            return None
        if (current is None or len(current) != len(functions)
                or any(now is not old for now, old in zip(current, functions))
                or any(self.host[key] is not ref for key, ref in
                       zip(("_call_tool", "coerce_tool_args", "import_module"), host_refs))):
            return None
        dependencies = functions + store_refs + host_refs + state_refs[0]
        if spec.execution == "host_executor":
            namespace = self._module("run_agent")
            cls = None if namespace is None else namespace.get("AIAgent")
            init = getattr(cls, "__init__", None)
            if (not isinstance(cls, type) or type(init) is not FunctionType or init.__globals__ is not namespace
                    or type(agent) is not cls):
                return None
            if self.agent_type is None:
                self.agent_type = cls
            if cls is not self.agent_type:
                return None
            dependencies += (cls,)
        if spec.store_type is not None:
            store = getattr(agent, spec.store_attr, None)
            cls = self._module(spec.module).get(spec.store_type)
            if (type(store) is not store_refs[0] or cls is not store_refs[0]
                    or any(getattr(cls, method) is not ref
                           or getattr(getattr(store, method), "__func__", None) is not ref
                           for method, ref in zip(spec.store_methods, store_refs[1:]))):
                return None
            dependencies += (store,)
        if spec.callback_attr is not None:
            callback = _callback_references(getattr(agent, spec.callback_attr, None))
            if callback is None:
                return None
            dependencies += callback + (getattr(agent, "platform", None),)
        if spec.platform is not None:
            platform = getattr(agent, "platform", None)
            if type(platform) is not str or platform != spec.platform:
                return None
        return dependencies

    def _invocation(self, name, agent):
        spec = self.specs[name]
        functions, _, host, _ = self.references[name]
        fixed = []
        if spec.execution == "host_executor":
            return RuntimeInvocation(functions[0], host[0], (), execution="host_executor",
                                     helpers=tuple(self.host[key] for key in spec.internal_helpers))
        if spec.resource in ("session", "local_memory"):
            binding = resource_binding(spec.resource, agent, self._module)
            if binding is None:
                return None
            fixed.extend(binding.fixed)
        if spec.store_attr is not None:
            fixed.append(("store", getattr(agent, spec.store_attr)))
        if spec.callback_attr is not None:
            fixed.append(("callback", getattr(agent, spec.callback_attr)))
        return RuntimeInvocation(functions[0], host[0], tuple(fixed))

    @staticmethod
    def _invocation_refs(invocation):
        if type(invocation) is not RuntimeInvocation or type(invocation.fixed) is not tuple:
            return None
        refs = (invocation.function, invocation.caller) + invocation.helpers
        for key, value in invocation.fixed:
            current = _callback_references(value) if key == "callback" else (value,)
            if current is None:
                return None
            refs += current
        return refs

    def _capture_resource_reference(self, name):
        spec = self.specs.get(name)
        if spec is None or spec.resource is None or name in self.references:
            return
        functions, state = self._functions(spec), self._state(spec)
        if functions is not None and state is not None:
            self.references[name] = (functions, (),
                (self.host["_call_tool"], self.host["coerce_tool_args"], self.host["import_module"]), state)

    def capture_runtime_context(self, dispatch):
        if self.host is None or type(dispatch) is not self.host["RuntimeDispatch"]:
            return None
        self._capture_resource_reference(dispatch.name)
        kind = self.specs.get(dispatch.name).resource if dispatch.name in self.specs else None
        context = self._context(dispatch.name, dispatch.agent)
        if context is None:
            return None
        binding = (resource_binding(kind, dispatch.agent, self._module)
                   if kind in ("session", "local_memory") else None)
        if kind in ("session", "local_memory") and binding is None:
            return None
        tail = (self.host["_bound_runtime_invocation"], binding) if kind else ()
        if self.specs[dispatch.name].execution == "host_executor":
            if dispatch.host_execution is not True or dispatch.scope_snapshot is None:
                return None
            tail = (dispatch.scope_snapshot,)
        return (dispatch.agent, dispatch.ctx) + context + tail

    def _dependencies(self, call):
        if (self.host is None or type(call) is not self.host["RuntimeCall"]
                or call.authority is not self or not call.valid()):
            return None
        spec, before = self.specs[call.name], call.dispatch.context_refs
        if before is None:
            return None
        context = self._context(call.name, call.agent)
        if context is None:
            return None
        tail = ()
        if spec.execution == "host_executor":
            if (call.dispatch.host_execution is not True or call.raw is not self.references[call.name][0][0]
                    or call.dispatch.scope_snapshot is None):
                return None
            tail = (call.dispatch.scope_snapshot,)
        if spec.resource is not None:
            if not resource_arguments_allowed(spec.resource, call.arguments):
                return None
            binding = before[-1]
            if spec.resource in ("session", "local_memory"):
                now = resource_binding(spec.resource, call.agent, self._module)
                if binding is None or not binding.matches(now):
                    return None
            tail = (self.host.get("_bound_runtime_invocation"), binding)
        current = (call.agent, call.ctx) + context + tail
        if (current is None or before is None or len(current) != len(before)
                or any(now is not old for now, old in zip(current, before))):
            return None
        return current

    def bind_runtime_target(self, call):
        dependencies = self._dependencies(call)
        if dependencies is None:
            return None
        identity = RuntimeIdentityObservation(True, "matched_host_selection", call.name,
                                               self.specs[call.name].toolset, call.profile,
                                               session_id=call.ids[1], call_id=call.ids[2])
        return RuntimeExecutionGate(self, call, identity, dependencies, self._invocation(call.name, call.agent))

    def target(self, name):
        if self.host is None or name not in self.specs:
            return None
        call = self.host["current_runtime_call"](name)
        if call is None:
            return None
        gate = call.attachment
        dependencies = self._dependencies(call)
        if (type(gate) is not RuntimeExecutionGate or gate.controller is not self or gate.call is not call
                or dependencies is None or len(dependencies) != len(gate.dependencies)
                or any(now is not old for now, old in zip(dependencies, gate.dependencies))):
            return None
        invocation = self._invocation(name, call.agent)
        before, current = self._invocation_refs(gate.invocation), self._invocation_refs(invocation)
        if (invocation is None or gate.invocation.execution != invocation.execution
                or before is None or current is None or len(before) != len(current)
                or tuple(key for key, _ in gate.invocation.fixed) != tuple(key for key, _ in invocation.fixed)
                or any(now is not old for now, old in zip(current, before))):
            return None
        return gate.identity, call, gate, call.executor

    def authorize_runtime(self, call, args):
        # PRE hooks may replace the argument dictionary. The entry check inside
        # LinkTable's lock must validate the actual final dictionary, not its predecessor.
        call.arguments = args
        target = self.target(call.name)
        if target is None or target[1] is not call:
            raise ExecutionNotPermitted("RUNTIME_TARGET_CHANGED")
        checked, reason = self.links.authorize_entry(call.ids[1:3], target[2], args)
        if reason is not None:
            raise ExecutionNotPermitted(reason)
        return checked

    def observe_runtime(self, call, kind):
        _emit_probe(kind, call.ids[1:3], call.name)

    def close_runtime_target(self, call):
        self.links.close_runtime_target(call)


def install_runtime_controller(links, builtin):
    global _CONTROLLER
    controller = RuntimeController(links, builtin)
    if controller.host is None:
        return lambda: None
    _CONTROLLER = controller
    controller.host["register_runtime_authority"](controller)
    def close():
        global _CONTROLLER
        controller.host["unregister_runtime_authority"](controller)
        if _CONTROLLER is controller:
            _CONTROLLER = None
    return close
