"""Access edits address the original saved rows, not their positions after removal."""

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import get_object, upsert_object

URL = "/objects/sample/access"


@pytest.fixture
def access_editor(root_client, root_state):  # noqa: F811
    data = {
        "schema_version": 1,
        "owner": "Example team",
        "endpoints": [{"id": "console", "type": "Web", "url": "https://app.example"}],
        "access_methods": [
            {"id": "console-login", "type": "admin_web", "endpoint_id": "console"},
            {"type": "admin_api", "endpoint": "https://app.example/api", "auth_mode": "key"},
            {
                "type": "ssh",
                "endpoint": "ssh://app.example",
                "auth_mode": "key",
                "notes": "Keep this note",
                "credential_references": ["credential_reference:sample-key"],
            },
        ],
    }
    factory = root_state["session_factory"]
    with factory() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="sample-key",
                kind="credential_reference",
                label="Key metadata",
                data={
                    "schema_version": 1,
                    "provider": "infisical",
                    "reference": {"path": "/example", "key": "KEY"},
                    "secret_value_stored": False,
                },
            ),
        )
        upsert_object(
            session,
            CatalogObjectIn(
                id="sample",
                kind="service",
                label="Example",
                data=data,
            ),
        )
        create_object_grant(
            session,
            principal_id=root_state["human_admin_id"],
            object_id="sample",
            role="viewer",
            scope="self",
        )
    browser = root_state["owner_session"]
    _login(root_client, browser)
    page = root_client.get("/objects/sample?edit=access")
    assert page.status_code == 200
    form = {
        "csrf_token": browser.csrf_token,
        "if_match": page.headers["etag"],
        "method_ref": ["service:sample"] * 4,
        "method_index": ["0", "1", "2", "3"],
        "method_remove": ["", "", ""],
        "method_type": ["admin_web", "admin_api", "ssh", ""],
        "method_endpoint": [
            "https://app.example",
            "https://app.example/api",
            "ssh://app.example",
            "",
        ],
        "method_auth_mode": ["unknown", "key", "key", ""],
    }
    return root_client, root_state, page, form, data


def _stored(state):
    with state["session_factory"]() as session:
        return get_object(session, "sample")


def test_remove_middle_method_preserves_bindings_references_and_blank_new_row(access_editor):
    client, state, page, form, data = access_editor
    response = client.post(
        URL, data={**form, "method_remove": ["", "1", ""]}, follow_redirects=False
    )
    assert response.status_code == 303
    first, _, last = data["access_methods"]
    assert _stored(state).data == {**data, "access_methods": [first, last]}
    controls = page.text.split('data-row-list="access-methods"', 1)[1].split("</tbody>", 1)[0]
    assert controls.count('<select name="method_remove"') == 3
    assert controls.count('<option value="">Keep</option>') == 3
    assert '<option value="1">Remove on save</option>' in controls
    assert (
        'name="method_remove"'
        not in page.text.split('data-row-template="access-methods"', 1)[1].split("</template>", 1)[
            0
        ]
    )
    stale = client.post(URL, data={**form, "method_remove": "0"}, follow_redirects=False)
    assert stale.status_code == 412
    assert _stored(state).data == {**data, "access_methods": [first, last]}


def test_multiple_removals_apply_after_edits_and_appends(access_editor):
    client, state, _, form, data = access_editor
    form["method_remove"] = ["0", "1"]
    form["method_endpoint"][0] = ""
    form["method_auth_mode"][2] = "key-only"
    # The first new row is empty; a second new row is filled.
    form["method_ref"].append("service:sample")
    form["method_index"].append("4")
    form["method_type"].append("ssh")
    form["method_endpoint"].append("ssh://other.example")
    form["method_auth_mode"].append("")
    response = client.post(URL, data=form, follow_redirects=False)
    assert response.status_code == 303
    assert _stored(state).data == {
        **data,
        "access_methods": [
            {**data["access_methods"][2], "auth_mode": "key-only"},
            {"type": "ssh", "endpoint": "ssh://other.example"},
        ],
    }


def test_removal_requires_revision(access_editor):
    client, state, _, form, data = access_editor
    form.pop("if_match")
    response = client.post(URL, data={**form, "method_remove": "1"}, follow_redirects=False)
    assert response.status_code == 428
    assert _stored(state).data == data


@pytest.mark.parametrize("clear_all", [True, False])
def test_clearing_saved_method_requires_explicit_removal(access_editor, clear_all):
    client, state, page, form, data = access_editor
    form["method_endpoint"][1] = ""
    if clear_all:
        form["method_type"][1] = form["method_auth_mode"][1] = ""
    else:
        form["method_remove"] = "0"
    response = client.post(URL, data=form, follow_redirects=False)
    assert response.status_code == 422
    assert "Access row 2:" in response.text
    assert _stored(state).data == data
    assert page.headers["etag"] == f'"rev-{_stored(state).revision}"'


@pytest.mark.parametrize("selector", ["2", "3", "7", ["1", "1"]])
def test_referenced_or_invalid_removal_rejects_entire_edit(access_editor, selector):
    client, state, page, form, data = access_editor
    form["method_auth_mode"][0] = "session"
    response = client.post(URL, data={**form, "method_remove": selector}, follow_redirects=False)
    assert response.status_code == 422
    if selector == "2":
        assert "Unlink credential references" in response.text
    assert _stored(state).data == data
    assert page.headers["etag"] == f'"rev-{_stored(state).revision}"'


def test_access_viewer_cannot_remove_method(access_editor):
    client, state, _, form, data = access_editor
    viewer = state["admin_session"]
    _login(client, viewer)
    assert 'name="method_remove"' not in client.get("/objects/sample?edit=access").text
    response = client.post(
        URL,
        data={**form, "csrf_token": viewer.csrf_token, "method_remove": "1"},
        follow_redirects=False,
    )
    assert response.status_code == 403
    assert _stored(state).data == data
