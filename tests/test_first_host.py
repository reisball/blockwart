"""One real catalog entry, never an implicit demonstration inventory."""

import sys
from io import StringIO
from pathlib import Path

import pytest
from sqlalchemy import select

from blockwart.cli.auth import main as auth
from blockwart.cli.seed import main as seed
from blockwart.config import Settings
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness
from blockwart.domain.auth import Permission
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Principal, Relationship
from blockwart.services.policy import policy_for_principal


@pytest.mark.parametrize("args", [[], ["--create-schema"]])
def test_no_implicit_import(args, capsys, monkeypatch):
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", "not-a-database-url")
    assert seed(args) == 2
    assert "seed_error=seed_required" in capsys.readouterr().err


def test_explicit_first_host(alembic_database, capsys, monkeypatch, tmp_path):
    settings = Settings(database_url=alembic_database.database_url)
    db = ["--database-url", alembic_database.database_url]
    owner = ["--owner-login", "example-owner"]
    monkeypatch.setattr(sys, "stdin", StringIO("synthetic-owner-for-first-host\n"))
    assert (
        auth(
            [
                *db,
                "bootstrap-owner",
                "--login",
                "example-owner",
                "--display-name",
                "Example Owner",
                "--catalog-owner",
                "--password-stdin",
            ]
        )
        == 0
    )
    with pytest.raises(DatabaseReadinessError) as failure:
        check_database_readiness(settings)
    assert failure.value.code == "owner_catalog_empty"
    assert seed([*db, *owner]) == 2
    assert "seed_error=seed_required" in capsys.readouterr().err
    assert seed([*db, "--summary-only"]) == 0
    assert "catalog_summary objects=0 relationships=0" in capsys.readouterr().out

    template = Path(__file__).resolve().parents[1] / "seeds" / "first-host.example.yaml"
    source = tmp_path / "first-host.yaml"
    source.write_text(
        template.read_text(encoding="utf-8").replace("my-host", "east-host"), encoding="utf-8"
    )
    selection = [*db, "--seed", str(source)]
    assert seed(selection) == 2
    assert "seed_error=owner_principal_required" in capsys.readouterr().err
    assert seed([*selection, *owner]) == 0
    assert "seed_imported objects=1 relationships=0" in capsys.readouterr().out
    with alembic_database.sessions() as session:
        revision = session.scalars(select(CatalogObject.revision)).one()
    assert seed([*selection, *owner]) == 0
    # The summary counts processed records, not just inserts.
    assert "catalog_summary objects=1 relationships=0" in capsys.readouterr().out
    with alembic_database.sessions() as session:
        assert session.scalars(select(CatalogObject.id)).all() == ["east-host"]
        assert not session.scalars(select(Relationship)).all()
        principal = session.scalars(select(Principal)).one()
        grant = session.scalars(select(ObjectGrant)).one()
        assert (grant.object_id, grant.principal_id, grant.role, grant.scope) == (
            "east-host",
            principal.id,
            "owner",
            "self",
        )
        assert policy_for_principal(session, principal.id).can(Permission.READ, "east-host")
        assert session.scalars(select(CatalogObject.revision)).one() == revision
        events = session.scalars(select(AuditEvent.action)).all()
        assert events.count("seed_create") == events.count("seed_update") == 1
    assert check_database_readiness(settings).checks["authorization"] == "ok"
