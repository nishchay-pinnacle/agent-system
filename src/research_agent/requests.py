"""Exact tool schemas and full-history model request assembly."""

from pathlib import Path

from pydantic import BaseModel, JsonValue, TypeAdapter

from research_agent.models import ResearchStart, Run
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


def definitions(stage: str = "orientation") -> list[dict[str, JsonValue]]:
    return [
        {
            "type": "function",
            "name": name,
            "description": {
                "wait_for_operator": "Ask the operator a question and pause until a new operator message arrives. Also use when a conversational answer is complete and you await further direction.",
                "request_continuation": "Pause for dashboard approval of additional calls/pages. Explain why more research is worthwhile, unresolved questions, and next steps. Use before exhausting the allowance if completion is not justified.",
                "read_page": "Read a permitted HTML page; returns full cleaned evidence and its saved source reference.",
                "update_profile": "Replace the full Markdown profile with saved-source citations and remaining uncertainties.",
                "update_questions": "Save the full ordered question index and active question. Assess relevant successfully read sources for every affected question; useful evidence resets that question’s streak. Preserve every existing question ID and prior assessments. Explicit merges retain the original question with status merged, merged_into naming a non-merged target, and closure_reason.",
                "build_site_index": "Map the company root broadly after saving the profile; returns counts and limitations, then orientation stops.",
                "query_site_index": "Search any query term across URL/title/description; rank by matched terms then URL. Optional required_phrase and url_contains constrain results. Empty query browses. Paginated discovery only.",
                "finish_research": "Validate and save final profile, full question index and reason before completion. No open questions permitted.",
            }[name],
            "strict": True,
            "parameters": tool_schema(schema),
        }
        for name, schema in tool_models(stage).items()
    ]


def assemble_request(
    directory: Path, run: Run, history: list[str], research: ResearchStart | None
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
    instructions = (
        research.system
        if research is not None
        else local_path(directory, "system.md").read_text()
    )
    instructions += "\nCommunication: You may send ordinary assistant text alongside zero or one tool call. Progress text does not finish research. Use wait_for_operator to ask a question or pause for direction. During follow-up, answer from saved conversation without unnecessary tool work; use wait_for_operator after answering. Research rules and completion requirements remain unchanged."
    if run.followup:
        instructions += "\nThis is an explicit follow-up interaction. Prior completed artifacts remain saved. Finish any requested further research with finish_research; do not repeat orientation."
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
