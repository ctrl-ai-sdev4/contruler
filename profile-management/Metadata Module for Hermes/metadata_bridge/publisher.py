import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from .storage import encode

class DeliveryError(Exception):
    def __init__(self, code, retryable, retry_after=None):
        super().__init__(code)
        self.code, self.retryable, self.retry_after = code, retryable, retry_after

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class HttpPublisher:
    def __init__(self, base_url, token, timeout=30):
        url = urlsplit(base_url)
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("HTTPS required except localhost")
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("Invalid base URL")
        self.base_url, self.token, self.timeout = base_url.rstrip("/"), token, timeout

    def send(self, event):
        suffix = "snapshots" if event["event_type"] == "TOOL_SNAPSHOT" else "source-status"
        request = Request(self.base_url + "/v1/tool-metadata/" + suffix,
                          data=encode(event).encode("utf-8"), method="POST",
                          headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token})
        try:
            with build_opener(NoRedirect).open(request, timeout=self.timeout) as response:
                if response.status == 202:
                    raise DeliveryError("PENDING", True)
                return json.loads(response.read(1024*1024))
        except HTTPError as exc:
            code = "HTTP_" + str(exc.code)
            try:
                body = json.loads(exc.read(65536))
                code = body.get("error", {}).get("code", code)
            except (ValueError, AttributeError):
                pass
            delay = None
            value = exc.headers.get("Retry-After")
            if value:
                try:
                    delay = max(0, int(value))
                except ValueError:
                    try:
                        delay = max(0, (parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds())
                    except (ValueError, TypeError):
                        pass
            raise DeliveryError(code, exc.code == 429 or exc.code >= 500, delay) from None
        except (URLError, TimeoutError, OSError):
            raise DeliveryError("NETWORK_ERROR", True) from None
