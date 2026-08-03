# 四个 PR：原始设计与升级设计对比

## PR 1：Typed Tool Definitions

### 原始设计

工具能力分散在多个结构中：

```text
BASE_TOOL_SPECS     → Prompt 展示 Schema、风险、描述
TOOL_EXAMPLES       → 示例
_TOOL_RUNNERS       → 执行函数
validate_tool()     → 参数和环境校验
prompt_prefix.py    → 再次解释工具
```

原 Schema 是展示字符串：

```python
{"path": "str", "start": "int=1", "end": "int=200"}
```

它无法直接提供给 Provider 原生 Function Calling，也无法作为机器校验的统一来源。

### 升级设计

新增 `ToolDefinition`：

```python
@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict       # JSON Schema
    risky: bool
    runner: Callable
    example: str
```

同一份定义用于：

```text
Prompt Rendering
Provider Native Tool Schema
Runtime Shape Validation
Tool Signature / Checkpoint Identity
Examples
Tool Execution
```

参数校验拆成两层：

```text
JSON Schema 子集：类型、必填、默认值、范围、额外字段
Runtime Precondition：路径、文件存在、Patch 唯一命中、Delegate 深度
```

### 关键收益

- 解决 Schema / Validator / Provider 定义漂移。
- 默认参数被规范化，重复调用比较使用规范化参数。
- Tool Signature 使用机器 JSON Schema；约束变化会使旧 Checkpoint 失效。
- Prompt 示例从有效工具动态生成，`allowed_tools` 隐藏的工具不会继续出现在示例中。

### 有意保留的边界

- 实现 JSON Schema 的必要子集，不实现完整 Draft 规范。
- 不做插件自动发现和复杂依赖注入。
- 保持零运行时第三方依赖。

---

## PR 2：Typed Model Responses and Decisions

### 原始设计

```python
raw = model_client.complete(...)       # str
metadata = model_client.last_completion_metadata
kind, payload = agent.parse(raw)
```

问题：

- 文本与 Usage 使用不同通道传递。
- `last_completion_metadata` 是可变共享状态，并发时可能串请求。
- Provider 响应、工具动作和最终答案都被压缩为字符串。
- Parser 错误只有粗粒度 `retry`。

### 升级设计

新增：

```python
ModelRequest
ModelResponse
ModelToolCall
Usage
```

以及：

```python
ToolDecision
FinalDecision
RetryDecision
AgentDecisionParser
```

AgentLoop：

```text
ModelResponse
    ↓
AgentDecisionParser
    ↓
Typed Decision
```

### Strict 与 Compatibility

- `strict_model_output=True`：普通文本、未闭合块、混合动作都会拒绝。
- 默认兼容模式：保留本地模型直接返回普通 Final 文本的旧行为。
- 原有 `Pico.parse()` 保留为兼容 API，新 AgentLoop 使用类型化 Parser。

### 错误分类

```text
empty_response
unclosed_block
ambiguous_output
unexpected_outer_text
invalid_json
missing_tool_name
arguments_not_object
mixed_tool_and_text
multiple_tool_calls
```

### 关键收益

- Provider 数据与 Agent 控制决策解耦。
- Usage、Response ID、Finish Reason 成为响应对象的一部分。
- 错误可观测、可统计、可针对性 Repair。
- 兼容现有 Client 和外部 API，避免一次性破坏升级。

---

## PR 3：Streaming Events and Accumulator

### 原始设计

OpenAI-compatible 即使接收到 SSE，也执行：

```python
body_text = response.read().decode("utf-8")
```

随后按 `data:` 行拆字符串。它属于：

```text
SSE Wire Format + Buffered Application API
```

主要风险：

- 不支持 SSE 多行 `data:`。
- 无类型化事件。
- EOF 前收到部分 `<final>` 时，旧容错 Parser 可能误判完成。
- 无法区分 Provider Error 与模型格式错误。

### 升级设计

新增事件：

```text
ResponseStarted
TextDelta / TextCompleted
ToolCallStarted
ToolArgumentsDelta / ToolCallCompleted
UsageUpdated
ResponseCompleted / ResponseFailed
KeepAlive / UnknownEvent
```

新增标准感知的 `SSEDecoder`：

- 增量 UTF-8 解码；
- 支持 Chunk Boundary；
- 支持多行 `data:`；
- 识别 `event`、`id`、`retry`；
- 空行是 SSE Frame 的提交边界；
- EOF 不自动提交未终止 Frame。

新增 `ResponseAccumulator`：

```python
if not self.completed:
    raise IncompleteModelResponseError(...)
```

### 关键收益

- Transport Chunk 与语义 Event 分离。
- Delta 可用于 Trace，但不能直接成为 Tool Action。
- 只有 `ResponseCompleted` 才产出完整 `ModelResponse`。
- AgentLoop 将流失败记录为独立故障，不误当 Final。

### 有意保留的边界

- 使用同步 Generator，不全量迁移 `asyncio`。
- 暂不实现浏览器 SSE Server、Backpressure Queue 和断点续传。
- Provider 是否支持恢复必须由 Provider 能力声明。

---

## PR 4：Native Tool Calls and Idempotency

### 原始设计

所有 Provider 都被要求在文本里生成：

```xml
<tool>{"name":"read_file","args":{...}}</tool>
```

重复防护只比较最近两次 `name + args`：

```python
repeated_tool_call(name, args)
```

它不能识别 Provider 对同一个 Tool Call 的网络重放，也不能跨恢复使用稳定身份。

### 升级设计

新增 `ModelCapabilities`：

```python
streaming
native_tools
structured_output
prompt_cache
```

当前能力矩阵：

| Provider | Streaming Runtime | Native Tools |
|---|---:|---:|
| OpenAI-compatible | 是 | 是 |
| Fake Client | 可注入事件 | 默认否，可测试开启 |
| Anthropic-compatible | Buffered Adapter | 文本兼容 |
| Ollama | Buffered Adapter | 文本兼容 |

OpenAI 请求将 `ToolDefinition.parameters` 编码为原生 Function Schema：

```json
{
  "type": "function",
  "name": "read_file",
  "parameters": {"type": "object", "properties": {}},
  "strict": true
}
```

原生事件被转换为 `ModelToolCall`，AgentLoop 无需理解 OpenAI 事件字段。

### 协议感知 Prompt

- Native Provider：提示模型使用 Provider Function Tools，不输出文本 `<tool>`。
- Text Provider：继续使用 Pico 的 `<tool>/<final>` 兼容协议。

### ToolCallJournal

幂等键：

```text
response_id + call_id
```

Journal 落盘到：

```text
.pico/runs/<run_id>/tool_calls.jsonl
```

重复 Tool Call 返回已记录结果，并增加：

```json
{"idempotent_replay": true}
```

### 关键收益

- 原生 Tool Calling 和文本 Fallback 可以渐进共存。
- Provider 能力由 Runtime 协商，不强求所有 Provider 一次到位。
- 同一 Call ID 的副作用在单次 Run 内至多提交一次。
- Tool Trace 保存 `response_id` 与 `call_id`，便于重放和审计。

### 有意保留的边界

`ToolCallJournal` 是单进程、单 Run 的 at-most-once Guard，不是分布式 Exactly Once。多进程扩展需要：

- 数据库唯一键；
- 事务状态；
- Lease / Lock；
- Outbox / Inbox；
- 副作用目标自身的 Idempotency Key。
