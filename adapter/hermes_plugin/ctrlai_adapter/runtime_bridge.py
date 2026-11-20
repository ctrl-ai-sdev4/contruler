"""Host-selected Runtime execution targets; no Registry entries or independent permits."""
from dataclasses import dataclass
from types import FunctionType
import os

from .hermes_registry import _loaded_namespace, _emit_probe, ExecutionNotPermitted

_CONTROLLER = None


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


class RuntimeExecutionGate:
    """A Runtime target's gate; registry_name is LinkTable's historical routing key."""
    def __init__(self, controller, call, identity, dependencies):
        self.controller, self.call, self.identity = controller, call, identity
        self.registry_name, self.dependencies = identity.tool_name, dependencies

    def entry_refusal(self, ids, binding):
        target = self.controller.target(self.registry_name)
        if (target is None or target[2] is not self or ids != self.call.ids[1:3]
                or binding is None or not binding[0].active(binding[1])
                or binding[1][2] != self.call.ids):
            return "RUNTIME_TARGET_CHANGED"
        return None


class RuntimeController:
    # New tools add dependency specifications and Host wiring, not approval code.
    specs = {"todo_list": ("todo", "tools.todo_tool", "todo_tool", "TodoStore", "_todo_store")}

    def __init__(self, links, builtin):
        self.links, self.builtin = links, builtin
        self.host = _host()
        self.references = {}
        if self.host is not None:
            for name, spec in self.specs.items():
                namespace = _loaded_namespace(spec[1])
                expected = os.path.join(os.path.dirname(os.path.dirname(self.host["__file__"])),
                                        *spec[1].split(".")) + ".py"
                if namespace is not None and os.path.realpath(namespace.get("__file__", "")) == expected:
                    function, cls = namespace.get(spec[2]), namespace.get(spec[3])
                    if (type(function) is FunctionType and function.__globals__ is namespace
                            and isinstance(cls, type) and cls.__module__ == spec[1]):
                        self.references[name] = (function, cls, cls.write, cls.read, cls.snapshot,
                                                 self.host["_call_tool"], self.host["coerce_tool_args"], self.host["import_module"])

    def _context(self, name, agent):
        from .hermes_registry import _GATE
        if (_GATE != self.links.authorize_entry or self is not _CONTROLLER or name not in self.references or self.builtin is None
                or (self.builtin[1] is not None and name not in self.builtin[1]) or self.host is not _host()):
            return None
        spec, refs = self.specs[name], self.references[name]
        namespace = _loaded_namespace(spec[1])
        if namespace is None:
            return None
        store = getattr(agent, spec[4], None)
        cls = namespace.get(spec[3])
        if (type(store) is not refs[1] or cls is not refs[1] or namespace.get(spec[2]) is not refs[0]
                or cls.write is not refs[2] or cls.read is not refs[3] or cls.snapshot is not refs[4]
                or self.host["_call_tool"] is not refs[5] or self.host["coerce_tool_args"] is not refs[6]
                or self.host["import_module"] is not refs[7]
                or any(getattr(getattr(store, method), "__func__", None) is not ref
                       for method, ref in (("write", refs[2]), ("read", refs[3]), ("snapshot", refs[4])))):
            return None
        return (store,) + refs

    def capture_runtime_context(self, dispatch):
        if self.host is None or type(dispatch) is not self.host["RuntimeDispatch"]:
            return None
        context = self._context(dispatch.name, dispatch.agent)
        return None if context is None else (dispatch.agent, dispatch.ctx) + context

    def _dependencies(self, call):
        if (self.host is None or type(call) is not self.host["RuntimeCall"]
                or call.authority is not self or not call.valid()):
            return None
        context, before = self._context(call.name, call.agent), call.dispatch.context_refs
        current = None if context is None else (call.agent, call.ctx) + context
        if current is None or before is None or any(now is not old for now, old in zip(current, before)):
            return None
        return current

    def bind_runtime_target(self, call):
        dependencies = self._dependencies(call)
        if dependencies is None:
            return None
        identity = RuntimeIdentityObservation(True, "matched_host_selection", call.name,
                                               self.specs[call.name][0], call.profile,
                                               session_id=call.ids[1], call_id=call.ids[2])
        return RuntimeExecutionGate(self, call, identity, dependencies)

    def target(self, name):
        if self.host is None or name not in self.specs:
            return None
        call = self.host["current_runtime_call"](name)
        if call is None:
            return None
        gate = call.attachment
        dependencies = self._dependencies(call)
        if (type(gate) is not RuntimeExecutionGate or gate.controller is not self or gate.call is not call
                or dependencies is None or any(now is not old for now, old in zip(dependencies, gate.dependencies))):
            return None
        return gate.identity, call, gate, call.executor

    def authorize_runtime(self, call, args):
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
