"""Authenticated browser navigation and object detail regressions."""

import json
import re
from html import unescape

import pytest
from catalog_root_support import (
    _asset,
    _authorization,
    _login,
    root_client,  # noqa: F401
    root_state,  # noqa: F401
)
from test_activity_feed import NOW, _audit
from test_project_management_ui import BrowserForm

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object

# ruff: noqa: F811 -- imported fixtures are injected by name.
ENDPOINT = {"type": "Web", "url": "https://service.example", "port": 443}


@pytest.mark.parametrize("with_endpoint", [False, True])
def test_planned_project_detail_preserves_extensions(root_client, root_state, with_endpoint):
    data = {
        "schema_version": 1,
        "category": "implementation",
        "project_status": "planned",
        "objective": "Check the proposed rollout",
    }
    if with_endpoint:
        data["endpoints"] = [ENDPOINT]
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(session, _asset("plan", kind="project", data=data))

    _login(root_client, root_state["owner_session"])
    response = root_client.get("/objects/plan")
    assert response.status_code == 200
    assert data["objective"] in response.text and "Planned" in response.text
    assert 'name="endpoint_url"' not in response.text
    if with_endpoint:
        assert "<th>Endpoint type</th>" in response.text
        assert f"<td>{ENDPOINT['url']}</td>" in response.text
    with root_state["session_factory"]() as session:
        stored = session.get_one(CatalogObject, "plan")
        assert json.loads(stored.data_json) == data
        assert stored.revision == 1


@pytest.fixture
def service(root_state):
    data = {
        "schema_version": 1,
        "service_information": {
            "sources": ["https://source.example"],
            "running_version": "v1.2.3",
        },
        "endpoints": [ENDPOINT],
    }
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(session, _asset("web", kind="service", data=data))
        create_object_grant(
            session,
            principal_id=root_state["human_admin_id"],
            object_id="web",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    return "/objects/web"


def _service_info(response):
    assert response.status_code == 200
    return response.text.split(">Service information</h2>", 1)[1].split("</section>", 1)[0]


def test_service_reader_has_values_but_no_edit_action(root_client, root_state, service):
    _login(root_client, root_state["admin_session"])
    for url in (service, service + "?edit=service-information"):
        panel = _service_info(root_client.get(url))
        assert "https://source.example" in panel and "v1.2.3" in panel
        assert "edit=service-information" not in panel and "<form" not in panel


def test_service_writer_can_follow_edit_link_and_save(root_client, root_state, service):
    _login(root_client, root_state["owner_session"])
    panel = _service_info(root_client.get(service))
    link = re.search(r'href="([^"]*edit=service-information[^"]*)"', panel)
    assert link
    editor = _service_info(root_client.get(unescape(link[1])))
    action = re.search(r'<form [^>]*action="([^"]+)"', editor)[1]
    form = BrowserForm(editor, action=unescape(action)).data()
    assert form["service_sources"] == "https://source.example"
    assert form["service_running_version"] == "v1.2.3"
    form.update(service_running_version="v2", service_sources="https://other.example")
    updated = _service_info(root_client.post(unescape(action), data=form))
    assert "https://other.example" in updated and "v2" in updated


@pytest.mark.parametrize(
    ("locale", "kind", "url"),
    [("en", "Endpoint type", "Endpoint URL"), ("de", "Endpunkttyp", "Endpunkt-URL")],
)
def test_service_endpoint_headings_and_rows(root_client, root_state, service, locale, kind, url):
    _login(root_client, root_state["owner_session"])
    page = root_client.get(service, params={"lang": locale})
    assert page.status_code == 200
    table = page.text.split(f"<th>{kind}</th>", 1)[1].split("</table>", 1)[0]
    assert f"<th>{url}</th>" in table and "<th>Port</th>" in table
    assert re.findall(r"<td>(.*?)</td>", table) == ["Web", ENDPOINT["url"], "443"]


@pytest.mark.parametrize(
    ("locale", "message"), [("en", "Enter a comment."), ("de", "Gib einen Kommentar ein.")]
)
def test_comment_rejection_and_retry(root_client, root_state, locale, message):
    owner = root_state["owner_session"]
    _login(root_client, owner)
    url = "/objects/existing-object/comments"
    rejected = root_client.post(
        url,
        params={"lang": locale},
        data={"csrf_token": owner.csrf_token, "comment": "   ", "idempotency_key": "blank-1234"},
    )
    assert rejected.status_code == 409
    panel = rejected.text.split('class="form-grid comment-form"', 1)[1].split("</section>", 1)[0]
    assert f'role="alert">{message}<' in panel
    assert 'class="comment-body"' not in root_client.get(url).text
    action = unescape(re.search(r'action="([^"]+)"', panel)[1])
    form = BrowserForm(rejected.text, action=action).data()
    form["comment"] = "Confirmed retry"
    updated = root_client.post(action, data=form)
    assert updated.status_code == 200
    assert message not in updated.text
    assert root_client.get(url).text.count("Confirmed retry") == 1


def test_activity_links_use_browser_resources_only(root_client, root_state):
    owner = root_state["owner_session"]
    _login(root_client, owner)
    response = root_client.post(
        "/objects/existing-object/comments",
        data={
            "csrf_token": owner.csrf_token,
            "comment": "Comment on this object",
            "idempotency_key": "activity-comment-123",
        },
    )
    assert response.status_code == 200
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(session, _asset("child", kind="system"))
        _audit(session, "existing-object", "relationship_create", child_id="child", created_at=NOW)
        _audit(session, "child", "grant_revoke", created_at=NOW)

    for kind in ("comment_create", "object_revision", "relationship_mutation", "audit"):
        params = {"event_type": kind}
        feed = root_client.get(
            "/api/v1/activity", params=params, headers=_authorization(root_state["owner_token"])
        ).json()["items"]
        page = root_client.get("/activity", params=params)
        assert page.status_code == 200 and feed
        links = re.findall(r'<td><a href="([^"]+)"><strong>', page.text)
        for link, event in zip(links, feed, strict=True):
            obj = event["object"]["object_id"]
            comment = kind == "comment_create"
            api_suffix = "comments" if comment else "audit-events"
            assert event["detail_path"] == f"/api/v1/objects/{obj}/{api_suffix}"
            destination = root_client.get(unescape(link))
            assert destination.status_code == 200
            assert destination.headers["content-type"].startswith("text/html")
            if comment:
                assert link == f"/objects/{obj}/comments"
                assert "Comment on this object" in destination.text
            else:
                assert link == f"/objects/{obj}#audit"
                assert 'id="audit"' in destination.text


def test_device_chains_follow_graph_primary_across_parent_renames(root_client, root_state):
    _login(root_client, root_state["owner_session"])
    for renamed in (False, True):
        with root_state["session_factory"]() as session, transaction(session):
            upsert_object(session, _asset("secondary", label="Z backup" if renamed else "A backup"))
            upsert_object(session, _asset("primary", label="A main" if renamed else "Z main"))
            if not renamed:
                upsert_object(
                    session,
                    _asset(
                        "sensor",
                        kind="device",
                        label="Probe",
                        data={"schema_version": 1, "device": {"category": "sensor"}},
                    ),
                )
                for parent, kind in (("secondary", "usb"), ("primary", "zigbee")):
                    create_relationship(
                        session,
                        from_ref="device:sensor",
                        relation_type="attached_to",
                        to_ref=f"host:{parent}",
                        metadata={"link_kind": kind, "primary": parent == "primary"},
                    )
        graph = root_client.get(
            "/api/v1/objects/sensor/device-graph", headers=_authorization(root_state["owner_token"])
        ).json()
        assert graph["upstream_path"] == ["host:primary"] and len(graph["edges"]) == 2
        for path, marker, end in (
            ("/objects/sensor", 'class="device-chain-list"', "</ol>"),
            ("/?view=topology&kind=device", 'class="device-chain-workbench"', "</section>"),
        ):
            response = root_client.get(path)
            assert response.status_code == 200
            chain = response.text.split(marker, 1)[1].split(end, 1)[0]
            assert chain.count("<strong>Probe</strong>") == 1
            main, backup = ("A main", "Z backup") if renamed else ("Z main", "A backup")
            assert chain.index(f"<strong>{main}</strong>") < chain.index("<strong>Probe</strong>")
            assert (chain.index(backup) < chain.index(main)) is not renamed
            assert 'aria-label="Attached to host:primary"' in chain
            assert "Primary attachment" in chain and "Link type: Zigbee" in chain
            assert "Attached to host:secondary" not in chain
