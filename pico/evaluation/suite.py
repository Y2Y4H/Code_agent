"""Dataset discovery and repeated-trial suite execution for Pico evaluations."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Iterable

from .graders import CommandGrader
from .schema import EvalTask, utc_now


IGNORED_FIXTURE_PARTS = {
    ".git",
    ".pico",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _tree_fingerprint(root: Path) -> str:
    root = Path(root).resolve()
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part in IGNORED_FIXTURE_PARTS for part in relative.parts):
            continue
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


@dataclass(frozen=True)
class SuiteTask:
    task: EvalTask
    source_path: str
    task_sha256: str
    fixture_sha256: str

    def to_dict(self):
        return {
            "task_id": self.task.task_id,
            "suite": self.task.suite,
            "source_path": self.source_path,
            "task_sha256": self.task_sha256,
            "fixture_sha256": self.fixture_sha256,
            "metadata": dict(self.task.metadata),
        }


@dataclass(frozen=True)
class EvalSuite:
    suite_id: str
    dataset_root: str
    tasks: tuple[SuiteTask, ...]

    @classmethod
    def discover(cls, dataset_root, *, suite_id=""):
        dataset_root = Path(dataset_root).resolve()
        if not dataset_root.is_dir():
            raise FileNotFoundError(f"evaluation dataset does not exist: {dataset_root}")

        task_paths = sorted(dataset_root.rglob("task.json"))
        if not task_paths:
            raise FileNotFoundError(f"no task.json files found below: {dataset_root}")

        seen_ids = set()
        tasks = []
        for task_path in task_paths:
            task = EvalTask.from_json(task_path)
            if task.task_id in seen_ids:
                raise ValueError(f"duplicate eval task_id: {task.task_id}")
            seen_ids.add(task.task_id)

            fixture = Path(task.fixture_repo).resolve()
            if not fixture.is_dir():
                raise FileNotFoundError(
                    f"fixture repo for {task.task_id} does not exist: {fixture}"
                )
            tasks.append(
                SuiteTask(
                    task=task,
                    source_path=str(task_path),
                    task_sha256=_sha256_file(task_path),
                    fixture_sha256=_tree_fingerprint(fixture),
                )
            )

        resolved_suite_id = str(suite_id or dataset_root.name or "eval-suite")
        return cls(
            suite_id=resolved_suite_id,
            dataset_root=str(dataset_root),
            tasks=tuple(tasks),
        )

    def select(self, *, task_ids: Iterable[str] = (), limit: int = 0):
        requested = {str(item) for item in task_ids if str(item).strip()}
        selected = [item for item in self.tasks if not requested or item.task.task_id in requested]

        missing = requested.difference(item.task.task_id for item in selected)
        if missing:
            raise ValueError(f"unknown task ids: {', '.join(sorted(missing))}")

        if limit:
            selected = selected[: int(limit)]

        return EvalSuite(
            suite_id=self.suite_id,
            dataset_root=self.dataset_root,
            tasks=tuple(selected),
        )

    def manifest(self):
        return {
            "suite_id": self.suite_id,
            "dataset_root": self.dataset_root,
            "task_count": len(self.tasks),
            "tasks": [item.to_dict() for item in self.tasks],
        }


@dataclass(frozen=True)
class PreflightTaskResult:
    task_id: str
    valid: bool
    baseline_passed: bool
    fixture_immutable: bool
    grader_results: tuple[dict, ...]
    error: str = ""

    def to_dict(self):
        return {
            "task_id": self.task_id,
            "valid": self.valid,
            "baseline_passed": self.baseline_passed,
            "fixture_immutable": self.fixture_immutable,
            "grader_results": list(self.grader_results),
            "error": self.error,
        }


def audit_baseline(suite: EvalSuite):
    """Verify every source fixture is a deterministic failing baseline.

    The audit never mutates the fixture.  A task is valid when graders execute
    without harness errors, the source fixture remains byte-identical, and the
    combined deterministic grader does *not* already pass.
    """

    results = []
    for item in suite.tasks:
        task = item.task
        fixture = Path(task.fixture_repo).resolve()
        before = _tree_fingerprint(fixture)
        error = ""
        grader_results = ()
        try:
            grader_results = CommandGrader(task.grader_commands).grade(fixture)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        after = _tree_fingerprint(fixture)

        grader_error = any(result.error for result in grader_results)
        baseline_passed = bool(grader_results) and all(result.passed for result in grader_results)
        immutable = before == after
        valid = bool(grader_results) and not error and not grader_error and not baseline_passed and immutable
        results.append(
            PreflightTaskResult(
                task_id=task.task_id,
                valid=valid,
                baseline_passed=baseline_passed,
                fixture_immutable=immutable,
                grader_results=tuple(result.to_dict() for result in grader_results),
                error=error,
            )
        )
    return tuple(results)


class EvalSuiteRunner:
    """Run repeated independent trials while supporting safe resume."""

    def __init__(self, eval_runner, experiment_dir):
        self.eval_runner = eval_runner
        self.experiment_dir = Path(experiment_dir).resolve()
        self.experiment_dir.mkdir(parents=True, exist_ok=True)
        self.trials_dir = self.experiment_dir / "trials"
        self.trials_dir.mkdir(parents=True, exist_ok=True)

    def _trial_result_path(self, task_id, variant, trial_index):
        # EvalRunner owns the exact trial-id normalization.  Task IDs and the
        # baseline variant are intentionally constrained to filesystem-safe names
        # by the dataset, so this direct form matches the common path.  For resume
        # robustness we also search by suffix when needed.
        expected = self.trials_dir / f"{task_id}--{variant}--trial-{trial_index:03d}" / "result.json"
        if expected.exists():
            return expected
        candidates = list(self.trials_dir.glob(f"*--{variant}--trial-{trial_index:03d}/result.json"))
        for candidate in candidates:
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except Exception:
                continue
            if str(data.get("trial", {}).get("task_id", "")) == task_id:
                return candidate
        return expected

    def run(
        self,
        suite: EvalSuite,
        *,
        trials_per_task=3,
        variant="baseline",
        resume=True,
        fail_fast=False,
    ):
        trials_per_task = int(trials_per_task)
        if trials_per_task < 1:
            raise ValueError("trials_per_task must be >= 1")

        completed = []
        failures = []
        total = len(suite.tasks) * trials_per_task
        progress_path = self.experiment_dir / "progress.json"

        for item in suite.tasks:
            task = item.task
            for trial_index in range(1, trials_per_task + 1):
                result_path = self._trial_result_path(task.task_id, variant, trial_index)
                if resume and result_path.exists():
                    data = json.loads(result_path.read_text(encoding="utf-8"))
                    completed.append(data)
                    self._write_progress(progress_path, total, completed, failures)
                    continue

                try:
                    result = self.eval_runner.run(
                        task,
                        trial_index=trial_index,
                        variant=variant,
                    )
                    completed.append(result.to_dict())
                except Exception as exc:
                    failure = {
                        "task_id": task.task_id,
                        "trial_index": trial_index,
                        "variant": variant,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                    failures.append(failure)
                    if fail_fast:
                        self._write_progress(progress_path, total, completed, failures)
                        raise
                self._write_progress(progress_path, total, completed, failures)

        self._rewrite_results(completed)
        errors_path = self.experiment_dir / "suite_errors.jsonl"
        with errors_path.open("w", encoding="utf-8") as handle:
            for item in failures:
                handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
        return tuple(completed), tuple(failures)

    def _rewrite_results(self, results):
        result_path = self.experiment_dir / "results.jsonl"
        ordered = sorted(
            results,
            key=lambda item: (
                str(item.get("trial", {}).get("task_id", "")),
                int(item.get("trial", {}).get("trial_index", 0) or 0),
            ),
        )
        with result_path.open("w", encoding="utf-8") as handle:
            for item in ordered:
                handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")

    def _write_progress(self, path, total, completed, failures):
        payload = {
            "updated_at": utc_now(),
            "total_trials": total,
            "completed_trials": len(completed),
            "suite_errors": len(failures),
            "remaining_trials": max(0, total - len(completed) - len(failures)),
        }
        Path(path).write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
