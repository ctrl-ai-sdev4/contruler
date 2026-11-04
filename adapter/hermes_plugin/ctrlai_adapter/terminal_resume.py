"""Call-local terminal/read_file continuation using public Plugin registrations.

No durable approval, dispatch replay or Host patch. The execution middleware
must surround PRE (Agent path); direct model_tools PRE runs too early and cannot
authorize continuation. Temporary overrides require operator permission.
Concurrent calls, later registry replacement and cancellation races are outside
this PoC's guarantees. A wrapper rejection is a normal Host Tool error result.
"""

from contextvars import ContextVar
from dataclasses import dataclass, field
import json
import sys
from threading import Lock, get_ident

from .hermes_registry import BUILTIN_SPECS
from .request import _json_value


def _argument_bytes(args):
    """Detached JSON comparison, including bool/int/float type distinctions."""
    if type(args) is not dict:
        raise ValueError("arguments must be a JSON object")
    _json_value(args, set())
    return json.dumps(args, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


@dataclass(repr=False)
class _Call:
    tool_name: str
    ids: tuple
    thread: int
    active: bool = True
    attempted: bool = False
    approved: bool = False
    consumed: bool = False
    registration: object = None
    original: object = None
    wrapper: object = None
    arguments: object = None
    argument_bytes: object = None
    lock: object = field(default_factory=Lock)


class TerminalResume:
    """Historical name retained; terminal/read_file approvals are frame-local."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.current = ContextVar("contruler_terminal_call", default=None)

    def middleware(self, *, tool_name, args, next_call, task_id="", session_id="",
                   tool_call_id="", turn_id="", api_request_id="", **kwargs):
        if type(tool_name) is not str or tool_name not in BUILTIN_SPECS:
            return next_call(args)
        call = _Call(tool_name, (task_id, session_id, tool_call_id, turn_id, api_request_id), get_ident())
        token = self.current.set(call)
        try:
            return next_call(args)
        finally:
            # Revoke before restoring the registry, including PRE block/errors.
            with call.lock:
                call.active = False
                call.approved = False
            try:
                if call.registration is not None:
                    call.registration.dispose()
            finally:
                self.current.reset(token)

    def prepare(self, *, ids, tool_name, arguments):
        """Install only after transport validation, before asking the human."""
        call = self.current.get()
        if (call is None or not call.active or call.thread != get_ident()
                or call.ids != ids or call.attempted or type(tool_name) is not str
                or call.tool_name != tool_name or tool_name not in BUILTIN_SPECS):
            return None
        call.attempted = True
        encoded = _argument_bytes(arguments)
        from .hermes_registry import observe_loaded_builtin_identity, observe_loaded_terminal_identity
        observed = (observe_loaded_terminal_identity() if tool_name == "terminal"
                    else observe_loaded_builtin_identity(tool_name))
        if observed.matches_at_lookup is not True:
            return None
        from tools.registry import registry
        toolset, module_name, handler_name = BUILTIN_SPECS[tool_name]
        entry = registry.get_entry(tool_name)
        reference = vars(sys.modules[module_name]).get(handler_name)
        if (entry is None or entry.name != tool_name or entry.toolset != toolset
                or entry.handler is not reference or not callable(reference) or entry.is_async):
            return None
        call.original = reference
        call.argument_bytes = encoded
        call.arguments = json.loads(encoded)

        def wrapper(final_args, **kw):
            return self._invoke(call, final_args, kw)

        call.wrapper = wrapper
        # The public handle owns restoration; never mutate registry entries.
        call.registration = self.ctx.register_tool(
            name=tool_name, toolset=entry.toolset, schema=entry.schema,
            handler=wrapper, check_fn=entry.check_fn, requires_env=entry.requires_env,
            is_async=False, description=entry.description, emoji=entry.emoji, override=True)
        if (call.registration is None or not call.registration.active
                or registry.get_entry(tool_name).handler is not wrapper):
            return None
        return call

    def approve(self, call):
        from tools.registry import registry
        if (call is not self.current.get() or not call.active or call.thread != get_ident()
                or call.consumed
                or call.registration is None or not call.registration.active
                or registry.get_entry(call.tool_name).handler is not call.wrapper):
            return False
        call.approved = True
        return True

    def _invoke(self, call, args, kwargs):
        rejection = json.dumps({"error": "CONTRULER execution validation blocked the Tool."})
        try:
            from tools.registry import registry
            from tools import approval_context
            from tools.interrupt import is_interrupted
            with call.lock:
                # A foreign Call must neither execute nor consume this approval.
                if (call is not self.current.get() or not call.active
                        or call.thread != get_ident() or call.tool_name not in BUILTIN_SPECS
                        or kwargs.get("task_id") != call.ids[0]
                        or kwargs.get("session_id") != call.ids[1]
                        or approval_context._approval_session_id.get() != call.ids[1]
                        or approval_context._approval_tool_call_id.get() != call.ids[2]
                        or approval_context._approval_turn_id.get() != call.ids[3]):
                    return rejection
                # Consume the owner's approval before target validation, even
                # on failure. Never retry approval for a changed target.
                available = call.approved and not call.consumed
                call.consumed = True
                call.approved = False
                _, module_name, handler_name = BUILTIN_SPECS[call.tool_name]
                if (not available or _argument_bytes(args) != call.argument_bytes
                        or not call.registration.active
                        or registry.get_entry(call.tool_name).handler is not call.wrapper
                        or vars(sys.modules[module_name]).get(handler_name)
                        is not call.original or is_interrupted()):
                    return rejection
        except (Exception, SystemExit, KeyboardInterrupt):
            return rejection
        # Pass a fresh exact snapshot, not a mutable Hook-owned dictionary.
        # This point-in-time interrupt check is NOT an atomic cancellation gate.
        # Original Handler exceptions retain the Host's existing handling.
        return call.original(json.loads(call.argument_bytes), **kwargs)
