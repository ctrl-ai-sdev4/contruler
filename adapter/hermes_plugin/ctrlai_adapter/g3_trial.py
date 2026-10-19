"""Opt-in terminal/pwd Mock receipt trial; not Guard Decision or Enforcement.

Trusted local process settings only:
  CTRLAI_ADAPTER_G3_TEST_ENABLED: absent or "0" disables; exactly "1" enables.
  CTRLAI_ADAPTER_G3_TEST_PORT: explicit ASCII decimal port 1..65535 when enabled.
Other explicit activation values/config errors block the trial terminal call.
Host is always 127.0.0.1. Nothing runs at import or plugin registration.
The existing sender's 2-second default is socket inactivity, NOT a total
budget. Hermes may abandon a callback worker while its send/read continues.
A late Mock ACK cannot establish Tool execution or replace a timed-out result.
"""

import os

from .hermes_registry import observe_loaded_terminal_identity
from .mock_transport import send_mock_request
from .request import build_request, validate_request
from .terminal_identity import TerminalIdentityObservation


_IDS = ("request_id", "session_id", "call_id")
_BLOCK_MESSAGE = "CTRL+AI G3 trial failed; Mock receipt is unconfirmed (not a Guard Decision)."


def _block():
    return {"action": "block", "message": _BLOCK_MESSAGE}


def _test_port():
    flag = os.environ.get("CTRLAI_ADAPTER_G3_TEST_ENABLED")
    if flag is None or (type(flag) is str and flag == "0"):
        return None
    if type(flag) is not str or flag != "1":
        raise ValueError("invalid G3 test activation")
    value = os.environ.get("CTRLAI_ADAPTER_G3_TEST_PORT")
    if (type(value) is not str or not 1 <= len(value) <= 5
            or not value.isascii() or not value.isdecimal()):
        raise ValueError("invalid G3 test port")
    port = int(value)
    if not 1 <= port <= 65535:
        raise ValueError("invalid G3 test port")
    return port


def _is_pwd(arguments):
    return (type(arguments) is dict and len(arguments) == 1
            and all(type(key) is str for key in arguments)
            and type(arguments.get("command")) is str
            and arguments["command"] == "pwd")


def _ack_matches(ack, expected_ids):
    return (type(ack) is dict and all(type(key) is str for key in ack)
            and set(ack) == {"mock_received", *_IDS}
            and ack["mock_received"] is True
            and all(type(ack[name]) is str and ack[name] == expected
                    for name, expected in zip(_IDS, expected_ids)))


def run_terminal_trial(*, session_id, tool_call_id, args):
    """Called only by the terminal Hook branch; no direct Tool execution occurs.

    Identity is lookup-time only. LIVE labels this Hook path, not completed
    execution/authentication. Synthetic unit calls do not prove real Hermes
    observation. Failures return a Hermes block directive with static text.
    Valid Mock receipt returns None, never a Guard ALLOW. No retry is made.
    """
    try:
        port = _test_port()
        if port is None:
            return None
        if not _is_pwd(args):
            return _block()
        identity = observe_loaded_terminal_identity()
        if type(identity) is not TerminalIdentityObservation or identity.matches_at_lookup is not True:
            return _block()
        request = build_request(
            session_id=session_id, call_id=tool_call_id,
            tool={"origin": "built_in", "tool_name": "terminal"},
            arguments=args, data_source="LIVE",
        )
        validate_request(request)
        # Reject changes during identity lookup/build; later execution can
        # still differ, since neither Handler nor execution args are pinned.
        if not _is_pwd(request["arguments"]):
            return _block()
        expected_ids = tuple(request[name] for name in _IDS)
        ack = send_mock_request(request, host="127.0.0.1", port=port)
        if not _ack_matches(ack, expected_ids):
            return _block()
        return None
    except (Exception, SystemExit):
        # Hermes can echo callback errors. Never expose underlying exceptions.
        return _block()
