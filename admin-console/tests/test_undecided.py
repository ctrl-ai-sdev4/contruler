"""11-16: 판정 없이 끝난 호출 (runtime_status는 있는데 decisions가 없음).
NOT_EXECUTED · EXECUTION_UNKNOWN만 센다. NULL(결과 미보고)은 처리 중인 호출도 같은 값이라 뺀다. DB 모드에서만."""
import re

from console import database, store
import console.postgres_repository as repo_mod
from test_app import client, login  # noqa: F401  (client는 fixture)


def test_file_mode_has_no_count(monkeypatch):
    monkeypatch.setattr(database, "enabled", lambda: False)
    assert store.undecided("today") is None


def test_db_mode_reads_counts_for_period(monkeypatch):
    seen = {}

    class Fake:
        def undecided(self, *, start=None, end=None):
            seen.update(start=start, end=end)
            return {"NOT_EXECUTED": 2, "EXECUTION_UNKNOWN": 1}

    monkeypatch.setattr(database, "enabled", lambda: True)
    monkeypatch.setattr(repo_mod, "Repository", Fake)
    assert store.undecided("7d") == {"not_executed": 2, "unknown": 1, "failed": 0, "total": 3}
    assert abs((seen["start"] - store.bounds("7d")[0]).total_seconds()) < 5
    assert seen["end"] is None                                    # 정해진 기간은 판정 목록처럼 끝 없이
    store.undecided("2026-11-01~2026-11-02")
    assert seen["end"] is not None                                # 직접 고른 기간은 끝까지


def test_overview_card_shows_split_and_links_sessions(client, rows, monkeypatch):
    login(client)
    monkeypatch.setattr(store, "undecided", lambda period: {"not_executed": 2, "unknown": 1, "total": 3})
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/").text))
    assert "판정 없이 끝난 호출" in text
    assert "실행 안 됨 2건 · 실행 여부 모름 1건" in text and "정책 차단 아님" in text
    page = client.get("/").text
    assert 'href="/runtime"' not in page.split("지금 확인할 것")[1]
    # 전체 판정 카드: 판정 없는 호출이 있을 때만 따로 셌다고 알린다
    kpi = page[page.index('<a class="card ui-kpi'):]
    assert "판정 없이 끝난 호출 3건은 따로 셈" in kpi[:kpi.index("</a>")]


def test_total_card_has_no_caption_when_all_decided(client, rows, monkeypatch):
    login(client)
    for got in (None, {"not_executed": 0, "unknown": 0, "total": 0}):
        monkeypatch.setattr(store, "undecided", lambda period, got=got: got)
        page = client.get("/").text
        kpi = page[page.index('<a class="card ui-kpi'):]
        assert '<small class="ui-kpi-cap"></small>' in kpi[:kpi.index("</a>")]


def test_overview_card_hidden_in_file_mode(client, rows, monkeypatch):
    login(client)
    monkeypatch.setattr(store, "undecided", lambda period: None)
    assert "판정 없이 끝난 호출" not in client.get("/").text


# ---- 세션 화면 '호출 순서': 판정 없는 호출도 시간 자리에 한 줄
from datetime import timedelta  # noqa: E402

from factory import row  # noqa: E402


def _steps(page):
    ol = re.search(r'<ol class="ss-tl">([\s\S]*?)</ol>', page).group(1)
    return [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", li)).strip() for li in re.findall(r"<li[\s\S]*?</li>", ol)]


def test_session_timeline_places_undecided_call_by_time(client, rows, monkeypatch):
    login(client)
    a = row("ALLOW", tool_name="read_drive_file")
    b = row("ALLOW", session_id=a["session_id"], trajectory_index=2, tool_name="send_gmail_message",
            decided_at=a["decided_at"] + timedelta(minutes=2))
    rows.extend([a, b])
    gap = {"call_id": "c-x", "tool_name": "search_gmail_messages", "execution": "NOT_EXECUTED",
           "received_at": a["decided_at"] + timedelta(minutes=1)}
    monkeypatch.setattr(store, "_undecided_calls", lambda sid: [gap] if sid == a["session_id"] else [])
    steps = _steps(client.get(f"/sessions?flag=all&selected={a['session_id']}").text)
    assert [s.split()[2] for s in steps] == ["read_drive_file", "search_gmail_messages", "send_gmail_message"]
    assert "판정 없음" in steps[1] and "실행 안 됨" in steps[1] and "정책 차단 아님" in steps[1]
    assert "판정 상세" not in steps[1]


def test_session_timeline_unknown_execution_word(client, rows, monkeypatch):
    login(client)
    a = row("ALLOW")
    rows.append(a)
    gap = {"call_id": "c-y", "tool_name": "t", "execution": "EXECUTION_UNKNOWN",
           "received_at": a["decided_at"] + timedelta(minutes=1)}
    monkeypatch.setattr(store, "_undecided_calls", lambda sid: [gap])
    assert "실행 여부 모름" in _steps(client.get(f"/sessions?flag=all&selected={a['session_id']}").text)[-1]


def test_undecided_calls_empty_in_file_mode(monkeypatch):
    monkeypatch.setattr(database, "enabled", lambda: False)
    assert store._undecided_calls("s-1") == []


# ---- 세션 목록 필터 '판정 없는 호출' (개요 카드에서 넘어옴)
def call(r=None, call_id="c", *, session="s-only", user="emp-z", minutes=1, execution="NOT_EXECUTED"):
    """runtime_status 한 줄 (판정 없음). r을 주면 그 판정 행의 세션에 붙인다."""
    sid = r["session_id"] if r else session
    at = (r["decided_at"] if r else store.since("today")) + timedelta(minutes=minutes)
    return {"session_ref": sid, "session_id": sid, "user_id": user, "device_id": "pc-z", "call_id": call_id,
            "tool_name": "search_gmail_messages", "received_at": at, "execution": execution}

def test_session_filter_keeps_only_sessions_with_undecided(client, rows, monkeypatch):
    login(client)
    a, b = row("ALLOW"), row("ALLOW")
    rows.extend([a, b])
    monkeypatch.setattr(store, "_undecided_in_period", lambda period: [call(b, "c-1")])
    page = store.list_sessions("today", flag="undecided")
    assert [s["session_ref"] for s in page["items"]] == [b["session_id"]]
    assert page["counts"]["undecided"] == 1
    html = client.get("/sessions?flag=undecided").text
    assert re.search(r'class="chip on"[^>]*>판정 없는 호출 <b>1</b>', html)


def test_session_filter_chip_hidden_in_file_mode(client, rows, monkeypatch):
    login(client)
    rows.append(row("ALLOW"))
    monkeypatch.setattr(store, "_undecided_in_period", lambda period: None)
    assert "판정 없는 호출" not in client.get("/sessions?flag=all").text


def test_overview_card_links_filter(client, rows, monkeypatch):
    login(client)
    monkeypatch.setattr(store, "undecided", lambda period: {"not_executed": 1, "unknown": 0, "total": 1})
    assert re.search(r'href="/sessions\?flag=undecided[^"]*">[\s\S]{0,400}?판정 없이 끝난 호출', client.get("/").text)


# ---- 판정 없는 호출만 있는 세션도 목록·상세·JSON에 (11-16)
def _only(monkeypatch, a):
    calls = [call(a, "c-a"), call(None, "c-1", minutes=5), call(None, "c-2", minutes=6, execution="EXECUTION_UNKNOWN")]
    monkeypatch.setattr(store, "_undecided_in_period", lambda period: calls)
    monkeypatch.setattr(store, "_undecided_calls", lambda sid: [c for c in calls if c["session_ref"] == sid])
    return calls


def test_list_includes_session_with_only_undecided_calls(rows, monkeypatch):
    a = row("ALLOW")
    rows.append(a)
    _only(monkeypatch, a)
    page = store.list_sessions("today", flag="all")
    got = {s["session_ref"]: s for s in page["items"]}
    assert set(got) == {a["session_id"], "s-only"} and page["counts"]["total"] == 2
    assert got["s-only"]["call_count"] == 2 and not got["s-only"]["counts"] and got["s-only"]["user_id"] == "emp-z"
    assert got[a["session_id"]]["call_count"] == 2                   # 판정 1 + 판정 없음 1
    assert page["counts"]["undecided"] == 2 and page["counts"]["needs_review"] == 0
    assert {s["session_ref"] for s in store.list_sessions("today", flag="undecided")["items"]} == {"s-only", a["session_id"]}
    assert [s["session_ref"] for s in store.list_sessions("today", flag="needs_review")["items"]] == []


def test_search_finds_undecided_only_session(rows, monkeypatch):
    rows.append(row("ALLOW"))
    _only(monkeypatch, rows[0])
    for q in ("s-only", "EMP-Z", "pc-z"):
        assert "s-only" in [s["session_ref"] for s in store.list_sessions("today", flag="all", q=q)["items"]]


def test_detail_and_json_for_undecided_only_session(client, rows, monkeypatch):
    login(client)
    rows.append(row("ALLOW"))
    _only(monkeypatch, rows[0])
    s = store.get_session("s-only")
    assert s["call_count"] == 2 and [t.get("undecided") for t in s["steps"]] == [True, True]
    page = client.get("/sessions?flag=all&selected=s-only").text
    steps = _steps(page)
    assert len(steps) == 2 and "실행 안 됨" in steps[0] and "실행 여부 모름" in steps[1]
    assert not re.search(r"· 정책\s*</div>", page) and "· 판정 없음</div>" in page and "<b>2번</b>" in page
    body = client.get("/sessions/s-only.json").json()
    assert [t["call_id"] for t in body["steps"]] == ["c-1", "c-2"]


def test_detail_counts_undecided_with_decisions(rows, monkeypatch):
    a = row("ALLOW")
    rows.append(a)
    calls = _only(monkeypatch, a)
    s = store.get_session(a["session_id"])
    assert s["call_count"] == 2 and s["ended_at"] == calls[0]["received_at"]   # 끝 시각도 판정 없는 호출까지
    assert store.list_sessions("today", flag="all", q=a["session_id"])["items"][0]["ended_at"] == calls[0]["received_at"]


def test_unknown_session_still_404(client, rows, monkeypatch):
    login(client)
    monkeypatch.setattr(store, "_undecided_calls", lambda sid: [])
    assert client.get("/sessions/nope.json").status_code == 404


# ---- ISSUE-18: 판정 자체가 실패한 호출 (평가 FAILED, 실행 결과 없음)
def test_failed_evaluation_counts_and_card(client, rows, monkeypatch):
    class Fake:
        def undecided(self, *, start=None, end=None):
            return {"NOT_EXECUTED": 2, "EXECUTION_UNKNOWN": 1, "FAILED": 4}

    monkeypatch.setattr(database, "enabled", lambda: True)
    monkeypatch.setattr(repo_mod, "Repository", Fake)
    assert store.undecided("7d") == {"not_executed": 2, "unknown": 1, "failed": 4, "total": 7}
    monkeypatch.setattr(database, "enabled", lambda: False)
    login(client)
    monkeypatch.setattr(store, "undecided", lambda period: {"not_executed": 2, "unknown": 1, "failed": 4, "total": 7})
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/").text))
    assert "실행 안 됨 2건 · 실행 여부 모름 1건 · 판정 실패 4건" in text


def test_session_timeline_shows_failed_evaluation(client, rows, monkeypatch):
    login(client)
    a = row("ALLOW")
    rows.append(a)
    gap = {"call_id": "c-f", "tool_name": "terminal", "execution": None, "status": "FAILED",
           "failure_code": "STATE_SNAPSHOT_UNSUPPORTED", "received_at": a["decided_at"] + timedelta(minutes=1)}
    monkeypatch.setattr(store, "_undecided_calls", lambda sid: [gap])
    step = _steps(client.get(f"/sessions?flag=all&selected={a['session_id']}").text)[-1]
    assert "판정 실패" in step and "STATE_SNAPSHOT_UNSUPPORTED" in step and "정책 차단 아님" in step
    assert "실행 미확인" in step and "실행 안 됨" not in step
