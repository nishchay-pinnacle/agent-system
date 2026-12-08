"""Shared sanitized activity recording and usage accounting."""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue

from research_agent.models import Run
from research_agent.storage import firecrawl_counts, local_path, read_json
from research_agent.terminal import terminal_event


class Activity:
    def __init__(
        self,
        directory: Path | None = None,
        *,
        present: Callable[[str, str, Mapping[str, object]], None]
        | None = terminal_event,
    ) -> None:
        self.present = present
        self.directory = directory
        self.input_tokens = 0
        self.output_tokens = 0
        self.unknown_calls = 0
        self.responses = 0
        if directory is not None:
            for path in sorted((directory / "debug").glob("call-*.response.json")):
                self.add_usage(read_json(directory, f"debug/{path.name}").get("usage"))

    def event(
        self, kind: str, name: str, details: Mapping[str, object] | None = None
    ) -> None:
        def sanitize(value: object) -> object:
            if isinstance(value, Mapping):
                return {
                    str(key): "[redacted]"
                    if any(
                        secret in str(key).lower()
                        for secret in ("api_key", "authorization", "password", "secret")
                    )
                    else sanitize(item)
                    for key, item in value.items()
                }
            if isinstance(value, (list, tuple)):
                return [sanitize(item) for item in value]
            return value

        safe = {
            key: "[redacted]"
            if any(
                secret in key.lower()
                for secret in ("api_key", "authorization", "password", "secret")
            )
            else sanitize(value)
            for key, value in (details or {}).items()
        }
        if self.present is not None:
            self.present(kind, name, safe)
        if self.directory is not None:
            with local_path(self.directory, "events.jsonl").open(
                "a", encoding="utf-8"
            ) as handle:
                handle.write(
                    json.dumps(
                        {
                            "time": datetime.now(UTC).isoformat(),
                            "kind": kind,
                            "name": name,
                            "details": safe,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )

    def skill(self, name: str, status: str) -> None:
        self.event("Skill", name, {"Status": status})

    def model_call(self, number: int, model: str) -> None:
        self.event(
            "Model call", f"{number} · {model}", {"Status": "Waiting for response…"}
        )

    def add_usage(self, usage: JsonValue) -> bool:
        self.responses += 1
        if not isinstance(usage, dict):
            self.unknown_calls += 1
            return False
        incoming, outgoing = usage.get("input_tokens"), usage.get("output_tokens")
        if (
            type(incoming) is not int
            or type(outgoing) is not int
            or incoming < 0
            or outgoing < 0
        ):
            self.unknown_calls += 1
            return False
        self.input_tokens += incoming
        self.output_tokens += outgoing
        return True

    def model_result(self, usage: JsonValue) -> None:
        known = self.add_usage(usage)
        details: dict[str, object] = {"Tokens": "Unavailable from provider"}
        if known and isinstance(usage, dict):
            details["Tokens"] = (
                f"{usage['input_tokens']:,} input · {usage['output_tokens']:,} output"
            )
            for field, key, label in (
                ("input_tokens_details", "cached_tokens", "Cached input"),
                ("output_tokens_details", "reasoning_tokens", "Reasoning output"),
            ):
                extra = usage.get(field)
                if isinstance(extra, dict) and type(extra.get(key)) is int:
                    details[label] = f"{extra[key]:,} (included above)"
        details["Running total (reported)"] = (
            f"{self.input_tokens:,} input · {self.output_tokens:,} output · {self.input_tokens + self.output_tokens:,} total"
        )
        if self.unknown_calls:
            details["Usage unavailable"] = (
                f"{self.unknown_calls} response(s); excluded from totals"
            )
        self.event("Model result", "Response received", details)

    def summary(self, directory: Path, status: str) -> None:
        run = Run.model_validate(read_json(directory, "run.json"))
        counts = firecrawl_counts(directory)
        missing = self.unknown_calls + max(0, run.model_calls - self.responses)
        total_calls = run.model_calls + counts.scrape + counts.map
        details: dict[str, object] = {
            "Total tokens (reported)": f"{self.input_tokens + self.output_tokens:,}",
            "Input / output tokens": f"{self.input_tokens:,} / {self.output_tokens:,}",
            "Model requests": run.model_calls,
            "Firecrawl requests": f"{counts.scrape} scrape · {counts.map} map",
            "Total API requests": total_calls
            if counts.complete_history
            else f"{total_calls} recorded; earlier Firecrawl calls unavailable",
            "Counting": "Logical requests across all resumes; includes failed/reserved calls, excludes SDK retries and cached reuse",
        }
        details["Stage"] = run.stage
        if run.stage == "research":
            details["Research page attempts"] = (
                f"{run.research_page_attempts} / {run.research_page_budget}"
            )
        if missing:
            details["Token coverage"] = (
                f"{missing} model request(s) have no reported usage; excluded from token totals"
            )
        self.event("Run summary", status, details)

    def tool_call(self, name: str, arguments: str) -> None:
        try:
            values = json.loads(arguments)
        except ValueError:
            values = {"Arguments": "Invalid JSON"}
        self.event(
            "Tool",
            name,
            values if isinstance(values, dict) else {"Arguments": "Invalid object"},
        )

    def tool_result(self, name: str, result: Mapping[str, JsonValue]) -> None:
        details: dict[str, object] = dict(result)
        if isinstance(details.get("content"), str):
            details["content"] = (
                f"{len(str(details['content'])):,} characters; complete text saved in source"
            )
        self.event("Tool result", name, details)
