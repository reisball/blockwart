"""Runbook workspace regression coverage, including real sessions and write policy."""

import re
from copy import deepcopy
from html import unescape

import pytest
from catalog_root_support import _asset, _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, get_object, upsert_object

COMMAND = "\n  demo --format '${LITERAL}' \n</code><script>not_a_command()</script>\n"
BOOK = "/runbooks/restore"
STEP = BOOK + "/steps/2"


@pytest.fixture
def books(root_client, root_state):  # noqa: F811
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(session, _asset("other-object"))
        upsert_object(
            session,
            CatalogObjectIn(
                id="restore",
                kind="runbook",
                label="Restore library",
                summary="Original summary",
                provenance={"source_type": "import", "source_ref": "approved/demo"},
                data={
                    "schema_version": 1,
                    "runbook_status": "active",
                    "purpose": "Inspect the photo library",
                    "approval_required": False,
                    "risk_level": "read-only",
                    "in_scope": ["Internal photos", "Local library"],
                    "prerequisites": [{"id": "access", "description": "Check access"}],
                    "steps": [
                        {"id": "one", "title": "Select source", "expected_effect": "Selected"},
                        {
                            "id": "two",
                            "title": "Inspect albums",
                            "description": "Count files",
                            "command": COMMAND,
                            "expected_effect": "Same number of photos",
                        },
                        {"id": "three", "description": "Check times", "expected_effect": "In sync"},
                    ],
                    "verification": [
                        {
                            "id": "verify",
                            "description": "Confirm albums",
                            "success_expectation": "All albums complete",
                        }
                    ],
                    "rollback": [{"id": "back", "title": "Reset view", "expected_effect": "Reset"}],
                    "recovery": [
                        {"id": "recover", "title": "Recover view", "expected_effect": "OK"}
                    ],
                    "last_verified_at": "2026-08-12T12:00:00Z",
                    "applies_to": ["host:existing-object", "host:other-object"],
                    "future_extension": {"unrelated": ["keep", "all"]},
                },
            ),
        )
        upsert_object(
            session,
            _asset(
                "secret-book",
                kind="runbook",
                label="Other guide",
                data={
                    "schema_version": 1,
                    "runbook_status": "draft",
                    "approval_required": False,
                    "purpose": "Unpublished purpose",
                },
            ),
        )
        upsert_object(
            session,
            _asset(
                "photo",
                kind="project",
                label="Photo archive",
                data={
                    "schema_version": 1,
                    "category": "research",
                    "project_status": "planned",
                    "related_runbooks": ["runbook:restore"],
                },
            ),
        )
        create_relationship(
            session,
            from_ref="runbook:restore",
            relation_type="operations_runbook_for",
            to_ref="host:existing-object",
        )
    return root_client, root_state


def _stored(state):
    with state["session_factory"]() as session:
        return get_object(session, "restore")


def _grant(state, object_id, role):
    with state["session_factory"]() as session, transaction(session):
        create_object_grant(
            session,
            principal_id=state["human_admin_id"],
            object_id=object_id,
            role=role,
            scope=GrantScope.SELF,
        )


def _form(client):
    page = client.get(BOOK + "?edit_step=2")
    assert page.status_code == 200
    assert page.text.count("data-runbook-editor") == 1
    editor = page.text.split("data-runbook-editor")[1].split("</form>", 1)[0]
    assert 'name="step_expected_effect"' in editor
    assert 'name="step_command"' in editor
    assert "Select source" not in editor and "Check times" not in editor
    return {
        key: unescape(value)
        for key, value in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', editor)
    }


def test_runbook_rail_filters_preview_and_instruction_sections(books):
    client, state = books
    for url in ("/runbooks", BOOK):
        assert client.get(url, follow_redirects=False).status_code == 303
    _login(client, state["owner_session"])
    page = client.get("/runbooks")
    assert page.status_code == 200
    assert 'href="/runbooks/restore" data-detail-trigger' in page.text
    assert 'data-inspect-url="/objects/secret-book' in page.text
    assert "data-inspector-details" in page.text
    assert "Check access" not in page.text and "not_a_command()" not in page.text
    assert 'id="runbook-title"' not in page.text
    assert "etag" not in page.headers
    page = client.get(BOOK)
    assert 'href="/runbooks/restore" aria-current="page"' in page.text
    assert 'aria-controls="rb-peek-secret-book"' in page.text
    assert 'href="/runbooks/secret-book" data-runbook-open' in page.text
    assert "Check access" in page.text and "Same number of photos" in page.text
    assert 'href="/objects/restore?edit=runbook#runbook-editor-title"' in page.text
    assert 'href="/projects/photo"' in page.text
    assert 'href="/objects/existing-object"' in page.text
    assert "&lt;script&gt;not_a_command()" in page.text
    assert "<script>not_a_command()" not in page.text
    assert "All albums complete" in client.get(BOOK + "?tab=verification").text
    fallback = client.get(BOOK + "?tab=fallback")
    assert "Reset view" in fallback.text and "Recover view" in fallback.text
    german = client.get(BOOK + "?lang=de")
    assert "Anleitung" in german.text and "Schritt 2 bearbeiten" in german.text
    for ref in ("host:existing-object", "project:photo"):
        result = client.get(
            "/runbooks",
            params={
                "q": "ALBUMS",
                "runbook_status": "active",
                "related_object": ref,
            },
        )
        assert "Restore library" in result.text
        assert "Other guide" not in result.text
        assert 'id="runbook-title"' not in result.text
        assert "q=ALBUMS&amp;runbook_status=active&amp;related_object=" in result.text
    assert "Restore library" not in client.get("/runbooks?runbook_status=draft").text
    assert "Restore library" not in client.get("/runbooks?related_object=host:missing").text
    assert client.get("/runbooks/existing-object").status_code == 404


def test_runbook_visibility_is_checked_before_filter_preview_and_write(books):
    client, state = books
    _login(client, state["admin_session"])
    assert client.get(BOOK).status_code == 404
    _grant(state, "restore", Role.DISCOVERER)
    stub = client.get(BOOK + "?edit_step=1")
    assert stub.status_code == 200 and "Restore library" in stub.text
    assert "etag" not in stub.headers
    for concealed in (
        "photo library",
        "Original summary",
        "existing-object",
        "Inspect albums",
        "Photo archive",
        "data-runbook-editor",
        "edit=runbook",
        "Other guide",
    ):
        assert concealed not in stub.text
    for query in ("q=albums", "runbook_status=active", "related_object=host:existing-object"):
        assert "Restore library" not in client.get("/runbooks?" + query).text
    _grant(state, "secret-book", Role.VIEWER)
    viewer = client.get("/runbooks/secret-book?edit_step=1")
    assert "Unpublished purpose" in viewer.text
    assert "edit=runbook" not in viewer.text and "data-runbook-editor" not in viewer.text
    denied = client.post(STEP, data={"csrf_token": state["admin_session"].csrf_token})
    assert denied.status_code == 403


def test_step_patch_preserves_other_steps_commands_links_and_metadata(books):
    client, state = books
    _grant(state, "restore", Role.EDITOR)
    _grant(state, "existing-object", Role.VIEWER)
    _login(client, state["admin_session"])
    assert "other-object" not in client.get(BOOK).text
    before = _stored(state)
    form = _form(client)
    assert "if_match" in form and "if_links_match" in form
    response = client.post(
        STEP + "?q=albums&runbook_status=active",
        data={
            **form,
            "step_title": "Check the albums",
            "step_description": "Compare counts",
            "step_command": COMMAND.replace("\n", "\r\n"),
            "step_expected_effect": "Every album matches",
            "step_id": "different",
            "applies_to": "host:other-object",
            "purpose": "Unrelated change",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    assert response.headers["location"] == BOOK + "?q=albums&runbook_status=active#runbook-step-2"
    after = _stored(state)
    expected_data = deepcopy(before.data)
    expected_data["steps"][1].update(
        title="Check the albums",
        description="Compare counts",
        expected_effect="Every album matches",
    )
    assert after.data == expected_data
    assert after.summary == before.summary and after.label == before.label
    # The catalog marks a material browser edit as a manual override.
    assert not before.provenance.manual_override
    assert after.provenance == before.provenance.model_copy(update={"manual_override": True})
    assert after.revision == before.revision + 1


def test_step_errors_keep_safe_draft_and_original_preconditions(books):
    client, state = books
    _login(client, state["owner_session"])
    form = _form(client)
    before = _stored(state)
    wrong = client.post(STEP, data={**form, "csrf_token": "wrong"})
    assert wrong.status_code == 403
    missing = client.post(STEP, data={**form, "if_match": "", "step_title": "No revision"})
    assert missing.status_code == 428 and "No revision" in missing.text
    for index in ("0", "4"):
        out_of_bounds = client.post(
            BOOK + "/steps/" + index, data={**form, "step_title": "No such step"}
        )
        assert out_of_bounds.status_code == 400
    secret = "ghp_" + "x" * 24
    draft = {**form, "step_title": "My draft", "step_expected_effect": "  "}
    invalid = client.post(STEP + "?lang=de", data=draft)
    assert invalid.status_code == 400
    assert "My draft" in invalid.text and "erwartete Wirkung" in invalid.text
    assert "data-rejected" in invalid.text
    redacted = client.post(STEP, data={**draft, "step_command": secret})
    assert secret not in redacted.text and "My draft" in redacted.text
    assert _stored(state).revision == before.revision
    saved = client.post(
        STEP,
        data={**form, "step_expected_effect": "New result"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    stale = client.post(STEP, data={**form, "step_expected_effect": "Stale result"})
    assert stale.status_code == 412 and "Stale result" in stale.text
    assert 'name="if_match" value="' + form["if_match"] + '"' in unescape(stale.text)
    assert stale.headers["etag"] != form["if_match"]
    stored = _stored(state)
    assert stored.data["steps"][1]["expected_effect"] == "New result"
    assert stored.data["steps"][1]["command"] == COMMAND
    assert stored.revision == before.revision + 1
