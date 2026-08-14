ALLOWED_KEYS = {"debug", "timeout"}

def unknown_keys(mapping: dict) -> set[str]:
    return set(mapping) - ALLOWED_KEYS
