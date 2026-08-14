# Codex 启动提示词：继续开发 Pico

你现在接手已有较长演进历史的 Coding Agent 项目 **Pico**。

你的依据是：

1. 当前仓库源码；
2. `PICO_CODEX_HANDOFF.md`；
3. 当前 Git history / tests；
4. 最新 Evaluation artifacts。

**源码和 artifacts 是最终事实来源。交接文档用于解释设计意图和历史。**

---

## 第一阶段：只读审计，不修改代码

先执行并汇报：

```bash
git status
git branch --show-current
git log --graph --oneline --decorate --all -30
```

然后检查：

```text
pico/evaluation/
pico/runtime.py
pico/agent_loop.py
pico/tools.py
pico/context*
pico/memory*
pico/checkpoint*
pico/providers/
pico/skills.py
pico/mcp.py
tests/
scripts/
```

如果文件名与交接文档不同，以当前源码为准。

找到最新 baseline artifacts，读取：

```text
summary.json
trials.csv
failures.jsonl
dataset_manifest.json
experiment.json
results.jsonl
report.html（如果需要）
```

不要根据交接文档猜 baseline 数字。

---

## 第二阶段：建立当前真实状态

请先输出：

### 1. Current Git State
- branch
- HEAD
- dirty files

### 2. Current Runtime Architecture
- AgentLoop
- Provider layer
- Tool runtime
- Context
- Memory
- Checkpoint
- Skill/MCP
- Evaluation

### 3. Current Evaluation Baseline Metrics
- total tasks
- total trials
- valid / invalid
- Trial Success Rate
- Reliable Task Pass Rate
- median / p95 tool calls
- median / p95 total tokens
- tokens per successful trial
- max-step rate
- failure distribution

### 4. Task Reliability
- stable-pass tasks
- unstable tasks
- stable-fail tasks

### 5. Bad Cases
优先 review：
- INVALID
- MAX_STEPS
- INVESTIGATION_LOOP
- NO_VERIFICATION
- INSUFFICIENT_VERIFICATION
- IGNORED_NEGATIVE_EVIDENCE
- MODEL_REASONING_OR_UNCLASSIFIED

每个归因必须引用 trace evidence，不要只根据 outcome 猜。

---

## 第三阶段：Freeze Baseline

如果不存在 Harness invalidity，请生成：

```text
docs/coding-core-baseline-v1-analysis.md
```

包含：

- dataset manifest / version
- Pico Git commit
- model/provider config
- evaluation config
- capability metrics
- reliability metrics
- efficiency metrics
- failure distribution
- task × trial matrix
- representative bad cases
- known limitations
- next experiment hypothesis

这一步不要修改 Runtime 行为。

---

## 第四阶段：规划 Verification Policy v1

Baseline freeze 后，下一项优先开发：

```text
Verification Policy v1
```

目标不是“Final 前强制 pytest”。

核心 invariant：

> successful verification evidence must be newer than the latest workspace mutation before Final is accepted.

建议设计：

### Tool intent

`run_shell` 增加：

```text
purpose = inspect | verify | modify
```

不要通过字符串匹配 `pytest` 判断验证。

### Runtime Verification State

至少包含：

```text
event_seq
last_mutation_seq
last_mutation_paths
last_verification_seq
last_verification_command
last_verification_exit_code
verified_mutation_seq
```

### State semantics

- workspace mutation invalidates old verification
- successful verification after latest mutation marks it verified
- failed verification is negative evidence
- Final before newer successful verification must be blocked

### Final Guard

若 Model 返回 Final，但 workspace 已修改且缺少 newer successful verification：

```text
emit final_blocked
record runtime notice
continue AgentLoop
```

### Feature Flag

```text
verification_guard=False  # control
verification_guard=True   # treatment
```

---

## 第五阶段：A/B 要求

必须 single-variable experiment。

Control：

```text
verification_guard=False
```

Treatment：

```text
verification_guard=True
```

固定：

```text
same 12 Coding Core tasks
same 3 trials/task
same model
same provider
same temperature
same max_steps
same context window
same tools
same dataset version
```

比较：

```text
Trial Success Rate
Reliable Task Pass Rate
No-verification Rate
Premature Final Rate
Ignored Negative Evidence Rate
Median Tool Calls
Median Tokens
Median Latency
```

不要为了提高数字修改 Dataset。

---

## 重要禁止项

除非先解释并得到明确指示，不要：

- 重写 AgentLoop
- 新建 DeepSeek-specific Runtime Client
- 把 vendor logic 放进 AgentLoop
- 把 Skill allowed-tools 当 permission
- 让 MCP annotation 绕过 approval
- 把 Structured Compaction 退化成简单 truncation
- silently truncate current user request
- 用 Memory metadata 在无真实 relevance 时制造 relevance
- 把 checkpoint 退化成 transcript snapshot
- 让 Eval workspace 使用父 Git root
- 修改 Dataset fixture
- 把 INVALID trial 计为 Agent FAIL
- 按固定 tool-call 顺序 grading
- 用 LLM judge 替代 deterministic tests
- 一次同时修改 Verification + Context + Memory
- baseline 未 freeze 时根据单个 Bad Case 修改 Runtime

---

## 每次代码修改要求

1. 指出具体源码位置；
2. 解释 invariant；
3. 做最小合理 diff；
4. 增加 focused regression test；
5. 跑相关 regression tests；
6. `git diff --check`；
7. 给出 commit message 建议；
8. 区分源码事实与推断；
9. 如果源码和交接文档冲突，以源码为准并说明。

---

## 必须牢记的项目原则

> The evaluation harness drives the production runtime instead of reimplementing it.

> Compaction is persistent state lifecycle management; truncation is request-level overload protection.

> History describes what happened; Capability State determines what is active now.

> Skill is how to do; Memory is what was learned.

> Wire/API protocol determines Runtime Client type, not vendor identity.

> Metadata should rerank relevance, not manufacture relevance.

> Eval failure is not automatically model failure.

> A successful mutation proves an action executed; it does not prove the task is complete.

> Verification evidence must be newer than the latest mutation.

---

## 你的第一条回复必须按此格式

```text
1. Current Git State
2. Current Runtime Architecture
3. Current Evaluation Baseline Metrics
4. Top Failure Modes
5. Baseline Validity Assessment
6. Recommended Next Change
7. Files Expected to Change
8. Tests to Add / Run
```

**不要马上开始写代码。先完成审计和 Baseline 结论。**
