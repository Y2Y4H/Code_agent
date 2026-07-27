"""模型后端适配层。

runtime 只关心一件事：给我一个 prompt，我拿回一段文本。
不同 provider 在 HTTP 接口、响应结构、是否支持 prompt cache 上都有差异，
这些差异都在这里被抹平成统一的 complete() 接口。
"""

import json
import time
from http.client import RemoteDisconnected
import urllib.error
import urllib.request

from ..model_types import ModelCapabilities, ModelRequest, ModelResponse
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
    base = str(base_url).rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    return base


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


class OpenAICompatibleModelClient:
    capabilities = ModelCapabilities(streaming=True, native_tools=True, structured_output=True, prompt_cache=True)
    supports_native_tools = True
    def __init__(self, model, base_url, api_key, temperature, timeout):
        self.model = model
        self.base_url = _normalize_versioned_base_url(base_url)
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout
        # 当前只在明确支持 prompt cache 语义的后端上启用这条链路，
        # 避免对不支持的后端传一个“看起来统一、其实没意义”的伪参数。
        self.supports_prompt_cache = any(host in self.base_url for host in ("openai.com", "right.codes"))
        self.last_completion_metadata = {}

    def complete(self, prompt, max_new_tokens, prompt_cache_key=None, prompt_cache_retention=None):
        """向 OpenAI-compatible `/responses` 接口发起一次模型调用。

        为什么存在：
        runtime 不应该知道 HTTP 细节、SSE 细节、usage 字段长什么样，
        更不应该自己去判断 prompt cache 参数要不要带。这个函数把这些后端
        细节都包起来，对上层暴露统一的 `complete()` 行为。

        输入 / 输出：
        - 输入：完整 prompt、最大输出 token，以及可选的 prompt cache 参数
        - 输出：模型最终文本；同时把 usage / cached_tokens 等元数据写进
          `self.last_completion_metadata`

        在 agent 链路里的位置：
        它位于 `Pico.ask()` 的模型调用阶段，是稳定前缀缓存复用链路真正
        落到 provider API 的地方。
        """
        self.last_completion_metadata = {}
        payload = {
            "model": self.model,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": prompt,
                        }
                    ],
                }
            ],
            "max_output_tokens": max_new_tokens,
            "stream": False,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        # runtime 传入的是“稳定前缀”的签名，而不是整段 prompt 的签名。
        # 这样缓存复用针对的是稳定段，不会因为动态 history 每轮变化而失效。
        if self.supports_prompt_cache and prompt_cache_key:
            payload["prompt_cache_key"] = prompt_cache_key
        if self.supports_prompt_cache and prompt_cache_retention:
            payload["prompt_cache_retention"] = prompt_cache_retention

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": OPENAI_COMPATIBLE_USER_AGENT,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        request = urllib.request.Request(
            self.base_url + "/responses",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        attempts = 3
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body_text = response.read().decode("utf-8")
                    headers = getattr(response, "headers", {}) or {}
                    content_type = headers.get("Content-Type", "")
                break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                if exc.code >= 500 and attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"OpenAI-compatible request failed with HTTP {exc.code}: {body}") from exc
            except (urllib.error.URLError, RemoteDisconnected) as exc:
                if attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise RuntimeError(
                    "Could not reach the OpenAI-compatible backend.\n"
                    f"Base URL: {self.base_url}\n"
                    f"Model: {self.model}"
                ) from exc

        # 有些兼容后端返回普通 JSON，有些返回 SSE。
        # 这里两种都接住，并尽量统一抽取文本和 usage/cache 元数据。
        if content_type.startswith("text/event-stream") or body_text.lstrip().startswith("data:"):
            text, response_data = _extract_openai_response_from_sse(body_text)
            if isinstance(response_data, dict) and response_data:
                # 这些元数据会一路传回 runtime，进入 trace 和 report，
                # 用来观察 prompt cache 是否真的命中。
                self.last_completion_metadata = {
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
            "prompt_cache_supported": self.supports_prompt_cache,
            "prompt_cache_key": prompt_cache_key,
            "prompt_cache_retention": prompt_cache_retention,
            **_extract_usage_cache_details(data),
        }
        return _extract_openai_text(data)

    def stream_response(self, request: ModelRequest):
        payload = self._request_payload(request, stream=True)
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "User-Agent": OPENAI_COMPATIBLE_USER_AGENT,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        http_request = urllib.request.Request(
            self.base_url + "/responses",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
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
        accumulator = ResponseAccumulator()
        for event in self.stream_response(request):
            if on_event is not None:
                on_event(event)
            accumulator.apply(event)
        response = accumulator.finalize()
        metadata = response.completion_metadata()
        metadata.update({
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

    def _request_payload(self, request: ModelRequest, *, stream: bool) -> dict:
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
            payload["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                    "strict": True,
                }
                for tool in request.tools
            ]
        return payload


def _extract_anthropic_text(data):
    for item in data.get("content", []):
        if isinstance(item, dict) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str) and text:
                return text
    return ""


class AnthropicCompatibleModelClient:
    capabilities = ModelCapabilities()
    supports_native_tools = False
    def __init__(self, model, base_url, api_key, temperature, timeout):
        self.model = model
        self.base_url = _normalize_versioned_base_url(base_url)
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout
        self.supports_prompt_cache = False
        self.last_completion_metadata = {}

    def complete(self, prompt, max_new_tokens, prompt_cache_key=None, prompt_cache_retention=None):
        # 为了保持统一接口，runtime 仍然会传缓存参数进来；
        # 这里只是显式丢弃，因为当前 Anthropic-compatible 路径没有接缓存复用。
        del prompt_cache_key, prompt_cache_retention
        self.last_completion_metadata = {}
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": prompt,
                        }
                    ],
                }
            ],
            "max_tokens": max_new_tokens,
            "stream": False,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature

        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

        request = urllib.request.Request(
            self.base_url + "/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        attempts = 3
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body_text = response.read().decode("utf-8")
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
        text = _extract_anthropic_text(data)
        if text:
            return text
        raise RuntimeError("Anthropic-compatible error: could not extract text from response")

    def complete_response(self, request: ModelRequest, on_event=None) -> ModelResponse:
        text = self.complete(
            request.prompt,
            request.max_new_tokens,
            prompt_cache_key=request.prompt_cache_key,
            prompt_cache_retention=request.prompt_cache_retention,
        )
        response = ModelResponse.from_text(text, metadata=self.last_completion_metadata, finish_reason="stop")
        if on_event is not None:
            on_event(ResponseStarted(response.response_id, self.model))
            on_event(TextCompleted(response.text))
            on_event(ResponseCompleted(response.response_id, response.finish_reason, response.provider_metadata))
        return response
