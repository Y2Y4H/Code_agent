def render_fields(fields: dict[str, str]) -> str:
    return " ".join(f"{key}={value}" for key, value in sorted(fields.items()))
