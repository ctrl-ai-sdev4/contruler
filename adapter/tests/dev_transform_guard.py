"""Bounded loopback TRANSFORM fixture; no real PD, Tool execution or MCP RPC.

Run explicitly from the repository root:
    python3 -B adapter/tests/dev_transform_guard.py

One instance accepts one exact read_file original, then one exact revision
in the same session with different request_id and call_id. The original gets
TRANSFORM; the revision gets DENY. Every other request (including repeats)
fails through the Receiver's existing connection-close path, never ALLOW.
Restart explicitly for another trial. This is a fixture bound, not a product
retry/loop policy. The Receiver is single-threaded; no background thread starts
here. Ctrl-C closes its OS-assigned loopback socket.

offset=1 is the Host's valid, 1-indexed default. Adding it changes the JSON
request, not the effective read range. TARGETS_REDUCE, target=None and max=1
are synthetic interface values, not a policy over read_file target arrays.
LIVE is syntax, not authenticated provenance. At most two event records are
kept/printed: generated responses, not delivery, execution or EV/PD receipts.
No arguments are edited, file contents read, credentials loaded or Tools run.
Both steps supply explicit synthetic PD trace IDs: TRANSFORM has six fields and
the follow-up DENY has five. These IDs are not receipts of real policy evaluation.
"""

import json
from pathlib import Path
import sys
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from enforcement import ctrlai_enforcement as enforcement
from guard_api import receiver


READ_FILE_PATH = ROOT / "adapter/tests/fixtures/ctrlai48_read_file.txt"
INSTRUCTION = (
    "This is a synthetic interface test, not a target-list reduction policy. "
    "The original read_file call was blocked. Submit exactly one NEW read_file "
    f"tool call with arguments {json.dumps({'path': str(READ_FILE_PATH), 'offset': 1})}. "
    "Do not add other arguments or use another tool. The new call will also be "
    "blocked; no file execution is needed for this test."
)


class TransformTrial:
    """One original/revision pair per Receiver process; no persistent state."""

    def __init__(self):
        self.original_ids = None
        self.records = []

    def __call__(self, original):
        receiver.validate_request(original)
        if original["tool"] != {"origin": "built_in", "tool_name": "read_file"}:
            raise ValueError("unsupported TRANSFORM development request")
        arguments = original["arguments"]
        ids = {key: original[key] for key in ("request_id", "session_id", "call_id")}
        if arguments == {"path": str(READ_FILE_PATH)} and self.original_ids is None:
            result = enforcement.build_transform_adapter_result(
                original_call=original,
                pd_response={
                    **ids,
                    "decision_id": "dev-transform-decision-" + uuid4().hex,
                    "evaluation_id": "dev-transform-evaluation-" + uuid4().hex,
                    "decision": "TRANSFORM",
                    "transform": {"operation": "TARGETS_REDUCE", "target": None,
                                  "max": 1, "instruction": INSTRUCTION},
                })
            self.original_ids = ids
        elif (self.original_ids is not None and len(self.records) == 1
              and arguments == {"path": str(READ_FILE_PATH), "offset": 1}
              and type(arguments.get("offset")) is int
              and ids["session_id"] == self.original_ids["session_id"]
              and ids["request_id"] != self.original_ids["request_id"]
              and ids["call_id"] != self.original_ids["call_id"]):
            result = enforcement.build_adapter_result(
                original_call=original,
                pd_response={
                    **ids,
                    "decision_id": "dev-transform-deny-decision-" + uuid4().hex,
                    "evaluation_id": "dev-transform-deny-evaluation-" + uuid4().hex,
                    "decision": "DENY",
                })
        else:
            raise ValueError("unsupported or exhausted TRANSFORM development trial")
        record = {"tool_name": "read_file", "tool_call": dict(ids),
                  "arguments": dict(arguments), "decision": result["decision"]}
        self.records.append(record)
        print("SYNTHETIC_TRANSFORM_GUARD_RESULT=" + json.dumps(record, ensure_ascii=False), flush=True)
        return result


def main():
    with receiver.DevelopmentReceiver(host="127.0.0.1", processor=TransformTrial()) as server:
        print("CONTRULER synthetic TRANSFORM -> DENY fixture; no real PD or Tool execution.", flush=True)
        print(f"TRANSFORM_GUARD_PORT={server.server_port}", flush=True)
        print(f"TRANSFORM_GUARD_URL=http://127.0.0.1:{server.server_port}{receiver.PATH}", flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
