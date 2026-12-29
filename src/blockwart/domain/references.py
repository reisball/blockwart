import re
from dataclasses import dataclass

OBJECT_ID_PATTERN = r"^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$"
MAX_OBJECT_ID_LENGTH = 128

VALID_REFERENCE_KINDS = {
    "host",
    "system",
    "network",
    "device",
    "service",
    "credential_reference",
    "runbook",
    "decision",
    "project",
}


def is_object_id(value: str) -> bool:
    return len(value) <= MAX_OBJECT_ID_LENGTH and re.fullmatch(OBJECT_ID_PATTERN, value) is not None


@dataclass(frozen=True)
class TypedReference:
    kind: str
    object_id: str

    @classmethod
    def parse(cls, value: str) -> "TypedReference":
        if ":" not in value:
            raise ValueError(f"Typed reference must use kind:id format: {value!r}")
        kind, object_id = value.split(":", 1)
        if kind not in VALID_REFERENCE_KINDS:
            raise ValueError(f"Unsupported reference kind: {kind!r}")
        if not is_object_id(object_id):
            raise ValueError("Typed reference must contain a valid object id")
        return cls(kind=kind, object_id=object_id)

    def __str__(self) -> str:
        return f"{self.kind}:{self.object_id}"
