"""Seed preflight and replay use the graph that will actually persist."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pytest
from ownership_support import ensure_seed_owner
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from blockwart.domain.decisions import DecisionIntegrityError
from blockwart.domain.relationships import RelationshipIntegrityError
from blockwart.domain.runbooks import RunbookIntegrityError
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services import decision_migration, project_migration, runbook_migration
from blockwart.services.catalog import upsert_object
from blockwart.services.seeds import SeedImportResult, import_seed_payload


@pytest.fixture()
def session(alembic_session_factory):
    with alembic_session_factory() as session:
        ensure_seed_owner(session)
        yield session


def _snapshot(session: Session):
    # Check even the caller's uncommitted transaction after a rejected batch.
    session.flush()
    return tuple(
        session.execute(select(model.__table__).order_by(model.id)).all()
        for model in (CatalogObject, Relationship, ObjectGrant, AuditEvent)
    )


def _seed(session, objects, *relationships):
    return import_seed_payload(
        session,
        {"schema_version": 1, "objects": objects, "relationships": list(relationships)},
        owner_principal_id=ensure_seed_owner(session),
    )


def _object(kind, name, **data):
    if kind == "decision":
        data.setdefault("decision_status", "proposed")
    if kind == "runbook":
        data.setdefault("runbook_status", "draft")
        data.setdefault("approval_required", False)
    return {"id": name, "kind": kind, "label": name, "data": {"schema_version": 1, **data}}


def test_seed_waiting_for_normalization_rechecks_new_project_reference(
    session, alembic_session_factory
):
    _seed(session, [_object("system", "demo")])
    before = {"schema_version": 1}
    session.add(CatalogObject(
        id="work", kind="project", label="work", status="active", data_json=json.dumps(before),
    ))
    session.commit()
    mapping = {"work": {
        "expected_data_sha256": project_migration.project_data_sha256(before),
        "data_patch": {
            "category": "implementation", "project_status": "planned",
            "related_assets": ["system:demo"],
        },
    }}
    backend = Queue()

    def convert():
        with alembic_session_factory.begin() as writer:
            backend.put(writer.scalar(text("SELECT pg_backend_pid()")))
            _seed(writer, [_object("host", "demo")])

    with ThreadPoolExecutor(max_workers=1) as pool:
        with session.begin():
            plan = project_migration.build_project_migration_plan(session, mapping)
            assert project_migration.apply_project_migration_plan(session, plan) == 1
            expected = _snapshot(session)
            pending = pool.submit(convert)
            pid = backend.get(timeout=10)
            blocked = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
            deadline = time.monotonic() + 10
            # Release the asset only once PostgreSQL confirms the seed is waiting.
            while not session.scalar(blocked, {"pid": pid}):
                assert not pending.done()
                assert time.monotonic() < deadline
                time.sleep(0.01)
        with pytest.raises(RelationshipIntegrityError) as error:
            pending.result(timeout=10)
        assert error.value.code == "kind_change_referenced"
    assert _snapshot(session) == expected


@pytest.mark.parametrize(
    "kind,change",
    [
        ("decision", "cycle"), ("runbook", "cycle"), ("runbook", "notes"),
        ("decision", "unchanged"), ("runbook", "unchanged"),
    ],
)
def test_normalization_rechecks_and_locks_indirect_supersession_peer(
    session, alembic_session_factory, kind, change
):
    migration = decision_migration if kind == "decision" else runbook_migration
    before = {"schema_version": 1}
    session.add(CatalogObject(
        id="a", kind=kind, label="a", status="active", data_json=json.dumps(before),
        provenance_json='{"source_type": "manual", "manual_override": true}',
    ))
    _seed(session, [_object(kind, "b", supersedes=[f"{kind}:c"]), _object(kind, "c")])
    session.commit()
    mapping = {"a": {
        "expected_data_sha256": getattr(migration, f"{kind}_data_sha256")(before),
        "data_patch": _object(kind, "a", supersedes=[f"{kind}:b"])["data"],
    }}
    cached = session.get(CatalogObject, "c")
    plan = getattr(migration, f"build_{kind}_migration_plan")(session, mapping)
    apply = getattr(migration, f"apply_{kind}_migration_plan")
    assert not plan.diagnostics and len(plan.changes) == 1
    if change != "unchanged":
        # A is preserved. C superseding A is valid until A also supersedes B.
        # An unrelated notes edit must invalidate the Runbook state digest too.
        patch = {"supersedes": [f"{kind}:a"]} if change == "cycle" else {"notes": "Changed"}
        with alembic_session_factory.begin() as writer:
            assert _seed(
                writer, [_object(kind, "a"), _object(kind, "c", **patch)]
            ) == SeedImportResult(1, 0)
        assert cached.revision == 1
        expected = _snapshot(session)
        with pytest.raises(RuntimeError, match="changed after planning"):
            apply(session, plan)
        assert _snapshot(session) == expected
    else:
        assert apply(session, plan) == 1
        with alembic_session_factory() as writer, pytest.raises(OperationalError) as error:
            writer.execute(text("SELECT id FROM catalog_objects WHERE id = 'c' FOR UPDATE NOWAIT"))
        assert error.value.orig.pgcode == "55P03"


@pytest.mark.parametrize("kind", ["decision", "runbook"])
def test_normalization_sees_peer_inserted_while_waiting_for_seed(
    session, alembic_session_factory, kind
):
    migration = decision_migration if kind == "decision" else runbook_migration
    before = {"schema_version": 1}
    session.add(CatalogObject(
        id="a", kind=kind, label="a", status="active", data_json=json.dumps(before),
        provenance_json='{"source_type": "manual", "manual_override": true}',
    ))
    upsert_object(session, CatalogObjectIn.model_validate(_object(kind, "b")))
    session.commit()
    mapping = {"a": {
        "expected_data_sha256": getattr(migration, f"{kind}_data_sha256")(before),
        "data_patch": _object(kind, "a", supersedes=[f"{kind}:b"])["data"],
    }}
    plan = getattr(migration, f"build_{kind}_migration_plan")(session, mapping)
    assert not plan.diagnostics and len(plan.changes) == 1
    backend = Queue()

    def normalize():
        with alembic_session_factory.begin() as writer:
            backend.put(writer.scalar(text("SELECT pg_backend_pid()")))
            getattr(migration, f"apply_{kind}_migration_plan")(writer, plan)

    with ThreadPoolExecutor(max_workers=1) as pool:
        # The seed preserves A and B. C joins them in a chain that becomes
        # cyclic only if the previously planned normalization is applied.
        with alembic_session_factory.begin() as seed:
            assert _seed(seed, [
                _object(kind, "a"), _object(kind, "b"),
                _object(kind, "c", supersedes=[f"{kind}:a"], superseded_by=f"{kind}:b"),
            ]) == SeedImportResult(1, 0)
            expected = _snapshot(seed)
            pending = pool.submit(normalize)
            pid = backend.get(timeout=10)
            blocked = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
            deadline = time.monotonic() + 10
            while not seed.scalar(blocked, {"pid": pid}):
                assert not pending.done()
                assert time.monotonic() < deadline
                time.sleep(0.01)
        with pytest.raises(RuntimeError, match="changed after planning"):
            pending.result(timeout=10)
    assert _snapshot(session) == expected


@pytest.mark.parametrize("project_first", [False, True])
@pytest.mark.parametrize("preserved_kind", ["host", "service"])
def test_seed_project_references_effective_kind(session, project_first, preserved_kind):
    manual = _object(preserved_kind, "demo", purpose="Keep this")
    upsert_object(session, CatalogObjectIn.model_validate(manual))
    service = _object("service", "demo", purpose="Imported")
    project = _object(
        "project", "work", category="implementation", project_status="planned",
        related_assets=["service:demo"],
    )
    objects = [project, service] if project_first else [service, project]
    objects.insert(0, _object("host", "extra"))
    before = _snapshot(session)
    if preserved_kind == "host":
        with pytest.raises(RelationshipIntegrityError) as error:
            _seed(session, objects)
        assert error.value.code == "typed_reference_kind_mismatch"
        assert _snapshot(session) == before
    else:
        assert _seed(session, objects) == SeedImportResult(2, 0)
        assert session.get(CatalogObject, "work") is not None
        row = session.get(CatalogObject, "demo")
        assert json.loads(row.data_json) == manual["data"]
        assert row.revision == 1


@pytest.mark.parametrize("direct", [False, True])
def test_seed_validates_legacy_row_only_as_a_relationship_endpoint(session, direct):
    decision = _object("decision", "legacy")
    # Insert the pre-upgrade representation directly. Rewriting a modern
    # decision would advance its revision before the seed even runs.
    row = CatalogObject(
        id="legacy", kind="decision", label="legacy", status="active",
        data_json='{"schema_version": 1}',
    )
    session.add(row)
    before = _snapshot(session)
    objects = [decision, _object("host", "parent"), _object("service", "child")]
    edge = {"from_ref": "host:parent", "relation_type": "hosts", "to_ref": "service:child"}
    if direct:
        edge.update(from_ref="decision:legacy", relation_type="related_to")
        with pytest.raises(RelationshipIntegrityError) as error:
            _seed(session, objects, edge)
        assert error.value.code == "invalid_endpoint_data"
        assert _snapshot(session) == before
    else:
        assert _seed(session, objects, edge) == SeedImportResult(2, 1)
        session.refresh(row)
        assert json.loads(row.data_json) == {"schema_version": 1}
        assert row.revision == 1


@pytest.mark.parametrize("kind", ["decision", "runbook"])
@pytest.mark.parametrize("case", ["self", "self-reversed", "cycle", "cycle-reversed"])
def test_seed_rejects_supersession_before_writes(session, kind, case):
    objects = [
        _object(kind, "a", supersedes=[f"{kind}:a" if case.startswith("self") else f"{kind}:b"]),
        _object(kind, "b", supersedes=[f"{kind}:a"]),
    ]
    if case.endswith("reversed"):
        objects.reverse()
    before = _snapshot(session)
    expected_error = DecisionIntegrityError if kind == "decision" else RunbookIntegrityError
    with pytest.raises(expected_error) as error:
        _seed(session, [_object("host", "extra"), *objects])
    suffix = "self_reference" if case.startswith("self") else "supersession_cycle"
    assert error.value.code == f"{kind}_{suffix}"
    assert _snapshot(session) == before


@pytest.mark.parametrize("kind", ["decision", "runbook"])
def test_seed_forward_chain_and_cycle_through_unlisted_peer(session, kind):
    first = _object(kind, "a")
    last = _object(kind, "c")
    middle = _object(kind, "b", supersedes=[f"{kind}:a"], superseded_by=f"{kind}:c")
    assert _seed(session, [last, middle, first]) == SeedImportResult(3, 0)
    before = _snapshot(session)
    expected_error = DecisionIntegrityError if kind == "decision" else RunbookIntegrityError
    with pytest.raises(expected_error) as error:
        _seed(session, [last, _object(kind, "a", supersedes=[f"{kind}:c"])])
    assert error.value.code == f"{kind}_supersession_cycle"
    assert _snapshot(session) == before

    # Replacing the middle in the same batch removes the old path.
    assert _seed(
        session, [_object(kind, "a", supersedes=[f"{kind}:c"]), last, _object(kind, "b")]
    ) == SeedImportResult(3, 0)


@pytest.mark.parametrize("kind", ["decision", "runbook"])
def test_seed_checks_preserved_supersession_links(session, kind):
    _seed(session, [_object(kind, "a"), _object(kind, "b")])
    manual = _object(kind, "b", supersedes=[f"{kind}:a"])
    upsert_object(session, CatalogObjectIn.model_validate(manual))
    before = _snapshot(session)
    expected_error = DecisionIntegrityError if kind == "decision" else RunbookIntegrityError
    with pytest.raises(expected_error, match="cycle"):
        _seed(session, [_object(kind, "b"), _object(kind, "a", supersedes=[f"{kind}:b"])])
    assert _snapshot(session) == before


def test_seed_replay_clears_unassigned_marker(session):
    objects = [
        _object("host", "parent"),
        _object("service", "child", placement={"state": "unassigned", "reason": "Pending"}),
    ]
    edge = {"from_ref": "host:parent", "relation_type": "hosts", "to_ref": "service:child"}
    for count in (1, 0):
        assert _seed(session, objects, edge) == SeedImportResult(2, count)
        assert session.scalars(select(Relationship)).one().relation_type == "hosts"
        assert "placement" not in json.loads(session.get(CatalogObject, "child").data_json)


def test_seed_replay_normalizes_metadata_and_rejects_conflict_atomically(session):
    objects = [
        _object("device", "sensor", device={"category": "sensor"}),
        _object("device", "antenna", device={"category": "antenna"}),
    ]
    edge = {
        "from_ref": "device:sensor", "relation_type": "attached_to", "to_ref": "device:antenna",
        "metadata": {"source_interface": " radio0 ", "link_kind": "zigbee"},
    }
    assert _seed(session, objects, edge) == SeedImportResult(2, 1)
    edge["metadata"] = {"link_kind": "zigbee", "source_interface": "radio0"}
    assert _seed(session, objects, edge) == SeedImportResult(2, 0)
    assert json.loads(session.scalars(select(Relationship)).one().metadata_json) == edge["metadata"]
    before = _snapshot(session)
    objects[0]["label"] = "Discard this change"
    objects.append(_object("host", "extra"))
    edge["metadata"]["link_kind"] = "bluetooth"
    with pytest.raises(RelationshipIntegrityError) as error:
        _seed(session, objects, edge)
    assert error.value.code == "relationship_metadata_conflict"
    assert _snapshot(session) == before
