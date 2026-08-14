# Pico 项目 Codex 交接文档

> 用途：让新的 Codex/代码 Agent 在只拿到当前源码 + 本文档的情况下，理解 Pico 的版本演进、技术选型、核心 invariant、Eval 体系、已发现问题和下一阶段路线，并继续开发。
>
> 重要：**当前源码、Git history、tests 和最新 Eval artifacts 是最终事实来源。** 本文档解释历史设计意图与上下文；若和当前源码不一致，必须先检查源码后再修改。

---

## 1. 项目定位

Pico 是一个面向代码仓库长链路任务的 **Coding Agent Runtime & Evaluation Harness**。

核心不是简单的：

```text
LLM → Tool → Final
```

而是：

```text
Provider / Gateway
      ↓
Protocol-based Model Clients
      ↓
Typed ModelRequest / ModelResponse / ToolCall
      ↓
AgentLoop
      ├─ Tool Runtime
      ├─ Context Runtime
      ├─ Layered Memory
      ├─ Checkpoint / Resume
      ├─ Capability Runtime (Skill / MCP)
      └─ Native Run Trace
      ↓
Evaluation Harness
      ├─ Isolated Trial Workspace
      ├─ Deterministic Grader
      ├─ Repeated Trials
      ├─ Trace Analysis
      ├─ Failure Attribution
      └─ HTML / CSV / JSON Reports
```

长期主线：

> **Runtime → Evaluation → Failure Attribution → Regression → Runtime Improvement**

---

## 2. 当前核心技术

- Python
- 自研 AgentLoop / Agent Runtime
- Native Tool Calling
- JSON Schema Tool Contract
- Typed Model Request / Response / Decision
- Ollama / OpenAI-compatible / Anthropic-compatible Provider Adapter
- Streaming Event / Accumulator
- Tool Call ID + Idempotency
- Context Engineering / Token Budget
- Structured Context Compaction
- Layered Memory
- Checkpoint / Resume
- Skill Runtime
- MCP Capability Runtime
- Workspace / Tool Safety
- Native Run Trace
- Deterministic Agent Evaluation
- Repeated Trials / Failure Attribution / Reporting

---

## 3. 不要破坏的核心设计原则

### 3.1 Vendor identity != Runtime Client type

Pico 只保留三类 runtime client：

```text
OllamaModelClient
OpenAICompatibleModelClient
AnthropicCompatibleModelClient
```

DeepSeek 是 vendor/profile，不是新的 runtime client 类型。

> **Wire/API protocol determines Runtime Client type, not vendor identity.**

### 3.2 Context Engineering != Prompt 拼接

Context 是 Agent State Runtime，负责：

- 持久事实
- Token Budget
- Structured Compaction
- Memory Retrieval
- Recovery trust
- Observability metadata

### 3.3 Compaction != Truncation

> **Compaction is persistent state lifecycle management; truncation is request-level overload protection.**

### 3.4 Memory != History

History 描述发生过什么；Memory 保存过去学到什么、哪些事实值得继续使用。

### 3.5 Capability State 是当前真相

> **History describes what happened; Capability State determines what is active now.**

### 3.6 Skill / MCP / Tool / Memory 边界

- Skill = reusable workflow / how to do
- MCP = external capability transport / capability supply
- Tool = atomic action
- Memory = what was learned

> **Skill 是能力编排层，MCP 是能力供应层。**

### 3.7 Eval outcome != runner success

```text
runner_succeeded
```

只表示 Trial 没有 harness-level unhandled exception。

```text
outcome_passed
```

由 deterministic grader 判定最终 repository outcome。

还应区分：

```text
VALID / INVALID
```

Harness 无效不能计为 Agent FAIL。

---

# 4. 版本演进

## 4.1 Runtime V2

分支：

```text
agent-runtime-upgrade
```

历史 commits：

```text
81ccdc4 chore: capture uploaded pico snapshot
57dd905 feat(tools): unify definitions with JSON schema validation
67a1f29 feat(runtime): add typed model responses and agent decisions
a402e86 feat(streaming): add typed events and completion accumulator
1bfad0d feat(native-tools): add capability negotiation and idempotent calls
8ac9fd9 docs: add agent runtime upgrade design and interview guide
```

主要实现：

1. `ToolDefinition + JSON Schema`
2. Typed `ModelResponse / AgentDecision`
3. synchronous Streaming Event + Accumulator
4. Native Tool Calling
5. Tool Call IDs
6. Idempotency

---

## 4.2 Context / Memory / Checkpoint V2

分支：

```text
context-memory-checkpoint-upgrade
```

历史 HEAD：

```text
bd3d85a85c6bcc718b2bc402cfc9b8492ef6d193
```

Commits：

```text
508792a feat(state): upgrade context memory and checkpoint contracts
f5bce79 test(eval): add context memory checkpoint contract benchmark
bd3d85a docs: explain context memory checkpoint upgrade
```

---

## 4.3 Context Runtime V3

分支：

```text
context-runtime-v3
```

历史 HEAD：

```text
a07460c3073db4f4e21d2f7f4de0255814a5bd3a
```

Commits：

```text
f03dd48 feat(context): unify token budgets sparse memory and action compaction
a07460c docs(context): explain context runtime v3 design and interviews
```

### 默认 Context 参数

```python
CONTEXT_SCHEMA_VERSION = "context-v3"
DEFAULT_CONTEXT_WINDOW_TOKENS = 32000
DEFAULT_RESERVE_TOKENS = 4096
DEFAULT_KEEP_RECENT_TOKENS = 4000
DEFAULT_CHARS_PER_TOKEN = 4
MAX_COMPACTIONS = 24
```

默认 input budget：

```text
32000 - 4096 = 27904 tokens
```

### 原始 Context 顺序

```text
prefix
instructions
task_context
memory
relevant_memory
history
current_request
```

Capability Runtime 后：

```text
prefix
instructions
skill_catalog
active_skills
capability_context
task_context
memory
relevant_memory
history
current_request
```

### Structured Compaction 安全边界

```text
user-turn
tool-action-complete
```

Current User Request 是 canonical input，不允许因为 prompt 过预算而 silently truncate。

---

# 5. Memory Runtime

默认：

```python
WORKING_FILE_LIMIT = 8
EPISODIC_NOTE_LIMIT = 12
FILE_SUMMARY_LIMIT = 6
MEMORY_SCHEMA_VERSION = "memory-v2"
```

Scopes：

```text
run
session
project
user
```

Kinds：

```text
episodic
process
artifact
semantic
decision
preference
procedural
durable
```

Retrieval：

- Unicode/CJK-aware tokenizer
- BM25-like sparse retrieval
- tag
- path affinity
- confidence
- scope
- recency
- hard relevance gate
- global Top-K
- provenance

历史 rerank score：

```text
1.00 * lexical_score
+ 1.50 * exact_tag_match
+ 1.25 * path_affinity
+ 0.35 * confidence
+ 0.20 * scope_score
+ 0.15 * recency
```

### 已发现的 Memory 信号

旧 task2 invalid trial 中曾出现：

```text
BM25 = 0
overlap = 0
tag = 0
```

但仅凭 path/confidence/scope/recency 仍进入 Top-K。

重要原则：

> **Metadata should rerank relevance, not manufacture relevance.**

该问题应进入后续 Memory Regression，但不能把旧 task2 的最终失败归因给 Memory，因为那个 Trial 本身 workspace invalid。

---

# 6. Checkpoint / Resume

定位：

> **resumable task contract, not full transcript snapshot**

存储：

```text
task_contract
progress
evidence
context
runtime_identity
capability snapshot
```

Runtime identity 历史上包含：

```text
cwd
model
model_client
approval_policy
read_only
max_steps
max_new_tokens
feature_flags
shell_env_allowlist
workspace_fingerprint
tool_signature
context_policy
capability_signature
```

Resume statuses：

```text
no-checkpoint
full-valid
partial-stale
workspace-mismatch
context-mismatch
schema-mismatch
capability-mismatch
```

核心不是 valid/invalid，而是 partial trust。

历史已知 technical debt：

1. `context.fingerprint / instruction_signature` 曾保存但不一定全部直接比较。
2. progress 更像 heuristic，而不是显式 plan DAG。

修改 Checkpoint 前必须检查当前源码这些问题是否已解决。

---

# 7. Provider Adapter Unification

分支：

```text
provider-adapter-unification
```

历史 HEAD：

```text
4c7462ab5e928d5b7bfa87050281d809eab85cdc
```

Commits：

```text
3cf43c5 feat(providers): unify vendors behind protocol adapters
4c7462a docs(providers): document protocol-based vendor routing
```

架构：

```text
Vendor / Gateway
OpenAI / Anthropic / DeepSeek / right.codes / enterprise gateway
                 ↓
          choose wire protocol
                 ↓
Ollama | OpenAI-compatible | Anthropic-compatible
                 ↓
ModelRequest / ModelResponse / ModelToolCall / Usage / ModelEvent
                 ↓
AgentLoop
```

历史相关 tests：

```text
174 total verified
```

---

# 8. Capability Runtime：Skill + MCP

分支：

```text
capability-runtime-skill-mcp
```

历史 commits：

```text
8e20c01 feat(capabilities): govern skills and MCP in the runtime
d786886 test(capabilities): cover skill and MCP governance contracts
ba2a630 docs(capabilities): explain Skill and MCP runtime design
```

架构：

```text
CapabilityRuntime
├─ SkillRegistry
├─ Local Tools
└─ MCPClientManager
        ↓
ToolDefinition[]
        ↓
ToolExecutor
        ↓
AgentLoop
```

向 Context 输出：

```text
Skill Catalog
Active Skills
MCP Capability Status
```

向 Checkpoint 输出：

```text
capability_signature
active skill hash/version
MCP catalog signature
server status
```

---

# 9. Skill Runtime

Skill roots：

```text
.agents/skills/<skill-name>/SKILL.md
.pico/skills/<skill-name>/SKILL.md
```

`SkillDefinition` 历史结构：

```python
@dataclass(frozen=True)
class SkillDefinition:
    name: str
    description: str
    root: Path
    skill_file: Path
    body: str
    content_hash: str
    compatibility: str = ""
    license: str = ""
    metadata: Mapping[str, str] | None = None
    allowed_tools: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
```

Progressive Disclosure：

```text
Catalog name+description
→ activate_skill
→ persist active state
→ next Context inject full skill
→ optional read_skill_resource
```

`allowed-tools` 只是 advisory，不授予 Runtime 权限。

---

# 10. deactivate_skill

后续增加显式：

```text
deactivate_skill
```

设计：

- idempotent
- 操作 persisted active state
- skill file 已删除时仍能清理 stale active record
- tool schema 不动态 enum active skills
- state update 后保存 session

关键 invariant：

> **History describes what happened; Capability State determines what is active now.**

---

# 11. MCP Runtime

历史协议配置：

```python
MCP_PROTOCOL_VERSION = "2026-07-28"
MCP_CLIENT_INFO = {"name": "pico", "version": "0.1"}
MCP_CONFIG_PATH = ".pico/mcp.json"
```

已实现 subset：

- HTTP / stdio
- tool discovery / call
- resource discovery / read
- TTL cache
- separate tool/resource refresh
- collisions
- tool catalog signature
- resource freshness/TTL
- source/effect metadata
- secret redaction

当时明确未实现：

- Prompts
- MRTR input_required
- subscriptions
- sampling
- elicitation

安全原则：

- MCP server annotation 不得绕过 approval
- read-only 必须本地 allowlist
- 未知/其他能力默认更保守
- MCP Prompt 不自动注入 Context

---

# 12. Tool Metadata

历史上 `ToolDefinition` 增加：

```python
origin: str = "local"
source: str = "builtin"
effect: str = "read"
```

用途：

- approval
- governance
- audit
- capability signature
- trace

---

# 13. Delegate / Subagent

定位：

> bounded one-hop hierarchical subagent delegation

Child Pico：

- same ModelClient
- same Workspace / SessionStore / RunStore
- approval=never
- read_only=True
- depth+1
- bounded max_steps
- 独立 AgentLoop / Session / Context / History / Memory

主要价值：

> Context isolation

不是完整 MAS。

---

# 14. Phase 1 Evaluation Harness

历史 branch：

```text
evaluation-phase1
```

历史 commit：

```text
0632a8a4e69f1779c476dc5d2093aae1c2cd97a7
feat(eval): add minimal task trial grader trace loop
```

新增模块：

```text
pico/evaluation/schema.py
pico/evaluation/graders.py
pico/evaluation/tracing.py
pico/evaluation/runner.py
tests/test_evaluation_phase1.py
docs/evaluation-phase1.md
```

### CommandSpec

```python
@dataclass(frozen=True)
class CommandSpec:
    argv: tuple[str, ...]
    timeout_seconds: int = 60
    expected_exit_code: int = 0
    name: str = ""
```

用 argv，不用 shell string。

### EvalTask

```python
@dataclass(frozen=True)
class EvalTask:
    task_id: str
    suite: str
    prompt: str
    fixture_repo: str
    grader_commands: tuple[CommandSpec, ...]
    max_steps: int = 12
    context_window_tokens: int = 32000
    max_new_tokens: int = 512
    allowed_tools: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
```

Task schema：

```text
eval-v1
```

Model/provider 不属于 Task，便于同一 Task 跨 variant/model/provider 复用。

### EvalResult

主要字段：

```text
passed
outcome_passed
runner_succeeded
agent_status
stop_reason
final_answer
input_tokens
output_tokens
tool_calls
model_calls
duration_ms
native_run_id
native_trace_path
eval_trace_path
grader_results
error
```

### EvalRunner 原则

- fresh ModelClient per Trial
- isolated workspace
- evaluator state outside workspace
- 直接调用 production `Pico.ask()`
- 不重写 AgentLoop
- deterministic grader 判 outcome
- native trace 和 eval trace 分层

核心表达：

> **The evaluation harness drives the production runtime instead of reimplementing it.**

---

# 15. Two-layer Trace

Native Runtime Trace 负责：

```text
prompt_built
context_compacted
model_requested
model_event
model_parsed
tool_executed
checkpoint_created
run_finished
```

Eval Trace 负责：

```text
eval.trial_started
eval.agent_started
eval.agent_finished
eval.agent_failed
eval.grader_started
eval.grader_finished
eval.trial_finished
```

> Trace 不是普通 logging，而是 failure attribution 和 metrics 的结构化因果链。

---

# 16. Coding Core Dataset

当前确认：

> 已有 12 个完整 Coding Core Eval Dataset，并且 baseline 已跑完。

历史规划分布：

- 3 single-file bugfix
- 3 cross-file bugfix
- 2 test-driven behavior
- 2 configuration/integration
- 2 API behavior

difficulty：

- 4 easy
- 6 medium
- 2 hard-ish

Task 目录：

```text
task-xxx/
├─ task.json
└─ repo/
```

Dataset 要求：

- baseline grader FAIL
- temporary reference fix PASS
- restore buggy baseline
- 不保留 reference solution
- 无 network / Docker / DB / external service
- behavior-based grading
- 不固定 tool trajectory

---

# 17. Workspace Isolation 真实 Bug

早期真实 Eval 中：

```text
runner_succeeded=True
outcome_passed=False
```

通过 trace 发现：

```text
WorkspaceContext.build(workspace_dir)
→ git rev-parse --show-toplevel
→ 向父目录找到 CodeAgent/.git
→ workspace.repo_root = outer repo
→ Pico.root = outer repo
```

后果：

```text
Agent 工作在 A
Grader 验证 B
```

Task1：
- Agent 修改了原 Dataset fixture
- patch 本身是正确的
- 真正 Trial workspace 没被修改
- false negative

Task2：
- Agent 在错误外层 repo 搜索 30 steps
- 没进入真实 `eventhub/` fixture
- step limit
- false negative

旧结果应标：

```text
INVALID
primary = EVAL_HARNESS
subtype = WORKSPACE_ISOLATION
```

---

# 18. Workspace Isolation Fix

已设计/实现的修复原则：

1. copy fixture 时忽略 `.git`
2. fixture fingerprint before/after
3. 每个 Trial 初始化独立 nested Git repo
4. `WorkspaceContext.build(..., repo_root_override=workspace_dir)`
5. assert repo_root == trial workspace
6. assert Git root == trial workspace
7. assert `Pico.root == trial workspace`
8. runtime refresh 继续 pin `repo_root_override=self.root`
9. fixture mutation → fail closed
10. eval trace 记录：
   - trial_workspace
   - workspace_repo_root
   - agent_root

关键表达：

> **Workspace discovery is initialization-time behavior; workspace root becomes a runtime invariant afterwards.**

---

# 19. Phase 2 Baseline System

已实现过的 Phase 2 模块：

```text
pico/evaluation/suite.py
pico/evaluation/analysis.py
pico/evaluation/reporting.py

scripts/run_eval_baseline.py
scripts/analyze_eval_baseline.py

tests/test_evaluation_phase2_baseline.py
```

功能：

```text
Dataset discovery
Dataset preflight
Repeated trials
Experiment config
Resume existing results
Result aggregation
Trace normalization
Trajectory extraction
Failure classification
CSV/JSON/HTML reporting
Task × Trial matrix
Per-trial trace drill-down
```

历史验证：

```text
81 passed
```

---

# 20. Phase 2 Baseline Artifacts

典型：

```text
artifacts/evals/<experiment-id>/
├─ experiment.json
├─ dataset_manifest.json
├─ preflight.json
├─ progress.json
├─ results.jsonl
├─ suite_errors.jsonl
├─ summary.json
├─ trials.csv
├─ failures.jsonl
├─ report.html
├─ analysis/
└─ trials/
```

Execution 与 Analysis 解耦：

```text
run_eval_baseline.py
→ 执行模型/Agent

analyze_eval_baseline.py
→ 只读 artifacts
→ 可重复生成分析
```

---

# 21. Baseline 关注指标

Capability：

```text
Trial Success Rate
```

Reliability：

```text
Reliable Task Pass Rate
```

Efficiency：

```text
Median Total Tokens
P95 Total Tokens
Median Tool Calls
P95 Tool Calls
Median Duration
P95 Duration
Tokens / Successful Trial
```

Behavior：

```text
Max-step Rate
Repeated Reads / Trial
No-verification Rate
```

Debug：

```text
Failure Distribution
```

---

# 22. Failure Classifier

高置信 deterministic rules 优先：

```text
EVAL_HARNESS
INVESTIGATION_LOOP
TOOL_EXECUTION_LOOP
NO_VERIFICATION
PREMATURE_FINALIZATION
IGNORED_NEGATIVE_EVIDENCE
INSUFFICIENT_VERIFICATION
MAX_STEPS
REPEATED_READ
MEMORY_LOW_RELEVANCE
MODEL_REASONING_OR_UNCLASSIFIED
```

不要为了自动化率强行归因。

`MODEL_REASONING_OR_UNCLASSIFIED` 应人工 review trace。

---

# 23. 为什么不自动标 CONTEXT_LOSS

Repeated read 不等于 Context Loss。

需要完整 evidence：

```text
fact 曾经存在
→ compaction/reduction
→ fact 后续不再可见
→ 模型因此错误或重读
```

否则更可能是模型调查循环。

---

# 24. 当前项目状态

当前用户已确认：

> 12 个完整 Eval Dataset 的 baseline 已经跑完。

但当前对话没有给出最终 baseline 的具体数值。

Codex 接手后必须直接读取：

```text
summary.json
trials.csv
failures.jsonl
report.html
dataset_manifest.json
experiment.json
results.jsonl
```

不要从本文档猜任何最终指标。

---

# 25. Baseline Audit 后的路线

```text
Baseline Audit
→ Manual Bad Case Review
→ Freeze Baseline v1
→ Verification Policy A/B
→ Context Stress A/B
→ Checkpoint Fault Injection
→ Memory Offline/Staleness Eval
```

---

# 26. 下一优先级：Verification Policy v1

目标不是：

```text
Final 前强制 pytest
```

而是：

> **Successful verification evidence must be newer than the latest workspace mutation before Final is accepted.**

推荐 `run_shell` machine-readable purpose：

```text
inspect
verify
modify
```

不要通过 `"pytest" in command` 猜验证意图。

建议 verification state：

```text
event_seq
last_mutation_seq
last_mutation_paths
last_verification_seq
last_verification_command
last_verification_exit_code
verified_mutation_seq
```

Invariant：

```text
Patch A
→ Verify PASS
→ Patch B
→ old verification invalid
→ 必须重新 verify
```

如果 Model 返回 Final 但没有 newer successful verification：

```text
emit final_blocked
record runtime notice
continue AgentLoop
```

---

# 27. Verification A/B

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
same 12 tasks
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

只改一个变量。

---

# 28. Context Stress 实验

另建：

```text
8 Context Stress Tasks
```

要求：

- 长 history
- 大量 tool output
- 关键事实早期出现
- 后期必须使用
- 主动触发 compaction

A/B：

```text
truncation-only
vs
structured compaction
```

指标：

```text
Task Success
Fact Retention
Input Tokens
Fallback Truncation Rate
Repeated File Reads
Tool Calls
```

---

# 29. Checkpoint Fault Injection

建议：

```text
6 tasks
```

分布：

```text
2 crash
2 workspace mutation
1 tool failure
1 capability/MCP mismatch
```

比较：

```text
restart from scratch
vs
checkpoint resume
```

指标：

```text
Resume Success Rate
Recovery Tokens
Recovery Tool Calls
Repeated Work
Recovery Latency
```

---

# 30. Memory Evaluation

Offline：

```text
20 known queries
```

指标：

```text
Recall@3
MRR
Retrieval Latency
Stale Leakage Rate
```

Ablation：

```text
BM25 only
BM25 + path/tags
full reranker
```

Staleness：

```text
File A
→ Memory A
→ File becomes B
→ Query
→ Memory A 不得继续作为当前事实
```

目标：

```text
Stale Leakage Rate = 0%
```

---

# 31. Skill / MCP 评估策略

当前不建议做大 benchmark。

优先 contract/governance tests：

- activation/deactivation persistence
- skill hash/version invalidation
- MCP collision
- resource TTL
- approval cannot be bypassed
- capability signature mismatch resume behavior

---

# 32. Trace / Observability Roadmap

建议保留：

```text
Pico Native Trace
├─ Local Analyzer
│  ├─ HTML
│  ├─ CSV
│  └─ Failure attribution
└─ Optional Exporter
   └─ OpenTelemetry / external UI
```

外部平台应是 adapter，不是 Pico internal trace schema。

---

# 33. 简历应该突出什么

推荐定位：

> **Pico：Coding Agent Runtime & Evaluation Harness**

核心故事：

```text
Agent Runtime
→ Context / Memory / Checkpoint
→ Capability Governance
→ Evaluation Harness
→ Repeated Trials
→ Trace-based Failure Attribution
→ Regression
→ A/B Runtime Improvement
```

如果只保留 5 个亮点：

1. Evaluation / Reliability
2. Context Engineering
3. Checkpoint / Recovery
4. Agent Runtime / Provider Protocol
5. Layered Memory

Skill/MCP 可合并到 Runtime/Capability Governance。

---

# 34. 关键实验矩阵

```text
Module             Dataset                     Experiment
-----------------------------------------------------------------
Coding Capability  12 Coding Core              Baseline × 3 trials
Verification       same 12 Coding Core         guard OFF vs ON
Context            8 Context Stress            truncation vs compaction
Memory             20 offline + long tasks     retrieval ablation
Checkpoint         6 Fault Injection           restart vs resume
```

所有简历数字必须来自真实 artifacts。

---

# 35. Codex 接手后的第一步

必须先执行：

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

再读取最新 baseline artifacts。

---

# 36. Codex 需要从 Baseline 中提取

```text
total tasks
total trials
valid/invalid
Trial Success Rate
Reliable Task Pass Rate
Median/P95 tool calls
Median/P95 tokens
Tokens per successful trial
Max-step rate
Failure distribution
Stable-pass tasks
Unstable tasks
Stable-fail tasks
Manual-review cases
```

并生成：

```text
docs/coding-core-baseline-v1-analysis.md
```

---

# 37. 当前不允许大范围改动

在 baseline freeze 前，不要：

- 重写 AgentLoop
- 换模型
- 改 Dataset
- 增加 max_steps
- 同时改 Context + Memory + Verification
- 针对单个 task hardcode
- 把 INVALID 算成 FAIL
- 用 fixed tool sequence grading
- 用 LLM judge 替代 deterministic tests

---

# 38. Bad Case Review 模板

```text
Task ID:
Trial ID:

Validity:
Runner status:
Stop reason:
Grader result:

Workspace changed?
Changed files?

Trajectory:
read/search/patch/verify/final

Verification:
executed?
latest result?

Context:
compacted?
over budget?
history loss?

Memory:
retrieved?
low relevance?
stale?

Primary failure:
Secondary failure:

Evidence:
- ...
- ...

Suggested fix:
- ...
```

Failure attribution 顺序：

```text
1. Eval validity
2. Tool/runtime correctness
3. Verification
4. Investigation/tool selection
5. Model reasoning
6. Context/Memory（需要明确 evidence）
```

---

# 39. 关键面试表达

> **The evaluation harness drives the production runtime instead of reimplementing it.**

> **Compaction is persistent state lifecycle management; truncation is request-level overload protection.**

> **History describes what happened; Capability State determines what is active now.**

> **Skill is how to do; Memory is what was learned.**

> **Wire/API protocol determines Runtime Client type, not vendor identity.**

> **Metadata should rerank relevance, not manufacture relevance.**

> **Eval failure is not automatically model failure.**

> **A successful mutation proves an action executed; it does not prove the task is complete.**

> **Verification evidence must be newer than the latest mutation.**

---

# 40. 当前必须由源码确认的未知项

Codex 不得假设：

- 当前 branch / HEAD
- baseline 最终真实数字
- Verification Guard 是否已经 merge
- Workspace Isolation Fix 当前具体实现
- Memory relevance gate 是否已改
- Checkpoint technical debt 是否已解决
- Phase2 report schema 当前最终字段

必须以源码、Git、tests、artifacts 为准。

---

# 41. 当前优先级

```text
P0  Baseline Audit
P0  Manual Bad Case Review
P0  Freeze baseline artifacts

P1  Verification Policy A/B

P2  Context Stress A/B
P2  Checkpoint Fault Injection
P2  Memory Offline/Staleness Eval

P3  OTel/Phoenix adapter
P3  Public benchmark integration
```

---

# 42. 最终原则

Pico 当前最应该强化的是：

```text
可测量
可解释
可恢复
可治理
可回归
```

长期技术主线：

> **Evaluation-driven Agent Runtime Engineering**
