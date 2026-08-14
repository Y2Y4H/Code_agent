#!/usr/bin/env python3
"""Run one Pico Phase-1 evaluation trial end to end.

Pipeline:

    task.json
        -> EvalTask
        -> fresh model client
        -> EvalRunner
        -> isolated workspace
        -> production Pico runtime
        -> native Pico trace
        -> CommandGrader
        -> result.json
        -> experiment.json

The script intentionally does not reimplement AgentLoop, ToolExecutor,
ContextManager, Memory, or Checkpoint. It drives the same Pico runtime used in
normal execution.

Example for DeepSeek via OpenAI-compatible Chat Completions:

    python run_phase1_eval.py ^
      --task evals/datasets/picoeval/coding-core/task-001/task.json ^
      --provider openai ^
      --api-style chat_completions ^
      --variant baseline ^
      --trial-index 1

Recommended .env:

    PICO_PROVIDER=openai
    PICO_OPENAI_API_STYLE=chat_completions
    PICO_OPENAI_API_BASE=https://api.deepseek.com
    PICO_OPENAI_API_KEY=<secret>
    PICO_OPENAI_MODEL=deepseek-v4-pro
    PICO_OPENAI_EXTRA_BODY_JSON={"thinking":{"type":"disabled"}}

API keys are used only to construct the client and are never written into eval
artifacts.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any

from pico.config import load_project_env, provider_env
from pico.evaluation import EvalRunner, EvalTask
from pico.providers.clients import (
    OPENAI_API_STYLE_CHAT_COMPLETIONS,
    OPENAI_API_STYLE_RESPONSES,
    AnthropicCompatibleModelClient,
    OllamaModelClient,
    OpenAICompatibleModelClient,
)


DEFAULT_PROVIDER = "ollama"

DEFAULT_OLLAMA_MODEL = "qwen3.5:4b"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"

DEFAULT_OPENAI_MODEL = "gpt-5.4"
DEFAULT_OPENAI_BASE_URL = "https://www.right.codes/codex/v1"
DEFAULT_OPENAI_API_STYLE = OPENAI_API_STYLE_RESPONSES

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_ANTHROPIC_BASE_URL = "https://www.right.codes/claude/v1"


@dataclass(frozen=True)
class ResolvedModelConfig:
    """Secret-free model configuration saved with each eval trial."""

    provider: str
    model: str
    base_url: str
    api_style: str
    temperature: float | None
    top_p: float | None
    timeout_seconds: int
    extra_body: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "api_style": self.api_style,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "timeout_seconds": self.timeout_seconds,
            "extra_body": self.extra_body,
        }


def _json_object(value: str | None, *, source: str) -> dict[str, Any]:
    text = str(value or "").strip()
    if not text:
        return {}

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{source} must contain a JSON object") from exc

    if not isinstance(parsed, dict):
        raise ValueError(f"{source} must contain a JSON object")

    return parsed


def _normalize_openai_api_style(value: str | None) -> str:
    normalized = (
        str(value or DEFAULT_OPENAI_API_STYLE)
        .strip()
        .lower()
        .replace("-", "_")
    )

    if normalized in {
        "chat",
        "chat_completion",
        "chatcompletions",
        "chat_completions",
    }:
        return OPENAI_API_STYLE_CHAT_COMPLETIONS

    if normalized in {"response", "responses"}:
        return OPENAI_API_STYLE_RESPONSES

    raise ValueError(
        "OpenAI-compatible api_style must be 'responses' or "
        f"'chat_completions', got {value!r}"
    )


def _effective_provider(args: argparse.Namespace) -> str:
    provider = args.provider or provider_env(
        "PICO_PROVIDER",
        default=DEFAULT_PROVIDER,
    )
    provider = str(provider).strip().lower()

    if provider not in {"ollama", "openai", "anthropic"}:
        if provider == "deepseek":
            raise ValueError(
                "DeepSeek is a model vendor, not a Pico runtime client type. "
                "Use --provider openai --api-style chat_completions, or "
                "--provider anthropic with DeepSeek's Anthropic-compatible endpoint."
            )

        raise ValueError(
            f"unsupported provider {provider!r}; "
            "expected ollama, openai or anthropic"
        )

    return provider


def _effective_model(
    args: argparse.Namespace,
    provider: str,
) -> str:
    if args.model:
        return args.model

    if provider == "openai":
        return provider_env(
            "PICO_OPENAI_MODEL",
            ("OPENAI_MODEL",),
            DEFAULT_OPENAI_MODEL,
        )

    if provider == "anthropic":
        return provider_env(
            "PICO_ANTHROPIC_MODEL",
            ("ANTHROPIC_MODEL",),
            DEFAULT_ANTHROPIC_MODEL,
        )

    return provider_env(
        "PICO_OLLAMA_MODEL",
        ("OLLAMA_MODEL",),
        DEFAULT_OLLAMA_MODEL,
    )


def resolve_model_config(
    args: argparse.Namespace,
) -> ResolvedModelConfig:
    """Resolve provider/model settings without reading secret values."""

    provider = _effective_provider(args)
    model = _effective_model(args, provider)
    timeout = int(args.timeout)

    if provider == "openai":
        base_url = args.base_url or provider_env(
            "PICO_OPENAI_API_BASE",
            ("OPENAI_API_BASE",),
            DEFAULT_OPENAI_BASE_URL,
        )

        api_style = _normalize_openai_api_style(
            args.api_style
            or provider_env(
                "PICO_OPENAI_API_STYLE",
                ("OPENAI_API_STYLE",),
                DEFAULT_OPENAI_API_STYLE,
            )
        )

        if args.extra_body_json:
            extra_body = _json_object(
                args.extra_body_json,
                source="--extra-body-json",
            )
        else:
            extra_body = _json_object(
                provider_env(
                    "PICO_OPENAI_EXTRA_BODY_JSON",
                    ("OPENAI_EXTRA_BODY_JSON",),
                    "",
                ),
                source="PICO_OPENAI_EXTRA_BODY_JSON",
            )

        return ResolvedModelConfig(
            provider=provider,
            model=model,
            base_url=str(base_url),
            api_style=api_style,
            temperature=args.temperature,
            top_p=None,
            timeout_seconds=timeout,
            extra_body=extra_body,
        )

    if provider == "anthropic":
        base_url = args.base_url or provider_env(
            "PICO_ANTHROPIC_API_BASE",
            ("ANTHROPIC_API_BASE",),
            DEFAULT_ANTHROPIC_BASE_URL,
        )

        if args.extra_body_json:
            extra_body = _json_object(
                args.extra_body_json,
                source="--extra-body-json",
            )
        else:
            extra_body = _json_object(
                provider_env(
                    "PICO_ANTHROPIC_EXTRA_BODY_JSON",
                    ("ANTHROPIC_EXTRA_BODY_JSON",),
                    "",
                ),
                source="PICO_ANTHROPIC_EXTRA_BODY_JSON",
            )

        return ResolvedModelConfig(
            provider=provider,
            model=model,
            base_url=str(base_url),
            api_style="messages",
            temperature=args.temperature,
            top_p=None,
            timeout_seconds=timeout,
            extra_body=extra_body,
        )

    host = args.host or provider_env(
        "PICO_OLLAMA_HOST",
        ("OLLAMA_HOST",),
        DEFAULT_OLLAMA_HOST,
    )

    return ResolvedModelConfig(
        provider=provider,
        model=model,
        base_url=str(host),
        api_style="ollama-generate",
        temperature=args.temperature,
        top_p=args.top_p,
        timeout_seconds=timeout,
        extra_body={},
    )


def build_model_client(
    config: ResolvedModelConfig,
):
    """Create a fresh Pico model client for one trial."""

    if config.provider == "openai":
        api_key = provider_env(
            "PICO_OPENAI_API_KEY",
            (
                "OPENAI_API_KEY",
                "PICO_RIGHT_CODES_API_KEY",
                "RIGHT_CODES_API_KEY",
            ),
        )

        return OpenAICompatibleModelClient(
            model=config.model,
            base_url=config.base_url,
            api_key=api_key,
            temperature=config.temperature,
            timeout=config.timeout_seconds,
            api_style=config.api_style,
            extra_body=config.extra_body,
        )

    if config.provider == "anthropic":
        api_key = provider_env(
            "PICO_ANTHROPIC_API_KEY",
            (
                "ANTHROPIC_API_KEY",
                "ANTHROPIC_AUTH_TOKEN",
                "PICO_RIGHT_CODES_API_KEY",
                "RIGHT_CODES_API_KEY",
            ),
        )

        return AnthropicCompatibleModelClient(
            model=config.model,
            base_url=config.base_url,
            api_key=api_key,
            temperature=config.temperature,
            timeout=config.timeout_seconds,
            extra_body=config.extra_body,
        )

    return OllamaModelClient(
        model=config.model,
        host=config.base_url,
        temperature=config.temperature,
        top_p=config.top_p,
        timeout=config.timeout_seconds,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run one Pico Phase-1 eval trial: "
            "load task -> build model -> run -> grade -> save."
        )
    )

    # Eval identity.
    parser.add_argument(
        "--task",
        required=True,
        help="Path to an eval-v1 task.json.",
    )
    parser.add_argument(
        "--output-root",
        default="artifacts/evals",
        help="Root directory for trial artifacts.",
    )
    parser.add_argument(
        "--variant",
        default="baseline",
        help="Experiment/A-B variant label stored in EvalTrial.",
    )
    parser.add_argument(
        "--trial-index",
        type=int,
        default=1,
        help="1-based repeated-trial index.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing trial directory with the same identity.",
    )

    # Project .env.
    parser.add_argument(
        "--env-root",
        default=".",
        help=(
            "Directory from which Pico discovers the project .env. "
            "Normally this is the Pico repository root."
        ),
    )

    # Provider-neutral model selection.
    parser.add_argument(
        "--provider",
        choices=("ollama", "openai", "anthropic"),
        help="Pico protocol adapter; defaults to PICO_PROVIDER.",
    )
    parser.add_argument(
        "--model",
        help="Override the provider-specific model.",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.0,
        help="Evaluation sampling temperature; default 0.0.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Per-model-request timeout in seconds.",
    )

    # OpenAI/Anthropic-compatible options.
    parser.add_argument(
        "--base-url",
        help="Override the compatible API base URL.",
    )
    parser.add_argument(
        "--api-style",
        choices=("responses", "chat_completions"),
        help="OpenAI-compatible API style.",
    )
    parser.add_argument(
        "--extra-body-json",
        help="Vendor-specific request extensions as a JSON object.",
    )

    # Ollama.
    parser.add_argument(
        "--host",
        help="Ollama host, e.g. http://127.0.0.1:11434.",
    )
    parser.add_argument(
        "--top-p",
        type=float,
        default=0.95,
        help="Ollama top_p.",
    )

    # Pico runtime.
    parser.add_argument(
        "--approval-policy",
        choices=("ask", "auto", "never"),
        default="auto",
        help=(
            "Pico approval policy. In isolated coding eval fixtures, "
            "'auto' is usually the practical default."
        ),
    )
    parser.add_argument(
        "--strict-model-output",
        action="store_true",
        help="Enable Pico strict model-output parsing.",
    )

    return parser


def _safe_experiment_snapshot(
    *,
    task: EvalTask,
    task_path: Path,
    config: ResolvedModelConfig,
    args: argparse.Namespace,
    result,
) -> dict[str, Any]:
    """Build the reproducibility artifact. No API key is included."""

    trial_dir = Path(result.eval_trace_path).parent

    return {
        "phase": "phase1",
        "task_source": str(task_path),
        "task": task.to_dict(),
        "experiment": {
            "variant": args.variant,
            "trial_index": args.trial_index,
            "approval_policy": args.approval_policy,
            "strict_model_output": bool(args.strict_model_output),
            "model": config.to_dict(),
        },
        "artifacts": {
            "trial_dir": str(trial_dir),
            "result_json": str(trial_dir / "result.json"),
            "eval_trace_jsonl": result.eval_trace_path,
            "native_run_id": result.native_run_id,
            "native_trace_jsonl": result.native_trace_path,
        },
        "outcome": {
            "passed": result.passed,
            "outcome_passed": result.outcome_passed,
            "runner_succeeded": result.runner_succeeded,
            "agent_status": result.agent_status,
            "stop_reason": result.stop_reason,
        },
    }


def run_phase1(
    args: argparse.Namespace,
) -> int:
    # 1. Load local model/provider configuration.
    env_root = Path(args.env_root).resolve()
    load_project_env(env_root, override=True)

    # 2. Import the Task contract.
    task_path = Path(args.task).resolve()
    task = EvalTask.from_json(task_path)

    # 3. Resolve the experiment's model configuration.
    config = resolve_model_config(args)

    # 4. Important: every Trial receives a fresh protocol adapter.
    def model_client_factory(
        current_task: EvalTask,
        trial_index: int,
        variant: str,
    ):
        del current_task, trial_index, variant
        return build_model_client(config)

    # 5. Construct the Phase-1 runner.
    runner = EvalRunner(
        model_client_factory=model_client_factory,
        output_root=Path(args.output_root).resolve(),
        approval_policy=args.approval_policy,
        strict_model_output=args.strict_model_output,
        overwrite=args.overwrite,
    )

    print("=" * 72)
    print("Pico Phase-1 Evaluation")
    print("=" * 72)
    print(f"task      : {task.task_id}")
    print(f"suite     : {task.suite}")
    print(f"variant   : {args.variant}")
    print(f"trial     : {args.trial_index}")
    print(f"provider  : {config.provider}")
    print(f"model     : {config.model}")
    print(f"endpoint  : {config.base_url}")
    print(f"api style : {config.api_style}")
    print(f"output    : {Path(args.output_root).resolve()}")
    print("-" * 72)

    # 6. Execute:
    #    fixture copy -> Pico.ask -> native trace -> deterministic grader
    result = runner.run(
        task,
        trial_index=args.trial_index,
        variant=args.variant,
    )

    # 7. EvalRunner already persists result.json and eval_trace.jsonl.
    #    Add a secret-free experiment snapshot for reproducibility.
    trial_dir = Path(result.eval_trace_path).parent
    result_path = trial_dir / "result.json"
    experiment_path = trial_dir / "experiment.json"

    experiment_path.write_text(
        json.dumps(
            _safe_experiment_snapshot(
                task=task,
                task_path=task_path,
                config=config,
                args=args,
                result=result,
            ),
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    # 8. Human-readable summary.
    print()
    print("=" * 72)
    print("Evaluation Result")
    print("=" * 72)
    print(f"passed           : {result.passed}")
    print(f"outcome_passed   : {result.outcome_passed}")
    print(f"runner_succeeded : {result.runner_succeeded}")
    print(f"agent_status     : {result.agent_status or '-'}")
    print(f"stop_reason      : {result.stop_reason or '-'}")
    print(f"model_calls      : {result.model_calls}")
    print(f"tool_calls       : {result.tool_calls}")
    print(f"input_tokens     : {result.input_tokens}")
    print(f"output_tokens    : {result.output_tokens}")
    print(f"duration_ms      : {result.duration_ms}")

    print()
    print("Graders:")
    for grader in result.grader_results:
        status = "PASS" if grader.passed else "FAIL"
        print(
            f"  [{status}] {grader.name}: "
            f"exit={grader.exit_code}, duration={grader.duration_ms}ms"
        )

    print()
    print("Artifacts:")
    print(f"  result       : {result_path}")
    print(f"  experiment   : {experiment_path}")
    print(f"  eval trace   : {result.eval_trace_path}")
    print(f"  native trace : {result.native_trace_path or '-'}")

    if result.error:
        print()
        print(f"runner error: {result.error}", file=sys.stderr)

    # CI-friendly exit status.
    return 0 if result.passed else 2


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.trial_index < 1:
        parser.error("--trial-index must be >= 1")

    if args.timeout < 1:
        parser.error("--timeout must be >= 1")

    try:
        return run_phase1(args)
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(
            f"evaluation configuration error: {exc}",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("evaluation interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
