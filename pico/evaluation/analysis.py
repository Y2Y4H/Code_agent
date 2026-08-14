"""Trace-derived diagnostics for Pico evaluation trials."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import subprocess


_VERIFY_PATTERNS = (
    r"(?:^|\s)pytest(?:\s|$)",
    r"python(?:3)?\s+-m\s+pytest",
    r"python(?:3)?\s+-m\s+unittest",
    r"(?:^|\s)ruff(?:\s|$)",
    r"(?:^|\s)mypy(?:\s|$)",
    r"python(?:3)?\s+-m\s+py_compile",
    r"python(?:3)?\s+-m\s+compileall",
    r"(?:^|\s)npm\s+(?:test|run\s+(?:test|build))",
    r"(?:^|\s)pnpm\s+(?:test|run\s+(?:test|build))",
    r"(?:^|\s)yarn\s+(?:test|build)",
    r"(?:^|\s)cargo\s+(?:test|check)",
    r"(?:^|\s)go\s+test(?:\s|$)",
)

_ISOLATION_ERROR_MARKERS = (
    "evaluation workspace isolation failed",
    "evaluation git isolation failed",
    "pico root escaped evaluation workspace",
    "evaluation fixture mutated during trial",
    "workspace metadata escaped evaluation workspace",
)


@dataclass(frozen=True)
class TrajectoryStep:
    step: int
    tool: str
    args: dict
    status: str
    duration_ms: int
    result_preview: str
    workspace_changed: bool
    affected_paths: tuple[str, ...] = ()

    def to_dict(self):
        data = asdict(self)
        data["affected_paths"] = list(self.affected_paths)
        return data


@dataclass(frozen=True)
class TrialAnalysis:
    trial_id: str
    task_id: str
    trial_index: int
    variant: str
    passed: bool
    outcome_passed: bool
    runner_succeeded: bool
    validity: str
    invalid_reason: str
    agent_status: str
    stop_reason: str
    input_tokens: int
    output_tokens: int
    duration_ms: int
    model_calls: int
    tool_calls: int
    tool_counts: dict
    tool_errors: int
    search_calls: int
    broad_search_calls: int
    read_calls: int
    repeated_file_reads: int
    unique_files_read: int
    patch_calls: int
    shell_calls: int
    workspace_changed: bool
    changed_files: tuple[str, ...]
    verification_calls: int
    successful_verifications: int
    latest_verification_exit_code: int | None
    context_compactions: int
    prompt_over_budget_count: int
    budget_reduction_count: int
    max_prompt_tokens: int
    memory_low_relevance_count: int
    primary_failure: str
    failure_signals: tuple[str, ...]
    evidence: tuple[str, ...]
    grader_failure_summary: str
    result_path: str
    native_trace_path: str
    trajectory: tuple[TrajectoryStep, ...] = field(default_factory=tuple)

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens

    def to_dict(self):
        data = asdict(self)
        data["changed_files"] = list(self.changed_files)
        data["failure_signals"] = list(self.failure_signals)
        data["evidence"] = list(self.evidence)
        data["trajectory"] = [item.to_dict() for item in self.trajectory]
        data["total_tokens"] = self.total_tokens
        return data


def _read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _result_preview(value, limit=260):
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _verification_command(args):
    args = dict(args or {})
    command = str(args.get("command", ""))
    return any(re.search(pattern, command, re.IGNORECASE) for pattern in _VERIFY_PATTERNS)


def _shell_purpose(event):
    purpose = str(event.get("shell_purpose") or "").strip().lower()
    if purpose:
        return purpose
    args = dict(event.get("args") or {})
    return str(args.get("purpose", "")).strip().lower()


def _verification_event(event):
    purpose = _shell_purpose(event)
    if purpose:
        return purpose == "verify"
    return _verification_command(dict(event.get("args") or {}))


def _shell_exit_code(event):
    if not _verification_event(event):
        return None
    if "shell_exit_code" in event and event.get("shell_exit_code") is not None:
        return int(event.get("shell_exit_code"))
    result = str(event.get("result", ""))
    match = re.search(r"(?mi)^exit_code:\s*(-?\d+)\s*$", result)
    if match:
        return int(match.group(1))
    if str(event.get("tool_status", "")) == "ok":
        # Some shell adapters only expose an ok/error status in traces.
        return 0
    return None


def _changed_files(workspace):
    workspace = Path(workspace)
    if not (workspace / ".git").exists():
        return ()
    names = set()
    commands = (
        ["git", "diff", "--name-only", "HEAD"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    )
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if completed.returncode != 0:
            continue
        for line in completed.stdout.splitlines():
            if line.strip():
                names.add(line.strip().replace("\\", "/"))
    return tuple(sorted(names))


def _grader_failure_summary(result):
    summaries = []
    for grader in result.get("grader_results", []):
        if grader.get("passed"):
            continue
        name = str(grader.get("name") or "grader")
        error = str(grader.get("error") or "").strip()
        stderr = _result_preview(grader.get("stderr", ""), 220)
        stdout = _result_preview(grader.get("stdout", ""), 220)
        detail = error or stderr or stdout or f"exit={grader.get('exit_code')}"
        summaries.append(f"{name}: {detail}")
    return " | ".join(summaries)


def analyze_trial(trial_dir):
    trial_dir = Path(trial_dir).resolve()
    result_path = trial_dir / "result.json"
    result = _read_json(result_path)
    if not isinstance(result, dict):
        raise FileNotFoundError(f"missing or invalid EvalResult: {result_path}")

    trial = dict(result.get("trial") or {})
    native_trace_path = Path(str(result.get("native_trace_path") or ""))
    if not native_trace_path.is_absolute():
        native_trace_path = trial_dir / native_trace_path
    native_events = _read_jsonl(native_trace_path)
    eval_events = _read_jsonl(trial_dir / "eval_trace.jsonl")

    tool_events = [event for event in native_events if event.get("event") == "tool_executed"]
    prompt_events = [event for event in native_events if event.get("event") == "prompt_built"]

    tool_counts = Counter(str(event.get("name", "unknown")) for event in tool_events)
    tool_errors = sum(
        1
        for event in tool_events
        if str(event.get("tool_status", "ok")) != "ok" or str(event.get("tool_error_code", ""))
    )

    read_paths = []
    broad_search_calls = 0
    verification_events = []
    trajectory = []
    workspace_changed = False
    for index, event in enumerate(tool_events, start=1):
        name = str(event.get("name", ""))
        args = dict(event.get("args") or {})
        if name == "read_file":
            path = str(args.get("path", "")).strip()
            if path:
                read_paths.append(path.replace("\\", "/"))
        if name == "search" and str(args.get("path", ".")).strip() in {"", "."}:
            broad_search_calls += 1
        if name == "run_shell" and _verification_event(event):
            verification_events.append(event)
        workspace_changed = workspace_changed or bool(event.get("workspace_changed"))
        trajectory.append(
            TrajectoryStep(
                step=index,
                tool=name,
                args=args,
                status=str(event.get("tool_status", "")),
                duration_ms=int(event.get("duration_ms", 0) or 0),
                result_preview=_result_preview(event.get("result", "")),
                workspace_changed=bool(event.get("workspace_changed")),
                affected_paths=tuple(str(item) for item in (event.get("affected_paths") or [])),
            )
        )

    reads = Counter(read_paths)
    repeated_file_reads = sum(max(0, count - 1) for count in reads.values())

    context_compactions = 0
    prompt_over_budget_count = 0
    budget_reduction_count = 0
    max_prompt_tokens = 0
    memory_low_relevance_count = 0
    for event in prompt_events:
        metadata = dict(event.get("prompt_metadata") or {})
        context = dict(metadata.get("context_compaction") or {})
        if context.get("compacted"):
            context_compactions += 1
        if metadata.get("prompt_over_budget"):
            prompt_over_budget_count += 1
        budget_reduction_count += len(metadata.get("budget_reductions") or [])
        max_prompt_tokens = max(max_prompt_tokens, int(metadata.get("prompt_tokens", 0) or 0))
        relevant = dict(metadata.get("relevant_memory") or {})
        for score in relevant.get("selected_scores") or []:
            if not isinstance(score, dict):
                continue
            if (
                float(score.get("bm25", 0) or 0) <= 0
                and int(score.get("overlap", 0) or 0) <= 0
                and float(score.get("tag", 0) or 0) <= 0
            ):
                memory_low_relevance_count += 1

    verification_exit_codes = [_shell_exit_code(event) for event in verification_events]
    successful_verifications = sum(code == 0 for code in verification_exit_codes)
    latest_verification_exit_code = verification_exit_codes[-1] if verification_exit_codes else None

    workspace = Path(str(trial.get("workspace_path") or trial_dir / "workspace"))
    changed_files = _changed_files(workspace)
    workspace_changed = workspace_changed or bool(changed_files)

    error_text = str(result.get("error") or "").lower()
    invalid_reasons = []
    for marker in _ISOLATION_ERROR_MARKERS:
        if marker in error_text:
            invalid_reasons.append(marker)
    for event in eval_events:
        if event.get("event") == "eval.fixture_mutated":
            invalid_reasons.append("fixture_mutated")
    grader_results = list(result.get("grader_results") or [])
    if not grader_results:
        invalid_reasons.append("missing_grader_results")
    if any(str(item.get("error") or "").strip() for item in grader_results):
        invalid_reasons.append("grader_execution_error")

    # If root metadata is available, require all three roots to agree.
    for event in eval_events:
        if event.get("event") != "eval.agent_started":
            continue
        payload = dict(event.get("payload") or {})
        roots = [
            str(payload.get("trial_workspace") or ""),
            str(payload.get("workspace_repo_root") or ""),
            str(payload.get("agent_root") or ""),
        ]
        roots = [str(Path(root).resolve()) for root in roots if root]
        if roots and len(set(roots)) != 1:
            invalid_reasons.append("workspace_root_mismatch")

    validity = "INVALID" if invalid_reasons else "VALID"
    passed = bool(result.get("passed"))
    outcome_passed = bool(result.get("outcome_passed"))
    stop_reason = str(result.get("stop_reason") or "")
    final_stop = "final" in stop_reason.lower() or str(result.get("agent_status", "")) == "completed"

    exploration_calls = tool_counts.get("search", 0) + tool_counts.get("list_files", 0) + tool_counts.get("read_file", 0)
    exploration_ratio = exploration_calls / len(tool_events) if tool_events else 0.0
    patch_calls = tool_counts.get("patch_file", 0)

    signals = []
    evidence = []
    primary = ""

    if validity == "INVALID":
        primary = "EVAL_HARNESS"
        signals.append("EVAL_HARNESS")
        evidence.append("Evaluation validity checks failed: " + ", ".join(sorted(set(invalid_reasons))))
    elif passed:
        primary = "PASS"
    else:
        if stop_reason == "step_limit_reached":
            signals.append("MAX_STEPS")
            evidence.append("Agent exhausted the configured step budget.")
        if (
            stop_reason == "step_limit_reached"
            and not workspace_changed
            and exploration_ratio >= 0.75
            and len(tool_events) >= 4
        ):
            signals.append("INVESTIGATION_LOOP")
            evidence.append(
                f"{exploration_calls}/{len(tool_events)} tool calls were read/list/search and no workspace mutation was observed."
            )
        if tool_errors >= 2 and tool_events and tool_errors / len(tool_events) >= 0.2:
            signals.append("TOOL_EXECUTION_LOOP")
            evidence.append(f"{tool_errors}/{len(tool_events)} tool calls returned errors or non-ok status.")
        if workspace_changed and final_stop and not verification_events:
            signals.extend(["NO_VERIFICATION", "PREMATURE_FINALIZATION"])
            evidence.append("Workspace changed, but no recognizable verification command ran before completion.")
        if verification_events and latest_verification_exit_code not in (None, 0) and final_stop:
            signals.append("IGNORED_NEGATIVE_EVIDENCE")
            evidence.append(
                f"Latest verification exited {latest_verification_exit_code}, yet the run completed/finalized."
            )
        if successful_verifications > 0 and not outcome_passed:
            signals.append("INSUFFICIENT_VERIFICATION")
            evidence.append("Agent-side verification succeeded, but the deterministic evaluation grader still failed.")
        if repeated_file_reads >= 2:
            signals.append("REPEATED_READ")
            evidence.append(f"Detected {repeated_file_reads} redundant read_file calls across previously read paths.")
        if memory_low_relevance_count:
            signals.append("MEMORY_LOW_RELEVANCE")
            evidence.append(
                f"Relevant-memory metadata contained {memory_low_relevance_count} selected candidates with zero lexical/tag overlap."
            )

        if "INVESTIGATION_LOOP" in signals:
            primary = "INVESTIGATION_LOOP"
        elif "IGNORED_NEGATIVE_EVIDENCE" in signals:
            primary = "IGNORED_NEGATIVE_EVIDENCE"
        elif "NO_VERIFICATION" in signals:
            primary = "NO_VERIFICATION"
        elif "INSUFFICIENT_VERIFICATION" in signals:
            primary = "INSUFFICIENT_VERIFICATION"
        elif "TOOL_EXECUTION_LOOP" in signals:
            primary = "TOOL_EXECUTION_LOOP"
        elif "MAX_STEPS" in signals:
            primary = "MAX_STEPS"
        else:
            primary = "MODEL_REASONING_OR_UNCLASSIFIED"
            signals.append(primary)
            evidence.append("Outcome grader failed without a higher-confidence deterministic failure pattern.")

    return TrialAnalysis(
        trial_id=str(trial.get("trial_id") or trial_dir.name),
        task_id=str(trial.get("task_id") or ""),
        trial_index=int(trial.get("trial_index", 0) or 0),
        variant=str(trial.get("variant") or ""),
        passed=passed,
        outcome_passed=outcome_passed,
        runner_succeeded=bool(result.get("runner_succeeded")),
        validity=validity,
        invalid_reason=", ".join(sorted(set(invalid_reasons))),
        agent_status=str(result.get("agent_status") or ""),
        stop_reason=stop_reason,
        input_tokens=int(result.get("input_tokens", 0) or 0),
        output_tokens=int(result.get("output_tokens", 0) or 0),
        duration_ms=int(result.get("duration_ms", 0) or 0),
        model_calls=int(result.get("model_calls", 0) or 0),
        tool_calls=int(result.get("tool_calls", len(tool_events)) or 0),
        tool_counts=dict(tool_counts),
        tool_errors=tool_errors,
        search_calls=tool_counts.get("search", 0),
        broad_search_calls=broad_search_calls,
        read_calls=tool_counts.get("read_file", 0),
        repeated_file_reads=repeated_file_reads,
        unique_files_read=len(reads),
        patch_calls=patch_calls,
        shell_calls=tool_counts.get("run_shell", 0),
        workspace_changed=workspace_changed,
        changed_files=changed_files,
        verification_calls=len(verification_events),
        successful_verifications=successful_verifications,
        latest_verification_exit_code=latest_verification_exit_code,
        context_compactions=context_compactions,
        prompt_over_budget_count=prompt_over_budget_count,
        budget_reduction_count=budget_reduction_count,
        max_prompt_tokens=max_prompt_tokens,
        memory_low_relevance_count=memory_low_relevance_count,
        primary_failure=primary,
        failure_signals=tuple(dict.fromkeys(signals)),
        evidence=tuple(evidence),
        grader_failure_summary=_grader_failure_summary(result),
        result_path=str(result_path),
        native_trace_path=str(native_trace_path),
        trajectory=tuple(trajectory),
    )


def analyze_experiment(experiment_dir):
    experiment_dir = Path(experiment_dir).resolve()
    trials_dir = experiment_dir / "trials"
    if not trials_dir.is_dir():
        raise FileNotFoundError(f"experiment trials directory does not exist: {trials_dir}")
    analyses = []
    for result_path in sorted(trials_dir.glob("*/result.json")):
        analyses.append(analyze_trial(result_path.parent))
    return tuple(analyses)
