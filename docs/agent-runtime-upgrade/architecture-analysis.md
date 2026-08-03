# 改进后的设计分析

## 1. 分层职责

### Provider Adapter

负责：

- HTTP 请求；
- Provider Payload；
- SSE / JSON 解码；
- 原生 Tool Event 映射；
- 输出统一 `ModelEvent`。

不负责：

- 决定是否执行工具；
- Allowed Tools；
- 审批；
- Workspace 副作用。

### ResponseAccumulator

负责：

- 累积文本 Delta；
- 累积 Tool Arguments；
- Usage；
- Terminal 状态；
- 构建完整 `ModelResponse`。

它是模型响应的 Commit Boundary。

### AgentDecisionParser

负责：

- Native Tool Call → `ToolDecision`；
- Text Protocol → `ToolDecision / FinalDecision`；
- 格式失败 → `RetryDecision`。

它不执行工具，也不检查工具权限。

### ToolExecutor

负责：

```text
allowed_tools
→ tool existence
→ JSON shape validation
→ runtime precondition
→ no-progress duplicate check
→ risk approval
→ workspace snapshot
→ runner
→ diff / memory / trace
```

### ToolCallJournal

负责模型调用身份的重放保护，不替代重复轨迹检测：

- `repeated_tool_call`：防止模型在不同 Call ID 下无进展循环；
- `ToolCallJournal`：防止同一个 Provider Call ID 被重复提交。

## 2. 为什么没有使用 Pydantic

流行 Runtime 常使用 Pydantic 自动生成 Schema。Pico 原项目无运行时依赖，为保持“小型、可读、可审计”的定位，本改造实现了受控 JSON Schema 子集。

面试中可以这样解释：

> 在产品项目中我更倾向使用成熟 Schema Validator；在 Pico 这个教学型 Harness 中，保留零依赖能让校验边界完全可见。关键不是重复发明 JSON Schema，而是证明 Provider、Prompt 与 Executor 共用同一事实源。

## 3. 为什么不全异步

同步 `Iterator[ModelEvent]` 已经能够表达：

- 增量事件；
- 完成边界；
- Fault Injection；
- UI/Trace Callback；
- Provider 适配。

全异步只有在以下需求出现时更有价值：

- 多模型并发；
- 多 Agent 并发；
- Web 服务长连接；
- 异步工具；
- Backpressure 与取消传播。

当前不引入这些复杂度，使面试重点保持在 Runtime 语义，而不是框架样板代码。

## 4. Fail-closed 与兼容性的平衡

严格自动化环境可创建：

```python
Pico(..., strict_model_output=True)
```

本地模型默认兼容模式，避免因模型偶尔漏写 `<final>` 造成完全不可用。

重要区别：

- **传输不完整**始终 Fail Closed；
- **完整响应但格式兼容**可以由配置决定。

网络 EOF 不能通过兼容模式变成成功，这是升级后的安全不变量。

## 5. 多模型适配策略

使用 Capability Negotiation，而不是最低公共分母：

```text
Native Provider
    → JSON Schema Tools
    → Typed Tool Events

Legacy / Local Provider
    → Text Protocol
    → Strict or Compatible Parser
```

这种设计比“所有 Provider 都伪装成完全一致”更诚实。Provider 差异在 Adapter 内部存在，但 AgentLoop 的决策模型保持统一。

## 6. Checkpoint 与 Tool Signature

工具签名改为散列机器 JSON Schema，包括范围和约束。如下变化现在会改变签名：

```text
timeout maximum: 120 → 30
additionalProperties: true → false
required fields change
```

因此恢复时，旧 Checkpoint 不会在不同工具合同下被静默接受。

## 7. 仍可继续改进的地方

按优先级：

1. Anthropic 原生 Tool Streaming Adapter；
2. Ollama `/api/chat` NDJSON Tool Adapter；
3. Tool Result 使用 Provider 原生消息关联；
4. Response Sequence 去重和 Gap 检测；
5. Durable Journal 的事务状态；
6. 取消传播和 Idle Timeout；
7. Parallel Tool Calls 的明确调度语义。

不建议下一步直接做多 Agent 或分布式队列，应先通过真实模型 Benchmark 验证 Typed Runtime 的实际收益。
