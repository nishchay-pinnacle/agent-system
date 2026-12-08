"""Single-agent research using fake providers and real saved runs/checkpoints."""

import json
from pathlib import Path

import pytest
from pydantic import JsonValue
from test_runtime import FakePages, setup_run

from research_agent.agent import run_agent
from research_agent.errors import ToolInputError
from research_agent.models import Capture, Entry, Run
from research_agent.providers import CREATE_PARAMS
from research_agent.storage import read_json, save_run, source_id
from research_agent.tools import ResearchTools


class CompanyPages(FakePages):
    def scrape(self, url: str) -> Capture:
        self.scraped.append(url)
        if self.fail_url == url:
            raise RuntimeError("Temporary provider outage")
        if url.endswith("/blocked"):
            return Capture(markdown="Access denied", status_code=403)
        if url.endswith("/media"):
            return Capture(markdown="Not HTML", content_type="application/pdf")
        if url.endswith("/redirect"):
            return Capture(
                markdown="Redirect evidence",
                final_url="https://unrelated.test/destination",
            )
        return Capture(
            markdown=f"# Full evidence for {url}\nExports require Pro; region constraints apply.\n"
            "[Linked company page](/linked)\n"
            "[External documentation](https://docs.vendor.test/api)\n"
            "[Not automatically authorized](https://docs.vendor.test/other)\n"
            if url == "https://docs.vendor.test/api"
            else f"# Full evidence for {url}\nExports require Pro; region constraints apply.\n"
            "[Linked company page](https://example.com/linked)\n"
            "[External documentation](https://docs.vendor.test/api)\n"
            "[Spec](https://example.com/spec.pdf)\n",
            final_url=url,
            content_type="text/html",
        )

    def map(self, url: str) -> list[Entry]:
        self.mapped.append(url)
        return [
            Entry(
                url="https://example.com/docs",
                title="Product API guide",
                description="Install securely",
            ),
            Entry(
                url="https://example.com/docs/install",
                title="Install guide",
                description="Product API steps",
            ),
            Entry(
                url="https://help.example.com/guide",
                title="Support",
                description="Product API help",
            ),
            Entry(url="https://example.com/blocked", title="Blocked"),
            Entry(url="https://example.com/media", title="Media"),
            Entry(url="https://example.com/redirect", title="Redirect"),
            Entry(url="https://unrelated.test/", title="External index result"),
        ]


class ResearchModel:
    def __init__(self, steps: list[tuple[str, dict[str, object]]]) -> None:
        self.steps = steps
        self.requests: list[dict[str, JsonValue]] = []

    def generate(self, request: dict[str, JsonValue]) -> dict[str, JsonValue]:
        CREATE_PARAMS.validate_python(request)
        self.requests.append(request)
        items = request["input"]
        assert isinstance(items, list)
        completed = sum(
            isinstance(item, dict)
            and item.get("type") == "function_call_output"
            and str(item.get("call_id", "")).startswith("research-")
            for item in items
        )
        assert completed < len(self.steps), "Unexpected extra model call"
        name, arguments = self.steps[completed]
        if name == "finish_research":
            arguments = {
                "profile": "profile.md",
                "unresolved_gaps": ["Regional availability"],
                **arguments,
            }
        if name == "write_document":
            arguments = {"path": "profile.md", **arguments}
        return {
            "status": "completed",
            "usage": {"input_tokens": 100, "output_tokens": 20},
            "output": [
                {
                    "type": "function_call",
                    "call_id": f"research-{completed}",
                    "name": name,
                    "arguments": json.dumps(arguments),
                }
            ],
        }


def prepared_run(tmp_path: Path) -> tuple[Path, Run, CompanyPages]:
    directory, run, _, _ = setup_run(tmp_path)
    pages = CompanyPages()
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    for url in run.inputs.urls:
        tools.sources.read_page(url)
    tools.artifacts.write_document(
        "profile.md", "# Provisional product profile [S1] [S2]"
    )
    tools.sources.build_site_index(run.inputs.site_url)
    save_run(directory, run)
    return directory, run, pages


def enter(
    directory: Path,
    run: Run,
    pages: CompanyPages,
    calls: int = 12,
    budget: int = 6,
    allowance: int = 96000,
) -> ResearchTools:
    run.settings.max_model_calls = calls
    run.settings.max_input_bytes = allowance
    run.research_page_budget = run.research_page_attempts + budget
    save_run(directory, run)
    return ResearchTools(directory, run.inputs, run.settings, pages, run)


def profile(url: str, title: str = "Supported profile") -> str:
    return f"# {title}\nExports require Pro. Regional availability remains unresolved.\n[S1]"


def test_index_search_phrases_paths_pagination_and_cache_indicators(
    tmp_path: Path,
) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    first = tools.sources.query_site_index('"PRODUCT api"', limit=2)
    assert first["total_matches"] == 3 and first["returned_matches"] == 2
    assert first["next_offset"] == 2 and first["has_more"] is True
    assert [entry["url"] for entry in first["matches"]] == [
        "https://example.com/docs",
        "https://example.com/docs/install",
    ]
    second = tools.sources.query_site_index('"product api"', offset=2, limit=2)
    assert second["returned_matches"] == 1 and second["next_offset"] is None
    assert tools.sources.query_site_index("missing") == {
        "matches": [],
        "total_matches": 0,
        "returned_matches": 0,
        "offset": 0,
        "limit": 20,
        "next_offset": None,
        "has_more": False,
        "evidence": "Discovery leads only; read selected HTML pages before citing",
    }
    filtered = tools.sources.query_site_index("install guide", url_contains="/DOCS")
    assert filtered["returned_matches"] == 2
    before = len(pages.scraped)
    assert all(not entry["already_saved"] for entry in first["matches"])
    assert len(pages.scraped) == before
    tools.sources.read_page("https://example.com/docs")
    assert (
        tools.sources.query_site_index("", url_contains="/docs")["matches"][0][
            "already_saved"
        ]
        is True
    )
    tools.sources.read_page("https://example.com/docs")
    assert len(pages.scraped) == before + 1 and run.research_page_attempts == 3
    with pytest.raises(ValueError):
        tools.execute("query_site_index", '{"query":"", "limit":51}')
    with pytest.raises(ToolInputError, match="Unclosed quote"):
        tools.sources.query_site_index('"unterminated')


def test_unsupported_blocked_pages_and_persisted_fetch_budget(tmp_path: Path) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages, budget=2)
    before = len(pages.scraped)
    assert (
        tools.sources.read_page("https://example.com/spec.pdf")["recoverable"] is True
    )
    assert len(pages.scraped) == before and run.research_page_attempts == 2
    for url in ("https://example.com/blocked", "https://example.com/media"):
        result = tools.sources.read_page(url)
        assert result["recoverable"] is True and "source" not in result
        assert (directory / result["capture"]).exists()
    assert run.research_page_attempts == 4
    reopened = Run.model_validate(read_json(directory, "run.json"))
    fresh = ResearchTools(
        directory, reopened.inputs, reopened.settings, pages, reopened
    )
    with pytest.raises(RuntimeError, match="page budget exhausted"):
        fresh.sources.read_page("https://example.com/docs")
    assert len(pages.scraped) == before + 2
    # Already saved starting sources remain readable even at the page budget.
    assert fresh.sources.read_page(run.inputs.company_url)["source"]
    assert reopened.research_page_attempts == 4


def test_research_integrity_and_citation_validation(tmp_path: Path) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    tools.sources.read_page("https://example.com/docs")
    supported = profile("https://example.com/docs") + " [S3]"
    tools.artifacts.write_document("profile.md", supported)
    with pytest.raises(ToolInputError, match="not saved evidence"):
        tools.artifacts.write_document(
            "profile.md", "[Invented](sources/s_0000000000000000.md)"
        )
    with pytest.raises(ToolInputError, match="Invalid local source citation"):
        tools.artifacts.write_document("profile.md", "[Escape](../sources/other.md)")
    assert (directory / "profile.md").read_text() == supported
    source = directory / f"sources/{source_id('https://example.com/docs')}.md"
    source.write_text("corrupted")
    before = len(pages.scraped)
    with pytest.raises(ValueError, match="invalid hash"):
        tools.sources.read_page("https://example.com/docs")
    with pytest.raises(ValueError, match="invalid hash"):
        tools.artifacts.write_document("profile.md", supported)
    assert len(pages.scraped) == before


@pytest.mark.parametrize("turn", [0, 1, 2])
@pytest.mark.parametrize("saved_result", [False, True])
def test_research_reuses_successful_work_across_interruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, turn: int, saved_result: bool
) -> None:
    from research_agent import agent

    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    steps = [
        ("read_page", {"url": "https://example.com/docs"}),
        ("write_document", {"content": profile("https://example.com/docs")}),
        ("finish_research", {"reason": "Remaining questions need an interview"}),
    ]
    model = ResearchModel(steps)
    save = agent.save_json

    def interrupt(directory: Path, name: str, value: object) -> None:
        if name == f"debug/turn-{turn:04d}.tool.json":
            if saved_result:
                save(directory, name, value)
            raise OSError("tool checkpoint interruption")
        save(directory, name, value)

    with monkeypatch.context() as patch:
        patch.setattr(agent, "save_json", interrupt)
        with pytest.raises(OSError, match="tool checkpoint interruption"):
            run_agent(directory, run, model, tools)
    assert run.status == "incomplete" and len(model.requests) == turn + 1
    assert run.research_page_attempts == 3
    reopened = Run.model_validate(read_json(directory, "run.json"))
    fresh_model, fresh_pages = ResearchModel(steps), CompanyPages()
    run_agent(
        directory,
        reopened,
        fresh_model,
        ResearchTools(directory, reopened.inputs, reopened.settings, fresh_pages),
    )
    assert reopened.status == "complete" and reopened.model_calls == 3
    assert len(fresh_model.requests) == 2 - turn
    assert reopened.research_page_attempts == 3 and not fresh_pages.scraped
    assert (directory / "profile.md").read_text() == steps[1][1]["content"]
    assert (directory / "research/completion.json").is_file()


def test_failed_profile_save_replays_without_advancing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from research_agent import artifacts as tools_module

    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    initial = (directory / "profile.md").read_bytes()
    steps = [
        (
            "write_document",
            {"content": profile(run.inputs.company_url, "New revision")},
        ),
        ("finish_research", {"reason": "Public evidence exhausted"}),
    ]
    model = ResearchModel(steps)
    write = tools_module.write_text

    def fail(directory: Path, name: str, content: str) -> None:
        if name == "profile.md":
            raise OSError("disk unavailable")
        write(directory, name, content)

    with monkeypatch.context() as patch:
        patch.setattr(tools_module, "write_text", fail)
        with pytest.raises(OSError, match="disk unavailable"):
            run_agent(directory, run, model, tools)
    assert (directory / "profile.md").read_bytes() == initial
    assert not (directory / "debug/turn-0000.tool.json").exists()
    assert not (directory / "research/completion.json").exists()
    reopened = Run.model_validate(read_json(directory, "run.json"))
    fresh_model = ResearchModel(steps)
    run_agent(
        directory,
        reopened,
        fresh_model,
        ResearchTools(directory, reopened.inputs, reopened.settings, CompanyPages()),
    )
    assert len(fresh_model.requests) == 1 and reopened.status == "complete"
    assert (directory / "profile.md").read_text() == steps[0][1]["content"]


@pytest.mark.parametrize("limit", ["calls", "pages", "context"])
def test_exhaustion_preserves_incomplete_research(tmp_path: Path, limit: str) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages, calls=1 if limit == "calls" else 12, budget=1)
    steps = [
        ("read_page", {"url": "https://example.com/docs"}),
        ("read_page", {"url": "https://example.com/linked"}),
        ("finish_research", {"reason": "Done"}),
    ]
    model = ResearchModel(steps)
    if limit == "context":
        run.settings.max_input_bytes = 1000
    with pytest.raises(
        (ValueError, RuntimeError),
        match={
            "calls": "Model-call limit exhausted",
            "pages": "page budget exhausted",
            "context": "Nothing truncated",
        }[limit],
    ):
        run_agent(directory, run, model, tools)
    assert run.status == "incomplete"
    assert not (directory / "research/completion.json").exists()
    assert len(model.requests) == {"calls": 1, "pages": 2, "context": 0}[limit]
    assert all(request["truncation"] == "disabled" for request in model.requests)
    reopened = Run.model_validate(read_json(directory, "run.json"))
    reopened.settings.max_model_calls = 20
    reopened.settings.max_input_bytes = 96000
    reopened.research_page_budget = 5
    fresh_model = ResearchModel(steps)
    run_agent(
        directory,
        reopened,
        fresh_model,
        ResearchTools(directory, reopened.inputs, reopened.settings, CompanyPages()),
    )
    assert reopened.status == "complete" and reopened.research_page_attempts == 4


def test_search_any_terms_ranking_phrase_and_full_url(tmp_path: Path) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    result = tools.sources.query_site_index("support install absent")
    assert result["total_matches"] == 3
    assert (
        tools.sources.query_site_index(
            "support missing", url_contains="help.example.com"
        )["total_matches"]
        == 1
    )
    assert (
        tools.sources.query_site_index(
            "product install", required_phrase="install securely"
        )["total_matches"]
        == 1
    )
    ranked = tools.sources.query_site_index("install guide securely")
    assert ranked["matches"][0]["url"] == "https://example.com/docs"


def test_blocked_layout_without_heading_and_legitimate_mentions() -> None:
    from research_agent.sources import evidence_problem

    assert evidence_problem(
        Capture(
            html="<title>Access denied</title><main><p>Access denied. Verify you are human.</p></main>"
        )
    )
    assert (
        evidence_problem(
            Capture(
                html="<title>Permissions guide</title><main><article>When access denied appears, contact your administrator.</article></main>"
            )
        )
        is None
    )


@pytest.mark.parametrize("offset", [3, 50])
def test_index_out_of_range_reports_matches_without_reset(
    tmp_path: Path, offset: int
) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    before = list(pages.scraped)
    result = tools.sources.query_site_index("product api", offset=offset, limit=2)
    assert result == {
        "matches": [],
        "total_matches": 3,
        "returned_matches": 0,
        "offset": offset,
        "limit": 2,
        "next_offset": None,
        "has_more": False,
        "evidence": "Discovery leads only; read selected HTML pages before citing",
        "message": f"3 matches exist, but offset {offset} skips them all. Retry this search with offset 0.",
    }
    empty = tools.sources.query_site_index("absent", offset=offset, limit=2)
    assert "message" not in empty
    assert empty["total_matches"] == empty["returned_matches"] == 0
    assert empty["matches"] == [] and empty["offset"] == offset
    assert empty["next_offset"] is None and empty["has_more"] is False
    assert pages.scraped == before


def test_short_citation_markers_and_ordinary_brackets(tmp_path: Path) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    tools.sources.validate_citations("Supported [S1] and [S2].")
    with pytest.raises(ToolInputError, match="Citation S999 is not saved evidence"):
        tools.sources.validate_citations("Unknown [S999].")
    for marker in ("[S999x]", "[S0]", "[S01]"):
        with pytest.raises(ToolInputError) as error:
            tools.sources.validate_citations(f"Claim {marker}.")
        assert f"Invalid source marker {marker}" in str(error.value)
        assert "expected [S1]" in str(error.value)
    tools.sources.validate_citations(
        "[Note] [Supported platforms] [S3 storage] [2026] "
        "[Docs](https://example.com/docs) [S999x](https://example.com/) "
        "[S0][reference]\n\n[reference]: https://example.com/"
    )


def test_dashboard_continuation_reopens_checkpoint_and_retains_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from research_agent.storage import save_json

    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages, calls=1)
    steps = [
        (
            "request_continuation",
            {
                "reason": "Resolve Q1",
                "unresolved_questions": ["Q1"],
                "next_steps": "Review saved evidence",
                "additional_calls": 2,
                "additional_pages": 0,
            },
        ),
        ("finish_research", {"reason": "Public evidence exhausted"}),
    ]
    model = ResearchModel(steps)

    def interrupt(seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("research_agent.lifecycle.time.sleep", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run_agent(directory, run, model, tools)
    saved = Run.model_validate(read_json(directory, "run.json"))
    assert saved.status == "awaiting_continuation"
    assert saved.model_calls == 1
    assert saved.continuation is not None
    save_json(
        directory,
        "continuation-decision.json",
        {
            "request_id": saved.continuation.request_id,
            "approve": True,
            "additional_calls": 2,
            "additional_pages": 0,
        },
    )
    fresh = ResearchModel(steps)
    run_agent(
        directory,
        saved,
        fresh,
        ResearchTools(directory, saved.inputs, saved.settings, pages, saved),
    )
    assert saved.status == "complete"
    assert saved.settings.max_model_calls == 3
    assert saved.model_calls == 2
    assert len(fresh.requests) == 1
    history = str(fresh.requests[0]["input"])
    assert "Resolve Q1" in history and "Target campaign product: Widget" in history
    assert (
        "Provisional product profile" not in history
    )  # Saved documents are not injected memory.
    assert "calls_remaining_including_this_response" in history
    assert "approved" in history
    # Reopening a completed checkpoint cannot consume the same approval twice.
    reopened = Run.model_validate(read_json(directory, "run.json"))
    run_agent(
        directory,
        reopened,
        ResearchModel(steps),
        ResearchTools(directory, reopened.inputs, reopened.settings, pages, reopened),
    )
    assert reopened.settings.max_model_calls == 3


def test_continuation_decline_preserves_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from research_agent.storage import save_json

    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages, calls=1)
    model = ResearchModel(
        [
            (
                "request_continuation",
                {
                    "reason": "More evidence needed",
                    "unresolved_questions": ["Q1"],
                    "next_steps": "Read documentation",
                    "additional_calls": 2,
                    "additional_pages": 1,
                },
            )
        ]
    )

    def decline(seconds: float) -> None:
        assert run.continuation is not None
        save_json(
            directory,
            "continuation-decision.json",
            {
                "request_id": run.continuation.request_id,
                "approve": False,
                "additional_calls": 2,
                "additional_pages": 1,
            },
        )

    monkeypatch.setattr("research_agent.lifecycle.time.sleep", decline)
    with pytest.raises(ValueError, match="declined"):
        run_agent(directory, run, model, tools)
    assert run.status == "awaiting_continuation"
    assert run.settings.max_model_calls == 1
    assert (directory / "profile.md").exists()
    assert not (directory / "research/completion.json").exists()


def test_continuation_approval_wakes_running_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from research_agent.storage import save_json

    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages, calls=1, budget=1)
    model = ResearchModel(
        [
            (
                "request_continuation",
                {
                    "reason": "Resolve remaining questions",
                    "unresolved_questions": ["Q1"],
                    "next_steps": "Review sources",
                    "additional_calls": 2,
                    "additional_pages": 1,
                },
            ),
            ("finish_research", {"reason": "Public evidence exhausted"}),
        ]
    )

    def approve(seconds: float) -> None:
        assert len(model.requests) == 1  # Waiting makes no further provider calls.
        assert run.continuation is not None
        save_json(
            directory,
            "continuation-decision.json",
            {
                "request_id": run.continuation.request_id,
                "approve": True,
                "additional_calls": 3,
                "additional_pages": 2,  # User edits the proposal.
            },
        )

    monkeypatch.setattr("research_agent.lifecycle.time.sleep", approve)
    run_agent(directory, run, model, tools)
    assert run.status == "complete" and len(model.requests) == 2
    assert run.settings.max_model_calls == 4 and run.research_page_budget == 5
    assert run.settings.max_input_bytes == 96000
