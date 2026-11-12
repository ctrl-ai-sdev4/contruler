"""Hermes collection -> real JSON Module, with an isolated profile and fake MCP peer."""
import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mcp.types import Tool

from hermes_cli.config import atomic_config_write, atomic_config_replace
from hermes_constants import set_hermes_home_override, reset_hermes_home_override
from tools import metadata_push as push
from tools.mcp_tool import MCPServerTask
from tools.registry import ToolRegistry

IDENTITY = {"company_id": "test-company", "user_id": "test-employee", "device_id": "test-install"}

MODULE_DIR = Path(__file__).resolve().parents[4] / "profile-management" / "Metadata Module for Hermes"


@pytest.fixture
def configured(tmp_path, monkeypatch):
    home = tmp_path/"profile"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    config = {"enabled": True, "module_dir": str(MODULE_DIR), "mode": "json",
              "publisher_id": "test-pub", "publisher_epoch": "test-epoch",
              "agent_id": "test-agent", "agent_version": "0.22.2", "mcp_sources": {"test": "test-source"}}
    atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": config})
    monkeypatch.setattr(push, "_builtin", {"tools": [{"name": "builtin", "schema": {"name": "builtin", "parameters": {"type": "object"}}}]})
    yield home, config
    push.stop_all()
    push._errors.clear()
    push._latest.clear()


def make_server(list_method):
    server = MCPServerTask("test")
    server._config = {"command": "fake"}
    server.session = SimpleNamespace(list_tools=list_method)
    return server


def receiver_key(runtime, source):
    import importlib
    package = push._module_package(runtime.config.get("module_dir"))
    contracts = importlib.import_module(package.__name__ + ".contracts")
    return contracts.delivery_source_key({"delivery_schema_version": "1.1", "identity": runtime.identity, "source": source})


def drain(runtime):
    while runtime.bridge.deliver_once(runtime.publisher):
        pass
    return json.loads(runtime.publisher.path.read_text(encoding="utf-8"))


def test_real_config_start_without_mcp_and_restart(configured):
    home, _ = configured
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    state = drain(runtime)
    assert len(state["sources"]) == 1
    assert next(iter(state["sources"].values()))["tool_count"] == 1
    first_id = runtime.bridge.inspect()["events"][0]["request"]["event_id"]
    push.stop_all()
    push.start()
    restarted = push._runtimes[str(home.resolve())]
    state = drain(restarted)
    assert len(state["events"]) == 2
    assert restarted.bridge.inspect()["events"][0]["request"]["event_id"] == first_id
    assert restarted.bridge.inspect()["events"][1]["response"]["result"] == "NO_CHANGE"


def test_disabled_creates_no_metadata_files(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    atomic_config_write(tmp_path/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": {"enabled": False}})
    push.start()
    assert not (tmp_path/"metadata_push").exists()


def test_mcp_discovery_preserves_raw_names_and_extensions(configured):
    home, _ = configured
    async def listing(cursor=None):
        if cursor is None:
            return SimpleNamespace(tools=[Tool(name="read-file", inputSchema={"type": "object"}, _meta={"google_scopes": ["scope"]})], nextCursor="next")
        return SimpleNamespace(tools=[Tool(name="second", inputSchema={"type": "object"})])
    server = make_server(listing)
    with patch.object(MCPServerTask, "_register_discovered_tools_if_needed"):
        asyncio.run(server._discover_tools())
    runtime = push._runtimes[str(home.resolve())]
    state = drain(runtime)
    event = next(v["request"] for v in state["events"].values() if v["request"]["source"]["tool_origin"] == "MCP")
    assert event["declared_tool_count"] == 2
    assert event["raw_metadata"][0]["name"] == "read-file"
    assert event["raw_metadata"][0]["_meta"]["google_scopes"] == ["scope"]


def test_refresh_then_disconnect_preserves_snapshot(configured):
    home, _ = configured
    async def listing(cursor=None):
        return SimpleNamespace(tools=[Tool(name="tool", inputSchema={"type": "object"})])
    server = make_server(listing)
    with patch("tools.mcp_tool_registration._register_server_tools", return_value=[]):
        asyncio.run(server._refresh_tools())
    push.session_ended(server)
    runtime = push._runtimes[str(home.resolve())]
    state = drain(runtime)
    source = state["sources"][receiver_key(runtime, runtime.mcp_source("test"))]
    assert source["tool_count"] == 1
    assert source["status"] == "DISCONNECTED"
    assert source["available"] is False


@pytest.mark.parametrize("kind", ["repeat", "truncated", "duplicate", "failed"])
def test_incomplete_lists_are_never_pushed(configured, kind):
    home, _ = configured
    calls = 0
    async def listing(cursor=None):
        nonlocal calls
        calls += 1
        if kind == "failed" and calls == 2:
            raise OSError("page failed")
        if kind == "duplicate":
            return SimpleNamespace(tools=[Tool(name="same", inputSchema={}), Tool(name="same", inputSchema={})])
        return SimpleNamespace(tools=[Tool(name=str(calls), inputSchema={})], nextCursor="same" if kind == "repeat" else str(calls))
    server = make_server(listing)
    with patch("tools.mcp_tool._MCP_LIST_MAX_PAGES", 2):
        with pytest.raises((ValueError, OSError)):
            asyncio.run(server._discover_tools())
    assert not (home/"metadata_push/module/outbox.json").exists()


def test_changed_during_discovery_is_not_pushed(configured):
    home, _ = configured
    async def listing(cursor=None):
        server._metadata_revision += 1
        return SimpleNamespace(tools=[Tool(name="old", inputSchema={})])
    server = make_server(listing)
    with pytest.raises(ValueError, match="changed during collection"):
        asyncio.run(server._discover_tools())
    assert not (home/"metadata_push/module/outbox.json").exists()


def test_registry_export_excludes_mcp_and_overlays():
    registry = ToolRegistry()
    def builtin(args):
        return "{}"
    builtin.__module__ = "tools.example"
    def remote(args):
        return "{}"
    remote.__module__ = "tools.mcp_tool_handlers"
    registry.register("builtin", "example", {"name": "builtin", "parameters": {}}, builtin)
    registry.register("remote", "mcp-test", {"name": "remote", "parameters": {}}, remote)
    raw = registry.export_builtin_metadata({"tools.example"})
    assert [t["name"] for t in raw["tools"]] == ["builtin"]
    raw["tools"][0]["schema"]["name"] = "changed"
    assert registry.get_schema("builtin")["name"] == "builtin"


def test_profile_isolation_and_owner_guard(configured, tmp_path):
    home, config = configured
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    with pytest.raises(RuntimeError, match="already has an owner"):
        push.MetadataRuntime(config, home)
    other_home = tmp_path/"other"
    other_home.mkdir()
    atomic_config_write(other_home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": dict(config, agent_id="other-agent", publisher_id="other-pub")})
    token = set_hermes_home_override(other_home)
    try:
        push.start()
        other = push._runtimes[str(other_home.resolve())]
        assert other.bridge.path != runtime.bridge.path
        assert other.bridge.inspect()["events"][0]["request"]["publisher_id"] == "other-pub"
    finally:
        reset_hermes_home_override(token)


def test_enqueue_while_delivery_is_blocked(configured):
    home, _ = configured
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    runtime.stop_event.set()
    runtime.thread.join(timeout=5)
    runtime.stop_event.clear()
    entered, release = threading.Event(), threading.Event()
    class Blocked:
        def send(self, event):
            entered.set()
            assert release.wait(5)
            return runtime.publisher.send(event)
    worker = threading.Thread(target=runtime.bridge.deliver_once, args=(Blocked(),))
    worker.start()
    try:
        assert entered.wait(5)
        receipt = runtime.submit(runtime.builtin_source(), status="COLLECTION_FAILED", trigger="TEST")
        assert receipt["source_sequence"] == 2
    finally:
        release.set()
        worker.join(timeout=5)
    assert len(runtime.bridge.inspect()["events"]) == 2


def test_module_failure_visible_and_does_not_break_mcp(configured):
    home, _ = configured
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    async def listing(cursor=None):
        return SimpleNamespace(tools=[Tool(name="tool", inputSchema={})])
    server = make_server(listing)
    with patch.object(runtime.bridge, "enqueue_snapshot", side_effect=OSError("disk full")), patch.object(MCPServerTask, "_register_discovered_tools_if_needed"):
        asyncio.run(server._discover_tools())
    assert push.status()["last_error"] == "OSError"
    assert server._tools[0].name == "tool"


def test_enable_after_mcp_is_already_collected(configured):
    home, config = configured
    atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": dict(config, enabled=False)})
    async def listing(cursor=None):
        return SimpleNamespace(tools=[Tool(name="already-connected", inputSchema={})])
    server = make_server(listing)
    with patch.object(MCPServerTask, "_register_discovered_tools_if_needed"):
        asyncio.run(server._discover_tools())
    assert not (home/"metadata_push").exists()
    atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": config})
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    drain(runtime)
    events = runtime.bridge.inspect()["events"]
    assert len(events) == 2
    push.start()
    assert len(runtime.bridge.inspect()["events"]) == 2


def test_list_change_invalidates_cached_activation_snapshot(configured):
    home, config = configured
    atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": dict(config, enabled=False)})
    server = make_server(None)
    push.publish_mcp(server, [Tool(name="old", inputSchema={})], "TEST")
    push.invalidate_mcp(server)
    atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": config})
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    assert len(runtime.bridge.inspect()["events"]) == 1


def test_unlisted_mcp_auto_supply_without_mapping(configured):
    home, config = configured
    config.pop("mcp_sources")
    atomic_config_replace(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": config})
    async def listing(cursor=None):
        return SimpleNamespace(tools=[Tool(name="auto_tool", inputSchema={})])
    server = make_server(listing)
    server.name = "never_registered"
    with patch.object(MCPServerTask, "_register_discovered_tools_if_needed"):
        asyncio.run(server._discover_tools())
    runtime = push._runtimes[str(home.resolve())]
    state = drain(runtime)
    key = receiver_key(runtime, runtime.mcp_source(server.name))
    assert state["sources"][key]["tool_count"] == 1
    assert runtime.mcp_source(server.name)["mcp_server_id"] == "never_registered"
    push.session_ended(server)
    state = drain(runtime)
    assert state["sources"][key]["status"] == "DISCONNECTED"
    assert state["sources"][key]["available"] is False


def test_empty_mapping_still_supplies_all_connected_mcp(configured):
    home, config = configured
    config["mcp_sources"] = {}
    atomic_config_replace(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": config})
    for name in ("first_mcp", "second_mcp"):
        server = SimpleNamespace(name=name, initialize_result=None)
        push.publish_mcp(server, [{"name": "tool", "inputSchema": {}}], "MCP_CONNECTED")
    runtime = push._runtimes[str(home.resolve())]
    state = drain(runtime)
    for name in ("first_mcp", "second_mcp"):
        key = receiver_key(runtime, runtime.mcp_source(name))
        assert state["sources"][key]["available"] is True


def test_optional_alias_cannot_merge_an_unlisted_mcp(configured):
    home, _ = configured
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    assert runtime.mcp_source("test")["mcp_server_id"] == "test-source"
    with pytest.raises(ValueError, match="conflicts"):
        runtime.mcp_source("test-source")


def test_auto_supply_replays_unlisted_collection_after_enabling(configured):
    home, config = configured
    config.pop("mcp_sources")
    atomic_config_replace(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": dict(config, enabled=False)})
    server = SimpleNamespace(name="unlisted", initialize_result=None)
    push.publish_mcp(server, [{"name": "tool", "inputSchema": {}}], "MCP_CONNECTED")
    assert not (home/"metadata_push").exists()
    atomic_config_write(home/"config.yaml", {"ctrlai": {"identity": IDENTITY}, "metadata_push": config})
    push.start()
    runtime = push._runtimes[str(home.resolve())]
    state = drain(runtime)
    assert state["sources"][receiver_key(runtime, runtime.mcp_source("unlisted"))]["available"] is True
