"""Start-up settings for `python -m runtime_api`: one JSON file, env, CLI.

WHAT THIS DECIDES, AND ONLY THIS. Where the development server listens
(host, port), whether Swagger UI / OpenAPI are served, and which Static
Profile Server it asks (URL, timeout). Nothing here touches PRE evaluation,
PEI/D1 reads, result callbacks, authentication or state transitions.

PRECEDENCE, per setting, highest first:

    1. command-line option     --host / --port / --docs|--no-docs /
                               --profile-server-url / --profile-timeout
    2. environment variable    ARSF_RUNTIME_HOST / ARSF_RUNTIME_PORT /
                               ARSF_API_DOCS / ARSF_PROFILE_SERVER_URL /
                               ARSF_PROFILE_TIMEOUT_SECONDS
    3. JSON file               config/runtime_api.local.json (project-relative,
                               wherever the process was started), or the file
                               named by --config
    4. built-in default        127.0.0.1 : 8200, docs off, no Profile Server,
                               10 s timeout

An empty environment variable counts as unset. A missing default file means
"use the defaults"; a missing --config file is an error.

NO SECRETS IN THE FILE. Tokens stay in ARSF_PEI_AUTH_TOKEN /
ARSF_RESULT_AUTH_TOKEN; a token-like key in the JSON is an unknown key and is
refused like any other. Every error names the setting and the rule it broke,
never the offending value -- a mistyped value may be a pasted secret.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

#: <repo>/config/runtime_api.local.json -- this file is <repo>/core/runtime_api/.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "runtime_api.local.json"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config" / "runtime_api.example.json"

DEFAULTS: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 8200,
    "docs_enabled": False,
    "profile_server_url": None,
    "profile_timeout_seconds": 10.0,
}
KEYS = tuple(DEFAULTS)

ENV = {
    "host": "ARSF_RUNTIME_HOST",
    "port": "ARSF_RUNTIME_PORT",
    "docs_enabled": "ARSF_API_DOCS",
    "profile_server_url": "ARSF_PROFILE_SERVER_URL",
    "profile_timeout_seconds": "ARSF_PROFILE_TIMEOUT_SECONDS",
}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
MAX_TIMEOUT_SECONDS = 300.0


class ConfigError(ValueError):
    """A start-up setting that must stop the server before any socket opens.
    The message names the setting and its source, never its value."""


@dataclass(frozen=True)
class RuntimeSettings:
    host: str
    port: int
    docs_enabled: bool
    profile_server_url: str | None
    profile_timeout_seconds: float
    #: setting -> "cli" | "env" | "file" | "default"
    sources: Mapping[str, str] = field(default_factory=dict)
    #: the JSON file actually read, or None
    config_file: Path | None = None

    @property
    def loopback(self) -> bool:
        return is_loopback(self.host)

    def describe(self) -> dict:
        """For --print-config and the start-up log: no URL path/query can
        hold a secret (validation refuses credentials, query and fragment),
        so the URL is shown as scheme://host:port only."""
        return {
            "config_file": None if self.config_file is None else str(self.config_file),
            "host": self.host, "port": self.port,
            "docs_enabled": self.docs_enabled,
            "profile_server": (None if self.profile_server_url is None
                               else _origin(self.profile_server_url)),
            "profile_timeout_seconds": self.profile_timeout_seconds,
            "sources": dict(self.sources),
        }


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


# --------------------------------------------------------------- validators
# Each takes an already-typed value (from JSON or converted from text) and
# the place it came from, and returns the normalized value or raises.

def _host(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where}: host must be a string")
    host = value.strip()
    if not host:
        raise ConfigError(f"{where}: host must not be empty")
    try:
        ipaddress.ip_address(host.strip("[]"))
        return host.strip("[]")
    except ValueError:
        pass
    if not _HOSTNAME.match(host):
        raise ConfigError(f"{where}: host must be an IP address or a host name")
    return host


def _port(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where}: port must be an integer")
    if not 1 <= value <= 65535:
        raise ConfigError(f"{where}: port must be between 1 and 65535")
    return value


def _docs(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where}: docs_enabled must be true or false")
    return value


def _url(value: Any, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{where}: profile_server_url must be a string or null")
    url = value.strip()
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f"{where}: profile_server_url must be http(s)://host[:port]")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError(f"{where}: profile_server_url must not carry "
                          "credentials, a query or a fragment")
    try:
        parts.port
    except ValueError:
        raise ConfigError(f"{where}: profile_server_url has an invalid port") from None
    return url.rstrip("/")


def _timeout(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}: profile_timeout_seconds must be a number")
    if not (math.isfinite(value) and 0 < value <= MAX_TIMEOUT_SECONDS):
        raise ConfigError(f"{where}: profile_timeout_seconds must be > 0 and "
                          f"<= {MAX_TIMEOUT_SECONDS:g}")
    return float(value)


VALIDATORS = {"host": _host, "port": _port, "docs_enabled": _docs,
              "profile_server_url": _url, "profile_timeout_seconds": _timeout}


# ----------------------------------------------------------- text sources

def _from_text(key: str, text: str, where: str) -> Any:
    """Environment / CLI values arrive as text; convert, then validate."""
    if key == "port":
        try:
            number = int(text.strip(), 10)
        except ValueError:
            raise ConfigError(f"{where}: port must be an integer") from None
        return _port(number, where)
    if key == "profile_timeout_seconds":
        try:
            number = float(text.strip())
        except ValueError:
            raise ConfigError(f"{where}: profile_timeout_seconds must be a number") from None
        return _timeout(number, where)
    if key == "docs_enabled":
        word = text.strip().lower()
        if word in _TRUE:
            return True
        if word in _FALSE:
            return False
        raise ConfigError(f"{where}: must be one of 1/true/yes/on or 0/false/no/off")
    return VALIDATORS[key](text, where)


# ------------------------------------------------------------- the file

def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ConfigError(f"duplicate key {key!r}")
        seen[key] = value
    return seen


def _no_constants(name):
    raise ConfigError("NaN/Infinity are not valid JSON numbers")


def load_file(path: Path) -> dict[str, Any]:
    """Read and validate one settings file. Returns only the keys present."""
    where = f"config file {path.name}"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ConfigError(f"{where}: not found") from None
    except OSError:
        raise ConfigError(f"{where}: cannot be read") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ConfigError(f"{where}: is not UTF-8") from None
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates,
                          parse_constant=_no_constants)
    except ConfigError as exc:
        raise ConfigError(f"{where}: {exc}") from None
    except json.JSONDecodeError as exc:
        # position only: the text around it could be a pasted secret
        raise ConfigError(f"{where}: invalid JSON at line {exc.lineno}, "
                          f"column {exc.colno}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: must be a JSON object")
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {unknown}; allowed: "
                          f"{list(KEYS)} (tokens belong in environment "
                          "variables, never in this file)")
    return {key: VALIDATORS[key](value, f"{where}, key {key!r}")
            for key, value in data.items()}


# ------------------------------------------------------------ resolution

def resolve(cli: Mapping[str, Any] | None = None,
            environ: Mapping[str, str] | None = None,
            config_path: Path | str | None = None) -> RuntimeSettings:
    """CLI > environment > JSON file > defaults, validated per setting.

    `cli` holds only the options the user actually gave (None = not given).
    `config_path` None means the project's default file, read if it exists.
    """
    import os
    cli = {k: v for k, v in (cli or {}).items() if v is not None}
    env = os.environ if environ is None else environ
    if config_path is None:
        path = DEFAULT_CONFIG_PATH
        file_values = load_file(path) if path.is_file() else {}
        used = path if path.is_file() else None
    else:
        path = Path(config_path)
        file_values = load_file(path)
        used = path
    values, sources = {}, {}
    for key in KEYS:
        if key in cli:
            raw = cli[key]
            where = f"command line ({key})"
            values[key] = (_from_text(key, raw, where) if isinstance(raw, str)
                           else VALIDATORS[key](raw, where))
            sources[key] = "cli"
        elif (env.get(ENV[key]) or "").strip():
            values[key] = _from_text(key, env[ENV[key]],
                                     f"environment {ENV[key]}")
            sources[key] = "env"
        elif key in file_values:
            values[key] = file_values[key]
            sources[key] = "file"
        else:
            values[key] = DEFAULTS[key]
            sources[key] = "default"
    return RuntimeSettings(**values, sources=sources, config_file=used)
