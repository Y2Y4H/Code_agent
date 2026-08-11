# Capability Runtime architecture

## 1. Skill lifecycle

```text
filesystem
  .agents/skills/*/SKILL.md
  .pico/skills/*/SKILL.md
          │
          ▼
SkillRegistry.refresh
          │
          ├─ validate frontmatter
          ├─ hash complete SKILL.md
          └─ collect resource paths
          │
          ▼
Skill Catalog (name + description only)
          │
          ▼
ContextManager
          │
          ▼
Model decides task matches skill
          │
          ▼
activate_skill(name)
          │
          ├─ persist name/version/hash in session capabilities
          └─ do not copy Skill body into History
          │
          ▼
Next Context build
          │
          ▼
Active Skills section (full SKILL.md body)
          │
          └─ read_skill_resource(...) on demand
```

The key design is progressive disclosure. Catalog metadata is cheap and suitable
for routing. Full instructions become active task state only after activation.
Large references remain outside the prompt until explicitly read.

Active Skill state is independent from History compaction. A compaction can
summarize old tool history but cannot silently summarize away the active workflow.

`allowed-tools` is advisory. It never changes ToolExecutor approval, read-only,
allowlist, or security policy.

## 2. MCP lifecycle

```text
.pico/mcp.json
     │
     ├─ ${ENV_VAR} references (values remain outside model context)
     ▼
MCPClientManager
     │
     ├─ per-server HTTP/stdio client
     ├─ tool/resource TTL caches
     ├─ errors isolated per primitive
     └─ capability signatures
     │
     ├──────── tools/list ────────> MCPToolSpec
     │                              │
     │                              ▼
     │                    mcp.<server>.<tool>
     │                              │
     │                              ▼
     │                       ToolDefinition
     │                              │
     │                              ▼
     │                       ToolExecutor
     │                              │
     │                              ▼
     │                         tools/call
     │
     └──────── resources/list ────> cached catalog
                                    │
                                    ▼
                             mcp_read_resource
                                    │
                                    ▼
                              resources/read
                                    │
                      ┌─────────────┴─────────────┐
                      ▼                           ▼
                 Tool History                MemoryCandidate
                                             source_type=mcp-resource
                                             source=URI
                                             ttl/expires_at
                                             content_hash

If a resource response does not advertise a TTL, Pico gives derived remote
Memory a conservative five-minute expiry instead of treating it as indefinitely
fresh.
```

MCP Tool annotations are stored as external metadata but are not trusted to waive
approval. Pico's local `.pico/mcp.json` is the policy authority: a tool is risky
by default and becomes read-only only when explicitly listed in
`read_only_tools`.

## 3. Unified governance

`ToolDefinition` now carries:

```text
origin = local | skill | mcp
source = builtin | skill-registry | mcp server
 effect = read | write | state | external_read | external_write
```

The model still sees one Tool contract and `AgentLoop` still receives one
`ToolDecision`. The origin matters to governance, tracing, approval, and
checkpoint identity, not to the control-loop shape.

## 4. Context sections

Context order becomes:

```text
Prefix
Project Instructions
Skill Catalog
Active Skills
MCP Capability Status
Task Context
Memory
Relevant Memory
History
Current User Request
```

Authority/lifecycle are intentionally separate:

- Project Instructions: repository-authored constraints.
- Skill Catalog: discovery metadata only.
- Active Skills: task workflow guidance; cannot override runtime/project policy.
- MCP status/resources/tool results: external capability/evidence, never elevated
  to system authority.

The reduction order drops the cheap/reconstructable Skill Catalog and MCP status
before Active Skill instructions. Active Skills are still subject to the global
emergency budget; they are protected from *history compaction*, not infinitely
exempt from context limits.

## 5. Capability-aware checkpoint

Checkpoint schema is upgraded to `checkpoint-v3` and stores:

```text
runtime_identity.capability_signature
capabilities.skills.available/active/active_signature
capabilities.mcp.catalog_signature/server status
```

Resume recomputes the capability signature. A remote MCP tool catalog can change
without the repository changing, so capability mismatch is distinct from ordinary
workspace mismatch.

An active Skill hash change is also reported. Because project-scoped Skill files
are repository files, a real run can report both workspace and capability change;
the detailed capability mismatch remains available for re-planning.

## 6. Tool-result ordering

The AgentLoop path is now explicitly:

```text
execute tool
    ↓
persist canonical Tool Result in Full History
    ↓
derive Memory / process notes
    ↓
create Checkpoint
```

This restores the invariant that History is the source of truth and Memory is a
projection. The legacy direct `run_tool()` helper has no AgentLoop history event,
so it retains its historical post-execution Memory update behavior for API
compatibility.
