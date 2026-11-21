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
import time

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


# 로그인 실패 제한: 같은 IP가 LOCK_WINDOW 안에 LOCK_AFTER번 틀리면 그동안 비밀번호를 확인하지 않는다.
# 계정 기준이 아니라 IP 기준: 계정이 1개라 계정을 잠그면 누구나 관리자를 못 들어오게 할 수 있다.
# shortcut: 프로세스 메모리라 worker 1개 기준 (README). 계정 기능(Cognito)으로 옮기면 그쪽 제한을 쓴다
LOCK_AFTER, LOCK_WINDOW, PRUNE_AT = 5, 15 * 60, 10_000
_failures: dict[str, list[float]] = {}


def _recent(key: str, now: float) -> list[float]:
    return [t for t in _failures.get(key, []) if now - t < LOCK_WINDOW]


def locked(key: str) -> bool:
    return len(_recent(key, time.monotonic())) >= LOCK_AFTER


def failed(key: str) -> None:
    now = time.monotonic()
    if len(_failures) >= PRUNE_AT:   # 여러 IP에서 와도 표가 계속 커지지 않게, 지난 기록만 남은 키를 버린다
        for k in [k for k in _failures if not _recent(k, now)]:
            del _failures[k]
    _failures[key] = _recent(key, now) + [now]


def cleared(key: str) -> None:
    _failures.pop(key, None)


def reset() -> None:
    _failures.clear()


# 서버 쪽 세션 목록: 쿠키에는 무작위 번호만 두고, 로그아웃·재시작하면 그 번호는 더 이상 통하지 않는다.
# shortcut: 프로세스 메모리라 worker 1개 기준 (로그인 제한과 같음). 여러 worker로 늘리면 공유 저장소로 옮긴다
SESSION_TTL = 8 * 3600   # 쿠키 max_age와 같게
SESSIONS: dict[str, float] = {}


def start_session() -> str:
    now = time.monotonic()
    for sid in [s for s, t in SESSIONS.items() if now - t >= SESSION_TTL]:
        del SESSIONS[sid]
    sid = secrets.token_urlsafe(32)
    SESSIONS[sid] = now
    return sid


def session_alive(sid: str | None) -> bool:
    return bool(sid) and time.monotonic() - SESSIONS.get(sid, -SESSION_TTL) < SESSION_TTL


def end_session(sid: str | None) -> None:
    SESSIONS.pop(sid or "", None)


def safe_next(target: str | None) -> str:
    """로그인 뒤 돌아갈 주소. 다른 사이트로 보내지 않도록 우리 경로만 허용한다."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return "/"


if __name__ == "__main__":
    print(hash_password(getpass.getpass("Console 비밀번호: ")))
