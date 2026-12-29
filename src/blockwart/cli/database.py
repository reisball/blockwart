from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from typing import Never

from sqlalchemy.orm import Session

from blockwart.config import get_settings
from blockwart.db.migrations import (
    OfflineMigrationRequired,
    build_alembic_config,
    check_database_revision,
    prepare_import_target,
    upgrade_database,
)
from blockwart.db.session import (
    build_engine,
    build_read_only_engine,
    read_only_transaction,
    transaction,
)
from blockwart.services.catalog import relationship_diagnostics
from blockwart.services.decision_migration import (
    apply_decision_migration_plan,
    build_decision_migration_plan,
    load_decision_migration_mapping,
)
from blockwart.services.interface_migration import (
    apply_interface_migration_plan,
    build_interface_migration_plan,
)
from blockwart.services.legacy_owner_adoption import (
    AdoptedObject,
    LegacyOwnerAdoptionError,
    apply_legacy_owner_adoption,
    preview_legacy_owner_adoption,
    validate_adoption_request,
)
from blockwart.services.monitoring import (
    build_monitoring_plan,
    monitoring_plan_entry_payload,
    monitoring_settings,
    run_due_service_checks,
)
from blockwart.services.network_classification import (
    NetworkClassificationError,
    build_network_classification_plan,
    classification_entry_payload,
    load_network_classification_evidence,
)
from blockwart.services.ownership import OwnerlessObjectReport, find_ownerless_objects
from blockwart.services.placement_migration import (
    apply_placement_migration_plan,
    build_placement_migration_plan,
)
from blockwart.services.project_migration import (
    apply_project_migration_plan,
    build_project_migration_plan,
    load_project_migration_mapping,
)
from blockwart.services.runbook_migration import (
    apply_runbook_migration_plan,
    build_runbook_migration_plan,
    load_runbook_migration_mapping,
)


class _DatabaseParser(argparse.ArgumentParser):
    redact_errors = False

    def error(self, message: str) -> Never:
        # argparse otherwise repeats unrecognized options, including pasted URLs.
        if self.redact_errors:
            message = "Offline migration accepts only --apply; set URLs in the environment."
        super().error(message)


def build_parser() -> _DatabaseParser:
    parser = _DatabaseParser(
        prog="blockwart-db",
        description="Manage and verify the Blockwart database schema.",
        epilog=(
            "prepare-legacy [--apply]: verify 0030-0033 and upgrade a separate same-backend "
            "working restore to 0034 using the three migration URLs below. "
            "prepare-import: initialize an empty PostgreSQL target for SQLite import using "
            "BLOCKWART_MIGRATION_TARGET_URL only. "
            "migrate-graph [--apply]: offline migration to PostgreSQL. Requires "
            "BLOCKWART_MIGRATION_SOURCE_URL, BLOCKWART_MIGRATION_BACKUP_URL and "
            "BLOCKWART_MIGRATION_TARGET_URL in the environment. No --database-url "
            "or local config fallback."
        ),
    )
    parser.add_argument(
        "--database-url",
        help="SQLAlchemy database URL. Defaults to BLOCKWART_DATABASE_URL or local config.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply a data-normalization plan or graph migration. Default is a read-only dry run.",
    )
    parser.add_argument(
        "--mapping",
        help="Reviewed YAML mapping for the networks, decisions, projects, or runbooks action.",
    )
    parser.add_argument(
        "--owner-login",
        help=(
            "adopt-owners: explicit existing active principal login that receives "
            "Owner/self on every ownerless object. Never inferred."
        ),
    )
    parser.add_argument(
        "--reason",
        help="adopt-owners: required audit reason, one printable line.",
    )
    parser.add_argument(
        "--request-id",
        help="adopt-owners: optional correlation ID recorded in the audit evidence.",
    )
    parser.add_argument(
        "--expect-plan-digest",
        help="adopt-owners --apply: the plan_digest printed by the reviewed preview.",
    )
    parser.add_argument(
        "action",
        choices=(
            "upgrade",
            "prepare-legacy",
            "prepare-import",
            "migrate-graph",
            "check",
            "integrity",
            "owners",
            "adopt-owners",
            "interfaces",
            "placements",
            "monitoring",
            "networks",
            "decisions",
            "projects",
            "runbooks",
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    parser.redact_errors = "migrate-graph" in argv or "prepare-legacy" in argv
    args = parser.parse_args(argv)

    try:
        if args.action in ("migrate-graph", "prepare-legacy"):
            # Never accept global options or argparse abbreviations such as --app.
            if any(arg not in (args.action, "--apply") for arg in argv):
                prefix = args.action.replace("-", "_")
                print(f"database_{prefix}_error=invalid_arguments", file=sys.stderr)
                return 1
            return _offline_migration(args.action, apply=args.apply)
        if args.action == "prepare-import":
            if list(argv) != ["prepare-import"]:
                print("database_prepare_import_error=invalid_arguments", file=sys.stderr)
                return 1
            revision = prepare_import_target(os.environ.get("BLOCKWART_MIGRATION_TARGET_URL", ""))
        elif args.action == "upgrade":
            revision = upgrade_database(args.database_url)
        elif args.action == "integrity":
            revision = check_database_revision(args.database_url, read_only=True)
            diagnostics = _relationship_diagnostics(args.database_url)
            if diagnostics:
                for diagnostic in diagnostics:
                    print(
                        "relationship_integrity_error "
                        f"code={diagnostic.code} location={diagnostic.location}",
                        file=sys.stderr,
                    )
                return 1
            # Legacy ownerless objects are reported, not failed: an upgraded
            # catalog may contain them, and they are repaired only through the
            # audited adoption command, never by this check.
            for report in _ownerless_report(args.database_url):
                print(
                    "owner_integrity_warning code=access_owner_missing "
                    f"ref={report.ref} placement={report.placement} "
                    f"adoption_possible={int(report.adoption_possible)}",
                    file=sys.stderr,
                )
        elif args.action == "owners":
            if args.apply:
                print("owner_report_error=apply_not_available", file=sys.stderr)
                return 1
            revision = check_database_revision(args.database_url, read_only=True)
            reports = _ownerless_report(args.database_url)
            for report in reports:
                print(
                    "ownerless_object "
                    + json.dumps(
                        _ownerless_payload(report),
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
            adoptable = sum(1 for report in reports if report.adoption_possible)
            result = "database_owners_attention" if reports else "database_owners_ok"
            print(
                f"{result} revision={revision} mode=dry-run "
                f"ownerless={len(reports)} adoptable={adoptable}"
            )
            return 1 if reports else 0
        elif args.action == "adopt-owners":
            return _adopt_owners(args)
        elif args.action == "interfaces":
            revision = check_database_revision(args.database_url, read_only=not args.apply)
            plan = _interface_plan(args.database_url, apply=args.apply)
            for diagnostic in plan.diagnostics:
                print(
                    "interface_diagnostic "
                    f"code={diagnostic.code} location={diagnostic.location}"
                )
            mode = "apply" if args.apply else "dry-run"
            blocked = plan.blocked_objects
            result = "database_interfaces_attention" if blocked else "database_interfaces_ok"
            print(
                f"{result} revision={revision} mode={mode} "
                f"scanned={plan.scanned_objects} changed={plan.changed_objects} "
                f"diagnostics={len(plan.diagnostics)}"
                + (f" blocked={blocked}" if blocked else "")
            )
            return 1 if blocked else 0
        elif args.action == "placements":
            revision = check_database_revision(args.database_url, read_only=not args.apply)
            plan = _placement_plan(args.database_url, apply=args.apply)
            for diagnostic in plan.diagnostics:
                print(
                    "placement_diagnostic "
                    f"code={diagnostic.code} location={diagnostic.location}",
                    file=sys.stderr,
                )
            for object_ref in plan.unassigned_refs:
                print(f"placement_unassigned ref={object_ref}")
            for change in plan.changes:
                print(
                    "placement_change "
                    f"ref={change.kind}:{change.object_id} action={change.action}"
                )
            mode = "apply" if args.apply else "dry-run"
            result = (
                "database_placements_error"
                if plan.diagnostics
                else "database_placements_ok"
            )
            print(
                f"{result} "
                f"revision={revision} mode={mode} "
                f"scanned={plan.scanned_assets} changed={plan.changed_objects} "
                f"assigned={len(plan.assigned_refs)} "
                f"unassigned={len(plan.unassigned_refs)} "
                f"diagnostics={len(plan.diagnostics)}"
            )
            return 1 if plan.diagnostics else 0
        elif args.action == "monitoring":
            revision = check_database_revision(
                args.database_url,
                read_only=not args.apply,
            )
            plan, run = _monitoring_plan(args.database_url, apply=args.apply)
            for entry in plan.entries:
                print(
                    "monitoring_service "
                    + json.dumps(
                        monitoring_plan_entry_payload(entry),
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
            mode = "apply" if args.apply else "dry-run"
            skipped = run.skipped_reason if run is not None else None
            if skipped is not None:
                print(f"monitoring_run_skipped reason={skipped}", file=sys.stderr)
            print(
                "database_monitoring_ok "
                f"revision={revision} mode={mode} "
                f"scanned={plan.scanned_services} enabled={plan.enabled_services} "
                f"diagnostics={plan.diagnostics} "
                f"poller={'enabled' if plan.poller_enabled else 'disabled'} "
                f"allowlist={'configured' if plan.allowlist_configured else 'empty'} "
                f"claimed={run.claimed if run is not None else 0} "
                f"completed={run.completed if run is not None else 0}"
            )
            return 0
        elif args.action == "networks":
            if args.apply:
                print(
                    "network_classification_error=apply_not_available",
                    file=sys.stderr,
                )
                return 1
            revision = check_database_revision(args.database_url, read_only=True)
            plan = _network_plan(args.database_url, mapping_path=args.mapping)
            for diagnostic in plan.diagnostics:
                print(
                    "network_classification_diagnostic "
                    + json.dumps(
                        {"code": diagnostic},
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    file=sys.stderr,
                )
            for entry in plan.entries:
                print(
                    "network_classification "
                    + json.dumps(
                        classification_entry_payload(entry),
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
            failed = bool(plan.diagnostics or plan.blocked_networks)
            result = (
                "database_networks_error" if failed else "database_networks_ok"
            )
            print(
                f"{result} revision={revision} mode=dry-run "
                f"scanned={plan.scanned_networks} changed={plan.changed_networks} "
                f"blocked={plan.blocked_networks} diagnostics={len(plan.diagnostics)}"
            )
            return 1 if failed else 0
        elif args.action == "decisions":
            revision = check_database_revision(args.database_url, read_only=not args.apply)
            plan = _decision_plan(
                args.database_url,
                mapping_path=args.mapping,
                apply=args.apply,
            )
            for diagnostic in plan.diagnostics:
                print(
                    "decision_migration_diagnostic "
                    f"code={diagnostic.code} object_id={diagnostic.object_id}",
                    file=sys.stderr,
                )
            mode = "apply" if args.apply else "dry-run"
            failed = bool(plan.diagnostics)
            result = "database_decisions_error" if failed else "database_decisions_ok"
            print(
                f"{result} revision={revision} mode={mode} "
                f"scanned={plan.scanned_decisions} canonical={plan.canonical_decisions} "
                f"changed={len(plan.changes)} blocked={plan.blocked_decisions} "
                f"diagnostics={len(plan.diagnostics)}"
            )
            return 1 if failed else 0
        elif args.action == "projects":
            revision = check_database_revision(args.database_url, read_only=not args.apply)
            plan = _project_plan(
                args.database_url,
                mapping_path=args.mapping,
                apply=args.apply,
            )
            for diagnostic in plan.diagnostics:
                print(
                    "project_migration_diagnostic "
                    f"code={diagnostic.code} object_id={diagnostic.object_id}",
                    file=sys.stderr,
                )
            mode = "apply" if args.apply else "dry-run"
            failed = bool(plan.diagnostics)
            result = "database_projects_error" if failed else "database_projects_ok"
            print(
                f"{result} revision={revision} mode={mode} "
                f"scanned={plan.scanned_projects} canonical={plan.canonical_projects} "
                f"changed={len(plan.changes)} blocked={plan.blocked_projects} "
                f"diagnostics={len(plan.diagnostics)}"
            )
            return 1 if failed else 0
        elif args.action == "runbooks":
            revision = check_database_revision(args.database_url, read_only=not args.apply)
            plan = _runbook_plan(
                args.database_url,
                mapping_path=args.mapping,
                apply=args.apply,
            )
            for diagnostic in plan.diagnostics:
                print(
                    "runbook_migration_diagnostic "
                    f"code={diagnostic.code} object_id={diagnostic.object_id}",
                    file=sys.stderr,
                )
            mode = "apply" if args.apply else "dry-run"
            failed = bool(plan.diagnostics)
            result = "database_runbooks_error" if failed else "database_runbooks_ok"
            print(
                f"{result} revision={revision} mode={mode} "
                f"plan_digest={plan.plan_digest} "
                f"scanned={plan.scanned_runbooks} canonical={plan.canonical_runbooks} "
                f"changed={len(plan.changes)} blocked={plan.blocked_runbooks} "
                f"diagnostics={len(plan.diagnostics)}"
            )
            return 1 if failed else 0
        else:
            revision = check_database_revision(args.database_url, read_only=True)
    except OfflineMigrationRequired:
        print("database_error=use_migrate_graph_with_verified_backup", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 - CLI boundary must redact database details
        print(f"database_{args.action.replace('-', '_')}_error=failed", file=sys.stderr)
        return 1

    suffix = " diagnostics=0" if args.action == "integrity" else ""
    print(f"database_{args.action}_ok revision={revision}{suffix}")
    return 0


def _offline_migration(action: str, *, apply: bool) -> int:
    prefix = f"database_{action.replace('-', '_')}_error"
    source = os.environ.get("BLOCKWART_MIGRATION_SOURCE_URL", "")
    backup = os.environ.get("BLOCKWART_MIGRATION_BACKUP_URL", "")
    target = os.environ.get("BLOCKWART_MIGRATION_TARGET_URL", "")
    if not all(url.strip() for url in (source, backup, target)):
        print(f"{prefix}=missing_urls", file=sys.stderr)
        return 1

    from blockwart.db.graph_migration import MigrationError, migrate_graph

    operation = migrate_graph
    fields = ("status", "source", "counts")
    if action == "prepare-legacy":
        from blockwart.db.legacy_upgrade import prepare_legacy

        operation = prepare_legacy
        fields += ("from_revision", "to_revision")

    try:
        result = operation(source, backup, target, apply=apply)
    except MigrationError as exc:
        tables = f" tables={','.join(exc.tables)}" if exc.tables else ""
        diagnostic = f"{prefix}={exc.code}{tables}"
        if exc.code == "invalid_source" and exc.stage:
            diagnostic += f" stage={exc.stage}"
            if exc.object_id and exc.field:
                diagnostic += f" object_id={exc.object_id} field={exc.field}"
        print(diagnostic, file=sys.stderr)
        return 1
    print(_compact_json({key: result[key] for key in fields}))
    return 0


def _relationship_diagnostics(database_url: str | None):
    config = build_alembic_config(database_url)
    engine = build_read_only_engine(str(config.attributes["database_url"]))
    try:
        with Session(engine) as session:
            return relationship_diagnostics(session)
    finally:
        engine.dispose()


def _ownerless_report(database_url: str | None) -> tuple[OwnerlessObjectReport, ...]:
    """Read-only legacy ownership report; it never guesses or assigns an owner."""
    config = build_alembic_config(database_url)
    engine = build_read_only_engine(str(config.attributes["database_url"]))
    try:
        with Session(engine) as session:
            return find_ownerless_objects(session)
    finally:
        engine.dispose()


def _ownerless_payload(report: OwnerlessObjectReport) -> dict[str, object]:
    return {
        "ref": report.ref,
        "object_id": report.object_id,
        "kind": report.kind,
        "label": report.label,
        "revision": report.revision,
        "etag": f'"rev-{report.revision}"',
        "placement": report.placement,
        "direct_active_owner_grants": report.direct_active_owner_grants,
        "inherited_active_owner_grants": report.inherited_active_owner_grants,
        "inactive_direct_owner_grants": report.inactive_direct_owner_grants,
        "provenance": {
            "source_type": report.provenance_source_type,
            "source_ref": report.provenance_source_ref,
        },
        "adoption_possible": report.adoption_possible,
        "adoption_blocker": report.adoption_blocker,
    }


def _adopt_owners(args: argparse.Namespace) -> int:
    """Preview or apply the protected pre-start legacy Owner adoption."""
    try:
        request = validate_adoption_request(
            owner_login=args.owner_login,
            reason=args.reason,
            request_id=args.request_id,
            expected_plan_digest=args.expect_plan_digest,
            apply=args.apply,
        )
        revision = check_database_revision(args.database_url, read_only=not args.apply)
        config = build_alembic_config(args.database_url)
        resolved_url = str(config.attributes["database_url"])
        engine = (
            build_engine(resolved_url)
            if args.apply
            else build_read_only_engine(resolved_url)
        )
        adopted: tuple[AdoptedObject, ...] = ()
        request_id = None
        try:
            with Session(engine) as session:
                if args.apply:
                    with transaction(session):
                        result = apply_legacy_owner_adoption(session, request)
                    plan, adopted, request_id = (
                        result.plan,
                        result.adopted,
                        result.request_id,
                    )
                else:
                    with read_only_transaction(session):
                        plan = preview_legacy_owner_adoption(session, request)
        finally:
            engine.dispose()
    except LegacyOwnerAdoptionError as exc:
        print(f"database_adopt_owners_error={exc.code}", file=sys.stderr)
        return 1

    if args.apply:
        for item in adopted:
            print(
                "owner_adopted "
                + _compact_json(
                    {
                        "ref": item.ref,
                        "object_id": item.object_id,
                        "kind": item.kind,
                        "grant_id": item.grant_id,
                        "old_revision": item.old_revision,
                        "new_revision": item.new_revision,
                    }
                )
            )
    else:
        for candidate in plan.candidates:
            print(
                "owner_adoption_candidate "
                + _compact_json(
                    {
                        "ref": candidate.ref,
                        "object_id": candidate.object_id,
                        "kind": candidate.kind,
                        "revision": candidate.revision,
                    }
                )
            )
    print(
        f"database_adopt_owners_ok revision={revision} "
        f"mode={'apply' if args.apply else 'dry-run'} "
        f"target_principal_id={plan.target_principal_id} "
        f"ownerless={len(plan.candidates)} adopted={len(adopted)} "
        f"remaining={0 if args.apply else len(plan.candidates)} "
        f"by_kind={_compact_json(plan.counts_by_kind)} "
        f"plan_digest={plan.plan_digest} request_id={request_id or 'none'}"
    )
    return 0


def _compact_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _interface_plan(database_url: str | None, *, apply: bool):
    config = build_alembic_config(database_url)
    engine_builder = build_engine if apply else build_read_only_engine
    engine = engine_builder(str(config.attributes["database_url"]))
    try:
        with Session(engine) as session:
            plan = build_interface_migration_plan(session)
            if apply:
                with transaction(session):
                    apply_interface_migration_plan(session, plan)
            return plan
    finally:
        engine.dispose()


def _placement_plan(database_url: str | None, *, apply: bool):
    config = build_alembic_config(database_url)
    engine_builder = build_engine if apply else build_read_only_engine
    engine = engine_builder(str(config.attributes["database_url"]))
    try:
        with Session(engine) as session:
            plan = build_placement_migration_plan(session)
            if apply and not plan.diagnostics:
                with transaction(session):
                    apply_placement_migration_plan(session, plan)
            return plan
    finally:
        engine.dispose()


def _monitoring_plan(database_url: str | None, *, apply: bool):
    """Build the write-free monitoring plan and optionally run one due pass."""

    config = build_alembic_config(database_url)
    resolved_url = str(config.attributes["database_url"])
    engine = (
        build_engine(resolved_url) if apply else build_read_only_engine(resolved_url)
    )
    try:
        settings = monitoring_settings(get_settings())
        with Session(engine) as session:
            run = (
                run_due_service_checks(session, settings=settings) if apply else None
            )
            plan = build_monitoring_plan(session, settings=settings)
            return plan, run
    finally:
        engine.dispose()


def _network_plan(database_url: str | None, *, mapping_path: str | None):
    config = build_alembic_config(database_url)
    engine = build_read_only_engine(str(config.attributes["database_url"]))
    try:
        evidence = (
            load_network_classification_evidence(mapping_path)
            if mapping_path is not None
            else {}
        )
        with Session(engine) as session:
            return build_network_classification_plan(session, evidence)
    except NetworkClassificationError:
        raise
    finally:
        engine.dispose()


def _decision_plan(
    database_url: str | None,
    *,
    mapping_path: str | None,
    apply: bool,
):
    config = build_alembic_config(database_url)
    engine_builder = build_engine if apply else build_read_only_engine
    engine = engine_builder(str(config.attributes["database_url"]))
    try:
        mapping = (
            load_decision_migration_mapping(mapping_path)
            if mapping_path is not None
            else {}
        )
        with Session(engine) as session:
            plan = build_decision_migration_plan(session, mapping)
            if apply and not plan.diagnostics:
                with transaction(session):
                    apply_decision_migration_plan(session, plan)
            return plan
    finally:
        engine.dispose()


def _project_plan(
    database_url: str | None,
    *,
    mapping_path: str | None,
    apply: bool,
):
    config = build_alembic_config(database_url)
    engine_builder = build_engine if apply else build_read_only_engine
    engine = engine_builder(str(config.attributes["database_url"]))
    try:
        mapping = (
            load_project_migration_mapping(mapping_path)
            if mapping_path is not None
            else {}
        )
        with Session(engine) as session:
            plan = build_project_migration_plan(session, mapping)
            if apply and not plan.diagnostics:
                with transaction(session):
                    apply_project_migration_plan(session, plan)
            return plan
    finally:
        engine.dispose()


def _runbook_plan(
    database_url: str | None,
    *,
    mapping_path: str | None,
    apply: bool,
):
    config = build_alembic_config(database_url)
    engine_builder = build_engine if apply else build_read_only_engine
    engine = engine_builder(str(config.attributes["database_url"]))
    try:
        mapping = (
            load_runbook_migration_mapping(mapping_path)
            if mapping_path is not None
            else {}
        )
        with Session(engine) as session:
            plan = build_runbook_migration_plan(session, mapping)
            if apply and not plan.diagnostics:
                with transaction(session):
                    apply_runbook_migration_plan(session, plan)
            return plan
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
