"""Structured context compaction state.

The full session history remains the durable audit log. Compaction only changes
which prefix of that history is represented by a structured summary in the next
model request.

Context Runtime V3 adds two important invariants:
1. compaction and prompt budgeting use the same token budget;
2. a safe cut can happen after a complete tool action, so one very long agent
   run does not require another user message before it can be compacted.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any
from uuid import uuid4

from .workspace import clip, now

CONTEXT_SCHEMA_VERSION = "context-v3"
DEFAULT_CONTEXT_WINDOW_TOKENS = 32000
DEFAULT_RESERVE_TOKENS = 4096
DEFAULT_KEEP_RECENT_TOKENS = 4000
DEFAULT_CHARS_PER_TOKEN = 4
MAX_COMPACTIONS = 24


def default_context_state() -> dict[str, Any]:
    return {
        "schema_version": CONTEXT_SCHEMA_VERSION,
        "active_compaction_id": "",
        "first_kept_history_index": 0,
        "summary": "",
        "compactions": [],
        "cumulative_files": {"read": [], "modified": []},
        "next_compaction_index": 0,
        "last_history_budget_tokens": 0,
        "last_cut_boundary_type": "",
    }


def normalize_context_state(state) -> dict[str, Any]:
    if not isinstance(state, dict):
        state = default_context_state()
    normalized = default_context_state()
    normalized.update(state)
    normalized["schema_version"] = CONTEXT_SCHEMA_VERSION
    normalized["active_compaction_id"] = str(normalized.get("active_compaction_id", ""))
    normalized["first_kept_history_index"] = max(
        0, int(normalized.get("first_kept_history_index", 0))
    )
    normalized["summary"] = str(normalized.get("summary", ""))
    compactions = normalized.get("compactions", [])
    normalized["compactions"] = (
        list(compactions)[-MAX_COMPACTIONS:] if isinstance(compactions, list) else []
    )
    cumulative = normalized.get("cumulative_files", {})
    if not isinstance(cumulative, dict):
        cumulative = {}
    normalized["cumulative_files"] = {
        "read": _dedupe(cumulative.get("read", [])),
        "modified": _dedupe(cumulative.get("modified", [])),
    }
    normalized["next_compaction_index"] = max(
        int(normalized.get("next_compaction_index", 0)),
        len(normalized["compactions"]),
    )
    normalized["last_history_budget_tokens"] = max(
        0, int(normalized.get("last_history_budget_tokens", 0))
    )
    normalized["last_cut_boundary_type"] = str(
        normalized.get("last_cut_boundary_type", "")
    )
    return normalized


def estimate_tokens(value, chars_per_token=DEFAULT_CHARS_PER_TOKEN) -> int:
    """Provider-neutral fallback token estimate.

    Pico intentionally remains dependency-free. All Context Runtime V3 budget
    decisions use this one estimator instead of mixing character and token
    budgets. A provider-specific exact counter can replace this function later.
    """

    if value in (None, "", [], {}, ()):
        return 0
    if isinstance(value, str):
        chars = len(value)
    else:
        chars = len(json.dumps(value, ensure_ascii=False, sort_keys=True))
    divisor = max(1, int(chars_per_token))
    return max(1, (chars + divisor - 1) // divisor)


@dataclass(frozen=True)
class CompactionPolicy:
    context_window_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS
    reserve_tokens: int = DEFAULT_RESERVE_TOKENS
    keep_recent_tokens: int = DEFAULT_KEEP_RECENT_TOKENS

    @property
    def input_budget_tokens(self) -> int:
        return max(1, self.context_window_tokens - self.reserve_tokens)

    @property
    def trigger_tokens(self) -> int:
        # Backward-compatible name. In V3 this is the same input budget used by
        # ContextManager, so compaction and prompt reduction no longer compete.
        return self.input_budget_tokens


class StructuredContextCompactor:
    """Create deterministic summaries while preserving an append-only history."""

    def __init__(self, agent, policy: CompactionPolicy | None = None):
        self.agent = agent
        self.policy = policy or CompactionPolicy()

    def state(self) -> dict[str, Any]:
        normalized = normalize_context_state(self.agent.session.get("context_state"))
        self.agent.session["context_state"] = normalized
        return normalized

    def active_summary(self) -> str:
        return str(self.state().get("summary", "")).strip()

    def first_kept_history_index(self) -> int:
        return min(
            len(self.agent.session.get("history", [])),
            self.state()["first_kept_history_index"],
        )

    def maybe_compact(
        self,
        current_request: str,
        *,
        force: bool = False,
        target_history_tokens: int | None = None,
        non_history_tokens: int = 0,
        input_budget_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Compact active history to fit the token envelope chosen by ContextManager.

        `target_history_tokens` is the amount of the unified model-input budget
        currently available to the transcript. When omitted, the legacy behavior
        uses the global input budget as the trigger and keeps roughly
        `keep_recent_tokens` after compaction.
        """

        state = self.state()
        effective_input_budget = max(
            1,
            int(
                self.policy.input_budget_tokens
                if input_budget_tokens is None
                else input_budget_tokens
            ),
        )
        history = list(self.agent.session.get("history", []))
        start = min(len(history), state["first_kept_history_index"])
        active_history = history[start:]
        active_history_tokens = estimate_tokens(active_history)
        previous_summary_tokens = estimate_tokens(state.get("summary", ""))
        projected_tokens = int(non_history_tokens) + active_history_tokens

        if target_history_tokens is None:
            target_history_tokens = max(1, effective_input_budget - int(non_history_tokens))
            should_compact = projected_tokens > effective_input_budget
        else:
            target_history_tokens = max(1, int(target_history_tokens))
            should_compact = (
                active_history_tokens > target_history_tokens
                or projected_tokens > effective_input_budget
            )

        state["last_history_budget_tokens"] = target_history_tokens
        self.agent.session["context_state"] = state

        if not force and not should_compact:
            return {
                "compacted": False,
                "estimated_tokens": projected_tokens,
                "active_history_tokens": active_history_tokens,
                "non_history_tokens": int(non_history_tokens),
                "input_budget_tokens": effective_input_budget,
                "target_history_tokens": target_history_tokens,
                "first_kept_history_index": start,
            }

        keep_target = min(self.policy.keep_recent_tokens, target_history_tokens)
        cut, boundary_type, kept_tokens = self._find_cut_index(
            history,
            start,
            target_keep_tokens=max(1, keep_target),
        )
        if cut <= start:
            return {
                "compacted": False,
                "estimated_tokens": projected_tokens,
                "active_history_tokens": active_history_tokens,
                "non_history_tokens": int(non_history_tokens),
                "input_budget_tokens": effective_input_budget,
                "target_history_tokens": target_history_tokens,
                "first_kept_history_index": start,
                "reason": "no-safe-cut-point",
            }

        compacted_entries = history[start:cut]
        details = self._extract_details(compacted_entries)
        cumulative = state["cumulative_files"]
        read_files = _dedupe([*cumulative.get("read", []), *details["read_files"]])
        modified_files = _dedupe(
            [*cumulative.get("modified", []), *details["modified_files"]]
        )
        summary = self._render_summary(
            current_request=current_request,
            previous_summary=state.get("summary", ""),
            details=details,
            read_files=read_files,
            modified_files=modified_files,
        )
        compaction_id = "ctx_" + uuid4().hex[:8]
        record = {
            "compaction_id": compaction_id,
            "parent_compaction_id": state.get("active_compaction_id", ""),
            "created_at": now(),
            "summary": summary,
            "first_compacted_history_index": start,
            "first_kept_history_index": cut,
            "entries_summarized": len(compacted_entries),
            "tokens_before": projected_tokens,
            "active_history_tokens_before": active_history_tokens,
            "history_tokens_kept": kept_tokens,
            "target_history_tokens": target_history_tokens,
            "cut_boundary_type": boundary_type,
            "previous_summary_tokens": previous_summary_tokens,
            "details": {
                **details,
                "read_files": read_files,
                "modified_files": modified_files,
            },
        }
        state["active_compaction_id"] = compaction_id
        state["first_kept_history_index"] = cut
        state["summary"] = summary
        state["cumulative_files"] = {
            "read": read_files,
            "modified": modified_files,
        }
        state["next_compaction_index"] = int(state.get("next_compaction_index", 0)) + 1
        state["last_cut_boundary_type"] = boundary_type
        state["compactions"] = [*state.get("compactions", []), record][-MAX_COMPACTIONS:]
        self.agent.session["context_state"] = state
        self.agent.session_path = self.agent.session_store.save(self.agent.session)
        return {
            "compacted": True,
            "compaction_id": compaction_id,
            "entries_summarized": len(compacted_entries),
            "first_kept_history_index": cut,
            "estimated_tokens": projected_tokens,
            "active_history_tokens": active_history_tokens,
            "history_tokens_kept": kept_tokens,
            "non_history_tokens": int(non_history_tokens),
            "input_budget_tokens": effective_input_budget,
            "target_history_tokens": target_history_tokens,
            "cut_boundary_type": boundary_type,
            "read_files": read_files,
            "modified_files": modified_files,
        }

    def _estimated_prompt_tokens(self, current_request, active_history, previous_summary) -> int:
        # Kept for direct callers/tests. ContextManager V3 passes a more complete
        # non-history projection into `maybe_compact`.
        stable = {
            "prefix": getattr(self.agent, "prefix", ""),
            "memory": self.agent.memory_text() if hasattr(self.agent, "memory_text") else "",
            "summary": previous_summary,
            "history": active_history,
            "request": current_request,
        }
        return estimate_tokens(stable)

    def _valid_cut_boundaries(self, history, start) -> list[tuple[int, str]]:
        """Return atomic context boundaries in `(cut_index, type)` form.

        In V2 only a user-message boundary was valid. That made one autonomous
        run (`user -> tool -> tool -> ...`) impossible to compact. Pico history
        stores each completed tool action atomically with name, arguments,
        result, response_id and call_id, so a boundary *after* a tool record is a
        complete action boundary and is safe to summarize.
        """

        boundaries: dict[int, str] = {}
        for index in range(start, len(history)):
            item = history[index]
            role = str(item.get("role", ""))
            if role == "user" and index > start:
                boundaries[index] = "user-turn"
            if role == "tool" and index + 1 > start and index + 1 < len(history):
                # Keep at least one recent history entry. If the final action is
                # itself larger than the envelope, prompt-time compression may
                # summarize that one indivisible record, but older completed
                # actions are still persistently compacted.
                boundaries[index + 1] = "tool-action-complete"
        return sorted(boundaries.items())

    def _find_cut_index(self, history, start, target_keep_tokens=None) -> tuple[int, str, int]:
        if start >= len(history):
            return start, "", 0
        target = max(1, int(target_keep_tokens or self.policy.keep_recent_tokens))
        boundaries = self._valid_cut_boundaries(history, start)
        if not boundaries:
            return start, "", estimate_tokens(history[start:])

        # Prefer the boundary that preserves the largest recent suffix that still
        # fits the target. If none fits, use the latest boundary; this is the
        # emergency case where keeping a smaller recent suffix is safer than
        # falling back to lossy prompt-time truncation.
        fitting = []
        for cut, boundary_type in boundaries:
            kept = estimate_tokens(history[cut:])
            if kept <= target:
                fitting.append((kept, cut, boundary_type))
        if fitting:
            kept, cut, boundary_type = max(fitting, key=lambda item: (item[0], -item[1]))
            return cut, boundary_type, kept

        cut, boundary_type = boundaries[-1]
        return cut, boundary_type, estimate_tokens(history[cut:])

    def _extract_details(self, entries) -> dict[str, Any]:
        read_files = []
        modified_files = []
        validations = []
        completed = []
        blocked = []
        user_requests = []

        for item in entries:
            role = str(item.get("role", ""))
            if role == "user":
                text = clip(str(item.get("content", "")).strip(), 180)
                if text:
                    user_requests.append(text)
                continue
            if role == "tool":
                name = str(item.get("name", ""))
                args = dict(item.get("args", {}) or {})
                content = str(item.get("content", ""))
                path = str(args.get("path", "")).strip()
                if name == "read_file" and path:
                    read_files.append(path)
                    completed.append(f"Read {path}")
                elif name in {"write_file", "patch_file"} and path:
                    modified_files.append(path)
                    completed.append(f"{name} {path}")
                elif name == "run_shell":
                    command = str(args.get("command", "")).strip()
                    if command:
                        validations.append(command)
                        completed.append(f"Ran {command}")
                if content.startswith("error:") or "exit_code: 1" in content:
                    blocked.append(clip(f"{name}: {content}", 180))
                continue
            if role == "assistant":
                text = str(item.get("content", "")).strip()
                if text and not text.startswith("Runtime notice"):
                    completed.append(clip(text, 180))

        return {
            "user_requests": _dedupe(user_requests)[-4:],
            "completed": _dedupe(completed)[-12:],
            "blocked": _dedupe(blocked)[-6:],
            "validations": _dedupe(validations)[-8:],
            "read_files": _dedupe(read_files),
            "modified_files": _dedupe(modified_files),
        }

    def _render_summary(self, *, current_request, previous_summary, details, read_files, modified_files) -> str:
        memory_state = self.agent.memory.to_dict() if hasattr(self.agent, "memory") else {}
        records = memory_state.get("episodic_notes", [])
        decisions = [
            str(note.get("text", "")).strip()
            for note in records
            if note.get("kind") in {"decision", "preference"}
            and str(note.get("text", "")).strip()
        ][-6:]
        checkpoint = self.agent.current_checkpoint() if hasattr(self.agent, "current_checkpoint") else None
        next_step = ""
        if isinstance(checkpoint, dict):
            next_step = str(checkpoint.get("next_step", "")).strip()
            if not next_step:
                next_step = str(checkpoint.get("progress", {}).get("next_step", "")).strip()

        lines = [
            "Active context summary:",
            "",
            "## Goal",
            f"- {clip(current_request, 300)}",
            "",
            "## Constraints & Preferences",
        ]
        if decisions:
            lines.extend(f"- {clip(item, 180)}" for item in decisions)
        else:
            lines.append("- none recorded")

        lines.extend(["", "## Progress", "### Done"])
        if details["completed"]:
            lines.extend(f"- [x] {item}" for item in details["completed"])
        else:
            lines.append("- none")

        lines.extend(["", "### In Progress"])
        if next_step:
            lines.append(f"- {clip(next_step, 220)}")
        else:
            lines.append("- Continue from the recent transcript.")

        lines.extend(["", "### Blocked"])
        if details["blocked"]:
            lines.extend(f"- {item}" for item in details["blocked"])
        else:
            lines.append("- none")

        lines.extend(["", "## Key Decisions"])
        if decisions:
            lines.extend(f"- {clip(item, 180)}" for item in decisions)
        else:
            lines.append("- none recorded")

        lines.extend(["", "## Next Steps"])
        lines.append(f"1. {clip(next_step, 220)}" if next_step else "1. Continue from the recent transcript.")

        lines.extend(["", "## Critical Context"])
        if previous_summary:
            lines.append(f"- Previous summary retained: {clip(previous_summary, 360)}")
        if details["user_requests"]:
            lines.append("- Earlier user requests: " + " | ".join(details["user_requests"][-3:]))
        lines.append("- Files read: " + (", ".join(read_files) if read_files else "none"))
        lines.append("- Files modified: " + (", ".join(modified_files) if modified_files else "none"))
        lines.append(
            "- Validation commands: "
            + (", ".join(details["validations"]) if details["validations"] else "none")
        )
        return "\n".join(lines).strip()


def render_active_context(state) -> str:
    return str(normalize_context_state(state).get("summary", "")).strip()


def context_fingerprint(state) -> str:
    state = normalize_context_state(state)
    payload = {
        "schema_version": state["schema_version"],
        "active_compaction_id": state["active_compaction_id"],
        "first_kept_history_index": state["first_kept_history_index"],
        "summary": state["summary"],
    }
    import hashlib

    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _dedupe(items):
    result = []
    for item in items or []:
        value = str(item).strip()
        if value and value not in result:
            result.append(value)
    return result
