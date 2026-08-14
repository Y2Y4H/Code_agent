import pytest
from picoplugins import Catalog

def a():
    return "a"

def b():
    return "b"

def test_equivalent_aliases_collide_after_normalization():
    catalog = Catalog()
    catalog.register("Alpha", a, aliases=("Quick Export",))
    with pytest.raises(ValueError):
        catalog.register("Beta", b, aliases=("quick_export",))

def test_alias_cannot_shadow_canonical_name():
    catalog = Catalog()
    catalog.register("Alpha Plugin", a)
    with pytest.raises(ValueError):
        catalog.register("Beta Plugin", b, aliases=("alpha_plugin",))
