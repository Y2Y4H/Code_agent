"""命令行入口。

这个模块负责把“用户怎么启动 pico”翻译成 runtime 能理解的对象：
解析参数、挑模型后端、构建工作区快照、恢复或新建 session，
最后进入 one-shot 或交互式循环。
"""

import argparse
import json
import os
import shutil
import sys
import textwrap

from .config import load_project_env, provider_env
from .providers.clients import (
    OPENAI_API_STYLE_CHAT_COMPLETIONS,
    OPENAI_API_STYLE_RESPONSES,
    AnthropicCompatibleModelClient,
    OllamaModelClient,
    OpenAICompatibleModelClient,
)
from .runtime import Pico, SessionStore
from .workspace import WorkspaceContext, middle

DEFAULT_SECRET_ENV_NAMES = (
    "PICO_OPENAI_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_API_TOKEN",
    "PICO_ANTHROPIC_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "PICO_DEEPSEEK_API_KEY",
    "DEEPSEEK_API_KEY",
    "PICO_RIGHT_CODES_API_KEY",
    "RIGHT_CODES_API_KEY",
    "GITHUB_PAT",
    "GH_PAT",
)

WELCOME_ART = (
    "        /\\___/\\\\",
    "       (  o o  )",
    "       /   ^   \\\\",
    "      /|       |\\\\",
)
WELCOME_NAME = "pico"
WELCOME_SUBTITLE = "local coding agent"
WELCOME_STATUS = "calm shell, ready for work"
HELP_DETAILS = textwrap.dedent(
    """\
    Commands:
    /help    Show this help message.
    /memory  Show the agent's distilled working memory.
    /skills  Show discovered and active Agent Skills.
    /skill NAME  Activate a Skill explicitly.
    /mcp     Show MCP server/tool/resource status.
    /session Show the path to the saved session file.
    /reset   Clear history, memory, active skills, and context state.
    /exit    Exit the agent.
    """
).strip()


DEFAULT_OLLAMA_MODEL = "qwen3.5:4b"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_OPENAI_MODEL = "gpt-5.4"
DEFAULT_OPENAI_BASE_URL = "https://www.right.codes/codex/v1"
DEFAULT_OPENAI_API_STYLE = OPENAI_API_STYLE_RESPONSES
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_ANTHROPIC_BASE_URL = "https://www.right.codes/claude/v1"
DEFAULT_PROVIDER = "ollama"
PROVIDER_CHOICES = ("ollama", "openai", "anthropic")
SECRET_ENV_NAMES_VAR = "PICO_SECRET_ENV_NAMES"


def _effective_provider(args):
    # Provider 选择优先级：
    # 1. 用户显式传入 --provider
    # 2. 项目 .env / shell 里的 PICO_PROVIDER
    # 3. 代码里的默认 provider
    provider = getattr(args, "provider", None) or provider_env(
        "PICO_PROVIDER", default=DEFAULT_PROVIDER
    )
    if provider not in PROVIDER_CHOICES:
        choices = ", ".join(PROVIDER_CHOICES)
        if provider == "deepseek":
            raise ValueError(
                "DeepSeek is a model vendor, not a Pico client type. "
                "Use --provider openai with --api-style chat_completions and "
                "base URL https://api.deepseek.com, or --provider anthropic "
                "with base URL https://api.deepseek.com/anthropic. "
                f"Pico client types are: {choices}"
            )
        raise ValueError(f"unknown provider: {provider}. expected one of: {choices}")
    return provider


def _effective_model(args, provider):
    # 模型选择优先级：
    # 1. 用户显式传入 --model
    # 2. provider 对应的环境变量
    # 3. 代码里的默认值
    explicit_model = getattr(args, "model", None)
    if explicit_model:
        return explicit_model
    if provider == "openai":
        model = provider_env("PICO_OPENAI_MODEL", ("OPENAI_MODEL",))
        if model:
            return model
        return DEFAULT_OPENAI_MODEL
    if provider == "anthropic":
        model = provider_env("PICO_ANTHROPIC_MODEL", ("ANTHROPIC_MODEL",))
        if model:
            return model
        return DEFAULT_ANTHROPIC_MODEL
    return DEFAULT_OLLAMA_MODEL


def _json_object(value, *, source):
    text = str(value or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{source} must contain a JSON object") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{source} must contain a JSON object")
    return parsed


def _effective_openai_api_style(args):
    explicit = getattr(args, "api_style", None)
    value = explicit or provider_env(
        "PICO_OPENAI_API_STYLE",
        ("OPENAI_API_STYLE",),
        DEFAULT_OPENAI_API_STYLE,
    )
    normalized = str(value or DEFAULT_OPENAI_API_STYLE).strip().lower().replace("-", "_")
    if normalized in {"chat", "chat_completion", "chatcompletions", "chat_completions"}:
        return OPENAI_API_STYLE_CHAT_COMPLETIONS
    if normalized in {"responses", "response"}:
        return OPENAI_API_STYLE_RESPONSES
    raise ValueError(
        "invalid OpenAI-compatible API style: "
        f"{value!r}. expected responses or chat_completions"
    )


def _effective_extra_body(args, provider):
    explicit = getattr(args, "extra_body_json", None)
    if explicit:
        return _json_object(explicit, source="--extra-body-json")
    if provider == "openai":
        value = provider_env("PICO_OPENAI_EXTRA_BODY_JSON", ("OPENAI_EXTRA_BODY_JSON",), "")
        return _json_object(value, source="PICO_OPENAI_EXTRA_BODY_JSON")
    if provider == "anthropic":
        value = provider_env("PICO_ANTHROPIC_EXTRA_BODY_JSON", ("ANTHROPIC_EXTRA_BODY_JSON",), "")
        return _json_object(value, source="PICO_ANTHROPIC_EXTRA_BODY_JSON")
    return {}

def _configured_secret_names(args):
    configured_secret_names = set(DEFAULT_SECRET_ENV_NAMES)
    configured_secret_names.update(str(name).upper() for name in args.secret_env_names)
    extra_names = os.environ.get(SECRET_ENV_NAMES_VAR, "")
    if extra_names.strip():
        configured_secret_names.update(
            item.strip().upper()
            for item in extra_names.split(",")
            if item.strip()
        )
    return sorted(configured_secret_names)


def _build_model_client(args):
    """Build one of Pico's three protocol adapters.

    ``provider`` names the wire protocol understood by Pico, not the model vendor.
    DeepSeek, Qwen gateways, local proxies, and other vendors are configured by
    choosing the compatible protocol plus model/base URL/extra body fields.
    """

    provider = _effective_provider(args)
    model = _effective_model(args, provider)
    timeout = getattr(args, "openai_timeout", getattr(args, "ollama_timeout", 300))

    if provider == "openai":
        base_url = getattr(args, "base_url", None) or provider_env(
            "PICO_OPENAI_API_BASE",
            ("OPENAI_API_BASE",),
            DEFAULT_OPENAI_BASE_URL,
        )
        api_key = provider_env(
            "PICO_OPENAI_API_KEY",
            ("OPENAI_API_KEY", "PICO_RIGHT_CODES_API_KEY", "RIGHT_CODES_API_KEY"),
        )
        return OpenAICompatibleModelClient(
            model=model,
            base_url=base_url,
            api_key=api_key,
            temperature=args.temperature,
            timeout=timeout,
            api_style=_effective_openai_api_style(args),
            extra_body=_effective_extra_body(args, provider),
        )

    if provider == "anthropic":
        base_url = getattr(args, "base_url", None) or provider_env(
            "PICO_ANTHROPIC_API_BASE",
            ("ANTHROPIC_API_BASE",),
            DEFAULT_ANTHROPIC_BASE_URL,
        )
        api_key = provider_env(
            "PICO_ANTHROPIC_API_KEY",
            ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "PICO_RIGHT_CODES_API_KEY", "RIGHT_CODES_API_KEY"),
        )
        return AnthropicCompatibleModelClient(
            model=model,
            base_url=base_url,
            api_key=api_key,
            temperature=args.temperature,
            timeout=timeout,
            extra_body=_effective_extra_body(args, provider),
        )

    host = getattr(args, "host", DEFAULT_OLLAMA_HOST)
    return OllamaModelClient(
        model=model,
        host=host,
        temperature=args.temperature,
        top_p=args.top_p,
        timeout=args.ollama_timeout,
    )

def build_welcome(agent, model, host):
    width = max(68, min(shutil.get_terminal_size((80, 20)).columns, 84))
    inner = width - 4
    gap = 3
    left_width = (inner - gap) // 2
    right_width = inner - gap - left_width

    def row(text):
        body = middle(text, width - 4)
        return f"| {body.ljust(width - 4)} |"

    def divider(char="-"):
        return "+" + char * (width - 2) + "+"

    def center(text):
        body = middle(text, inner)
        return f"| {body.center(inner)} |"

    def cell(label, value, size):
        body = middle(f"{label:<9} {value}", size)
        return body.ljust(size)

    def pair(left_label, left_value, right_label, right_value):
        left = cell(left_label, left_value, left_width)
        right = cell(right_label, right_value, right_width)
        return f"| {left}{' ' * gap}{right} |"

    line = divider("=")
    rows = [center(text) for text in WELCOME_ART]
    rows.extend(
        [
            center(WELCOME_NAME),
            center(WELCOME_SUBTITLE),
            center(WELCOME_STATUS),
            divider("-"),
            row(""),
            row("WORKSPACE  " + middle(agent.workspace.cwd, inner - 11)),
            pair("MODEL", model, "BRANCH", agent.workspace.branch),
            pair("APPROVAL", agent.approval_policy, "SESSION", agent.session["id"]),
            row(""),
        ]
    )
    return "\n".join([line, *rows, line])


def build_agent(args):
    """根据 CLI 参数装配出一个可运行的 Pico 实例。

    为什么存在：
    命令行参数只是字符串和开关，runtime 需要的是已经装配好的对象图：
    model client、workspace snapshot、session store、secret 配置等。
    这个函数负责把“启动参数”翻译成“agent 运行现场”。

    输入 / 输出：
    - 输入：`argparse` 解析后的 `args`
    - 输出：一个新的 `Pico`，或一个从旧 session 恢复出来的 `Pico`

    在 agent 链路里的位置：
    它是整个程序启动链路里最靠近 runtime 的装配点。`main()` 先调它，
    得到 agent 后，后面无论是 one-shot 还是 REPL 模式，都会落到 `ask()`。
    """
    # 这里是 CLI 到 runtime 的装配点：
    # 先采集工作区快照和加载项目级环境，再整理 secret 名单、模型后端和 session。
    workspace = WorkspaceContext.build(args.cwd)
    load_project_env(workspace.repo_root)
    configured_secret_names = _configured_secret_names(args)
    store = SessionStore(workspace.repo_root + "/.pico/sessions")
    model = _build_model_client(args)
    feature_flags = {
        "skills": not bool(getattr(args, "disable_skills", False)),
        "mcp": not bool(getattr(args, "disable_mcp", False)),
        "verification_guard": bool(getattr(args, "verification_guard", False)),
    }
    session_id = args.resume
    if session_id == "latest":
        session_id = store.latest()
    if session_id:
        return Pico.from_session(
            model_client=model,
            workspace=workspace,
            session_store=store,
            session_id=session_id,
            approval_policy=args.approval,
            max_steps=args.max_steps,
            max_new_tokens=args.max_new_tokens,
            secret_env_names=configured_secret_names,
            feature_flags=feature_flags,
        )
    return Pico(
        model_client=model,
        workspace=workspace,
        session_store=store,
        approval_policy=args.approval,
        max_steps=args.max_steps,
        max_new_tokens=args.max_new_tokens,
        secret_env_names=configured_secret_names,
        feature_flags=feature_flags,
    )


def build_arg_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Minimal coding agent with Ollama, OpenAI-compatible, and Anthropic-compatible adapters.",
    )
    parser.add_argument("prompt", nargs="*", help="Optional one-shot prompt.")
    parser.add_argument("--cwd", default=".", help="Workspace directory.")
    parser.add_argument(
        "--provider",
        default=None,
        metavar="{ollama,openai,anthropic}",
        help="Protocol adapter to use. Model vendors such as DeepSeek must choose openai or anthropic compatibility.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model name override. Defaults are provider-specific; compatible vendors can use any model id accepted by their endpoint.",
    )
    parser.add_argument("--host", default=DEFAULT_OLLAMA_HOST, help="Ollama server URL.")
    parser.add_argument("--base-url", default=None, help="API base URL for the selected compatible protocol.")
    parser.add_argument(
        "--api-style",
        choices=(OPENAI_API_STYLE_RESPONSES, OPENAI_API_STYLE_CHAT_COMPLETIONS),
        default=None,
        help="OpenAI-compatible wire style. Use chat_completions for vendors such as DeepSeek.",
    )
    parser.add_argument(
        "--extra-body-json",
        default=None,
        help="Vendor-specific top-level request extensions as JSON; protocol-owned fields cannot be overridden.",
    )
    parser.add_argument("--ollama-timeout", type=int, default=300, help="Ollama request timeout in seconds.")
    parser.add_argument("--openai-timeout", type=int, default=300, help="OpenAI-compatible request timeout in seconds.")
    parser.add_argument("--resume", default=None, help="Session id to resume or 'latest'.")
    parser.add_argument("--disable-skills", action="store_true", help="Disable project Agent Skill discovery and activation.")
    parser.add_argument("--disable-mcp", action="store_true", help="Disable MCP server discovery and external capabilities.")
    parser.add_argument("--verification-guard", action="store_true", help="Require successful verification after the latest workspace mutation before accepting Final.")
    parser.add_argument("--approval", choices=("ask", "auto", "never"), default="ask", help="Approval policy for risky tools.")
    parser.add_argument(
        "--secret-env-name",
        dest="secret_env_names",
        action="append",
        default=[],
        help="Extra environment variable names to treat as secrets for trace/report redaction.",
    )
    parser.add_argument("--max-steps", type=int, default=6, help="Maximum tool/model iterations per request.")
    parser.add_argument("--max-new-tokens", type=int, default=512, help="Maximum model output tokens per step.")
    parser.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature sent to Ollama.")
    parser.add_argument("--top-p", type=float, default=0.9, help="Top-p sampling value sent to Ollama.")
    return parser


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    agent = build_agent(args)

    model = getattr(agent.model_client, "model", getattr(args, "model", DEFAULT_OLLAMA_MODEL))
    host = getattr(agent.model_client, "host", getattr(agent.model_client, "base_url", getattr(args, "host", DEFAULT_OLLAMA_HOST)))
    print(build_welcome(agent, model=model, host=host))

    if args.prompt:
        # one-shot 模式：只跑一次 ask，不进入 REPL 循环。
        prompt = " ".join(args.prompt).strip()
        if prompt:
            print()
            try:
                print(agent.ask(prompt))
            except RuntimeError as exc:
                print(str(exc), file=sys.stderr)
                return 1
        return 0

    while True:
        # 交互模式：每次读取一条用户输入，交给同一个 agent，
        # 因此 session history 和 working memory 会跨轮延续。
        try:
            user_input = input("\npico> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("")
            return 0

        if not user_input:
            continue
        if user_input in {"/exit", "/quit"}:
            return 0
        if user_input == "/help":
            print(HELP_DETAILS)
            continue
        if user_input == "/memory":
            print(agent.memory_text())
            continue
        if user_input == "/skills":
            print(agent.skills_text())
            continue
        if user_input.startswith("/skill "):
            name = user_input[len("/skill "):].strip()
            try:
                print(agent.activate_skill(name))
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
            continue
        if user_input == "/mcp":
            print(agent.mcp_text())
            continue
        if user_input == "/session":
            print(agent.session_path)
            continue
        if user_input == "/reset":
            agent.reset()
            print("session reset")
            continue

        print()
        try:
            print(agent.ask(user_input))
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
