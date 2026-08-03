"""Provider-neutral model request and response types."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_tokens: int = 0

    @classmethod
    def from_metadata(cls, metadata: dict[str, Any] | None) -> "Usage":
        metadata = metadata or {}
        return cls(
            input_tokens=metadata.get("input_tokens"),
            output_tokens=metadata.get("output_tokens"),
            total_tokens=metadata.get("total_tokens"),
            cached_tokens=int(metadata.get("cached_tokens") or 0),
        )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cached_tokens": self.cached_tokens,
            "cache_hit": self.cached_tokens > 0,
        }


@dataclass(frozen=True)
class ModelCapabilities:
    streaming: bool = False
    native_tools: bool = False
    structured_output: bool = False
    prompt_cache: bool = False


@dataclass(frozen=True)
class ModelToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ModelRequest:
    prompt: str
    max_new_tokens: int
    prompt_cache_key: str | None = None
    prompt_cache_retention: str | None = None
    tool_protocol: str = "text"
    tools: tuple[Any, ...] = ()


@dataclass(frozen=True)
class ModelResponse:
    response_id: str | None
    text: str = ""
    tool_calls: tuple[ModelToolCall, ...] = ()
    finish_reason: str | None = None
    usage: Usage = field(default_factory=Usage)
    provider_metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_text(
        cls,
        text: str,
        *,
        metadata: dict[str, Any] | None = None,
        response_id: str | None = None,
        finish_reason: str | None = None,
    ) -> "ModelResponse":
        metadata = dict(metadata or {})
        return cls(
            response_id=response_id,
            text=str(text),
            finish_reason=finish_reason,
            usage=Usage.from_metadata(metadata),
            provider_metadata=metadata,
        )

    def completion_metadata(self) -> dict[str, Any]:
        metadata = dict(self.provider_metadata)
        metadata.update(self.usage.to_metadata())
        if self.response_id:
            metadata["response_id"] = self.response_id
        if self.finish_reason:
            metadata["finish_reason"] = self.finish_reason
        return metadata
