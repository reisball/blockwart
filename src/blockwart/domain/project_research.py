"""Opt-in structured bodies for versioned workspace pages, not Markdown inference."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from blockwart.domain.object_schema import is_safe_external_http_url
from blockwart.domain.provenance import parse_rfc3339_utc
from blockwart.domain.security import input_security_violations

PREFIX = "blockwart-research/v1\n"
Criterion = Annotated[str, Field(min_length=1, max_length=100)]
Note = Annotated[str, Field(min_length=1, max_length=1000)]
IdeaState = Literal["captured", "exploring", "evaluated", "parked", "declined"]
Grade = Literal["source_backed", "observed", "inferred"]
Result = Literal["yes", "partial", "no", "unknown", "not_applicable"]


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Origin(Fields):
    # The version lives in the page's immutable informed_by citation.
    page_id: str = Field(min_length=36, max_length=36)
    line: int = Field(ge=1, le=4000)


class Research(Fields):
    origin: Origin | None = None


class Idea(Research):
    type: Literal["idea"]
    state: IdeaState = "captured"
    reason: str = Field(default="", max_length=1000)


class Subject(Research):
    type: Literal["subject"]
    category: str = Field(default="", max_length=100)
    identifier: str = Field(default="", max_length=255)


class Source(Research):
    type: Literal["source"]
    identifier: str = Field(default="", max_length=255)
    url: str = Field(default="", max_length=2048)
    publisher: str = Field(default="", max_length=255)
    edition: str = Field(default="", max_length=255)
    section: str = Field(default="", max_length=255)
    retrieved_at: str
    published_at: str | None = None

    @model_validator(mode="after")
    def validate_source(self):
        if (
            not (self.identifier or self.url)
            or self.url
            and not is_safe_external_http_url(self.url)
        ):
            raise ValueError("Provide an identifier or a safe HTTP(S) URL")
        parse_rfc3339_utc(self.retrieved_at)
        if self.published_at is not None:
            parse_rfc3339_utc(self.published_at)
        return self


class Finding(Research):
    # One page title = one claim. Its subject and basis are versioned citations.
    type: Literal["finding"]
    criterion: Criterion
    result: Result
    grade: Grade
    observed_at: str
    verified_at: str | None = None
    scope: Note
    limitations: Note

    @model_validator(mode="after")
    def validate_verification(self):
        observed = parse_rfc3339_utc(self.observed_at)
        if self.verified_at is not None and (
            self.grade != "observed"
            or self.result in {"unknown", "not_applicable"}
            or parse_rfc3339_utc(self.verified_at) < observed
        ):
            raise ValueError("Verification needs a dated observation of a concrete result")
        return self


class Comparison(Research):
    type: Literal["comparison"]
    criteria: list[Criterion] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def unique_criteria(self):
        if len(set(self.criteria)) != len(self.criteria):
            raise ValueError("Comparison criteria must be unique")
        return self


class Recommendation(Research):
    type: Literal["recommendation"]
    rationale: Note
    alternatives: Note
    uncertainties: Note


Page = Annotated[
    Idea | Subject | Source | Finding | Comparison | Recommendation, Field(discriminator="type")
]
ADAPTER = TypeAdapter(Page)


def parse_page(data: dict) -> Page | None:
    if data["kind"] != "page" or not data.get("body", "").startswith(PREFIX):
        return None
    result = ADAPTER.validate_json(data["body"][len(PREFIX) :])
    # Check decoded strings too, including JSON escape sequences.
    if any(input_security_violations(result.model_dump())):
        raise ValueError("Unsafe research metadata")
    return result


def read_page(data: dict) -> Page | None:
    """Pre-existing prose is never required to conform to a new format."""
    try:
        return parse_page(data)
    except (ValidationError, ValueError):
        return None
