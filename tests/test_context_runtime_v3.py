from pico import FakeModelClient, Pico, SessionStore, WorkspaceContext
from pico.context_manager import ContextManager
from pico.features.memory import LayeredMemory


def build_agent(tmp_path, **kwargs):
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")
    return Pico(
        model_client=FakeModelClient([]),
        workspace=WorkspaceContext.build(tmp_path),
        session_store=SessionStore(tmp_path / ".pico" / "sessions"),
        approval_policy="auto",
        **kwargs,
    )


def test_unified_budget_compacts_history_before_prompt_fallback(tmp_path):
    agent = build_agent(
        tmp_path,
        context_window_tokens=1200,
        context_reserve_tokens=200,
        context_keep_recent_tokens=120,
    )
    agent.prefix = "PREFIX\n" + ("stable " * 20)
    original = [
        {"role": "user", "content": "large autonomous task", "created_at": "1"}
    ]
    for index in range(12):
        original.append(
            {
                "role": "tool",
                "name": "read_file",
                "args": {"path": f"src/file_{index}.py"},
                "content": (f"file-{index} " * 30),
                "response_id": f"resp_{index}",
                "call_id": f"call_{index}",
                "created_at": str(index + 2),
            }
        )
    agent.session["history"] = list(original)

    prompt, metadata = ContextManager(agent, total_budget=700).build(
        "large autonomous task"
    )

    assert agent.session["history"] == original
    assert metadata["context_compaction"]["compacted"] is True
    assert metadata["context_compaction"]["cut_boundary_type"] == "tool-action-complete"
    assert agent.session["context_state"]["first_kept_history_index"] > 1
    assert metadata["history"]["render_mode"] == "lossless"
    assert not any(
        item["section"] == "history" and item["phase"] == "fallback"
        for item in metadata["budget_reductions"]
    )
    assert metadata["prompt_tokens"] <= metadata["prompt_budget_tokens"]
    assert "Active context summary:" in prompt


def test_relevant_memory_prompt_exposes_provenance(tmp_path):
    source = tmp_path / "src" / "auth.py"
    source.parent.mkdir(parents=True)
    source.write_text("TIMEOUT = 30\n", encoding="utf-8")
    agent = build_agent(tmp_path)
    agent.memory.append_note(
        "auth timeout is 30 seconds",
        tags=("auth", "timeout"),
        source="src/auth.py",
        source_type="file",
        source_hash=agent.memory.file_freshness("src/auth.py"),
        kind="semantic",
        scope="project",
        confidence=0.95,
    )
    agent.memory.remember_file("src/auth.py")

    prompt, metadata = ContextManager(agent).build("check auth timeout")

    relevant = prompt.split("Relevant memory:\n", 1)[1].split("\n\nTranscript:", 1)[0]
    assert "auth timeout is 30 seconds" in relevant
    assert "kind=semantic" in relevant
    assert "scope=project" in relevant
    assert "source=src/auth.py" in relevant
    assert "confidence=0.95" in relevant
    assert metadata["relevant_memory"]["selected_scores"][0]["total"] > 0


def test_sparse_reranker_allows_strong_path_and_bm25_match_to_beat_tag_only_note(tmp_path):
    memory = LayeredMemory(workspace_root=tmp_path)
    memory.append_note(
        "generic authentication convention",
        tags=("auth",),
        kind="semantic",
        scope="project",
        confidence=0.9,
    )
    memory.append_note(
        "login timeout expiry handling for the authentication callback",
        source="src/auth/login.py",
        tags=(),
        kind="artifact",
        scope="session",
        confidence=0.9,
    )

    candidates = memory.retrieval_candidates(
        "fix login timeout expiry",
        limit=2,
        context_paths=("src/auth/login.py",),
    )

    assert candidates[0]["source"] == "src/auth/login.py"
    assert candidates[0]["retrieval_score"]["bm25"] > 0
    assert candidates[0]["retrieval_score"]["path"] == 1.0


def test_sparse_retrieval_handles_chinese_without_vector_index():
    memory = LayeredMemory()
    memory.append_note("登录超时配置为三十秒", kind="semantic", scope="project")
    memory.append_note("项目使用 pytest", kind="semantic", scope="project")

    candidates = memory.retrieval_candidates("检查登录超时", limit=2)

    assert candidates
    assert candidates[0]["text"] == "登录超时配置为三十秒"


def test_recency_breaks_ties_after_sparse_relevance():
    memory = LayeredMemory()
    memory.append_note(
        "timeout alpha",
        kind="semantic",
        scope="session",
        confidence=0.8,
        created_at="2026-08-01T00:00:00+00:00",
    )
    memory.append_note(
        "timeout beta",
        kind="semantic",
        scope="session",
        confidence=0.8,
        created_at="2026-08-07T00:00:00+00:00",
    )

    candidates = memory.retrieval_candidates("timeout", limit=2)

    assert [item["text"] for item in candidates] == ["timeout beta", "timeout alpha"]
    assert candidates[0]["retrieval_score"]["recency"] > candidates[1]["retrieval_score"]["recency"]
