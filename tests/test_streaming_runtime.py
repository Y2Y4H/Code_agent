import json
from unittest.mock import patch

import pytest

from pico.model_types import ModelRequest
from pico.providers import FakeModelClient, OpenAICompatibleModelClient
from pico.providers.accumulator import IncompleteModelResponseError, ResponseAccumulator
from pico.providers.events import ResponseCompleted, ResponseStarted, TextDelta
from pico.providers.sse import decode_sse_chunks


def test_sse_decoder_handles_chunk_boundaries_and_multiline_data():
    frames = list(decode_sse_chunks([
        b"event: message\ndata: {\"a\":",
        b" 1,\ndata: \"b\": 2}\n\n",
    ]))

    assert len(frames) == 1
    assert frames[0].event == "message"
    assert frames[0].data == '{"a": 1,\n"b": 2}'


def test_accumulator_rejects_eof_before_terminal_event():
    accumulator = ResponseAccumulator()
    accumulator.apply(ResponseStarted("r1"))
    accumulator.apply(TextDelta("<final>partial"))

    with pytest.raises(IncompleteModelResponseError):
        accumulator.finalize()


def test_fake_stream_only_commits_after_completed_event():
    client = FakeModelClient([[
        ResponseStarted("r1"),
        TextDelta("<final>ok</final>"),
        ResponseCompleted("r1", "completed"),
    ]])

    response = client.complete_response(ModelRequest("hello", 32))

    assert response.text == "<final>ok</final>"
    assert response.response_id == "r1"


def test_openai_streaming_adapter_requires_response_completed():
    class FakeResponse:
        headers = {"Content-Type": "text/event-stream"}

        def __init__(self):
            self.body = (
                'data: {"type":"response.created","response":{"id":"r1"}}\n\n'
                'data: {"type":"response.output_text.delta","delta":"<final>partial"}\n\n'
            ).encode()
            self.done = False

        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size=-1):
            if self.done: return b""
            self.done = True
            return self.body

    client = OpenAICompatibleModelClient("m", "https://example.test/v1", "k", 0, 10)
    with patch("urllib.request.urlopen", return_value=FakeResponse()):
        with pytest.raises(IncompleteModelResponseError):
            client.complete_response(ModelRequest("hello", 20))


def test_openai_streaming_adapter_builds_completed_response():
    captured = {}

    class FakeResponse:
        headers = {"Content-Type": "text/event-stream"}

        def __init__(self):
            self.body = (
                'data: {"type":"response.created","response":{"id":"r1","model":"m"}}\n\n'
                'data: {"type":"response.output_text.delta","delta":"<final>"}\n\n'
                'data: {"type":"response.output_text.done","text":"<final>ok</final>"}\n\n'
                'data: {"type":"response.completed","response":{"id":"r1","status":"completed","usage":{"input_tokens":4,"output_tokens":2}}}\n\n'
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

    client = OpenAICompatibleModelClient("m", "https://example.test/v1", "k", 0, 10)
    with patch("urllib.request.urlopen", fake_urlopen):
        response = client.complete_response(ModelRequest("hello", 20))

    assert captured["body"]["stream"] is True
    assert response.response_id == "r1"
    assert response.text == "<final>ok</final>"
    assert response.usage.input_tokens == 4
