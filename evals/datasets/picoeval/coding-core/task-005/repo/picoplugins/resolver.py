from __future__ import annotations
from collections.abc import Callable
from .catalog import Catalog
from .names import normalize_name

def resolve(catalog: Catalog, requested: str) -> Callable:
    key = normalize_name(requested)
    canonical = catalog.aliases().get(key, key)
    try:
        return catalog.entries()[canonical]
    except KeyError as exc:
        raise LookupError(f"unknown plugin: {requested}") from exc
