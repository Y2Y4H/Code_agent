import pytest
from picoplugins import Catalog, resolve

def handler():
    return "ok"

def test_canonical_name_is_normalized():
    catalog = Catalog()
    catalog.register("Data Exporter", handler)
    assert resolve(catalog, " data_exporter ") is handler

def test_alias_resolves_to_display_name_with_spaces():
    catalog = Catalog()
    catalog.register("Data Exporter", handler, aliases=("export",))
    assert resolve(catalog, "EXPORT") is handler

def test_alias_with_spacing_variation_resolves():
    catalog = Catalog()
    catalog.register("JSON Export", handler, aliases=("Quick Export",))
    assert resolve(catalog, "quick_export") is handler

def test_unknown_plugin_raises_lookup_error():
    catalog = Catalog()
    with pytest.raises(LookupError):
        resolve(catalog, "missing")
