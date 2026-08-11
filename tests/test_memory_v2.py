from pico.features.memory import LayeredMemory, MemoryCandidate, MemoryWritePolicy


def test_memory_candidate_persists_provenance_scope_and_confidence(tmp_path):
    path = tmp_path / "config.txt"
    path.write_text("mode=fast\n", encoding="utf-8")
    memory = LayeredMemory(workspace_root=tmp_path)
    candidate = MemoryCandidate(
        text="mode is fast",
        kind="artifact",
        scope="session",
        tags=("config",),
        source_type="file",
        source="config.txt",
        source_hash=memory.canonical_path("config.txt") and __import__(
            "pico.features.memory", fromlist=["file_freshness"]
        ).file_freshness("config.txt", tmp_path),
        confidence=0.9,
    )

    decision = memory.commit_candidate(candidate, MemoryWritePolicy())
    record = memory.to_dict()["episodic_notes"][0]

    assert decision.accepted is True
    assert record["memory_id"].startswith("mem_")
    assert record["scope"] == "session"
    assert record["source_type"] == "file"
    assert record["confidence"] == 0.9


def test_stale_file_backed_memory_is_removed(tmp_path):
    path = tmp_path / "facts.txt"
    path.write_text("color=red\n", encoding="utf-8")
    memory = LayeredMemory(workspace_root=tmp_path)
    from pico.features.memory import file_freshness

    memory.append_note(
        "color is red",
        tags=("color",),
        source="facts.txt",
        kind="artifact",
        scope="session",
        source_type="file",
        source_hash=file_freshness("facts.txt", tmp_path),
        confidence=0.9,
    )
    assert memory.retrieval_candidates("color")

    path.write_text("color=blue\n", encoding="utf-8")
    invalidated = memory.invalidate_stale_file_summaries()

    assert "facts.txt" in invalidated
    assert memory.retrieval_candidates("color") == []


def test_semantic_memory_supersedes_same_subject(tmp_path):
    memory = LayeredMemory(workspace_root=tmp_path)
    memory.append_note("package manager is npm", kind="semantic", scope="project")
    first_id = memory.to_dict()["episodic_notes"][0]["memory_id"]
    memory.append_note("package manager is pnpm", kind="semantic", scope="project")

    records = memory.to_dict()["episodic_notes"]
    assert len(records) == 1
    assert records[0]["text"] == "package manager is pnpm"
    assert records[0]["supersedes"] == first_id
