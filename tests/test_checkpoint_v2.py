from pico import FakeModelClient, Pico, SessionStore, WorkspaceContext
from pico.checkpoint import (
    CHECKPOINT_FULL_VALID_STATUS,
    CHECKPOINT_PARTIAL_STALE_STATUS,
    CHECKPOINT_SCHEMA_VERSION,
    create_checkpoint,
    evaluate_resume_state,
)
from pico.task_state import TaskState


def build_agent(tmp_path):
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")
    return Pico(
        model_client=FakeModelClient([]),
        workspace=WorkspaceContext.build(tmp_path),
        session_store=SessionStore(tmp_path / ".pico" / "sessions"),
        approval_policy="auto",
    )


def test_checkpoint_v2_records_task_contract_progress_evidence_and_context(tmp_path):
    agent = build_agent(tmp_path)
    agent.memory.remember_file("README.md")
    agent.session["history"].append(
        {
            "role": "tool",
            "name": "run_shell",
            "args": {"command": "pytest -q"},
            "content": "exit_code: 0",
        }
    )
    state = TaskState.create(task_id="task", run_id="run", user_request="Improve docs")
    state.record_attempt().record_tool("run_shell")

    checkpoint = create_checkpoint(agent, state, "Improve docs", "tool_executed")

    assert checkpoint["schema_version"] == CHECKPOINT_SCHEMA_VERSION
    assert checkpoint["task_contract"]["objective"] == "Improve docs"
    assert checkpoint["progress"]["current_phase"] == "executing"
    assert checkpoint["evidence"]["validation_commands"] == ["pytest -q"]
    assert checkpoint["context"]["fingerprint"]
    assert evaluate_resume_state(agent)["status"] == CHECKPOINT_FULL_VALID_STATUS


def test_checkpoint_resume_marks_stale_evidence_and_requires_reread(tmp_path):
    agent = build_agent(tmp_path)
    agent.memory.remember_file("README.md")
    state = TaskState.create(task_id="task", run_id="run", user_request="Improve docs")
    create_checkpoint(agent, state, "Improve docs", "tool_executed")

    (tmp_path / "README.md").write_text("changed\n", encoding="utf-8")
    resume = evaluate_resume_state(agent)

    assert resume["status"] == CHECKPOINT_PARTIAL_STALE_STATUS
    assert "README.md" in resume["stale_paths"]
    assert any("Re-read README.md" in action for action in resume["required_actions"])
    assert resume["trusted_sections"] == ["task_contract", "progress"]
