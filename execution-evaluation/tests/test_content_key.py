"""Content-evidence session keys (runtime_api/content_key.py, 2026-11-30).

The construction is RFC 5869 HKDF-SHA256 over the standard library's HMAC; the RFC's own test
vectors pin it, so nothing here rests on this module's reading of the RFC. The rest pins what the
key ring promises: a session key depends on the WHOLE owner context, the generation and the rule
version, unambiguously encoded; a wrong secret under the right label is detected by the key id;
and no message, repr or serialisation carries a secret.
"""
from __future__ import annotations

import json
import os
import pickle

import pytest

from profiler.loader import default_config
from runtime_api.content_key import (ENV_KEY_FILE, ENV_KEY_LABEL, ENV_KEY_SECRET, SCHEME, ContentKeyError,
                                     ContentKeyRing, encode_context, hkdf_sha256, keyring_from_environment,
                                     rule_version)
from runtime_api.owner_identity import session_key

S1, S2 = bytes(range(32)), bytes(range(1, 33))
H1, H2 = S1.hex(), S2.hex()

RFC5869 = [  # (IKM, salt, info, L, OKM) -- RFC 5869 Appendix A.1, A.2, A.3
    ("0b" * 22, "000102030405060708090a0b0c", "f0f1f2f3f4f5f6f7f8f9", 42,
     "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"),
    ("".join(f"{i:02x}" for i in range(0x00, 0x50)), "".join(f"{i:02x}" for i in range(0x60, 0xb0)),
     "".join(f"{i:02x}" for i in range(0xb0, 0x100)), 82,
     "b11e398dc80327a1c8e7f78c596a49344f012eda2d4efad8a050cc4c19afa97c59045a99cac7827271cb41c65e590e09"
     "da3275600c2f09b8367793a9aca3db71cc30c58179ec3e87c14c01d5c1f3434f1d87"),
    ("0b" * 22, "", "", 42,
     "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d9d201395faa4b61a96c8"),
]


@pytest.mark.parametrize("ikm,salt,info,length,okm", RFC5869, ids=["A.1", "A.2", "A.3 (no salt, no info)"])
def test_hkdf_matches_the_rfc_vectors(ikm, salt, info, length, okm):
    assert hkdf_sha256(bytes.fromhex(ikm), bytes.fromhex(info), length, bytes.fromhex(salt)).hex() == okm


def test_hkdf_agrees_with_a_reviewed_library_when_one_is_installed():
    hkdf = pytest.importorskip("cryptography.hazmat.primitives.kdf.hkdf")
    hashes = pytest.importorskip("cryptography.hazmat.primitives.hashes")
    for info in (b"", b"ctrlai", os.urandom(40)):
        reference = hkdf.HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(S1)
        assert hkdf_sha256(S1, info, 32) == reference


def test_the_context_encoding_is_unambiguous():
    assert encode_context(b"p", "ab", "c") != encode_context(b"p", "a", "bc")
    assert encode_context(b"p", "a", "b") != encode_context(b"pa", "b")
    assert encode_context(b"p", "한글") == b"\x00\x00\x00\x01p\x00\x00\x00\x06" + "한글".encode()
    with pytest.raises(ValueError):
        encode_context(b"p", "")


@pytest.fixture(scope="module")
def taxonomy():
    return default_config().taxonomy


def test_a_session_key_depends_on_owner_generation_rule_and_secret(taxonomy):
    ring = ContentKeyRing({"k1": S1}, "k1")
    d = ring.descriptor(taxonomy)
    assert d == {"scheme": SCHEME, "key_id": ring.active_id, "rule": rule_version(taxonomy)}
    owner = {"company_id": "c1", "user_id": "u1", "device_id": "d1"}
    base = ring.session_key(d, session_key("s1", owner), "gen-1")
    assert len(base) == 32 and base == ring.session_key(dict(d), session_key("s1", owner), "gen-1")
    others = {
        "another session": ring.session_key(d, session_key("s2", owner), "gen-1"),
        "another company, same session id": ring.session_key(d, session_key("s1", {**owner, "company_id": "c2"}), "gen-1"),
        "another user, same session id": ring.session_key(d, session_key("s1", {**owner, "user_id": "u2"}), "gen-1"),
        "another device": ring.session_key(d, session_key("s1", {**owner, "device_id": "d2"}), "gen-1"),
        "another generation": ring.session_key(d, session_key("s1", owner), "gen-2"),
        "another rule version": ring.session_key({**d, "rule": "rule-other"}, session_key("s1", owner), "gen-1"),
        "another secret": ContentKeyRing({"k1": S2}, "k1").session_key(
            {**d, "key_id": ContentKeyRing({"k1": S2}, "k1").active_id}, session_key("s1", owner), "gen-1"),
        # fields that would collide under plain concatenation
        "shifted boundary": ring.session_key(d, session_key("s", {**owner, "device_id": "d1s1"[:3]}), "gen-1"),
    }
    assert len({base, *others.values()}) == len(others) + 1, "every context change gives another key"
    assert base not in (S1, hkdf_sha256(S1, b"", 32))


def test_the_rule_version_follows_the_extraction_rule_only(taxonomy):
    import copy
    changed = copy.deepcopy(taxonomy)
    changed["runtime"]["content_evidence"]["candidate_rule"]["min_length"] = 9
    prose = copy.deepcopy(taxonomy)
    prose["runtime"]["content_evidence"]["what_it_is"] = "another sentence"
    assert rule_version(changed) != rule_version(taxonomy) == rule_version(prose)
    assert rule_version(taxonomy).startswith("rule-")


def test_a_wrong_secret_under_the_right_label_is_detected(taxonomy):
    right, wrong = ContentKeyRing({"k1": S1}, "k1"), ContentKeyRing({"k1": S2}, "k1")
    assert right.active_id != wrong.active_id and right.active_id.startswith("k1:")
    d = right.descriptor(taxonomy)
    assert right.knows(d["key_id"]) and not wrong.knows(d["key_id"])
    with pytest.raises(ContentKeyError, match="does not hold"):
        wrong.session_key(d, "owner", "gen")
    with pytest.raises(ContentKeyError, match="scheme"):
        right.session_key({**d, "scheme": "hkdf-sha256/0"}, "owner", "gen")
    for malformed in (None, {}, {**d, "extra": 1}, {"scheme": SCHEME, "key_id": d["key_id"]}):
        with pytest.raises(ContentKeyError):
            right.session_key(malformed, "owner", "gen")


def test_rotation_keeps_the_old_key_for_its_sessions(taxonomy):
    old = ContentKeyRing({"k1": S1}, "k1")
    rotated = ContentKeyRing({"k1": S1, "k2": S2}, "k2")
    d_old = old.descriptor(taxonomy)
    assert rotated.descriptor(taxonomy)["key_id"] != d_old["key_id"]
    assert rotated.session_key(d_old, "owner", "gen") == old.session_key(d_old, "owner", "gen")
    with pytest.raises(ContentKeyError):
        ContentKeyRing({"k2": S2}, "k2").session_key(d_old, "owner", "gen")


@pytest.mark.parametrize("secrets,active,why", [
    ({}, "k1", "1.."), ({"k1": S1[:31]}, "k1", "32.."), ({"k1": b"\x00" * 32}, "k1", "not random"),
    ({"k1": b"ab" * 16}, "k1", "not random"), ({"k1": S1}, "k2", "active"), ({"bad label!": S1}, "bad label!", "label"),
    ({"k1": S1, "k2": S1}, "k1", "same secret"), ({"k1": "00" * 32}, "k1", "bytes"),
    ({f"k{i}": bytes([i]) + S1[1:] for i in range(17)}, "k0", "1.."),
])
def test_an_unusable_key_ring_is_refused(secrets, active, why):
    with pytest.raises(ContentKeyError, match=why):
        ContentKeyRing(secrets, active)


def test_configuration_forms(tmp_path):
    assert keyring_from_environment({}) is None
    one = keyring_from_environment({ENV_KEY_SECRET: H1})
    assert one.active_id.startswith("default:") and keyring_from_environment({ENV_KEY_SECRET: H1, ENV_KEY_LABEL: "local"}).active_id.startswith("local:")
    file = tmp_path / "keys.json"
    file.write_text(json.dumps({"active": "k2", "keys": {"k1": H1, "k2": H2}}), encoding="utf-8")
    file.chmod(0o600)
    ring = keyring_from_environment({ENV_KEY_FILE: str(file)})
    assert ring.active_id.startswith("k2:") and len(ring.key_ids) == 2
    assert ring.session_key({"scheme": SCHEME, "key_id": one.active_id.replace("default:", "k1:"), "rule": "r"}, "o", "g") == \
        ContentKeyRing({"k1": S1}, "k1").session_key({"scheme": SCHEME, "key_id": ContentKeyRing({"k1": S1}, "k1").active_id, "rule": "r"}, "o", "g")


def _refused(env, match):
    with pytest.raises(ContentKeyError, match=match) as info:
        keyring_from_environment(env)
    return str(info.value)


def test_bad_configuration_is_refused_without_echoing_a_value(tmp_path):
    file = tmp_path / "keys.json"
    file.write_text(json.dumps({"active": "k1", "keys": {"k1": H1}}), encoding="utf-8")
    file.chmod(0o600)
    messages = [
        _refused({ENV_KEY_FILE: str(file), ENV_KEY_SECRET: H1}, "not both"),
        _refused({ENV_KEY_SECRET: H1[:62]}, "32.."),
        _refused({ENV_KEY_SECRET: H1[:-1]}, "hex"),
        _refused({ENV_KEY_SECRET: "zz" * 32}, "hex"),
        _refused({ENV_KEY_SECRET: H1, ENV_KEY_LABEL: "bad label"}, "label"),
        _refused({ENV_KEY_FILE: str(tmp_path / "absent.json")}, "not found"),
    ]
    if os.name == "posix":
        file.chmod(0o644)
        messages.append(_refused({ENV_KEY_FILE: str(file)}, "chmod 600"))
        file.chmod(0o600)
    for content, match in (("not json", "JSON"), (json.dumps({"keys": {"k1": H1}}), "must be"),
                           (json.dumps({"active": "k1", "keys": {"k1": 5}}), "hex"),
                           (json.dumps({"active": "k1", "keys": {"k1": H1}, "x": 1}), "must be")):
        file.write_text(content, encoding="utf-8")
        messages.append(_refused({ENV_KEY_FILE: str(file)}, match))
    for message in messages:
        assert H1 not in message and H1[:62] not in message and "zz" * 8 not in message


def test_a_key_ring_does_not_leak_through_repr_or_serialisation(taxonomy):
    ring = ContentKeyRing({"k1": S1}, "k1")
    derived = ring.session_key(ring.descriptor(taxonomy), "owner", "gen")
    for text in (repr(ring), str(ring), json.dumps(ring.descriptor(taxonomy)), json.dumps(ring.key_ids)):
        assert H1 not in text and derived.hex() not in text and S1.hex()[:16] not in text
    assert not hasattr(ring, "__dict__")
    with pytest.raises(TypeError):
        pickle.dumps(ring)
