"""Audience-split docs (/docs table of contents + /docs/<page>): a VIEW only.

What is pinned: every real ARSF operation appears on exactly one page and
nowhere else; each page's OpenAPI is the full document's operations copied
unchanged (responses, examples incl. required nulls, security) with nothing
dangling; the two foreign APIs (Static Profile Server resolve, Decision
Engine evaluate) are prose only, never ARSF routes or ARSF paths; docs off
means every new path is 404; and the API itself answers the same with the
docs on as off. Rendering in a browser is NOT tested here (Swagger assets come
from a CDN); see the report for that.
"""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from runtime_api import EvaluationStore, create_app
from runtime_api import docs_views

from test_runtime_api import MCP_REQUEST, _ReceptionOnlySupplier, post

E = "/v1/runtime/evaluations"
ID = E + "/{evaluation_id}"
EXPECTED = {
    "Adapter": {("post", E), ("get", ID), ("get", ID + "/control")},
    "DE": {("get", ID + "/d1")},
    "Enforcement": {("post", ID + "/result")},
    "Internal": {("get", ID + "/pei"), ("get", "/healthz"), ("get", "/readyz")},
}
SWAGGER_PAGES = sorted(EXPECTED)
ALL_PAGES = ["/docs", "/docs/SPServer"] + [f"/docs/{p}" for p in SWAGGER_PAGES] \
    + [f"/docs/{p}/openapi.json" for p in SWAGGER_PAGES]
FOREIGN = ("/v1/capability-profiles/resolve",
           "/v1/capability-profiles/batch-resolve", "/v1/decisions/evaluate")


def _client(docs=True, **kw):
    return TestClient(create_app(EvaluationStore(),
                                 supplier=_ReceptionOnlySupplier(),
                                 enable_docs=docs, **kw))


@pytest.fixture(scope="module")
def client():
    return _client()


@pytest.fixture(scope="module")
def full(client):
    return client.get("/openapi.json").json()


def _ops(spec):
    return {(m, p) for p, ops in spec["paths"].items() for m in ops}


# ------------------------------------------------------- who sees what

def test_each_page_shows_exactly_its_operations(client):
    for page, expected in EXPECTED.items():
        spec = client.get(f"/docs/{page}/openapi.json").json()
        assert _ops(spec) == expected, page


def test_every_real_operation_is_on_exactly_one_page(full):
    pages = [set(map(tuple, docs_views.PAGES[p]["operations"]))
             for p in docs_views.PAGES]
    union = set().union(*pages)
    assert sum(len(p) for p in pages) == len(union)      # no operation twice
    assert union == _ops(full)                           # none missing, none extra
    assert len(union) == 8


def test_the_full_document_is_unchanged_and_lists_no_docs_route(full):
    assert _ops(full) == set().union(*EXPECTED.values())
    assert not any(p.startswith("/docs") for p in full["paths"])


# --------------------------------------------- the views are faithful

def _resolve(spec, ref):
    node = spec
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def _all_refs(node, out):
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            out.append(node["$ref"])
        for v in node.values():
            _all_refs(v, out)
    elif isinstance(node, list):
        for v in node:
            _all_refs(v, out)
    return out


@pytest.mark.parametrize("page", SWAGGER_PAGES)
def test_a_view_copies_operations_and_keeps_refs_and_security_whole(client,
                                                                   full, page):
    spec = client.get(f"/docs/{page}/openapi.json").json()
    assert spec["openapi"] == full["openapi"]
    for method, path in EXPECTED[page]:
        assert spec["paths"][path][method] == full["paths"][path][method]
    for ref in _all_refs(spec, []):
        _resolve(spec, ref)                          # KeyError = dangling $ref
    schemes = spec.get("components", {}).get("securitySchemes", {})
    used = {name for ops in spec["paths"].values() for op in ops.values()
            for req in op.get("security", []) for name in req}
    assert used == set(schemes)                      # none missing, none extra
    for name in used:
        assert schemes[name] == full["components"]["securitySchemes"][name]


def test_bearer_requirements_survive_the_split(client):
    internal = client.get("/docs/Internal/openapi.json").json()
    assert internal["paths"][ID + "/pei"]["get"]["security"] == [
        {"PEIBearerToken": []}]
    assert "security" not in internal["paths"]["/healthz"]["get"]
    de = client.get("/docs/DE/openapi.json").json()
    assert de["paths"][ID + "/d1"]["get"]["security"] == [{"PEIBearerToken": []}]
    enf = client.get("/docs/Enforcement/openapi.json").json()
    assert enf["paths"][ID + "/result"]["post"]["security"] == [
        {"ResultCallbackBearerToken": []}]
    adapter = client.get("/docs/Adapter/openapi.json").json()
    # the Adapter page now carries the control read and ONLY its own scheme
    assert adapter["paths"][ID + "/control"]["get"]["security"] == [
        {"ControlReadBearerToken": []}]
    assert set(adapter["components"]["securitySchemes"]) == {"ControlReadBearerToken"}


def test_examples_with_required_nulls_survive(client):
    de = client.get("/docs/DE/openapi.json").json()
    example = de["paths"][ID + "/d1"]["get"]["responses"]["200"]["content"][
        "application/json"]["example"]
    assert example["policy_evaluation_input"]["authorization"] == {
        "boundary_id": None, "boundary_version": None}
    enf = client.get("/docs/Enforcement/openapi.json").json()
    examples = enf["paths"][ID + "/result"]["post"]["requestBody"]["content"][
        "application/json"]["examples"]
    assert any(ex["value"].get("result", "x") is None for ex in examples.values())


# --------------------------------------------- foreign APIs: prose only

def test_foreign_apis_are_never_arsf_routes(client):
    routes = {getattr(r, "path", "") for r in client.app.routes}
    for path in FOREIGN:
        assert path not in routes
        assert client.post(path, json={}).status_code in (404, 405)
    for page in SWAGGER_PAGES:
        spec = client.get(f"/docs/{page}/openapi.json").json()
        assert not any(p in spec["paths"] for p in FOREIGN)


def test_the_spserver_page_names_the_owner_and_its_sources(client):
    html = client.get("/docs/SPServer").text
    assert "/v1/capability-profiles/resolve" in html
    assert "이 ARSF 서버에 없습니다" in html and "127.0.0.1:8200" in html
    assert "SwaggerUIBundle" not in html                # not a Swagger contract
    assert "batch-resolve</code>도 있지만 ARSF는 사용하지 않습니다" in html
    for source in ("core/capability_supply/client.py", "validate.py",
                   "docs/API_CONTRACT.md", "capability_server/api.py"):
        assert source in html


def test_the_de_page_marks_the_decision_post_as_foreign_and_not_automatic(client):
    info = client.get("/docs/DE/openapi.json").json()["info"]["description"]
    assert "POST /v1/decisions/evaluate" in info
    assert "존재하지 않습니다" in info and "Decision Engine 소유" in info
    assert "접수 ACK" in info and "실행 허가가 아닙니다" in info
    assert "자동 연동 아님" in info


@pytest.mark.parametrize("page, phrase", [
    ("Adapter", "실행 결과 callback은 이 단계에\n없으므로"),
    ("Enforcement", "자동으로 보내는 외부 구성요소는 연결되어 있지"),
])
def test_unimplemented_integration_is_not_claimed(client, page, phrase):
    info = client.get(f"/docs/{page}/openapi.json").json()["info"]["description"]
    assert phrase in info


# ------------------------------------------------- the table of contents

def test_the_index_links_every_page_and_every_link_resolves(client):
    html = client.get("/docs").text
    links = re.findall(r'href="(/docs/[A-Za-z]+)"', html)
    assert sorted(set(links)) == sorted(f"/docs/{p}" for p in docs_views.PAGES)
    for link in set(links):
        assert client.get(link).status_code == 200, link
    assert "SwaggerUIBundle" not in html                # a TOC, not Swagger
    for page in SWAGGER_PAGES:
        ui = client.get(f"/docs/{page}").text
        assert "SwaggerUIBundle" in ui and f"/docs/{page}/openapi.json" in ui


def test_no_real_address_or_token_in_any_page(client):
    text = "".join(client.get(p).text for p in ALL_PAGES)
    emails = set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text))
    assert emails <= {"recipient@example.invalid"}, emails
    assert re.search(r"Bearer\s+(?!<)[A-Za-z0-9._~+/-]{6,}", text) is None


# ------------------------------------------------------- docs switch

@pytest.mark.parametrize("path", ALL_PAGES + ["/openapi.json", "/redoc"])
def test_docs_off_hides_every_docs_path(path):
    assert _client(docs=False).get(path).status_code == 404


def test_docs_on_through_the_environment_too(monkeypatch):
    monkeypatch.setenv("ARSF_API_DOCS", "1")
    c = TestClient(create_app(EvaluationStore(), supplier=_ReceptionOnlySupplier()))
    for path in ALL_PAGES:
        assert c.get(path).status_code == 200, path


# ------------------------------------- the API itself is not affected

def _strip(body):
    # state_epoch is per process generation (two apps = two generations).
    return {k: v for k, v in body.items()
            if k not in ("evaluation_id", "status_url", "received_at", "state_epoch")}


def test_the_api_answers_the_same_with_docs_on_and_off():
    token = {"pei_auth_token": "docs-view-read", "result_auth_token": "docs-view-write"}
    on, off = _client(True, **token), _client(False, **token)
    a, b = post(on, MCP_REQUEST), post(off, MCP_REQUEST)
    assert (a.status_code, _strip(a.json())) == (b.status_code, _strip(b.json()))
    eid_on, eid_off = a.json()["evaluation_id"], b.json()["evaluation_id"]
    for c, eid in ((on, eid_on), (off, eid_off)):
        assert c.get(f"{E}/{eid}/pei").status_code == 401
        assert c.get(f"{E}/{eid}/d1").status_code == 401
        assert c.post(f"{E}/{eid}/result", content=b"{}",
                      headers={"Content-Type": "application/json"}).status_code == 401
        assert c.get(f"{E}/{eid}/pei", headers={
            "Authorization": "Bearer docs-view-read"}).status_code == 409
    dup = b'{"request_id": "a", "request_id": "b"}'
    r_on = on.post(E, content=dup, headers={"Content-Type": "application/json"})
    r_off = off.post(E, content=dup, headers={"Content-Type": "application/json"})
    assert r_on.status_code == r_off.status_code == 400
    assert r_on.json() == r_off.json()
