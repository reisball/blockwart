"""Exact source selection in browser and API legacy imports."""

# ruff: noqa: F811 -- imported fixtures are injected by name.
import json
import re
from uuid import uuid4

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from sqlalchemy import select
from test_project_context import work  # noqa: F401
from test_project_management import overview
from test_project_management_ui import BrowserForm
from test_project_records import _auth, _etag
from test_project_work_authority import MULTILINE_LISTS, WORK, work_occurrence

from blockwart.models import CatalogObject, ProjectRecord, ProjectRecordEvent
from blockwart.services import commands, project_management

IMPORT = WORK + "/import-legacy"


def set_source(state, **fields):
    with state["session_factory"]() as session, session.begin():
        row = session.get(CatalogObject, "work")
        row.data_json = json.dumps({**json.loads(row.data_json), **fields})
        row.revision += 1


def snapshot(state):
    with state["session_factory"]() as session:
        row = session.get(CatalogObject, "work")
        records = session.scalars(select(ProjectRecord.id)).all()
        imports = session.scalars(
            select(ProjectRecordEvent.id).where(ProjectRecordEvent.kind == "import_legacy")
        ).all()
        return row.revision, row.data_json, records, imports


def rendered_form(client, field):
    class ImportForm(BrowserForm):
        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag == "form":
                self.selected = dict(attrs).get("action") == IMPORT

    article = work_occurrence(client.get(WORK).text, field, 2)
    controls = ImportForm(article).data()
    # Browser form serialization converts all line endings to CRLF.
    return {k: re.sub(r"\r\n?|\n", "\r\n", value) for k, value in controls.items()}


@pytest.mark.parametrize("field", MULTILINE_LISTS)
def test_adopt_rendered_multiline_occurrence(work, field):
    client, state = work
    set_source(state, **MULTILINE_LISTS)
    before = snapshot(state)
    response = client.post(IMPORT, data=rendered_form(client, field), follow_redirects=False)
    assert response.status_code == 303, response.text
    revision, source, records, imports = snapshot(state)
    assert source == before[1] and revision == before[0] + 1
    assert len(records) == len(imports) == 1
    record = client.get(
        f"/api/v1{WORK}/record/{records[0]}", headers=_auth(state["owner_token"])
    ).json()
    origin = {"field": field, "index": 2, "text": MULTILINE_LISTS[field][2]}
    assert record["data"]["legacy_origin"] == origin
    assert record["data"]["description"] == origin["text"]
    entries = overview(client, state)["legacy"]
    assert len(entries) == 9
    for entry in entries:
        adopted = entry["field"] == field and entry["index"] == 2
        assert entry["record_id"] == (record["id"] if adopted else None)
        assert entry["authority"] == ("record" if adopted else "legacy")


@pytest.mark.parametrize("change", ["text", "source", "revision"])
def test_rendered_legacy_import_rejects_changes(work, change):
    client, state = work
    set_source(state, **MULTILINE_LISTS)
    form = rendered_form(client, "blockers")
    if change == "text":
        form["text"] = "Pending%0Areview"
    elif change == "source":
        set_source(state, blockers=["Delay", "Delay", "Pending\nreview"])
    else:
        set_source(state, next_actions=["Changed"])
    before = snapshot(state)
    response = client.post(IMPORT, data=form, follow_redirects=False)
    assert response.status_code == 412
    assert snapshot(state) == before


def adopt(client, state, field, index, text):
    return client.post(
        "/api/v1" + IMPORT,
        headers={
            **_auth(state["owner_token"]),
            "If-Match": _etag(client, state),
            "Idempotency-Key": f"legacy-{uuid4().hex}",
        },
        json={"field": field, "index": index, "text": text},
    )


@pytest.mark.parametrize("field", MULTILINE_LISTS)
@pytest.mark.parametrize("source", ["Review", None, {"0": "R"}])
def test_legacy_import_rejects_non_list_sources(work, field, source):
    client, state = work
    set_source(state, **{field: source})
    assert not any(entry["field"] == field for entry in overview(client, state)["legacy"])
    before = snapshot(state)
    response = adopt(client, state, field, 0, "R")
    assert response.status_code == 412
    assert snapshot(state) == before


@pytest.mark.parametrize("field", MULTILINE_LISTS)
def test_mixed_legacy_source_preserves_positions(work, field):
    client, state = work
    set_source(state, **{field: [42, "Review"]})
    before = snapshot(state)
    for index, text in [(0, "42"), (1, "Changed"), (2, "Review")]:
        assert adopt(client, state, field, index, text).status_code == 412
        assert snapshot(state) == before
    response = adopt(client, state, field, 1, "Review")
    assert response.status_code == 200, response.text
    assert response.json()["record"]["data"]["legacy_origin"] == {
        "field": field, "index": 1, "text": "Review",
    }
    assert snapshot(state)[1] == before[1]


@pytest.mark.parametrize("already_adopted", [False, True])
def test_legacy_import_rechecks_source_shape_under_lock(work, monkeypatch, already_adopted):
    client, state = work
    set_source(state, next_actions=["R"])
    if already_adopted:
        assert adopt(client, state, "next_actions", 0, "R").status_code == 200
    before = snapshot(state)
    reserve = commands.reserve_idempotency_record

    def change_before_lock(session, *args, **kwargs):
        result = reserve(session, *args, **kwargs)
        # Simulate the same text at the same offset, but no longer in an array.
        row = session.get(CatalogObject, "work")
        row.data_json = json.dumps({**json.loads(row.data_json), "next_actions": "Review"})
        session.flush()
        return result

    validate = project_management.validate_record

    def change_at_validation(session, context, project, *args, **kwargs):
        # A database update would also change the revision, hiding the shape check.
        project.data_json = json.dumps({**json.loads(project.data_json), "next_actions": "Review"})
        return validate(session, context, project, *args, **kwargs)

    if already_adopted:
        monkeypatch.setattr(commands, "reserve_idempotency_record", change_before_lock)
    else:
        monkeypatch.setattr(project_management, "validate_record", change_at_validation)
    response = adopt(client, state, "next_actions", 0, "R")
    assert response.status_code == 412
    assert response.json()["error"]["message"] == "Legacy entry changed"
    assert snapshot(state) == before


@pytest.fixture
def imported_item(work):
    client, state = work
    text = "First line\nSecond line"
    set_source(state, open_questions=[text])
    response = adopt(client, state, "open_questions", 0, text)
    assert response.status_code == 200, response.text
    return response.json()["record"]


def test_history_preserves_source_lines_without_template_gaps(work, imported_item):
    client, _ = work
    page = client.get(f"{WORK}/record/{imported_item['id']}?cited_version=1")
    assert page.status_code == 200
    history = page.text.split('id="history">', 1)[1].split("</section>", 1)[0]
    nested = re.findall(r'<dd class="preserve-lines">\s*(<dl>.*?</dl>)', history, re.S)
    assert any("<dd>First line\nSecond line</dd>" in block for block in nested)
    assert all(not re.search(r">\s+<", block) for block in nested)


@pytest.mark.parametrize("selection", ["cited_version", "history_cursor"])
def test_import_details_keep_history_selection(work, imported_item, selection):
    from html import unescape
    from urllib.parse import urljoin

    from blockwart.models import ProjectRecordVersion

    client, state = work
    record_id = imported_item["id"]
    path = f"{WORK}/record/{record_id}"
    if selection == "history_cursor":
        with state["session_factory"]() as session, session.begin():
            first = session.get_one(ProjectRecordVersion, (record_id, 1))
            for version in range(2, 52):
                session.add(
                    ProjectRecordVersion(
                        entry_id=record_id,
                        version=version,
                        data_json=first.data_json,
                        author_id=first.author_id,
                        author_label=first.author_label,
                        origin=first.origin,
                        created_at=first.created_at,
                    )
                )
        pager = re.search(r'href="([^"]*history_cursor=[^"]*#history)"', client.get(path).text)
        assert pager
        page = client.get(urljoin(path, unescape(pager[1])))
    else:
        page = client.get(path, params={"cited_version": 1, "event_kind": "comment"})

    link = re.search(r'href="([^"]*#events)">View import details</a>', page.text)
    assert link
    details = client.get(urljoin(path, unescape(link[1])))
    assert details.status_code == 200 and "Legacy entry imported" in details.text
    assert details.url.params.get(selection) == page.url.params[selection]
    assert "<summary>v1 " in details.text and "<summary>v51 " not in details.text
    if selection == "cited_version":
        assert "<details open><summary>v1 " in details.text
