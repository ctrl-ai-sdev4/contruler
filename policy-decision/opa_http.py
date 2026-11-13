"""OPA HTTP transport. Policy data is scoped to each query via Rego `with`.

Never PUT tenant settings into shared data.policy. Only fixed queries from
opa_client are accepted; caller input cannot choose executable Rego text.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MAX_RESPONSE_BYTES = 16 * 1024 * 1024
QUERY_PATHS = {
    "data.ctrlai.main.output": "/v1/query",
    "data.ctrlai.selection.errors": "/v1/query",
}


class HttpFailure(Exception):
    def __init__(self, message, *, timeout=False):
        super().__init__(message)
        self.timeout = timeout


def base_url(value):
    try:
        parts = urllib.parse.urlsplit(value)
        port = parts.port
    except (TypeError, ValueError):
        raise HttpFailure("Invalid OPA HTTP URL") from None
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment
            or parts.path not in ("", "/") or (port is not None and port < 1)):
        raise HttpFailure("OPA URL must be an HTTP(S) server origin")
    return value.rstrip("/")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("Non-finite JSON value")


def request(url, path, *, payload=None, timeout=10.0, raw=None, method=None):
    if raw is not None:
        data, content_type = raw, "text/plain; charset=utf-8"
    elif payload is not None:
        try:
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, UnicodeError):
            raise HttpFailure("OPA request is not valid JSON") from None
        content_type = "application/json"
    else:
        data, content_type = None, "application/json"
    req = urllib.request.Request(base_url(url) + path, data=data,
                                 method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": content_type, "Accept": "application/json"})
    # Do not follow a redirect to another host or route local requests through
    # a machine-wide proxy. This endpoint is configured by the operator.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise HttpFailure(f"OPA HTTP status {exc.code}") from None
    except (TimeoutError, socket.timeout):
        raise HttpFailure("OPA HTTP timeout", timeout=True) from None
    except urllib.error.URLError as exc:
        raise HttpFailure("OPA HTTP connection failed",
                          timeout=isinstance(exc.reason, (TimeoutError, socket.timeout))) from None
    except OSError:
        raise HttpFailure("OPA HTTP connection failed") from None
    if len(body) > MAX_RESPONSE_BYTES:
        raise HttpFailure("OPA HTTP response exceeds size limit")
    if not body:
        return {}
    try:
        return json.loads(body, object_pairs_hook=_pairs, parse_constant=_reject_constant)
    except (ValueError, UnicodeError):
        raise HttpFailure("OPA HTTP response is not valid JSON") from None


def evaluate(url, query, rego_input, policy_data, *, timeout):
    if query not in QUERY_PATHS:
        raise HttpFailure("Unsupported OPA HTTP query")
    try:
        document = (policy_data if isinstance(policy_data, dict)
                    else json.loads(Path(policy_data).read_text(encoding="utf-8")))
        policy = document["policy"]
        if not isinstance(policy, dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise HttpFailure("OPA policy data unavailable or invalid") from None
    response = request(url, QUERY_PATHS[query], timeout=timeout, payload={
        "query": f"result = {query} with input as input.evaluation with data.policy as input.policy",
        "input": {"evaluation": rego_input, "policy": policy},
    })
    try:
        rows = response["result"]
        if not isinstance(rows, list) or len(rows) != 1 or "result" not in rows[0]:
            raise ValueError
        return rows[0]["result"]
    except (TypeError, KeyError, ValueError):
        raise HttpFailure("OPA query is undefined or response shape is invalid") from None


def health(url, *, timeout):
    response = request(url, "/health", timeout=timeout)
    if not isinstance(response, dict):
        raise HttpFailure("OPA health response is invalid")
    return "OPA HTTP"


def verify_rules(url, policy_dir, *, timeout=10.0):
    """Startup correspondence check: every local Rego module must be loaded."""
    response = request(url, "/v1/policies", timeout=timeout)
    try:
        loaded = {m["raw"].replace("\r\n", "\n").strip() for m in response["result"]}
        expected = {p.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
                    for p in Path(policy_dir).rglob("*.rego")}
        if not expected or expected != loaded:
            raise ValueError
    except (KeyError, TypeError, ValueError, OSError):
        raise HttpFailure("OPA rules are missing or differ from local PD rules") from None
