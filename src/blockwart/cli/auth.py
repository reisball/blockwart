from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from blockwart.db.migrations import build_alembic_config, check_database_revision
from blockwart.db.session import build_engine, read_only_transaction, transaction
from blockwart.domain.auth import (
    CatalogRole,
    GrantScope,
    PlatformRole,
    PrincipalType,
    Role,
)
from blockwart.models import (
    CatalogObject,
    ObjectGrant,
    PasswordCredential,
    Principal,
)
from blockwart.services.access import (
    active_catalog_owner_ids,
    create_object_grant,
    ensure_complete_owner_coverage,
    grant_scope_object_ids,
    lock_principal_rows,
)
from blockwart.services.identity import (
    IdentityConflict,
    IdentityError,
    create_human_principal,
    create_service_account,
    deactivate_principal,
    issue_service_token,
    principal_by_login,
    record_security_event,
    revoke_service_token,
    rotate_service_token,
    set_human_password,
    utc_now,
)


class BootstrapAnchorsRequired(IdentityError):
    """The requested anchors must cover the populated catalog on every invocation."""


class BootstrapConflict(IdentityConflict):
    """Another initial identity appeared during bootstrap."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blockwart-auth",
        description="Manage Blockwart principals and credentials without exposing secrets.",
    )
    parser.add_argument(
        "--database-url",
        help="SQLAlchemy database URL. Defaults to BLOCKWART_DATABASE_URL or local config.",
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    bootstrap = subparsers.add_parser(
        "bootstrap-owner",
        help="Create the first human principal and object Owner grant atomically.",
    )
    _add_human_fields(bootstrap)
    bootstrap.add_argument(
        "--object-id",
        dest="object_ids",
        action="append",
        default=[],
        help=(
            "Owner anchor object ID; repeat for disconnected catalog components. "
            "May be omitted only with --catalog-owner on an empty catalog, which "
            "is then seeded with --owner-login."
        ),
    )
    bootstrap.add_argument(
        "--scope",
        choices=tuple(scope.value for scope in GrantScope),
        default=GrantScope.SUBTREE,
    )
    bootstrap.add_argument(
        "--catalog-owner",
        action="store_true",
        help=(
            "Also assign the global catalog-owner role in the same transaction. "
            "Without it the catalog stays inactive until a catalog owner is selected."
        ),
    )

    create_human = subparsers.add_parser(
        "create-human",
        help="Create a local human principal.",
    )
    _add_human_fields(create_human)

    create_service = subparsers.add_parser(
        "create-service-account",
        help="Create a service-account principal without issuing a credential.",
    )
    create_service.add_argument("--login", required=True)
    create_service.add_argument("--display-name", required=True)

    for action in ("issue-token", "rotate-token"):
        token_parser = subparsers.add_parser(
            action,
            help=f"{action.replace('-', ' ').title()} for a service account.",
        )
        token_parser.add_argument("--login", required=True)
        token_parser.add_argument("--name", required=True)
        token_parser.add_argument(
            "--audience",
            choices=("api", "mcp"),
            default=None,
            help="Bind the token to REST API or MCP comment writes.",
        )
        token_parser.add_argument("--output-file", type=Path, required=True)
        token_parser.add_argument(
            "--expires-in-seconds",
            type=int,
            default=None,
        )

    revoke = subparsers.add_parser(
        "revoke-token",
        help="Revoke one named service-account token.",
    )
    revoke.add_argument("--login", required=True)
    revoke.add_argument("--name", required=True)

    password = subparsers.add_parser(
        "set-password",
        help="Rotate one human password and revoke all browser sessions.",
    )
    password.add_argument("--login", required=True)
    password.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from one stdin line instead of an interactive prompt.",
    )

    deactivate = subparsers.add_parser(
        "deactivate-principal",
        help="Deactivate a principal and revoke all of its active credentials.",
    )
    deactivate.add_argument("--login", required=True)

    promote = subparsers.add_parser(
        "promote-admin",
        help="Explicitly promote one existing active human principal to platform admin.",
    )
    promote.add_argument("--login", required=True)

    catalog_owner = subparsers.add_parser(
        "bootstrap-catalog-owner",
        help=(
            "Select the first global catalog owner while no active catalog owner exists."
        ),
    )
    catalog_owner.add_argument("--login", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output_path: Path | None = getattr(args, "output_file", None)
    output_created = False
    engine = None
    try:
        check_database_revision(args.database_url)
        config = build_alembic_config(args.database_url)
        engine = build_engine(str(config.attributes["database_url"]))
        with Session(engine) as session:
            if args.action == "bootstrap-owner":
                result = _bootstrap_owner(session, args)
            elif args.action == "create-human":
                password = _read_password(args.password_stdin)
                with transaction(session):
                    principal = create_human_principal(
                        session,
                        login=args.login,
                        display_name=args.display_name,
                        password=password,
                    )
                result = (
                    "auth_create_human_ok "
                    f"principal_id={principal.id} login={principal.login}"
                )
            elif args.action == "create-service-account":
                with transaction(session):
                    principal = create_service_account(
                        session,
                        login=args.login,
                        display_name=args.display_name,
                    )
                result = (
                    "auth_create_service_account_ok "
                    f"principal_id={principal.id} login={principal.login}"
                )
            elif args.action in {"issue-token", "rotate-token"}:
                with transaction(session):
                    principal = _locked_principal_by_login(session, args.login)
                    if (
                        principal is None
                        or principal.principal_type != PrincipalType.SERVICE_ACCOUNT
                    ):
                        raise IdentityError("service account not found")
                    expires_at = _expiry(args.expires_in_seconds)
                    issued = (
                        issue_service_token(
                            session,
                            principal_id=principal.id,
                            name=args.name,
                            audience=args.audience or "api",
                            expires_at=expires_at,
                        )
                        if args.action == "issue-token"
                        else rotate_service_token(
                            session,
                            principal_id=principal.id,
                            name=args.name,
                            audience=args.audience,
                            expires_at=expires_at,
                        )
                    )
                    _advance_principal_revision(principal)
                    _write_secret_file(output_path, issued.value)
                    output_created = True
                result = (
                    f"auth_{args.action.replace('-', '_')}_ok "
                    f"principal_id={issued.principal_id} credential_id={issued.token_id} "
                    f"output_file={output_path}"
                )
            elif args.action == "revoke-token":
                with transaction(session):
                    principal = _locked_principal_by_login(session, args.login)
                    if (
                        principal is None
                        or principal.principal_type != PrincipalType.SERVICE_ACCOUNT
                    ):
                        raise IdentityError("service account not found")
                    changed = revoke_service_token(
                        session,
                        principal_id=principal.id,
                        name=args.name,
                    )
                    if changed:
                        _advance_principal_revision(principal)
                result = (
                    "auth_revoke_token_ok "
                    f"principal_id={principal.id} changed={int(changed)}"
                )
            elif args.action == "set-password":
                password = _read_password(args.password_stdin)
                with transaction(session):
                    principal = _locked_principal_by_login(session, args.login)
                    if (
                        principal is None
                        or principal.principal_type != PrincipalType.HUMAN
                    ):
                        raise IdentityError("human principal not found")
                    set_human_password(
                        session,
                        principal_id=principal.id,
                        password=password,
                    )
                    _advance_principal_revision(principal)
                result = (
                    "auth_set_password_ok "
                    f"principal_id={principal.id} sessions_revoked=all"
                )
            elif args.action == "deactivate-principal":
                with transaction(session):
                    # Deactivation locks and refreshes the target in Owner-coverage order.
                    principal = principal_by_login(session, args.login)
                    if principal is None:
                        raise IdentityError("principal not found")
                    changed = deactivate_principal(
                        session,
                        principal_id=principal.id,
                    )
                    if changed:
                        _advance_principal_revision(principal)
                result = (
                    "auth_deactivate_principal_ok "
                    f"principal_id={principal.id} changed={int(changed)}"
                )
            elif args.action == "promote-admin":
                with transaction(session):
                    principal = _locked_principal_by_login(session, args.login)
                    if (
                        principal is None
                        or principal.principal_type != PrincipalType.HUMAN
                        or not principal.active
                    ):
                        raise IdentityError("active human principal not found")
                    changed = principal.platform_role != PlatformRole.ADMIN
                    if changed:
                        principal.platform_role = PlatformRole.ADMIN
                        _advance_principal_revision(principal)
                        record_security_event(
                            session,
                            event_type="platform_admin_promoted",
                            outcome="success",
                            channel="cli",
                            principal_id=principal.id,
                            details={"actor": "protected_cli"},
                        )
                result = (
                    "auth_promote_admin_ok "
                    f"principal_id={principal.id} changed={int(changed)}"
                )
            elif args.action == "bootstrap-catalog-owner":
                result = _bootstrap_catalog_owner(session, args)
            else:
                raise IdentityError("unsupported auth action")
    except BootstrapAnchorsRequired:
        print("auth_bootstrap_owner_error=owner_anchors_required", file=sys.stderr)
        return 1
    except BootstrapConflict:
        print("auth_bootstrap_owner_error=conflict", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 - CLI boundary must redact credentials and DB details
        if output_created and output_path is not None:
            output_path.unlink(missing_ok=True)
        print(f"auth_{args.action.replace('-', '_')}_error=failed", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    print(result)
    return 0


def _bootstrap_owner(session: Session, args: argparse.Namespace) -> str:
    object_ids = tuple(dict.fromkeys(args.object_ids))
    catalog_owner = bool(args.catalog_owner)
    scope = GrantScope(args.scope)
    # This read is only a prompt optimization. Never hold the bootstrap lock
    # (or even an idle transaction) while waiting for interactive input.
    with read_only_transaction(session):
        _validate_bootstrap_anchors(session, object_ids, catalog_owner)
        first = session.scalar(select(Principal.id).limit(1)) is None
    password = _read_password(args.password_stdin) if first else None

    with transaction(session):
        # Serialize first inserts before reading state. A matching retry may
        # lock the winner's row for coverage, so exclude FOR UPDATE as well
        # as writes; otherwise a row holder can wait on our table lock.
        if first:
            session.execute(text("LOCK TABLE principals IN EXCLUSIVE MODE"))
        _validate_bootstrap_anchors(session, object_ids, catalog_owner)
        existing = _bootstrap_state(
            session,
            login=args.login,
            display_name=args.display_name,
            object_ids=object_ids,
            scope=scope,
            catalog_owner=catalog_owner,
        )
        if existing is not None:
            principal, grants = existing
            return _bootstrap_result(
                mode="unchanged",
                principal_id=principal.id,
                grants=grants,
                catalog_owner=catalog_owner,
            )

        if password is None:
            raise IdentityConflict("bootstrap state conflicts with existing identities")
        if session.scalar(select(Principal.id).limit(1)) is not None or session.scalar(
            select(ObjectGrant.id).limit(1)
        ) is not None:
            raise BootstrapConflict("bootstrap state changed during setup")
        principal_context = create_human_principal(
            session,
            login=args.login,
            display_name=args.display_name,
            password=password,
            platform_role=PlatformRole.ADMIN,
            catalog_role=CatalogRole.CATALOG_OWNER if args.catalog_owner else None,
        )
        grants = tuple(
            create_object_grant(
                session,
                principal_id=principal_context.id,
                object_id=object_id,
                role=Role.OWNER,
                scope=scope,
                actor_principal_id=principal_context.id,
                channel="cli",
            )
            for object_id in object_ids
        )
        _ensure_bootstrap_coverage(session, catalog_owner=catalog_owner)
        return _bootstrap_result(
            mode="created",
            principal_id=principal_context.id,
            grants=grants,
            catalog_owner=catalog_owner,
        )


def _bootstrap_catalog_owner(session: Session, args: argparse.Namespace) -> str:
    """Select the first catalog owner locally when no active one exists."""
    changed = False
    with transaction(session):
        # With no owner, selections for different logins have no row in
        # common. Serialize only these CLI selections before taking the
        # usual ordered principal locks and rechecking the owner set.
        session.execute(text(
            "SELECT pg_advisory_xact_lock(hashtextextended('blockwart:bootstrap-catalog-owner', 0))"
        ))
        principal = _locked_principal_by_login(
            session, args.login, include_active_catalog_owners=True
        )
        if principal is None or not principal.active:
            raise IdentityError("active principal not found")
        active_owner_ids = active_catalog_owner_ids(session)
        if principal.id not in active_owner_ids:
            if active_owner_ids:
                raise IdentityConflict("an active catalog owner already exists")
            principal.catalog_role = CatalogRole.CATALOG_OWNER
            _advance_principal_revision(principal)
            record_security_event(
                session,
                event_type="catalog_owner_selected",
                outcome="success",
                channel="cli",
                principal_id=principal.id,
                details={"actor": "protected_cli"},
            )
            changed = True
    return (
        "auth_bootstrap_catalog_owner_ok "
        f"principal_id={principal.id} changed={int(changed)}"
    )


def _validate_bootstrap_anchors(
    session: Session, object_ids: tuple[str, ...], catalog_owner: bool
) -> None:
    if not object_ids and (not catalog_owner or _catalog_object_count(session)):
        raise BootstrapAnchorsRequired("anchor-free setup requires an empty catalog and role")
    if object_ids and session.scalar(
        select(func.count(CatalogObject.id)).where(CatalogObject.id.in_(object_ids))
    ) != len(object_ids):
        raise IdentityError("bootstrap object not found")


def _bootstrap_state(
    session: Session,
    *,
    login: str,
    display_name: str,
    object_ids: tuple[str, ...],
    scope: GrantScope,
    catalog_owner: bool,
) -> tuple[Principal, tuple[ObjectGrant, ...]] | None:
    try:
        principal = principal_by_login(session, login)
    except IdentityError:
        return None
    if principal is None:
        return None
    credential = session.get(PasswordCredential, principal.id)
    grants = tuple(
        session.scalars(
            select(ObjectGrant).where(
                ObjectGrant.principal_id == principal.id,
                ObjectGrant.object_id.in_(object_ids),
                ObjectGrant.role == Role.OWNER,
                ObjectGrant.scope == scope,
            )
        ).all()
    )
    expected_catalog_role = CatalogRole.CATALOG_OWNER if catalog_owner else None
    if (
        principal.principal_type == PrincipalType.HUMAN
        and principal.active
        and principal.platform_role == PlatformRole.ADMIN
        and principal.catalog_role == expected_catalog_role
        and principal.display_name == " ".join(display_name.split())
        and credential is not None
        and {grant.object_id for grant in grants} == set(object_ids)
    ):
        # Other grants must not mask a missing component in the request.
        covered: set[str] = set()
        for object_id in object_ids:
            covered.update(grant_scope_object_ids(session, object_id=object_id, scope=scope))
        if len(covered) != _catalog_object_count(session):
            raise BootstrapAnchorsRequired("incomplete bootstrap anchors")
        _ensure_bootstrap_coverage(session, catalog_owner=catalog_owner)
        return principal, grants
    raise IdentityConflict("bootstrap state is incomplete or conflicting")


def _catalog_object_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(CatalogObject)) or 0)


def _ensure_bootstrap_coverage(session: Session, *, catalog_owner: bool) -> None:
    """Apply the startup Owner invariant, except to a still-empty catalog.

    An empty catalog is only reachable through the anchor-free bootstrap, which
    creates the identity a following owner-bearing seed or import needs.
    Startup still fails with ``owner_catalog_empty`` until objects exist.
    """
    if not _catalog_object_count(session):
        return
    ensure_complete_owner_coverage(
        session,
        require_catalog_owner=catalog_owner,
    )


def _bootstrap_result(
    *,
    mode: str,
    principal_id: str,
    grants: tuple[ObjectGrant, ...],
    catalog_owner: bool,
) -> str:
    ordered = tuple(sorted(grants, key=lambda grant: grant.object_id))
    suffix = f" catalog_owner={int(catalog_owner)}"
    if not ordered:
        return (
            f"auth_bootstrap_owner_ok mode={mode} principal_id={principal_id} "
            f"grants=0{suffix}"
        )
    if len(ordered) == 1:
        grant = ordered[0]
        return (
            f"auth_bootstrap_owner_ok mode={mode} principal_id={principal_id} "
            f"grant_id={grant.id} object_id={grant.object_id} scope={grant.scope}"
            f"{suffix}"
        )
    return (
        f"auth_bootstrap_owner_ok mode={mode} principal_id={principal_id} "
        f"grant_ids={','.join(str(grant.id) for grant in ordered)} "
        f"object_ids={','.join(grant.object_id for grant in ordered)} "
        f"scope={ordered[0].scope}{suffix}"
    )


def _add_human_fields(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--login", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from one stdin line instead of an interactive prompt.",
    )


def _read_password(from_stdin: bool) -> str:
    password = (
        sys.stdin.readline().rstrip("\r\n")
        if from_stdin
        else getpass.getpass("Password: ")
    )
    if not password:
        raise IdentityError("password is required")
    return password


def _expiry(seconds: int | None):
    if seconds is None:
        return None
    if seconds < 300 or seconds > 31536000:
        raise IdentityError("token expiry must be between 300 and 31536000 seconds")
    return utc_now() + timedelta(seconds=seconds)


def _locked_principal_by_login(
    session: Session, login: str, *, include_active_catalog_owners: bool = False
) -> Principal | None:
    """Refresh the account under lock before deciding or applying a CLI change."""
    principal = principal_by_login(session, login)
    if principal is None:
        return None
    return lock_principal_rows(
        session, (principal.id,), include_active_catalog_owners=include_active_catalog_owners
    ).get(principal.id)


def _advance_principal_revision(principal: Principal) -> None:
    principal.revision += 1
    principal.updated_at = utc_now()


def _write_secret_file(path: Path | None, value: str) -> None:
    if path is None:
        raise IdentityError("token output path is required")
    descriptor = None
    created = False
    try:
        descriptor = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        created = True
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            descriptor = None
            output.write(f"{value}\n")
            output.flush()
            os.fsync(output.fileno())
    except Exception:
        if descriptor is not None:
            os.close(descriptor)
        if created:
            path.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
