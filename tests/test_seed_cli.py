from pathlib import Path

import pytest
from ownership_support import prepare_cli_owner
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from blockwart.cli.seed import main
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Relationship

SEED_PATH = Path("seeds/pilot_objects.yaml")


def test_seed_cli_creates_schema_and_imports_seed(tmp_path, capsys):
    db_path = tmp_path / "blockwart.sqlite3"
    database_url = f"sqlite:///{db_path}"
    owner_login = prepare_cli_owner(database_url)
    exit_code = main(
        [
            "--database-url",
            database_url,
            "--seed",
            str(SEED_PATH),
            "--create-schema",
            "--owner-login",
            owner_login,
        ]
    )

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "seed_imported objects=52 relationships=63" in output
    assert "catalog_summary objects=52 relationships=63 audit_events=115" in output

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    session_factory = sessionmaker(bind=engine)
    with session_factory() as session:
        assert session.query(CatalogObject).count() == 52
        assert session.query(Relationship).count() == 63
        assert session.query(AuditEvent).count() == 115
        assert session.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261223_0034"
        )


def test_seed_cli_summary_only_reads_existing_database(tmp_path, capsys):
    db_path = tmp_path / "blockwart.sqlite3"
    database_url = f"sqlite:///{db_path}"
    owner_login = prepare_cli_owner(database_url)
    assert main(
        [
            "--database-url",
            database_url,
            "--seed",
            str(SEED_PATH),
            "--create-schema",
            "--owner-login",
            owner_login,
        ]
    ) == 0
    capsys.readouterr()

    assert main(["--database-url", database_url, "--summary-only"]) == 0

    output = capsys.readouterr().out
    assert "catalog_summary objects=52 relationships=63 audit_events=115" in output


def test_seed_cli_rejects_missing_seed_file(tmp_path, capsys):
    db_path = tmp_path / "blockwart.sqlite3"
    exit_code = main(
        [
            "--database-url",
            f"sqlite:///{db_path}",
            "--seed",
            str(tmp_path / "missing.yaml"),
            "--create-schema",
        ]
    )

    assert exit_code == 2
    error = capsys.readouterr().err
    assert "seed_error=missing_file" in error


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (b"schema_version: 1\nobjects: [example\n", "invalid_yaml"),
        (b"\xff", "unreadable_file"),
        (b"- example\n", "invalid_payload"),
        (b"schema_version: 2\nobjects: []\n", "invalid_payload"),
        (
            b"schema_version: 1\nobjects:\n"
            b"  - {id: demo, kind: host, label: Demo, data: {platform: linux}}\n"
            b"  - {id: invalid, kind: unknown-example, label: Example}\n",
            "invalid_payload",
        ),
    ],
)
def test_seed_cli_rejects_invalid_input_without_partial_import(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], document: bytes, code: str
) -> None:
    database_url = f"sqlite:///{tmp_path / 'blockwart.sqlite3'}"
    owner_login = prepare_cli_owner(database_url)
    seed = tmp_path / "input.yaml"
    seed.write_bytes(document)

    result = main(
        ["--database-url", database_url, "--seed", str(seed), "--owner-login", owner_login]
    )

    assert result == 2
    output = capsys.readouterr()
    assert output.err == f"seed_error={code}\n"
    assert not output.out
    engine = create_engine(database_url)
    try:
        with sessionmaker(bind=engine)() as session:
            for model in (CatalogObject, Relationship, ObjectGrant, AuditEvent):
                assert session.query(model).count() == 0
    finally:
        engine.dispose()


def test_seed_cli_rejects_non_json_extension_before_import(tmp_path, capsys):
    database_url = f"sqlite:///{tmp_path / 'blockwart.sqlite3'}"
    owner_login = prepare_cli_owner(database_url)
    seed = tmp_path / "input.yaml"
    seed.write_text(
        "schema_version: 1\n"
        "objects:\n"
        "  - {id: first, kind: host, label: First, data: {platform: linux}}\n"
        "  - id: second\n"
        "    kind: host\n"
        "    label: Second\n"
        "    data:\n"
        "      platform: linux\n"
        "      future_extension: {observed: 2026-01-02}\n",
        encoding="utf-8",
    )

    result = main(
        ["--database-url", database_url, "--seed", str(seed), "--owner-login", owner_login]
    )

    assert result == 2
    output = capsys.readouterr()
    assert output.err == "seed_error=invalid_payload\n"
    assert not output.out
    engine = create_engine(database_url)
    try:
        with sessionmaker(bind=engine)() as session:
            for model in (CatalogObject, Relationship, ObjectGrant, AuditEvent):
                assert session.query(model).count() == 0
    finally:
        engine.dispose()
