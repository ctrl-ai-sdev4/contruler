"""Admin Console 서버 (서버 렌더링). 실행: uvicorn console.app:app

페이지 주소는 설계 문서 5절. 화면 상태(기간·필터·선택)는 전부 주소 조건에 둔다.
Policy는 1차 보기 + 초안 올리기만. 적용·되돌리기는 2차.
"""

from __future__ import annotations

import csv
import hmac
import io
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from console import auth, labels, policy_check, review, store

HERE = Path(__file__).resolve().parent
CSV_MAX_ROWS = 10_000

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
# 로그인·로그아웃 POST는 SameSite=Lax 쿠키로 막고, 데이터를 바꾸는 폼(정책 초안)은 CSRF 토큰도 확인한다
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("CONSOLE_SECRET") or os.urandom(32).hex(),
                   session_cookie="console", max_age=8 * 3600, same_site="lax",
                   https_only=os.environ.get("CONSOLE_INSECURE_COOKIE") != "1")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(L=labels, DECISION_LABEL=labels.DECISION)
templates.env.filters["kst"] = lambda t, fmt="%H:%M:%S": t.astimezone(store.KST).strftime(fmt) if t else "—"
templates.env.filters["pct"] = lambda x: "—" if x is None else f"{x * 100:.1f}%"
templates.env.filters["held"] = lambda r: labels.held(r["held_level"], r["held_unknown"])
# 화면의 호출 번호는 1부터 (데이터 trajectory_index는 0부터)
templates.env.filters["call_no"] = lambda i: "—" if i is None else str(i + 1)


def _public(x):
    """PD 설정의 `_`로 시작하는 키는 메모(주석)라 화면 값에서 뺀다."""
    if isinstance(x, dict):
        return {k: _public(v) for k, v in x.items() if not k.startswith("_")}
    return [_public(v) for v in x] if isinstance(x, list) else x


# 설정 값 표시용 JSON. 한글은 그대로 (HTML 이스케이프는 Jinja 자동 이스케이프가 맡음)
templates.env.filters["setting_json"] = lambda v, indent=None: json.dumps(_public(v), ensure_ascii=False, indent=indent)
# 지금 주소 조건에서 일부만 바꾼 링크. 값이 None이면 그 조건을 뺀다
templates.env.globals["qs"] = lambda query, **change: "?" + urlencode(
    {k: v for k, v in {**query, **change}.items() if v is not None})


class LoginRequired(Exception):
    pass


@app.exception_handler(LoginRequired)
def _to_login(request: Request, _exc: LoginRequired):
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target)}", status_code=303)


def require_login(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise LoginRequired
    return user


def period_of(value: str) -> str:
    if value not in store.PERIODS:
        raise HTTPException(400, f"알 수 없는 기간: {value}")
    return value


def flag_of(value: str | None) -> bool | None:
    """체크박스 조건. "1"만 켬, 나머지는 조건 없음 (화면에 안 보이는 '끔' 조건을 만들지 않는다)."""
    return True if value == "1" else None


def render(request: Request, name: str, status_code: int = 200, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {"user": request.session.get("user"), **ctx},
                                      status_code=status_code)


# ---------- 로그인 ----------

@app.get("/login")
def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", next=auth.safe_next(next), error=None)


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/")):
    if not auth.verify(email, password):
        return render(request, "login.html", status_code=401, next=auth.safe_next(next),
                      error="이메일 또는 비밀번호가 맞지 않습니다.")
    request.session["user"] = email.strip().lower()
    return RedirectResponse(auth.safe_next(next), status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------- 화면 ----------

@app.get("/")
def overview(request: Request, range: str = "today"):
    require_login(request)
    return render(request, "overview.html", period=period_of(range), o=store.overview(range),
                  query=dict(request.query_params), active="overview")


def _decision_filters(decision, fail_closed, reason_code, rule_id, tool_name, session_id, has_unknown) -> dict:
    return dict(decision=decision or None, fail_closed=flag_of(fail_closed), reason_code=reason_code or None,
                rule_id=rule_id or None, tool_name=tool_name or None, session_id=session_id or None,
                has_unknown=flag_of(has_unknown))


@app.get("/decisions")
def decisions(request: Request, range: str = "today", decision: str = "stopped", fail_closed: str | None = None,
              reason_code: str | None = None, rule_id: str | None = None, tool_name: str | None = None,
              session_id: str | None = None, has_unknown: str | None = None, cursor: str | None = None,
              selected: str | None = None):
    require_login(request)
    period = period_of(range)
    filters = _decision_filters(decision, fail_closed, reason_code, rule_id, tool_name, session_id, has_unknown)
    page = store.list_decisions(period, cursor=cursor, **filters)
    page["items"] = review.group_repeats(page["items"])
    detail = store.get_decision(selected) if selected else None   # 줄을 눌렀을 때만 오른쪽 패널
    query = {k: v for k, v in request.query_params.items() if k not in ("cursor", "selected")}
    return render(request, "decisions.html", period=period, page=page, detail=detail, query=query,
                  filters=filters, trend=store.decision_trend(period, **filters), active="decisions")


@app.get("/decisions.csv")
def decisions_csv(request: Request, range: str = "today", decision: str = "stopped", fail_closed: str | None = None,
                  reason_code: str | None = None, rule_id: str | None = None, tool_name: str | None = None,
                  session_id: str | None = None, has_unknown: str | None = None):
    require_login(request)
    filters = _decision_filters(decision, fail_closed, reason_code, rule_id, tool_name, session_id, has_unknown)
    period = period_of(range)
    cursor, out = None, []
    while True:   # 최대 1만 행
        page = store.list_decisions(period, cursor=cursor, limit=store.MAX_LIMIT, **filters)
        out += page["items"]
        cursor = page["next_cursor"]
        if not cursor or len(out) >= CSV_MAX_ROWS:
            break
    rows = out[:CSV_MAX_ROWS]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["decided_at_kst", "decision", "reason_code", "rule_id", "session_id", "trajectory_index",
                "tool_name", "targets", "destinations", "held", "explanation", "decision_id"])
    for r in rows:
        w.writerow([r["decided_at"].astimezone(store.KST).isoformat(), r["decision"], r["reason_code"], r["rule_id"],
                    r["session_id"], r["trajectory_index"], r["tool_name"], " ".join(r["target_ids"]),
                    " ".join(r["destination_domains"]), labels.held(r["held_level"], r["held_unknown"]),
                    r["explanation"] or "", r["decision_id"]])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="decisions.csv"'})


@app.get("/decisions/{decision_id}")
def decision_page(request: Request, decision_id: str):
    require_login(request)
    d = store.get_decision(decision_id)
    if d is None:
        raise HTTPException(404, "판정을 찾을 수 없습니다")
    return RedirectResponse(f"/decisions?decision=&session_id={quote(d['session_id'])}&selected={quote(decision_id)}"
                            f"&range=30d", status_code=303)


@app.get("/sessions")
def sessions(request: Request, range: str = "today", flag: str = "needs_review", q: str | None = None,
             cursor: str | None = None, selected: str | None = None):
    require_login(request)
    period = period_of(range)
    if flag not in store.SESSION_FLAGS:
        raise HTTPException(400, f"알 수 없는 목록 조건: {flag}")
    page = store.list_sessions(period, flag=flag, q=q or None, cursor=cursor)
    sid = selected or (page["items"][0]["session_id"] if page["items"] else None)
    query = {k: v for k, v in request.query_params.items() if k not in ("cursor", "selected")}
    return render(request, "sessions.html", period=period, page=page, flag=flag, q=q or "", query=query,
                  detail=store.get_session(sid) if sid else None, active="sessions")


@app.get("/sessions/{session_id}.json")
def session_json(request: Request, session_id: str):
    require_login(request)
    s = store.get_session(session_id)
    if s is None:
        raise HTTPException(404, "세션을 찾을 수 없습니다")
    body = {k: v for k, v in s.items() if k != "rows"}
    return JSONResponse(json_safe(body), headers={"Content-Disposition": f'attachment; filename="{session_id}.json"'})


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
    if not expected or not hmac.compare_digest(expected, token):
        raise HTTPException(403, "요청을 확인할 수 없습니다. 화면을 새로고침한 뒤 다시 시도하세요.")


def _policy_page(request: Request, v: int | None, all: str | None, status_code: int = 200, error: str | None = None):
    state = store.policy_state()
    versions = store.list_versions()
    draft = next((x for x in versions if x["status"] == "draft"), None)
    selected = v or (draft or {}).get("version_no") or state["active_no"]
    settings = store.version_settings(selected, show_all=all == "1") if selected else None
    if v is not None and settings is None:
        raise HTTPException(404, "정책 버전을 찾을 수 없습니다")
    return render(request, "policy.html", status_code=status_code, active="policy", state=state, versions=versions,
                  draft=draft, settings=settings, history=store.policy_history(), show_all=all == "1",
                  query=dict(request.query_params), csrf=csrf_token(request), error=error,
                  max_kb=policy_check.MAX_BYTES // 1024, note_max=store.NOTE_MAX)


@app.get("/policy")
def policy(request: Request, v: int | None = None, all: str | None = None):
    require_login(request)
    return _policy_page(request, v, all)


@app.post("/policy/versions")
def create_policy_version(request: Request, file: UploadFile = File(...), note: str = Form(""), csrf: str = Form("")):
    user = require_login(request)
    check_csrf(request, csrf)
    raw = file.file.read(policy_check.MAX_BYTES + 1)   # 상한+1까지만 읽어 큰 파일로 메모리를 잡지 않음
    try:
        v = store.create_version(raw, note=note.strip(), by=user)
    except policy_check.PolicyError as exc:
        return _policy_page(request, None, None, status_code=400, error=str(exc))
    return RedirectResponse(f"/policy?v={v['version_no']}", status_code=303)
