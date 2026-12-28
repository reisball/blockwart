"""Characterize the shared update command before changing the form adapters."""

from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from sqlalchemy import select

from blockwart.db.session import transaction
from blockwart.models import AuditEvent
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import get_object, upsert_object
from blockwart.ui import routes

PATH = "/objects/example"
CASES = {
    "device": (
        {"device": {"category": "sensor", "manufacturer": "Keep", "model": "Old"}},
        {"device_model": "  "},
        {"device": {"category": "sensor", "manufacturer": "Keep"}},
        {"device_model": "A" * 129, "device_manufacturer": "Draft"},
        "Invalid catalog object payload.",
    ),
    "decision": (
        {"decision_status": "proposed", "context": "Old", "rationale": "Remove"},
        {"decision_status": "proposed", "context": " Changed ", "rationale": ""},
        {"decision_status": "proposed", "context": "Changed"},
        {"decision_status": "proposed", "context": "Draft", "review_after": "2027-02-29T13:00Z"},
        "Check Review after:",
    ),
}


def _snapshot(state):
    with state["session_factory"]() as session:
        obj = get_object(session, "example")
        events = session.scalars(
            select(AuditEvent.action)
            .where(AuditEvent.object_id == "example")
            .order_by(AuditEvent.id)
        ).all()
        return obj.data, obj.label, obj.summary, obj.revision, events


@pytest.mark.parametrize("kind", CASES)
def test_update_command_and_retry_contract(root_client, root_state, monkeypatch, kind):  # noqa: F811
    stored, change, expected, invalid, message = CASES[kind]
    base = {"schema_version": 1, "labels": ["retain"]}
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="example", kind=kind, label="Example", summary="Keep",
                data=base | stored,
            ),
            write_audit=False,
        )

    commands = []
    update = routes.update_catalog_object

    def capture(session, context, **kwargs):
        commands.append(kwargs)
        return update(session, context, **kwargs)

    monkeypatch.setattr(routes, "update_catalog_object", capture)
    owner = root_state["owner_session"]
    _login(root_client, owner)
    page = root_client.get(PATH + "?edit=" + kind)
    assert page.status_code == 200
    assert all(f'name="{key}"' in page.text for key in change)
    fields = {"csrf_token": owner.csrf_token, "if_match": page.headers["etag"]}

    def submit(values):
        return root_client.post(PATH + "?lang=en", data=fields | values, follow_redirects=False)

    before = _snapshot(root_state)
    failed = submit(invalid)
    assert failed.status_code == 422
    assert message in failed.text and "Draft" in failed.text
    assert not commands and _snapshot(root_state) == before

    saved = submit(change | {"unexpected": "ignore"})
    assert saved.status_code == 303
    assert len(commands) == 1
    assert commands[0]["object_id"] == "example"
    assert commands[0]["payload"].data == base | expected
    assert commands[0]["expected_revision"] == fields["if_match"]
    after = _snapshot(root_state)
    assert after == (base | expected, "Example", "Keep", 2, ["update"])

    stale = submit(change)
    assert stale.status_code == 412 and len(commands) == 2
    assert _snapshot(root_state) == after
    panel = "decision-editor-title" if kind == "decision" else "device-details-title"
    editor = unescape(stale.text.split(f'id="{panel}"', 1)[1])
    assert f'name="if_match" value="{fields["if_match"]}"' in editor.split("</form>", 1)[0]

    admin = root_state["admin_session"]
    _login(root_client, admin)
    denied = submit(change | {"csrf_token": admin.csrf_token, "if_match": stale.headers["etag"]})
    assert denied.status_code in {403, 404}
    assert len(commands) == 2
    assert _snapshot(root_state) == after


@pytest.fixture
def decision_editor(root_client, root_state):  # noqa: F811
    data = {
        "schema_version": 1, "decision_status": "proposed", "context": "Original",
        "rationale": "Keep rationale", "alternatives": ["One", "Two"],
        "consequences": ["Keep consequence"], "review_after": "2028-04-01T10:00:00Z",
        "applies_to": ["host:scope"],
        "docs": [{
            "source_type": "original", "title": "Keep source", "url": "https://docs.example/",
            "published_at": "2028-01-01T00:00:00Z",
        }],
    }
    with root_state["session_factory"]() as session, transaction(session):
        for key, kind, fields in [
            ("scope", "host", {"schema_version": 1}),
            ("example", "decision", data),
        ]:
            upsert_object(
                session, CatalogObjectIn(id=key, kind=kind, label=key, data=fields),
                write_audit=False,
            )
    owner = root_state["owner_session"]
    _login(root_client, owner)
    page = root_client.get(PATH + "?edit=decision")
    form = {"csrf_token": owner.csrf_token, "if_match": page.headers["etag"]}
    return root_client, root_state, form, data


def test_partial_decision_save_preserves_unsubmitted_values(decision_editor):
    client, state, form, data = decision_editor
    change = form | {"decision_status": "proposed", "context": "Changed"}
    assert client.post(PATH, data=change, follow_redirects=False).status_code == 303
    saved = _snapshot(state)
    assert saved[0] == data | {"context": "Changed"}
    assert saved[3:] == (2, ["update"])
    stale = client.post(PATH, data=form | {"rationale": ""}, follow_redirects=False)
    assert stale.status_code == 412 and _snapshot(state) == saved


def test_partial_decision_draft_and_explicit_collection_removal(decision_editor):
    client, state, form, data = decision_editor
    draft = form | {"context": "Draft", "review_after": "bad", "alternatives": ""}
    rejected = client.post(PATH, data=draft, follow_redirects=False)
    assert rejected.status_code == 422
    panel = rejected.text.split('id="decision-editor-title"', 1)[1].split("</form>", 1)[0]
    assert ">Keep rationale</textarea>" in panel and ">Keep consequence</textarea>" in panel
    assert 'name="doc_title" value="Keep source"' in panel and ">host:scope</textarea>" in panel
    assert 'name="decision_docs_submitted" value="1"' in panel
    # The last removed row leaves no doc_* inputs. A failed save must not recreate it.
    cleared = draft | {"decision_docs_submitted": "1"}
    rejected = client.post(PATH, data=cleared, follow_redirects=False)
    assert rejected.status_code == 422 and _snapshot(state)[0] == data
    assert 'name="doc_title" value="Keep source"' not in rejected.text
    cleared["review_after"] = ""
    assert client.post(PATH, data=cleared, follow_redirects=False).status_code == 303
    keep = {k: v for k, v in data.items() if k not in {"alternatives", "review_after", "docs"}}
    assert _snapshot(state)[0] == keep | {"context": "Draft"}


@pytest.mark.parametrize("clear", ["manufacturer", "model"])
def test_device_empty_control_clears_only_that_field(root_client, root_state, clear):  # noqa: F811
    data = {"schema_version": 1, **CASES["device"][0]}
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(
            session, CatalogObjectIn(id="example", kind="device", label="Device", data=data),
            write_audit=False,
        )
    owner = root_state["owner_session"]
    _login(root_client, owner)
    page = root_client.get(PATH + "?edit=device")
    form = {"csrf_token": owner.csrf_token, "if_match": page.headers["etag"], f"device_{clear}": ""}
    assert root_client.post(PATH, data=form, follow_redirects=False).status_code == 303
    expected = {key: value for key, value in data["device"].items() if key != clear}
    assert _snapshot(root_state)[0]["device"] == expected
    # Remaining fields still appear when redisplaying a partial edit.
    stale = root_client.post(PATH, data=form, follow_redirects=False)
    assert stale.status_code == 412
    for field in {"manufacturer", "model"}:
        assert f'name="device_{field}" value="{expected.get(field, "")}"' in stale.text
    assert _snapshot(root_state)[3:] == (2, ["update"])
