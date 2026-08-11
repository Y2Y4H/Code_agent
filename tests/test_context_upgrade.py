from pico import FakeModelClient, Pico, SessionStore, WorkspaceContext
from pico.context_manager import ContextManager
from pico.instructions import ProjectInstructionLoader


def build_agent(tmp_path, **kwargs):
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")
    workspace = WorkspaceContext.build(tmp_path)
    return Pico(
        model_client=FakeModelClient([]),
        workspace=workspace,
        session_store=SessionStore(tmp_path / ".pico" / "sessions"),
        approval_policy="auto",
        **kwargs,
    )


def test_project_instruction_loader_supports_unconditional_and_path_scoped_rules(tmp_path):
    (tmp_path / "PICO.md").write_text("Always run focused tests.\n", encoding="utf-8")
    rules = tmp_path / ".pico" / "rules"
    rules.mkdir(parents=True)
    (rules / "api.md").write_text(
        "---\npaths:\n  - \"src/api/**\"\n---\nValidate every API input.\n",
        encoding="utf-8",
    )

    loader = ProjectInstructionLoader(tmp_path)
    general = loader.select(query="update README", recent_files=[])
    api = loader.select(query="fix src/api/users.py", recent_files=[])

    assert [doc.path for doc in general.documents] == ["PICO.md"]
    assert [doc.path for doc in api.documents] == ["PICO.md", ".pico/rules/api.md"]
    assert "behavioral context, not a security boundary" in api.render()


def test_compaction_keeps_full_audit_history_but_renders_summary_plus_recent_turns(tmp_path):
    agent = build_agent(
        tmp_path,
        context_window_tokens=40,
        context_reserve_tokens=5,
        context_keep_recent_tokens=8,
    )
    history = [
        {"role": "user", "content": "old task", "created_at": "1"},
        {
            "role": "tool",
            "name": "read_file",
            "args": {"path": "README.md"},
            "content": "# README.md\ndemo",
            "created_at": "2",
        },
        {"role": "assistant", "content": "old observation", "created_at": "3"},
        {"role": "user", "content": "recent task", "created_at": "4"},
        {"role": "assistant", "content": "recent observation", "created_at": "5"},
    ]
    agent.session["history"] = list(history)

    result = agent.compact_context_if_needed("continue recent task", force=True)
    prompt, metadata = ContextManager(agent, total_budget=2000).build("continue recent task")

    assert result["compacted"] is True
    assert agent.session["history"] == history
    assert agent.session["context_state"]["first_kept_history_index"] == 3
    assert "Active context summary:" in prompt
    assert "Read README.md" in prompt
    assert "recent task" in prompt
    transcript = prompt.split("Transcript:\n", 1)[1].split("\n\nCurrent user request:", 1)[0]
    assert "old task" not in transcript
    assert metadata["history"]["first_kept_history_index"] == 3


def test_dynamic_task_context_is_not_appended_to_stable_prefix(tmp_path):
    agent = build_agent(tmp_path)
    agent.session["context_state"]["summary"] = "Active context summary:\n## Goal\n- continue"
    prompt, _ = ContextManager(agent).build("continue")

    prefix_part = prompt.split("\n\nProject instructions", 1)[0]
    assert "Active context summary" not in prefix_part
    assert "Active context summary" in prompt
