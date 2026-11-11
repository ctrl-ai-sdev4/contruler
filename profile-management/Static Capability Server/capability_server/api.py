import json
import logging
from urllib.parse import parse_qs, unquote, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .errors import InvalidRequest, ServerError
from .models import BatchResolveRequest, ResolveRequest, nonempty_string

ENDPOINT = "/v1/capability-profiles/resolve"
BATCH_ENDPOINT = "/v1/capability-profiles/batch-resolve"
MAX_BODY_BYTES = 1024 * 1024
LOG = logging.getLogger(__name__)


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"Non-JSON number: {value}")


def create_http_server(service, host="127.0.0.1", port=8000, push=None):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def _send(self, status, body):
            payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _error(self, status, code, message, request_id=None):
            self._send(status, {"request_id": request_id, "status": code,
                                "error": {"code": code, "message": message, "retryable": False}})

        def _query_context(self, url):
            query = parse_qs(url.query, keep_blank_values=True)
            if any(len(v) != 1 for v in query.values()):
                raise InvalidRequest("Query parameters must be unique.")
            query = {k: v[0] for k, v in query.items()}
            if hasattr(service, "for_identity"):
                from .identity import FIELDS
                owner = {k: query.pop(k) for k in FIELDS if k in query}
                target = service.for_identity(owner, query.pop("source_connection_id", None))
                return target, query
            if any(k in query for k in ("company_id", "user_id", "device_id", "source_connection_id")):
                raise InvalidRequest("This server is not running in identity-scoped mode.")
            return service, query

        def do_GET(self):
            try:
                url = urlsplit(self.path)
                path = url.path
                prefix = "/v1/capability-profiles/catalogues/"
                target, query = (service, {}) if path in {"/healthz", "/readyz"} else self._query_context(url)
                if path == "/v1/tool-metadata/state" and push is not None:
                    push.authenticate(self.headers.get("Authorization"))
                    if hasattr(push, "state_for_identity"):
                        if query:
                            raise InvalidRequest("Unsupported state query fields.")
                        self._send(200, push.state_for_identity(target.identity, target.repository.cid))
                    else:
                        with push.lock:
                            self._send(200, push.state())
                elif path == "/healthz":
                    self._send(200, {"status": "UP"})
                elif path == "/readyz":
                    status, body = service.readiness()
                    self._send(status, body)
                elif path == prefix + "active" and hasattr(target, "active"):
                    self._send(200, target.active(query))
                elif path.startswith(prefix) and hasattr(target, "catalogue"):
                    if query:
                        raise InvalidRequest("Unsupported Catalogue query fields.")
                    self._send(200, target.catalogue(unquote(path[len(prefix):])))
                elif hasattr(target, "version") and path.startswith("/v1/capability-profiles/"):
                    parts = path.split("/")
                    if len(parts) != 6 or parts[4] != "versions":
                        self._error(404, "ENDPOINT_NOT_FOUND", "Endpoint not found.")
                    else:
                        if query:
                            raise InvalidRequest("Unsupported Profile query fields.")
                        self._send(200, target.version(unquote(parts[3]), unquote(parts[5])))
                else:
                    self._error(404, "ENDPOINT_NOT_FOUND", "Endpoint not found.")
            except ServerError as exc:
                self._send(exc.status, exc.as_dict())
            except Exception:
                LOG.exception("Unexpected catalogue lookup failure")
                self._error(500, "INTERNAL_ERROR", "Unexpected server error.")

        def do_POST(self):
            push_paths = {"/v1/tool-metadata/snapshots":"TOOL_SNAPSHOT", "/v1/tool-metadata/source-status":"SOURCE_STATUS"}
            is_push = push is not None and self.path in push_paths
            if self.path not in {ENDPOINT, BATCH_ENDPOINT} and not is_push:
                self._error(404, "ENDPOINT_NOT_FOUND", "Endpoint not found.")
                return
            request_id = None
            try:
                if is_push:
                    push.authenticate(self.headers.get("Authorization"))
                if self.headers.get("Transfer-Encoding"):
                    raise InvalidRequest("Transfer-Encoding is not supported; send Content-Length.")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1:
                    raise InvalidRequest("Exactly one Content-Length header is required.")
                try:
                    size = int(lengths[0])
                except ValueError as exc:
                    raise InvalidRequest("Content-Length must be an integer.") from exc
                if size <= 0:
                    raise InvalidRequest("A JSON request body is required.")
                if size > MAX_BODY_BYTES:
                    self._error(413, "REQUEST_TOO_LARGE", "Request body exceeds 1 MiB.")
                    return
                if self.headers.get_content_type() != "application/json":
                    self._error(415, "UNSUPPORTED_MEDIA_TYPE", "Use application/json.")
                    return
                try:
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise ValueError("Incomplete body.")
                    body = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicate_keys, parse_constant=reject_constant)
                except (ValueError, UnicodeError, RecursionError, TimeoutError) as exc:
                    raise InvalidRequest("Request body must be complete UTF-8 JSON without duplicate keys.") from exc
                if isinstance(body, dict) and nonempty_string(body.get("request_id")):
                    request_id = body["request_id"]
                if is_push:
                    self._send(200, push.apply(body, push_paths[self.path]))
                    return
                target = service
                if hasattr(service, "for_identity"):
                    if not isinstance(body, dict):
                        raise InvalidRequest("A JSON object is required.")
                    target = service.for_identity(body.get("identity"), body.get("source_connection_id"))
                    body = {k: v for k, v in body.items() if k not in {"identity", "source_connection_id"}}
                if self.path == BATCH_ENDPOINT:
                    request = BatchResolveRequest.from_request(body)
                    self._send(200, target.batch_resolve(request))
                else:
                    request = ResolveRequest.from_request(body)
                    self._send(200, target.resolve(request))
            except ServerError as exc:
                if exc.status >= 500:
                    LOG.exception("Profile resolve failed: %s", exc.cause_code or exc.code)
                self._send(exc.status, exc.as_dict(request_id))
            except Exception:
                LOG.exception("Unexpected profile resolve failure")
                self._error(500, "INTERNAL_ERROR", "Unexpected server error.", request_id)

        def log_message(self, fmt, *args):
            LOG.info("%s %s", self.address_string(), fmt % args)

    return ThreadingHTTPServer((host, port), Handler)
