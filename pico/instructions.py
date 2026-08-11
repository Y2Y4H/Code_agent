"""Project-scoped behavioral instructions for prompt context.

Pico deliberately treats instruction files as model context, not as an enforcement
boundary. Security restrictions still live in ToolExecutor and the sandbox/policy
layer. This mirrors the useful separation in coding agents such as Claude Code:
human-authored project guidance is persistent context, while permissions are
machine-enforced controls.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
import hashlib
from pathlib import Path
from typing import Iterable

from .workspace import clip

DEFAULT_INSTRUCTION_BUDGET = 1600


@dataclass(frozen=True)
class InstructionDocument:
    path: str
    text: str
    content_hash: str
    path_patterns: tuple[str, ...] = ()

    @property
    def conditional(self) -> bool:
        return bool(self.path_patterns)

    def matches(self, paths: Iterable[str]) -> bool:
        if not self.path_patterns:
            return True
        normalized = [str(path).replace("\\", "/").lstrip("./") for path in paths]
        return any(fnmatch(path, pattern) for path in normalized for pattern in self.path_patterns)


@dataclass(frozen=True)
class InstructionSelection:
    documents: tuple[InstructionDocument, ...]
    candidate_paths: tuple[str, ...]

    @property
    def signature(self) -> str:
        payload = "\n".join(f"{doc.path}:{doc.content_hash}" for doc in self.documents)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def render(self, budget: int = DEFAULT_INSTRUCTION_BUDGET) -> str:
        if not self.documents:
            return "Project instructions:\n- none"
        blocks = ["Project instructions (behavioral context, not a security boundary):"]
        for document in self.documents:
            blocks.append(f"\n[{document.path}]\n{document.text.strip()}")
        return clip("\n".join(blocks), max(1, int(budget)))


class ProjectInstructionLoader:
    """Load concise project instructions and optional path-scoped rules.

    Supported locations intentionally remain small and auditable:

    * ``PICO.md``
    * ``.pico/PICO.md``
    * ``.pico/rules/**/*.md``

    Rule files may begin with a tiny YAML-like frontmatter containing only a
    ``paths`` list. A full YAML dependency would be disproportionate for Pico.
    """

    def __init__(self, workspace_root):
        self.root = Path(workspace_root)

    def discover(self) -> list[InstructionDocument]:
        candidates = [self.root / "PICO.md", self.root / ".pico" / "PICO.md"]
        rules_root = self.root / ".pico" / "rules"
        if rules_root.exists():
            candidates.extend(sorted(rules_root.rglob("*.md")))

        documents = []
        for path in candidates:
            if not path.is_file():
                continue
            raw = path.read_text(encoding="utf-8")
            patterns, body = _parse_frontmatter(raw)
            body = body.strip()
            if not body:
                continue
            documents.append(
                InstructionDocument(
                    path=path.relative_to(self.root).as_posix(),
                    text=body,
                    content_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                    path_patterns=patterns,
                )
            )
        return documents

    def select(self, *, query: str = "", recent_files=()) -> InstructionSelection:
        candidate_paths = tuple(_extract_path_candidates(query, recent_files))
        selected = []
        for document in self.discover():
            if document.matches(candidate_paths):
                selected.append(document)
        return InstructionSelection(tuple(selected), candidate_paths)


def _parse_frontmatter(text: str) -> tuple[tuple[str, ...], str]:
    lines = str(text).splitlines()
    if not lines or lines[0].strip() != "---":
        return (), str(text)

    closing = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            closing = index
            break
    if closing is None:
        return (), str(text)

    patterns = []
    in_paths = False
    for raw in lines[1:closing]:
        stripped = raw.strip()
        if stripped == "paths:":
            in_paths = True
            continue
        if in_paths and stripped.startswith("-"):
            pattern = stripped[1:].strip().strip('"\'')
            if pattern:
                patterns.append(pattern.replace("\\", "/"))
            continue
        if stripped and not raw.startswith((" ", "\t")):
            in_paths = False
    return tuple(patterns), "\n".join(lines[closing + 1 :])


def _extract_path_candidates(query: str, recent_files) -> list[str]:
    candidates = []
    for path in recent_files or ():
        normalized = str(path).replace("\\", "/").lstrip("./")
        if normalized and normalized not in candidates:
            candidates.append(normalized)

    for token in str(query).replace("`", " ").split():
        candidate = token.strip(".,:;()[]{}<>\"'").replace("\\", "/").lstrip("./")
        if "/" in candidate or "." in Path(candidate).name:
            if candidate and candidate not in candidates:
                candidates.append(candidate)
    return candidates
