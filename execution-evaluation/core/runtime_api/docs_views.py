"""Audience-split documentation for the Runtime API (docs only, no behaviour).

WHAT THIS IS. A table of contents at `/docs` and one page per CALLER:

    /docs/Adapter      Adapter -> ARSF          Swagger: PRE receipt, status
    /docs/SPServer     ARSF -> Static Profile   read-only integration guide
    /docs/DE           ARSF /d1 -> Decision     Swagger: /d1 (+ explanation)
    /docs/Enforcement  executor -> ARSF         Swagger: result callback
    /docs/Internal     operator / verification  Swagger: /pei, /healthz, /readyz

Each Swagger page loads `/docs/<page>/openapi.json`, a FILTERED VIEW of the one
real OpenAPI document (`/openapi.json`, unchanged): the same operations, the
same responses and examples, with components pruned to what those operations
reference. No endpoint is re-implemented and no route is added to the API; all
routes here are `include_in_schema=False` and exist only when docs are on.

WHAT IS NEVER SHOWN AS AN ARSF OPERATION. The Static Profile Server's
`POST /v1/capability-profiles/resolve` and the Decision Engine's
`POST /v1/decisions/evaluate` belong to those servers. They appear only as
prose (with their source files named), never as a path of this API -- so they
cannot be "tried out" against ARSF, and a test checks they are not routes.

NOT ACCESS CONTROL. Splitting the pages hides nothing: `/openapi.json` still
lists every operation, and every endpoint keeps exactly its own auth.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from .openapi_docs import NOT_PERMISSION

E = "/v1/runtime/evaluations"
ID = E + "/{evaluation_id}"

#: page -> (operations shown, title, direction, one-line purpose)
PAGES: dict[str, dict[str, Any]] = {
    "Adapter": {
        "operations": [("post", E), ("get", ID), ("get", ID + "/control")],
        "title": "Adapter → ARSF",
        "direction": "Adapter (Hermes pre_tool_call hook) → ARSF",
        "summary": "PRE 요청 접수, 평가 상태 조회, 최종 통제 결과 조회 (ARSF 제공 API)",
    },
    "SPServer": {
        "operations": [],
        "title": "ARSF → Static Profile Server",
        "direction": "ARSF → Static Profile Server (상대 서버 소유 API)",
        "summary": "ARSF가 호출하는 POST /v1/capability-profiles/resolve 통합 안내 "
                   "(Swagger 아님, 읽기 전용)",
    },
    "DE": {
        "operations": [("get", ID + "/d1")],
        "title": "ARSF → Decision Engine",
        "direction": "D1 조회(ARSF 제공) → 검증용 클라이언트 → Decision Engine (상대 서버 소유)",
        "summary": "D1 v1.1 요청 본문 조회와 Decision 전달 경계",
    },
    "Enforcement": {
        "operations": [("post", ID + "/result")],
        "title": "실행 결과 → ARSF",
        "direction": "실행 여부를 확인한 구성요소 → ARSF",
        "summary": "실행 결과 callback (ARSF 제공 API)",
    },
    "Internal": {
        "operations": [("get", ID + "/pei"), ("get", "/healthz"),
                       ("get", "/readyz")],
        "title": "Internal / 운영",
        "direction": "운영자·내부 검증 → ARSF",
        "summary": "PEI 조회(Bearer 필요), 생존·준비 상태 (ARSF 제공 API)",
    },
}

_BACK = "[← 문서 목차 (/docs)](/docs)"
_NOT_ACCESS = ("문서를 나눈 것은 접근 제한이 아닙니다. 전체 OpenAPI는 `/openapi.json`에 "
               "그대로 있고, 각 API의 인증 요구는 바뀌지 않았습니다.")

DESCRIPTIONS = {
    "Adapter": f"""{_BACK}

**호출 방향:** Adapter → ARSF. 아래 두 작업은 이 ARSF 서버가 제공합니다.

- `POST {E}` — PRE(실행 전) 요청 접수. `202 RECEIVED`(또는 이미 진행된 상태)는
  **수신 확인이며 tool 실행 허가가 아닙니다.** 응답에 decision·directive가 없습니다.
- `GET {ID}` — 평가 상태와 안전한 진단만 조회합니다(인수·PEI 미반환).

- `GET {ID}/control` — **최종 통제 결과** 조회(Bearer `ARSF_CONTROL_AUTH_TOKEN`, PEI·결과
  토큰과 별개). PEI_READY 이후 첫 조회가 이 평가의 D1을 Decision 공급자에 넘기고 실제
  Enforcement 모듈의 결과를 **한 번만** 보관하며, 이후 조회는 같은 본문을 돌려줍니다.
  본문은 `control_schema_version` "1.0"(2026-11-02)인 `{{control_schema_version,
  evaluation_id, control_status, result, failure}}`입니다. 이전 9키 본문과 **호환되지 않습니다**.
  PENDING은 `result`·`failure`가 모두 null, READY는 `result`에 EN 정상 결과, FAILED는
  `failure`만 있습니다. 정상 결과는 ALLOW/CONTINUE, DENY/BLOCK,
  ESCALATE/REQUEST_USER_DECISION + `message`, TRANSFORM/REQUEST_REVISION + `transform`이며
  모두 `tool_call`·`decision_id`·`evaluation_id`를 담습니다. ESCALATE·TRANSFORM을 DENY나
  BLOCK으로 바꾸지 않습니다. 승인·수정 워크플로는 아직 없으므로 ALLOW/CONTINUE 외에는
  원본을 실행하지 않습니다. Decision 공급자 미설정(기본값)이면 항상
  FAILED(`DECISION_SOURCE_UNCONFIGURED`)입니다. PD가 Decision을 못 만들면 `failure`에 PD의
  원래 코드와 retryable(PD가 true일 때만 true)을 담고, PD 감사 정보는 서버 안에만 둡니다.

**구현된 사실과 연동 경계 (2026-11-02):**
Adapter `pre_intake` 모드는 202 접수 뒤 항상 차단하고, `policy` 모드는 개발 Receiver의
HTTP 200 결정 응답만 받습니다. `guard_control` 모드(Adapter 쪽)는 202 접수 →
`evaluation_id` 보관 → 전체 deadline 안에서 `GET {ID}/control` 반복 조회 → 버전 1.0 확인 →
READY + ALLOW/CONTINUE + ID 일치일 때만 계속을 반환합니다. ESCALATE·TRANSFORM은 정상
결과로 받아 보관하지만 승인·수정 워크플로가 없어 원본은 실행하지 않습니다.
실행 결과 callback은 이 단계에
없으므로 PEI_READY 호출은 pending으로 남고 같은 세션의 다음 PRE는 `SESSION_BUSY`입니다.

{NOT_PERMISSION}

{_NOT_ACCESS}""",
    "DE": f"""{_BACK}

**호출 방향:** ① 호출자가 이 ARSF 서버의 `GET {ID}/d1`로 D1 본문을 읽고,
② 별도 **검증용 클라이언트**(`core/decision_submit`, `python -B -m decision_submit
--evaluation-id …`)가 그 바이트를 그대로 Decision Engine에 보냅니다.

이 페이지의 Swagger 작업은 ①뿐입니다. ②의 대상은 **Decision Engine 소유** API이며
이 ARSF 서버(기본 `127.0.0.1:8200`)에는 **존재하지 않습니다**:

```
POST /v1/decisions/evaluate          (Decision Engine, 예: http://127.0.0.1:8002)
Content-Type: application/json
Authorization: Bearer <Decision 서비스 토큰>     ← ARSF 읽기 토큰과 다른 값
본문: /d1 응답 바이트 그대로 (재직렬화·필드 추가 없음)

HTTP 202  {{"request_id", "evaluation_id", "session_id", "call_id", "status": "ACCEPTED"}}
```

- `202 ACCEPTED`는 **접수 ACK**입니다. Decision 결과를 담지 않고, ALLOW가 아니며,
  tool 실행 허가가 아닙니다(Decision은 Enforcement로만 전달).
- 클라이언트는 ACK의 네 ID가 제출한 D1과 같을 때만 성공으로 봅니다. 자동 재시도 없음.
- **자동 연동 아님:** ARSF 서버는 D1을 어디에도 보내지 않습니다. 검증용 클라이언트는
  사람이 명시적으로 실행합니다. Decision 측 계약(10.1)은 1차 Guard 내부 연동을
  Orchestrator의 함수 호출로 정하고 HTTP 서버를 단독 검증 경로로 둡니다.
- Decision 쪽 계약의 소유·출처: `policy-decision/server.py`,
  `policy-decision/docs/contract/Decision_API_계약_v0.1.md`,
  `policy-decision/docs/contract/pei-1.1.schema.json`. 이 페이지는 그것을 대신하지 않습니다.

{NOT_PERMISSION}

{_NOT_ACCESS}""",
    "Enforcement": f"""{_BACK}

**호출 방향:** 실제 실행 여부를 확인한 신뢰된 구성요소 → ARSF.

`POST {ID}/result`는 PRE로 평가된 호출이 **실제로 실행됐는지**(`EXECUTED` /
`NOT_EXECUTED` / `EXECUTION_UNKNOWN`)와 결과를 받아, 그 세션의 상태를 정확히 한 번
`S(t) → S(t+1)`로 갱신하는 callback입니다. `EXECUTED`의 결과만 증거로 읽고, 나머지는
시도 기록으로만 남습니다. 결과 토큰(`ARSF_RESULT_AUTH_TOKEN`)이 필요하며 PEI 읽기
토큰과 달라야 합니다.

**연동 상태:** 현재 이 callback을 자동으로 보내는 외부 구성요소는 연결되어 있지
않습니다. 생산자 계약과 미결 사항은 `docs/RESULT_CALLBACK_CONTRACT.md`에 있습니다.
`RESULT_RECORDED`는 상태 갱신 확인이지 정책 결정이나 실행 허가가 아닙니다.

{NOT_PERMISSION}

{_NOT_ACCESS}""",
    "Internal": f"""{_BACK}

**호출 방향:** 운영자·내부 검증 → ARSF.

- `GET {ID}/pei` — 완성된 PEI 원본 조회. **Bearer 토큰 필요**
  (`ARSF_PEI_AUTH_TOKEN`; 미설정이면 503, 틀리면 401 — ID 조회보다 먼저 판정).
- `GET /healthz` — 프로세스 생존.
- `GET /readyz` — 새 평가를 지금 받을 수 있는지(저장소 포화 여부).

{NOT_PERMISSION}

{_NOT_ACCESS}""",
}


# ------------------------------------------------------------- the view

def _refs(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.rsplit("/", 1)[1])
        for value in node.values():
            _refs(value, found)
    elif isinstance(node, list):
        for value in node:
            _refs(value, found)


def filtered_openapi(full: dict, page: str) -> dict:
    """The full document, restricted to one page's operations. Responses,
    examples and security requirements are copied unchanged; component
    schemas are kept transitively by `$ref`, security schemes by use."""
    wanted = PAGES[page]["operations"]
    spec = copy.deepcopy(full)
    paths: dict[str, dict] = {}
    for method, path in wanted:
        operation = full["paths"][path][method]          # KeyError = drift
        paths.setdefault(path, {})[method] = copy.deepcopy(operation)
    spec["paths"] = paths
    info = dict(spec.get("info", {}))
    info["title"] = f"ARSF Runtime API — {PAGES[page]['title']}"
    info["description"] = DESCRIPTIONS[page]
    spec["info"] = info
    components = spec.get("components", {})
    schemas = components.get("schemas", {})
    keep: set[str] = set()
    _refs(paths, keep)
    while True:                                          # transitive closure
        more: set[str] = set()
        for name in keep:
            _refs(schemas.get(name, {}), more)
        if more <= keep:
            break
        keep |= more
    pruned: dict[str, Any] = {}
    if keep:
        pruned["schemas"] = {k: v for k, v in schemas.items() if k in keep}
    used = {name for ops in paths.values() for op in ops.values()
            for requirement in op.get("security", []) for name in requirement}
    schemes = {k: v for k, v in components.get("securitySchemes", {}).items()
               if k in used}
    if schemes:
        pruned["securitySchemes"] = schemes
    if pruned:
        spec["components"] = pruned
    else:
        spec.pop("components", None)
    return spec


# ------------------------------------------------------------- HTML pages

_STYLE = """<style>
:root{color-scheme:light dark;--fg:#1d1f23;--bg:#fff;--mut:#5b6170;--line:#d8dbe2;--acc:#1f5fbf;--warn:#8a4b00}
@media (prefers-color-scheme:dark){:root{--fg:#e6e8ec;--bg:#15171b;--mut:#a3a9b6;--line:#343944;--acc:#7fb0ff;--warn:#ffb86b}}
body{font:15px/1.6 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif;color:var(--fg);background:var(--bg);margin:0}
main{max-width:980px;margin:0 auto;padding:28px 16px 48px}
h1{font-size:24px;margin:0 0 6px}h2{font-size:18px;margin:28px 0 8px}
p,li{color:var(--fg)}.mut{color:var(--mut)}a{color:var(--acc)}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{font-weight:600}code,pre{font:13px/1.5 ui-monospace,Consolas,monospace}
pre{border:1px solid var(--line);padding:12px;overflow-x:auto;border-radius:6px}
.note{border-left:4px solid var(--warn);padding:8px 12px;margin:12px 0}
</style>"""


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{title}</title>{_STYLE}</head><body><main>{body}</main></body></html>")


def index_html() -> HTMLResponse:
    rows = "".join(
        f"<tr><td><a href=\"/docs/{name}\">/docs/{name}</a></td>"
        f"<td>{p['direction']}</td><td>{p['summary']}</td>"
        f"<td>{'<br>'.join(f'<code>{m.upper()} {path}</code>' for m, path in p['operations']) or '— (ARSF 작업 없음)'}</td></tr>"
        for name, p in PAGES.items())
    return _page("ARSF Runtime API 문서", f"""
<h1>ARSF Runtime API 문서</h1>
<p class="mut">개발·검증용 문서입니다. 호출 주체별로 나누었습니다. 실제 API는 하나이며 경로·요청·응답·인증은 같습니다.</p>
<table><thead><tr><th>페이지</th><th>호출 방향</th><th>내용</th><th>표시되는 ARSF 작업</th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="note"><b>실행 허가가 아닙니다.</b> <code>202</code>, <code>RECEIVED</code>, <code>PROFILE_READY</code>,
<code>PEI_READY</code>, <code>RESULT_RECORDED</code>와 D1 본문은 접수·진행 상태와 증거입니다. 이 API는 decision·verdict·directive를 돌려주지 않습니다.</div>
<p class="mut">문서 분리는 접근 제한이 아닙니다. 전체 OpenAPI는 <a href="/openapi.json">/openapi.json</a>에 그대로 있습니다.
Swagger 화면은 CDN(cdn.jsdelivr.net)의 swagger-ui 자산을 사용하므로 인터넷이 막힌 환경에서는 비어 보일 수 있습니다.</p>
""")


def spserver_html() -> HTMLResponse:
    return _page("ARSF → Static Profile Server", """
<p><a href="/docs">← 문서 목차 (/docs)</a></p>
<h1>ARSF → Static Profile Server</h1>
<p><b>호출 방향:</b> ARSF(클라이언트) → Static Profile Server(소유자). 읽기 전용 통합 안내입니다.</p>
<div class="note"><b>이 API는 이 ARSF 서버에 없습니다.</b> <code>POST /v1/capability-profiles/resolve</code>는
Static Profile Server 소유이며 ARSF(기본 <code>127.0.0.1:8200</code>)에서 호출할 수 없습니다. ARSF는 설정의
<code>profile_server_url</code>(예: <code>http://127.0.0.1:8000</code>)로 보냅니다. Static Profile Server는 OpenAPI 문서를
제공하지 않으므로(표준 라이브러리 <code>http.server</code> 구현) 여기서 Swagger 계약을 만들지 않았습니다.</div>

<h2>언제 호출하나</h2>
<p>MCP PRE 요청이 접수되면(<code>RESOLVING_PROFILE</code>) 공급 작업이 보유한 metadata 스냅샷
(<code>google_workspace</code>, 123개 tool)의 <b>모든 tool마다 한 번씩</b> 순서대로 보냅니다. 재시도는 없고,
전부 검증돼야 <code>PROFILE_READY</code>가 됩니다. 검증된 catalogue는 정해진 시간(기본 300초) 동안 재사용됩니다.</p>

<h2>요청 (ARSF가 보내는 본문)</h2>
<pre>POST {profile_server_url}/v1/capability-profiles/resolve
Content-Type: application/json

{
  "request_id": "arsf-resolve-&lt;uuid&gt;",
  "tool": {
    "mcp_server_id": "google_workspace",
    "tool_name": "&lt;metadata의 tool 이름&gt;",
    "tool_schema_hash": "sha256:&lt;64 hex&gt;"
  },
  "client": {"arsf_version": "dev", "profile_schema_versions_supported": ["1.0"]}
}</pre>

<h2>정상 응답과 ARSF의 검증</h2>
<p>HTTP 200, <code>status: "PROFILE_FOUND"</code>. ARSF는 다음을 확인한 뒤에만 사용합니다.</p>
<table><thead><tr><th>확인 항목</th><th>기준</th></tr></thead><tbody>
<tr><td>응답 필드</td><td><code>request_id</code>, <code>status</code>, <code>profile</code>, <code>integrity</code>, <code>source</code>(<code>repository</code>|<code>generated</code>)</td></tr>
<tr><td>request_id</td><td>보낸 값과 같아야 함</td></tr>
<tr><td>profile 필드</td><td><code>profile_schema_version</code>(1.0), <code>profile_id</code>, <code>profile_version</code>, <code>tool</code>, <code>capability</code>, <code>classifier</code>, <code>metadata_hash</code>, <code>issued_at</code>, <code>expires_at</code>, <code>core_result</code></td></tr>
<tr><td>바인딩</td><td>tool 식별자, <code>tool_schema_hash</code>(ARSF 스냅샷의 입출력 스키마), <code>metadata_hash</code>(스냅샷 전체)가 ARSF 계산값과 같아야 함</td></tr>
<tr><td>무결성</td><td><code>profile_id</code>, <code>profile_version</code>, <code>integrity.profile_digest</code>(SHA-256)를 ARSF가 직접 다시 계산해 비교</td></tr>
<tr><td>유효기간</td><td><code>expires_at</code>이 지나지 않아야 함</td></tr>
<tr><td>core_result</td><td>8개 축을 모두 가진 분류 결과. 검증 후 이 값이 PRE 평가에 그대로 쓰임 (로컬 재분류 없음)</td></tr>
</tbody></table>

<h2>실패 시 ARSF 상태</h2>
<table><thead><tr><th>상황</th><th>ARSF 평가 결과</th></tr></thead><tbody>
<tr><td>연결 실패·시간 초과·HTTP 5xx</td><td><code>FAILED PROFILE_SERVER_UNAVAILABLE</code> (retryable)</td></tr>
<tr><td>HTTP 4xx (서버 오류 코드: 400 INVALID_REQUEST, 404 PROFILE_NOT_FOUND, 409 SCHEMA_MISMATCH, 410 PROFILE_EXPIRED, 422 INVALID_TOOL_IDENTITY / UNSUPPORTED_PROFILE_SCHEMA) 또는 형식 오류</td><td><code>FAILED PROFILE_RESPONSE_INVALID</code></td></tr>
<tr><td>바인딩 불일치</td><td><code>FAILED PROFILE_BINDING_MISMATCH</code></td></tr>
<tr><td>무결성 불일치</td><td><code>FAILED PROFILE_INTEGRITY_MISMATCH</code></td></tr>
<tr><td>만료</td><td><code>FAILED PROFILE_EXPIRED</code></td></tr>
<tr><td>스냅샷을 다 덮지 못함</td><td><code>FAILED PROFILE_CATALOGUE_INCOMPLETE</code></td></tr>
<tr><td>URL 미설정</td><td><code>FAILED PROFILE_SUPPLY_UNCONFIGURED</code> (요청을 보내지 않음)</td></tr>
</tbody></table>

<h2>사용하지 않는 경로</h2>
<p>Static Profile Server에는 <code>POST /v1/capability-profiles/batch-resolve</code>도 있지만 ARSF는 사용하지 않습니다.</p>

<h2>출처 (확인 기준 2026-10-20)</h2>
<ul>
<li>ARSF 쪽: <code>core/capability_supply/client.py</code>(요청), <code>validate.py</code>(검증), <code>catalogue.py</code>(tool별 호출), <code>core/runtime_api/supply.py</code>(실패 코드 대응)</li>
<li>Static Profile Server 쪽(상대 소유, 읽기 전용): <code>profile-management/Static Capability Server/docs/API_CONTRACT.md</code>, <code>capability_server/api.py</code>, <code>capability_server/errors.py</code></li>
</ul>
<p class="mut">이 페이지는 위 코드를 요약한 안내이며 Static Profile Server의 공식 계약을 대신하지 않습니다. 문서 분리는 접근 제한이 아닙니다.</p>
""")


def install(app: FastAPI, openapi: Callable[[], dict]) -> None:
    """Register the docs routes (only called when docs are enabled)."""
    views: dict[str, dict] = {}

    def view(page: str) -> dict:
        if page not in views:
            views[page] = filtered_openapi(openapi(), page)
        return views[page]

    app.add_api_route("/docs", lambda: index_html(), methods=["GET"],
                      include_in_schema=False)
    app.add_api_route("/docs/SPServer", lambda: spserver_html(),
                      methods=["GET"], include_in_schema=False)
    for page in PAGES:
        if not PAGES[page]["operations"]:
            continue

        def ui(page=page) -> HTMLResponse:
            return get_swagger_ui_html(
                openapi_url=f"/docs/{page}/openapi.json",
                title=f"ARSF Runtime API — {PAGES[page]['title']}")

        def spec(page=page) -> JSONResponse:
            return JSONResponse(view(page))

        app.add_api_route(f"/docs/{page}", ui, methods=["GET"],
                          include_in_schema=False)
        app.add_api_route(f"/docs/{page}/openapi.json", spec, methods=["GET"],
                          include_in_schema=False)
