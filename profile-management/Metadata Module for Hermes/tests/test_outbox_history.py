import copy
import gzip
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from metadata_bridge import Bridge, JsonReceiver
from metadata_bridge.contracts import source_key
from metadata_bridge.history import archive_completed
from metadata_bridge.storage import encode, write

SOURCE = {"tool_origin": "MCP", "mcp_server_id": "history-test", "source_version": None}
RAW = [{"name": "lookup", "description": "x" * 600, "inputSchema": {"type": "object"}}]
OWNER = {"company_id": "test-company", "user_id": "test-user", "device_id": "test-device"}


class OutboxHistoryTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "work"
        root.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bridge = Bridge(self.root / "module", "pub", "epoch")
        self.receiver = JsonReceiver(self.root / "server", {source_key(SOURCE): ("pub", "epoch")})

    def enqueue(self, generation, bridge=None):
        return (bridge or self.bridge).enqueue_snapshot(SOURCE, RAW, snapshot_complete=True, collection_generation=generation)

    def completed(self, count=4):
        for generation in range(1, count + 1):
            self.enqueue(generation)
            self.bridge.deliver_once(self.receiver)
        return self.bridge.inspect()

    def archived(self):
        return [row for p in (self.bridge.path.parent / "ack-history").glob("*.json.gz")
                for row in json.loads(gzip.decompress(p.read_bytes()))["events"]]

    def test_archive_is_lossless_and_keeps_checkpoint_and_latest(self):
        before = self.completed()
        after = archive_completed(self.bridge.path, before)
        self.assertEqual(after["sources"], before["sources"])
        self.assertEqual(after["events"], before["events"][-1:])
        self.assertEqual(self.archived(), before["events"][:-1])
        self.assertEqual(self.bridge.inspect(), before)  # caller commits atomically

    def test_restart_keeps_identity_epoch_generation_and_next_sequence(self):
        bridge = Bridge(self.root / "owned", "pub", "epoch", identity=OWNER, archive_after_events=2)
        class Ack:
            def send(self, event):
                return dict(event, result="APPLIED", source_connection_id="00000000-0000-0000-0000-000000000000")
        for n in range(1, 8):
            self.enqueue(n, bridge)
            bridge.deliver_once(Ack())
        before = bridge.inspect()
        restarted = Bridge(bridge.path.parent, "pub", "epoch", identity=OWNER, archive_after_events=2)
        receipt = self.enqueue(8, restarted)
        self.assertEqual(receipt["source_sequence"], 8)
        self.assertEqual(before["sources"][source_key(SOURCE)], {"sequence": 7, "generation": 7, "epoch": "epoch"})
        self.assertEqual(restarted.inspect()["identity"], OWNER)
        with self.assertRaises(ValueError):
            Bridge(bridge.path.parent, "pub", "epoch", identity=dict(OWNER, user_id="other"))

    def test_preserves_all_non_ack_and_unvalidated_ack(self):
        state = self.completed()
        original = copy.deepcopy(state["events"][-1])
        retained = []
        for name in ("QUEUED", "RETRY", "HELD", "STALE"):
            row = copy.deepcopy(original);row["state"] = name;retained.append(row)
        forged = copy.deepcopy(original);forged["response"]["event_id"] = "wrong";retained.append(forged)
        state["events"] += retained
        after = archive_completed(self.bridge.path, state, keep_latest=False)
        self.assertEqual(after["events"], retained)
        self.assertEqual(after["sources"], state["sources"])

    def test_keeps_latest_snapshot_and_status_for_each_source(self):
        self.completed(2)
        for n in (3, 4):
            self.bridge.enqueue_status(SOURCE, "CONNECTED", collection_generation=n)
            self.bridge.deliver_once(self.receiver)
        state = self.bridge.inspect()
        after = archive_completed(self.bridge.path, state)
        self.assertEqual([r["request"]["source_sequence"] for r in after["events"]], [2, 4])

    def test_capacity_reclaimed_before_new_sequence_is_committed(self):
        before = self.completed(8)
        maximum = len(encode(before).encode())
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", max_bytes=maximum, archive_after_bytes=maximum)
        receipt = self.enqueue(9, bridge)
        self.assertEqual(receipt["source_sequence"], 9)
        self.assertLess(len(encode(bridge.inspect()).encode()), maximum)
        self.assertEqual(bridge.inspect()["events"][-1]["state"], "QUEUED")

    def test_large_event_can_archive_latest_ack_to_make_room(self):
        before = self.completed(1)
        maximum = len(encode(before).encode()) + 10
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", max_bytes=maximum)
        self.enqueue(2, bridge)
        self.assertEqual(len(bridge.inspect()["events"]), 1)
        self.assertEqual(bridge.inspect()["events"][0]["request"]["source_sequence"], 2)
        self.assertEqual(self.archived(), before["events"])

    def test_pending_capacity_failure_never_resets_sequence_or_drops_work(self):
        self.enqueue(1)
        before = self.bridge.path.read_bytes()
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", max_bytes=len(before) + 10)
        with self.assertRaisesRegex(ValueError, "Outbox capacity exceeded"):
            self.enqueue(2, bridge)
        self.assertEqual(self.bridge.path.read_bytes(), before)
        self.assertFalse((self.bridge.path.parent / "ack-history").exists())

    def test_failed_archive_preserves_active_and_refuses_unsafe_enqueue(self):
        self.completed(4)
        before = self.bridge.path.read_bytes()
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", max_bytes=len(before) + 10)
        with patch("metadata_bridge.history._write_verified_archive", side_effect=OSError("test")):
            with self.assertRaises(ValueError):
                self.enqueue(5, bridge)
        self.assertEqual(self.bridge.path.read_bytes(), before)
        self.assertEqual(bridge.archive_error, "OSError")

    def test_failed_maintenance_does_not_lose_successful_ack(self):
        self.completed(2)
        self.enqueue(3)
        self.bridge.archive_after_events = 1
        with patch("metadata_bridge.history._write_verified_archive", side_effect=OSError("test")):
            self.bridge.deliver_once(self.receiver)
        self.assertTrue(all(r["state"] == "ACKNOWLEDGED" for r in self.bridge.inspect()["events"]))

    def test_ack_persists_when_post_ack_compaction_replace_fails(self):
        self.completed(2)
        self.enqueue(3)
        self.bridge.archive_after_events = 1
        calls = []
        def failing_second_write(path, state):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("active replacement failed")
            write(path, state)
        with patch("metadata_bridge.bridge.write", side_effect=failing_second_write):
            self.bridge.deliver_once(self.receiver)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(r["state"] == "ACKNOWLEDGED" for r in self.bridge.inspect()["events"]))
        self.assertEqual(self.enqueue(4)["source_sequence"], 4)

    def test_directory_sync_failure_retains_active_and_archive_can_be_reused(self):
        self.completed(4)
        before = self.bridge.path.read_bytes()
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", max_bytes=len(before) + 10)
        with patch("metadata_bridge.history._sync_directory", side_effect=OSError("sync failed")):
            with self.assertRaises(ValueError):self.enqueue(5, bridge)
        self.assertEqual(self.bridge.path.read_bytes(), before)
        self.assertEqual(self.enqueue(5, bridge)["source_sequence"], 5)
        self.assertEqual(len(list((self.bridge.path.parent / "ack-history").glob("*.gz"))), 1)

    def test_crash_before_active_replace_reuses_same_verified_archive(self):
        before = self.completed()
        first = archive_completed(self.bridge.path, before)
        paths = list((self.bridge.path.parent / "ack-history").glob("*.gz"))
        second = archive_completed(self.bridge.path, before)
        self.assertEqual(first, second)
        self.assertEqual(paths, list((self.bridge.path.parent / "ack-history").glob("*.gz")))
        paths[0].write_bytes(b"corrupt")
        with self.assertRaises((OSError, EOFError)):
            archive_completed(self.bridge.path, before)
        self.assertEqual(self.bridge.inspect(), before)

    def test_active_replace_failure_leaves_original_and_restart_can_continue(self):
        before = self.completed()
        self.bridge.archive_after_events = 1
        with patch("metadata_bridge.bridge.write", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                self.enqueue(5)
        self.assertEqual(self.bridge.inspect(), before)
        restarted = Bridge(self.bridge.path.parent, "pub", "epoch", archive_after_events=1)
        self.assertEqual(self.enqueue(5, restarted)["source_sequence"], 5)

    def test_same_request_retried_after_lost_ack_executes_receiver_once(self):
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", archive_after_events=1)
        self.enqueue(1, bridge)
        seen = []
        receiver = self.receiver
        class Lost:
            def send(self, event):
                seen.append(copy.deepcopy(event))
                receiver.send(event)
                raise OSError("lost ACK")
        bridge.deliver_once(Lost())
        state = bridge.inspect();state["events"][0]["next_attempt"] = 0;write(bridge.path, state)
        restarted = Bridge(bridge.path.parent, "pub", "epoch", archive_after_events=1)
        restarted.deliver_once(receiver)
        self.assertEqual(restarted.inspect()["events"][0]["request"], seen[0])
        self.assertEqual(restarted.inspect()["events"][0]["state"], "ACKNOWLEDGED")
        self.assertEqual(len(json.loads(receiver.path.read_text())["events"]), 1)

    def test_enqueue_while_delivery_waits_cannot_archive_inflight_work(self):
        self.completed(3)
        self.enqueue(4)
        started, release = threading.Event(), threading.Event()
        receiver = self.receiver
        errors = []
        class Waiting:
            def send(self, event):
                started.set()
                if not release.wait(5):raise RuntimeError("test timeout")
                return receiver.send(event)
        def deliver():
            try:self.bridge.deliver_once(Waiting())
            except Exception as exc:errors.append(type(exc).__name__)
        thread = threading.Thread(target=deliver)
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.bridge.archive_after_events = 1
            self.enqueue(5)
            self.assertIn(4, [r["request"]["source_sequence"] for r in self.bridge.inspect()["events"]])
        finally:
            release.set();thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.bridge.deliver_once(receiver)
        self.assertEqual(self.bridge.inspect()["sources"][source_key(SOURCE)]["sequence"], 5)
        self.assertEqual(len(json.loads(receiver.path.read_text())["events"]), 5)

    def test_repeated_snapshot_cycles_remain_bounded_and_all_history_is_preserved(self):
        bridge = Bridge(self.bridge.path.parent, "pub", "epoch", archive_after_events=4)
        for generation in range(1, 41):
            self.enqueue(generation, bridge);bridge.deliver_once(self.receiver)
            self.assertLessEqual(len(bridge.inspect()["events"]), 4)
        all_rows = self.archived() + bridge.inspect()["events"]
        self.assertEqual(sorted(r["request"]["source_sequence"] for r in all_rows), list(range(1, 41)))

    def test_invalid_limits_rejected(self):
        for kwargs in ({"max_bytes": 0}, {"archive_after_bytes": True}, {"archive_after_events": -1}):
            with self.assertRaises(ValueError):Bridge(self.root / "invalid", "pub", "epoch", **kwargs)
