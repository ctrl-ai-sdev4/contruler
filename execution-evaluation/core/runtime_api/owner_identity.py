"""Validated owner context; never inferred from MCP name, IP or session ID."""
import json

FIELDS = ("company_id", "user_id", "device_id")

def validate_identity(value):
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        raise ValueError("identity requires company_id, user_id and device_id")
    for name in FIELDS:
        text = value[name]
        if (not isinstance(text, str) or not 1 <= len(text) <= 128
                or text != text.strip() or any(ord(c) < 32 for c in text)):
            raise ValueError("invalid identity field: " + name)
        text.encode("utf-8")
    return {name: value[name] for name in FIELDS}

def session_key(session_id, identity=None):
    if identity is None:
        return session_id
    owner = validate_identity(identity)
    return "owner:" + json.dumps([*[owner[k] for k in FIELDS], session_id],
                                ensure_ascii=True, separators=(",", ":"))
