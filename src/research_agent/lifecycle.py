"""Frozen product-research instructions and explicit budget continuation."""

import time
from importlib.resources import files
from pathlib import Path

from research_agent.conversation import check_stop
from research_agent.events import Activity
from research_agent.models import (
    ContinuationArgs,
    ContinuationDecision,
    ContinuationRequest,
    FirecrawlCounts,
    Run,
)
from research_agent.storage import (
    local_path,
    read_json,
    save_json,
    save_run,
    write_text,
)
from research_agent.tools import ResearchTools


def initialize_prompts(directory: Path, run: Run) -> None:
    package = files("research_agent")
    system = package.joinpath("prompts/system.md").read_text()
    skill = package.joinpath("skills/research/SKILL.md").read_text()
    user = (
        package.joinpath("prompts/user.md")
        .read_text()
        .format(**run.inputs.model_dump())
    )
    save_json(
        directory,
        "debug/firecrawl-counts.json",
        FirecrawlCounts(complete_history=True).model_dump(),
    )
    # Freeze instructions with the run; resume never reloads current prompts.
    write_text(directory, "system.md", system + "\n\n" + skill)
    save_json(directory, "user.json", {"items": [{"role": "user", "content": user}]})


def await_continuation(
    directory: Path,
    run: Run,
    tools: ResearchTools,
    display: Activity,
    request_id: str,
    args: ContinuationArgs,
) -> None:
    pending = run.continuation
    if pending is None or pending.request_id != request_id:
        pending = ContinuationRequest(request_id=request_id, **args.model_dump())
        run.continuation = pending
    if pending.status == "applied":
        return
    run.status = "awaiting_continuation"
    save_run(directory, run)
    display.event("Paused", "Awaiting dashboard continuation approval")
    while True:
        check_stop(directory)
        path = local_path(directory, "continuation-decision.json")
        if path.exists():
            decision = ContinuationDecision.model_validate(
                read_json(directory, "continuation-decision.json")
            )
            if decision.request_id == request_id:
                if not decision.approve:
                    raise ValueError(
                        "Continuation declined; progress saved. Resume to reconsider."
                    )
                settings = run.settings.model_copy(
                    update={
                        "max_model_calls": run.settings.max_model_calls
                        + decision.additional_calls
                    }
                )
                settings = type(settings).model_validate(settings.model_dump())
                pages = run.research_page_budget + decision.additional_pages
                if pages > 10000:
                    raise ValueError("Invalid additional page allowance")
                run.settings = settings
                run.research_page_budget = pages
                tools.sources.settings = run.settings
                pending.status = "applied"
                run.status, run.error = "incomplete", None
                # Allowances and consumption marker are committed together.
                save_run(directory, run)
                return
        time.sleep(1)
