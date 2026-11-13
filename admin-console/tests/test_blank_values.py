"""11-13 빈 값 처리: 실제 Runtime 기록은 값이 비어 들어온다 (팀원 스키마 실험에서 발견).
- held_unknown 없음(NULL) = 수집 안 됨 → '모름'으로 센다. '가진 데이터 없음'으로 보이면 안전해 보이는 착시
- reason_code 'UNKNOWN' = 기록 없음 (PD 사유 코드에 'UNKNOWN' 단독은 없음, *_UNKNOWN만 있음)
"""

import json
import re

from console import explain, store
from factory import row
from test_app import client, login  # noqa: F401  (client는 fixture)


def flat(html: str) -> str:
    html = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html)   # JS의 null·None 글자는 화면이 아님
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_loader_turns_blank_values_into_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    blank = {**row(), "held_unknown": None, "reason_code": "UNKNOWN"}
    kept = {**row(), "held_unknown": False, "reason_code": "NO_MATCHING_RULE"}
    lines = [json.dumps({**r, "decided_at": r["decided_at"].isoformat()}) for r in (blank, kept)]
    (tmp_path / "decisions.jsonl").write_text("\n".join(lines) + "\n")
    got = {r["decision_id"]: r for r in store._rows()}
    assert got[blank["decision_id"]]["held_unknown"] is True
    assert got[blank["decision_id"]]["reason_code"] is None
    assert got[kept["decision_id"]]["held_unknown"] is False          # 확인된 false는 그대로
    assert got[kept["decision_id"]]["reason_code"] == "NO_MATCHING_RULE"


def test_missing_reason_has_words_not_none():
    r = {**row(), "reason_code": None}
    assert explain.short_name(r) == "사유 기록 없음"
    assert explain.sentence(r) == "판정 사유 코드가 기록되지 않았습니다."


def test_screens_never_print_none_or_unknown_for_blank_reason(client, rows):
    login(client)
    blank = {**row(), "reason_code": None, "held_unknown": True}
    stopped = {**row("ESCALATE"), "reason_code": None, "held_unknown": True}
    rows.extend([blank, stopped])
    for path in ("/decisions?decision=all", f"/decisions/{blank['decision_id']}", f"/decisions/{stopped['decision_id']}",
                 f"/sessions/{stopped['session_id']}"):
        text = flat(client.get(path).text)
        m = re.search(r"\bNone\b", text)
        assert not m, (path, text[max(0, m.start() - 80):m.end() + 40])
        assert not re.search(r"(?<![A-Z_])UNKNOWN(?![A-Z_])", text.split("사유 코드 전체")[0]), path   # 필터 목록의 *_UNKNOWN 제외
    assert "모름" in flat(client.get(f"/decisions/{blank['decision_id']}").text)
