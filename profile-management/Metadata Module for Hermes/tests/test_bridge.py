import copy
import tempfile
import unittest
from pathlib import Path
from metadata_bridge import Bridge, JsonReceiver
from metadata_bridge.contracts import source_key
from metadata_bridge.publisher import DeliveryError
from metadata_bridge.storage import read

ROOT = Path(__file__).resolve().parents[1]
SOURCE = {"tool_origin": "MCP", "mcp_server_id": "test", "source_version": None}
RAW = [{"name": "lookup", "inputSchema": {"type": "object"}}]

class BridgeTests(unittest.TestCase):
    def setUp(self):
        (ROOT/"work").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT/"work")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.bridge = Bridge(self.path/"module", "pub", "epoch")
        self.receiver = JsonReceiver(self.path/"server", {source_key(SOURCE): ("pub", "epoch")})

    def enqueue(self, generation=1, raw=None):
        return self.bridge.enqueue_snapshot(SOURCE, RAW if raw is None else raw,
            snapshot_complete=True, collection_generation=generation)

    def event(self):
        return self.bridge.inspect()["events"][0]["request"]

    def test_restart_and_duplicate(self):
        receipt = self.enqueue()
        event = self.event()
        first = self.receiver.send(event)
        restarted = Bridge(self.path/"module", "pub", "epoch")
        restarted.deliver_once(self.receiver)
        self.assertEqual(restarted.inspect()["events"][0]["state"], "ACKNOWLEDGED")
        self.assertEqual(self.receiver.send(event), first)
        self.assertEqual(receipt["event_id"], event["event_id"])
        self.assertEqual(len(read(self.receiver.path, {})["events"]), 1)

    def test_conflict(self):
        self.enqueue()
        event = self.event()
        self.receiver.send(event)
        event["trigger"] = "changed"
        with self.assertRaises(DeliveryError) as ctx:
            self.receiver.send(event)
        self.assertEqual(ctx.exception.code, "EVENT_ID_CONFLICT")

    def test_stale(self):
        self.enqueue()
        old = self.event()
        new = copy.deepcopy(old)
        new.update(event_id="new", source_sequence=2)
        self.receiver.send(new)
        with self.assertRaises(DeliveryError) as ctx:
            self.receiver.send(old)
        self.assertEqual(ctx.exception.code, "STALE_EVENT")

    def test_no_change_and_status_preserve_metadata(self):
        self.enqueue()
        self.bridge.deliver_once(self.receiver)
        self.enqueue(2)
        self.bridge.deliver_once(self.receiver)
        self.assertEqual(self.bridge.inspect()["events"][1]["response"]["result"], "NO_CHANGE")
        self.bridge.enqueue_status(SOURCE, "DISCONNECTED", collection_generation=3)
        self.bridge.deliver_once(self.receiver)
        source = read(self.receiver.path, {})["sources"][source_key(SOURCE)]
        self.assertEqual(source["tool_count"], 1)
        self.assertFalse(source["available"])
        self.assertIn("metadata_hash", source)

    def test_empty_snapshot(self):
        self.enqueue(raw=[])
        self.bridge.deliver_once(self.receiver)
        state = read(self.receiver.path, {})["sources"][source_key(SOURCE)]
        self.assertEqual(state["tool_count"], 0)
        self.assertFalse(state["available"])

    def test_invalid_does_not_allocate_sequence(self):
        with self.assertRaises(ValueError):
            self.enqueue(raw=RAW+RAW)
        self.assertFalse(self.bridge.path.exists())
        self.enqueue()
        with self.assertRaises(ValueError):
            self.enqueue()
        self.assertEqual(len(self.bridge.inspect()["events"]), 1)

    def test_capacity(self):
        bridge = Bridge(self.path/"small", "pub", "epoch", max_bytes=1)
        with self.assertRaises(ValueError):
            bridge.enqueue_snapshot(SOURCE, RAW, snapshot_complete=True, collection_generation=1)
        self.assertFalse(bridge.path.exists())

    def test_retry_retains_request_and_blocks_same_source(self):
        self.enqueue()
        self.enqueue(2)
        before = self.event()
        class Failed:
            def send(self, event):
                raise DeliveryError("NETWORK_ERROR", True, 60)
        self.bridge.deliver_once(Failed())
        rows = self.bridge.inspect()["events"]
        self.assertEqual(rows[0]["state"], "RETRY")
        self.assertEqual(rows[1]["attempts"], 0)
        self.assertEqual(rows[0]["request"], before)

    def test_terminal_error_held(self):
        self.enqueue()
        class Forbidden:
            def send(self, event):
                raise DeliveryError("FORBIDDEN", False)
        self.bridge.deliver_once(Forbidden())
        self.assertEqual(self.bridge.inspect()["events"][0]["state"], "HELD")

    def test_bad_ack_not_completed(self):
        self.enqueue()
        class Bad:
            def send(self, event):
                return {"result": "APPLIED"}
        self.bridge.deliver_once(Bad())
        self.assertEqual(self.bridge.inspect()["events"][0]["state"], "RETRY")

    def test_publisher_identity_cannot_change_on_restart(self):
        self.enqueue()
        with self.assertRaises(ValueError):
            Bridge(self.path/"module", "different-publisher", "epoch")
        with self.assertRaises(ValueError):
            Bridge(self.path/"module", "pub", "different-epoch")
        self.assertEqual(Bridge(self.path/"module", "pub", "epoch").inspect()["events"][0]["request"], self.event())

    def test_real_fixtures(self):
        from metadata_bridge.contracts import normalize
        for filename, source, count in [
            ("Hermes_v0.22.2_Builtin_Tool_Registry.json", {"tool_origin":"HERMES_BUILTIN", "agent_id":"hermes", "source_version":"0.22.2"}, 83),
            ("google_workspace_tools.json", SOURCE, 123)]:
            raw = read(ROOT/filename, None)
            self.assertEqual(len(normalize(raw, source)["tools"]), count)

    def test_auto_receiver_discovers_sources_and_preserves_owner_on_restart(self):
        receiver = JsonReceiver(self.path/"auto", publishers={"pub":"epoch", "other":"epoch"})
        self.enqueue()
        event = self.event()
        ack = receiver.send(event)
        restarted = JsonReceiver(self.path/"auto", publishers={"pub":"epoch", "other":"epoch"})
        self.assertEqual(restarted.send(event), ack)
        takeover = copy.deepcopy(event)
        takeover.update(event_id="different", publisher_id="other", source_sequence=2)
        with self.assertRaises(DeliveryError) as caught:
            restarted.send(takeover)
        self.assertEqual(caught.exception.code, "SOURCE_OWNER_CONFLICT")
        takeover["publisher_id"] = "unknown"
        with self.assertRaises(DeliveryError):
            restarted.send(takeover)
        self.assertEqual(len(read(receiver.path, {})["events"]), 1)

    def test_incomplete_and_unauthorized(self):
        with self.assertRaises(ValueError):
            self.bridge.enqueue_snapshot(SOURCE, RAW, snapshot_complete=False, collection_generation=1)
        self.enqueue()
        receiver = JsonReceiver(self.path/"other", {})
        with self.assertRaises(DeliveryError):
            receiver.send(self.event())
        self.assertFalse(receiver.path.exists())

if __name__ == "__main__":
    unittest.main()
