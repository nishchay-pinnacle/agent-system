"""Run-local paths, locks, counters, and atomic writes (no legacy run migration)."""

import fcntl
import hashlib
import json
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Literal
from urllib.parse import quote

from pydantic import (
    JsonValue,
    TypeAdapter,
)

from research_agent.models import FirecrawlCounts, Run

JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def source_id(url: str) -> str:
    return "s_" + hashlib.sha256(url.encode()).hexdigest()[:16]


def run_directory(root: Path, run_id: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", run_id):
        raise ValueError("Invalid run ID")
    path = root / run_id
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Run directory escapes storage root")
    return path


def local_path(directory: Path, name: str) -> Path:
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Invalid run-local path")
    path = directory / relative
    if not path.resolve().is_relative_to(directory.resolve()) or any(
        p.is_symlink() for p in [path, *path.parents] if p != directory.parent
    ):
        raise ValueError("Run artifact must stay within the run (no symlinks)")
    return path


def write_text(directory: Path, name: str, content: str) -> None:
    path = local_path(directory, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if (
        (
            name in {"profile.md", "questions.json", "research/completion.json"}
            or name.startswith("artifacts/")
            and name.endswith(".md")
        )
        and path.exists()
        and path.read_text(encoding="utf-8") != content
    ):
        old = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(old.encode()).hexdigest()
        write_text(directory, f"{version_directory(name)}/{digest}", old)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_json(directory: Path, name: str, value: object) -> None:
    write_text(directory, name, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_json(directory: Path, name: str) -> dict[str, JsonValue]:
    return JSON_OBJECT.validate_json(
        local_path(directory, name).read_text(encoding="utf-8")
    )


def save_run(directory: Path, run: Run) -> None:
    save_json(directory, "run.json", run.model_dump(mode="json"))


@contextmanager
def run_lock(directory: Path) -> Iterator[None]:
    with local_path(directory, ".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another process owns this run") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def trash_directory(root: Path) -> Path:
    """A sibling of runs/, never a location served as an active run."""
    return local_path(root.parent, "trash")


def move_run(source_root: Path, destination_root: Path, run_id: str) -> None:
    """Move the whole directory under its writer lock; never overwrite saved data."""
    source = run_directory(source_root, run_id)
    destination = run_directory(destination_root, run_id)
    if not local_path(source, "run.json").is_file():
        raise ValueError("Unknown run")
    with run_lock(source):
        if destination.exists():
            raise ValueError("A run with this ID already exists at the destination")
        destination_root.mkdir(parents=True, exist_ok=True)
        source.rename(destination)


def firecrawl_counts(directory: Path) -> FirecrawlCounts:
    if not local_path(directory, "debug/firecrawl-counts.json").exists():
        return FirecrawlCounts()
    return FirecrawlCounts.model_validate(
        read_json(directory, "debug/firecrawl-counts.json")
    )


def record_firecrawl_call(directory: Path, operation: Literal["scrape", "map"]) -> None:
    counts = firecrawl_counts(directory)
    if operation == "scrape":
        counts.scrape += 1
    else:
        counts.map += 1
    # Reserve before calling so failed requests also count across resume.
    save_json(directory, "debug/firecrawl-counts.json", counts.model_dump())


def version_directory(name: str) -> str:
    # Keep historical locations; encode new nested paths without underscore collisions.
    key = (
        "research_completion.json"
        if name == "research/completion.json"
        else quote(name, safe="!'()*")
    )
    return f"versions/{key}"
