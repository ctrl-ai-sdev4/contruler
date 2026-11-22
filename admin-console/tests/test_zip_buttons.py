"""ISSUE-02 (TC-090): 개요·보고서의 '감사 근거 ZIP' 버튼을 실제로 따라가면 ZIP을 받는다.

전에는 링크 모양만 검사해서, end 없는 링크가 400인 것을 테스트가 못 잡았다.
"""

from __future__ import annotations

import html
import io
import re
import zipfile

from test_app import client, login  # noqa: F401  (client = fixture)


def follow_zip(client, page_path: str):
    page = client.get(page_path).text
    hrefs = re.findall(r'href="(/reports/audit\.zip\?[^"]+)"', page)
    assert hrefs, page_path
    r = client.get(html.unescape(hrefs[0]))
    assert r.status_code == 200, (page_path, hrefs[0], r.text[:200])
    assert "SHA256SUMS.txt" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()


def test_overview_zip_button_downloads(client):
    login(client)
    for period in ("today", "7d", "30d"):
        follow_zip(client, f"/?range={period}")


def test_report_zip_button_downloads(client):
    login(client)
    for period in ("7d", "14d"):
        follow_zip(client, f"/reports?range={period}")
