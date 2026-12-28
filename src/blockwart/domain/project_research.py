"""Opt-in structured bodies for versioned workspace pages, not Markdown inference."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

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


Execution = Literal["completed", "failed", "aborted"]
Interpretation = Literal["supported", "contradicted", "inconclusive"]
MethodRole = Literal["protocol", "material"]
EvidenceRole = Literal["supported_by", "challenged_by", "qualified_by"]
Review = Literal["initial", "reaffirmed", "revised", "superseded"]
Reference = Annotated[str, Field(min_length=36, max_length=36)]


class Hypothesis(Research):
    type: Literal["hypothesis"]
    scope: Note


class Run(Research):
    type: Literal["run"]
    execution: Execution
    expected: Note
    criterion: Criterion
    configuration: Note
    sample_unit: Criterion
    grouping: Note
    split: Note
    reproducibility: Note
    artifact_url: str = Field(default="", max_length=2048)
    roles: dict[Reference, MethodRole] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def validate_method(self):
        if set(self.roles.values()) != {"protocol", "material"}:
            raise ValueError("Select one protocol and one material reference")
        if self.artifact_url and not is_safe_external_http_url(self.artifact_url):
            raise ValueError("Provide a safe HTTP(S) artifact reference")
        return self


class Observation(Research):
    type: Literal["observation"]
    observed_at: str
    measurement: float = Field(allow_inf_nan=False)
    unit: Criterion
    denominator: int = Field(ge=1)
    limitations: Note
    interpretation: Interpretation

    @model_validator(mode="after")
    def validate_observation(self):
        parse_rfc3339_utc(self.observed_at)
        return self


class Answer(Research):
    type: Literal["answer"]
    scope: Note
    conclusion: Note
    rationale: Note
    uncertainties: Note
    follow_up: Note
    roles: dict[Reference, EvidenceRole] = Field(min_length=1, max_length=7)
    review: Review
    # A reviewer may retain historical evidence after inspecting a newer revision.
    reviewed_versions: dict[Reference, Annotated[int, Field(ge=1)]] = Field(
        default_factory=dict, max_length=64
    )

    @field_validator(
        "scope", "conclusion", "rationale", "uncertainties", "follow_up", mode="before"
    )
    @classmethod
    def normalize_line_breaks(cls, value):
        # A browser submits CRLF. Compare both saved and incoming answers in
        # the same form: a different newline convention is not new reasoning.
        if isinstance(value, str):
            return value.replace("\r\n", "\n").replace("\r", "\n")
        return value


Page = Annotated[
    Idea
    | Subject
    | Source
    | Finding
    | Comparison
    | Recommendation
    | Hypothesis
    | Run
    | Observation
    | Answer,
    Field(discriminator="type"),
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
