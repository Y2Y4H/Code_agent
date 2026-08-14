"""Typed contracts for the minimal Pico evaluation harness.

Phase 1 deliberately keeps the schema small:
Task -> Trial -> GraderResult -> EvalResult.

The runtime already owns model/tool/context/checkpoint events.  The evaluation
layer only describes reproducible experiments and their outcomes.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Mapping

EVAL_SCHEMA_VERSION = "eval-v1"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def _string_tuple(value):
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in value)


@dataclass(frozen=True)
class CommandSpec:
    """A deterministic command grader invocation.

    ``argv`` is stored as an argument vector instead of a shell string so Eval
    tasks do not silently acquire shell parsing/injection semantics.
    """

    argv: tuple[str, ...]
    timeout_seconds: int = 60
    expected_exit_code: int = 0
    name: str = ""

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, Mapping):
            raise ValueError("grader command must be an object")
        argv = _string_tuple(data.get("argv"))
        if not argv:
            raise ValueError("grader command argv must be non-empty")
        timeout_seconds = int(data.get("timeout_seconds", 60))
        if timeout_seconds < 1:
            raise ValueError("grader timeout_seconds must be positive")
        return cls(
            argv=argv,
            timeout_seconds=timeout_seconds,
            expected_exit_code=int(data.get("expected_exit_code", 0)),
            name=str(data.get("name", "")).strip(),
        )

    def to_dict(self):
        return {
            "argv": list(self.argv),
            "timeout_seconds": self.timeout_seconds,
            "expected_exit_code": self.expected_exit_code,
            "name": self.name,
        }


@dataclass(frozen=True)
class EvalTask:
    task_id: str
    suite: str
    prompt: str
    fixture_repo: str
    grader_commands: tuple[CommandSpec, ...]
    max_steps: int = 12
    context_window_tokens: int = 32000
    max_new_tokens: int = 512
    allowed_tools: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, Mapping):
            raise ValueError("eval task must be an object")
        required = ("task_id", "suite", "prompt", "fixture_repo", "grader_commands")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"eval task missing required fields: {', '.join(missing)}")

        task_id = str(data["task_id"]).strip()
        suite = str(data["suite"]).strip()
        prompt = str(data["prompt"]).strip()
        fixture_repo = str(data["fixture_repo"]).strip()
        if not task_id or not suite or not prompt or not fixture_repo:
            raise ValueError("task_id, suite, prompt and fixture_repo must be non-empty")

        commands = tuple(CommandSpec.from_dict(item) for item in data["grader_commands"])
        if not commands:
            raise ValueError("eval task must define at least one grader command")

        max_steps = int(data.get("max_steps", 12))
        context_window_tokens = int(data.get("context_window_tokens", 32000))
        max_new_tokens = int(data.get("max_new_tokens", 512))
        if max_steps < 1 or context_window_tokens < 1 or max_new_tokens < 1:
            raise ValueError("max_steps/context_window_tokens/max_new_tokens must be positive")

        return cls(
            task_id=task_id,
            suite=suite,
            prompt=prompt,
            fixture_repo=fixture_repo,
            grader_commands=commands,
            max_steps=max_steps,
            context_window_tokens=context_window_tokens,
            max_new_tokens=max_new_tokens,
            allowed_tools=_string_tuple(data.get("allowed_tools")),
            metadata=dict(data.get("metadata") or {}),
        )

    @classmethod
    def from_json(cls, path):
        path = Path(path).resolve()
        data = json.loads(path.read_text(encoding="utf-8"))
        version = str(data.get("schema_version", EVAL_SCHEMA_VERSION))
        if version != EVAL_SCHEMA_VERSION:
            raise ValueError(f"unsupported eval schema_version: {version}")
        fixture_repo = Path(str(data.get("fixture_repo", "")))
        if fixture_repo and not fixture_repo.is_absolute():
            data["fixture_repo"] = str((path.parent / fixture_repo).resolve())
        return cls.from_dict(data)

    def to_dict(self):
        return {
            "schema_version": EVAL_SCHEMA_VERSION,
            "task_id": self.task_id,
            "suite": self.suite,
            "prompt": self.prompt,
            "fixture_repo": self.fixture_repo,
            "grader_commands": [item.to_dict() for item in self.grader_commands],
            "max_steps": self.max_steps,
            "context_window_tokens": self.context_window_tokens,
            "max_new_tokens": self.max_new_tokens,
            "allowed_tools": list(self.allowed_tools),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class EvalTrial:
    trial_id: str
    task_id: str
    suite: str
    trial_index: int
    variant: str
    model: str
    pico_git_commit: str
    started_at: str
    workspace_path: str

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class GraderResult:
    name: str
    passed: bool
    argv: tuple[str, ...]
    exit_code: int | None
    expected_exit_code: int
    duration_ms: int
    stdout: str = ""
    stderr: str = ""
    error: str = ""

    def to_dict(self):
        data = asdict(self)
        data["argv"] = list(self.argv)
        return data


@dataclass(frozen=True)
class EvalResult:
    schema_version: str
    trial: EvalTrial
    passed: bool
    outcome_passed: bool
    runner_succeeded: bool
    agent_status: str
    stop_reason: str
    final_answer: str
    input_tokens: int
    output_tokens: int
    tool_calls: int
    model_calls: int
    duration_ms: int
    native_run_id: str
    native_trace_path: str
    eval_trace_path: str
    grader_results: tuple[GraderResult, ...]
    error: str = ""

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "trial": self.trial.to_dict(),
            "passed": self.passed,
            "outcome_passed": self.outcome_passed,
            "runner_succeeded": self.runner_succeeded,
            "agent_status": self.agent_status,
            "stop_reason": self.stop_reason,
            "final_answer": self.final_answer,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "tool_calls": self.tool_calls,
            "model_calls": self.model_calls,
            "duration_ms": self.duration_ms,
            "native_run_id": self.native_run_id,
            "native_trace_path": self.native_trace_path,
            "eval_trace_path": self.eval_trace_path,
            "grader_results": [item.to_dict() for item in self.grader_results],
            "error": self.error,
        }

    def write_json(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return path
