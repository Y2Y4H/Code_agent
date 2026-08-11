"""Deterministic benchmark for Context, Memory and Checkpoint contracts."""

from __future__ import annotations

from dataclasses import dataclass, asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

from ..checkpoint import (
    CHECKPOINT_FULL_VALID_STATUS,
    CHECKPOINT_PARTIAL_STALE_STATUS,
    create_checkpoint,
    evaluate_resume_state,
)
from ..context_manager import ContextManager
from ..features.memory import MemoryCandidate, MemoryWritePolicy, file_freshness
from ..providers import FakeModelClient
from ..runtime import Pico
from ..session_store import SessionStore
from ..task_state import TaskState
from ..workspace import WorkspaceContext, now

BENCHMARK_VERSION = "context-memory-checkpoint-v1"


@dataclass(frozen=True)
class ContractResult:
    case_id: str
    category: str
    passed: bool
    metrics: dict
    details: dict


class ContextMemoryCheckpointBenchmark:
    def __init__(self, workspace_root=None):
        self.workspace_root = Path(workspace_root) if workspace_root else None

    def run(self) -> dict:
        cases: list[tuple[str, str, Callable]] = [
            ("context.compaction_preserves_audit", "context", self._case_compaction_preserves_audit),
            ("context.path_scoped_instructions", "context", self._case_path_scoped_instructions),
            ("memory.provenance_and_staleness", "memory", self._case_memory_provenance_and_staleness),
            ("memory.conflict_supersession", "memory", self._case_memory_conflict_supersession),
            ("checkpoint.full_valid_resume", "checkpoint", self._case_checkpoint_full_valid),
            ("checkpoint.stale_evidence_reanchor", "checkpoint", self._case_checkpoint_stale_evidence),
        ]
        results = []
        for case_id, category, fn in cases:
            try:
                passed, metrics, details = fn()
            except Exception as exc:  # benchmark rows must survive individual failures
                passed, metrics, details = False, {}, {"error": f"{type(exc).__name__}: {exc}"}
            results.append(
                ContractResult(
                    case_id=case_id,
                    category=category,
                    passed=bool(passed),
                    metrics=dict(metrics),
                    details=dict(details),
                )
            )

        rows = [asdict(result) for result in results]
        categories = {}
        for category in sorted({row["category"] for row in rows}):
            selected = [row for row in rows if row["category"] == category]
            categories[category] = {
                "total": len(selected),
                "passed": sum(1 for row in selected if row["passed"]),
                "pass_rate": sum(1 for row in selected if row["passed"]) / len(selected),
            }
        total = len(rows)
        passed = sum(1 for row in rows if row["passed"])
        return {
            "benchmark_version": BENCHMARK_VERSION,
            "captured_at": now(),
            "summary": {
                "total": total,
                "passed": passed,
                "failed": total - passed,
                "pass_rate": passed / total if total else 0.0,
                "categories": categories,
            },
            "rows": rows,
        }

    def write(self, output_path) -> dict:
        payload = self.run()
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return payload

    def _workspace(self):
        if self.workspace_root:
            root = self.workspace_root
            root.mkdir(parents=True, exist_ok=True)
            return _WorkspaceLease(root, None)
        temporary = TemporaryDirectory()
        return _WorkspaceLease(Path(temporary.name), temporary)

    @staticmethod
    def _agent(root, **kwargs):
        (root / "README.md").write_text("demo\n", encoding="utf-8")
        return Pico(
            model_client=FakeModelClient([]),
            workspace=WorkspaceContext.build(root),
            session_store=SessionStore(root / ".pico" / "sessions"),
            approval_policy="auto",
            **kwargs,
        )

    def _case_compaction_preserves_audit(self):
        with self._workspace() as root:
            agent = self._agent(
                root,
                context_window_tokens=40,
                context_reserve_tokens=5,
                context_keep_recent_tokens=8,
            )
            history = [
                {"role": "user", "content": "old task"},
                {"role": "tool", "name": "read_file", "args": {"path": "README.md"}, "content": "demo"},
                {"role": "assistant", "content": "old observation"},
                {"role": "user", "content": "recent task"},
                {"role": "assistant", "content": "recent observation"},
            ]
            agent.session["history"] = list(history)
            result = agent.compact_context_if_needed("continue recent task", force=True)
            prompt, metadata = ContextManager(agent, total_budget=2000).build("continue recent task")
            first_kept = agent.session["context_state"]["first_kept_history_index"]
            passed = all(
                [
                    result.get("compacted"),
                    agent.session["history"] == history,
                    first_kept == 3,
                    "Active context summary:" in prompt,
                    "recent task" in prompt,
                    metadata["history"]["first_kept_history_index"] == 3,
                ]
            )
            return passed, {
                "audit_entries": len(agent.session["history"]),
                "entries_summarized": result.get("entries_summarized", 0),
                "first_kept_history_index": first_kept,
            }, {"compaction_id": result.get("compaction_id", "")}

    def _case_path_scoped_instructions(self):
        with self._workspace() as root:
            (root / "PICO.md").write_text("Always run focused tests.\n", encoding="utf-8")
            rules = root / ".pico" / "rules"
            rules.mkdir(parents=True)
            (rules / "api.md").write_text(
                '---\npaths:\n  - "src/api/**"\n---\nValidate API inputs.\n',
                encoding="utf-8",
            )
            agent = self._agent(root)
            general = agent.instruction_loader.select(query="update README", recent_files=[])
            scoped = agent.instruction_loader.select(query="fix src/api/users.py", recent_files=[])
            passed = (
                [doc.path for doc in general.documents] == ["PICO.md"]
                and [doc.path for doc in scoped.documents] == ["PICO.md", ".pico/rules/api.md"]
            )
            return passed, {
                "general_selected": len(general.documents),
                "scoped_selected": len(scoped.documents),
            }, {"scoped_paths": [doc.path for doc in scoped.documents]}

    def _case_memory_provenance_and_staleness(self):
        with self._workspace() as root:
            path = root / "facts.txt"
            path.write_text("color=red\n", encoding="utf-8")
            agent = self._agent(root)
            candidate = MemoryCandidate(
                text="color is red",
                kind="artifact",
                scope="session",
                tags=("color",),
                source_type="file",
                source="facts.txt",
                source_hash=file_freshness("facts.txt", root) or "",
                confidence=0.9,
            )
            decision = agent.memory.commit_candidate(candidate, MemoryWritePolicy())
            before = agent.memory.retrieval_candidates("color")
            path.write_text("color=blue\n", encoding="utf-8")
            invalidated = agent.memory.invalidate_stale_file_summaries()
            after = agent.memory.retrieval_candidates("color")
            passed = decision.accepted and bool(before) and not after and "facts.txt" in invalidated
            record = before[0] if before else {}
            return passed, {
                "retrieved_before": len(before),
                "retrieved_after": len(after),
                "invalidated_paths": len(invalidated),
            }, {
                "scope": record.get("scope", ""),
                "source_type": record.get("source_type", ""),
                "confidence": record.get("confidence", 0),
            }

    def _case_memory_conflict_supersession(self):
        with self._workspace() as root:
            agent = self._agent(root)
            agent.memory.append_note("package manager is npm", kind="semantic", scope="project")
            old_id = agent.memory.to_dict()["episodic_notes"][0]["memory_id"]
            agent.memory.append_note("package manager is pnpm", kind="semantic", scope="project")
            records = agent.memory.to_dict()["episodic_notes"]
            passed = len(records) == 1 and records[0]["supersedes"] == old_id
            return passed, {"active_records": len(records), "superseded_records": int(passed)}, {
                "active_text": records[0]["text"] if records else "",
            }

    def _case_checkpoint_full_valid(self):
        with self._workspace() as root:
            agent = self._agent(root)
            agent.memory.remember_file("README.md")
            state = TaskState.create(task_id="task", run_id="run", user_request="Improve docs")
            checkpoint = create_checkpoint(agent, state, "Improve docs", "manual")
            resume = evaluate_resume_state(agent)
            passed = resume["status"] == CHECKPOINT_FULL_VALID_STATUS and bool(
                checkpoint.get("task_contract") and checkpoint.get("context")
            )
            return passed, {"trusted_sections": len(resume["trusted_sections"])}, {
                "status": resume["status"],
                "checkpoint_id": checkpoint["checkpoint_id"],
            }

    def _case_checkpoint_stale_evidence(self):
        with self._workspace() as root:
            agent = self._agent(root)
            agent.memory.remember_file("README.md")
            state = TaskState.create(task_id="task", run_id="run", user_request="Improve docs")
            create_checkpoint(agent, state, "Improve docs", "manual")
            (root / "README.md").write_text("changed\n", encoding="utf-8")
            resume = evaluate_resume_state(agent)
            passed = (
                resume["status"] == CHECKPOINT_PARTIAL_STALE_STATUS
                and "README.md" in resume["stale_paths"]
                and any("Re-read README.md" in action for action in resume["required_actions"])
            )
            return passed, {
                "stale_paths": len(resume["stale_paths"]),
                "required_actions": len(resume["required_actions"]),
            }, {"status": resume["status"]}


class _WorkspaceLease:
    def __init__(self, path, temporary):
        self.path = path
        self.temporary = temporary

    def __enter__(self):
        return self.path

    def __exit__(self, exc_type, exc, tb):
        if self.temporary is not None:
            self.temporary.cleanup()
        return False


def run_context_memory_checkpoint_benchmark(workspace_root=None, output_path=None):
    benchmark = ContextMemoryCheckpointBenchmark(workspace_root=workspace_root)
    return benchmark.write(output_path) if output_path else benchmark.run()
