#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import re
import shutil
import subprocess
import sys

MARKER = "# PICO_EVAL_WORKSPACE_ISOLATION_V1"
HELPERS = '# PICO_EVAL_WORKSPACE_ISOLATION_V1\ndef _tree_fingerprint(root):\n    root = Path(root).resolve()\n    ignored_names = {\n        ".git",\n        ".pico",\n        "__pycache__",\n        ".pytest_cache",\n        ".ruff_cache",\n    }\n\n    digest = hashlib.sha256()\n    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):\n        if not path.is_file():\n            continue\n\n        relative = path.relative_to(root)\n        if any(part in ignored_names for part in relative.parts):\n            continue\n\n        digest.update(relative.as_posix().encode("utf-8"))\n        digest.update(b"\\0")\n        digest.update(path.read_bytes())\n        digest.update(b"\\0")\n\n    return digest.hexdigest()\n\n\ndef _git(workspace, args):\n    workspace = Path(workspace).resolve()\n    completed = subprocess.run(\n        ["git", *args],\n        cwd=workspace,\n        capture_output=True,\n        text=True,\n        timeout=15,\n        check=False,\n    )\n\n    if completed.returncode != 0:\n        detail = (\n            completed.stderr.strip()\n            or completed.stdout.strip()\n            or "unknown git error"\n        )\n        raise RuntimeError(\n            "evaluation git command failed: "\n            f"git {\' \'.join(args)}: {detail}"\n        )\n\n    return completed.stdout.strip()\n\n\ndef _initialize_eval_git_repo(workspace):\n    workspace = Path(workspace).resolve()\n\n    _git(workspace, ["init", "-q"])\n    _git(workspace, ["config", "user.name", "Pico Eval"])\n    _git(\n        workspace,\n        ["config", "user.email", "pico-eval@local.invalid"],\n    )\n    _git(workspace, ["config", "commit.gpgsign", "false"])\n    _git(workspace, ["config", "core.autocrlf", "false"])\n    _git(workspace, ["add", "-f", "-A"])\n    _git(\n        workspace,\n        [\n            "commit",\n            "--allow-empty",\n            "--no-gpg-sign",\n            "-qm",\n            "eval baseline",\n        ],\n    )\n\n    return workspace\n\n\ndef _build_isolated_workspace(workspace_dir):\n    expected_root = Path(workspace_dir).resolve()\n\n    workspace = WorkspaceContext.build(\n        expected_root,\n        repo_root_override=expected_root,\n    )\n\n    actual_root = Path(workspace.repo_root).resolve()\n    if actual_root != expected_root:\n        raise RuntimeError(\n            "evaluation workspace isolation failed: "\n            f"expected repo_root={expected_root}, "\n            f"got repo_root={actual_root}"\n        )\n\n    git_root = Path(\n        _git(\n            expected_root,\n            ["rev-parse", "--show-toplevel"],\n        )\n    ).resolve()\n\n    if git_root != expected_root:\n        raise RuntimeError(\n            "evaluation Git isolation failed: "\n            f"expected git_root={expected_root}, "\n            f"got git_root={git_root}"\n        )\n\n    return workspace\n'
REGRESSION_TEST = 'import json\nfrom pathlib import Path\nimport subprocess\n\nfrom pico.evaluation import CommandSpec, EvalRunner, EvalTask\nfrom pico.providers.clients import FakeModelClient\n\n\ndef test_eval_runner_isolates_trial_inside_outer_git_repo(tmp_path):\n    outer_repo = tmp_path / "outer-repo"\n    outer_repo.mkdir()\n\n    subprocess.run(["git", "init", "-q"], cwd=outer_repo, check=True)\n    subprocess.run(\n        ["git", "config", "user.name", "Test"],\n        cwd=outer_repo,\n        check=True,\n    )\n    subprocess.run(\n        ["git", "config", "user.email", "test@example.invalid"],\n        cwd=outer_repo,\n        check=True,\n    )\n\n    outer_marker = outer_repo / "outer-only.txt"\n    outer_marker.write_text("must not be touched\\n", encoding="utf-8")\n\n    fixture = outer_repo / "fixtures" / "task-001" / "repo"\n    fixture.mkdir(parents=True)\n\n    fixture_file = fixture / "target.txt"\n    fixture_file.write_text("buggy\\n", encoding="utf-8")\n\n    task = EvalTask(\n        task_id="workspace-isolation",\n        suite="coding-core",\n        prompt="Replace buggy with fixed in target.txt.",\n        fixture_repo=str(fixture),\n        grader_commands=(\n            CommandSpec(\n                name="artifact-check",\n                argv=(\n                    "{python}",\n                    "-c",\n                    (\n                        "from pathlib import Path; "\n                        "raise SystemExit("\n                        "0 if Path(\'target.txt\').read_text().strip() == \'fixed\' "\n                        "else 1)"\n                    ),\n                ),\n            ),\n        ),\n        allowed_tools=("list_files", "patch_file"),\n        max_steps=4,\n        max_new_tokens=64,\n    )\n\n    def model_factory(task, trial_index, variant):\n        del task, trial_index, variant\n        return FakeModelClient(\n            [\n                \'<tool>{"name":"list_files","args":{"path":"."}}</tool>\',\n                (\n                    \'<tool>{"name":"patch_file","args":{\'\n                    \'"path":"target.txt",\'\n                    \'"old_text":"buggy",\'\n                    \'"new_text":"fixed"}}</tool>\'\n                ),\n                "<final>Fixed.</final>",\n            ]\n        )\n\n    runner = EvalRunner(\n        model_client_factory=model_factory,\n        output_root=outer_repo / "artifacts" / "evals",\n        approval_policy="auto",\n    )\n\n    result = runner.run(\n        task,\n        trial_index=1,\n        variant="baseline",\n    )\n\n    assert result.passed is True\n\n    trial_workspace = (\n        outer_repo\n        / "artifacts"\n        / "evals"\n        / "workspace-isolation--baseline--trial-001"\n        / "workspace"\n    )\n\n    assert (\n        trial_workspace / "target.txt"\n    ).read_text(encoding="utf-8").strip() == "fixed"\n\n    assert fixture_file.read_text(encoding="utf-8").strip() == "buggy"\n    assert outer_marker.read_text(encoding="utf-8") == "must not be touched\\n"\n\n    discovered_root = subprocess.run(\n        ["git", "rev-parse", "--show-toplevel"],\n        cwd=trial_workspace,\n        capture_output=True,\n        text=True,\n        check=True,\n    ).stdout.strip()\n\n    assert Path(discovered_root).resolve() == trial_workspace.resolve()\n\n    native_events = [\n        json.loads(line)\n        for line in Path(result.native_trace_path)\n        .read_text(encoding="utf-8")\n        .splitlines()\n        if line.strip()\n    ]\n    tool_events = [\n        event\n        for event in native_events\n        if event.get("event") == "tool_executed"\n    ]\n    assert tool_events\n\n    first_result = str(tool_events[0].get("result", ""))\n    assert "target.txt" in first_result\n    assert "outer-only.txt" not in first_result\n'


def _replace_once(text, old, new, label, already=None):
    if old in text:
        return text.replace(old, new, 1), True
    if already and already(text):
        return text, False
    raise RuntimeError(
        f"Cannot locate expected block for {label}. "
        "The target source may differ from pico-evaluation-phase1."
    )


def _patch_runner(text):
    changes = []

    if re.search(r"(?m)^import hashlib$", text) is None:
        if "import json\n" not in text:
            raise RuntimeError("runner.py import block is unexpected")
        text = text.replace("import json\n", "import hashlib\nimport json\n", 1)
        changes.append("add hashlib import")

    start = text.find("def _copy_fixture(source, destination):")
    end = text.find("\ndef _load_json(path, default=None):", start)
    if start < 0 or end < 0:
        raise RuntimeError("_copy_fixture() or _load_json() not found")

    copy_block = text[start:end]
    if '".git",' not in copy_block:
        new_copy = """def _copy_fixture(source, destination):
    source = Path(source).resolve()
    destination = Path(destination).resolve()

    if not source.is_dir():
        raise FileNotFoundError(f"fixture repo does not exist: {source}")

    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns(
            ".git",
            ".pico",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
        ),
    )
    return destination
"""
        text = text[:start] + new_copy + text[end:]
        changes.append("ignore .git while copying fixture")

    if MARKER not in text:
        anchor = "\ndef _load_json(path, default=None):"
        if anchor not in text:
            raise RuntimeError("_load_json insertion anchor not found")
        text = text.replace(
            anchor,
            "\n\n" + HELPERS + "\n\n\ndef _load_json(path, default=None):",
            1,
        )
        changes.append("add workspace isolation helpers")

    old = """        fixture_repo = Path(task.fixture_repo).resolve()
        trial_id = f"{_safe_name(task.task_id)}--{_safe_name(variant)}--trial-{trial_index:03d}"
"""
    new = """        fixture_repo = Path(task.fixture_repo).resolve()
        fixture_fingerprint_before = _tree_fingerprint(fixture_repo)

        trial_id = f"{_safe_name(task.task_id)}--{_safe_name(variant)}--trial-{trial_index:03d}"
"""
    text, changed = _replace_once(
        text, old, new, "fixture fingerprint before",
        lambda value: "fixture_fingerprint_before = _tree_fingerprint" in value,
    )
    if changed:
        changes.append("fingerprint fixture before trial")

    old = """        workspace_dir = trial_dir / "workspace"
        _copy_fixture(fixture_repo, workspace_dir)

        # Keep evaluator artifacts outside the evaluated repo so the harness does
"""
    new = """        workspace_dir = trial_dir / "workspace"
        _copy_fixture(fixture_repo, workspace_dir)
        _initialize_eval_git_repo(workspace_dir)

        # Keep evaluator artifacts outside the evaluated repo so the harness does
"""
    text, changed = _replace_once(
        text, old, new, "nested trial git",
        lambda value: "_initialize_eval_git_repo(workspace_dir)" in value,
    )
    if changed:
        changes.append("initialize nested Git repo for trial")

    old = "            workspace = WorkspaceContext.build(workspace_dir)\n"
    new = "            workspace = _build_isolated_workspace(workspace_dir)\n"
    text, changed = _replace_once(
        text, old, new, "isolated WorkspaceContext",
        lambda value: "workspace = _build_isolated_workspace(workspace_dir)" in value,
    )
    if changed:
        changes.append("pin WorkspaceContext to trial")

    old = """                strict_model_output=self.strict_model_output,
            )
            trace.write(
"""
    new = """                strict_model_output=self.strict_model_output,
            )

            expected_root = workspace_dir.resolve()
            actual_agent_root = Path(agent.root).resolve()
            if actual_agent_root != expected_root:
                raise RuntimeError(
                    "Pico root escaped evaluation workspace: "
                    f"expected={expected_root}, actual={actual_agent_root}"
                )

            trace.write(
"""
    text, changed = _replace_once(
        text, old, new, "Pico root assertion",
        lambda value: "Pico root escaped evaluation workspace" in value,
    )
    if changed:
        changes.append("fail closed if Pico.root escapes trial")

    old = """                    "allowed_tools": list(effective_allowed_tools or ()),
                },
            )
"""
    new = """                    "allowed_tools": list(effective_allowed_tools or ()),
                    "trial_workspace": str(workspace_dir.resolve()),
                    "workspace_repo_root": str(Path(workspace.repo_root).resolve()),
                    "agent_root": str(Path(agent.root).resolve()),
                },
            )
"""
    text, changed = _replace_once(
        text, old, new, "root trace metadata",
        lambda value: '"trial_workspace": str(workspace_dir.resolve())' in value,
    )
    if changed:
        changes.append("record effective roots in eval trace")

    old = """            final_answer = agent.ask(task.prompt)
            task_state = agent.current_task_state
"""
    new = """            final_answer = agent.ask(task.prompt)

            refreshed_root = Path(agent.workspace.repo_root).resolve()
            if refreshed_root != expected_root:
                raise RuntimeError(
                    "Pico workspace metadata escaped evaluation workspace "
                    "after runtime refresh: "
                    f"expected={expected_root}, actual={refreshed_root}"
                )

            task_state = agent.current_task_state
"""
    text, changed = _replace_once(
        text, old, new, "post-run root assertion",
        lambda value: "after runtime refresh" in value,
    )
    if changed:
        changes.append("verify root after runtime refresh")

    old = """        native_metrics = _native_trace_metrics(native_trace_path) if native_trace_path else {
"""
    new = """        fixture_fingerprint_after = _tree_fingerprint(fixture_repo)
        if fixture_fingerprint_after != fixture_fingerprint_before:
            mutation_error = (
                "evaluation fixture mutated during trial: "
                f"before={fixture_fingerprint_before}, "
                f"after={fixture_fingerprint_after}"
            )
            runner_error = (
                f"{runner_error}; {mutation_error}"
                if runner_error
                else mutation_error
            )
            trace.write(
                "eval.fixture_mutated",
                {
                    "before": fixture_fingerprint_before,
                    "after": fixture_fingerprint_after,
                    "fixture_repo": str(fixture_repo),
                },
            )

        native_metrics = _native_trace_metrics(native_trace_path) if native_trace_path else {
"""
    text, changed = _replace_once(
        text, old, new, "fixture immutability check",
        lambda value: "evaluation fixture mutated during trial" in value,
    )
    if changed:
        changes.append("verify source fixture stayed immutable")

    return text, changes


def _patch_runtime(text):
    if "repo_root_override=self.root" in text:
        return text, []

    old = "WorkspaceContext.build(self.root)"
    if old not in text:
        raise RuntimeError(
            "WorkspaceContext.build(self.root) not found in pico/runtime.py"
        )

    new = """WorkspaceContext.build(
                self.root,
                # Runtime root is an invariant after initialization.
                repo_root_override=self.root,
            )"""
    text = text.replace(old, new, 1)
    return text, ["pin runtime workspace refresh to self.root"]


def _run(cmd, cwd, check=True):
    completed = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and completed.returncode != 0:
        raise RuntimeError(
            f"command failed: {' '.join(map(str, cmd))}\n"
            f"stdout:\n{completed.stdout}\n"
            f"stderr:\n{completed.stderr}"
        )
    return completed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=".")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-tests", action="store_true")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    runner_path = repo / "pico" / "evaluation" / "runner.py"
    runtime_path = repo / "pico" / "runtime.py"
    test_path = repo / "tests" / "test_eval_workspace_isolation_fix.py"

    if not runner_path.is_file() or not runtime_path.is_file():
        raise FileNotFoundError(
            "Point --repo at the pico-evaluation-phase1 repository root."
        )

    runner_before = runner_path.read_text(encoding="utf-8")
    runtime_before = runtime_path.read_text(encoding="utf-8")

    runner_after, runner_changes = _patch_runner(runner_before)
    runtime_after, runtime_changes = _patch_runtime(runtime_before)

    print("=" * 72)
    print("Pico Eval Workspace Isolation Fix")
    print("=" * 72)
    print(f"repo: {repo}")
    for item in runner_changes:
        print(f"[CHANGE] runner.py: {item}")
    for item in runtime_changes:
        print(f"[CHANGE] runtime.py: {item}")

    if args.dry_run:
        print("[PASS] dry-run matched expected Phase-1 source")
        return 0

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = repo / f".pico-eval-fix-backup-{timestamp}"

    for source in (runner_path, runtime_path):
        destination = backup_root / source.relative_to(repo)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

    if test_path.exists():
        destination = backup_root / test_path.relative_to(repo)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(test_path, destination)

    runner_path.write_text(runner_after, encoding="utf-8")
    runtime_path.write_text(runtime_after, encoding="utf-8")
    test_path.parent.mkdir(parents=True, exist_ok=True)
    test_path.write_text(REGRESSION_TEST, encoding="utf-8")

    print(f"[BACKUP] {backup_root}")

    _run(
        [
            sys.executable,
            "-m",
            "py_compile",
            str(runner_path),
            str(runtime_path),
            str(test_path),
        ],
        cwd=repo,
    )
    print("[PASS] py_compile")

    git_probe = _run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=repo,
        check=False,
    )
    if git_probe.returncode == 0:
        diff_check = _run(
            ["git", "diff", "--check"],
            cwd=repo,
            check=False,
        )
        if diff_check.returncode != 0:
            raise RuntimeError(
                "git diff --check failed:\n"
                + diff_check.stdout
                + diff_check.stderr
            )
        print("[PASS] git diff --check")

    if not args.no_tests:
        test_run = _run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                str(test_path.relative_to(repo)),
            ],
            cwd=repo,
            check=False,
        )
        if test_run.returncode != 0:
            print("[WARN] focused regression test failed:")
            print(test_run.stdout)
            print(test_run.stderr)
            return 3
        print("[PASS] workspace isolation regression test")
        if test_run.stdout.strip():
            print(test_run.stdout.strip())

    print()
    print("Fix applied successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
