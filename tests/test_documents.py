"""Restricted documents, source integrity, revisions and explicit completion."""

import hashlib
import json
from pathlib import Path

import pytest
from test_research import ResearchModel
from test_runtime import FakePages, setup_run

from research_agent.agent import run_agent
from research_agent.errors import ToolInputError
from research_agent.models import Capture, Run
from research_agent.storage import read_json, save_run, version_directory
from research_agent.tools import ResearchTools


def test_documents_discovery_reading_and_collision_free_history(tmp_path: Path) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    assert tools.execute("list_documents", "{}") == {
        "documents": [],
        "sources": [],
        "source_details": [],
    }
    source = tools.sources.read_page(run.inputs.product_url)
    assert (
        tools.artifacts.read_document(source["source"])["content"] == source["content"]
    )
    assert len(pages.scraped) == 1
    for name in [
        "profile.md",
        "artifacts/interview.md",
        "artifacts/a_b/c.md",
        "artifacts/a/b_c.md",
    ]:
        first = tools.execute(
            "write_document", json.dumps({"path": name, "content": "Original [S1]"})
        )
        second = tools.artifacts.write_document(name, "Revised [S1]")
        assert first["revision"] == hashlib.sha256(b"Original [S1]").hexdigest()
        assert (directory / second["previous_version"]).read_text() == "Original [S1]"
        assert second["previous_revision"] == first["revision"]
        assert tools.artifacts.read_document(name)["content"] == "Revised [S1]"
        assert (
            tools.artifacts.write_document(name, "Revised [S1]")["previous_version"]
            is None
        )
    assert version_directory("artifacts/a_b/c.md") != version_directory(
        "artifacts/a/b_c.md"
    )
    listing = tools.artifacts.list_documents()
    assert len(listing["documents"]) == 4 and listing["sources"] == [source["source"]]
    save_run(directory, run)
    reopened = Run.model_validate(read_json(directory, "run.json"))
    fresh = ResearchTools(
        directory, reopened.inputs, reopened.settings, FakePages(), reopened
    )
    assert fresh.artifacts.list_documents() == listing
    assert (
        fresh.artifacts.read_document(source["source"])["content"] == source["content"]
    )


@pytest.mark.parametrize(
    "name",
    [
        "../profile.md",
        "/tmp/profile.md",
        "artifacts/../system.md",
        "artifacts/../../outside.md",
        "sources/evil.md",
        "system.md",
        "run.json",
        "questions.json",
        "artifacts/run.json",
        "debug/note.md",
        "checkpoints.sqlite",
        "artifacts//a.md",
        "artifacts/./a.md",
    ],
)
def test_protected_writes_are_rejected(tmp_path: Path, name: str) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    before = (directory / "system.md").read_bytes()
    with pytest.raises(ToolInputError):
        tools.artifacts.write_document(name, "Do not save")
    assert (directory / "system.md").read_bytes() == before


def test_document_symlinks_invalid_citations_and_missing_reads(tmp_path: Path) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    with pytest.raises(ToolInputError, match="does not exist"):
        tools.artifacts.read_document("profile.md")
    with pytest.raises(ToolInputError, match="not saved evidence"):
        tools.artifacts.write_document("artifacts/notes.md", "Invented [S99]")
    assert not (directory / "artifacts/notes.md").exists()
    (directory / "artifacts").mkdir()
    (directory / "artifacts/escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ToolInputError, match="symlinks"):
        tools.artifacts.write_document("artifacts/escape/outside.md", "No")
    (directory / "profile.md").symlink_to(tmp_path / "outside.md")
    with pytest.raises(ToolInputError, match="symlinks"):
        tools.artifacts.write_document("profile.md", "No")
    assert not (tmp_path / "outside.md").exists()


@pytest.mark.parametrize("content", [None, "", "  \n", "Unsupported [S99]"])
def test_finish_rejects_missing_empty_or_invalid_profile(
    tmp_path: Path, content: str | None
) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    if content is not None:
        (directory / "profile.md").write_text(content)
    with pytest.raises(ToolInputError):
        tools.artifacts.finish_research(
            "profile.md", "Sufficient understanding", ["Unresolved pricing"]
        )
    assert not (directory / "research/completion.json").exists()


def test_completion_is_bound_to_revision_and_does_not_rewrite_profile(
    tmp_path: Path,
) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    result = tools.artifacts.write_document(
        "profile.md", "# Provisional\nNo verified product claims yet; interview needed."
    )
    before = (directory / "profile.md").stat().st_mtime_ns
    with pytest.raises(ToolInputError):
        tools.execute(
            "finish_research",
            json.dumps({"profile": "profile.md", "reason": " ", "unresolved_gaps": []}),
        )
    finished = tools.artifacts.finish_research(
        "profile.md",
        "Enough to structure the interview; confidence is limited.",
        ["Claims still need verification"],
    )
    assert finished["revision"] == result["revision"] and tools.artifacts.complete()
    assert (directory / "profile.md").stat().st_mtime_ns == before
    assert not (directory / "site_index.json").exists()
    tools.artifacts.write_document("profile.md", "# Changed understanding")
    assert not tools.artifacts.complete()


def test_public_urls_redirects_and_missing_index(tmp_path: Path) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    with pytest.raises(ToolInputError, match="build_site_index"):
        tools.execute("query_site_index", '{"query":"product"}')
    for url in [
        "https://example.com/unindexed",
        "https://external.example/docs",
        "https://another.example/from-external",
    ]:
        assert tools.sources.read_page(url)["source_id"]
    count = run.research_page_attempts
    for url in [
        "http://127.0.0.1/private",
        "http://localhost/",
        "http://10.0.0.1/",
        "https://user:pass@example.com/",
    ]:
        with pytest.raises(ToolInputError):
            tools.sources.read_page(url)
    assert run.research_page_attempts == count
    pages.scrape = lambda url: Capture(
        markdown="Evidence at public redirect",
        final_url="https://external.example/redirected",
    )
    assert tools.sources.read_page("https://example.com/redirect")["source_id"]
    pages.scrape = lambda url: Capture(
        markdown="Private redirect", final_url="http://127.0.0.1/private"
    )
    blocked = tools.sources.read_page("https://example.com/bad-redirect")
    assert (
        blocked["recoverable"]
        and "Redirect" in blocked["error"]
        and "source_id" not in blocked
    )
    assert (directory / blocked["capture"]).exists()


def test_tool_error_can_be_corrected_after_checkpoint_resume(tmp_path: Path) -> None:
    directory, run, _, pages = setup_run(tmp_path, max_model_calls=1)
    steps = [
        ("write_document", {"content": "Invalid [S99]"}),
        (
            "write_document",
            {"content": "# Preliminary\nImportant facts still need verification."},
        ),
        (
            "finish_research",
            {"reason": "Prepared interview directions with explicit limits"},
        ),
    ]
    with pytest.raises(ValueError, match="limit exhausted"):
        run_agent(
            directory,
            run,
            ResearchModel(steps),
            ResearchTools(directory, run.inputs, run.settings, pages, run),
        )
    assert not (directory / "profile.md").exists()
    reopened = Run.model_validate(read_json(directory, "run.json"))
    reopened.settings.max_model_calls = 3
    model = ResearchModel(steps)
    run_agent(
        directory,
        reopened,
        model,
        ResearchTools(directory, run.inputs, reopened.settings, pages, reopened),
    )
    assert "not saved evidence" in str(model.requests[0])
    assert reopened.status == "complete" and reopened.model_calls == 3
