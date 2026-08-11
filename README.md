# pico

`pico` 是一个面向代码仓库的轻量本地 coding agent。它直接跑在终端里，先看当前工作区，再用一组受约束的工具去读文件、改文件、跑命令，并把会话状态保存在本地 `.pico/` 目录里。

它更像一个能在仓库里持续工作的命令行助手，不是纯聊天窗口。你可以拿它做代码排查、测试修复、仓库分析，或者让它在当前项目里执行一次性的工程任务。

## 适合做什么

- 在本地仓库里排查测试失败
- 读取当前代码结构并给出修改建议
- 基于现有文件做小步迭代，而不是脱离仓库空想
- 在会话中保留上下文，支持继续上一次工作

## 主要特性

- 包名是 `pico`
- CLI 命令是 `pico`
- 模块入口是 `python -m pico`
- 会话保存在 `.pico/sessions/`
- 每次运行的工件保存在 `.pico/runs/<run_id>/`
- runtime 只保留三类模型适配器：
  - Ollama
  - OpenAI-compatible（支持 Responses API 与 Chat Completions 两种 wire style）
  - Anthropic-compatible Messages API
- DeepSeek、right.codes 和其他兼容服务通过上述协议适配器接入，不新增 vendor-specific client

## 使用截图

CLI 帮助信息：

![pico help](assets/screenshots/pico-help.png)

启动界面：

![pico start](assets/screenshots/pico-start.png)

REPL 内置命令与会话路径：

![pico repl](assets/screenshots/pico-repl.png)

## 安装

需要 Python 3.10+。

如果你用 `uv`，直接安装依赖：

```bash
uv sync
```

如果你已经在自己的 Python 环境里工作，也可以直接装成可编辑模式：

```bash
pip install -e .
```

## 快速开始

在当前仓库里启动交互模式。默认使用本地 Ollama：

```bash
uv run pico
```

如果使用远程兼容模型，请显式选择协议适配器，例如 `--provider openai` 或 `--provider anthropic`。

指定另一个工作目录：

```bash
uv run pico --cwd /path/to/repo
```

直接跑一次性任务：

```bash
uv run pico "inspect the test failures and propose a fix"
```

如果当前环境已经安装过包，也可以直接这样启动：

```bash
python -m pico
```

## Skill 与 MCP Capability Runtime

这一版 Pico 新增统一 Capability Runtime，但不会在 `AgentLoop` 里增加
`if skill` / `if mcp` 分支：

```text
SkillRegistry ──────┐
Local Tools ────────┼─> CapabilityRuntime ─> ToolDefinition ─> ToolExecutor
MCP Tools/Resources ┘
```

### Agent Skills

项目 Skill 默认从下面两个目录发现：

```text
.agents/skills/<skill-name>/SKILL.md
.pico/skills/<skill-name>/SKILL.md
```

`SKILL.md` 示例：

```markdown
---
name: code-review
description: Review code changes for correctness, security and regressions.
allowed-tools: read_file run_shell
metadata:
  version: "1.0"
---

1. Inspect the changed implementation.
2. Find correctness/security risks before style issues.
3. Run focused validation.
4. Return findings ordered by severity.
```

Pico 使用 progressive disclosure：基础 Prompt 只放 Skill 的 name/description；
模型判断任务匹配后调用 `activate_skill`，下一轮才注入完整 Skill instructions；
Skill 目录下的 references/scripts/assets 继续通过 `read_skill_resource` 按需读取。

`allowed-tools` 只是 Skill 的工作流提示，**不会授予权限**。真正权限仍由
ToolExecutor、`--approval`、read-only 和 tool allowlist 强制执行。

REPL：

```text
/skills
/skill code-review
```

需要关闭 Skill：

```bash
uv run pico --disable-skills
```

### MCP

MCP Server 配置位于工作区：

```text
.pico/mcp.json
```

例如 HTTP Server：

```json
{
  "servers": {
    "github": {
      "transport": "http",
      "url": "https://example.com/mcp",
      "headers": {
        "Authorization": "Bearer ${GITHUB_MCP_TOKEN}"
      },
      "read_only_tools": ["get_pr", "search_code"],
      "blocked_tools": ["delete_repository"],
      "timeout": 20
    }
  }
}
```

也支持 stdio：

```json
{
  "servers": {
    "local-analysis": {
      "transport": "stdio",
      "command": ["python", "tools/local_mcp_server.py"],
      "env": {
        "ANALYSIS_TOKEN": "${LOCAL_ANALYSIS_TOKEN}"
      },
      "read_only_tools": ["inspect"]
    }
  }
}
```

MCP Tool 会被转换成统一 Pico Tool：

```text
server=github, tool=search_code
        ↓
mcp.github.search_code
        ↓
ToolDefinition(origin=mcp, source=github, effect=external_read)
```

安全策略默认 fail-closed：除非本地 `.pico/mcp.json` 明确将某个工具列在
`read_only_tools`，外部 MCP Tool 都视为高风险外部写能力，并继续经过 Pico
原有审批策略。Server 自己返回的 annotations 不会自动降低风险。

MCP Resource 不会自动全部注入 Prompt。模型可先调用 `mcp_list_resources`，再用
`mcp_read_resource` 按需读取；读取结果进入完整 Tool History，并可提纯为带
URI/content hash/TTL provenance 的 Memory。

REPL：

```text
/mcp
```

关闭 MCP：

```bash
uv run pico --disable-mcp
```

完整设计见 `docs/capability-runtime/`，可复制的示例位于
`examples/capabilities/`。

## 模型后端

Pico 把 **模型厂商** 和 **API 协议** 分开处理。

Runtime 只接受三种 client：

```text
OllamaModelClient
OpenAICompatibleModelClient
AnthropicCompatibleModelClient
```

`DeepSeek`、`right.codes`、企业网关或其他模型服务只是具体的 model/base URL/key 配置，不会在 Runtime 中新增第四种 client。

配置优先级：

```text
显式 CLI 参数 > .env 里的 PICO_* 变量 > 兼容环境变量 > 代码默认值
```

Provider 选择：

```text
--provider > PICO_PROVIDER > 默认 ollama
```

允许值只有：

```text
ollama
openai
anthropic
```

`.env` 会在构建 model client 前加载。API key 只从环境变量读取；模型名和 base URL 可以用 `--model`、`--base-url` 临时覆盖。

### DeepSeek：走 OpenAI-compatible Chat Completions

DeepSeek 官方 OpenAI 格式入口使用 `/chat/completions`，因此应配置为 `openai` client + `chat_completions` wire style：

```bash
PICO_PROVIDER=openai
PICO_OPENAI_API_STYLE=chat_completions
PICO_OPENAI_API_BASE=https://api.deepseek.com
PICO_OPENAI_API_KEY="your-deepseek-key"
PICO_OPENAI_MODEL=deepseek-v4-pro
PICO_OPENAI_EXTRA_BODY_JSON='{"thinking":{"type":"disabled"}}'
```

启动：

```bash
uv run pico
```

也可以一次性覆盖：

```bash
uv run pico \
  --provider openai \
  --api-style chat_completions \
  --base-url https://api.deepseek.com \
  --model deepseek-v4-pro \
  --extra-body-json '{"thinking":{"type":"disabled"}}'
```

`OpenAICompatibleModelClient` 会把 Chat Completions 返回的 `content / tool_calls / finish_reason / usage / reasoning_content metadata` 统一转换成 `ModelResponse`。当前 Chat Completions 默认不向 AgentLoop 宣告 native tool capability；Pico 使用自己的文本 Tool Protocol，以避免不同兼容厂商对 assistant/tool continuation 的额外要求。

### DeepSeek：走 Anthropic-compatible Messages

同一个 DeepSeek 模型也可以通过 Anthropic-compatible endpoint 使用：

```bash
PICO_PROVIDER=anthropic
PICO_ANTHROPIC_API_BASE=https://api.deepseek.com/anthropic
PICO_ANTHROPIC_API_KEY="your-deepseek-key"
PICO_ANTHROPIC_MODEL=deepseek-v4-pro
PICO_ANTHROPIC_EXTRA_BODY_JSON='{"thinking":{"type":"disabled"}}'
```

这时由 `AnthropicCompatibleModelClient` 负责把 `text / thinking / tool_use / stop_reason / usage` 转成统一 `ModelResponse`。

`supports_native_tools=False` 只表示 Pico 当前不会主动使用 Anthropic-native tool continuation；parser 仍然能够把服务端返回的 `tool_use` 转成 `ModelToolCall`。

### OpenAI-compatible：Responses API

默认 `openai` 配置仍面向支持 `/responses` 的 endpoint：

```bash
PICO_PROVIDER=openai
PICO_OPENAI_API_STYLE=responses
PICO_OPENAI_API_BASE=https://www.right.codes/codex/v1
PICO_OPENAI_API_KEY="your-key"
PICO_OPENAI_MODEL=gpt-5.4
```

Responses style 保留 Streaming、Native Tool Calling 和已知兼容网关的 Prompt Cache 能力。

### 通用 vendor 扩展字段

不同兼容服务经常需要额外 body 参数，例如 `thinking` 或 `reasoning_effort`。Pico 不为每个厂商建立新 client，而是提供通用扩展：

```text
PICO_OPENAI_EXTRA_BODY_JSON
PICO_ANTHROPIC_EXTRA_BODY_JSON
--extra-body-json
```

示例：

```bash
PICO_OPENAI_EXTRA_BODY_JSON='{"thinking":{"type":"disabled"},"reasoning_effort":"high"}'
```

扩展字段不能覆盖协议适配器拥有的核心字段，如 `model`、`messages/input`、`max_tokens`、`stream`、`tools`，避免 vendor 配置破坏统一接口合同。

### Anthropic-compatible

默认：

```bash
PICO_PROVIDER=anthropic
PICO_ANTHROPIC_API_BASE=https://www.right.codes/claude/v1
PICO_ANTHROPIC_API_KEY="your-key"
PICO_ANTHROPIC_MODEL=claude-sonnet-4-6
```

如果 right.codes 的两种协议共用一把 key，可以使用：

```bash
PICO_RIGHT_CODES_API_KEY="your-right-codes-key"
```

### Ollama

```bash
ollama serve
ollama pull qwen3.5:4b
uv run pico --provider ollama --model qwen3.5:4b
```

### 迁移旧 DeepSeek 配置

旧配置：

```text
PICO_PROVIDER=deepseek
PICO_DEEPSEEK_*
```

已经不再作为 CLI/runtime client 类型使用。请选择一个兼容协议并映射到对应的 generic 配置：

```text
DeepSeek OpenAI format
→ PICO_PROVIDER=openai
→ PICO_OPENAI_API_STYLE=chat_completions

DeepSeek Anthropic format
→ PICO_PROVIDER=anthropic
```

这样 AgentLoop 永远只面向统一的 `ModelRequest / ModelResponse`，不会出现 DeepSeek、Qwen、Claude、GPT 等厂商分支泄漏到 Runtime 的情况。


## 常用交互命令

- `/help`：查看内置命令
- `/memory`：查看提炼后的工作记忆
- `/session`：查看当前会话文件路径
- `/reset`：清空当前会话状态
- `/exit` 或 `/quit`：退出 REPL

## 安全与持久化

`pico` 不会默认把所有动作都放开。像 shell 执行、文件写入这类高风险操作，会受审批模式控制：

- `--approval ask`
- `--approval auto`
- `--approval never`

每次运行结束后，都会在 `.pico/runs/<run_id>/` 下写出这些文件：

- `task_state.json`
- `trace.jsonl`
- `report.json`

这些内容默认只保存在本地，不需要跟仓库一起提交。

## 开发

常用本地检查：

```bash
uv run pytest tests -q
uv run ruff check pico tests scripts
```

内部代码现在按较轻的边界拆分：`pico/evaluation/` 放 benchmark 和 metrics，`pico/providers/` 放模型 provider client，`pico/features/` 放可选运行时能力。新代码应直接使用这些包路径；旧的 `pico.evaluator`、`pico.metrics`、`pico.models` 和 `pico.memory` import 不再作为公共入口保留。

## Context, memory and checkpoint upgrade

The interview-oriented long-horizon state-management design is documented in
[`docs/context-memory-checkpoint-upgrade/`](docs/context-memory-checkpoint-upgrade/README.md).
Run its deterministic contract suite with:

```bash
python scripts/run_context_memory_checkpoint_benchmark.py
```
