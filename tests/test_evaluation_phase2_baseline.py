import json
from pathlib import Path

from pico.evaluation import (
    CommandSpec,
    EvalRunner,
    EvalSuite,
    EvalSuiteRunner,
    audit_baseline,
    analyze_experiment,
    build_summary,
    write_analysis_artifacts,
)
from pico.providers.clients import FakeModelClient


def _write_task(root, task_id):
    task_dir = root / task_id
    repo = task_dir / "repo"
    repo.mkdir(parents=True)
    (repo / "target.txt").write_text("buggy\n", encoding="utf-8")
    (task_dir / "task.json").write_text(
        json.dumps(
            {
                "schema_version": "eval-v1",
                "task_id": task_id,
                "suite": "coding-core",
                "prompt": "Replace buggy with fixed in target.txt.",
                "fixture_repo": "repo",
                "grader_commands": [
                    {
                        "name": "artifact",
                        "argv": [
                            "{python}",
                            "-c",
                            "from pathlib import Path; raise SystemExit(0 if Path('target.txt').read_text().strip() == 'fixed' else 1)",
                        ],
                    }
                ],
                "max_steps": 4,
                "max_new_tokens": 64,
                "allowed_tools": ["list_files", "patch_file"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def test_suite_discovery_preflight_and_repeated_trials(tmp_path):
    dataset = tmp_path / "dataset"
    _write_task(dataset, "task-001")
    _write_task(dataset, "task-002")

    suite = EvalSuite.discover(dataset, suite_id="test-suite")
    assert len(suite.tasks) == 2
    audit = audit_baseline(suite)
    assert all(item.valid for item in audit)

    def factory(task, trial_index, variant):
        del task, trial_index, variant
        return FakeModelClient(
            [
                '<tool>{"name":"list_files","args":{"path":"."}}</tool>',
                '<tool>{"name":"patch_file","args":{"path":"target.txt","old_text":"buggy","new_text":"fixed"}}</tool>',
                "<final>Fixed.</final>",
            ]
        )

    experiment = tmp_path / "experiment"
    runner = EvalRunner(
        model_client_factory=factory,
        output_root=experiment / "trials",
        approval_policy="auto",
    )
    completed, failures = EvalSuiteRunner(runner, experiment).run(
        suite,
        trials_per_task=2,
        variant="baseline",
    )
    assert len(completed) == 4
    assert failures == ()

    analyses = analyze_experiment(experiment)
    assert len(analyses) == 4
    assert all(item.validity == "VALID" for item in analyses)
    assert all(item.passed for item in analyses)

    summary = build_summary(analyses)
    assert summary["trial_success_rate"] == 100.0
    assert summary["reliable_pass_rate"] == 100.0

    written = write_analysis_artifacts(experiment, analyses)
    assert written["valid_trials"] == 4
    assert (experiment / "report.html").exists()
    assert (experiment / "trials.csv").exists()
    assert (experiment / "summary.json").exists()


def test_analysis_classifies_investigation_loop(tmp_path):
    experiment = tmp_path / "experiment"
    trial = experiment / "trials" / "task-003--baseline--trial-001"
    trial.mkdir(parents=True)
    native = trial / "trace.jsonl"
    events = []
    for index in range(5):
        events.append(
            {
                "event": "tool_executed",
                "name": "search",
                "args": {"path": ".", "pattern": f"thing{index}"},
                "tool_status": "ok",
                "duration_ms": 1,
                "result": "no matches",
                "workspace_changed": False,
            }
        )
    native.write_text("\n".join(json.dumps(item) for item in events) + "\n", encoding="utf-8")
    (trial / "workspace").mkdir()
    result = {
        "trial": {
            "trial_id": trial.name,
            "task_id": "task-003",
            "trial_index": 1,
            "variant": "baseline",
            "workspace_path": str(trial / "workspace"),
        },
        "passed": False,
        "outcome_passed": False,
        "runner_succeeded": True,
        "agent_status": "stopped",
        "stop_reason": "step_limit_reached",
        "input_tokens": 100,
        "output_tokens": 20,
        "duration_ms": 1000,
        "model_calls": 5,
        "tool_calls": 5,
        "native_trace_path": str(native),
        "grader_results": [
            {
                "name": "pytest",
                "passed": False,
                "exit_code": 1,
                "expected_exit_code": 0,
                "duration_ms": 10,
                "stdout": "1 failed",
                "stderr": "",
                "error": "",
            }
        ],
        "error": "",
    }
    (trial / "result.json").write_text(json.dumps(result), encoding="utf-8")
    analyses = analyze_experiment(experiment)
    assert len(analyses) == 1
    assert analyses[0].primary_failure == "INVESTIGATION_LOOP"
    assert "MAX_STEPS" in analyses[0].failure_signals
