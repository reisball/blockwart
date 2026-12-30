"""Read-only presentation helpers for the focused project home."""

from typing import Literal

from sqlalchemy.orm import Session

from blockwart.services.project_workspace import list_records
from blockwart.services.queries import CatalogDetailReadModel
from blockwart.services.read_access import ReadAccess
from blockwart.ui.project_forms import PROJECT_CATEGORY_OPTIONS, PROJECT_STATUS_OPTIONS

ProjectSection = Literal["overview", "tasks", "documentation", "decisions", "chronology"]


def project_groups(detail: CatalogDetailReadModel) -> dict[str, list[dict]]:
    """Reuse the authorized catalog projection; don't load or count stubs."""
    groups: dict[str, list[dict]] = {
        status: [] for status in dict.fromkeys(("active", *PROJECT_STATUS_OPTIONS, ""))
    }
    for candidate in detail.all_objects:
        if candidate.kind != "project" or candidate.visibility != "detail":
            continue
        data = candidate.data
        status = data.get("project_status")
        category = data.get("category")
        summary = data.get("current_summary")
        groups[status if status in PROJECT_STATUS_OPTIONS else ""].append({
            "id": candidate.id,
            "label": candidate.label,
            "project_status": status if status in PROJECT_STATUS_OPTIONS else "",
            "category": category if category in PROJECT_CATEGORY_OPTIONS else "",
            "current_summary": summary if isinstance(summary, str) else "",
        })
    return {status: projects for status, projects in groups.items() if projects}


def project_section_records(
    session: Session,
    access: ReadAccess,
    object_id: str,
    section: ProjectSection,
    cursor: str | None,
):
    """Reuse the instance-bound workspace filters, projection and cursor."""
    if section == "chronology":
        return None
    item_type = {"tasks": "task", "decisions": "decision"}.get(section)
    return list_records(
        session,
        access,
        object_id=object_id,
        kind="item" if item_type else "page",
        item_type=item_type,
        archived=False,
        limit=2 if section == "overview" else 25,
        cursor=cursor if section != "overview" else None,
    )
