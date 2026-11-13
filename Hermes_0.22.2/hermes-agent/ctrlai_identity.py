"""Read the serving Hermes profile's CTRL+AI identity without mutating config."""


def load_ctrlai_identity(config=None):
    if config is None:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly()
    section = config.get("ctrlai", {})
    identity = section.get("identity") if isinstance(section, dict) else None
    fields = ("company_id", "user_id", "device_id")
    if not isinstance(identity, dict) or set(identity) != set(fields):
        raise ValueError("ctrlai.identity requires company_id, user_id and device_id")
    for name in fields:
        value = identity[name]
        if (not isinstance(value, str) or not 1 <= len(value) <= 128
                or value != value.strip() or any(ord(c) < 32 for c in value)):
            raise ValueError("Invalid ctrlai.identity field: " + name)
    return {name: identity[name] for name in fields}
