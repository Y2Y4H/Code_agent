"""Agent control loop extracted from the runtime facade."""

import time

from .checkpoint import (
    CHECKPOINT_CAPABILITY_MISMATCH_STATUS,
    CHECKPOINT_NONE_STATUS,
    CHECKPOINT_PARTIAL_STALE_STATUS,
    CHECKPOINT_WORKSPACE_MISMATCH_STATUS,
)
from .task_state import TaskState
from .decisions import FinalDecision, RetryDecision, ToolDecision, retry_notice
from .model_types import ModelRequest, ModelResponse
from .providers.accumulator import IncompleteModelResponseError, ModelStreamError
from .tool_journal import ToolCallJournal
from .workspace import clip, now


class AgentLoop:
    def __init__(self, agent):
        self.agent = agent

    def run(self, user_message):
        agent = self.agent
        run_started_at = time.monotonic()
        agent.memory.set_task_summary(user_message)
        agent.record({"role": "user", "content": user_message, "created_at": now()})

        task_state = TaskState.create(run_id=agent.new_run_id(), task_id=agent.new_task_id(), user_request=user_message)
        task_state.resume_status = agent.resume_state.get("status", CHECKPOINT_NONE_STATUS)
        agent.current_task_state = task_state
        agent.current_run_dir = agent.run_store.start_run(task_state)
        agent.tool_call_journal = ToolCallJournal(agent.current_run_dir / "tool_calls.jsonl")
        agent.emit_trace(
            task_state,
            "run_started",
            {
                "task_id": task_state.task_id,
                "user_request": clip(user_message, 300),
            },
        )

        tool_steps = 0
        attempts = 0
        max_attempts = max(agent.max_steps * 3, agent.max_steps + 4)

        # 这是 agent 的主循环，可以按“感知 -> 决策 -> 行动 -> 记录”来理解：
        # 1. 感知：重新组 prompt，把当前状态整理给模型看
        # 2. 决策：让模型返回一个工具调用，或一个最终答案
        # 3. 行动：如果是工具调用，就执行工具
        # 4. 记录：把结果写回 history / task_state / trace / memory
        # 然后进入下一轮，直到停机条件满足
        while tool_steps < agent.max_steps and attempts < max_attempts:
            attempts += 1
            task_state.record_attempt()
            agent.run_store.write_task_state(task_state)
            prompt_started_at = time.monotonic()
            prompt, prompt_metadata = agent._build_prompt_and_metadata(user_message)
            agent.emit_trace(
                task_state,
                "prompt_built",
                {
                    "prompt_metadata": prompt_metadata,
                    "duration_ms": int((time.monotonic() - prompt_started_at) * 1000),
                },
            )
            if prompt_metadata.get("resume_status") == CHECKPOINT_PARTIAL_STALE_STATUS:
                checkpoint = agent.create_checkpoint(task_state, user_message, trigger="freshness_mismatch")
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "checkpoint_created",
                    {
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "trigger": "freshness_mismatch",
                    },
                )
            elif prompt_metadata.get("resume_status") == CHECKPOINT_WORKSPACE_MISMATCH_STATUS:
                agent.emit_trace(
                    task_state,
                    "runtime_identity_mismatch",
                    {
                        "fields": list(prompt_metadata.get("runtime_identity_mismatch_fields", [])),
                    },
                )
                checkpoint = agent.create_checkpoint(task_state, user_message, trigger="workspace_mismatch")
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "checkpoint_created",
                    {
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "trigger": "workspace_mismatch",
                    },
                )
            elif prompt_metadata.get("resume_status") == CHECKPOINT_CAPABILITY_MISMATCH_STATUS:
                agent.emit_trace(
                    task_state,
                    "capability_mismatch",
                    {
                        "mismatches": list(prompt_metadata.get("capability_mismatches", [])),
                    },
                )
                checkpoint = agent.create_checkpoint(
                    task_state, user_message, trigger="capability_mismatch"
                )
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "checkpoint_created",
                    {
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "trigger": "capability_mismatch",
                    },
                )
            compaction = dict(prompt_metadata.get("context_compaction", {}) or {})
            if compaction.get("compacted"):
                agent.emit_trace(
                    task_state,
                    "context_compacted",
                    compaction,
                )
                checkpoint = agent.create_checkpoint(
                    task_state,
                    user_message,
                    trigger="context_compaction",
                )
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "checkpoint_created",
                    {
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "trigger": "context_compaction",
                    },
                )
            if prompt_metadata.get("budget_reductions"):
                checkpoint = agent.create_checkpoint(task_state, user_message, trigger="context_reduction")
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "checkpoint_created",
                    {
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "trigger": "context_reduction",
                    },
                )
            agent.emit_trace(
                task_state,
                "model_requested",
                {
                    "attempts": task_state.attempts,
                    "tool_steps": task_state.tool_steps,
                    "prompt_cache_key": prompt_metadata.get("prompt_cache_key"),
                },
            )
            prompt_cache_key = None
            prompt_cache_retention = None
            if getattr(agent.model_client, "supports_prompt_cache", False):
                # 只有后端明确支持时，才把稳定前缀的 hash 作为 cache key 发出去。
                prompt_cache_key = prompt_metadata.get("prompt_cache_key")
                prompt_cache_retention = "in_memory"
            model_started_at = time.monotonic()
            native_tools = bool(getattr(agent.model_client, "supports_native_tools", False))
            request = ModelRequest(
                prompt=prompt,
                max_new_tokens=agent.max_new_tokens,
                prompt_cache_key=prompt_cache_key,
                prompt_cache_retention=prompt_cache_retention,
                tool_protocol="native" if native_tools else "text",
                tools=tuple(agent.tools.values()) if native_tools else (),
            )
            if hasattr(agent.model_client, "complete_response"):
                def on_model_event(event):
                    payload = {"event_type": type(event).__name__}
                    if hasattr(event, "delta"):
                        payload["delta_chars"] = len(str(event.delta))
                    agent.emit_trace(task_state, "model_event", payload)
                try:
                    response = agent.model_client.complete_response(request, on_event=on_model_event)
                except TypeError as exc:
                    if "on_event" not in str(exc):
                        raise
                    response = agent.model_client.complete_response(request)
                except (IncompleteModelResponseError, ModelStreamError) as exc:
                    decision = RetryDecision(
                        code="incomplete_model_response",
                        message=f"Runtime notice [incomplete_model_response]: {exc}. Retry the response from the beginning.",
                    )
                    agent.emit_trace(
                        task_state,
                        "model_stream_failed",
                        {"error": str(exc), "duration_ms": int((time.monotonic() - model_started_at) * 1000)},
                    )
                    agent.record({"role": "assistant", "content": decision.message, "created_at": now()})
                    agent.run_store.write_task_state(task_state)
                    continue
            else:
                raw = agent.model_client.complete(
                    prompt,
                    agent.max_new_tokens,
                    prompt_cache_key=prompt_cache_key,
                    prompt_cache_retention=prompt_cache_retention,
                )
                response = ModelResponse.from_text(
                    raw,
                    metadata=dict(getattr(agent.model_client, "last_completion_metadata", {}) or {}),
                )
            completion_metadata = response.completion_metadata()
            if completion_metadata:
                prompt_metadata.update(completion_metadata)
            agent.last_completion_metadata = completion_metadata
            agent.last_prompt_metadata = prompt_metadata
            decision = agent.decision_parser.parse(response)
            agent.emit_trace(
                task_state,
                "model_parsed",
                {
                    "kind": decision.kind,
                    "decision_type": type(decision).__name__,
                    "completion_metadata": completion_metadata,
                    "duration_ms": int((time.monotonic() - model_started_at) * 1000),
                },
            )

            if isinstance(decision, ToolDecision):
                tool_steps += 1
                name = decision.name
                args = decision.arguments
                task_state.record_tool(name)
                tool_started_at = time.monotonic()
                tool_result = agent.execute_tool(
                    name,
                    args,
                    call_id=decision.call_id or None,
                    response_id=response.response_id,
                )
                result = tool_result.content
                agent.record(
                    {
                        "role": "tool",
                        "name": name,
                        "args": args,
                        "content": result,
                        "call_id": decision.call_id,
                        "response_id": response.response_id,
                        "created_at": now(),
                    }
                )
                if hasattr(agent, "after_tool_recorded"):
                    agent.after_tool_recorded(name, args, result, dict(tool_result.metadata or {}))
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "tool_executed",
                    {
                        "name": name,
                        "args": args,
                        "result": clip(result, 500),
                        "call_id": decision.call_id,
                        "response_id": response.response_id,
                        "duration_ms": int((time.monotonic() - tool_started_at) * 1000),
                        **dict(tool_result.metadata or {}),
                    },
                )
                checkpoint = agent.create_checkpoint(task_state, user_message, trigger="tool_executed")
                agent.run_store.write_task_state(task_state)
                agent.emit_trace(
                    task_state,
                    "checkpoint_created",
                    {
                        "checkpoint_id": checkpoint["checkpoint_id"],
                        "trigger": "tool_executed",
                    },
                )
                continue

            if isinstance(decision, RetryDecision):
                agent.record({"role": "assistant", "content": decision.message, "created_at": now()})
                agent.run_store.write_task_state(task_state)
                continue

            if not isinstance(decision, FinalDecision):
                raise RuntimeError(f"unsupported agent decision: {type(decision).__name__}")
            final = decision.text.strip()
            if agent.feature_enabled("verification_guard") and not task_state.verification_is_current():
                paths = ", ".join(task_state.last_mutation_paths) or "(unknown paths)"
                reason = (
                    "latest workspace mutation has no newer successful verification "
                    f"(last_mutation_seq={task_state.last_mutation_seq}, "
                    f"verified_mutation_seq={task_state.verified_mutation_seq}, paths={paths})"
                )
                blocked = retry_notice("final_blocked", reason)
                task_state.block_final(reason)
                agent.record({"role": "assistant", "content": blocked.message, "created_at": now()})
                agent.emit_trace(
                    task_state,
                    "final_blocked",
                    {
                        "reason": reason,
                        "last_mutation_seq": task_state.last_mutation_seq,
                        "last_mutation_paths": list(task_state.last_mutation_paths),
                        "last_verification_seq": task_state.last_verification_seq,
                        "last_verification_command": task_state.last_verification_command,
                        "last_verification_exit_code": task_state.last_verification_exit_code,
                        "verified_mutation_seq": task_state.verified_mutation_seq,
                        "final_blocked_count": task_state.final_blocked_count,
                    },
                )
                agent.run_store.write_task_state(task_state)
                continue
            agent.record({"role": "assistant", "content": final, "created_at": now()})
            task_state.finish_success(final)
            agent.promote_durable_memory(user_message, final)
            checkpoint = agent.create_checkpoint(task_state, user_message, trigger="run_finished")
            agent.run_store.write_task_state(task_state)
            agent.emit_trace(
                task_state,
                "checkpoint_created",
                {
                    "checkpoint_id": checkpoint["checkpoint_id"],
                    "trigger": "run_finished",
                },
            )
            agent.emit_trace(
                task_state,
                "run_finished",
                {
                    "status": task_state.status,
                    "stop_reason": task_state.stop_reason,
                    "final_answer": final,
                    "run_duration_ms": int((time.monotonic() - run_started_at) * 1000),
                },
            )
            agent.run_store.write_report(task_state, agent.redact_artifact(agent.build_report(task_state)))
            return final

        if attempts >= max_attempts and tool_steps < agent.max_steps:
            final = "Stopped after too many malformed model responses without a valid tool call or final answer."
            task_state.stop_retry_limit(final)
        else:
            final = "Stopped after reaching the step limit without a final answer."
            task_state.stop_step_limit(final)
        agent.record({"role": "assistant", "content": final, "created_at": now()})
        agent.promote_durable_memory(user_message, final)
        agent.run_store.write_task_state(task_state)
        checkpoint = agent.create_checkpoint(task_state, user_message, trigger=task_state.stop_reason or "run_stopped")
        agent.emit_trace(
            task_state,
            "checkpoint_created",
            {
                "checkpoint_id": checkpoint["checkpoint_id"],
                "trigger": task_state.stop_reason or "run_stopped",
            },
        )
        agent.emit_trace(
            task_state,
            "run_finished",
            {
                "status": task_state.status,
                "stop_reason": task_state.stop_reason,
                "final_answer": final,
                "run_duration_ms": int((time.monotonic() - run_started_at) * 1000),
            },
        )
        agent.run_store.write_report(task_state, agent.redact_artifact(agent.build_report(task_state)))
        return final
