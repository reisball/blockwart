"""Authenticated catalog relationship forms and commands on a synthetic catalog."""

# ruff: noqa: F811
import json
import re
from html import unescape

import pytest
from catalog_root_support import _asset, _login, root_client, root_state  # noqa: F401
from sqlalchemy import select
from test_impact_ui import panel

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.models import AuditEvent, CatalogObject, Relationship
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


def _state(state):
    with state["session_factory"]() as session:
        return (
            dict(session.execute(select(CatalogObject.id, CatalogObject.revision)).all()),
            set(session.execute(select(
                Relationship.from_ref, Relationship.relation_type, Relationship.to_ref,
                Relationship.metadata_json,
            ))),
            list(session.scalars(select(AuditEvent.id).where(
                AuditEvent.action == "relationship_delete"
            ))),
        )


def _correction(client, source, relation, target, *, view="", language="en", key=None):
    path = "/objects/" + (key or source.split(":")[1])
    page = client.get(path + "?view=topology&lang=" + language + view)
    assert '<details class="relationship-removal">' in page.text
    route = {
        "attached_to": "detach", "member_of": "remove-path", "routes_via": "remove-path",
    }.get(relation, "remove")
    for action, data, form in _forms(page, path + "/relationships/" + route):
        if (data["from_ref"], data.get("relation_type", "attached_to"), data["to_ref"]) != (
            source, relation, target
        ):
            continue
        assert "view=topology" in action
        html = unescape(form)
        description = html.split("<input", 1)[0]
        assert description.index(source) < description.index("→") < description.index(target)
        assert relation in html and 'type="submit"' in html
        cancel = re.search(r'href="([^"]+)"', html)[1]
        assert cancel.startswith(path + "?") and "view=topology" in cancel
        return action, data, html, cancel
    pytest.fail(f"Missing correction: {source} {relation} {target}")


def _relationship_list(client, key):
    page = client.get("/objects/" + key)
    assert page.status_code == 200
    return page.text.split('id="relationships"', 1)[1].split("</section>", 1)[0]


def test_dependency_correction_changes_impact_and_records_the_exact_edge(catalog, root_state):
    source, target = "service:reader", "service:provider"
    assert _add(catalog, "reader", "depends_on", target).status_code == 303
    assert target in _relationship_list(catalog, "reader")
    assert source in _relationship_list(catalog, "provider")
    assert target in panel(catalog, "reader", analysis="prerequisites")
    impact = panel(catalog, "provider", analysis="impact")
    assert source in impact and "is required by" in impact
    before, edges, _ = _state(root_state)
    action, data, form, cancel = _correction(catalog, source, "depends_on", target)
    assert "impact analysis" in form and "component" in form
    assert catalog.get(cancel).status_code == 200
    assert _state(root_state) == (before, edges, [])
    response = catalog.post(action, data=data, follow_redirects=False)
    assert response.status_code == 303
    assert "The catalog relationship was removed." in catalog.get(response.headers["location"]).text
    assert target not in _relationship_list(catalog, "reader")
    assert source not in _relationship_list(catalog, "provider")
    assert source not in panel(catalog, "provider", analysis="impact")
    assert target not in panel(catalog, "reader", analysis="prerequisites")
    after, remaining, deletions = _state(root_state)
    assert after == before | {key: before[key] + 1 for key in ("reader", "provider")}
    assert remaining == edges - {(source, "depends_on", target, "{}")}
    assert len(deletions) == 1
    with root_state["session_factory"]() as session:
        event = session.get(AuditEvent, deletions[0])
        details = json.loads(event.details_json)
        assert event.actor == root_state["human_owner_id"] and event.object_id == "reader"
        assert details["before"] == {
            "from_ref": source, "relation_type": "depends_on", "to_ref": target, "metadata": {}
        }
        assert details["affected_revisions"] == {"provider": after["provider"]}


def test_correction_denials_and_race_preserve_both_endpoints(catalog, root_state):
    source, target = "service:reader", "service:provider"
    assert _add(catalog, "reader", "depends_on", target).status_code == 303
    action, data, _, _ = _correction(catalog, source, "depends_on", target)
    assert _add(catalog, "reader", "feeds", target).status_code == 303
    current = _state(root_state)
    assert catalog.post(action, data=data).status_code == 412
    action, data, _, _ = _correction(catalog, source, "depends_on", target)
    for changes, status in (
        ({"csrf_token": "invalid"}, 403),
        ({"if_match": ""}, 428),
        ({"relation_type": "hosts"}, 422),
        ({"relation_type": "member_of"}, 422),
        ({"relation_type": "supports"}, 404),
        ({"from_ref": target, "to_ref": source}, 422),
    ):
        assert catalog.post(action, data=data | changes).status_code == status
    assert _state(root_state) == current
    editor = _actor(root_state, {"reader": Role.VIEWER, "provider": Role.EDITOR})
    _login(catalog, editor)
    assert "/relationships/remove?" not in _relationship_list(catalog, "reader")
    assert "/relationships/remove?" not in _relationship_list(catalog, "provider")
    current = _state(root_state)
    assert catalog.post(action, data=data | {"csrf_token": editor.csrf_token}).status_code == 403
    assert _state(root_state) == current
    _login(catalog, root_state["owner_session"])
    action, data, _, _ = _correction(catalog, source, "depends_on", target)
    assert catalog.post(action, data=data, follow_redirects=False).status_code == 303
    current = _state(root_state)
    assert catalog.post(action, data=data).status_code == 412
    assert _state(root_state) == current
    assert (source, "feeds", target, "{}") in current[1]


def test_uplink_attachment_and_network_path_corrections(catalog, root_state):
    for source, relation, target, metadata, consequence in (
        ("network:switch", "uplinks_to", "network:router", {"mode": "trunk"}, "topology"),
        ("device:sensor", "attached_to", "host:machine", {"link_kind": "usb"}, "attachment"),
        ("service:reader", "member_of", "network:lan", {
            "entries_json": '[{"interface":"eth0","kind":"segment"}]'
        }, "memberships"),
        ("service:reader", "routes_via", "network:router", {
            "entries_json": '[{"destination":"192.0.2.0/24"}]'
        }, "routes"),
    ):
        assert _add(catalog, source.split(":")[1], relation, target, **metadata).status_code == 303
        action, data, form, _ = _correction(catalog, source, relation, target)
        assert consequence in form
        if relation in {"member_of", "routes_via"}:
            _, _, edit, _ = _correction(
                catalog, source, relation, target, view="&edit=relationship-add"
            )
            assert consequence in edit
        if relation == "attached_to":
            _, _, inbound, _ = _correction(catalog, source, relation, target, key="machine")
            assert consequence in inbound
        before = _state(root_state)
        assert catalog.post(action, data=data, follow_redirects=False).status_code == 303
        _, after, _ = _state(root_state)
        assert after == {edge for edge in before[1] if edge[:3] != (source, relation, target)}


def test_placement_explains_invariant_and_cannot_be_detached(catalog, root_state):
    page = catalog.get("/objects/machine?lang=de")
    assert "Platzierung" in page.text and "ohne Elternobjekt" in page.text
    for key in ("machine", "provider"):
        assert "/relationships/remove?" not in _relationship_list(catalog, key)
    current = _state(root_state)
    result = catalog.post("/objects/machine/relationships/remove", data={
        "csrf_token": root_state["owner_session"].csrf_token,
        "from_ref": "host:machine", "to_ref": "service:provider",
        "relation_type": "hosts", "if_match": page.headers["etag"],
    })
    assert result.status_code == 422
    assert _state(root_state) == current


def test_removing_a_hidden_dependency_requires_read_on_the_target(catalog, root_state):
    source, target = "service:reader", "service:provider"
    assert _add(catalog, "reader", "depends_on", target).status_code == 303
    action, data, _, _ = _correction(catalog, source, "depends_on", target)
    editor = _actor(root_state, {"reader": Role.EDITOR, "provider": Role.DISCOVERER})
    _login(catalog, editor)
    assert "/relationships/remove?" not in _relationship_list(catalog, "reader")
    current = _state(root_state)
    payload = data | {
        "if_match": catalog.get("/objects/reader").headers["etag"], "csrf_token": editor.csrf_token,
    }
    assert catalog.post(action, data=payload).status_code == 404
    assert _state(root_state) == current


def test_runbook_removal_rolls_back_if_it_would_lose_its_last_owner(catalog, root_state):
    source, relation, target = "runbook:guide", "operations_runbook_for", "service:reader"
    assert _add(catalog, "guide", relation, target).status_code == 303
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session, principal_id=root_state["scoped_id"], object_id="reader",
            role=Role.OWNER, scope=GrantScope.RESPONSIBILITY,
        )
    editor = _actor(root_state, {"guide": Role.EDITOR, "reader": Role.OWNER})
    _login(catalog, editor)
    assert "/relationships/remove?" not in _relationship_list(catalog, "guide")
    _login(catalog, root_state["owner_session"])
    action, data, form, _ = _correction(catalog, source, relation, target, language="de")
    assert "geerbte Zugriffsrechte" in form and "Entfernung bestätigen" in form
    current = _state(root_state)
    conflict = catalog.post(action, data=data)
    assert conflict.status_code == 409 and 'role="alert"' in conflict.text
    assert _state(root_state) == current
