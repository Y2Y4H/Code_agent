# Pico Agent Runtime Upgrade

本目录记录基于上传 Pico 快照完成的四个面试导向 Runtime 改造。目标不是把 Pico 重写成重型框架，而是在保留同步、显式注册、标准库为主的前提下，补齐清晰的类型边界、流式完成语义、原生工具调用和副作用幂等。

## Git 提交结构

上传包包含未提交工作区，因此先用一个 baseline Commit 冻结用户提供的源码，再提交四项独立改造：

| 类型 | Commit | 内容 |
|---|---|---|
| Baseline | `81ccdc4` | 冻结上传的 Pico 工作区快照 |
| PR 1 | `57dd905` | 统一 `ToolDefinition` 与 JSON Schema 校验 |
| PR 2 | `67a1f29` | 类型化 `ModelResponse` 与 `AgentDecision` |
| PR 3 | `a402e86` | 类型化 Streaming Event、SSE Decoder 与 Accumulator |
| PR 4 | `1bfad0d` | OpenAI 原生 Tool Calling、能力协商与 Tool Call 幂等 |

## 改造后的主链路

```text
ModelRequest
    ↓
Provider Adapter
    ↓
ModelEvent stream
    ↓
ResponseAccumulator
    ↓ 只有 terminal event 后才能 finalize
ModelResponse
    ↓
AgentDecisionParser
    ↓
ToolDecision / FinalDecision / RetryDecision
    ↓
ToolExecutor
    ↓
JSON-Schema arguments + runtime preconditions
    ↓
ToolCallJournal at-most-once guard
```

## 设计原则

1. **单一事实源**：工具描述、Schema、风险、示例和 Runner 收敛到 `ToolDefinition`。
2. **响应与决策分离**：Provider 描述模型产物，Runtime 决定控制流。
3. **完成边界明确**：Delta 只能观察，终止事件之后才能提交。
4. **渐进兼容**：OpenAI-compatible 使用原生工具；Anthropic/Ollama 暂时保留文本协议。
5. **不过分工程化**：同步 `Iterator`、JSON Schema 子集和单 Run Journal，避免引入分布式 Runtime。
6. **可 Benchmark**：每个新增边界都有 Deterministic Test 和 Fault Case。

## 文档导航

- [原设计与现设计对比](design-comparison.md)
- [改进后的设计分析](architecture-analysis.md)
- [Benchmark 与验证方案](benchmark-and-validation.md)
- [面试高频问题](interview-guide.md)
- [Git 维护与交付说明](git-maintenance.md)

## 快速验证

```bash
python -m pytest -q tests/test_tools.py tests/test_tool_executor.py
python -m pytest -q tests/test_model_runtime_types.py
python -m pytest -q tests/test_streaming_runtime.py
python -m pytest -q tests/test_native_tools_and_idempotency.py
```

完整项目共收集 `150` 个测试；本次交付按测试组运行，全部通过。
