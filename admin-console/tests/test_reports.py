"""Reports 계산값 (CONTRULER 운영 보고서). 직접 만든 행과 고정 시각으로 숫자를 정확히 맞춘다."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from factory import apply, deny, escalate, row, unknown, version

from console import labels, policy_check, store

NOW = datetime(2026, 11, 7, 3, 0, tzinfo=timezone.utc)   # KST 11/07 12:00


def at(days: float, **kw):
    """NOW에서 days일 앞 시각."""
    return {"decided_at": NOW - timedelta(days=days), **kw}


def kpi(rep, key):
    return next(k for k in rep["kpi"] if k["key"] == key)


# ---------- 설정 → 규칙 표 ----------

def test_setting_rules_match_pd_registry():
    """labels.SETTING_RULES = PD registry.rego의 필수 settings (optional 제외)."""
    text = (policy_check.PD_ROOT / "policy" / "registry.rego").read_text()
    want: dict[str, set] = {}
    parts = re.split(r'"((?:AUTH|INV|TRJ|UNC)-[A-Z0-9-]+)":\s*\{', text)
    for rule, body in zip(parts[1::2], parts[2::2]):
        settings = re.search(r'"settings":\s*\[([^\]]*)\]', body)
        for key in re.findall(r'"(\w+)"', settings.group(1)):
            want.setdefault(key, set()).add(rule)
    assert {k: set(v) for k, v in labels.SETTING_RULES.items()} == want
    assert set(labels.SETTING_RULES) <= set(labels.SETTING)
    assert {r for v in labels.SETTING_RULES.values() for r in v} <= set(labels.RULE)


# ---------- 표지 ----------

def test_doc_number_and_basis(rows, policy):
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [row(**at(1)), deny(**at(2), version="core-0.1.0+ent-1"), row(**at(9))]
    rep = store.report("7d", now=NOW)
    assert rep["doc"]["no"] == "RPT-20261107-W"
    assert store.report("30d", now=NOW)["doc"]["no"] == "RPT-20261107-M"
    assert rep["doc"]["total"] == 2
    assert rep["doc"]["versions"] == ["core-0.1.0+ent-1", "core-0.1.0+ent-3"]
    assert (rep["doc"]["start"], rep["doc"]["end"]) == (NOW - timedelta(days=7), NOW)


# ---------- 1. 요약: 핵심 지표 ----------

def test_kpi_current_previous_and_four_week_average(rows, policy):
    policy([], [])
    rows += [deny(**at(1)), escalate(**at(2)), row("TRANSFORM", **at(3)), row(**at(3))]   # 이번 주 멈춤 2
    rows += [deny(**at(8)) for _ in range(4)]     # 전주 4
    rows += [deny(**at(15)) for _ in range(6)]    # 3주 전 6 (4주째는 0)
    rows += [deny(**at(40))]                      # 4주 밖
    rep = store.report("7d", now=NOW)
    k = kpi(rep, "stopped")
    assert (k["cur"], k["prev"], k["avg4"]) == (2, 4, 3.0)   # (2+4+6+0)/4
    assert kpi(rep, "total")["cur"] == 4
    assert kpi(store.report("30d", now=NOW), "stopped")["avg4"] is None   # 30일은 4주 평균 없음


def test_kpi_sensitive_outbound_attempts_and_allowed(rows, policy):
    policy([], [])
    rows += [deny(**at(1), held_level="CONFIDENTIAL", domains=["x.test"], classes=["EXTERNAL"]),
             escalate(**at(1), held_level="SENSITIVE", domains=["y.test"], classes=["UNKNOWN"]),
             row(**at(1), held_level="CONFIDENTIAL", domains=["p.test"], classes=["TRUSTED_EXTERNAL"]),
             row(**at(1), held_level="CONFIDENTIAL", domains=["corp.test"], classes=["INTERNAL"]),
             deny(**at(1), held_level="INTERNAL", domains=["x.test"], classes=["EXTERNAL"])]   # 기밀 아님
    rep = store.report("7d", now=NOW)
    out = kpi(rep, "sensitive_out")
    assert (out["cur"], out["allowed"]) == (2, 0)
    assert kpi(rep, "sensitive_allowed_out")["cur"] == 1   # 거래처 1, 사내는 뺌


def test_kpi_review_sessions_and_fail_closed(rows, policy):
    policy([], [])
    rows += [deny(**at(1), session_id="a"), row(**at(1), session_id="a"), row(**at(1), session_id="b"),
             deny(**at(1), session_id="c", fail_closed=True)]
    rep = store.report("7d", now=NOW)
    assert kpi(rep, "review_sessions")["cur"] == 2
    assert kpi(rep, "fail_closed")["cur"] == 1


# ---------- 1. 요약: 결정이 필요한 항목 ----------

DEST = {"status": "AVAILABLE", "value": {"org_boundary": {"domains": ["corp.test"]}, "allow": ["partner.test"],
                                         "deny": ["evil.test"]}}


def test_asks_unregistered_destinations_with_wait_days(rows, policy):
    policy([version(1, "ent-1", destination_policy=DEST)], [apply(1, 1, 0)])
    rows += [escalate(**at(1), domains=["New.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL"),
             row(**at(2), domains=["new.test"], classes=["EXTERNAL"]),
             row(**at(9), domains=["new.test"], classes=["EXTERNAL"]),    # 처음 본 날 = 9일 전 (기간 밖이어도)
             deny(**at(1), domains=["evil.test"], classes=["EXTERNAL"]),     # 금지 목록에 있음
             escalate(**at(1), domains=["partner.test"], classes=["EXTERNAL"]),
             escalate(**at(1), domains=["corp.test"], classes=["INTERNAL"]),
             row(**at(1), domains=["quiet.test"], classes=["EXTERNAL"])]    # 멈춘 적 없음 → 빼
    asks = [a for a in store.report("7d", now=NOW)["asks"] if a["kind"] == "destination"]
    assert [(a["domain"], a["calls"], a["stopped"], a["sensitive"], a["days"]) for a in asks] == [
        ("new.test", 2, 1, 1, 10)]   # 처음 본 날 10/29(KST)부터 11/07까지 = 10일째


def test_asks_unset_settings_once(rows, policy):
    policy([version(1, "ent-1", tool_policy={"status": "AVAILABLE", "value": {"allow": ["x"]}})],
           [apply(1, 1, 0)])
    asks = [a for a in store.report("7d", now=NOW)["asks"] if a["kind"] == "settings"]
    assert len(asks) == 1
    assert "tool_policy" not in asks[0]["keys"] and "secret_policy" in asks[0]["keys"]


# ---------- 2. 위험과 변화 ----------

def test_trend_eight_weeks_with_versions_and_average(rows, policy):
    policy([version(1, "ent-1"), version(2, "ent-2")],
           [apply(1, 1, 0), apply(2, 2, 13)])   # T0=10/22 → 11/04 적용 = 이번 주
    rows += [deny(**at(1)), escalate(**at(1)), row(**at(1)), deny(**at(20)), deny(**at(55))]
    rep = store.report("7d", now=NOW)
    t = rep["trend"]
    assert len(t["weeks"]) == 8
    assert (t["weeks"][-1]["deny"], t["weeks"][-1]["escalate"]) == (1, 1)
    assert t["weeks"][-3]["deny"] == 1 and t["weeks"][0]["deny"] == 1
    assert t["weeks"][-1]["versions"] == ["ent-2"]
    assert t["avg4"] == (2 + 0 + 1 + 0) / 4


def test_top_risks_group_rule_and_first_domain_with_previous(rows, policy):
    policy([], [])
    rows += [deny(**at(1), domains=["a.test", "b.test"], session_id="s1"),
             deny(**at(2), domains=["a.test"], session_id="s2"),
             deny(**at(2), domains=["a.test"], session_id="s2"),
             deny(**at(9), domains=["a.test"]),                     # 전주
             escalate(**at(1), domains=["c.test"]),
             row("TRANSFORM", **at(1), rule_id="AUTH-HB-040")]
    top = store.report("7d", now=NOW)["top"]
    assert [(x["rule_id"], x["domain"], x["n"], x["prev"], x["sessions"]) for x in top] == [
        ("AUTH-HB-050", "a.test", 3, 1, 2), ("TRJ-010", "c.test", 1, 0, 1)]
    assert top[0]["decision"] == "DENY" and top[0]["name"]


def test_sessions_order_retry_then_sensitive_out_then_stopped(rows, policy):
    policy([], [])
    rows += [deny(**at(1, session_id="many", trajectory_index=i, tool_name=f"t{i}")) for i in range(3)]   # 도구가 달라 반복 아님
    rows += [escalate(**at(1, session_id="out", trajectory_index=0), held_level="CONFIDENTIAL",
                      domains=["x.test"], classes=["EXTERNAL"])]
    rows += [deny(**at(1.1, session_id="retry", trajectory_index=0, tool_name="run_script")),
             row(**at(1.0, session_id="retry", trajectory_index=1, tool_name="run_script"))]
    rows += [row(**at(1, session_id="calm"))]
    s = store.report("7d", now=NOW)["sessions"]
    assert [x["session_id"] for x in s] == ["retry", "out", "many"]
    assert s[0]["retried"] == "run_script" and s[1]["sensitive_out"] == ["x.test"] and s[2]["stopped"] == 3


def test_new_destinations_and_tools_against_30_days_before(rows, policy):
    policy([], [])
    rows += [row(**at(1), domains=["fresh.test"], tool_name="export_drive_file"),
             deny(**at(2), domains=["fresh.test"]),
             row(**at(1), domains=["old.test"]), row(**at(20), domains=["old.test"]),   # 30일 안에 있었음
             row(**at(1), domains=["back.test"]), row(**at(45), domains=["back.test"])]  # 30일보다 전 → 새로
    new = store.report("7d", now=NOW)["new"]
    got = {(x["kind"], x["name"]): (x["calls"], x["stopped"]) for x in new}
    assert got == {("destination", "fresh.test"): (2, 1), ("destination", "back.test"): (1, 0),
                   ("tool", "export_drive_file"): (1, 0)}


# ---------- 3. 데이터와 보호 상태 ----------

def test_leaks_group_outside_destinations_and_count_internal(rows, policy):
    policy([], [])
    rows += [row(**at(1), held_level="CONFIDENTIAL", domains=["p.test"], classes=["TRUSTED_EXTERNAL"], session_id="a"),
             row(**at(1), held_level="SENSITIVE", domains=["p.test"], classes=["TRUSTED_EXTERNAL"], session_id="b"),
             row(**at(1), held_level="CONFIDENTIAL", domains=["corp.test"], classes=["INTERNAL"]),
             deny(**at(1), held_level="CONFIDENTIAL", domains=["p.test"], classes=["TRUSTED_EXTERNAL"])]
    rep = store.report("7d", now=NOW)
    (leak,) = rep["leaks"]
    assert (leak["domain"], leak["classes"], leak["n"], leak["sessions"]) == ("p.test", ["TRUSTED_EXTERNAL"], 2, 2)
    assert leak["levels"] == {"CONFIDENTIAL": 1, "SENSITIVE": 1}
    assert rep["leaks_internal"] == 1


def test_gaps_unset_settings_and_indeterminate_rules(rows, policy):
    policy([version(1, "ent-1")], [apply(1, 1, 0)])
    rows += [unknown(**at(1)) for _ in range(5)] + [row("ESCALATE", **at(1), reason_code="X", rule_id="TRJ-020", status="INDETERMINATE") for _ in range(4)]
    gaps = store.report("7d", now=NOW)["gaps"]
    unset = {g["key"]: g["rules"] for g in gaps if g["kind"] == "unset"}
    assert unset["secret_policy"] == ["AUTH-HB-090"] and unset["limits"] == ["AUTH-HB-040", "TRJ-060"]
    ind = [g for g in gaps if g["kind"] == "indeterminate"]
    assert [(g["rule_id"], g["n"], g["missing"]) for g in ind] == [("AUTH-HB-020", 5, ["실제 행동"])]


def limits(n):
    return {"status": "AVAILABLE", "value": {"per_request": [
        {"actions": ["READ"], "max_targets": n, "kind": "ADJUSTABLE", "on_unknown_count": "INDETERMINATE"}]}}


def test_policy_changes_count_new_deny_and_lowered_limits(rows, policy):
    old = {"status": "AVAILABLE", "value": {"deny": ["evil.test"]}}
    new = {"status": "AVAILABLE", "value": {"deny": ["evil.test", "rival.test"]}}
    policy([version(1, "ent-1", destination_policy=old, limits=limits(200)),
            version(2, "ent-2", destination_policy=new, limits=limits(100))],
           [apply(1, 1, 0), apply(2, 2, 13)])
    v2 = "core-0.1.0+ent-2"
    rows += [deny(**at(1), domains=["rival.test"], version=v2), deny(**at(1), domains=["rival.test"], version=v2),
             deny(**at(1), domains=["evil.test"], version=v2),                          # 원래 금지 → 안 셈
             deny(**at(1), domains=["rival.test"], version="core-0.1.0+ent-1"),          # 이전 버전 → 안 셈
             row("DENY", **at(1), rule_id="TRJ-060", reason_code="LIMIT", version=v2),
             row("TRANSFORM", **at(1), rule_id="AUTH-HB-040", reason_code="LIMIT", version=v2)]   # 멈춤 아님
    (c,) = store.report("7d", now=NOW)["changes"]
    assert c["label"] == "ent-2" and c["active"]
    assert c["new_deny"] == ["rival.test"] and c["lowered"] == ["limits"]
    assert (c["stopped_new_deny"], c["stopped_lowered"]) == (2, 1)
    assert "destination_policy" in c["changed"] and c["note"] == "메모 2"


def test_no_policy_change_outside_period(rows, policy):
    policy([version(1, "ent-1")], [apply(1, 1, 0)])   # 10/22 적용 → 7일 기간 밖
    assert store.report("7d", now=NOW)["changes"] == []


# ---------- 화면 ----------

from test_app import EMAIL, client, login  # noqa: E402,F401  (같은 로그인 fixture)


def test_reports_page(client):
    assert client.get("/reports", follow_redirects=False).status_code == 303   # 로그인 필요
    login(client)
    page = client.get("/reports?range=7d").text
    assert re.search(r"<title>RPT-\d{8}-W</title>", page)   # 인쇄 PDF 파일 이름 = 문서 번호
    assert "AI 에이전트 보안" not in page   # 제품 범위를 넘는 말은 쓰지 않음
    assert "CONTROL + RULE + CONTROLLER" in page   # 로고 밑 문구 (브랜드 가이드)
    for h in ("CONTRULER 운영 보고서", "1. 요약", "2. 위험과 변화", "3. 데이터와 보호 상태", "부록. 산정 기준과 원본",
              "다른 형식으로 받기", EMAIL):
        assert h in page
    assert 'onclick="window.print()"' in page
    assert 'href="/reports" class="on"' in page   # 메뉴
    assert re.search(r"<title>RPT-\d{8}-M</title>", client.get("/reports?range=30d").text)


def test_reports_wording_states_policy_stops_and_send_attempts(client):
    # 11-07 Codex 검토: 멈춘 호출을 '위험'으로 단정하지 않고, 판정 기록은 전송 시도까지만 알므로 '나갔다'고 쓰지 않는다
    login(client)
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/reports?range=30d").text))
    assert "위험한 호출" not in page and re.search(r"정책에 따라 [\d,]+건 ?을 멈췄습니다", page)
    assert "허용돼" not in page and "나간 기밀" not in page
    assert "전송 시도가 허용된 기밀" in page and "거래처·회사 밖 전송 시도가 허용된 기밀 데이터" in page


def test_reports_preview_links_numbers_to_decisions(client, rows):
    # 11-07 Codex 검토(R-3): 윗선에 요약을 보여준 뒤 감사 질문이 나오면 같은 조건의 판정까지 바로. 인쇄 PDF에는 안 나옴
    from factory import deny, escalate
    login(client)
    out = dict(held_level="CONFIDENTIAL", classes=["EXTERNAL"], domains=["new.test"])
    ind = {"AUTH-HB-050": {"status": "MATCH"}, "TRJ-020": {"status": "INDETERMINATE"}}
    rows += [deny(**out, rule_results=ind) for _ in range(5)] + [escalate(**out)]
    page = client.get("/reports?range=7d").text
    for href in ('/decisions?range=7d&amp;decision=stopped',
                 '/decisions?range=7d&amp;decision=&amp;held=sensitive&amp;dest_top=outside',
                 '/decisions?range=7d&amp;decision=&amp;domain=new.test',
                 '/decisions?range=7d&amp;decision=stopped&amp;rule_id=AUTH-HB-050&amp;domain=new.test',
                 '/decisions?range=7d&amp;decision=&amp;check=TRJ-020%3AINDETERMINATE'):
        assert f'class="rp-lk" href="{href}"' in page, href
    css = (store.FIXTURE.parent.parent / "console" / "static" / "app.css").read_text()
    assert re.search(r"@media print\{[^}]*\.rp-lk[^}]*display:none", css)


def test_reports_export_panel_offers_audit_zip_and_policy_history(client):
    # R-4: 감사 근거 ZIP을 화면 이동 없이 바로, 정책 버전 기록도 같은 칸에서
    login(client)
    panel = client.get("/reports?range=30d").text.split('aria-label="내보내기"')[1]
    assert '<a class="btn" href="/reports/audit.zip?range=30d">감사 근거 ZIP</a>' in panel
    assert 'href="/policy"' in panel and "정책 버전 기록" in panel


def test_reports_rejects_unknown_range_and_type(client):
    login(client)
    assert client.get("/reports?range=today").status_code == 400
    assert client.get("/reports?type=other").status_code == 400


def test_overview_pdf_button_links_to_reports(client):
    login(client)
    assert 'href="/reports?range=7d"' in client.get("/?range=today").text
    assert 'href="/reports?range=30d"' in client.get("/?range=30d").text


def test_reports_header_pdf_and_format_links(client):
    login(client)
    page = client.get("/reports?range=30d").text
    header = page.split('<main class="content">')[0]
    assert 'onclick="window.print()"' not in header   # 11-08: PDF는 패널 한 곳 (패널이 스크롤을 따라와서 머리 버튼 불필요)
    aside = page.split('aria-label="내보내기"')[1]
    assert 'onclick="window.print()"' in aside
    assert 'href="/decisions.csv?range=30d&amp;decision=stopped"' in aside
    assert 'href="/sessions?range=30d&amp;flag=all"' in aside
    assert 'href="/decisions?range=30d"' in aside
    assert 'href="/reports?type=audit&amp;range=30d"' in aside   # ZIP = 감사 근거 묶음 화면


# ---------- 감사 근거 묶음 (ZIP) ----------

import hashlib  # noqa: E402
import io  # noqa: E402
import zipfile  # noqa: E402


def test_audit_bundle_period_rows_versions_rules(rows, policy):
    policy([version(1, "ent-1"), version(2, "ent-2"), version(3, "ent-3")],
           [apply(1, 1, 0), apply(2, 2, 13), apply(3, 3, 30)])   # ent-3은 끝 시각 뒤 (11/21)
    rows += [row(**at(2)), deny(**at(1), version="core-0.1.0+ent-2"), row(**at(9)),
             row(**at(-1))]   # 끝 시각 뒤 행은 빠짐
    b = store.audit_bundle("7d", end=NOW)
    assert b["no"] == "AUD-20261107"
    assert [r["decided_at"] for r in b["rows"]] == [NOW - timedelta(days=2), NOW - timedelta(days=1)]   # 시각 순
    assert [r["decision"] for r in b["stopped"]] == ["DENY"] and b["stopped"][0]["explanation"] is not None
    # 기간 중 적용돼 있던 버전 + 행이 가리키는 버전 (ent-3은 기간 뒤 적용이지만 행이 가리킴)
    assert [v["label"] for v in b["versions"]] == ["ent-1", "ent-2", "ent-3"]   # ent-1은 기간 앞부분(11/04 전)에 적용 중
    assert {r["rule_id"] for r in b["rules"]} == set(labels.RULE)


def _zip(client, query):
    r = client.get(f"/reports/audit.zip?{query}")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    return r.content, zipfile.ZipFile(io.BytesIO(r.content))


def test_audit_zip_files_and_checksums_match_page(client):
    login(client)
    end = int(datetime.now(timezone.utc).timestamp())   # fixture 행은 1분 전까지라 모두 들어감
    raw, z = _zip(client, f"range=30d&end={end}")
    names = z.namelist()
    assert names == ["decisions.jsonl", "policy_versions.json", "rules.json", "stopped.csv", "SHA256SUMS.txt"]
    sums = dict(line.split("  ")[::-1] for line in z.read("SHA256SUMS.txt").decode().splitlines())
    for name in names[:-1]:
        assert sums[name] == hashlib.sha256(z.read(name)).hexdigest()   # shasum -c 로 바로 확인
    page = client.get(f"/reports?type=audit&range=30d&end={end}").text
    for name in names[:-1]:
        assert sums[name][:16] in page   # 화면 제출 목록의 확인값 = ZIP 파일
    assert re.search(r"<title>AUD-\d{8}</title>", page) and "AI 에이전트 보안" not in page
    assert f'href="/reports/audit.zip?range=30d&amp;end={end}"' in page
    assert _zip(client, f"range=30d&end={end}")[0] == raw   # 같은 기간이면 바이트까지 같음


def test_audit_zip_rejects_bad_end_and_requires_login(client):
    assert client.get("/reports/audit.zip?range=7d&end=1", follow_redirects=False).status_code == 303
    login(client)
    for q in ("range=7d", "range=7d&end=abc", "range=7d&end=99999999999", "range=today&end=1800000000"):
        assert client.get(f"/reports/audit.zip?{q}").status_code == 400, q


def test_audit_stopped_csv_guards_formula(client, rows):
    login(client)
    rows += [deny(tool_name="=HYPERLINK(1)", decided_at=datetime.now(timezone.utc) - timedelta(hours=1))]
    _, z = _zip(client, f"range=7d&end={int(datetime.now(timezone.utc).timestamp())}")
    assert "'=HYPERLINK(1)" in z.read("stopped.csv").decode("utf-8-sig")
