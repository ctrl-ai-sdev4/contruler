"""Standalone loopback ESCALATE fixture, never a real PD or execution service.

Run from the repository root:
    python3 -B adapter/tests/dev_escalate_guard.py

Only the three exact built-in requests in ALLOWED_REQUESTS are supported:
terminal/pwd, terminal/printf of a fixed marker, and read_file of the bundled
non-sensitive text fixture. No optional arguments, path normalization or
command rewriting is performed. LIVE is accepted as existing request syntax,
not authenticated Hermes provenance.
Other requests fail through the Receiver's existing connection-close path;
there is no ALLOW, invented DENY, retry or alternate Failure contract.
The normal Receiver owns request/result validation and the wire-size limit.
No Tool, Hermes, Adapter Hook, external API, configuration or storage is used.
Ctrl-C exits and closes the listening socket. No background thread is started.
"""

from pathlib import Path
import sys
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from enforcement import ctrlai_enforcement as enforcement
from guard_api import receiver


TERMINAL_SMOKE_COMMAND = "printf 'CONTRULER_CTRLAI48_TERMINAL_OK\\n'"
READ_FILE_SMOKE_PATH = ROOT / "adapter/tests/fixtures/ctrlai48_read_file.txt"
ALLOWED_REQUESTS = (
    ("terminal", {"command": "pwd"}),
    ("terminal", {"command": TERMINAL_SMOKE_COMMAND}),
    ("read_file", {"path": str(READ_FILE_SMOKE_PATH)}),
)


def process_request(original):
    """Create a synthetic PD fixture and use the real EN external builder."""
    receiver.validate_request(original)
    if not any(original["tool"] == {"origin": "built_in", "tool_name": name}
               and original["arguments"] == arguments for name, arguments in ALLOWED_REQUESTS):
        raise ValueError("unsupported ESCALATE development request")
    pd_response = {
        **{key: original[key] for key in ("request_id", "session_id", "call_id")},
        "decision_id": "dev-escalate-decision-" + uuid4().hex,
        "evaluation_id": "dev-escalate-evaluation-" + uuid4().hex,
        "decision": "ESCALATE",
        "message": {
            "title": "CONTRULER 개발용 합성 ESCALATE",
            "risks": ["개발용 합성 PD 응답이며 실제 정책 평가를 수행하지 않았습니다."],
            "unchecked": ["실제 Hermes CLI 표시와 실행 차단은 별도 검증 대상입니다."],
            "synthetic": True,
        },
    }
    return enforcement.build_escalate_adapter_result(
        original_call=original, pd_response=pd_response)


def main():
    with receiver.DevelopmentReceiver(host="127.0.0.1", processor=process_request) as server:
        print("CONTRULER development fixture: synthetic ESCALATE only; no real PD evaluation.", flush=True)
        print(f"ESCALATE_GUARD_PORT={server.server_port}", flush=True)
        print(f"ESCALATE_GUARD_URL=http://127.0.0.1:{server.server_port}{receiver.PATH}", flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
