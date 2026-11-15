import tempfile
import unittest
from pathlib import Path

from metadata_bridge import Bridge, JsonReceiver
from metadata_bridge.contracts import delivery_source_key

OWNER = {"company_id": "company", "user_id": "employee", "device_id": "installation"}
SOURCE = {"tool_origin": "MCP", "mcp_server_id": "notion", "source_version": None}
RAW = [{"name": "lookup", "inputSchema": {"type": "object"}}]


class IdentityBridgeTests(unittest.TestCase):
    def test_identity_restart_retries_and_mutation_are_isolated(self):
        with tempfile.TemporaryDirectory() as temp:
            identity = OWNER.copy()
            bridge = Bridge(Path(temp)/"module", "publisher", "epoch", identity=identity)
            identity["user_id"] = "changed-caller-object"
            bridge.enqueue_snapshot(SOURCE, RAW, snapshot_complete=True, collection_generation=1)
            event = bridge.inspect()["events"][0]["request"]
            self.assertEqual(event["identity"], OWNER)
            receiver = JsonReceiver(Path(temp)/"receiver", publishers={"publisher": "epoch"})
            bridge.deliver_once(receiver)
            self.assertEqual(bridge.inspect()["events"][0]["state"], "ACKNOWLEDGED")
            restarted = Bridge(Path(temp)/"module", "publisher", "epoch", identity=OWNER)
            self.assertEqual(restarted.inspect()["events"][0]["request"], event)
            with self.assertRaises(ValueError):
                Bridge(Path(temp)/"module", "publisher", "epoch", identity=dict(OWNER, user_id="someone-else"))

    def test_scoped_receiver_does_not_merge_same_source_or_event_id(self):
        with tempfile.TemporaryDirectory() as temp:
            receiver = JsonReceiver(Path(temp)/"receiver", publishers={"a": "epoch", "b": "epoch"})
            bridges = [Bridge(Path(temp)/"a", "a", "epoch", identity=OWNER),
                       Bridge(Path(temp)/"b", "b", "epoch", identity=dict(OWNER, device_id="second-install"))]
            events = []
            for bridge in bridges:
                bridge.enqueue_snapshot(SOURCE, RAW, snapshot_complete=True, collection_generation=1)
                events.append(bridge.inspect()["events"][0]["request"])
            events[1]["event_id"] = events[0]["event_id"]
            replies = [receiver.send(event) for event in events]
            self.assertNotEqual(replies[0]["source_connection_id"], replies[1]["source_connection_id"])
            changed = dict(events[0], event_type="SOURCE_STATUS", source_sequence=2, event_id="disconnect", status="DISCONNECTED")
            for key in ("raw_metadata", "declared_tool_count", "snapshot_complete", "normalizer_version"):
                changed.pop(key)
            receiver.send(changed)
            from metadata_bridge.storage import read
            state = read(receiver.path, {})
            self.assertFalse(state["sources"][delivery_source_key(events[0])]["available"])
            self.assertTrue(state["sources"][delivery_source_key(events[1])]["available"])

    def test_wrong_owner_ack_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            bridge = Bridge(temp, "pub", "epoch", identity=OWNER)
            bridge.enqueue_snapshot(SOURCE, RAW, snapshot_complete=True, collection_generation=1)
            class WrongAck:
                def send(self, event):
                    return dict(event, identity=dict(OWNER, user_id="other"), result="APPLIED", source_connection_id="00000000-0000-0000-0000-000000000000")
            bridge.deliver_once(WrongAck())
            self.assertEqual(bridge.inspect()["events"][0]["state"], "RETRY")

    def test_legacy_outbox_cannot_be_relabelled(self):
        with tempfile.TemporaryDirectory() as temp:
            old = Bridge(temp, "pub", "epoch")
            old.enqueue_snapshot(SOURCE, RAW, snapshot_complete=True, collection_generation=1)
            with self.assertRaises(ValueError):
                Bridge(temp, "pub", "epoch", identity=OWNER)
