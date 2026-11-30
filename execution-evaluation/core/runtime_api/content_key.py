"""Content-evidence session keys for a durable Runtime (2026-11-30).

EXACT_TOKEN_RECURRENCE compares keyed digests (HMAC-SHA256) of tokens. In memory mode the key is
drawn per trajectory from the OS CSPRNG and dies with the process (runtime/state.py). A durable
Runtime restores a session in another process, so that process must obtain THE SAME key -- and
the key must not sit beside the digests it protects: whoever holds both can confirm a guessed
token (taxonomy/runtime.json content_evidence.digest).

So the key is DERIVED, never stored:

    session key = HKDF-SHA256(ikm = server secret, salt = none,
                              info = encode(PURPOSE, session owner key, session generation,
                                            extraction-rule version), length = 32)

  * HKDF is RFC 5869, built here on the standard library's HMAC-SHA256 (this project's Core takes
    no cryptography dependency; tests/test_content_key.py pins the RFC's test vectors). No
    algorithm is invented: extract-then-expand exactly as the RFC writes it.
  * `info` is a length-prefixed encoding, so ("ab", "c") and ("a", "bc") cannot collide, and it
    opens with a purpose string, so this secret used for anything else derives unrelated keys.
  * The session owner key is runtime_api.owner_identity.session_key(): company, user, device and
    session id of the VALIDATED identity -- not the session id alone. Two companies using the same
    session id string get unrelated keys, and so unrelated digests for the same token.
  * The generation is the durable session row's generation (its state epoch): a session that is
    started again does not match digests of its previous life.

What is written to the database is a DESCRIPTOR: the scheme, the key id and the rule version.
The key id is the operator's label plus a check value derived from the secret under a different
purpose string, so a wrong secret configured under the right label is DETECTED (the id differs)
instead of silently producing digests that never match. The check value does not help guess a
32-byte secret.

Configuration (the secret never appears in a message, a log line or `--print-config`):
  ARSF_CONTENT_KEY_FILE    path of a JSON key ring:
                           {"active": "<label>", "keys": {"<label>": "<hex, >= 64 digits>", ...}}
                           Older labels stay listed while sessions written under them are alive.
  ARSF_CONTENT_KEY_SECRET  one hex secret (>= 64 digits); label from ARSF_CONTENT_KEY_LABEL
                           (default "default"). No rotation; for a single local process set.
Setting both is refused. Neither set: no key ring (the PostgreSQL engine then refuses
ARSF_CONTENT_EVIDENCE=on).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
from pathlib import Path
from typing import Mapping

ENV_KEY_FILE = "ARSF_CONTENT_KEY_FILE"
ENV_KEY_SECRET = "ARSF_CONTENT_KEY_SECRET"
ENV_KEY_LABEL = "ARSF_CONTENT_KEY_LABEL"

SCHEME = "hkdf-sha256/1"
_PURPOSE_SESSION = b"ctrlai/ev/content-evidence/session-key/v1"
_PURPOSE_CHECK = b"ctrlai/ev/content-evidence/key-check/v1"
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
_HEX = re.compile(r"[0-9a-fA-F]+")
MIN_SECRET_BYTES, MAX_SECRET_BYTES = 32, 512
MAX_KEYS = 16
KEY_BYTES = 32
_HASH_LEN = hashlib.sha256().digest_size


class ContentKeyError(ValueError):
    """A key ring that cannot be used. The message never carries key material."""


def hkdf_sha256(ikm: bytes, info: bytes, length: int = KEY_BYTES, salt: bytes = b"") -> bytes:
    """RFC 5869 HKDF with HMAC-SHA256: extract, then expand."""
    if not 0 < length <= 255 * _HASH_LEN:
        raise ValueError("HKDF output length out of range")
    prk = hmac.new(salt or b"\x00" * _HASH_LEN, ikm, hashlib.sha256).digest()
    okm, block, counter = b"", b"", 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        okm += block
        counter += 1
    return okm[:length]


def encode_context(purpose: bytes, *parts: str) -> bytes:
    """`purpose` and every part, each behind its 4-byte big-endian length. Unambiguous."""
    out = len(purpose).to_bytes(4, "big") + purpose
    for part in parts:
        if not isinstance(part, str) or not part:
            raise ValueError("a key derivation context part must be a non-empty string")
        raw = part.encode("utf-8")
        out += len(raw).to_bytes(4, "big") + raw
    return out


def rule_version(taxonomy: Mapping) -> str:
    """What decides WHICH tokens are digested and HOW: a digest made under one rule is not
    comparable under another. The candidate rule and the digest block of
    taxonomy/runtime.json content_evidence, canonically encoded and hashed."""
    block = (taxonomy.get("runtime") or {}).get("content_evidence") or {}
    rule = block.get("candidate_rule") or {}
    digest = block.get("digest") or {}
    picked = {"candidate_rule": {k: rule.get(k) for k in ("shape", "min_length", "strip_trailing", "distinctive")},
              "digest": {k: digest.get(k) for k in ("construction", "bits")}}
    canonical = json.dumps(picked, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return "rule-" + hashlib.sha256(canonical.encode("ascii")).hexdigest()[:16]


class ContentKeyRing:
    """Server secrets by label. Nothing here prints, logs or serialises a secret."""

    __slots__ = ("_secrets", "_ids", "active_label")

    def __init__(self, secrets: Mapping[str, bytes], active: str) -> None:
        if not secrets or len(secrets) > MAX_KEYS:
            raise ContentKeyError(f"a content key ring holds 1..{MAX_KEYS} keys")
        checked: dict[str, bytes] = {}
        for label, secret in secrets.items():
            if not isinstance(label, str) or not _LABEL.fullmatch(label):
                raise ContentKeyError("a content key label must match [A-Za-z0-9][A-Za-z0-9._-]{0,31}")
            if not isinstance(secret, (bytes, bytearray)) or not MIN_SECRET_BYTES <= len(secret) <= MAX_SECRET_BYTES:
                raise ContentKeyError(f"content key '{label}' must be {MIN_SECRET_BYTES}..{MAX_SECRET_BYTES} bytes")
            if len(set(secret)) < 8:
                raise ContentKeyError(f"content key '{label}' is not random key material")
            checked[label] = bytes(secret)
        if active not in checked:
            raise ContentKeyError("the active content key label is not in the key ring")
        if len({bytes(s) for s in checked.values()}) != len(checked):
            raise ContentKeyError("two content key labels hold the same secret")
        self._secrets = checked
        self.active_label = active
        self._ids = {label: f"{label}:{hkdf_sha256(secret, _PURPOSE_CHECK, 8).hex()}"
                     for label, secret in checked.items()}

    def __repr__(self) -> str:  # never the secrets
        return f"ContentKeyRing(active={self.active_id!r}, keys={sorted(self._ids.values())!r})"

    def __reduce__(self):
        raise TypeError("a ContentKeyRing is not serialisable")

    @property
    def active_id(self) -> str:
        return self._ids[self.active_label]

    @property
    def key_ids(self) -> list[str]:
        return sorted(self._ids.values())

    def knows(self, key_id: str) -> bool:
        return key_id in self._ids.values()

    def descriptor(self, taxonomy: Mapping) -> dict:
        """What a NEW session records: scheme, the active key id, the rule version."""
        return {"scheme": SCHEME, "key_id": self.active_id, "rule": rule_version(taxonomy)}

    def session_key(self, descriptor: Mapping, session_owner_key: str, generation: str) -> bytes:
        """The key of one session generation under the key its descriptor names.

        Raises ContentKeyError when the descriptor names a scheme or key this ring does not hold:
        the caller must refuse the session, never run it without the key.
        """
        if not isinstance(descriptor, Mapping) or set(descriptor) != {"scheme", "key_id", "rule"}:
            raise ContentKeyError("malformed content-evidence descriptor")
        if descriptor["scheme"] != SCHEME:
            raise ContentKeyError("the session was written under another content key scheme")
        label = next((l for l, i in self._ids.items() if i == descriptor["key_id"]), None)
        if label is None:
            raise ContentKeyError("the session was written under a content key this server does not hold")
        if not isinstance(descriptor["rule"], str) or not descriptor["rule"]:
            raise ContentKeyError("malformed content-evidence descriptor")
        info = encode_context(_PURPOSE_SESSION, session_owner_key, generation, descriptor["rule"])
        return hkdf_sha256(self._secrets[label], info, KEY_BYTES)


def _secret_from_hex(text, label: str) -> bytes:
    if not isinstance(text, str):
        raise ContentKeyError(f"content key '{label}' must be a hex string")
    text = text.strip()
    if len(text) % 2 or not _HEX.fullmatch(text or "x"):
        raise ContentKeyError(f"content key '{label}' must be hex digits (an even number of them)")
    return bytes.fromhex(text)


def keyring_from_environment(environ: Mapping[str, str] | None = None) -> ContentKeyRing | None:
    """The configured key ring, or None when none is configured. Errors never echo a value."""
    env = os.environ if environ is None else environ
    path = (env.get(ENV_KEY_FILE) or "").strip()
    single = (env.get(ENV_KEY_SECRET) or "").strip()
    if path and single:
        raise ContentKeyError(f"set {ENV_KEY_FILE} or {ENV_KEY_SECRET}, not both")
    if single:
        label = (env.get(ENV_KEY_LABEL) or "default").strip()
        return ContentKeyRing({label: _secret_from_hex(single, label)}, label)
    if not path:
        return None
    file = Path(path)
    if not file.is_file():
        raise ContentKeyError(f"{ENV_KEY_FILE} not found")
    if os.name == "posix" and stat.S_IMODE(file.stat().st_mode) & 0o077:
        raise ContentKeyError(f"{ENV_KEY_FILE} must not be readable by group or others (chmod 600)")
    try:
        document = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ContentKeyError(f"{ENV_KEY_FILE} is not a readable JSON document") from None
    if (not isinstance(document, dict) or set(document) != {"active", "keys"}
            or not isinstance(document["keys"], dict) or not isinstance(document["active"], str)):
        raise ContentKeyError(f'{ENV_KEY_FILE} must be {{"active": "<label>", "keys": {{"<label>": "<hex>"}}}}')
    return ContentKeyRing({label: _secret_from_hex(value, label) if isinstance(label, str) else b""
                           for label, value in document["keys"].items()}, document["active"])
