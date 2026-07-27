from pico.decisions import AgentDecisionParser, FinalDecision, RetryDecision, ToolDecision
from pico.model_types import ModelResponse, ModelToolCall
from pico.providers import FakeModelClient
from pico.model_types import ModelRequest


def test_typed_fake_response_carries_usage_without_runtime_side_channel():
    client = FakeModelClient(["<final>ok</final>"])
    client.last_completion_metadata = {"input_tokens": 10, "output_tokens": 2}

    response = client.complete_response(ModelRequest(prompt="hello", max_new_tokens=20))

    assert response.text == "<final>ok</final>"
    assert response.usage.input_tokens == 10
    assert response.usage.output_tokens == 2


def test_decision_parser_prioritizes_native_tool_call():
    response = ModelResponse(
        response_id="r1",
        tool_calls=(ModelToolCall(call_id="c1", name="read_file", arguments={"path": "README.md"}),),
    )

    decision = AgentDecisionParser(strict_text=True).parse(response)

    assert decision == ToolDecision(call_id="c1", name="read_file", arguments={"path": "README.md"})


def test_strict_decision_parser_rejects_plain_text_and_unclosed_blocks():
    parser = AgentDecisionParser(strict_text=True)

    plain = parser.parse(ModelResponse.from_text("done"))
    partial = parser.parse(ModelResponse.from_text("<final>partial"))

    assert isinstance(plain, RetryDecision)
    assert plain.code == "missing_action_block"
    assert isinstance(partial, RetryDecision)
    assert partial.code == "unclosed_block"


def test_compatibility_parser_accepts_plain_text_final():
    decision = AgentDecisionParser(strict_text=False).parse(ModelResponse.from_text("done"))
    assert decision == FinalDecision("done")
