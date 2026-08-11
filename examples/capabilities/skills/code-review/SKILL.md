---
name: code-review
description: Review code changes for correctness, security, regressions, and maintainability.
compatibility: Pico capability runtime
allowed-tools: read_file run_shell
metadata:
  version: "1.0"
---
# Code review workflow

1. Inspect the changed files and surrounding implementation.
2. Identify correctness and security risks before style issues.
3. Run focused validation when the repository supports it.
4. Read `references/checklist.md` only when a detailed checklist is useful.
5. Return findings ordered by severity with evidence.
