"""Synthetic browser coverage for documented path lookup and logical relationship edits."""

import json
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


def _save(client, target, entries, *, relation="routes_via", etag=None):
    return client.post(
        f"{SOURCE}/relationships",
        data={
            "csrf_token": client.cookies[AUTH_CSRF_COOKIE_NAME],
            "if_match": etag or client.get(SOURCE).headers["etag"],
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
