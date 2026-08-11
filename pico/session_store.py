"""Session JSON persistence."""

import json
from pathlib import Path


class SessionStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, session_id):
        return self.root / f"{session_id}.json"

    def save(self, session):
        path = self.path(session["id"])
        path.write_text(json.dumps(session, indent=2), encoding="utf-8")
        return path

    def load(self, session_id):
        return json.loads(self.path(session_id).read_text(encoding="utf-8"))

    def latest(self):
        # Some filesystems expose coarse mtimes. Use nanoseconds and a stable
        # filename tie-breaker so two immediate saves still select the later ID.
        files = sorted(
            self.root.glob("*.json"),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
        return files[-1].stem if files else None
