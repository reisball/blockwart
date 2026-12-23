"""Shared knowledge fields must not select the wrong editor on a failed write."""

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import get_object, upsert_object


@pytest.mark.parametrize(
    ("kind", "saved", "draft"),
    [
        (
            "project",
            {"category": "research", "project_status": "planned"},
            {
                "objective": "New objective",
                "source_id": "report",
                "source_title": "Report",
                "source_source_type": "original",
                "source_url": "https://study.example",
            },
        ),
        (
            "runbook",
            {"runbook_status": "draft", "approval_required": False},
            {
                "purpose": "New purpose",
                "step_id": "inspect",
                "step_title": "Inspect service",
                "step_command": "check-example",
                "step_expected_effect": "Display status",
            },
        ),
        (
            "decision",
            {"decision_status": "proposed"},
            {
                "context": "New context",
                "doc_title": "Example proposal",
                "doc_source_type": "original",
                "doc_url": "https://proposal.example",
            },
        ),
    ],
)
@pytest.mark.parametrize("status", [422, 412])
def test_knowledge_edit_failure_retains_the_submitted_panel(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
    kind,
    saved,
    draft,
    status,
):
    data = {"schema_version": 1, **saved}
    factory = root_state["session_factory"]
    with factory() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="other",
                kind="project",
                label="Other",
                data={"schema_version": 1, "category": "research", "project_status": "planned"},
            ),
        )
        upsert_object(session, CatalogObjectIn(id="sample", kind=kind, label="Example", data=data))
    browser = root_state["owner_session"]
    _login(root_client, browser)
    page = root_client.get(f"/objects/sample?edit={kind}")
    assert page.status_code == 200
    if status == 412:
        with factory() as session, transaction(session):
            upsert_object(
                session, CatalogObjectIn(id="sample", kind=kind, label="Concurrent edit", data=data)
            )
    fields = {
        **draft,
        "review_after": "invalid-date" if status == 422 else "2027-01-01T12:00:00Z",
        "related_projects": "project:other",
    }
    response = root_client.post(
        "/objects/sample",
        data={
            "csrf_token": browser.csrf_token,
            "if_match": page.headers["etag"],
            **saved,
            **fields,
        },
        follow_redirects=False,
    )
    assert response.status_code == status
    assert f'id="{kind}-editor-title"' in response.text
    editor = response.text.split(f'id="{kind}-editor-title"', 1)[1].split("</form>", 1)[0]
    assert 'class="error" role="alert"' in editor
    if status == 422:
        assert kind.title() in editor.split('role="alert">', 1)[1].split("</div>", 1)[0]
    for name, value in fields.items():
        assert f'name="{name}"' in editor
        assert value in editor
    with factory() as session:
        stored = get_object(session, "sample")
        assert stored.revision == (2 if status == 412 else 1)
        assert stored.label == ("Concurrent edit" if status == 412 else "Example")
        assert stored.data == data
