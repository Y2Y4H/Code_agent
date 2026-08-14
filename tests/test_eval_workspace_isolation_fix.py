import json
from pathlib import Path
import subprocess

from pico.evaluation import CommandSpec, EvalRunner, EvalTask
from pico.providers.clients import FakeModelClient


def test_eval_runner_isolates_trial_inside_outer_git_repo(tmp_path):
    outer_repo = tmp_path / "outer-repo"
    outer_repo.mkdir()

    subprocess.run(["git", "init", "-q"], cwd=outer_repo, check=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=outer_repo,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.invalid"],
        cwd=outer_repo,
        check=True,
    )

    outer_marker = outer_repo / "outer-only.txt"
    outer_marker.write_text("must not be touched\n", encoding="utf-8")

    fixture = outer_repo / "fixtures" / "task-001" / "repo"
    fixture.mkdir(parents=True)

    fixture_file = fixture / "target.txt"
    fixture_file.write_text("buggy\n", encoding="utf-8")

    task = EvalTask(
        task_id="workspace-isolation",
        suite="coding-core",
        prompt="Replace buggy with fixed in target.txt.",
        fixture_repo=str(fixture),
        grader_commands=(
            CommandSpec(
                name="artifact-check",
                argv=(
                    "{python}",
                    "-c",
                    (
                        "from pathlib import Path; "
                        "raise SystemExit("
                        "0 if Path('target.txt').read_text().strip() == 'fixed' "
                        "else 1)"
                    ),
                ),
            ),
        ),
        allowed_tools=("list_files", "patch_file"),
        max_steps=4,
        max_new_tokens=64,
    )

    def model_factory(task, trial_index, variant):
        del task, trial_index, variant
        return FakeModelClient(
            [
                '<tool>{"name":"list_files","args":{"path":"."}}</tool>',
                (
                    '<tool>{"name":"patch_file","args":{'
                    '"path":"target.txt",'
                    '"old_text":"buggy",'
                    '"new_text":"fixed"}}</tool>'
                ),
                "<final>Fixed.</final>",
            ]
        )

    runner = EvalRunner(
        model_client_factory=model_factory,
        output_root=outer_repo / "artifacts" / "evals",
        approval_policy="auto",
    )

    result = runner.run(
        task,
        trial_index=1,
        variant="baseline",
    )

    assert result.passed is True

    trial_workspace = (
        outer_repo
        / "artifacts"
        / "evals"
        / "workspace-isolation--baseline--trial-001"
        / "workspace"
    )

    assert (
        trial_workspace / "target.txt"
    ).read_text(encoding="utf-8").strip() == "fixed"

    assert fixture_file.read_text(encoding="utf-8").strip() == "buggy"
    assert outer_marker.read_text(encoding="utf-8") == "must not be touched\n"

    discovered_root = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=trial_workspace,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    assert Path(discovered_root).resolve() == trial_workspace.resolve()

    native_events = [
        json.loads(line)
        for line in Path(result.native_trace_path)
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    tool_events = [
        event
        for event in native_events
        if event.get("event") == "tool_executed"
    ]
    assert tool_events

    first_result = str(tool_events[0].get("result", ""))
    assert "target.txt" in first_result
    assert "outer-only.txt" not in first_result
