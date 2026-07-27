"""Typed model streaming events shared by provider adapters."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ResponseStarted:
    response_id: str | None
    model: str | None = None


@dataclass(frozen=True)
class TextDelta:
    delta: str
    output_index: int = 0
    content_index: int = 0


@dataclass(frozen=True)
class TextCompleted:
    text: str
    output_index: int = 0
    content_index: int = 0


@dataclass(frozen=True)
class ToolCallStarted:
    call_id: str
    name: str
    output_index: int = 0


@dataclass(frozen=True)
class ToolArgumentsDelta:
    call_id: str
    delta: str
    output_index: int = 0


@dataclass(frozen=True)
class ToolCallCompleted:
    call_id: str
    name: str
    arguments_json: str
    output_index: int = 0


@dataclass(frozen=True)
class UsageUpdated:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_tokens: int = 0


@dataclass(frozen=True)
class ResponseCompleted:
    response_id: str | None
    finish_reason: str | None = None
    provider_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResponseFailed:
    code: str
    message: str
    retryable: bool = False
    partial: bool = False


@dataclass(frozen=True)
class KeepAlive:
    pass


@dataclass(frozen=True)
class UnknownEvent:
    provider_type: str
    payload: dict[str, Any]


ModelEvent = (
    ResponseStarted
    | TextDelta
    | TextCompleted
    | ToolCallStarted
    | ToolArgumentsDelta
    | ToolCallCompleted
    | UsageUpdated
    | ResponseCompleted
    | ResponseFailed
    | KeepAlive
    | UnknownEvent
)
