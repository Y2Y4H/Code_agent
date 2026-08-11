"""多步 agent 运行时使用的轻量工作记忆。

session history 负责保存完整事件流；这个模块只保存更小的一层工作集：
当前任务摘要、最近接触的文件、文件短摘要，以及少量跨轮笔记。
这样下一轮 prompt 还能接上上一轮，但不会被整段历史塞满。
"""

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
from pathlib import Path
from uuid import uuid4

from ..workspace import clip, now

WORKING_FILE_LIMIT = 8
EPISODIC_NOTE_LIMIT = 12
FILE_SUMMARY_LIMIT = 6
MEMORY_SCHEMA_VERSION = "memory-v2"
MEMORY_SCOPES = {"run", "session", "project", "user"}
MEMORY_KINDS = {
    "episodic",
    "process",
    "artifact",
    "semantic",
    "decision",
    "preference",
    "procedural",
    "durable",
}

DURABLE_TOPIC_DEFAULTS = {
    "project-conventions": {
        "title": "Project Conventions",
        "summary": "Stable repository conventions.",
        "tags": ["convention"],
    },
    "key-decisions": {
        "title": "Key Decisions",
        "summary": "Long-lived decisions and rationale anchors.",
        "tags": ["decision"],
    },
    "dependency-facts": {
        "title": "Dependency Facts",
        "summary": "Stable dependency and environment facts.",
        "tags": ["dependency"],
    },
    "user-preferences": {
        "title": "User Preferences",
        "summary": "Stable user preferences.",
        "tags": ["preference"],
    },
}


def default_memory_state():
    # 用一个小而结构化的状态，而不是一大段自由文本摘要。
    return {
        "schema_version": MEMORY_SCHEMA_VERSION,
        "working": {
            "task_summary": "",
            "recent_files": [],
        },
        "episodic_notes": [],
        "file_summaries": {},
        "task": "",
        "files": [],
        "notes": [],
        "next_note_index": 0,
    }


@dataclass(frozen=True)
class MemoryCandidate:
    text: str
    kind: str = "episodic"
    scope: str = "session"
    tags: tuple[str, ...] = ()
    source_type: str = "runtime"
    source: str = ""
    source_hash: str = ""
    confidence: float = 0.7
    expires_at: str = ""


@dataclass(frozen=True)
class MemoryWriteDecision:
    accepted: bool
    reason: str
    candidate: MemoryCandidate


class MemoryWritePolicy:
    """Small deterministic gate between observations and persisted memory."""

    def __init__(self, sensitive_text_detector=None):
        self.sensitive_text_detector = sensitive_text_detector

    def evaluate(self, candidate: MemoryCandidate) -> MemoryWriteDecision:
        text = clip(str(candidate.text).strip(), 500)
        if not text:
            return MemoryWriteDecision(False, "empty", candidate)
        if self.sensitive_text_detector and self.sensitive_text_detector(text):
            return MemoryWriteDecision(False, "sensitive", candidate)
        if candidate.kind not in MEMORY_KINDS:
            return MemoryWriteDecision(False, "unknown-kind", candidate)
        if candidate.scope not in MEMORY_SCOPES:
            return MemoryWriteDecision(False, "unknown-scope", candidate)
        if candidate.kind in {"episodic", "process"} and len(text) > 420:
            return MemoryWriteDecision(False, "too-noisy", candidate)
        if re.search(r"(?i)\b(traceback|stdout|stderr)\b", text) and len(text) > 180:
            return MemoryWriteDecision(False, "raw-tool-noise", candidate)
        return MemoryWriteDecision(True, "accepted", candidate)


class DurableMemoryStore:
    def __init__(self, root):
        self.root = Path(root)
        self.index_path = self.root / "MEMORY.md"
        self.topics_dir = self.root / "topics"

    def topic_slugs(self):
        return [topic["topic"] for topic in self.load_index()]

    def load_index(self):
        if not self.index_path.exists():
            return []
        lines = self.index_path.read_text(encoding="utf-8").splitlines()
        topics = []
        current = None
        for raw in lines:
            line = raw.strip()
            match = re.match(r"- \[([^\]]+)\]\([^)]+\):\s*(.+)", line)
            if match:
                current = {
                    "topic": match.group(1).strip(),
                    "title": match.group(2).strip(),
                    "summary": "",
                    "tags": [],
                }
                topics.append(current)
                continue
            if current is None:
                continue
            summary_match = re.match(r"- summary:\s*(.+)", line)
            if summary_match:
                current["summary"] = summary_match.group(1).strip()
                continue
            tags_match = re.match(r"- tags:\s*(.+)", line)
            if tags_match:
                current["tags"] = [tag.strip() for tag in tags_match.group(1).split(",") if tag.strip()]
        return topics

    def load_topic_notes(self, topic):
        path = self.topics_dir / f"{topic}.md"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()
        notes = []
        capture = False
        updated_at = ""
        tags = []
        for raw in lines:
            line = raw.strip()
            if line.startswith("- tags:"):
                tags = [tag.strip() for tag in line.split(":", 1)[1].split(",") if tag.strip()]
            elif line.startswith("- updated_at:"):
                updated_at = line.split(":", 1)[1].strip()
            elif line == "## Notes":
                capture = True
            elif capture and line.startswith("- "):
                notes.append(
                    {
                        "memory_id": "durable_" + hashlib.sha256(
                            f"{topic}:{line[2:].strip()}".encode("utf-8")
                        ).hexdigest()[:10],
                        "text": line[2:].strip(),
                        "tags": tags,
                        "source": topic,
                        "created_at": updated_at or now(),
                        "kind": "durable",
                        "scope": "project",
                        "source_type": "durable-topic",
                        "source_hash": "",
                        "updated_at": updated_at or now(),
                        "confidence": 0.9,
                        "supersedes": "",
                        "expires_at": "",
                    }
                )
        return notes

    @staticmethod
    def _subject_key(text):
        text = str(text).strip()
        patterns = (
            r"^(.+?)\s+is\s+.+$",
            r"^(.+?)\s+are\s+.+$",
            r"^(.+?)\s+uses?\s+.+$",
            r"^(.+?)\s+should\s+.+$",
            r"^(.+?)是.+$",
            r"^(.+?)使用.+$",
        )
        for pattern in patterns:
            match = re.match(pattern, text, re.I)
            if match:
                subject = " ".join(_tokenize(match.group(1)))
                return subject or None
        return None

    def all_notes(self):
        notes = []
        for topic in self.load_index():
            notes.extend(self.load_topic_notes(topic["topic"]))
        return notes

    def retrieval_candidates(self, query, limit=3):
        # Durable memory uses the same sparse ranking as session memory. Keeping
        # this convenience method avoids a second, incompatible ranking policy.
        notes = self.all_notes()
        query_tokens = _tokenize_sequence(query)
        scores = _bm25_scores(notes, query_tokens)
        ranked = []
        for note, lexical in zip(notes, scores):
            tags = {str(tag).lower() for tag in note.get("tags", [])}
            exact_tag = int(bool(set(query_tokens) & tags))
            if lexical <= 0 and not exact_tag:
                continue
            total = lexical + 1.5 * exact_tag + 0.2 * float(note.get("confidence", 0.9))
            ranked.append((total, note))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [note for _, note in ranked[:limit]]

    def _write_index(self, topics):
        self.root.mkdir(parents=True, exist_ok=True)
        self.topics_dir.mkdir(parents=True, exist_ok=True)
        lines = ["# Durable Memory Index", ""]
        for topic in topics:
            lines.append(f"- [{topic['topic']}](topics/{topic['topic']}.md): {topic['title']}")
            lines.append(f"  - summary: {topic['summary']}")
            lines.append(f"  - tags: {', '.join(topic['tags'])}")
        self.index_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _write_topic(self, topic, notes):
        self.topics_dir.mkdir(parents=True, exist_ok=True)
        meta = DURABLE_TOPIC_DEFAULTS[topic]
        lines = [
            f"# {meta['title']}",
            "",
            f"- topic: {topic}",
            f"- summary: {meta['summary']}",
            f"- tags: {', '.join(meta['tags'])}",
            f"- updated_at: {now()}",
            "",
            "## Notes",
        ]
        for note in notes:
            lines.append(f"- {note}")
        (self.topics_dir / f"{topic}.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def promote(self, promotions):
        if not promotions:
            return [], []
        topics = {topic["topic"]: topic for topic in self.load_index()}
        topic_notes = {slug: [note["text"] for note in self.load_topic_notes(slug)] for slug in topics}
        results = []
        superseded = []
        for topic, note_text in promotions:
            meta = DURABLE_TOPIC_DEFAULTS[topic]
            topics.setdefault(
                topic,
                {
                    "topic": topic,
                    "title": meta["title"],
                    "summary": meta["summary"],
                    "tags": list(meta["tags"]),
                },
            )
            existing = topic_notes.setdefault(topic, [])
            if note_text in existing:
                continue
            new_subject = self._subject_key(note_text)
            replaced = False
            if new_subject:
                for index, old_text in enumerate(list(existing)):
                    if self._subject_key(old_text) == new_subject:
                        superseded.append(f"{topic}: {old_text} -> {note_text}")
                        existing[index] = note_text
                        replaced = True
                        break
            if not replaced:
                existing.append(note_text)
            results.append(f"{topic}: {note_text}")
        self._write_index([topics[slug] for slug in sorted(topics)])
        for topic, notes in topic_notes.items():
            self._write_topic(topic, notes)
        return results, superseded


def _ensure_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, set):
        return list(value)
    if value in (None, ""):
        return []
    return [value]


def _dedupe_preserve_order(items):
    seen = set()
    result = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def resolve_workspace_path(raw_path, workspace_root=None):
    path = Path(str(raw_path))
    if workspace_root is None:
        return path

    root = Path(workspace_root).resolve()
    candidate = path if path.is_absolute() else root / path
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved


def canonicalize_path(raw_path, workspace_root=None):
    resolved = resolve_workspace_path(raw_path, workspace_root)
    if resolved is None:
        return Path(str(raw_path)).as_posix()
    if workspace_root is None:
        return Path(str(raw_path)).as_posix()
    root = Path(workspace_root).resolve()
    return resolved.relative_to(root).as_posix()


def file_freshness(raw_path, workspace_root=None):
    resolved = resolve_workspace_path(raw_path, workspace_root)
    if resolved is None or not resolved.exists() or not resolved.is_file():
        return None
    return hashlib.sha256(resolved.read_bytes()).hexdigest()


def _tokenize_sequence(text):
    """Unicode-aware lexical tokenizer used by sparse memory retrieval.

    Latin/code identifiers are preserved as whole tokens. CJK text contributes
    both individual characters and adjacent bigrams so Chinese queries can match
    without adding a tokenizer dependency.
    """

    text = str(text).lower()
    tokens = re.findall(r"[a-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff]", text)
    cjk = [token for token in tokens if len(token) == 1 and "\u3400" <= token <= "\u9fff"]
    bigrams = [cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1)]
    return tokens + bigrams


def _tokenize(text):
    return set(_tokenize_sequence(text))


def _parse_timestamp(value):
    if not value:
        return 0.0
    try:
        parsed = datetime.fromisoformat(str(value))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except Exception:
        return 0.0


def _is_expired(note):
    expires_at = str(note.get("expires_at", "")).strip()
    if not expires_at:
        return False
    try:
        parsed = datetime.fromisoformat(expires_at)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp() <= datetime.now(timezone.utc).timestamp()
    except Exception:
        return False


def _source_is_fresh(note, workspace_root=None):
    source_hash = str(note.get("source_hash", "")).strip()
    source_type = str(note.get("source_type", "")).strip()
    source = str(note.get("source", "")).strip()
    if not source_hash or source_type not in {"file", "tool-file"} or not source:
        return True
    return file_freshness(source, workspace_root) == source_hash


def _memory_document_tokens(note):
    parts = [
        note.get("text", ""),
        note.get("source", ""),
        " ".join(str(tag) for tag in note.get("tags", [])),
    ]
    return _tokenize_sequence(" ".join(str(part) for part in parts if part))


def _bm25_scores(notes, query_tokens, *, k1=1.2, b=0.75):
    """Return a small in-memory BM25 score per note.

    The memory corpus is tiny, so building document frequencies per request is
    simpler and more transparent than maintaining a separate sparse index.
    """

    if not notes or not query_tokens:
        return [0.0 for _ in notes]
    documents = [_memory_document_tokens(note) for note in notes]
    avgdl = sum(len(doc) for doc in documents) / max(1, len(documents))
    document_frequency = Counter()
    for doc in documents:
        document_frequency.update(set(doc))
    corpus_size = len(documents)
    scores = []
    for doc in documents:
        frequencies = Counter(doc)
        dl = max(1, len(doc))
        score = 0.0
        for token in query_tokens:
            tf = frequencies.get(token, 0)
            if tf <= 0:
                continue
            df = document_frequency.get(token, 0)
            idf = math.log(1.0 + (corpus_size - df + 0.5) / (df + 0.5))
            denominator = tf + k1 * (1.0 - b + b * dl / max(1.0, avgdl))
            score += idf * (tf * (k1 + 1.0)) / denominator
        scores.append(score)
    return scores


def _path_affinity(note, normalized_context_paths):
    source = str(note.get("source", "")).strip()
    if not source or not normalized_context_paths:
        return 0.0
    if source in normalized_context_paths:
        return 1.0
    source_parts = [part for part in Path(source).parts if part not in {".", "src", "tests"}]
    best = 0.0
    for path in normalized_context_paths:
        path_parts = [part for part in Path(path).parts if part not in {".", "src", "tests"}]
        if not source_parts or not path_parts:
            continue
        common = len(set(source_parts) & set(path_parts))
        denominator = max(len(set(source_parts)), len(set(path_parts)), 1)
        best = max(best, common / denominator)
    return best


def _recency_score(created_at, *, half_life_days=14.0):
    timestamp = _parse_timestamp(created_at)
    if timestamp <= 0:
        return 0.0
    age_seconds = max(0.0, datetime.now(timezone.utc).timestamp() - timestamp)
    age_days = age_seconds / 86400.0
    return 0.5 ** (age_days / max(0.1, half_life_days))


def format_memory_provenance(note):
    scope = str(note.get("scope", "session") or "session")
    kind = str(note.get("kind", "episodic") or "episodic")
    source = str(note.get("source", "")).strip() or str(note.get("source_type", "runtime")).strip() or "runtime"
    confidence = float(note.get("confidence", 0.7))
    return f"kind={kind} scope={scope} source={source} confidence={confidence:.2f}"


def render_retrieved_memory_note(note):
    return f"- [{format_memory_provenance(note)}] {str(note.get('text', '')).strip()}"

def _normalize_note(note, index):
    if isinstance(note, str):
        text = clip(note.strip(), 500)
        return {
            "memory_id": "mem_" + uuid4().hex[:10],
            "text": text,
            "tags": [],
            "source": "",
            "created_at": now(),
            "note_index": index,
            "kind": "episodic",
            "scope": "session",
            "source_type": "legacy",
            "source_hash": "",
            "updated_at": now(),
            "confidence": 0.5,
            "supersedes": "",
            "expires_at": "",
        }

    if not isinstance(note, dict):
        text = clip(str(note).strip(), 500)
        return {
            "memory_id": "mem_" + uuid4().hex[:10],
            "text": text,
            "tags": [],
            "source": "",
            "created_at": now(),
            "note_index": index,
            "kind": "episodic",
            "scope": "session",
            "source_type": "legacy",
            "source_hash": "",
            "updated_at": now(),
            "confidence": 0.5,
            "supersedes": "",
            "expires_at": "",
        }

    text = clip(str(note.get("text", "")).strip(), 500)
    tags = [str(tag).strip() for tag in _ensure_list(note.get("tags", [])) if str(tag).strip()]
    source = str(note.get("source", "")).strip()
    created_at = str(note.get("created_at", "")).strip() or now()
    note_index = int(note.get("note_index", index))
    kind = str(note.get("kind", "episodic")).strip() or "episodic"
    if kind not in MEMORY_KINDS:
        kind = "episodic"
    scope = str(note.get("scope", "project" if kind == "durable" else "session")).strip()
    if scope not in MEMORY_SCOPES:
        scope = "session"
    confidence = float(note.get("confidence", 0.7))
    confidence = min(1.0, max(0.0, confidence))
    return {
        "memory_id": str(note.get("memory_id", "")).strip() or "mem_" + uuid4().hex[:10],
        "text": text,
        "tags": _dedupe_preserve_order(tags),
        "source": source,
        "created_at": created_at,
        "note_index": note_index,
        "kind": kind,
        "scope": scope,
        "source_type": str(note.get("source_type", "runtime")).strip() or "runtime",
        "source_hash": str(note.get("source_hash", "")).strip(),
        "updated_at": str(note.get("updated_at", created_at)).strip() or created_at,
        "confidence": confidence,
        "supersedes": str(note.get("supersedes", "")).strip(),
        "expires_at": str(note.get("expires_at", "")).strip(),
    }


def normalize_memory_state(state, workspace_root=None):
    if state is None:
        state = default_memory_state()
    elif not isinstance(state, dict):
        raise TypeError("memory state must be a mapping")

    state["schema_version"] = MEMORY_SCHEMA_VERSION
    # 规范化层的作用，是把“磁盘里可能长得不太一样的旧状态”
    # 统一整理成当前 runtime 可直接使用的紧凑结构。
    working = state.get("working")
    if not isinstance(working, dict):
        working = {}
    working.setdefault("task_summary", "")
    working.setdefault("recent_files", [])
    working["task_summary"] = clip(str(working.get("task_summary", "")).strip(), 300)
    working["recent_files"] = _dedupe_preserve_order(
        [
            canonicalize_path(path, workspace_root)
            for path in _ensure_list(working.get("recent_files", []))
            if str(path).strip()
        ]
    )[-WORKING_FILE_LIMIT:]
    state["working"] = working

    if not str(working["task_summary"]).strip() and state.get("task"):
        working["task_summary"] = clip(str(state.get("task", "")).strip(), 300)
    if not working["recent_files"] and state.get("files"):
        working["recent_files"] = _dedupe_preserve_order(
            [
                canonicalize_path(path, workspace_root)
                for path in _ensure_list(state.get("files", []))
                if str(path).strip()
            ]
        )[-WORKING_FILE_LIMIT:]

    episodic_notes = state.get("episodic_notes")
    if not isinstance(episodic_notes, list):
        episodic_notes = []

    if not episodic_notes and state.get("notes"):
        episodic_notes = [
            _normalize_note(note, index)
            for index, note in enumerate(_ensure_list(state.get("notes", [])))
            if str(note).strip()
        ]
    else:
        normalized_notes = []
        for index, note in enumerate(episodic_notes):
            if isinstance(note, str) and not str(note).strip():
                continue
            normalized_notes.append(_normalize_note(note, index))
        episodic_notes = normalized_notes
    episodic_notes = episodic_notes[-EPISODIC_NOTE_LIMIT:]
    state["episodic_notes"] = episodic_notes

    file_summaries = state.get("file_summaries")
    if not isinstance(file_summaries, dict):
        file_summaries = {}
    normalized_file_summaries = {}
    for path, summary in file_summaries.items():
        path = canonicalize_path(path, workspace_root)
        if isinstance(summary, dict):
            text = clip(str(summary.get("summary", "")).strip(), 500)
            created_at = str(summary.get("created_at", "")).strip() or now()
            freshness = summary.get("freshness")
            freshness = None if freshness in (None, "") else str(freshness).strip() or None
        else:
            text = clip(str(summary).strip(), 500)
            created_at = now()
            freshness = None
        if not path or not text:
            continue
        normalized_file_summaries[path] = {
            "summary": text,
            "created_at": created_at,
            "freshness": freshness,
        }
    state["file_summaries"] = normalized_file_summaries

    next_note_index = state.get("next_note_index")
    if not isinstance(next_note_index, int) or next_note_index < 0:
        next_note_index = 0
    max_index = max([note["note_index"] for note in episodic_notes], default=-1)
    state["next_note_index"] = max(next_note_index, max_index + 1)

    state["task"] = working["task_summary"]
    state["files"] = list(working["recent_files"])
    state["notes"] = [note["text"] for note in episodic_notes]
    durable_root = Path(workspace_root) / ".pico" / "memory" if workspace_root is not None else None
    durable_store = DurableMemoryStore(durable_root) if durable_root is not None else None
    state["durable_topics"] = durable_store.topic_slugs() if durable_store is not None else []
    return state


def set_task_summary(state, summary, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    state["working"]["task_summary"] = clip(str(summary).strip(), 300)
    state["task"] = state["working"]["task_summary"]
    return state


def remember_file(state, path, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    path = canonicalize_path(path, workspace_root).strip()
    if not path:
        return state
    files = [item for item in state["working"]["recent_files"] if item != path]
    files.append(path)
    state["working"]["recent_files"] = files[-WORKING_FILE_LIMIT:]
    state["files"] = list(state["working"]["recent_files"])
    return state


def append_note(
    state,
    text,
    tags=(),
    source="",
    created_at=None,
    workspace_root=None,
    kind="episodic",
    scope="session",
    source_type="runtime",
    source_hash="",
    confidence=0.7,
    supersedes="",
    expires_at="",
):
    state = normalize_memory_state(state, workspace_root)
    text = clip(str(text).strip(), 500)
    if not text:
        return state

    normalized_tags = _dedupe_preserve_order(
        [str(tag).strip() for tag in _ensure_list(tags) if str(tag).strip()]
    )
    note = {
        "memory_id": "mem_" + uuid4().hex[:10],
        "text": text,
        "tags": normalized_tags,
        "source": str(source).strip(),
        "created_at": str(created_at).strip() if created_at else now(),
        "note_index": int(state.get("next_note_index", 0)),
        "kind": str(kind).strip() or "episodic",
        "scope": str(scope).strip() if str(scope).strip() in MEMORY_SCOPES else "session",
        "source_type": str(source_type).strip() or "runtime",
        "source_hash": str(source_hash).strip(),
        "updated_at": str(created_at).strip() if created_at else now(),
        "confidence": min(1.0, max(0.0, float(confidence))),
        "supersedes": str(supersedes).strip(),
        "expires_at": str(expires_at).strip(),
    }
    state["next_note_index"] = note["note_index"] + 1

    notes = [item for item in state["episodic_notes"] if item["text"] != note["text"]]
    subject = DurableMemoryStore._subject_key(note["text"])
    if subject and note["kind"] in {"semantic", "decision", "preference", "procedural"}:
        for old in reversed(notes):
            if old.get("scope") != note["scope"] or old.get("kind") != note["kind"]:
                continue
            if DurableMemoryStore._subject_key(old.get("text", "")) == subject:
                note["supersedes"] = old.get("memory_id", "")
                notes.remove(old)
                break
    notes.append(note)
    state["episodic_notes"] = notes[-EPISODIC_NOTE_LIMIT:]
    state["notes"] = [item["text"] for item in state["episodic_notes"]]
    return state
def set_file_summary(state, path, summary, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    path = canonicalize_path(path, workspace_root).strip()
    summary = clip(str(summary).strip(), 500)
    if not path or not summary:
        return state
    state["file_summaries"][path] = {
        "summary": summary,
        "created_at": now(),
        "freshness": file_freshness(path, workspace_root),
    }
    return state


def invalidate_file_summary(state, path, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    path = canonicalize_path(path, workspace_root).strip()
    if not path:
        return state
    state["file_summaries"].pop(path, None)
    return state


def invalidate_stale_file_summaries(state, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    invalidated = []
    for path, summary in list(state["file_summaries"].items()):
        current_freshness = file_freshness(path, workspace_root)
        if summary.get("freshness") == current_freshness:
            continue
        invalidated.append(path)
        state["file_summaries"].pop(path, None)
    fresh_notes = []
    for note in state["episodic_notes"]:
        if _source_is_fresh(note, workspace_root):
            fresh_notes.append(note)
            continue
        source = str(note.get("source", "")).strip()
        if source and source not in invalidated:
            invalidated.append(source)
    state["episodic_notes"] = fresh_notes
    state["notes"] = [item["text"] for item in fresh_notes]
    return state, invalidated


def summarize_read_result(result, limit=180):
    # 我们不会把完整文件内容塞进记忆层，
    # 这里只保留足够提醒下一轮“刚刚读到了什么”的短摘要。
    lines = [line.strip() for line in str(result).splitlines() if line.strip()]
    if not lines:
        return "(empty)"
    if lines[0].startswith("# "):
        lines = lines[1:]
    if not lines:
        return "(empty)"
    summary = " | ".join(lines[:3])
    return clip(summary, limit)


def retrieval_candidates(state, query, limit=3, workspace_root=None, context_paths=()):
    """Sparse memory retrieval with hard freshness filters and weighted rerank.

    Pipeline:
    1. collect session + durable candidates without early Top-K truncation;
    2. hard-filter expired/stale records;
    3. candidate gate using tag/path/lexical match;
    4. BM25-inspired lexical relevance;
    5. weighted rerank with path, tag, confidence, scope and recency.

    This is deliberately non-vector retrieval. It gives Pico an industry-standard
    sparse baseline before adding embeddings or a vector database.
    """

    state = normalize_memory_state(state, workspace_root)
    query_sequence = _tokenize_sequence(query)
    query_tokens = set(query_sequence)
    normalized_context_paths = {
        canonicalize_path(path, workspace_root)
        for path in _ensure_list(context_paths)
        if str(path).strip()
    }

    candidates = []
    seen = set()
    for note in state["episodic_notes"]:
        if _is_expired(note) or not _source_is_fresh(note, workspace_root):
            continue
        key = (str(note.get("text", "")), str(note.get("source", "")))
        if key not in seen:
            candidates.append(note)
            seen.add(key)

    if workspace_root is not None:
        durable_store = DurableMemoryStore(Path(workspace_root) / ".pico" / "memory")
        for note in durable_store.all_notes():
            if _is_expired(note):
                continue
            key = (str(note.get("text", "")), str(note.get("source", "")))
            if key not in seen:
                candidates.append(note)
                seen.add(key)

    lexical_scores = _bm25_scores(candidates, query_sequence)
    ranked = []
    for note, lexical_score in zip(candidates, lexical_scores):
        note_tags = {str(tag).lower() for tag in note.get("tags", [])}
        exact_tag_match = int(bool(query_tokens & note_tags))
        path_affinity = _path_affinity(note, normalized_context_paths)
        note_tokens = set(_memory_document_tokens(note))
        lexical_overlap = len(query_tokens & note_tokens)

        # Hard candidate gate: recency/confidence cannot make an unrelated memory
        # relevant. This prevents fresh but irrelevant notes from polluting prompt.
        if exact_tag_match == 0 and path_affinity <= 0 and lexical_score <= 0:
            continue

        confidence = min(1.0, max(0.0, float(note.get("confidence", 0.7))))
        scope_score = {
            "run": 1.0,
            "session": 0.8,
            "project": 0.6,
            "user": 0.4,
        }.get(str(note.get("scope", "session")), 0.3)
        recency = _recency_score(note.get("created_at"))

        # Relevance dominates; metadata acts as a reranker rather than a source of
        # relevance by itself. Weights are intentionally explicit and testable.
        total_score = (
            1.00 * lexical_score
            + 1.50 * exact_tag_match
            + 1.25 * path_affinity
            + 0.35 * confidence
            + 0.20 * scope_score
            + 0.15 * recency
        )
        score = {
            "total": round(total_score, 6),
            "bm25": round(lexical_score, 6),
            "tag": exact_tag_match,
            "path": round(path_affinity, 6),
            "overlap": lexical_overlap,
            "confidence": round(confidence, 6),
            "scope": round(scope_score, 6),
            "recency": round(recency, 6),
        }
        ranked.append((total_score, _parse_timestamp(note.get("created_at")), int(note.get("note_index", -1)), {**note, "retrieval_score": score}))

    ranked.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [note for _, _, _, note in ranked[: max(0, int(limit))]]


def retrieval_view(state, query, limit=3, workspace_root=None, context_paths=()):
    candidates = retrieval_candidates(
        state,
        query,
        limit=limit,
        workspace_root=workspace_root,
        context_paths=context_paths,
    )
    lines = ["Relevant memory:"]
    if not candidates:
        lines.append("- none")
        return "\n".join(lines)
    lines.extend(render_retrieved_memory_note(note) for note in candidates)
    return "\n".join(lines)


def render_memory_text(state, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    # 这里渲染的是给模型看的紧凑“仪表盘”，不是完整回放。
    # 笔记正文默认不展开，只有在相关召回时才按需拿出来。
    lines = [
        "Memory:",
        f"- task: {state['working']['task_summary'] or '-'}",
        f"- recent_files: {', '.join(state['working']['recent_files']) or '-'}",
    ]

    summaries = []
    for path in state["working"]["recent_files"][:FILE_SUMMARY_LIMIT]:
        summary = state["file_summaries"].get(path, {})
        current_freshness = file_freshness(path, workspace_root)
        if summary.get("summary", "") and summary.get("freshness") == current_freshness:
            summaries.append(f"- {path}: {summary['summary']}")
    if summaries:
        lines.append("- file_summaries:")
        lines.extend(f"  {line}" for line in summaries)
    else:
        lines.append("- file_summaries: -")

    lines.append(f"- episodic_notes: {len(state['episodic_notes'])}")
    kind_counts = {}
    scope_counts = {}
    for note in state["episodic_notes"]:
        kind_counts[note.get("kind", "episodic")] = kind_counts.get(note.get("kind", "episodic"), 0) + 1
        scope_counts[note.get("scope", "session")] = scope_counts.get(note.get("scope", "session"), 0) + 1
    lines.append(
        "- memory_kinds: "
        + (", ".join(f"{key}={value}" for key, value in sorted(kind_counts.items())) or "-")
    )
    lines.append(
        "- memory_scopes: "
        + (", ".join(f"{key}={value}" for key, value in sorted(scope_counts.items())) or "-")
    )
    durable_topics = state.get("durable_topics", [])
    lines.append(f"- durable_topics: {', '.join(durable_topics) or '-'}")
    return "\n".join(lines)


def is_effectively_empty(state, workspace_root=None):
    state = normalize_memory_state(state, workspace_root)
    return (
        not str(state["working"]["task_summary"]).strip()
        and not state["working"]["recent_files"]
        and not state["episodic_notes"]
        and not state["file_summaries"]
    )


class LayeredMemory:
    def __init__(self, state=None, workspace_root=None):
        self.workspace_root = workspace_root
        self.state = normalize_memory_state(state, workspace_root)
        self.durable_store = DurableMemoryStore(Path(workspace_root) / ".pico" / "memory") if workspace_root is not None else None

    def to_dict(self):
        self.state = normalize_memory_state(self.state, self.workspace_root)
        return self.state

    def canonical_path(self, path):
        return canonicalize_path(path, self.workspace_root)

    def file_freshness(self, path):
        return file_freshness(path, self.workspace_root)

    def set_task_summary(self, summary):
        self.state = set_task_summary(self.state, summary, self.workspace_root)
        return self

    def remember_file(self, path):
        self.state = remember_file(self.state, path, self.workspace_root)
        return self

    def append_note(
        self,
        text,
        tags=(),
        source="",
        created_at=None,
        kind="episodic",
        scope="session",
        source_type="runtime",
        source_hash="",
        confidence=0.7,
        supersedes="",
        expires_at="",
    ):
        self.state = append_note(
            self.state,
            text,
            tags=tags,
            source=source,
            created_at=created_at,
            workspace_root=self.workspace_root,
            kind=kind,
            scope=scope,
            source_type=source_type,
            source_hash=source_hash,
            confidence=confidence,
            supersedes=supersedes,
            expires_at=expires_at,
        )
        return self

    def commit_candidate(self, candidate, policy=None):
        policy = policy or MemoryWritePolicy()
        decision = policy.evaluate(candidate)
        if not decision.accepted:
            return decision
        self.append_note(
            candidate.text,
            tags=candidate.tags,
            source=candidate.source,
            kind=candidate.kind,
            scope=candidate.scope,
            source_type=candidate.source_type,
            source_hash=candidate.source_hash,
            confidence=candidate.confidence,
            expires_at=candidate.expires_at,
        )
        return decision

    def set_file_summary(self, path, summary):
        self.state = set_file_summary(self.state, path, summary, self.workspace_root)
        return self

    def invalidate_file_summary(self, path):
        self.state = invalidate_file_summary(self.state, path, self.workspace_root)
        return self

    def invalidate_stale_file_summaries(self):
        self.state, invalidated = invalidate_stale_file_summaries(self.state, self.workspace_root)
        return invalidated

    def retrieval_candidates(self, query, limit=3, context_paths=()):
        return retrieval_candidates(
            self.state,
            query,
            limit=limit,
            workspace_root=self.workspace_root,
            context_paths=context_paths,
        )

    def retrieval_view(self, query, limit=3, context_paths=()):
        return retrieval_view(
            self.state,
            query,
            limit=limit,
            workspace_root=self.workspace_root,
            context_paths=context_paths,
        )

    def render_memory_text(self):
        return render_memory_text(self.state, self.workspace_root)

    def promote_durable(self, promotions):
        if self.durable_store is None:
            return [], []
        self.state = normalize_memory_state(self.state, self.workspace_root)
        promoted, superseded = self.durable_store.promote(promotions)
        self.state = normalize_memory_state(self.state, self.workspace_root)
        return promoted, superseded
