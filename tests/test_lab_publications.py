"""Synthetic target-local publication rules and authorized service editor."""

# ruff: noqa: F811
from copy import deepcopy
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from pydantic import ValidationError
from sqlalchemy import select

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.publications import MAX_PUBLICATIONS, publication_endpoints, read_publications
from blockwart.models import AuditEvent, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import get_object, upsert_object

TARGET = "/objects/lab-target"
RULE = {"public_endpoint_id": "front", "backend_endpoint_id": "origin"}


def _data():
    return {
        "schema_version": 1,
        "endpoints": [
            {"id": "front", "type": "Web", "url": "https://edge.example.test/"},
            {"id": "origin", "type": "Web", "host": "app.example.test", "port": 8080},
        ],
        "publications": [dict(RULE)],
    }


def _service(data):
    return CatalogObjectIn(
        id="lab-target", kind="service", label="Target", lifecycle="active",
        health="degraded", summary="Synthetic service", data=data,
    )


def test_ordered_rules_are_local_detached_and_do_not_infer_forwarding():
    data = _data()
    data["publications"].append({
        **RULE, "match_path": "/docs/", "rewrite_path": "/", "tls": "terminate", "auth": "proxy",
    })
    stored = _service(data).data
    rows = read_publications(stored)
    assert rows == tuple(data["publications"])
    rows[0]["match_path"] = "/new"
    assert stored["publications"][0] == RULE
    assert not read_publications({"endpoints": stored["endpoints"]})
    assert not read_publications({"publications": [RULE]})
    with pytest.raises(ValidationError, match="only for service"):
        CatalogObjectIn(id="not-service", label="Host", kind="host", data=data)


@pytest.mark.parametrize("rules", [
    None,
    {},
    [None],
    [{"public_endpoint_id": "front"}],
    [{**RULE, "proxy": "service:proxy"}],
    [{**RULE, "backend_endpoint_id": "service:other"}],
    [{**RULE, "backend_endpoint_id": "front"}],
    [{**RULE, "public_endpoint_id": " front "}],
    [{**RULE, "auth": {"mode": "other"}}],
    [{**RULE, "auth": "custom"}],
    [{**RULE, "tls": True}],
    [{**RULE, "match_path": "https://proxy.example.test/"}],
    [{**RULE, "rewrite_path": "//proxy.example.test/path"}],
    [{**RULE, "match_path": "/docs#section"}],
    [{**RULE, "match_path": "/docs?mode=1"}],
    [{**RULE, "rewrite_path": "/a/../b"}],
    [{**RULE, "match_path": "/" + "x" * 512}],
    [RULE, {**RULE, "tls": "off"}],
    [{**RULE, "match_path": f"/{i}"} for i in range(MAX_PUBLICATIONS + 1)],
])
def test_closed_shape_and_unambiguous_routes(rules):
    data = {**_data(), "publications": rules}
    assert read_publications(data) == ()
    with pytest.raises(ValidationError):
        _service(data)


def test_declared_stable_ids_only_even_with_access_urls_and_duplicate_declarations():
    for missing in ("public_endpoint_id", "backend_endpoint_id"):
        data = _data()
        data["endpoints"] = [ep for ep in data["endpoints"] if ep["id"] != RULE[missing]]
        with pytest.raises(ValidationError, match=missing):
            _service(data)
        assert not read_publications(data)
    data = _data()
    del data["endpoints"][0]["id"]
    key = "web-443-edge-example-test"
    data["publications"][0]["public_endpoint_id"] = key
    assert publication_endpoints(data)[key] == 0
    assert not read_publications(data)
    with pytest.raises(ValidationError, match="public_endpoint_id"):
        _service(data)
    data["access_methods"] = [{"type": "admin_web", "endpoint": data["endpoints"].pop(0)["url"]}]
    assert not read_publications(data)
    with pytest.raises(ValidationError, match="public_endpoint_id"):
        _service(data)
    data = _data()
    data["endpoints"].insert(0, {**data["endpoints"][0], "id": "shadow"})
    assert not read_publications(data)
    with pytest.raises(ValidationError, match="public_endpoint_id"):
        _service(data)
    # A shadowed URL must not absorb a later, unrelated endpoint's slot.
    assert publication_endpoints(data) == {"origin": 2}
    data["endpoints"][1]["id"] = "origin"
    assert not publication_endpoints(data)


def test_never_generate_bindings_from_bare_credential_like_addresses():
    data = _data()
    data["endpoints"][0] = {"type": "Web", "host": "not-an-address@edge.example.test"}
    assert publication_endpoints(data) == {"origin": 1}


def _stored(state):
    with state["session_factory"]() as session:
        return get_object(session, "lab-target")


def _panel(response):
    return unescape(response.text.split('aria-labelledby="publications"', 1)[1]
                    .split("</section>", 1)[0])


def _save(client, state, etag, **changes):
    return client.post(
        TARGET + "/publications?view=topology&return_state=published123",
        data={
            "if_match": etag,
            "csrf_token": state["owner_session"].csrf_token,
            "publication_index": "new",
            "operation": "save",
            "public_endpoint_id": "web-443-edge-example-test-2",
            "backend_endpoint_id": "web-8080-app-example-test",
            "match_path": "/public",
            "rewrite_path": "/v1",
            "auth": "backend",
            "tls": "terminate",
            **changes,
        },
        follow_redirects=False,
    )


@pytest.fixture
def target(root_state, root_client):
    data = _data()
    data.pop("publications")
    for ep in data["endpoints"]:
        del ep["id"]
    data["endpoints"].insert(0, {"type": "Web", "url": "https://edge.example.test/other"})
    data["access_methods"] = [{"type": "admin_web", "endpoint_id": "web-8080-app-example-test"}]
    data["service_information"] = {"running_version": "1.2.3"}
    with root_state["session_factory"]() as session, session.begin():
        upsert_object(session, _service(data))
        for key in ("proxy-a", "proxy-b"):
            upsert_object(session, CatalogObjectIn(id=key, kind="service", label=key))
            session.add(Relationship(
                from_ref="service:" + key, relation_type="exposes", to_ref="service:lab-target",
            ))
    _login(root_client, root_state["owner_session"])
    return root_state


def test_editor_materializes_selected_ids_only_and_audits_each_change(target, root_client):
    page = root_client.get(TARGET + "?edit=publications&lang=en")
    assert page.status_code == 200
    panel = _panel(page)
    assert 'name="public_endpoint_id"' in panel and 'name="backend_endpoint_id"' in panel
    assert "No single proxy candidate" in panel and "proxy-a" not in panel
    assert "web-443-edge-example-test-2" in panel
    before = _stored(target)
    written = _save(root_client, target, page.headers["etag"])
    assert written.status_code == 303
    assert "return_state=published123" in written.headers["location"]
    assert written.headers["location"].endswith("#publications")
    saved = _stored(target)
    assert saved.revision == before.revision + 1
    assert (saved.summary, saved.health, saved.lifecycle) == (
        before.summary, before.health, before.lifecycle,
    )
    expected = deepcopy(before.data)
    expected["endpoints"][1]["id"] = "web-443-edge-example-test-2"
    expected["endpoints"][2]["id"] = "web-8080-app-example-test"
    expected["publications"] = [{
        "public_endpoint_id": "web-443-edge-example-test-2",
        "backend_endpoint_id": "web-8080-app-example-test",
        "match_path": "/public", "rewrite_path": "/v1", "tls": "terminate", "auth": "backend",
    }]
    assert saved.data == expected
    detail = root_client.get(written.headers["location"])
    assert "At the backend" in _panel(detail)
    assert "&publication=0#publications" in _panel(detail)
    edit = root_client.get(TARGET + "?edit=publications&publication=0&lang=de")
    assert "Reverse-Proxy-Regeln" in _panel(edit)
    assert 'name="match_path" value="/public"' in _panel(edit)
    assert 'value="terminate" selected' in _panel(edit)
    updated = _save(root_client, target, edit.headers["etag"], publication_index="0", auth="none")
    assert updated.status_code == 303
    expected["publications"][0]["auth"] = "none"
    assert _stored(target).data == expected
    deleted = _save(root_client, target, root_client.get(TARGET).headers["etag"],
                    publication_index="0", operation="remove")
    assert deleted.status_code == 303
    expected.pop("publications")
    assert _stored(target).data == expected
    with target["session_factory"]() as session:
        audits = session.scalars(select(AuditEvent).where(
            AuditEvent.object_id == "lab-target", AuditEvent.action == "update",
        )).all()
        assert len(audits) == 3
        assert all("publications" in audit.details_json for audit in audits)


def test_revision_conflict_rejected_drafts_and_network_endpoint_removal(target, root_client):
    page = root_client.get(TARGET + "?edit=publications&lang=en")
    etag = page.headers["etag"]
    missing = _save(root_client, target, etag, csrf_token="")
    invalid = _save(root_client, target, etag, csrf_token="invalid")
    assert missing.status_code == 422 and invalid.status_code == 403
    assert _save(root_client, target, "").status_code == 428
    bad = _save(root_client, target, etag, match_path="/lab?hidden=not-for-display")
    assert bad.status_code == 422
    assert "not-for-display" not in bad.text
    assert 'name="rewrite_path" value="/v1"' in _panel(bad)
    assert 'value="backend" selected' in _panel(bad)
    relative = _save(root_client, target, etag, match_path="relative")
    assert relative.status_code == 422
    assert 'name="match_path" value="relative"' in _panel(relative)
    assert _save(root_client, target, etag, publication_index="-1").status_code == 422
    assert _save(root_client, target, etag, public_endpoint_id="not-stored").status_code == 422
    assert _save(root_client, target, etag).status_code == 303
    saved = _stored(target)
    stale = _save(root_client, target, etag, match_path="/draft")
    assert stale.status_code == 412 and stale.headers["etag"] != etag
    assert f'name="if_match" value="{etag}"' in _panel(stale)
    assert 'name="match_path" value="/draft"' in _panel(stale)
    assert _save(root_client, target, stale.headers["etag"]).status_code == 422
    network = root_client.post(TARGET + "/network", data={
        "csrf_token": target["owner_session"].csrf_token,
        "if_match": stale.headers["etag"],
        "endpoint_type": ["Web", "", "Web"],
        "endpoint_url": ["https://edge.example.test/other", "", "app.example.test"],
        "endpoint_port": ["", "", "8080"],
    })
    assert network.status_code == 422
    assert _stored(target).revision == saved.revision
    assert _stored(target).data == saved.data


def test_existing_rule_survives_address_edits_and_stale_draft_cannot_recreate_it(
    target, root_client,
):
    first = root_client.get(TARGET).headers["etag"]
    assert _save(root_client, target, first).status_code == 303
    etag = root_client.get(TARGET).headers["etag"]
    assert _save(root_client, target, etag, publication_index="0").status_code == 303
    assert root_client.get(TARGET).headers["etag"] == etag
    updated = root_client.post(TARGET + "/network", data={
        "csrf_token": target["owner_session"].csrf_token,
        "if_match": etag,
        "endpoint_type": ["Web", "Web", "Web"],
        "endpoint_url": ["https://edge.example.test/other", "https://new.example.test/",
                         "app.example.test"],
        "endpoint_port": ["", "", "8080"],
    }, follow_redirects=False)
    assert updated.status_code == 303
    data = _stored(target).data
    assert data["endpoints"][1]["url"] == "https://new.example.test/"
    assert data["endpoints"][1]["id"] == read_publications(data)[0]["public_endpoint_id"]
    etag = root_client.get(TARGET).headers["etag"]
    deleted = _save(root_client, target, etag, publication_index="0", operation="remove")
    assert deleted.status_code == 303
    stale = _save(root_client, target, etag, publication_index="0", match_path="/draft")
    assert stale.status_code == 412
    panel = _panel(stale)
    assert 'name="match_path" value="/draft"' in panel
    assert 'value="save"' not in panel and 'value="remove"' not in panel
    assert "publications" not in _stored(target).data


def test_only_readable_proxy_candidates_and_writable_target_controls(target, root_client):
    with target["session_factory"]() as session, session.begin():
        for key in ("lab-target", "proxy-a"):
            create_object_grant(session, object_id=key, principal_id=target["human_admin_id"],
                                role=Role.VIEWER, scope=GrantScope.SELF)
    _login(root_client, target["admin_session"])
    page = root_client.get(TARGET + "?edit=publications&lang=en")
    assert page.status_code == 200
    panel = _panel(page)
    assert "Possible proxy" in panel and "proxy-a" in panel
    assert "proxy-b" not in panel
    assert "No forwarding rules documented" in panel
    assert "<form" not in panel and "edit=publications" not in panel
    denied = _save(root_client, target, page.headers["etag"],
                   csrf_token=target["admin_session"].csrf_token)
    assert denied.status_code == 403
    assert "publications" not in _stored(target).data
