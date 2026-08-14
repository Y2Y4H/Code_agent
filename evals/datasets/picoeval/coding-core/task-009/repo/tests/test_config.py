from pathlib import Path
from minisvc import load_config

def test_shipped_service_config_loads():
    path = Path(__file__).parents[1] / "service.ini"
    assert load_config(path) == {"host": "0.0.0.0", "port": 9000}

def test_current_service_section_uses_defaults_for_missing_values(tmp_path):
    path = tmp_path / "service.ini"
    path.write_text("[service]\nport = 7000\n")
    assert load_config(path) == {"host": "127.0.0.1", "port": 7000}

def test_legacy_app_section_remains_supported(tmp_path):
    path = tmp_path / "legacy.ini"
    path.write_text("[app]\nhost = 10.0.0.5\nport = 7777\n")
    assert load_config(path) == {"host": "10.0.0.5", "port": 7777}
