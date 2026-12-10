"""Shared source identity registration and upload evidence integrity."""

import fcntl
import hashlib
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from research_agent.storage import local_path, read_json, save_json, source_id


@contextmanager
def source_lock(directory: Path) -> Iterator[None]:
    # Separate, short-lived metadata lock: uploads never acquire the worker lock.
    with local_path(directory, ".sources.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def register_source(directory: Path, identity: str) -> str:
    with source_lock(directory):
        index = (
            read_json(directory, "source_index.json")
            if local_path(directory, "source_index.json").exists()
            else {}
        )
        short = next((key for key, value in index.items() if value == identity), None)
        if short is None:
            short = f"S{len(index) + 1}"
            index[short] = identity
            save_json(directory, "source_index.json", index)
        return short


def validate_upload(directory: Path, identity: str) -> bool:
    sid = source_id(identity)
    metadata = read_json(directory, f"sources/{sid}.json")
    reference = f"sources/{sid}.md"
    original = f"sources/{sid}.original"
    if (
        metadata.get("kind") != "upload"
        or metadata.get("identity") != identity
        or metadata.get("reference") != reference
        or metadata.get("original") != original
        or hashlib.sha256(local_path(directory, reference).read_bytes()).hexdigest()
        != metadata.get("cleaned_sha256")
        or hashlib.sha256(local_path(directory, original).read_bytes()).hexdigest()
        != metadata.get("original_sha256")
    ):
        raise ValueError("Uploaded source integrity check failed; restore run files")
    return True
