"""Cross-project research links are commands, never embedded workspace metadata."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from blockwart.schemas.project_workspace import ProjectItemIn

LinkDirection = Literal["incoming", "outgoing"]
LinkRelation = Literal["cite", "promote"]
RecordId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")]


class ResearchLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    kind: Literal["research_link"]
    relation: LinkRelation
    source_project_id: str = Field(min_length=1, max_length=255)
    source_record_id: RecordId
    source_version: int = Field(ge=1, le=2147483647)
    home_record_id: RecordId | None = None
    new_task_title: str | None = Field(default=None, min_length=1, max_length=255)
    preview: bool = True

    @model_validator(mode="after")
    def target(self):
        if (self.home_record_id is None) == (self.new_task_title is None):
            raise ValueError("Choose one existing record or one new task")
        if self.new_task_title is not None:
            if self.relation != "promote":
                raise ValueError("Only promotion can create a task")
            ProjectItemIn(kind="item", title=self.new_task_title)
        return self


class ResearchEndpointOut(BaseModel):
    project_id: str
    record_id: str
    version: int
    title: str
    current_version: int
    current_title: str
    current_lifecycle: str


class CitationVersions(BaseModel):
    """The two exact pins, within a single pair of citing and cited records."""

    home_version: int = Field(ge=1, le=2147483647)
    source_version: int = Field(ge=1, le=2147483647)


class ResearchLinkOut(BaseModel):
    relation: LinkRelation
    home: ResearchEndpointOut
    source: ResearchEndpointOut
    created_task: bool
    needs_review: bool
    superseded_by: CitationVersions | None


class ResearchLinksOut(BaseModel):
    items: list[ResearchLinkOut]
    next_cursor: str | None


class ResearchLinkCommandOut(BaseModel):
    relation: LinkRelation
    source: ResearchEndpointOut
    home: ResearchEndpointOut | None
    new_task_title: str | None
    preview: bool
    replayed: bool = False
    revision: int
    etag: str
