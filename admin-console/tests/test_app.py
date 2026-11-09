"""화면 주소: 로그인 보호, 각 화면 표시, 내보내기."""

from __future__ import annotations

import html
import json
import re
import shutil
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from console import auth, policy_check, review, store

EMAIL, PASSWORD = "admin@sample.test", "test-only-password"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    for name in ("policy_versions.json", "policy_applies.json"):   # 초안 올리기가 실제 fixtures/를 바꾸지 않게
        shutil.copy(store.FIXTURE.parent / name, tmp_path / name)
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setenv("CONSOLE_EMAIL", EMAIL)
    monkeypatch.setenv("CONSOLE_PASSWORD_HASH", auth.hash_password(PASSWORD))
    from console.app import app
    return TestClient(app, base_url="https://testserver")


def login(client):
    r = client.post("/login", data={"email": EMAIL, "password": PASSWORD, "next": "/sessions"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/sessions")


def test_pages_require_login(client):
    for path in ("/", "/decisions", "/sessions", "/decisions.csv"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")


def test_wrong_password_and_open_redirect(client):
    assert client.post("/login", data={"email": EMAIL, "password": "nope"}).status_code == 401
    r = client.post("/login", data={"email": EMAIL, "password": PASSWORD, "next": "//evil.test"},
                    follow_redirects=False)
    assert r.headers["location"] == "/"


def test_screens_render_with_fixture(client):
    login(client)
    home = client.get("/").text
    assert "이 실행 전에 멈췄어요" in home and "지금 확인할 것" in home and "보내면 안 되는 곳으로 발송" in home
    page = client.get("/decisions").text
    assert "DESTINATION_DENYLISTED" in page
    did = store.list_decisions("today", reason_code="DESTINATION_DENYLISTED")["items"][0]["decision_id"]
    assert "전송이 금지된 도메인" in client.get(f"/decisions?selected={did}").text
    assert client.get("/decisions?range=week").status_code == 400
    sid = store.list_sessions("today", flag="all")["items"][0]["session_id"]
    assert sid in client.get(f"/sessions?flag=all&selected={sid}").text
    assert client.get(f"/sessions/{sid}.json").json()["session_id"] == sid


def test_csv_has_every_row_without_grouping(client):
    login(client)
    lines = client.get("/decisions.csv?decision=").text.strip().splitlines()
    assert len(lines) - 1 == store.list_decisions("today", decision=None)["total"]


def test_rule_filter_applies_to_screen_and_csv(client):
    login(client)
    expected = store.list_decisions("today", decision=None, rule_id="AUTH-HB-050")["total"]
    lines = client.get("/decisions.csv?decision=&rule_id=AUTH-HB-050").text.strip().splitlines()
    assert expected > 0 and len(lines) - 1 == expected
    assert all(line.split(",")[3] == "AUTH-HB-050" for line in lines[1:])
    page = client.get("/decisions?decision=&rule_id=AUTH-HB-050").text
    assert '<option selected value="AUTH-HB-050">' in page and "TRJ-010" not in page.split("<tbody>")[1].split("</tbody>")[0]


def test_checkbox_can_be_unchecked(client):
    # 체크박스와 같은 이름의 hidden 값이 폼에 있으면, 체크를 풀어도 조건이 계속 전송된다
    login(client)
    on = client.get("/decisions?fail_closed=1&has_unknown=1").text
    assert on.count('name="fail_closed"') == 1 and on.count('name="has_unknown"') == 1
    assert 'name="fail_closed" value="1" checked' in on
    assert 'name="fail_closed" value="1" checked' not in client.get("/decisions").text


def test_checkbox_values_other_than_1_are_no_condition(client):
    # 화면에 안 보이는 조건이 걸리면 안 된다: 체크박스로 만들 수 없는 값은 조건 없음과 같게
    login(client)
    every = len(client.get("/decisions.csv?decision=").text.strip().splitlines())
    assert len(client.get("/decisions.csv?decision=&fail_closed=0&has_unknown=no").text.strip().splitlines()) == every


def test_reason_cell_shows_short_name_rule_and_unknown_tag(client):
    login(client)
    page = client.get("/decisions?decision=ESCALATE&has_unknown=1").text
    assert "판단 불가 · 실제 행동 확인 불가" in page and 'class="tag unk">모름<' in page


def test_detail_folds_long_target_list(client):
    login(client)
    did = next(r["decision_id"] for r in store.list_decisions("today", decision=None)["items"]
               if len(r["target_ids"]) > 100)
    panel = client.get(f"/decisions?decision=&selected={did}").text.split('aria-label="판정 상세"')[1]
    assert "m-000, m-001, m-002 외 148개" in re.sub(r"<[^>]+>", "", panel)   # 화면에 보이는 글자 기준
    assert "<details" in panel and "m-149, ARCHIVE" in panel   # 전체는 펼쳐서 본다
    # ID 151개(메시지 150 + 라벨 1)와 처리 범위 150건은 다른 값: 한 줄에 섞지 않고 따로 (11-08)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", panel))
    assert "처리 범위 150건" in text and "(대상 150건)" not in text


def test_detail_panel_only_after_row_click(client):
    login(client)
    assert 'aria-label="판정 상세"' not in client.get("/decisions").text   # 처음엔 표만
    did = store.list_decisions("today")["items"][0]["decision_id"]
    opened = client.get(f"/decisions?range=today&selected={did}").text
    assert 'aria-label="판정 상세"' in opened
    assert 'href="?range=today" aria-label="상세 닫기"' in opened   # 닫기 = 선택만 뺀 같은 주소
    assert 'aria-label="판정 상세"' not in client.get("/decisions?selected=no-such-id").text


def test_detail_opens_as_modal(client):
    login(client)
    did = store.list_decisions("today")["items"][0]["decision_id"]
    opened = client.get(f"/decisions?range=today&selected={did}").text
    assert '<dialog class="card detail modal"' in opened and "showModal()" in opened
    assert "has-detail" not in opened   # 모달은 표 위에 뜨므로 표 칸을 숨기지 않는다


def test_detail_panel_sections(client):
    login(client)
    d = store.get_decision("dec-s-gmail_protected_egress_direct-2")   # #1에서 읽은 message-A를 #2에서 보냄
    assert d["decision"] == "ESCALATE" and d["message"]
    panel = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(
        f"/decisions?decision=&selected={d['decision_id']}").text.split('aria-label="판정 상세"')[1]))
    assert "함께 검사한 규칙" in panel and "대표 사유" in panel and "결정한 규칙" not in panel
    top = panel.split("데이터 흐름")[0]   # 승인 요청이면 PD가 남긴 이유 목록을 맨 위 문장 바로 아래에 (리뷰 D-1)
    assert all(s in top for s in d["message"]["risks"] + d["message"]["unchecked"])
    assert "데이터 흐름" in panel and "#2 호출에서 읽음 get_gmail_message_content" in panel and "message-A" in panel
    assert "세션 흐름 보기" in panel and "자세히" in panel
    more = panel.split("판단 근거 · 원본")[1]   # 근거·승인 요청 문구·원본은 접힌 칸 안 (아래 '자세히'가 연다)
    assert "판단 근거" in more and d["message"]["title"] in more and "원본" in more
    assert "행동" not in panel.split("판단 근거 · 원본")[0]


def test_tool_filter_is_autocomplete_input_and_table_link(client):
    # 도구는 수백 개가 될 수 있어 드롭다운 대신 자동완성 입력칸. 표의 도구 이름을 누르면 그 도구로 거른다
    login(client)
    page = client.get("/decisions?range=today").text
    assert '<select name="tool_name"' not in page
    assert 'name="tool_name" list="tool-options"' in page and '<datalist id="tool-options">' in page
    assert 'href="?range=today&amp;tool_name=send_gmail_message"' in page
    assert "조건에 맞는 판정이 없습니다" in client.get("/decisions?tool_name=send_gmail").text   # 정확히 같은 이름만


def test_sessions_layout(client):
    login(client)
    sid = "s-copy_value_after_egress_open"
    page = client.get(f"/sessions?flag=all&selected={sid}").text
    header, body = page.split('<main class="content">')
    listing, detail = body.split('aria-label="세션 상세"')
    assert 'name="q"' in listing and 'name="q"' not in header   # 검색은 목록 위
    assert f'href="/sessions/{sid}.json"' in detail.split("</header>")[0]   # JSON은 상세 머리
    assert "window.print" not in page   # PDF 버튼 없음
    # 목업 v3: 목록에 도구 경로 줄 없음, 상세 머리 pill은 '확인 필요'만 (건수는 요약 카드)
    assert "send_gmail_message" not in listing
    assert "확인 필요" in detail.split("</header>")[0]
    subs = re.findall(r'<div class="ss-what">(.*?)</div>', detail, re.S)
    # 타임라인 둘째 줄 = 대상 → 목적지 분류 (행동 없음). #3은 대상 없이 외부로 보낸 호출
    assert re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", subs[2])).strip() == "— → external-partner.test 외부"


def test_call_numbers_start_at_1_on_every_screen(client):
    # 데이터의 trajectory_index는 0부터, 화면 번호는 1부터 (Figma). 화면마다 다르면 같은 호출이 다른 번호가 된다
    from console.app import templates
    call_no = templates.env.filters["call_no"]
    assert (call_no(0), call_no(4), call_no(None)) == ("1", "5", "—")
    login(client)
    sid = "s-gmail_protected_egress_direct"   # #0 search, #1 get, #2 send
    timeline = client.get(f"/sessions?flag=all&selected={sid}").text.split('aria-label="세션 상세"')[1]
    assert re.findall(r'class="ss-no \w+">(\d+)<', timeline)[:3] == ["1", "2", "3"]
    panel = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(
        f"/decisions?decision=&selected=dec-{sid}-2").text.split('aria-label="판정 상세"')[1]))
    assert "3번째 호출" in panel and "#2 호출에서 읽음 get_gmail_message_content" in panel and "#3 이 호출" in panel


def test_setting_value_json_is_readable():
    # 한글을 \\uXXXX로 바꾸지 않고, PD 설정의 메모 키(_comment 등)는 화면에서 뺀다
    from console.app import templates
    show = templates.env.filters["setting_json"]
    value = {"_comment": "메모", "deny": ["evil.test"], "rules": [{"_adr": "ADR-1", "tools": ["메일"]}]}
    assert show(value) == '{"deny": ["evil.test"], "rules": [{"tools": ["메일"]}]}'


def test_sessions_flag_is_validated(client):
    login(client)
    assert client.get("/sessions?flag=all").status_code == 200
    assert client.get("/sessions?flag=everything").status_code == 400   # 기간(range)과 같게 경계에서 막음


def csrf_of(page: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def upload(client, raw: bytes, csrf: str | None, note="등록된 외부 추가"):
    data = {"note": note} | ({"csrf": csrf} if csrf is not None else {})
    return client.post("/policy/versions", data=data, files={"file": ("ent.json", raw, "application/json")},
                       follow_redirects=False)


DEMO = (policy_check.PD_ROOT / "data" / "enterprise.demo-1.json").read_bytes()


def test_policy_page_shows_active_version_and_history(client):
    login(client)
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/policy").text))
    assert "지금 적용 중" in page and "demo-1" in page and "버전 기록" in page and "적용 기록" in page
    # 11-07 Codex 검토: 최근 판정 한 건의 관측이라 '판정 중'으로 넓히지 않는다
    assert "최근 판정에서 확인된 버전 demo-1" in page and "판정 기준" in page and "판정 중" not in page


def test_policy_warns_unset_settings_in_default_view(client):
    # 리뷰 P-1: 기본 보기에서도 '보호가 동작하지 않는 설정 N개'를 한 줄로, 전체 보기에선 행마다 영향 규칙
    login(client)
    flat = lambda p: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(p).text))
    page = flat("/policy")
    assert "보호가 동작하지 않는 설정" in page and "비밀정보 외부 전송" in page
    full = flat("/policy?all=1")
    assert "설정 안 됨 · 규칙이 동작하지 않음" in full and "AUTH-HB-090 동작 안 함" in full


def test_settings_show_korean_name_and_key(client):
    login(client)
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/policy?v=2&all=1").text))
    assert "외부 전송 경계 destination_policy" in page


def test_upload_requires_csrf_token(client, tmp_path):
    login(client)
    before = (tmp_path / "policy_versions.json").read_text()
    assert upload(client, DEMO, None).status_code == 403
    assert upload(client, DEMO, "wrong-token").status_code == 403
    client.get("/policy")   # 세션에 토큰이 생긴 뒤에 비교까지 가는지 본다
    assert upload(client, DEMO, "토큰").status_code == 403   # ASCII가 아니어도 500이 아니라 거절
    assert (tmp_path / "policy_versions.json").read_text() == before


def test_upload_valid_draft_is_saved_and_shown(client, tmp_path):
    login(client)
    r = upload(client, DEMO, csrf_of(client.get("/policy").text))
    assert (r.status_code, r.headers["location"]) == (303, "/policy?v=3")
    saved = json.loads((tmp_path / "policy_versions.json").read_text())
    assert [v["config"]["policy"]["enterprise_version"] for v in saved] == ["sample-0.1.0", "demo-1", "ent-3"]
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/policy?v=3").text))
    assert "검토 중 초안 ent-3" in page


def test_upload_invalid_shows_error_and_saves_nothing(client, tmp_path):
    login(client)
    before = (tmp_path / "policy_versions.json").read_text()
    r = upload(client, b'{"policy": {"tool_policy": {}, "tool_policy": {}}}', csrf_of(client.get("/policy").text))
    assert r.status_code == 400 and "중복 JSON 키" in r.text
    assert (tmp_path / "policy_versions.json").read_text() == before


def test_oversized_upload_is_refused_before_reading_body(client, tmp_path):
    # FastAPI는 폼을 다 받아 둔 뒤 핸들러를 부른다. 크기는 Content-Length로 먼저 거른다
    login(client)
    before = (tmp_path / "policy_versions.json").read_text()
    r = upload(client, b"x" * (400 * 1024), csrf_of(client.get("/policy").text))
    assert r.status_code == 413 and "256KB" in r.text
    assert (tmp_path / "policy_versions.json").read_text() == before


def test_upload_requires_login(client):
    r = upload(client, DEMO, "x")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_csv_cells_cannot_run_as_spreadsheet_formulas(client, rows):
    # 대상 ID·목적지는 Agent가 정하는 값이라, 엑셀에서 수식으로 실행되지 않게 앞에 '를 붙인다
    from factory import deny
    rows += [deny(target_ids=['=HYPERLINK("http://evil.test","열기")'], domains=["@evil.test"], tool_name="+tool")]
    login(client)
    line = client.get("/decisions.csv?decision=").text.strip().splitlines()[1]
    assert "'=HYPERLINK" in line and ",'@evil.test," in line and ",'+tool," in line
    assert ",DENY," in line   # 평범한 값은 그대로


def test_errors_are_pages_not_json(client):
    # 설계 3절: 잘못된 조건 → 400 화면, 없는 ID → 404 화면 (브라우저에 {"detail": ...} 글자가 보이지 않게)
    login(client)
    for path, status, words in [("/decisions?range=week", 400, "알 수 없는 기간: week"),
                                ("/decisions/no-such-id", 404, "판정을 찾을 수 없습니다"),
                                ("/policy?v=abc", 400, "주소 조건이 올바르지 않습니다")]:
        r = client.get(path)
        assert r.status_code == status and r.headers["content-type"].startswith("text/html"), path
        assert words in r.text and "CONTRULER" in r.text and 'href="/"' in r.text, path
    r = upload(client, DEMO, "wrong-token")
    assert r.status_code == 403 and r.headers["content-type"].startswith("text/html")


def test_server_refuses_to_start_without_a_real_secret():
    # 키가 없으면 켤 때마다 새 키 → 재시작마다 로그아웃, worker 2개면 무작위 로그인 실패. 조용히 넘어가지 않는다
    from console.app import session_secret
    with pytest.raises(RuntimeError, match="CONSOLE_SECRET"):
        session_secret({})
    with pytest.raises(RuntimeError, match="32"):
        session_secret({"CONSOLE_SECRET": "short"})
    assert session_secret({"CONSOLE_SECRET": "k" * 32}) == "k" * 32


def test_session_json_filename_is_safe(client, rows):
    # 세션 ID는 데이터에서 오므로, 응답 머리(Content-Disposition)를 깨는 글자는 바꾼다
    from urllib.parse import quote
    from factory import row
    rows += [row(session_id='s"1;x')]
    login(client)
    r = client.get(f"/sessions/{quote(rows[0]['session_id'])}.json")
    assert r.status_code == 200 and r.headers["content-disposition"] == 'attachment; filename="s_1_x.json"'
    assert r.json()["session_id"] == 's"1;x'   # 내용은 원래 ID 그대로
    rows += [row(session_id="세션1")]   # 응답 머리는 latin-1이라 한글도 바꾼다
    r = client.get(f"/sessions/{quote('세션1')}.json")
    assert r.status_code == 200 and r.headers["content-disposition"] == 'attachment; filename="__1.json"'


def test_held_sensitive_wording(client):
    # "이동"은 실제로 옮겨진 것처럼 읽혀서, 기준 그대로(가진 채 보내려 한 호출) 말하고 실린 자료가 확인된 건수를 같이 보여준다
    # 11-07 Codex 검토: 판정 기록은 전송 시도까지만 안다 → "보낸"이 아니라 "보내려 한"
    login(client)
    text = lambda path: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(path).text))
    home = text("/")
    carried = store.overview("today")["checks"]["held_sensitive_carried"]   # 건수는 fixture에 따라 바뀐다
    assert "기밀을 가진 채 회사 밖으로 보내려 한 호출" in home and f"그중 실린 자료가 확인된 것 {carried}건" in home
    assert "보내려 한 허용 호출이 있는 세션" in home and "보낸" not in home
    sessions = text("/sessions?flag=all&selected=s-gmail_normal")
    item = sessions.split("s-gmail_normal", 1)[1].split("허용 5")[0]   # 사내로만 보낸 세션 = 확인 필요 아님, 참고 표시
    assert "기밀 사내 이동" in item and "회사 밖 전송" not in item
    assert all("허용된 채 이동" not in p and "기밀 허용 이동" not in p for p in (home, sessions))


def test_sessions_list_explains_needs_review(client):
    # 확인 필요 칩 아래에 기준(설계 10절)을 적어 둔다
    login(client)
    listing = client.get("/sessions").text.split('aria-label="세션 상세"')[0]
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", listing))
    assert "허용이 아닌 판정(차단·승인 요청·변환·시스템 오류)" in text and "기밀을 가진 채 회사 밖으로 보내려 한 허용 호출" in text


def test_read_call_shows_handled_data_in_basic_info(client):
    # 읽기 호출은 목적지가 없어 데이터 흐름 칸을 숨기고, 다룬 데이터와 출처는 기본 정보 한 줄로 (11-06 2안)
    login(client)
    panel = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get(
        "/decisions?decision=&selected=dec-s-gmail_protected_egress_direct-1").text.split('aria-label="판정 상세"')[1]))
    assert "데이터 흐름" not in panel and "앞 호출에서 찾지 못함" not in panel
    assert "다룬 데이터 message-A (이 호출에서 처음 다룸)" in panel


def test_basic_info_has_no_read_data_row_when_flow_shown(client):
    # 목적지가 있으면 데이터 흐름 칸에 이미 나오므로 기본 정보에 다시 쓰지 않는다
    login(client)
    panel = _text(client.get("/decisions?decision=&selected=dec-s-gmail_protected_egress_direct-2").text,
                  'aria-label="판정 상세"', "</dialog>")
    assert "데이터 흐름" in panel and "다룬 데이터" not in panel


def test_rule_names_shown_where_ids_appear(client):
    login(client)
    page = client.get("/decisions?decision=&selected=dec-s-gmail_protected_egress-5").text
    panel = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page.split('aria-label="판정 상세"')[1]))
    assert "TRJ-010 가진 데이터의 외부 전송" in panel   # 상세의 걸린 규칙 카드
    assert '<option value="AUTH-HB-020">AUTH-HB-020 · 행동 유형 제한</option>' in page   # 규칙 드롭다운
    assert 'title="AUTH-HB-020 · 행동 유형 제한"' in page   # 표의 규칙 ID는 마우스를 올리면 이름


def test_all_chip_lists_allow_and_transform_too(client):
    login(client)
    page = client.get("/decisions?decision=").text
    total = store.list_decisions("today", decision=None)["counts"]["all"]
    assert re.search(rf'class="chip on" href="\?[^"]*decision=[&"][^>]*>전체 <b>{total}</b>', page)
    assert "걸린 규칙 없음" in page   # 허용 판정도 표에 나온다


def test_logout(client):
    login(client)
    client.post("/logout")
    assert client.get("/", follow_redirects=False).status_code == 303


def _text(page, start, end):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page.split(start)[1].split(end)[0])))


def test_overview_action_donut_splits_stopped_calls_by_action(client, rows):
    # 오른쪽 도넛 = 멈춘 호출을 행동별로 (한 호출에 행동이 여럿이면 각각). 조각에 마우스를 올리면 영문 코드·건수·비율
    from factory import deny, escalate, row
    login(client)
    rows += [deny(actions=["READ"]), deny(actions=["READ", "TRANSFER"]),
             escalate(actions=[], action_candidates=["DISCOVER", "READ"]), escalate(actions=[]), row(actions=["DELETE"])]
    page = client.get("/").text
    donut = _text(page, 'aria-label="어떤 행동에서 멈췄나"', "</figure>")
    assert "읽기 READ 2" in donut and "전송 TRANSFER 1" in donut
    assert "후보만 있음 1" in donut and "확인 못 함 1" in donut and "삭제" not in donut
    flat = re.sub(r"\s+", " ", page)
    # 올리면 바로 뜨는 카드(.ui-tip)의 내용은 조각의 data 속성에. 기본 툴팁(<title>)은 겹쳐 뜨니 쓰지 않는다
    assert 'data-tip="읽기 (READ) · 2회 (40%)"' in flat and "<title>" not in donut_svg(page)
    assert 'data-tip="후보만 있음 · 1회 (20%)" data-hint="도구가 할 수 있는 행동은 알지만' in flat
    assert "실제로 한 행동은 관측되지 않았어요|검색, 읽기 중 하나 (1)" in flat
    # 두 조각이 왜 있는지: 올리면 이유와 도구, 카드 아래에는 항상 보이는 설명 줄
    assert "AUTH-HB-020은 행동을 모르면 판단 불가로 처리해요|도구: send_gmail_message 1" in flat
    assert "확인 못 함 = 도구 분류와 실제 행동이 모두 입력에 없음" in _text(page, 'class="ui-donut-note"', "</p>")
    assert 'class="ui-tip"' in flat and flat.count('data-i="0"') == 2   # 조각 1 + 범례 1 (서로 강조)


def donut_svg(page):
    return page.split('class="ring"')[1].split("</svg>")[0]


def test_overview_action_donut_hidden_without_stopped_calls(client, rows):
    from factory import row
    login(client)
    rows += [row()]
    assert 'aria-label="어떤 행동에서 멈췄나"' not in client.get("/").text


def test_overview_lead_sentence_and_cards(client, rows):
    # 멈춘 호출 = 차단 + 승인 요청 (변환은 따로). 위험 단정 없이 사실만
    from factory import deny, escalate, row
    login(client)
    out = dict(held_level="CONFIDENTIAL", classes=["EXTERNAL"])
    rows += [deny(**out), escalate(), row("TRANSFORM"), row()]
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/").text))
    assert re.search(r"2건 ?이 실행 전에 멈췄어요", page)
    assert "기밀 이상 데이터를 가진 채 등록 안 된 외부로 향한 호출 1건" in page
    assert "정책 규칙 기준으로 멈춘 호출" in page and "위험한" not in page
    assert "변환" in page and "어제 같은 시간 기록 없음" in page   # 앞 기간 판정이 없으면 비교하지 않음


def test_overview_policy_badge_says_latest_decision_and_offers_audit_zip(client, rows):
    # 11-07 Codex 검토: 최근 판정 한 건의 버전이 같다는 뜻이라 '반영됨'으로 넓히지 않는다. 감사 근거 ZIP은 첫 화면에서 바로
    from factory import deny
    login(client)
    rows += [deny(version=store.policy_state()["active_version"])]
    page = client.get("/?range=30d").text
    last = rows[0]["decided_at"].astimezone(store.KST).strftime("%m-%d %H:%M")
    assert "정책 반영됨" not in page and "최근 판정 버전 확인됨" in page
    assert f'title="최근 판정 {last} 기준"' in page
    assert 'href="/reports/audit.zip?range=30d"' in page and "감사 근거 ZIP" in page


def test_overview_empty_states_tell_why_and_last_decision(client, rows):
    # 11-07 Codex 검토: 조용한 기간과 기록이 끊긴 상황을 구분할 수 있게 빈 칸마다 마지막 판정 시각을 같이 보여준다
    from factory import deny, row
    login(client)
    flat = lambda: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/").text))
    rows += [deny(days_ago=2)]   # 오늘 판정 0건
    last = rows[0]["decided_at"].astimezone(store.KST).strftime("%m-%d %H:%M")
    page = flat()
    assert "이 기간에 판정이 없어요" in page and f"마지막 판정 {last}" in page
    assert "멈춘 호출이 없습니다" not in page
    rows[:] = [row()]   # 판정은 있고 멈춘 호출 0건
    page = flat()
    assert page.count("이 기간에 멈춘 호출이 없어요") == 3 and "마지막 판정" in page   # 행동 도넛 · 잡은 방식 · 멈춘 이유
    rows[:] = []   # 기록이 아예 없음
    assert "판정 기록이 아직 없어요" in flat()


def test_overview_indeterminate_rule_links_to_rule_result_filter(client, rows):
    # 11-07 Codex 검토: '결정한 규칙' 필터로 가면 그 규칙이 판단 불가였던 판정이 안 보인다 → 규칙 검사 결과 필터로
    from factory import deny
    login(client)
    rows += [deny(rule_results={"AUTH-HB-050": {"status": "MATCH"}, "TRJ-020": {"status": "INDETERMINATE"}})
             for _ in range(5)]
    page = client.get("/").text
    assert "check=TRJ-020%3AINDETERMINATE" in page and "rule_id=TRJ-020" not in page
    listed = client.get("/decisions?decision=&check=TRJ-020:INDETERMINATE").text.split("<tbody>")[1]
    assert listed.count("<tr") >= 1


def test_overview_trend_bars_show_transform_too(client, rows):
    # 목업 v3: 시간대별 막대 = 차단·승인 요청·변환 (변환은 멈춤 숫자에는 안 넣지만 막대에는 보여줌)
    from factory import deny, row
    login(client)
    rows += [deny(), row("TRANSFORM")]
    page = client.get("/").text
    # 올리면 바로 뜨는 카드(.ui-tip): 날짜는 첫 줄, 판정별 건수는 data-hint에 (기본 툴팁 title은 겹쳐 뜨니 쓰지 않는다)
    assert re.search(r'class="col"[^>]*data-tip="[^"]+" data-hint="차단 1\|승인 요청 0\|변환 1"', page)
    assert 'class="ui-bars"' in page and 'class="ui-tip"' in page and '/static/tip.js' in page
    assert '<span class="t"' in page


def test_overview_text_does_not_break_inside_korean_words(client):
    # 한글이 "승인 요 / 청"처럼 단어 중간에서 끊기지 않게 (word-break: keep-all)
    css = client.get("/static/app.css").text
    assert re.search(r"main\{[^}]*word-break:keep-all", css)


def test_overview_checks_have_severity_badges(client):
    # 목업 v3: 확인할 것 카드마다 오른쪽 위 등급 (높음 · 확인 · 점검)
    login(client)
    badges = re.findall(r'<span class="ui-sev [^"]*">([^<]+)</span>', client.get("/").text)
    assert badges == ["높음", "확인", "확인", "점검"]


def test_theme_toggle_and_inline_logo(client):
    # 다크 모드 (11-05): 테마 토글 + 로고를 HTML에 넣어 다크에서 C 색이 바뀌게
    assert '<svg class="logo"' in client.get("/login").text
    login(client)
    page = client.get("/").text
    assert '<svg class="logo"' in page and 'id="theme"' in page and "localStorage" in page


# ---------- 11-06 Decisions v3 ----------

def test_decisions_new_filters_apply_to_page_and_csv(client, rows):
    from factory import deny
    login(client)
    rows += [deny(domains=["rival.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL", session_id="ses_aa",
                  rule_results={"AUTH-HB-050": {"status": "MATCH"}, "TRJ-020": {"status": "INDETERMINATE"}}),
             deny(domains=["in.test"], classes=["INTERNAL"], session_id="ses_bb")]
    # sensitive=1은 예전 주소 (11-07 등급 드롭다운으로 합침) — 계속 동작해야 한다
    for qs_ in ("q=rival", "dest_class=EXTERNAL", "sensitive=1", "held=sensitive", "domain=RIVAL.test",
                "check=TRJ-020:INDETERMINATE"):
        page = client.get(f"/decisions?{qs_}").text
        assert "ses_aa" in page and "ses_bb" not in page.split("<tbody>")[1], qs_
        csv_ = client.get(f"/decisions.csv?{qs_}").text.strip().splitlines()
        assert len(csv_) == 2 and "ses_aa" in csv_[1], qs_
    page = client.get("/decisions").text
    assert '<select name="dest_class"' in page and 'name="q"' in page
    assert '<select name="held"' in page and 'name="sensitive"' not in page   # 체크는 드롭다운으로 합쳐 사라짐
    assert '<input name="domain" list="domain-options"' in page and '<option value="rival.test">' in page
    assert '<select name="check"' in page and '<option value="TRJ-020:INDETERMINATE">판단 불가 · TRJ-020' in page   # 칸이 좁아 잘려도 상태가 보이게 앞에
    # DC-1: 이 드롭다운은 최종 결정을 낸 규칙만 거른다는 것을 이름에 적는다
    assert 'aria-label="대표 사유 규칙"' in page and '<option value="">대표 사유 규칙 전체</option>' in page


def test_decisions_has_no_trend_card(client):
    login(client)
    assert "멈춘 호출 추이" not in client.get("/decisions").text


def test_decisions_table_columns_and_destination_cell(client, rows):
    from factory import deny
    login(client)
    rows += [deny(domains=["rival.test"], classes=["EXTERNAL"], held_level="CONFIDENTIAL"), deny(held_level=None)]
    page = client.get("/decisions").text
    head = _text(page, "<thead>", "</thead>")
    assert head.split() == "시간 판정 무엇을 하려 했나 가진 데이터 → 목적지 도구 세션".split()
    body = _text(page, "<tbody>", "</tbody>")
    assert "기밀 → rival.test 외부" in body and "없음 보내는 호출 아님" in body
    assert 'class="dc ext"' in page   # 외부·모름 목적지는 빨강


def test_decisions_flow_view_tabs_lead_and_links(client, rows):
    # 11-07 Data Flow 메뉴를 Decisions 안 '데이터 흐름' 보기로 합침. 칸·요약·목적지를 누르면 같은 기준의 판정 목록
    from factory import deny, row
    assert client.get("/decisions/flow", follow_redirects=False).status_code == 303   # 로그인 필요
    login(client)
    conf = dict(held_level="CONFIDENTIAL", classes=["EXTERNAL"])
    rows += [row(domains=["a.test"], carried_ids=["m-1"], **conf), deny(domains=["evil.test"], **conf)]
    page = client.get("/decisions/flow?range=7d").text
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    # 보기 전환은 기간과 같은 seg 모양, 필터 chip과 구분 (11-08)
    assert '<nav class="seg" aria-label="Decisions 보기">' in page
    assert '<a class="on" href="/decisions/flow?range=7d" aria-current="page">데이터 흐름</a>' in page
    assert '<a href="/decisions?range=7d" aria-current="false">판정 목록</a>' in page
    assert re.search(r"2건 ?중 1건 ?은 허용", flat) and "실린 것이 확인된 호출은 1건" in flat
    assert "held=sensitive&amp;dest_top=EXTERNAL" in page and "dest_top=outside" in page and "domain=evil.test" in page
    assert "호출마다 1번" in flat and "목적지마다" in flat
    listing = client.get("/decisions?decision=&range=7d&held=sensitive&dest_top=EXTERNAL").text
    assert '<input type="hidden" name="dest_top" value="EXTERNAL">' in listing
    assert "가장 바깥 목적지 외부 ×" in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", listing))
    assert 'href="/decisions/flow?range=7d"' in listing   # 목록에서도 탭으로 돌아감
    assert client.get("/decisions?dest_top=MARS").status_code == 200   # 모르는 값은 조건 없음


def test_decision_detail_links_policy_version(client, rows):
    # 11-07 Codex 검토: 판정 근거에서 그때 정책 설정까지 바로 내려간다. 버전 기록에 없는 버전이면 글자만
    from factory import deny
    login(client)
    st = store.policy_state()
    rows += [d := deny(version=st["active_version"]), g := deny(version="core-0.0.0+gone")]
    page = client.get(f"/decisions?selected={d['decision_id']}").text
    assert f'<a href="/policy?v={st["active_no"]}">{st["active_version"]}</a>' in page
    page = client.get(f"/decisions?selected={g['decision_id']}").text
    assert "core-0.0.0+gone" in page and 'href="/policy?v=' not in page


def test_decision_modal_sections_in_order(client, rows):
    from factory import deny
    login(client)
    rr = {"AUTH-HB-050": {"status": "MATCH", "reason_code": "DESTINATION_DENYLISTED"},
          "TRJ-010": {"status": "MATCH", "reason_code": "HELD_DATA_MOVEMENT_CONTROLLED"},
          "INV-020": {"status": "INDETERMINATE"}, "AUTH-HB-010": {"status": "NOT_MATCH"}}
    rows += [d := deny(domains=["rival.test"], classes=["EXTERNAL"], session_id="s1", rule_results=rr), deny(session_id="s1")]
    page = client.get(f"/decisions?selected={d['decision_id']}").text
    modal = _text(page, 'aria-label="판정 상세"', "</dialog>")
    order = ["데이터 흐름", "함께 검사한 규칙 4개", "같은 패턴", "기본 정보", "세션 흐름 보기", "자세히"]
    assert [modal.index(s) for s in order] == sorted(modal.index(s) for s in order)
    assert "걸림 2 · 판단 불가 1 · 통과 1" in modal
    assert "AUTH-HB-050 외부 전송 경계 대표 사유 DESTINATION_DENYLISTED 걸림" in modal
    assert "TRJ-010 가진 데이터의 외부 전송 함께 걸림 HELD_DATA_MOVEMENT_CONTROLLED 걸림" in modal
    assert "같은 세션 2건" in modal and "같은 목적지 1건" in modal and "같은 규칙 2건" in modal
    assert "session_id=s1" in page and "q=rival.test" in page and "rule_id=AUTH-HB-050" in page   # 누르면 그 조건 목록


def test_decision_modal_hides_flow_without_destination(client, rows):
    from factory import deny
    login(client)
    rows += [d := deny()]
    modal = _text(client.get(f"/decisions?selected={d['decision_id']}").text, 'aria-label="판정 상세"', "</dialog>")
    assert "데이터 흐름" not in modal and "같은 도구" in modal


def test_session_flow_card_says_why_when_empty(client, rows):
    # 흐름이 없으면 칸을 숨기지 않고 이유를 한 줄로 (어떤 세션은 있고 어떤 세션은 없으면 헷갈림, 11-06)
    from factory import deny, row
    login(client)
    rows += [row(session_id="s-read", tool_name="get_gmail_message_content"),
             deny(session_id="s-send", domains=["evil.test"], classes=["EXTERNAL"]),
             deny(session_id="s-send", domains=["evil.test"], classes=["EXTERNAL"], trajectory_index=2)]
    card = lambda sid: _text(client.get(f"/sessions?flag=all&selected={sid}").text, "<h2>데이터 흐름</h2>", "</section>")
    assert "밖으로 보내는 호출이 없어 그릴 흐름이 없어요" in card("s-read")
    assert "보내려 한 호출 2번에 실린 데이터 기록이 없어요" in card("s-send")


def test_session_flow_keeps_send_without_carried_ids(client, rows):
    # 초안 → 발송: 발송 호출(#3)은 실어 간 ID 기록이 없어도 흐름에서 사라지면 안 됨 (리뷰 S-4)
    from factory import row
    login(client)
    rows += [row(session_id="s-mix", tool_name="get_gmail_thread_content", target_ids=["thread-A"], trajectory_index=0),
             row(session_id="s-mix", tool_name="draft_gmail_message", target_ids=["thread-A"], carried_ids=["thread-A"],
                 domains=["corp.test"], classes=["INTERNAL"], trajectory_index=1),
             row(session_id="s-mix", tool_name="send_gmail_message", target_ids=[],
                 domains=["corp.test"], classes=["INTERNAL"], trajectory_index=2)]
    flow = _text(client.get("/sessions?flag=all&selected=s-mix").text, "<h2>데이터 흐름</h2>", "</section>")
    assert "#2 draft_gmail_message" in flow and "#3 send_gmail_message" in flow
    assert "실은 자료 기록 없음" in flow


def _session_page(client, sid):
    page = client.get(f"/sessions?flag=all&range=30d&selected={sid}").text
    return _text(page, '<main class="content">', 'aria-label="세션 상세"'), _text(page, 'aria-label="세션 상세"', "</main>")


def test_session_list_item_v3(client):
    # 목업 v3 목록 한 줄: ID · 시간 · 호출 수 / 가진 데이터 등급 · 외부 N곳 / 판정 건수
    login(client)
    listing, _ = _session_page(client, "s-copy_value_after_egress_open")
    assert "호출 5번" in listing and "가진 데이터 기밀" in listing and "회사 밖 2곳" in listing
    assert "세션 ID · 목적지 · 대상 ID" in client.get("/sessions").text   # 검색 안내


def test_session_summary_sentence_and_facts(client):
    # 요약 카드: 기록으로 만든 문장 1줄 + 4칸 (호출 · 판정 · 가진 최고 등급 · 회사 밖)
    login(client)
    _, detail = _session_page(client, "s-gmail_protected_egress_direct")
    assert ("2번째 호출에서 기밀 데이터(message-A)를 읽은 뒤, 외부(external-partner.test)로 1번 보내려 했고 "
            "모두 실행 전에 멈췄어요 (승인 요청 1).") in detail
    assert "호출 3번 판정" in detail and "기밀 (일부 미확인) #3 호출부터" in detail and "회사 밖 1곳 external-partner.test" in detail
    assert "확인 필요" in detail.split("JSON 내려받기")[0]


def test_session_summary_without_external_send_has_no_sentence(client, rows):
    from factory import row
    login(client)
    rows += [row(session_id="s-read", tool_name="get_gmail_message_content")]
    _, detail = _session_page(client, "s-read")
    assert "보내려 했고" not in detail and "회사 밖 0곳" in detail and "가진 최고 등급 없음" in detail


def test_session_flow_rows_read_call_destination(client):
    # 흐름 한 줄: 읽은 자료(#N에서 읽음) → 보내려 한 호출(#N 도구 · 판정 · 규칙) → 목적지
    login(client)
    _, detail = _session_page(client, "s-gmail_protected_egress_direct")
    flow = detail.split("데이터 흐름")[1].split("호출 순서")[0]
    assert "message-A 기밀 (일부 미확인) #2에서 읽음" in flow and "#3 send_gmail_message 승인 요청 INV-010" in flow
    assert "external-partner.test 외부" in flow


def test_session_timeline_links_stopped_calls(client):
    """멈춘 호출은 배경 없이 판정 배지 색으로만 (11-09: 판정에서 넘어온 강조와 겹쳐서 뺌)."""
    login(client)
    page = client.get("/sessions?flag=all&range=30d&selected=s-gmail_protected_egress_direct").text
    assert "ss-st stop" not in page and "배경으로 표시" not in page
    assert 'href="/decisions/dec-s-gmail_protected_egress_direct-2"' in page
    _, detail = _session_page(client, "s-gmail_protected_egress_direct")
    assert "INV-010 ·" in detail and "판정 상세 →" in detail
    assert "가진 데이터 = 그 호출 때 이미 들고 있던 최고 등급" in detail


def test_policy_settings_default_changed_only_with_before_and_after(client):
    # 11-07 결정: 기본은 바뀐 것만 (버전을 고르자마자 무엇이 바뀌었는지). 바뀐 줄은 이전 값 · 새 값을 나란히 (P-1)
    login(client)
    page = client.get("/policy").text
    card = _text(page, 'id="settings"', "</section>")
    assert "이 버전에서 바뀜" in card and "Core 기본값" not in card and "전체 15개 보기" in card
    assert 'href="?v=2&amp;all=1#settings"' in page
    # fixture: sample-0.1.0에 없던 operation_policy를 demo-1에서 새로 설정 (하위 키 비교는 test_policy)
    assert "이전 · sample-0.1.0" in card and "새 값 · demo-1" in card and "이 버전에서 새로 설정함" in card
    # 카드 위 한 줄: 등록 · 메모 · 적용 + 이 버전으로 판정한 목록 (P-2)
    assert "admin@sample.test" in card and "ARSF 시연 설정 (demo-1)" in card and "적용 10/28 10:30" in card
    n = store.list_versions()[0]["stats"]["total"]
    assert f"이 버전으로 판정 {n}건" in card
    assert 'href="/decisions?range=30d&amp;decision=&amp;policy_version=core-0.1.0%2Bdemo-1"' in page
    full = _text(client.get("/policy?v=2&all=1").text, 'id="settings"', "</section>")
    for g in ("이 버전에서 바뀜", "회사 설정", "Core 기본값", "설정 안 됨"):
        assert g in full
    assert "deny · allow · allow_enforced 항목 3개" in full and "바뀐 것만 보기" in full   # 접힌 값 = 최상위 키


def test_policy_rules_tab_states_and_next_steps(client, rows):
    # 11-08 Coverage 메뉴를 Policy '규칙 상태' 탭으로 합침. 상태 카드 → 표 거름, 상태마다 다음 할 일 링크
    from factory import row
    assert client.get("/policy/rules", follow_redirects=False).status_code == 303   # 로그인 필요
    login(client)
    rows += [row(rule_results={"TRJ-020": {"status": "INDETERMINATE"}}) for _ in range(6)]
    page = client.get("/policy/rules").text
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    assert '<nav class="seg" aria-label="Policy 보기">' in page
    assert '<a href="/policy" aria-current="false">설정 · 버전</a>' in page
    assert '<a class="on" href="/policy/rules" aria-current="page">규칙 상태</a>' in page
    assert "판단 불가 많음" in flat and "특이 신호 없음" in flat and "7일간 걸림 없음" in flat
    assert 'href="/decisions?range=7d&amp;decision=&amp;check=TRJ-020%3AINDETERMINATE"' in page
    assert "주로 빠진 입력: 기록 없음" in flat   # 이 행들엔 missing_inputs가 없음 (리뷰 R-3)
    assert "비교할 앞 기록이 없어" in flat   # 전부 오늘 기록이라 급증은 판단하지 않음
    assert "동작 안 함" in flat and "정책에 privilege_policy 설정이 없어 검사하지 않음" in flat
    assert 'href="/policy?all=1#settings"' in page
    assert "동작 안 함 규칙만" in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/policy/rules?f=off").text))
    assert "MATCH" not in flat and "INDETERMINATE" not in flat   # 내부 용어는 화면에 안 씀
    only = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", client.get("/policy/rules?f=indet").text))
    assert "외부 내용으로 실행·변경" in only and "허용 도구 제한" not in only
    assert client.get("/policy/rules?range=30d").status_code == 200
    assert 'href="/policy/rules"' in client.get("/policy").text


def test_decisions_policy_version_filter_chip(client, rows):
    from factory import deny
    login(client)
    rows += [deny(session_id="ses_v2", version="core-0.1.0+demo-1"), deny(session_id="ses_v1", version="core-0.1.0+sample-0.1.0")]
    page = client.get("/decisions?decision=&policy_version=core-0.1.0%2Bdemo-1").text
    assert "ses_v2" in page and "ses_v1" not in page.split("<tbody>")[1]
    assert '<input type="hidden" name="policy_version" value="core-0.1.0+demo-1">' in page
    assert "정책 버전 demo-1 ×" in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    csv_ = client.get("/decisions.csv?decision=&policy_version=core-0.1.0%2Bdemo-1").text.strip().splitlines()
    assert len(csv_) == 2 and "ses_v2" in csv_[1]


def test_policy_version_rows_select_and_active_card(client):
    login(client)
    page = client.get("/policy?v=1").text
    assert page.count('class="sel"') == 1 and 'data-href="/policy?v=1#settings"' in page
    active = _text(page, 'aria-label="지금 적용 중"', "</section>")
    assert "demo-1" in active and "최근 판정에서 확인된 버전 demo-1" in active and "차단률" in active


def test_sessions_header_matches_apply_mockup(client):
    login(client)
    assert "에이전트 작업 한 번의 호출을 순서대로" not in client.get("/sessions").text


def test_session_more_appends_and_keeps_selection(client, rows):
    # 더 보기를 눌러도 고른 세션·상세는 그대로, 목록만 50개 더 (주소의 n). 남은 수를 버튼에 표시
    from factory import row
    login(client)
    rows[:] = [row(session_id=f"s{i:03d}") for i in range(60)]
    page = client.get("/sessions?flag=all&selected=s055").text
    assert page.count('class="ss-item') == 50 and "50 / 60" in page
    more = re.search(r'<a class="btn" href="([^"]+)">더 보기', page).group(1)
    assert "n=100" in more and "selected=s055" in more and more.endswith("#ss-new")
    page = client.get("/sessions" + html.unescape(more).split("#")[0]).text   # 링크는 ?로 시작하는 같은 화면 주소
    assert page.count('class="ss-item') == 60 and 'class="ss-mc"' not in page   # 다 보여서 버튼 없음
    assert 'aria-label="세션 상세"' in page and "s055" in _text(page, 'aria-label="세션 상세"', "</header>")
    item = re.search(r'class="ss-item[^"]*" href="([^"]+)"', page).group(1)
    assert "n=100" in html.unescape(item)   # 붙은 목록에서 골라도 목록 길이 유지


def test_decisions_more_appends_and_marks_first_new_row(client, rows):
    from factory import deny
    login(client)
    rows[:] = [deny(session_id=f"s{i:03d}") for i in range(60)]
    page = client.get("/decisions?range=today").text
    assert page.count("<tr class=") + page.count("<tr data-href") == 50 and "50 / 60" in page
    more = html.unescape(re.search(r'<a class="btn" href="([^"]+)">더 보기', page).group(1))
    assert "n=100" in more and more.endswith("#dc-new")
    page = client.get("/decisions" + more.split("#")[0]).text
    assert page.count('data-href=') == 60 and 'id="dc-new"' in page and 'class="dc-mc"' not in page
    row = re.search(r'<tr id="dc-new"[^>]*data-href="([^"]+)"', page).group(1)
    assert "n=100" in html.unescape(row)   # 새 줄을 눌러 모달을 열어도 표 길이 유지


def test_day_separators_on_decisions_and_sessions(client, rows):
    # 7일처럼 여러 날이면 날짜가 바뀌는 곳에 구분 줄. 오늘만 볼 때는 없음 (11-07)
    from factory import deny
    login(client)
    rows[:] = [deny(session_id="a"), deny(session_id="b"), deny(session_id="c", days_ago=2)]
    dec = client.get("/decisions?range=7d").text
    assert dec.count('class="dc-day"') == 2 and re.search(r"오늘 · \d+월 \d+일.*?2건", dec, re.S)
    ses = client.get("/sessions?range=7d&flag=all").text
    assert ses.count('class="ss-day"') == 2 and "세션 2개" in ses
    assert 'class="dc-day"' not in client.get("/decisions?range=today").text
    assert 'class="ss-day"' not in client.get("/sessions?range=today&flag=all").text


def test_overview_held_sensitive_card_list_matches_count(client):
    # 카드 숫자(목적지 있는 허용 호출)와 누른 뒤 목록 건수가 같아야 한다
    login(client)
    home = client.get("/").text
    card = home[home.rindex('<a class="ui-check"', 0, home.index("기밀을 가진 채 회사 밖으로 보내려 한 호출")):]
    card = card[:card.index("</a>")]
    href = html.unescape(re.search(r'href="([^"]+)"', card).group(1))
    assert "/sessions" not in href
    want = {r["decision_id"] for r in store._rows() if review.held_sensitive_out(r)}
    got = store.list_decisions("today", **{k: v[0] for k, v in parse_qs(urlparse(href).query).items() if k in ("decision", "held", "dest_top")}, limit=store.MAX_LIMIT)
    assert {r["decision_id"] for r in got["items"]} == want


def test_overview_indeterminate_card_number_matches_list(client):
    # 큰 숫자는 호출 건수 (규칙 개수가 아님). 누르면 같은 건수가 열리고, 규칙이 여럿이어도 하나라도 걸린 호출을 센다
    login(client)
    c = store.overview("today")["checks"]
    assert c["indeterminate_rules"], "fixture에 판단 불가 많은 규칙이 있어야 한다"
    home = client.get("/").text
    card = home[home.rindex('<a class="ui-check"', 0, home.index("판단 불가가 많은 규칙")):]
    card = card[:card.index("</a>")]
    href = html.unescape(re.search(r'href="([^"]+)"', card).group(1))
    got = store.list_decisions("today", check=parse_qs(urlparse(href).query)["check"][0], decision=None, limit=store.MAX_LIMIT)
    assert len(got["items"]) == c["indeterminate_calls"]
    rules = ",".join(f"{k}:INDETERMINATE" for k, _ in c["indeterminate_rules"])
    assert len(store.list_decisions("today", check=rules + ",TRJ-010:INDETERMINATE", decision=None, limit=store.MAX_LIMIT)["items"]) >= c["indeterminate_calls"]


def _on(client, path):
    """화면에서 켜진 기간 버튼 이름 (href가 같은 줄 앞에 있으므로 class="on" 바로 뒤 글자)"""
    m = re.search(r'class="on" aria-pressed="true">([^<]+)<', client.get(path).text)
    return m.group(1) if m else None


def test_period_choice_follows_across_pages(client):
    # Overview에서 고른 기간이 메뉴로 옮겨 가도 유지된다 (사이드바 링크엔 range가 없다)
    login(client)
    assert _on(client, "/") == "오늘"
    client.get("/?range=24h")
    assert [_on(client, p) for p in ("/", "/decisions", "/sessions", "/decisions/flow")] == ["24시간"] * 4
    client.get("/decisions?range=30d")
    assert _on(client, "/sessions") == "30일" and _on(client, "/reports") == "30일" and _on(client, "/policy/rules") == "30일"
    assert _on(client, "/sessions?range=7d") == "7일" and _on(client, "/") == "7일"   # 주소에 range가 있으면 그게 우선, 그리고 새 선택


def test_period_without_reports_equivalent_falls_back_but_keeps_choice(client):
    # 보고서·정책엔 오늘/24시간이 없다 → 7일로 보여 주되 고른 기간은 지우지 않는다
    login(client)
    client.get("/?range=24h")
    assert _on(client, "/reports") == "7일" and _on(client, "/policy/rules") == "7일"
    assert _on(client, "/") == "24시간"


def test_bad_period_still_rejected(client):
    login(client)
    assert client.get("/?range=99d").status_code == 400
    assert client.get("/reports?range=today").status_code == 400


def test_csv_uses_remembered_period(client):
    # 화면이 24시간이면 CSV 내보내기도 같은 기간 (버튼 주소에 range가 없어도)
    login(client)
    client.get("/?range=30d")
    assert client.get("/decisions.csv").text == client.get("/decisions.csv?range=30d").text


def test_session_link_from_decision_marks_that_call(client):
    """판정 → 세션 흐름: 링크가 판정 ID를 넘기고, 호출 순서에서 그 호출만 강조 (라벨 없이)."""
    login(client)
    d = store.list_decisions("today", decision="DENY")["items"][0]
    did, sid = d["decision_id"], d["session_id"]
    focus = f"focus={html.escape(did)}"
    assert focus in client.get(f"/decisions?selected={did}").text.split('aria-label="판정 상세"')[1]
    assert focus in client.get("/decisions?decision=DENY").text
    calls = client.get(f"/sessions?flag=all&selected={sid}&focus={did}").text.split('id="ss-calls"')[1]
    assert len(re.findall(r'class="ss-st[^"]*\bfocus\b', calls)) == 1
    plain = client.get(f"/sessions?flag=all&selected={sid}").text.split('id="ss-calls"')[1]
    assert not re.search(r'class="ss-st[^"]*\bfocus\b', plain)
