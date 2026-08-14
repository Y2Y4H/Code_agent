from __future__ import annotations

from copy import deepcopy
from .defaults import DEFAULTS

def load_settings(overrides: dict | None = None) -> dict:
    settings = deepcopy(DEFAULTS)
    if overrides:
        settings.update(overrides)
    return settings
