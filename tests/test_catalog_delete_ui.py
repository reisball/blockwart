"""The object confirmation is deliberate and cannot replace server-side checks."""

# ruff: noqa: F811
import re
from html import unescape

from catalog_root_support import (
    _asset,
    _login,
    root_client,  # noqa: F401
    root_state,  # noqa: F401
)
from sqlalchemy import select

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import AuditEvent, CatalogObject, Relationship
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object

URL = "/objects/existing-object"


def form(client, state):
    _login(client, state["owner_session"])
    page = client.get(URL)
    assert page.status_code == 200
    assert "data-object-delete" in page.text
    assert "<code>host:existing-object</code>" in page.text
    assert 'name="confirm_delete" value="existing-object"' in page.text
    section = page.text.split("data-object-delete", 1)[1].split("</details>", 1)[0]
    return {
        "csrf_token": state["owner_session"].csrf_token,
        "if_match": unescape(re.search(r'name="if_match" value="([^"]+)"', section)[1]),
    }


def test_delete_requires_explicit_target_and_reports_success(root_client, root_state):
    fields = form(root_client, root_state)
    for extra in ({}, {"confirm_delete": "unrelated"}):
        response = root_client.post(URL + "/delete", data={**fields, **extra})
        assert response.status_code == 422
        assert root_client.get(URL).status_code == 200
    fields["confirm_delete"] = "existing-object"
    response = root_client.post(URL + "/delete", data=fields)
    assert response.status_code == 200
    assert "Catalog object deleted." in response.text
    assert root_client.get(URL).status_code == 404
    with root_state["session_factory"]() as session:
        assert session.get(CatalogObject, "existing-object") is None
        assert session.scalars(select(AuditEvent.action)).all().count("delete") == 1


def test_delete_refuses_stale_and_referenced_object(root_client, root_state):
    fields = form(root_client, root_state)
    fields["confirm_delete"] = "existing-object"
    with root_state["session_factory"]() as session, session.begin():
        session.get(CatalogObject, "existing-object").revision += 1
        upsert_object(session, _asset("child", kind="system"))
        session.add(
            Relationship(
                from_ref="host:existing-object", relation_type="hosts", to_ref="system:child"
            )
        )
    stale = root_client.post(URL + "/delete", data=fields)
    assert stale.status_code == 412 and "changed" in stale.text
    fields.update(form(root_client, root_state))
    blocked = root_client.post(URL + "/delete", data=fields)
    assert blocked.status_code == 409 and "references" in blocked.text
    with root_state["session_factory"]() as session:
        assert session.get(CatalogObject, "existing-object") is not None
        assert session.scalars(select(Relationship.to_ref)).one() == "system:child"
        assert "delete" not in session.scalars(select(AuditEvent.action)).all()


def test_reader_has_no_delete_action(root_client, root_state):
    fields = form(root_client, root_state)
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session,
            principal_id=root_state["human_admin_id"],
            object_id="existing-object",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    _login(root_client, root_state["admin_session"])
    page = root_client.get(URL)
    assert page.status_code == 200 and "data-object-delete" not in page.text
    fields.update(
        confirm_delete="existing-object", csrf_token=root_state["admin_session"].csrf_token
    )
    assert root_client.post(URL + "/delete", data=fields).status_code == 403
    assert root_client.get(URL).status_code == 200
