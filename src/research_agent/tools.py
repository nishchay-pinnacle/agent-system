"""Stage-scoped tool validation and explicit dispatch."""

from pathlib import Path

from pydantic import BaseModel, JsonValue, ValidationError

from research_agent.artifacts import ResearchArtifacts
from research_agent.errors import ToolInputError
from research_agent.models import (
    ContinuationArgs,
    FinishArgs,
    IndexArgs,
    Inputs,
    ProfileArgs,
    QueryArgs,
    QuestionIndex,
    ReadArgs,
    Run,
    Settings,
    WaitArgs,
)
from research_agent.providers import Pages
from research_agent.sources import Sources
from research_agent.urls import public_url


def tool_models(stage: str) -> dict[str, type[BaseModel]]:
    common: dict[str, type[BaseModel]] = {
        "request_continuation": ContinuationArgs,
        "wait_for_operator": WaitArgs,
        "read_page": ReadArgs,
        "update_profile": ProfileArgs,
        "update_questions": QuestionIndex,
    }
    if stage == "orientation":
        return {**common, "build_site_index": IndexArgs}
    if stage == "research":
        return {**common, "query_site_index": QueryArgs, "finish_research": FinishArgs}
    raise ValueError("Unsupported research stage")


class ResearchTools:
    def __init__(
        self,
        directory: Path,
        inputs: Inputs,
        settings: Settings,
        pages: Pages,
        run: Run | None = None,
    ) -> None:
        self.sources = Sources(directory, inputs, settings, pages, run)
        self.artifacts = ResearchArtifacts(self.sources)

    def execute(self, name: str, arguments: str) -> dict[str, JsonValue]:
        models = tool_models(self.sources.stage)
        if name not in models:
            raise ToolInputError(f"Tool is unavailable during {self.sources.stage}")
        try:
            args = models[name].model_validate_json(arguments)
            if isinstance(args, ReadArgs):
                args.url = public_url(args.url)
            elif isinstance(args, IndexArgs):
                args.site_url = public_url(args.site_url)
        except ValidationError as exc:
            errors = "; ".join(
                error["msg"] for error in exc.errors(include_input=False)
            )
            raise ToolInputError(f"Invalid {name} arguments: {errors}") from exc
        except ValueError as exc:
            raise ToolInputError(str(exc)) from exc
        if isinstance(args, WaitArgs):
            return {"question": args.question, "waiting": True}
        if isinstance(args, ContinuationArgs):
            return args.model_dump(mode="json")
        if isinstance(args, QuestionIndex):
            return self.artifacts.update_questions(args)
        if isinstance(args, ReadArgs):
            return self.sources.read_page(args.url)
        if isinstance(args, ProfileArgs):
            return self.artifacts.update_profile(args.content)
        if isinstance(args, IndexArgs):
            return self.sources.build_site_index(args.site_url)
        if isinstance(args, QueryArgs):
            return self.sources.query_site_index(
                args.query,
                args.url_contains,
                args.offset,
                args.limit,
                args.required_phrase,
            )
        if isinstance(args, FinishArgs):
            return self.artifacts.finish_research(
                args.reason, args.profile, args.question_index
            )
        raise ToolInputError("Unsupported tool arguments")
