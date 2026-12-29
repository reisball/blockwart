"""One ordered set of explicit upserts. Nothing omitted is removed."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from blockwart.schemas.v1 import V1RelationshipCommandIn

MAX_OPERATIONS = 32
MAX_REQUEST_BYTES = 32768
MAX_RESULT_BYTES = 20000


class Upsert(V1RelationshipCommandIn):
    model_config = ConfigDict(extra="forbid")
    object_id: str = Field(min_length=1, max_length=128)


class RelationshipBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["preview", "apply"]
    operations: list[Upsert] = Field(min_length=1, max_length=MAX_OPERATIONS)
    preview_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$", max_length=64)

    @model_validator(mode="after")
    def check_plan(self):
        if (self.action == "apply") != (self.preview_digest is not None):
            raise ValueError("Supply the preview digest only on apply")
        if len({(o.from_ref, o.relation_type, o.to_ref) for o in self.operations}) != len(
            self.operations
        ):
            raise ValueError("Duplicate relationship triplet")
        return self


class Outcome(BaseModel):
    operation: Upsert
    outcome: Literal["add", "replace", "noop"]
    previous_metadata: dict[str, object] | None
    clears_unassigned: bool


class Revision(BaseModel):
    before: str
    after: str


class RelationshipBatchOut(BaseModel):
    action: Literal["preview", "apply"]
    preview_digest: str
    outcomes: list[Outcome]
    revisions: dict[str, Revision]
