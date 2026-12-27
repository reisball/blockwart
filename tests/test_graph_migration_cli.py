from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from blockwart.cli import database


class MigrationError(ValueError):
    code = "backup_mismatch"
    tables = ("catalog_objects", "relationships")


URLS = {
    "BLOCKWART_MIGRATION_SOURCE_URL": "sqlite:///private-source.sqlite",
    "BLOCKWART_MIGRATION_BACKUP_URL": "sqlite:///private-backup.sqlite",
    "BLOCKWART_MIGRATION_TARGET_URL": "postgresql://db.invalid/private-target",
}


@pytest.fixture
def migrate(monkeypatch) -> Mock:
    for name, url in URLS.items():
        monkeypatch.setenv(name, url)
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", "postgresql://db.invalid/ignored")
    monkeypatch.setattr(database, "get_settings", lambda: pytest.fail("unexpected config lookup"))
    migrate_graph = Mock()
    monkeypatch.setitem(
        sys.modules,
        "blockwart.db.graph_migration",
        SimpleNamespace(migrate_graph=migrate_graph, MigrationError=MigrationError),
    )
    return migrate_graph


@pytest.mark.parametrize(
    ("argv", "apply", "status"),
    [
        (["migrate-graph"], False, "ready"),
        (["migrate-graph", "--apply"], True, "migrated"),
        (["--apply", "migrate-graph"], True, "already_migrated"),
    ],
)
def test_graph_migration_reports_only_public_result(migrate, capsys, argv, apply, status):
    public = {"status": status, "source": "sqlite", "counts": {"catalog_objects": 2}}
    migrate.return_value = {**public, "debug": list(URLS.values())}

    assert database.main(argv) == 0
    migrate.assert_called_once_with(*URLS.values(), apply=apply)
    output = capsys.readouterr()
    assert json.loads(output.out) == public
    assert not output.err


@pytest.mark.parametrize("name", URLS)
@pytest.mark.parametrize("value", [None, "", " "])
def test_graph_migration_requires_every_url(migrate, monkeypatch, capsys, name, value):
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)

    assert database.main(["migrate-graph", "--apply"]) == 1
    migrate.assert_not_called()
    assert capsys.readouterr() == ("", "database_migrate_graph_error=missing_urls\n")


@pytest.mark.parametrize(
    "extra", [["--database-url", "postgresql://db.invalid/override"], ["--app"]]
)
def test_graph_migration_refuses_other_options_and_abbreviations(migrate, capsys, extra):
    assert database.main(["migrate-graph", *extra]) == 1
    migrate.assert_not_called()
    assert capsys.readouterr() == ("", "database_migrate_graph_error=invalid_arguments\n")


def test_graph_migration_never_echoes_unknown_arguments(migrate, capsys):
    with pytest.raises(SystemExit) as exc:
        database.main(["migrate-graph", "--source-url", "sqlite:///private-source.sqlite"])
    assert exc.value.code == 2
    migrate.assert_not_called()
    output = capsys.readouterr()
    assert not output.out
    assert "private-source" not in output.err


@pytest.mark.parametrize(
    ("error", "diagnostic"),
    [
        (MigrationError, "backup_mismatch tables=catalog_objects,relationships"),
        (ValueError, "failed"),
        (RuntimeError, "failed"),
    ],
)
def test_graph_migration_redacts_exception_details(migrate, capsys, error, diagnostic):
    migrate.side_effect = error(f"private driver details: {URLS}")

    assert database.main(["migrate-graph"]) == 1
    assert capsys.readouterr() == ("", f"database_migrate_graph_error={diagnostic}\n")
