from pico.prompt_prefix import build_prompt_prefix, tool_signature
from pico.tools import build_tool_registry
from pico.workspace import WorkspaceContext


class _Agent:
    depth = 0
    max_depth = 1

    def __init__(self, root):
        self.root = root


def test_tool_signature_is_stable_across_registry_insertion_order(tmp_path):
    tools = {
        "b": {"schema": {"path": "str"}, "risky": False, "description": "B", "run": object()},
        "a": {"schema": {"command": "str"}, "risky": True, "description": "A", "run": object()},
    }
    reordered = {"a": tools["a"], "b": tools["b"]}

    assert tool_signature(tools) == tool_signature(reordered)


def test_build_prompt_prefix_renders_tools_and_workspace_metadata(tmp_path):
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")
    workspace = WorkspaceContext.build(tmp_path)
    tools = build_tool_registry(_Agent(tmp_path))

    prefix = build_prompt_prefix(workspace=workspace, tools=tools, built_at="2026-06-02T00:00:00+08:00")

    assert "You are pico" in prefix.text
    assert "Tools:" in prefix.text
    assert "- read_file(" in prefix.text
    assert "Workspace:" in prefix.text
    assert prefix.hash
    assert prefix.workspace_fingerprint == workspace.fingerprint()
    assert prefix.tool_signature == tool_signature(tools)
    assert prefix.built_at == "2026-06-02T00:00:00+08:00"


def test_tool_signature_changes_when_machine_schema_constraints_change():
    base = {
        "read": {
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "maximum": 10}},
            },
            "schema": {"limit": "int"},
            "risky": False,
            "description": "read",
        }
    }
    changed = {
        "read": {
            **base["read"],
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "maximum": 20}},
            },
        }
    }

    assert tool_signature(base) != tool_signature(changed)


def test_native_tool_prefix_uses_function_tools_without_text_tool_examples(tmp_path):
    workspace = WorkspaceContext.build(tmp_path)
    tools = build_tool_registry(_Agent(tmp_path))

    prefix = build_prompt_prefix(workspace=workspace, tools=tools, native_tools=True)

    assert "provider-native function tools" in prefix.text
    assert "Do not emit textual <tool> blocks" in prefix.text
    assert '<tool>{"name":"read_file"' not in prefix.text
    assert "<final>Done.</final>" in prefix.text
