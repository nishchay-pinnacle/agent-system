"""Exact tool schemas and full-history model request assembly."""

from pathlib import Path

from pydantic import BaseModel, JsonValue, TypeAdapter

from research_agent.models import Run
from research_agent.storage import JSON_OBJECT, local_path, read_json
from research_agent.tools import tool_models

JSON_ITEMS = TypeAdapter(list[dict[str, JsonValue]])


def tool_schema(model: type[BaseModel]) -> dict[str, JsonValue]:
    schema = JSON_OBJECT.validate_python(model.model_json_schema())

    def strict(value: JsonValue) -> None:
        if isinstance(value, dict):
            properties = value.get("properties")
            if isinstance(properties, dict):
                value["required"] = list(properties)
            value.pop("default", None)
            for child in value.values():
                strict(child)
        elif isinstance(value, list):
            for child in value:
                strict(child)

    strict(schema)
    return schema


def definitions(stage: str = "product_research") -> list[dict[str, JsonValue]]:
    return [
        {
            "type": "function",
            "name": name,
            "description": {
                "wait_for_operator": "Ask for needed operator input and pause until a new message arrives. Ordinary answers can end with assistant text alone.",
                "request_continuation": "Pause for dashboard approval of additional calls/pages. Explain why more research is worthwhile, unresolved questions, and next steps. Use before exhausting the allowance if completion is not justified.",
                "read_page": "Read a relevant public HTML URL, including external pages. Returns full cleaned evidence and a stable saved source reference; cached reads avoid another fetch. No web search, PDF or media support.",
                "list_documents": "Discover saved research documents with revisions and saved source references. Documents are durable working material, not automatically injected memory.",
                "read_document": "Read saved evidence or a document without fetching. Character offsets and remaining content are returned; continue reading when needed.",
                "title_source": "Optionally assign a concise display title after reading a source; changes only title metadata.",
                "write_document": "Write/replace profile.md or an optional Markdown file inside artifacts/. Validates source references and preserves the previous revision.",
                "build_site_index": "Optionally map the company root for discovery leads; returns counts and limitations. No profile prerequisite.",
                "query_site_index": "Search any query term across URL/title/description; rank by matched terms then URL. Optional required_phrase and url_contains constrain results. Empty query browses. Paginated discovery only.",
                "finish_research": "Finish using the saved profile.md revision. Explain sufficiency for an informed client interview and later search-market research, and record consequential unresolved gaps. Include a concise summary in the sufficiency explanation; the result and unresolved gaps are shown directly in chat. Does not rewrite the profile.",
            }[name],
            "strict": True,
            "parameters": tool_schema(schema),
        }
        for name, schema in tool_models(stage).items()
    ]


def assemble_request(
    directory: Path, run: Run, history: list[str]
) -> dict[str, JsonValue]:
    items: list[dict[str, JsonValue]] = []
    for reference in history:
        saved_items = JSON_ITEMS.validate_python(
            read_json(directory, reference)["items"]
        )
        items.extend(
            {key: value for key, value in item.items() if value is not None}
            for item in saved_items
        )
    instructions = local_path(directory, "system.md").read_text()
    if run.followup:
        instructions += "\nThis is an explicit follow-up interaction. Prior completed artifacts remain saved. A conversational answer needs no new research, document edits, or finish_research call. Finish requested further research explicitly."
    return {
        "model": run.settings.model,
        "instructions": instructions,
        "input": list(items),
        "tools": list(definitions(run.stage)),
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "max_output_tokens": run.settings.output_tokens,
        "truncation": "disabled",
    }
