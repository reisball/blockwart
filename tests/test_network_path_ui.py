"""Synthetic browser coverage for documented path lookup and logical relationship edits."""

import json
import re
from html import unescape

import pytest
from fastapi.testclient import TestClient

from blockwart.api.deps import get_session
from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.main import create_app
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_human_principal, issue_browser_session
from blockwart.ui.security import AUTH_CSRF_COOKIE_NAME, AUTH_SESSION_COOKIE_NAME

SOURCE = "/objects/path-client"
HOST_ROUTE = {
    "destination": "192.0.2.42/32",
    "ingress_interface": "vpn0",
    "egress_interface": "lan0",
    "snat": True,
}


@pytest.fixture
def browsers(alembic_session_factory):
    objects = {
        "path-client": ("host", None),
        "path-child": ("service", None),
        "path-sensor": ("device", "sensor"),
        "path-lan": ("network", "segment"),
        "path-router": ("network", "router"),
        "path-vpn": ("service", None),
        "concealed-hop": ("service", None),
    }
    cookies = []
    with alembic_session_factory() as session, transaction(session):
        for object_id, (kind, category) in objects.items():
            data = {"schema_version": 1}
            if category:
                data[kind] = {"category": category}
            upsert_object(
                session,
                CatalogObjectIn(id=object_id, label=object_id, kind=kind, data=data),
            )
        create_relationship(
            session, from_ref="host:path-client", relation_type="hosts", to_ref="service:path-child"
        )
        for role in (Role.OWNER, Role.VIEWER):
            person = create_human_principal(
                session,
                login=f"path.{role.value}",
                display_name=f"Path {role.value}",
                password="synthetic-ui-example-password",
            )
            for object_id in objects:
                if role == Role.VIEWER and object_id == "concealed-hop":
                    continue
                create_object_grant(
                    session,
                    principal_id=person.id,
                    object_id=object_id,
                    role=role,
                    scope=GrantScope.SELF,
                )
            browser = issue_browser_session(session, principal_id=person.id, ttl_seconds=3600)
            cookies.append(
                {
                    AUTH_SESSION_COOKIE_NAME: browser.value,
                    AUTH_CSRF_COOKIE_NAME: browser.csrf_token,
                }
            )

    def get_test_session():
        with alembic_session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_session] = get_test_session
    with (
        TestClient(app, cookies=cookies[0]) as owner,
        TestClient(app, cookies=cookies[1]) as viewer,
    ):
        yield owner, viewer


def _save(client, target, entries, *, relation="routes_via", etag=None, source=SOURCE):
    return client.post(
        f"{source}/relationships",
        data={
            "csrf_token": client.cookies[AUTH_CSRF_COOKIE_NAME],
            "if_match": etag or client.get(source).headers["etag"],
            "direction": "outbound",
            "relation_type": relation,
            "target_ref": target,
            "entries_json": entries if isinstance(entries, str) else json.dumps(entries),
        },
        follow_redirects=False,
    )


def _panel(client, query="", source=SOURCE):
    response = client.get(source + query)
    assert response.status_code == 200
    return response.text.split('id="network-path"', 1)[1].split("</section>", 1)[0]


def test_documented_path_ui_inventory_lookup_and_scope(browsers):
    owner, viewer = browsers
    memberships = [
        {"interface": "eth0", "kind": "segment"},
        {"interface": "tun0", "kind": "overlay"},
    ]
    assert _save(owner, "network:path-lan", memberships, relation="member_of").status_code == 303
    v6 = {"destination": "2001:db8::/64", "snat": False}
    assert _save(owner, "service:path-vpn", [HOST_ROUTE, v6]).status_code == 303
    inventory = _panel(viewer)
    assert "All documented routes" in inventory
    assert "Direct: host:path-client" in inventory
    assert "eth0" in inventory and "tun0" in inventory and "Overlay" in inventory
    assert "2001:db8::/64" in inventory and "192.0.2.42/32" in inventory
    route = _panel(viewer, "?destination=192.0.2.42&lang=de")
    assert "Spezifischste Route" in route and "Routing-Abhängigkeit" in route
    assert "service:path-vpn" in route and "2001:db8" not in route
    assert "Eingang: vpn0" in route and "Ausgang: lan0" in route and "SNAT: Ja" in route
    assert "SNAT: No" in _panel(viewer, "?destination=2001:db8::1&lang=en")
    for ip in ("192.0.2.43", "198.51.100.1"):
        assert "No matching route documented" in _panel(viewer, f"?destination={ip}")
    child = _panel(viewer, "?destination=192.0.2.42", "/objects/path-child")
    assert "Inherited from: host:path-client" in child and "service:path-vpn" not in child
    assert "No matching route documented" in child
    assert "single IPv4 or IPv6" in _panel(viewer, "?destination=not-an-ip")
    assert _save(owner, "network:path-router", [HOST_ROUTE]).status_code == 303
    ties = _panel(viewer, "?destination=192.0.2.42")
    assert "Ambiguous" in ties and "network:path-router" in ties and "service:path-vpn" in ties


def test_documented_path_ui_excludes_concealed_dependency_and_read_only_edits(browsers):
    owner, viewer = browsers
    assert _save(owner, "service:concealed-hop", [HOST_ROUTE]).status_code == 303
    assert _save(owner, "network:path-router", [{"destination": "192.0.2.0/24"}]).status_code == 303
    query = "?destination=192.0.2.42&edit=relationship-add"
    visible = _panel(viewer, query)
    assert "192.0.2.0/24" in visible and "SNAT" not in visible
    document = viewer.get(SOURCE + query).text
    assert "concealed-hop" not in document and "192.0.2.42/32" not in document
    assert "entries_json" not in document
    assert _save(viewer, "service:path-vpn", [HOST_ROUTE]).status_code == 403
    assert "concealed-hop" in _panel(owner, query) and "192.0.2.0/24" not in _panel(owner, query)


def test_logical_relationship_forms_validate_and_replace_complete_lists(browsers):
    owner, _ = browsers
    form = owner.get("/objects/path-sensor?edit=relationship-add&lang=de").text
    assert "Netzwerkmitgliedschaft" in form and "Routen über Gateway" in form
    membership, routes = form.split('name="relation_type" value="member_of"')[1].split(
        'name="relation_type" value="routes_via"'
    )
    assert "network:path-lan" in membership and "network:path-router" not in membership
    routes = routes.split("</form>", 1)[0]
    assert "network:path-lan" not in routes
    assert "network:path-router" in routes and "service:path-vpn" in routes
    etag = owner.get(SOURCE).headers["etag"]
    for bad in ("not json", [], [{"destination": "192.0.2.42/24"}]):
        assert _save(owner, "service:path-vpn", bad).status_code == 422
    assert owner.get(SOURCE).headers["etag"] == etag
    assert _save(owner, "service:path-vpn", [HOST_ROUTE]).status_code == 303
    edit = unescape(owner.get(SOURCE + "?edit=relationship-add&lang=en").text)
    assert "Replace entire list · service:path-vpn" in edit
    assert '"destination": "192.0.2.42/32"' in edit
    add = edit.split('name="relation_type" value="routes_via"', 1)[1].split("</form>", 1)[0]
    assert "service:path-vpn" not in add
    updated = [HOST_ROUTE, {"destination": "2001:db8::/64"}]
    stale = _save(owner, "service:path-vpn", updated, etag=etag)
    assert stale.status_code == 412
    retry = unescape(stale.text).split("Replace entire list · service:path-vpn", 1)[1]
    assert f'name="if_match" value="{etag}"' in retry.split("</form>", 1)[0]
    assert _save(owner, "service:path-vpn", updated).status_code == 303
    assert "2001:db8::/64" in _panel(owner)


def _removal_form(client, source, relation, target):
    page = client.get(source + "?edit=relationship-add&lang=en")
    for form in page.text.split("<form ")[1:]:
        form = form.split("</form>", 1)[0]
        if f'action="{source}/relationships/remove-path?' not in form:
            continue
        fields = re.findall(r'name="([^"]+)" value="([^"]*)"', form)
        data = {key: unescape(value) for key, value in fields}
        if data["relation_type"] == relation and data["to_ref"] == target:
            assert data["csrf_token"] == client.cookies[AUTH_CSRF_COOKIE_NAME]
            assert data["if_match"] == page.headers["etag"]
            return unescape(form.split('action="', 1)[1].split('"', 1)[0]), data
    pytest.fail(f"No removal form for {relation} {target}")


def test_removing_last_direct_membership_restores_inheritance(browsers):
    owner, viewer = browsers
    child = "/objects/path-child"
    target = "network:path-lan"
    for source, interface in ((SOURCE, "parent0"), (child, "child0")):
        entries = [{"interface": interface, "kind": "segment"}]
        assert _save(owner, target, entries, relation="member_of", source=source).status_code == 303
    before = _panel(viewer, source=child)
    assert "child0" in before and "parent0" not in before
    action, data = _removal_form(owner, child, "member_of", target)
    assert data["from_ref"] == "service:path-child"
    response = owner.post(action, data=data, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith(child + "?")
    assert "The network relationship was removed." in owner.get(response.headers["location"]).text
    after = _panel(viewer, source=child)
    assert "Inherited from: host:path-client" in after and "parent0" in after
    assert "child0" not in after
    assert "/relationships/remove-path" not in owner.get(child + "?edit=relationship-add").text


def test_removing_routes_checks_triplet_csrf_permissions_and_revision(browsers):
    owner, viewer = browsers
    target = "service:path-vpn"
    old = owner.get(SOURCE).headers["etag"]
    assert _save(owner, target, [HOST_ROUTE]).status_code == 303
    action, data = _removal_form(owner, SOURCE, "routes_via", target)
    assert data["from_ref"] == "host:path-client"
    assert "/relationships/remove-path" not in viewer.get(SOURCE + "?edit=relationship-add").text
    peer = "/objects/path-vpn"
    assert "/relationships/remove-path" not in owner.get(peer + "?edit=relationship-add").text
    for changes, status in (
        ({"csrf_token": "invalid"}, 403),
        ({"if_match": old}, 412),
        ({"if_match": ""}, 428),
        ({"relation_type": "hosts", "to_ref": "service:path-child"}, 422),
        ({"to_ref": "network:path-router"}, 404),
    ):
        assert owner.post(action, data=data | changes).status_code == status
    denied = data | {"csrf_token": viewer.cookies[AUTH_CSRF_COOKIE_NAME]}
    assert viewer.post(action, data=denied).status_code == 403
    inbound = data | {"if_match": owner.get(peer).headers["etag"]}
    assert owner.post(action.replace(SOURCE, peer), data=inbound).status_code == 422
    assert owner.get(SOURCE).headers["etag"] == data["if_match"]
    assert "192.0.2.42/32" in _panel(viewer)
    result = owner.post(action, data=data, follow_redirects=False)
    assert result.status_code == 303
    assert owner.get(SOURCE).headers["etag"] != data["if_match"]
    assert "No routes documented." in _panel(viewer)


def test_path_removal_requires_read_not_just_discovery_of_target(browsers, alembic_session_factory):
    owner, _ = browsers
    target = "service:concealed-hop"
    assert _save(owner, target, [HOST_ROUTE]).status_code == 303
    assert _save(owner, "service:path-vpn", [{"destination": "2001:db8::/64"}]).status_code == 303
    action, data = _removal_form(owner, SOURCE, "routes_via", target)
    with alembic_session_factory() as session, transaction(session):
        editor = create_human_principal(
            session,
            login="path.editor",
            display_name="Path editor",
            password="synthetic-ui-example-password",
        )
        for object_id, role in (
            ("path-client", Role.EDITOR),
            ("concealed-hop", Role.DISCOVERER),
            ("path-vpn", Role.VIEWER),
        ):
            create_object_grant(
                session,
                principal_id=editor.id,
                object_id=object_id,
                role=role,
                scope=GrantScope.SELF,
            )
        browser = issue_browser_session(session, principal_id=editor.id, ttl_seconds=3600)
    cookies = {AUTH_SESSION_COOKIE_NAME: browser.value, AUTH_CSRF_COOKIE_NAME: browser.csrf_token}
    with TestClient(owner.app, cookies=cookies) as client:
        edit = client.get(SOURCE + "?edit=relationship-add")
        assert edit.text.count("/relationships/remove-path") == 1
        fields = data | {"if_match": edit.headers["etag"], "csrf_token": browser.csrf_token}
        assert client.post(action, data=fields).status_code == 404
        visible, form = _removal_form(client, SOURCE, "routes_via", "service:path-vpn")
        assert client.post(visible, data=form, follow_redirects=False).status_code == 303
    after = _panel(owner)
    assert "192.0.2.42/32" in after and "2001:db8::/64" not in after


@pytest.mark.parametrize(
    ("relation", "target", "field", "safe"),
    [
        ("member_of", "network:path-lan", "interface", {"kind": "overlay"}),
        ("routes_via", "service:path-vpn", "ingress_interface", HOST_ROUTE),
    ],
)
def test_network_retry_redacts_sensitive_entries(browsers, relation, target, field, safe):
    owner, _ = browsers
    etag = owner.get(SOURCE).headers["etag"]
    marker = "ghp_" + "x" * 24
    entries = json.dumps([{**safe, field: marker}])
    for payload in (entries, entries[:-1]):
        failed = _save(owner, target, payload, relation=relation, etag=etag)
        assert failed.status_code == 422
        assert marker not in unescape(failed.text)
        form = unescape(failed.text).split(f'name="relation_type" value="{relation}"')[1]
        form = form.split("</form>", 1)[0]
        draft = form.split('name="entries_json"', 1)[1].split(">", 1)[1].split("</textarea>")[0]
        if payload == entries:
            assert json.loads(draft) == [{**safe, field: ""}]
        assert owner.get(SOURCE).headers["etag"] == etag


def test_path_form_commands_record_original_instances(browsers, alembic_session_factory):
    from sqlalchemy import select

    from blockwart.models import AuditEvent, CatalogObject

    owner, _ = browsers
    target = "service:path-vpn"
    for snat in (True, False):
        assert _save(owner, target, [HOST_ROUTE | {"snat": snat}]).status_code == 303
    action, data = _removal_form(owner, SOURCE, "routes_via", target)
    assert owner.post(action, data=data, follow_redirects=False).status_code == 303
    with alembic_session_factory() as session:
        instances = {
            f"{item.kind}:{item.id}": item.instance_id
            for item in session.scalars(
                select(CatalogObject).where(CatalogObject.id.in_(["path-client", "path-vpn"]))
            )
        }
        events = session.scalars(select(AuditEvent).where(AuditEvent.object_id == "path-client"))
        recorded = [
            event
            for event in events
            if json.loads(event.details_json).get("relation_type") == "routes_via"
        ]
        assert sorted(event.action for event in recorded) == [
            "relationship_create",
            "relationship_delete",
            "relationship_metadata_replace",
        ]
        for event in recorded:
            assert json.loads(event.details_json)["path_instances"] == instances


def test_route_editor_field_errors_and_complete_replacement(browsers, alembic_session_factory):
    from sqlalchemy import select

    from blockwart.models import Relationship

    owner, _ = browsers
    target = "service:path-vpn"
    assert _save(owner, target, [HOST_ROUTE]).status_code == 303
    etag = owner.get(SOURCE).headers["etag"]
    bad = {"destination": "192.0.2.1/24", "egress_interface": "draft0", "snat": False}
    rejected = _save(owner, target, [HOST_ROUTE, bad], etag=etag)
    assert rejected.status_code == 422 and rejected.headers["etag"] == etag
    edit = unescape(rejected.text).split("Replace entire list · service:path-vpn", 1)[1]
    form = edit.split("</form>", 1)[0]
    assert 'data-path-column="destination"' in form
    assert 'data-path-error="1:destination"' in form and "CIDR" in form
    assert "draft0" in form and "192.0.2.1/24" in form and "snat" in form
    assert 'name="entries_json"' in form
    corrected = [HOST_ROUTE, bad | {"destination": "192.0.2.0/24"}]
    assert _save(owner, target, corrected, etag=etag).status_code == 303
    with alembic_session_factory() as session:
        edge = session.scalar(
            select(Relationship).where(
                Relationship.from_ref == "host:path-client",
                Relationship.relation_type == "routes_via",
                Relationship.to_ref == target,
            )
        )
        assert json.loads(edge.metadata_json) == {"routes": corrected}
