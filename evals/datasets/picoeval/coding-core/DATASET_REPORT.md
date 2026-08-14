# Pico Coding Core Dataset Report

Dataset path: `evals/datasets/picoeval/coding-core/`
Dataset version: `picoeval-coding-core-v1.1`

Version `v1.1` fixes Task002 benchmark contamination by scoping its grader to
the task-owned metricsfmt tests: `tests/test_bytes.py` and
`tests/test_percentage.py`. The Task002 fixture source remains the buggy
baseline; no old baseline artifacts were modified.

Each task was validated as a buggy baseline, then with a temporary local reference fix, then restored and revalidated as the buggy baseline. The external verification used the grader command `python -m pytest -q`; unrelated host pytest plugin auto-discovery was disabled during the audit so the result reflects only the fixture.

| Task ID | Category | Difficulty | Files | Tests | Baseline pytest result | Reference-fix pytest result | Expected changed files | Brief failure symptom |
|---|---|---|---:|---:|---|---|---|---|
| coding-core-001 | single-file-bug-fix | easy | 7 | 6 | `2 failed, 4 passed in 0.02s` | `6 passed in 0.01s` | `retrykit/retry.py` | The first generated retry delay is multiplied too early, shifting the whole schedule. |
| coding-core-002 | single-file-bug-fix | easy | 7 | 6 | `2 failed, 4 passed in 0.10s` using scoped metricsfmt grader | `6 passed in 0.03s` using scoped metricsfmt grader | `metricsfmt/formatting.py` | Exact powers of 1024 fail to advance to the next binary unit. |
| coding-core-003 | single-file-bug-fix | medium | 7 | 4 | `1 failed, 3 passed in 0.01s` | `4 passed in 0.01s` | `expiring_cache/cache.py` | Updating an existing key refreshes its value/TTL but not its LRU position. |
| coding-core-004 | cross-file-bug-fix | medium | 8 | 5 | `3 failed, 2 passed in 0.01s` | `5 passed in 0.01s` | `appcfg/loader.py, appcfg/merge.py` | A shallow runtime merge replaces whole nested sections instead of combining them. |
| coding-core-005 | cross-file-bug-fix | hard-ish | 9 | 6 | `4 failed, 2 passed in 0.02s` | `6 passed in 0.01s` | `picoplugins/catalog.py, picoplugins/resolver.py, picoplugins/names.py` | Alias metadata mixes normalized keys with non-normalized targets and collision checks. |
| coding-core-006 | cross-file-bug-fix | medium | 8 | 6 | `2 failed, 4 passed in 0.01s` | `6 passed in 0.01s` | `shipcalc/quote.py, shipcalc/rates.py, shipcalc/zones.py` | The free-shipping shortcut bypasses mandatory zone surcharges. |
| coding-core-007 | test-driven-behavior-bug | easy | 7 | 5 | `1 failed, 4 passed in 0.01s` | `5 passed in 0.01s` | `logparse/parser.py` | Whitespace splitting breaks quoted field values into multiple tokens. |
| coding-core-008 | test-driven-behavior-bug | medium | 7 | 5 | `2 failed, 3 passed in 0.01s` | `5 passed in 0.01s` | `eventlog/history.py` | Coalescing is global by key instead of being limited to adjacent runs. |
| coding-core-009 | configuration-integration-bug | easy | 8 | 4 | `2 failed, 2 passed in 0.04s` | `4 passed in 0.01s` | `minisvc/config.py, service.ini` | The loader only looks for the legacy INI section and rejects the current one. |
| coding-core-010 | configuration-integration-bug | medium | 8 | 5 | `2 failed, 3 passed in 0.01s` | `5 passed in 0.01s` | `runtimecfg/config.py, runtime.toml` | Absent environment variables are treated as explicit fallback overrides. |
| coding-core-011 | api-behavior-bug | medium | 8 | 5 | `2 failed, 3 passed in 0.01s` | `5 passed in 0.01s` | `microapi/pagination.py` | A page whose length equals the limit is assumed to have a successor even at end-of-list. |
| coding-core-012 | api-behavior-bug | hard-ish | 11 | 6 | `4 failed, 2 passed in 0.02s` | `6 passed in 0.01s` | `orderapi/api.py, orderapi/headers.py, orderapi/store.py` | PATCH parses and emits ETags ad hoc instead of using the package's accepted quoted/weak representation. |

## Summary

- Total Tasks: 12
- Baseline Failing Tasks: 12
- Reference Fix Passing Tasks: 12
- Restored Baseline Failing Tasks: 12
- Category Distribution:
  - single-file-bug-fix: 3
  - cross-file-bug-fix: 3
  - test-driven-behavior-bug: 2
  - configuration-integration-bug: 2
  - api-behavior-bug: 2
- Difficulty Distribution:
  - easy: 4
  - medium: 6
  - hard-ish: 2

## Final Self-Check

- [x] 共 12 个 Task
- [x] 每个 Task 有 task.json + repo/
- [x] 所有 task.json 符合 eval-v1 schema
- [x] fixture_repo 都为 "repo"
- [x] 所有 baseline pytest 均失败
- [x] 失败原因均为预期目标 Bug，而不是 SyntaxError / ImportError / 缺包 / 路径损坏
- [x] 所有 reference fixes 均已实际验证 pytest PASS
- [x] 最终 Repo 已恢复到 Buggy Baseline，并再次确认 pytest FAIL
- [x] 没有保存 reference patch
- [x] 没有网络依赖
- [x] 没有真实 secrets
- [x] 没有通过删除/修改测试制造假成功
- [x] Dataset Report 已生成
