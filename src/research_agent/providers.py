"""Provider adapters with bounded SDK retries and safe error context."""

from typing import Protocol

from firecrawl import FirecrawlError
from firecrawl.v2.client import FirecrawlClient
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI
from openai.types.responses.response_create_params import (
    ResponseCreateParamsNonStreaming,
)
from pydantic import JsonValue, TypeAdapter
from requests.exceptions import RequestException

from research_agent.models import Capture, Entry, Settings
from research_agent.urls import public_url

CREATE_PARAMS = TypeAdapter(ResponseCreateParamsNonStreaming)


class ProviderFailure(RuntimeError):
    def __init__(self, kind: str, retryable: bool, delay: float = 1.0) -> None:
        super().__init__(kind)
        self.kind, self.retryable, self.delay = kind, retryable, delay


class Model(Protocol):
    def generate(self, request: dict[str, JsonValue]) -> dict[str, JsonValue]: ...


class OpenAIModel:
    def __init__(self, api_key: str, timeout: float) -> None:
        self.api_key, self.timeout = api_key, timeout

    def generate(self, request: dict[str, JsonValue]) -> dict[str, JsonValue]:
        params = CREATE_PARAMS.validate_python(request)
        # Typed SDK parameters use Iterable; materialize before handing them to the SDK.
        params["tools"] = list(params.get("tools", []))
        items = params.get("input")
        if items is not None and not isinstance(items, str):
            params["input"] = list(items)
        try:
            with OpenAI(
                api_key=self.api_key, timeout=self.timeout, max_retries=0
            ) as client:
                return client.responses.create(**params).model_dump(mode="json")
        except (APIConnectionError, APIStatusError) as exc:
            code = exc.status_code if isinstance(exc, APIStatusError) else None
            delay = 1.0
            if isinstance(exc, APIStatusError):
                try:
                    delay = min(
                        5.0,
                        max(0.0, float(exc.response.headers.get("retry-after", "1"))),
                    )
                except ValueError:
                    pass
            kind = (
                "timed out"
                if isinstance(exc, APITimeoutError)
                else f"{type(exc).__name__} (status={code})"
            )
            raise ProviderFailure(
                kind,
                isinstance(exc, APIConnectionError)
                or code == 429
                or (code is not None and code >= 500),
                delay,
            ) from exc


class Pages(Protocol):
    def scrape(self, url: str) -> Capture: ...
    def map(self, url: str) -> list[Entry]: ...


class FirecrawlPages:
    def __init__(self, api_key: str, settings: Settings) -> None:
        # This SDK counts total attempts: 2 means one retry for 502/transport failures.
        self.client = FirecrawlClient(
            api_key=api_key, timeout=settings.timeout_seconds, max_retries=2
        )
        self.settings = settings

    def scrape(self, url: str) -> Capture:
        try:
            document = self.client.scrape(
                public_url(url, resolve=True),
                formats=["markdown", "html", "rawHtml"],
                only_main_content=False,
                auto_resume=False,
                timeout=int(self.settings.timeout_seconds * 1000),
            )
            raw = document.model_dump(mode="json")
            metadata = raw.get("metadata") or {}
            final_url = metadata.get("source_url") or url
            public_url(final_url, resolve=True)
            return Capture.model_validate(
                {
                    "markdown": raw.get("markdown") or "",
                    "html": raw.get("html") or "",
                    "raw_html": raw.get("raw_html") or "",
                    "final_url": final_url,
                    "title": metadata.get("title") or "",
                    "status_code": metadata.get("status_code"),
                    "content_type": metadata.get("content_type") or "",
                    "error": metadata.get("error") or "",
                }
            )
        except (FirecrawlError, RequestException) as exc:
            raise RuntimeError(
                f"Firecrawl scrape failed ({type(exc).__name__}); capture incomplete"
            ) from exc

    def map(self, url: str) -> list[Entry]:
        try:
            mapped = self.client.map(
                public_url(url, resolve=True),
                sitemap="include",
                include_subdomains=True,
                limit=self.settings.map_limit,
                timeout=int(self.settings.timeout_seconds * 1000),
            )
            return [
                Entry(
                    url=link.url,
                    title=link.title or "",
                    description=link.description or "",
                )
                for link in mapped.links
            ]
        except (FirecrawlError, RequestException) as exc:
            raise RuntimeError(
                f"Firecrawl map failed ({type(exc).__name__}); index incomplete"
            ) from exc
