# Agent Runtime 面试问题与回答要点

## 1. 为什么要把 `complete() -> str` 改成 `ModelResponse`？

回答要点：

- 字符串无法表达 Tool Call ID、Finish Reason、Usage 和完整状态；
- `last_completion_metadata` 是隐式可变副通道，并发不安全；
- 类型化响应使 Provider 适配和 Agent 控制流解耦；
- 为 Streaming、Native Tool Call、Tracing 提供稳定扩展点。

Pico 代码：`pico/model_types.py`、`pico/agent_loop.py`。

## 2. Provider Response 与 Agent Decision 为什么要分开？

Provider Response 是事实：模型生成了文本或工具调用。Agent Decision 是策略：Runtime 是否接受、重试、执行或结束。分开之后，权限、Schema 和严格模式不需要进入 Provider Adapter。

## 3. Tool Arguments Delta 为什么不能立即执行？

Delta 可能只有：

```json
{"command":"rm
```

参数尚未完整、无法 Schema 校验，也可能在后续 Delta 改变。必须等 Tool Call 完成，并且整个响应达到 Provider Terminal Boundary 后再提交。

## 4. EOF 为什么不等于完成？

EOF 可能来自代理断连、服务器异常或超时。只有 Provider 的 `response.completed` 等语义终止事件能证明生成完整。Pico 的 `ResponseAccumulator.finalize()` 在没有终止事件时抛 `IncompleteModelResponseError`。

## 5. Buffered 与 Streaming Abstraction 的差别？

- Buffered：调用者最终只拿完整结果；
- Streaming Transport + Buffered API：底层收事件，SDK 内累积后返回完整结果；
- Streaming Abstraction：上层消费 `Iterator[ModelEvent]`。

Pico 现在同时具备事件层和 `complete_response()` 聚合层。

## 6. 为什么没有直接把 Pico 全改成 Async？

同步 Generator 已经能验证事件语义和完成边界。全异步会引入取消、任务组、并发 Tool 和 Backpressure 等额外复杂度，但当前 Benchmark 尚不能证明这些复杂度有收益。

## 7. 为什么不用 Pydantic？

Pydantic 是生产环境的好选择，但 Pico 原项目无运行时依赖。本改造实现 JSON Schema 必要子集，让事实源和校验逻辑完全可读。若进入业务系统，可把 `validate_json_arguments` 替换成成熟 Validator，其他架构不变。

## 8. JSON Schema 与 Runtime Precondition 有什么区别？

- Schema：类型、必填、范围、默认值、额外字段；
- Precondition：路径是否越界、文件是否存在、Patch 是否唯一命中。

前者 Provider-neutral，后者依赖 Workspace 状态。

## 9. 为什么 Tool Signature 要包含完整 JSON Schema？

工具最大超时或必填字段变化后，旧 Checkpoint 的运行合同已经不同。只散列人类展示签名会漏掉约束变化，因此 Pico 改为散列机器 Schema。

## 10. Strict Structured Output 和兼容模式如何选择？

自动化和评测使用 Strict；本地弱模型可使用 Compatibility。无论哪种模式，传输不完整都 Fail Closed。格式兼容和网络完整性不能混为一谈。

## 11. Native Tool Calling 比文本 `<tool>` 好在哪里？

- Provider 给出独立 Tool Call ID；
- 参数有结构化事件；
- 减少 XML/JSON 标签转义；
- 可使用 Strict Schema；
- 更容易做幂等和 Trace。

但不能假设所有 Provider 都同等支持，因此需要 Capability Negotiation 和 Fallback。

## 12. 为什么当前只允许每回合一个 Tool Call？

Pico 的 Loop、审批、Workspace Diff 和 Checkpoint 都围绕单动作提交。直接支持多个并行写操作会产生依赖和冲突。先明确拒绝多个 Tool Call，比不可靠地并行执行更安全。

## 13. `repeated_tool_call` 与 `ToolCallJournal` 有何区别？

- `repeated_tool_call`：检测模型使用不同调用身份重复相同动作，解决无进展循环；
- Journal：检测同一个 Provider Call ID 被网络或恢复重放，解决副作用重复提交。

两者是不同故障模型。

## 14. 这算 Exactly Once 吗？

不算。它是单 Run 的 at-most-once Guard。分布式 Exactly Once 需要事务存储、唯一键、Outbox/Inbox，以及外部服务自身支持 Idempotency Key。

## 15. SSE 解析为什么不能简单 `splitlines()`？

SSE Event 由空行分隔，一个 Event 可有多条 `data:`，网络 Chunk 也可能切在 UTF-8 字符或字段中间。必须先做增量字节解码和 Frame 组装，再解析 JSON。

## 16. Provider 返回未知事件怎么办？

遵循向前兼容原则，映射为 `UnknownEvent` 并记录 Trace，不因未知非关键事件崩溃；但未知事件不能被当成完成信号。

## 17. 如何处理 Provider Error？

区分：

- HTTP Error；
- 流中 `ResponseFailed`；
- EOF Before Completed；
- Model Output Format Error；
- Tool Runtime Error。

它们的重试和诊断策略不同。

## 18. 为什么 Prompt 也要感知 Native Tools？

如果请求已经传入 Function Tools，但 Prompt 仍要求输出 `<tool>` 文本，会产生协议冲突。Pico 根据 Client Capability 生成协议一致的稳定 Prefix。

## 19. 如何证明升级有效？

三层验证：

1. Deterministic Contract Tests；
2. Fault Injection Benchmark；
3. 相同模型、任务和预算下的 Paired A/B。

核心指标是 Schema-valid Rate、Retry Count、False Commit、Duplicate Side Effect 和 Pass@1。

## 20. 这次设计哪里刻意没有做？

- 不全异步；
- 不做 Parallel Tool DAG；
- 不实现完整 JSON Schema；
- 不自研分布式 Exactly Once；
- 不一次支持全部 Provider Native Tools。

面试中应说明这是基于当前项目规模和 Benchmark 的范围控制，而不是不知道这些问题。

## 21. 下一步最值得做什么？

优先加入 Anthropic Native Tool Streaming，并用同一组 Provider Parity Tests 验证。其次增加取消传播、Idle Timeout 和真实模型 A/B，而不是先堆 Multi-Agent。
