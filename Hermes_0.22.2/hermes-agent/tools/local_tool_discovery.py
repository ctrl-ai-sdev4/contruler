"""Opt-in local discovery boundary for the CTRL+AI Guard integration.

No hooks or execution permissions are replaced. A Guard registration is profile
scoped; an Agent call frame is thread/call scoped and must be authorized by PRE.
Direct dispatch has no Agent frame and fails closed while that Guard is active.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
import json
from threading import RLock, get_ident

_NAMES = frozenset({'tool_search', 'tool_describe'})
_IDS = ('task_id', 'session_id', 'tool_call_id', 'turn_id', 'api_request_id')
_guards = {}
_lock = RLock()
_current = ContextVar('guard_local_discovery', default=None)


def _profile():
    from tools.registry import registry
    return registry.current_scope_key()


def _arguments(args):
    return json.dumps(args, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def current_guard():
    with _lock:
        return _guards.get(_profile())


def required():
    # A profile change/unload during a guarded read must not select the ordinary
    # hosted bridge. The old frame remains restrictive until its finally block.
    return _current.get() is not None or current_guard() is not None


def interception_blocked(name):
    if name not in _NAMES or not required():
        return False
    try:
        from agent import relay_runtime
        # Do not resolve/ensure a Relay session: that can itself have effects.
        runtime = relay_runtime.get_runtime(create=False)
        return runtime is not None and runtime.managed_execution_enabled()
    except Exception:
        return True


@dataclass
class _Frame:
    guard: object
    thread: int
    name: str
    ids: tuple
    enabled: tuple | None
    disabled: tuple | None
    authorized_args: str | None = None
    consumed: bool = False


class _Guard:
    def __init__(self, profile):
        self.profile = profile

    def close(self):
        with _lock:
            if _guards.get(self.profile) is self:
                del _guards[self.profile]

    def authorize(self, payload):
        frame = _current.get()
        ids = tuple(payload.get(k, '') for k in _IDS)
        if (type(frame) is not _Frame or frame.guard is not self or current_guard() is not self
                or frame.thread != get_ident() or frame.name != payload.get('tool_name')
                or frame.name not in _NAMES or frame.ids != ids or frame.consumed
                or any(type(v) is not str or not v.strip() for v in ids)):
            return False
        frame.authorized_args = _arguments(payload.get('args'))
        return True


def register_guard():
    profile = _profile()
    if type(profile) is not str or not profile:
        raise ValueError('Discovery requires a registry profile')
    with _lock:
        if profile in _guards:
            raise ValueError('Discovery Guard already registered')
        guard = _Guard(profile)
        _guards[profile] = guard
        return guard


@contextmanager
def agent_discovery_scope(name, ids, enabled, disabled):
    """Called by the Agent executor with its own session grants, never Tool args."""
    guard = current_guard() if name in _NAMES else None
    if guard is None:
        yield
        return
    frame = _Frame(guard, get_ident(), name, tuple(ids.get(k, '') for k in _IDS),
                   None if enabled is None else tuple(enabled),
                   None if disabled is None else tuple(disabled))
    token = _current.set(frame)
    try:
        yield
    finally:
        _current.reset(token)


def local_definitions(enabled, disabled):
    """Read registered schemas; never probe, refresh, publish, or run schema callbacks.

    Unknown/expired availability and dynamic schemas are deliberately omitted.
    Selection is the same session toolset selection as Hermes normal dispatch.
    """
    from model_tools import _select_tool_names
    from tools.registry import get_cached_check_fn_result, registry
    names = _select_tool_names(enabled, disabled, quiet_mode=True)
    result = []
    with registry._lock:
        for name in sorted(names):
            entry = registry.get_entry(name)
            if entry is None or entry.dynamic_schema_overrides is not None:
                continue
            if entry.check_fn is not None and get_cached_check_fn_result(entry.check_fn) is not True:
                continue
            result.append({'type': 'function', 'function': deepcopy({**entry.schema, 'name': name})})
    return result


def dispatch(name, args, ids):
    """One local catalog read, not an execution Permit or a Guard evaluation."""
    from tools import tool_search as ts
    from tools.registry import tool_error
    frame = _current.get()
    try:
        if (type(frame) is not _Frame or frame.guard is not current_guard()
                or frame.thread != get_ident() or frame.name != name or frame.consumed
                or frame.ids != tuple(ids.get(k, '') for k in _IDS)
                or frame.authorized_args is None or frame.authorized_args != _arguments(args)):
            return tool_error('CTRL+AI local discovery blocked: missing or mismatched Agent/PRE scope.')
        frame.consumed = True
        definitions = local_definitions(frame.enabled, frame.disabled)
        config = ts.load_config_readonly()
        if name == ts.TOOL_DESCRIBE_NAME:
            names, error = ts._string_list_arg(args, 'names', dedupe=True,
                max_items=ts._MAX_DESCRIBE_NAMES_PER_CALL, retry_hint='Retry with fewer names.')
            if error:
                return error
            allowed = ts.scoped_deferrable_names(definitions)
            if any(n not in allowed for n in names):
                return tool_error('CTRL+AI local discovery blocked: names outside the local session catalog; hosted lookup unsupported.')
            return ts.dispatch_tool_describe(args, current_tool_defs=definitions, config=config, local_only=True)
        return ts.dispatch_tool_search(args, current_tool_defs=definitions, config=config, local_only=True)
    except Exception:
        return tool_error('CTRL+AI local discovery blocked: local catalog unavailable.')
