"""Provider protocol adapters.

Pico runtime only depends on provider-neutral ``ModelRequest`` / ``ModelResponse``
(and typed model events where streaming is available). Model vendors are not
client classes: a vendor such as DeepSeek is routed through whichever compatible
wire protocol it exposes.
"""

import json
import time
from http.client import RemoteDisconnected
import urllib.error
import urllib.request

from ..model_types import ModelCapabilities, ModelRequest, ModelResponse, ModelToolCall, Usage
from .accumulator import ResponseAccumulator
from .events import (
    KeepAlive,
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
from .sse import SSEDecoder

OPENAI_COMPATIBLE_USER_AGENT = "pico/0.1"
OPENAI_API_STYLE_RESPONSES = "responses"
OPENAI_API_STYLE_CHAT_COMPLETIONS = "chat_completions"
OPENAI_API_STYLES = (OPENAI_API_STYLE_RESPONSES, OPENAI_API_STYLE_CHAT_COMPLETIONS)


class FakeModelClient:
    capabilities = ModelCapabilities(streaming=True)
    supports_native_tools = False
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.prompts = []
        self.supports_prompt_cache = False
        self.last_completion_metadata = {}

    def complete(self, prompt, max_new_tokens, **kwargs):
        self.prompts.append(prompt)
        if not getattr(self, "last_completion_metadata", None):
            self.last_completion_metadata = {}
        if not self.outputs:
            raise RuntimeError("fake model ran out of outputs")
        return self.outputs.pop(0)

    def stream_response(self, request: ModelRequest):
        output = self.complete(
            request.prompt,
            request.max_new_tokens,
            prompt_cache_key=request.prompt_cache_key,
            prompt_cache_retention=request.prompt_cache_retention,
        )
        if isinstance(output, ModelResponse):
            yield ResponseStarted(output.response_id)
            if output.text:
                yield TextCompleted(output.text)
            for call in output.tool_calls:
                yield ToolCallStarted(call.call_id, call.name)
                yield ToolCallCompleted(call.call_id, call.name, json.dumps(call.arguments))
            yield UsageUpdated(
                input_tokens=output.usage.input_tokens,
                output_tokens=output.usage.output_tokens,
                total_tokens=output.usage.total_tokens,
                cached_tokens=output.usage.cached_tokens,
            )
            yield ResponseCompleted(output.response_id, output.finish_reason, output.provider_metadata)
            return
        if isinstance(output, (list, tuple)):
            yield from output
            return
        yield ResponseStarted("fake-response")
        yield TextCompleted(str(output))
        yield UsageUpdated(**{
            key: value
            for key, value in {
                "input_tokens": self.last_completion_metadata.get("input_tokens"),
                "output_tokens": self.last_completion_metadata.get("output_tokens"),
                "total_tokens": self.last_completion_metadata.get("total_tokens"),
                "cached_tokens": self.last_completion_metadata.get("cached_tokens", 0),
            }.items()
        })
        yield ResponseCompleted("fake-response", "stop", dict(self.last_completion_metadata))

    def complete_response(self, request: ModelRequest, on_event=None) -> ModelResponse:
        accumulator = ResponseAccumulator()
        for event in self.stream_response(request):
            if on_event is not None:
                on_event(event)
            accumulator.apply(event)
        return accumulator.finalize()


class OllamaModelClient:
    capabilities = ModelCapabilities()
    supports_native_tools = False
    def __init__(self, model, host, temperature, top_p, timeout):
        self.model = model
        self.host = host.rstrip("/")
        self.temperature = temperature
        self.top_p = top_p
        self.timeout = timeout
        self.supports_prompt_cache = False
        self.last_completion_metadata = {}

    def complete(self, prompt, max_new_tokens, **kwargs):
        # Ollama 当前不支持我们这里接入的 prompt cache 语义，
        # 所以 runtime 传下来的缓存参数会被忽略。
        self.last_completion_metadata = {}
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "raw": False,
            "think": False,
            "options": {
                "num_predict": max_new_tokens,
                "temperature": self.temperature,
                "top_p": self.top_p,
            },
        }
        request = urllib.request.Request(
            self.host + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Ollama request failed with HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Could not reach Ollama.\n"
                "Make sure `ollama serve` is running and the model is available.\n"
                f"Host: {self.host}\n"
                f"Model: {self.model}"
            ) from exc

        if data.get("error"):
            raise RuntimeError(f"Ollama error: {data['error']}")
        return data.get("response", "")

    def complete_response(self, request: ModelRequest, on_event=None) -> ModelResponse:
        text = self.complete(request.prompt, request.max_new_tokens)
        response = ModelResponse.from_text(text, metadata=self.last_completion_metadata, finish_reason="stop")
        if on_event is not None:
            on_event(ResponseStarted(response.response_id, self.model))
            on_event(TextCompleted(response.text))
            on_event(ResponseCompleted(response.response_id, response.finish_reason, response.provider_metadata))
        return response


def _normalize_versioned_base_url(base_url):
    """Normalize APIs whose endpoint contract is rooted at ``/v1``.

    Anthropic Messages and OpenAI Responses deployments in Pico use a versioned
    API root.  OpenAI-compatible Chat Completions is deliberately different:
    many compatible vendors (for example DeepSeek) document the base URL without
    ``/v1``, so that style keeps the caller-provided base URL unchanged.
    """

    base = str(base_url).rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    return base


def _normalize_openai_base_url(base_url, api_style):
    base = str(base_url).rstrip("/")
    if api_style == OPENAI_API_STYLE_RESPONSES:
        return _normalize_versioned_base_url(base)
    if api_style == OPENAI_API_STYLE_CHAT_COMPLETIONS:
        return base
    raise ValueError(
        f"unknown OpenAI-compatible api_style: {api_style!r}. "
        f"expected one of: {', '.join(OPENAI_API_STYLES)}"
    )


def _merge_extra_body(payload, extra_body):
    """Merge vendor extensions without allowing them to replace adapter fields."""

    if not extra_body:
        return payload
    collisions = sorted(set(payload) & set(extra_body))
    if collisions:
        raise ValueError(
            "extra_body cannot override protocol-owned fields: "
            + ", ".join(collisions)
        )
    payload.update(extra_body)
    return payload


def _extract_openai_text(data):
    if data.get("output_text"):
        return data["output_text"]

    for item in data.get("output", []):
        for content in item.get("content", []):
            if isinstance(content, dict):
                text = content.get("text")
                if text:
                    return text

    choices = data.get("choices", [])
    if choices:
        message = choices[0].get("message", {})
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    text = item.get("text")
                    if text:
                        return text

    return ""


def _extract_openai_text_from_sse(body_text):
    last_response = None
    deltas = []
    for line in body_text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            continue
        event_type = event.get("type", "")
        if event_type == "response.output_text.delta":
            delta = event.get("delta")
            if isinstance(delta, str):
                deltas.append(delta)
            continue
        if event_type == "response.output_text.done":
            text = event.get("text")
            if isinstance(text, str) and text:
                return text
        part = event.get("part")
        if isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str) and text:
                return text
        item = event.get("item")
        if isinstance(item, dict):
            text = _extract_openai_text({"output": [item]})
            if text:
                return text
        response = event.get("response")
        if isinstance(response, dict):
            last_response = response
            text = _extract_openai_text(response)
            if text:
                return text
        text = _extract_openai_text(event)
        if text:
            return text
    if deltas:
        return "".join(deltas)
    if isinstance(last_response, dict):
        return _extract_openai_text(last_response)
    return ""


def _extract_openai_response_from_sse(body_text):
    last_response = None
    deltas = []
    for line in body_text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            continue
        response = event.get("response")
        if isinstance(response, dict):
            last_response = response
            if event.get("type") == "response.completed":
                text = _extract_openai_text(response)
                if text:
                    return text, response
        event_type = event.get("type", "")
        if event_type == "response.output_text.delta":
            delta = event.get("delta")
            if isinstance(delta, str):
                deltas.append(delta)
        elif event_type == "response.output_text.done":
            text = event.get("text")
            if isinstance(text, str) and text:
                return text, last_response or {}
        else:
            text = _extract_openai_text(event)
            if text:
                return text, event
    if deltas:
        return "".join(deltas), last_response or {}
    if isinstance(last_response, dict):
        return _extract_openai_text(last_response), last_response
    return "", {}


def _extract_usage_cache_details(data):
    # 把不同 OpenAI-compatible 返回里的 usage 字段整理成统一结构，
    # 让 runtime/trace/report 不需要关心 provider 细节。
    usage = data.get("usage") or {}
    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
    input_details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    cached_tokens = int(input_details.get("cached_tokens") or 0)
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": usage.get("total_tokens"),
        "cached_tokens": cached_tokens,
        "cache_hit": cached_tokens > 0,
    }



def _openai_json_events(data, model=None):
    if data.get("error"):
        error = data["error"]
        yield ResponseFailed(
            code=str(error.get("code") if isinstance(error, dict) else "provider_error"),
            message=str(error.get("message") if isinstance(error, dict) else error),
        )
        return
    response_id = data.get("id")
    yield ResponseStarted(response_id, data.get("model") or model)
    text = _extract_openai_text(data)
    if text:
        yield TextCompleted(text)
    usage = _extract_usage_cache_details(data)
    yield UsageUpdated(
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        total_tokens=usage.get("total_tokens"),
        cached_tokens=usage.get("cached_tokens", 0),
    )
    yield ResponseCompleted(response_id, data.get("status") or "completed", data)


def _openai_sse_frame_events(frame):
    if not frame.data or frame.data == "[DONE]":
        return
    try:
        event = json.loads(frame.data)
    except json.JSONDecodeError:
        yield ResponseFailed("invalid_sse_json", "provider returned malformed SSE JSON", partial=True)
        return
    event_type = event.get("type") or frame.event or ""
    if event_type == "response.created":
        response = event.get("response") or {}
        yield ResponseStarted(response.get("id"), response.get("model"))
    elif event_type == "response.output_text.delta":
        yield TextDelta(
            str(event.get("delta") or ""),
            int(event.get("output_index") or 0),
            int(event.get("content_index") or 0),
        )
    elif event_type == "response.output_text.done":
        yield TextCompleted(
            str(event.get("text") or ""),
            int(event.get("output_index") or 0),
            int(event.get("content_index") or 0),
        )
    elif event_type == "response.output_item.added":
        item = event.get("item") or {}
        if item.get("type") == "function_call":
            yield ToolCallStarted(
                str(item.get("call_id") or item.get("id") or ""),
                str(item.get("name") or ""),
                int(event.get("output_index") or 0),
            )
        else:
            yield UnknownEvent(str(event_type), event)
    elif event_type == "response.function_call_arguments.delta":
        yield ToolArgumentsDelta(
            str(event.get("call_id") or event.get("item_id") or ""),
            str(event.get("delta") or ""),
            int(event.get("output_index") or 0),
        )
    elif event_type == "response.function_call_arguments.done":
        yield ToolCallCompleted(
            str(event.get("call_id") or event.get("item_id") or ""),
            str(event.get("name") or ""),
            str(event.get("arguments") or "{}"),
            int(event.get("output_index") or 0),
        )
    elif event_type == "response.completed":
        response = event.get("response") or {}
        usage = _extract_usage_cache_details(response)
        yield UsageUpdated(
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            total_tokens=usage.get("total_tokens"),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        yield ResponseCompleted(response.get("id"), response.get("status") or "completed", response)
    elif event_type in {"error", "response.failed", "response.incomplete"}:
        error = event.get("error") or (event.get("response") or {}).get("error") or {}
        yield ResponseFailed(
            code=str(error.get("code") or event_type),
            message=str(error.get("message") or "model response failed"),
            partial=True,
        )
    elif event_type == "ping":
        yield KeepAlive()
    else:
        yield UnknownEvent(str(event_type), event)


def _openai_chat_tool_calls(message):
    calls = []
    for item in message.get("tool_calls", []) or []:
        if not isinstance(item, dict):
            continue
        function = item.get("function") or {}
        if not isinstance(function, dict):
            function = {}
        call_id = str(item.get("id") or item.get("call_id") or "").strip()
        name = str(function.get("name") or item.get("name") or "").strip()
        raw_arguments = function.get("arguments", item.get("arguments", {}))
        if isinstance(raw_arguments, str):
            try:
                arguments = json.loads(raw_arguments or "{}")
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    "OpenAI-compatible chat completion returned malformed tool-call arguments "
                    f"for {name or '<unnamed>'}: {raw_arguments!r}"
                ) from exc
        else:
            arguments = raw_arguments
        if not isinstance(arguments, dict):
            raise RuntimeError(
                "OpenAI-compatible chat completion returned non-object tool-call arguments "
                f"for {name or '<unnamed>'}"
            )
        calls.append(ModelToolCall(call_id=call_id, name=name, arguments=arguments))
    return tuple(calls)


def _openai_chat_response(data, model=None):
    if data.get("error"):
        error = data["error"]
        message = error.get("message") if isinstance(error, dict) else error
        raise RuntimeError(f"OpenAI-compatible error: {message}")
    choices = data.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") or {}
    if not isinstance(message, dict):
        message = {}
    usage_data = _extract_usage_cache_details(data)
    usage = Usage(
        input_tokens=usage_data.get("input_tokens"),
        output_tokens=usage_data.get("output_tokens"),
        total_tokens=usage_data.get("total_tokens"),
        cached_tokens=int(usage_data.get("cached_tokens") or 0),
    )
    reasoning_content = message.get("reasoning_content")
    metadata = {
        "model": data.get("model") or model,
        "api_style": OPENAI_API_STYLE_CHAT_COMPLETIONS,
        "finish_reason": choice.get("finish_reason"),
        "reasoning_present": bool(reasoning_content),
    }
    if reasoning_content:
        metadata["reasoning_chars"] = len(str(reasoning_content))
    return ModelResponse(
        response_id=data.get("id"),
        text=_extract_openai_text(data),
        tool_calls=_openai_chat_tool_calls(message),
        finish_reason=choice.get("finish_reason"),
        usage=usage,
        provider_metadata=metadata,
    )


def _openai_chat_empty_response_error(response):
    finish_reason = response.finish_reason or "unknown"
    if response.provider_metadata.get("reasoning_present") and finish_reason in {"length", "max_tokens"}:
        return RuntimeError(
            "OpenAI-compatible chat completion exhausted the output budget before emitting final content. "
            "The response contained reasoning_content but no text/tool call. Increase --max-new-tokens or "
            "disable vendor thinking via --extra-body-json. "
            f"finish_reason={finish_reason}"
        )
    return RuntimeError(
        "OpenAI-compatible chat completion returned no usable text or tool calls. "
        f"finish_reason={finish_reason}"
    )


def _emit_buffered_response_events(response, model=None):
    yield ResponseStarted(response.response_id, model or response.provider_metadata.get("model"))
    if response.text:
        yield TextCompleted(response.text)
    for call in response.tool_calls:
        yield ToolCallStarted(call.call_id, call.name)
        yield ToolCallCompleted(call.call_id, call.name, json.dumps(call.arguments))
    yield UsageUpdated(
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        total_tokens=response.usage.total_tokens,
        cached_tokens=response.usage.cached_tokens,
    )
    yield ResponseCompleted(response.response_id, response.finish_reason, response.provider_metadata)


class OpenAICompatibleModelClient:
    """Adapter for OpenAI-compatible wire formats.

    ``api_style='responses'`` targets the OpenAI Responses API contract used by
    OpenAI and compatible gateways that implement ``POST /responses``.

    ``api_style='chat_completions'`` targets the older-but-widely-supported
    ``POST /chat/completions`` contract used by many OpenAI-compatible vendors.

    Both styles are normalized to Pico's provider-neutral ``ModelResponse``.
    Model vendors therefore do not need new runtime client classes.
    """

    capabilities = ModelCapabilities(streaming=True, native_tools=True, structured_output=True, prompt_cache=True)
    supports_native_tools = True

    def __init__(
        self,
        model,
        base_url,
        api_key,
        temperature,
        timeout,
        *,
        api_style=OPENAI_API_STYLE_RESPONSES,
        extra_body=None,
    ):
        api_style = str(api_style or OPENAI_API_STYLE_RESPONSES).strip().lower().replace("-", "_")
        if api_style in {"chat", "chat_completion", "chatcompletions", "chat_completions"}:
            api_style = OPENAI_API_STYLE_CHAT_COMPLETIONS
        if api_style not in OPENAI_API_STYLES:
            raise ValueError(
                f"unknown OpenAI-compatible api_style: {api_style!r}. "
                f"expected one of: {', '.join(OPENAI_API_STYLES)}"
            )
        self.model = model
        self.api_style = api_style
        self.base_url = _normalize_openai_base_url(base_url, api_style)
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout
        self.extra_body = dict(extra_body or {})
        self.supports_prompt_cache = (
            api_style == OPENAI_API_STYLE_RESPONSES
            and any(host in self.base_url for host in ("openai.com", "right.codes"))
        )
        # Pico currently has a fully tested native-tool path for the Responses
        # style. Chat Completions is normalized into ModelResponse too, but it
        # defaults to Pico's text tool protocol because many compatible vendors
        # require provider-specific assistant/tool continuation semantics.
        self.supports_native_tools = api_style == OPENAI_API_STYLE_RESPONSES
        self.capabilities = ModelCapabilities(
            streaming=api_style == OPENAI_API_STYLE_RESPONSES,
            native_tools=self.supports_native_tools,
            structured_output=api_style == OPENAI_API_STYLE_RESPONSES,
            prompt_cache=self.supports_prompt_cache,
        )
        self.last_completion_metadata = {}

    @property
    def endpoint(self):
        if self.api_style == OPENAI_API_STYLE_CHAT_COMPLETIONS:
            return self.base_url + "/chat/completions"
        return self.base_url + "/responses"

    def _headers(self, *, stream=False):
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
            "User-Agent": OPENAI_COMPATIBLE_USER_AGENT,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request_json(self, payload, *, stream=False):
        http_request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(stream=stream),
            method="POST",
        )
        attempts = 3
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(http_request, timeout=self.timeout) as response:
                    body_text = response.read().decode("utf-8")
                    headers = getattr(response, "headers", {}) or {}
                    content_type = headers.get("Content-Type", "")
                return body_text, content_type
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                if exc.code >= 500 and attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise RuntimeError(
                    f"OpenAI-compatible request failed with HTTP {exc.code}: {body}"
                ) from exc
            except (urllib.error.URLError, RemoteDisconnected) as exc:
                if attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise RuntimeError(
                    "Could not reach the OpenAI-compatible backend.\n"
                    f"Base URL: {self.base_url}\n"
                    f"API style: {self.api_style}\n"
                    f"Model: {self.model}"
                ) from exc

    def complete(self, prompt, max_new_tokens, prompt_cache_key=None, prompt_cache_retention=None):
        request = ModelRequest(
            prompt=prompt,
            max_new_tokens=max_new_tokens,
            prompt_cache_key=prompt_cache_key,
            prompt_cache_retention=prompt_cache_retention,
        )
        if self.api_style == OPENAI_API_STYLE_CHAT_COMPLETIONS:
            response = self._chat_complete_response(request)
            if response.text:
                return response.text
            if response.tool_calls:
                names = ", ".join(call.name for call in response.tool_calls)
                raise RuntimeError(
                    "OpenAI-compatible chat completion returned native tool calls to legacy complete(); "
                    f"use complete_response() instead. tools={names}"
                )
            raise RuntimeError(
                "OpenAI-compatible chat completion returned no text or tool calls. "
                f"finish_reason={response.finish_reason}"
            )

        payload = self._responses_payload(request, stream=False)
        body_text, content_type = self._request_json(payload, stream=False)
        if content_type.startswith("text/event-stream") or body_text.lstrip().startswith("data:"):
            text, response_data = _extract_openai_response_from_sse(body_text)
            if isinstance(response_data, dict) and response_data:
                self.last_completion_metadata = {
                    "api_style": self.api_style,
                    "prompt_cache_supported": self.supports_prompt_cache,
                    "prompt_cache_key": prompt_cache_key,
                    "prompt_cache_retention": prompt_cache_retention,
                    **_extract_usage_cache_details(response_data),
                }
            if text:
                return text
            raise RuntimeError("OpenAI-compatible error: could not extract text from event stream response")
        try:
            data = json.loads(body_text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "OpenAI-compatible error: backend returned non-JSON content that could not be parsed"
            ) from exc
        if data.get("error"):
            raise RuntimeError(f"OpenAI-compatible error: {data['error']}")
        self.last_completion_metadata = {
            "api_style": self.api_style,
            "prompt_cache_supported": self.supports_prompt_cache,
            "prompt_cache_key": prompt_cache_key,
            "prompt_cache_retention": prompt_cache_retention,
            **_extract_usage_cache_details(data),
        }
        return _extract_openai_text(data)

    def stream_response(self, request: ModelRequest):
        if self.api_style == OPENAI_API_STYLE_CHAT_COMPLETIONS:
            response = self._chat_complete_response(request)
            yield from _emit_buffered_response_events(response, self.model)
            return

        payload = self._responses_payload(request, stream=True)
        http_request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(stream=True),
            method="POST",
        )
        with urllib.request.urlopen(http_request, timeout=self.timeout) as response:
            content_type = (getattr(response, "headers", {}) or {}).get("Content-Type", "")
            if not content_type.startswith("text/event-stream"):
                data = json.loads(response.read().decode("utf-8"))
                yield from _openai_json_events(data, self.model)
                return
            decoder = SSEDecoder()
            while True:
                chunk = response.read(4096)
                if not chunk:
                    break
                for frame in decoder.feed(chunk):
                    yield from _openai_sse_frame_events(frame)
            for frame in decoder.finish():
                yield from _openai_sse_frame_events(frame)

    def complete_response(self, request: ModelRequest, on_event=None) -> ModelResponse:
        if self.api_style == OPENAI_API_STYLE_CHAT_COMPLETIONS:
            response = self._chat_complete_response(request)
            if on_event is not None:
                for event in _emit_buffered_response_events(response, self.model):
                    on_event(event)
            return response

        accumulator = ResponseAccumulator()
        for event in self.stream_response(request):
            if on_event is not None:
                on_event(event)
            accumulator.apply(event)
        response = accumulator.finalize()
        metadata = response.completion_metadata()
        metadata.update({
            "api_style": self.api_style,
            "prompt_cache_supported": self.supports_prompt_cache,
            "prompt_cache_key": request.prompt_cache_key,
            "prompt_cache_retention": request.prompt_cache_retention,
        })
        self.last_completion_metadata = metadata
        return ModelResponse(
            response_id=response.response_id,
            text=response.text,
            tool_calls=response.tool_calls,
            finish_reason=response.finish_reason,
            usage=response.usage,
            provider_metadata=metadata,
        )

    def _tool_payloads(self, request: ModelRequest, *, chat_completions=False):
        tools = []
        for tool in request.tools:
            function = {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "strict": True,
            }
            if chat_completions:
                tools.append({"type": "function", "function": function})
            else:
                tools.append({"type": "function", **function})
        return tools

    def _responses_payload(self, request: ModelRequest, *, stream: bool) -> dict:
        payload = {
            "model": self.model,
            "input": [{
                "role": "user",
                "content": [{"type": "input_text", "text": request.prompt}],
            }],
            "max_output_tokens": request.max_new_tokens,
            "stream": stream,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.supports_prompt_cache and request.prompt_cache_key:
            payload["prompt_cache_key"] = request.prompt_cache_key
        if self.supports_prompt_cache and request.prompt_cache_retention:
            payload["prompt_cache_retention"] = request.prompt_cache_retention
        if request.tools:
            payload["tools"] = self._tool_payloads(request)
        return _merge_extra_body(payload, self.extra_body)

    def _chat_payload(self, request: ModelRequest) -> dict:
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": request.prompt}],
            "max_tokens": request.max_new_tokens,
            "stream": False,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if request.tools:
            payload["tools"] = self._tool_payloads(request, chat_completions=True)
        return _merge_extra_body(payload, self.extra_body)

    def _chat_complete_response(self, request: ModelRequest) -> ModelResponse:
        self.last_completion_metadata = {}
        payload = self._chat_payload(request)
        body_text, _ = self._request_json(payload, stream=False)
        try:
            data = json.loads(body_text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "OpenAI-compatible chat completion returned non-JSON content that could not be parsed"
            ) from exc
        response = _openai_chat_response(data, model=self.model)
        if not response.text and not response.tool_calls:
            raise _openai_chat_empty_response_error(response)
        metadata = response.completion_metadata()
        metadata.update({
            "api_style": self.api_style,
            "prompt_cache_supported": False,
        })
        response = ModelResponse(
            response_id=response.response_id,
            text=response.text,
            tool_calls=response.tool_calls,
            finish_reason=response.finish_reason,
            usage=response.usage,
            provider_metadata={**response.provider_metadata, **metadata},
        )
        self.last_completion_metadata = response.completion_metadata()
        return response

def _anthropic_content_blocks(data):
    content = data.get("content", [])
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return content
    if isinstance(content, dict):
        return [content]
    message = data.get("message")
    if isinstance(message, dict):
        nested = message.get("content", [])
        if isinstance(nested, str):
            return [{"type": "text", "text": nested}]
        if isinstance(nested, list):
            return nested
        if isinstance(nested, dict):
            return [nested]
    return []


def _extract_anthropic_text(data):
    texts = []
    for item in _anthropic_content_blocks(data):
        if isinstance(item, str):
            if item:
                texts.append(item)
            continue
        if isinstance(item, dict) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str) and text:
                texts.append(text)
    if texts:
        return "".join(texts)

    # A few Anthropic-compatible gateways still expose the legacy completion
    # string or accidentally wrap a response in an OpenAI-compatible shape.
    completion = data.get("completion")
    if isinstance(completion, str) and completion:
        return completion
    return _extract_openai_text(data)


def _extract_anthropic_tool_calls(data):
    calls = []
    for item in _anthropic_content_blocks(data):
        if not isinstance(item, dict) or item.get("type") != "tool_use":
            continue
        call_id = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        arguments = item.get("input", {})
        if not isinstance(arguments, dict):
            arguments = {"_raw": arguments}
        calls.append(ModelToolCall(call_id=call_id, name=name, arguments=arguments))
    return tuple(calls)


def _anthropic_usage(data):
    usage = data.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    total_tokens = None
    if isinstance(input_tokens, int) and isinstance(output_tokens, int):
        total_tokens = input_tokens + output_tokens
    cached_tokens = int(usage.get("cache_read_input_tokens") or 0)
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cached_tokens=cached_tokens,
    )


def _anthropic_response(data, model=None):
    content_blocks = _anthropic_content_blocks(data)
    content_types = [
        str(item.get("type") or "unknown")
        for item in content_blocks
        if isinstance(item, dict)
    ]
    metadata = {
        "model": data.get("model") or model,
        "stop_reason": data.get("stop_reason"),
        "stop_sequence": data.get("stop_sequence"),
        "content_types": content_types,
        "thinking_blocks": content_types.count("thinking"),
    }
    stop_details = data.get("stop_details")
    if isinstance(stop_details, dict):
        metadata["stop_details"] = stop_details
    return ModelResponse(
        response_id=data.get("id"),
        text=_extract_anthropic_text(data),
        tool_calls=_extract_anthropic_tool_calls(data),
        finish_reason=data.get("stop_reason"),
        usage=_anthropic_usage(data),
        provider_metadata=metadata,
    )


def _anthropic_empty_response_error(response):
    stop_reason = response.finish_reason or "unknown"
    content_types = response.provider_metadata.get("content_types") or []
    content_summary = ", ".join(content_types) if content_types else "none"
    if stop_reason == "max_tokens":
        return RuntimeError(
            "Anthropic-compatible response ended with stop_reason=max_tokens before any text block. "
            "The output budget may have been consumed by thinking. Increase --max-new-tokens or disable "
            "provider thinking for this Agent step. "
            f"content_types={content_summary}"
        )
    if stop_reason == "pause_turn":
        return RuntimeError(
            "Anthropic-compatible response paused an unfinished provider-side turn (stop_reason=pause_turn), "
            "which the current text-protocol adapter cannot resume safely."
        )
    if stop_reason == "refusal":
        return RuntimeError(
            "Anthropic-compatible response ended with stop_reason=refusal and contained no text block. "
            f"content_types={content_summary}"
        )
    return RuntimeError(
        "Anthropic-compatible response contained no usable text block. "
        f"stop_reason={stop_reason}; content_types={content_summary}"
    )


class AnthropicCompatibleModelClient:
    capabilities = ModelCapabilities()
    supports_native_tools = False

    def __init__(self, model, base_url, api_key, temperature, timeout, *, extra_body=None, thinking=None):
        self.model = model
        self.base_url = _normalize_versioned_base_url(base_url)
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout
        self.extra_body = dict(extra_body or {})
        # Backward-compatible alias for the previous DeepSeek-specific wiring.
        # New callers should put vendor extensions in ``extra_body`` instead.
        if isinstance(thinking, dict) and "thinking" not in self.extra_body:
            self.extra_body["thinking"] = dict(thinking)
        self.supports_prompt_cache = False
        self.last_completion_metadata = {}

    def _build_payload(self, request: ModelRequest):
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": request.prompt,
                        }
                    ],
                }
            ],
            "max_tokens": request.max_new_tokens,
            "stream": False,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        return _merge_extra_body(payload, self.extra_body)

    def _request_response(self, request: ModelRequest):
        self.last_completion_metadata = {}
        payload = self._build_payload(request)
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        http_request = urllib.request.Request(
            self.base_url + "/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        attempts = 3
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(http_request, timeout=self.timeout) as http_response:
                    body_text = http_response.read().decode("utf-8")
                break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                if exc.code >= 500 and attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"Anthropic-compatible request failed with HTTP {exc.code}: {body}") from exc
            except (urllib.error.URLError, RemoteDisconnected) as exc:
                if attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise RuntimeError(
                    "Could not reach the Anthropic-compatible backend.\n"
                    f"Base URL: {self.base_url}\n"
                    f"Model: {self.model}"
                ) from exc

        try:
            data = json.loads(body_text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "Anthropic-compatible error: backend returned non-JSON content that could not be parsed"
            ) from exc
        if data.get("error"):
            raise RuntimeError(f"Anthropic-compatible error: {data['error']}")

        response = _anthropic_response(data, model=self.model)
        self.last_completion_metadata = response.completion_metadata()
        if not response.text and not response.tool_calls:
            raise _anthropic_empty_response_error(response)
        return response

    def complete(self, prompt, max_new_tokens, prompt_cache_key=None, prompt_cache_retention=None):
        del prompt_cache_key, prompt_cache_retention
        request = ModelRequest(prompt=prompt, max_new_tokens=max_new_tokens)
        response = self._request_response(request)
        if response.text:
            return response.text
        if response.tool_calls:
            names = ", ".join(call.name or "<unnamed>" for call in response.tool_calls)
            raise RuntimeError(
                "Anthropic-compatible response returned structured tool calls to legacy complete(); "
                f"use complete_response() instead. tools={names}"
            )
        raise _anthropic_empty_response_error(response)

    def complete_response(self, request: ModelRequest, on_event=None) -> ModelResponse:
        response = self._request_response(request)
        if on_event is not None:
            for event in _emit_buffered_response_events(response, self.model):
                on_event(event)
        return response
