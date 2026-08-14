# Coding Core Baseline v1 Audit

Audit date: 2026-08-14

This document records the current read-only audit of:

```text
artifacts/evals/coding-core-baseline-v1/
```

The artifact is the latest complete Coding Core experiment found under
`artifacts/evals/`. It contains 12 tasks and 3 trials per task.

## Freeze Qualification

Trial-level evaluation validity is good:

- 12/12 preflight tasks are valid.
- 36/36 trials are marked `VALID`.
- 0 invalid trials.
- 0 suite errors.
- Fixture immutability checks passed.
- Trial workspaces contain isolated nested Git repositories.
- Agent root, workspace root, and workspace Git root agree in the recorded eval traces.

Formal reproducibility provenance is not complete:

- `pico-evaluation-phase1` has no `.git` directory.
- The outer repository is an unborn `main` branch with no `HEAD`.
- The target directory is entirely untracked in the outer repository.
- All 36 trial records contain an empty `pico_git_commit`.

Recommendation: preserve this artifact as a descriptive baseline snapshot, but do
not claim a fully reproducible frozen baseline until the source snapshot has a
real commit or an equivalent immutable source-tree hash is recorded.

## Git State

Observed from the target directory:

```text
target branch: main (unborn)
target HEAD: unavailable
target .git: absent
outer repository: D:/yinghaoyang/Repo/CodeAgent
outer branch: main (unborn)
outer HEAD: unavailable
target status: untracked pico-evaluation-phase1/
```

This differs from the handoff document's branch and commit assumptions. The
current source and artifacts were therefore treated as the authority.

## Dataset and Experiment

Dataset manifest:

```text
suite_id: picoeval-coding-core-v1
task_count: 12
tasks_per_variant: 3 trials
schema: eval-v1
```

Task distribution:

| Category | Tasks |
| --- | --- |
| single-file-bug-fix | 001, 002, 003 |
| cross-file-bug-fix | 004, 005, 006 |
| test-driven-behavior-bug | 007, 008 |
| configuration-integration-bug | 009, 010 |
| api-behavior-bug | 011, 012 |

Difficulty distribution is 4 easy, 6 medium, and 2 hard-ish.

Experiment configuration:

```text
experiment_id: coding-core-baseline-v1
variant: baseline
provider: openai
api_style: chat_completions
base_url: https://api.deepseek.com
model: deepseek-v4-flash
temperature: 0.0
approval_policy: auto
strict_model_output: false
timeout: 300 seconds
context_window_tokens: 32000
max_new_tokens: 512
```

Task max steps are task-specific: 8, 10, or 12. The baseline did not increase
these limits globally.

## Current Runtime Architecture

The current package layout is:

```text
pico/
  runtime.py              Pico facade and runtime wiring
  agent_loop.py           production agent control loop
  tools.py                ToolDefinition, JSON schema, local tool runners
  tool_executor.py        validation, allowlist, approval, idempotency, metadata
  workspace.py             workspace discovery, path safety, fingerprints
  context_manager.py       section budgeting and prompt assembly
  context_state.py         persistent structured compaction state
  features/memory.py       layered sparse memory and freshness handling
  checkpoint.py            checkpoint-v3 and resume trust evaluation
  providers/clients.py     Ollama, OpenAI-compatible, Anthropic-compatible clients
  capabilities.py          Skill and MCP governance
  skills.py                filesystem-backed progressive-disclosure Skills
  mcp.py                   MCP HTTP/stdio client manager
  evaluation/runner.py     isolated production-runtime trial runner
  evaluation/suite.py      dataset discovery, preflight, repeated trials
  evaluation/analysis.py   trace normalization and deterministic attribution
  evaluation/reporting.py  JSONL, CSV, and HTML reports
```

Important current facts:

1. Runtime client type is protocol-based. The source contains
   `OllamaModelClient`, `OpenAICompatibleModelClient`, and
   `AnthropicCompatibleModelClient`; DeepSeek is configured through the
   OpenAI-compatible adapter.
2. `AgentLoop` calls the production `Pico` runtime and does not reimplement the
   evaluation harness.
3. Local tools use typed `ToolDefinition` schemas. Risky operations pass through
   `ToolExecutor`, approval, workspace path checks, and tool-call journaling.
4. Context uses a 32,000-token window, a 4,096-token reserve, and a 4,000-token
   recent-history target. The effective input budget is 27,904 tokens.
5. Context assembly includes prefix, instructions, Skill catalog, active Skills,
   capability context, task/checkpoint context, memory, relevant memory, history,
   and the current user request.
6. Structured compaction is persistent state management. The full history remains
   available for audit, while the active context stores compaction records and
   valid action-boundary summaries.
7. Memory retrieval has a hard candidate gate. A note must have lexical, tag, or
   path relevance before confidence, scope, and recency can rerank it.
8. Checkpoint-v3 stores task contract, heuristic progress, evidence, context
   fingerprints, runtime identity, and capability state. Progress is still
   derived from recent history rather than an explicit plan DAG.
9. Skill active state is persisted separately from history. MCP tools and
   resources are namespaced and governed through the capability runtime.
10. The workspace isolation fix is present in the current source:
    fixture `.git` data is excluded, each trial gets a nested Git repository,
    `repo_root_override` is pinned, and root consistency is checked before and
    after the run.

The handoff's old Memory warning is not current source behavior: the relevance
gate is implemented. The analyzer can still report `MEMORY_LOW_RELEVANCE` for
path-only candidates with zero lexical/tag overlap; that signal is diagnostic
and is not sufficient evidence that Memory caused a failure.

Verification Policy v1 is not implemented in the current source. There is no
`verification_guard`, `final_blocked` state, mutation sequence, or machine-readable
`run_shell` purpose. Verification is currently inferred offline by
`evaluation/analysis.py` from command strings.

## Baseline Metrics

All rates below use the 36 valid trials.

| Metric | Value |
| --- | ---: |
| Tasks | 12 |
| Trials | 36 |
| Valid / invalid | 36 / 0 |
| Passed trials | 26 |
| Failed valid trials | 10 |
| Trial Success Rate | 72.22% |
| Reliable Task Pass Rate | 66.67% (8/12) |
| Majority-pass task rate | 75.00% (9/12) |
| Median total tokens | 15,086 |
| P95 total tokens | 32,813 |
| Tokens per successful trial | 18,442.5 |
| Median tool calls | 8 |
| P95 tool calls | 12 |
| Median duration | 16,967 ms |
| P95 duration | 55,780 ms |
| Max-step rate | 36.11% (13/36) |
| No-verification rate | 5.56% (2/36) |
| Repeated reads per trial | 1.00 |

The metrics agree with `summary.json`, `trials.csv`, and `results.jsonl`.

## Task 002 Contamination

`coding-core-002` is a contaminated baseline sample for freeze purposes.
Its task-local formatter patch is correct, but the deterministic grader fails
three unrelated `eventhub` tests in the same fixture. That makes the raw
36-trial artifact useful as provenance, but not sufficient as a clean trust
baseline.

Source evidence:

- Trial 001: workspace changed `metricsfmt/formatting.py`; final answer came
  after an ad hoc Python probe, while full `pytest -q` failed on `eventhub`.
- Trial 002: workspace changed `metricsfmt/formatting.py`; narrow
  `tests/test_bytes.py` verification passed, but full `pytest -q` still failed
  on unrelated `eventhub` tests.
- Trial 003: workspace changed `metricsfmt/formatting.py`; full `pytest -q`
  failed on `eventhub`, and the later probe only confirmed the local fix.

Trusted freeze recommendation: quarantine `coding-core-002` from the trusted
baseline slice and freeze the remaining 33 valid trials as the clean
comparison set.

### Trusted Freeze Metrics (33 trials, without task 002)

| Metric | Value |
| --- | ---: |
| Tasks | 11 |
| Trials | 33 |
| Valid / invalid | 33 / 0 |
| Passed trials | 26 |
| Failed valid trials | 7 |
| Trial Success Rate | 78.79% |
| Reliable Task Pass Rate | 72.73% (8/11) |
| Majority-pass task rate | 81.82% (9/11) |
| Median total tokens | 15,075 |
| P95 total tokens | 32,813 |
| Tokens per successful trial | 18,442.5 |
| Median tool calls | 8 |
| P95 tool calls | 12 |
| Median duration | 17,436 ms |
| P95 duration | 55,780 ms |
| Max-step rate | 33.33% (11/33) |
| No-verification rate | 3.03% (1/33) |
| Repeated reads per trial | 1.00 |

Trusted baseline task classes:

```text
stable-pass: 001, 003, 005, 006, 007, 008, 010, 011
unstable: 012
stable-fail: 004, 009
quarantined contamination: 002
```

## Failure Distribution

Primary failure classification for failed valid trials:

| Primary failure | Count | Rate of all trials |
| --- | ---: | ---: |
| MAX_STEPS | 5 | 13.89% |
| INSUFFICIENT_VERIFICATION | 3 | 8.33% |
| NO_VERIFICATION | 2 | 5.56% |

No valid trial was classified as `EVAL_HARNESS`,
`INVESTIGATION_LOOP`, `TOOL_EXECUTION_LOOP`,
`IGNORED_NEGATIVE_EVIDENCE`, or `MODEL_REASONING_OR_UNCLASSIFIED`.

Secondary trace signals include:

```text
MAX_STEPS: 8
MEMORY_LOW_RELEVANCE: 5
REPEATED_READ: 4
INSUFFICIENT_VERIFICATION: 3
NO_VERIFICATION: 2
PREMATURE_FINALIZATION: 2
```

These are overlapping signals, not an additive failure total.

## Task x Trial Matrix

| Task | T1 | T2 | T3 | Classification |
| --- | --- | --- | --- | --- |
| coding-core-001 | PASS | PASS | PASS | stable-pass |
| coding-core-002 | FAIL | FAIL | FAIL | stable-fail |
| coding-core-003 | PASS | PASS | PASS | stable-pass |
| coding-core-004 | FAIL | FAIL | FAIL | stable-fail |
| coding-core-005 | PASS | PASS | PASS | stable-pass |
| coding-core-006 | PASS | PASS | PASS | stable-pass |
| coding-core-007 | PASS | PASS | PASS | stable-pass |
| coding-core-008 | PASS | PASS | PASS | stable-pass |
| coding-core-009 | FAIL | FAIL | FAIL | stable-fail |
| coding-core-010 | PASS | PASS | PASS | stable-pass |
| coding-core-011 | PASS | PASS | PASS | stable-pass |
| coding-core-012 | FAIL | PASS | PASS | unstable |

Stable-pass tasks:

```text
coding-core-001
coding-core-003
coding-core-005
coding-core-006
coding-core-007
coding-core-008
coding-core-010
coding-core-011
```

Unstable tasks:

```text
coding-core-012
```

Stable-fail tasks:

```text
coding-core-002
coding-core-004
coding-core-009
```

## Representative Bad Cases

### coding-core-002

- Trial 001: patched `metricsfmt/formatting.py`, reread the same file twice,
  ran a small Python probe rather than the grader, then returned final with no
  recognizable verification.
- Trial 002: patched the byte-formatting bug and verified only
  `tests/test_bytes.py`; that passed, but the full deterministic grader still
  failed on unrelated dispatcher and registry behavior. The run then hit the
  step limit.
- Trial 003: patched the byte-formatting bug, ran the full suite and received
  exit code 1, then ran another small probe and hit the step limit without
  resolving the remaining failures.

This is a strong example of incomplete task-scope verification, not an invalid
evaluation workspace.

### coding-core-004

- Trial 001: verified only `tests/test_merge.py`, then the full suite failed and
  the run hit the step limit.
- Trial 002: inspected `merge.py` and `loader.py`, made no verification call,
  and finalized after a workspace mutation.
- Trial 003: repeatedly reread `merge.py`, verified only the merge test, and
  reached the step limit before validating the loader behavior.

The common failure is narrowing verification to one subcomponent while the
deterministic grader covers the whole requested behavior.

### coding-core-009

All three trials hit the step limit without modifying the source or running a
verification command. The trajectory repeatedly listed files and read
`service.ini`, `minisvc/config.py`, defaults, and tests. Two trials also issued
an invalid `read_file` request against the `tests` directory. The observed
failure is investigation/tool selection plus insufficient budget, not
workspace invalidity.

The analyzer also recorded path-only Memory candidates with zero BM25/tag
overlap. The current source permits these because path affinity is an explicit
hard-gate signal; this should be reviewed as a retrieval-quality question, not
automatically assigned as the primary cause.

### coding-core-012

The single failed trial made two rejected patch attempts, then two successful
patches, but never ran verification before the step limit. The other two trials
passed. This is the only unstable task and should be included in future
verification-policy A/B review.

## Source and Test Audit

Collected test count:

```text
194 tests collected
```

Focused results from the current source:

```text
context/memory/checkpoint suites: 17 passed
evaluation/workspace focused suites: 3 failed, 3 passed
full tests: did not finish within 120 seconds
ruff check pico tests scripts: failed with 180 findings
```

The focused evaluation failures are current-source regressions or portability
issues, not failures in the stored baseline artifact:

- `EvalRunner` tests fail with `AttributeError: 'NoneType' object has no attribute 'strip'`.
- Phase 2 analysis test attempts to read a trial directory as the native trace
  file and raises `PermissionError`.
- The evaluation subprocess reader also emitted Windows GBK decode warnings.

These findings must be resolved or explicitly quarantined before treating the
current evaluator implementation as regression-clean.

## Baseline Freeze Recommendation

Recommended status: **conditional freeze** for the raw artifact and **trusted
freeze** for the 33-trial clean slice.

Freeze the current artifact contents read-only for provenance, but use the
33-trial clean slice as the comparison baseline. Add the following provenance
before calling it a formal v1 baseline:

1. Commit the exact Pico source snapshot, or record a cryptographic source-tree
   hash if committing is not yet possible.
2. Record the source commit/hash in every trial and in `experiment.json`.
3. Record Python, pytest, and platform versions.
4. Record the redacted provider/model configuration and per-task max-step
   configuration.
5. Preserve the current dataset manifest and fixture hashes.
6. Fix or quarantine the current evaluator test failures.
7. Do not change the dataset, model, max steps, runtime behavior, or grader
   semantics before the provenance snapshot is captured.

Baseline source-tree hash captured before Verification Policy v1 changes:

```text
sha256: 33f298753d25515d78849635242860034bef4b0b3bf639c61cd1c366c3e33256
files: 284
```

## Recommended Next Change

Implement Verification Policy v1 as the next single-variable runtime change.
The intended invariant is:

```text
successful verification evidence must be newer than the latest workspace
mutation before Final is accepted
```

The implementation should add a machine-readable `purpose` to `run_shell`,
track mutation and verification sequence numbers in runtime state, invalidate
old verification after every mutation, and emit `final_blocked` before
continuing the loop when the invariant is not satisfied.

Expected future files:

```text
pico/tools.py
pico/tool_executor.py
pico/agent_loop.py
pico/evaluation/analysis.py
tests/test_verification_policy.py
```

The experiment must keep every other variable fixed:

```text
same 12 tasks
same 3 trials per task
same model/provider/temperature
same task max_steps and context window
same tools and dataset hashes
```

Compare trial success, reliable task pass, no-verification rate,
premature-final rate, ignored-negative-evidence rate, median tool calls,
median tokens, and median latency.
