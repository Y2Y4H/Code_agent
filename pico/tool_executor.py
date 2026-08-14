"""Structured tool execution for the agent runtime."""

from dataclasses import dataclass
import re

from .workspace import clip


@dataclass(frozen=True)
class ToolExecutionResult:
    content: str
    metadata: dict


def _metadata(
    tool_status,
    tool_error_code="",
    security_event_type="",
    risk_level="low",
    read_only=True,
    affected_paths=None,
    workspace_changed=False,
    workspace_fingerprint="",
    diff_summary=None,
    capability_origin="local",
    capability_source="builtin",
    capability_effect="read",
):
    result = {
        "tool_status": tool_status,
        "tool_error_code": tool_error_code,
        "security_event_type": security_event_type,
        "risk_level": risk_level,
        "read_only": read_only,
        "affected_paths": list(affected_paths or []),
        "workspace_changed": bool(workspace_changed),
        "diff_summary": list(diff_summary or []),
        "capability_origin": str(capability_origin),
        "capability_source": str(capability_source),
        "capability_effect": str(capability_effect),
    }
    if workspace_fingerprint:
        result["workspace_fingerprint"] = workspace_fingerprint
    return result


def _run_shell_exit_code(content):
    match = re.search(r"exit_code:\s*(-?\d+)", str(content or ""))
    return int(match.group(1)) if match else None


def _record_task_verification_state(agent, name, args, metadata):
    task_state = getattr(agent, "current_task_state", None)
    if task_state is None:
        return

    workspace_changed = bool(metadata.get("workspace_changed"))
    affected_paths = tuple(str(item) for item in (metadata.get("affected_paths") or ()))
    purpose = str(metadata.get("shell_purpose") or "").strip().lower()

    if name == "run_shell" and purpose == "verify":
        task_state.record_verification(
            command=str((args or {}).get("command", "")),
            exit_code=metadata.get("shell_exit_code"),
        )
        if workspace_changed:
            task_state.record_mutation(affected_paths)
        return

    if workspace_changed:
        task_state.record_mutation(affected_paths)


class ToolExecutor:
    def __init__(self, agent):
        self.agent = agent

    def execute(self, name, args, *, call_id=None, response_id=None):
        agent = self.agent
        journal = getattr(agent, "tool_call_journal", None)
        if journal is not None:
            existing = journal.get(response_id, call_id)
            if existing is not None:
                metadata = dict(existing.get("metadata") or {})
                metadata.update({
                    "idempotent_replay": True,
                    "call_id": call_id,
                    "response_id": response_id,
                })
                return ToolExecutionResult(content=str(existing.get("content", "")), metadata=metadata)

        def finish(result):
            metadata = dict(result.metadata or {})
            if call_id:
                metadata.update({"call_id": call_id, "response_id": response_id, "idempotent_replay": False})
                result = ToolExecutionResult(result.content, metadata)
            if journal is not None:
                journal.store(
                    response_id,
                    call_id,
                    name=name,
                    args=dict(args or {}),
                    content=result.content,
                    metadata=dict(result.metadata or {}),
                )
            return result
        if agent.allowed_tools is not None and name not in agent.allowed_tools:
            return finish(ToolExecutionResult(
                content=f"error: tool '{name}' is not allowed in this run",
                metadata=_metadata(
                    "rejected",
                    tool_error_code="tool_not_allowed",
                    risk_level="high",
                    read_only=False,
                ),
            ))

        tool = agent.tools.get(name)
        if tool is None:
            return finish(ToolExecutionResult(
                content=f"error: unknown tool '{name}'",
                metadata=_metadata(
                    "rejected",
                    tool_error_code="unknown_tool",
                    risk_level="high",
                    read_only=False,
                ),
            ))

        capability_origin = str(getattr(tool, "origin", "local"))
        capability_source = str(getattr(tool, "source", "builtin"))
        capability_effect = str(getattr(tool, "effect", "read"))

        try:
            args = agent.validate_tool(name, args)
        except Exception as exc:
            example = agent.tool_example(name)
            message = f"error: invalid arguments for {name}: {exc}"
            if example:
                message += f"\nexample: {example}"
            security_event_type = "path_escape" if "path escapes workspace" in str(exc) else ""
            return finish(ToolExecutionResult(
                content=message,
                metadata=_metadata(
                    "rejected",
                    tool_error_code="invalid_arguments",
                    security_event_type=security_event_type,
                    risk_level="high" if tool["risky"] else "low",
                    read_only=not tool["risky"],
                    capability_origin=capability_origin,
                    capability_source=capability_source,
                    capability_effect=capability_effect,
                ),
            ))

        if agent.repeated_tool_call(name, args):
            return finish(ToolExecutionResult(
                content=f"error: repeated identical tool call for {name}; choose a different tool or return a final answer",
                metadata=_metadata(
                    "rejected",
                    tool_error_code="repeated_identical_call",
                    risk_level="high" if tool["risky"] else "low",
                    read_only=not tool["risky"],
                    capability_origin=capability_origin,
                    capability_source=capability_source,
                    capability_effect=capability_effect,
                ),
            ))

        if tool["risky"] and not agent.approve(name, args):
            return finish(ToolExecutionResult(
                content=f"error: approval denied for {name}",
                metadata=_metadata(
                    "rejected",
                    tool_error_code="approval_denied",
                    security_event_type="read_only_block" if agent.read_only else "approval_denied",
                    risk_level="high",
                    read_only=False,
                    capability_origin=capability_origin,
                    capability_source=capability_source,
                    capability_effect=capability_effect,
                ),
            ))

        track_workspace = bool(tool["risky"] and capability_origin == "local")
        before_snapshot = agent.capture_workspace_snapshot() if track_workspace else {}
        after_snapshot = before_snapshot
        try:
            content = clip(tool["run"](args))
            after_snapshot = agent.capture_workspace_snapshot() if track_workspace else before_snapshot
            affected_paths, diff_summary = agent.diff_workspace_snapshots(before_snapshot, after_snapshot)
            workspace_changed = bool(affected_paths)
            tool_status = "ok"
            tool_error_code = ""
            shell_purpose = ""
            shell_exit_code = None
            if name == "run_shell":
                shell_purpose = str(args.get("purpose", "inspect")).strip().lower()
                shell_exit_code = _run_shell_exit_code(content)
                exit_code = 0 if shell_exit_code is None else shell_exit_code
                if exit_code != 0 and workspace_changed:
                    tool_status = "partial_success"
                    tool_error_code = "tool_partial_success"
                elif exit_code != 0:
                    tool_status = "error"
                    tool_error_code = "tool_failed"
            metadata = _metadata(
                tool_status,
                tool_error_code=tool_error_code,
                risk_level="high" if tool["risky"] else "low",
                read_only=not tool["risky"],
                affected_paths=affected_paths,
                workspace_changed=workspace_changed,
                workspace_fingerprint=agent.workspace.fingerprint(),
                diff_summary=diff_summary,
                capability_origin=capability_origin,
                capability_source=capability_source,
                capability_effect=capability_effect,
            )
            if name == "run_shell":
                metadata.update({
                    "shell_purpose": shell_purpose,
                    "shell_exit_code": shell_exit_code,
                })
                if shell_purpose == "verify":
                    metadata.update({
                        "verification_exit_code": shell_exit_code,
                        "verification_success": shell_exit_code == 0,
                    })
            _record_task_verification_state(agent, name, args, metadata)
            return finish(ToolExecutionResult(content=content, metadata=metadata))
        except Exception as exc:
            after_snapshot = agent.capture_workspace_snapshot() if track_workspace else before_snapshot
            affected_paths, diff_summary = agent.diff_workspace_snapshots(before_snapshot, after_snapshot)
            workspace_changed = bool(affected_paths)
            security_event_type = "path_escape" if "path escapes workspace" in str(exc) else ""
            metadata = _metadata(
                "partial_success" if workspace_changed else "error",
                tool_error_code="tool_partial_success" if workspace_changed else "tool_failed",
                security_event_type=security_event_type,
                risk_level="high" if tool["risky"] else "low",
                read_only=not tool["risky"],
                affected_paths=affected_paths,
                workspace_changed=workspace_changed,
                workspace_fingerprint=agent.workspace.fingerprint(),
                diff_summary=diff_summary,
                capability_origin=capability_origin,
                capability_source=capability_source,
                capability_effect=capability_effect,
            )
            if name == "run_shell":
                shell_purpose = str(args.get("purpose", "inspect")).strip().lower()
                metadata.update({
                    "shell_purpose": shell_purpose,
                    "shell_exit_code": None,
                })
                if shell_purpose == "verify":
                    metadata.update({
                        "verification_exit_code": None,
                        "verification_success": False,
                    })
            _record_task_verification_state(agent, name, args, metadata)
            return finish(ToolExecutionResult(content=f"error: tool {name} failed: {exc}", metadata=metadata))
