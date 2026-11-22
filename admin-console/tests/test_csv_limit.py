"""ISSUE-05 (11-23): CSV는 CSV_MAX_ROWS에서 자른다. 잘릴 때는 화면 문구와 파일 이름으로 알린다 (CSV 안에는 아무것도 안 넣음)."""
import csv
import io

from console import app as app_module
from test_app import client, login  # noqa: F401  (client는 fixture)

NOTE = "CSV는 처음 3건까지만 받아져요"


def test_truncated_csv_is_named_and_announced(client, monkeypatch):
    monkeypatch.setattr(app_module, "CSV_MAX_ROWS", 3)
    login(client)
    r = client.get("/decisions.csv?range=7d")
    assert 'filename="decisions-first-3.csv"' in r.headers["content-disposition"]
    assert len(list(csv.reader(io.StringIO(r.text.lstrip("﻿"))))) == 1 + 3   # 머리줄 + 3행, 안내 줄 없음
    assert NOTE in client.get("/decisions?range=7d").text


def test_full_csv_keeps_plain_name_and_no_note(client):
    login(client)
    r = client.get("/decisions.csv?range=7d")
    assert 'filename="decisions.csv"' in r.headers["content-disposition"]
    assert "까지만 받아져요" not in client.get("/decisions?range=7d").text
