from __future__ import annotations

from configparser import ConfigParser
from pathlib import Path
from .defaults import DEFAULT_HOST, DEFAULT_PORT

def load_config(path: str | Path) -> dict[str, object]:
    parser = ConfigParser()
    parser.read(path)

    section = parser["app"]
    return {
        "host": section.get("host", DEFAULT_HOST),
        "port": section.getint("port", DEFAULT_PORT),
    }
