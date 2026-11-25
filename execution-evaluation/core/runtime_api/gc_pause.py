"""Pause CPython's cyclic garbage collector around bulk snapshot (de)serialization.

2026-11-22 (stability). Restoring or writing one durable session builds or walks
several hundred thousand small dicts/lists (the session snapshot is ~9 MB of JSON,
an evaluation record holding a SuppliedCatalogue ~3 MB). Every 2,000 new
containers trigger a young-generation collection, and the older generations are
re-traversed as the process heap grows -- so the SAME restore took ~0.1 s with
the collector paused and 0.3-1.6 s with it running, depending only on how large
the rest of the process heap was. That variable cost sits inside the session
advisory lock (and the result callback), which is how a second same-session
evaluation could exceed lock_timeout under a large heap.

Nothing here changes what is encoded or decoded: reference counting still frees
every acyclic object immediately; only the detection of reference CYCLES is
deferred until the outermost paused section ends (the bulk data itself is
acyclic JSON-shaped data and acyclic decoded objects). The pause is
process-wide (CPython has no per-thread switch), so it is reference-counted
across threads: the collector is re-enabled when the last overlapping section
ends, and never re-enabled if it was already disabled by someone else.
"""
from contextlib import contextmanager
import gc
import threading

_lock = threading.Lock()
_depth = 0
_restore = False


@contextmanager
def gc_paused():
    global _depth, _restore
    with _lock:
        if _depth == 0:
            _restore = gc.isenabled()
            if _restore:
                gc.disable()
        _depth += 1
    try:
        yield
    finally:
        with _lock:
            _depth -= 1
            if _depth == 0 and _restore:
                _restore = False
                gc.enable()
