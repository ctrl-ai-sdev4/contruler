"""OpenAPI / Swagger UI: off by default, and when on, TRUE.

The documents are checked against the running API: documented request
examples must be accepted, the documented request schema must agree with the
raw-bytes validator on a battery of bodies, and every real response produced
here must validate against the schema documented for its status code. The
raw-bytes validator itself must stay in charge (duplicate keys, NaN, size).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

from capability_supply import hashing
from evaluation import load_metadata
from profiler.classifier import classify_tools
from profiler.loader import default_config
from runtime_api import EvaluationEngine, EvaluationStore, ProfileSupplier, create_app
from runtime_api.validation import MAX_BODY_BYTES

import test_capability_supply as cs
from test_runtime_api import (BUILT_IN_REQUEST, MCP_REQUEST,
                              _ReceptionOnlySupplier, post)
from test_runtime_api_p1 import _CountingProfileServer

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "/v1/runtime/evaluations"
TOKEN = "docs-test-token"
RESULT_PATH = ENDPOINT + "/{evaluation_id}/result"
D1_PATH = ENDPOINT + "/{evaluation_id}/d1"
CONTROL_PATH = ENDPOINT + "/{evaluation_id}/control"
OPERATIONS = {("get", "/healthz"), ("get", "/readyz"), ("post", ENDPOINT),
              ("get", ENDPOINT + "/{evaluation_id}"),
              ("get", ENDPOINT + "/{evaluation_id}/pei"),
              ("get", D1_PATH),
              ("get", CONTROL_PATH),
              ("post", RESULT_PATH)}


def _app(*, docs=True, store=None, supplier=None, token=None, **kw):
    return TestClient(create_app(store or EvaluationStore(),
                                 supplier=supplier or _ReceptionOnlySupplier(),
                                 engine=EvaluationEngine(),
                                 pei_auth_token=token, enable_docs=docs, **kw),
                      raise_server_exceptions=True)


@pytest.fixture(scope="module")
def spec():
    return _app().get("/openapi.json").json()


def _op(spec, method, path):
    return spec["paths"][path][method]


def _schema(spec, method, path, status):
    return _op(spec, method, path)["responses"][str(status)]["content"][
        "application/json"]["schema"]


def _conforms(spec, method, path, response):
    """The real response validates against the schema documented for its
    status, and an error code is one the docs list for that status."""
    status = response.status_code
    documented = _op(spec, method, path)["responses"]
    assert str(status) in documented, f"{method} {path}: {status} undocumented"
    body = response.json()
    jsonschema.Draft202012Validator(_schema(spec, method, path, status)).validate(body)
    if isinstance(body, dict) and "error" in body:
        content = documented[str(status)]["content"]["application/json"]
        codes = {ex["value"]["error"]["code"]
                 for ex in content.get("examples", {}).values()}
        assert body["error"]["code"] in codes, (
            f"{status} {body['error']['code']} not among documented {codes}")


# ------------------------------------------------------ off by default

def test_docs_are_not_exposed_by_default(monkeypatch):
    monkeypatch.delenv("ARSF_API_DOCS", raising=False)
    client = TestClient(create_app(EvaluationStore(),
                                   supplier=_ReceptionOnlySupplier()))
    for path in ("/docs", "/openapi.json", "/redoc", "/docs/oauth2-redirect"):
        assert client.get(path).status_code == 404, path


@pytest.mark.parametrize("value,exposed", [("1", True), ("true", True),
                                           ("0", False), ("", False),
                                           ("no", False)])
def test_docs_follow_the_environment_switch(monkeypatch, value, exposed):
    monkeypatch.setenv("ARSF_API_DOCS", value)
    client = TestClient(create_app(EvaluationStore(),
                                   supplier=_ReceptionOnlySupplier()))
    assert (client.get("/openapi.json").status_code == 200) is exposed
    assert (client.get("/docs").status_code == 200) is exposed
    assert client.get("/redoc").status_code == 404


# ------------------------------------------------------- what is shown

def test_exactly_the_implemented_operations_are_documented(spec):
    shown = {(m, p) for p, ops in spec["paths"].items() for m in ops}
    assert shown == OPERATIONS


def test_no_unreachable_422_is_advertised(spec):
    text = json.dumps(spec)
    assert '"422"' not in text and "HTTPValidationError" not in text


def test_documented_status_codes(spec):
    expected = {("post", ENDPOINT): {"202", "400", "409", "413", "503"},
                ("get", ENDPOINT + "/{evaluation_id}"): {"200", "404"},
                ("get", ENDPOINT + "/{evaluation_id}/pei"):
                    {"200", "401", "404", "409", "503"},
                ("get", D1_PATH): {"200", "401", "404", "409", "503"},
                ("get", CONTROL_PATH): {"200", "401", "404", "503"},
                ("get", "/healthz"): {"200"},
                ("get", "/readyz"): {"200", "503"},
                ("post", RESULT_PATH):
                    {"200", "400", "401", "404", "409", "413", "503"}}
    for (m, p), codes in expected.items():
        assert set(_op(spec, m, p)["responses"]) == codes, (m, p)


def test_not_an_execution_permission_is_stated(spec):
    assert "Not an execution permission" in spec["info"]["description"]
    for m, p in (("post", ENDPOINT), ("get", ENDPOINT + "/{evaluation_id}"),
                 ("get", ENDPOINT + "/{evaluation_id}/pei"),
                 ("get", D1_PATH), ("post", RESULT_PATH)):
        description = _op(spec, m, p)["description"]
        for term in ("Not an execution permission", "`202`",
                     "`PROFILE_READY`", "`PEI_READY`", "`RESULT_RECORDED`"):
            assert term in description, (p, term)
    # the control read is the ONE operation that serves a directive; it says
    # so, and says that it is an instruction, not an execution fact
    control = _op(spec, "get", CONTROL_PATH)["description"]
    assert "not an execution fact" in control and "DECISION_SOURCE_UNCONFIGURED" in control


def test_pei_auth_is_documented(spec):
    op = _op(spec, "get", ENDPOINT + "/{evaluation_id}/pei")
    assert op["security"] == [{"PEIBearerToken": []}]
    scheme = spec["components"]["securitySchemes"]["PEIBearerToken"]
    assert scheme["type"] == "http" and scheme["scheme"] == "bearer"
    assert "Authentication required" in op["description"]
    # the result callback has its OWN scheme, never the PEI one
    result_op = _op(spec, "post", RESULT_PATH)
    assert result_op["security"] == [{"ResultCallbackBearerToken": []}]
    assert "Authentication required" in result_op["description"]
    assert spec["components"]["securitySchemes"]["ResultCallbackBearerToken"][
        "scheme"] == "bearer"
    # /d1 carries the same evidence, so the same (read) scheme as /pei
    d1_op = _op(spec, "get", D1_PATH)
    assert d1_op["security"] == [{"PEIBearerToken": []}]
    assert "Authentication required" in d1_op["description"]
    # the control read has its own (third) scheme, distinct from both
    control_op = _op(spec, "get", CONTROL_PATH)
    assert control_op["security"] == [{"ControlReadBearerToken": []}]
    assert "Authentication required" in control_op["description"]
    assert spec["components"]["securitySchemes"]["ControlReadBearerToken"][
        "scheme"] == "bearer"
    # other operations carry no auth requirement
    for m, p in OPERATIONS - {("get", ENDPOINT + "/{evaluation_id}/pei"),
                              ("get", D1_PATH), ("post", RESULT_PATH),
                              ("get", CONTROL_PATH)}:
        assert "security" not in _op(spec, m, p)


def test_examples_carry_no_real_address_body_or_token(spec):
    text = json.dumps(spec, ensure_ascii=False)
    emails = set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text))
    assert emails == {"recipient@example.invalid"}, emails
    assert re.search(r"Bearer\s+(?!<token>)[A-Za-z0-9._~+/-]{6,}", text) is None
    for secret in (TOKEN, "test-internal-token", "live-test-token",
                   "example-corp"):
        assert secret not in text
    body_example = _op(spec, "post", ENDPOINT)["requestBody"]["content"][
        "application/json"]["examples"]["mcp_synthetic"]["value"]
    assert body_example["context"]["data_source"] == "SYNTHETIC"
    assert body_example["arguments"]["body"].startswith("SYNTHETIC")


# ------------------------------- documented request == validated request

def _request_schema(spec):
    return _op(spec, "post", ENDPOINT)["requestBody"]["content"][
        "application/json"]["schema"]


def test_documented_request_examples_are_accepted(spec):
    validator = jsonschema.Draft202012Validator(_request_schema(spec))
    examples = _op(spec, "post", ENDPOINT)["requestBody"]["content"][
        "application/json"]["examples"]
    client = _app()
    for name, example in examples.items():
        validator.validate(example["value"])
        response = post(client, example["value"])
        assert response.status_code == 202, name
        _conforms(spec, "post", ENDPOINT, response)


def _variants():
    m = MCP_REQUEST
    yield "valid_mcp", m
    yield "valid_built_in", BUILT_IN_REQUEST
    yield "extra_top_field", {**m, "decision": "ALLOW"}
    yield "missing_context", {k: v for k, v in m.items() if k != "context"}
    yield "unknown_origin", {**m, "tool": {"origin": "plugin", "tool_name": "x"}}
    yield "mcp_without_server", {**m, "tool": {"origin": "mcp",
                                               "tool_name": "x"}}
    yield "built_in_with_server", {**m, "tool": {"origin": "built_in",
                                                 "tool_name": "x",
                                                 "mcp_server_id": "s"}}
    yield "blank_request_id", {**m, "request_id": "   "}
    yield "empty_call_id", {**m, "call_id": ""}
    yield "tool_name_not_string", {**m, "tool": {**m["tool"], "tool_name": 7}}
    yield "arguments_list", {**m, "arguments": ["a"]}
    yield "bad_data_source", {**m, "context": {**m["context"], "data_source": "PROD"}}
    yield "context_extra", {**m, "context": {**m["context"], "x": 1}}
    yield "no_continuity", {**m, "context": {"data_source": "LIVE"}}
    yield "bad_continuity", {**m, "context": {**m["context"], "continuity": {"session_start": 1}}}
    yield "tool_extra", {**m, "tool": {**m["tool"], "version": "1"}}


@pytest.mark.parametrize("name,body", list(_variants()))
def test_schema_and_validator_agree(spec, name, body):
    schema_ok = jsonschema.Draft202012Validator(
        _request_schema(spec)).is_valid(body)
    response = post(_app(), body)
    assert (response.status_code == 202) is schema_ok, (
        f"{name}: docs say {'valid' if schema_ok else 'invalid'}, "
        f"API answered {response.status_code}")
    _conforms(spec, "post", ENDPOINT, response)


def test_raw_bytes_rules_stay_in_charge_with_docs_on(spec):
    client = _app()
    raw = json.dumps(MCP_REQUEST)
    duplicate = raw[:-1] + ', "request_id": "again"}'
    nan = raw.replace('"arguments": {', '"arguments": {"n": NaN, ', 1)
    for label, content, ctype in (
            ("duplicate_key", duplicate, "application/json"),
            ("nan", nan, "application/json"),
            ("content_type", raw, "text/plain")):
        r = client.post(ENDPOINT, content=content.encode(),
                        headers={"Content-Type": ctype})
        assert r.status_code == 400, label
        assert r.json()["error"]["code"] == "INVALID_REQUEST"
        _conforms(spec, "post", ENDPOINT, r)
    big = client.post(ENDPOINT, content=b"{" + b" " * MAX_BODY_BYTES + b"}",
                      headers={"Content-Type": "application/json"})
    assert big.status_code == 413
    _conforms(spec, "post", ENDPOINT, big)
    # and the prose admits what the schema cannot express
    description = _request_schema(spec)["description"]
    for term in ("duplicate JSON object keys", "NaN/Infinity", "lone surrogates",
                 str(MAX_BODY_BYTES)):
        assert term in description, term


# ------------------------------- documented responses == real responses

def test_reception_responses_match_their_docs(spec):
    store = EvaluationStore(max_evaluations=1)
    client = _app(store=store)
    first = post(client, MCP_REQUEST)
    _conforms(spec, "post", ENDPOINT, first)
    changed = {**MCP_REQUEST, "arguments": {"x": "different"}}
    _conforms(spec, "post", ENDPOINT, post(client, changed))            # 409
    other = {**MCP_REQUEST, "session_id": "s-2", "call_id": "c-2"}
    _conforms(spec, "post", ENDPOINT, post(client, other))              # 503
    _conforms(spec, "get", "/readyz", client.get("/readyz"))             # 503
    _conforms(spec, "get", "/healthz", client.get("/healthz"))
    url = first.json()["status_url"]
    _conforms(spec, "get", ENDPOINT + "/{evaluation_id}", client.get(url))
    _conforms(spec, "get", ENDPOINT + "/{evaluation_id}",
              client.get(ENDPOINT + "/eval-missing"))                   # 404
    _conforms(spec, "get", "/readyz", _app().get("/readyz"))             # 200


def test_failed_status_matches_its_docs(spec):
    client = _app(supplier=ProfileSupplier(synchronous=True), token=TOKEN)
    body = post(client, BUILT_IN_REQUEST).json()
    status = client.get(body["status_url"])
    assert status.json()["failure"]["code"] == "UNSUPPORTED_TOOL_ORIGIN"
    _conforms(spec, "get", ENDPOINT + "/{evaluation_id}", status)
    pei = client.get(body["status_url"] + "/pei",
                     headers={"Authorization": f"Bearer {TOKEN}"})
    assert pei.json()["error"]["code"] == "EVALUATION_FAILED"
    _conforms(spec, "get", ENDPOINT + "/{evaluation_id}/pei", pei)


def test_pei_guard_responses_match_their_docs(spec):
    path = ENDPOINT + "/{evaluation_id}/pei"
    disabled = _app(token=None)
    eid = post(disabled, MCP_REQUEST).json()["evaluation_id"]
    _conforms(spec, "get", path, disabled.get(f"{ENDPOINT}/{eid}/pei"))  # 503
    client = _app(token=TOKEN)
    eid = post(client, MCP_REQUEST).json()["evaluation_id"]
    _conforms(spec, "get", path, client.get(f"{ENDPOINT}/{eid}/pei"))    # 401
    auth = {"Authorization": f"Bearer {TOKEN}"}
    not_ready = client.get(f"{ENDPOINT}/{eid}/pei", headers=auth)        # 409
    assert not_ready.json()["error"]["code"] == "PEI_NOT_READY"
    _conforms(spec, "get", path, not_ready)
    _conforms(spec, "get", path,
              client.get(f"{ENDPOINT}/eval-missing/pei", headers=auth))  # 404


@pytest.fixture(scope="module")
def records():
    tools = load_metadata(ROOT / "examples" / "metadata" / "google_workspace_tools.json")
    corpus = hashing.metadata_hash(tools)
    by_name = {t["name"]: t for t in tools}
    return {c["tool"]: cs.build_record(c, by_name[c["tool"]], corpus)
            for c in classify_tools(tools, default_config(),
                                    server="google_workspace")}


def test_pei_ready_response_matches_its_docs(spec, records):
    with _CountingProfileServer(records) as server:
        client = _app(supplier=ProfileSupplier(server.url, synchronous=True),
                      token=TOKEN)
        body = post(client, MCP_REQUEST).json()
        assert body["status"] == "PEI_READY"
        status = client.get(body["status_url"])
        _conforms(spec, "get", ENDPOINT + "/{evaluation_id}", status)
        pei = client.get(body["status_url"] + "/pei",
                         headers={"Authorization": f"Bearer {TOKEN}"})
        assert pei.status_code == 200
        _conforms(spec, "get", ENDPOINT + "/{evaluation_id}/pei", pei)
        assert pei.json()["stage"] == "PRE_EXECUTION"


# ------------------------------------------------------------------ /d1

def test_d1_responses_match_their_docs(spec, records):
    auth = {"Authorization": f"Bearer {TOKEN}"}
    with _CountingProfileServer(records) as server:
        client = _app(supplier=ProfileSupplier(server.url, synchronous=True),
                      token=TOKEN)
        eid = post(client, MCP_REQUEST).json()["evaluation_id"]
        ok = client.get(f"{ENDPOINT}/{eid}/d1", headers=auth)
        assert ok.status_code == 200
        _conforms(spec, "get", D1_PATH, ok)                              # 200
        assert set(ok.json()) == {"request_id", "policy_evaluation_input"}
        _conforms(spec, "get", D1_PATH, client.get(f"{ENDPOINT}/{eid}/d1"))  # 401
        _conforms(spec, "get", D1_PATH,
                  client.get(f"{ENDPOINT}/eval-missing/d1", headers=auth))  # 404
    disabled = _app(supplier=_ReceptionOnlySupplier())
    eid = post(disabled, MCP_REQUEST).json()["evaluation_id"]
    _conforms(spec, "get", D1_PATH, disabled.get(f"{ENDPOINT}/{eid}/d1"))   # 503
    pending = _app(token=TOKEN)
    eid = post(pending, MCP_REQUEST).json()["evaluation_id"]
    r = pending.get(f"{ENDPOINT}/{eid}/d1", headers=auth)
    assert r.json()["error"]["code"] == "PEI_NOT_READY"
    _conforms(spec, "get", D1_PATH, r)                                      # 409


def test_d1_example_keeps_its_required_nulls_and_validates(spec):
    example = _op(spec, "get", D1_PATH)["responses"]["200"]["content"][
        "application/json"]["example"]
    authorization = example["policy_evaluation_input"]["authorization"]
    assert authorization == {"boundary_id": None, "boundary_version": None}
    jsonschema.Draft202012Validator(_schema(spec, "get", D1_PATH, 200)
                                    ).validate(example)
    de = (ROOT.parent / "policy-decision" / "docs" / "contract"
          / "pei-1.1.schema.json")
    if de.is_file():
        jsonschema.Draft202012Validator(
            json.loads(de.read_text("utf-8"))).validate(example)
