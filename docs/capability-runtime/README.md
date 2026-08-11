# Pico Capability Runtime

This upgrade adds Agent Skills and MCP Tools/Resources without adding Skill/MCP
branches to `AgentLoop` or the model-provider adapters.

## Core rule

```text
Skills = reusable task workflow / expertise
MCP    = external capability transport and discovery
Tools  = atomic executable capability
Memory = derived reusable knowledge
```

The integration point is `CapabilityRuntime`, not `AgentLoop`:

```text
SkillRegistry ───────────────┐
                             │
Local ToolRegistry ──────────┼─> CapabilityRuntime ─> ToolDefinition[]
                             │                          │
MCPClientManager ────────────┘                          ▼
                                                existing ToolExecutor

CapabilityRuntime ──> Skill Catalog / Active Skills / MCP Status
                                      │
                                      ▼
                               ContextManager
```

## New source files

- `pico/skills.py` — discovery, validation, activation, resources, signatures.
- `pico/mcp.py` — stateless MCP Tools/Resources client and config.
- `pico/capabilities.py` — governance and normalization into Pico abstractions.

## Modified integration files

- `pico/tools.py` — capability provenance and generic compatible schemas.
- `pico/tool_executor.py` — capability provenance, secure default execution.
- `pico/runtime.py` — capability lifecycle and post-history Memory derivation.
- `pico/context_manager.py` — Skill/MCP context sections and budgets.
- `pico/checkpoint.py` — capability-aware resume contract (`checkpoint-v3`).
- `pico/prompt_prefix.py` — provenance-aware tool contract.
- `pico/agent_loop.py` — only lifecycle hooks; no Skill/MCP protocol logic.
- `pico/cli.py` — `/skills`, `/skill NAME`, `/mcp`, disable flags.

## Intentional v1 scope

MCP v1 supports:

- HTTP and stdio transport
- stateless self-describing requests
- optional `server/discover`
- `tools/list` / `tools/call`
- `resources/list` / `resources/read`
- TTL/cache metadata
- namespaced ToolDefinitions
- external-resource Memory provenance

Not yet implemented:

- MCP Prompts
- sampling
- elicitation
- subscriptions
- MRTR `input_required`
- Tasks
- full JSON Schema 2020-12 local validation

These features expand the runtime state machine and are deliberately staged after
the Tools/Resources governance boundary is validated.
