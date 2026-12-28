"""Authenticated catalog relationship forms and commands on a synthetic catalog."""

# ruff: noqa: F811
import re
from html import unescape

import pytest
from catalog_root_support import _asset, _login, root_client, root_state  # noqa: F401
from sqlalchemy import select

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.models import Relationship
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_human_principal, issue_browser_session


@pytest.fixture
def catalog(root_state, root_client):
    with root_state["session_factory"]() as session, session.begin():
        for key, kind in (
            ("plan", "project"), ("guide", "runbook"), ("choice", "decision"),
            ("lan", "network"), ("switch", "network"), ("router", "network"),
            ("machine", "host"), ("guest", "system"), ("reader", "service"),
            ("provider", "service"), ("sensor", "device"),
        ):
            data = minimal_object_data(kind)
            if kind == "network":
                data["network"]["category"] = "segment" if key == "lan" else key
            upsert_object(session, _asset(key, kind=kind, data=data))
        create_relationship(
            session, from_ref="host:machine", relation_type="hosts", to_ref="service:provider"
        )
    _login(root_client, root_state["owner_session"])
    return root_client


def _actor(state, roles):
    with state["session_factory"]() as session, session.begin():
        person = create_human_principal(
            session, login="relations.editor", display_name="Catalog editor",
            password="synthetic-ui-example-password",
        )
        for key, role in roles.items():
            create_object_grant(
                session, principal_id=person.id, object_id=key, role=role, scope=GrantScope.SELF
            )
        return issue_browser_session(session, principal_id=person.id, ttl_seconds=3600)


def _forms(page, path):
    assert page.status_code == 200
    for part in page.text.split("<form ")[1:]:
        form = part.split("</form>", 1)[0]
        if f'action="{path}?' not in form:
            continue
        action = unescape(form.split('action="', 1)[1].split('"', 1)[0])
        fields = {
            k: unescape(v)
            for k, v in re.findall('type="hidden" name="([^"]+)" value="([^"]*)"', form)
        }
        assert fields["if_match"] == page.headers["etag"]
        yield action, fields, form


def _editors(client, key):
    path = "/objects/" + key
    page = client.get(path + "?edit=relationship-add")
    return {
        data["relation_type"]: (action, data, form)
        for action, data, form in _forms(page, path + "/relationships")
    }


def _add(client, key, relation, target, **metadata):
    action, data, form = _editors(client, key)[relation]
    assert f'<option value="{target}"' in form
    return client.post(
        action, data=data | {"target_ref": target} | metadata, follow_redirects=False
    )


def test_registered_outgoing_editors_instead_of_impossible_placement(catalog):
    for key in ("plan", "guide", "choice", "lan"):
        editors = _editors(catalog, key)
        assert "hosts" not in editors and "uplinks_to" not in editors
        relation = "depends_on" if key == "lan" else "documents"
        _, fields, form = editors[relation]
        assert fields["direction"] == "outbound"
        assert 'value="service:reader"' in form
        assert f':{key}"' not in form
        assert _add(catalog, key, relation, "service:reader").status_code == 303
        assert 'value="service:reader"' not in _editors(catalog, key)[relation][2]


def test_place_eligible_children_and_add_dependency(catalog, root_state):
    host = _editors(catalog, "machine")
    assert 'value="system:guest"' in host["hosts"][2]
    assert 'value="service:provider"' not in host["hosts"][2]
    assert 'value="network:switch"' in host["attached_to"][2]
    assert 'value="network:lan"' not in host["attached_to"][2]
    assert _add(catalog, "machine", "hosts", "system:guest").status_code == 303
    guest = _editors(catalog, "guest")
    assert 'value="service:reader"' in guest["hosts"][2]
    assert 'value="service:provider"' not in guest["hosts"][2]
    assert _editors(catalog, "reader")["hosts"][1]["direction"] == "inbound"
    assert _add(catalog, "guest", "hosts", "service:reader").status_code == 303
    assert "hosts" not in _editors(catalog, "reader")
    assert _add(catalog, "reader", "depends_on", "service:provider").status_code == 303
    with root_state["session_factory"]() as session:
        assert set(session.execute(select(
            Relationship.from_ref, Relationship.relation_type, Relationship.to_ref
        ))) == {
            ("host:machine", "hosts", "service:provider"),
            ("host:machine", "hosts", "system:guest"),
            ("system:guest", "hosts", "service:reader"),
            ("service:reader", "depends_on", "service:provider"),
        }


def test_empty_editor_conceals_targets_and_rejects_impossible_post(catalog, root_state):
    editor = _actor(root_state, {"plan": Role.EDITOR, "guide": Role.DISCOVERER})
    _login(catalog, editor)
    path = "/objects/plan"
    for lang, message in (("en", "No eligible targets"), ("de", "Keine passenden Zielobjekte")):
        page = catalog.get(path + "?edit=relationship-add&lang=" + lang)
        assert not list(_forms(page, path + "/relationships"))
        assert message in page.text
        assert "service:reader" not in page.text
    payload = {
        "csrf_token": editor.csrf_token, "if_match": page.headers["etag"],
        "direction": "outbound", "relation_type": "documents", "target_ref": "service:reader",
    }
    assert catalog.post(path + "/relationships", data=payload).status_code == 404
    _login(catalog, root_state["owner_session"])
    payload.update(csrf_token=root_state["owner_session"].csrf_token, relation_type="hosts")
    assert catalog.post(path + "/relationships", data=payload).status_code == 422
    assert catalog.get(path).headers["etag"] == page.headers["etag"]


def test_placement_needs_child_ownership_parent_create_and_no_existing_parent(catalog, root_state):
    editor = _actor(root_state, {
        "existing-object": Role.OWNER, "machine": Role.EDITOR, "reader": Role.VIEWER,
        "guest": Role.OWNER, "provider": Role.OWNER,
    })
    _login(catalog, editor)
    assert "hosts" not in _editors(catalog, "machine")
    choices = _editors(catalog, "existing-object")["hosts"][2]
    assert 'value="system:guest"' in choices
    assert 'value="service:reader"' not in choices
    assert 'value="service:provider"' not in choices
    assert "hosts" not in _editors(catalog, "guest")
    assert "hosts" not in _editors(catalog, "reader")


def test_concealed_placement_and_visible_uplink_cycle_are_not_candidates(catalog, root_state):
    assert _add(catalog, "switch", "uplinks_to", "network:router").status_code == 303
    assert "uplinks_to" not in _editors(catalog, "router")
    editor = _actor(root_state, {
        "existing-object": Role.OWNER, "reader": Role.OWNER, "provider": Role.OWNER,
    })
    _login(catalog, editor)
    hosts = _editors(catalog, "existing-object")["hosts"][2]
    assert 'value="service:reader"' in hosts and 'value="service:provider"' not in hosts
    assert "hosts" not in _editors(catalog, "provider")
    assert "host:machine" not in catalog.get("/objects/provider?edit=relationship-add").text


def test_responsibility_picker_requires_both_owners_and_one_free_slot(catalog, root_state):
    editor = _actor(root_state, {
        "guide": Role.OWNER, "reader": Role.OWNER, "provider": Role.EDITOR,
    })
    _login(catalog, editor)
    relation = "operations_runbook_for"
    form = _editors(catalog, "guide")[relation][2]
    assert 'value="service:reader"' in form
    assert 'value="service:provider"' not in form
    assert _add(catalog, "guide", relation, "service:reader").status_code == 303
    _login(catalog, root_state["owner_session"])
    assert relation not in _editors(catalog, "guide")
