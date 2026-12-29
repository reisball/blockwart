from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session

from blockwart.db.migrations import check_database_revision
from blockwart.db.session import build_engine, build_read_only_engine
from blockwart.domain.auth import CatalogRole, Permission
from blockwart.domain.decisions import DecisionIntegrityError
from blockwart.domain.provenance import load_provenance
from blockwart.domain.relationships import (
    canonical_relationship_metadata_json,
    iter_typed_reference_strings,
)
from blockwart.domain.runbooks import RunbookIntegrityError
from blockwart.domain.security import find_acl_data_violations, find_secret_violations
from blockwart.models import AuditEvent, CatalogObject, ObjectComment, Principal, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import owner_grant_covered_object_ids
from blockwart.services.audit import add_audit_event, load_audit_details
from blockwart.services.catalog import (
    create_relationship,
    relationship_diagnostics,
    upsert_object,
    validate_batch_supersession,
)
from blockwart.services.knowledge_planning import (
    ASSET_KINDS,
    KnowledgeManifest,
    KnowledgePlanError,
    TargetSnapshot,
    _candidate_for_group,
    _group_targets,
    _relation_key,
    build_knowledge_plan,
    canonical_json_bytes,
    domain_digest,
    load_manifest,
    load_target_snapshot,
)
from blockwart.services.knowledge_recovery import (
    KnowledgeApplyError,
    check_layout,
    lock_catalog,
    restore_changes,
    stage_archive,
    write_archive,
)
from blockwart.services.knowledge_recovery import (
    database_digest as _database_digest,
)
from blockwart.services.ownership import InitialOwnerError, assign_initial_owner
from blockwart.services.policy import policy_for_principal

APPLY_SCHEMA_VERSION = 1
ROLLBACK_SCHEMA_VERSION = 1
_HEX64 = frozenset("0123456789abcdef")
_APPLY_ACTION = "knowledge_apply"
_ROLLBACK_ACTION = "knowledge_rollback"
_ALLOWED_KINDS = frozenset({"runbook", "decision", "project", *ASSET_KINDS})
_MAX_SOURCE_ENTRIES = 1000
_MAX_TARGETS = 500
_MAX_RELATIONSHIPS = 1000


@dataclass(frozen=True, slots=True)
class ApplyTarget:
    target_ref: str
    object_id: str
    kind: str
    action: str
    expected_revision: int | None
    candidate: CatalogObjectIn
    source_entry_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ApplyRelation:
    from_ref: str
    relation_type: str
    to_ref: str
    metadata: dict[str, Any]
    action: str

    @property
    def key(self) -> str:
        return "|".join(
            (
                self.from_ref,
                self.relation_type,
                self.to_ref,
                domain_digest("relationship-metadata", self.metadata),
            )
        )


@dataclass(frozen=True, slots=True)
class ApplyContract:
    targets: tuple[ApplyTarget, ...]
    relations: tuple[ApplyRelation, ...]
    source_entry_keys: tuple[tuple[str, str], ...]

    def audit_source_entry_keys(self, *, legacy: bool = False) -> list[str]:
        # Both stable IDs permit "/" but neither permits "|". Reconstruct old
        # claims from the manifest rather than guessing where to split them.
        separator = "/" if legacy else "|"
        return sorted(separator.join(pair) for pair in self.source_entry_keys)


def apply_result_json_schema() -> dict[str, Any]:
    return _closed_result_schema("BlockwartKnowledgeApplyResultV1", ("apply",))


def rollback_result_json_schema() -> dict[str, Any]:
    return _closed_result_schema("BlockwartKnowledgeRollbackResultV1", ("rollback",))


def backup_receipt_json_schema() -> dict[str, Any]:
    properties: dict[str, Any] = {
        "schema_version": {"const": 1, "type": "integer"},
        "mode": {"const": "knowledge-apply-backup", "type": "string"},
        "plan_digest": _digest_schema(),
        "classification_digest": _digest_schema(),
        "target_snapshot_digest": _digest_schema(),
        "source_bundle_digest": _digest_schema(),
        "backup_file": {"minLength": 1, "type": "string"},
        "backup_sha256": _digest_schema(),
        "database_state_digest": _digest_schema(),
        "database_revision": {"minLength": 1, "type": "string"},
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
        "title": "BlockwartKnowledgeBackupReceiptV1",
        "type": "object",
    }


def apply_knowledge(
    *,
    database_url: str,
    manifest_path: str | Path,
    source_root: str | Path,
    target_snapshot_path: str | Path,
    expected_classification_digest: str,
    expected_target_digest: str,
    expected_plan_digest: str,
    implementation_commit: str,
    implementation_tree: str,
    principal_id: str,
    backup_path: str | Path,
) -> dict[str, Any]:
    """Rebuild an exact Phase-A plan, then apply it to PostgreSQL.

    All caller-held digest checks and the complete read-only preflight finish
    before backup or the PostgreSQL writer transaction.
    """
    expected_classification_digest = _required_digest(
        expected_classification_digest, "invalid_classification_digest"
    )
    expected_target_digest = _required_digest(expected_target_digest, "invalid_target_digest")
    expected_plan_digest = _required_digest(expected_plan_digest, "invalid_plan_digest")
    try:
        manifest = load_manifest(manifest_path)
        target_snapshot = load_target_snapshot(target_snapshot_path)
        plan = build_knowledge_plan(
            manifest,
            source_root=source_root,
            implementation_commit=implementation_commit,
            implementation_tree=implementation_tree,
            target_snapshot=target_snapshot,
            expected_target_digest=expected_target_digest,
        )
    except KnowledgePlanError as exc:
        raise KnowledgeApplyError(exc.code) from exc
    if plan["classification_digest"] != expected_classification_digest:
        raise KnowledgeApplyError("classification_digest_mismatch")
    if plan["target_snapshot_digest"] != expected_target_digest:
        raise KnowledgeApplyError("target_snapshot_digest_mismatch")
    if not plan["apply_ready"]:
        raise KnowledgeApplyError("plan_not_apply_ready")
    if plan["plan_digest"] != expected_plan_digest:
        raise KnowledgeApplyError("plan_digest_mismatch")
    contract = _materialize_contract(manifest, target_snapshot, plan)
    _require_postgresql(database_url)
    revision = check_database_revision(database_url, read_only=True)

    replay = _read_only_preflight(
        database_url,
        principal_id=principal_id,
        target_snapshot=target_snapshot,
        contract=contract,
        plan=plan,
        allow_replay=True,
    )
    if replay is not None:
        return _replay_result(replay)

    engine = build_engine(database_url)
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as session:
            try:
                _prepare_session(session)
                lock_catalog(session)
                replay = _transaction_preflight(
                    session,
                    principal_id=principal_id,
                    target_snapshot=target_snapshot,
                    contract=contract,
                    plan=plan,
                    allow_replay=True,
                )
                if replay is not None:
                    session.rollback()
                    return _replay_result(replay)
                receipt, receipt_digest = _create_protected_backup(
                    session=session,
                    backup_path=Path(backup_path),
                    database_revision=revision,
                    manifest=manifest,
                    target_snapshot=target_snapshot,
                    plan=plan,
                )
                before = _boundary_evidence(session, contract)
                changed_object_ids: list[str] = []
                changed_relation_keys: list[str] = []
                known_kinds = {target.object_id: target.kind for target in contract.targets}
                for target in contract.targets:
                    # Preflight already checked every revision and canonical payload under lock.
                    # Re-serializing an unchanged row can turn formatting into a revision.
                    if target.action == "unchanged":
                        continue
                    result = upsert_object(
                        session,
                        target.candidate,
                        known_object_kinds=known_kinds,
                        expected_revision=target.expected_revision,
                        write_audit=False,
                    )
                    if target.expected_revision is None:
                        # A reviewed new object commits with the applying
                        # catalog owner as its first Owner, exactly like every
                        # other creation path.
                        try:
                            assign_initial_owner(
                                session,
                                object_id=result.id,
                                owner_principal_id=principal_id,
                                created_by_principal_id=principal_id,
                            )
                        except InitialOwnerError as exc:
                            raise KnowledgeApplyError("integrity_failure") from exc
                    if result.revision != target.expected_revision:
                        changed_object_ids.append(result.id)
                for relation in contract.relations:
                    if relation.action == "new":
                        create_relationship(
                            session,
                            from_ref=relation.from_ref,
                            relation_type=relation.relation_type,
                            to_ref=relation.to_ref,
                            metadata=relation.metadata,
                            write_audit=False,
                        )
                        changed_relation_keys.append(relation.key)
                session.flush()
                after = _boundary_evidence(session, contract)
                _verify_expected_deltas(
                    plan,
                    before=before,
                    after=after,
                    changed_object_ids=changed_object_ids,
                    changed_relation_keys=changed_relation_keys,
                )
                post_state = _post_state(session, contract)
                post_state_digest = domain_digest("apply-post-state", post_state)
                evidence = _apply_evidence(
                    plan,
                    before=before,
                    after=after,
                    post_state=post_state,
                    changed_object_ids=changed_object_ids,
                    changed_relation_keys=changed_relation_keys,
                )
                evidence_digest = domain_digest("apply-evidence", evidence)
                audit_details = _audit_details(
                    plan,
                    contract,
                    backup_digest=receipt["backup_sha256"],
                    receipt_digest=receipt_digest,
                    post_state_digest=post_state_digest,
                    evidence_digest=evidence_digest,
                    database_state_digest="0" * 64,
                    evidence=evidence,
                )
                if find_secret_violations(audit_details) or find_acl_data_violations(audit_details):
                    raise KnowledgeApplyError("unsafe_audit_evidence")
                actor = _principal_login(session, principal_id)
                audit_id = add_audit_event(
                    session,
                    object_id=None,
                    action=_APPLY_ACTION,
                    actor=actor,
                    details=audit_details,
                )
                session.flush()
                if audit_id is None:
                    raise KnowledgeApplyError("apply_audit_missing")
                evidence = {**evidence, "audits": {"delta": 1, "ids": [audit_id]}}
                evidence_digest = domain_digest("apply-evidence", evidence)
                audit_details = _audit_details(
                    plan,
                    contract,
                    backup_digest=receipt["backup_sha256"],
                    receipt_digest=receipt_digest,
                    post_state_digest=post_state_digest,
                    evidence_digest=evidence_digest,
                    database_state_digest="0" * 64,
                    evidence=evidence,
                )
                audit_row = session.get(AuditEvent, audit_id)
                if audit_row is None:
                    raise KnowledgeApplyError("apply_audit_missing")
                _replace_audit_details(audit_row, audit_details)
                session.flush()
                session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                database_digest = _database_digest(session, audit_id=audit_id)
                audit_details["database_state_digest"] = database_digest
                _replace_audit_details(audit_row, audit_details)
                session.flush()
                if _database_digest(session, audit_id=audit_id) != database_digest:
                    raise KnowledgeApplyError("apply_evidence_drift")
                session.commit()
            except Exception:
                session.rollback()
                raise
    finally:
        engine.dispose()

    if _readback_digest(database_url, audit_id) != database_digest:
        raise KnowledgeApplyError("apply_evidence_drift")
    return {
        "schema_version": APPLY_SCHEMA_VERSION,
        "mode": "apply",
        "changed": True,
        "replayed": False,
        "classification_digest": plan["classification_digest"],
        "target_snapshot_digest": plan["target_snapshot_digest"],
        "plan_digest": plan["plan_digest"],
        "source_bundle_digest": manifest.source_snapshot.bundle_digest,
        "backup_digest": receipt["backup_sha256"],
        "backup_receipt_digest": receipt_digest,
        "post_state_digest": post_state_digest,
        "database_state_digest": database_digest,
        "summary": _result_summary(evidence, audit_delta=1),
        "evidence": evidence,
    }


def rollback_knowledge(
    *,
    database_url: str,
    receipt_path: str | Path,
    expected_receipt_digest: str,
    expected_plan_digest: str,
    expected_post_state_digest: str,
    expected_database_state_digest: str,
    principal_id: str,
) -> dict[str, Any]:
    expected_receipt_digest = _required_digest(expected_receipt_digest, "invalid_receipt_digest")
    expected_plan_digest = _required_digest(expected_plan_digest, "invalid_plan_digest")
    expected_post_state_digest = _required_digest(
        expected_post_state_digest, "invalid_post_state_digest"
    )
    expected_database_state_digest = _required_digest(
        expected_database_state_digest, "invalid_database_state_digest"
    )
    _require_postgresql(database_url)
    receipt_file = Path(receipt_path)
    receipt = _load_receipt(receipt_file, expected_receipt_digest)
    if receipt["plan_digest"] != expected_plan_digest:
        raise KnowledgeApplyError("rollback_plan_digest_mismatch")
    backup_path = receipt_file.parent / receipt["backup_file"]
    _verify_protected_file(backup_path)
    if _file_digest(backup_path) != receipt["backup_sha256"]:
        raise KnowledgeApplyError("backup_digest_mismatch")
    revision = check_database_revision(database_url, read_only=True)
    if revision != receipt["database_revision"]:
        raise KnowledgeApplyError("backup_state_mismatch")
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            try:
                _prepare_session(session)
                lock_catalog(session)
                apply_id, apply_details = _rollback_preflight(
                    session,
                    principal_id=principal_id,
                    plan_digest=expected_plan_digest,
                    post_state_digest=expected_post_state_digest,
                )
                if (
                    apply_details["receipt_digest"] != expected_receipt_digest
                    or apply_details["backup_digest"] != receipt["backup_sha256"]
                ):
                    raise KnowledgeApplyError("rollback_backup_mismatch")
                if apply_details["database_state_digest"] != expected_database_state_digest:
                    raise KnowledgeApplyError("rollback_database_digest_mismatch")
                _validate_digest(
                    session,
                    expected_database_state_digest,
                    code="rollback_database_drift",
                    audit_id=apply_id,
                )
                stage_archive(session, backup_path)
                _validate_digest(
                    session,
                    receipt["database_state_digest"],
                    code="backup_state_mismatch",
                    staged=True,
                )
                restore_changes(session)
                _validate_digest(
                    session, receipt["database_state_digest"], code="rollback_restore_mismatch"
                )
                audit_id, restored_digest, rollback_details = _write_candidate_rollback_audit(
                    session,
                    principal_id=principal_id,
                    receipt=receipt,
                    receipt_digest=expected_receipt_digest,
                    plan_digest=expected_plan_digest,
                    post_state_digest=expected_post_state_digest,
                )
                _validate_digest(
                    session, restored_digest, code="rollback_evidence_drift", audit_id=audit_id
                )
            except KnowledgeApplyError:
                raise
            except Exception as exc:
                raise KnowledgeApplyError("rollback_staging_failed") from exc

            try:
                session.commit()
            except Exception as exc:
                # A disconnect after COMMIT can lose the acknowledgement.
                raise KnowledgeApplyError(
                    "rollback_replace_result_uncertain", database_replaced=True
                ) from exc
    finally:
        engine.dispose()

    try:
        _readback_restored_database(
            database_url,
            expected_database_state_digest=restored_digest,
            expected_audit_id=audit_id,
            expected_audit_details=rollback_details,
        )
    except Exception as exc:
        raise KnowledgeApplyError(
            "rollback_replaced_readback_failed", database_replaced=True
        ) from exc
    return {
        "schema_version": ROLLBACK_SCHEMA_VERSION,
        "mode": "rollback",
        "changed": True,
        "replayed": False,
        "classification_digest": receipt["classification_digest"],
        "target_snapshot_digest": receipt["target_snapshot_digest"],
        "plan_digest": expected_plan_digest,
        "source_bundle_digest": receipt["source_bundle_digest"],
        "backup_digest": receipt["backup_sha256"],
        "backup_receipt_digest": expected_receipt_digest,
        "post_state_digest": expected_post_state_digest,
        "database_state_digest": restored_digest,
        "summary": {
            "objects_changed": apply_details["summary"]["objects_changed"],
            "relationships_changed": apply_details["summary"]["relationships_changed"],
            "comments_changed": 0,
            "audits_written": 1,
        },
        "evidence": {
            "objects": {"ids": apply_details["object_ids"]},
            "relationships": {"keys": apply_details["relationship_keys"]},
            "comments": {"delta": 0},
            "audits": {"delta": 1, "ids": [audit_id]},
            "coverage": {
                "source_count": apply_details["source_count"],
                "entry_count": len(apply_details["source_entry_keys"]),
            },
            "owner_coverage": {"uncovered_ids": []},
            "integrity": {"relationship_diagnostics": 0, "postgresql": "ok"},
        },
    }


def _materialize_contract(
    manifest: KnowledgeManifest,
    snapshot: TargetSnapshot,
    plan: Mapping[str, Any],
) -> ApplyContract:
    blockers: list[dict[str, str]] = []
    groups = _group_targets(manifest.entries, blockers)
    if blockers:
        raise KnowledgeApplyError("classification_blocked")
    states = {item.ref: item for item in snapshot.objects}
    targets: list[ApplyTarget] = []
    relations: dict[tuple[str, str, str, str], ApplyRelation] = {}
    plan_targets = {item["target_ref"]: item for item in plan["targets"]}
    for target_ref, group in sorted(groups.items()):
        state = states[target_ref]
        candidate, action = _candidate_for_group(group, state)
        if candidate.kind not in _ALLOWED_KINDS:
            raise KnowledgeApplyError("target_kind_not_permitted")
        if candidate.kind in ASSET_KINDS:
            if state.state != "present" or group["provenance_states"] != {"preserve_existing"}:
                raise KnowledgeApplyError("asset_update_not_permitted")
            if any(not path.startswith("data.") for path in group["field_mappings"]):
                raise KnowledgeApplyError("asset_field_not_permitted")
        elif state.state == "absent" and group["provenance_states"] != {"explicit"}:
            raise KnowledgeApplyError("incomplete_provenance")
        elif group["provenance_states"] - {"explicit", "preserve_existing"}:
            raise KnowledgeApplyError("incomplete_provenance")
        planned = plan_targets[target_ref]
        if planned["action"] != action:
            raise KnowledgeApplyError("expected_delta_mismatch")
        targets.append(
            ApplyTarget(
                target_ref=target_ref,
                object_id=group["object_id"],
                kind=group["kind"],
                action=action,
                expected_revision=state.revision,
                candidate=candidate,
                source_entry_ids=tuple(sorted(group["entry_ids"])),
            )
        )
        for relation_plan in planned["relations"]:
            key = _relation_key(
                relation_plan["from_ref"],
                relation_plan["relation_type"],
                relation_plan["to_ref"],
                relation_plan["metadata"],
            )
            relations[key] = ApplyRelation(
                from_ref=relation_plan["from_ref"],
                relation_type=relation_plan["relation_type"],
                to_ref=relation_plan["to_ref"],
                metadata=deepcopy(relation_plan["metadata"]),
                action=relation_plan["action"],
            )
    source_entry_keys = tuple((entry.source_id, entry.entry_id) for entry in manifest.entries)
    if (
        len(source_entry_keys) > _MAX_SOURCE_ENTRIES
        or len(targets) > _MAX_TARGETS
        or len(relations) > _MAX_RELATIONSHIPS
    ):
        raise KnowledgeApplyError("apply_batch_too_large")
    return ApplyContract(tuple(targets), tuple(relations.values()), source_entry_keys)


def _read_only_preflight(
    database_url: str,
    *,
    principal_id: str,
    target_snapshot: TargetSnapshot,
    contract: ApplyContract,
    plan: Mapping[str, Any],
    allow_replay: bool,
) -> dict[str, Any] | None:
    engine = build_read_only_engine(database_url)
    try:
        with Session(engine) as session:
            _prepare_session(session, read_only=True)
            check_layout(session)
            return _transaction_preflight(
                session,
                principal_id=principal_id,
                target_snapshot=target_snapshot,
                contract=contract,
                plan=plan,
                allow_replay=allow_replay,
            )
    finally:
        engine.dispose()


def _transaction_preflight(
    session: Session,
    *,
    principal_id: str,
    target_snapshot: TargetSnapshot,
    contract: ApplyContract,
    plan: Mapping[str, Any],
    allow_replay: bool,
) -> dict[str, Any] | None:
    _require_authorization(session, principal_id, contract)
    prior = _prior_apply_details(session, str(plan["plan_digest"]), contract)
    if prior is not None:
        if not allow_replay:
            raise KnowledgeApplyError("already_applied")
        actual = domain_digest("apply-post-state", _post_state(session, contract))
        # Replay makes no writes. Check the batch and its ownership, not
        # unrelated database activity. Only rollback requires a global match.
        target_ids = sorted(target.object_id for target in contract.targets)
        summary = plan["summary"]
        expected_summary = {
            "objects_changed": summary["new_count"] + summary["update_count"],
            "relationships_changed": summary["relationship_deltas"]["new"],
            "comments_changed": 0,
            "audits_written": 1,
        }
        if (
            prior["post_state_digest"] != actual
            or prior["summary"] != expected_summary
            or any(prior[key] != value for key, value in _plan_evidence(plan).items())
            or prior["source_entry_keys"] not in (
                contract.audit_source_entry_keys(),
                contract.audit_source_entry_keys(legacy=True),
            )
            or prior["object_ids"] != target_ids
            or prior["relationship_keys"] != sorted(edge.key for edge in contract.relations)
            or not set(target_ids).issubset(owner_grant_covered_object_ids(session, lock=False))
        ):
            raise KnowledgeApplyError("idempotent_replay_drift")
    else:
        _validate_target_state(session, target_snapshot)
    if relationship_diagnostics(session):
        raise KnowledgeApplyError("relationship_integrity_failure")
    # Include unchanged candidates: they intentionally bypass the upsert validator.
    try:
        validate_batch_supersession(
            session, {target.object_id: target.candidate for target in contract.targets}
        )
    except (DecisionIntegrityError, RunbookIntegrityError) as exc:
        raise KnowledgeApplyError("integrity_failure") from exc
    return prior


def _require_authorization(
    session: Session,
    principal_id: str,
    contract: ApplyContract,
) -> None:
    principal = session.get(Principal, principal_id)
    if principal is None or not principal.active:
        raise KnowledgeApplyError("authorization_failed")
    policy = policy_for_principal(session, principal_id)
    new_ids = {target.object_id for target in contract.targets if target.expected_revision is None}
    if new_ids and principal.catalog_role != CatalogRole.CATALOG_OWNER:
        raise KnowledgeApplyError("authorization_failed")
    required_ids = {target.object_id for target in contract.targets}
    for target in contract.targets:
        # Match the planner's evidence set, including references without an edge.
        required_ids.update(
            ref.split(":", 1)[1] for ref in iter_typed_reference_strings(target.candidate.data)
        )
    for relation in contract.relations:
        required_ids.update((relation.from_ref.split(":", 1)[1], relation.to_ref.split(":", 1)[1]))
    for object_id in required_ids - new_ids:
        if not policy.can(Permission.DISCOVER, object_id) or not policy.can(
            Permission.WRITE, object_id
        ):
            raise KnowledgeApplyError("authorization_failed")


def _validate_target_state(session: Session, snapshot: TargetSnapshot) -> None:
    for state in snapshot.objects:
        row = session.get(CatalogObject, state.ref.split(":", 1)[1])
        if state.state == "absent":
            if row is not None:
                raise KnowledgeApplyError("stale_target_revision")
            continue
        if row is None or row.kind != state.ref.split(":", 1)[0]:
            raise KnowledgeApplyError("stale_target_revision")
        if row.revision != state.revision:
            raise KnowledgeApplyError("stale_target_revision")
        if canonical_json_bytes(_catalog_payload(row)) != canonical_json_bytes(state.object):
            raise KnowledgeApplyError("target_state_drift")
    for evidence in snapshot.relationships:
        row = session.scalar(
            select(Relationship).where(
                Relationship.from_ref == evidence.from_ref,
                Relationship.relation_type == evidence.relation_type,
                Relationship.to_ref == evidence.to_ref,
            )
        )
        present = row is not None and row.metadata_json == canonical_relationship_metadata_json(
            evidence.relation_type, evidence.metadata
        )
        if present != evidence.present:
            raise KnowledgeApplyError("relationship_evidence_drift")
        if row is not None and not present:
            raise KnowledgeApplyError("relationship_evidence_drift")


def _catalog_payload(row: CatalogObject) -> dict[str, Any]:
    try:
        data = json.loads(row.data_json)
        provenance, valid = load_provenance(row.provenance_json)
    except (TypeError, json.JSONDecodeError) as exc:
        raise KnowledgeApplyError("target_state_invalid") from exc
    if not valid:
        raise KnowledgeApplyError("target_state_invalid")
    try:
        candidate = CatalogObjectIn.model_validate(
            {
                "id": row.id,
                "kind": row.kind,
                "label": row.label,
                "status": row.status,
                "lifecycle": row.lifecycle,
                "health": row.health,
                "summary": row.summary,
                "data": data,
                "provenance": provenance.model_dump(mode="json"),
            }
        )
    except ValueError as exc:
        raise KnowledgeApplyError("target_state_invalid") from exc
    return candidate.model_dump(mode="json")


def _prior_apply_details(
    session: Session,
    plan_digest: str,
    contract: ApplyContract,
) -> dict[str, Any] | None:
    # A legacy claim still reserves every pair that could have produced it.
    requested_entries = set(contract.audit_source_entry_keys()).union(
        contract.audit_source_entry_keys(legacy=True)
    )
    matching: dict[str, Any] | None = None
    for row in session.scalars(
        select(AuditEvent).where(AuditEvent.action == _APPLY_ACTION).order_by(AuditEvent.id)
    ):
        details = _validated_apply_audit(load_audit_details(row))
        prior_entries = set(details["source_entry_keys"])
        if prior_entries & requested_entries and details.get("plan_digest") != plan_digest:
            raise KnowledgeApplyError("source_entry_idempotency_conflict")
        if details.get("plan_digest") == plan_digest:
            if matching is not None:
                raise KnowledgeApplyError("duplicate_apply_audit")
            matching = details
    return matching


def _boundary_evidence(session: Session, contract: ApplyContract) -> dict[str, Any]:
    return {
        "comments": int(session.scalar(select(func.count(ObjectComment.id))) or 0),
        "audits": int(session.scalar(select(func.count(AuditEvent.id))) or 0),
        "objects": int(session.scalar(select(func.count(CatalogObject.id))) or 0),
        "relationships": int(session.scalar(select(func.count(Relationship.id))) or 0),
        "owner_covered": len(owner_grant_covered_object_ids(session)),
        "affected": _post_state(session, contract),
        "relationship_diagnostics": len(relationship_diagnostics(session)),
    }


def _post_state(session: Session, contract: ApplyContract) -> dict[str, Any]:
    objects: list[dict[str, Any]] = []
    for target in contract.targets:
        row = session.get(CatalogObject, target.object_id)
        if row is None:
            objects.append({"ref": target.target_ref, "present": False})
        else:
            objects.append(
                {
                    "ref": target.target_ref,
                    "present": True,
                    "revision": row.revision,
                    "state_digest": domain_digest("catalog-object-state", _catalog_payload(row)),
                }
            )
    relations: list[dict[str, Any]] = []
    for relation in contract.relations:
        row = session.scalar(
            select(Relationship).where(
                Relationship.from_ref == relation.from_ref,
                Relationship.relation_type == relation.relation_type,
                Relationship.to_ref == relation.to_ref,
            )
        )
        relations.append(
            {
                "key": relation.key,
                "present": row is not None,
                "metadata_digest": (
                    None
                    if row is None
                    else domain_digest("relationship-metadata", json.loads(row.metadata_json))
                ),
            }
        )
    return {"objects": objects, "relationships": relations}


def _verify_expected_deltas(
    plan: Mapping[str, Any],
    *,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    changed_object_ids: Sequence[str],
    changed_relation_keys: Sequence[str],
) -> None:
    summary = plan["summary"]
    if len(changed_object_ids) != summary["new_count"] + summary["update_count"]:
        raise KnowledgeApplyError("expected_delta_mismatch")
    if len(changed_relation_keys) != summary["relationship_deltas"]["new"]:
        raise KnowledgeApplyError("expected_delta_mismatch")
    if after["objects"] - before["objects"] != summary["new_count"]:
        raise KnowledgeApplyError("expected_delta_mismatch")
    if after["relationships"] - before["relationships"] != len(changed_relation_keys):
        raise KnowledgeApplyError("expected_delta_mismatch")
    if after["comments"] != before["comments"] or after["audits"] != before["audits"]:
        raise KnowledgeApplyError("unexpected_side_effect")
    if after["owner_covered"] != after["objects"] or after["relationship_diagnostics"]:
        raise KnowledgeApplyError("integrity_failure")


def _apply_evidence(
    plan: Mapping[str, Any],
    *,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    post_state: Mapping[str, Any],
    changed_object_ids: Sequence[str],
    changed_relation_keys: Sequence[str],
) -> dict[str, Any]:
    return {
        "objects": {
            "changed_ids": sorted(changed_object_ids),
            "count_before": before["objects"],
            "count_after": after["objects"],
            "states": post_state["objects"],
        },
        "relationships": {
            "changed_keys": sorted(changed_relation_keys),
            "count_before": before["relationships"],
            "count_after": after["relationships"],
            "states": post_state["relationships"],
        },
        "comments": {
            "delta": 0,
            "count_before": before["comments"],
            "count_after": after["comments"],
        },
        "audits": {"delta": 1, "ids": []},
        "coverage": deepcopy(plan["summary"]["expected_coverage"]),
        "owner_coverage": {"covered_count": after["owner_covered"], "uncovered_ids": []},
        "integrity": {"relationship_diagnostics": 0, "postgresql": "ok"},
    }


def _plan_evidence(plan: Mapping[str, Any]) -> dict[str, Any]:
    """The reviewed batch fields reconstructed on every replay."""
    return {
        "classification_digest": plan["classification_digest"],
        "plan_digest": plan["plan_digest"],
        "source_bundle_digest": plan["source_snapshot"]["bundle_digest"],
        "source_count": plan["summary"]["source_count"],
        "target_snapshot_digest": plan["target_snapshot_digest"],
    }


def _audit_details(
    plan: Mapping[str, Any],
    contract: ApplyContract,
    *,
    backup_digest: str,
    receipt_digest: str,
    post_state_digest: str,
    evidence_digest: str,
    database_state_digest: str,
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        **_plan_evidence(plan),
        "backup_digest": backup_digest,
        "database_state_digest": database_state_digest,
        "evidence_digest": evidence_digest,
        "object_ids": sorted(target.object_id for target in contract.targets),
        "post_state_digest": post_state_digest,
        "receipt_digest": receipt_digest,
        "relationship_keys": sorted(relation.key for relation in contract.relations),
        "source_entry_keys": contract.audit_source_entry_keys(),
        "summary": _result_summary(evidence, audit_delta=1),
    }


def _result_summary(evidence: Mapping[str, Any], *, audit_delta: int) -> dict[str, int]:
    return {
        "objects_changed": len(evidence["objects"]["changed_ids"]),
        "relationships_changed": len(evidence["relationships"]["changed_keys"]),
        "comments_changed": evidence["comments"]["delta"],
        "audits_written": audit_delta,
    }


def _replay_result(details: Mapping[str, Any]) -> dict[str, Any]:
    summary = dict(details["summary"])
    summary["objects_changed"] = 0
    summary["relationships_changed"] = 0
    summary["audits_written"] = 0
    return {
        "schema_version": APPLY_SCHEMA_VERSION,
        "mode": "apply",
        "changed": False,
        "replayed": True,
        "classification_digest": details["classification_digest"],
        "target_snapshot_digest": details["target_snapshot_digest"],
        "plan_digest": details["plan_digest"],
        "source_bundle_digest": details["source_bundle_digest"],
        "backup_digest": details["backup_digest"],
        "backup_receipt_digest": details["receipt_digest"],
        "post_state_digest": details["post_state_digest"],
        "database_state_digest": details["database_state_digest"],
        "summary": summary,
        "evidence": {
            "objects": {"changed_ids": []},
            "relationships": {"changed_keys": []},
            "comments": {"delta": 0},
            "audits": {"delta": 0, "ids": []},
            "coverage": {
                "source_count": details["source_count"],
                "entry_count": len(details["source_entry_keys"]),
            },
            "owner_coverage": {"uncovered_ids": []},
            "integrity": {"relationship_diagnostics": 0, "postgresql": "ok"},
        },
    }


def _require_postgresql(database_url: str) -> None:
    try:
        url = make_url(database_url)
    except ArgumentError as exc:
        raise KnowledgeApplyError("postgresql_graph_required") from exc
    if url.drivername not in {"postgresql", "postgresql+psycopg2"} or not url.database:
        raise KnowledgeApplyError("postgresql_graph_required")


def _prepare_session(session: Session, *, read_only: bool = False) -> None:
    if read_only:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    else:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        session.execute(text("SET LOCAL synchronous_commit = on"))
    session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    session.execute(text("SET LOCAL DateStyle = 'ISO, YMD'"))


def _validate_digest(
    session: Session,
    expected: str,
    *,
    code: str,
    staged: bool = False,
    audit_id: int | None = None,
) -> None:
    if _database_digest(session, staged=staged, audit_id=audit_id) != expected:
        raise KnowledgeApplyError(code)


def _readback_digest(database_url: str, audit_id: int) -> str:
    engine = build_read_only_engine(database_url)
    try:
        with Session(engine) as session:
            _prepare_session(session, read_only=True)
            return _database_digest(session, audit_id=audit_id)
    finally:
        engine.dispose()


def _sync_protected_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fchmod(handle.fileno(), 0o400)
        os.fsync(handle.fileno())


def _create_protected_backup(
    *,
    session: Session,
    backup_path: Path,
    database_revision: str,
    manifest: KnowledgeManifest,
    target_snapshot: TargetSnapshot,
    plan: Mapping[str, Any],
) -> tuple[dict[str, Any], str]:
    receipt_path = backup_path.with_name(f"{backup_path.name}.receipt.json")
    if os.path.lexists(backup_path) or os.path.lexists(receipt_path):
        raise KnowledgeApplyError("backup_target_exists")
    if not backup_path.parent.is_dir():
        raise KnowledgeApplyError("backup_parent_invalid")
    parent_stat = backup_path.parent.stat()
    parent_mode = stat.S_IMODE(parent_stat.st_mode)
    if parent_stat.st_uid != os.geteuid() or parent_mode & 0o022:
        raise KnowledgeApplyError("backup_parent_unprotected")
    database_state_digest = _database_digest(session)
    if session.scalar(text("SELECT version_num FROM alembic_version")) != database_revision:
        raise KnowledgeApplyError("backup_source_drift")
    with tempfile.TemporaryDirectory(dir=backup_path.parent) as directory:
        temporary = Path(directory) / "backup"
        write_archive(session, temporary)
        _sync_protected_file(temporary)
        stage_archive(session, temporary)
        _validate_digest(session, database_state_digest, code="backup_source_drift", staged=True)
        _validate_digest(session, database_state_digest, code="database_drift_after_backup")
        receipt = {
            "schema_version": 1,
            "mode": "knowledge-apply-backup",
            "plan_digest": plan["plan_digest"],
            "classification_digest": plan["classification_digest"],
            "target_snapshot_digest": target_snapshot.snapshot_digest,
            "source_bundle_digest": manifest.source_snapshot.bundle_digest,
            "backup_file": backup_path.name,
            "backup_sha256": _file_digest(temporary),
            "database_state_digest": database_state_digest,
            "database_revision": database_revision,
        }
        receipt_bytes = canonical_json_bytes(receipt) + b"\n"
        temporary_receipt = Path(directory) / "receipt"
        temporary_receipt.write_bytes(receipt_bytes)
        _sync_protected_file(temporary_receipt)
        # Hard links publish complete files without ever clobbering another pair.
        os.link(temporary, backup_path)
        try:
            os.link(temporary_receipt, receipt_path)
        except Exception:
            backup_path.unlink()
            raise
        _fsync_restore_directory(backup_path.parent)
    return receipt, hashlib.sha256(receipt_bytes.rstrip(b"\n")).hexdigest()


def _load_receipt(path: Path, expected_digest: str) -> dict[str, Any]:
    _verify_protected_file(path)
    try:
        raw = path.read_bytes()
        payload = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise KnowledgeApplyError("invalid_backup_receipt") from exc
    actual = hashlib.sha256(raw.rstrip(b"\n")).hexdigest()
    if actual != expected_digest:
        raise KnowledgeApplyError("receipt_digest_mismatch")
    required = set(backup_receipt_json_schema()["required"])
    if not isinstance(payload, dict) or set(payload) != required:
        raise KnowledgeApplyError("invalid_backup_receipt")
    for key in (
        "plan_digest",
        "classification_digest",
        "target_snapshot_digest",
        "source_bundle_digest",
        "backup_sha256",
        "database_state_digest",
    ):
        _required_digest(payload.get(key), "invalid_backup_receipt")
    if payload.get("schema_version") != 1 or payload.get("mode") != "knowledge-apply-backup":
        raise KnowledgeApplyError("invalid_backup_receipt")
    backup_file = payload.get("backup_file")
    if not isinstance(backup_file, str) or Path(backup_file).name != backup_file:
        raise KnowledgeApplyError("invalid_backup_receipt")
    return payload


def _rollback_preflight(
    session: Session,
    *,
    principal_id: str,
    plan_digest: str,
    post_state_digest: str,
) -> tuple[int, dict[str, Any]]:
    principal = session.get(Principal, principal_id)
    if (
        principal is None
        or not principal.active
        or principal.catalog_role != CatalogRole.CATALOG_OWNER
    ):
        raise KnowledgeApplyError("authorization_failed")
    rows = list(
        session.scalars(
            select(AuditEvent).where(AuditEvent.action == _APPLY_ACTION).order_by(AuditEvent.id)
        )
    )
    matches = [
        row
        for row in rows
        if _validated_apply_audit(load_audit_details(row))["plan_digest"] == plan_digest
    ]
    if len(matches) != 1:
        raise KnowledgeApplyError("rollback_apply_evidence_missing")
    details = _validated_apply_audit(load_audit_details(matches[0]))
    if details.get("post_state_digest") != post_state_digest:
        raise KnowledgeApplyError("rollback_post_state_digest_mismatch")
    return matches[0].id, details


def _write_candidate_rollback_audit(
    session: Session,
    *,
    principal_id: str,
    receipt: Mapping[str, Any],
    receipt_digest: str,
    plan_digest: str,
    post_state_digest: str,
) -> tuple[int, str, dict[str, Any]]:
    details = {
        "backup_digest": receipt["backup_sha256"],
        "classification_digest": receipt["classification_digest"],
        "plan_digest": plan_digest,
        "post_state_digest": post_state_digest,
        "receipt_digest": receipt_digest,
        "restored_database_state_digest": receipt["database_state_digest"],
        "source_bundle_digest": receipt["source_bundle_digest"],
        "target_snapshot_digest": receipt["target_snapshot_digest"],
        "database_state_digest": "0" * 64,
    }
    _validated_rollback_audit(details)
    connection = session.connection()
    actor = _principal_login(session, principal_id)
    audit_id = _insert_candidate_rollback_audit(connection, actor, details)
    restored_digest = _database_digest(session, audit_id=audit_id)
    details["database_state_digest"] = restored_digest
    _validated_rollback_audit(details)
    _update_candidate_rollback_audit(connection, audit_id, details)
    return audit_id, restored_digest, details


def _insert_candidate_rollback_audit(
    connection: Connection,
    actor: str,
    details: Mapping[str, Any],
) -> int:
    return connection.execute(
        text(
            "INSERT INTO audit_events "
            "(object_id, action, actor, summary, details_json, created_at) "
            "VALUES (NULL, :action, :actor, :action, :details, :created) RETURNING id"
        ),
        {
            "action": _ROLLBACK_ACTION,
            "actor": actor,
            "details": _rollback_audit_json(details),
            "created": datetime.now(UTC).replace(tzinfo=None),
        },
    ).scalar_one()


def _update_candidate_rollback_audit(
    connection: Connection,
    audit_id: int,
    details: Mapping[str, Any],
) -> None:
    connection.execute(
        text("UPDATE audit_events SET details_json=:details WHERE id=:id"),
        {"details": _rollback_audit_json(details), "id": audit_id},
    )


def _rollback_audit_json(details: Mapping[str, Any]) -> str:
    return json.dumps(
        {"event": _ROLLBACK_ACTION, "version": 1, **dict(details)},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _fsync_restore_directory(directory: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    file_descriptor = os.open(directory, flags)
    try:
        os.fsync(file_descriptor)
    finally:
        os.close(file_descriptor)


def _readback_restored_database(
    database_url: str,
    *,
    expected_database_state_digest: str,
    expected_audit_id: int,
    expected_audit_details: Mapping[str, Any],
) -> None:
    engine = build_read_only_engine(database_url)
    try:
        with Session(engine) as session:
            _prepare_session(session, read_only=True)
            check_layout(session)
            _validate_digest(
                session,
                expected_database_state_digest,
                code="rollback_evidence_drift",
                audit_id=expected_audit_id,
            )
            row = session.execute(
                select(AuditEvent.details_json).where(
                    AuditEvent.id == expected_audit_id, AuditEvent.action == _ROLLBACK_ACTION
                )
            ).one_or_none()
    finally:
        engine.dispose()
    if row is None:
        raise KnowledgeApplyError("rollback_audit_missing")
    try:
        details = json.loads(row[0])
    except (TypeError, json.JSONDecodeError) as exc:
        raise KnowledgeApplyError("invalid_rollback_audit") from exc
    expected = {
        "event": _ROLLBACK_ACTION,
        "version": 1,
        **dict(expected_audit_details),
    }
    if details != expected:
        raise KnowledgeApplyError("invalid_rollback_audit")
    _validated_rollback_audit(details)


def _verify_protected_file(path: Path) -> None:
    try:
        info = path.lstat()
    except OSError as exc:
        raise KnowledgeApplyError("protected_file_missing") from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o400
        or info.st_uid != os.geteuid()
    ):
        raise KnowledgeApplyError("protected_file_invalid")


def _validated_apply_audit(details: Mapping[str, Any]) -> dict[str, Any]:
    digest_fields = (
        "backup_digest",
        "classification_digest",
        "database_state_digest",
        "evidence_digest",
        "plan_digest",
        "post_state_digest",
        "receipt_digest",
        "source_bundle_digest",
        "target_snapshot_digest",
    )
    try:
        for field in digest_fields:
            _required_digest(details.get(field), "invalid_apply_audit")
        source_entry_keys = details["source_entry_keys"]
        object_ids = details["object_ids"]
        relationship_keys = details["relationship_keys"]
        summary = details["summary"]
        source_count = details["source_count"]
    except (KeyError, TypeError) as exc:
        raise KnowledgeApplyError("invalid_apply_audit") from exc
    if (
        not isinstance(source_entry_keys, list)
        or len(source_entry_keys) > _MAX_SOURCE_ENTRIES
        or not all(isinstance(value, str) for value in source_entry_keys)
        or len(set(source_entry_keys)) != len(source_entry_keys)
        or not isinstance(object_ids, list)
        or len(object_ids) > _MAX_TARGETS
        or not all(isinstance(value, str) for value in object_ids)
        or not isinstance(relationship_keys, list)
        or len(relationship_keys) > _MAX_RELATIONSHIPS
        or not all(_valid_relationship_audit_key(value) for value in relationship_keys)
        or not isinstance(summary, Mapping)
        or not {"objects_changed", "relationships_changed"} <= summary.keys()
        or any(type(count) is not int for count in summary.values())
        or isinstance(source_count, bool)
        or not isinstance(source_count, int)
        or source_count < 1
    ):
        raise KnowledgeApplyError("invalid_apply_audit")
    return dict(details)


def _valid_relationship_audit_key(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    from_ref, separator, remainder = value.partition("|")
    relation_type, separator_two, remainder = remainder.partition("|")
    to_ref, separator_three, metadata_digest = remainder.partition("|")
    return bool(
        separator
        and separator_two
        and separator_three
        and from_ref
        and relation_type
        and to_ref
        and len(metadata_digest) == 64
        and not set(metadata_digest) - _HEX64
    )


def _validated_rollback_audit(details: Mapping[str, Any]) -> dict[str, Any]:
    digest_fields = {
        "backup_digest",
        "classification_digest",
        "database_state_digest",
        "plan_digest",
        "post_state_digest",
        "receipt_digest",
        "restored_database_state_digest",
        "source_bundle_digest",
        "target_snapshot_digest",
    }
    keys = set(details)
    if keys == digest_fields | {"event", "version"}:
        if details.get("event") != _ROLLBACK_ACTION or details.get("version") != 1:
            raise KnowledgeApplyError("invalid_rollback_audit")
    elif keys != digest_fields:
        raise KnowledgeApplyError("invalid_rollback_audit")
    for field in digest_fields:
        _required_digest(details.get(field), "invalid_rollback_audit")
    return dict(details)


def _replace_audit_details(row: AuditEvent, details: Mapping[str, Any]) -> None:
    row.details_json = json.dumps(
        {"event": row.action, "version": 1, **dict(details)},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _file_digest(path: Path) -> str:
    with path.open("rb") as file_handle:
        return hashlib.file_digest(file_handle, "sha256").hexdigest()


def _principal_login(session: Session, principal_id: str) -> str:
    row = session.get(Principal, principal_id)
    if row is None:
        raise KnowledgeApplyError("authorization_failed")
    return str(row.login)


def _required_digest(value: Any, code: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or set(value) - _HEX64:
        raise KnowledgeApplyError(code)
    return value


def _digest_schema() -> dict[str, Any]:
    return {"pattern": "^[0-9a-f]{64}$", "type": "string"}


def _closed_result_schema(title: str, modes: tuple[str, ...]) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "schema_version": {"const": 1, "type": "integer"},
        "mode": {"enum": list(modes), "type": "string"},
        "changed": {"type": "boolean"},
        "replayed": {"type": "boolean"},
        "classification_digest": _digest_schema(),
        "target_snapshot_digest": _digest_schema(),
        "plan_digest": _digest_schema(),
        "source_bundle_digest": _digest_schema(),
        "backup_digest": _digest_schema(),
        "backup_receipt_digest": _digest_schema(),
        "post_state_digest": _digest_schema(),
        "database_state_digest": _digest_schema(),
        "summary": {"type": "object"},
        "evidence": {"type": "object"},
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
        "title": title,
        "type": "object",
    }
