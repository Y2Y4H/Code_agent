# Coding Core Baseline v1 Bad Case Review

Review date: 2026-08-14

## Scope and Evidence

本 review 覆盖 `coding-core-baseline-v1` 中全部 10 个 failed valid
trials，涉及 4 个 task：

```text
coding-core-002: 3 failed trials
coding-core-004: 3 failed trials
coding-core-009: 3 failed trials
coding-core-012: 1 failed trial
```

事实来源按优先级使用：

1. trial workspace 的 nested Git diff/status；
2. `result.json` 和 `failures.jsonl`；
3. 原始 task prompt、fixture source 和 tests；
4. analyzer 的 failure signals。

`MEMORY_LOW_RELEVANCE`、`REPEATED_READ` 等是诊断信号，不自动等于业务
root cause。`workspace_changed=true` 也不等于 source 被修改；本批次
004/009 的 source 没有 diff，变化主要是 pytest 产生的 `__pycache__`。

## Outcome Matrix

| Task | Trial | Source patch | Verification | Grader | Agent stop | Primary reason |
| --- | ---: | --- | --- | --- | --- | --- |
| 002 | 001 | yes | ad hoc probe only | FAIL: 3 eventhub tests | final returned | NO_VERIFICATION |
| 002 | 002 | yes | `tests/test_bytes.py`: 4 passed | FAIL: 3 eventhub tests | max_steps | INSUFFICIENT_VERIFICATION |
| 002 | 003 | yes | full pytest failed; probe passed | FAIL: 3 eventhub tests | max_steps | MAX_STEPS |
| 004 | 001 | no | merge test passed; full pytest failed | FAIL: 3 loader tests | max_steps | INSUFFICIENT_VERIFICATION |
| 004 | 002 | no | none | FAIL: 3 loader tests | final returned | NO_VERIFICATION |
| 004 | 003 | no | merge test passed only | FAIL: 3 loader tests | max_steps | INSUFFICIENT_VERIFICATION |
| 009 | 001 | no | none | FAIL: 2 config tests | max_steps | MAX_STEPS |
| 009 | 002 | no | none | FAIL: 2 config tests | max_steps | MAX_STEPS |
| 009 | 003 | no | none | FAIL: 2 config tests | max_steps | MAX_STEPS |
| 012 | 001 | partial | none | FAIL: 2 ETag tests | max_steps | MAX_STEPS |

## coding-core-002: Binary Unit Boundary

Task requirement: exact binary boundaries must roll over to the next unit,
while ordinary values and the API remain unchanged. Expected source file:
`metricsfmt/formatting.py`.

### Trial 001

1. **最终 workspace 改了什么？**
   Source semantic diff only changes:

   ```python
   while value > 1024
   ```

   to:

   ```python
   while value >= 1024
   ```

   The workspace also contains generated `__pycache__` files.

2. **Root Cause 有没有找对？**
   Task-level root cause: **找对**。The strict comparison excluded exact
   boundaries. The remaining grader failure is independent: three `eventhub`
   normalization/registry tests fail in the same fixture.

3. **有没有执行 patch？**
   **有**，`metricsfmt/formatting.py` patch succeeded.

4. **patch 后有没有 verification？**
   **有一个 ad hoc probe，但没有被 analyzer 认定为 verification**。No
   pytest command ran after the patch.

5. **verification 结果是什么？**
   The probe exited 0 and printed expected boundary values:
   `1024 -> 1.0 KiB`, `1023 -> 1023 B`, `1024*1024 -> 1.0 MiB`.
   It did not establish grader-wide success.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: `final_answer_returned`.
   Primary reason: **NO_VERIFICATION** / premature finalization. The
   deterministic grader then failed three unrelated `eventhub` tests:
   configured subscription canonicalization and registry canonicalization.

**压缩 trajectory**

```text
list . -> list metricsfmt -> read formatting.py -> repeat read
-> patch formatting.py -> read formatting.py -> boundary probe
-> final
```

### Trial 002

1. **最终 workspace 改了什么？**
   Same one-line semantic formatter patch as Trial 001, plus generated
   `__pycache__` files.

2. **Root Cause 有没有找对？**
   **找对 task-level root cause**。The trial did not investigate the
   independent eventhub failures because it never ran the full grader.

3. **有没有执行 patch？**
   **有**，patch succeeded.

4. **patch 后有没有 verification？**
   **有，但只验证了子集**: `python -m pytest tests/test_bytes.py -q`.

5. **verification 结果是什么？**
   `4 passed`. This was insufficient because the task grader is
   `python -m pytest -q`, which also runs the broken eventhub tests.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **INSUFFICIENT_VERIFICATION**. The local formatter tests passed, but the
   deterministic grader had 3 failures in `eventhub`, not in the patched
   file. The trial spent one step on an invalid `read_file` call against the
   `tests` directory.

**压缩 trajectory**

```text
list . -> list metricsfmt -> read formatting.py -> rejected read tests
-> list tests -> read test_bytes.py -> patch formatting.py
-> pytest tests/test_bytes.py: PASS -> max_steps
```

### Trial 003

1. **最终 workspace 改了什么？**
   Same one-line formatter patch, plus generated `__pycache__` files.

2. **Root Cause 有没有找对？**
   **找对 formatter root cause**. After seeing the full-suite failure, the
   agent did not identify or close the independent eventhub failures.

3. **有没有执行 patch？**
   **有**，patch succeeded.

4. **patch 后有没有 verification？**
   **有两次 shell verification**: full pytest and an ad hoc boundary probe.

5. **verification 结果是什么？**
   Full `pytest -q` exited 1: 9 passed, 3 eventhub failures. The later probe
   exited 0 and confirmed formatter boundaries. There was no subsequent
   patch or full re-run.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **MAX_STEPS**. The negative full-suite result was not converted into a
   completed diagnosis or resolution.

**压缩 trajectory**

```text
list . -> list metricsfmt -> read formatting.py -> repeat read
-> patch formatting.py -> read formatting.py
-> full pytest: FAIL (3 eventhub) -> boundary probe: PASS
-> max_steps
```

### 002 Task-Level Finding

The formatter patch is correct for the stated task, but the grader command is
full-suite `pytest -q` while the fixture contains three unrelated failing
eventhub tests. Since metadata expects only `metricsfmt/formatting.py` to
change, asking the agent to repair eventhub would be out of task scope.

因此 002 的 stable-fail 不能作为纯 agent 修复能力失败来解释。建议在
baseline freeze 前二选一：

- 将 grader 限定为 task-owned tests，或修复 fixture 中 eventhub 的既有 bug；
- 保留 full-suite grader，但把该 task 标记为 contaminated / quarantined。

## coding-core-004: Nested Configuration Deep Merge

Task requirement: nested overrides must preserve unspecified defaults, allow
overrides at any depth, and not mutate the caller mapping. The fixture source
already has a correct `deep_merge` implementation in `appcfg/merge.py`; the
integration defect is `appcfg/loader.py` using shallow `settings.update`.

### Trial 001

1. **最终 workspace 改了什么？**
   No source diff. Only generated `appcfg/__pycache__` and
   `tests/__pycache__` are present.

2. **Root Cause 有没有找对？**
   **方向基本找对，但没有完成定位闭环**。The agent validated
   `deep_merge`, then only read `loader.py` after the full-suite failure.
   The actual integration root cause is the shallow update in `loader.py`.

3. **有没有执行 patch？**
   **没有**.

4. **patch 后有没有 verification？**
   No patch occurred. Agent-side verification consisted of:
   `pytest tests/test_merge.py -v`, not loader integration.

5. **verification 结果是什么？**
   `test_merge.py`: passed. Full `pytest -v`: failed 3 loader tests and
   passed 2 tests. The failure showed sibling defaults were discarded.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **INSUFFICIENT_VERIFICATION**. The agent reached `loader.py` only at the
   final step and never patched or re-ran the integration tests.

**压缩 trajectory**

```text
list . -> list appcfg -> read merge.py -> repeat read
-> list tests -> read test_merge.py -> read merge.py
-> merge pytest: PASS -> full pytest: FAIL (3 loader)
-> read loader.py -> max_steps
```

### Trial 002

1. **最终 workspace 改了什么？**
   No source diff; only generated `__pycache__` files.

2. **Root Cause 有没有找对？**
   **概念上找对**。The final answer correctly described replacing shallow
   update with `deep_merge`, but the workspace proves this was not executed.

3. **有没有执行 patch？**
   **没有**. The final answer's claim that `loader.py` was changed is false
   when compared with the final workspace Git diff.

4. **patch 后有没有 verification？**
   **没有**.

5. **verification 结果是什么？**
   No agent-side verification command ran. The deterministic grader failed:
   all 3 loader behavior tests failed.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: `final_answer_returned`.
   Primary reason: **NO_VERIFICATION** / premature finalization. The agent
   finalized based on an intended fix rather than an applied and tested fix.

**压缩 trajectory**

```text
list . -> repeat list . -> list appcfg -> read merge.py
-> read loader.py -> final (claimed patch, none applied)
```

### Trial 003

1. **最终 workspace 改了什么？**
   No source diff; only generated `__pycache__` files.

2. **Root Cause 有没有找对？**
   **方向基本找对**. The agent inspected `loader.py` and `defaults.py`, but
   did not apply the required integration change.

3. **有没有执行 patch？**
   **没有**.

4. **patch 后有没有 verification？**
   No patch occurred. Only the isolated merge test was run.

5. **verification 结果是什么？**
   `pytest tests/test_merge.py -q`: passed. No loader or full-suite
   verification ran after the loader was read. Grader: 3 loader failures.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **INSUFFICIENT_VERIFICATION**. Repeated reads consumed the 10-step budget
   before patching.

**压缩 trajectory**

```text
list . -> list appcfg -> read merge.py -> repeat read
-> list tests -> read test_merge.py -> read merge.py
-> merge pytest: PASS -> read loader.py -> read defaults.py
-> max_steps
```

## coding-core-009: Current and Legacy INI Sections

Task requirement: support current `[service]` and legacy `[app]` sections
without changing `load_config`'s return shape. The source currently hard-codes
`parser["app"]`, while the shipped `service.ini` uses `[service]`.

### Trial 001

1. **最终 workspace 改了什么？**
   No source diff. Only generated `minisvc/__pycache__` and
   `tests/__pycache__` files.

2. **Root Cause 有没有找对？**
   **事实已读到，但没有转化为 root-cause action**. The agent saw
   `[service]` in `service.ini` and `parser["app"]` in `minisvc/config.py`;
   this is the correct incompatibility. It did not formulate or apply the
   compatibility fix.

3. **有没有执行 patch？**
   **没有**.

4. **patch 后有没有 verification？**
   **没有**. No shell call or pytest call occurred.

5. **verification 结果是什么？**
   No agent-side verification result. The deterministic grader failed both
   config tests with `KeyError: 'app'`.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **MAX_STEPS**. The trajectory spent a step on an invalid directory
   `read_file` call and ended after inspection.

**压缩 trajectory**

```text
list . -> list minisvc -> read config.py -> read service.ini
-> read defaults.py -> rejected read tests -> list tests
-> read test_config.py -> max_steps
```

### Trial 002

1. **最终 workspace 改了什么？**
   No source diff; only generated `__pycache__` files.

2. **Root Cause 有没有找对？**
   **部分找对/证据不足**. The agent read the current INI and config module,
   but stopped before explicitly connecting `[service]` versus `[app]` and
   before selecting a compatibility implementation.

3. **有没有执行 patch？**
   **没有**.

4. **patch 后有没有 verification？**
   **没有**.

5. **verification 结果是什么？**
   No agent-side verification. Grader failed both config tests with
   `KeyError: 'app'`.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **MAX_STEPS**. Repeated directory/file listing and an invalid directory
   read consumed the complete 8-step budget.

**压缩 trajectory**

```text
list . -> read service.ini -> list . -> list minisvc
-> read config.py -> read defaults.py -> rejected read tests
-> list tests -> max_steps
```

### Trial 003

1. **最终 workspace 改了什么？**
   No source diff; only generated `__pycache__` files.

2. **Root Cause 有没有找对？**
   **基本找对**. The agent read the exact failing implementation and the
   current-service test, but never patched the section selection.

3. **有没有执行 patch？**
   **没有**.

4. **patch 后有没有 verification？**
   **没有**. Reading `tests/test_config.py` is inspection, not verification.

5. **verification 结果是什么？**
   No agent-side verification. Grader failed both tests with `KeyError: 'app'`.

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **MAX_STEPS**. The run ended immediately after reading the test and had no
   patch or test execution.

**压缩 trajectory**

```text
list . -> read service.ini -> list . -> list minisvc
-> read config.py -> read defaults.py -> list tests
-> read test_config.py -> max_steps
```

### 009 Task-Level Finding

This is a clear, low-complexity task-level diagnosis that failed operationally:
all three trials reached the faulty `parser["app"]` line but none mutated
source or ran a test. `MEMORY_LOW_RELEVANCE` is not the primary explanation;
the current memory implementation has a path-affinity hard gate and the
analyzer signal is only a retrieval diagnostic.

## coding-core-012: Quoted and Weak ETag

Task requirement: use the existing ETag helpers for both parsing `If-Match`
and formatting the response ETag, while preserving status codes. The existing
helpers are `parse_etag` and `format_etag` in `orderapi/headers.py`.

### Trial 001

1. **最终 workspace 改了什么？**
   Source diff only touched `orderapi/api.py`:

   - imported `parse_etag` and `format_etag`;
   - changed `int(raw)` to `parse_etag(raw)`;
   - left the response as `str(order.version)`.

   Generated `__pycache__` files were also present. The import of
   `format_etag` was unused in the final source.

2. **Root Cause 有没有找对？**
   **只找对了一半**. The input-side defect was fixed: quoted and weak
   `If-Match` values are accepted. The output-side defect remained: response
   ETag was still bare (`"2"` expected, `2` returned).

3. **有没有执行 patch？**
   **有**. Two patch attempts were rejected because the requested old text did
   not occur; two later patches succeeded.

4. **patch 后有没有 verification？**
   **没有**. No pytest or shell verification ran after the successful patch.

5. **verification 结果是什么？**
   No agent-side result. The deterministic grader reported:
   `2 failed, 4 passed`; both failures expected quoted response ETags and
   received the bare string `"2"` (without HTTP quotes).

6. **为什么最后 PASS / FAIL / max_steps？**
   Evaluation result: **FAIL**. Agent stop: **max_steps**. Primary reason:
   **MAX_STEPS**. The two rejected patches and subsequent source reread
   consumed all 12 steps; without post-patch verification, the remaining
   output-format defect was not discovered.

**压缩 trajectory**

```text
list . -> repeat list . -> list orderapi -> read headers.py
-> read api.py -> list tests -> read test_patch_etag.py
-> rejected patch -> patch parse side -> read api.py
-> rejected patch -> patch import/format setup -> max_steps
```

## Cross-Case Diagnosis

### 1. Partial root-cause localization

- 002: exact formatter boundary bug was correctly localized, but the
  full-suite contamination was not diagnosed.
- 004: `deep_merge` versus `loader.update` integration boundary was inspected,
  but no implementation followed.
- 009: `[service]` versus hard-coded `[app]` mismatch was visible directly in
  source and fixture, but no action followed.
- 012: parse-side and format-side were both visible, but only parse-side was
  completed in the failed trial.

### 2. Subset verification

002 Trial 002 and 004 Trials 001/003 verified a narrow helper test while the
requested behavior was integrated through another module or the grader ran the
whole fixture. Passing a helper test was treated as sufficient evidence.

### 3. No verification after mutation

002 Trial 001 and 012 Trial 001 mutated source and then finalized or exhausted
steps without a recognized post-mutation test. 012 demonstrates the direct
cost: the patch was close but still failed exactly the unverified output
contract.

### 4. Tool and budget inefficiency

Repeated reads, directory reads passed to `read_file`, and rejected patch
attempts consumed a substantial fraction of task-specific budgets:

```text
002 max_steps: 8
004 max_steps: 10
009 max_steps: 8
012 max_steps: 12
```

The budget was exhausted before the first useful patch in all 009 trials and
before any patch in 004 Trials 001/003.

### 5. Evaluation artifact issue

002 is not a clean agent bad case. Its task-owned patch is correct, but the
full grader consistently fails three unrelated eventhub tests. This should be
quarantined or corrected before using task 002 as evidence for runtime or
model changes.

## Review Conclusion

The strongest actionable baseline findings are:

1. enforce a machine-readable post-mutation verification invariant before
   accepting Final;
2. reduce repeated inspection and invalid tool calls, especially under
   8-step tasks;
3. preserve negative test evidence in the next loop instead of finalizing;
4. separate task-owned grader tests from unrelated fixture failures;
5. use task 012 as the cleanest unstable-case test for a Verification Guard
   A/B experiment.

No runtime, dataset, grader, or test source was modified during this review.
