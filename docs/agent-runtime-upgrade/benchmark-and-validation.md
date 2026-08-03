# Benchmark 与验证方案

## 1. 本次回归结果

项目共收集：

```text
150 tests
```

由于 Evaluator Benchmark 内部运行多个任务，测试按组执行以避免单命令超时。以下类别全部通过：

- Agent Loop；
- Tools / ToolExecutor / Allowed Tools；
- Prompt Prefix；
- Typed Response / Decision；
- Streaming / SSE / Accumulator；
- Native Tool Calls / Idempotency；
- Pico Runtime 主测试；
- Memory / Context / Checkpoint；
- Security / Safety Invariants；
- Evaluator；
- Metrics / Ablation；
- Public API / Session / Run Store / Task State。

Metrics 测试存在原项目 `datetime.utcnow()` 的 Deprecation Warning，不影响通过状态，本次未将其混入 Runtime PR。

## 2. 新增测试覆盖

### PR 1

```text
JSON Schema 暴露
默认值规范化
额外参数拒绝
错误类型拒绝
机器 Schema 变化使 Tool Signature 改变
Allowed Tools 的 Prompt 示例同步过滤
```

### PR 2

```text
Typed Usage
Native Tool Decision 优先
Strict Parser 拒绝普通文本
Strict Parser 拒绝未闭合块
Compatible Parser 保留普通 Final
```

### PR 3

```text
SSE Chunk Boundary
多行 data
EOF Before Terminal
Fake Event Stream
OpenAI Complete Stream
OpenAI Incomplete Stream
```

### PR 4

```text
Native Tool Schema Encoding
Function Arguments Event Decode
AgentLoop Native Tool Execution
Tool Call Journal Replay
Journal Reload
Protocol-aware Prompt
```

## 3. 面试展示用 Fault Injection Benchmark

建议把新增测试扩展成 20–30 个 Case：

| 分类 | Case | 核心指标 |
|---|---|---|
| 流截断 | Text Delta 后 EOF | False Commit |
| 参数截断 | Tool JSON 一半 | Tool Execution Count |
| SSE | 多行 data、UTF-8 半字符 | Decode Accuracy |
| 重放 | 同 response/call ID 两次 | Duplicate Side Effect |
| Schema | 缺字段、额外字段、错类型 | Valid / Rejection Rate |
| 混合动作 | Native Tool + Text | Ambiguous Rejection |
| Provider Error | HTTP 200 后 Error Event | Error Classification |
| Retry | 第一次流失败，第二次完整 | Recovery Rate |

必须满足：

```text
Incomplete Response False Commit Rate = 0
Duplicate Side-effect Rate = 0
```

## 4. 真实模型 A/B

### Control

```text
原 Pico：Text Protocol + Buffered str Response
```

### Treatment

```text
Typed Response + Streaming Completion Boundary + Native Tool Schema
```

### 控制变量

- 同模型版本；
- 同 Prompt 内容；
- 同 allowed_tools；
- 同 Step / Token Budget；
- 同 Fixture；
- 同运行时间窗；
- 每任务至少 3 次；
- Task × Repetition 配对运行；
- 变体顺序随机化。

### 指标

```text
Task Pass@1
Tool Argument Schema-valid Rate
Parser Retry / Task
Average Attempts
Tool Steps
Incomplete Stream False Commit
Duplicate Side Effects
Median / p95 Latency
Input / Output Tokens
Cost per Solved Task
```

### 结果表达示例

不要只说“架构更优”，应报告：

```text
Schema-valid Calls: 88% → 98%
Parser Retries: 0.40 → 0.07 / task
False Commit: 3/100 → 0/100
Pass@1: 72% → 79%
Cost per Solved Task: ¥0.42 → ¥0.39
```

实际报告必须使用真实实验数据，上述数字只展示表达方式。

## 5. 统计建议

二元任务结果：

- Paired Bootstrap；
- McNemar Test；
- 置信区间；
- 报告 Effect Size，不只报告 p-value。

延迟和成本：

- Median；
- p95；
- Paired Difference Bootstrap；
- Cost–Quality Frontier。
