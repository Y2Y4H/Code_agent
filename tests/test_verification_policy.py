import json
import sys
from pathlib import Path

from pico import FakeModelClient, Pico, SessionStore, WorkspaceContext
from pico.task_state import TaskState
from pico.tool_context import ToolContext
from pico.tools import build_tool_registry


def _tool(name, args):
    return f"<tool>{json.dumps({'name': name, 'args': args})}</tool>"


def _agent(tmp_path, outputs, *, verification_guard, max_steps=4):
    workspace = WorkspaceContext.build(tmp_path)
    store = SessionStore(tmp_path / ".pico" / "sessions")
    return Pico(
        model_client=FakeModelClient(outputs),
        workspace=workspace,
        session_store=store,
        approval_policy="auto",
        max_steps=max_steps,
        feature_flags={"verification_guard": verification_guard},
    )


def _verify_command(expected):
    return (
        f'"{sys.executable}" -c '
        f'"from pathlib import Path; assert Path(\'README.md\').read_text().strip() == {expected!r}"'
    )


def test_task_state_requires_successful_verification_after_latest_mutation():
    state = TaskState.create(run_id="run_001", task_id="task_001", user_request="Fix it.")

    assert state.verification_is_current()

    state.record_mutation(["alpha.py"])
    assert state.last_mutation_seq == 1
    assert not state.verification_is_current()

    state.record_verification("python -m pytest -q", 0)
    assert state.last_verification_seq == 2
    assert state.verified_mutation_seq == state.last_mutation_seq
    assert state.verification_is_current()

    verified_before = state.verified_mutation_seq
    state.record_mutation(["beta.py"])
    assert state.verified_mutation_seq == verified_before
    assert not state.verification_is_current()

    state.record_verification("python -m pytest -q", 1)
    assert state.last_verification_exit_code == 1
    assert not state.verification_is_current()


def test_run_shell_purpose_defaults_to_inspect_and_validates_enum(tmp_path):
    context = ToolContext(
        root=tmp_path,
        path_resolver=lambda raw_path: Path(tmp_path / raw_path),
        shell_env_provider=lambda: {"PWD": str(tmp_path)},
        depth=1,
        max_depth=1,
        spawn_delegate=lambda args: "unused",
    )
    tool = build_tool_registry(context)["run_shell"]

    args = tool.validate_arguments({"command": "echo ok"})
    assert args["purpose"] == "inspect"

    try:
        tool.validate_arguments({"command": "echo ok", "purpose": "test"})
        raise AssertionError("expected purpose enum rejection")
    except ValueError as exc:
        assert "purpose must be one of" in str(exc)


def test_verification_guard_off_accepts_final_after_unverified_mutation(tmp_path):
    (tmp_path / "README.md").write_text("buggy\n", encoding="utf-8")
    agent = _agent(
        tmp_path,
        [
            _tool("patch_file", {"path": "README.md", "old_text": "buggy", "new_text": "fixed"}),
            "<final>Done without verification.</final>",
        ],
        verification_guard=False,
        max_steps=2,
    )

    answer = agent.ask("Fix README.")

    assert answer == "Done without verification."
    assert agent.current_task_state.final_blocked_count == 0
    assert not agent.current_task_state.verification_is_current()


def test_verification_guard_blocks_stale_final_then_accepts_after_verify(tmp_path):
    (tmp_path / "README.md").write_text("buggy\n", encoding="utf-8")
    verify_fixed = _verify_command("fixed")
    verify_fixed_again = _verify_command("fixed again")
    agent = _agent(
        tmp_path,
        [
            _tool("patch_file", {"path": "README.md", "old_text": "buggy", "new_text": "fixed"}),
            _tool("run_shell", {"command": verify_fixed, "timeout": 20, "purpose": "verify"}),
            _tool("patch_file", {"path": "README.md", "old_text": "fixed", "new_text": "fixed again"}),
            "<final>Done too early.</final>",
            _tool("run_shell", {"command": verify_fixed_again, "timeout": 20, "purpose": "verify"}),
            "<final>Done after verification.</final>",
        ],
        verification_guard=True,
        max_steps=5,
    )

    answer = agent.ask("Fix README.")

    state = agent.current_task_state
    assert answer == "Done after verification."
    assert state.final_blocked_count == 1
    assert state.last_final_blocked_reason.startswith("latest workspace mutation")
    assert state.last_verification_exit_code == 0
    assert state.verification_is_current()
