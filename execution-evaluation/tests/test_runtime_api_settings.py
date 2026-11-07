"""Start-up settings for `python -m runtime_api` (core/runtime_api/settings.py,
__main__.py): JSON file, environment, command line, defaults.

Only start-up is under test: which host/port/docs/Profile Server the process
would use, and that a bad setting stops it BEFORE anything is served. The
server is never started here -- `main()` gets a stub instead of uvicorn, so
"no socket was opened" is checked directly (the stub is never called).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runtime_api import __main__ as entry
from runtime_api import settings as rs

ROOT = Path(__file__).resolve().parents[1]
SECRET = "s3cr3t-value-that-must-not-leak"
ORIGINAL_DEFAULT = rs.DEFAULT_CONFIG_PATH      # before any test patches it
PATHS = {("post", "/v1/runtime/evaluations"),
         ("get", "/v1/runtime/evaluations/{evaluation_id}"),
         ("get", "/v1/runtime/evaluations/{evaluation_id}/pei"),
         ("get", "/v1/runtime/evaluations/{evaluation_id}/d1"),
         ("get", "/v1/runtime/evaluations/{evaluation_id}/control"),
         ("post", "/v1/runtime/evaluations/{evaluation_id}/result"),
         ("get", "/healthz"), ("get", "/readyz")}


@pytest.fixture(autouse=True)
def no_developer_file(tmp_path, monkeypatch):
    """Never read a developer's real runtime_api.local.json in tests."""
    monkeypatch.setattr(rs, "DEFAULT_CONFIG_PATH", tmp_path / "absent.local.json")


class Stub:
    def __init__(self):
        self.calls = []

    def __call__(self, app, host, port):
        self.calls.append((app, host, port))


def _write(tmp_path, data, name="runtime_api.local.json"):
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data),
                    encoding="utf-8")
    return path


def _main(argv=(), env=None, capsys=None):
    stub = Stub()
    code = entry.main(list(argv), environ=env or {}, serve=stub)
    return code, stub


# --------------------------------------------------------------- defaults

def test_no_file_means_the_old_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = rs.resolve({}, {})
    assert (s.host, s.port, s.docs_enabled, s.profile_server_url,
            s.profile_timeout_seconds) == ("127.0.0.1", 8200, False, None, 10.0)
    assert set(s.sources.values()) == {"default"} and s.config_file is None
    code, stub = _main()
    assert code == 0
    app, host, port = stub.calls[0]
    assert (host, port) == ("127.0.0.1", 8200)
    client = TestClient(app)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/healthz").json() == {"status": "UP"}


def test_the_default_file_is_project_relative_not_cwd_relative():
    assert ORIGINAL_DEFAULT == ROOT / "config" / "runtime_api.local.json"
    assert ORIGINAL_DEFAULT.is_absolute() and rs.PROJECT_ROOT == ROOT


def test_the_default_file_is_found_from_any_working_directory(tmp_path,
                                                              monkeypatch):
    path = _write(tmp_path, {"port": 8311, "docs_enabled": True})
    monkeypatch.setattr(rs, "DEFAULT_CONFIG_PATH", path)
    elsewhere = tmp_path / "somewhere" / "else"
    elsewhere.mkdir(parents=True)
    monkeypatch.chdir(elsewhere)
    s = rs.resolve({}, {})
    assert s.port == 8311 and s.docs_enabled and s.config_file == path


# ------------------------------------------------------- the file applies

def test_the_json_file_alone_changes_host_port_docs_and_supply(tmp_path,
                                                               monkeypatch):
    path = _write(tmp_path, {"host": "0.0.0.0", "port": 8300,
                             "docs_enabled": True,
                             "profile_server_url": "http://127.0.0.1:8000/",
                             "profile_timeout_seconds": 3})
    monkeypatch.setattr(rs, "DEFAULT_CONFIG_PATH", path)
    code, stub = _main()
    assert code == 0
    app, host, port = stub.calls[0]
    assert (host, port) == ("0.0.0.0", 8300)
    assert app.state.supplier.base_url == "http://127.0.0.1:8000"
    assert app.state.supplier.timeout == 3.0
    client = TestClient(app)
    assert client.get("/docs").status_code == 200        # table of contents
    assert "swagger-ui" in client.get("/docs/Adapter").text
    spec = client.get("/openapi.json").json()
    shown = {(m, p) for p, ops in spec["paths"].items() for m in ops}
    assert shown == PATHS                    # every real endpoint, nothing else
    assert client.get("/redoc").status_code == 404


def test_docs_false_in_the_file_keeps_docs_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "DEFAULT_CONFIG_PATH",
                        _write(tmp_path, {"docs_enabled": False}))
    _, stub = _main()
    assert TestClient(stub.calls[0][0]).get("/docs").status_code == 404


def test_the_example_file_is_valid_and_holds_no_secret_keys():
    values = rs.load_file(rs.EXAMPLE_CONFIG_PATH)
    assert set(values) == set(rs.KEYS)
    assert values["host"] == "127.0.0.1" and values["port"] == 8200
    text = rs.EXAMPLE_CONFIG_PATH.read_text("utf-8").lower()
    assert "token" not in text and "password" not in text


def test_the_local_file_is_git_ignored_inside_this_project():
    rules = (ROOT / ".gitignore").read_text("utf-8").splitlines()
    assert "config/runtime_api.local.json" in [r.strip() for r in rules]


# ------------------------------------------------------------- precedence

def test_cli_beats_env_beats_file_beats_default(tmp_path):
    path = _write(tmp_path, {"host": "127.0.0.2", "port": 8301,
                             "docs_enabled": False,
                             "profile_server_url": "http://127.0.0.1:8001",
                             "profile_timeout_seconds": 4})
    env = {"ARSF_RUNTIME_HOST": "127.0.0.3", "ARSF_RUNTIME_PORT": "8302",
           "ARSF_API_DOCS": "1", "ARSF_PROFILE_SERVER_URL": "http://127.0.0.1:8002",
           "ARSF_PROFILE_TIMEOUT_SECONDS": "5"}
    only_file = rs.resolve({}, {}, path)
    assert (only_file.host, only_file.port, only_file.docs_enabled,
            only_file.profile_server_url, only_file.profile_timeout_seconds) == (
        "127.0.0.2", 8301, False, "http://127.0.0.1:8001", 4.0)
    env_over = rs.resolve({}, env, path)
    assert (env_over.host, env_over.port, env_over.docs_enabled,
            env_over.profile_server_url, env_over.profile_timeout_seconds) == (
        "127.0.0.3", 8302, True, "http://127.0.0.1:8002", 5.0)
    assert set(env_over.sources.values()) == {"env"}
    cli_over = rs.resolve({"host": "127.0.0.4", "port": "8303",
                           "docs_enabled": False,
                           "profile_server_url": "http://127.0.0.1:8003",
                           "profile_timeout_seconds": "6"}, env, path)
    assert (cli_over.host, cli_over.port, cli_over.docs_enabled,
            cli_over.profile_server_url, cli_over.profile_timeout_seconds) == (
        "127.0.0.4", 8303, False, "http://127.0.0.1:8003", 6.0)
    assert set(cli_over.sources.values()) == {"cli"}


def test_precedence_is_per_setting_and_parser_defaults_hide_nothing(tmp_path):
    """An option the user did not type must not override the file: the
    argparse defaults are None, so only --port wins here."""
    path = _write(tmp_path, {"host": "127.0.0.9", "port": 8304,
                             "docs_enabled": True})
    code, stub = _main(["--config", str(path), "--port", "8305"],
                       env={"ARSF_API_DOCS": ""})        # empty = unset
    assert code == 0
    app, host, port = stub.calls[0]
    assert (host, port) == ("127.0.0.9", 8305)
    assert TestClient(app).get("/docs").status_code == 200   # still the file's
    code, stub = _main(["--config", str(path), "--no-docs"])
    assert TestClient(stub.calls[0][0]).get("/docs").status_code == 404


def test_the_old_arsf_api_docs_switch_still_works():
    _, stub = _main(env={"ARSF_API_DOCS": "1"})
    assert TestClient(stub.calls[0][0]).get("/docs").status_code == 200
    _, stub = _main(env={"ARSF_API_DOCS": "0"})
    assert TestClient(stub.calls[0][0]).get("/docs").status_code == 404


def test_supply_limits_still_come_from_their_environment_variables(tmp_path):
    _, stub = _main(["--profile-server-url", "http://127.0.0.1:8000"],
                    env={"ARSF_SUPPLY_MAX_JOBS": "2",
                         "ARSF_CATALOGUE_TTL_SECONDS": "30"})
    supplier = stub.calls[0][0].state.supplier
    assert (supplier.max_concurrent_jobs, supplier.catalogue_ttl) == (2, 30.0)


# ------------------------------------------- refusals, before any socket

BAD_FILES = [
    ("{not json", "invalid JSON"),
    ("[1, 2]", "must be a JSON object"),
    ('{"port": 8200, "port": 8201}', "duplicate key"),
    ('{"profile_timeout_seconds": NaN}', "NaN/Infinity"),
    ({"pei_auth_token": SECRET}, "unknown key"),
    ({"docs": True}, "unknown key"),
    ({"host": ""}, "host must not be empty"),
    ({"host": "   "}, "host must not be empty"),
    ({"host": 127001}, "host must be a string"),
    ({"host": "bad host!"}, "IP address or a host name"),
    ({"port": "8200"}, "port must be an integer"),
    ({"port": True}, "port must be an integer"),
    ({"port": 8200.5}, "port must be an integer"),
    ({"port": 0}, "between 1 and 65535"),
    ({"port": 65536}, "between 1 and 65535"),
    ({"docs_enabled": "yes"}, "true or false"),
    ({"docs_enabled": 1}, "true or false"),
    ({"profile_server_url": "ftp://127.0.0.1"}, "http(s)"),
    ({"profile_server_url": f"http://user:{SECRET}@127.0.0.1:8000"},
     "credentials"),
    ({"profile_server_url": f"http://127.0.0.1:8000/?k={SECRET}"}, "credentials"),
    ({"profile_server_url": 8000}, "string or null"),
    ({"profile_timeout_seconds": 0}, "> 0"),
    ({"profile_timeout_seconds": -1}, "> 0"),
    ({"profile_timeout_seconds": 1e9}, "> 0"),
    ({"profile_timeout_seconds": "10"}, "must be a number"),
    ({"profile_timeout_seconds": False}, "must be a number"),
]


@pytest.mark.parametrize("content, message", BAD_FILES)
def test_a_bad_file_stops_start_up_without_leaking(tmp_path, capsys, content,
                                                    message):
    path = _write(tmp_path, content)
    code, stub = _main(["--config", str(path)])
    err = capsys.readouterr()
    assert code == 2 and stub.calls == []           # nothing was served
    assert message in err.err
    assert SECRET not in err.err + err.out


@pytest.mark.parametrize("env, message", [
    ({"ARSF_RUNTIME_PORT": "abc"}, "ARSF_RUNTIME_PORT: port must be an integer"),
    ({"ARSF_RUNTIME_PORT": "70000"}, "between 1 and 65535"),
    ({"ARSF_RUNTIME_HOST": " "}, None),              # blank = unset -> default
    ({"ARSF_API_DOCS": "maybe"}, "ARSF_API_DOCS"),
    ({"ARSF_PROFILE_TIMEOUT_SECONDS": "nan"}, "profile_timeout_seconds"),
    ({"ARSF_PROFILE_TIMEOUT_SECONDS": "0"}, "profile_timeout_seconds"),
    ({"ARSF_PROFILE_SERVER_URL": f"http://u:{SECRET}@h:1"}, "credentials"),
    ({"ARSF_SUPPLY_MAX_JOBS": "x"}, "ARSF_SUPPLY_MAX_JOBS"),
    ({"ARSF_CBASE_JSON": "[1]"}, "C_base"),
])
def test_bad_environment_stops_start_up(capsys, env, message):
    code, stub = _main(env=env)
    err = capsys.readouterr().err
    if message is None:
        assert code == 0 and stub.calls[0][1] == "127.0.0.1"
        return
    assert code == 2 and stub.calls == [] and message in err
    assert SECRET not in err


@pytest.mark.parametrize("argv, message", [
    (["--port", "x"], "port must be an integer"),
    (["--port", "0"], "between 1 and 65535"),
    (["--host", ""], "host must not be empty"),
    (["--profile-timeout", "-3"], "profile_timeout_seconds"),
    (["--profile-server-url", "file:///etc/passwd"], "http(s)"),
])
def test_bad_command_line_stops_start_up(capsys, argv, message):
    code, stub = _main(argv)
    assert code == 2 and stub.calls == []
    assert message in capsys.readouterr().err


def test_a_missing_explicit_config_file_is_an_error(tmp_path, capsys):
    code, stub = _main(["--config", str(tmp_path / "nope.json")])
    assert code == 2 and stub.calls == []
    assert "not found" in capsys.readouterr().err


# ----------------------------------------------------------------- tokens

def test_equal_tokens_stop_start_up_without_printing_them(capsys):
    code, stub = _main(env={"ARSF_PEI_AUTH_TOKEN": SECRET,
                            "ARSF_RESULT_AUTH_TOKEN": SECRET})
    err = capsys.readouterr()
    assert code == 2 and stub.calls == []
    assert "must differ" in err.err and SECRET not in err.err + err.out


def test_tokens_are_read_from_the_environment_only(tmp_path, capsys):
    env = {"ARSF_PEI_AUTH_TOKEN": "read-" + SECRET,
           "ARSF_RESULT_AUTH_TOKEN": "write-" + SECRET}
    code, stub = _main(["--print-config"], env=env)
    out = capsys.readouterr().out
    assert code == 0 and stub.calls == []           # --print-config serves nothing
    shown = json.loads(out)
    assert shown["endpoints"] == {"pei_and_d1_reads": "enabled",
                                  "result_callback": "enabled",
                                  "control_reads": "disabled (503)"}
    assert SECRET not in out
    _, stub = _main(env=env)
    client = TestClient(stub.calls[0][0])
    probe = client.get("/v1/runtime/evaluations/eval-x/pei",
                       headers={"Authorization": f"Bearer read-{SECRET}"})
    assert probe.status_code == 404                  # token accepted, id unknown


def test_print_config_shows_sources_and_only_the_url_origin(tmp_path, capsys):
    path = _write(tmp_path, {"profile_server_url": "http://127.0.0.1:8000/v1"})
    code, _ = _main(["--config", str(path), "--print-config", "--port", "8400"])
    shown = json.loads(capsys.readouterr().out)
    assert code == 0
    assert shown["profile_server"] == "http://127.0.0.1:8000"
    assert shown["sources"]["port"] == "cli"
    assert shown["sources"]["profile_server_url"] == "file"
    assert shown["config_file"] == str(path)


# ----------------------------------------------------------- non-loopback

def test_a_network_address_is_allowed_but_warned_about(caplog):
    with caplog.at_level(logging.WARNING):
        code, stub = _main(["--host", "0.0.0.0"])
    assert code == 0 and stub.calls[0][1] == "0.0.0.0"
    assert "NON-loopback" in caplog.text and "no TLS" in caplog.text


def test_loopback_names_are_recognised():
    for host in ("127.0.0.1", "localhost", "::1", "127.5.6.7"):
        assert rs.is_loopback(host)
    for host in ("0.0.0.0", "192.168.0.10", "example.test"):
        assert not rs.is_loopback(host)


def test_importing_the_entry_point_opens_nothing():
    # uvicorn is imported only inside _serve(); importing defines, never binds
    assert "uvicorn" not in vars(entry)
    assert callable(entry.main)
