"""Credential overview uses readable links and a metadata-only root command."""

import json
import re

import pytest
from test_project_records import _save
from test_project_workspace import _create_project
from test_service_credential_references import (
    EXISTING_REFERENCE_ID,
    EXISTING_REFERENCE_REF,
    HIDDEN_REFERENCE_ID,
    HIDDEN_SERVICE_ID,
    HOST_ID,
    NEW_REFERENCE_ID,
    OTHER_SERVICE_ID,
    SERVICE_ID,
    _asset,
    _create,
    _etag,
    _service_data,
    link_client,  # noqa: F401
    link_state,  # noqa: F401
)

from blockwart.db.session import transaction
from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.models import CatalogObject, ObjectGrant
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_human_principal, issue_browser_session
from blockwart.ui.security import AUTH_CSRF_COOKIE_NAME, AUTH_SESSION_COOKIE_NAME


@pytest.fixture
def browser(link_state, link_client):  # noqa: F811
    factory = link_state["session_factory"]

    def login(*grants, catalog_role=None):
        with factory() as session, transaction(session):
            actor = create_human_principal(
                session,
                login="overview.ui",
                display_name="Overview UI",
                password="ui-overview-password-372",
                catalog_role=catalog_role,
            )
            for object_id, role in grants:
                create_object_grant(
                    session,
                    principal_id=actor.id,
                    object_id=object_id,
                    role=role,
                    scope=GrantScope.SELF,
                )
            identity = issue_browser_session(session, principal_id=actor.id, ttl_seconds=3600)
        link_client.cookies.set(AUTH_SESSION_COOKIE_NAME, identity.value)
        link_client.cookies.set(AUTH_CSRF_COOKIE_NAME, identity.csrf_token)
        return link_client, identity.csrf_token, actor.id

    return login


def test_access_manager_sees_only_readable_usage_and_cannot_create(browser, link_state):  # noqa: F811
    with link_state["session_factory"]() as session, transaction(session):
        for target in (HOST_ID, HIDDEN_SERVICE_ID):
            create_relationship(
                session,
                from_ref=f"{'host' if target == HOST_ID else 'service'}:{target}",
                relation_type="uses",
                to_ref=EXISTING_REFERENCE_REF,
            )
    client, csrf, _ = browser(
        (EXISTING_REFERENCE_ID, Role.ACCESS_MANAGER),
        (SERVICE_ID, Role.VIEWER),
        (OTHER_SERVICE_ID, Role.DISCOVERER),
        (HOST_ID, Role.VIEWER),
    )
    page = client.get("/credentials?lang=en")
    assert page.status_code == 200
    assert page.text.count(f'href="/objects/{SERVICE_ID}"') == 1
    assert f'href="/objects/{HOST_ID}"' in page.text
    assert OTHER_SERVICE_ID not in page.text and HIDDEN_SERVICE_ID not in page.text
    assert HIDDEN_REFERENCE_ID not in page.text
    assert "Access Manager" in page.text and 'data-sort-value="owner"' not in page.text
    assert 'href="/credentials?create=1"' not in page.text
    assert 'method="post" action="/credentials"' not in client.get("/credentials?create=1").text
    response = client.post(
        "/credentials",
        data={
            "csrf_token": csrf,
            "object_id": "forbidden-ref",
            "label": "Not allowed",
            "provider": "safe",
            "idempotency_key": "forbidden-overview-372",
        },
    )
    assert response.status_code == 403
    with link_state["session_factory"]() as session:
        assert session.get(CatalogObject, "forbidden-ref") is None


def test_distinct_service_reference_paths_and_stubs(browser, link_state):  # noqa: F811
    with link_state["session_factory"]() as session, transaction(session):
        for target, remove in (
            (SERVICE_ID, "credential_references"),
            (OTHER_SERVICE_ID, "access_methods"),
        ):
            data = _service_data()
            del data[remove]
            upsert_object(session, _asset(target, "service", data))
    client, _, _ = browser(
        (EXISTING_REFERENCE_ID, Role.OWNER),
        (SERVICE_ID, Role.VIEWER),
        (OTHER_SERVICE_ID, Role.VIEWER),
        (HIDDEN_REFERENCE_ID, Role.DISCOVERER),
    )
    page = client.get("/credentials?lang=en")
    assert page.text.count(f'href="/objects/{SERVICE_ID}"') == 1
    assert page.text.count(f'href="/objects/{OTHER_SERVICE_ID}"') == 1
    assert 'data-sort-value="owner"' in page.text
    assert 'href="/credentials?create=1"' not in page.text
    assert 'method="post" action="/credentials"' not in client.get("/credentials?create=1").text


def test_usage_includes_only_readable_schema_links(browser, link_state):  # noqa: F811
    direct = {"credential_references": [EXISTING_REFERENCE_REF]}
    methods = {"access_methods": [{"type": "ssh", "auth_mode": "key", **direct}]}
    assets = [
        _asset(SERVICE_ID, "service", {"auth": direct}),
        _asset(HOST_ID, "host", direct),
        _asset("billing-vm", "system", methods),
        _asset("billing-ups", "device", {"device": {"category": "ups"}, **direct}),
        _asset("billing-router", "network", {"network": {"category": "router"}, **methods}),
    ]
    runbook = CatalogObjectIn(
        id="billing-recovery",
        kind="runbook",
        label="Billing recovery",
        data={"schema_version": 1, "runbook_status": "draft", "approval_required": False, **direct},
    )
    items = [*assets, runbook]
    stub = {"credential_references": [f"credential_reference:{HIDDEN_REFERENCE_ID}"]}
    with link_state["session_factory"]() as session, transaction(session):
        for item in items:
            upsert_object(session, item)
        upsert_object(session, _asset(HIDDEN_SERVICE_ID, "service", {"auth": direct}))
        upsert_object(
            session,
            _asset("unrelated", "service", {"auth": stub, "service_information": direct}),
        )
    client, _, _ = browser(
        (EXISTING_REFERENCE_ID, Role.VIEWER),
        (HIDDEN_REFERENCE_ID, Role.DISCOVERER),
        (OTHER_SERVICE_ID, Role.DISCOVERER),
        ("unrelated", Role.VIEWER),
        *((item.id, Role.VIEWER) for item in items),
    )
    page = client.get("/credentials?lang=en")
    assert page.status_code == 200
    assert re.findall(r'class="bw-target-chip" href="/objects/([^"]+)"', page.text) == [
        item.id for item in sorted(items, key=lambda item: item.kind)
    ]


def test_project_usage_requires_detail_on_both_ends(
    browser,
    link_state,  # noqa: F811
    link_client,  # noqa: F811
):
    token = link_state["tokens"]["catalog_owner"]
    access = {"kind": "access", "title": "Private access metadata"}
    repo = {"kind": "repository", "title": "Private repo metadata", "owner": "team", "name": "app"}
    projects = {
        "access-project": [access, access],
        "repo-project": [repo],
        "stub-project": [access],
        "hidden-project": [repo],
        "other-project": [
            {**access, "credential_reference": f"credential_reference:{HIDDEN_REFERENCE_ID}"}
        ],
    }
    for project, records in projects.items():
        _create_project(link_client, token, project)
        for record in records:
            response = _save(
                link_client,
                {"owner_token": token},
                {"credential_reference": EXISTING_REFERENCE_REF, **record},
                project=project,
            )
            assert response.status_code == 201, response.text

    client, _, _ = browser(
        (EXISTING_REFERENCE_ID, Role.VIEWER),
        (HIDDEN_REFERENCE_ID, Role.DISCOVERER),
        ("access-project", Role.VIEWER),
        ("repo-project", Role.VIEWER),
        ("stub-project", Role.DISCOVERER),
        ("other-project", Role.VIEWER),
    )
    page = client.get("/credentials?lang=en")
    assert page.status_code == 200
    assert access["title"] not in page.text and repo["title"] not in page.text
    assert re.findall(r'class="bw-target-chip" href="/objects/([^"]+)"', page.text) == [
        "access-project",
        "repo-project",
    ]


@pytest.mark.parametrize("provider", ["safe", "vaultwarden"])
def test_owner_creates_only_metadata_with_csrf_and_idempotency(
    browser,
    link_state,  # noqa: F811
    provider,
):
    client, csrf, actor_id = browser(catalog_role=CatalogRole.CATALOG_OWNER)
    page = client.get("/credentials?lang=en")
    assert 'href="/credentials?create=1"' in page.text
    page = client.get("/credentials?create=1&lang=en")
    assert 'method="post" action="/credentials"' in page.text
    assert f'name="csrf_token" value="{csrf}"' in page.text
    key = re.search(r'name="idempotency_key" value="([^"]+)"', page.text)[1]
    form = {
        "csrf_token": csrf,
        "object_id": "new-cred",
        "label": "New credential",
        "provider": provider,
        "idempotency_key": key,
    }
    assert client.post("/credentials", data={**form, "csrf_token": "bad"}).status_code == 403
    rejected = client.post("/credentials", data={**form, "provider": "not-a-provider"})
    assert rejected.status_code == 422 and 'method="post" action="/credentials"' in rejected.text
    for _ in range(2):
        result = client.post("/credentials", data=form, follow_redirects=False)
        assert result.status_code == 303
        assert result.headers["location"].startswith("/objects/new-cred")
    with link_state["session_factory"]() as session:
        row = session.get(CatalogObject, "new-cred")
        assert row.kind == "credential_reference" and row.label == "New credential"
        assert json.loads(row.data_json) == {
            "schema_version": 1,
            "provider": provider,
            "secret_value_stored": False,
        }
        grant = session.query(ObjectGrant).filter_by(object_id=row.id).one()
        assert grant.principal_id == actor_id and grant.role == Role.OWNER


def test_service_command_result_does_not_expose_protected_locator(
    browser,
    link_state,  # noqa: F811
):
    client, _, _ = browser(catalog_role=CatalogRole.CATALOG_OWNER)
    token = link_state["tokens"]["delegate"]
    response = _create(client, token, key="overview-service-372", etag=_etag(client, token))
    assert response.is_success
    page = client.get(f"/credentials?q={NEW_REFERENCE_ID}")
    assert page.status_code == 200 and NEW_REFERENCE_ID in page.text
    assert page.text.count(f'href="/objects/{SERVICE_ID}"') == 1
    assert "API_KEY" not in page.text and "/apps/billing" not in page.text
