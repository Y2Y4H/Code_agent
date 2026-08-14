"""工具定义、结构化参数校验与执行辅助逻辑。

Pico 保持显式注册表，但把描述、JSON Schema、示例、风险等级和 runner
收敛到一个 ``ToolDefinition``。Provider、Prompt 和 ToolExecutor 因而共享同一
事实源，同时仍然保持标准库零依赖。
"""

from dataclasses import dataclass, replace
from functools import partial
import shutil
import subprocess
import textwrap
from typing import Any, Callable, Mapping

from .workspace import IGNORED_PATH_NAMES


JsonSchema = dict[str, Any]
ToolRunner = Callable[[dict[str, Any]], str]
UnboundToolRunner = Callable[[Any, dict[str, Any]], str]
RUN_SHELL_PURPOSES = ("inspect", "verify", "modify")


@dataclass(frozen=True)
class ToolDefinition:
    """A provider-neutral, auditable tool definition.

    ``parameters`` is a deliberately small JSON-Schema subset.  Keeping it as JSON
    Schema means the same object can be rendered in prompts, sent to native tool APIs,
    and enforced by the runtime.
    """

    name: str
    description: str
    parameters: JsonSchema
    risky: bool
    runner: Callable[..., str]
    example: str = ""
    display_schema: Mapping[str, str] | None = None
    origin: str = "local"
    source: str = "builtin"
    effect: str = "read"

    def bind(self, context) -> "ToolDefinition":
        return replace(self, runner=partial(self.runner, context))

    def validate_arguments(self, args: Mapping[str, Any] | None) -> dict[str, Any]:
        return validate_json_arguments(self.parameters, args)

    # Backward-compatible dictionary access while callers migrate to attributes.
    def __getitem__(self, key: str):
        if key == "schema":
            return dict(self.display_schema or _display_schema(self.parameters))
        if key == "run":
            return self.runner
        return getattr(self, key)


def _display_schema(schema: JsonSchema) -> dict[str, str]:
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    result: dict[str, str] = {}
    for name, prop in properties.items():
        type_name = str(prop.get("type", "any"))
        if name not in required and "default" in prop:
            default = repr(prop["default"])
            result[name] = f"{type_name}={default}"
        elif name not in required:
            result[name] = f"{type_name}?"
        else:
            result[name] = type_name
    return result


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    return True


def validate_json_arguments(schema: JsonSchema, args: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate the JSON-Schema subset used by Pico and apply defaults.

    Runtime-dependent checks (workspace paths, file existence, unique patch match) stay
    in ``validate_tool``.  This function only handles shape, type and scalar bounds.
    """

    if args is None:
        raw: dict[str, Any] = {}
    elif isinstance(args, Mapping):
        raw = dict(args)
    else:
        raise ValueError("tool arguments must be a JSON object")

    properties = schema.get("properties") or {}
    required = schema.get("required") or []

    for name in required:
        if name not in raw:
            # Preserve Pico's historical, concise missing-key error text.
            raise KeyError(name)

    if schema.get("additionalProperties") is False:
        unknown = sorted(set(raw) - set(properties))
        if unknown:
            raise ValueError(f"unexpected argument(s): {', '.join(unknown)}")

    normalized: dict[str, Any] = {}
    # Generic compatible schemas (notably MCP) may intentionally allow fields
    # that are not enumerated in ``properties``.  Preserve those arguments so
    # Pico never silently changes a provider/server request while still
    # enforcing strict local schemas that set additionalProperties=false.
    if schema.get("additionalProperties") is not False:
        for name, value in raw.items():
            if name not in properties:
                normalized[name] = value

    for name, prop in properties.items():
        if name in raw:
            value = raw[name]
        elif "default" in prop:
            value = prop["default"]
        else:
            continue

        expected = prop.get("type")
        if expected and not _type_matches(value, expected):
            raise ValueError(f"{name} must be {expected}")
        if "enum" in prop and value not in prop.get("enum", []):
            raise ValueError(f"{name} must be one of: {', '.join(map(str, prop['enum']))}")
        if isinstance(value, str):
            min_length = prop.get("minLength")
            if min_length is not None and len(value) < int(min_length):
                raise ValueError(f"{name} must not be empty")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in prop and value < prop["minimum"]:
                raise ValueError(f"{name} must be >= {prop['minimum']}")
            if "maximum" in prop and value > prop["maximum"]:
                raise ValueError(f"{name} must be <= {prop['maximum']}")
        normalized[name] = value

    return normalized


def _object_schema(properties: dict[str, JsonSchema], required=()) -> JsonSchema:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


TOOL_DEFINITIONS: dict[str, ToolDefinition] = {}


def _define(
    name: str,
    *,
    description: str,
    parameters: JsonSchema,
    risky: bool,
    runner: UnboundToolRunner,
    example: str,
    display_schema: Mapping[str, str],
) -> ToolDefinition:
    definition = ToolDefinition(
        name=name,
        description=description,
        parameters=parameters,
        risky=risky,
        runner=runner,
        example=example,
        display_schema=display_schema,
        origin="local",
        source="builtin",
        effect="write" if risky else "read",
    )
    TOOL_DEFINITIONS[name] = definition
    return definition


def legal_tool_names():
    return set(TOOL_DEFINITIONS)


def build_tool_registry(context):
    tools = {
        name: definition.bind(context)
        for name, definition in TOOL_DEFINITIONS.items()
        if name != "delegate"
    }
    if context.depth < context.max_depth:
        tools["delegate"] = TOOL_DEFINITIONS["delegate"].bind(context)
    return tools


def tool_example(name):
    definition = TOOL_DEFINITIONS.get(name)
    return definition.example if definition else ""


def validate_tool(context, name, args):
    definition = TOOL_DEFINITIONS.get(name)
    if definition is None:
        raise ValueError(f"unknown tool '{name}'")
    args = definition.validate_arguments(args)

    if name == "list_files":
        path = context.path(args["path"])
        if not path.is_dir():
            raise ValueError("path is not a directory")
        return args

    if name == "read_file":
        path = context.path(args["path"])
        if not path.is_file():
            raise ValueError("path is not a file")
        if args["end"] < args["start"]:
            raise ValueError("invalid line range")
        return args

    if name == "search":
        if not args["pattern"].strip():
            raise ValueError("pattern must not be empty")
        context.path(args["path"])
        return args

    if name == "run_shell":
        if not args["command"].strip():
            raise ValueError("command must not be empty")
        purpose = str(args.get("purpose", "inspect")).strip().lower()
        if purpose not in RUN_SHELL_PURPOSES:
            raise ValueError(f"purpose must be one of: {', '.join(RUN_SHELL_PURPOSES)}")
        args["purpose"] = purpose
        return args

    if name == "write_file":
        path = context.path(args["path"])
        if path.exists() and path.is_dir():
            raise ValueError("path is a directory")
        return args

    if name == "patch_file":
        path = context.path(args["path"])
        if not path.is_file():
            raise ValueError("path is not a file")
        if not args["old_text"]:
            raise ValueError("old_text must not be empty")
        text = path.read_text(encoding="utf-8")
        count = text.count(args["old_text"])
        if count != 1:
            raise ValueError(f"old_text must occur exactly once, found {count}")
        return args

    if name == "delegate":
        if not args["task"].strip():
            raise ValueError("task must not be empty")
        if context.depth >= context.max_depth:
            raise ValueError("delegate depth exceeded")
        return args

    return args


def tool_list_files(context, args):
    path = context.path(args.get("path", "."))
    if not path.is_dir():
        raise ValueError("path is not a directory")
    entries = [
        item for item in sorted(path.iterdir(), key=lambda item: (item.is_file(), item.name.lower()))
        if item.name not in IGNORED_PATH_NAMES
    ]
    lines = []
    for entry in entries[:200]:
        kind = "[D]" if entry.is_dir() else "[F]"
        lines.append(f"{kind} {entry.relative_to(context.root)}")
    return "\n".join(lines) or "(empty)"


def tool_read_file(context, args):
    path = context.path(args["path"])
    if not path.is_file():
        raise ValueError("path is not a file")
    start = int(args.get("start", 1))
    end = int(args.get("end", 200))
    if start < 1 or end < start:
        raise ValueError("invalid line range")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    body = "\n".join(f"{number:>4}: {line}" for number, line in enumerate(lines[start - 1:end], start=start))
    return f"# {path.relative_to(context.root)}\n{body}"


def tool_search(context, args):
    pattern = str(args.get("pattern", "")).strip()
    if not pattern:
        raise ValueError("pattern must not be empty")
    path = context.path(args.get("path", "."))

    if shutil.which("rg"):
        result = subprocess.run(
            ["rg", "-n", "--smart-case", "--max-count", "200", pattern, str(path)],
            cwd=context.root,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip() or result.stderr.strip() or "(no matches)"

    matches = []
    files = [path] if path.is_file() else [
        item for item in path.rglob("*")
        if item.is_file() and not any(part in IGNORED_PATH_NAMES for part in item.relative_to(context.root).parts)
    ]
    for file_path in files:
        for number, line in enumerate(file_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            if pattern.lower() in line.lower():
                matches.append(f"{file_path.relative_to(context.root)}:{number}:{line}")
                if len(matches) >= 200:
                    return "\n".join(matches)
    return "\n".join(matches) or "(no matches)"


def tool_run_shell(context, args):
    command = str(args.get("command", "")).strip()
    if not command:
        raise ValueError("command must not be empty")
    timeout = int(args.get("timeout", 20))
    if timeout < 1 or timeout > 120:
        raise ValueError("timeout must be in [1, 120]")
    result = subprocess.run(
        command,
        cwd=context.root,
        shell=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=context.shell_env(),
    )
    return textwrap.dedent(
        f"""\
        exit_code: {result.returncode}
        stdout:
        {result.stdout.strip() or "(empty)"}
        stderr:
        {result.stderr.strip() or "(empty)"}
        """
    ).strip()


def tool_write_file(context, args):
    path = context.path(args["path"])
    content = str(args["content"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"wrote {path.relative_to(context.root)} ({len(content)} chars)"


def tool_patch_file(context, args):
    path = context.path(args["path"])
    if not path.is_file():
        raise ValueError("path is not a file")
    old_text = str(args.get("old_text", ""))
    if not old_text:
        raise ValueError("old_text must not be empty")
    if "new_text" not in args:
        raise ValueError("missing new_text")
    text = path.read_text(encoding="utf-8")
    count = text.count(old_text)
    if count != 1:
        raise ValueError(f"old_text must occur exactly once, found {count}")
    path.write_text(text.replace(old_text, str(args["new_text"]), 1), encoding="utf-8")
    return f"patched {path.relative_to(context.root)}"


def tool_delegate(context, args):
    if context.depth >= context.max_depth:
        raise ValueError("delegate depth exceeded")
    task = str(args.get("task", "")).strip()
    if not task:
        raise ValueError("task must not be empty")
    return context.spawn_delegate(args)


_define(
    "list_files",
    description="List files in the workspace.",
    parameters=_object_schema({"path": {"type": "string", "default": "."}}),
    risky=False,
    runner=tool_list_files,
    example='<tool>{"name":"list_files","args":{"path":"."}}</tool>',
    display_schema={"path": "str='.'"},
)
_define(
    "read_file",
    description="Read a UTF-8 file by line range.",
    parameters=_object_schema(
        {
            "path": {"type": "string", "minLength": 1},
            "start": {"type": "integer", "minimum": 1, "default": 1},
            "end": {"type": "integer", "minimum": 1, "default": 200},
        },
        required=("path",),
    ),
    risky=False,
    runner=tool_read_file,
    example='<tool>{"name":"read_file","args":{"path":"README.md","start":1,"end":80}}</tool>',
    display_schema={"path": "str", "start": "int=1", "end": "int=200"},
)
_define(
    "search",
    description="Search the workspace with rg or a simple fallback.",
    parameters=_object_schema(
        {
            "pattern": {"type": "string", "minLength": 1},
            "path": {"type": "string", "default": "."},
        },
        required=("pattern",),
    ),
    risky=False,
    runner=tool_search,
    example='<tool>{"name":"search","args":{"pattern":"binary_search","path":"."}}</tool>',
    display_schema={"pattern": "str", "path": "str='.'"},
)
_define(
    "run_shell",
    description="Run a shell command in the repo root. Set purpose to inspect, verify, or modify.",
    parameters=_object_schema(
        {
            "command": {"type": "string", "minLength": 1},
            "timeout": {"type": "integer", "minimum": 1, "maximum": 120, "default": 20},
            "purpose": {"type": "string", "enum": list(RUN_SHELL_PURPOSES), "default": "inspect"},
        },
        required=("command",),
    ),
    risky=True,
    runner=tool_run_shell,
    example='<tool>{"name":"run_shell","args":{"command":"python -m pytest -q","timeout":20,"purpose":"verify"}}</tool>',
    display_schema={"command": "str", "timeout": "int=20", "purpose": "inspect|verify|modify='inspect'"},
)
_define(
    "write_file",
    description="Write a text file.",
    parameters=_object_schema(
        {
            "path": {"type": "string", "minLength": 1},
            "content": {"type": "string"},
        },
        required=("path", "content"),
    ),
    risky=True,
    runner=tool_write_file,
    example='<tool name="write_file" path="binary_search.py"><content>def binary_search(nums, target):\n    return -1\n</content></tool>',
    display_schema={"path": "str", "content": "str"},
)
_define(
    "patch_file",
    description="Replace one exact text block in a file.",
    parameters=_object_schema(
        {
            "path": {"type": "string", "minLength": 1},
            "old_text": {"type": "string", "minLength": 1},
            "new_text": {"type": "string"},
        },
        required=("path", "old_text", "new_text"),
    ),
    risky=True,
    runner=tool_patch_file,
    example='<tool name="patch_file" path="binary_search.py"><old_text>return -1</old_text><new_text>return mid</new_text></tool>',
    display_schema={"path": "str", "old_text": "str", "new_text": "str"},
)
_define(
    "delegate",
    description="Ask a bounded read-only child agent to investigate.",
    parameters=_object_schema(
        {
            "task": {"type": "string", "minLength": 1},
            "max_steps": {"type": "integer", "minimum": 1, "maximum": 20, "default": 3},
        },
        required=("task",),
    ),
    risky=False,
    runner=tool_delegate,
    example='<tool>{"name":"delegate","args":{"task":"inspect README.md","max_steps":3}}</tool>',
    display_schema={"task": "str", "max_steps": "int=3"},
)

# Compatibility aliases for code and documentation that used the old names.
BASE_TOOL_SPECS = {name: definition for name, definition in TOOL_DEFINITIONS.items() if name != "delegate"}
DELEGATE_TOOL_SPEC = TOOL_DEFINITIONS["delegate"]
TOOL_EXAMPLES = {name: definition.example for name, definition in TOOL_DEFINITIONS.items()}
