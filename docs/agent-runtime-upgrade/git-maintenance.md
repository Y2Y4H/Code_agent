# Git 维护与交付说明

## 1. 分支

```text
agent-runtime-upgrade
```

## 2. Commit 序列

```text
81ccdc4  baseline: uploaded Pico snapshot
57dd905  PR 1: typed tool definitions
67a1f29  PR 2: typed model responses and decisions
a402e86  PR 3: streaming events and accumulator
1bfad0d  PR 4: native tools and idempotency
```

文档在其后的独立 Docs Commit 中，避免混入四个功能 PR。

## 3. 使用 Git Bundle

```bash
git clone pico-agent-runtime-upgrade.bundle pico-upgraded
cd pico-upgraded
git switch agent-runtime-upgrade
```

也可在已有仓库中：

```bash
git fetch /path/to/pico-agent-runtime-upgrade.bundle agent-runtime-upgrade:agent-runtime-upgrade
```

## 4. 逐 PR Cherry-pick

已有上传快照等价代码时：

```bash
git cherry-pick 57dd905
git cherry-pick 67a1f29
git cherry-pick a402e86
git cherry-pick 1bfad0d
```

若 Commit Hash 因 Docs Commit 后打包变化，以 `git log --oneline` 和交付目录中的 Patch 文件名为准。

## 5. 使用 Patch Series

```bash
git am patches/0001-*.patch
git am patches/0002-*.patch
git am patches/0003-*.patch
git am patches/0004-*.patch
```

发生冲突：

```bash
git status
git add <resolved-files>
git am --continue
```

放弃：

```bash
git am --abort
```

## 6. 建议后续维护规则

- Provider Adapter 不直接调用 ToolExecutor；
- AgentLoop 不解析 Provider 原始 JSON；
- 新工具必须有 JSON Schema 和 Runtime Precondition Test；
- 新 Streaming Provider 必须通过 EOF / Error / Duplicate Fault Cases；
- 副作用工具必须考虑 Call ID 或业务 Idempotency Key；
- 每项 Runtime 改造必须有 Benchmark 指标，而不只添加代码。
