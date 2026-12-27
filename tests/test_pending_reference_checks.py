"""Reference checks must see the current unit of work without flushing it."""

from datetime import UTC, datetime

import pytest
from ownership_support import ensure_seed_owner
from sqlalchemy import event, select

from blockwart.domain.relationships import RelationshipIntegrityError
from blockwart.models import AuditEvent, CatalogObject, ProjectRecord, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import (
    delete_object,
    plan_object_upsert,
    typed_reference_holders,
    upsert_object,
)
from blockwart.services.seeds import import_seed_payload

REF = "service:target"
LINK = r'{"notes":"service\u003atarget"}'


def project():
    return CatalogObject(
        id="workspace", instance_id="live", kind="project", label="Workspace", data_json="{}",
    )


def page():
    now = datetime.now(UTC).replace(tzinfo=None)
    return ProjectRecord(
        id="entry", project_instance_id="live", kind="page", data_json=LINK,
        version=1, created_at=now, updated_at=now,
    )


@pytest.mark.parametrize("source", ["catalog_object", "project_record", "relationship"])
def test_check_tracks_each_pending_change(request, source):
    # Rewriting a stored edge in place is possible only before graph conversion.
    fixture = "legacy_database" if source == "relationship" else "alembic_database"
    with request.getfixturevalue(fixture).sessions() as session:
        session.add(project())
        session.flush()
        if source == "relationship":
            row = Relationship(from_ref=REF, to_ref="service:peer", relation_type="related_to")
        elif source == "project_record":
            row = page()
        else:
            row = CatalogObject(id="entry", kind="project", label="Holder", data_json=LINK)
        session.add(row)
        assert len(typed_reference_holders(session, REF)) == 1
        assert row in session.new
        session.flush()
        holder = f"{source}:{row.id}"

        if source == "relationship":
            row.from_ref = "service:other"
        else:
            row.data_json = "{}"
        assert typed_reference_holders(session, REF) == []
        session.flush()
        if source == "relationship":
            row.to_ref = REF
        else:
            row.data_json = LINK
        assert typed_reference_holders(session, REF) == [holder]
        session.flush()
        session.delete(row)
        assert typed_reference_holders(session, REF) == []
        assert row in session.deleted


@pytest.mark.parametrize("source, target", [(REF, "service:peer"), ("service:peer", REF)])
@pytest.mark.parametrize("write", ["upsert", "seed"])
def test_kind_change_after_pending_relationship_deletion(
    alembic_session_factory, source, target, write,
):
    with alembic_session_factory(autoflush=False) as session:
        owner = ensure_seed_owner(session)
        obj = {"id": "target", "kind": "service", "label": "Target", "data": {"schema_version": 1}}
        peer = {**obj, "id": "peer", "label": "Peer"}
        payload = {"schema_version": 1, "objects": [obj, peer]}
        import_seed_payload(session, payload, owner_principal_id=owner)
        edge = Relationship(from_ref=source, to_ref=target, relation_type="related_to")
        session.add(edge)
        session.flush()
        session.delete(edge)
        obj["kind"] = "host"

        if write == "upsert":
            proposal = CatalogObjectIn.model_validate(obj)
            plan = plan_object_upsert(session, proposal)
            assert not plan.unchanged
            assert edge in session.deleted
            assert session.get(CatalogObject, "target").kind == "service"
            upsert_object(session, proposal)
        else:
            import_seed_payload(session, payload, owner_principal_id=owner)

        session.expire_all()
        assert session.get(CatalogObject, "target").kind == "host"
        assert session.get(Relationship, edge.id) is None


def test_pending_workspace_membership(alembic_session_factory):
    with alembic_session_factory() as session:
        session.add(page())
        session.flush()
        assert typed_reference_holders(session, REF) == []
        owner = project()
        session.add(owner)
        assert typed_reference_holders(session, REF) == ["project_record:entry"]
        session.flush()
        session.delete(owner)
        assert typed_reference_holders(session, REF) == []


def test_pending_invalid_document_and_repair(legacy_database):
    with legacy_database.sessions() as session:
        owner = project()
        session.add(owner)
        session.flush()
        owner.data_json = "broken"
        with pytest.raises(RelationshipIntegrityError) as error:
            typed_reference_holders(session, REF)
        assert error.value.code == "reference_check_incomplete"
        session.flush()
        owner.data_json = "{}"
        assert typed_reference_holders(session, REF) == []


def test_pending_reference_blocks_preview_and_delete_without_flush(alembic_session_factory):
    with alembic_session_factory() as session:
        upsert_object(session, CatalogObjectIn(
            id="target", kind="service", label="Target", data={"schema_version": 1},
        ))
        holder = project()
        session.add(holder)
        session.flush()
        holder.data_json = LINK
        proposal = CatalogObjectIn(
            id="target", kind="host", label="Target", data={"schema_version": 1},
        )
        with pytest.raises(RelationshipIntegrityError) as preview:
            plan_object_upsert(session, proposal)
        assert preview.value.code == "kind_change_referenced"
        with pytest.raises(RelationshipIntegrityError) as deletion:
            delete_object(session, "target")
        assert deletion.value.code == "delete_referenced_object"
        assert holder in session.dirty


def test_scan_suppresses_implicit_flush(alembic_session_factory):
    with alembic_session_factory(autoflush=True) as session:
        session.add(project())
        session.add(page())

        @event.listens_for(session, "before_flush")
        def unexpected_flush(*args):
            pytest.fail("reference scan flushed pending changes")

        assert typed_reference_holders(session, REF) == ["project_record:entry"]


def test_seed_removes_old_reference_before_kind_change(alembic_session_factory):
    with alembic_session_factory() as session:
        owner = ensure_seed_owner(session)
        holder = {
            "id": "holder", "kind": "service", "label": "Holder",
            "data": {"schema_version": 1, "notes": REF},
        }
        target = {
            "id": "target", "kind": "service", "label": "Target",
            "data": {"schema_version": 1},
        }
        payload = {"schema_version": 1, "objects": [holder, target]}
        import_seed_payload(session, payload, owner_principal_id=owner)
        del holder["data"]["notes"]
        target["kind"] = "host"
        import_seed_payload(session, payload, owner_principal_id=owner)
        assert session.get(CatalogObject, "target").kind == "host"
        assert typed_reference_holders(session, REF) == []


@pytest.mark.parametrize(
    "raw",
    [
        '{"notes":"unreadable.example.invalid"',
        '["private"]',
        '{"schema_version":1,"notes":"unreadable.example.invalid","access_methods":"invalid"}',
    ],
    ids=["malformed", "non-object", "schema"],
)
def test_seed_cannot_repair_import_managed_row(legacy_database, raw):
    with legacy_database.sessions() as session:
        owner = ensure_seed_owner(session)
        target = {
            "id": "target", "kind": "service", "label": "Target",
            "data": {"schema_version": 1},
        }
        payload = {"schema_version": 1, "objects": [target]}
        import_seed_payload(session, payload, owner_principal_id=owner)
        row = session.get(CatalogObject, "target")
        row.data_json = raw
        session.flush()
        session.refresh(row)
        before = row.revision, row.provenance_json, row.updated_at
        audit = select(AuditEvent.id).filter_by(object_id=row.id).order_by(AuditEvent.id)
        history = session.scalars(audit).all()

        with pytest.raises(RelationshipIntegrityError) as error:
            import_seed_payload(session, payload, owner_principal_id=owner)
        assert error.value.code == "corrupt_record"
        assert "unreadable.example.invalid" not in str(error.value)
        session.flush()
        session.refresh(row)
        assert row.data_json == raw
        assert (row.revision, row.provenance_json, row.updated_at) == before
        assert session.scalars(audit).all() == history


@pytest.mark.parametrize("field,value", [("kind", "host"), ("data_json", "broken"),
                                          ("data_json", "[]")])
def test_graph_rejects_legacy_mutations(alembic_session_factory, field, value):
    from sqlalchemy.exc import DataError, IntegrityError

    with alembic_session_factory() as session:
        obj = project()
        session.add(obj)
        session.flush()
        with pytest.raises((DataError, IntegrityError)), session.begin_nested():
            setattr(obj, field, value)
            session.flush()
        session.refresh(obj)
        assert obj.kind == "project" and obj.data_json == "{}"
