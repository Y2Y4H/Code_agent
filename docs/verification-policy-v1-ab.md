# Verification Policy v1 A/B

## 1. Motivation

The baseline bad-case review found failures where the agent changed the workspace and then attempted to finish without fresh successful verification evidence. A successful mutation proves that an action executed; it does not prove that the task is complete.

Verification Policy v1 tests one runtime invariant:

> Successful verification evidence must be newer than the latest workspace mutation before Final is accepted.

This policy guarantees verification freshness. It does not guarantee verification sufficiency. A focused test PASS can still miss an integration bug.

## 2. Baseline Bad Cases

The targeted verification bad case was `coding-core-012`: partial patch plus no post-mutation verification in the older baseline review.

The broader baseline failure modes also included:

| Task | Baseline symptom | Why it matters |
|---|---|---|
| `coding-core-004` | Investigation/tool execution loop after partial action | Needs separation between no-action, tool misuse, and insufficient verification. |
| `coding-core-009` | Max steps without a useful mutation | Negative control: verification freshness should not directly fix no-mutation investigation failure. |
| `coding-core-012` | Previously observed partial patch/no post-mutation verification | Clean targeted case for the guard. |

## 3. Task002 Contamination Fix

Task002 was excluded from benchmark contamination before running the verification A/B.

Chosen fix: option A, scope the grader to task-owned tests because the Task002 contract is fully covered by the metrics formatter tests.

Changed grader:

```text
{python} -m pytest -q tests/test_bytes.py tests/test_percentage.py
```

Validation:

| Fixture state | Result |
|---|---|
| Buggy baseline fixture | `2 failed, 4 passed`; failures are the expected exact-1024 formatter bug. |
| Temporary reference fix | `6 passed`. |
| Restored buggy fixture | Fixture hash unchanged: `7e0ae2e7a0c636a4b861c4f0d2f532d39dcabcf10b90489f8287f56d84867a4c`. |

New dataset version: `picoeval-coding-core-v1.1`.

Old baseline artifacts were not modified.

## 4. Verification Policy Design

Runtime state tracks workspace mutation and verification evidence:

| State | Meaning |
|---|---|
| `last_mutation_seq` / paths | Latest workspace-changing tool event. |
| `last_verification_seq` / command / exit code | Latest verification-purpose command. |
| `verified_mutation_seq` | Mutation sequence covered by a successful verification. |
| `final_blocked_count` | Count of Final attempts rejected by the guard. |

Shell verification intent is explicit through `run_shell` `purpose="verify"`; the runtime does not infer verification from strings like `pytest`.

## 5. Runtime Invariant

The guard is enabled by feature flag:

```text
verification_guard=False  # control
verification_guard=True   # treatment
```

Behavior:

| Sequence | Expected result |
|---|---|
| patch -> Final | Final blocked. |
| patch -> verify PASS -> Final | Final accepted. |
| patch -> verify FAIL -> Final | Final blocked. |
| patch A -> verify PASS -> patch B -> Final | Final blocked because verification is stale. |
| patch -> verify PASS -> idempotent replay same patch -> Final | Final accepted because replay did not create a new mutation. |
| verify command mutates workspace | It cannot verify itself; Final remains blocked until another clean successful verification. |

AgentLoop impact: with the flag on, AgentLoop can reject a model Final, emit a `final_blocked` runtime notice, append feedback to the conversation, and continue the loop. With the flag off, prior Final behavior is preserved.

## 6. Experimental Setup

Runtime commit:

```text
ed700d9 feat(runtime): require verification after workspace mutation
```

Baseline freeze commit before the verification runtime change:

```text
5b616b4 chore(eval): freeze coding core baseline before verification guard
```

Common configuration for CONTROL and TREATMENT:

| Field | Value |
|---|---|
| Dataset | `picoeval-coding-core-v1.1` |
| Tasks | 12 |
| Trials per task | 3 |
| Provider | `openai` |
| API style | `chat_completions` |
| Model | `deepseek-v4-flash` |
| Base URL | `https://api.deepseek.com` |
| Temperature | `0.0` |
| Timeout | `30` |
| Approval policy | `auto` |
| Strict model output | `true` |
| Extra body | `{"thinking":{"type":"disabled"}}` |

Only variable:

```text
verification_guard
```

The runner did not interleave paired OFF/ON trials, so observed deltas may include stochastic/model-run variance.

## 7. Control / Treatment

Targeted smoke on `coding-core-012`:

| Variant | Passed trials | Trial Success Rate | Reliable Task Pass Rate | Final blocked |
|---|---:|---:|---:|---:|
| Guard OFF | 3/3 | 100.00% | 100.00% | 0 |
| Guard ON | 3/3 | 100.00% | 100.00% | 0 |

The current model verified before Final in both variants, so the old Task012 bad path was not reproduced during smoke. Guard correctness was validated by focused A-F regression tests.

Full A/B:

| Variant | Trials | Valid | Passed | Failed valid |
|---|---:|---:|---:|---:|
| CONTROL | 36 | 36 | 30 | 6 |
| TREATMENT | 36 | 36 | 32 | 4 |

## 8. Aggregate Metrics

Primary:

| Metric | CONTROL | TREATMENT | Delta |
|---|---:|---:|---:|
| Trial Success Rate | 83.33% | 88.89% | +5.56 pp |
| Reliable Task Pass Rate | 58.33% | 83.33% | +25.00 pp |
| Reliable pass tasks | 7/12 | 10/12 | +3 tasks |
| Majority pass tasks | 11/12 | 11/12 | 0 |

Verification:

| Metric | CONTROL | TREATMENT | Delta |
|---|---:|---:|---:|
| Premature Final Rate | 0.00% | 0.00% | 0 pp |
| No Verification Rate | 0.00% | 0.00% | 0 pp |
| Verified Completion Rate | 58.33% | 61.11% | +2.78 pp |
| Ignored Negative Evidence Rate | 0.00% | 0.00% | 0 pp |
| `final_blocked_count` | 0 | 2 | +2 |
| Verification calls | 27 | 32 | +5 |
| Successful verifications | 24 | 28 | +4 |
| Failed verifications | 3 | 4 | +1 |
| Verification Recovery Rate | n/a | 100.00% | n/a |

Failure distribution:

| Failure | CONTROL | TREATMENT |
|---|---:|---:|
| `MAX_STEPS` | 4 | 4 |
| `TOOL_EXECUTION_LOOP` | 2 | 0 |

Cost:

| Metric | CONTROL | TREATMENT | Delta |
|---|---:|---:|---:|
| Median tool calls | 8.0 | 8.0 | 0 |
| P95 tool calls | 12 | 12 | 0 |
| Median tokens | 21,988 | 23,398 | +6.41% |
| P95 tokens | 48,153 | 43,873 | -8.89% |
| Tokens / successful trial | 24,798.07 | 24,689.47 | -0.44% |
| Median latency | 18,508 ms | 21,984 ms | +18.78% |
| P95 latency | 32,858 ms | 34,719 ms | +5.66% |

## 9. Task-Level Comparison

| Task | CONTROL | TREATMENT | Change |
|---|---:|---:|---|
| `coding-core-001` | 3/3 | 3/3 | stable pass |
| `coding-core-002` | 3/3 | 3/3 | stable pass after contamination fix |
| `coding-core-003` | 3/3 | 3/3 | stable pass |
| `coding-core-004` | 2/3 | 3/3 | improved to stable pass |
| `coding-core-005` | 1/3 | 0/3 | regressed to stable fail |
| `coding-core-006` | 3/3 | 3/3 | stable pass |
| `coding-core-007` | 2/3 | 2/3 | unchanged unstable |
| `coding-core-008` | 3/3 | 3/3 | stable pass |
| `coding-core-009` | 2/3 | 3/3 | improved, but likely variance/no-direct-guard effect |
| `coding-core-010` | 2/3 | 3/3 | improved to stable pass |
| `coding-core-011` | 3/3 | 3/3 | stable pass; guard blocked two stale Finals and recovered |
| `coding-core-012` | 3/3 | 3/3 | stable pass; targeted old bad path not reproduced |

Focused tasks:

| Task | Observation |
|---|---|
| `coding-core-004` | CONTROL failed once with `TOOL_EXECUTION_LOOP`; TREATMENT passed all trials. The failure mode is closer to tool/action efficiency than pure verification freshness. |
| `coding-core-009` | CONTROL failed once with `MAX_STEPS`; TREATMENT passed all. Because this task did not expose the specific post-mutation Final problem, treat as negative-control variance unless confirmed by paired reruns. |
| `coding-core-012` | Both smoke and full A/B passed 3/3 in both variants. Current traces do not prove a Task012-specific guard recovery. |

## 10. Representative Trace

Representative guard recovery came from TREATMENT `coding-core-011`, trials 001 and 002.

Compressed trajectory:

```text
read/list microapi files
patch microapi/pagination.py
read patched file
Final attempt
final_blocked: latest workspace mutation lacks newer successful verification
run_shell purpose=verify -> exit_code 0
Final accepted
grader PASS
```

This is the expected guard pattern:

```text
patch -> Final attempt -> final_blocked -> verification PASS -> Final accepted
```

## 11. Reliability Gain vs Execution Cost

Observed reliability gain:

| Metric | Change |
|---|---:|
| Trial Success Rate | +5.56 pp |
| Reliable Task Pass Rate | +25.00 pp |
| Reliable pass tasks | +3 |
| Failed valid trials | -2 |
| `TOOL_EXECUTION_LOOP` failures | -2 |

Observed cost:

| Metric | Change |
|---|---:|
| Verification calls | +5 |
| Median tool calls | unchanged |
| Median tokens | +6.41% |
| Tokens / successful trial | -0.44% |
| Median latency | +18.78% |

Interpretation: the guard added small verification activity and moderate median latency, while the successful-trial token cost stayed effectively flat in this run. The reliability delta is encouraging but should be treated as one controlled run, not a final proof, because trials were not paired/interleaved and Task012 did not reproduce the old failure.

## 12. Limitations

- Verification Policy v1 guarantees freshness, not sufficiency.
- A focused verification command can pass while missing integration behavior outside the command scope.
- Task012 targeted smoke did not produce `final_blocked`; the model already verified before Final.
- Improvements in Task004, Task009, and Task010 may include run variance because only `verification_guard` changed but trials were not interleaved.
- Task005 regressed to 0/3 under Treatment and remains a separate action/investigation problem, not solved by freshness policy.
- Eval regression tests still have known Windows/environment failures unrelated to this policy: PowerShell profile encoding noise and `native_trace_path` directory-read handling.

## 13. Next Hypothesis

Do not combine the next changes with verification policy.

Recommended next experiments:

1. `coding-core-004`: separate investigation-to-action from insufficient verification by measuring invalid tool calls, patch timing, and first verification timing.
2. `coding-core-009`: treat as negative control and rerun paired/interleaved OFF/ON to distinguish real policy effect from variance.
3. `coding-core-005`: add a step-efficiency investigation focused on failed verification recovery after partial patch.

Recommended Git objects:

| Object | Purpose |
|---|---|
| Commit: `fix(eval): scope task002 grader to formatter contract` | Dataset v1.1 contamination fix. |
| Commit: `test(runtime): cover verification guard edge cases` | A-F regression coverage. |
| Commit: `docs(eval): report verification policy v1 ab results` | This A/B report and result synthesis. |
| Tag: `picoeval-coding-core-v1.1` | Freeze the clean dataset version. |
| Tag: `verification-policy-v1-ab` | Freeze the A/B experiment state. |

## Artifacts

Primary artifacts:

```text
artifacts/evals/verification-policy-v1-smoke-task012-control/
artifacts/evals/verification-policy-v1-smoke-task012-treatment/
artifacts/evals/verification-policy-v1-ab-control/
artifacts/evals/verification-policy-v1-ab-treatment/
artifacts/evals/verification-policy-v1-ab-comparison.json
```

Regression commands run:

```text
python -m pytest tests/test_verification_policy.py -q
python -m pytest tests/test_verification_policy.py tests/test_agent_loop.py tests/test_prompt_prefix.py tests/test_tool_executor.py tests/test_tools.py tests/test_native_tools_and_idempotency.py tests/test_checkpoint.py tests/test_checkpoint_v2.py tests/test_context_manager.py tests/test_context_runtime_v3.py -q
python -m pytest tests/test_evaluation_phase1.py tests/test_eval_workspace_isolation_fix.py tests/test_evaluation_phase2_baseline.py -q
git diff --check
```

Results:

| Command group | Result |
|---|---|
| Focused verification policy tests | `9 passed` |
| Runtime/tool/core regression | `41 passed` |
| Eval regression | `3 failed, 3 passed`; known Windows/env failures, not this change |
| Whitespace check | passed |
