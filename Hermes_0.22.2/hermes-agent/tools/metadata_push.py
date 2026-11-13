"""Opt-in Hermes-to-Module adapter. No model tool, polling, or classification."""
from __future__ import annotations

import atexit
import copy
import hashlib
import importlib
import importlib.util
import logging
import sys
import threading
from pathlib import Path

from hermes_constants import get_hermes_home

logger = logging.getLogger(__name__)
_lock = threading.RLock()
_runtimes = {}
_builtin = None
_errors = {}
_latest = {}


def capture_builtins(module_names):
    """Capture defaults before plugins/MCP can overlay the Registry."""
    global _builtin
    from tools.registry import registry
    _builtin = registry.export_builtin_metadata(set(module_names))


def _module_package(module_dir):
    if not module_dir:
        return importlib.import_module("metadata_bridge")
    directory = Path(module_dir).expanduser().resolve() / "metadata_bridge"
    name = "_hermes_metadata_" + hashlib.sha256(str(directory).encode()).hexdigest()[:16]
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, directory/"__init__.py", submodule_search_locations=[str(directory)])
        if spec is None or spec.loader is None:
            raise ValueError("Invalid metadata module_dir")
        package = importlib.util.module_from_spec(spec)
        sys.modules[name] = package
        try:
            spec.loader.exec_module(package)
        except Exception:
            sys.modules.pop(name, None)
            raise
    return sys.modules[name]


class _SecretPublisher:
    def __init__(self, package, config):
        self.publisher_type = importlib.import_module(package.__name__ + ".publisher").HttpPublisher
        for key in ("base_url", "token_secret"):
            if not isinstance(config.get(key), str) or not config[key].strip():
                raise ValueError("metadata_push HTTP requires " + key)
        self.publisher_type(config["base_url"], "", timeout=10)
        self.config = config

    def send(self, event):
        from agent.secret_scope import get_secret
        token = get_secret(self.config["token_secret"])
        if not token:
            errors = importlib.import_module(self.publisher_type.__module__)
            raise errors.DeliveryError("AUTH_SECRET_UNAVAILABLE", False)
        publisher = self.publisher_type(self.config["base_url"], token, timeout=10)
        return publisher.send(event)


class MetadataRuntime:
    def __init__(self, config, home, identity=None):
        self.config = copy.deepcopy(config)
        self.identity = copy.deepcopy(identity)
        self.home = Path(home).resolve()
        for key in ("publisher_id", "publisher_epoch", "agent_id", "agent_version"):
            if not isinstance(config.get(key), str) or not config[key].strip():
                raise ValueError("metadata_push requires " + key)
        self.sources = config.get("mcp_sources", {})
        if not isinstance(self.sources, dict):
            raise ValueError("mcp_sources must be an optional name mapping")
        ids = list(self.sources.values())
        if (not all(isinstance(name, str) and name.strip() for name in self.sources)
                or not all(isinstance(value, str) and value.strip() for value in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("mcp_sources requires unique non-empty stable IDs")
        package = _module_package(config.get("module_dir"))
        self.source_key = importlib.import_module(package.__name__ + ".contracts").source_key
        state = self.home / "metadata_push"
        owner_type = importlib.import_module(package.__name__ + ".owner").OwnerLock
        self.owner = owner_type(state)
        try:
            self.bridge = package.Bridge(state/"module", config["publisher_id"], config["publisher_epoch"], identity=self.identity)
            mode = config.get("mode", "json")
            if mode == "json":
                self.publisher = package.JsonReceiver(state/"server", publishers={
                    config["publisher_id"]: config["publisher_epoch"]})
            elif mode == "http":
                self.publisher = _SecretPublisher(package, config)
            else:
                raise ValueError("metadata_push mode must be json or http")
        except Exception:
            self.owner.close()
            raise
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.builtin_sent = False
        self.last_error = None
        self.seen = {}

    def builtin_source(self):
        return {"tool_origin": "HERMES_BUILTIN", "agent_id": self.config["agent_id"], "source_version": self.config["agent_version"]}

    def mcp_source(self, name, version=None):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("MCP server name required")
        source_id = self.sources.get(name, name)
        # An alias must not silently merge two connected MCP servers' sequences.
        if any(other != name and target == source_id for other, target in self.sources.items()):
            raise ValueError("MCP source alias conflicts with another server name")
        return {"tool_origin": "MCP", "mcp_server_id": source_id, "source_version": version}

    def submit(self, source, *, raw=None, status=None, trigger):
        with self.lock:
            if self.stop_event.is_set():
                raise RuntimeError("Metadata runtime is stopping")
            saved = self.bridge.inspect()["sources"].get(self.source_key(source), {})
            generation = saved.get("generation", 0) + 1
            if status is not None:
                return self.bridge.enqueue_status(source, status, collection_generation=generation, trigger=trigger)
            return self.bridge.enqueue_snapshot(source, raw, snapshot_complete=True,
                                                collection_generation=generation, trigger=trigger)

    def ensure_builtin(self):
        with self.lock:
            if not self.builtin_sent and _builtin is not None:
                self.submit(self.builtin_source(), raw=_builtin, trigger="HERMES_INITIALIZED")
                self.builtin_sent = True

    def start_worker(self):
        from agent.memory_provider import spawn_context_thread
        self.thread = spawn_context_thread(self._work, name="metadata-push", daemon=True)
        self.thread.start()

    def _work(self):
        while not self.stop_event.is_set():
            try:
                self.bridge.deliver_once(self.publisher)
                self.last_error = None
            except Exception as exc:
                self.last_error = type(exc).__name__
                logger.exception("Metadata worker storage failure: %s", self.last_error)
            self.stop_event.wait(1)

    def close(self):
        with self.lock:
            self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=12)
            if self.thread.is_alive():
                logger.error("Metadata worker still stopping; unconfirmed requests remain queued")
                return False
        self.owner.close()
        return True


def _runtime():
    from hermes_cli.config import load_config_readonly
    home = str(get_hermes_home().resolve())
    document = load_config_readonly()
    config = document.get("metadata_push", {})
    with _lock:
        if config.get("enabled") is not True:
            runtime = _runtimes.get(home)
            if runtime and runtime.close():
                del _runtimes[home]
            return None
        from ctrlai_identity import load_ctrlai_identity
        identity = load_ctrlai_identity(document)
        runtime = _runtimes.get(home)
        if runtime is not None and runtime.identity != identity:
            raise ValueError("CTRL+AI owner changed during execution; finish the old installation before switching")
        if runtime is None:
            runtime = MetadataRuntime(config, home, identity=identity)
            _runtimes[home] = runtime
            runtime.start_worker()
        runtime.ensure_builtin()
        return runtime


def _guard(callback):
    home = str(get_hermes_home().resolve())
    try:
        runtime = _runtime()
        if runtime:
            result = callback(runtime)
            _errors.pop(home, None)
            return result
    except Exception as exc:
        _errors[home] = type(exc).__name__
        logger.exception("Metadata push failed (%s); not registered as current", type(exc).__name__)
    return None


def _submit_cached(runtime, name, item, trigger):
    if runtime.seen.get(name) is item:
        return None
    source = runtime.mcp_source(name, item.get("version"))
    receipt = runtime.submit(source, raw=item.get("raw"), status=item.get("status"), trigger=trigger)
    runtime.seen[name] = item
    return receipt


def _replay_cached(runtime):
    with _lock:
        items = list(_latest.get(str(runtime.home), {}).items())
    for name, item in items:
        _submit_cached(runtime, name, item, "BRIDGE_ENABLED")


def start():
    """Initialize even without MCP; replay only locally verified current collections."""
    return _guard(_replay_cached)


def publish_mcp(server, tools, trigger):
    home = str(get_hermes_home().resolve())
    try:
        raw = [copy.deepcopy(tool) if isinstance(tool, dict) else
               tool.model_dump(mode="json", by_alias=True, exclude_unset=True) for tool in tools]
        from tools.mcp_tool_common import mcp_field
        info = mcp_field(server.initialize_result, "server_info", "serverInfo")
        item = {"raw": raw, "version": getattr(info, "version", None)}
    except Exception as exc:
        _errors[home] = type(exc).__name__
        logger.exception("MCP metadata serialization failed (%s)", type(exc).__name__)
        return None
    with _lock:
        _latest.setdefault(home, {})[server.name] = item
    return _guard(lambda runtime: _submit_cached(runtime, server.name, item, trigger))


def invalidate_mcp(server):
    home = str(get_hermes_home().resolve())
    with _lock:
        _latest.get(home, {}).pop(server.name, None)


def session_ended(server):
    server._metadata_revision += 1
    server.session = None
    return publish_status(server, "DISCONNECTED", "MCP_SESSION_ENDED")


def publish_status(server, status, trigger):
    home = str(get_hermes_home().resolve())
    item = {"status": status}
    with _lock:
        _latest.setdefault(home, {})[server.name] = item
    return _guard(lambda runtime: _submit_cached(runtime, server.name, item, trigger))


def status():
    home = str(get_hermes_home().resolve())
    with _lock:
        runtime = _runtimes.get(home)
        return {"running": runtime is not None, "last_error": _errors.get(home) or (runtime.last_error if runtime else None),
                "outbox": runtime.bridge.inspect() if runtime else None}


def stop_all():
    with _lock:
        for home, runtime in list(_runtimes.items()):
            if runtime.close():
                del _runtimes[home]


atexit.register(stop_all)
