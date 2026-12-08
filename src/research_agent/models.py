"""Validated run, budget, question, and provider data; no filesystem operations."""

from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from research_agent.urls import public_url

RESEARCH_RECEIPT = (
    "Orientation is complete and research is now active. The starting pages, initial "
    "profile and company site index are saved. Investigate material gaps using the "
    "saved index and linked HTML evidence, update the profile, then explicitly "
    "finish_research when further public research is unlikely to materially help."
)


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
    max_model_calls: int = Field(default=12, ge=1, le=1000)
    max_input_bytes: int = Field(default=1_000_000, ge=1)
    output_tokens: int = Field(default=16000, ge=256)
    timeout_seconds: float = Field(default=120, gt=0, le=3600)
    map_limit: int = Field(default=5000, ge=1, le=100000)
    index_result_limit: int = Field(default=20, ge=1, le=50)


class WorkflowIntent(BaseModel):
    """Creation-time choice; absent on runs created before automatic continuation."""

    model_config = ConfigDict(extra="forbid")
    full_workflow: bool
    model_calls: int = Field(ge=1, le=1000)
    page_budget: int = Field(ge=1, le=10000)
    max_input_bytes: int = Field(default=1_000_000, ge=1)
    index_result_limit: int = Field(ge=1, le=50)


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
    version: int = 3
    run_id: str
    inputs: Inputs
    settings: Settings
    status: str = "incomplete"
    model_calls: int = 0
    error: str | None = None
    stage: Literal["orientation", "research"] = "orientation"
    continuation: ContinuationRequest | None = None
    workflow_intent: WorkflowIntent | None = None
    research_page_budget: int = Field(default=0, ge=0, le=10000)
    research_page_attempts: int = Field(default=0, ge=0)


class FirecrawlCounts(BaseModel):
    scrape: int = Field(default=0, ge=0)
    map: int = Field(default=0, ge=0)
    complete_history: bool = False


class ResearchStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[3] = 3
    original_run: Run
    system: str = Field(min_length=1)
    history: list[str]
    receipt: str = RESEARCH_RECEIPT
    model_calls: int = Field(ge=1, le=1000)
    page_budget: int = Field(ge=1, le=10000)
    max_input_bytes: int = Field(default=1_000_000, ge=1)
    index_result_limit: int = Field(default=20, ge=1, le=50)


class SourceAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: str = Field(pattern=r"^S[1-9][0-9]*$")
    useful: bool


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=80)
    question: str = Field(min_length=1)
    status: Literal["open", "answered", "needs_interview", "merged"]
    priority_reason: str = Field(min_length=1)
    answer: str | None
    answer_basis: Literal["documented", "inferred", "mixed"] | None
    source_assessments: list[SourceAssessment]
    closure_reason: str | None
    merged_into: str | None = None

    @property
    def unproductive_pages(self) -> int:
        streak = 0
        for assessment in self.source_assessments:
            streak = 0 if assessment.useful else streak + 1
        return streak


class QuestionIndex(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    active_question_id: str | None
    questions: list[Question]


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


class ProfileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    content: str = Field(min_length=1)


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
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: str = Field(min_length=1, max_length=2000)
    profile: str = Field(min_length=1)
    question_index: QuestionIndex


class WaitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=4000)
