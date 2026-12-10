"""Validated run, budget, document, and provider data; no filesystem operations."""

from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from research_agent.urls import public_url


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company: str = Field(min_length=1)
    product: str = Field(min_length=1)
    company_url: str
    product_url: str
    instructions: str = ""

    @field_validator("company_url", "product_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return public_url(value)

    @property
    def urls(self) -> list[str]:
        return list(dict.fromkeys([self.company_url, self.product_url]))

    @property
    def site_url(self) -> str:
        parts = urlsplit(self.company_url)
        return urlunsplit((parts.scheme, parts.netloc, "/", "", ""))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1)
    max_model_calls: int = Field(default=30, ge=1, le=1000)
    max_input_bytes: int = Field(default=1_000_000, ge=1)
    output_tokens: int = Field(default=16000, ge=256)
    timeout_seconds: float = Field(default=120, gt=0, le=3600)
    map_limit: int = Field(default=5000, ge=1, le=100000)
    index_result_limit: int = Field(default=20, ge=1, le=50)


class ContinuationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: str = Field(min_length=1, max_length=2000)
    unresolved_questions: list[str]
    next_steps: str = Field(min_length=1, max_length=2000)
    additional_calls: int = Field(ge=1, le=1000)
    additional_pages: int = Field(ge=0, le=10000)


class ContinuationRequest(ContinuationArgs):
    request_id: str
    origin: Literal["model", "runtime"] = "model"
    status: Literal["pending", "applied"] = "pending"


class ContinuationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str
    approve: bool
    additional_calls: int = Field(ge=1, le=1000)
    additional_pages: int = Field(ge=0, le=10000)


class Run(BaseModel):
    followup: bool = False
    interaction: int = Field(default=0, ge=0)
    waiting: bool = False
    version: int = 4
    run_id: str
    inputs: Inputs
    settings: Settings
    status: str = "incomplete"
    model_calls: int = 0
    error: str | None = None
    stage: Literal["orientation", "research", "product_research"] = "product_research"
    continuation: ContinuationRequest | None = None
    research_page_budget: int = Field(default=20, ge=0, le=10000)
    research_page_attempts: int = Field(default=0, ge=0)


class FirecrawlCounts(BaseModel):
    scrape: int = Field(default=0, ge=0)
    map: int = Field(default=0, ge=0)
    complete_history: bool = False


class Capture(BaseModel):
    markdown: str = ""
    html: str = ""
    raw_html: str = ""
    final_url: str = ""
    title: str = ""
    status_code: int | None = None
    content_type: str = ""
    error: str = ""


class Entry(BaseModel):
    url: str
    title: str = ""
    description: str = ""


class ReadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    url: str


class ListDocumentsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DocumentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1)


class ReadDocumentArgs(DocumentArgs):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=12000, ge=1, le=24000)


class SourceTitleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: str = Field(pattern=r"^S[1-9][0-9]*$")
    title: str = Field(min_length=1, max_length=160)


class WriteDocumentArgs(DocumentArgs):
    content: str


class IndexArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    site_url: str


class QueryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str
    url_contains: str = ""
    required_phrase: str = ""
    offset: int = Field(default=0, ge=0)
    limit: int | None = Field(default=None, ge=1, le=50)


class FinishArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    profile: Literal["profile.md"]
    reason: str = Field(min_length=1, max_length=4000)
    unresolved_gaps: list[str]


class WaitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=4000)
