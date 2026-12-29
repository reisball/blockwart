from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path

import jsonschema
import pytest
from sqlalchemy import func, inspect, make_url, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from blockwart.cli import knowledge_apply as apply_cli
from blockwart.db.session import build_engine
from blockwart.domain.auth import CatalogRole, PrincipalType
from blockwart.domain.provenance import dump_provenance, manual_provenance
from blockwart.domain.relationships import validate_relationship_request
from blockwart.models import (
    AuditEvent,
    CatalogObject,
    ObjectComment,
    ObjectGrant,
    Principal,
    Relationship,
)
from blockwart.services import knowledge_apply as knowledge_apply_service
from blockwart.services.audit import add_audit_event, load_audit_details
from blockwart.services.catalog import create_relationship
from blockwart.services.knowledge_apply import (
    ApplyRelation,
    KnowledgeApplyError,
    apply_knowledge,
    apply_result_json_schema,
    backup_receipt_json_schema,
    rollback_knowledge,
    rollback_result_json_schema,
)
from blockwart.services.knowledge_planning import (
    build_knowledge_plan,
    canonical_json_bytes,
    domain_digest,
    load_manifest,
    load_target_snapshot,
    target_snapshot_digest,
)
from blockwart.services.knowledge_recovery import database_digest
from blockwart.services.ownership import ownerless_object_ids

EXAMPLE_ROOT = Path(__file__).resolve().parents[1] / "examples" / "knowledge-plan"
MANIFEST_PATH = EXAMPLE_ROOT / "manifest.json"
SOURCE_ROOT = EXAMPLE_ROOT / "sources"
TARGET_PATH = EXAMPLE_ROOT / "target-snapshot.json"
COMMIT = "1" * 40
TREE = "2" * 40
OWNER_ID = "00000000-0000-0000-0000-000000000146"


def _expected() -> dict[str, str]:
    plan = build_knowledge_plan(
        load_manifest(MANIFEST_PATH),
        source_root=SOURCE_ROOT,
        implementation_commit=COMMIT,
        implementation_tree=TREE,
        target_snapshot=load_target_snapshot(TARGET_PATH),
    )
    return {
        "classification": plan["classification_digest"],
        "target": plan["target_snapshot_digest"],
        "plan": plan["plan_digest"],
    }


def _database(db, *, owner: bool = True) -> str:
    with db.sessions() as session:
        session.add(
            Principal(
                id=OWNER_ID,
                principal_type=PrincipalType.HUMAN,
                login="knowledge-owner",
                display_name="Knowledge Owner",
                active=True,
                catalog_role=CatalogRole.CATALOG_OWNER if owner else None,
            )
        )
        session.add(
            CatalogObject(
                id="demo-runtime",
                kind="system",
                label="Demo runtime",
                status="active",
                lifecycle="active",
                health="unknown",
                summary=None,
                data_json='{"schema_version":1}',
                provenance_json=(
                    '{"manual_override":true,"source_ref":null,'
                    '"source_type":"manual","managed_by":null,'
                    '"observed_at":null,"verified_at":null,"stale_after":null}'
                ),
                revision=7,
            )
        )
        session.flush()
        session.add(
            ObjectGrant(
                principal_id=OWNER_ID,
                object_id="demo-runtime",
                role="owner",
                scope="self",
                created_by_principal_id=OWNER_ID,
            )
        )
        session.commit()
    return db.database_url


def _existing_runbook(session: Session, *, extension=None):
    data = {"schema_version": 1, "runbook_status": "draft", "approval_required": False}
    if extension is not None:
        data["extension"] = extension
    row = CatalogObject(
        id="demo-diagnosis",
        kind="runbook",
        label="Diagnosis",
        status="active",
        data_json=json.dumps(data, sort_keys=True),
        provenance_json=dump_provenance(manual_provenance()),
    )
    session.add(row)
    session.flush()
    session.add(
        ObjectGrant(
            principal_id=OWNER_ID,
            object_id=row.id,
            role="owner",
            scope="self",
            created_by_principal_id=OWNER_ID,
        )
    )
    session.flush()
    session.refresh(row)
    return {
        "ref": f"runbook:{row.id}",
        "state": "present",
        "revision": row.revision,
        "object": {
            "id": row.id,
            "kind": row.kind,
            "label": row.label,
            "status": row.status,
            "data": data,
            "provenance": json.loads(row.provenance_json),
        },
    }


def _snapshot(db):
    # Independent row-for-row comparison including the complete audit payload.
    with db.engine.connect() as conn:
        return {
            table: sorted(
                conn.exec_driver_sql(f"SELECT row_to_json(t)::text FROM {table} t").scalars()
            )
            for table in inspect(conn).get_table_names()
        }


def _apply_args(tmp_path: Path, db, *, owner: bool = True) -> dict[str, object]:
    database_url = _database(db, owner=owner)
    expected = _expected()
    return {
        "database_url": database_url,
        "manifest_path": MANIFEST_PATH,
        "source_root": SOURCE_ROOT,
        "target_snapshot_path": TARGET_PATH,
        "expected_classification_digest": expected["classification"],
        "expected_target_digest": expected["target"],
        "expected_plan_digest": expected["plan"],
        "implementation_commit": COMMIT,
        "implementation_tree": TREE,
        "principal_id": OWNER_ID,
        "backup_path": tmp_path / "protected" / "before.zip",
    }


def _prepare_args(tmp_path: Path, db, *, owner: bool = True) -> dict[str, object]:
    protected = tmp_path / "protected"
    protected.mkdir(mode=0o700)
    return _apply_args(tmp_path, db, owner=owner)


def _rollback_args(apply_args: dict[str, object], applied: dict[str, object]) -> dict[str, object]:
    backup = Path(apply_args["backup_path"])
    return {
        "database_url": str(apply_args["database_url"]),
        "receipt_path": backup.with_name(f"{backup.name}.receipt.json"),
        "expected_receipt_digest": applied["backup_receipt_digest"],
        "expected_plan_digest": applied["plan_digest"],
        "expected_post_state_digest": applied["post_state_digest"],
        "expected_database_state_digest": applied["database_state_digest"],
        "principal_id": OWNER_ID,
    }


def _write_json(path: Path, payload: object) -> None:
    path.write_bytes(canonical_json_bytes(payload) + b"\n")


def _custom_args(
    tmp_path: Path,
    db,
    *,
    manifest_path: Path,
    target_path: Path = TARGET_PATH,
) -> dict[str, object]:
    protected = tmp_path / "protected"
    protected.mkdir(mode=0o700)
    return _batch_args(_database(db), protected / "before.zip", manifest_path, target_path)


def _batch_args(
    database_url: str, backup_path: Path, manifest_path: Path, target_path: Path
) -> dict[str, object]:
    plan = build_knowledge_plan(
        load_manifest(manifest_path),
        source_root=SOURCE_ROOT,
        implementation_commit=COMMIT,
        implementation_tree=TREE,
        target_snapshot=load_target_snapshot(target_path),
    )
    return {
        "database_url": database_url,
        "manifest_path": manifest_path,
        "source_root": SOURCE_ROOT,
        "target_snapshot_path": target_path,
        "expected_classification_digest": plan["classification_digest"],
        "expected_target_digest": plan["target_snapshot_digest"],
        "expected_plan_digest": plan["plan_digest"] or "f" * 64,
        "implementation_commit": COMMIT,
        "implementation_tree": TREE,
        "principal_id": OWNER_ID,
        "backup_path": backup_path,
    }


def _compact_target_batch(db, tmp_path: Path, *, mixed=False, new_edge=False):
    _database(db)
    manifest = json.loads(MANIFEST_PATH.read_text())
    snapshot = json.loads(TARGET_PATH.read_text())
    asset, runbook = manifest["entries"]
    asset["field_mappings"][0].update(target_path="data.schema_version", value=1)
    if mixed:
        runbook.update(
            provenance_state="preserve_existing",
            field_mappings=[
                {
                    "source_locator": "title",
                    "target_path": "label",
                    "evidence": "explicit",
                    "value": "Reviewed diagnosis",
                }
            ],
        )
        with db.sessions() as session, session.begin():
            snapshot["objects"][1] = _existing_runbook(session)
            edge = snapshot["relationships"][0]
            create_relationship(
                session,
                from_ref=edge["from_ref"],
                relation_type=edge["relation_type"],
                to_ref=edge["to_ref"],
            )
            edge["present"] = True
            for state in snapshot["objects"]:
                state["revision"] = session.get(CatalogObject, state["object"]["id"]).revision
        if new_edge:
            runbook["relations"].append({**runbook["relations"][0], "relation_type": "uses"})
            snapshot["relationships"].append({**edge, "relation_type": "uses", "present": False})
    else:
        runbook.update(
            disposition="ignored", target=None, field_mappings=[], relations=[],
            provenance_state="not_applicable",
        )
        snapshot["objects"].pop()
        snapshot["relationships"] = []
    snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
    manifest_path = tmp_path / "manifest.json"
    target_path = tmp_path / "target.json"
    _write_json(manifest_path, manifest)
    _write_json(target_path, snapshot)
    protected = tmp_path / "protected"
    protected.mkdir(mode=0o700)
    return _batch_args(db.database_url, protected / "before.zip", manifest_path, target_path)


@pytest.mark.parametrize("kind", ["decision", "runbook"])
@pytest.mark.parametrize("case", ["self", "cycle", "chain"])
def test_apply_checks_supersession_even_for_unchanged_targets(
    alembic_database, tmp_path, kind, case
):
    db = alembic_database
    _database(db)
    fields = (
        {"decision_status": "proposed"}
        if kind == "decision" else {"runbook_status": "draft", "approval_required": False}
    )
    manifest = json.loads(MANIFEST_PATH.read_text())
    asset, entry = manifest["entries"]
    asset.update(
        disposition="ignored", target=None, field_mappings=[], provenance_state="not_applicable"
    )
    entry.update(
        disposition=kind, target={"object_id": "a", "kind": kind}, relations=[],
        provenance_state="preserve_existing",
        field_mappings=[
            {
                "source_locator": "title", "target_path": "label",
                "evidence": "explicit", "value": "a",
            }
        ],
    )
    snapshot = json.loads(TARGET_PATH.read_text())
    snapshot.update(objects=[], relationships=[])
    # Simulate rows imported before supersession checks were enforced. Only A is reviewed.
    links = {"a": [f"{kind}:a"]} if case == "self" else {
        "a": [f"{kind}:b"], "b": [f"{kind}:a"] if case == "cycle" else [],
    }
    with db.sessions.begin() as session:
        for name, supersedes in links.items():
            row = CatalogObject(
                id=name, label=name, kind=kind, status="active",
                data_json=json.dumps(
                    {"schema_version": 1, **fields, "supersedes": supersedes}, separators=(",", ":")
                ),
                provenance_json=dump_provenance(manual_provenance()),
            )
            session.add(row)
            session.flush()
            session.add(ObjectGrant(
                principal_id=OWNER_ID, object_id=name, role="owner", scope="self",
                created_by_principal_id=OWNER_ID,
            ))
            snapshot["objects"].append({
                "ref": f"{kind}:{name}", "state": "present", "revision": row.revision,
                "object": knowledge_apply_service._catalog_payload(row),
            })
    snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
    manifest_path, target_path = tmp_path / "manifest.json", tmp_path / "target.json"
    _write_json(manifest_path, manifest)
    _write_json(target_path, snapshot)
    protected = tmp_path / "protected"
    protected.mkdir(mode=0o700)
    args = _batch_args(db.database_url, protected / "before.zip", manifest_path, target_path)
    assert args["expected_plan_digest"] != "f" * 64
    before = _snapshot(db)
    if case == "chain":
        assert apply_knowledge(**args)["summary"]["objects_changed"] == 0
        assert _snapshot(db)["catalog_objects"] == before["catalog_objects"]
    else:
        with pytest.raises(KnowledgeApplyError, match="integrity_failure"):
            apply_knowledge(**args)
        assert not list(protected.iterdir())
        assert _snapshot(db) == before


def test_compact_target_apply_preserves_stored_row(alembic_database, tmp_path: Path) -> None:
    args = _compact_target_batch(alembic_database, tmp_path)
    before = _snapshot(alembic_database)["catalog_objects"]
    applied = apply_knowledge(**args)
    assert applied["summary"]["objects_changed"] == 0
    assert applied["evidence"]["objects"]["changed_ids"] == []
    assert _snapshot(alembic_database)["catalog_objects"] == before


def test_mixed_batch_checks_unchanged_target_revision(alembic_database, tmp_path: Path) -> None:
    args = _compact_target_batch(alembic_database, tmp_path, mixed=True)
    with alembic_database.sessions() as session, session.begin():
        session.get(CatalogObject, "demo-runtime").revision += 1
    before = _snapshot(alembic_database)
    with pytest.raises(KnowledgeApplyError, match="stale_target_revision"):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()
    assert _snapshot(alembic_database) == before


@pytest.mark.parametrize("new_edge", [False, True])
def test_mixed_batch_counts_only_reversed_deltas(
    alembic_database, tmp_path: Path, new_edge: bool
) -> None:
    args = _compact_target_batch(alembic_database, tmp_path, mixed=True, new_edge=new_edge)
    before = _snapshot(alembic_database)
    applied = apply_knowledge(**args)
    assert applied["evidence"]["objects"]["changed_ids"] == ["demo-diagnosis"]
    if not new_edge:
        # A new edge would separately advance both endpoint revisions.
        with alembic_database.sessions() as session:
            for raw in before["catalog_objects"]:
                old = json.loads(raw)
                row = session.get(CatalogObject, old["id"])
                assert row.revision == old["revision"] + int(old["id"] == "demo-diagnosis")
    rolled_back = rollback_knowledge(**_rollback_args(args, applied))
    assert rolled_back["summary"] == applied["summary"] == {
        "objects_changed": 1,
        "relationships_changed": int(new_edge),
        "comments_changed": 0,
        "audits_written": 1,
    }
    assert rolled_back["evidence"]["objects"]["ids"] == ["demo-diagnosis", "demo-runtime"]
    assert rolled_back["evidence"]["relationships"]["keys"] == sorted(
        state["key"] for state in applied["evidence"]["relationships"]["states"]
    )
    assert len(rolled_back["evidence"]["relationships"]["keys"]) == 1 + int(new_edge)
    assert _snapshot(alembic_database)["catalog_objects"] == before["catalog_objects"]


@pytest.fixture
def source_entry_batch(alembic_database, tmp_path: Path):
    db = alembic_database
    _database(db)
    protected = tmp_path / "protected"
    protected.mkdir(mode=0o700)

    def batch(
        name: str, asset: tuple[str, str], runbook: tuple[str, str], *, standalone=False
    ) -> dict[str, object]:
        manifest = json.loads(MANIFEST_PATH.read_text().replace("demo-diagnosis", name))
        snapshot = json.loads(TARGET_PATH.read_text().replace("demo-diagnosis", name))
        documents = manifest["source_snapshot"]["documents"]
        for entry, document, (source_id, entry_id) in zip(
            manifest["entries"], documents, (asset, runbook), strict=True
        ):
            entry.update(source_id=source_id, entry_id=entry_id)
            document.update(source_id=source_id, entry_ids=[entry_id])
        with db.sessions() as session:
            runtime = session.get(CatalogObject, "demo-runtime")
            state = snapshot["objects"][0]
            state["revision"] = runtime.revision
            state["object"]["data"] = json.loads(runtime.data_json)
        if standalone:
            asset_entry, runbook_entry = manifest["entries"]
            asset_entry.update(
                disposition="ignored", target=None, field_mappings=[],
                provenance_state="not_applicable",
            )
            runbook_entry["relations"] = []
            runbook_entry["field_mappings"] = [
                m for m in runbook_entry["field_mappings"] if m["target_path"] != "data.applies_to"
            ]
            snapshot["objects"].pop(0)
            snapshot["relationships"] = []
        snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
        manifest_path = tmp_path / f"{name}.json"
        target_path = tmp_path / f"{name}-target.json"
        _write_json(manifest_path, manifest)
        _write_json(target_path, snapshot)
        return _batch_args(db.database_url, protected / f"{name}.zip", manifest_path, target_path)

    return batch


def test_lower_audit_id_finalizes_only_the_new_batch(alembic_database, source_entry_batch) -> None:
    db = alembic_database
    set_next_id = text("SELECT setval(pg_get_serial_sequence('audit_events', 'id'), :id, false)")
    with db.engine.begin() as conn:
        conn.execute(set_next_id, {"id": 50})
    first = source_entry_batch("first", ("ops", "first-asset"), ("docs", "first"))
    prior = apply_knowledge(**first)
    assert prior["evidence"]["audits"]["ids"] == [50]
    before = _snapshot(db)
    with db.engine.begin() as conn:
        conn.execute(set_next_id, {"id": 10})
    second = source_entry_batch(
        "second", ("ops", "second-asset"), ("docs", "second"), standalone=True
    )
    applied = apply_knowledge(**second)
    assert before["audit_events"][0] in _snapshot(db)["audit_events"]
    assert applied["evidence"]["audits"]["ids"] == [10]
    with db.sessions() as session:
        details = load_audit_details(session.get(AuditEvent, 10))
        assert details["plan_digest"] == applied["plan_digest"]
        assert details["database_state_digest"] == applied["database_state_digest"] != "0" * 64
        assert details["evidence_digest"] == domain_digest("apply-evidence", applied["evidence"])
    for args, result in ((first, prior), (second, applied)):
        replay = apply_knowledge(**args)
        assert replay["replayed"]
        assert replay["database_state_digest"] == result["database_state_digest"]
    rollback = rollback_knowledge(**_rollback_args(second, applied))
    after = _snapshot(db)
    rollback_id, = rollback["evidence"]["audits"]["ids"]
    after["audit_events"] = [
        raw for raw in after["audit_events"] if json.loads(raw)["id"] != rollback_id
    ]
    assert after == before


def test_source_entry_slashes_in_one_batch_allow_replay_and_paired_rollback(
    alembic_database, source_entry_batch
) -> None:
    args = source_entry_batch("combined", ("ops/net", "check"), ("ops", "net/check"))
    before = _snapshot(alembic_database)
    applied = apply_knowledge(**args)
    assert applied["changed"]
    assert apply_knowledge(**args)["replayed"]
    with alembic_database.sessions() as session:
        audits = select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
        details = load_audit_details(session.scalars(audits).one())
        assert len(set(details["source_entry_keys"])) == 2
    assert rollback_knowledge(**_rollback_args(args, applied))["changed"]
    after = _snapshot(alembic_database)
    assert len(after.pop("audit_events")) == 1
    assert before.pop("audit_events") == []
    assert after == before


def test_source_entry_slashes_in_separate_batches_only_conflict_on_reuse(
    alembic_database, source_entry_batch
) -> None:
    first = source_entry_batch("first", ("ops/net", "check"), ("docs", "first"))
    assert apply_knowledge(**first)["changed"]
    second = source_entry_batch("second", ("ops", "net/check"), ("docs", "second"))
    assert apply_knowledge(**second)["changed"]
    assert apply_knowledge(**second)["replayed"]
    reuse = source_entry_batch("third", ("ops/net", "check"), ("docs", "third"))
    before = _snapshot(alembic_database)
    with pytest.raises(KnowledgeApplyError, match="source_entry_idempotency_conflict"):
        apply_knowledge(**reuse)
    assert not Path(reuse["backup_path"]).exists()
    assert _snapshot(alembic_database) == before


def test_source_entry_legacy_audit_allows_replay(alembic_database, tmp_path: Path) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    apply_knowledge(**args)
    with alembic_database.sessions() as session:
        audits = select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
        audit = session.scalars(audits).one()
        details = load_audit_details(audit)
        details["source_entry_keys"] = [
            "synthetic-operator-doc/synthetic-operator-procedure",
            "synthetic-tools/synthetic-tools-row-01",
        ]
        audit.details_json = json.dumps(details)
        session.commit()
    assert apply_knowledge(**args)["replayed"]


def test_success_is_atomic_bounded_and_second_identical_apply_is_noop(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    first = apply_knowledge(**args)
    assert first["mode"] == "apply"
    assert first["changed"] is True
    assert first["replayed"] is False
    assert first["summary"] == {
        "objects_changed": 2,
        "relationships_changed": 1,
        "comments_changed": 0,
        "audits_written": 1,
    }
    assert first["evidence"]["coverage"] == {
        "documents": 2,
        "entries": 2,
        "covered_documents": 2,
        "covered_entries": 2,
    }
    assert first["evidence"]["owner_coverage"]["uncovered_ids"] == []
    assert first["evidence"]["integrity"] == {
        "relationship_diagnostics": 0,
        "postgresql": "ok",
    }

    backup = Path(args["backup_path"])
    receipt = backup.with_name(f"{backup.name}.receipt.json")
    assert stat.S_IMODE(backup.stat().st_mode) == 0o400
    assert stat.S_IMODE(receipt.stat().st_mode) == 0o400
    assert sorted(backup.parent.iterdir()) == [backup, receipt]
    jsonschema.validate(json.loads(receipt.read_text()), backup_receipt_json_schema())
    jsonschema.validate(first, apply_result_json_schema())

    second_args = {**args, "backup_path": tmp_path / "protected" / "unused.zip"}
    second = apply_knowledge(**second_args)
    assert second["changed"] is False
    assert second["replayed"] is True
    assert second["summary"] == {
        "objects_changed": 0,
        "relationships_changed": 0,
        "comments_changed": 0,
        "audits_written": 0,
    }
    assert not Path(second_args["backup_path"]).exists()
    assert second["database_state_digest"] == first["database_state_digest"]

    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            runbook = session.get(CatalogObject, "demo-diagnosis")
            runtime = session.get(CatalogObject, "demo-runtime")
            assert runbook is not None
            assert runtime is not None and runtime.revision == 9
            # The newly created Runbook commits with the applying catalog owner
            # as its one direct Owner/self; the healthy existing object keeps its grant.
            new_grants = list(
                session.scalars(
                    select(ObjectGrant).where(ObjectGrant.object_id == "demo-diagnosis")
                )
            )
            assert [(grant.principal_id, grant.role, grant.scope) for grant in new_grants] == [
                (args["principal_id"], "owner", "self")
            ]
            assert ownerless_object_ids(session) == set()
            assert session.scalar(select(func.count(Relationship.id))) == 1
            assert session.scalar(select(func.count(ObjectComment.id))) == 0
            audits = list(
                session.scalars(select(AuditEvent).where(AuditEvent.action == "knowledge_apply"))
            )
            assert len(audits) == 1
            details = load_audit_details(audits[0])
            serialized = json.dumps(details)
            assert "Inspect a fictitious runtime" not in serialized
            assert "Synthetic diagnosis" not in serialized
            assert "secret" not in serialized.casefold()
            assert set(details["object_ids"]) == {"demo-diagnosis", "demo-runtime"}
            assert details["database_state_digest"] == first["database_state_digest"]
    finally:
        engine.dispose()


def test_relationship_audit_identity_digests_allowed_sensitive_metadata(
    alembic_database, tmp_path: Path
) -> None:
    sensitive_value = "restricted recovery-console cabinet label"
    metadata = validate_relationship_request(
        from_ref="device:synthetic-client",
        relation_type="attached_to",
        to_ref="host:synthetic-host",
        metadata={"note": sensitive_value},
    )
    relation = ApplyRelation(
        from_ref="device:synthetic-client",
        relation_type="attached_to",
        to_ref="host:synthetic-host",
        metadata=metadata,
        action="new",
    )
    assert sensitive_value not in relation.key
    assert json.dumps(metadata, sort_keys=True) not in relation.key
    assert relation.key == (
        "device:synthetic-client|attached_to|host:synthetic-host|"
        f"{knowledge_apply_service.domain_digest('relationship-metadata', metadata)}"
    )

    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            row = session.scalar(select(AuditEvent).where(AuditEvent.action == "knowledge_apply"))
            assert row is not None
            details = load_audit_details(row)
            details["relationship_keys"] = [relation.key]
            validated = knowledge_apply_service._validated_apply_audit(details)
            serialized = json.dumps(validated, sort_keys=True)
            assert sensitive_value not in serialized
            assert relation.key in serialized
            assert applied["changed"] is True
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("expected_classification_digest", "classification_digest_mismatch"),
        ("expected_target_digest", "target_snapshot_drift"),
        ("expected_plan_digest", "plan_digest_mismatch"),
    ],
)
def test_caller_digest_mismatch_fails_before_backup_or_write(
    alembic_database, tmp_path: Path, field: str, code: str
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    args[field] = "f" * 64
    with pytest.raises(KnowledgeApplyError, match=code):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            assert session.get(CatalogObject, "demo-diagnosis") is None
            assert session.scalar(select(func.count(AuditEvent.id))) == 0
    finally:
        engine.dispose()


def test_stale_revision_manual_override_and_relationship_evidence_fail_prewrite(
    alembic_database_factory,
    tmp_path: Path,
) -> None:
    for index, mutation in enumerate(("revision", "manual", "relationship")):
        case = tmp_path / str(index)
        case.mkdir()
        args = _prepare_args(case, alembic_database_factory())
        engine = build_engine(str(args["database_url"]))
        try:
            with Session(engine) as session:
                runtime = session.get(CatalogObject, "demo-runtime")
                assert runtime is not None
                if mutation == "revision":
                    runtime.revision = 8
                elif mutation == "manual":
                    runtime.provenance_json = runtime.provenance_json.replace("true", "false")
                else:
                    # Both endpoints exist. Only the claimed edge is absent.
                    snapshot = json.loads(TARGET_PATH.read_text())
                    snapshot["objects"][1] = _existing_runbook(session)
                    snapshot["relationships"][0]["present"] = True
                    snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
                    target = case / "target.json"
                    _write_json(target, snapshot)
                    args["target_snapshot_path"] = target
                    args["expected_target_digest"] = snapshot["snapshot_digest"]
                    args["expected_plan_digest"] = build_knowledge_plan(
                        load_manifest(MANIFEST_PATH),
                        source_root=SOURCE_ROOT,
                        implementation_commit=COMMIT,
                        implementation_tree=TREE,
                        target_snapshot=load_target_snapshot(target),
                    )["plan_digest"]
                session.commit()
        finally:
            engine.dispose()
        code = {
            "revision": "stale_target_revision",
            # The database guard now advances revisions for direct metadata
            # writes too: reject this stale snapshot before payload comparison.
            "manual": "stale_target_revision",
            "relationship": "relationship_evidence_drift",
        }[mutation]
        with pytest.raises(KnowledgeApplyError, match=code):
            apply_knowledge(**args)
        assert not Path(args["backup_path"]).exists()


def test_authorization_denial_and_concealment_use_one_failure(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database, owner=False)
    with pytest.raises(KnowledgeApplyError, match="authorization_failed"):
        apply_knowledge(**args)
    args["principal_id"] = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(KnowledgeApplyError, match="authorization_failed"):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()


def test_transaction_failure_rolls_back_objects_relationships_and_audit(
    alembic_database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = _prepare_args(tmp_path, alembic_database)

    def fail_relationship(*_args, **_kwargs):
        raise RuntimeError("synthetic transaction fault")

    monkeypatch.setattr("blockwart.services.knowledge_apply.create_relationship", fail_relationship)
    with pytest.raises(RuntimeError, match="synthetic transaction fault"):
        apply_knowledge(**args)
    assert Path(args["backup_path"]).exists()
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            assert session.get(CatalogObject, "demo-diagnosis") is None
            runtime = session.get(CatalogObject, "demo-runtime")
            assert runtime is not None and runtime.revision == 7
            assert session.scalar(select(func.count(Relationship.id))) == 0
            assert session.scalar(select(func.count(AuditEvent.id))) == 0
    finally:
        engine.dispose()


def test_incomplete_provenance_and_unpermitted_asset_fields_fail_before_backup(
    alembic_database_factory,
    tmp_path: Path,
) -> None:
    mutations = ("provenance", "asset-field")
    for index, mutation in enumerate(mutations):
        case = tmp_path / str(index)
        case.mkdir()
        payload = json.loads(MANIFEST_PATH.read_text())
        if mutation == "provenance":
            runbook = next(
                entry for entry in payload["entries"] if entry["disposition"] == "runbook"
            )
            runbook["provenance_state"] = "unknown"
        else:
            asset = next(
                entry for entry in payload["entries"] if entry["disposition"] == "asset_fact"
            )
            asset["field_mappings"][0] = {
                "source_locator": "table-row-01-label",
                "target_path": "label",
                "evidence": "explicit",
                "value": "Unpermitted asset rename",
            }
        manifest_path = case / "manifest.json"
        _write_json(manifest_path, payload)
        args = _custom_args(case, alembic_database_factory(), manifest_path=manifest_path)
        code = "incomplete_provenance" if mutation == "provenance" else "asset_field_not_permitted"
        with pytest.raises(KnowledgeApplyError, match=code):
            apply_knowledge(**args)
        assert not Path(args["backup_path"]).exists()


def test_shared_relationship_is_counted_once_alongside_distinct_edge(
    alembic_database, tmp_path: Path
) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text())
    asset, runbook = manifest["entries"]
    shared = runbook["relations"][0]
    asset["relations"] = [shared, shared, {**shared, "relation_type": "uses"}]
    manifest_path = tmp_path / "manifest.json"
    _write_json(manifest_path, manifest)
    snapshot = json.loads(TARGET_PATH.read_text())
    snapshot["relationships"].append({**snapshot["relationships"][0], "relation_type": "uses"})
    snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
    target_path = tmp_path / "target.json"
    _write_json(target_path, snapshot)
    args = _custom_args(
        tmp_path, alembic_database, manifest_path=manifest_path, target_path=target_path
    )

    applied = apply_knowledge(**args)
    assert applied["summary"]["relationships_changed"] == 2
    assert len(set(applied["evidence"]["relationships"]["changed_keys"])) == 2
    assert apply_knowledge(**args)["replayed"] is True


def test_conflicting_shared_relationship_metadata_fails_before_backup(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    manifest = json.loads(MANIFEST_PATH.read_text())
    asset, runbook = manifest["entries"]
    # Knowledge relationship types currently only permit empty metadata.
    asset["relations"] = [{**runbook["relations"][0], "metadata": {"note": "different"}}]
    args["manifest_path"] = tmp_path / "manifest.json"
    _write_json(args["manifest_path"], manifest)
    with pytest.raises(KnowledgeApplyError, match="invalid_manifest"):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()


def test_missing_relationship_evidence_requires_apply_ready_before_backup(
    alembic_database, tmp_path: Path
) -> None:
    payload = json.loads(TARGET_PATH.read_text())
    payload["relationships"] = []
    payload["snapshot_digest"] = target_snapshot_digest(payload)
    target_path = tmp_path / "target.json"
    _write_json(target_path, payload)
    args = _custom_args(
        tmp_path, alembic_database, manifest_path=MANIFEST_PATH, target_path=target_path
    )
    with pytest.raises(KnowledgeApplyError, match="plan_not_apply_ready"):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()


def test_source_bundle_and_unsafe_manifest_fail_without_database_mutation(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    source_copy = tmp_path / "sources"
    source_copy.mkdir()
    (source_copy / "references").mkdir()
    (source_copy / "TOOLS.md").write_text("drift", encoding="utf-8")
    (source_copy / "references" / "OPERATOR.md").write_bytes(
        (SOURCE_ROOT / "references" / "OPERATOR.md").read_bytes()
    )
    args["source_root"] = source_copy
    with pytest.raises(KnowledgeApplyError, match="source_drift"):
        apply_knowledge(**args)

    payload = json.loads(MANIFEST_PATH.read_text())
    payload["entries"][0]["field_mappings"][0]["value"] = {"token": "never-import-this-value"}
    unsafe = tmp_path / "unsafe.json"
    _write_json(unsafe, payload)
    args["manifest_path"] = unsafe
    args["source_root"] = SOURCE_ROOT
    with pytest.raises(KnowledgeApplyError, match="unsafe_manifest"):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()


def test_replay_ignores_unrelated_activity_but_rollback_does_not(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            add_audit_event(session, object_id=None, action="login", actor="another-user")
            session.commit()
    finally:
        engine.dispose()

    backup = tmp_path / "protected" / "replay.zip"
    before = _snapshot(alembic_database)
    replay = apply_knowledge(**{**args, "backup_path": backup})
    assert replay["replayed"] and not replay["changed"]
    assert replay["database_state_digest"] == applied["database_state_digest"]
    assert not backup.exists()
    with pytest.raises(KnowledgeApplyError, match="rollback_database_drift"):
        rollback_knowledge(**_rollback_args(args, replay))
    assert _snapshot(alembic_database) == before


@pytest.mark.parametrize("drift", ["edge", "owner", "source_claim"])
def test_replay_rejects_missing_batch_state_before_backup(
    alembic_database, tmp_path: Path, drift: str
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    apply_knowledge(**args)
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            if drift == "edge":
                session.delete(session.scalars(select(Relationship)).one())
            elif drift == "owner":
                grant = select(ObjectGrant).where(ObjectGrant.object_id == "demo-diagnosis")
                session.delete(session.scalars(grant).one())
            else:
                audit = session.scalars(
                    select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
                ).one()
                details = load_audit_details(audit)
                details["source_entry_keys"].pop()
                audit.details_json = json.dumps(details)
            session.commit()
    finally:
        engine.dispose()

    backup = tmp_path / "protected" / "replay.zip"
    with pytest.raises(KnowledgeApplyError, match="idempotent_replay_drift"):
        apply_knowledge(**{**args, "backup_path": backup})
    assert not backup.exists()


def test_replay_rejects_revision_drift(alembic_database, tmp_path: Path) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    apply_knowledge(**args)
    with alembic_database.sessions() as session, session.begin():
        runbook = session.get(CatalogObject, "demo-diagnosis")
        runbook.revision += 1

    backup = tmp_path / "protected" / "replay.zip"
    with pytest.raises(KnowledgeApplyError, match="idempotent_replay_drift"):
        apply_knowledge(**{**args, "backup_path": backup})
    assert not backup.exists()


def test_replay_rejects_conflicting_source_claim(alembic_database, tmp_path: Path) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    state = next(
        item for item in applied["evidence"]["objects"]["states"]
        if item["ref"] == "runbook:demo-diagnosis"
    )
    with alembic_database.sessions() as session, session.begin():
        runbook = session.get(CatalogObject, "demo-diagnosis")
        assert runbook.revision == state["revision"]
        audits = select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
        audit = session.scalars(audits).one()
        assert database_digest(session, audit_id=audit.id) == applied["database_state_digest"]
        conflicting_details = load_audit_details(audit)
        assert conflicting_details["post_state_digest"] == applied["post_state_digest"]
        conflicting_details["plan_digest"] = "e" * 64
        conflicting_details["source_entry_keys"] = ["synthetic-tools/synthetic-tools-row-01"]
        add_audit_event(
            session,
            object_id=None,
            action="knowledge_apply",
            actor="synthetic-conflict",
            details=conflicting_details,
        )

    backup = tmp_path / "protected" / "replay.zip"
    with pytest.raises(KnowledgeApplyError, match="source_entry_idempotency_conflict"):
        apply_knowledge(**{**args, "backup_path": backup})
    assert not backup.exists()


def test_backup_location_and_backend_fail_closed(alembic_database, tmp_path: Path) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    protected = Path(args["backup_path"]).parent
    protected.chmod(0o777)
    with pytest.raises(KnowledgeApplyError, match="backup_parent_unprotected"):
        apply_knowledge(**args)
    assert not Path(args["backup_path"]).exists()

    args["database_url"] = "sqlite:///never-opened"
    with pytest.raises(KnowledgeApplyError, match="postgresql_graph_required"):
        apply_knowledge(**args)


def test_digest_bound_paired_rollback_restores_backup_and_audits(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    before = _snapshot(alembic_database)
    applied = apply_knowledge(**args)
    result = rollback_knowledge(**_rollback_args(args, applied))
    jsonschema.validate(result, rollback_result_json_schema())
    after = _snapshot(alembic_database)
    assert len(after.pop("audit_events")) == 1
    assert before.pop("audit_events") == []
    assert after == before
    assert result["mode"] == "rollback"
    assert result["evidence"]["comments"]["delta"] == 0
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            assert session.get(CatalogObject, "demo-diagnosis") is None
            runtime = session.get(CatalogObject, "demo-runtime")
            assert runtime is not None and runtime.revision == 7
            assert session.scalar(select(func.count(Relationship.id))) == 0
            rows = list(session.scalars(select(AuditEvent).order_by(AuditEvent.id)))
            assert [row.action for row in rows] == ["knowledge_rollback"]
            assert "Synthetic diagnosis" not in rows[0].details_json
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "boundary",
    (
        "lock_catalog",
        "_rollback_preflight",
        "_validate_digest",
        "stage_archive",
        "restore_changes",
        "_write_candidate_rollback_audit",
        "_insert_candidate_rollback_audit",
        "_update_candidate_rollback_audit",
        "_rollback_audit_json",
    ),
)
def test_staged_rollback_faults_before_commit_preserve_every_row(
    alembic_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    live = _snapshot(alembic_database)

    def fail_boundary(*_args, **_kwargs):
        raise RuntimeError(f"synthetic {boundary} fault")

    monkeypatch.setattr(knowledge_apply_service, boundary, fail_boundary)
    with pytest.raises(KnowledgeApplyError) as caught:
        rollback_knowledge(**_rollback_args(args, applied))
    assert caught.value.database_replaced is False
    assert _snapshot(alembic_database) == live
    assert sorted(tmp_path.iterdir()) == [tmp_path / "protected"]

    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            assert session.get(CatalogObject, "demo-diagnosis") is not None
            assert (
                session.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.action == "knowledge_rollback"
                    )
                )
                == 0
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("boundary", "error_code"),
    (
        ("commit_ack", "rollback_replace_result_uncertain"),
        ("readback", "rollback_replaced_readback_failed"),
        ("readback_layout", "rollback_replaced_readback_failed"),
    ),
)
def test_staged_rollback_faults_after_commit_report_replaced_complete_state(
    alembic_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
    error_code: str,
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    rollback_args = _rollback_args(args, applied)
    if boundary == "commit_ack":
        real_commit = Session.commit

        def commit_then_fail(session):
            real_commit(session)
            raise RuntimeError("synthetic failure after commit")

        monkeypatch.setattr(Session, "commit", commit_then_fail)
    else:

        def fail_readback(*_args, **_kwargs):
            raise RuntimeError("synthetic final readback fault")

        monkeypatch.setattr(
            knowledge_apply_service,
            "_readback_restored_database" if boundary == "readback" else "check_layout",
            fail_readback,
        )

    with pytest.raises(KnowledgeApplyError, match=error_code) as caught:
        rollback_knowledge(**rollback_args)
    assert caught.value.database_replaced is True
    assert sorted(tmp_path.iterdir()) == [tmp_path / "protected"]

    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            assert session.get(CatalogObject, "demo-diagnosis") is None
            assert session.get(CatalogObject, "demo-runtime") is not None
            rows = list(session.scalars(select(AuditEvent).order_by(AuditEvent.id)))
            assert [row.action for row in rows] == ["knowledge_rollback"]
            serialized = json.dumps(load_audit_details(rows[0]), sort_keys=True)
            assert "Synthetic diagnosis" not in serialized
            assert "Inspect a fictitious runtime" not in serialized
    finally:
        engine.dispose()

    with pytest.raises(KnowledgeApplyError, match="rollback_apply_evidence_missing"):
        rollback_knowledge(**rollback_args)


def test_rollback_fails_closed_on_receipt_poststate_database_or_auth_drift(
    alembic_database_factory,
    tmp_path: Path,
) -> None:
    cases = ("receipt", "post", "database", "auth")
    for index, drift in enumerate(cases):
        case = tmp_path / str(index)
        case.mkdir()
        args = _prepare_args(case, alembic_database_factory())
        applied = apply_knowledge(**args)
        backup = Path(args["backup_path"])
        receipt = backup.with_name(f"{backup.name}.receipt.json")
        rollback_args = {
            "database_url": str(args["database_url"]),
            "receipt_path": receipt,
            "expected_receipt_digest": applied["backup_receipt_digest"],
            "expected_plan_digest": applied["plan_digest"],
            "expected_post_state_digest": applied["post_state_digest"],
            "expected_database_state_digest": applied["database_state_digest"],
            "principal_id": OWNER_ID,
        }
        if drift == "receipt":
            rollback_args["expected_receipt_digest"] = "f" * 64
        elif drift == "post":
            rollback_args["expected_post_state_digest"] = "f" * 64
        elif drift == "database":
            engine = build_engine(str(args["database_url"]))
            try:
                with Session(engine) as session:
                    add_audit_event(
                        session,
                        object_id=None,
                        action="unrelated_test_event",
                        actor="test",
                    )
                    session.commit()
            finally:
                engine.dispose()
        else:
            rollback_args["principal_id"] = "missing"
        with pytest.raises(KnowledgeApplyError):
            rollback_knowledge(**rollback_args)
        engine = build_engine(str(args["database_url"]))
        try:
            with Session(engine) as session:
                assert session.get(CatalogObject, "demo-diagnosis") is not None
        finally:
            engine.dispose()


def test_rollback_rejects_active_writer_without_touching_database(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    before = _snapshot(alembic_database)
    with alembic_database.engine.begin() as writer:
        writer.execute(text("LOCK TABLE browser_sessions IN ROW EXCLUSIVE MODE"))
        with pytest.raises(KnowledgeApplyError, match="catalog_busy") as caught:
            rollback_knowledge(**_rollback_args(args, applied))
        assert caught.value.database_replaced is False
        assert _snapshot(alembic_database) == before


def test_rollback_rejects_unprotected_backup_and_second_restore(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    backup = Path(args["backup_path"])
    receipt = backup.with_name(f"{backup.name}.receipt.json")
    rollback_args = {
        "database_url": str(args["database_url"]),
        "receipt_path": receipt,
        "expected_receipt_digest": applied["backup_receipt_digest"],
        "expected_plan_digest": applied["plan_digest"],
        "expected_post_state_digest": applied["post_state_digest"],
        "expected_database_state_digest": applied["database_state_digest"],
        "principal_id": OWNER_ID,
    }
    backup.chmod(0o600)
    with pytest.raises(KnowledgeApplyError, match="protected_file_invalid"):
        rollback_knowledge(**rollback_args)
    original = backup.read_bytes()
    backup.write_bytes(original + b"synthetic corruption")
    backup.chmod(0o400)
    with pytest.raises(KnowledgeApplyError, match="backup_digest_mismatch"):
        rollback_knowledge(**rollback_args)
    backup.chmod(0o600)
    backup.write_bytes(original)
    backup.chmod(0o400)
    rollback_knowledge(**rollback_args)
    with pytest.raises(KnowledgeApplyError, match="rollback_apply_evidence_missing"):
        rollback_knowledge(**rollback_args)


def test_cli_contracts_are_machine_readable_and_apply_is_separate(capsys) -> None:
    for name, schema in (
        ("apply-result", apply_result_json_schema()),
        ("backup-receipt", backup_receipt_json_schema()),
        ("rollback-result", rollback_result_json_schema()),
    ):
        assert apply_cli.main(["--print-schema", name]) == 0
        assert json.loads(capsys.readouterr().out) == schema
        jsonschema.Draft202012Validator.check_schema(schema)
    assert apply_cli.main([]) == 2
    assert "missing_action" in capsys.readouterr().err


def test_cli_reports_whether_a_failed_rollback_replaced_the_database(
    capsys,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_after_replace(**_kwargs):
        raise KnowledgeApplyError("synthetic_post_swap", database_replaced=True)

    monkeypatch.setattr(apply_cli, "rollback_knowledge", fail_after_replace)
    result = apply_cli.main(
        [
            "rollback",
            "--database-url",
            "postgresql:///not-opened",
            "--receipt",
            "/not-opened.receipt.json",
            "--expected-receipt-digest",
            "0" * 64,
            "--expected-plan-digest",
            "0" * 64,
            "--expected-post-state-digest",
            "0" * 64,
            "--expected-database-state-digest",
            "0" * 64,
            "--principal-id",
            OWNER_ID,
        ]
    )
    assert result == 1
    assert capsys.readouterr().err == (
        "knowledge_apply_error=synthetic_post_swap database_replaced=true\n"
    )


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///file:///catalog%20space?mode=ro&uri=true",
        "sqlite:///file:///catalog?mode=memory&uri=true",
        "postgresql+psycopg2:///",
    ],
)
def test_require_explicit_postgresql_database(url: str) -> None:
    with pytest.raises(KnowledgeApplyError, match="postgresql_graph_required"):
        knowledge_apply_service._require_postgresql(url)


@pytest.mark.parametrize(
    "field",
    ["classification_digest", "target_snapshot_digest", "source_bundle_digest", "source_count"],
)
def test_replay_rejects_mismatched_review_evidence(
    alembic_database, tmp_path: Path, field: str
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    apply_knowledge(**args)
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            audit = session.scalars(
                select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
            ).one()
            details = load_audit_details(audit)
            details[field] = details[field] + 1 if field == "source_count" else "e" * 64
            audit.details_json = json.dumps(details)
            session.commit()
    finally:
        engine.dispose()

    backup = tmp_path / "protected" / "replay.zip"
    with pytest.raises(KnowledgeApplyError, match="idempotent_replay_drift"):
        apply_knowledge(**{**args, "backup_path": backup})
    assert not backup.exists()


def test_apply_and_rollback_preserve_backup_filename_boundaries(
    alembic_database, tmp_path: Path
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    args["backup_path"] = tmp_path / "protected" / "before#%20.zip"
    applied = apply_knowledge(**args)
    assert applied["changed"]
    assert rollback_knowledge(**_rollback_args(args, applied))["changed"]
    assert not (tmp_path / "catalog").exists()


def test_replay_rejects_inconsistent_summary(alembic_database, tmp_path: Path) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    apply_knowledge(**args)
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            audit = session.scalars(
                select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
            ).one()
            details = load_audit_details(audit)
            details["summary"]["comments_changed"] = 1
            audit.details_json = json.dumps(details)
            session.commit()
    finally:
        engine.dispose()

    with pytest.raises(KnowledgeApplyError, match="idempotent_replay_drift"):
        apply_knowledge(**args)


@pytest.mark.parametrize("drift", [True, False])
def test_alias_rollback_checks_and_restores_real_database(
    alembic_database, tmp_path: Path, drift: bool
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    args["database_url"] = (
        make_url(alembic_database.database_url)
        .update_query_dict({"application_name": "alias #1"})
        .render_as_string(hide_password=False)
    )
    applied = apply_knowledge(**args)
    if drift:
        with alembic_database.sessions() as session:
            add_audit_event(session, object_id=None, action="login", actor="another-user")
            session.commit()
        before = _snapshot(alembic_database)
        with pytest.raises(KnowledgeApplyError, match="rollback_database_drift"):
            rollback_knowledge(**_rollback_args(args, applied))
        assert _snapshot(alembic_database) == before
    else:
        assert rollback_knowledge(**_rollback_args(args, applied))["changed"]
        with alembic_database.sessions() as session:
            assert session.get(CatalogObject, "demo-diagnosis") is None
            assert session.scalars(select(AuditEvent.action)).all() == ["knowledge_rollback"]


@pytest.mark.parametrize(
    ("key", "value"),
    [("comments_changed", False), ("audits_written", True), ("comments_changed", 0.0)],
)
def test_replay_rejects_noninteger_summary(
    alembic_database, tmp_path: Path, key: str, value: object
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    apply_knowledge(**args)
    engine = build_engine(str(args["database_url"]))
    try:
        with Session(engine) as session:
            audit = session.scalars(
                select(AuditEvent).where(AuditEvent.action == "knowledge_apply")
            ).one()
            details = load_audit_details(audit)
            assert details["summary"][key] == value
            details["summary"][key] = value
            audit.details_json = json.dumps(details)
            session.commit()
    finally:
        engine.dispose()
    with pytest.raises(KnowledgeApplyError, match="invalid_apply_audit"):
        apply_knowledge(**args)


@pytest.mark.parametrize("fault", ["copy", "sync_file", "sync_directory"])
def test_failed_backup_is_never_applied(
    alembic_database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    before = _snapshot(alembic_database)

    if fault == "copy":
        stage = knowledge_apply_service.stage_archive

        def corrupt_copy(session, path):
            stage(session, path)
            session.execute(text("DELETE FROM pg_temp.ka_object_grants"))

        monkeypatch.setattr(knowledge_apply_service, "stage_archive", corrupt_copy)
        with pytest.raises(KnowledgeApplyError, match="backup_source_drift"):
            apply_knowledge(**args)
        assert not args["backup_path"].exists()
    else:

        def fail_sync(*_args):
            raise OSError("synthetic sync failure")

        monkeypatch.setattr(
            knowledge_apply_service,
            "_sync_protected_file" if fault == "sync_file" else "_fsync_restore_directory",
            fail_sync,
        )
        with pytest.raises(OSError, match="synthetic sync failure"):
            apply_knowledge(**args)
    assert _snapshot(alembic_database) == before


def test_receipt_must_be_the_one_recorded_by_apply(alembic_database, tmp_path: Path) -> None:
    args = _prepare_args(tmp_path, alembic_database)
    applied = apply_knowledge(**args)
    before = _snapshot(alembic_database)
    rollback = _rollback_args(args, applied)
    receipt = rollback["receipt_path"]
    payload = json.loads(receipt.read_bytes())
    payload["classification_digest"] = "f" * 64
    updated = canonical_json_bytes(payload)
    receipt.chmod(0o600)
    receipt.write_bytes(updated)
    receipt.chmod(0o400)
    rollback["expected_receipt_digest"] = hashlib.sha256(updated).hexdigest()
    with pytest.raises(KnowledgeApplyError, match="rollback_backup_mismatch"):
        rollback_knowledge(**rollback)
    assert _snapshot(alembic_database) == before


def test_recovery_holds_writer_lock_and_restores_clocks_and_history(
    alembic_database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = alembic_database
    args = _prepare_args(tmp_path, db)
    with db.sessions() as session:
        add_audit_event(session, object_id=None, action="login", actor="earlier-user")
        session.execute(text("INSERT INTO object_revision_clocks VALUES ('demo-diagnosis', 24)"))
        session.commit()
    before = _snapshot(db)
    stage = knowledge_apply_service.stage_archive
    observed_locks = []

    def competing_writer(session, path):
        stage(session, path)
        with db.engine.connect() as other, pytest.raises(OperationalError) as caught:
            other.exec_driver_sql("LOCK TABLE principals IN ROW EXCLUSIVE MODE NOWAIT")
        assert caught.value.orig.pgcode == "55P03"
        observed_locks.append(True)

    monkeypatch.setattr(knowledge_apply_service, "stage_archive", competing_writer)
    applied = apply_knowledge(**args)
    rollback_knowledge(**_rollback_args(args, applied))
    assert observed_locks == [True, True]
    after = _snapshot(db)
    assert len(after["audit_events"]) == 2
    assert set(before.pop("audit_events")) < set(after.pop("audit_events"))
    assert after == before
    with db.engine.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "UPDATE catalog_objects SET label = 'New edit' "
                "WHERE id = 'demo-runtime' RETURNING revision"
            ).scalar_one()
            == 8
        )


def _runbook_update(db, tmp_path, stored, mapped, *, drift=False, preserve=True, scoped=False):
    _database(db)
    with db.sessions() as session, session.begin():
        state = _existing_runbook(session, extension={"reviewed": stored, "rank": 3})
    manifest = json.loads(MANIFEST_PATH.read_text())
    asset, runbook = manifest["entries"]
    asset.update(
        disposition="ignored", target=None, field_mappings=[], provenance_state="not_applicable"
    )
    runbook.update(
        relations=[],
        provenance_state="preserve_existing",
        field_mappings=[
            {
                "source_locator": "fact",
                "target_path": "data.extension.reviewed",
                "evidence": "explicit",
                "value": mapped,
            },
            {
                "source_locator": "override",
                "target_path": "provenance.manual_override",
                "evidence": "explicit",
                "value": preserve,
            },
        ],
    )
    snapshot = json.loads(TARGET_PATH.read_text())
    if drift:
        state["object"]["data"]["extension"]["reviewed"] = {"items": [False]}
    if scoped:
        runbook["field_mappings"].append(
            {
                "source_locator": "scope",
                "target_path": "data.applies_to",
                "evidence": "explicit",
                "value": ["system:demo-runtime"],
            }
        )
    snapshot["objects"] = [snapshot["objects"][0], state] if scoped else [state]
    snapshot["relationships"] = []
    snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
    manifest_path = tmp_path / "manifest.json"
    target_path = tmp_path / "target.json"
    _write_json(manifest_path, manifest)
    # Keep a different key order from the catalog's sorted JSON, even in nested objects.
    target_path.write_text(json.dumps(snapshot))
    protected = tmp_path / "protected"
    protected.mkdir(mode=0o700)
    args = _batch_args(db.database_url, protected / "before.zip", manifest_path, target_path)
    plan = build_knowledge_plan(
        load_manifest(manifest_path),
        source_root=SOURCE_ROOT,
        implementation_commit=COMMIT,
        implementation_tree=TREE,
        target_snapshot=load_target_snapshot(target_path),
    )
    return args, plan, state


@pytest.mark.parametrize(
    "stored,mapped",
    [(1, True), (False, 0), ({"items": [0]}, {"items": [False]}), ([True], [1])],
)
def test_boolean_and_number_updates_persist_the_reviewed_type(
    alembic_database, tmp_path: Path, stored, mapped
) -> None:
    db = alembic_database
    args, plan, state = _runbook_update(db, tmp_path, stored, mapped)
    assert plan["apply_ready"]
    assert plan["summary"]["update_count"] == 1
    assert apply_knowledge(**args)["summary"]["objects_changed"] == 1
    with db.sessions() as session:
        row = session.get(CatalogObject, "demo-diagnosis")
        assert row.revision == state["revision"] + 1
        extension = json.loads(row.data_json)["extension"]
        assert canonical_json_bytes(extension) == canonical_json_bytes(
            {"reviewed": mapped, "rank": 3}
        )
        assert json.loads(row.provenance_json) == state["object"]["provenance"]


@pytest.mark.parametrize("drift", [True, False], ids=["boolean-drift", "reordered-keys"])
def test_snapshot_comparison_respects_json_types_not_key_order(
    alembic_database, tmp_path: Path, drift: bool
) -> None:
    db = alembic_database
    args, plan, _ = _runbook_update(db, tmp_path, {"items": [0]}, 2, drift=drift)
    assert plan["apply_ready"]
    if drift:
        before = _snapshot(db)
        with pytest.raises(KnowledgeApplyError, match="target_state_drift"):
            apply_knowledge(**args)
        assert not list(Path(args["backup_path"]).parent.iterdir())
        assert _snapshot(db) == before
    else:
        assert apply_knowledge(**args)["summary"]["objects_changed"] == 1


def test_preserve_existing_rejects_provenance_changes_before_backup(
    alembic_database, tmp_path: Path
) -> None:
    db = alembic_database
    args, plan, _ = _runbook_update(db, tmp_path, 1, 2, preserve=False)
    before = _snapshot(db)
    with pytest.raises(KnowledgeApplyError, match="plan_not_apply_ready"):
        apply_knowledge(**args)
    assert not plan["apply_ready"]
    assert not list(Path(args["backup_path"]).parent.iterdir())
    assert _snapshot(db) == before


def test_data_only_reference_and_sibling_mappings_apply_without_creating_edges(
    alembic_database, tmp_path: Path
) -> None:
    db = alembic_database
    manifest = json.loads(MANIFEST_PATH.read_text())
    asset, runbook = manifest["entries"]
    asset.update(
        disposition="ignored", target=None, field_mappings=[], provenance_state="not_applicable"
    )
    runbook["relations"] = []
    for field in ("left", "right"):
        runbook["field_mappings"].append(
            {
                "source_locator": field,
                "target_path": f"data.extension.{field}",
                "evidence": "explicit",
                "value": field,
            }
        )
    snapshot = json.loads(TARGET_PATH.read_text())
    snapshot["relationships"] = []
    snapshot["snapshot_digest"] = target_snapshot_digest(snapshot)
    manifest_path = tmp_path / "manifest.json"
    target_path = tmp_path / "target.json"
    _write_json(manifest_path, manifest)
    _write_json(target_path, snapshot)
    args = _custom_args(tmp_path, db, manifest_path=manifest_path, target_path=target_path)

    result = apply_knowledge(**args)
    assert result["summary"]["objects_changed"] == 1
    assert result["summary"]["relationships_changed"] == 0
    with db.sessions() as session:
        assert session.get(CatalogObject, "demo-runtime").revision == 7
        assert session.scalar(select(func.count(Relationship.id))) == 0
        row = session.get(CatalogObject, "demo-diagnosis")
        data = json.loads(row.data_json)
        assert data["applies_to"] == ["system:demo-runtime"]
        assert data["extension"] == {"left": "left", "right": "right"}
        assert json.loads(row.provenance_json)["source_type"] == "import"


def test_data_only_evidence_requires_the_same_existing_object_permissions(
    alembic_database, tmp_path: Path
) -> None:
    db = alembic_database
    args, plan, _ = _runbook_update(db, tmp_path, 1, 2, scoped=True)
    assert plan["apply_ready"]
    # The applying principal may edit the Runbook but not the referenced system.
    editor_id = "00000000-0000-0000-0000-000000000147"
    with db.sessions() as session, session.begin():
        session.add(
            Principal(
                id=editor_id,
                principal_type=PrincipalType.HUMAN,
                login="runbook-editor",
                display_name="Runbook Editor",
                active=True,
            )
        )
        session.flush()
        session.add(
            ObjectGrant(
                principal_id=editor_id,
                object_id="demo-diagnosis",
                role="editor",
                scope="self",
                created_by_principal_id=OWNER_ID,
            )
        )
    before = _snapshot(db)
    args["principal_id"] = editor_id
    with pytest.raises(KnowledgeApplyError, match="authorization_failed"):
        apply_knowledge(**args)
    assert not list(Path(args["backup_path"]).parent.iterdir())
    assert _snapshot(db) == before
