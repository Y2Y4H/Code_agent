"""Build a complete, validated ModelResponse from typed stream events."""

from dataclasses import dataclass, field
import json

from ..model_types import ModelResponse, ModelToolCall, Usage
from .events import (
    KeepAlive,
    ModelEvent,
    ResponseCompleted,
    ResponseFailed,
    ResponseStarted,
    TextCompleted,
    TextDelta,
    ToolArgumentsDelta,
    ToolCallCompleted,
    ToolCallStarted,
    UnknownEvent,
    UsageUpdated,
)


class ModelStreamError(RuntimeError):
    pass


class IncompleteModelResponseError(ModelStreamError):
    pass


class InvalidToolArgumentsError(ModelStreamError):
    pass


@dataclass
class _ToolBuilder:
    call_id: str
    name: str = ""
    argument_parts: list[str] = field(default_factory=list)
    final_arguments_json: str | None = None

    def arguments_json(self) -> str:
        if self.final_arguments_json is not None:
            return self.final_arguments_json
        return "".join(self.argument_parts)


class ResponseAccumulator:
    def __init__(self):
        self.response_id: str | None = None
        self.text_parts: list[str] = []
        self.completed_text: str | None = None
        self.tool_calls: dict[str, _ToolBuilder] = {}
        self.usage = Usage()
        self.finish_reason: str | None = None
        self.provider_metadata: dict = {}
        self.completed = False
        self.failure: ResponseFailed | None = None

    def apply(self, event: ModelEvent) -> None:
        if self.completed:
            raise ModelStreamError("received an event after response completion")
        if isinstance(event, ResponseStarted):
            self.response_id = event.response_id
        elif isinstance(event, TextDelta):
            self.text_parts.append(event.delta)
        elif isinstance(event, TextCompleted):
            self.completed_text = event.text
        elif isinstance(event, ToolCallStarted):
            self.tool_calls[event.call_id] = _ToolBuilder(event.call_id, event.name)
        elif isinstance(event, ToolArgumentsDelta):
            builder = self.tool_calls.setdefault(event.call_id, _ToolBuilder(event.call_id))
            builder.argument_parts.append(event.delta)
        elif isinstance(event, ToolCallCompleted):
            builder = self.tool_calls.setdefault(event.call_id, _ToolBuilder(event.call_id))
            builder.name = event.name
            builder.final_arguments_json = event.arguments_json
        elif isinstance(event, UsageUpdated):
            self.usage = Usage(
                input_tokens=event.input_tokens if event.input_tokens is not None else self.usage.input_tokens,
                output_tokens=event.output_tokens if event.output_tokens is not None else self.usage.output_tokens,
                total_tokens=event.total_tokens if event.total_tokens is not None else self.usage.total_tokens,
                cached_tokens=max(self.usage.cached_tokens, int(event.cached_tokens or 0)),
            )
        elif isinstance(event, ResponseFailed):
            self.failure = event
        elif isinstance(event, ResponseCompleted):
            self.response_id = event.response_id or self.response_id
            self.finish_reason = event.finish_reason
            self.provider_metadata.update(event.provider_metadata)
            self.completed = True
        elif isinstance(event, (KeepAlive, UnknownEvent)):
            return
        else:
            raise ModelStreamError(f"unsupported model event: {type(event).__name__}")

    def finalize(self) -> ModelResponse:
        if self.failure is not None:
            raise ModelStreamError(f"{self.failure.code}: {self.failure.message}")
        if not self.completed:
            raise IncompleteModelResponseError("model stream ended before a terminal completion event")

        calls: list[ModelToolCall] = []
        for builder in self.tool_calls.values():
            raw = builder.arguments_json() or "{}"
            try:
                arguments = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise InvalidToolArgumentsError(
                    f"invalid JSON arguments for tool {builder.name!r}: {raw}"
                ) from exc
            if not isinstance(arguments, dict):
                raise InvalidToolArgumentsError("tool arguments must decode to a JSON object")
            calls.append(ModelToolCall(builder.call_id, builder.name, arguments))

        text = self.completed_text if self.completed_text is not None else "".join(self.text_parts)
        return ModelResponse(
            response_id=self.response_id,
            text=text,
            tool_calls=tuple(calls),
            finish_reason=self.finish_reason,
            usage=self.usage,
            provider_metadata=dict(self.provider_metadata),
        )
