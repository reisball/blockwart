"""Section edits cannot reconstruct the missing parts of an unreadable object."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from blockwart.api.deps import get_session
from blockwart.db.session import transaction
from blockwart.main import create_app
from blockwart.models import AuditEvent, CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.command_support import revision_etag


@pytest.mark.parametrize("raw", ['{"notes":"unreadable.example.invalid"', '["private"]'])
def test_monitoring_section_cannot_repair_unreadable_service(
    legacy_database, install_unrestricted_read_access, raw,
):
    # Graph storage rejects malformed and non-object JSON before the UI can read it.
    with legacy_database.sessions() as session, transaction(session):
        service = upsert_object(
            session, CatalogObjectIn(id="svc", kind="service", label="Service"),
        )
        session.get(CatalogObject, service.id).data_json = raw

    app = create_app()
    install_unrestricted_read_access(app)

    def sessions():
        with legacy_database.sessions() as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    with TestClient(app) as client:
        detail = client.get("/objects/svc")
        assert detail.status_code == 200
        response = client.post(
            "/objects/svc/monitoring",
            data={"monitoring_enabled": "false", "if_match": detail.headers["etag"]},
            follow_redirects=False,
        )
        assert response.status_code == 409
        assert "unreadable.example.invalid" not in response.text

    with legacy_database.sessions() as session:
        row = session.get(CatalogObject, service.id)
        assert row.data_json == raw
        assert revision_etag(row.revision) == detail.headers["etag"]
        assert session.scalar(
            select(AuditEvent).filter_by(object_id=service.id, action="update")
        ) is None


@pytest.mark.parametrize("corruption", ["provenance", "schema"])
def test_monitoring_section_cannot_replace_empty_projection(
    alembic_session_factory, install_unrestricted_read_access, corruption,
):
    audit = select(AuditEvent.id, AuditEvent.details_json).filter_by(object_id="svc").order_by(
        AuditEvent.id,
    )
    with alembic_session_factory() as session, transaction(session):
        service = upsert_object(
            session, CatalogObjectIn(
                id="svc", kind="service", label="Service",
                data={"schema_version": 1, "notes": "valuable.example.invalid"},
            ),
        )
        row = session.get(CatalogObject, service.id)
        if corruption == "provenance":
            row.provenance_json = '{"source_type":"invalid"}'
        else:
            row.data_json = (
                '{"schema_version":1,"notes":"valuable.example.invalid","access_methods":"invalid"}'
            )
        session.flush()
        session.refresh(row)
        before = row.data_json, row.provenance_json, row.revision
        history = session.execute(audit).all()

    app = create_app()
    install_unrestricted_read_access(app)

    def sessions():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    with TestClient(app) as client:
        detail = client.get("/objects/svc")
        assert detail.status_code == 200
        assert "valuable.example.invalid" not in detail.text
        response = client.post(
            "/objects/svc/monitoring",
            data={"monitoring_enabled": "false", "if_match": detail.headers["etag"]},
            follow_redirects=False,
        )
        assert response.status_code == 409
        assert "valuable.example.invalid" not in response.text

    with alembic_session_factory() as session:
        row = session.get(CatalogObject, service.id)
        assert (row.data_json, row.provenance_json, row.revision) == before
        assert session.execute(audit).all() == history
