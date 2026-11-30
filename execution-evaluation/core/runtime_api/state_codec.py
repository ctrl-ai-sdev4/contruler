"""Versioned JSON DTOs. No pickle, eval, arbitrary imports, secrets or locks.

Only explicitly enumerated Core value types can be restored. Unknown types or
new object fields fail closed instead of silently losing state. Aliases between
the Evaluator, Session and Gateway are reconstructed explicitly.
"""
from dataclasses import fields, is_dataclass
import math
import json

from evaluation import Evaluator
from evidence.field import Field
from profiler.belief import Mass, Verdict
from profiler.context import Suppression
from profiler.loader import Config
from reach.authorization import Boundary
from runtime.gateway import Gateway
from runtime.session import Session
from runtime.state import RuntimeState, CallRecord, HeldIdentity
from runtime.supplied import SuppliedCatalogue
from runtime.trace import RuntimeEvent

from .gc_pause import gc_paused

#: 3 (2026-11-30): RuntimeState gained `_content_enabled` and `_content_truncated_at`;
#: the Gateway gained `trusted_sensitivity`.
VERSION = 3


class SnapshotError(ValueError):
    pass


VALUE_TYPES = {cls.__name__: cls for cls in
               (Field, Mass, Verdict, Config, CallRecord, HeldIdentity, RuntimeEvent)}
OBJECT_FIELDS = {
    SuppliedCatalogue: {'entries', 'tools', 'source', 'server', 'refs', 'index', 'tool_index'},
    Boundary: {'tools', 'capability', 'note'},
    RuntimeState: {'data_source', '_taxonomy', '_taxonomy_full', 'calls', 'held',
                   'held_records', 'capability', '_content_key', '_result_tokens', '_argument_tokens',
                   '_content_enabled', '_content_truncated_at'},
}


def encode(value):
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise SnapshotError('Non-finite state value')
        return value
    if type(value) is list:
        return {'t': 'list', 'v': [encode(v) for v in value]}
    if type(value) is dict:
        return {'t': 'dict', 'v': [[encode(k), encode(v)] for k, v in value.items()]}
    if type(value) in (tuple, set, frozenset):
        encoded = [encode(v) for v in value]
        if type(value) in (set, frozenset):
            encoded.sort(key=lambda v: json.dumps(v, ensure_ascii=True, sort_keys=True))
        return {'t': type(value).__name__, 'v': encoded}
    if type(value) is Suppression:
        return {'t': 'Suppression', 'v': [encode(v) for v in value]}
    cls = type(value)
    if cls in VALUE_TYPES.values() and is_dataclass(value):
        return {'t': cls.__name__, 'v': {f.name: encode(getattr(value, f.name)) for f in fields(value)}}
    if cls in OBJECT_FIELDS:
        expected = OBJECT_FIELDS[cls]
        actual = set(vars(value)) if hasattr(value, '__dict__') else set(cls.__slots__)
        if actual != expected:
            raise SnapshotError('Unsupported snapshot fields: ' + cls.__name__)
        if cls is RuntimeState and value._content_key is not None:
            raise SnapshotError('Content evidence key persistence is not enabled')
        return {'t': cls.__name__, 'v': {k: encode(getattr(value, k)) for k in sorted(expected)}}
    raise SnapshotError('Unsupported snapshot type: ' + cls.__name__)


def decode(value):
    if not isinstance(value, dict):
        if value is None or type(value) in (str, int, bool, float):
            return value
        raise SnapshotError('Malformed snapshot value')
    if set(value) != {'t', 'v'}:
        raise SnapshotError('Malformed snapshot tag')
    tag, data = value['t'], value['v']
    if tag == 'list':
        return [decode(v) for v in data]
    if tag == 'dict':
        return {decode(k): decode(v) for k, v in data}
    if tag in ('tuple', 'set', 'frozenset'):
        constructor = {'tuple': tuple, 'set': set, 'frozenset': frozenset}[tag]
        return constructor(decode(v) for v in data)
    if tag == 'Suppression':
        return Suppression(*(decode(v) for v in data))
    if tag in VALUE_TYPES:
        cls = VALUE_TYPES[tag]
        if set(data) != {f.name for f in fields(cls)}:
            raise SnapshotError('Snapshot field mismatch')
        return cls(**{k: decode(v) for k, v in data.items()})
    for cls, expected in OBJECT_FIELDS.items():
        if tag == cls.__name__:
            if set(data) != expected:
                raise SnapshotError('Snapshot field mismatch')
            obj = cls.__new__(cls)
            for k, v in data.items():
                object.__setattr__(obj, k, decode(v))
            if cls is RuntimeState and obj._content_key is not None:
                raise SnapshotError('Unexpected persisted content key')
            return obj
    raise SnapshotError('Unknown snapshot tag')


def _attrs(obj, expected, excluded=()):
    if set(vars(obj)) != set(expected) | set(excluded):
        raise SnapshotError('Unsupported object fields: ' + type(obj).__name__)
    return {k: encode(getattr(obj, k)) for k in expected}


EVALUATOR_FIELDS = ('config', 'server', 'boundary', '_steps', '_pending')
GATEWAY_FIELDS = ('catalogue', 'tools', 'policy', 'mode', 'server', 'content_evidence', 'trusted_sensitivity',
                  'suppression', 'classification_source', 'invariants', 'profiles',
                  'beliefs', '_metadata_by_identity', 'servers', '_suppression_by_server',
                  '_catalogues_by_server')
SESSION_FIELDS = ('note', 'state', 'last_step', 'last_tool', 'last_identity',
                  'executed', 'attempted', 'index')


def dump_evaluator(evaluator):
    # Bulk walk of ~9 MB of state: see gc_pause (output is unchanged).
    with gc_paused():
        return {'version': VERSION,
                'evaluator': _attrs(evaluator, EVALUATOR_FIELDS, ('gateway', 'session')),
                'gateway': _attrs(evaluator.gateway, GATEWAY_FIELDS, ('config',)),
                'session': _attrs(evaluator.session, SESSION_FIELDS, ('gateway',))}


def load_evaluator(data):
    # Bulk construction of the restored objects: see gc_pause.
    with gc_paused():
        return _load_evaluator(data)


def _load_evaluator(data):
    if data.get('version') != VERSION:
        raise SnapshotError('Unsupported state snapshot version')
    evaluator, gateway, session = Evaluator.__new__(Evaluator), Gateway.__new__(Gateway), Session.__new__(Session)
    for obj, key, names in ((evaluator, 'evaluator', EVALUATOR_FIELDS),
                            (gateway, 'gateway', GATEWAY_FIELDS), (session, 'session', SESSION_FIELDS)):
        if set(data[key]) != set(names):
            raise SnapshotError('Incomplete state snapshot')
        for name, value in data[key].items():
            setattr(obj, name, decode(value))
    gateway.config = evaluator.config
    session.gateway = gateway
    evaluator.gateway, evaluator.session = gateway, session
    return evaluator
