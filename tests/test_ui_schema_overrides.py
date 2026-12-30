from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.domain import ui_schema
from blockwart.domain.ui_schema import (
    UI_SCHEMAS,
    apply_schema_overrides_migration,
    build_schema_overrides_migration_plan,
    load_editable_schema_settings,
    save_editable_schema_settings,
)


def _editable_settings(kind: str) -> tuple[list[str], dict[str, dict[str, object]]]:
    settings = load_editable_schema_settings(kind)
    fields = {
        str(field["key"]): {
            "labels": dict(field["localized_labels"]),
            "placeholders": dict(field["localized_placeholders"]),
            "required": bool(field["required"]),
            "visible_in_detail": bool(field["visible_in_detail"]),
        }
        for field in settings["fields"]
    }
    return list(settings["field_order"]), fields


def _temporary_files(path: Path) -> list[Path]:
    return list(path.parent.glob(f".{path.name}.*.tmp"))


def test_schema_override_write_round_trips_semantically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override_path = tmp_path / "ui_schema_overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(override_path))
    field_order, fields = _editable_settings("system")
    fields["hardware_storage"]["labels"] = {
        "en": "Persisted disk",
        "de": "Persistierter Speicher",
    }

    save_editable_schema_settings("system", field_order=field_order, fields=fields)

    payload = json.loads(override_path.read_text(encoding="utf-8"))
    reloaded = load_editable_schema_settings("system")
    labels = {
        str(field["key"]): dict(field["localized_labels"])
        for field in reloaded["fields"]
    }
    assert payload == {
        "version": 2,
        "kinds": {
            "system": {
                "field_order": field_order,
                "fields": fields,
            }
        },
    }
    assert labels["hardware_storage"] == {
        "en": "Persisted disk",
        "de": "Persistierter Speicher",
    }
    assert _temporary_files(override_path) == []


def test_schema_override_replace_failure_preserves_previous_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override_path = tmp_path / "ui_schema_overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(override_path))
    field_order, fields = _editable_settings("system")
    fields["hardware_storage"]["labels"] = {"en": "Old disk"}
    save_editable_schema_settings("system", field_order=field_order, fields=fields)
    previous = override_path.read_bytes()
    fields["hardware_storage"]["labels"] = {"en": "New disk"}

    def fail_replace(source: str | Path, target: str | Path) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr(os, "replace", fail_replace)

    with pytest.raises(OSError, match="injected replace failure"):
        save_editable_schema_settings("system", field_order=field_order, fields=fields)

    assert override_path.read_bytes() == previous
    assert _temporary_files(override_path) == []


def test_schema_override_serialization_is_validated_before_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override_path = tmp_path / "ui_schema_overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(override_path))
    field_order, fields = _editable_settings("system")
    save_editable_schema_settings("system", field_order=field_order, fields=fields)
    previous = override_path.read_bytes()
    monkeypatch.setattr(ui_schema.json, "dumps", lambda *args, **kwargs: '{"version":1')

    with pytest.raises(ValueError, match="invalid JSON"):
        save_editable_schema_settings("system", field_order=field_order, fields=fields)

    assert override_path.read_bytes() == previous
    assert _temporary_files(override_path) == []


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ('{"version": 1, "kinds":', "invalid JSON"),
        ('{"version": 3, "kinds": {}}', "unsupported version"),
        ('{"version": 1, "kinds": []}', "kinds must be an object"),
        (
            '{"version": 1, "kinds": {"unknown": {}}}',
            "unknown schema kind",
        ),
    ],
)
def test_corrupt_schema_override_file_fails_diagnostically(
    payload: str,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override_path = tmp_path / "ui_schema_overrides.json"
    override_path.write_text(payload, encoding="utf-8")
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(override_path))

    with pytest.raises(ValueError, match=message):
        load_editable_schema_settings("system")

    assert UI_SCHEMAS["system"].field_overrides == {}


def test_v1_schema_override_migration_is_lossless_and_recoverable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override_path = tmp_path / "ui_schema_overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(override_path))
    field_order = list(UI_SCHEMAS["network"].fields)
    legacy_fields = {
        key: {
            "label": f"Legacy {key}",
            "placeholder": f"Legacy placeholder {key}",
            "required": False,
            "visible_in_detail": True,
        }
        for key in field_order
    }
    original = {
        "version": 1,
        "kinds": {
            "netzwerk": {
                "field_order": field_order,
                "fields": legacy_fields,
            }
        },
    }
    original_bytes = (json.dumps(original, indent=2) + "\n").encode()
    override_path.write_bytes(original_bytes)

    dry_run = build_schema_overrides_migration_plan()

    assert dry_run.source_version == 1
    assert dry_run.target_version == 2
    assert dry_run.changed is True
    assert dry_run.kinds == ("network",)
    assert override_path.read_bytes() == original_bytes

    backup_path = apply_schema_overrides_migration()

    assert backup_path is not None
    assert backup_path.read_bytes() == original_bytes
    assert backup_path.stat().st_mode & 0o777 == 0o600
    migrated = json.loads(override_path.read_text(encoding="utf-8"))
    assert migrated["version"] == 2
    assert set(migrated["kinds"]) == {"network"}
    migrated_label = migrated["kinds"]["network"]["fields"]["primary_name"]["labels"]
    assert migrated_label == {
        "de": "Legacy primary_name",
        "en": "Legacy primary_name",
    }
    assert build_schema_overrides_migration_plan().changed is False
    assert apply_schema_overrides_migration() is None


def test_schema_override_migration_refuses_to_overwrite_existing_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override_path = tmp_path / "ui_schema_overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(override_path))
    field_order = list(UI_SCHEMAS["system"].fields)
    fields = {
        key: {
            "label": key,
            "placeholder": "",
            "required": False,
            "visible_in_detail": True,
        }
        for key in field_order
    }
    override_path.write_text(
        json.dumps(
            {
                "version": 1,
                "kinds": {
                    "system": {
                        "field_order": field_order,
                        "fields": fields,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    backup_path = Path(f"{override_path}.v1.bak")
    backup_path.write_text("existing", encoding="utf-8")

    with pytest.raises(ValueError, match="backup already exists"):
        apply_schema_overrides_migration()

    assert backup_path.read_text(encoding="utf-8") == "existing"
    assert json.loads(override_path.read_text(encoding="utf-8"))["version"] == 1


def _historical_layout(kind: str, added: str, version: int):
    order, fields = _editable_settings(kind)
    order.remove(added)
    fields.pop(added)
    order.reverse()
    if version == 1:
        fields = {
            key: {
                "label": f"Custom {kind} {key}",
                "placeholder": "Example",
                "required": False,
                "visible_in_detail": True,
            }
            for key in order
        }
    else:
        fields["primary_name"]["labels"] = {"en": f"Custom {kind} primary_name"}
    return {"field_order": order, "fields": fields}


@pytest.mark.parametrize("version", [1, 2])
def test_historical_project_override_loads_and_migrates_with_other_kinds(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
    tmp_path,
    monkeypatch,
    version,
):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    additions = {"project": "agent_instructions", "host": "environment"}
    defaults = {kind: _editable_settings(kind)[1][key] for kind, key in additions.items()}
    kinds = {kind: _historical_layout(kind, key, version) for kind, key in additions.items()}
    original = json.dumps({"version": version, "kinds": kinds}).encode()
    path.write_bytes(original)
    _login(root_client, root_state["owner_session"])
    for kind, key in additions.items():
        order, fields = _editable_settings(kind)
        assert order == [*kinds[kind]["field_order"], key]
        assert fields[key] == defaults[kind]
        response = root_client.get(f"/?create_root=1&kind={kind}&lang=en")
        assert response.status_code == 200 and f"Custom {kind} primary_name" in response.text
    plan = build_schema_overrides_migration_plan()
    assert plan.changed and plan.kinds == ("host", "project")
    assert path.read_bytes() == original
    backup = apply_schema_overrides_migration()
    assert backup is not None and backup.read_bytes() == original
    assert backup.stat().st_mode & 0o777 == 0o600
    migrated = path.read_bytes()
    saved = json.loads(migrated)
    assert saved["version"] == 2
    for kind, key in additions.items():
        layout = saved["kinds"][kind]
        assert layout["field_order"] == [*kinds[kind]["field_order"], key]
        assert layout["fields"][key] == defaults[kind]
        if version == 2:
            assert layout["fields"] == {**kinds[kind]["fields"], key: defaults[kind]}
        assert _editable_settings(kind)[1]["primary_name"]["labels"]["en"] == (
            f"Custom {kind} primary_name"
        )
    assert not build_schema_overrides_migration_plan().changed
    assert apply_schema_overrides_migration() is None
    assert path.read_bytes() == migrated


@pytest.mark.parametrize("version", [1, 2])
def test_retired_catalog_layout_does_not_break_other_kinds(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
    tmp_path,
    monkeypatch,
    version,
):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    kinds = {}
    for kind in ("project", "runbook", "decision"):
        if kind == "decision":
            order = ["primary_name", "decision_status", "rationale"]
        else:
            order = list(reversed(UI_SCHEMAS[kind].fields))
            order.insert(1, "related_decisions")
        fields = {}
        for key in order:
            label = f"Saved {kind} {key}"
            fields[key] = {
                "required": False,
                "visible_in_detail": True,
                **(
                    {"label": label, "placeholder": ""}
                    if version == 1
                    else {"labels": {"en": label}, "placeholders": {}}
                ),
            }
        kinds[kind] = {"field_order": order, "fields": fields}
    original = json.dumps({"version": version, "kinds": kinds}).encode()
    path.write_bytes(original)

    _login(root_client, root_state["owner_session"])
    assert root_client.get("/?lang=en").status_code == 200
    assert ui_schema.get_ui_schema("host").kind == "host"
    plan = build_schema_overrides_migration_plan()
    assert plan.changed and plan.kinds == ("project", "runbook")
    assert path.read_bytes() == original
    backup = apply_schema_overrides_migration()
    assert backup is not None and backup.read_bytes() == original
    saved = json.loads(path.read_bytes())
    assert set(saved["kinds"]) == {"project", "runbook"}
    for kind, layout in saved["kinds"].items():
        assert layout["field_order"] == list(reversed(UI_SCHEMAS[kind].fields))
        assert set(layout["fields"]) == set(UI_SCHEMAS[kind].fields)
        assert layout["fields"]["primary_name"]["labels"]["en"] == f"Saved {kind} primary_name"
    assert apply_schema_overrides_migration() is None


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize(("kind", "extra"), [("host", "related_decisions"), ("project", "other")])
def test_retired_layout_migration_still_rejects_unrelated_fields(
    tmp_path, monkeypatch, version, kind, extra
):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    added = "environment" if kind == "host" else "agent_instructions"
    layout = _historical_layout(kind, added, version)
    layout["field_order"].append(extra)
    layout["fields"][extra] = layout["fields"]["primary_name"]
    original = json.dumps({"version": version, "kinds": {kind: layout}}).encode()
    path.write_bytes(original)
    with pytest.raises(ui_schema.SchemaOverridesError, match="field order"):
        apply_schema_overrides_migration()
    assert path.read_bytes() == original


@pytest.mark.parametrize("unexpected", ["unknown", "primary_name", "agent_instructions"])
def test_historical_project_override_rejects_bad_order(tmp_path, monkeypatch, unexpected):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    layout = _historical_layout("project", "agent_instructions", 2)
    layout["field_order"].append(unexpected)
    original = json.dumps({"version": 2, "kinds": {"project": layout}}).encode()
    path.write_bytes(original)
    for check in (lambda: _editable_settings("host"), apply_schema_overrides_migration):
        with pytest.raises(ui_schema.SchemaOverridesError):
            check()
    assert path.read_bytes() == original


def test_historical_project_override_rejects_duplicate_setting_keys(tmp_path, monkeypatch):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    layout = _historical_layout("project", "agent_instructions", 2)
    raw = json.dumps({"version": 2, "kinds": {"project": layout}})
    duplicate = raw.replace('"fields": {', '"fields": {"summary": {}, ')
    path.write_text(duplicate)
    for check in (lambda: _editable_settings("host"), apply_schema_overrides_migration):
        with pytest.raises(ui_schema.SchemaOverridesError):
            check()
    assert path.read_text() == duplicate


def test_browse_scales_by_one_validated_override_snapshot(tmp_path, monkeypatch, alembic_database):
    from collections import Counter

    from benchmarks.catalog import _render, _seed
    from sqlalchemy.orm import Session

    from blockwart.services.queries import query_catalog_browse
    from blockwart.services.read_access import read_access_for_principal

    engine = alembic_database.engine
    actor = _seed(engine, 30)["broad"]
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    order, fields = _editable_settings("system")
    counts = Counter()

    def track(name):
        original = getattr(ui_schema, name)

        def counted(arg):
            counts[name] += 1
            return original(arg)

        monkeypatch.setattr(ui_schema, name, counted)

    track("_read_schema_overrides_document")
    track("_parse_schema_overrides_document")
    for label in ("First disk", "Second disk", None):
        if label:
            fields["hardware_storage"]["labels"]["en"] = label
            save_editable_schema_settings("system", field_order=order, fields=fields)
        else:
            path.unlink()
        counts.clear()
        with Session(engine) as session:
            access = read_access_for_principal(session, actor)
            result = query_catalog_browse(session, access)
            body = _render("browse", access, result)
        assert [obj.id for obj in result.objects[:3]] == ["h0000", "h0001", "h0002"]
        assert result.display_names["y0000"] == "y0000"
        assert (b"First disk" in body) == (label == "First disk")
        assert (b"Second disk" in body) == (label == "Second disk")
        assert counts["_read_schema_overrides_document"] == int(bool(label)), counts
        assert counts["_parse_schema_overrides_document"] == int(bool(label)), counts


def test_rendered_detail_uses_one_fresh_override_snapshot(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    from unittest.mock import patch

    _login(root_client, root_state["owner_session"])
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    order, fields = _editable_settings("host")
    for label in ("First disk", "Second disk", None):
        if label:
            fields["hardware_storage"]["labels"]["en"] = label
            save_editable_schema_settings("host", field_order=order, fields=fields)
        else:
            path.unlink()

        with (
            patch.object(
                ui_schema, "_read_schema_overrides_document",
                wraps=ui_schema._read_schema_overrides_document,
            ) as read,
            patch.object(
                ui_schema, "_parse_schema_overrides_document",
                wraps=ui_schema._parse_schema_overrides_document,
            ) as parse,
        ):
            response = root_client.get("/objects/existing-object?lang=en")
        assert response.status_code == 200
        assert f"<th>{label or 'Storage'}</th>" in response.text
        assert (read.call_count, parse.call_count) == ((1, 1) if label else (0, 0))
