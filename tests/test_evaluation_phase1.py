import json
import sys
from pathlib import Path

from pico.evaluation import (
    CommandGrader,
    CommandSpec,
    EvalRunner,
    EvalTask,
)
from pico.providers.clients import FakeModelClient


def test_eval_task_loads_from_json(tmp_path):
    task_path = tmp_path / "task.json"
    task_path.write_text(
        json.dumps(
            {
                "schema_version": "eval-v1",
                "task_id": "demo-001",
                "suite": "coding-core",
                "prompt": "Fix it.",
                "fixture_repo": ".",
                "grader_commands": [
                    {
                        "name": "tests",
                        "argv": ["{python}", "-c", "raise SystemExit(0)"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    task = EvalTask.from_json(task_path)

    assert task.task_id == "demo-001"
    assert task.fixture_repo == str(tmp_path.resolve())
    assert task.grader_commands[0].argv[0] == "{python}"
    assert task.to_dict()["schema_version"] == "eval-v1"


def test_command_grader_reports_pass_and_failure(tmp_path):
    passed = CommandGrader(
        [CommandSpec(argv=("{python}", "-c", "raise SystemExit(0)"), name="pass")]
    ).grade(tmp_path)
    failed = CommandGrader(
        [CommandSpec(argv=("{python}", "-c", "raise SystemExit(3)"), name="fail")]
    ).grade(tmp_path)

    assert passed[0].passed is True
    assert passed[0].exit_code == 0
    assert failed[0].passed is False
    assert failed[0].exit_code == 3


def test_eval_runner_closes_task_trace_grade_result_loop(tmp_path):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    (fixture / "sample.txt").write_text("buggy\n", encoding="utf-8")

    task = EvalTask(
        task_id="phase1-demo",
        suite="coding-core",
        prompt="Replace buggy with fixed in sample.txt.",
        fixture_repo=str(fixture),
        grader_commands=(
            CommandSpec(
                name="artifact-check",
                argv=(
                    "{python}",
                    "-c",
                    (
                        "from pathlib import Path; "
                        "raise SystemExit(0 if Path('sample.txt').read_text().strip() == 'fixed' else 1)"
                    ),
                ),
            ),
        ),
        allowed_tools=("read_file", "patch_file"),
        max_steps=4,
        max_new_tokens=64,
    )

    def model_factory(task, trial_index, variant):
        del task, trial_index, variant
        return FakeModelClient(
            [
                '<tool>{"name":"patch_file","args":{"path":"sample.txt","old_text":"buggy","new_text":"fixed"}}</tool>',
                "<final>Fixed.</final>",
            ]
        )

    runner = EvalRunner(
        model_client_factory=model_factory,
        output_root=tmp_path / "results",
        approval_policy="auto",
    )

    result = runner.run(task, trial_index=1, variant="phase1")

    assert result.passed is True
    assert result.outcome_passed is True
    assert result.runner_succeeded is True
    assert result.tool_calls == 1
    assert result.model_calls == 2
    assert result.native_run_id.startswith("run_")
    assert Path(result.native_trace_path).exists()
    assert Path(result.eval_trace_path).exists()

    result_path = tmp_path / "results" / "phase1-demo--phase1--trial-001" / "result.json"
    persisted = json.loads(result_path.read_text(encoding="utf-8"))
    assert persisted["passed"] is True

    events = [
        json.loads(line)["event"]
        for line in Path(result.eval_trace_path).read_text(encoding="utf-8").splitlines()
    ]
    assert events == [
        "eval.trial_started",
        "eval.agent_started",
        "eval.agent_finished",
        "eval.grader_started",
        "eval.grader_finished",
        "eval.trial_finished",
    ]
