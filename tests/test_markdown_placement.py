import json
from itertools import permutations

import pytest
from ownership_support import SEED_OWNER_LOGIN, ensure_seed_owner
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from blockwart.cli import import_markdown as cli
from blockwart.domain.provenance import dump_provenance, manual_provenance
from blockwart.domain.source_coverage import content_fingerprint
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Relationship
from blockwart.models.source_coverage import SourceSnapshot
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.markdown_import import (
    MarkdownPlacementError,
    build_tools_import_plan,
    import_tools_markdown,
)
from blockwart.services.ownership import assign_initial_owner
from blockwart.services.source_coverage import load_current_snapshot, resolve_snapshot_coverage


def _tools(tmp_path, host="Fabrik"):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "| System | Typ | IP:Port | Access | Auth | Ref |\n"
        "|---|---|---|---|---|---|\n"
        f"| {host} | Host | | | | |\n"
        "| Ollama Fabrik | CT 342 | 192.0.2.1:443 | Web | login in vault | "
        "[Notes](references/demo.md) |\n"
        "| Pending | System | | | | |\n",
        encoding="utf-8",
    )
    return path


def test_host_id_alone_does_not_assign_a_parent(tmp_path):
    for label in ("Fabrik", "Other"):
        plan = build_tools_import_plan(_tools(tmp_path, label))
        assert plan.payload["objects"][0]["id"] == label.lower()
        assert plan.payload["objects"][1]["data"]["placement"]["state"] == "unassigned"
        assert plan.payload["relationships"] == [
            {
                "from_ref": "system:ct-342",
                "relation_type": "hosts",
                "to_ref": "service:ct-342_ollama-fabrik",
            }
        ]


def test_pilot_is_an_explicit_conversion(tmp_path, capsys):
    path = _tools(tmp_path, "Fabrik Proxmox")
    general = build_tools_import_plan(path)
    assert general.payload["objects"][0]["id"] == "fabrik-proxmox"
    assert cli.main(["--tools", str(path), "--pilot"]) == 0
    result = capsys.readouterr().out
    assert "mode=pilot" in result
    assert "parent=host:fabrik child=system:ct-342" in result
    assert "parent=system:ct-342 child=service:ct-342_ollama" in result
    assert "unassigned=system:pending" in result


@pytest.mark.parametrize(
    "pairs",
    [
        ["host:absent", "system:ct-342"],
        ["host:fabrik", "system:absent"],
        ["system:pending", "system:ct-342"],
        ["host:fabrik", "system:ct-342", "--hosts", "host:fabrik", "system:ct-342"],
    ],
)
def test_bad_explicit_mapping_stops_before_database_work(tmp_path, capsys, pairs, monkeypatch):
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    argv = ["--tools", str(_tools(tmp_path)), "--apply", "--replace", "--hosts", *pairs]
    assert cli.main(argv) == 1
    assert capsys.readouterr() == ("", "markdown_import_error=invalid_placement\n")


def _catalog(database):
    with database.sessions() as session:
        return {
            model: session.execute(select(model.__table__).order_by(model.id)).all()
            for model in (CatalogObject, Relationship, ObjectGrant, AuditEvent)
        }


@pytest.fixture
def inventory(tmp_path, alembic_database):
    with alembic_database.sessions() as session:
        owner_id = ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = ["--tools", str(path), "--database-url", alembic_database.database_url]
    return path, args, ["--apply", "--owner-login", SEED_OWNER_LOGIN], owner_id


def test_split_owned_service_and_replay(inventory, alembic_database):
    path, args, apply, owner_id = inventory
    header = "|Name|Type|\n|---|---|\n"
    path.write_text(header + "|Demo|Service|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    before = _catalog(alembic_database)
    assert [(g.object_id, g.principal_id) for g in before[ObjectGrant]] == [("demo", owner_id)]

    path.write_text(header + "|Demo|CT 120|\n", encoding="utf-8")
    for _ in range(2):
        with alembic_database.sessions() as session:
            import_tools_markdown(session, path, owner_principal_id=owner_id)
            session.commit()
        after = _catalog(alembic_database)
        assert {(r.id, r.kind) for r in after[CatalogObject]} == {
            ("ct-120", "system"), ("ct-120_demo", "service"),
        }
        assert sorted(
            (g.object_id, g.principal_id, g.role, g.scope) for g in after[ObjectGrant]
        ) == [
            ("ct-120", owner_id, "owner", "self"),
            ("ct-120_demo", owner_id, "owner", "self"),
        ]
        assert [(r.from_ref, r.relation_type, r.to_ref) for r in after[Relationship]] == [
            ("system:ct-120", "hosts", "service:ct-120_demo"),
        ]


@pytest.mark.parametrize("conflict", ["depends_on", "hosts", "typed_reference", "grant", "owner"])
def test_split_conflict_is_atomic(inventory, alembic_database, conflict, capsys):
    path, args, apply, _ = inventory
    header = "|Name|Type|\n|---|---|\n"
    path.write_text(header + "|Demo|Service|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        if conflict in {"owner", "grant"}:
            other = ensure_seed_owner(session, login="other.owner")
            if conflict == "grant":
                session.add(ObjectGrant(
                    object_id="demo", principal_id=other, role="viewer", scope="self",
                ))
            else:
                apply = ["--apply", "--owner-login", "other.owner"]
        else:
            data = {"schema_version": 1}
            if conflict == "typed_reference":
                data["related_services"] = ["service:demo"]
            upsert_object(session, CatalogObjectIn(
                id="external", kind="system", label="External", data=data,
            ))
            if conflict != "typed_reference":
                create_relationship(
                    session, from_ref="system:external", relation_type=conflict,
                    to_ref="service:demo",
                )
        session.commit()
    before = _catalog(alembic_database)
    capsys.readouterr()
    path.write_text(header + "|Demo|CT 120|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 1
    code = (
        "invalid_payload" if conflict in {"depends_on", "typed_reference"} else "invalid_placement"
    )
    assert capsys.readouterr().err == f"markdown_import_error={code}\n"
    assert _catalog(alembic_database) == before


def test_split_preserves_explicit_placement_on_conflict(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|\n|---|---|\n|Existing|System|\n"
    path.write_text(header + "|Demo|Service|\n", encoding="utf-8")
    assert cli.main([*args, *apply, "--hosts", "system:existing", "service:demo"]) == 0
    before = _catalog(alembic_database)
    path.write_text(header + "|Demo|CT 120|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 1
    assert _catalog(alembic_database) == before


def test_split_other_source_does_not_remove_original(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|\n|---|---|\n"
    path.write_text(header + "|Demo|Service|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    before = _catalog(alembic_database)
    other = path.parent / "other" / "TOOLS.md"
    other.parent.mkdir()
    other.write_text(header + "|Demo|CT 120|\n", encoding="utf-8")
    assert cli.main(["--tools", str(other), *args[2:], *apply]) == 0
    after = _catalog(alembic_database)
    for model in (CatalogObject, ObjectGrant):
        assert set(before[model]) <= set(after[model])


def test_coverage_excludes_same_slug_from_another_tools_path(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|Usage|\n|---|---|---|\n"
    path.write_text(header + "|Demo|Service|first|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    before = _catalog(alembic_database)

    other = path.parent / "other" / "TOOLS.md"
    other.parent.mkdir()
    other.write_text(header + "|Demo|Service|second|\n", encoding="utf-8")
    other_args = [
        "--tools", str(other), *args[2:], "--source-uri", "workspace://other/TOOLS.md",
    ]
    assert cli.main([*other_args, *apply]) == 0
    assert _catalog(alembic_database) == before
    assert cli.main([*other_args, "--record-coverage"]) == 0
    with alembic_database.sessions() as session:
        snapshot = load_current_snapshot(session)
        (entry,) = snapshot.entries
        assert entry.key == ("workspace://other/TOOLS.md", "demo")
        assert entry.mappings == ()
        assert resolve_snapshot_coverage(session, snapshot)[0].state == "unmapped_operational"


def test_reimport_does_not_clean_up_another_tools_parent(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|\n|---|---|\n"
    path.write_text(header + "|Demo|CT 120|\n", encoding="utf-8")
    other = path.parent / "other" / "TOOLS.md"
    other.parent.mkdir()
    other.write_text(header + "|Other|System|\n", encoding="utf-8")

    # An existing placement points at a runtime imported from another workspace.
    with alembic_database.sessions() as session:
        for source, index in ((other, 0), (path, 1)):
            payload = build_tools_import_plan(source).payload["objects"][index]
            upsert_object(session, CatalogObjectIn.model_validate(payload))
        create_relationship(
            session, from_ref="system:other", relation_type="hosts", to_ref="service:ct-120_demo",
        )
        session.commit()
    before = _catalog(alembic_database)
    assert cli.main([*args, *apply]) == 1
    assert _catalog(alembic_database) == before


def test_custom_markdown_path_supports_update_coverage_and_split(inventory, alembic_database):
    path, args, apply, _ = inventory
    path = path.with_name("inventory.md")
    args = ["--tools", str(path), *args[2:], "--source-uri", "workspace://inventory.md"]
    header = "|Name|Type|Usage|\n|---|---|---|\n"
    for usage in ("first", "updated"):
        path.write_text(header + f"|Demo|Service|{usage}|\n", encoding="utf-8")
        assert cli.main([*args, *apply]) == 0
        assert _catalog(alembic_database)[CatalogObject][0].summary == usage
    assert cli.main([*args, "--record-coverage"]) == 0
    with alembic_database.sessions() as session:
        (detail,) = resolve_snapshot_coverage(session, load_current_snapshot(session))
        assert detail.state == "mapped_current"
        assert [m.object_id for m in detail.mappings] == ["demo"]

    path.write_text(header + "|Demo|CT 120|updated|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    assert {obj.id for obj in _catalog(alembic_database)[CatalogObject]} == {
        "ct-120", "ct-120_demo",
    }


def test_record_after_apply_maps_only_previously_unmapped_entries(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|Usage|\n|---|---|---|\n"
    path.write_text(header + "|Demo|CT 120|initial|\n", encoding="utf-8")

    def record():
        assert cli.main([*args, "--record-coverage"]) == 0
        with alembic_database.sessions() as session:
            snapshot = load_current_snapshot(session)
            (detail,) = resolve_snapshot_coverage(session, snapshot)
            return snapshot, detail

    initial, gap = record()
    assert gap.state == "unmapped_operational"
    assert not gap.mappings
    assert cli.main([*args, *apply]) == 0
    mapped, current = record()
    assert current.state == "mapped_current"
    assert [(m.object_id, m.role) for m in current.mappings] == [
        ("ct-120", "primary"), ("ct-120_demo", "derived"),
    ]
    assert mapped.digest != initial.digest
    assert record()[0] == mapped

    path.write_text(header + "|Demo|CT 120|changed|\n", encoding="utf-8")
    changed, drift = record()
    assert drift.state == "source_changed_since_import"
    assert changed.entries[0].mappings == mapped.entries[0].mappings
    assert record()[0] == changed
    with alembic_database.sessions() as session:
        assert len(session.scalars(select(SourceSnapshot)).all()) == 3


@pytest.mark.parametrize(
    ("kind", "column"),
    [("Service", "Usage"), ("CT 120", "Usage"), ("CT 120", "Note")],
)
def test_unmapped_row_requires_current_import_before_recording(
    kind, column, inventory, alembic_database,
):
    path, args, apply, _ = inventory
    # A Note changes the service fingerprint but not the runtime projection.
    header = f"|Name|Type|{column}|\n|---|---|---|\n"

    def record():
        assert cli.main([*args, "--record-coverage"]) == 0
        with alembic_database.sessions() as session:
            (detail,) = resolve_snapshot_coverage(session, load_current_snapshot(session))
            return detail

    path.write_text(header + f"|Demo|{kind}|initial|\n", encoding="utf-8")
    assert record().state == "unmapped_operational"
    assert cli.main([*args, *apply]) == 0
    before = _catalog(alembic_database)

    path.write_text(header + f"|Demo|{kind}|changed|\n", encoding="utf-8")
    gap = record()
    assert gap.state == "unmapped_operational"
    assert not gap.mappings
    assert _catalog(alembic_database) == before

    assert cli.main([*args, *apply]) == 0
    current = record()
    assert current.state == "mapped_current"
    assert [m.object_id for m in current.mappings] == (
        ["demo"] if kind == "Service" else ["ct-120", "ct-120_demo"]
    )


def test_ref_destination_changes_recorded_coverage(inventory, alembic_database, capsys):
    path, args, apply, _ = inventory
    header = "|Name|Type|Ref|\n|---|---|---|\n"
    path.write_text(header + "|Demo|Service|[Details](a.md)|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    assert cli.main([*args, "--record-coverage"]) == 0
    assert '"mapped_current":1' in capsys.readouterr().out
    with alembic_database.sessions() as session:
        original = load_current_snapshot(session)
    before = _catalog(alembic_database)
    path.write_text(header + "|Demo|Service|[Details](b.md)|\n", encoding="utf-8")
    digests = []
    for _ in range(2):
        assert cli.main([*args, "--record-coverage"]) == 0
        assert '"source_changed_since_import":1' in capsys.readouterr().out
        with alembic_database.sessions() as session:
            changed = load_current_snapshot(session)
        assert changed.entries[0].entry_fingerprint != original.entries[0].entry_fingerprint
        assert "b.md" not in repr(changed)
        digests.append(changed.digest)
        assert _catalog(alembic_database) == before
    assert digests[0] == digests[1] != original.digest


def test_hosted_ref_destinations_distinguish_colliding_rows(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|Ref|\n|---|---|---|\n"
    a = "|Demo|CT 120|[Details](a.md)|\n"
    b = "|Demo|CT 120|[Details](b.md)|\n"
    path.write_text(header + a + b, encoding="utf-8")
    plan = build_tools_import_plan(path)
    fingerprints = {e.entry_fingerprint for e in plan.coverage_snapshot.entries}
    assert len(fingerprints) == 2
    assert fingerprints == {
        obj["data"]["import_notes"]["source_entry_fingerprint"]
        for obj in plan.payload["objects"] if obj["kind"] == "service"
    }
    assert cli.main([*args, *apply]) == 0
    assert cli.main([*args, *apply]) == 0
    before = _catalog(alembic_database)
    path.write_text(header + b + a, encoding="utf-8")
    assert cli.main([*args, *apply]) == 1
    assert _catalog(alembic_database) == before


def test_legacy_link_fingerprint_requires_matching_references(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|Ref|\n|---|---|---|\n"
    rows = "|App (East)|CT 120|[Details](a.md)|\n|App (West)|CT 120|[Details](b.md)|\n"
    path.write_text(header + rows, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        service = session.get(CatalogObject, "ct-120_app")
        data = json.loads(service.data_json)
        current = data["import_notes"]["source_entry_fingerprint"]
        data["import_notes"]["source_entry_fingerprint"] = content_fingerprint([
            {"Name": "App (East)", "Type": "CT 120", "Ref": "Details"},
        ])
        service.data_json = json.dumps(data)
        session.commit()
    before = _catalog(alembic_database)
    for changed in ("[Details](other.md)", "Details"):
        path.write_text(header + rows.replace("[Details](a.md)", changed), encoding="utf-8")
        assert cli.main([*args, *apply]) == 1
        assert _catalog(alembic_database) == before
    path.write_text(header + rows, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        data = json.loads(session.get(CatalogObject, "ct-120_app").data_json)
        assert data["import_notes"]["source_entry_fingerprint"] == current


def test_legacy_ref_removal_checks_runtime_after_service_override(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|Ref|\n|---|---|---|\n"
    rows = "|App (East)|CT 120|[Details](a.md)|\n|App (West)|CT 120|[Details](b.md)|\n"
    path.write_text(header + rows, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        service = session.get(CatalogObject, "ct-120_app")
        data = json.loads(service.data_json)
        data["import_notes"]["source_entry_fingerprint"] = content_fingerprint([
            {"Name": "App (East)", "Type": "CT 120", "Ref": "Details"},
        ])
        service.data_json = json.dumps(data)
        provenance = json.loads(service.provenance_json)
        provenance["manual_override"] = True
        service.provenance_json = json.dumps(provenance)
        host = session.get(CatalogObject, "ct-120")
        refs = json.loads(host.data_json)["source_references"]
        assert any(ref["uri"] == "a.md" for ref in refs)
        session.commit()
    before = _catalog(alembic_database)
    path.write_text(header + rows.replace("[Details](a.md)", "Details"), encoding="utf-8")
    assert cli.main([*args, *apply]) == 1
    assert _catalog(alembic_database) == before


def test_duplicate_inventory_heading_preserves_catalog_and_snapshot(
    inventory, alembic_database, capsys,
):
    path, args, apply, _ = inventory
    path.write_text("|Name|Type|\n|---|---|\n|Existing|Host|\n", encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    assert cli.main([*args, "--record-coverage"]) == 0
    before = _catalog(alembic_database)
    with alembic_database.sessions() as session:
        snapshot = load_current_snapshot(session)
        assert snapshot is not None
    capsys.readouterr()
    path.write_text(
        "# Inventory\n|Name|Type|Classification| Classification |\n"
        "|---|---|---|---|\n|Demo|Service|research||\n", encoding="utf-8",
    )
    for flags in ([], ["--replace"], ["--record-coverage"], [*apply, "--replace"]):
        assert cli.main([*args, *flags]) == 1
        assert capsys.readouterr() == (
            "", "markdown_import_error=malformed_table_row line=2 duplicate_heading\n",
        )
        assert _catalog(alembic_database) == before
        with alembic_database.sessions() as session:
            assert load_current_snapshot(session) == snapshot

    path.write_text(
        "|Name|Type|Classification|\n|---|---|---|\n|Demo|Service|research|\n",
        encoding="utf-8",
    )
    assert cli.main([*args, *apply]) == 0
    assert '"intentionally_unmapped":1' in capsys.readouterr().out
    assert _catalog(alembic_database) == before


def test_explicit_placement_preview_replace_and_rollback(
    tmp_path, alembic_database_factory, capsys, monkeypatch
):
    database = alembic_database_factory("placement.db")
    with database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = _tools(tmp_path)
    argv = [
        "--tools", str(path), "--database-url", database.database_url,
        "--hosts", "host:fabrik", "system:ct-342",
    ]
    apply = ["--apply", "--owner-login", SEED_OWNER_LOGIN]
    assert cli.main([*argv, *apply]) == 0
    result = capsys.readouterr().out
    assert "mode=general" in result
    assert "parent=host:fabrik child=system:ct-342" in result
    assert "unassigned=system:pending" in result
    assert "unassigned=system:ct-342" not in result
    assert "login in vault" not in result
    assert "objects=4 credential_references=0" in result
    before = _catalog(database)
    assert before[ObjectGrant] and before[AuditEvent]
    assert {(r.from_ref, r.to_ref) for r in before[Relationship]} == {
        ("host:fabrik", "system:ct-342"),
        ("system:ct-342", "service:ct-342_ollama-fabrik"),
    }
    data = {row.id: json.loads(row.data_json) for row in before[CatalogObject]}
    assert set(data) == {"fabrik", "ct-342", "ct-342_ollama-fabrik", "pending"}
    assert "placement" not in data["ct-342"]
    assert data["pending"]["placement"]["state"] == "unassigned"
    assert data["ct-342"]["source_references"][1]["uri"].endswith("references/demo.md")
    assert all(
        "credential_references" not in method
        for obj in data.values()
        for method in obj["access_methods"]
    )

    replacement = [*argv, "--replace"]
    assert cli.main(replacement) == 0
    preview = capsys.readouterr().out
    assert "markdown_import_dry_run apply=false" in preview
    for warning in (preview, cli.build_parser().format_help()):
        for what in ("catalog objects", "relationships", "object grants", "audit events"):
            assert what in " ".join(warning.split())
    assert _catalog(database) == before

    original = cli.import_tools_markdown

    def fail_after_import(*args, **kwargs):
        original(*args, **kwargs)
        raise OperationalError("INSERT", {}, RuntimeError("forced error"))

    with monkeypatch.context() as mp:
        mp.setattr(cli, "import_tools_markdown", fail_after_import)
        assert cli.main([*replacement, *apply]) == 1
    assert "markdown_import_error=database_transaction_failed" in capsys.readouterr().err
    assert _catalog(database) == before
    assert cli.main([*replacement, *apply]) == 0
    after = _catalog(database)
    for model in (AuditEvent, ObjectGrant, Relationship):
        assert {r.id for r in before[model]}.isdisjoint(r.id for r in after[model])


def test_switching_modes_does_not_remove_existing_pilot_placements(
    tmp_path, alembic_database_factory,
):
    database = alembic_database_factory("pilot.db")
    with database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = _tools(tmp_path)
    argv = [
        "--tools", str(path), "--database-url", database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    assert cli.main([*argv, "--pilot"]) == 0
    before = _catalog(database)
    assert cli.main(argv) == 0
    after = _catalog(database)
    assert {row.id for row in before[Relationship]} <= {row.id for row in after[Relationship]}
    data = {row.id: json.loads(row.data_json) for row in after[CatalogObject]}
    assert "ct-342_ollama" in data
    assert "placement" not in data["ct-342"]


@pytest.mark.parametrize(
    ("rows", "parent", "child"),
    [
        (
            ["Proxmox (London)|Host", "Proxmox (Berlin)|Host", "Demo|CT 101"],
            "host:proxmox", "system:ct-101",
        ),
        (
            ["Proxmox (London)|Host", "Proxmox (Berlin)|Host", "Demo|CT 101"],
            "host:proxmox-2", "system:ct-101",
        ),
        (
            ["Box|Host", "First|CT 101", "Second|LXC 101"],
            "host:box", "system:ct-101",
        ),
        (
            ["Box|Host", "App (East)|Service", "App (West)|Service"],
            "host:box", "service:app-2",
        ),
        (
            ["Box (East)|Host", "Box 2|Host", "Box (West)|Host", "App|System"],
            "host:box-2", "system:app",
        ),
    ],
)
def test_explicit_placement_rejects_order_dependent_ids(tmp_path, capsys, rows, parent, child):
    path = tmp_path / "TOOLS.md"
    for order in (rows, rows[::-1]):
        path.write_text(
            "|Name|Type|\n|---|---|\n" + "".join(f"|{row}|\n" for row in order),
            encoding="utf-8",
        )
        assert cli.main(["--tools", str(path), "--hosts", parent, child]) == 1
        assert capsys.readouterr() == ("", "markdown_import_error=invalid_placement\n")


def test_occupied_suffix_ambiguity_is_independent_of_row_order(tmp_path):
    path = tmp_path / "TOOLS.md"
    for order in permutations(("Box (East)", "Box 2", "Box (West)", "Box 3")):
        path.write_text(
            "|Name|Type|\n|---|---|\n"
            + "".join(f"|{label}|Host|\n" for label in order)
            + "|App|System|\n",
            encoding="utf-8",
        )
        with pytest.raises(MarkdownPlacementError):
            build_tools_import_plan(path, placements=[("host:box-3", "system:app")])


def test_occupied_suffix_can_displace_a_nested_id_but_not_jump_a_gap(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|\n|---|---|\n|Box (East)|Host|\n|Box 2|Host|\n"
        "|Box (West)|Host|\n|Box 2 2|Host|\n|Box 4|Host|\n|App|System|\n",
        encoding="utf-8",
    )
    with pytest.raises(MarkdownPlacementError):
        build_tools_import_plan(path, placements=[("host:box-2-2", "system:app")])
    plan = build_tools_import_plan(path, placements=[("host:box-4", "system:app")])
    assert plan.payload["relationships"][0]["from_ref"] == "host:box-4"


@pytest.mark.parametrize(
    ("parent", "child", "stable", "placed", "collisions"),
    [
        ("host:box", "system:app", "App|System", "Box (East)|Host", ["Box (West)|Host"]),
        ("host:box", "system:app", "Box|Host", "App (East)|System", ["App (West)|System"]),
        (
            "host:box-3", "system:app", "App|System", "Box 3|Host",
            ["Box (West)|Host", "Box (East)|Host", "Box 2|Host"],
        ),
    ],
    ids=["parent", "child", "occupied-suffix"],
)
def test_reimport_cannot_transfer_an_existing_placement(
    tmp_path, alembic_database, capsys, parent, child, stable, placed, collisions,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    source = f"|Name|Type|Usage|\n|---|---|---|\n|{stable}|stable|\n"
    original = f"|{placed}|original|\n"
    path.write_text(source + original, encoding="utf-8")
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    assert cli.main([*args, "--hosts", parent, child]) == 0
    capsys.readouterr()
    before = _catalog(alembic_database)
    assert [(r.from_ref, r.to_ref) for r in before[Relationship]] == [(parent, child)]

    inserted = "".join(f"|{row}|new|\n" for row in collisions)
    path.write_text(source + inserted + original, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before

    path.write_text(source + "|Another|Host|new|\n" + original, encoding="utf-8")
    assert cli.main(args) == 0
    assert _catalog(alembic_database)[Relationship] == before[Relationship]


@pytest.mark.parametrize(
    ("first", "second", "append"),
    [
        ("Grafana", "Prometheus", False),
        ("Grafana", "Prometheus", True),
        ("App (East)", "App (West)", False),
    ],
)
def test_shared_runtime_accepts_repeated_and_appended_services(
    tmp_path, alembic_database, capsys, first, second, append,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    source = f"|Name|Type|\n|---|---|\n|{first}|CT 120|\n"
    if append:
        path.write_text(source, encoding="utf-8")
        assert cli.main(args) == 0
        capsys.readouterr()
    path.write_text(source + f"|{second}|CT 120|\n", encoding="utf-8")
    assert cli.main(args) == 0
    assert f"relationships={1 if append else 2} " in capsys.readouterr().out
    before = _catalog(alembic_database)
    assert len(before[Relationship]) == 2
    assert cli.main(args) == 0
    assert "markdown_import_applied objects=4 relationships=0 " in capsys.readouterr().out
    assert _catalog(alembic_database)[Relationship] == before[Relationship]


@pytest.mark.parametrize("manual_parent", [False, True], ids=["reordered", "placed"])
def test_shared_runtime_cannot_transfer_an_existing_placement(
    tmp_path, alembic_database, capsys, manual_parent,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    source = "|Name|Type|\n|---|---|\n|Box|Host|\n"
    first, second = "|Grafana|CT 120|\n", "|Prometheus|CT 120|\n"
    if manual_parent:
        path.write_text(source + first, encoding="utf-8")
        assert cli.main([*args, "--hosts", "host:box", "system:ct-120"]) == 0
        path.write_text(source + first + second, encoding="utf-8")
    else:
        path.write_text(source + first + second, encoding="utf-8")
        assert cli.main(args) == 0
        path.write_text(source + second + first, encoding="utf-8")
    capsys.readouterr()
    before = _catalog(alembic_database)
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before


@pytest.mark.parametrize(
    ("header", "separator", "error"),
    [
        ("System|Purpose", "---|--", "malformed_table_row line=4 invalid_separator"),
        ("Purpose|Name", ":---:|oops", "malformed_table_row line=4 invalid_separator"),
        ("Other|Columns", "--|:-:", "malformed_table_row line=4 invalid_separator"),
        ("System|Purpose", ":---|---:", "empty_replacement"),
        ("Name|Purpose", ":---:|---|---", "malformed_table_row line=4 expected=2 actual=3"),
    ],
)
def test_adjacent_unknown_columns_cannot_mask_an_empty_replacement(
    tmp_path, capsys, monkeypatch, header, separator, error,
):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        f"|Name|Type|\n|---|---|\n|{header}|\n|{separator}|\n", encoding="utf-8",
    )
    monkeypatch.setattr(cli, "upgrade_database", lambda *_: pytest.fail("unexpected migration"))
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    for flags in ([], ["--apply", "--create-schema", "--owner-login", SEED_OWNER_LOGIN]):
        assert cli.main(["--tools", str(path), "--replace", *flags]) == 1
        assert capsys.readouterr() == ("", f"markdown_import_error={error}\n")


@pytest.mark.parametrize(
    ("first", "second", "port"),
    [
        ("App.API", "App-API", 8443),
        ("App (East)", "App (West)", 8443),
        ("App (East)", "App (West)", 8080),
        ("App", "App", 8443),
    ],
)
def test_colliding_service_slugs_cannot_exchange_existing_identities(
    tmp_path, alembic_database, capsys, first, second, port,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    header = "|Name|Type|IP:Port|\n|---|---|---|\n"
    original = f"|{first}|CT 120|192.0.2.10:8080|\n"
    appended = f"|{second}|CT 120|192.0.2.10:{port}|\n"
    for rows in (original, original + appended, original + appended):
        path.write_text(header + rows, encoding="utf-8")
        assert cli.main(args) == 0
    capsys.readouterr()
    before = _catalog(alembic_database)
    assert len(before[Relationship]) == 2
    assert len(before[ObjectGrant]) == 4
    path.write_text(header + appended + original, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before


@pytest.mark.parametrize("legacy", [False, True])
def test_shrinking_collision_group_cannot_reassign_hosted_services(
    tmp_path, alembic_database, capsys, legacy,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    header = "|Name|Type|IP:Port|\n|---|---|---|\n"
    east = "|App (East)|CT 120|192.0.2.10:8080|\n"
    west = "|App (West)|CT 120|192.0.2.10:8443|\n"
    north = "|App (North)|CT 120|192.0.2.10:8081|\n"
    path.write_text(header + east + west, encoding="utf-8")
    assert cli.main(args) == 0
    capsys.readouterr()
    if legacy:
        with alembic_database.sessions() as session:
            services = select(CatalogObject).where(CatalogObject.kind == "service")
            for row in session.scalars(services):
                data = json.loads(row.data_json)
                del data["import_notes"]["source_entry_fingerprint"]
                row.data_json = json.dumps(data)
            session.commit()
    before = _catalog(alembic_database)
    path.write_text(header + west, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before

    # Omitting the last row is safe: neither existing pair changes identity.
    for rows in (east, east + west, east + west + north):
        path.write_text(header + rows, encoding="utf-8")
        assert cli.main(args) == 0
        after = _catalog(alembic_database)
        expected = {"ct-120": 8080, "ct-120-2": 8443}
        if north in rows:
            expected["ct-120-3"] = 8081
        assert {(r.from_ref, r.to_ref) for r in after[Relationship]} == {
            (f"system:{runtime}", f"service:{runtime}_app") for runtime in expected
        }
        assert {
            row.id: [e["port"] for e in json.loads(row.data_json)["endpoints"]]
            for row in after[CatalogObject] if row.kind == "service"
        } == {f"{runtime}_app": [port] for runtime, port in expected.items()}
        assert set(before[ObjectGrant]) <= set(after[ObjectGrant])


def test_shrinking_collision_group_cannot_duplicate_a_service_at_a_vacated_runtime(
    tmp_path, alembic_database, capsys,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    header = "|Name|Type|\n|---|---|\n"
    west = "|App (West)|CT 120|\n"
    path.write_text(header + "|Other|CT 120|\n|App (East)|CT 120|\n" + west, encoding="utf-8")
    assert cli.main(args) == 0
    capsys.readouterr()
    before = _catalog(alembic_database)
    # No ct-120_app exists, but West is already bound to ct-120-3_app.
    path.write_text(header + west, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before


def test_unique_hosted_service_allows_endpoint_updates(tmp_path, alembic_database):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    for port in (8080, 8443):
        path.write_text(
            "|Name|Type|IP:Port|\n|---|---|---|\n"
            f"|App|CT 120|192.0.2.10:{port}|\n|Other|CT 120|192.0.2.10:8081|\n"
            "|App|CT 121|192.0.2.11:8080|\n",
            encoding="utf-8",
        )
        assert cli.main([
            "--tools", str(path), "--database-url", alembic_database.database_url,
            "--apply", "--owner-login", SEED_OWNER_LOGIN,
        ]) == 0
        with alembic_database.sessions() as session:
            app = session.get(CatalogObject, "ct-120_app")
            assert json.loads(app.data_json)["endpoints"][0]["port"] == port


def test_existing_colliding_services_without_fingerprints_require_a_matching_projection(
    tmp_path, alembic_database, capsys,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    header = "|Name|Type|IP:Port|\n|---|---|---|\n"
    first = "|App (East)|CT 120|192.0.2.10:8080|\n"
    second = "|App (West)|CT 120|192.0.2.10:8443|\n"
    path.write_text(header + first + second, encoding="utf-8")
    assert cli.main(args) == 0
    capsys.readouterr()
    # Model the previous service format, before source fingerprints were kept.
    with alembic_database.sessions() as session:
        for row in session.scalars(select(CatalogObject).where(CatalogObject.kind == "service")):
            data = json.loads(row.data_json)
            data["import_notes"].pop("source_entry_fingerprint", None)
            row.data_json = json.dumps(data, sort_keys=True)
        session.commit()
    before = _catalog(alembic_database)
    path.write_text(header + second + first, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before
    path.write_text(header + first + second, encoding="utf-8")
    assert cli.main(args) == 0
    assert _catalog(alembic_database)[ObjectGrant] == before[ObjectGrant]


@pytest.mark.parametrize(
    ("headings", "separator"),
    [
        ("Owner|Department|Team", "---|---|oops"),
        ("System|Purpose|Team", "---|--|oops"),
        ("Owner|Department|Team", "oops|:---:|--"),
    ],
)
@pytest.mark.parametrize("apply", [False, True])
def test_adjacent_damaged_separator_cannot_create_replacement_records(
    tmp_path, capsys, monkeypatch, headings, separator, apply,
):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        f"|Name|Type|Usage|\n|---|---|---|\n|{headings}|\n|{separator}|\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "upgrade_database", lambda *_: pytest.fail("unexpected migration"))
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    args = ["--tools", str(path), "--replace"]
    if apply:
        args.extend(["--apply", "--create-schema", "--owner-login", SEED_OWNER_LOGIN])
    assert cli.main(args) == 1
    assert capsys.readouterr() == (
        "", "markdown_import_error=malformed_table_row line=4 invalid_separator\n"
    )


@pytest.mark.parametrize(
    ("header", "adjacent", "damaged"),
    [
        ("Name|Type|Usage", "Owner|Department|Team", "---|oops|bad"),
        ("Name|Type|Usage|Notes", "Owner|Department|Team|Region", "---|---|oops|bad"),
        ("Name|Type|Usage", "System|Purpose|Team", "-|oops|bad"),
        ("Name|Type|Usage|Ref|Skill", "A|B|C|D|E", "oops|bad|:---:|---|--"),
        ("Status|Typ|System|Nutzung|Ref|Skill", "A|B|C|D|E|F", "oops|:---:|bad|x|y|z"),
        ("Status|Typ|System|Nutzung|Ref|Skill", "A|B|C|D|E|F", "oops|bad|--|x|y|z"),
        (
            "System|Typ|IP:Port|Status|Access|Auth|Nutzung|Ref|Skill",
            "A|B|C|D|E|F|G|H|I",
            "---|---|---|---|oops|bad|x|y|z",
        ),
    ],
)
@pytest.mark.parametrize("apply", [False, True])
def test_adjacent_damaged_inventory_identity_stops_replacement(
    tmp_path, capsys, monkeypatch, header, adjacent, damaged, apply,
):
    path = tmp_path / "TOOLS.md"
    separator = "|---" * len(header.split("|")) + "|"
    path.write_text(
        f"|{header}|\n{separator}\n|{adjacent}|\n|{damaged}|\n", encoding="utf-8",
    )
    monkeypatch.setattr(cli, "upgrade_database", lambda *_: pytest.fail("unexpected migration"))
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    args = ["--tools", str(path), "--replace"]
    if apply:
        args.extend(["--apply", "--create-schema", "--owner-login", SEED_OWNER_LOGIN])
    assert cli.main(args) == 1
    assert capsys.readouterr() == (
        "", "markdown_import_error=malformed_table_row line=4 invalid_separator\n"
    )


@pytest.mark.parametrize(
    ("header", "row", "ignored_id"),
    [
        ("Name|Activity", "Daily backup|-", "daily-backup"),
        ("Name|Zeitplan|Ref", "Manual job||-", "manual-job"),
        ("System|Typ|Ref", "|Service|-", None),
        (
            "System|Typ|IP:Port|Status|Access|Auth|Nutzung|Ref|Skill",
            "Draft|||||||-|-",
            "draft",
        ),
    ],
)
def test_tools_placeholders_remain_data_on_reimport(tmp_path, header, row, ignored_id):
    path = tmp_path / "TOOLS.md"
    separator = "|---" * len(header.split("|")) + "|"
    path.write_text(
        f"|{header}|\n{separator}\n|{row}|\n"
        "|Name|Type|Usage|\n|---|---|---|\n|Box|Host|---|\n",
        encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert plan.source_rows == 2
    assert [obj["id"] for obj in plan.payload["objects"]] == ["box"]
    expected = {"box": "operational"}
    if ignored_id:
        expected[ignored_id] = "ignored"
    assert {e.entry_id: e.classification for e in plan.coverage_snapshot.entries} == expected
    repeated = build_tools_import_plan(path, previous_snapshot=plan.coverage_snapshot)
    assert repeated.coverage_snapshot.digest == plan.coverage_snapshot.digest


def test_adjacent_non_inventory_header_is_not_a_replacement_record(tmp_path, capsys):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|Usage|\n|---|---|---|\n|Owner|Department|Team|\n"
        "|---|---|---|\n|Someone|Sales|West|\n",
        encoding="utf-8",
    )
    assert cli.main(["--tools", str(path), "--replace"]) == 1
    assert capsys.readouterr() == ("", "markdown_import_error=empty_replacement\n")


@pytest.mark.parametrize(
    ("headings", "rows", "label"),
    [
        ("Name|Type|Usage", "|Type|System|Font management|\n|Mail|Service|Inbox|\n", "Type"),
        ("Nutzung|System|Typ", "|Fonts|Typ|System|\n|Inbox|Mail|Service|\n", "Typ"),
        ("Name|Type|Usage", "|System|System|Type|\n|Mail|Service|Inbox|\n", "System"),
    ],
)
def test_type_heading_words_can_be_inventory_values(tmp_path, headings, rows, label):
    path = tmp_path / "TOOLS.md"
    path.write_text(f"|{headings}|\n|---|---|---|\n{rows}", encoding="utf-8")
    plan = build_tools_import_plan(path)
    assert [(obj["kind"], obj["label"]) for obj in plan.payload["objects"]] == [
        ("system", label), ("service", "Mail"),
    ]


def test_heading_names_and_dashes_in_data_are_not_table_boundaries(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|Usage|\n|---|---|---|\n|App|System|demo|\n|Box|Host|---|\n"
        "|Name|Host|Auth|\n|Status|System|ok|\n## Notes | --- | More\n",
        encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert [obj["id"] for obj in plan.payload["objects"]] == ["app", "box", "name", "status"]


def test_adjacent_type_header_still_requires_a_separator(tmp_path, capsys):
    path = tmp_path / "TOOLS.md"
    path.write_text("|Name|Type|\n|---|---|\n|Typ|System|\n", encoding="utf-8")
    assert cli.main(["--tools", str(path), "--replace"]) == 1
    assert capsys.readouterr() == (
        "", "markdown_import_error=malformed_table_row line=3 missing_separator\n"
    )


def test_heading_names_are_data_unless_followed_by_a_separator(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|\n|:---|---:|\n|Auth|System|\n|Status|System|\n|System|Host|\n|Name|Service|\n"
        "|Purpose|System|Typ|\n|:---:|---|---:|\n|detail|Box|Host|\n",
        encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert plan.source_rows == 5
    assert [(obj["kind"], obj["id"]) for obj in plan.payload["objects"]] == [
        ("system", "auth"), ("system", "status"), ("host", "system"),
        ("service", "name"), ("host", "box"),
    ]


@pytest.mark.parametrize(
    "second_header",
    [
        "Name|Type", "System|Typ", "Type|Name",
        "Name|Classification", "System|Status", "Entry ID|Name",
    ],
)
def test_adjacent_inventory_header_requires_its_own_separator(
    tmp_path, capsys, monkeypatch, second_header,
):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        f"|Name|Type|\n|---|---|\n|{second_header}|\n|---|--|\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "upgrade_database", lambda *_: pytest.fail("unexpected migration"))
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    for flags in ([], ["--apply", "--create-schema", "--owner-login", SEED_OWNER_LOGIN]):
        assert cli.main(["--tools", str(path), "--replace", *flags]) == 1
        assert capsys.readouterr() == (
            "", "markdown_import_error=malformed_table_row line=4 invalid_separator\n"
        )


def test_adjacent_valid_inventory_tables_import_only_their_data_rows(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|\n|---|---|\n|App|System|\n"
        "|Typ|System|\n|---|---|\n|Host|Box|\n",
        encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert plan.source_rows == 2
    assert [(obj["kind"], obj["id"]) for obj in plan.payload["objects"]] == [
        ("system", "app"), ("host", "box"),
    ]


@pytest.mark.parametrize("bad_header", ["Name | Type |", "| Name | Type", "Name | Type"])
def test_malformed_second_header_preserves_inventory_and_snapshot(
    tmp_path, alembic_database, capsys, bad_header,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = _tools(tmp_path)
    args = ["--tools", str(path), "--database-url", alembic_database.database_url]
    replace = ["--apply", "--replace", "--owner-login", SEED_OWNER_LOGIN]
    assert cli.main([*args, *replace]) == 0
    assert cli.main([*args, "--record-coverage"]) == 0
    capsys.readouterr()
    before = _catalog(alembic_database)
    with alembic_database.sessions() as session:
        snapshot = load_current_snapshot(session)
        assert snapshot is not None

    first = "|System|Typ|\n|---|---|\n|Box|Host|\n\n"
    second = "\n|---|---|\n|Demo|Service|\n"
    path.write_text(first + bad_header + second, encoding="utf-8")
    for flags in ([], ["--replace"], ["--record-coverage"], replace):
        assert cli.main([*args, *flags]) == 1
        assert capsys.readouterr() == (
            "", "markdown_import_error=malformed_table_row line=5 missing_outer_pipe\n"
        )
        assert _catalog(alembic_database) == before
        with alembic_database.sessions() as session:
            assert load_current_snapshot(session) == snapshot

    path.write_text(first + "| Name | Type |" + second, encoding="utf-8")
    assert cli.main([*args, *replace]) == 0
    assert {row.id for row in _catalog(alembic_database)[CatalogObject]} == {"box", "demo"}


def test_prose_between_inventory_tables_is_not_a_header(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|\n|---|---|\n|Box|Host|\n\n"
        "Name | Type | Usage are shown below.\n\n"
        "|System|Typ|\n|---|---|\n|Demo|Service|\n",
        encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert [obj["id"] for obj in plan.payload["objects"]] == ["box", "demo"]


@pytest.mark.parametrize("separator", ["|---|oops|", "|---|---", ""])
def test_malformed_separator_cannot_hide_part_of_a_replacement(tmp_path, capsys, separator):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|System|Typ|\n|---|---|\n|Valid|Host|\n\n"
        f"|Name|Type|\n{separator}\n|Missing|Service|\n",
        encoding="utf-8",
    )
    assert cli.main(["--tools", str(path), "--replace"]) == 1
    assert capsys.readouterr() == (
        "", "markdown_import_error=malformed_table_row line=6 invalid_separator\n"
    )


@pytest.mark.parametrize(
    "source",
    ["", "|Name|Type|Classification|\n|---|---|---|\n|Old|Service|historical|\n"],
)
def test_empty_replacement_fails_before_schema_or_catalog_work(
    tmp_path, capsys, monkeypatch, source,
):
    path = tmp_path / "TOOLS.md"
    path.write_text(source, encoding="utf-8")
    monkeypatch.setattr(cli, "upgrade_database", lambda *_: pytest.fail("unexpected migration"))
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    args = ["--tools", str(path)]
    assert cli.main(args) == 0
    assert "objects=0" in capsys.readouterr().out
    for flags in ([], ["--apply", "--create-schema", "--owner-login", SEED_OWNER_LOGIN]):
        assert cli.main([*args, "--replace", *flags]) == 1
        assert capsys.readouterr() == ("", "markdown_import_error=empty_replacement\n")


@pytest.mark.parametrize("changed", ["", "|Name|Type|\n|---|---|\n|Different|Host|\n"])
@pytest.mark.parametrize(
    ("flags", "service_id"),
    [
        (["--hosts", "host:fabrik", "system:ct-342"], "ct-342_ollama-fabrik"),
        (["--pilot"], "ct-342_ollama"),
    ],
)
def test_replace_applies_only_the_displayed_plan(
    tmp_path, alembic_database, capsys, monkeypatch, changed, flags, service_id,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        upsert_object(
            session,
            CatalogObjectIn(id="old", kind="host", label="Old", data={"schema_version": 1}),
        )
        session.commit()
    path = _tools(tmp_path)
    original = cli.build_engine

    def change_file_after_preview(url):
        path.write_text(changed, encoding="utf-8")
        return original(url)

    monkeypatch.setattr(cli, "build_engine", change_file_after_preview)
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--replace", "--owner-login", SEED_OWNER_LOGIN, *flags,
    ]
    assert cli.main(args) == 0
    output = capsys.readouterr().out
    assert "markdown_import_plan source_rows=3 objects=4" in output
    assert "markdown_import_applied objects=4 relationships=2" in output
    catalog = _catalog(alembic_database)
    assert {row.id for row in catalog[CatalogObject]} == {
        "fabrik", "ct-342", service_id, "pending",
    }
    assert {row.from_ref for row in catalog[Relationship]} == {"host:fabrik", "system:ct-342"}


@pytest.mark.parametrize(
    ("kind", "object_id", "flags"),
    [
        ("host", "fabrik", ["--pilot"]),
        ("system", "ct-342", []),
        ("host", "fabrik", ["--hosts", "host:fabrik", "system:ct-342"]),
    ],
)
def test_protected_parent_cannot_leave_children_without_planned_edges(
    tmp_path, alembic_database, capsys, kind, object_id, flags,
):
    with alembic_database.sessions() as session:
        owner = ensure_seed_owner(session)
        upsert_object(
            session,
            CatalogObjectIn(id=object_id, kind=kind, label="Managed", data={"schema_version": 1}),
        )
        assign_initial_owner(
            session, object_id=object_id, owner_principal_id=owner, created_by_principal_id=owner,
        )
        session.commit()
    before = _catalog(alembic_database)
    args = [
        "--tools", str(_tools(tmp_path)), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN, *flags,
    ]
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before


def test_applied_unresolved_count_includes_preserved_placements(
    tmp_path, alembic_database, capsys,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    args = [
        "--tools", str(_tools(tmp_path)), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    assert cli.main([*args, "--pilot"]) == 0
    capsys.readouterr()
    with alembic_database.sessions() as session:
        upsert_object(
            session,
            CatalogObjectIn(id="fabrik", kind="host", label="Managed", data={"schema_version": 1}),
        )
        session.commit()
    before = _catalog(alembic_database)
    assert cli.main([*args, "--pilot"]) == 0
    assert _catalog(alembic_database) == before
    assert cli.main(args) == 0
    output = capsys.readouterr().out
    assert "unassigned=system:ct-342" in output
    assert "unassigned=system:pending" in output
    assert output.splitlines()[-1].endswith("unresolved_placements=1")


@pytest.mark.parametrize(
    ("column", "value", "kind"),
    [
        ("Auth", "`credential_reference:private-note`", "CT 101"),
        ("Access/Auth", "credential_reference:private-note", "Host"),
        ("Access", "Web, credential_reference:private-note", "Service"),
        ("Usage", "credential_reference:private-note", "System"),
        ("Ref", "[Details](credential_reference:private-note)", "Service"),
    ],
)
def test_typed_credential_notes_fail_during_planning_without_values(
    tmp_path, capsys, monkeypatch, column, value, kind,
):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        f"|Name|Type|IP:Port|{column}|\n|---|---|---|---|\n"
        f"|Demo|{kind}|192.0.2.1:443|{value}|\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    for flags in ([], ["--apply", "--replace", "--owner-login", SEED_OWNER_LOGIN]):
        assert cli.main(["--tools", str(path), *flags]) == 1
        assert capsys.readouterr() == ("", "markdown_import_error=invalid_payload\n")


@pytest.mark.parametrize(
    ("header", "adjacent", "damaged"),
    [
        ("Name|Type|Usage|Notes", "Owner|Department|Team|Region", "oops|bad|---|---"),
        ("Name|Type|Usage|Notes", "Owner|Department|Team|Region", "oops|bad|:---:|---:"),
        ("Name|Type|Usage|Notes", "Owner|Department|Team|Region", "oops|bad|:---:|-"),
        ("Name|Type|Usage|Ref|Skill", "A|B|C|D|E", "oops|bad|:---:|---|-"),
        ("Name|Type|Usage|Ref|Skill", "A|B|C|D|E", "oops|bad|:---:|---| "),
        ("Status|Typ|System|Nutzung|Ref|Skill", "A|B|C|D|E|F", "---|oops|bad|---|---|-"),
        ("Status|Typ|System|Nutzung|Ref|Skill", "A|B|C|D|E|F", "---|oops|bad|---|---|x"),
        (
            "System|Typ|IP:Port|Status|Access|Auth|Nutzung|Ref|Skill",
            "A|B|C|D|E|F|G|H|I",
            "oops|bad|---|---|---|---| - | - | - ",
        ),
    ],
)
def test_damaged_detail_markers_stop_preview_and_apply(
    tmp_path, capsys, monkeypatch, header, adjacent, damaged,
):
    path = tmp_path / "TOOLS.md"
    separator = "|---" * len(header.split("|")) + "|"
    path.write_text(
        f"|{header}|\n{separator}\n|{adjacent}|\n|{damaged}|\n", encoding="utf-8",
    )
    monkeypatch.setattr(cli, "upgrade_database", lambda *_: pytest.fail("unexpected migration"))
    monkeypatch.setattr(cli, "build_engine", lambda *_: pytest.fail("unexpected database"))
    for extra in ([], ["--apply", "--create-schema", "--owner-login", SEED_OWNER_LOGIN]):
        assert cli.main(["--tools", str(path), "--replace", *extra]) == 1
        assert capsys.readouterr() == (
            "", "markdown_import_error=malformed_table_row line=4 invalid_separator\n"
        )


def test_damaged_detail_markers_leave_existing_catalog_intact(
    tmp_path, alembic_database, capsys,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = _tools(tmp_path)
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    assert cli.main(args) == 0
    capsys.readouterr()
    before = _catalog(alembic_database)
    assert all(before.values())
    path.write_text(
        "|Name|Type|Usage|Notes|\n|---|---|---|---|\n"
        "|Owner|Department|Team|Region|\n|oops|bad|---|---|\n",
        encoding="utf-8",
    )
    result = cli.main([*args, "--replace"])
    assert _catalog(alembic_database) == before
    assert result == 1
    assert capsys.readouterr() == (
        "", "markdown_import_error=malformed_table_row line=4 invalid_separator\n"
    )


def test_plain_detail_marker_with_placeholders_is_data(tmp_path):
    path = tmp_path / "TOOLS.md"
    path.write_text(
        "|Name|Type|Usage|Notes|Ref|Skill|\n|---|---|---|---|---|---|\n"
        "|Box|Host|---|-||-|\n",
        encoding="utf-8",
    )
    plan = build_tools_import_plan(path)
    assert plan.source_rows == 1
    assert [obj["id"] for obj in plan.payload["objects"]] == ["box"]


@pytest.mark.parametrize(
    ("legacy", "first", "second"),
    [
        (False, "192.0.2.10:8080", "192.0.2.11:8443"),
        # SSH and SMB are recorded only on the two runtimes.
        (True, "192.0.2.10:22", "192.0.2.11:445"),
        # Neither the qualifier nor the hostname survives legacy projection.
        (True, "east.lan:8080", "west.lan:8443"),
    ],
)
def test_shrink_checks_verified_sibling_and_legacy_runtime(
    tmp_path, alembic_database, capsys, legacy, first, second,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    header = "|Name|Type|IP:Port|\n|---|---|---|\n"
    east = f"|App (East)|CT 120|{first}|\n"
    west = f"|App (West)|CT 120|{second}|\n"
    path.write_text(header + east + west, encoding="utf-8")
    assert cli.main(args) == 0
    with alembic_database.sessions() as session:
        if legacy:
            services = select(CatalogObject).where(CatalogObject.kind == "service")
            for row in session.scalars(services):
                data = json.loads(row.data_json)
                del data["import_notes"]["source_entry_fingerprint"]
                row.data_json = json.dumps(data)
        else:
            # Verification protects the row from writes but retains its source.
            row = session.get(CatalogObject, "ct-120-2_app")
            provenance = json.loads(row.provenance_json)
            provenance["manual_override"] = True
            row.provenance_json = json.dumps(provenance)
        session.commit()
    capsys.readouterr()
    before = _catalog(alembic_database)
    path.write_text(header + west, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before
    path.write_text(header + east + west, encoding="utf-8")
    assert cli.main(args) == 0
    assert _catalog(alembic_database)[ObjectGrant] == before[ObjectGrant]

@pytest.mark.parametrize(
    "change", ["service", "runtime", "three_to_two", "manual_service", "manual_third"],
)
def test_shrink_rejects_unverifiable_legacy_survivor(
    tmp_path, alembic_database, capsys, change,
):
    with alembic_database.sessions() as session:
        ensure_seed_owner(session)
        session.commit()
    path = tmp_path / "TOOLS.md"
    args = [
        "--tools", str(path), "--database-url", alembic_database.database_url,
        "--apply", "--owner-login", SEED_OWNER_LOGIN,
    ]
    header = "|Name|Type|IP:Port|\n|---|---|---|\n"
    east = "|App (East)|CT 120|east.example.test:8080|\n"
    survivors = "|App (West)|CT 120|west.example.test:8443|\n"
    if change in {"three_to_two", "manual_third"}:
        survivors += "|App (North)|CT 120|north.example.test:8081|\n"
    path.write_text(header + east + survivors, encoding="utf-8")
    assert cli.main(args) == 0
    with alembic_database.sessions() as session:
        for row in session.scalars(select(CatalogObject)):
            data = json.loads(row.data_json)
            if row.kind == "service":
                del data["import_notes"]["source_entry_fingerprint"]
            if (change == "manual_service" and row.id == "ct-120-2_app") or (
                change == "manual_third" and row.id == "ct-120-3_app"
            ):
                # Older UI edits replaced the provenance, not the import notes.
                row.provenance_json = dump_provenance(manual_provenance())
                row.summary = "Edited before upgrade"
            if (change == "service" and row.id == "ct-120-2_app") or (
                change == "runtime" and row.id == "ct-120-2"
            ):
                if change == "service":
                    row.summary = "Manually edited service"
                else:
                    data["related_services"] = []
                provenance = json.loads(row.provenance_json)
                provenance["manual_override"] = True
                row.provenance_json = json.dumps(provenance)
            row.data_json = json.dumps(data)
        session.commit()
    capsys.readouterr()
    before = _catalog(alembic_database)
    path.write_text(header + survivors, encoding="utf-8")
    assert cli.main(args) == 1
    assert capsys.readouterr().err == "markdown_import_error=invalid_placement\n"
    assert _catalog(alembic_database) == before


@pytest.mark.parametrize("convert", [False, True])
def test_existing_hosted_sibling_is_not_a_split(inventory, alembic_database, convert):
    path, args, apply, owner = inventory
    header = "|Name|Type|\n|---|---|\n"
    sibling = "|App (Local)|CT 120|\n"
    path.write_text(header + "|App (Cloud)|Service|\n" + sibling, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    replacement = "|App (Cloud)|CT 121|\n" if convert else ""
    path.write_text(header + replacement + sibling, encoding="utf-8")
    for _ in range(2):
        assert cli.main([*args, *apply]) == 0
        after = _catalog(alembic_database)
        expected = {"ct-120", "ct-120_app"} | ({"ct-121", "ct-121_app"} if convert else {"app"})
        assert {obj.id for obj in after[CatalogObject]} == expected
        assert {(g.object_id, g.principal_id) for g in after[ObjectGrant]} == {
            (object_id, owner) for object_id in expected
        }


@pytest.mark.parametrize("field", ["IP:Port", "Ort"])
def test_network_destination_changes_coverage(inventory, capsys, field):
    path, args, apply, _ = inventory
    header = f"|Name|Type|{field}|Access|\n|---|---|---|---|\n"
    row = "|Demo|Service|[Web UI](https://a.example/app)|Web|\n"
    path.write_text(header + row, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    assert cli.main([*args, "--record-coverage"]) == 0
    assert '"mapped_current":1' in capsys.readouterr().out
    path.write_text(header + row.replace("a.example", "b.example"), encoding="utf-8")
    assert cli.main([*args, "--record-coverage"]) == 0
    assert '"source_changed_since_import":1' in capsys.readouterr().out


def test_legacy_network_link_requires_matching_pair(inventory, alembic_database):
    path, args, apply, _ = inventory
    header = "|Name|Type|IP:Port|Access|\n|---|---|---|---|\n"
    row = "|Demo|CT 120|[Web UI](https://a.example/app)|Web|\n"
    other = row.replace("a.example", "b.example")
    path.write_text(header + row + other, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        service = session.get(CatalogObject, "ct-120_demo")
        data = json.loads(service.data_json)
        current = data["import_notes"]["source_entry_fingerprint"]
        data["import_notes"]["source_entry_fingerprint"] = content_fingerprint([
            {"Name": "Demo", "Type": "CT 120", "IP:Port": "Web UI", "Access": "Web"},
        ])
        service.data_json = json.dumps(data)
        session.commit()
    before = _catalog(alembic_database)
    for changed in (row.replace("a.example", "c.example"), "|Demo|CT 120|Web UI|Web|\n"):
        path.write_text(header + changed + other, encoding="utf-8")
        assert cli.main([*args, *apply]) == 1
        assert _catalog(alembic_database) == before
    path.write_text(header + row + other, encoding="utf-8")
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        data = json.loads(session.get(CatalogObject, "ct-120_demo").data_json)
        assert data["import_notes"]["source_entry_fingerprint"] == current


@pytest.mark.parametrize("case", ["upgrade", "edited_service", "edited_runtime"])
def test_collision_replay_preserves_source_identity(inventory, alembic_database, case):
    path, args, apply, _ = inventory
    path.write_text(
        "|Name|Type|IP:Port|Access|\n|---|---|---|---|\n"
        "|App (East)|CT 120|192.0.2.10:22 · 192.0.2.20:8080|SSH · Web|\n"
        "|App (West)|CT 120|192.0.2.11:22 · 192.0.2.21:8080|SSH · Web|\n",
        encoding="utf-8",
    )
    assert cli.main([*args, *apply]) == 0
    with alembic_database.sessions() as session:
        service = session.get(CatalogObject, "ct-120_app")
        runtime = session.get(CatalogObject, "ct-120")
        data = json.loads(service.data_json)
        host = json.loads(runtime.data_json)
        if case == "upgrade":
            # Older versions inferred every endpoint from the first address.
            data["endpoints"][0]["url"] = "http://192.0.2.10:8080"
            data["access_methods"][0]["endpoint"] = "http://192.0.2.10:8080"
            del host["ports"][0]["ip"]
        else:
            edited = service if case == "edited_service" else runtime
            provenance = json.loads(edited.provenance_json)
            provenance["manual_override"] = True
            edited.provenance_json = json.dumps(provenance)
            if edited is service:
                data["endpoints"] = []
            else:
                host["ports"] = []
        service.data_json = json.dumps(data)
        runtime.data_json = json.dumps(host)
        session.commit()
    before = _catalog(alembic_database)
    for _ in range(2):
        assert cli.main([*args, *apply]) == 0
        after = _catalog(alembic_database)
        assert after[ObjectGrant] == before[ObjectGrant]
        assert after[Relationship] == before[Relationship]
        objects = {row.id: json.loads(row.data_json) for row in after[CatalogObject]}
        if case == "upgrade":
            assert objects["ct-120"]["ports"][0]["ip"] == "192.0.2.10"
            app = objects["ct-120_app"]
            assert app["endpoints"][0]["url"] == "http://192.0.2.20:8080"
            assert app["access_methods"][0]["endpoint"] == "http://192.0.2.20:8080"
        elif case == "edited_service":
            assert objects["ct-120_app"] == data
        else:
            assert objects["ct-120"] == host
