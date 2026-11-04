"""임시 로그인 (설계 문서 13절). 계정 1개를 서버 설정과 비교한다. 2차에 Users 테이블로 바꾼다.

설정 (환경변수, 운영은 Secrets Manager에서 주입):
    CONSOLE_EMAIL          로그인 이메일
    CONSOLE_PASSWORD_HASH  `python -m console.auth` 로 만든 scrypt 해시
    CONSOLE_SECRET         쿠키 서명 키 (32바이트 이상 무작위)
설정이 없으면 아무도 로그인할 수 없다.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import os
import secrets

N, R, P = 2**14, 8, 1


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify(email: str, password: str) -> bool:
    expected_email = os.environ.get("CONSOLE_EMAIL")
    stored = os.environ.get("CONSOLE_PASSWORD_HASH", "")
    if not expected_email or not stored.startswith("scrypt$"):
        return False
    _, salt, _ = stored.split("$")
    ok_password = hmac.compare_digest(hash_password(password, base64.b64decode(salt)), stored)
    return hmac.compare_digest(email.strip().lower(), expected_email.lower()) and ok_password


def safe_next(target: str | None) -> str:
    """로그인 뒤 돌아갈 주소. 다른 사이트로 보내지 않도록 우리 경로만 허용한다."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return "/"


if __name__ == "__main__":
    print(hash_password(getpass.getpass("Console 비밀번호: ")))
