"""Find authorized credential metadata and follow its current uses. Refs #489."""

# ruff: noqa: F811 -- imported pytest fixtures
import json
import re
from html import unescape
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from catalog_root_support import (
    _asset,
    _authorization,
    _login,
    root_client,  # noqa: F401
    root_state,  # noqa: F401
)
from sqlalchemy import select
from test_project_records import _save
from test_project_workspace import _create_project

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import Relationship
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, delete_relationship, upsert_object
from blockwart.services.credential_safe import Bao

KIND = "credential_reference"
REF = f"{KIND}:archive-ref"
LOCATOR = "synthetic-location-489"
QUERY = "BÜRO & Ost"


@pytest.fixture
def navigation(root_client, root_state, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Metadata navigation must not construct a Safe client")

    monkeypatch.setattr(Bao, "__init__", forbidden)
    with root_state["session_factory"]() as session, session.begin():
        for key, label, provider in (
            ("archive-ref", "Archive pointer", "external"),
            ("concealed-ref", "Concealed pointer", "external"),
            ("vault-ref", "Vault pointer", "safe"),
        ):
            upsert_object(
                session,
                _asset(
                    key,
                    kind=KIND,
                    label=label,
                    summary="Büro & Ost" if provider == "external" else "West",
                    data={
                        "schema_version": 1,
                        "provider": provider,
                        "scope": {"access_type": "api"},
                        "reference": {} if provider == "safe" else {"path": LOCATOR},
                    },
                ),
            )
        for key in ("filing-service", "concealed-service", "stub-service"):
            upsert_object(
                session,
                _asset(
                    key,
                    kind="service",
                    data={
                        "schema_version": 1,
                        "access_methods": [
                            {
                                "type": "ssh",
                                "endpoint": "ssh://example.test:22",
                                "auth_mode": "key",
                                "credential_references": [REF, f"{KIND}:concealed-ref"],
                            }
                        ],
                        "auth": {"credential_references": [REF]},
                    },
                ),
            )
    for key in ("work", "concealed-project"):
        _create_project(root_client, root_state["owner_token"], key)
        made = _save(
            root_client,
            root_state,
            {"kind": "access", "title": f"Access for {key}", "credential_reference": REF},
            project=key,
        )
        assert made.status_code == 201, made.text

    def login(role):
        with root_state["session_factory"]() as session, session.begin():
            for principal in (root_state["human_admin_id"], root_state["scoped_id"]):
                for key, grant in (
                    ("archive-ref", role),
                    ("vault-ref", role),
                    ("filing-service", Role.VIEWER),
                    ("stub-service", Role.DISCOVERER),
                    ("work", Role.VIEWER),
                ):
                    if grant:
                        create_object_grant(
                            session,
                            principal_id=principal,
                            object_id=key,
                            role=grant,
                            scope=GrantScope.SELF,
                        )
        _login(root_client, root_state["admin_session"])
        return root_client

    return login


def _reference_detail(client, catalog, object_id):
    """Follow the selected row's inspector target (actual click in browser/inspector.js)."""
    ref = f"{KIND}:{object_id}"
    assert f'data-asset-ref="{ref}"' in catalog.text
    assert "data-inspector-details" in catalog.text
    decoder = json.JSONDecoder()
    assets, _ = decoder.raw_decode(catalog.text.split("window.BLOCKWART_EXPLORER_ASSETS = ", 1)[1])
    query, _ = decoder.raw_decode(catalog.text.split("window.BLOCKWART_DETAIL_QUERY = ", 1)[1])
    asset = assets[ref]
    assert asset["id"] == object_id and asset["visibility"] == "detail"
    target = f"/objects/{quote(asset['id'], safe='')}?{query}"
    panel = client.get(target + "&inspector=1")
    assert panel.status_code == 200 and f'data-inspected="{ref}"' in panel.text
    return target


def _href(page, path):
    links = re.findall(r'href="([^"]+)"', unescape(page.text))
    return next(link for link in links if urlsplit(link).path == path)


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REFERENCE_CONTENT_READER])
def test_find_reference_follow_consumers_and_restore_filter(navigation, role):
    client = navigation(role)
    entry = client.get("/?lang=en")
    assert "kind=credential_reference" in entry.text
    params = {"view": "catalog", "kind": KIND, "q": QUERY}
    hits = client.get("/", params=params)
    assert [obj.id for obj in hits.context["objects"]] == ["archive-ref"]
    assert hits.context["object_counts"][KIND] == 2
    assert LOCATOR not in hits.text
    detail_url = _reference_detail(client, hits, "archive-ref")
    state = "State_Reference_12345"
    detail = client.get(f"{detail_url}&return_state={state}")
    assert detail.status_code == 200
    assert (LOCATOR in detail.text) == (role == Role.REFERENCE_CONTENT_READER)
    assert "Safe actions do not apply" in detail.text
    assert "Visible consumers (2)" in detail.text and "<dd>api</dd>" in detail.text
    assert [obj.id for obj in detail.context["reference_consumers"]] == ["filing-service", "work"]
    for key in ("filing-service", "work"):
        consumer = client.get(_href(detail, f"/objects/{key}"))
        assert consumer.status_code == 200
        assert "Archive pointer" in consumer.text
        assert _href(consumer, "/objects/archive-ref") == f"{detail_url}&return_state={state}"
        assert LOCATOR not in consumer.text
        back = re.search(r'href="([^"]+)"\s+data-detail-back', unescape(consumer.text))[1]
        assert parse_qs(urlsplit(back).query) == {
            **{k: [v] for k, v in params.items()},
            "restore": [state],
        }
        returned = client.get(back)
        assert [obj.id for obj in returned.context["objects"]] == ["archive-ref"]
        for response in (entry, hits, detail, consumer, returned):
            assert "concealed-" not in response.text and "Concealed pointer" not in response.text
    assert not client.get("/", params={"kind": KIND, "q": LOCATOR}).context["objects"]


@pytest.mark.parametrize(
    "role", [None, Role.DISCOVERER, Role.VIEWER, Role.REFERENCE_CONTENT_READER]
)
def test_visible_identity_counts_and_pages(navigation, root_state, role):
    client = navigation(role)
    expected = ["archive-ref", "vault-ref"] if role else []
    page = client.get("/", params={"kind": KIND})
    assert [obj.id for obj in page.context["objects"]] == expected
    assert page.context["object_counts"][KIND] == len(expected)
    assert LOCATOR not in page.text and "concealed-" not in page.text
    # Compare with the existing paginated catalog. A hidden identity sorts
    # between these two and must never consume a position or add a cursor.
    params = {"kind": KIND, "limit": 1, "sort": "id", "include_total": True}
    for index in range(max(1, len(expected))):
        result = client.get(
            "/api/v1/objects", params=params, headers=_authorization(root_state["scoped_token"])
        ).json()
        assert result["total"] == len(expected)
        assert [obj["id"] for obj in result["items"]] == expected[index : index + 1]
        assert bool(result["next_cursor"]) == (index + 1 < len(expected))
        params["cursor"] = result["next_cursor"]
    if role in (None, Role.DISCOVERER):
        summary = client.get("/", params={"kind": KIND, "q": QUERY})
        assert summary.context["objects"] == []
        assert "Archive pointer" not in summary.text
        for key in ("filing-service", "work"):
            page = client.get(f"/objects/{key}")
            assert "/objects/archive-ref?" not in page.text and "concealed-" not in page.text
        detail = client.get("/objects/archive-ref")
        assert detail.status_code == (200 if role else 404)
        assert "reference-metadata" not in detail.text and LOCATOR not in detail.text
        if role:
            assert "reference_consumers" not in detail.context
        else:
            assert detail.json() == client.get("/objects/missing-ref").json()


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REFERENCE_CONTENT_READER])
def test_safe_permission_is_not_provider_availability(navigation, role, monkeypatch):
    client = navigation(role)
    state = client.app.state
    monkeypatch.setattr(
        state, "settings", state.settings.model_copy(update={"safe_url": "", "safe_auth_file": ""})
    )
    page = client.get("/objects/vault-ref?lang=de")
    assert page.status_code == 200
    assert ("keine Berechtigung, Safe-Werte" in page.text) == (role == Role.VIEWER)
    assert ("Safe-Aktionen sind auf diesem Server nicht eingerichtet" in page.text) == (
        role == Role.REFERENCE_CONTENT_READER
    )
    assert 'action="/objects/vault-ref/safe"' not in page.text
    assert "Für dich sind keine Verwendungen sichtbar." in page.text
    assert "geschützte Inhalt beschreibt den Speicherort" not in page.text
    # A configured server still requires explicit action; no connection or file read.
    monkeypatch.setattr(
        state,
        "settings",
        state.settings.model_copy(
            update={"safe_url": "https://example.invalid", "safe_auth_file": "/synthetic-489"}
        ),
    )
    configured = client.get("/objects/vault-ref?lang=en")
    assert ('name="action" value="read"' in configured.text) == (
        role == Role.REFERENCE_CONTENT_READER
    )
    assert "/synthetic-489" not in configured.text and "example.invalid" not in configured.text


def test_consumer_links_use_current_records_beyond_the_access_preview(navigation, root_state):
    client = navigation(Role.VIEWER)
    for index in range(5):
        row = _save(client, root_state, {"kind": "access", "title": f"Other {index}"})
        assert row.status_code == 201
    data = {"kind": "access", "title": "After preview", "credential_reference": f"{KIND}:vault-ref"}
    made = _save(client, root_state, data)
    assert made.status_code == 201

    def consumers():
        page = client.get("/objects/vault-ref")
        assert "After preview" not in page.text and "concealed-" not in page.text
        return [obj.id for obj in page.context["reference_consumers"]]

    assert consumers() == ["work"]
    removed = _save(
        client,
        root_state,
        {**data, "credential_reference": None},
        record_id=made.json()["record"]["id"],
    )
    assert removed.status_code == 200
    assert consumers() == []  # history is not a current use
    repository = _save(
        client, root_state, {**data, "kind": "repository", "owner": "example", "name": "sample"}
    )
    assert repository.status_code == 201
    assert consumers() == ["work"]


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REFERENCE_CONTENT_READER])
def test_explicit_consumers_require_readable_incoming_uses(navigation, root_state, role):
    client = navigation(role)
    ref = f"{KIND}:vault-ref"
    with root_state["session_factory"]() as session, session.begin():
        edge = create_relationship(
            session, from_ref="service:filing-service", relation_type="uses", to_ref=ref
        )
        edge_id = session.scalar(select(Relationship.id).filter_by(**edge))
        for key in ("stub-service", "concealed-service"):
            create_relationship(
                session, from_ref=f"service:{key}", relation_type="uses", to_ref=ref
            )
        # Neither an incoming association nor a use in the opposite direction counts.
        create_relationship(
            session, from_ref="project:work", relation_type="related_to", to_ref=ref
        )
        create_relationship(session, from_ref=ref, relation_type="uses", to_ref="project:work")

    page = client.get("/objects/vault-ref?lang=en")
    assert page.status_code == 200
    inbound = page.context["relationship_groups"]["inbound"]
    assert [r["from_ref"] for r in inbound if r["relation_type"] == "uses"] == [
        "service:filing-service"
    ]
    assert [obj.id for obj in page.context["reference_consumers"]] == ["filing-service"]
    panel = page.text.split('aria-labelledby="reference-metadata"', 1)[1].split("</section>", 1)[0]
    assert "Visible consumers (1)" in panel and 'href="/objects/filing-service?' in panel
    assert "stub-service" not in panel and "concealed-service" not in page.text

    with root_state["session_factory"]() as session, session.begin():
        assert delete_relationship(session, edge_id)
    removed = client.get("/objects/vault-ref?lang=en")
    assert removed.context["reference_consumers"] == []
    assert "Visible consumers (0)" in removed.text and "No uses visible to you." in removed.text


def test_explicit_and_embedded_use_count_once(navigation, root_state):
    client = navigation(Role.VIEWER)
    with root_state["session_factory"]() as session, session.begin():
        create_relationship(
            session, from_ref="service:filing-service", relation_type="uses", to_ref=REF
        )
    page = client.get("/objects/archive-ref?lang=en")
    assert [obj.id for obj in page.context["reference_consumers"]] == ["filing-service", "work"]
    assert "Visible consumers (2)" in page.text
