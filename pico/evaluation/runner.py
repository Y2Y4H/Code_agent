"""Minimal end-to-end evaluation runner for Pico."""

import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from ..run_store import RunStore
from ..runtime import Pico
from ..session_store import SessionStore
from ..workspace import WorkspaceContext
from .graders import CommandGrader
from .schema import EVAL_SCHEMA_VERSION, EvalResult, EvalTask, EvalTrial, utc_now
from .tracing import TraceWriter


def _git_head(cwd):
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return result.stdout.strip()
    except Exception:
        return ""


def _safe_name(value):
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value).strip())
    return text.strip("-") or "default"


def _copy_fixture(source, destination):
    source = Path(source).resolve()
    destination = Path(destination).resolve()

    if not source.is_dir():
        raise FileNotFoundError(f"fixture repo does not exist: {source}")

    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns(
            ".git",
            ".pico",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
        ),
    )
    return destination


# PICO_EVAL_WORKSPACE_ISOLATION_V1
def _tree_fingerprint(root):
    root = Path(root).resolve()
    ignored_names = {
        ".git",
        ".pico",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
    }

    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        if not path.is_file():
            continue

        relative = path.relative_to(root)
        if any(part in ignored_names for part in relative.parts):
            continue

        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")

    return digest.hexdigest()


def _git(workspace, args):
    workspace = Path(workspace).resolve()
    completed = subprocess.run(
        ["git", *args],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    if completed.returncode != 0:
        detail = (
            completed.stderr.strip()
            or completed.stdout.strip()
            or "unknown git error"
        )
        raise RuntimeError(
            "evaluation git command failed: "
            f"git {' '.join(args)}: {detail}"
        )

    return completed.stdout.strip()


def _initialize_eval_git_repo(workspace):
    workspace = Path(workspace).resolve()

    _git(workspace, ["init", "-q"])
    _git(workspace, ["config", "user.name", "Pico Eval"])
    _git(
        workspace,
        ["config", "user.email", "pico-eval@local.invalid"],
    )
    _git(workspace, ["config", "commit.gpgsign", "false"])
    _git(workspace, ["config", "core.autocrlf", "false"])
    _git(workspace, ["add", "-f", "-A"])
    _git(
        workspace,
        [
            "commit",
            "--allow-empty",
            "--no-gpg-sign",
            "-qm",
            "eval baseline",
        ],
    )

    return workspace


def _build_isolated_workspace(workspace_dir):
    expected_root = Path(workspace_dir).resolve()

    workspace = WorkspaceContext.build(
        expected_root,
        repo_root_override=expected_root,
    )

    actual_root = Path(workspace.repo_root).resolve()
    if actual_root != expected_root:
        raise RuntimeError(
            "evaluation workspace isolation failed: "
            f"expected repo_root={expected_root}, "
            f"got repo_root={actual_root}"
        )

    git_root = Path(
        _git(
            expected_root,
            ["rev-parse", "--show-toplevel"],
        )
    ).resolve()

    if git_root != expected_root:
        raise RuntimeError(
            "evaluation Git isolation failed: "
            f"expected git_root={expected_root}, "
            f"got git_root={git_root}"
        )

    return workspace



def _load_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _native_trace_metrics(path):
    metrics = {
        "input_tokens": 0,
        "output_tokens": 0,
        "tool_calls": 0,
        "model_calls": 0,
        "duration_ms": 0,
    }
    path = Path(path)
    if not path.exists():
        return metrics

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        event_name = str(event.get("event", ""))
        if event_name == "model_requested":
            metrics["model_calls"] += 1
        elif event_name == "tool_executed":
            metrics["tool_calls"] += 1
        elif event_name == "model_parsed":
            completion = dict(event.get("completion_metadata") or {})
            metrics["input_tokens"] += int(completion.get("input_tokens", 0) or 0)
            metrics["output_tokens"] += int(completion.get("output_tokens", 0) or 0)
        elif event_name == "run_finished":
            metrics["duration_ms"] = int(event.get("run_duration_ms", 0) or 0)
    return metrics


class EvalRunner:
    """Run a reproducible EvalTask in an isolated workspace copy.

    ``model_client_factory`` is called once per trial, preventing provider/client
    state from leaking across repeated trials.
    """

    def __init__(
        self,
        model_client_factory,
        output_root,
        *,
        approval_policy="auto",
        feature_flags=None,
        allowed_tools=None,
        strict_model_output=False,
        overwrite=False,
    ):
        if not callable(model_client_factory):
            raise TypeError("model_client_factory must be callable")
        self.model_client_factory = model_client_factory
        self.output_root = Path(output_root).resolve()
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.approval_policy = approval_policy
        self.feature_flags = dict(feature_flags or {})
        self.allowed_tools = tuple(allowed_tools or ())
        self.strict_model_output = bool(strict_model_output)
        self.overwrite = bool(overwrite)

    def run(self, task, *, trial_index=1, variant="default"):
        if not isinstance(task, EvalTask):
            raise TypeError("EvalRunner.run expects an EvalTask")
        trial_index = int(trial_index)
        if trial_index < 1:
            raise ValueError("trial_index must be >= 1")

        fixture_repo = Path(task.fixture_repo).resolve()
        fixture_fingerprint_before = _tree_fingerprint(fixture_repo)

        trial_id = f"{_safe_name(task.task_id)}--{_safe_name(variant)}--trial-{trial_index:03d}"
        trial_dir = self.output_root / trial_id
        if trial_dir.exists():
            if not self.overwrite:
                raise FileExistsError(
                    f"trial directory already exists: {trial_dir}; pass overwrite=True to replace it"
                )
            shutil.rmtree(trial_dir)
        trial_dir.mkdir(parents=True)

        workspace_dir = trial_dir / "workspace"
        _copy_fixture(fixture_repo, workspace_dir)
        _initialize_eval_git_repo(workspace_dir)

        # Keep evaluator artifacts outside the evaluated repo so the harness does
        # not become a source of workspace mutations.
        state_root = trial_dir / "pico_state"
        run_store = RunStore(state_root / "runs")
        session_store = SessionStore(state_root / "sessions")

        model_client = self.model_client_factory(task, trial_index, variant)
        model_name = getattr(model_client, "model", type(model_client).__name__)
        trial = EvalTrial(
            trial_id=trial_id,
            task_id=task.task_id,
            suite=task.suite,
            trial_index=trial_index,
            variant=str(variant),
            model=str(model_name),
            pico_git_commit=_git_head(Path(__file__).resolve().parents[2]),
            started_at=utc_now(),
            workspace_path=str(workspace_dir),
        )
        trace = TraceWriter(trial_dir / "eval_trace.jsonl", trial)
        trace.write(
            "eval.trial_started",
            {
                "fixture_repo": str(fixture_repo),
                "workspace": str(workspace_dir),
                "grader_count": len(task.grader_commands),
            },
        )

        runner_started = time.monotonic()
        runner_error = ""
        final_answer = ""
        native_run_id = ""
        native_trace_path = ""
        agent_status = ""
        stop_reason = ""

        try:
            workspace = _build_isolated_workspace(workspace_dir)
            effective_allowed_tools = task.allowed_tools or self.allowed_tools or None
            agent = Pico(
                model_client=model_client,
                workspace=workspace,
                session_store=session_store,
                run_store=run_store,
                approval_policy=self.approval_policy,
                max_steps=task.max_steps,
                max_new_tokens=task.max_new_tokens,
                context_window_tokens=task.context_window_tokens,
                feature_flags=self.feature_flags,
                allowed_tools=effective_allowed_tools,
                strict_model_output=self.strict_model_output,
            )

            expected_root = workspace_dir.resolve()
            actual_agent_root = Path(agent.root).resolve()
            if actual_agent_root != expected_root:
                raise RuntimeError(
                    "Pico root escaped evaluation workspace: "
                    f"expected={expected_root}, actual={actual_agent_root}"
                )

            trace.write(
                "eval.agent_started",
                {
                    "max_steps": task.max_steps,
                    "context_window_tokens": task.context_window_tokens,
                    "allowed_tools": list(effective_allowed_tools or ()),
                    "trial_workspace": str(workspace_dir.resolve()),
                    "workspace_repo_root": str(Path(workspace.repo_root).resolve()),
                    "agent_root": str(Path(agent.root).resolve()),
                },
            )
            final_answer = agent.ask(task.prompt)

            refreshed_root = Path(agent.workspace.repo_root).resolve()
            if refreshed_root != expected_root:
                raise RuntimeError(
                    "Pico workspace metadata escaped evaluation workspace "
                    "after runtime refresh: "
                    f"expected={expected_root}, actual={refreshed_root}"
                )

            task_state = agent.current_task_state
            if task_state is not None:
                native_run_id = task_state.run_id
                native_trace_path = str(run_store.trace_path(task_state))
                report = _load_json(run_store.report_path(task_state), default={}) or {}
                agent_status = str(report.get("status", task_state.status))
                stop_reason = str(report.get("stop_reason", task_state.stop_reason))
            trace.write(
                "eval.agent_finished",
                {
                    "run_id": native_run_id,
                    "native_trace_path": native_trace_path,
                    "agent_status": agent_status,
                    "stop_reason": stop_reason,
                },
            )
        except Exception as exc:
            runner_error = f"{type(exc).__name__}: {exc}"
            trace.write("eval.agent_failed", {"error": runner_error})

        grader = CommandGrader(task.grader_commands)
        trace.write("eval.grader_started")
        grader_results = grader.grade(workspace_dir)
        outcome_passed = all(item.passed for item in grader_results)
        trace.write(
            "eval.grader_finished",
            {
                "outcome_passed": outcome_passed,
                "graders": [
                    {
                        "name": item.name,
                        "passed": item.passed,
                        "exit_code": item.exit_code,
                        "duration_ms": item.duration_ms,
                    }
                    for item in grader_results
                ],
            },
        )

        fixture_fingerprint_after = _tree_fingerprint(fixture_repo)
        if fixture_fingerprint_after != fixture_fingerprint_before:
            mutation_error = (
                "evaluation fixture mutated during trial: "
                f"before={fixture_fingerprint_before}, "
                f"after={fixture_fingerprint_after}"
            )
            runner_error = (
                f"{runner_error}; {mutation_error}"
                if runner_error
                else mutation_error
            )
            trace.write(
                "eval.fixture_mutated",
                {
                    "before": fixture_fingerprint_before,
                    "after": fixture_fingerprint_after,
                    "fixture_repo": str(fixture_repo),
                },
            )

        native_metrics = _native_trace_metrics(native_trace_path) if native_trace_path else {
            "input_tokens": 0,
            "output_tokens": 0,
            "tool_calls": 0,
            "model_calls": 0,
            "duration_ms": 0,
        }
        duration_ms = int((time.monotonic() - runner_started) * 1000)
        result = EvalResult(
            schema_version=EVAL_SCHEMA_VERSION,
            trial=trial,
            passed=bool(outcome_passed and not runner_error),
            outcome_passed=bool(outcome_passed),
            runner_succeeded=not bool(runner_error),
            agent_status=agent_status,
            stop_reason=stop_reason,
            final_answer=str(final_answer),
            input_tokens=int(native_metrics["input_tokens"]),
            output_tokens=int(native_metrics["output_tokens"]),
            tool_calls=int(native_metrics["tool_calls"]),
            model_calls=int(native_metrics["model_calls"]),
            duration_ms=duration_ms,
            native_run_id=native_run_id,
            native_trace_path=native_trace_path,
            eval_trace_path=str(trace.path),
            grader_results=grader_results,
            error=runner_error,
        )
        result_path = result.write_json(trial_dir / "result.json")
        trace.write(
            "eval.trial_finished",
            {
                "passed": result.passed,
                "outcome_passed": result.outcome_passed,
                "runner_succeeded": result.runner_succeeded,
                "result_path": str(result_path),
                "duration_ms": duration_ms,
            },
        )
        return result
