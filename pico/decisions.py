"""Translate completed model responses into runtime control decisions."""

from dataclasses import dataclass
import json
import re
from typing import Any

from .model_types import ModelResponse


@dataclass(frozen=True)
class ToolDecision:
    call_id: str
    name: str
    arguments: dict[str, Any]
    kind: str = "tool"


@dataclass(frozen=True)
class FinalDecision:
    text: str
    kind: str = "final"


@dataclass(frozen=True)
class RetryDecision:
    code: str
    message: str
    kind: str = "retry"


AgentDecision = ToolDecision | FinalDecision | RetryDecision


def retry_notice(code: str, message: str) -> RetryDecision:
    return RetryDecision(
        code=code,
        message=(
            f"Runtime notice [{code}]: {message}. "
            "Reply with exactly one complete <tool> call or one non-empty <final> answer."
        ),
    )


class AgentDecisionParser:
    """Parse a completed provider-neutral response.

    Native tool calls always win.  Text protocol parsing can be strict for tests and
    automation, while compatibility mode preserves Pico's historical plain-text final
    behavior for local models.
    """

    def __init__(self, *, strict_text: bool = False):
        self.strict_text = bool(strict_text)

    def parse(self, response: ModelResponse) -> AgentDecision:
        if response.tool_calls:
            if len(response.tool_calls) != 1:
                return retry_notice("multiple_tool_calls", "Pico currently commits one tool call per model turn")
            if response.text.strip():
                return retry_notice("mixed_tool_and_text", "the response contained both a native tool call and final text")
            call = response.tool_calls[0]
            if not call.name.strip():
                return retry_notice("missing_tool_name", "the native tool call had no name")
            if not isinstance(call.arguments, dict):
                return retry_notice("arguments_not_object", "tool arguments must be a JSON object")
            return ToolDecision(call_id=call.call_id, name=call.name, arguments=call.arguments)
        return self._parse_text(response.text)

    def _parse_text(self, raw: str) -> AgentDecision:
        raw = str(raw)
        tool_blocks = list(re.finditer(r"<tool>(.*?)</tool>", raw, re.S))
        xml_tool_blocks = list(re.finditer(r"<tool(?P<attrs>\s+[^>]*)>(?P<body>.*?)</tool>", raw, re.S))
        final_blocks = list(re.finditer(r"<final>(.*?)</final>", raw, re.S))

        # The generic JSON regex also sees XML tools only when the opening tag is exactly
        # <tool>, so the two collections are disjoint.
        actions = [("json_tool", match) for match in tool_blocks]
        actions += [("xml_tool", match) for match in xml_tool_blocks]
        actions += [("final", match) for match in final_blocks]

        if len(actions) > 1:
            return retry_notice("ambiguous_output", "the response contained multiple action blocks")
        if len(actions) == 1:
            kind, match = actions[0]
            outside = (raw[:match.start()] + raw[match.end():]).strip()
            if self.strict_text and outside:
                return retry_notice("unexpected_outer_text", "text appeared outside the action block")
            if kind == "final":
                text = match.group(1).strip()
                if not text:
                    return retry_notice("empty_final", "the final answer was empty")
                return FinalDecision(text)
            if kind == "json_tool":
                return self._parse_json_tool(match.group(1))
            return self._parse_xml_tool(match)

        if "<tool" in raw or "<final" in raw:
            return retry_notice("unclosed_block", "an action block was not completely closed")
        text = raw.strip()
        if text and not self.strict_text:
            return FinalDecision(text)
        if text:
            return retry_notice("missing_action_block", "strict mode requires a <tool> or <final> block")
        return retry_notice("empty_response", "the model returned an empty response")

    @staticmethod
    def _parse_json_tool(body: str) -> AgentDecision:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            return retry_notice("invalid_json", f"tool JSON was malformed at character {exc.pos}")
        if not isinstance(payload, dict):
            return retry_notice("tool_payload_not_object", "the tool payload must be a JSON object")
        name = str(payload.get("name", "")).strip()
        if not name:
            return retry_notice("missing_tool_name", "the tool payload had no name")
        arguments = payload.get("args", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return retry_notice("arguments_not_object", "tool arguments must be a JSON object")
        return ToolDecision(call_id="", name=name, arguments=arguments)

    @staticmethod
    def _parse_xml_tool(match: re.Match) -> AgentDecision:
        attrs = {
            key: value
            for key, _, value in re.findall(r'([A-Za-z_][\w-]*)\s*=\s*(["\'])(.*?)\2', match.group("attrs"), re.S)
        }
        name = str(attrs.pop("name", "")).strip()
        if not name:
            return retry_notice("missing_tool_name", "the XML tool call had no name")
        body = match.group("body")
        arguments: dict[str, Any] = dict(attrs)
        for key in ("content", "old_text", "new_text", "command", "task", "pattern", "path"):
            child = re.search(fr"<{key}>(.*?)</{key}>", body, re.S)
            if child:
                arguments[key] = child.group(1)
        return ToolDecision(call_id="", name=name, arguments=arguments)
