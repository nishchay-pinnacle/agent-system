"""One workflow, optional discovery, and explicit legacy execution boundaries."""

from pathlib import Path

import pytest
from test_research import ResearchModel
from test_runtime import FakeModel, FakePages, setup_run

from research_agent import main
from research_agent.agent import run_agent
from research_agent.conversation import Message
from research_agent.models import Run
from research_agent.storage import read_json, save_json
from research_agent.tools import ResearchTools
from research_agent.workspace import StartRequest, Workspace

START = [
    "start",
    "--company",
    "Example",
    "--product",
    "Widget",
    "--company-url",
    "https://example.com/",
    "--product-url",
    "https://example.com/product",
]


@pytest.mark.parametrize("first", ["map", "external", "profile"])
def test_flexible_order_and_finish_without_question_or_index_gates(
    tmp_path: Path, first: str
) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    steps = {
        "map": [("build_site_index", {"site_url": run.inputs.site_url})],
        "external": [("read_page", {"url": "https://independent.example/article"})],
        "profile": [
            (
                "write_document",
                {
                    "path": "profile.md",
                    "content": "Provisional scope; not yet verified.",
                },
            )
        ],
    }[first]
    steps += [
        ("read_page", {"url": run.inputs.product_url}),
        (
            "write_document",
            {
                "path": "profile.md",
                "content": "# Product\nVendor claim: exports require Pro. [S1]",
            },
        ),
        (
            "finish_research",
            {
                "reason": "Enough to explain the use case and guide the interview.",
                "unresolved_gaps": ["Buying authority remains uncertain."],
            },
        ),
    ]
    model = ResearchModel(steps)
    run_agent(
        directory,
        run,
        model,
        ResearchTools(directory, run.inputs, run.settings, pages, run),
    )
    assert (
        run.status == "complete"
        and run.stage == "product_research"
        and run.version == 4
    )
    assert not (directory / "questions.json").exists()
    assert (directory / "site_index.json").exists() == (first == "map")
    completion = read_json(directory, "research/completion.json")
    assert completion["unresolved_gaps"] == ["Buying authority remains uncertain."]
    assert model.requests[0]["tool_choice"] == "required"
    assert len(model.requests[0]["tools"]) == 9


@pytest.mark.parametrize("failure", ["blocked", "provider"])
def test_inaccessible_starting_page_recovers_with_other_evidence(
    tmp_path: Path, failure: str
) -> None:
    directory, run, _, pages = setup_run(tmp_path)
    pages.fail_url = run.inputs.company_url
    original = pages.scrape
    if failure == "provider":

        def scrape(url):
            if url == run.inputs.company_url:
                pages.scraped.append(url)
                raise RuntimeError("Provider unavailable")
            return original(url)

        pages.scrape = scrape
    model = ResearchModel(
        [
            ("read_page", {"url": run.inputs.company_url}),
            ("read_page", {"url": "https://example.com/useful"}),
            ("write_document", {"content": "# Product [S1]\nHomepage inaccessible."}),
            (
                "finish_research",
                {
                    "reason": "Useful product evidence supports an informed interview.",
                    "unresolved_gaps": ["Homepage inaccessible."],
                },
            ),
        ]
    )
    run_agent(
        directory,
        run,
        model,
        ResearchTools(directory, run.inputs, run.settings, pages, run),
    )
    assert run.status == "complete" and run.research_page_attempts == 2
    assert "recoverable" in str(model.requests[1]["input"])
    assert len(list((directory / "sources").glob("*.failed-*.json"))) == 1
    assert read_json(directory, "source_index.json") == {
        "S1": "https://example.com/useful"
    }


@pytest.mark.parametrize("custom", [False, True])
def test_cli_unified_allowances_and_fresh_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, custom: bool
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_MODEL", "explicit-test-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fake")
    monkeypatch.setenv("RESEARCH_MAX_MODEL_CALLS", "10")
    monkeypatch.setenv("RESEARCH_MAX_INPUT_BYTES", "96000")
    # Use the same deterministic scripted provider as the checkpoint regressions.
    from research_agent.models import Inputs

    inputs = Inputs(
        company="Example",
        product="Widget",
        company_url="https://example.com/",
        product_url="https://example.com/product",
    )
    model, pages = FakeModel(inputs), FakePages()
    monkeypatch.setattr(main, "OpenAIModel", lambda *args: model)
    monkeypatch.setattr(main, "FirecrawlPages", lambda *args: pages)
    extra = (
        [
            "--model-calls",
            "8",
            "--page-budget",
            "3",
            "--max-input-bytes",
            "180000",
            "--index-result-limit",
            "7",
        ]
        if custom
        else []
    )
    assert main.main([*START, *extra]) == 0
    directory = next((tmp_path / "data/runs").iterdir())
    run = Run.model_validate(read_json(directory, "run.json"))
    assert run.settings.max_model_calls == (8 if custom else 10)
    assert run.settings.max_input_bytes == (180000 if custom else 96000)
    assert run.settings.index_result_limit == (7 if custom else 20)
    assert run.research_page_budget == (3 if custom else 20)
    assert run.research_page_attempts == 2 and run.model_calls == 5
    assert not (directory / "research/start.json").exists()
    frozen = (directory / "system.md").read_bytes()
    assert main.main(["resume", "--run-id", directory.name]) == 0
    assert len(model.requests) == 5 and len(pages.scraped) == 2
    assert (directory / "system.md").read_bytes() == frozen


@pytest.mark.parametrize("version", [1, 2, 3])
def test_historical_runs_are_readable_but_never_execute_or_mutate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    from research_agent.conversation import messages
    from research_agent.dashboard import artifact_names, state

    directory, run, _, _ = setup_run(tmp_path)
    saved = run.model_dump(mode="json")
    saved.update(version=version, stage="orientation", status="waiting")
    save_json(directory, "run.json", saved)
    save_json(
        directory,
        "questions.json",
        {
            "questions": [
                {"id": "Q1", "question": "Historical question", "status": "open"}
            ]
        },
    )
    (directory / "profile.md").write_text("# Historical profile")
    before = {
        str(p.relative_to(directory)): p.read_bytes()
        for p in directory.rglob("*")
        if p.is_file()
    }
    assert state(directory)["questions"]["questions"][0]["id"] == "Q1"
    assert "profile.md" in artifact_names(directory) and messages(directory) == []
    manager = Workspace(tmp_path)
    for action in (
        lambda: manager.resume(run.run_id),
        lambda: manager.receive(run.run_id, Message(id="old", text="No execution")),
        lambda: manager.stop(run.run_id),
    ):
        with pytest.raises(ValueError, match="view"):
            action()
    monkeypatch.setenv("RESEARCH_DATA_DIR", str(tmp_path.parent))
    # Direct runtime must also refuse the old workflow before provider work.
    old = Run.model_validate(saved)
    with pytest.raises(ValueError, match="view-only"):
        run_agent(
            directory,
            old,
            FakeModel(run.inputs),
            ResearchTools(directory, run.inputs, run.settings, FakePages(), old),
        )
    assert not manager.workers
    after = {
        str(p.relative_to(directory)): p.read_bytes()
        for p in directory.rglob("*")
        if p.is_file()
    }
    assert after == before


def test_workspace_start_uses_one_allowance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, run, _, _ = setup_run(tmp_path)
    manager = Workspace(tmp_path)
    launches = []
    monkeypatch.setattr(manager, "resume", launches.append)
    request = StartRequest(inputs=run.inputs, settings=run.settings, page_budget=7)
    run_id = manager.create(request)
    saved = read_json(tmp_path / run_id, "run.json")
    assert saved["version"] == 4 and saved["stage"] == "product_research"
    assert (
        saved["research_page_budget"] == 7
        and saved["settings"]["max_model_calls"] == 30
    )
    assert launches == [run_id] and "workflow_intent" not in saved
