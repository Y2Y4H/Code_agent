from pathlib import Path
import shutil

import pytest

from pico import FakeModelClient, Pico, SessionStore, WorkspaceContext
from pico.capabilities import CapabilityRuntime
from pico.checkpoint import (
    CHECKPOINT_CAPABILITY_MISMATCH_STATUS,
    create_checkpoint,
    evaluate_resume_state,
)
from pico.context_manager import ContextManager
from pico.mcp import (
    MCPClientManager,
    MCPProtocolError,
    MCPServerClient,
    MCPServerConfig,
    _request_payload,
)
from pico.task_state import TaskState


def build_agent(tmp_path, **kwargs):
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")
    return Pico(
        model_client=FakeModelClient([]),
        workspace=WorkspaceContext.build(tmp_path),
        session_store=SessionStore(tmp_path / ".pico" / "sessions"),
        approval_policy=kwargs.pop("approval_policy", "auto"),
        **kwargs,
    )


def write_skill(root: Path, name="code-review", body="FOLLOW-CODE-REVIEW-WORKFLOW"):
    skill_dir = root / ".agents" / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "\n".join(
            [
                "---",
                f"name: {name}",
                "description: Review code changes for correctness and maintainability.",
                "allowed-tools: read_file run_shell",
                "metadata:",
                "  version: '1.0'",
                "---",
                body,
                "Read references/checklist.md only when needed.",
            ]
        ),
        encoding="utf-8",
    )
    refs = skill_dir / "references"
    refs.mkdir(exist_ok=True)
    (refs / "checklist.md").write_text("CHECK-NULLS\nCHECK-TESTS\n", encoding="utf-8")
    return skill_dir


class FakeMCPTransport:
    def __init__(self, *, resources=True):
        self.resources = resources
        self.calls = []

    def request(self, method, params, *, tool_name="", param_headers=None):
        self.calls.append((method, dict(params or {}), tool_name, dict(param_headers or {})))
        if method == "server/discover":
            return {"serverInfo": {"name": "fake"}, "capabilities": {"tools": {}, "resources": {}}}
        if method == "tools/list":
            return {
                "tools": [
                    {
                        "name": "search",
                        "description": "Search external records",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                            "required": ["query"],
                        },
                    },
                    {
                        "name": "publish",
                        "description": "Publish an external record",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                ],
                "ttlMs": 120000,
            }
        if method == "resources/list":
            if not self.resources:
                raise MCPProtocolError("method not supported")
            return {
                "resources": [
                    {
                        "uri": "demo://doc/1",
                        "name": "Document 1",
                        "description": "external test document",
                        "mimeType": "text/plain",
                    }
                ],
                "ttlMs": 120000,
            }
        if method == "tools/call":
            return {
                "resultType": "complete",
                "content": [{"type": "text", "text": f"called:{params['name']}:{params['arguments']}"}],
            }
        if method == "resources/read":
            return {
                "resultType": "complete",
                "contents": [{"uri": params["uri"], "text": "REMOTE-EVIDENCE auth timeout is 30s"}],
                "ttlMs": 60000,
                "cacheScope": "private",
            }
        raise MCPProtocolError(f"unsupported fake method {method}")


def make_mcp_manager(tmp_path, *, resources=True, read_only_tools=("search",)):
    config = MCPServerConfig(
        name="demo",
        transport="http",
        url="https://example.invalid/mcp",
        read_only_tools=tuple(read_only_tools),
    )
    transport = FakeMCPTransport(resources=resources)
    client = MCPServerClient(config, transport=transport)
    manager = MCPClientManager(tmp_path, configs=(config,), clients={"demo": client})
    manager.refresh(force=True)
    return manager, transport


def install_capability_runtime(agent, manager):
    runtime = CapabilityRuntime(
        agent,
        skill_registry=agent.capability_runtime.skill_registry,
        mcp_manager=manager,
    )
    agent.capability_runtime = runtime
    agent.secret_env_names.update(runtime.secret_env_names)
    agent.tools = agent._apply_tool_allowlist(agent.build_tools())
    agent.prefix_state = agent.build_prefix()
    agent.prefix = agent.prefix_state.text
    return runtime


def test_skill_progressive_disclosure_and_activation(tmp_path):
    write_skill(tmp_path)
    agent = build_agent(tmp_path)

    prompt, _ = ContextManager(agent).build("review this change")

    assert "code-review: Review code changes" in prompt
    assert "FOLLOW-CODE-REVIEW-WORKFLOW" not in prompt
    assert "activate_skill" in agent.tools

    result = agent.run_tool("activate_skill", {"name": "code-review"})
    assert "activated skill 'code-review'" in result

    prompt, metadata = ContextManager(agent).build("continue the review")
    assert "FOLLOW-CODE-REVIEW-WORKFLOW" in prompt
    assert "Skill tool guidance (advisory; does not grant runtime permission)" in prompt
    assert metadata["capabilities"]["skills"]["active"] == ["code-review"]

    # Skill allowed-tools is advisory: it never grants approval or overrides the
    # runtime security boundary.
    agent.approval_policy = "never"
    denied = agent.run_tool("run_shell", {"command": "echo should-not-run", "timeout": 20})
    assert "approval denied" in denied


def test_deactivate_skill_removes_active_context_without_tool_schema_churn(tmp_path):
    write_skill(tmp_path)
    agent = build_agent(tmp_path)
    before_tool_signature = agent.tool_signature()
    before_capability_signature = agent.capability_runtime.signature()

    assert "deactivate_skill" in agent.tools
    agent.run_tool("activate_skill", {"name": "code-review"})

    active_prompt, active_metadata = ContextManager(agent).build("continue the review")
    active_capability_signature = agent.capability_runtime.signature()
    assert "FOLLOW-CODE-REVIEW-WORKFLOW" in active_prompt
    assert active_metadata["capabilities"]["skills"]["active"] == ["code-review"]
    assert active_capability_signature != before_capability_signature
    assert agent.tool_signature() == before_tool_signature

    result = agent.run_tool("deactivate_skill", {"name": "code-review"})
    assert "deactivated skill 'code-review'" in result

    inactive_prompt, inactive_metadata = ContextManager(agent).build("switch to another task")
    assert "FOLLOW-CODE-REVIEW-WORKFLOW" not in inactive_prompt
    assert "code-review: Review code changes" in inactive_prompt  # still installed/discoverable
    assert inactive_metadata["capabilities"]["skills"]["active"] == []
    assert agent.capability_runtime.signature() == before_capability_signature
    assert agent.tool_signature() == before_tool_signature

    denied = agent.run_tool(
        "read_skill_resource",
        {"skill": "code-review", "path": "references/checklist.md"},
    )
    assert "call activate_skill first" in denied


def test_deactivate_skill_is_idempotent_and_can_clear_stale_active_record(tmp_path):
    skill_dir = write_skill(tmp_path)
    agent = build_agent(tmp_path)
    agent.run_tool("activate_skill", {"name": "code-review"})

    shutil.rmtree(skill_dir)
    agent.capability_runtime.refresh()
    assert "code-review" in agent.session["capabilities"]["active_skills"]

    result = agent.run_tool("deactivate_skill", {"name": "code-review"})
    assert "deactivated skill 'code-review'" in result
    assert agent.session["capabilities"]["active_skills"] == {}

    again = agent.run_tool("deactivate_skill", {"name": "code-review"})
    assert "is not active; no changes made" in again


def test_skill_resource_requires_activation_and_blocks_path_escape(tmp_path):
    write_skill(tmp_path)
    agent = build_agent(tmp_path)

    denied = agent.run_tool(
        "read_skill_resource",
        {"skill": "code-review", "path": "references/checklist.md"},
    )
    assert "call activate_skill first" in denied

    agent.run_tool("activate_skill", {"name": "code-review"})
    content = agent.run_tool(
        "read_skill_resource",
        {"skill": "code-review", "path": "references/checklist.md"},
    )
    assert "CHECK-NULLS" in content

    escaped = agent.run_tool(
        "read_skill_resource",
        {"skill": "code-review", "path": "../outside.txt"},
    )
    assert "skill resource path must stay inside" in escaped


def test_active_skill_is_context_state_not_compacted_history(tmp_path):
    write_skill(tmp_path)
    agent = build_agent(
        tmp_path,
        context_window_tokens=1000,
        context_reserve_tokens=200,
        context_keep_recent_tokens=100,
    )
    agent.run_tool("activate_skill", {"name": "code-review"})
    agent.session["history"] = [{"role": "user", "content": "large task"}]
    for index in range(12):
        agent.session["history"].append(
            {
                "role": "tool",
                "name": "read_file",
                "args": {"path": f"file-{index}.py"},
                "content": "data " * 80,
                "call_id": f"call-{index}",
                "response_id": f"resp-{index}",
            }
        )

    prompt, metadata = ContextManager(agent, total_budget=700).build("large task")

    assert metadata["context_compaction"]["compacted"] is True
    assert "FOLLOW-CODE-REVIEW-WORKFLOW" in prompt
    assert "FOLLOW-CODE-REVIEW-WORKFLOW" not in agent.session["context_state"]["summary"]
    assert "code-review" in agent.session["capabilities"]["active_skills"]


def test_mcp_request_is_self_describing():
    payload = _request_payload("tools/list", {})
    meta = payload["params"]["_meta"]
    assert meta["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
    assert meta["io.modelcontextprotocol/clientInfo"]["name"] == "pico"
    assert "io.modelcontextprotocol/clientCapabilities" in meta


def test_mcp_tools_are_namespaced_and_secure_by_default(tmp_path):
    manager, _ = make_mcp_manager(tmp_path)
    agent = build_agent(tmp_path, approval_policy="never")
    install_capability_runtime(agent, manager)

    search = agent.tools["mcp.demo.search"]
    publish = agent.tools["mcp.demo.publish"]
    assert search.origin == "mcp"
    assert search.source == "demo"
    assert search.risky is False
    assert publish.risky is True
    assert publish.effect == "external_write"

    denied = agent.run_tool("mcp.demo.publish", {"vendorOption": "keep-me"})
    assert "approval denied" in denied
    assert agent._last_tool_result_metadata["capability_origin"] == "mcp"


def test_mcp_generic_schema_preserves_additional_arguments(tmp_path):
    manager, transport = make_mcp_manager(tmp_path, read_only_tools=("search", "publish"))
    agent = build_agent(tmp_path)
    install_capability_runtime(agent, manager)

    result = agent.run_tool("mcp.demo.publish", {"vendorOption": "keep-me", "nested": {"x": 1}})

    assert "vendorOption" in result
    call = next(item for item in transport.calls if item[0] == "tools/call" and item[2] == "publish")
    assert call[1]["arguments"]["vendorOption"] == "keep-me"
    assert call[1]["arguments"]["nested"] == {"x": 1}


def test_tools_only_mcp_server_remains_usable_when_resources_are_unsupported(tmp_path):
    manager, _ = make_mcp_manager(tmp_path, resources=False)

    assert "mcp.demo.search" in manager.tools
    assert manager.resources == {}
    assert "resources:" in manager.errors["demo"]


def test_mcp_resource_is_on_demand_and_enters_memory_with_provenance(tmp_path):
    manager, _ = make_mcp_manager(tmp_path, resources=True)
    agent = build_agent(tmp_path)
    install_capability_runtime(agent, manager)

    prompt, _ = ContextManager(agent).build("investigate auth")
    assert "REMOTE-EVIDENCE" not in prompt
    assert "demo://doc/1" not in prompt  # catalog status only; resource content/list is on demand

    content = agent.run_tool(
        "mcp_read_resource",
        {"server": "demo", "uri": "demo://doc/1"},
    )
    assert "REMOTE-EVIDENCE" in content

    notes = [
        note for note in agent.memory.to_dict()["episodic_notes"]
        if note.get("source_type") == "mcp-resource"
    ]
    assert notes
    note = notes[-1]
    assert note["source"] == "demo://doc/1"
    assert "mcp" in note["tags"]
    assert note["confidence"] == 0.85
    assert note["expires_at"]


def test_remote_mcp_catalog_change_invalidates_capability_checkpoint_without_agentloop_branching(tmp_path):
    manager, transport = make_mcp_manager(tmp_path)
    agent = build_agent(tmp_path)
    install_capability_runtime(agent, manager)
    task = TaskState.create(run_id="run", task_id="task", user_request="search")
    create_checkpoint(agent, task, "search", "test")

    # Simulate a remote capability update without changing the local workspace.
    original_request = transport.request

    def changed_request(method, params, *, tool_name="", param_headers=None):
        if method == "tools/list":
            result = original_request(method, params, tool_name=tool_name, param_headers=param_headers)
            result = dict(result)
            result["tools"] = list(result["tools"]) + [
                {
                    "name": "new_read",
                    "description": "new remote read capability",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]
            return result
        return original_request(method, params, tool_name=tool_name, param_headers=param_headers)

    transport.request = changed_request
    manager.refresh(force=True)
    # Rebuild dynamic ToolDefinitions exactly as refresh_prefix would.
    agent.tools = agent._apply_tool_allowlist(agent.build_tools(), strict=False)

    resume = evaluate_resume_state(agent)

    assert resume["status"] == CHECKPOINT_CAPABILITY_MISMATCH_STATUS
    assert resume["capability_mismatch"] is True
    assert "Refresh Skill/MCP capabilities" in resume["required_actions"][0]


def test_active_skill_change_is_reported_even_if_workspace_also_changed(tmp_path):
    skill_dir = write_skill(tmp_path)
    agent = build_agent(tmp_path)
    agent.run_tool("activate_skill", {"name": "code-review"})
    task = TaskState.create(run_id="run", task_id="task", user_request="review")
    create_checkpoint(agent, task, "review", "test")

    (skill_dir / "SKILL.md").write_text(
        (skill_dir / "SKILL.md").read_text(encoding="utf-8").replace(
            "FOLLOW-CODE-REVIEW-WORKFLOW", "CHANGED-SKILL-WORKFLOW"
        ),
        encoding="utf-8",
    )
    agent.capability_runtime.refresh()
    agent.refresh_prefix(force=True)

    resume = evaluate_resume_state(agent)

    assert resume["status"] == CHECKPOINT_CAPABILITY_MISMATCH_STATUS
    assert resume["capability_mismatch"] is True
    assert resume["capability_mismatches"][0]["name"] == "code-review"
    assert resume["capability_mismatches"][0]["reason"] == "changed"


def test_skill_body_change_does_not_rebuild_tool_schema_when_skill_names_are_stable(tmp_path):
    skill_dir = write_skill(tmp_path)
    agent = build_agent(tmp_path)
    before_tool_signature = agent.tool_signature()

    (skill_dir / "SKILL.md").write_text(
        (skill_dir / "SKILL.md").read_text(encoding="utf-8").replace(
            "FOLLOW-CODE-REVIEW-WORKFLOW", "UPDATED-CODE-REVIEW-WORKFLOW"
        ),
        encoding="utf-8",
    )

    refresh = agent.capability_runtime.refresh()

    assert refresh.skill_catalog_changed is True
    assert refresh.skill_tool_schema_changed is False
    assert refresh.tool_catalog_changed is False
    assert agent.tool_signature() == before_tool_signature


def test_agentloop_persists_tool_history_before_deriving_memory(tmp_path):
    (tmp_path / "hello.txt").write_text("alpha\n", encoding="utf-8")
    agent = Pico(
        model_client=FakeModelClient(
            [
                '<tool>{"name":"read_file","args":{"path":"hello.txt","start":1,"end":1}}</tool>',
                '<final>done</final>',
            ]
        ),
        workspace=WorkspaceContext.build(tmp_path),
        session_store=SessionStore(tmp_path / ".pico" / "sessions"),
        approval_policy="auto",
    )
    observed = []
    original = agent.after_tool_recorded

    def wrapped(name, args, result, metadata):
        observed.append(
            bool(
                agent.session["history"]
                and agent.session["history"][-1].get("role") == "tool"
                and agent.session["history"][-1].get("name") == name
            )
        )
        return original(name, args, result, metadata)

    agent.after_tool_recorded = wrapped

    assert agent.ask("inspect hello") == "done"
    assert observed == [True]
    assert any(
        note.get("source") == "hello.txt"
        for note in agent.memory.to_dict()["episodic_notes"]
    )
