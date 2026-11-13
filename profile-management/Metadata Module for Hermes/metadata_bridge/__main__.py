import argparse
from pathlib import Path
from .bridge import Bridge
from .receiver import JsonReceiver
from .contracts import source_key
from .storage import read, write

def main():
    parser = argparse.ArgumentParser(description="Offline JSON-only Hermes metadata bridge demo")
    parser.add_argument("--data-dir", type=Path, default=Path("data/demo"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    target = args.data_dir.resolve()
    if not target.is_relative_to(root):
        parser.error("Demo data directory must stay inside this project")
    sources = [
        ({"tool_origin": "HERMES_BUILTIN", "agent_id": "hermes-demo", "source_version": "0.22.2"}, "Hermes_v0.22.2_Builtin_Tool_Registry.json"),
        ({"tool_origin": "MCP", "mcp_server_id": "google_workspace", "source_version": None}, "google_workspace_tools.json")]
    bridge = Bridge(target / "module", "hermes-demo", "registered-demo-epoch-1")
    receiver = JsonReceiver(target / "server", {source_key(s): ("hermes-demo", "registered-demo-epoch-1") for s, _ in sources})
    for source, filename in sources:
        previous = bridge.inspect()["sources"].get(source_key(source), {})
        bridge.enqueue_snapshot(source, read(root/filename, None), snapshot_complete=True,
                                collection_generation=previous.get("generation", 0)+1, trigger="OFFLINE_FIXTURE_IMPORT")
    while bridge.deliver_once(receiver):
        pass
    state = read(receiver.path, {})
    summary = {"mode": "offline-reference-receiver", "sources": state["sources"],
               "events": len(state["events"]), "classification_performed": False}
    write(target/"summary.json", summary)
    print("Saved JSON demo to", target)
    for key, value in summary["sources"].items():
        print(key, "tools=", value["tool_count"])

if __name__ == "__main__":
    main()
