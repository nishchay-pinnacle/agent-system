"""Product-research tool validation and explicit dispatch."""

from pathlib import Path

from pydantic import BaseModel, JsonValue, ValidationError

from research_agent.artifacts import ResearchArtifacts
from research_agent.errors import ToolInputError
from research_agent.models import (
    ContinuationArgs,
    FinishArgs,
    IndexArgs,
    Inputs,
    ListDocumentsArgs,
    QueryArgs,
    ReadArgs,
    ReadDocumentArgs,
    Run,
    Settings,
    SourceTitleArgs,
    WaitArgs,
    WriteDocumentArgs,
)
from research_agent.providers import Pages
from research_agent.sources import Sources


def tool_models(stage: str = "product_research") -> dict[str, type[BaseModel]]:
    if stage != "product_research":
        raise ValueError(
            "Historical workflow is view-only; start a new product-research run"
        )
    return {
        "read_page": ReadArgs,
        "build_site_index": IndexArgs,
        "query_site_index": QueryArgs,
        "list_documents": ListDocumentsArgs,
        "read_document": ReadDocumentArgs,
        "title_source": SourceTitleArgs,
        "write_document": WriteDocumentArgs,
        "wait_for_operator": WaitArgs,
        "request_continuation": ContinuationArgs,
        "finish_research": FinishArgs,
    }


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
            raise ToolInputError("Unknown product-research tool")
        try:
            args = models[name].model_validate_json(arguments)
        except ValidationError as exc:
            errors = "; ".join(
                error["msg"] for error in exc.errors(include_input=False)
            )
            raise ToolInputError(f"Invalid {name} arguments: {errors}") from exc
        if isinstance(args, WaitArgs):
            return {"question": args.question, "waiting": True}
        if isinstance(args, ContinuationArgs):
            return args.model_dump(mode="json")
        if isinstance(args, ReadArgs):
            return self.sources.read_page(args.url)
        if isinstance(args, WriteDocumentArgs):
            return self.artifacts.write_document(args.path, args.content)
        if isinstance(args, SourceTitleArgs):
            return self.sources.title_source(args.source_id, args.title)
        if isinstance(args, ReadDocumentArgs):
            return self.artifacts.read_document(args.path, args.offset, args.limit)
        if isinstance(args, ListDocumentsArgs):
            return self.artifacts.list_documents()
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
                args.profile, args.reason, args.unresolved_gaps
            )
        raise ToolInputError("Unsupported tool arguments")
