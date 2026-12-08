"""Frozen instructions and durable orientation-to-research transitions."""

import time
from importlib.resources import files
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import TypeAdapter

from research_agent.conversation import check_stop
from research_agent.events import Activity
from research_agent.models import (
    RESEARCH_RECEIPT,
    ContinuationArgs,
    ContinuationDecision,
    ContinuationRequest,
    FirecrawlCounts,
    ResearchStart,
    Run,
    Settings,
)
from research_agent.storage import (
    RESEARCH_START,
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
    skill = package.joinpath("skills/orientation/SKILL.md").read_text()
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
    # Freeze loaded instructions so resume uses the same task and skill.
    write_text(directory, "system.md", system + "\n\n" + skill)
    save_json(directory, "user.json", {"items": [{"role": "user", "content": user}]})


def load_research_start(directory: Path, run: Run) -> ResearchStart:
    saved = read_json(directory, RESEARCH_START)
    if saved.get("version") != 3:
        raise ValueError("Unsupported research context version; preserve run files")
    start = ResearchStart.model_validate(saved)
    if (
        start.original_run.run_id != run.run_id
        or start.original_run.inputs != run.inputs
        or start.original_run.stage != "orientation"
        or start.original_run.status != "complete"
        or start.receipt != RESEARCH_RECEIPT
    ):
        raise ValueError("Research context does not match this completed orientation")
    return start


def activate_research(directory: Path, run: Run) -> ResearchStart:
    start = load_research_start(directory, run)
    if run.stage == "orientation":
        if (
            run.status != "complete"
            or run.model_calls != start.original_run.model_calls
        ):
            raise ValueError(
                "Cannot activate research from changed/incomplete orientation"
            )
        run.settings = Settings.model_validate(
            {
                **start.original_run.settings.model_dump(),
                "max_model_calls": start.original_run.model_calls + start.model_calls,
                "max_input_bytes": start.max_input_bytes,
                "index_result_limit": start.index_result_limit,
            }
        )
        run.stage, run.status, run.error = "research", "incomplete", None
        run.interaction, run.waiting, run.followup = 0, False, False
        run.research_page_budget = start.page_budget
        save_run(directory, run)
    return start


def begin_research(
    directory: Path,
    run: Run,
    tools: ResearchTools,
    *,
    model_calls: int,
    page_budget: int,
    max_input_bytes: int,
    index_result_limit: int = 20,
) -> None:
    if run.version != 3:
        raise ValueError("Legacy runs cannot resume under new schemas; start a new run")
    if run.stage != "orientation" or run.status != "complete":
        raise ValueError(
            "Research requires a completed orientation; use resume for an existing research stage"
        )
    if not tools.artifacts.complete():
        raise ValueError(
            "Orientation artifacts are incomplete; restore them before research"
        )
    if not local_path(directory, RESEARCH_START).exists():
        package = files("research_agent")
        with SqliteSaver.from_conn_string(
            str(
                local_path(
                    directory,
                    f"conversation/{run.stage}-session-{run.interaction}/checkpoints.sqlite"
                    if run.interaction
                    else "checkpoints.sqlite",
                )
            )
        ) as saver:
            checkpoint = saver.get({"configurable": {"thread_id": run.run_id}})
        if checkpoint is None:
            raise ValueError("Orientation checkpoint missing; restore run files")
        history = TypeAdapter(list[str]).validate_python(
            checkpoint["channel_values"]["history"]
        )
        start = ResearchStart(
            original_run=run.model_copy(deep=True),
            system=package.joinpath("prompts/system.md").read_text()
            + "\n\n"
            + package.joinpath("skills/research/SKILL.md").read_text(),
            history=history,
            model_calls=model_calls,
            page_budget=page_budget,
            max_input_bytes=max_input_bytes,
            index_result_limit=index_result_limit,
        )
        # Validate the cumulative limit before persisting the transition intent.
        run.settings.model_validate(
            {
                **run.settings.model_dump(),
                "max_model_calls": run.model_calls + model_calls,
            }
        )
        save_json(directory, RESEARCH_START, start.model_dump(mode="json"))
    else:
        start = load_research_start(directory, run)
        if (
            start.model_calls,
            start.page_budget,
            start.max_input_bytes,
            start.index_result_limit,
        ) != (model_calls, page_budget, max_input_bytes, index_result_limit):
            raise ValueError(
                "Research transition already prepared with different allowances; use resume"
            )
    activate_research(directory, run)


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
                if pages > 10000 or (
                    run.stage != "research" and decision.additional_pages
                ):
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
