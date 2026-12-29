import io
import json
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from queue import Queue
from threading import Barrier

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from blockwart.cli import auth as auth_cli
from blockwart.config import Settings
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness
from blockwart.models import (
    CatalogObject,
    ObjectGrant,
    PasswordCredential,
    Principal,
    SecurityEvent,
    ServiceToken,
)
from blockwart.services.identity import authenticate_service_token

PASSWORD = "correct horse battery staple"


@pytest.fixture
def auth_database(alembic_database):
    engine = alembic_database.engine
    with Session(engine) as session:
        session.add(
            CatalogObject(
                id="fabrik",
                kind="host",
                label="Fabrik",
                status="active",
                lifecycle="active",
                health="healthy",
                summary=None,
                data_json="{}",
                provenance_json='{"manual_override":false,"source_type":"unknown"}',
            )
        )
        session.commit()
    return alembic_database.database_url, engine


@pytest.mark.parametrize("same_login", [False, True])
def test_parallel_first_owner_is_serialized(alembic_database, monkeypatch, capsys, same_login):
    # Both jobs have found an empty catalog. Neither may hold a database lock
    # while waiting for the operator; neither may rely on that first check.
    prompts = Barrier(2, timeout=10)

    def password(_from_stdin):
        prompts.wait()
        return PASSWORD

    monkeypatch.setattr(auth_cli, "_read_password", password)

    def bootstrap(login):
        return auth_cli.main([
            "--database-url", alembic_database.database_url, "bootstrap-owner",
            "--login", login, "--display-name", "First Owner",
            "--catalog-owner", "--password-stdin",
        ])

    logins = ["first.owner", "first.owner" if same_login else "second.owner"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(bootstrap, logins))
    output = capsys.readouterr()
    assert output.out.count("mode=created") == 1
    if same_login:
        assert results == [0, 0]
        assert output.out.count("mode=unchanged") == 1
        assert output.err == ""
    else:
        assert sorted(results) == [0, 1]
        assert output.err == "auth_bootstrap_owner_error=conflict\n"
    with Session(alembic_database.engine) as session:
        owner = session.scalars(select(Principal)).one()
        assert owner.login in logins
        assert owner.catalog_role == "catalog_owner" and owner.platform_role == "admin"
        assert session.scalars(select(PasswordCredential)).one().principal_id == owner.id
        assert session.scalar(select(ObjectGrant)) is None
        assert bootstrap(owner.login) == 0
        assert "mode=unchanged" in capsys.readouterr().out


def test_failed_first_owner_leaves_no_setup(alembic_database, monkeypatch, capsys):
    reached_commit = False

    def fail_before_commit(session, *, catalog_owner):
        nonlocal reached_commit
        assert session.scalar(select(Principal)) is not None
        assert session.scalar(select(PasswordCredential)) is not None
        reached_commit = True
        raise RuntimeError("interrupted")

    args = [
        "--database-url", alembic_database.database_url, "bootstrap-owner",
        "--login", "first.owner", "--display-name", "First Owner",
        "--catalog-owner", "--password-stdin",
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n{PASSWORD}\n"))
    with monkeypatch.context() as patch:
        patch.setattr(auth_cli, "_ensure_bootstrap_coverage", fail_before_commit)
        assert auth_cli.main(args) == 1
    assert reached_commit
    assert capsys.readouterr().err == "auth_bootstrap_owner_error=failed\n"
    with Session(alembic_database.engine) as session:
        for model in (Principal, PasswordCredential, ObjectGrant, SecurityEvent):
            assert session.scalar(select(model)) is None
    assert auth_cli.main(args) == 0
    assert "mode=created" in capsys.readouterr().out


def test_bootstrap_owner_is_atomic_idempotent_and_secret_free(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))

    result = auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-owner",
            "--login",
            "kai.owner",
            "--display-name",
            "Kai Owner",
            "--object-id",
            "fabrik",
            "--scope",
            "subtree",
            "--password-stdin",
        ]
    )

    output = capsys.readouterr()
    assert result == 0
    assert "mode=created" in output.out
    assert PASSWORD not in output.out
    assert output.err == ""
    with Session(engine) as session:
        principal = session.scalar(select(Principal))
        grant = session.scalar(select(ObjectGrant))
        credential = session.scalar(select(PasswordCredential))
        assert principal is not None
        assert grant is not None
        assert credential is not None
        assert grant.principal_id == principal.id
        assert grant.object_id == "fabrik"
        assert grant.role == "owner"
        assert grant.scope == "subtree"
        assert principal.platform_role == "admin"
        assert principal.revision == 1
        assert PASSWORD not in credential.password_hash

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    repeated = auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-owner",
            "--login",
            "kai.owner",
            "--display-name",
            "Kai Owner",
            "--object-id",
            "fabrik",
            "--scope",
            "subtree",
            "--password-stdin",
        ]
    )
    repeated_output = capsys.readouterr()
    assert repeated == 0
    assert "mode=unchanged" in repeated_output.out
    with Session(engine) as session:
        assert len(session.scalars(select(Principal)).all()) == 1
        assert len(session.scalars(select(ObjectGrant)).all()) == 1
    engine.dispose()


def test_existing_human_can_be_explicitly_promoted_to_platform_admin(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "create-human",
            "--login",
            "kai",
            "--display-name",
            "Kai",
            "--password-stdin",
        ]
    ) == 0
    capsys.readouterr()

    assert auth_cli.main(
        ["--database-url", database_url, "promote-admin", "--login", "kai"]
    ) == 0
    output = capsys.readouterr()
    assert "changed=1" in output.out
    with Session(engine) as session:
        principal = session.scalar(select(Principal).where(Principal.login == "kai"))
        assert principal is not None
        assert principal.platform_role == "admin"
        assert principal.revision == 2

    assert auth_cli.main(
        ["--database-url", database_url, "promote-admin", "--login", "kai"]
    ) == 0
    assert "changed=0" in capsys.readouterr().out
    engine.dispose()


def test_bootstrap_refuses_conflicting_existing_identity(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    with Session(engine) as session:
        session.add(
            Principal(
                id="00000000-0000-0000-0000-000000000001",
                principal_type="service_account",
                login="already.exists",
                display_name="Existing",
                active=True,
            )
        )
        session.commit()
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))

    result = auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-owner",
            "--login",
            "kai.owner",
            "--display-name",
            "Kai Owner",
            "--object-id",
            "fabrik",
            "--password-stdin",
        ]
    )

    output = capsys.readouterr()
    assert result == 1
    assert output.out == ""
    assert output.err == "auth_bootstrap_owner_error=failed\n"
    assert PASSWORD not in output.err
    with Session(engine) as session:
        assert len(session.scalars(select(Principal)).all()) == 1
        assert session.scalar(select(ObjectGrant)) is None
    engine.dispose()


def test_multi_anchor_bootstrap_rolls_back_incomplete_coverage_and_is_idempotent(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    with Session(engine) as session:
        session.add(
            CatalogObject(
                id="other-root",
                kind="host",
                label="Other Root",
                status="active",
                lifecycle="active",
                health="healthy",
                summary=None,
                data_json="{}",
                provenance_json='{"manual_override":false,"source_type":"unknown"}',
            )
        )
        session.commit()

    base_args = [
        "--database-url",
        database_url,
        "bootstrap-owner",
        "--login",
        "multi.owner",
        "--display-name",
        "Multi Owner",
        "--scope",
        "subtree",
        "--password-stdin",
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))
    assert auth_cli.main([*base_args, "--object-id", "fabrik"]) == 1
    assert capsys.readouterr().err == "auth_bootstrap_owner_error=failed\n"
    with Session(engine) as session:
        assert session.scalar(select(Principal)) is None
        assert session.scalar(select(PasswordCredential)) is None
        assert session.scalar(select(ObjectGrant)) is None

    complete_args = [
        *base_args,
        "--object-id",
        "fabrik",
        "--object-id",
        "other-root",
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))
    assert auth_cli.main(complete_args) == 0
    output = capsys.readouterr()
    assert "mode=created" in output.out
    assert "object_ids=fabrik,other-root" in output.out

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    for incomplete in (base_args, complete_args[:-2]):
        assert auth_cli.main(incomplete) == 1
        failure = capsys.readouterr()
        assert failure.out == ""
        assert failure.err == "auth_bootstrap_owner_error=owner_anchors_required\n"
    assert auth_cli.main(complete_args) == 0
    assert "mode=unchanged" in capsys.readouterr().out
    with Session(engine) as session:
        assert len(session.scalars(select(Principal)).all()) == 1
        assert {grant.object_id for grant in session.scalars(select(ObjectGrant)).all()} == {
            "fabrik",
            "other-root",
        }
    engine.dispose()


def test_concurrent_cli_token_issues_advance_principal_twice(
    auth_database, tmp_path, monkeypatch,
) -> None:
    database_url, engine = auth_database
    base = ["--database-url", database_url]
    account = ["--login", "concurrent.agent"]
    assert auth_cli.main(
        [*base, "create-service-account", *account, "--display-name", "Concurrent Agent"]
    ) == 0

    def issue(name):
        return auth_cli.main([
            *base, "issue-token", *account, "--name", name,
            "--output-file", str(tmp_path / name),
        ])

    # Neither transaction can mutate the account before both lookups return.
    lookup = auth_cli.principal_by_login
    ready = Barrier(2, timeout=10)
    initial = []
    advances = []

    def synchronized_lookup(session, login):
        session.execute(text("SET LOCAL lock_timeout = '10s'"))
        principal = lookup(session, login)
        initial.append(principal.revision)

        @event.listens_for(session, "after_flush")
        def observe_revision(session, _context):
            if principal in session.dirty:
                advances.append(principal.revision)

        ready.wait()
        return principal

    with monkeypatch.context() as patch:
        patch.setattr(auth_cli, "principal_by_login", synchronized_lookup)
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(issue, ["first", "second"])) == [0, 0]
    assert initial == [1, 1]
    assert advances == [2, 3]
    with Session(engine) as session:
        assert set(session.scalars(select(ServiceToken.name))) == {"first", "second"}
        assert session.scalar(select(Principal.revision)) == 3

    # A refused output file rolls back the credential and its revision together.
    (tmp_path / "existing").touch()
    assert issue("existing") == 1
    with Session(engine) as session:
        assert session.scalar(select(Principal.revision)) == 3
        assert set(session.scalars(select(ServiceToken.name))) == {"first", "second"}

    revoke = [*base, "revoke-token", *account, "--name", "first"]
    assert auth_cli.main(revoke) == 0
    assert auth_cli.main(revoke) == 0
    with Session(engine) as session:
        assert session.scalar(select(Principal.revision)) == 4
        assert len(session.scalars(select(SecurityEvent).where(
            SecurityEvent.event_type == "service_token_revoked"
        )).all()) == 1


def test_service_token_is_written_once_to_new_mode_0600_file(
    tmp_path: Path,
    auth_database,
    capsys,
) -> None:
    database_url, engine = auth_database
    create = auth_cli.main(
        [
            "--database-url",
            database_url,
            "create-service-account",
            "--login",
            "mcp.reader",
            "--display-name",
            "MCP Reader",
        ]
    )
    assert create == 0
    capsys.readouterr()
    token_path = tmp_path / "mcp-reader.token"

    issue = auth_cli.main(
        [
            "--database-url",
            database_url,
            "issue-token",
            "--login",
            "mcp.reader",
            "--name",
            "runtime",
            "--output-file",
            str(token_path),
        ]
    )

    output = capsys.readouterr()
    assert issue == 0
    token = token_path.read_text(encoding="utf-8").strip()
    assert token.startswith("bwst_")
    assert token not in output.out
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    with Session(engine) as session:
        stored = session.scalar(select(ServiceToken))
        principal = session.scalar(select(Principal).where(Principal.login == "mcp.reader"))
        assert stored is not None
        assert principal is not None
        assert principal.revision == 2
        assert token not in stored.token_hash
        assert authenticate_service_token(session, token=token) is not None

    duplicate = auth_cli.main(
        [
            "--database-url",
            database_url,
            "rotate-token",
            "--login",
            "mcp.reader",
            "--name",
            "runtime",
            "--output-file",
            str(token_path),
        ]
    )
    duplicate_output = capsys.readouterr()
    assert duplicate == 1
    assert duplicate_output.err == "auth_rotate_token_error=failed\n"
    assert token_path.read_text(encoding="utf-8").strip() == token

    rotated_path = tmp_path / "mcp-reader-rotated.token"
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "rotate-token",
            "--login",
            "mcp.reader",
            "--name",
            "runtime",
            "--output-file",
            str(rotated_path),
        ]
    ) == 0
    capsys.readouterr()
    with Session(engine) as session:
        principal = session.scalar(select(Principal).where(Principal.login == "mcp.reader"))
        assert principal is not None
        assert principal.revision == 3

    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "revoke-token",
            "--login",
            "mcp.reader",
            "--name",
            "runtime",
        ]
    ) == 0
    assert "changed=1" in capsys.readouterr().out
    with Session(engine) as session:
        principal = session.scalar(select(Principal).where(Principal.login == "mcp.reader"))
        assert principal is not None
        assert principal.revision == 4

    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "revoke-token",
            "--login",
            "mcp.reader",
            "--name",
            "runtime",
        ]
    ) == 0
    assert "changed=0" in capsys.readouterr().out
    with Session(engine) as session:
        principal = session.scalar(select(Principal).where(Principal.login == "mcp.reader"))
        assert principal is not None
        assert principal.revision == 4
    engine.dispose()


def test_bootstrap_owner_assigns_the_catalog_role_in_the_same_transaction(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))

    arguments = [
        "--database-url",
        database_url,
        "bootstrap-owner",
        "--login",
        "kai.owner",
        "--display-name",
        "Kai Owner",
        "--object-id",
        "fabrik",
        "--scope",
        "subtree",
        "--password-stdin",
        "--catalog-owner",
    ]
    assert auth_cli.main(arguments) == 0
    output = capsys.readouterr()
    assert "mode=created" in output.out
    assert "catalog_owner=1" in output.out
    assert PASSWORD not in output.out
    with Session(engine) as session:
        principal = session.scalar(select(Principal))
        assert principal is not None
        assert principal.catalog_role == "catalog_owner"
        assert principal.platform_role == "admin"
        assert principal.revision == 1
        assert len(session.scalars(select(ObjectGrant)).all()) == 1

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert auth_cli.main([*arguments[:7], *arguments[9:]]) == 1
    assert capsys.readouterr().err == "auth_bootstrap_owner_error=owner_anchors_required\n"
    assert auth_cli.main(arguments) == 0
    assert "mode=unchanged" in capsys.readouterr().out
    with Session(engine) as session:
        assert len(session.scalars(select(Principal)).all()) == 1
        assert len(session.scalars(select(ObjectGrant)).all()) == 1
    engine.dispose()


def test_bootstrap_owner_without_the_flag_leaves_the_catalog_role_unset(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))

    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-owner",
            "--login",
            "kai.owner",
            "--display-name",
            "Kai Owner",
            "--object-id",
            "fabrik",
            "--password-stdin",
        ]
    ) == 0
    assert "catalog_owner=0" in capsys.readouterr().out
    with Session(engine) as session:
        principal = session.scalar(select(Principal))
        assert principal is not None
        assert principal.catalog_role is None

    with pytest.raises(DatabaseReadinessError) as gated:
        check_database_readiness(Settings(database_url=database_url))
    assert gated.value.code == "catalog_owner_missing"
    engine.dispose()


def test_catalog_owner_recovery_is_protected_idempotent_and_grant_free(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-owner",
            "--login",
            "kai.owner",
            "--display-name",
            "Kai Owner",
            "--object-id",
            "fabrik",
            "--password-stdin",
        ]
    ) == 0
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "create-service-account",
            "--login",
            "spare.agent",
            "--display-name",
            "Spare Agent",
        ]
    ) == 0
    capsys.readouterr()

    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-catalog-owner",
            "--login",
            "kai.owner",
        ]
    ) == 0
    output = capsys.readouterr()
    assert "auth_bootstrap_catalog_owner_ok" in output.out
    assert "changed=1" in output.out
    assert PASSWORD not in output.out
    assert output.err == ""
    with Session(engine) as session:
        principal = session.scalar(select(Principal).where(Principal.login == "kai.owner"))
        assert principal is not None
        assert principal.catalog_role == "catalog_owner"
        assert principal.revision == 2
        assert len(session.scalars(select(ObjectGrant)).all()) == 1
        event = session.scalars(
            select(SecurityEvent).where(SecurityEvent.event_type == "catalog_owner_selected")
        ).one()
        assert event.channel == "cli"
        assert event.outcome == "success"
        assert event.principal_id == principal.id
        assert json.loads(event.details_json) == {"actor": "protected_cli"}
        assert PASSWORD not in event.details_json

    # Repeating the selection for the same owner stays a no-op.
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-catalog-owner",
            "--login",
            "kai.owner",
        ]
    ) == 0
    assert "changed=0" in capsys.readouterr().out
    with Session(engine) as session:
        principal = session.scalar(select(Principal).where(Principal.login == "kai.owner"))
        assert principal is not None
        assert principal.revision == 2
        assert len(session.scalars(
            select(SecurityEvent).where(
                SecurityEvent.event_type == "catalog_owner_selected"
            )
        ).all()) == 1

    # It is never a routine way to add another owner.
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-catalog-owner",
            "--login",
            "spare.agent",
        ]
    ) == 1
    assert "auth_bootstrap_catalog_owner_error=failed" in capsys.readouterr().err
    with Session(engine) as session:
        spare = session.scalar(select(Principal).where(Principal.login == "spare.agent"))
        assert spare is not None
        assert spare.catalog_role is None
        assert spare.revision == 1

    check_database_readiness(Settings(database_url=database_url))
    engine.dispose()


def test_catalog_owner_selection_locks_owner_and_target_in_one_order(
    auth_database, monkeypatch,
) -> None:
    database_url, engine = auth_database
    base = ["--database-url", database_url]
    for login in ("first.agent", "second.agent"):
        assert auth_cli.main([
            *base, "create-service-account", "--login", login, "--display-name", login,
        ]) == 0
    with Session(engine) as session:
        owner, target = session.execute(
            select(Principal.id, Principal.login).order_by(Principal.id)
        ).all()
    select_owner = [*base, "bootstrap-catalog-owner", "--login"]
    assert auth_cli.main([*select_owner, owner.login]) == 0

    # As in ordinary writes, the lower-ID owner must not be locked after the target.
    locked = []
    lock = auth_cli.lock_principal_rows

    def observe(*args, **kwargs):
        rows = lock(*args, **kwargs)
        locked.append(list(rows))
        return rows

    monkeypatch.setattr(auth_cli, "lock_principal_rows", observe)
    assert auth_cli.main([*select_owner, target.login]) == 1
    assert locked[0] == [owner.id, target.id]
    with Session(engine) as session:
        assert session.get(Principal, target.id).revision == 1
        assert session.get(Principal, target.id).catalog_role is None


def test_catalog_owner_recovery_rejects_unknown_and_inactive_principals(
    auth_database,
    monkeypatch,
    capsys,
) -> None:
    database_url, engine = auth_database
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{PASSWORD}\n"))
    assert auth_cli.main(
        [
            "--database-url",
            database_url,
            "bootstrap-owner",
            "--login",
            "kai.owner",
            "--display-name",
            "Kai Owner",
            "--object-id",
            "fabrik",
            "--password-stdin",
        ]
    ) == 0
    with Session(engine) as session:
        session.add(
            Principal(
                id="00000000-0000-0000-0000-0000000000aa",
                principal_type="service_account",
                login="retired.agent",
                display_name="Retired Agent",
                active=False,
            )
        )
        session.commit()
    capsys.readouterr()

    for login in ("missing.principal", "retired.agent"):
        assert auth_cli.main(
            [
                "--database-url",
                database_url,
                "bootstrap-catalog-owner",
                "--login",
                login,
            ]
        ) == 1
        assert "auth_bootstrap_catalog_owner_error=failed" in capsys.readouterr().err

    with Session(engine) as session:
        assert session.scalars(
            select(Principal).where(Principal.catalog_role.is_not(None))
        ).all() == []
    engine.dispose()


def _start_competing_command(session, pool, monkeypatch, args):
    """Keep the caller's transaction open until the competitor finishes or waits on it."""
    backend = Queue()
    transaction = auth_cli.transaction

    @contextmanager
    def observe_transaction(other):
        with transaction(other):
            backend.put(other.scalar(text("SELECT pg_backend_pid()")))
            yield

    with monkeypatch.context() as patch:
        patch.setattr(auth_cli, "transaction", observe_transaction)
        pending = pool.submit(auth_cli.main, args)
        pid = backend.get(timeout=10)
        blocked = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
        deadline = time.monotonic() + 10
        while not pending.done() and not session.scalar(blocked, {"pid": pid}):
            assert time.monotonic() < deadline, "competing CLI operation did not reach the lock"
            time.sleep(0.01)
    return pending


def test_competing_catalog_owner_selections_promote_only_one_target(
    auth_database, monkeypatch, capsys,
):
    database_url, engine = auth_database
    base = ["--database-url", database_url]
    for login in ("first.agent", "second.agent"):
        assert auth_cli.main([
            *base, "create-service-account", "--login", login, "--display-name", login,
        ]) == 0
    select_owner = [*base, "bootstrap-catalog-owner", "--login"]
    competing = []
    record = auth_cli.record_security_event

    def before_commit(session, **kwargs):
        # The first promotion is not yet visible to the second transaction.
        monkeypatch.setattr(auth_cli, "record_security_event", record)
        competing.append(_start_competing_command(
            session, pool, monkeypatch, [*select_owner, "second.agent"],
        ))
        return record(session, **kwargs)

    monkeypatch.setattr(auth_cli, "record_security_event", before_commit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert auth_cli.main([*select_owner, "first.agent"]) == 0
        assert competing[0].result(timeout=10) == 1
    assert capsys.readouterr().out.count("changed=1") == 1
    with Session(engine) as session:
        owner = session.scalars(
            select(Principal).where(Principal.catalog_role == "catalog_owner")
        ).one()
        assert owner.login == "first.agent"
        assert session.scalars(select(SecurityEvent.principal_id).where(
            SecurityEvent.event_type == "catalog_owner_selected"
        )).one() == owner.id


def test_same_bootstrap_and_principal_update_finish_without_deadlock(
    auth_database, monkeypatch, capsys,
):
    database_url, engine = auth_database
    base = ["--database-url", database_url]
    bootstrap = [
        *base, "bootstrap-owner", "--login", "first.owner", "--display-name", "First",
        "--object-id", "fabrik", "--catalog-owner", "--password-stdin",
    ]
    update = [*base, "set-password", "--login", "first.owner", "--password-stdin"]
    competing = []
    bootstrap_state = auth_cli._bootstrap_state

    def before_coverage(session, **kwargs):
        # The repeat holds its table lock and still needs the owner's row for coverage.
        competing.append(_start_competing_command(session, pool, monkeypatch, update))
        return bootstrap_state(session, **kwargs)

    def complete_other_setup(_from_stdin):
        # Both invocations saw an empty principals table before prompting.
        monkeypatch.setattr(auth_cli, "_read_password", lambda _: PASSWORD)
        assert auth_cli.main(bootstrap) == 0
        monkeypatch.setattr(auth_cli, "_bootstrap_state", before_coverage)
        return PASSWORD

    monkeypatch.setattr(auth_cli, "_read_password", complete_other_setup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        repeat = auth_cli.main(bootstrap)
        assert (repeat, competing[0].result(timeout=10)) == (0, 0)
    output = capsys.readouterr()
    assert "mode=created" in output.out and "mode=unchanged" in output.out
    assert output.err == ""
    with Session(engine) as session:
        assert session.scalars(select(Principal.revision)).one() == 2
        assert session.scalars(select(ObjectGrant.object_id)).one() == "fabrik"
