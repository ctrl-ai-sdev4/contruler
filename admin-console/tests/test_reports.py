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
    assert store.report("14d", now=NOW)["doc"]["no"] == "RPT-20261107-B"
    assert rep["doc"]["total"] == 2
    assert rep["doc"]["versions"] == ["core-0.1.0+ent-1", "core-0.1.0+ent-3"]
    assert (rep["doc"]["start"], rep["doc"]["end"]) == (NOW - timedelta(days=7), NOW)


# ---------- 기간: 7일 · 14일 · 직접 고른 시작~끝 (11-12) ----------

def kst(y, m, d):
    return datetime(y, m, d, tzinfo=store.KST)


def test_custom_range_is_kst_days_inclusive_and_stops_at_now():
    assert store.bounds("2026-11-01~2026-11-03", now=NOW) == (kst(2026, 11, 1), kst(2026, 11, 4))
    assert store.bounds("2026-11-05~2026-11-07", now=NOW) == (kst(2026, 11, 5), NOW)   # 오늘까지면 지금에서 끝
    assert store.bounds("14d", now=NOW) == (NOW - timedelta(days=14), NOW)


def test_custom_range_validation():
    ok = ("2026-11-01~2026-11-03", "2026-11-07~2026-11-07", "2025-11-07~2026-11-07")   # 하루 · 오늘 · 1년(366일)
    bad = ("2026-11-03~2026-11-01", "2026-11-07~2026-11-08", "2025-11-06~2026-11-07",   # 거꾸로 · 미래 · 367일
           "2026-11-01", "2026-11-01~", "2026-13-01~2026-13-02", "7d", "")
    assert all(store.custom_range(v, now=NOW) for v in ok)
    assert not any(store.custom_range(v, now=NOW) for v in bad)


def test_report_custom_range_number_previous_and_no_average(rows, policy):
    policy([], [])
    rows += [deny(decided_at=kst(2026, 11, 2)), deny(decided_at=kst(2026, 11, 3) + timedelta(hours=23))]   # 이번 2
    rows += [deny(decided_at=kst(2026, 10, 29)), deny(decided_at=kst(2026, 11, 4))]   # 전 기간 1 · 기간 뒤 1
    rep = store.report("2026-11-01~2026-11-03", now=NOW)
    assert rep["doc"]["no"] == "RPT-20261103-C" and rep["days"] == 3
    assert (rep["doc"]["start"], rep["doc"]["end"]) == (kst(2026, 11, 1), kst(2026, 11, 4))
    assert rep["doc"]["last"].astimezone(store.KST).date().isoformat() == "2026-11-03"   # 표지 · 머리줄은 끝일까지
    k = kpi(rep, "stopped")
    assert (k["cur"], k["prev"], k["avg4"]) == (2, 1, None)   # 전 기간 = 바로 앞 3일 (10/29~10/31)
    assert rep["trend"]["days"][-1]["end"] == kst(2026, 11, 4)   # 일별 추이도 끝 날짜에서
    assert kpi(store.report("2026-10-28~2026-11-03", now=NOW), "stopped")["avg4"] is not None   # 7일이면 4주 평균


def test_report_fourteen_days(rows, policy):
    policy([], [])
    rows += [deny(**at(10)), deny(**at(20))]
    rep = store.report("14d", now=NOW)
    assert rep["doc"]["no"] == "RPT-20261107-B" and rep["days"] == 14
    assert (kpi(rep, "stopped")["cur"], kpi(rep, "stopped")["prev"], kpi(rep, "stopped")["avg4"]) == (1, 1, None)


def test_audit_bundle_custom_range(rows, policy):
    policy([], [])
    rows += [row(decided_at=kst(2026, 11, 2)), row(decided_at=kst(2026, 11, 5))]
    b = store.audit_bundle("2026-11-01~2026-11-03", end=NOW)
    assert (b["start"], b["end"]) == (kst(2026, 11, 1), kst(2026, 11, 4))
    assert [r["decided_at"] for r in b["rows"]] == [kst(2026, 11, 2)]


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
    assert kpi(store.report("14d", now=NOW), "stopped")["avg4"] is None   # 14일은 4주 평균 없음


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
    assert kpi(rep, "sensitive_allowed_out")["cur"] == 1   # 등록된 외부 1, 사내는 뺌


def test_kpi_review_sessions_and_fail_closed(rows, policy):
    policy([], [])
    rows += [deny(**at(1), session_id="a"), row(**at(1), session_id="a"), row(**at(1), session_id="b"),
             deny(**at(1), session_id="c", fail_closed=True)]
    rep = store.report("7d", now=NOW)
    assert kpi(rep, "review_sessions")["cur"] == 1   # 11-29: c(판단 실패)만, a(차단만)는 아님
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

def test_trend_is_daily_within_period_with_versions_and_previous_average(rows, policy):
    # 11-13: 추이 = 보고서 기간의 KST 날짜별 (예전 고정 8주는 기간과 따로 놂). 점선 = 전 기간 하루 평균.
    # 7일은 지금(11/07 12:00)부터 거꾸로라 10/31 12:00 ~ 11/07 12:00 → 첫날·마지막 날은 반나절, 칸 8개
    policy([version(1, "ent-1"), version(2, "ent-2")],
           [apply(1, 1, 0), apply(2, 2, 13)])   # T0=10/22 → 11/04 적용 = 기간 안
    rows += [deny(**at(0.1)), escalate(**at(0.1)), row(**at(0.1)),   # 11/07 09:36
             deny(**at(1.4)), deny(**at(6.9))]                         # 11/06 02:24 · 10/31 14:24
    rows += [deny(**at(8)), escalate(**at(10)), deny(**at(20))]   # 전 기간 2 · 그 앞 1
    t = store.report("7d", now=NOW)["trend"]
    assert [d["label"] for d in t["days"]] == ["10/31", "11/01", "11/02", "11/03", "11/04", "11/05", "11/06", "11/07"]
    assert (t["days"][0]["start"], t["days"][-1]["end"]) == (NOW - timedelta(days=7), NOW)   # 칸 합 = 이번 기간
    assert t["days"][1]["start"] == kst(2026, 11, 1)   # 둘째 칸부터 KST 0시
    assert (t["days"][-1]["deny"], t["days"][-1]["escalate"]) == (1, 1)
    assert t["days"][-2]["deny"] == 1 and t["days"][0]["deny"] == 1
    applied = next(a["applied_at"] for a in store.list_applies() if a["to_label"] == "ent-2")
    assert [d["versions"] for d in t["days"] if d["versions"]] == [["ent-2"]]
    assert next(d for d in t["days"] if d["versions"])["start"] <= applied
    assert t["avg"] == 2 / 7
    assert "weeks" not in t and "avg4" not in t


def test_trend_custom_range_follows_calendar_days(rows, policy):
    policy([], [])
    rows += [deny(decided_at=kst(2026, 11, 2)), escalate(decided_at=kst(2026, 11, 3) + timedelta(hours=23)),
             deny(decided_at=kst(2026, 10, 30))]   # 전 기간 1
    t = store.report("2026-11-01~2026-11-03", now=NOW)["trend"]
    assert [d["label"] for d in t["days"]] == ["11/01", "11/02", "11/03"]
    assert [(d["deny"], d["escalate"]) for d in t["days"]] == [(0, 0), (1, 0), (0, 1)]
    assert t["avg"] == 1 / 3
    today = store.report("2026-11-05~2026-11-07", now=NOW)["trend"]["days"]   # 오늘까지면 마지막 칸은 지금에서 끝
    assert [d["label"] for d in today] == ["11/05", "11/06", "11/07"] and today[-1]["end"] == NOW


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


def tool_deny(version, **kw):
    return row("DENY", rule_id="AUTH-HB-010", reason_code="TOOL_DENYLISTED", tool_name="notion-fetch",
               version=version, **{"mcp_server_id": "srv", **kw})


def test_policy_changes_one_line_per_apply(rows, policy):
    """TC-092 ①: 같은 버전을 다시 적용해도 적용마다 한 줄. 비교 기준 = 그 적용 직전에 걸려 있던 버전, 멈춤은 그 구간만."""
    blocked = {"status": "AVAILABLE", "value": {"deny": ["srv/notion-fetch"]}}
    policy([version(1, "ent-1", tool_policy=blocked), version(2, "ent-2")],
           [apply(1, 1, 12), apply(2, 2, 13), apply(3, 1, 14)])   # 11/03 ent-1 → 11/04 ent-2 → 11/05 ent-1
    v1 = "core-0.1.0+ent-1"
    rows += [tool_deny(v1, **at(3.5)),                                   # 첫 적용 구간
             tool_deny(v1, **at(1)), tool_deny(v1, **at(1.5)),           # 다시 적용한 구간
             tool_deny(v1, **at(1), mcp_server_id="other")]              # 다른 서버의 같은 이름 → 안 셈
    third, second, first = store.report("7d", now=NOW)["changes"]
    assert [c["label"] for c in (first, second, third)] == ["ent-1", "ent-2", "ent-1"]
    assert [c["active"] for c in (first, second, third)] == [False, False, True]
    assert first["new_tool_deny"] == third["new_tool_deny"] == ["srv/notion-fetch"]
    assert (first["stopped_new_tool"], third["stopped_new_tool"]) == (1, 2)
    # ent-2는 도구 금지를 푼 변경 → 셀 것 없음, 세지 않은 변경으로
    assert second["new_tool_deny"] == [] and second["uncounted"] == ["tool_policy"]


def test_tool_pattern_matches_like_pd_glob():
    """PD glob.match(p, ["/"], ref)와 같이 '*'는 '/'를 넘지 않는다."""
    assert store._tool_match("srv/*", "srv/a") and store._tool_match("srv/notion-*", "srv/notion-fetch")
    assert not store._tool_match("srv/*", "other/a") and not store._tool_match("*", "srv/a")


def test_policy_change_lists_kinds_it_does_not_count(rows, policy):
    """TC-092 ②: 셀 수 없는 종류만 바뀌면 '셀 수 있는 변경 없음' 대신 그 이름."""
    req = {"status": "AVAILABLE", "value": [{"id": "ENT-APR-1", "side_effect": []}]}
    policy([version(1, "ent-1"), version(2, "ent-2", approval_requirements=req)], [apply(1, 1, 0), apply(2, 2, 13)])
    (c,) = store.report("7d", now=NOW)["changes"]
    assert c["uncounted"] == ["approval_requirements"]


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
    assert re.search(r"<title>RPT-\d{8}-B</title>", client.get("/reports?range=14d").text)


def test_reports_wording_states_policy_stops_and_send_attempts(client):
    # 11-07 Codex 검토: 멈춘 호출을 '위험'으로 단정하지 않고, 판정 기록은 전송 시도까지만 알므로 '나갔다'고 쓰지 않는다
    login(client)
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/reports?range=14d").text))
    assert "위험한 호출" not in page and re.search(r"정책에 따라 [\d,]+건 ?을 멈췄습니다", page)
    assert "허용돼" not in page and "나간 기밀" not in page
    assert "전송 시도가 허용된 기밀" in page and "회사 밖 전송 시도가 허용된 기밀 데이터" in page


def test_reports_preview_links_numbers_to_decisions(client, rows):
    # 11-07 Codex 검토(R-3): 윗선에 요약을 보여준 뒤 감사 질문이 나오면 같은 조건의 판정까지 바로. 인쇄 PDF에는 안 나옴
    from factory import deny, escalate
    login(client)
    out = dict(held_level="CONFIDENTIAL", classes=["EXTERNAL"], domains=["new.test"])
    ind = {"AUTH-HB-050": {"status": "MATCH"}, "TRJ-020": {"status": "INDETERMINATE"}}
    rows += [deny(**out, rule_results=ind) for _ in range(5)] + [escalate(**out)]
    page = client.get("/reports?range=7d").text
    w = span(7)   # 7일 버튼도 날짜로 넘긴다 (Decisions 숫자 = 보고서 숫자, 11-12)
    for href in (f'/decisions?range={w}&amp;decision=stopped',
                 f'/decisions?range={w}&amp;decision=&amp;held=sensitive&amp;dest_top=outside',
                 f'/decisions?range={w}&amp;decision=&amp;domain=new.test',
                 f'/decisions?range={w}&amp;decision=stopped&amp;rule_id=AUTH-HB-050&amp;domain=new.test',
                 f'/decisions?range={w}&amp;decision=&amp;check=TRJ-020%3AINDETERMINATE'):
        assert f'class="rp-lk" href="{href}"' in page, href
    css = (store.FIXTURE.parent.parent / "console" / "static" / "app.css").read_text()
    assert re.search(r"@media print\{[^}]*\.rp-lk[^}]*display:none", css)


def test_reports_export_panel_offers_audit_zip_and_policy_history(client):
    # R-4: 감사 근거 ZIP을 화면 이동 없이 바로, 정책 버전 기록도 같은 칸에서
    login(client)
    panel = client.get("/reports?range=14d").text.split('aria-label="내보내기"')[1]
    assert re.search(rf'<a class="btn" href="/reports/audit.zip\?range={span(14)}&(?:amp;)?end=\d+">감사 근거 ZIP</a>', panel)
    assert 'href="/policy"' in panel and "정책 버전 기록" in panel


def test_reports_rejects_unknown_range_and_type(client):
    login(client)
    for q in ("range=today", "range=30d", "from=2026-11-01", "type=other"):   # 뒤집힌 날짜는 맞춰서 보여 줌 (11-13)
        assert client.get(f"/reports?{q}").status_code == 400, q


def test_overview_pdf_button_links_to_reports(client):
    login(client)
    assert 'href="/reports?range=7d"' in client.get("/?range=today").text
    assert 'href="/reports?range=14d"' in client.get("/?range=30d").text   # 보고서에 30일이 없어 14일로 (11-12)
    assert client.get("/?range=14d").status_code == 400   # Overview 기간 버튼은 그대로


def _days_back(n):
    return (datetime.now(store.KST) - timedelta(days=n)).strftime("%Y-%m-%d")


def span(days):
    """오늘 포함 days일의 기간 값 (7일 · 14일 버튼이 만드는 값)."""
    return f"{_days_back(days - 1)}~{_days_back(0)}"


def test_report_buttons_are_today_inclusive_dates(client):
    # 11-12: 7일 · 14일 버튼 = 날짜 칸을 채우는 바로가기. 칸 · 표지 · 계산이 같은 날짜
    login(client)
    page = client.get("/reports?range=7d").text
    header = page.split('<main class="content">')[0]
    assert re.search(r'class="on" aria-pressed="true">7일<', header)
    start = datetime.now(store.KST) - timedelta(days=6)
    assert f"{start.year}년 {start.month}월 {start.day}일 –" in page   # 표지 시작일 = 칸의 시작일
    same = client.get(f"/reports?range={span(7)}").text   # 날짜로 고른 오늘 포함 7일 = 7일 버튼
    assert re.search(r'class="on" aria-pressed="true">7일<', same.split('<main class="content">')[0])
    assert re.search(r"<title>RPT-\d{8}-W</title>", same)
    past = client.get(f"/reports?from={_days_back(9)}&to={_days_back(3)}").text   # 지난 7일은 버튼이 켜지지 않음
    assert 'aria-pressed="true"' not in past.split('<main class="content">')[0].split('aria-label="기간"')[1]
    assert re.search(r"<title>RPT-\d{8}-W</title>", past)   # 문서 번호는 길이로 (7일 = W)


def test_reports_custom_range_form_and_links(client):
    login(client)
    a, b = _days_back(5), _days_back(2)
    page = client.get(f"/reports?from={a}&to={b}").text
    assert re.search(r"<title>RPT-\d{8}-C</title>", page)
    header = page.split('<main class="content">')[0]
    assert f'name="from" value="{a}"' in header and f'name="to" value="{b}"' in header   # 직접 고르는 칸
    assert f'href="/decisions?range={a}~{b}&amp;decision=stopped"' in page   # 판정 보기 = 같은 기간
    assert re.search(rf'href="/reports/audit.zip\?range={a}~{b}&(?:amp;)?end=\d+"', page)
    preset = client.get("/reports?range=7d").text.split('<main class="content">')[0]
    assert 'name="from" value="' + _days_back(6) + '"' in preset   # 7일 버튼 = 오늘 포함 7일이 칸에 보임


def test_linked_pages_accept_report_ranges(client):
    # 보고서 링크로 넘어온 14일 · 직접 고른 기간을 Decisions · Sessions · CSV · 데이터 흐름이 그대로 받는다
    login(client)
    custom = f"{_days_back(5)}~{_days_back(2)}"
    label = (datetime.now(store.KST) - timedelta(days=5)).strftime("%m/%d")
    for path in ("/decisions", "/sessions", "/decisions/flow", "/decisions.csv"):
        for r in ("14d", custom):
            res = client.get(f"{path}?range={r}")
            assert res.status_code == 200, (path, r)
    assert "최근 14일" in client.get("/decisions?range=14d").text
    assert label in client.get(f"/sessions?range={custom}").text
    assert client.get(f"/decisions?range={_days_back(2)}~{_days_back(5)}").status_code == 400


def test_reports_header_pdf_and_format_links(client):
    login(client)
    page = client.get("/reports?range=14d").text
    w = span(14)
    header = page.split('<main class="content">')[0]
    assert 'onclick="window.print()"' not in header   # 11-08: PDF는 패널 한 곳 (패널이 스크롤을 따라와서 머리 버튼 불필요)
    aside = page.split('aria-label="내보내기"')[1]
    assert 'onclick="window.print()"' in aside
    assert f'href="/decisions.csv?range={w}&amp;decision=stopped"' in aside
    assert f'href="/sessions?range={w}&amp;flag=all"' in aside
    assert f'href="/decisions?range={w}"' in aside
    assert f'href="/reports?type=audit&amp;range={w}"' in aside   # ZIP = 감사 근거 묶음 화면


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
    raw, z = _zip(client, f"range=14d&end={end}")
    names = z.namelist()
    assert names == ["decisions.jsonl", "policy_versions.json", "rules.json", "stopped.csv", "allowed.csv", "SHA256SUMS.txt"]
    sums = dict(line.split("  ")[::-1] for line in z.read("SHA256SUMS.txt").decode().splitlines())
    for name in names[:-1]:
        assert sums[name] == hashlib.sha256(z.read(name)).hexdigest()   # shasum -c 로 바로 확인
    page = client.get(f"/reports?type=audit&range=14d&end={end}").text
    for name in names[:-1]:
        assert sums[name][:16] in page   # 화면 제출 목록의 확인값 = ZIP 파일
    assert re.search(r"<title>AUD-\d{8}</title>", page) and "AI 에이전트 보안" not in page
    assert f'href="/reports/audit.zip?range={span(14)}&amp;end={end}"' in page
    assert _zip(client, f"range=14d&end={end}")[0] == raw   # 같은 기간이면 바이트까지 같음


def test_audit_zip_rejects_bad_end_and_requires_login(client):
    assert client.get("/reports/audit.zip?range=7d&end=1", follow_redirects=False).status_code == 303
    login(client)
    for q in ("range=7d", "range=7d&end=abc", "range=7d&end=99999999999", "range=today&end=1800000000",
              "range=7d&end=1", "range=7d&end=315500000"):   # ISSUE-10: 1980년 이전은 ZIP 시각으로 못 써서 400 (전엔 500)
        assert client.get(f"/reports/audit.zip?{q}").status_code == 400, q


def test_audit_stopped_csv_guards_formula(client, rows):
    login(client)
    rows += [deny(tool_name="=HYPERLINK(1)", decided_at=datetime.now(timezone.utc) - timedelta(hours=1))]
    _, z = _zip(client, f"range=7d&end={int(datetime.now(timezone.utc).timestamp())}")
    assert "'=HYPERLINK(1)" in z.read("stopped.csv").decode("utf-8-sig")


def test_audit_allowed_csv_has_allow_and_transform(client, rows):
    login(client)
    t = datetime.now(timezone.utc) - timedelta(hours=1)
    rows[:] = [row(decided_at=t), row("TRANSFORM", decided_at=t), deny(decided_at=t), escalate(decided_at=t)]
    _, z = _zip(client, f"range=7d&end={int(datetime.now(timezone.utc).timestamp())}")
    seen ={line.split(",")[1] for line in z.read("allowed.csv").decode("utf-8-sig").splitlines()[1:]}
    assert seen == {"ALLOW", "TRANSFORM"}   # 멈춘 판정은 stopped.csv, 나머지는 allowed.csv


def _chart(page: str) -> str:
    return page[page.index('class="rp-tc"'):page.index('class="rp-lgd"')]


def test_trend_chart_has_one_bar_per_day_and_previous_average(client, rows):
    login(client)
    now = datetime.now(timezone.utc)
    rows += [deny(decided_at=now - timedelta(hours=1)), deny(decided_at=now - timedelta(days=8))]
    page = client.get("/reports?range=7d").text
    chart = _chart(page)
    assert len(re.findall(r'<div class="c[ "]', chart)) == 7   # 7일 버튼 = 오늘 포함 KST 7일
    assert "전 기간 하루 평균" in chart and "4주 평균" not in chart
    assert "멈춘 호출 일별 추이" in page and "멈춘 호출 주별 추이" not in page and "8주" not in page
    assert len(re.findall(r'<div class="c[ "]', _chart(client.get("/reports?range=14d").text))) == 14


def test_trend_chart_thins_date_labels_when_many_days(client, rows):
    login(client)
    end = datetime.now(store.KST).date()
    start = end - timedelta(days=19)   # 20일
    chart = _chart(client.get(f"/reports?range={start.isoformat()}~{end.isoformat()}").text)
    labels_ = re.findall(r'<div class="l">([^<]*)<', chart)
    assert len(labels_) == 20                             # 칸은 막대와 같은 수
    assert sum(1 for x in labels_ if x) <= 10             # 날짜는 하루걸러
    assert labels_[-1] == f"{end:%m/%d}"                  # 마지막 날은 항상


# ---------- 넓은 기간: 오류 화면 대신 되는 선에서 (11-13) ----------

def test_fit_range_adjusts_instead_of_rejecting():
    assert store.fit_range("2026-11-01~2026-11-03", now=NOW) == ("2026-11-01~2026-11-03", None)   # 그대로
    assert store.fit_range("2026-11-03~2026-11-01", now=NOW)[0] == "2026-11-01~2026-11-03"       # 뒤집힘
    assert store.fit_range("2026-11-01~2026-11-20", now=NOW)[0] == "2026-11-01~2026-11-07"       # 미래 → 오늘
    assert store.fit_range("2024-01-01~2026-11-07", now=NOW)[0] == "2025-11-07~2026-11-07"       # 1년 넘음
    assert store.fit_range("2026-12-01~2026-12-05", now=NOW)[0] == "2026-11-07~2026-11-07"       # 전부 미래 → 오늘 하루
    assert all(store.fit_range(v, now=NOW)[1] for v in ("2026-11-03~2026-11-01", "2024-01-01~2026-11-07"))
    assert store.fit_range("2026-13-01~2026-13-02", now=NOW) == (None, None)                     # 날짜가 아님


def test_trend_switches_to_weeks_over_31_days(rows, policy):
    policy([], [])
    rows += [deny(decided_at=kst(2026, 9, 10)), deny(decided_at=kst(2026, 9, 16) + timedelta(hours=23)),   # 첫 주 2
             escalate(decided_at=kst(2026, 11, 7))]                                                         # 마지막 주
    rows += [deny(decided_at=kst(2026, 8, 1)) for _ in range(6)]                                           # 전 기간 6
    t = store.report("2026-09-10~2026-11-07", now=NOW)["trend"]   # 59일
    assert t["unit"] == "week" and len(t["days"]) == 9            # 7일씩 8칸 + 3일
    assert t["days"][0]["label"] == "09/10" and t["days"][1]["start"] == kst(2026, 9, 17)
    assert (t["days"][0]["deny"], t["days"][-1]["escalate"]) == (2, 1)
    assert t["avg"] == 6 / 59 * 7                                 # 전 기간 주 평균
    assert store.report("2026-10-08~2026-11-07", now=NOW)["trend"]["unit"] == "day"   # 31일까지는 일별


def test_trend_switches_to_months_over_26_weeks(rows, policy):
    policy([], [])
    rows += [deny(decided_at=kst(2026, 3, 20)), escalate(decided_at=kst(2026, 11, 1))]
    t = store.report("2025-11-20~2026-11-07", now=NOW)["trend"]   # 353일 → 월별 (막대 13개, A4 폭)
    assert t["unit"] == "month"
    assert [d["label"] for d in t["days"]][:3] == ["25.11", "25.12", "26.01"] and t["days"][-1]["label"] == "26.11"
    assert t["days"][0]["start"] == kst(2025, 11, 20) and t["days"][1]["start"] == kst(2025, 12, 1)   # 첫 달은 고른 날부터
    assert sum(d["deny"] for d in t["days"]) == 1 and t["days"][-1]["escalate"] == 1
    assert store.report("2026-05-11~2026-11-07", now=NOW)["trend"]["unit"] == "week"   # 181일 = 26주 안


def test_reports_wide_or_odd_range_shows_page_not_error(client):
    login(client)
    today = datetime.now(store.KST).date()
    wide = client.get(f"/reports?from={today - timedelta(days=59)}&to={today}")
    assert wide.status_code == 200 and "멈춘 호출 주별 추이" in wide.text
    assert len(re.findall(r'<div class="c[ "]', _chart(wide.text))) == 9
    flipped = client.get(f"/reports?from={today}&to={today - timedelta(days=4)}")
    assert flipped.status_code == 200 and f'name="from" value="{today - timedelta(days=4)}"' in flipped.text
    assert "맞췄어요" in flipped.text
    long = client.get(f"/reports?from={today - timedelta(days=500)}&to={today}")
    assert long.status_code == 200 and f'name="from" value="{today - timedelta(days=365)}"' in long.text
    assert "맞췄어요" in long.text and "맞췄어요" not in client.get("/reports?range=7d").text


# ---------- 기록 없음 구분: 0건과 '아직 기록이 없음'을 다르게 (11-13) ----------

def test_trend_marks_buckets_before_first_record_and_no_previous(rows, policy):
    policy([], [])
    rows += [row(decided_at=kst(2026, 11, 3) + timedelta(hours=9)), deny(decided_at=kst(2026, 11, 4))]
    t = store.report("2026-11-01~2026-11-05", now=NOW)["trend"]
    assert [d["empty"] for d in t["days"]] == [True, True, False, False, False]   # 11/03 칸부터 기록
    assert [d["deny"] for d in t["days"]] == [0, 0, 0, 1, 0]                      # 11/05는 기록 있는 0건
    assert t["since"] == kst(2026, 11, 3) + timedelta(hours=9)
    assert t["avg"] is None                                                       # 전 기간에 기록이 없음 → 평균 없음


def test_trend_with_previous_records_has_no_empty_buckets(rows, policy):
    policy([], [])
    rows += [row(decided_at=kst(2026, 10, 28)), deny(decided_at=kst(2026, 10, 29))]   # 전 기간 (10/27~10/31)
    t = store.report("2026-11-01~2026-11-05", now=NOW)["trend"]
    assert not any(d["empty"] for d in t["days"]) and t["avg"] == 1 / 5


def test_trend_chart_shows_no_record_cells_and_note(client, rows):
    login(client)
    first = datetime.now(timezone.utc) - timedelta(days=2)   # KST로도 늘 이틀 전 날짜
    rows += [deny(decided_at=first)]
    page = client.get("/reports?range=7d").text
    chart = _chart(page)
    assert chart.count('class="c nodata"') == 4                    # 7칸 중 첫 기록 전 4칸
    assert "전 기간 기록 없음" in chart and 'class="avg"' not in chart
    assert f"판정 기록은 {first.astimezone(store.KST):%m/%d}부터 있어요" in page
    assert "빗금 = 판정 기록 없음" in page


def test_reports_page_names_tool_stops_and_uncounted_kinds(client, rows, policy):
    """TC-092 ②: 표 칸에 금지 도구 수, 셀 수 없는 변경은 '셀 수 있는 변경 없음' 대신 이름."""
    from factory import T0
    login(client)
    d = (datetime.now(timezone.utc) - T0).days - 2   # 이틀 전·하루 전 적용 → 7일 보고서 안
    blocked = {"status": "AVAILABLE", "value": {"deny": ["srv/notion-fetch"]}}
    req = {"status": "AVAILABLE", "value": [{"id": "ENT-APR-1", "side_effect": []}]}
    policy([version(1, "ent-1", tool_policy=blocked), version(2, "ent-2", tool_policy=blocked, approval_requirements=req)],
           [apply(1, 1, d), apply(2, 2, d + 1)])
    rows += [tool_deny("core-0.1.0+ent-1", decided_at=T0 + timedelta(days=d, hours=1))]
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/reports?range=7d").text))
    assert "1 금지 도구" in page
    assert f"세지 않은 변경: {labels.SETTING['approval_requirements']}" in page
    assert "셀 수 있는 변경 없음" not in page
