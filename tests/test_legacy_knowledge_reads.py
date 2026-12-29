"""Unsupported legacy values must not break closed knowledge projections."""

import json

import pytest
from api_client_support import client as client
from fastapi.testclient import TestClient
from pydantic import ValidationError

from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn

CONTROLS = {
    "project": {"category": "research", "project_status": "planned"},
    "decision": {"decision_status": "proposed"},
    "runbook": {"runbook_status": "draft", "risk_level": "read-only", "approval_required": False},
}
ROWS = {
    "a-project": ("project", None),
    "b-category": ("project", "category"),
    "c-status": ("project", "project_status"),
    "d-decision": ("decision", None),
    "e-status": ("decision", "decision_status"),
    "f-runbook": ("runbook", None),
    "g-status": ("runbook", "runbook_status"),
    "h-risk": ("runbook", "risk_level"),
}


def _data(kind: str, invalid: str | None) -> dict:
    data = {"schema_version": 1, **CONTROLS[kind]}
    if invalid:
        data[invalid] = "invented"
    return data


@pytest.fixture
def session_factory(alembic_session_factory):
    with alembic_session_factory.begin() as session:
        for key, (kind, invalid) in ROWS.items():
            session.add(CatalogObject(
                id=key, kind=kind, label=key, status="active",
                data_json=json.dumps(_data(kind, invalid)),
            ))
    return alembic_session_factory


def test_legacy_knowledge_writes_still_require_supported_values() -> None:
    for key, (kind, invalid) in ROWS.items():
        payload = dict(id=key, label=key, kind=kind, data=_data(kind, invalid))
        if invalid:
            with pytest.raises(ValidationError, match=rf"data\.{invalid} "):
                CatalogObjectIn(**payload)
        else:
            CatalogObjectIn(**payload)


@pytest.mark.parametrize("surface", ["single", "batch", "objects", "context"])
def test_legacy_knowledge_reads_preserve_documents_and_valid_fields(
    client: TestClient, surface: str,
) -> None:
    if surface == "single":
        singles = [client.get(f"/api/v1/objects/{key}") for key in ROWS]
        assert all(response.status_code == 200 for response in singles)
        items = [response.json() for response in singles]
    elif surface == "batch":
        response = client.post("/api/v1/object-contexts", json={"object_ids": list(ROWS)})
        assert response.status_code == 200
        items = response.json()["objects"]
    else:
        response = client.get(f"/api/v1/{surface}?sort=id&limit=20")
        assert response.status_code == 200
        items = response.json()["items"]
    assert [item["id"] for item in items] == list(ROWS)
    for item in items:
        kind, invalid = ROWS[item["id"]]
        assert item["visibility"] == "detail"
        if surface != "objects":
            assert item["data"] == _data(kind, invalid)
        for field, value in CONTROLS[kind].items():
            if field == "approval_required":
                continue
            name = {"category": "project_category", "risk_level": "runbook_risk"}.get(field, field)
            assert item.get(name) == (None if field == invalid else value)


def test_legacy_knowledge_project_overview_pages_survive_later_invalid_values(
    client: TestClient,
) -> None:
    params = {"sort": "id", "direction": "asc", "limit": 1, "include_total": True}
    for key, category, status in (
        ("a-project", "research", "planned"),
        ("b-category", None, "planned"),
        ("c-status", "research", None),
    ):
        response = client.get("/api/v1/projects", params=params)
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == 3
        (item,) = page["items"]
        assert (item["id"], item.get("category"), item.get("project_status")) == (
            key, category, status,
        )
        if key != "c-status":
            assert page["next_cursor"]
            params["cursor"] = page["next_cursor"]
    assert page["next_cursor"] is None
