# Capability Runtime interview guide

## Core positioning

Do not describe this feature as “I added MCP support”. A stronger description is:

> I introduced a capability-governance layer that keeps reusable workflow
> knowledge (Skills), local atomic tools, and remote MCP capabilities separate,
> then normalizes executable capabilities into the existing ToolDefinition
> contract. AgentLoop and provider adapters remain provider/capability-neutral.

## High-frequency questions

### Why distinguish Skill, Tool, MCP and Memory?

- Tool: atomic action.
- Skill: reusable procedure describing how to combine actions for a task class.
- MCP: protocol for discovering/invoking external capabilities and reading
  external resources.
- Memory: knowledge derived from prior observations that may be recalled later.

A code-review Skill can orchestrate local `read_file` plus MCP GitHub tools, while
Memory stores facts discovered during the review.

### Why not put all Skill files in the system prompt?

It creates O(number_of_skills) permanent context cost and conflicting workflow
instructions. Pico uses progressive disclosure: metadata catalog first, full
instructions after activation, references on demand.

### Why model-driven `activate_skill` instead of a hard-coded router?

It reuses the model's task understanding and avoids introducing another semantic
retrieval subsystem before there is evaluation data. The trade-off is activation
precision/recall; a future large catalog can add lexical/semantic pre-routing.

### Why is an active Skill not stored only in History?

History is compacted. If the workflow contract lived only in old messages it could
be summarized away. Active Skill identity/hash is durable capability state and its
instructions are re-projected into each prompt.

### Does `allowed-tools` grant permission?

No. Skill metadata is guidance. Security is machine-enforced by ToolExecutor,
allowlists, read-only mode and approval policy. Otherwise a downloaded Skill could
self-grant destructive capabilities.

### Why namespace MCP tools?

Multiple servers can expose `search`, `create`, or `get`. Canonical names such as
`mcp.github.search_code` preserve provenance, avoid collisions, and make traces,
policy and checkpoints auditable.

### Why are MCP writes risky by default?

Server-provided annotations/descriptions are external input. Pico only downgrades
a tool to read-only when local trusted configuration explicitly lists it under
`read_only_tools`. This is fail-closed capability governance.

### Why not auto-inject all MCP resources?

Resources may be large, stale, irrelevant, or adversarial. Pico only exposes a
catalog/status and requires an explicit read. The result then becomes normal Tool
History and may create provenance/TTL-aware Memory.

### Why no MCP Prompts in v1?

Prompts have different authority semantics from Tools/Resources. Automatically
injecting a server prompt into the model could create prompt-authority confusion.
They should be a later user-selected workflow capability with explicit provenance.

### Why no sampling/elicitation/MRTR yet?

Those features introduce reverse calls, human interaction, or multi-round remote
state and therefore expand AgentLoop's state machine. Tools/Resources can be
integrated behind existing ToolDefinition/ToolExecutor boundaries first.

### What changes when an MCP server changes its tool catalog during a task?

Catalog refresh changes the capability/tool signatures. The dynamic ToolRegistry
is rebuilt, stable tool-prefix cache invalidates only if the tool schema changed,
and Checkpoint resume becomes capability-mismatch so remaining work is re-planned.
Resource-only changes do not unnecessarily invalidate the stable tool prefix.

### Why separate tool-catalog signature from full capability signature?

Prompt cache invalidation should follow actual model-visible tool schema changes.
A Skill body or MCP resource catalog change affects task state/resume consistency,
but does not require rebuilding the stable ToolDefinition prefix.

### Where is the largest architectural impact?

1. Security/approval and credential isolation.
2. Context authority/budget/provenance.
3. Checkpoint/resume consistency.
4. Dynamic ToolRegistry and cache invalidation.

AgentLoop and model-provider adapters should change very little. If adding MCP
requires provider-specific or AgentLoop-specific branches, the abstraction is
leaking.

### How would you support 1,000 Skills or MCP tools?

The current catalog is appropriate for a small local agent. At larger scale I
would introduce hierarchical capability search: cheap metadata index -> candidate
shortlist -> model selection -> activation. The metric is not “catalog loads” but
activation Recall@K, tool-selection precision, prompt tokens and task success.

### How would you evaluate the feature?

- Skill activation precision/recall.
- Task success with/without Skill.
- Catalog/active-skill prompt token overhead.
- MCP tool-call success/error/timeout rate.
- Approval-denial and destructive-action rate.
- Capability-mismatch recovery success.
- Stale external-resource usage.
- Prompt-cache hit rate before/after catalog changes.
- Cost and latency per solved task.

## STAR-T answer

### Situation

Pico already had typed tools, context budgeting, memory provenance and checkpoint
resume, but capability sources were static. Adding reusable workflows and remote
systems directly to AgentLoop would create branches, context explosion and a new
security surface.

### Task

Add Skills and MCP while preserving three invariants: AgentLoop stays generic,
external capabilities cannot self-grant authority, and long-running tasks can
resume only when the capability assumptions are still valid.

### Action

I added `CapabilityRuntime`. Skills use progressive disclosure and explicit
activation; active Skill hashes are durable state outside history compaction.
MCP Tools are discovered and converted to existing `ToolDefinition`s with
namespaced provenance. External writes are approval-required by default. MCP
Resources are read on demand and enter Memory with URI/hash/TTL provenance. Tool
catalog signatures feed prompt-cache invalidation, while full capability
signatures feed checkpoint resume validation. I also moved AgentLoop Memory
derivation after canonical Tool History persistence.

### Result

The control loop and provider adapters remain unchanged in shape while Skills,
local tools and MCP tools share one governed execution path. The focused and
existing regression suite verifies progressive disclosure, approval isolation,
resource provenance, catalog-change recovery and the previous context/runtime
contracts.

### Technical trade-off

The v1 MCP client is synchronous and stdlib-only, supports Tools/Resources but not
sampling, elicitation, Prompts, subscriptions or MRTR, and Pico still performs
only its lightweight local JSON-Schema subset before the MCP server performs full
validation. This is intentional: first validate the governance boundary and
runtime metrics, then expand protocol surface or adopt the official SDK where the
operational complexity justifies it.
