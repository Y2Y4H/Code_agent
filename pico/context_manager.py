"""Prompt assembly and unified context-budget planning.

Context Runtime V3 treats structured compaction as the primary mechanism for
history pressure. Prompt-time truncation is only a final fallback after the
persistent history view has been compacted as far as safe action boundaries
allow.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from . import context_state as contextlib
from .features import memory as memorylib

DEFAULT_SECTION_FLOORS_TOKENS = {
    "prefix": 512,
    "instructions": 128,
    "skill_catalog": 64,
    "active_skills": 256,
    "capability_context": 96,
    "task_context": 256,
    "memory": 128,
    "relevant_memory": 128,
    "history": 256,
}
# History is deliberately last. If history creates pressure, ContextManager first
# asks StructuredContextCompactor to persistently compact it. This order is only
# for the emergency fallback when the remaining prompt still does not fit.
DEFAULT_REDUCTION_ORDER = (
    "relevant_memory",
    "skill_catalog",
    "capability_context",
    "memory",
    "instructions",
    "task_context",
    "active_skills",
    "prefix",
    "history",
)
SECTION_ORDER = (
    "prefix",
    "instructions",
    "skill_catalog",
    "active_skills",
    "capability_context",
    "task_context",
    "memory",
    "relevant_memory",
    "history",
    "current_request",
)
CURRENT_REQUEST_SECTION = "current_request"
RELEVANT_MEMORY_LIMIT = 3
MAX_COMPACTION_PASSES = 3


def _clip_to_tokens(text, budget_tokens):
    text = str(text)
    budget_tokens = max(0, int(budget_tokens))
    if budget_tokens <= 0:
        return ""
    if contextlib.estimate_tokens(text) <= budget_tokens:
        return text
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        candidate = text[:mid]
        if contextlib.estimate_tokens(candidate) <= budget_tokens:
            low = mid
        else:
            high = mid - 1
    clipped = text[:low]
    if low < len(text) and low >= 3:
        clipped = clipped[:-3] + "..."
    return clipped


@dataclass
class SectionRender:
    raw: str
    budget_tokens: int | None
    rendered: str
    details: dict | None = None

    @property
    def raw_chars(self):
        return len(self.raw)

    @property
    def rendered_chars(self):
        return len(self.rendered)

    @property
    def raw_tokens(self):
        return contextlib.estimate_tokens(self.raw)

    @property
    def rendered_tokens(self):
        return contextlib.estimate_tokens(self.rendered)


class ContextManager:
    def __init__(
        self,
        agent,
        total_budget=None,
        section_budgets=None,
        section_floors=None,
        reduction_order=None,
    ):
        self.agent = agent
        policy = getattr(agent, "context_policy", contextlib.CompactionPolicy())
        self.total_budget = int(
            total_budget
            if total_budget is not None
            else getattr(policy, "input_budget_tokens", policy.trigger_tokens)
        )
        # Optional per-section values are token caps. Defaults are uncapped; the
        # global input budget and fallback floors decide how much each section may
        # consume. This avoids silently truncating tool contracts in normal runs.
        self.section_budgets = {
            str(key): max(0, int(value)) for key, value in (section_budgets or {}).items()
        }
        self.section_floors = dict(DEFAULT_SECTION_FLOORS_TOKENS)
        if section_floors:
            self.section_floors.update(
                {str(key): max(0, int(value)) for key, value in section_floors.items()}
            )
        self.reduction_order = tuple(reduction_order or DEFAULT_REDUCTION_ORDER)

    def build(self, user_message):
        user_message = str(user_message)
        features = self._feature_state()
        recent_files = self._recent_files()
        instruction_selection, instruction_text = self._instruction_text(
            user_message, recent_files
        )
        selected_notes = self._select_memory(
            user_message, recent_files, features
        )

        # Build non-history sections first. They determine the actual token
        # envelope left for transcript history.
        section_texts = self._collect_section_texts(
            user_message,
            instruction_text,
            features,
        )
        budgets, pre_reductions = self._initial_non_history_budgets(section_texts)
        if features["context_reduction"]:
            budgets = self._make_room_for_history(
                section_texts,
                selected_notes,
                budgets,
                pre_reductions,
            )

        compaction_metadata = {"compacted": False}
        # Re-plan after compaction because the active summary itself changes the
        # task_context token cost. Usually one pass is enough; the bounded loop
        # makes the invariant explicit without allowing runaway compaction.
        for _ in range(MAX_COMPACTION_PASSES):
            non_history_tokens = self._non_history_tokens(
                section_texts,
                selected_notes,
                budgets,
            )
            history_budget = max(
                1,
                self.total_budget - non_history_tokens,
            )
            configured_history = self.section_budgets.get("history")
            if configured_history is not None:
                history_budget = min(history_budget, int(configured_history))
            budgets["history"] = history_budget
            result = self._compact_history(
                user_message,
                history_budget=history_budget,
                non_history_tokens=non_history_tokens,
                enabled=features["context_compaction"],
            )
            compaction_metadata = self._merge_compaction_metadata(
                compaction_metadata, result
            )
            if not result.get("compacted"):
                break
            section_texts = self._collect_section_texts(
                user_message,
                instruction_text,
                features,
            )
            budgets, _ = self._initial_non_history_budgets(section_texts)
            if features["context_reduction"]:
                budgets = self._make_room_for_history(
                    section_texts,
                    selected_notes,
                    budgets,
                    pre_reductions,
                )

        rendered = self._render_sections(
            section_texts,
            budgets,
            selected_notes=selected_notes,
            user_message=user_message,
        )
        prompt = self._assemble_prompt(rendered)
        fallback_reductions = []

        if features["context_reduction"]:
            prompt, rendered, budgets, fallback_reductions = self._fallback_reduce(
                prompt,
                rendered,
                section_texts,
                selected_notes,
                budgets,
                user_message,
            )

        reduction_log = [*pre_reductions, *fallback_reductions]
        metadata = self._metadata(
            prompt=prompt,
            rendered=rendered,
            budgets=budgets,
            reduction_log=reduction_log,
            selected_notes=selected_notes,
            user_message=user_message,
            section_texts=section_texts,
            compaction_metadata=compaction_metadata,
            instruction_selection=instruction_selection,
        )
        return prompt, metadata

    def _feature_state(self):
        memory_enabled = True
        relevant_memory_enabled = True
        context_reduction_enabled = True
        if hasattr(self.agent, "feature_enabled"):
            memory_enabled = self.agent.feature_enabled("memory")
            relevant_memory_enabled = self.agent.feature_enabled("relevant_memory")
            context_reduction_enabled = self.agent.feature_enabled("context_reduction")
        return {
            "memory": memory_enabled,
            "relevant_memory": relevant_memory_enabled,
            "skills": (
                self.agent.feature_enabled("skills")
                if hasattr(self.agent, "feature_enabled")
                else True
            ),
            "mcp": (
                self.agent.feature_enabled("mcp")
                if hasattr(self.agent, "feature_enabled")
                else True
            ),
            "context_reduction": context_reduction_enabled,
            "context_compaction": (
                self.agent.feature_enabled("context_compaction")
                if hasattr(self.agent, "feature_enabled")
                else True
            ),
        }

    def _recent_files(self):
        if not hasattr(self.agent, "memory"):
            return []
        return list(
            self.agent.memory.to_dict().get("working", {}).get("recent_files", [])
        )

    def _instruction_text(self, user_message, recent_files):
        selection = None
        text = "Project instructions:\n- disabled"
        enabled = (
            hasattr(self.agent, "feature_enabled")
            and self.agent.feature_enabled("project_instructions")
            and hasattr(self.agent, "instruction_loader")
        )
        if enabled:
            selection = self.agent.instruction_loader.select(
                query=user_message,
                recent_files=recent_files,
            )
            # The instruction loader's argument is a character limit for legacy
            # compatibility. Give it enough room; ContextManager owns final token
            # budgeting now.
            text = selection.render(20000)
        return selection, text

    def _select_memory(self, user_message, recent_files, features):
        if not (
            features["memory"]
            and features["relevant_memory"]
            and hasattr(self.agent, "memory")
            and hasattr(self.agent.memory, "retrieval_candidates")
        ):
            return []
        return self.agent.memory.retrieval_candidates(
            user_message,
            limit=RELEVANT_MEMORY_LIMIT,
            context_paths=recent_files,
        )

    def _collect_section_texts(self, user_message, instruction_text, features):
        checkpoint_text = ""
        if hasattr(self.agent, "render_checkpoint_text"):
            checkpoint_text = str(self.agent.render_checkpoint_text() or "").strip()
        active_context = ""
        if hasattr(self.agent, "active_context_summary"):
            active_context = str(self.agent.active_context_summary() or "").strip()
        task_context_parts = [
            part for part in (active_context, checkpoint_text) if part
        ]
        capability_runtime = getattr(self.agent, "capability_runtime", None)
        skill_catalog = ""
        active_skills = ""
        capability_context = ""
        if capability_runtime is not None and features.get("skills", True):
            skill_catalog = capability_runtime.skill_catalog_text()
            active_skills = capability_runtime.active_skills_text()
        if capability_runtime is not None and features.get("mcp", True):
            capability_context = capability_runtime.capability_context_text()
        return {
            "prefix": str(getattr(self.agent, "prefix", "")),
            "instructions": instruction_text,
            "skill_catalog": skill_catalog,
            "active_skills": active_skills,
            "capability_context": capability_context,
            "task_context": "\n\n".join(task_context_parts)
            or "Task context:\n- none",
            "memory": "Memory:\n- disabled"
            if not features["memory"]
            else str(self.agent.memory_text()),
            "history": "",
            CURRENT_REQUEST_SECTION: f"Current user request:\n{user_message}",
        }

    def _initial_non_history_budgets(self, section_texts):
        budgets = {}
        reductions = []
        for section in SECTION_ORDER:
            if section in {"history", CURRENT_REQUEST_SECTION, "relevant_memory"}:
                continue
            raw_tokens = contextlib.estimate_tokens(section_texts[section])
            configured = self.section_budgets.get(section)
            budget = raw_tokens if configured is None else min(raw_tokens, configured)
            budgets[section] = max(0, int(budget))
        relevant_raw = self._relevant_memory_raw([])
        # Actual selected-note size is applied in _make_room_for_history.
        budgets["relevant_memory"] = self.section_budgets.get(
            "relevant_memory", max(1, contextlib.estimate_tokens(relevant_raw))
        )
        return budgets, reductions

    def _effective_floor(self, section, current):
        # Keep defaults meaningful for real 32k contexts while allowing tiny
        # synthetic test budgets to shrink proportionally.
        scaled = max(1, self.total_budget // 8)
        return min(
            max(0, int(current)),
            max(0, int(self.section_floors.get(section, 0))),
            scaled,
        )

    def _make_room_for_history(self, section_texts, selected_notes, budgets, log):
        budgets = dict(budgets)
        relevant_raw = self._relevant_memory_raw(selected_notes)
        raw_relevant_tokens = contextlib.estimate_tokens(relevant_raw)
        configured = self.section_budgets.get("relevant_memory")
        budgets["relevant_memory"] = (
            raw_relevant_tokens
            if configured is None
            else min(raw_relevant_tokens, configured)
        )

        min_history = min(
            self.section_floors.get("history", 0),
            max(1, self.total_budget // 4),
        )
        while True:
            non_history = self._non_history_tokens(
                section_texts, selected_notes, budgets
            )
            if non_history + min_history <= self.total_budget:
                return budgets
            overflow = non_history + min_history - self.total_budget
            reduced = False
            for section in self.reduction_order:
                if section == "history":
                    continue
                current = int(budgets.get(section, 0))
                floor = self._effective_floor(section, current)
                if current <= floor:
                    continue
                new_budget = max(floor, current - overflow)
                if new_budget >= current:
                    continue
                budgets[section] = new_budget
                log.append(
                    {
                        "phase": "base-pressure",
                        "section": section,
                        "before_tokens": current,
                        "after_tokens": new_budget,
                        "overflow_tokens": overflow,
                    }
                )
                reduced = True
                break
            if not reduced:
                return budgets

    def _non_history_tokens(self, section_texts, selected_notes, budgets):
        rendered = []
        for section in SECTION_ORDER:
            if section == "history":
                continue
            if section == CURRENT_REQUEST_SECTION:
                text = section_texts[section]
            elif section == "relevant_memory":
                text = self._render_relevant_memory(
                    selected_notes, budgets.get(section, 0)
                ).rendered
            else:
                text = _clip_to_tokens(
                    section_texts[section], budgets.get(section, 0)
                )
            if str(text).strip():
                rendered.append(text)
        return contextlib.estimate_tokens("\n\n".join(rendered))

    def _compact_history(
        self,
        user_message,
        *,
        history_budget,
        non_history_tokens,
        enabled,
    ):
        if not enabled or not hasattr(self.agent, "compact_context_if_needed"):
            return {
                "compacted": False,
                "reason": "context-reduction-disabled",
                "target_history_tokens": history_budget,
            }
        return self.agent.compact_context_if_needed(
            user_message,
            target_history_tokens=history_budget,
            non_history_tokens=non_history_tokens,
            input_budget_tokens=self.total_budget,
        )

    @staticmethod
    def _merge_compaction_metadata(previous, current):
        current = dict(current or {})
        previous = dict(previous or {})
        if not previous.get("compacted"):
            return current
        if not current.get("compacted"):
            return previous
        return {
            **current,
            "compacted": True,
            "passes": int(previous.get("passes", 1)) + 1,
            "entries_summarized": int(previous.get("entries_summarized", 0))
            + int(current.get("entries_summarized", 0)),
        }

    def _render_sections(self, section_texts, budgets, selected_notes, user_message):
        rendered = {}
        for section in SECTION_ORDER:
            if section == CURRENT_REQUEST_SECTION:
                raw = section_texts[section]
                rendered[section] = SectionRender(raw, None, raw, {})
            elif section == "relevant_memory":
                rendered[section] = self._render_relevant_memory(
                    selected_notes, int(budgets.get(section, 0))
                )
            elif section == "history":
                rendered[section] = self._render_history_section(
                    int(budgets.get(section, 0)),
                    current_request=user_message,
                )
            else:
                raw = section_texts[section]
                budget = int(budgets.get(section, contextlib.estimate_tokens(raw)))
                rendered[section] = SectionRender(
                    raw=raw,
                    budget_tokens=budget,
                    rendered=_clip_to_tokens(raw, budget),
                    details={},
                )
        return rendered

    def _relevant_memory_raw(self, selected_notes):
        lines = ["Relevant memory:"]
        if not selected_notes:
            lines.append("- none")
        else:
            lines.extend(
                memorylib.render_retrieved_memory_note(note)
                for note in selected_notes
            )
        return "\n".join(lines)

    def _render_relevant_memory(self, selected_notes, budget_tokens):
        raw = self._relevant_memory_raw(selected_notes)
        if not selected_notes:
            return SectionRender(
                raw=raw,
                budget_tokens=budget_tokens,
                rendered=_clip_to_tokens(raw, budget_tokens),
                details={
                    "selected_notes": [],
                    "rendered_notes": [],
                    "selected_count": 0,
                    "rendered_count": 0,
                    "note_budget_tokens": 0,
                },
            )

        header = "Relevant memory:"
        available = max(
            1,
            budget_tokens - contextlib.estimate_tokens(header),
        )
        per_note = max(1, available // len(selected_notes))
        rendered_notes = []
        for note in selected_notes:
            full_line = memorylib.render_retrieved_memory_note(note)
            rendered_notes.append(_clip_to_tokens(full_line, per_note))
        rendered = "\n".join([header, *rendered_notes])
        while (
            contextlib.estimate_tokens(rendered) > budget_tokens
            and per_note > 1
        ):
            per_note -= 1
            rendered_notes = [
                _clip_to_tokens(
                    memorylib.render_retrieved_memory_note(note), per_note
                )
                for note in selected_notes
            ]
            rendered = "\n".join([header, *rendered_notes])
        return SectionRender(
            raw=raw,
            budget_tokens=budget_tokens,
            rendered=_clip_to_tokens(rendered, budget_tokens),
            details={
                "selected_notes": [note["text"] for note in selected_notes],
                "rendered_notes": rendered_notes,
                "selected_count": len(selected_notes),
                "rendered_count": len(rendered_notes),
                "note_budget_tokens": per_note,
            },
        )

    def _active_history(self, current_request):
        history = list(getattr(self.agent, "session", {}).get("history", []))
        first_kept = self._first_kept_history_index(history)
        active = history[first_kept:]
        # AgentLoop records the current user request before prompt construction.
        # The dedicated current_request section is the canonical copy, so remove
        # only the matching active user record to avoid paying for it twice.
        if (
            active
            and str(active[0].get("role", "")) == "user"
            and first_kept == len(history) - len(active)
        ):
            # Only remove when this is the same run's request. For multi-turn
            # history a later user message must remain part of the transcript.
            for index in range(len(active) - 1, -1, -1):
                item = active[index]
                if str(item.get("role", "")) == "user":
                    if str(item.get("content", "")) == str(current_request):
                        active = active[:index] + active[index + 1 :]
                    break
        return history, first_kept, active

    def _render_history_section(self, budget_tokens, current_request):
        history, first_kept, active = self._active_history(current_request)
        raw = self._raw_history_text(active)
        raw_tokens = contextlib.estimate_tokens(raw)
        if not active:
            rendered = "Transcript:\n- empty"
            return SectionRender(
                raw,
                budget_tokens,
                rendered,
                {
                    "render_mode": "empty",
                    "rendered_entries": [],
                    "older_entries_count": 0,
                    "collapsed_duplicate_reads": 0,
                    "reused_file_summary_count": 0,
                    "summarized_tool_count": 0,
                    "first_kept_history_index": first_kept,
                },
            )

        # No prompt-time history loss when persistent compaction has already made
        # the active transcript fit its envelope.
        if raw_tokens <= budget_tokens:
            return SectionRender(
                raw,
                budget_tokens,
                raw,
                {
                    "render_mode": "lossless",
                    "rendered_entries": [],
                    "older_entries_count": 0,
                    "collapsed_duplicate_reads": 0,
                    "reused_file_summary_count": 0,
                    "summarized_tool_count": 0,
                    "first_kept_history_index": first_kept,
                },
            )

        # Emergency fallback: this should mostly be reached for malformed legacy
        # histories with no safe cut boundary or unusually huge single records.
        recent_window = 6
        recent_start = max(0, len(active) - recent_window)
        history_entries, history_details = self._compressed_history_entries(
            active, recent_start
        )
        rendered_entries = []
        for entry in reversed(history_entries):
            lines = list(entry.get("lines", []))
            candidate = "\n".join(["Transcript:", *lines, *rendered_entries])
            if contextlib.estimate_tokens(candidate) <= budget_tokens:
                rendered_entries = lines + rendered_entries
                continue
            if entry.get("recent"):
                available = max(
                    1,
                    budget_tokens
                    - contextlib.estimate_tokens(
                        "\n".join(["Transcript:", *rendered_entries])
                    ),
                )
                clipped = [_clip_to_tokens(line, available) for line in lines]
                candidate = "\n".join(
                    ["Transcript:", *clipped, *rendered_entries]
                )
                if contextlib.estimate_tokens(candidate) <= budget_tokens:
                    rendered_entries = clipped + rendered_entries
        rendered = "\n".join(["Transcript:", *rendered_entries])
        return SectionRender(
            raw,
            budget_tokens,
            _clip_to_tokens(rendered, budget_tokens),
            {
                "render_mode": "fallback-compressed",
                "recent_window": recent_window,
                "recent_start": recent_start,
                "rendered_entries": rendered_entries,
                **history_details,
                "first_kept_history_index": first_kept,
            },
        )

    def _first_kept_history_index(self, history):
        state = getattr(self.agent, "session", {}).get("context_state", {})
        try:
            return min(
                len(history),
                max(0, int(state.get("first_kept_history_index", 0))),
            )
        except Exception:
            return 0

    def _compressed_history_entries(self, history, recent_start):
        entries = []
        seen_older_reads = set()
        details = {
            "older_entries_count": 0,
            "collapsed_duplicate_reads": 0,
            "reused_file_summary_count": 0,
            "summarized_tool_count": 0,
        }
        for index, item in enumerate(history):
            recent = index >= recent_start
            if recent:
                entries.append(
                    {
                        "recent": True,
                        "lines": self._render_history_item(item, 225),
                    }
                )
                continue
            if item.get("role") == "tool" and item.get("name") == "read_file":
                path = str(item.get("args", {}).get("path", "")).strip()
                if path in seen_older_reads:
                    details["collapsed_duplicate_reads"] += 1
                    continue
                seen_older_reads.add(path)
                summary = self._reusable_file_summary(path)
                if summary:
                    entries.append(
                        {"recent": False, "lines": [f"{path} -> {summary}"]}
                    )
                    details["older_entries_count"] += 1
                    details["reused_file_summary_count"] += 1
                    continue
            if item.get("role") == "tool":
                entries.append(
                    {
                        "recent": False,
                        "lines": [self._summarize_old_tool_item(item)],
                    }
                )
                details["older_entries_count"] += 1
                details["summarized_tool_count"] += 1
                continue
            entries.append(
                {
                    "recent": False,
                    "lines": self._render_history_item(item, 32),
                }
            )
        return entries, details

    def _reusable_file_summary(self, path):
        memory = getattr(self.agent, "memory", None)
        if memory is None or not hasattr(memory, "to_dict"):
            return ""
        summary = memory.to_dict().get("file_summaries", {}).get(str(path), {})
        return str(summary.get("summary", "")).strip() if summary else ""

    def _summarize_old_tool_item(self, item):
        if item.get("name") == "run_shell":
            command = str(item.get("args", {}).get("command", "")).strip() or "shell"
            lines = [
                line.strip()
                for line in str(item.get("content", "")).splitlines()
                if line.strip()
            ]
            summary = " | ".join(lines[:3]) if lines else "(empty)"
            return f"{command} -> {summary}"
        return self._render_history_item(item, 32)[0]

    def _raw_history_text(self, history):
        if not history:
            return "Transcript:\n- empty"
        lines = []
        for item in history:
            if item.get("role") == "tool":
                lines.append(
                    f"[tool:{item.get('name', '')}] "
                    + json.dumps(item.get("args", {}), sort_keys=True)
                )
                lines.append(str(item.get("content", "")))
            else:
                lines.append(
                    f"[{item.get('role', '')}] {item.get('content', '')}"
                )
        return "\n".join(["Transcript:", *lines])

    def _render_history_item(self, item, line_limit_tokens):
        if item.get("role") == "tool":
            prefix = (
                f"[tool:{item.get('name', '')}] "
                + json.dumps(item.get("args", {}), sort_keys=True)
            )
            content = _clip_to_tokens(
                item.get("content", ""), max(1, line_limit_tokens)
            )
            return [prefix, content]
        return [
            f"[{item.get('role', '')}] "
            + _clip_to_tokens(item.get("content", ""), line_limit_tokens)
        ]

    def _fallback_reduce(
        self,
        prompt,
        rendered,
        section_texts,
        selected_notes,
        budgets,
        user_message,
    ):
        budgets = dict(budgets)
        log = []
        while contextlib.estimate_tokens(prompt) > self.total_budget:
            overflow = contextlib.estimate_tokens(prompt) - self.total_budget
            reduced = False
            for section in self.reduction_order:
                current = int(budgets.get(section, 0))
                floor = self._effective_floor(section, current)
                if current <= floor:
                    continue
                new_budget = max(floor, current - overflow)
                if new_budget >= current:
                    continue
                budgets[section] = new_budget
                log.append(
                    {
                        "phase": "fallback",
                        "section": section,
                        "before_tokens": current,
                        "after_tokens": new_budget,
                        "overflow_tokens": overflow,
                    }
                )
                rendered = self._render_sections(
                    section_texts,
                    budgets,
                    selected_notes,
                    user_message,
                )
                prompt = self._assemble_prompt(rendered)
                reduced = True
                break
            if not reduced:
                break
        return prompt, rendered, budgets, log

    def _assemble_prompt(self, rendered):
        parts = [rendered[section].rendered for section in SECTION_ORDER]
        return "\n\n".join(
            part for part in parts if str(part).strip()
        ).strip()

    def _metadata(
        self,
        prompt,
        rendered,
        budgets,
        reduction_log,
        selected_notes,
        user_message,
        section_texts,
        compaction_metadata=None,
        instruction_selection=None,
    ):
        section_metadata = {}
        for section in SECTION_ORDER:
            item = rendered[section]
            section_metadata[section] = {
                "raw_chars": item.raw_chars,
                "rendered_chars": item.rendered_chars,
                "raw_tokens": item.raw_tokens,
                "rendered_tokens": item.rendered_tokens,
                "budget_tokens": item.budget_tokens,
                # Compatibility alias for older trace consumers. It is no longer
                # used for budget decisions in Context Runtime V3.
                "budget_chars": (
                    None
                    if item.budget_tokens is None
                    else int(item.budget_tokens) * contextlib.DEFAULT_CHARS_PER_TOKEN
                ),
            }
        scores = [note.get("retrieval_score", {}) for note in selected_notes]
        return {
            "prompt_chars": len(prompt),
            "prompt_tokens": contextlib.estimate_tokens(prompt),
            "prompt_budget_tokens": self.total_budget,
            "prompt_budget_chars": None,
            "prompt_over_budget": contextlib.estimate_tokens(prompt) > self.total_budget,
            "budget_unit": "estimated_tokens",
            "section_order": list(SECTION_ORDER),
            "section_budgets": {
                section: (
                    None
                    if section == CURRENT_REQUEST_SECTION
                    else int(budgets.get(section, 0))
                )
                for section in SECTION_ORDER
            },
            "sections": section_metadata,
            "budget_reductions": reduction_log,
            "reduction_order": list(self.reduction_order),
            "context_compaction": dict(compaction_metadata or {}),
            "instructions": {
                "selected_count": len(
                    getattr(instruction_selection, "documents", ()) or ()
                ),
                "selected_paths": [
                    document.path
                    for document in (
                        getattr(instruction_selection, "documents", ()) or ()
                    )
                ],
                "candidate_paths": list(
                    getattr(instruction_selection, "candidate_paths", ()) or ()
                ),
                "signature": getattr(instruction_selection, "signature", ""),
            },
            "relevant_memory": {
                "limit": RELEVANT_MEMORY_LIMIT,
                "selected_count": len(selected_notes),
                "selected_notes": [note["text"] for note in selected_notes],
                "selected_sources": [
                    str(note.get("source", "")).strip() for note in selected_notes
                ],
                "selected_kinds": [
                    str(note.get("kind", "episodic")).strip() or "episodic"
                    for note in selected_notes
                ],
                "selected_scopes": [
                    str(note.get("scope", "session")).strip() or "session"
                    for note in selected_notes
                ],
                "selected_scores": scores,
                "selected_durable_count": sum(
                    1
                    for note in selected_notes
                    if (str(note.get("kind", "episodic")).strip() or "episodic")
                    == "durable"
                ),
                "raw_chars": rendered["relevant_memory"].raw_chars,
                "rendered_chars": rendered["relevant_memory"].rendered_chars,
                "raw_tokens": rendered["relevant_memory"].raw_tokens,
                "rendered_tokens": rendered["relevant_memory"].rendered_tokens,
                "rendered_notes": list(
                    rendered["relevant_memory"].details.get("rendered_notes", [])
                ),
                "rendered_count": int(
                    rendered["relevant_memory"].details.get("rendered_count", 0)
                ),
            },
            "capabilities": (
                self.agent.capability_runtime.snapshot()
                if hasattr(self.agent, "capability_runtime")
                else {}
            ),
            "history": {
                "raw_chars": rendered["history"].raw_chars,
                "rendered_chars": rendered["history"].rendered_chars,
                "raw_tokens": rendered["history"].raw_tokens,
                "rendered_tokens": rendered["history"].rendered_tokens,
                "budget_tokens": rendered["history"].budget_tokens,
                "render_mode": rendered["history"].details.get(
                    "render_mode", ""
                ),
                "older_entries_count": int(
                    rendered["history"].details.get("older_entries_count", 0)
                ),
                "collapsed_duplicate_reads": int(
                    rendered["history"].details.get(
                        "collapsed_duplicate_reads", 0
                    )
                ),
                "reused_file_summary_count": int(
                    rendered["history"].details.get(
                        "reused_file_summary_count", 0
                    )
                ),
                "summarized_tool_count": int(
                    rendered["history"].details.get("summarized_tool_count", 0)
                ),
                "first_kept_history_index": int(
                    rendered["history"].details.get(
                        "first_kept_history_index", 0
                    )
                ),
            },
            "current_request": {
                "text": user_message,
                "raw_chars": len(user_message),
                "rendered_chars": len(user_message),
                "raw_tokens": contextlib.estimate_tokens(user_message),
                "section_tokens": rendered[CURRENT_REQUEST_SECTION].rendered_tokens,
            },
        }
