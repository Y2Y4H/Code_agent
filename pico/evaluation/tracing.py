"""Trial-level trace writer for the evaluation harness.

Pico already writes a native runtime trace containing prompt/model/tool/checkpoint
events.  This writer intentionally sits one level above it and records evaluator
orchestration: workspace setup, the attached Pico run, grader execution and the
final EvalResult.
"""

import json
from pathlib import Path

from .schema import utc_now


class TraceWriter:
    def __init__(self, path, trial):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.trial = trial

    def write(self, event, payload=None):
        row = {
            "event": str(event),
            "created_at": utc_now(),
            "trial_id": self.trial.trial_id,
            "task_id": self.trial.task_id,
            "variant": self.trial.variant,
            "payload": dict(payload or {}),
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False))
            handle.write("\n")
        return row
