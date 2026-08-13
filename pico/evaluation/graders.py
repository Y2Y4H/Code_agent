"""Deterministic graders for Pico evaluation tasks."""

import subprocess
import sys
import time
from pathlib import Path

from .schema import CommandSpec, GraderResult

MAX_CAPTURE_CHARS = 6000


def _clip(value, limit=MAX_CAPTURE_CHARS):
    value = str(value or "")
    if len(value) <= limit:
        return value
    return value[:limit] + f"\n...[truncated {len(value) - limit} chars]"


def _expand_argv(argv, workspace):
    workspace = str(Path(workspace).resolve())
    result = []
    for item in argv:
        text = str(item)
        text = text.replace("{python}", sys.executable)
        text = text.replace("{workspace}", workspace)
        result.append(text)
    return result


class CommandGrader:
    """Run one or more deterministic commands against the final workspace."""

    def __init__(self, commands):
        self.commands = tuple(commands)
        if not self.commands:
            raise ValueError("CommandGrader requires at least one command")

    def grade(self, workspace):
        workspace = Path(workspace).resolve()
        results = []
        for index, spec in enumerate(self.commands):
            if not isinstance(spec, CommandSpec):
                raise TypeError("CommandGrader expects CommandSpec instances")
            name = spec.name or f"command-{index + 1}"
            argv = _expand_argv(spec.argv, workspace)
            started = time.monotonic()
            try:
                completed = subprocess.run(
                    argv,
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=spec.timeout_seconds,
                    check=False,
                )
                duration_ms = int((time.monotonic() - started) * 1000)
                passed = completed.returncode == spec.expected_exit_code
                results.append(
                    GraderResult(
                        name=name,
                        passed=passed,
                        argv=tuple(argv),
                        exit_code=completed.returncode,
                        expected_exit_code=spec.expected_exit_code,
                        duration_ms=duration_ms,
                        stdout=_clip(completed.stdout or ""),
                        stderr=_clip(completed.stderr or ""),
                    )
                )
            except subprocess.TimeoutExpired as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                results.append(
                    GraderResult(
                        name=name,
                        passed=False,
                        argv=tuple(argv),
                        exit_code=None,
                        expected_exit_code=spec.expected_exit_code,
                        duration_ms=duration_ms,
                        stdout=_clip(exc.stdout or ""),
                        stderr=_clip(exc.stderr or ""),
                        error=f"grader timed out after {spec.timeout_seconds}s",
                    )
                )
            except Exception as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                results.append(
                    GraderResult(
                        name=name,
                        passed=False,
                        argv=tuple(argv),
                        exit_code=None,
                        expected_exit_code=spec.expected_exit_code,
                        duration_ms=duration_ms,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )
        return tuple(results)
