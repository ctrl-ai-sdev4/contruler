"""Side-effect-free snapshots for Host-selected Runtime resource plans.

These records are identity evidence, not execution permits. LinkTable remains the
only authority and compares this evidence while consuming its existing permit.
"""
from dataclasses import dataclass
from types import FunctionType, MethodType
import json
import os
from sqlite3 import Connection, Row


@dataclass(frozen=True)
class ResourceBinding:
    references: tuple
    state: str
    fixed: tuple

    def matches(self, other):
        return (type(other) is ResourceBinding and self.state == other.state
                and len(self.references) == len(other.references)
                and all(a is b for a, b in zip(self.references, other.references)))


def _functions(namespace):
    # Pin imported callees as well as local helpers; never invoke them to bind.
    return tuple((key, value) for key, value in sorted(namespace.items())
                 if isinstance(value, (FunctionType, type)))


def _constants(namespace):
    state, refs = {}, []
    for key, value in sorted(namespace.items()):
        if not key.isupper() or key.startswith("__"):
            continue
        try:
            json.dumps(value, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError, OverflowError):
            refs.append(value)
        else:
            state[key] = value
    return state, tuple(refs)


def _class_references(cls, instance):
    refs, names = [], []
    for base in cls.__mro__:
        refs.append(base)
        for key, descriptor in sorted(vars(base).items()):
            function = descriptor.__func__ if isinstance(descriptor, (staticmethod, classmethod)) else descriptor
            if callable(function):
                # Instance monkeypatches must not replace a class method.
                if key in getattr(instance, "__dict__", {}):
                    return None
                names.append(base.__module__ + "." + key)
                refs.extend((descriptor, function))
    return tuple(refs), names


def resource_binding(kind, agent, module):
    """No resource acquisition, callback, DB query or file write is allowed here."""
    refs, state, fixed = [], {}, []
    constants = module("hermes_constants")
    home_fn = None if constants is None else constants.get("get_hermes_home")
    if type(home_fn) is not FunctionType or home_fn.__globals__ is not constants:
        return None
    home = os.path.realpath(home_fn())
    refs.append(home_fn)
    state["profile_home"] = home
    if kind == "session":
        namespace, owner = module("hermes_state"), module("run_agent")
        tracking = module("hermes_cli.sqlite_safe_read")
        tracked = None if tracking is None else tracking.get("TrackedConnection")
        if namespace is None or owner is None:
            return None
        cls = namespace.get("SessionDB")
        db, getter = getattr(agent, "_session_db", None), getattr(agent, "_get_session_db_for_recall", None)
        original = getattr(owner.get("AIAgent"), "_get_session_db_for_recall", None)
        if (not isinstance(cls, type) or cls.__module__ != "hermes_state" or type(db) is not cls or getattr(agent, "_persist_disabled", False)
                or type(getter) is not MethodType or getter.__self__ is not agent
                or getter.__func__ is not original or type(original) is not FunctionType or original.__globals__ is not owner
                or type(getattr(db, "_conn", None)) not in (Connection, tracked)
                or os.path.realpath(db.db_path) != os.path.join(home, "state.db")
                or getattr(db, "_read_conns_closed", True)):
            return None
        methods = _class_references(cls, db)
        if methods is None:
            return None
        connection = db._conn
        connection_methods = _class_references(type(connection), connection)
        if (connection_methods is None or connection.row_factory is not Row
                or connection.text_factory is not str):
            return None
        refs.extend((db, original, getter.__self__, tracked) + methods[0] + connection_methods[0])
        state["connection_methods"] = connection_methods[1]
        if tracking is not None:
            state["tracking_functions"] = [key for key, _ in _functions(tracking)]
            refs.extend(value for _, value in _functions(tracking))
            mixin = tracking.get("_TrackingMixin")
            refs.append(getattr(mixin, "close", None))
        state["methods"] = methods[1]
        # Keep the already opened connection, path and read infrastructure fixed.
        for key in ("db_path", "_conn", "_lock", "_read_pool", "_read_budget", "_read_permits", "_read_conns_lock"):
            refs.append(getattr(db, key, None))
        state.update(path=str(db.db_path), read_only=db.read_only, closed=db._read_conns_closed)
        fixed = [("db", db), ("current_session_id", agent.session_id)]
        owners = {"tools.session_search_tool"} | {fn.__globals__["__name__"] for base in cls.__mro__ for fn in vars(base).values()
                  if type(fn) is FunctionType and fn.__globals__.get("__name__", "").startswith("hermes_state")}
        for name in sorted(owners):
            ns = module(name)
            if ns is None:
                return None
            constants, constant_refs = _constants(ns)
            state[name + ".constants"] = constants
            refs.extend(constant_refs)
            surface = _functions(ns)
            state[name] = [key for key, _ in surface]
            refs.extend(value for _, value in surface)
    elif kind == "local_memory":
        namespace, store_module = module("tools.memory_tool"), module("tools.memory_tool_store")
        if namespace is None or store_module is None or getattr(agent, "_memory_manager", None) is not None:
            # Providers create independent operations; never lend them this permit.
            return None
        cls, store = store_module.get("MemoryStore"), getattr(agent, "_memory_store", None)
        if (not isinstance(cls, type) or cls.__module__ != "tools.memory_tool_store"
                or type(store) is not cls or namespace.get("MemoryStore") is not cls):
            return None
        methods = _class_references(cls, store)
        if methods is None:
            return None
        refs.extend((store,) + methods[0])
        state["methods"] = methods[1]
        state["store"] = vars(store)
        # The canonical resolver reads the current profile only; it does not open files.
        state["directory"] = str(namespace["get_memory_dir"]())
        if os.path.realpath(state["directory"]) != os.path.join(home, "memories"):
            return None
        for name, ns in (("tools.memory_tool", namespace), ("tools.memory_tool_store", store_module)):
            constants, constant_refs = _constants(ns)
            state[name + ".constants"] = constants
            refs.extend(constant_refs)
            surface = _functions(ns)
            state[name] = [key for key, _ in surface]
            refs.extend(value for _, value in surface)
        actions = namespace.get("_STORE_ACTIONS")
        if type(actions) is not dict:
            return None
        state["actions"] = sorted(actions)
        refs.append(actions)
        for key in sorted(actions):
            refs.extend(actions[key])
        fixed = [("store", store)]
    else:
        return None
    try:
        snapshot = json.dumps(state, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        return None
    return ResourceBinding(tuple(refs), snapshot, tuple(fixed))


def resource_arguments_allowed(kind, args):
    if type(args) is not dict:
        return False
    if kind == "session":
        # Profile links would open another, unbound database deep inside _dispatch.
        profile, session = args.get("profile"), args.get("session_id")
        return (profile is None or type(profile) is str and not profile.strip()) and (
            session is None or type(session) is str and "/" not in session)
    return kind == "local_memory"
