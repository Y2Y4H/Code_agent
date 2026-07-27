from pathlib import Path

from pico.tool_context import ToolContext
from pico.tools import build_tool_registry, tool_delegate, tool_read_file


def test_tool_context_supports_file_tools_without_full_pico(tmp_path):
    (tmp_path / "sample.txt").write_text("alpha\n", encoding="utf-8")
    context = ToolContext(
        root=tmp_path,
        path_resolver=lambda raw_path: (tmp_path / raw_path).resolve(),
        shell_env_provider=lambda: {"PWD": str(tmp_path)},
        depth=0,
        max_depth=1,
        spawn_delegate=lambda args: "unused",
    )

    result = tool_read_file(context, {"path": "sample.txt", "start": 1, "end": 1})

    assert "# sample.txt" in result
    assert "alpha" in result


def test_delegate_uses_context_spawn_without_runtime_import(tmp_path):
    calls = []
    context = ToolContext(
        root=tmp_path,
        path_resolver=lambda raw_path: Path(tmp_path / raw_path),
        shell_env_provider=lambda: {"PWD": str(tmp_path)},
        depth=0,
        max_depth=1,
        spawn_delegate=lambda args: calls.append(args) or "delegate_result:\nDone",
    )

    result = tool_delegate(context, {"task": "inspect README.md", "max_steps": 2})

    assert result == "delegate_result:\nDone"
    assert calls == [{"task": "inspect README.md", "max_steps": 2}]


def test_build_tool_registry_binds_runners_to_tool_context(tmp_path):
    context = ToolContext(
        root=tmp_path,
        path_resolver=lambda raw_path: Path(tmp_path / raw_path),
        shell_env_provider=lambda: {"PWD": str(tmp_path)},
        depth=1,
        max_depth=1,
        spawn_delegate=lambda args: "unused",
    )

    tools = build_tool_registry(context)

    assert "read_file" in tools
    assert "delegate" not in tools


def test_tool_definition_exposes_json_schema_and_applies_defaults(tmp_path):
    context = ToolContext(
        root=tmp_path,
        path_resolver=lambda raw_path: Path(tmp_path / raw_path),
        shell_env_provider=lambda: {"PWD": str(tmp_path)},
        depth=1,
        max_depth=1,
        spawn_delegate=lambda args: "unused",
    )
    (tmp_path / "sample.txt").write_text("alpha\n", encoding="utf-8")

    tool = build_tool_registry(context)["read_file"]
    args = tool.validate_arguments({"path": "sample.txt"})

    assert tool.parameters["type"] == "object"
    assert tool.parameters["additionalProperties"] is False
    assert args == {"path": "sample.txt", "start": 1, "end": 200}


def test_tool_definition_rejects_unknown_and_wrong_typed_arguments(tmp_path):
    context = ToolContext(
        root=tmp_path,
        path_resolver=lambda raw_path: Path(tmp_path / raw_path),
        shell_env_provider=lambda: {"PWD": str(tmp_path)},
        depth=1,
        max_depth=1,
        spawn_delegate=lambda args: "unused",
    )
    tool = build_tool_registry(context)["run_shell"]

    try:
        tool.validate_arguments({"command": "echo ok", "extra": True})
        raise AssertionError("expected unknown argument rejection")
    except ValueError as exc:
        assert "unexpected argument" in str(exc)

    try:
        tool.validate_arguments({"command": "echo ok", "timeout": "20"})
        raise AssertionError("expected type rejection")
    except ValueError as exc:
        assert "timeout must be integer" in str(exc)
