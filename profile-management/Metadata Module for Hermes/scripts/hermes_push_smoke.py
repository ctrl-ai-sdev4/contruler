"""Use the real Hermes adapter and fixture JSONs, without models or MCP network calls."""
import argparse
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes-root", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    profile = root/"work/hermes-smoke-profile-v1.4"
    profile.mkdir(parents=True, exist_ok=True)
    os.environ["HERMES_HOME"] = str(profile)
    sys.path.insert(0, str(args.hermes_root.resolve()))
    from hermes_cli.config import atomic_config_write
    from tools import metadata_push as push
    config = {"ctrlai": {"identity": {"company_id":"smoke-company", "user_id":"smoke-user", "device_id":"smoke-install"}}, "metadata_push": {"enabled": True, "module_dir": str(root), "mode": "json",
              "publisher_id": "fixture-publisher", "publisher_epoch": "fixture-epoch-1",
              "agent_id": "fixture-hermes", "agent_version": "0.22.2",
              "mcp_sources": {"google_workspace": "google_workspace"}}}
    atomic_config_write(profile/"config.yaml", config)
    # Fixture simulation of the collector boundary; not a live Registry discovery.
    push._builtin = json.loads((root/"Hermes_v0.22.2_Builtin_Tool_Registry.json").read_text(encoding="utf-8-sig"))
    raw = json.loads((root/"google_workspace_tools.json").read_text(encoding="utf-8-sig"))
    try:
        push.start()
        push.publish_mcp(SimpleNamespace(name="google_workspace", initialize_result=None), raw, "FIXTURE_IMPORT")
        runtime = push._runtimes[str(profile.resolve())]
        while runtime.bridge.deliver_once(runtime.publisher):
            pass
        state = json.loads(runtime.publisher.path.read_text(encoding="utf-8"))
        summary = {"test_type": "fixture-to-real-Hermes-adapter", "live_agent_run": False,
                   "classification_performed": False, "sources": state["sources"],
                   "delivery_states": [row["state"] for row in runtime.bridge.inspect()["events"]]}
        (profile/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        counts = sorted(s["tool_count"] for s in state["sources"].values())
        assert counts == [83, 123], counts
        assert all(s == "ACKNOWLEDGED" for s in summary["delivery_states"])
        print("Hermes adapter fixture smoke: 83 builtin + 123 MCP tools, acknowledged")
        print("Summary:", profile/"summary.json")
    finally:
        push.stop_all()


if __name__ == "__main__":
    main()
