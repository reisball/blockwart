"""Integrity checks and authorized recovery of unreadable catalog documents."""

import json
import sys
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from blockwart.api.deps import get_session
from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.relationships import RelationshipIntegrityError
from blockwart.main import create_app
from blockwart.models import AuditEvent, CatalogObject, ProjectRecord
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import (
    create_relationship,
    delete_object,
    typed_reference_holders,
    upsert_object,
)
from blockwart.services.identity import create_service_account, issue_service_token

BROKEN = '{"reference":{"name":"unreadable.example.invalid"}'
HIDDEN = "concealed-endpoint"


def document(name, kind="service", **data):
    return CatalogObjectIn(id=name, kind=kind, label=name, data={"schema_version": 1, **data})


@pytest.fixture
def catalog(alembic_session_factory):
    with alembic_session_factory() as session, transaction(session):
        for name in (HIDDEN, "peer", "unrelated", "free"):
            upsert_object(session, document(name))
        upsert_object(session, document("locator", "credential_reference"))
        create_relationship(
            session,
            from_ref=f"service:{HIDDEN}",
            relation_type="related_to",
            to_ref="service:peer",
        )
        users = {}
        for role in (Role.OWNER, Role.EDITOR, Role.REFERENCE_CONTENT_EDITOR, Role.VIEWER):
            actor = create_service_account(session, login=f"test.{role}", display_name=role)
            for name in ("locator", HIDDEN, "unrelated", "peer"):
                if name != "locator" and role == Role.REFERENCE_CONTENT_EDITOR:
                    continue
                if role == Role.EDITOR and name == HIDDEN:
                    continue
                create_object_grant(
                    session,
                    principal_id=actor.id,
                    object_id=name,
                    role=role,
                    scope=GrantScope.SELF,
                )
            token = issue_service_token(session, principal_id=actor.id, name="test")
            users[role] = (actor.id, {"Authorization": f"Bearer {token.value}"})
        session.get(CatalogObject, HIDDEN).data_json = BROKEN
    return users


@pytest.fixture
def client(alembic_session_factory, catalog):
    app = create_app()

    def sessions():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.mark.parametrize("raw", [BROKEN, '["unreadable.example.invalid"]', "null"])
def test_unknown_is_not_a_reference(alembic_session_factory, catalog, raw):
    with alembic_session_factory() as session:
        session.get(CatalogObject, HIDDEN).data_json = raw
        session.flush()
        for operation in (
            lambda: delete_object(session, "free"),
            lambda: upsert_object(session, document("free", "host")),
            lambda: typed_reference_holders(session, "credential_reference:unused"),
        ):
            with pytest.raises(RelationshipIntegrityError) as error:
                operation()
            assert error.value.code == "reference_check_incomplete"
            assert "unreadable" in str(error.value)
            assert "typed reference(s)" not in str(error.value)
            assert HIDDEN not in str(error.value)
        with pytest.raises(RelationshipIntegrityError) as mixed:
            delete_object(session, "peer")
        assert mixed.value.code == "delete_referenced_object"
        assert "1 typed reference(s)" in str(mixed.value)
        assert "unreadable" in str(mixed.value)
        assert HIDDEN not in str(mixed.value)


def test_graph_failure_conceals_unrelated_endpoint(alembic_session_factory, catalog):
    with alembic_session_factory() as session:
        with pytest.raises(RelationshipIntegrityError) as error:
            create_relationship(
                session,
                from_ref="service:free",
                relation_type="related_to",
                to_ref="service:unrelated",
            )
        assert error.value.code == "invalid_endpoint_data"
        assert HIDDEN not in str(error.value)
        assert "unreadable" in str(error.value)
        with pytest.raises(RelationshipIntegrityError) as peer_error:
            upsert_object(session, document("peer", notes="new"))
        assert HIDDEN not in str(peer_error.value)


def test_repair_rechecks_permissions_etag_and_integrity(client, catalog, alembic_session_factory):
    url = f"/api/v1/objects/{HIDDEN}"
    actor, auth = catalog[Role.OWNER]
    read = client.get(url, headers=auth)
    assert read.status_code == 200 and "corrupt" in read.text
    assert "unreadable.example.invalid" not in read.text
    etag = read.headers["etag"]
    headers = {**auth, "If-Match": etag}
    body = document(HIDDEN).model_dump()
    for role, status in ((Role.EDITOR, 404), (Role.VIEWER, 403)):
        denied = client.put(url, headers={**catalog[role][1], "If-Match": etag}, json=body)
        assert denied.status_code == status
    assert client.put(url, headers=auth, json=body).status_code == 428
    invalid = document(HIDDEN, notes="host:missing").model_dump()
    assert client.put(url, headers=headers, json=invalid).status_code == 404
    preview = client.post(url + "/update-preview", headers=headers, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["changed"] and "unreadable.example.invalid" not in preview.text
    with alembic_session_factory() as session:
        assert session.get(CatalogObject, HIDDEN).data_json == BROKEN
    applied = client.put(url, headers=headers, json=body)
    assert applied.status_code == 200 and applied.headers["etag"] != etag
    assert client.put(url, headers=headers, json=body).status_code == 412
    with alembic_session_factory() as session:
        row = session.get(CatalogObject, HIDDEN)
        event = session.scalars(
            select(AuditEvent).filter_by(object_id=HIDDEN, action="update")
        ).one()
        details = json.loads(event.details_json)
        assert event.actor == actor and details["repaired_corrupt_data"] is True
        assert details["before"]["data"] == {"record_state": "corrupt"}
        assert "unreadable.example.invalid" not in event.details_json
        assert details["old_revision"] + 1 == details["new_revision"] == row.revision
        assert json.loads(row.data_json) == body["data"]
        assert delete_object(session, "free")
        upsert_object(session, document("unrelated", "host"))
        create_relationship(
            session,
            from_ref="host:unrelated",
            relation_type="related_to",
            to_ref="service:peer",
        )
        with pytest.raises(RelationshipIntegrityError, match=r"1 typed reference"):
            delete_object(session, HIDDEN)


@pytest.mark.parametrize("raw", [BROKEN, '"unreadable.example.invalid"'])
def test_protected_repair_requires_explicit_authorized_replacement(
    client,
    catalog,
    alembic_session_factory,
    raw,
):
    url = "/api/v1/objects/locator"
    with alembic_session_factory() as session, transaction(session):
        session.get(CatalogObject, "locator").data_json = raw
    etag = client.get(url, headers=catalog[Role.OWNER][1]).headers["etag"]
    omitted = document("locator", "credential_reference").model_dump()
    explicit = document(
        "locator",
        "credential_reference",
        reference={"name": "replacement.example.invalid"},
    ).model_dump()
    for role, body, status in (
        (Role.EDITOR, omitted, 403),
        (Role.EDITOR, explicit, 403),
        (Role.REFERENCE_CONTENT_EDITOR, explicit, 403),
        (Role.OWNER, omitted, 409),
    ):
        headers = {**catalog[role][1], "If-Match": etag}
        for response in (
            client.post(url + "/update-preview", headers=headers, json=body),
            client.put(url, headers=headers, json=body),
        ):
            assert response.status_code == status, response.text
            assert "unreadable.example.invalid" not in response.text
    with alembic_session_factory() as session:
        assert session.get(CatalogObject, "locator").data_json == raw
        with pytest.raises(RelationshipIntegrityError):
            upsert_object(session, CatalogObjectIn(**omitted))
    headers = {**catalog[Role.OWNER][1], "If-Match": etag}
    preview = client.post(url + "/update-preview", headers=headers, json=explicit)
    assert preview.status_code == 200 and "unreadable.example.invalid" not in preview.text
    applied = client.put(url, headers=headers, json=explicit)
    assert applied.status_code == 200, applied.text
    assert (
        "replacement.example.invalid" not in client.get(url, headers=catalog[Role.EDITOR][1]).text
    )
    with alembic_session_factory() as session:
        row = session.get(CatalogObject, "locator")
        assert json.loads(row.data_json)["reference"] == explicit["data"]["reference"]
        event = session.scalars(
            select(AuditEvent).filter_by(object_id="locator", action="update")
        ).one()
        assert "unreadable.example.invalid" not in event.details_json
        assert "replacement.example.invalid" not in event.details_json


def test_api_conflict_is_opaque_and_rolls_back(client, catalog):
    url = "/api/v1/objects/unrelated"
    auth = catalog[Role.EDITOR][1]
    etag = client.get(url, headers=auth).headers["etag"]
    headers = {**auth, "If-Match": etag}
    for response in (
        client.put(url, headers=headers, json=document("unrelated", "host").model_dump()),
        client.post(
            url + "/relationships",
            headers=headers,
            json={
                "from_ref": "service:unrelated",
                "relation_type": "related_to",
                "to_ref": "service:peer",
            },
        ),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "conflict"
        assert "unreadable" in response.text
        assert HIDDEN not in response.text and "unreadable.example.invalid" not in response.text
    assert client.get(url, headers=auth).headers["etag"] == etag


def test_unreadable_existing_endpoint_at_decoder_limit(alembic_session_factory, catalog):
    with alembic_session_factory() as session:
        limit = sys.get_int_max_str_digits()
        if not limit:
            pytest.skip("integer conversion limit disabled")
        session.get(CatalogObject, HIDDEN).data_json = '{"n":' + "9" * (limit + 1) + "}"
        session.flush()
        with pytest.raises(RelationshipIntegrityError, match="unreadable"):
            create_relationship(
                session,
                from_ref="service:unrelated",
                relation_type="related_to",
                to_ref="service:free",
            )


def test_workspace_requires_a_complete_scan(alembic_session_factory):
    with alembic_session_factory() as session:
        upsert_object(session, document("free"))
        upsert_object(
            session,
            document(
                "workspace",
                "project",
                category="implementation",
                project_status="planned",
            ),
        )
        now = datetime.now(UTC).replace(tzinfo=None)
        entry = ProjectRecord(
            id="entry",
            project_instance_id=session.get(CatalogObject, "workspace").instance_id,
            kind="page",
            data_json=BROKEN,
            version=1,
            created_at=now,
            updated_at=now,
        )
        session.add(entry)
        session.flush()
        with pytest.raises(RelationshipIntegrityError, match="unreadable"):
            delete_object(session, "free")
        entry.data_json = r'{"related_objects":["service\u003afree"]}'
        session.flush()
        assert typed_reference_holders(session, "service:free") == ["project_record:entry"]
        with pytest.raises(RelationshipIntegrityError, match=r"1 typed reference"):
            delete_object(session, "free")


def test_credential_binding_at_decoder_limit(client, catalog, alembic_session_factory):
    limit = sys.get_int_max_str_digits()
    if not limit:
        pytest.skip("integer conversion limit disabled")
    raw = '{"n":' + "9" * (limit + 1) + "}"
    with alembic_session_factory() as session, transaction(session):
        row = session.get(CatalogObject, HIDDEN)
        row.data_json = raw
        session.flush()
        session.refresh(row)
        revision = row.revision

    url = f"/api/v1/objects/{HIDDEN}"
    auth = catalog[Role.OWNER][1]
    etag = client.get(url, headers=auth).headers["etag"]
    response = client.post(
        url + "/credential-references",
        headers={**auth, "If-Match": etag, "Idempotency-Key": "decoder-limit-0001"},
        json={
            "access_method_index": 0,
            "credential_reference": document("new-ref", "credential_reference").model_dump(),
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "service_record_invalid"
    with alembic_session_factory() as session:
        row = session.get(CatalogObject, HIDDEN)
        assert (row.data_json, row.revision) == (raw, revision)
        assert session.get(CatalogObject, "new-ref") is None
