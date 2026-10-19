"""The single-call resolve client. Transport only; verification lives next door.

stdlib urllib on purpose: this repository adds no runtime dependency for one
POST, and the server package is never imported (see package docstring).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from typing import Any, Mapping

from .errors import InvalidResponse, ServerUnavailable

ENDPOINT = "/v1/capability-profiles/resolve"
PROFILE_SCHEMA_VERSIONS_SUPPORTED = ("1.0",)

#: Documented so a caller knows the client itself never retries: a retry is a
#: policy, and silent retries can hide a flapping server from the operator.
RETRIES = 0


def resolve_profile(base_url: str, server_id: str, tool_name: str, *,
                    tool_schema_hash: str | None = None,
                    request_id: str | None = None,
                    timeout: float = 10.0,
                    arsf_version: str = "dev") -> tuple[str, dict]:
    """POST one resolve request; return (request_id, decoded JSON body).

    Raises ServerUnavailable for transport errors, timeouts and 5xx, and
    InvalidResponse for bodies that are not a JSON object. 4xx bodies are
    returned to the VALIDATOR as-is only when they are JSON objects carrying
    the contract's error form; everything else raises here.
    """
    rid = request_id or f"arsf-resolve-{uuid.uuid4()}"
    tool: dict[str, Any] = {"mcp_server_id": server_id, "tool_name": tool_name}
    if tool_schema_hash is not None:
        # The request-side binding: the server must answer for THIS schema.
        tool["tool_schema_hash"] = tool_schema_hash
    body = json.dumps({
        "request_id": rid,
        "tool": tool,
        "client": {"arsf_version": arsf_version,
                   "profile_schema_versions_supported":
                       list(PROFILE_SCHEMA_VERSIONS_SUPPORTED)},
    }).encode("utf-8")
    request = urllib.request.Request(
        base_url.rstrip("/") + ENDPOINT, data=body, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        if 400 <= exc.code < 500:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                raise InvalidResponse(
                    f"{tool_name}: HTTP {exc.code} with a non-JSON body") from exc
            raise InvalidResponse(
                f"{tool_name}: the server refused the request "
                f"(HTTP {exc.code}): {payload.get('error', payload)}") from exc
        raise ServerUnavailable(
            f"{tool_name}: the Profile Server answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ServerUnavailable(
            f"{tool_name}: the Profile Server could not be reached: {exc}") from exc
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise InvalidResponse(f"{tool_name}: the response body is not JSON") from exc
    if not isinstance(decoded, dict):
        raise InvalidResponse(f"{tool_name}: the response body is not an object")
    return rid, decoded
