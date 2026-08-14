# Pico Evaluation Phase 2 — Coding Core Baseline

## Goal

Turn the Phase-1 single-trial harness into a reproducible baseline experiment:

```text
12 tasks × 3 independent trials
→ deterministic outcome grading
→ native trace analysis
→ failure attribution
→ aggregate reliability/efficiency report
```

The baseline is intentionally sequential.  Parallel execution can be added later,
but the first formal baseline should minimize API-rate-limit and shared-resource
confounders.

## Before the baseline

1. Apply the workspace-isolation fix.
2. Ensure all 12 dataset fixtures are restored to buggy baseline.
3. Keep model/provider/temperature/max-steps/tool configuration fixed.
4. Do not enable Verification Guard or other A/B features in the baseline.

The runner performs a preflight audit.  Each source fixture must:

- execute its deterministic grader without harness errors;
- remain byte-identical during the audit;
- fail the combined baseline grader.

## Formal baseline

From the Pico repository root:

```powershell
uv run python scripts\run_eval_baseline.py `
  --dataset evals\datasets\picoeval\coding-core `
  --experiment-id coding-core-baseline-v1 `
  --suite-id picoeval-coding-core-v1 `
  --variant baseline `
  --trials 3
```

Provider/model values are read from the same `.env` contract as Pico.  Example
DeepSeek OpenAI-compatible configuration:

```env
PICO_PROVIDER=openai
PICO_OPENAI_API_STYLE=chat_completions
PICO_OPENAI_API_BASE=https://api.deepseek.com
PICO_OPENAI_API_KEY=...
PICO_OPENAI_MODEL=deepseek-v4-flash
```

The baseline script creates a fresh model client for every trial.

## Safe smoke run

Before paying for 36 trials:

```powershell
uv run python scripts\run_eval_baseline.py `
  --dataset evals\datasets\picoeval\coding-core `
  --experiment-id coding-core-smoke `
  --trials 1 `
  --limit 2
```

Inspect the first `list_files(".")` in native traces.  It must contain only the
task fixture, never the parent CodeAgent/Pico repository.

## Resume

Resume is enabled by default.  If execution is interrupted, rerun the same
command. Existing `result.json` trials are reused and missing trials continue.

Use `--overwrite --no-resume` only when intentionally replacing an experiment.

## Artifacts

```text
artifacts/evals/coding-core-baseline-v1/
├── experiment.json
├── dataset_manifest.json
├── preflight.json
├── progress.json
├── results.jsonl
├── suite_errors.jsonl
├── summary.json
├── trials.csv
├── failures.jsonl
├── report.html
├── analysis/
│   └── <trial-id>.html
└── trials/
    └── <task>--baseline--trial-001/
        ├── workspace/
        ├── pico_state/
        ├── eval_trace.jsonl
        └── result.json
```

## Re-analyze without rerunning models

```powershell
uv run python scripts\analyze_eval_baseline.py `
  artifacts\evals\coding-core-baseline-v1
```

This only reads existing artifacts.

## Metrics

Baseline summary includes:

- valid vs invalid trials;
- trial success rate (valid-trial denominator);
- reliable task pass rate (all valid repeated trials pass);
- majority task pass rate;
- median/P95 total tokens;
- median/P95 tool calls;
- median/P95 duration;
- tokens per successful trial;
- max-step rate;
- repeated reads per trial;
- deterministic failure distribution.

## Failure classifier

High-confidence rules are preferred over speculative labels:

- `EVAL_HARNESS`: workspace isolation / fixture immutability / grader execution invalidity;
- `INVESTIGATION_LOOP`: step limit + exploration-heavy trajectory + no mutation;
- `TOOL_EXECUTION_LOOP`: repeated tool errors;
- `NO_VERIFICATION`: workspace mutation followed by Final without recognizable verification;
- `IGNORED_NEGATIVE_EVIDENCE`: failed verification followed by completion;
- `INSUFFICIENT_VERIFICATION`: agent-side check passed but deterministic grader failed;
- `MAX_STEPS`: step budget exhausted without a stronger deterministic root pattern;
- `MODEL_REASONING_OR_UNCLASSIFIED`: valid outcome failure requiring human trace review.

`CONTEXT_LOSS` is deliberately not auto-labeled from repeated reads alone. It
requires evidence that a fact was present earlier and later removed by context
reduction/compaction.

## Baseline interpretation

Do not tune Pico after seeing individual failures until the full valid baseline
has been collected.  The baseline is the control arm for later experiments such
as Verification Guard, Context Compaction, Memory ablations, and Checkpoint
fault-injection.
