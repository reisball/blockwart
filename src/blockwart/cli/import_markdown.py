from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from blockwart.db.migrations import DatabaseMigrationError, upgrade_database
from blockwart.db.session import DatabaseTransactionError, build_engine, transaction
from blockwart.domain.source_coverage import resolve_coverage, summarize_coverage
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Relationship
from blockwart.services.markdown_import import (
    MarkdownImportNetworkError,
    MarkdownPlacementError,
    MarkdownTableError,
    build_tools_import_plan,
    import_tools_markdown,
    workspace_import_object_ids,
)
from blockwart.services.network_classification import (
    NetworkClassificationError,
    load_network_classification_evidence,
)
from blockwart.services.ownership import InitialOwnerError, resolve_owner_login
from blockwart.services.source_coverage import (
    load_current_snapshot,
    record_source_snapshot,
    resolve_snapshot_coverage,
)

DEFAULT_TOOLS_PATH = Path("TOOLS.md")
DEFAULT_REFERENCES_ROOT = Path(".")
DEFAULT_SOURCE_URI = "workspace://TOOLS.md"
REPLACEMENT_WARNING = (
    "With --apply, delete all prior catalog objects, relationships, object grants, "
    "and audit events before importing."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blockwart-import-markdown",
        allow_abbrev=False,
        description="Import workspace Markdown infrastructure docs into Blockwart.",
    )
    parser.add_argument(
        "--database-url",
        help="SQLAlchemy database URL. Defaults to BLOCKWART_DATABASE_URL or local config.",
    )
    parser.add_argument(
        "--tools",
        default=str(DEFAULT_TOOLS_PATH),
        help=f"TOOLS.md path. Default: {DEFAULT_TOOLS_PATH}",
    )
    parser.add_argument(
        "--references-root",
        default=str(DEFAULT_REFERENCES_ROOT),
        help=f"Base directory for references/*.md links. Default: {DEFAULT_REFERENCES_ROOT}",
    )
    parser.add_argument(
        "--source-uri",
        default=DEFAULT_SOURCE_URI,
        help=(
            "Stable sanitized URI recorded for TOOLS entries; never source content. "
            f"Default: {DEFAULT_SOURCE_URI}"
        ),
    )
    parser.add_argument(
        "--create-schema",
        action="store_true",
        help="Upgrade the database schema to the current Alembic revision before importing.",
    )
    parser.add_argument(
        "--network-mapping",
        type=Path,
        help=(
            "Reviewed Network category evidence YAML. Required when TOOLS.md "
            "contains Network rows without an explicit category."
        ),
    )
    placement = parser.add_mutually_exclusive_group()
    placement.add_argument(
        "--pilot",
        action="store_true",
        help="Use legacy pilot IDs and place generated runtimes under host:fabrik if present.",
    )
    placement.add_argument(
        "--hosts",
        action="append",
        nargs=2,
        default=[],
        metavar=("PARENT", "CHILD"),
        help="Explicit hosts pair from the plan, e.g. host:box system:ct-123. Repeat per child.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write parsed objects to the database. Without this, only prints a dry-run summary.",
    )
    parser.add_argument(
        "--record-coverage",
        action="store_true",
        help=(
            "Persist the dry-run's sanitized source snapshot only. This never creates, "
            "updates, or deletes catalog objects."
        ),
    )
    parser.add_argument(
        "--owner-login",
        help=(
            "Login of the existing active principal that receives a direct "
            "Owner/self grant on every object --apply creates. Required with "
            "--apply; an import never creates an ownerless object."
        ),
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help=REPLACEMENT_WARNING,
    )
    return parser


def _payload_error(exc: ValueError) -> int:
    if isinstance(exc, MarkdownPlacementError):
        print("markdown_import_error=invalid_placement", file=sys.stderr)
    elif isinstance(exc, MarkdownTableError):
        print(f"markdown_import_error=malformed_table_row {exc}", file=sys.stderr)
    else:
        print("markdown_import_error=invalid_payload", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.apply and args.record_coverage:
        print(
            "markdown_import_error=apply_and_record_coverage_are_separate",
            file=sys.stderr,
        )
        return 2

    if args.replace and args.record_coverage:
        print("markdown_import_error=replace_and_record_coverage_are_separate", file=sys.stderr)
        return 2

    placements = [(parent, child) for parent, child in args.hosts]
    tools_path = Path(args.tools)
    if not tools_path.exists():
        print(f"markdown_import_error=missing_tools path={tools_path}", file=sys.stderr)
        return 2

    try:
        network_evidence = (
            load_network_classification_evidence(args.network_mapping)
            if args.network_mapping is not None
            else {}
        )
        plan = build_tools_import_plan(
            tools_path,
            references_root=Path(args.references_root),
            pilot=args.pilot,
            placements=placements,
            network_evidence=network_evidence,
            source_uri=args.source_uri,
        )
    except MarkdownImportNetworkError as exc:
        for diagnostic in exc.diagnostics:
            print(
                f"markdown_import_network_diagnostic code={diagnostic}",
                file=sys.stderr,
            )
        print("markdown_import_error=network_classification_failed", file=sys.stderr)
        return 1
    except NetworkClassificationError:
        print("markdown_import_error=invalid_network_mapping", file=sys.stderr)
        return 1
    except ValueError as exc:
        return _payload_error(exc)
    if args.replace and not plan.object_count:
        print("markdown_import_error=empty_replacement", file=sys.stderr)
        return 1
    if args.create_schema and (args.apply or args.record_coverage):
        try:
            upgrade_database(args.database_url)
        except DatabaseMigrationError:
            print("markdown_import_error=database_migration_failed", file=sys.stderr)
            return 1
    coverage_details = resolve_coverage(plan.coverage_snapshot, {})
    if args.record_coverage:
        engine = build_engine(args.database_url)
        session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        try:
            with session_factory() as session:
                with transaction(session):
                    plan = build_tools_import_plan(
                        tools_path,
                        references_root=Path(args.references_root),
                        pilot=args.pilot,
                        placements=placements,
                        network_evidence=network_evidence,
                        source_uri=args.source_uri,
                        observed_at=plan.coverage_snapshot.collected_at,
                        previous_snapshot=load_current_snapshot(session),
                        mapped_object_ids=workspace_import_object_ids(session, tools_path),
                    )
                    snapshot_info = record_source_snapshot(
                        session,
                        plan.coverage_snapshot,
                    )
                    coverage_details = resolve_snapshot_coverage(
                        session,
                        plan.coverage_snapshot,
                    )
        except DatabaseTransactionError:
            print("markdown_import_error=database_transaction_failed", file=sys.stderr)
            return 1
        except ValueError as exc:
            return _payload_error(exc)
        finally:
            engine.dispose()

    coverage_summary = summarize_coverage(coverage_details)
    print(
        "markdown_import_plan "
        f"source_rows={plan.source_rows} "
        f"objects={plan.object_count} "
        f"credential_references={plan.credential_reference_count} "
        f"mode={'pilot' if args.pilot else 'general'}"
    )
    if args.replace:
        print(f"markdown_import_replace_warning {REPLACEMENT_WARNING}")
    for obj in plan.payload["objects"]:
        if obj["kind"] == "host":
            print(f"markdown_import_host ref=host:{obj['id']}")
        elif "placement" in obj["data"]:
            print(f"markdown_import_placement unassigned={obj['kind']}:{obj['id']}")
    for edge in plan.payload["relationships"]:
        print(f"markdown_import_placement parent={edge['from_ref']} child={edge['to_ref']}")
    print(
        "source_coverage_snapshot "
        f"digest={plan.coverage_snapshot.digest} "
        f"entries={coverage_summary.total} "
        f"mappings={sum(len(item.mappings) for item in coverage_details)} "
        "states="
        + json.dumps(coverage_summary.by_state, separators=(",", ":"), sort_keys=True)
    )
    if args.record_coverage:
        print(
            "source_coverage_recorded "
            f"digest={snapshot_info.digest} "
            f"collected_at={snapshot_info.collected_at}"
        )

    if not args.apply:
        print("markdown_import_dry_run apply=false")
        return 0

    engine = build_engine(args.database_url)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        with session_factory() as session:
            with transaction(session):
                owner = resolve_owner_login(
                    session,
                    args.owner_login,
                    include_owner_coverage_locks=True,
                )
                previous_revisions: dict[str, int] = {}
                if args.replace:
                    previous_revisions = dict(
                        session.execute(
                            select(CatalogObject.id, CatalogObject.revision)
                        ).all()
                    )
                    session.query(AuditEvent).delete()
                    session.query(Relationship).delete()
                    session.query(ObjectGrant).delete()
                    session.query(CatalogObject).delete()
                result = import_tools_markdown(session, plan, owner_principal_id=owner.id)
                for object_id, previous_revision in previous_revisions.items():
                    row = session.get(CatalogObject, object_id)
                    if row is not None:
                        row.revision = max(row.revision, previous_revision + 1)
                object_count = session.query(CatalogObject).count()
                relationship_count = session.query(Relationship).count()
                unresolved = {
                    f"{obj['kind']}:{obj['id']}"
                    for obj in plan.payload["objects"]
                    if obj["kind"] in {"system", "service"}
                }
                unresolved.difference_update(
                    session.scalars(
                        select(Relationship.to_ref).where(Relationship.relation_type == "hosts")
                    )
                )
    except InitialOwnerError as exc:
        print(f"markdown_import_error={exc.code}", file=sys.stderr)
        return 2
    except DatabaseTransactionError:
        print("markdown_import_error=database_transaction_failed", file=sys.stderr)
        return 1
    except ValueError as exc:
        return _payload_error(exc)

    print(
        "markdown_import_applied "
        f"objects={result.objects_imported} "
        f"relationships={result.relationships_imported} "
        f"catalog_objects={object_count} "
        f"catalog_relationships={relationship_count} "
        f"unresolved_placements={len(unresolved)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
