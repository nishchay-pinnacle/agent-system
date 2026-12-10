"""Restricted durable documents and revision-bound explicit completion."""

import hashlib
from pathlib import Path, PurePosixPath

from pydantic import JsonValue

from research_agent.errors import ToolInputError
from research_agent.sources import Sources
from research_agent.storage import (
    local_path,
    read_json,
    save_json,
    source_id,
    version_directory,
    write_text,
)


def editable_document(name: str) -> bool:
    path = PurePosixPath(name)
    return (
        name == str(path)
        and not path.is_absolute()
        and ".." not in path.parts
        and (
            name == "profile.md"
            or len(path.parts) > 1
            and path.parts[0] == "artifacts"
            and path.suffix == ".md"
        )
    )


def profile_is_complete(directory: Path) -> bool:
    """Completion belongs to a document revision, not an execution session."""
    path = local_path(directory, "research/completion.json")
    profile = local_path(directory, "profile.md")
    if not path.is_file() or not profile.is_file():
        return False
    completion = read_json(directory, "research/completion.json")
    content = profile.read_bytes()
    return bool(
        content.strip()
        and completion.get("reason")
        and completion.get("profile_revision") == hashlib.sha256(content).hexdigest()
    )


class ResearchArtifacts:
    def __init__(self, sources: Sources) -> None:
        self.sources = sources
        self.directory = sources.directory

    def document_path(self, name: str) -> Path:
        if not editable_document(name):
            raise ToolInputError("Use profile.md or a Markdown file inside artifacts/")
        try:
            return local_path(self.directory, name)
        except ValueError as exc:
            raise ToolInputError(str(exc)) from exc

    def revision(self, name: str) -> str:
        return hashlib.sha256(local_path(self.directory, name).read_bytes()).hexdigest()

    def list_documents(self) -> dict[str, JsonValue]:
        names = (
            ["profile.md"] if local_path(self.directory, "profile.md").is_file() else []
        )
        names.extend(
            str(p.relative_to(self.directory))
            for p in local_path(self.directory, "artifacts").rglob("*.md")
            if p.is_file()
        )
        documents: list[JsonValue] = []
        for name in sorted(names):
            self.document_path(name)
            documents.append({"path": name, "revision": self.revision(name)})
        references = self.sources.saved_sources()
        index = self.sources.source_index()
        return {
            "documents": documents,
            "sources": list(references),
            "source_details": [
                {
                    "path": ref,
                    **read_json(self.directory, ref.removesuffix(".md") + ".json"),
                    "citation": next(
                        (
                            key
                            for key, value in index.items()
                            if ref == f"sources/{source_id(value)}.md"
                        ),
                        None,
                    ),
                }
                for ref in references
            ],
        }

    def read_document(
        self, name: str, offset: int = 0, limit: int = 12000
    ) -> dict[str, JsonValue]:
        if name in self.sources.saved_sources():
            path = local_path(self.directory, name)
        else:
            path = self.document_path(name)
        if not path.is_file():
            raise ToolInputError(
                "Document does not exist; use list_documents to discover saved material"
            )
        text = path.read_text(encoding="utf-8")
        return {
            "path": name,
            "content": text[offset : offset + limit],
            "offset": offset,
            "total_characters": len(text),
            "next_offset": offset + limit if offset + limit < len(text) else None,
            "remaining_characters": max(0, len(text) - offset - limit),
            "revision": self.revision(name),
        }

    def write_document(self, name: str, content: str) -> dict[str, JsonValue]:
        path = self.document_path(name)
        self.sources.validate_citations(content)
        previous = self.revision(name) if path.exists() else None
        revision = hashlib.sha256(content.encode()).hexdigest()
        write_text(self.directory, name, content)
        return {
            "artifact": name,
            "revision": revision,
            "previous_revision": previous,
            "previous_version": f"{version_directory(name)}/{previous}"
            if previous and previous != revision
            else None,
        }

    def validate_profile(self) -> str:
        path = self.document_path("profile.md")
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            raise ToolInputError("Save a nonempty profile.md before finishing")
        self.sources.validate_citations(path.read_text(encoding="utf-8"))
        return self.revision("profile.md")

    def complete(self) -> bool:
        return profile_is_complete(self.directory)

    def finish_research(
        self, profile: str, reason: str, unresolved_gaps: list[str]
    ) -> dict[str, JsonValue]:
        if profile != "profile.md" or not reason.strip():
            raise ToolInputError(
                "Identify profile.md and explain why it is sufficient for the research purpose"
            )
        revision = self.validate_profile()
        self.sources.validate_artifacts()
        run = self.sources.run
        if run is None:
            raise ValueError("Completion requires a saved run")
        save_json(
            self.directory,
            "research/completion.json",
            {
                "profile": profile,
                "profile_revision": revision,
                "reason": reason,
                "unresolved_gaps": list(unresolved_gaps),
                "interaction": run.interaction,
            },
        )
        return {
            "artifact": profile,
            "revision": revision,
            "completion": "research/completion.json",
            "finished": True,
            "summary": reason,
            "unresolved_gaps": list(unresolved_gaps),
        }
