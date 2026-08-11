"""Checkpoint and resume-state helpers.

A checkpoint is a resumable task contract, not a copy of the whole transcript.
It records the goal, progress, evidence, active compacted context and runtime
identity needed to decide which state can still be trusted after a restart.
"""

from __future__ import annotations

import uuid

from . import context_state as contextlib
from .features import memory as memorylib
from .workspace import clip, now

CHECKPOINT_SCHEMA_VERSION = "checkpoint-v3"
CHECKPOINT_NONE_STATUS = "no-checkpoint"
CHECKPOINT_FULL_VALID_STATUS = "full-valid"
CHECKPOINT_PARTIAL_STALE_STATUS = "partial-stale"
CHECKPOINT_WORKSPACE_MISMATCH_STATUS = "workspace-mismatch"
CHECKPOINT_CONTEXT_MISMATCH_STATUS = "context-mismatch"
CHECKPOINT_CAPABILITY_MISMATCH_STATUS = "capability-mismatch"
CHECKPOINT_SCHEMA_MISMATCH_STATUS = "schema-mismatch"

RUNTIME_IDENTITY_KEYS = (
    "cwd",
    "model",
    "model_client",
    "approval_policy",
    "read_only",
    "max_steps",
    "max_new_tokens",
    "feature_flags",
    "shell_env_allowlist",
    "workspace_fingerprint",
    "tool_signature",
    "context_policy",
)


def current_runtime_identity(agent):
    policy = getattr(agent, "context_policy", None)
    return {
        "session_id": agent.session.get("id", ""),
        "cwd": str(agent.root),
        "model": str(getattr(agent.model_client, "model", "")),
        "model_client": agent.model_client.__class__.__name__,
        "approval_policy": agent.approval_policy,
        "read_only": bool(agent.read_only),
        "max_steps": int(agent.max_steps),
        "max_new_tokens": int(agent.max_new_tokens),
        "feature_flags": dict(agent.feature_flags),
        "shell_env_allowlist": list(agent.shell_env_allowlist),
        "workspace_fingerprint": getattr(
            getattr(agent, "prefix_state", None),
            "workspace_fingerprint",
            agent.workspace.fingerprint(),
        ),
        "tool_signature": agent.tool_signature(),
        "capability_signature": (
            agent.capability_runtime.signature()
            if hasattr(agent, "capability_runtime")
            else ""
        ),
        "context_policy": {
            "context_window_tokens": int(getattr(policy, "context_window_tokens", 0)),
            "reserve_tokens": int(getattr(policy, "reserve_tokens", 0)),
            "keep_recent_tokens": int(getattr(policy, "keep_recent_tokens", 0)),
        },
    }


def checkpoint_state(agent):
    agent._ensure_session_shape()
    return agent.session["checkpoints"]


def current_checkpoint(agent):
    state = checkpoint_state(agent)
    checkpoint_id = str(state.get("current_id", "")).strip()
    if not checkpoint_id:
        return None
    return state.get("items", {}).get(checkpoint_id)


def evaluate_resume_state(agent):
    previous_resume_state = dict(agent.session.get("resume_state", {}) or {})
    invalidated = agent.invalidate_stale_memory()
    checkpoint = current_checkpoint(agent)
    status = CHECKPOINT_NONE_STATUS
    stale_paths = list(invalidated)
    mismatch_fields = []
    context_mismatch = False
    capability_mismatch = False
    capability_mismatches = []

    if checkpoint:
        if checkpoint.get("schema_version") != CHECKPOINT_SCHEMA_VERSION:
            status = CHECKPOINT_SCHEMA_MISMATCH_STATUS
        else:
            for item in checkpoint.get("evidence", {}).get("key_files", checkpoint.get("key_files", [])):
                path = str(item.get("path", "")).strip()
                if not path:
                    continue
                expected = item.get("freshness")
                current = memorylib.file_freshness(path, agent.root)
                if expected != current and path not in stale_paths:
                    stale_paths.append(path)

            saved_identity = dict(
                checkpoint.get("runtime_identity", {})
                or agent.session.get("runtime_identity", {})
                or {}
            )
            current_identity = current_runtime_identity(agent)
            for key in RUNTIME_IDENTITY_KEYS:
                if key not in saved_identity:
                    continue
                if saved_identity.get(key) != current_identity.get(key):
                    mismatch_fields.append(key)
            mismatch_fields.sort()

            saved_capabilities = dict(checkpoint.get("capabilities", {}) or {})
            current_capabilities = (
                agent.capability_runtime.snapshot()
                if hasattr(agent, "capability_runtime")
                else {}
            )
            saved_capability_signature = str(
                saved_identity.get("capability_signature")
                or saved_capabilities.get("signature", "")
            )
            current_capability_signature = str(
                current_identity.get("capability_signature", "")
            )
            capability_mismatch = bool(
                saved_capability_signature
                and saved_capability_signature != current_capability_signature
            )
            if hasattr(agent, "capability_runtime"):
                capability_mismatches = list(
                    agent.capability_runtime.skill_registry.active_mismatches(agent.session)
                )
                if capability_mismatches:
                    capability_mismatch = True

            saved_context = checkpoint.get("context", {})
            saved_compaction_id = str(saved_context.get("active_compaction_id", "")).strip()
            current_context_state = contextlib.normalize_context_state(
                agent.session.get("context_state")
            )
            known_compaction_ids = {
                str(item.get("compaction_id", ""))
                for item in current_context_state.get("compactions", [])
            }
            # A newer compaction after this checkpoint is normal and remains
            # replayable because the full history is retained. A context mismatch
            # means the checkpoint references a compaction no longer present.
            context_mismatch = bool(
                saved_compaction_id
                and saved_compaction_id != current_context_state.get("active_compaction_id", "")
                and saved_compaction_id not in known_compaction_ids
            )

            if stale_paths:
                status = CHECKPOINT_PARTIAL_STALE_STATUS
            elif mismatch_fields and not (capability_mismatch and set(mismatch_fields) <= {"tool_signature"}):
                status = CHECKPOINT_WORKSPACE_MISMATCH_STATUS
            elif capability_mismatch:
                status = CHECKPOINT_CAPABILITY_MISMATCH_STATUS
            elif context_mismatch:
                status = CHECKPOINT_CONTEXT_MISMATCH_STATUS
            else:
                status = CHECKPOINT_FULL_VALID_STATUS

    required_actions = []
    if status == CHECKPOINT_PARTIAL_STALE_STATUS:
        required_actions.extend(f"Re-read {path} before relying on saved evidence." for path in stale_paths)
    if status == CHECKPOINT_WORKSPACE_MISMATCH_STATUS:
        required_actions.append(
            "Re-anchor the task against the current runtime and workspace before continuing."
        )
    if status == CHECKPOINT_CONTEXT_MISMATCH_STATUS:
        required_actions.append(
            "Reload the active context summary and recent transcript before continuing."
        )
    if status == CHECKPOINT_CAPABILITY_MISMATCH_STATUS:
        required_actions.append(
            "Refresh Skill/MCP capabilities and re-plan remaining work before relying on the saved capability assumptions."
        )
    if status == CHECKPOINT_SCHEMA_MISMATCH_STATUS:
        required_actions.append("Ignore the incompatible checkpoint and rebuild task state.")

    resume_state = {
        "status": status,
        "stale_paths": stale_paths,
        "runtime_identity_mismatch_fields": mismatch_fields,
        "context_mismatch": context_mismatch,
        "capability_mismatch": capability_mismatch,
        "capability_mismatches": capability_mismatches,
        "required_actions": required_actions,
        "trusted_sections": _trusted_sections(status),
        "stale_summary_invalidations": max(
            len(invalidated),
            int(previous_resume_state.get("stale_summary_invalidations", 0))
            if status == CHECKPOINT_PARTIAL_STALE_STATUS
            else 0,
        ),
    }
    agent.session["resume_state"] = resume_state
    agent.session["runtime_identity"] = current_runtime_identity(agent)
    return resume_state


def render_checkpoint_text(agent):
    checkpoint = current_checkpoint(agent)
    if not checkpoint:
        return ""
    task_contract = checkpoint.get("task_contract", {})
    progress = checkpoint.get("progress", {})
    evidence = checkpoint.get("evidence", {})
    resume_state = agent.resume_state
    lines = [
        "Task checkpoint:",
        f"- Resume status: {resume_state.get('status', CHECKPOINT_NONE_STATUS)}",
        f"- Objective: {task_contract.get('objective', checkpoint.get('current_goal', '-')) or '-'}",
        f"- Current phase: {progress.get('current_phase', '-') or '-'}",
        f"- Current blocker: {progress.get('current_blocker', checkpoint.get('current_blocker', '-')) or '-'}",
        f"- Next step: {progress.get('next_step', checkpoint.get('next_step', '-')) or '-'}",
    ]
    constraints = [str(item) for item in task_contract.get("constraints", []) if str(item).strip()]
    if constraints:
        lines.append("- Constraints: " + " | ".join(constraints))
    acceptance = [str(item) for item in task_contract.get("acceptance_criteria", []) if str(item).strip()]
    if acceptance:
        lines.append("- Acceptance criteria: " + " | ".join(acceptance))
    key_files = [
        str(item.get("path", "")).strip()
        for item in evidence.get("key_files", checkpoint.get("key_files", []))
        if str(item.get("path", "")).strip()
    ]
    lines.append(f"- Key files: {', '.join(key_files) or '-'}")
    completed = progress.get("completed", checkpoint.get("completed", []))
    if completed:
        lines.append("- Completed: " + " | ".join(str(item) for item in completed))
    validations = evidence.get("validation_commands", [])
    if validations:
        lines.append("- Validation: " + " | ".join(str(item) for item in validations))
    if resume_state.get("stale_paths"):
        lines.append("- Stale paths: " + ", ".join(resume_state["stale_paths"]))
    if resume_state.get("required_actions"):
        lines.append("- Required resume actions: " + " | ".join(resume_state["required_actions"]))
    capability_state = dict(checkpoint.get("capabilities", {}) or {})
    skill_state = dict(capability_state.get("skills", {}) or {})
    active_skills = list(skill_state.get("active", []) or [])
    if active_skills:
        lines.append("- Active skills: " + ", ".join(active_skills))
    mcp_servers = [
        str(item.get("name", ""))
        for item in dict(capability_state.get("mcp", {}) or {}).get("servers", [])
        if str(item.get("name", "")).strip()
    ]
    if mcp_servers:
        lines.append("- MCP servers: " + ", ".join(mcp_servers))
    if resume_state.get("capability_mismatches"):
        lines.append(
            "- Capability mismatches: "
            + " | ".join(
                f"{item.get('name','?')}:{item.get('reason','changed')}"
                for item in resume_state["capability_mismatches"]
            )
        )
    lines.append(
        "- Trusted checkpoint sections: "
        + (", ".join(resume_state.get("trusted_sections", [])) or "none")
    )
    return "\n".join(lines)


def infer_next_step(task_state):
    if task_state.status == "completed":
        return "No next step recorded."
    if task_state.stop_reason == "step_limit_reached":
        return "Resume from the latest checkpoint and continue the task."
    if task_state.last_tool:
        return f"Inspect the evidence from {task_state.last_tool} and choose the next action."
    return "Continue the task from the latest checkpoint."


def create_checkpoint(agent, task_state, user_message, trigger):
    state = checkpoint_state(agent)
    current = current_checkpoint(agent)
    checkpoint_id = "ckpt_" + uuid.uuid4().hex[:8]
    memory_state = agent.memory.to_dict()
    recent_files = memory_state.get("working", {}).get("recent_files", [])
    key_files = []
    for path in recent_files:
        key_files.append(
            {
                "path": path,
                "freshness": memorylib.file_freshness(path, agent.root),
            }
        )

    history = list(agent.session.get("history", []))
    progress = _progress_from_history(history, task_state)
    validation_commands = _validation_commands(history)
    instruction_selection = agent.instruction_loader.select(
        query=user_message,
        recent_files=recent_files,
    ) if hasattr(agent, "instruction_loader") else None
    constraints = [
        f"Follow {document.path}"
        for document in (getattr(instruction_selection, "documents", ()) or ())
    ]
    context_state = contextlib.normalize_context_state(agent.session.get("context_state"))

    checkpoint = {
        "checkpoint_id": checkpoint_id,
        "parent_checkpoint_id": current.get("checkpoint_id", "") if current else "",
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "created_at": now(),
        "trigger": str(trigger),
        "task_contract": {
            "objective": str(user_message),
            "constraints": constraints,
            "acceptance_criteria": [
                "The requested repository outcome is present.",
                "Relevant validation or inspection has been performed before completion.",
            ],
            "non_goals": [],
        },
        "progress": progress,
        "evidence": {
            "key_files": key_files,
            "validation_commands": validation_commands,
            "last_tool": str(task_state.last_tool or ""),
            "tool_steps": int(task_state.tool_steps),
            "attempts": int(task_state.attempts),
        },
        "context": {
            "active_compaction_id": context_state.get("active_compaction_id", ""),
            "first_kept_history_index": context_state.get("first_kept_history_index", 0),
            "fingerprint": contextlib.context_fingerprint(context_state),
            "instruction_signature": getattr(instruction_selection, "signature", ""),
        },
        "runtime_identity": current_runtime_identity(agent),
        "capabilities": (
            agent.capability_runtime.snapshot()
            if hasattr(agent, "capability_runtime")
            else {}
        ),
        # Compatibility fields retained for existing reports and callers.
        "current_goal": str(user_message),
        "completed": list(progress["completed"]),
        "excluded": [],
        "current_blocker": progress["current_blocker"],
        "next_step": progress["next_step"],
        "key_files": key_files,
        "freshness": {item["path"]: item["freshness"] for item in key_files},
        "summary": f"{trigger}: {clip(str(user_message), 120)}",
    }
    state["items"][checkpoint_id] = checkpoint
    state["current_id"] = checkpoint_id
    task_state.checkpoint_id = checkpoint_id
    agent.session["runtime_identity"] = checkpoint["runtime_identity"]
    agent.session_path = agent.session_store.save(agent.session)
    return checkpoint


def _progress_from_history(history, task_state):
    completed = []
    blockers = []
    for item in history[-16:]:
        if item.get("role") != "tool":
            continue
        name = str(item.get("name", ""))
        args = dict(item.get("args", {}) or {})
        content = str(item.get("content", ""))
        path = str(args.get("path", "")).strip()
        label = f"{name} {path}".strip()
        if content.startswith("error:"):
            blockers.append(clip(f"{label}: {content}", 180))
        else:
            completed.append(label)
    blocker = blockers[-1] if blockers else (
        "" if str(task_state.stop_reason or "") in ("", "final_answer_returned") else str(task_state.stop_reason)
    )
    if task_state.status == "completed":
        phase = "completed"
    elif blocker:
        phase = "blocked"
    elif task_state.tool_steps:
        phase = "executing"
    else:
        phase = "investigating"
    return {
        "current_phase": phase,
        "completed": _dedupe(completed)[-10:],
        "in_progress": [] if task_state.status == "completed" else [infer_next_step(task_state)],
        "current_blocker": blocker,
        "blocked": _dedupe(blockers)[-5:],
        "next_step": infer_next_step(task_state),
    }


def _validation_commands(history):
    commands = []
    for item in history:
        if item.get("role") == "tool" and item.get("name") == "run_shell":
            command = str((item.get("args") or {}).get("command", "")).strip()
            if command:
                commands.append(command)
    return _dedupe(commands)[-8:]


def _trusted_sections(status):
    if status == CHECKPOINT_FULL_VALID_STATUS:
        return ["task_contract", "progress", "evidence", "context"]
    if status == CHECKPOINT_PARTIAL_STALE_STATUS:
        return ["task_contract", "progress"]
    if status == CHECKPOINT_CONTEXT_MISMATCH_STATUS:
        return ["task_contract", "evidence"]
    if status == CHECKPOINT_CAPABILITY_MISMATCH_STATUS:
        return ["task_contract", "progress"]
    if status == CHECKPOINT_WORKSPACE_MISMATCH_STATUS:
        return ["task_contract"]
    return []


def _dedupe(items):
    seen = set()
    result = []
    for item in items:
        value = str(item).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
