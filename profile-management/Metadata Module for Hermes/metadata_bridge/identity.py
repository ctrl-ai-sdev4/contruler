"""Owner scope is separate from Tool content and publisher authentication."""
import uuid

FIELDS = ("company_id", "user_id", "device_id")


def validate_identity(value):
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        raise ValueError("identity requires company_id, user_id and device_id")
    for name in FIELDS:
        item = value[name]
        if (not isinstance(item, str) or not 1 <= len(item) <= 128
                or item != item.strip() or any(ord(c) < 32 for c in item)):
            raise ValueError("Invalid identity field: " + name)
    return {name: value[name] for name in FIELDS}


def connection_id(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("source_connection_id must be a UUID string")
    parsed = str(uuid.UUID(value))
    if parsed != value:
        raise ValueError("source_connection_id must be a canonical UUID")
    return parsed
