"""Admin Console 서버 (서버 렌더링). 실행: uvicorn console.app:app

페이지 주소는 설계 문서 5절. 화면 상태(기간·필터·선택)는 전부 주소 조건에 둔다.
Policy는 1차 보기 + 초안 올리기만. 적용·되돌리기는 2차.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from console import assist, assist_model, auth, explain, labels, policy_check, policy_form, review, store
from console import database

HERE = Path(__file__).resolve().parent
# 두 CSS 내용으로 만든 버전: 글자 크기(tokens.css)만 바꿔도 브라우저가 새로 받게 (11-26)
STATIC_CSS_VERSION = hashlib.sha256(b''.join((HERE/'static'/n).read_bytes() for n in ('tokens.css', 'app.css'))).hexdigest()[:12]
CSV_MAX_ROWS = 10_000


def session_secret(env) -> str:
    """쿠키 서명 키. 없을 때 임시 키로 켜지면 재시작마다 로그아웃되고 worker끼리 키가 달라서, 켜지 않고 멈춘다."""
    secret = env.get("CONSOLE_SECRET") or ""
    if not secret:
        raise RuntimeError("CONSOLE_SECRET 환경변수가 필요합니다 (README \"값 만들기\": python -c \"import secrets; print(secrets.token_hex(32))\")")
    if len(secret) < 32:
        raise RuntimeError("CONSOLE_SECRET은 32자 이상이어야 합니다")
    return secret


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
if database.enabled():
    database.Database().check()
# 로그인·로그아웃 POST는 SameSite=Lax 쿠키로 막고, 데이터를 바꾸는 폼(정책 초안)은 CSRF 토큰도 확인한다
app.add_middleware(SessionMiddleware, secret_key=session_secret(os.environ),
                   session_cookie="console", max_age=8 * 3600, same_site="lax",
                   https_only=os.environ.get("CONSOLE_INSECURE_COOKIE") != "1")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
UPLOAD_PATH, UPLOAD_MAX = "/policy/versions", policy_check.MAX_BYTES + 64 * 1024   # 파일 + 메모·토큰·경계 여유


@app.middleware("http")
async def _limit_upload(request: Request, call_next):
    """FastAPI는 폼을 다 받아 둔 뒤 핸들러를 부르므로, 큰 업로드는 본문을 읽기 전에 Content-Length로 거른다."""
    if request.method == "POST" and request.url.path == UPLOAD_PATH:
        size = request.headers.get("content-length", "")
        if not size.isdigit() or int(size) > UPLOAD_MAX:   # 길이를 안 밝힌(chunked) 업로드도 거절
            return HTMLResponse(f"<p>파일이 너무 큽니다 (최대 {policy_check.MAX_BYTES // 1024}KB). "
                                '<a href="/policy">돌아가기</a></p>', status_code=413)
    return await call_next(request)

templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(L=labels, REPEAT_MIN=review.REPEAT_MIN,DECISION_LABEL=labels.DECISION, OUTCOME_WORDS=labels.OUTCOME_WORDS)
templates.env.globals['static_css_version'] = STATIC_CSS_VERSION
# 7일·30일은 지금부터 거꾸로 센다. 보고서의 7일(오늘 포함 달력 날짜)과 숫자가 다를 수 있어 이름에 적는다 (ISSUE-06)
PERIOD_LABEL = {"today": "오늘", "24h": "최근 24시간", "7d": "최근 7일(지금부터 7×24시간)",
                "14d": "최근 14일(지금부터 14×24시간)", "30d": "최근 30일(지금부터 30×24시간)"}


def period_label(period: str) -> str:
    """기간 이름. 직접 고른 기간은 '11/03 – 11/09' (하루면 '11/03'). 시각 기간은 '11/22 01:03 – 01:10' (날이 다르면 날짜도)."""
    if m := store._moment(period):
        a, b = m
        return f"{a:%m/%d %H:%M} – " + (f"{b:%H:%M}" if a.date() == b.date() else f"{b:%m/%d %H:%M}")
    ab = store._custom(period)
    if ab is None:
        return PERIOD_LABEL[period]
    fmt = "%m/%d" if ab[0].year == ab[1].year else "%Y.%m.%d"   # 연도가 걸치면 연도까지
    return ab[0].strftime(fmt) + ("" if ab[0] == ab[1] else f" – {ab[1].strftime(fmt)}")


templates.env.globals.update(period_label=period_label, report_days=store.report_days)
templates.env.filters["kst"] = lambda t, fmt="%H:%M:%S": t.astimezone(store.KST).strftime(fmt) if t else "—"
def _spark(values: list[int], w: int = 120, h: int = 32) -> dict[str, str]:
    """카드 속 추이선 SVG 경로 (선 + 아래 채움). 값이 없거나 모두 같으면 바닥 근처 평평한 선."""
    if not values:
        return {"line": "", "area": ""}
    lo, hi, n = min(values), max(values), len(values)
    pts = [(i / max(n - 1, 1) * w, h - 3 - (v - lo) / ((hi - lo) or 1) * (h - 8)) for i, v in enumerate(values)]
    line = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
    return {"line": line, "area": f"{line} L{w} {h} L0 {h} Z"}


templates.env.filters["spark"] = _spark
templates.env.filters["pct"] = lambda x: "—" if x is None else f"{x * 100:.1f}%"
templates.env.filters["held"] = lambda r: labels.held(r["held_level"], r["held_unknown"])
# 화면의 호출 번호는 1부터 (데이터 trajectory_index는 0부터)
templates.env.filters["call_no"] = lambda i: "—" if i is None else str(i + 1)
# 긴 자료 ID(실제 Gmail 해시 등)는 앞 6자리 + … (11-26). 사람이 붙인 짧은 ID는 그대로. 전체는 title로
templates.env.filters["short_id"] = lambda x: x if len(str(x)) <= 12 else str(x)[:6] + "…"


def _public(x):
    """PD 설정의 `_`로 시작하는 키는 메모(주석)라 화면 값에서 뺀다."""
    if isinstance(x, dict):
        return {k: _public(v) for k, v in x.items() if not k.startswith("_")}
    return [_public(v) for v in x] if isinstance(x, list) else x


# 설정 값 표시용 JSON. 한글은 그대로 (HTML 이스케이프는 Jinja 자동 이스케이프가 맡음)
templates.env.globals["setting_lines"] = explain.setting_lines
templates.env.filters["setting_json"] = lambda v, indent=None: json.dumps(_public(v), ensure_ascii=False, indent=indent)
# 지금 주소 조건에서 일부만 바꾼 링크. 값이 None이면 그 조건을 뺀다
templates.env.globals["qs"] = lambda query, **change: "?" + urlencode(
    {k: v for k, v in {**query, **change}.items() if v is not None})


class LoginRequired(Exception):
    pass


@app.middleware('http')
async def _database_request_cache(request: Request,call_next):
    token=store._request_cache.set({})
    try:
        return await call_next(request)
    finally:
        store._request_cache.reset(token)


@app.exception_handler(database.DatabaseUnavailable)
def _database_unavailable(request: Request,_exc):
    return render(request,'error.html',status_code=503,code=503,
                  message='DB 연결 또는 조회가 실패했습니다. 샘플 데이터로 대체하지 않습니다.')


@app.exception_handler(database.QueryLimitExceeded)
def _query_limit(request: Request,exc):
    return render(request,'error.html',status_code=413,code=413,message=str(exc))


@app.exception_handler(LoginRequired)
def _to_login(request: Request, _exc: LoginRequired):
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target)}", status_code=303)


@app.exception_handler(StarletteHTTPException)
def _error_page(request: Request, exc: StarletteHTTPException):
    """400·403·404 등은 화면으로 (설계 3절). 메시지는 우리가 쓴 문장이고, 화면에 넣을 때 이스케이프된다."""
    message = "찾는 화면이 없습니다." if exc.detail == "Not Found" else str(exc.detail)   # 없는 주소는 Starlette 기본 문구
    return render(request, "error.html", status_code=exc.status_code, code=exc.status_code, message=message,
                  retry=getattr(exc, "retry", None))


@app.exception_handler(RequestValidationError)
def _bad_query(request: Request, _exc: RequestValidationError):
    # 예: /policy?v=abc. FastAPI 기본은 422 JSON이라 400 화면으로 바꾼다
    return render(request, "error.html", status_code=400, code=400, message="주소 조건이 올바르지 않습니다.")


def signed_in_user(request: Request) -> str | None:
    """서버 세션 목록에 살아 있는 쿠키만 로그인으로 본다 (로그아웃·재시작 뒤 복사한 쿠키는 무효)."""
    return request.session.get("user") if auth.session_alive(request.session.get("sid")) else None


def require_login(request: Request) -> str:
    user = signed_in_user(request)
    if not user:
        raise LoginRequired
    expected=os.environ.get('CONSOLE_EMAIL','').strip().lower()
    if database.enabled() and (not expected or user!=expected):
        raise LoginRequired
    return user


def _from_to(request: Request, range: str | None) -> str | None:
    """판정 목록·세션의 시각 칸(from · to, datetime-local)을 기간 "시작~끝"으로 (R4)."""
    q = request.query_params
    a, b = q.get("from", ""), q.get("to", "")
    return f"{a}~{b}" if a or b else range   # 둘 다 비면 = 다른 조건만 바꿈 → 기간 그대로


def _query(request: Request, period: str, drop: tuple[str, ...]) -> dict[str, str]:
    """지금 주소 조건 (링크용). 시각 칸(from · to)은 기간 range로 바꿔 넣어, 다른 기간 버튼이 시각 칸에 덮이지 않게 한다."""
    q = {k: v for k, v in request.query_params.items() if k not in (*drop, "from", "to")}
    return {**q, "range": period} if request.query_params.get("from") or request.query_params.get("to") else q


class RangeError(StarletteHTTPException):
    """기간을 잘못 골랐음 (뒤집힘 · 미래 · 1년 넘음 · 모르는 값). retry = 같은 화면을 기간 없이 다시 여는 주소."""
    def __init__(self, retry: str):
        super().__init__(400, "기간을 다시 설정해 주세요.")
        self.retry = retry


def range_of(request: Request, value: str | None, allowed=store.PERIODS, default: str = "today",
             message: str | None = None, report: bool = False, moments: bool = False) -> str:
    """기간. 주소에 있으면 그 값(잘못되면 400)이고 로그인 세션에 기억한다. 없으면 기억한 값, 이 화면에 없는 기간이면 default.
    Overview에서 고른 기간이 사이드바로 옮겨 간 다른 화면에도 이어진다. 기억한 값은 default로 대신 보여 줄 때 지우지 않는다.
    report=True: 보고서 기간(14일 · 직접 고른 시작~끝)도 받는다. 보고서 링크로 넘어온 화면이 같은 기간을 보여 주게 (11-12)."""
    def ok(v) -> bool:
        return (v in allowed or (report and (v in store.REPORT_PERIODS or store.custom_range(v)))
                or (moments and store.moment_range(v)))
    if value is not None:
        if not ok(value):
            if message:
                raise HTTPException(400, message)
            # 들어온 값은 보여 주지 않는다. 같은 화면을 기간 없이(다른 조건은 그대로) 다시 여는 버튼을 준다
            retry = {k: v for k, v in request.query_params.items() if k not in ("range", "from", "to")}
            raise RangeError(request.url.path + (f"?{urlencode(retry)}" if retry else ""))
        request.session["range"] = value
        return value
    saved = request.session.get("range")
    return saved if isinstance(saved, str) and ok(saved) else default


def flag_of(value: str | None) -> bool | None:
    """체크박스 조건. "1"만 켬, 나머지는 조건 없음 (화면에 안 보이는 '끔' 조건을 만들지 않는다)."""
    return True if value == "1" else None


def render(request: Request, name: str, status_code: int = 200, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {"user": signed_in_user(request),
                                      'db_mode':database.enabled(),
                                      'company_id':database.company() if database.enabled() else 'Sample Co.', **ctx},
                                      status_code=status_code)


# ---------- 로그인 ----------

@app.get("/login")
def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", next=auth.safe_next(next), error=None)


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/")):
    # 프록시(로드밸런서) 뒤에서는 uvicorn --proxy-headers --forwarded-allow-ips 로 실제 접속 IP가 들어와야 한다
    ip = request.client.host if request.client else "-"
    if auth.locked(ip):   # 막힌 동안은 scrypt를 돌리지 않는다
        return render(request, "login.html", status_code=429, next=auth.safe_next(next),
                      error=f"로그인 시도가 너무 많습니다. {auth.LOCK_WINDOW // 60}분 뒤 다시 시도하세요.")
    if not auth.verify(email, password):
        auth.failed(ip)
        return render(request, "login.html", status_code=401, next=auth.safe_next(next),
                      error="이메일 또는 비밀번호가 맞지 않습니다.")
    auth.cleared(ip)
    auth.end_session(request.session.get("sid"))   # 이전 세션 번호는 버린다
    request.session.clear()
    request.session["sid"] = auth.start_session()
    request.session["user"] = email.strip().lower()
    request.session["login_at"] = datetime.now(store.KST).isoformat()   # Users 화면 '이번 로그인' (세션에만 있음)
    return RedirectResponse(auth.safe_next(next), status_code=303)


@app.post("/logout")
def logout(request: Request):
    auth.end_session(request.session.get("sid"))
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------- 화면 ----------

@app.get("/")
def overview(request: Request, range: str | None = None):
    require_login(request)
    range = range_of(request, range)
    return render(request, "overview.html", period=range, o=store.overview(range), end_ts=int(datetime.now(timezone.utc).timestamp()),
                  trend=store.decision_trend(range), first=store.users_first(range),
                  query=dict(request.query_params), active="overview")


Q_MAX = 200   # 검색어 길이 상한 (부분 일치 검색이라 너무 긴 값은 자른다)


HELD = ("sensitive", "normal", "unknown", "none")
ANSWERS = ("ALLOW", "DENY", "none")   # 승인 요청의 사용자 응답 조건


def _decision_filters(decision, fail_closed, reason_code, rule_id, tool_name, session_id, has_unknown,
                      q=None, dest_class=None, sensitive=None, held=None, check=None, domain=None,
                      dest_top=None, policy_version=None, user_id=None, execution=None, answer=None, needs=None) -> dict:
    if flag_of(sensitive) and not held:   # 예전 주소 sensitive=1 (11-07 등급 드롭다운으로 합침)
        held = "sensitive"
    return dict(decision=decision or None, fail_closed=flag_of(fail_closed), reason_code=reason_code or None,
                rule_id=rule_id or None, tool_name=tool_name or None, session_id=session_id or None,
                has_unknown=flag_of(has_unknown), q=(q or "").strip()[:Q_MAX] or None,
                dest_class=dest_class or None, held=held if held in HELD else None,
                check=(check or "")[:Q_MAX] or None, domain=(domain or "").strip()[:Q_MAX] or None,
                dest_top=dest_top if dest_top in (*store.FLOW_COLS, "outside", "beyond", "any") else None,
                policy_version=(policy_version or "")[:Q_MAX] or None, user_id=(user_id or "")[:Q_MAX] or None,
                execution=execution if execution in ("unknown", "check") else None,   # 주소로만 (Overview 카드)
                answer=answer if answer in ANSWERS else None,
                needs=needs if needs in review.CHECK_KINDS else None)   # 주소로만 (Overview '지금 확인할 것' 카드)


@app.get("/decisions")
def decisions(request: Request, range: str | None = None, decision: str = "", fail_closed: str | None = None,
              reason_code: str | None = None, rule_id: str | None = None, tool_name: str | None = None,
              session_id: str | None = None, has_unknown: str | None = None, q: str | None = None,
              dest_class: str | None = None, sensitive: str | None = None,
              held: str | None = None, check: str | None = None, domain: str | None = None, dest_top: str | None = None, policy_version: str | None = None, n: int = store.LIMIT,
              selected: str | None = None, user_id: str | None = None, execution: str | None = None, answer: str | None = None,
              needs: str | None = None):
    require_login(request)
    period = range_of(request, _from_to(request, range), report=True, moments=True)
    filters = _decision_filters(decision, fail_closed, reason_code, rule_id, tool_name, session_id, has_unknown,
                                 q, dest_class, sensitive, held, check, domain, dest_top, policy_version, user_id, execution, answer, needs)
    page = store.list_decisions(period, n=n, **filters)
    page["loaded"] = len(page["items"])   # 묶기 전 불러온 건수 — 머리줄 'X건을 Y줄로 묶음'
    page["items"] = review.group_repeats(page["items"])
    detail = store.get_decision(selected) if selected else None   # 줄을 눌렀을 때만 모달
    query = _query(request, period, ("cursor", "selected"))
    return render(request, "decisions.html", period=period, page=page, detail=detail, query=query,
                  patterns=store.patterns(selected, period) if detail else [], filters=filters, active="decisions",
                  STEP=store.LIMIT, LIST_MAX=store.LIST_MAX, csv_max=CSV_MAX_ROWS)


@app.get("/decisions/flow")
def decisions_flow(request: Request, range: str | None = None):
    """Decisions 안 '데이터 흐름' 보기 (11-07 Data Flow 메뉴를 합침). /decisions/{decision_id}보다 먼저 등록."""
    require_login(request)
    period = range_of(request, _from_to(request, range), report=True, moments=True)
    return render(request, "decisions_flow.html", period=period, flow=store.data_flow(period),
                  query={"range": period}, active="decisions")


def csv_cell(value) -> str:
    """엑셀이 수식으로 읽는 글자로 시작하면 앞에 '를 붙인다. 대상 ID·도구 이름은 Agent가 정하는 값이라 (CSV 수식 주입)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@app.get("/decisions.csv")
def decisions_csv(request: Request, range: str | None = None, decision: str = "", fail_closed: str | None = None,
                  reason_code: str | None = None, rule_id: str | None = None, tool_name: str | None = None,
                  session_id: str | None = None, has_unknown: str | None = None, q: str | None = None,
                  dest_class: str | None = None, sensitive: str | None = None,
              held: str | None = None, check: str | None = None, domain: str | None = None, dest_top: str | None = None, policy_version: str | None = None,
                  user_id: str | None = None, execution: str | None = None, answer: str | None = None,
                  needs: str | None = None):
    require_login(request)
    filters = _decision_filters(decision, fail_closed, reason_code, rule_id, tool_name, session_id, has_unknown,
                                 q, dest_class, sensitive, held, check, domain, dest_top, policy_version, user_id, execution, answer, needs)
    period = range_of(request, _from_to(request, range), report=True, moments=True)
    cursor, out = None, []
    while True:   # 최대 1만 행
        page = store.list_decisions(period, cursor=cursor, limit=store.MAX_LIMIT, **filters)
        out += page["items"]
        cursor = page["next_cursor"]
        if not cursor or len(out) >= CSV_MAX_ROWS:
            break
    # 잘렸으면 파일 이름으로 알린다. CSV 안에 안내 줄을 넣으면 프로그램으로 읽을 때 깨진다 (ISSUE-05)
    name = f"decisions-first-{CSV_MAX_ROWS}.csv" if len(out) > CSV_MAX_ROWS or cursor else "decisions.csv"
    return Response(csv_text(out[:CSV_MAX_ROWS]), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def csv_text(rows) -> str:
    """판정 목록 CSV (Decisions 내보내기 · 감사 근거 stopped.csv 같은 칸). 엑셀이 한글을 읽게 BOM을 붙인다."""
    buf = io.StringIO()
    w = csv.writer(buf)
    identity_columns=['company_id','user_id','device_id','call_id','evaluation_id','execution','summary_status'] if database.enabled() else []
    w.writerow(["decided_at_kst", "decision", "reason_code", "rule_id", "session_id", "trajectory_index",
                "tool_name", "targets", "destinations", "held", "explanation", "decision_id",*identity_columns])
    for r in rows:
        w.writerow(map(csv_cell, [r["decided_at"].astimezone(store.KST).isoformat(), r["decision"], r["reason_code"],
                                  r["rule_id"], r["session_id"], r["trajectory_index"], r["tool_name"],
                                  " ".join(r["target_ids"]), " ".join(r["destination_domains"]),
                                  labels.held(r["held_level"], r["held_unknown"]), r["explanation"] or "",
                                  r["decision_id"],*[r.get(k) for k in identity_columns]]))
    return "﻿" + buf.getvalue()


@app.get("/decisions/{decision_id}")
def decision_page(request: Request, decision_id: str):
    require_login(request)
    d = store.get_decision(decision_id)
    if d is None:
        raise HTTPException(404, "판정을 찾을 수 없습니다")
    return RedirectResponse(f"/decisions?decision=&session_id={quote(store._session_key(d))}&selected={quote(decision_id)}"
                            f"&range=30d", status_code=303)


@app.get("/sessions")
def sessions(request: Request, range: str | None = None, flag: str = "all", q: str | None = None,
             n: int = store.LIMIT, selected: str | None = None, focus: str | None = None, user_id: str | None = None):
    """focus = 판정에서 넘어올 때 그 판정 ID. 호출 순서에서 그 호출만 강조한다."""
    require_login(request)
    period = range_of(request, _from_to(request, range), report=True, moments=True)
    if flag not in store.SESSION_FLAGS:
        raise HTTPException(400, f"알 수 없는 목록 조건: {flag}")
    user_id = (user_id or "")[:Q_MAX] or None
    page = store.list_sessions(period, flag=flag, q=q or None, n=n, user_id=user_id)
    users = store.users_summary(period)   # [직원별] 칩 수 · 표. 파일 모드 = 빈 목록 → 칩 숨김
    if flag == "by_user":                 # 직원별 = 표 하나 (목록·상세 나눔 없음)
        sid = None
    else:
        sid = selected or (page["items"][0]["session_ref"] if page["items"] else None)
    query = _query(request, period, ("cursor", "selected", "focus"))
    return render(request, "sessions.html", period=period, page=page, flag=flag, q=q or "", query=query, focus=focus, users=users, user_id=user_id,
                  detail=store.get_session(sid) if sid else None, active="sessions",
                  STEP=store.LIMIT, LIST_MAX=store.LIST_MAX)


REPORT_RANGE_MESSAGE = "보고서 기간은 7일 · 14일이거나 시작일 ~ 끝일 날짜로 고를 수 있습니다"   # 날짜가 아닐 때만 (넓은 기간은 맞춤)


@app.get("/reports")
def reports(request: Request, range: str | None = None, type: str = "report", end: str | None = None):
    """CONTRULER 운영 보고서(표지 + 4쪽) · 감사 근거 묶음(표지 + 제출 목록, 원본은 ZIP). PDF는 브라우저 인쇄.
    기간 = range(7d · 14d · "시작~끝") 또는 날짜 칸에서 보낸 from · to."""
    user = require_login(request)
    q = request.query_params
    if "from" in q or "to" in q:
        range = f"{q.get('from', '')}~{q.get('to', '')}"
    fitted, note = store.fit_range(range) if range and "~" in range else (None, None)
    range = fitted or range   # 뒤집힘 · 오늘 뒤 · 1년 넘음은 오류 대신 맞추고 한 줄 알림 (11-13)
    range = range_of(request, range, store.REPORT_PERIODS, "7d", REPORT_RANGE_MESSAGE, report=True)
    range, preset = report_range(range)
    if type not in ("report", "audit"):
        raise HTTPException(400, "보고서 종류를 알 수 없습니다")
    dates = (*range.split("~"), datetime.now(store.KST).date().isoformat())   # 날짜 칸: 시작일, 끝일, 오늘(최대)
    if type == "report":
        return render(request, "reports.html", r=store.report(range), period=range, preset=preset, kind=type,
                      account=user, dates=dates, note=note, active="reports", end_ts=int(datetime.now(timezone.utc).timestamp()))
    end_at = _report_end(end) if end else datetime.now(timezone.utc).replace(microsecond=0)
    b = store.audit_bundle(range, end_at)
    files = [{"name": name, "count": count, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
             for name, count, data in audit_files(b)]
    return render(request, "reports.html", a=b, files=files, end_ts=int(end_at.timestamp()), period=range,
                  preset=preset, kind=type, account=user, dates=dates, note=note, active="reports")


def report_range(period: str) -> tuple[str, str | None]:
    """보고서 기간을 날짜 "시작~끝"으로 (7일 · 14일 = 오늘 포함 그 일 수, KST 0시부터. 11-12 날짜 칸 · 표지와 같게).
    둘째 값 = 켜질 버튼 (오늘로 끝나는 7일 · 14일이면 7d · 14d)."""
    today = datetime.now(store.KST).date()
    if period in store.REPORT_PERIODS:
        period = f"{today - timedelta(days=store.REPORT_PERIODS[period][1] - 1)}~{today}"
    a, b = store._custom(period)
    days = (b - a).days + 1
    preset = next((p for p, (_, n) in store.REPORT_PERIODS.items() if n == days), None) if b == today else None
    return period, preset


ZIP_EPOCH = int(datetime(1980, 1, 1, tzinfo=store.KST).timestamp())   # ZIP 파일 시각(KST)이 표현할 수 있는 가장 이른 때


def _report_end(value: str) -> datetime:
    """감사 근거 기간의 끝 (초). 화면을 연 시각을 주소에 고정해, 나중에 받은 ZIP이 화면 확인값과 같은 행으로 만들어지게 한다."""
    now = datetime.now(timezone.utc)
    if not value.isdigit() or not ZIP_EPOCH <= int(value) <= now.timestamp() + 60:
        raise HTTPException(400, "기간 끝 시각이 올바르지 않습니다")
    return datetime.fromtimestamp(int(value), timezone.utc)


def audit_files(b: dict) -> list[tuple[str, int, bytes]]:
    """감사 근거 묶음 파일 (이름, 건수, 내용). 같은 기간이면 같은 바이트가 나오게 키 순서를 고정한다."""
    def dump(x) -> bytes:
        return json.dumps(json_safe(x), ensure_ascii=False, sort_keys=True, indent=1).encode()
    return [("decisions.jsonl", len(b["rows"]),
             "".join(json.dumps(json_safe(r), ensure_ascii=False, sort_keys=True) + "\n" for r in b["rows"]).encode()),
            ("policy_versions.json", len(b["versions"]), dump(b["versions"])),
            ("rules.json", len(b["rules"]), dump(b["rules"])),
            ("stopped.csv", len(b["stopped"]), csv_text(b["stopped"]).encode()),
            ("allowed.csv", len(b["allowed"]), csv_text(b["allowed"]).encode())]


@app.get("/reports/audit.zip")
def audit_zip(request: Request, range: str = "7d", end: str = ""):
    require_login(request)
    range = store.fit_range(range)[0] or range
    if not (range in store.REPORT_PERIODS or store.custom_range(range)):
        raise HTTPException(400, REPORT_RANGE_MESSAGE)
    range, _ = report_range(range)
    end_at = _report_end(end)
    b = store.audit_bundle(range, end_at)
    files = [(name, data) for name, _, data in audit_files(b)]
    sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files).encode()
    stamp = end_at.astimezone(store.KST).timetuple()[:6]   # 파일 시각 = 기간 끝 (같은 기간이면 ZIP도 같은 바이트)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files + [("SHA256SUMS.txt", sums)]:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(info, data)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{b["no"]}.zip"'})


@app.get("/sessions/{session_id}.json")
def session_json(request: Request, session_id: str):
    require_login(request)
    s = store.get_session(session_id)
    if s is None:
        raise HTTPException(404, "세션을 찾을 수 없습니다")
    body = {k: v for k, v in s.items() if k != "rows"}
    # 세션 ID는 데이터에서 오므로, 응답 머리(latin-1)를 깨는 글자는 영문·숫자 말고 모두 _로
    filename = re.sub(r"[^\w.-]", "_", s["session_id"], flags=re.ASCII)   # 파일 이름은 보이는 세션 ID
    return JSONResponse(json_safe(body), headers={"Content-Disposition": f'attachment; filename="{filename}.json"'})


@app.get("/sessions/{session_id}")
def session_page(request: Request, session_id: str):
    require_login(request)
    return RedirectResponse(f"/sessions?flag=all&range=30d&selected={quote(session_id)}", status_code=303)


def json_safe(x):
    if isinstance(x, datetime):
        return x.isoformat()
    if isinstance(x, dict):
        return {k: json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [json_safe(v) for v in x]
    return x


# ---------- 정책 (1차: 보기 + 초안 올리기) ----------

def csrf_token(request: Request) -> str:
    """로그인 세션마다 무작위 토큰 하나. 폼에 hidden으로 넣고 POST에서 비교한다."""
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(32)
    return request.session["csrf"]


def check_csrf(request: Request, token: str) -> None:
    expected = request.session.get("csrf")
    if not expected or not hmac.compare_digest(expected.encode(), token.encode()):   # str 비교는 ASCII만 받음
        raise HTTPException(403, "요청을 확인할 수 없습니다. 화면을 새로고침한 뒤 다시 시도하세요.")


def _draft_form(versions: list[dict], base_no: int | None, values: dict | None = None, error: str | None = None,
                note: str = "", mode: str = "form", open_: bool = False) -> dict:
    """'새 초안 만들기' 모달 상태 (11-25). base_no = 시작 버전 (없으면 Core만). open_ = 열린 채로 그림 (?new=1, 저장 실패)."""
    base = next((x for x in versions if x["version_no"] == base_no), None)
    if base_no is not None and base is None:
        raise HTTPException(404, "정책 버전을 찾을 수 없습니다")
    config = base["config"] if base else {"policy": {}}
    return {"base": base, "values": values or policy_form.from_config(config), "kept": policy_form.kept(config),
            "next_no": max((x["version_no"] for x in versions), default=0) + 1,
            "error": error, "note": note, "mode": mode, "open": open_}


VERSIONS_PAGE = 20


def _version_table(versions: list[dict], vers: str | None, page: int) -> dict:
    """버전 표 (11-25). 기본 = 적용 중 1 + 지난 기준이 아닌 초안 3 + 최근 적용된 이전 2.
    vers = all|draft|previous면 그 목록을 최근 번호부터 20개씩."""
    drafts = [x for x in versions if x["status"] == "draft"]
    olds = sorted((x for x in versions if x["status"] == "previous"), key=lambda x: x["applied_from"], reverse=True)
    if vers is None:
        fresh = [x for x in drafts if not x["stale"]]
        groups = [("", [x for x in versions if x["status"] == "active"]),
                  (f"초안 {len(fresh)}", fresh[:3]), (f"이전 {len(olds)}", olds[:2])]
        return {"groups": [g for g in groups if g[1]], "page": 1, "pages": 1,
                "more": len(versions) > sum(len(g) for _, g in groups)}
    pick = {"all": versions, "draft": drafts, "previous": olds}.get(vers)
    if pick is None:
        raise HTTPException(404, "버전 목록 조건을 찾을 수 없습니다")
    pages = max(1, -(-len(pick) // VERSIONS_PAGE))
    page = min(max(page, 1), pages)
    return {"groups": [("", pick[(page - 1) * VERSIONS_PAGE:page * VERSIONS_PAGE])], "page": page, "pages": pages, "more": False,
            "counts": {"all": len(versions), "draft": len(drafts), "previous": len(olds)}}


def _policy_page(request: Request, v: int | None, all: str | None, status_code: int = 200, error: str | None = None,
                 new: dict | None = None, vers: str | None = None, page: int = 1):
    """new = _draft_form 인자 (모달을 연 채로 그릴 때). error = 적용·되돌리기 오류 (화면 위에 표시)."""
    state = store.policy_state()
    versions = store.list_versions()
    table = _version_table(versions, vers, page)
    draft = next((x for x in versions if x["status"] == "draft" and not x["stale"]), None)
    selected = v or (draft or {}).get("version_no") or state["active_no"]
    show_all = all == "1"   # 11-07 기본은 바뀐 것만 (Codex 검토: 바뀐 설정만 펼침), 전체 = all=1
    settings = store.version_settings(selected, show_all=show_all) if selected else None
    if v is not None and settings is None:
        raise HTTPException(404, "정책 버전을 찾을 수 없습니다")
    # 버전 표 펼침 (11-25): 적용 중이 아닌 버전마다 '적용하면 지금과 달라지는 설정'
    compare = {x["version_no"]: store.version_settings(x["version_no"], against=state["active_no"] or 0)
               for _, rows in table["groups"] for x in rows if x["status"] != "active"}   # 보이는 줄만
    nd = _draft_form(versions, **({"base_no": state["active_no"]} | (new or {})))
    guard = store.protection_summary()
    return render(request, "policy.html", status_code=status_code, active="policy", state=state, versions=versions,
                  draft=draft, settings=settings, compare=compare, table=table, vers=vers, guard=guard, history=store.policy_history(), show_all=show_all,
                  GROUPS=store.SETTING_GROUPS, nd=nd, F=policy_form, approvals=policy_form.approval_names(),
                  core_move=policy_form.core_thresholds(),
                  apply_enabled=database.enabled() and os.environ.get('CONSOLE_POLICY_APPLY_ENABLED')=='1',
                  query=dict(request.query_params), csrf=csrf_token(request), error=error,
                  max_kb=policy_check.MAX_BYTES // 1024, note_max=store.NOTE_MAX, assist_on=assist_model.enabled())


@app.get("/policy")
def policy(request: Request, v: int | None = None, all: str | None = None, new: str | None = None,
           from_: int | None = Query(None, alias="from"), vers: str | None = None, page: int = 1):
    require_login(request)
    opened = {"base_no": from_, "open_": True} if new == "1" and from_ is not None else {"open_": True} if new == "1" else None
    return _policy_page(request, v, all, new=opened, vers=vers, page=page)


def _json_download(body: dict, filename: str) -> Response:
    return Response(json.dumps(body, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/policy/template.json")
def policy_template(request: Request):
    """설명 달린 정책 양식 (11-25, 모달 JSON 탭)."""
    require_login(request)
    return _json_download(policy_form.template(), "policy-template.json")


@app.get("/policy/versions/{version_no}.json")
def policy_version_json(request: Request, version_no: int):
    """버전 설정 그대로 받기 (11-25): 받아서 고치고 다시 올린다."""
    require_login(request)
    v = next((x for x in store.list_versions() if x["version_no"] == version_no), None)
    if v is None:
        raise HTTPException(404, "정책 버전을 찾을 수 없습니다")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", v["label"] or f"ent-{version_no}")   # 헤더에 들어가는 파일 이름
    return _json_download(v["config"], f"{name}.json")


@app.get("/policy/new")
def new_policy(from_: int | None = Query(None, alias="from")):
    """예전 '질문으로 만들기' 화면 주소 → 설정 · 버전 위의 모달 (11-25)."""
    return RedirectResponse("/policy?new=1" + (f"&from={from_}" if from_ is not None else ""), status_code=303)


@app.post("/policy/new")
async def create_policy_from_form(request: Request):
    user = require_login(request)
    form = await request.form()
    check_csrf(request, form.get("csrf") or "")
    base_no = int(form["from"]) if (form.get("from") or "").isdigit() else None
    values, note = policy_form.parse(form), (form.get("note") or "").strip()
    base = next((v for v in store.list_versions() if v["version_no"] == base_no), None)
    try:
        config = policy_form.to_config(values, base["config"] if base else {"policy": {}})
        v = store.create_version(json.dumps(config, ensure_ascii=False).encode(), note=note, by=user)
    except (policy_form.FormError, policy_check.PolicyError) as exc:
        return _policy_page(request, None, None, status_code=400,
                            new={"base_no": base_no if base else None, "values": values, "error": str(exc), "note": note, "open_": True})
    return RedirectResponse(f"/policy?v={v['version_no']}", status_code=303)


@app.get("/policy/rules")
def policy_rules(request: Request, range: str | None = None, f: str | None = None):
    """Policy '규칙 상태' 탭 (11-08 Coverage 메뉴를 합침). 기간은 7일 · 30일 (11-12 보고서는 7일 · 14일로 바뀌어 따로)."""
    require_login(request)
    period = range_of(request, range if range in (None, *store.RULE_PERIODS) else "7d", store.RULE_PERIODS, "7d")
    health = store.rule_health(period)
    state = f if f in store.RULE_STATES else None
    return render(request, "policy_rules.html", period=period, health=health, state=state,
                  rules=[r for r in health["rules"] if not state or r["state"] == state], active="policy")


def _assist_page(request: Request, period: str | None, facts: dict | None = None, st: dict | None = None,
                 status_code: int = 200, **ctx) -> HTMLResponse:
    """화면 하나에 결과가 쌓인다 (11-29 사용자): 요약 · 제안 그룹 · 미리보기를 숨은 칸 state로 다음 요청에 넘긴다."""
    period = period if period in store.RULE_PERIODS else "30d"   # 기간을 세션에 기억하지 않는다 (이 화면 기본 30일)
    facts = facts or assist.facts(period)
    st = st or {"summary": None, "groups": [], "preview": False}
    groups = st["groups"]
    if st["summary"] is not None:
        ctx["summary"] = assist.annotate(st["summary"], facts, groups)   # 화면용 꼬리표만. state에는 원래 문장 그대로
    used = {e for g in groups for x in g["proposals"] for e in x["evidence"]}
    return render(request, "policy_assist.html", status_code, period=period, facts=facts, groups=groups,
                  stuck=assist.targets(facts, used) if groups else [],   # 고객 화면: 건수와 한 줄 이유만 (조건은 보고서에)
                  state=st, model_on=assist_model.enabled(), csrf=csrf_token(request), active="policy", **ctx)


@app.get("/policy/assist")
def policy_assist(request: Request, range: str | None = None):
    """정책 도우미: 판정 기록을 센 사실표 (설계 2026-11-28 v4). 모델 버튼은 CONSOLE_ASSIST_MODEL이 있을 때만.
    11-29: 이 세션의 마지막 결과가 같은 기간이면 다시 보여 준다 (새로고침 · 메뉴 이동에도 남게)."""
    require_login(request)
    period = range if range in store.RULE_PERIODS else "30d"
    saved = _ASSIST_SAVED.get(request.session.get("pa", ""))
    if not saved or saved["period"] != period:
        return _assist_page(request, period)
    facts, st = assist.facts(period), saved["st"]
    st = {**st, "groups": [_group(g, facts) for g in st["groups"]]}   # 기록이 바뀌었을 수 있어 다시 검산
    return _assist_done(request, period, facts, st)


# shortcut: 프로세스 메모리 · 세션 32개까지, 서버 재시작이나 여러 프로세스면 사라짐. 그때는 DB 표로
_ASSIST_SAVED: dict[str, dict] = {}


def _assist_keep(request: Request, period: str, st: dict) -> None:
    key = request.session.get("pa") or secrets.token_hex(8)
    request.session["pa"] = key
    _ASSIST_SAVED.pop(key, None)
    _ASSIST_SAVED[key] = {"period": period, "st": st}
    while len(_ASSIST_SAVED) > 32:
        _ASSIST_SAVED.pop(next(iter(_ASSIST_SAVED)))


def _assist_back(request: Request, period: str, st: dict, jump: str = "") -> RedirectResponse:
    """성공한 POST는 저장하고 GET으로 (새로고침 · 뒤로 가기에 다시 보내기 창이 안 뜨게). #jump로 새로 생긴 곳까지 내려간다."""
    _assist_keep(request, period, st)
    return RedirectResponse(f"/policy/assist?range={period}" + (f"#{jump}" if jump else ""), status_code=303)


def _strs(xs, n: int) -> list[str]:
    return [x.strip()[:n] for x in xs if isinstance(x, str) and x.strip()] if isinstance(xs, list) else []


def _group(g: dict, facts: dict) -> dict:
    """숨은 칸에서 돌아온 그룹 하나. 믿지 않는다: 제안은 recheck로 다시 검산하고, 나머지는 글자만 남긴다."""
    ids = assist.line_ids(facts)
    text = g.get("text") if isinstance(g.get("text"), str) else ""
    props = [x for x in (assist.recheck(facts, p, bool(text.strip())) for p in g.get("proposals") or [] if isinstance(p, dict)) if x]
    review = [{"tool": r["tool"], "evidence": ev, "why": str(r.get("why") or "")[:200], "on": r.get("on") is True}
              for r in g.get("review") or [] if isinstance(r, dict) and isinstance(r.get("tool"), str) and (ev := assist._cited(r, ids))]
    dropped = [{"title": str(d.get("title") or "")[:80], "why": str(d.get("why") or "")[:200]}
               for d in g.get("dropped") or [] if isinstance(d, dict)]
    notes = _strs(g.get("unexpressible"), 200)[:10]
    said = g.get("gaps") if isinstance(g.get("gaps"), list) else notes   # gaps 없는 옛 state: 문장을 OTHER로
    return {"text": text[:assist.TEXT_MAX], "proposals": props, "review": review[:10], "dropped": dropped[:20],
            "unexpressible": notes, "gaps": [x for x in map(assist.gap, said) if x][:10],
            "blocked": _strs(g.get("blocked"), 200)[:10]}


async def _assist_form(request: Request) -> tuple:
    """도우미 화면의 폼 하나 (11-29): 버튼마다 가는 곳만 다르고, state · 체크 · 문장이 늘 함께 온다."""
    require_login(request)
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    period = str(form.get("range", "30d"))
    period = period if period in store.RULE_PERIODS else "30d"
    facts = assist.facts(period)
    raw = str(form.get("state", "") or "")
    st = {"summary": None, "groups": [], "preview": False}
    if raw:
        try:
            s = json.loads(raw)
        except ValueError:
            raise HTTPException(400, "요청 값을 읽을 수 없습니다.") from None
        if not isinstance(s, dict) or not isinstance(s.get("groups", []), list):
            raise HTTPException(400, "요청 값을 읽을 수 없습니다.")
        ids = assist.line_ids(facts)
        if isinstance(s.get("summary"), list):
            st["summary"] = [{"text": x["text"].strip()[:300], "evidence": ev} for x in s["summary"]
                             if (ev := assist._cited(x, ids)) and isinstance(x.get("text"), str)]
        st["groups"] = [_group(g, facts) for g in s.get("groups", []) if isinstance(g, dict)]
        st["preview"] = s.get("preview") is True
    picks, tools = set(map(str, form.getlist("pick"))), set(map(str, form.getlist("add_tool")))
    items = set(map(str, form.getlist("item")))
    for g in st["groups"]:
        for n, p in enumerate(g["proposals"]):
            p["on"] = p["id"] in picks
            mine = [f"{p['id']}:{i['key']}" in items for i in p["items"]]
            for i, on in zip(p["items"], mine):   # 12-02 목록 항목 체크. 카드를 안 담았거나 하나도 안 골랐으면 전부
                i["on"] = on or not p["on"] or not any(mine)
            g["proposals"][n] = assist.repick(facts, p)   # 카드의 영향을 고른 항목 기준으로
        for r in g["review"]:
            r["on"] = r["tool"] in tools
    return form, period, facts, st


def _new_group(result: dict, text: str) -> dict:
    """모델이 방금 낸 제안 묶음. id 앞에 그룹 표시를 붙여 그룹끼리 체크박스가 섞이지 않게 한다."""
    tag = secrets.token_hex(2)
    for p in result["proposals"]:
        p["id"], p["on"] = f"{tag}-{p['id']}", False   # 12-01 사용자: 조이기 · 풀기 모두 사람이 고른다 (기본 담김 없음)
    return {"text": text, **result}


def _draft(facts: dict, st: dict) -> dict:
    chosen = [p for g in st["groups"] for p in g["proposals"] if p["on"]]
    return assist.draft(facts, chosen, [r["tool"] for g in st["groups"] for r in g["review"] if r["on"]])


def _assist_done(request: Request, period: str, facts: dict, st: dict, **ctx) -> HTMLResponse:
    """초안을 한 번 본 뒤에는 새 제안이 와도 미리보기를 지금 체크로 다시 만든다 (모델 없음)."""
    if st["preview"] and "preview" not in ctx:
        try:
            ctx["preview"] = _draft(facts, st)
        except (ValueError, policy_check.PolicyError):
            pass
    return _assist_page(request, period, facts, st, **ctx)


def _need_model() -> None:
    if not assist_model.enabled():
        raise HTTPException(409, "정책 도우미 모델이 설정되지 않았습니다.")


@app.post("/policy/assist/analyze")
async def policy_assist_analyze(request: Request):
    """기록 분석 버튼 하나 = 업무 요약 → 설정 제안 (모델 2~3회, 11-28 사용자). 요약이 실패하면 제안을 부르지 않는다.
    모델을 부르는 주소는 전부 POST + CSRF (링크 미리 읽기로 비용이 나가지 않게). 문장 그룹은 그대로 두고 기록 그룹만 바꾼다."""
    _, period, facts, st = await _assist_form(request)
    _need_model()
    try:
        st["summary"] = assist.summarize(facts)   # 근거 줄을 확인한 문장만 온다
        result = assist.propose(facts, st["summary"], "")
    except assist_model.ModelError:
        _assist_keep(request, period, st)
        return _assist_done(request, period, facts, st, model_failed=True)
    st["groups"] = [_new_group(result, "")] + [g for g in st["groups"] if g["text"]]
    return _assist_back(request, period, st, "pa-table")


@app.post("/policy/assist/request")
async def policy_assist_request(request: Request):
    """자연어 경로: 관리자 문장 → 설정 제안 (모델 1~2회, 별도 지시문). 검사는 기록 경로와 같다. 그룹은 문장마다 쌓인다 (11-29 사용자)."""
    form, period, facts, st = await _assist_form(request)
    _need_model()
    text = str(form.get("text", ""))
    if not text.strip() or len(text) > assist.TEXT_MAX:
        raise HTTPException(400, f"문장을 1~{assist.TEXT_MAX}자로 적어 주세요.")
    try:
        result = assist.propose(facts, [], text.strip())
    except assist_model.ModelError:
        _assist_keep(request, period, st)
        return _assist_done(request, period, facts, st, model_failed=True, text=text)
    st["groups"].append(_new_group(result, text.strip()))
    return _assist_back(request, period, st, f"pa-g{len(st['groups'])}")


@app.post("/policy/assist/draft")
async def policy_assist_draft(request: Request):
    """고른 제안 → 초안 미리보기 (모델 없음). 숨은 칸은 믿지 않고 assist.draft가 다시 검증 · 계산한다. 표 · 체크는 그대로 남는다."""
    _, period, facts, st = await _assist_form(request)
    try:
        preview = _draft(facts, st)
    except (ValueError, policy_check.PolicyError) as exc:   # PolicyError도 ValueError지만 뜻을 드러내려고 둘 다
        st["preview"] = False
        _assist_keep(request, period, st)
        return _assist_page(request, period, facts, st, status_code=400, draft_error=f"초안을 만들 수 없어요: {exc}")
    st["preview"] = True
    return _assist_back(request, period, st, "pa-preview")


@app.post("/policy/assist/remove")
async def policy_assist_remove(request: Request):
    """그룹 하나 빼기 (11-29): 잘못 쓴 문장의 제안을 치운다. 모델 없음."""
    form, period, _, st = await _assist_form(request)
    try:
        st["groups"].pop(int(str(form.get("group", ""))))
    except (ValueError, IndexError):
        raise HTTPException(400, "뺄 묶음을 찾을 수 없습니다.") from None
    return _assist_back(request, period, st, "pa-table" if st["groups"] else "")


@app.post("/policy/assist/reset")
def policy_assist_reset(request: Request, range: str = Form("30d"), csrf: str = Form("")):
    """처음부터: 이 세션에 남긴 결과를 지운다."""
    require_login(request)
    check_csrf(request, csrf)
    _ASSIST_SAVED.pop(request.session.get("pa", ""), None)
    return RedirectResponse(f"/policy/assist?range={range if range in store.RULE_PERIODS else '30d'}", status_code=303)


@app.post("/policy/assist/report")
async def policy_assist_report(request: Request):
    """PD 담당용 보고서 (Markdown 내려받기). 숨은 칸의 제안은 recheck로 다시 계산한 것만 쓴다.
    규칙 개선 후보는 여기서 모델을 1회 부른다. 실패하면 근거 부족 줄만 넣는다."""
    _, period, facts, st = await _assist_form(request)
    props = [p for g in st["groups"] for p in g["proposals"]]
    used = {e for x in props for e in x["evidence"]}
    try:
        rules = assist.rule_candidates(facts, used, model=assist_model.enabled())
    except assist_model.ModelError:
        rules = assist.rule_candidates(facts, used, model=False)
    gaps = [{**x, "request": g["text"]} for g in st["groups"] for x in g["gaps"]][:20]
    md = assist.report_md(facts, rules, assist.core_candidates(facts, props), gaps)
    return Response(md, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="policy-assist-{period}.md"'})


@app.post("/policy/assist/save")
def policy_assist_save(request: Request, config: str = Form(""), note: str = Form(""), csrf: str = Form("")):
    """초안으로 저장만 (적용 안 함). 기존 버전 저장과 같은 길: store.create_version이 PD 검증을 다시 한다."""
    user = require_login(request)
    check_csrf(request, csrf)
    try:
        v = store.create_version(config.encode(), note=note.strip(), by=user)
    except policy_check.PolicyError as exc:
        raise HTTPException(400, f"저장하지 않았습니다: {exc}") from None
    return RedirectResponse(f"/policy?v={v['version_no']}", status_code=303)


@app.get("/users")
def users(request: Request, tab: str = "accounts"):
    """1차: 서버 설정 관리자 계정 1개만 보여 준다. 초대·역할은 계정 기능(Cognito)을 붙일 때 (11-07)."""
    require_login(request)
    at = request.session.get("login_at")
    return render(request, "users.html", tab="log" if tab == "log" else "accounts",
                  login_at=datetime.fromisoformat(at) if at else None,
                  history=store.policy_history(), active="users")


@app.post(UPLOAD_PATH)
def create_policy_version(request: Request, file: UploadFile = File(...), note: str = Form(""), csrf: str = Form("")):
    user = require_login(request)
    check_csrf(request, csrf)
    raw = file.file.read(policy_check.MAX_BYTES + 1)   # 상한+1까지만 읽어 큰 파일로 메모리를 잡지 않음
    try:
        v = store.create_version(raw, note=note.strip(), by=user)
    except policy_check.PolicyError as exc:
        return _policy_page(request, None, None, status_code=400,
                            new={"error": str(exc), "note": note.strip(), "mode": "json", "open_": True})
    return RedirectResponse(f"/policy?v={v['version_no']}", status_code=303)


@app.post('/policy/apply')
def apply_policy(request: Request,version_no: int=Form(...),expected_apply_id: int=Form(...),
                 note: str=Form(''),csrf: str=Form('')):
    user=require_login(request)
    check_csrf(request,csrf)
    if not database.enabled() or os.environ.get('CONSOLE_POLICY_APPLY_ENABLED')!='1':
        raise HTTPException(409,'Guard의 DB 정책 연결 확인 후 적용 기능을 활성화하세요')
    from console.postgres_repository import Repository,ApplyConflict
    try:
        Repository().apply(version_no,expected_apply_id=expected_apply_id,note=note,by=user)
    except ApplyConflict as exc:
        return _policy_page(request,version_no,None,status_code=409,error=str(exc))
    except policy_check.PolicyError as exc:
        return _policy_page(request,version_no,None,status_code=400,error=str(exc))
    return RedirectResponse(f'/policy?v={version_no}',status_code=303)


@app.get('/runtime')
def runtime_status(request: Request):
    require_login(request)
    if not database.enabled():
        raise HTTPException(409,'Runtime 상태는 DB 모드에서 조회할 수 있습니다')
    from console.postgres_repository import Repository
    repo=Repository()
    return render(request,'runtime.html',active='runtime',rows=repo.statuses(),health=repo.health())
