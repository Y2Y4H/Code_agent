from __future__ import annotations

import tomllib
from pathlib import Path

DEFAULTS = {"debug": False, "timeout": 30}

def _parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"invalid boolean: {value}")

def load_runtime(path: str | Path, environ: dict[str, str] | None = None) -> dict[str, object]:
    environ = {} if environ is None else environ
    with open(path, "rb") as fh:
        data = tomllib.load(fh)

    runtime = {**DEFAULTS, **data.get("runtime", {})}
    runtime["debug"] = _parse_bool(environ.get("APP_DEBUG", "false"))
    runtime["timeout"] = int(environ.get("APP_TIMEOUT", "30"))
    return runtime
