"""Request-local inputs for an already authorized workspace read."""

import json
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import false, select
from sqlalchemy.orm import Session, aliased

from blockwart.domain.references import TypedReference
from blockwart.models import CatalogObject, ProjectRecord, ProjectRecordEvent

CITATION_REVIEW = "citation_review"


def workspace_events():
    """Only research link reads check both projects; never publish reviews here."""
    return select(ProjectRecordEvent).where(ProjectRecordEvent.kind != CITATION_REVIEW)


class ProjectSnapshot:
    """Never reuse after a write or across projects, requests or sessions."""

    def __init__(self, session: Session, instance_id: str):
        self.instance_id = instance_id
        self.now = datetime.now(UTC)
        self.review_checks: dict[str, bool] = {}
        # READ COMMITTED gives each statement its own snapshot. A full join on
        # false returns each filtered record or event exactly once, without
        # repeating a record's payload for every entry in its discussion.
        records = aliased(
            ProjectRecord,
            select(ProjectRecord)
            .where(ProjectRecord.project_instance_id == instance_id)
            .subquery(),
        )
        events = aliased(
            ProjectRecordEvent,
            workspace_events()
            .where(ProjectRecordEvent.project_instance_id == instance_id)
            .subquery(),
        )
        statement = (
            select(records, events)
            .select_from(records)
            .outerjoin(events, false(), full=True)
            .order_by(records.created_at, records.id, events.created_at, events.id)
            .execution_options(populate_existing=True)
        )
        self.rows, self.events = [], []
        for record, event in session.execute(statement):
            if record is not None:
                self.rows.append(record)
            else:
                self.events.append(event)
        self.by_id = {row.id: row for row in self.rows}
        self.by_code = {row.short_code: row for row in self.rows if row.short_code}
        self.graph = {row.id: json.loads(row.data_json) for row in self.rows}
        self.by_record = defaultdict(list)
        self.successors = defaultdict(list)
        self.evidence = defaultdict(list)
        self.implementations = defaultdict(list)
        for event in self.events:
            self.by_record[event.record_id].append(event)
        reference_ids = set()
        for row in self.rows:
            data = self.graph[row.id]
            refs = list(data.get("related_objects", []))
            if ref := data.get("credential_reference"):
                refs.append(ref)
            for value in refs:
                try:
                    reference_ids.add(TypedReference.parse(value).object_id)
                except ValueError:
                    continue
            if entry := data.get("evidence"):
                self.evidence[entry["requirement_id"]].append(row)
            for edge in data.get("relations", []):
                if edge["relation"] == "supersedes":
                    self.successors[edge["target_id"]].append(row.id)
                if edge["relation"] == "implements" and data.get("item_type") == "task":
                    self.implementations[edge["target_id"]].append(row.id)

        self.reference_kinds = {}
        ids = sorted(reference_ids)
        for start in range(0, len(ids), 500):
            self.reference_kinds.update(
                session.execute(
                    select(CatalogObject.id, CatalogObject.kind).where(
                        CatalogObject.id.in_(ids[start : start + 500])
                    )
                ).all()
            )

    def check(self, instance_id: str) -> None:
        if instance_id != self.instance_id:
            raise ValueError("Workspace snapshot belongs to another project")

    def selection(self, kind: str) -> list[dict]:
        """Only the fields used for tree links, evidence and form options."""
        fields = ("title", "parent_id", "item_type", "owner", "name")
        result = []
        for row in self.rows:
            if row.kind != kind:
                continue
            raw = self.graph[row.id]
            data = {key: raw[key] for key in fields if key in raw}
            if evidence := raw.get("evidence"):
                data["evidence"] = {
                    key: evidence[key]
                    for key in ("requirement_id", "requirement_revision", "outcome")
                    if key in evidence
                }
            result.append(
                {
                    "id": row.id,
                    "kind": row.kind,
                    "short_code": row.short_code or row.id,
                    "version": row.version,
                    "requirement_revision": row.requirement_revision,
                    "data": data,
                }
            )
        return result
