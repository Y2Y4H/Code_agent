#!/usr/bin/env python3
"""Run a repeated-trial Pico Coding Core baseline and generate analysis."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pico.config import load_project_env, provider_env
from pico.evaluation import (
    EvalRunner,
    EvalSuite,
    EvalSuiteRunner,
    audit_baseline,
    write_analysis_artifacts,
)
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


def _json_object(value, *, source):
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


def _api_style(value):
    value = str(value or DEFAULT_OPENAI_API_STYLE).strip().lower().replace("-", "_")
    if value in {"chat", "chat_completion", "chatcompletions", "chat_completions"}:
        return OPENAI_API_STYLE_CHAT_COMPLETIONS
    if value in {"response", "responses"}:
        return OPENAI_API_STYLE_RESPONSES
    raise ValueError(f"unsupported OpenAI API style: {value}")


def _provider(args):
    value = str(args.provider or provider_env("PICO_PROVIDER", default=DEFAULT_PROVIDER)).strip().lower()
    if value not in {"ollama", "openai", "anthropic"}:
        raise ValueError("provider must be ollama, openai or anthropic")
    return value


def _model(args, provider):
    if args.model:
        return args.model
    if provider == "openai":
        return provider_env("PICO_OPENAI_MODEL", ("OPENAI_MODEL",), DEFAULT_OPENAI_MODEL)
    if provider == "anthropic":
        return provider_env("PICO_ANTHROPIC_MODEL", ("ANTHROPIC_MODEL",), DEFAULT_ANTHROPIC_MODEL)
    return provider_env("PICO_OLLAMA_MODEL", ("OLLAMA_MODEL",), DEFAULT_OLLAMA_MODEL)


def _resolve_model_config(args):
    provider = _provider(args)
    model = _model(args, provider)
    if provider == "openai":
        base_url = args.base_url or provider_env(
            "PICO_OPENAI_API_BASE", ("OPENAI_API_BASE",), DEFAULT_OPENAI_BASE_URL
        )
        style = _api_style(
            args.api_style or provider_env(
                "PICO_OPENAI_API_STYLE", ("OPENAI_API_STYLE",), DEFAULT_OPENAI_API_STYLE
            )
        )
        extra = _json_object(
            args.extra_body_json
            or provider_env("PICO_OPENAI_EXTRA_BODY_JSON", ("OPENAI_EXTRA_BODY_JSON",), ""),
            source="OpenAI extra body",
        )
        return {
            "provider": provider,
            "model": model,
            "base_url": str(base_url),
            "api_style": style,
            "temperature": args.temperature,
            "timeout": args.timeout,
            "extra_body": extra,
        }
    if provider == "anthropic":
        base_url = args.base_url or provider_env(
            "PICO_ANTHROPIC_API_BASE", ("ANTHROPIC_API_BASE",), DEFAULT_ANTHROPIC_BASE_URL
        )
        extra = _json_object(
            args.extra_body_json
            or provider_env("PICO_ANTHROPIC_EXTRA_BODY_JSON", ("ANTHROPIC_EXTRA_BODY_JSON",), ""),
            source="Anthropic extra body",
        )
        return {
            "provider": provider,
            "model": model,
            "base_url": str(base_url),
            "api_style": "messages",
            "temperature": args.temperature,
            "timeout": args.timeout,
            "extra_body": extra,
        }
    host = args.host or provider_env("PICO_OLLAMA_HOST", ("OLLAMA_HOST",), DEFAULT_OLLAMA_HOST)
    return {
        "provider": provider,
        "model": model,
        "base_url": str(host),
        "api_style": "ollama-generate",
        "temperature": args.temperature,
        "top_p": args.top_p,
        "timeout": args.timeout,
        "extra_body": {},
    }


def _build_client(config):
    provider = config["provider"]
    if provider == "openai":
        key = provider_env(
            "PICO_OPENAI_API_KEY",
            ("OPENAI_API_KEY", "PICO_RIGHT_CODES_API_KEY", "RIGHT_CODES_API_KEY"),
        )
        return OpenAICompatibleModelClient(
            model=config["model"],
            base_url=config["base_url"],
            api_key=key,
            temperature=config["temperature"],
            timeout=config["timeout"],
            api_style=config["api_style"],
            extra_body=config["extra_body"],
        )
    if provider == "anthropic":
        key = provider_env(
            "PICO_ANTHROPIC_API_KEY",
            (
                "ANTHROPIC_API_KEY",
                "ANTHROPIC_AUTH_TOKEN",
                "PICO_RIGHT_CODES_API_KEY",
                "RIGHT_CODES_API_KEY",
            ),
        )
        return AnthropicCompatibleModelClient(
            model=config["model"],
            base_url=config["base_url"],
            api_key=key,
            temperature=config["temperature"],
            timeout=config["timeout"],
            extra_body=config["extra_body"],
        )
    return OllamaModelClient(
        model=config["model"],
        host=config["base_url"],
        temperature=config["temperature"],
        top_p=config["top_p"],
        timeout=config["timeout"],
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Run Pico Coding Core baseline evaluation.")
    parser.add_argument("--dataset", default="evals/datasets/picoeval/coding-core")
    parser.add_argument("--output-root", default="artifacts/evals")
    parser.add_argument("--experiment-id", default="coding-core-baseline-v1")
    parser.add_argument("--suite-id", default="picoeval-coding-core-v1")
    parser.add_argument("--variant", default="baseline")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--task-id", action="append", default=[])
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--skip-preflight", action="store_true")
    parser.add_argument("--fail-fast", action="store_true")
    parser.add_argument("--no-analysis", action="store_true")
    parser.add_argument("--env-root", default=".")
    parser.add_argument("--provider", choices=("ollama", "openai", "anthropic"))
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--api-style", choices=("responses", "chat_completions"))
    parser.add_argument("--extra-body-json")
    parser.add_argument("--host")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--top-p", type=float, default=0.95)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--approval-policy", choices=("ask", "auto", "never"), default="auto")
    parser.add_argument("--strict-model-output", action="store_true")
    parser.add_argument("--verification-guard", action="store_true")
    return parser


def main():
    args = build_parser().parse_args()
    if args.trials < 1:
        raise SystemExit("--trials must be >= 1")
    if args.no_resume and args.overwrite:
        # This is a useful explicit combination: every existing trial may be replaced.
        pass

    load_project_env(Path(args.env_root).resolve(), override=True)
    suite = EvalSuite.discover(args.dataset, suite_id=args.suite_id).select(
        task_ids=args.task_id,
        limit=args.limit,
    )
    if not suite.tasks:
        raise SystemExit("No tasks selected.")

    experiment_dir = Path(args.output_root).resolve() / args.experiment_id
    experiment_dir.mkdir(parents=True, exist_ok=True)
    (experiment_dir / "dataset_manifest.json").write_text(
        json.dumps(suite.manifest(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    if not args.skip_preflight:
        preflight = audit_baseline(suite)
        payload = {
            "valid": all(item.valid for item in preflight),
            "tasks": [item.to_dict() for item in preflight],
        }
        (experiment_dir / "preflight.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        invalid = [item.task_id for item in preflight if not item.valid]
        if invalid:
            print("Dataset preflight failed for:", ", ".join(invalid), file=sys.stderr)
            return 2

    config = _resolve_model_config(args)
    safe_experiment = {
        "experiment_id": args.experiment_id,
        "suite_id": suite.suite_id,
        "variant": args.variant,
        "trials_per_task": args.trials,
        "task_count": len(suite.tasks),
        "provider": config["provider"],
        "model": config["model"],
        "base_url": config["base_url"],
        "api_style": config["api_style"],
        "temperature": config["temperature"],
        "timeout": config["timeout"],
        "extra_body": config.get("extra_body", {}),
        "approval_policy": args.approval_policy,
        "strict_model_output": bool(args.strict_model_output),
        "feature_flags": {
            "verification_guard": bool(args.verification_guard),
        },
    }
    (experiment_dir / "experiment.json").write_text(
        json.dumps(safe_experiment, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    def model_factory(task, trial_index, variant):
        del task, trial_index, variant
        return _build_client(config)

    runner = EvalRunner(
        model_client_factory=model_factory,
        output_root=experiment_dir / "trials",
        approval_policy=args.approval_policy,
        strict_model_output=args.strict_model_output,
        feature_flags={"verification_guard": bool(args.verification_guard)},
        overwrite=args.overwrite,
    )
    suite_runner = EvalSuiteRunner(runner, experiment_dir)

    total = len(suite.tasks) * args.trials
    print("=" * 72)
    print("Pico Coding Core Baseline")
    print("=" * 72)
    print(f"dataset     : {suite.dataset_root}")
    print(f"tasks       : {len(suite.tasks)}")
    print(f"trials/task : {args.trials}")
    print(f"total       : {total}")
    print(f"model       : {config['model']}")
    print(f"provider    : {config['provider']} / {config['api_style']}")
    print(f"experiment  : {experiment_dir}")

    completed, suite_errors = suite_runner.run(
        suite,
        trials_per_task=args.trials,
        variant=args.variant,
        resume=not args.no_resume,
        fail_fast=args.fail_fast,
    )

    print(f"completed   : {len(completed)}/{total}")
    print(f"suite errors: {len(suite_errors)}")

    if not args.no_analysis:
        summary = write_analysis_artifacts(experiment_dir)
        print("-" * 72)
        print(f"valid trials      : {summary['valid_trials']}/{summary['total_trials']}")
        print(f"trial success     : {summary['trial_success_rate']:.2f}%")
        print(f"reliable task pass: {summary['reliable_pass_rate']:.2f}%")
        print(f"median tool calls : {summary['median_tool_calls']}")
        print(f"median tokens     : {summary['median_total_tokens']}")
        print(f"report            : {experiment_dir / 'report.html'}")

    return 3 if suite_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
