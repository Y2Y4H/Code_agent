import json
from unittest.mock import patch

from pico import FakeModelClient, Pico, SessionStore, WorkspaceContext
from pico.model_types import ModelRequest, ModelResponse, ModelToolCall
from pico.providers import OpenAICompatibleModelClient
from pico.tool_journal import ToolCallJournal


def build_agent(tmp_path, client=None):
    workspace = WorkspaceContext.build(tmp_path)
    store = SessionStore(tmp_path / ".pico" / "sessions")
    return Pico(
        model_client=client or FakeModelClient([]),
        workspace=workspace,
        session_store=store,
        approval_policy="auto",
    )


def test_openai_native_tool_schema_and_call_are_provider_neutral(tmp_path):
    captured = {}

    class FakeResponse:
        headers = {"Content-Type": "text/event-stream"}

        def __init__(self):
            self.body = (
                'data: {"type":"response.created","response":{"id":"r1","model":"m"}}\n\n'
                'data: {"type":"response.output_item.added","output_index":0,"item":{"id":"item1","call_id":"c1","type":"function_call","name":"read_file"}}\n\n'
                'data: {"type":"response.function_call_arguments.delta","item_id":"c1","delta":"{\\"path\\":\\"README.md\\"}"}\n\n'
                'data: {"type":"response.function_call_arguments.done","item_id":"c1","name":"read_file","arguments":"{\\"path\\":\\"README.md\\"}"}\n\n'
                'data: {"type":"response.completed","response":{"id":"r1","status":"completed","usage":{"input_tokens":5,"output_tokens":3}}}\n\n'
            ).encode()
            self.done = False

        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size=-1):
            if self.done: return b""
            self.done = True
            return self.body

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data.decode())
        return FakeResponse()

    agent = build_agent(tmp_path)
    tool = agent.tools["read_file"]
    client = OpenAICompatibleModelClient("m", "https://example.test/v1", "k", 0, 10)

    with patch("urllib.request.urlopen", fake_urlopen):
        response = client.complete_response(
            ModelRequest("inspect", 50, tool_protocol="native", tools=(tool,))
        )

    encoded = captured["body"]["tools"][0]
    assert encoded["name"] == "read_file"
    assert encoded["strict"] is True
    assert encoded["parameters"]["additionalProperties"] is False
    assert response.tool_calls == (
        ModelToolCall(call_id="c1", name="read_file", arguments={"path": "README.md"}),
    )


def test_tool_call_journal_prevents_duplicate_side_effects(tmp_path):
    agent = build_agent(tmp_path)
    agent.tool_call_journal = ToolCallJournal(tmp_path / "tool_calls.jsonl")

    first = agent.execute_tool(
        "write_file",
        {"path": "result.txt", "content": "first"},
        response_id="r1",
        call_id="c1",
    )
    replay = agent.execute_tool(
        "write_file",
        {"path": "result.txt", "content": "second"},
        response_id="r1",
        call_id="c1",
    )

    assert first.metadata["idempotent_replay"] is False
    assert replay.metadata["idempotent_replay"] is True
    assert (tmp_path / "result.txt").read_text() == "first"

    reloaded = ToolCallJournal(tmp_path / "tool_calls.jsonl")
    assert reloaded.get("r1", "c1")["content"] == first.content


def test_agent_loop_executes_native_tool_then_accepts_final(tmp_path):
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")

    class NativeFake(FakeModelClient):
        supports_native_tools = True

    client = NativeFake([
        ModelResponse(
            response_id="r1",
            tool_calls=(
                ModelToolCall("c1", "read_file", {"path": "README.md", "start": 1, "end": 1}),
            ),
            finish_reason="tool_call",
        ),
        "<final>Done.</final>",
    ])
    agent = build_agent(tmp_path, client)

    answer = agent.ask("Inspect README")

    assert answer == "Done."
    tool_events = [item for item in agent.session["history"] if item["role"] == "tool"]
    assert tool_events[0]["call_id"] == "c1"
    assert tool_events[0]["response_id"] == "r1"
    assert (agent.current_run_dir / "tool_calls.jsonl").exists()
