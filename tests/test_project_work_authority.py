"""Project-level navigation and source authority across the browser views."""

import json
import re
from html import unescape
from uuid import uuid4

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from test_project_context import work  # noqa: F401
from test_project_management import make
from test_project_records import _etag, _save
from test_project_workspace import _create_project

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject
from blockwart.services.access import create_object_grant, revoke_object_grant

HOME = "/projects/work"
WORK = HOME + "/workspace"
RECORD = WORK + "/record/"
HOST = "/objects/existing-object"


def page(client, path):
    response = client.get(path)
    assert response.status_code == 200, path
    return unescape(response.text)


def follow(client, html, path):
    assert f'href="{path}"' in html
    target = page(client, path)
    if "#" in path:
        assert f'id="{path.split("#")[1]}"' in target
    return target


@pytest.mark.parametrize(
    "language,home_label", [("en", "Project home"), ("de", "Projektstartseite")]
)
def test_same_project_round_trip_and_decisions(work, language, home_label):  # noqa: F811
    client, state = work
    _create_project(client, state["owner_token"], "second")
    with state["session_factory"]() as session, session.begin():
        session.add(CatalogObject(id="choice", kind="runbook", label="Scope", data_json="{}"))
    earlier = make(client, state, "Earlier choice", item_type="decision")
    decision = make(
        client,
        state,
        "Pilot choice",
        item_type="decision",
        related_objects=["host:existing-object", "runbook:choice"],
        relations=[{"relation": "depends_on", "target_id": earlier["id"]}],
    )
    make(client, state, "Shared host", related_objects=["host:existing-object"])
    assert decision["short_code"].startswith("DEC")
    rid = decision["id"]
    back = f"?from_project=work&from_record={rid}"
    before = _etag(client, state)
    overview = page(client, "/projects?lang=" + language)
    home = follow(client, overview, HOME)
    workspace = follow(client, home, WORK + "?kind=item")
    detail = follow(client, workspace, RECORD + rid)
    context = follow(client, detail, HOME + "/context?record_id=" + rid)
    catalog = follow(client, home, "/objects/work")
    for view in (home, workspace, detail, context, catalog):
        assert f'lang="{language}"' in view and home_label in view
        assert f'href="{HOME}#chronology"' in view and f'href="{HOME}"' in view
        assert f'href="{WORK}?kind=item"' in view and f'href="{HOME}/context"' in view
        assert 'href="/objects/work"' in view
    assert 'id="chronology"' in home
    for source in (overview, catalog):
        assert home_label in follow(client, source, HOME + "#work-lists")
    assert f'href="{HOST + back}"' in detail
    host = follow(client, context, HOST + back)
    assert 'href="#audit"' in host and 'id="audit"' in host
    returned = follow(client, host.split('id="audit"')[1], RECORD + rid)
    assert 'href="#history"' in returned and 'id="history"' in returned
    assert "Pilot choice" in page(client, RECORD + decision["short_code"])
    assert "Pilot choice" in follow(client, returned, HOME)
    assert "/workspace/record/" not in page(client, HOST + back.replace("work", "second"))
    for view in (home, context, detail):
        assert ("Catalog decision" if language == "en" else "Katalogentscheidung") not in view
        assert ("Project decision" if language == "en" else "Projektentscheidung") in view
        assert "decision:" not in view
    assert "Earlier choice" in context
    choice = follow(client, detail, "/objects/choice" + back)
    assert f'href="{RECORD + rid}"' in choice
    assert _etag(client, state) == before


def set_questions(state, questions):
    with state["session_factory"]() as session, session.begin():
        row = session.get(CatalogObject, "work")
        row.data_json = json.dumps({**json.loads(row.data_json), "open_questions": questions})


def test_project_home_hides_work_lists_of_invalid_catalog_record(work):  # noqa: F811
    client, state = work
    marker = "Hidden text in an invalid project"
    with state["session_factory"]() as session, session.begin():
        row = session.get(CatalogObject, "work")
        row.data_json = json.dumps({
            **json.loads(row.data_json), "password": "forbidden-test-field",
            "next_actions": [marker], "open_questions": [marker], "blockers": [marker],
        })
    assert marker not in page(client, "/objects/work")
    home = page(client, HOME)
    assert marker not in home and 'id="legacy-open_questions-0"' not in home


def occurrence(html, index):
    return html.split(f'id="legacy-open_questions-{index}"', 1)[1].split("</article>", 1)[0]


@pytest.mark.parametrize("language", ["en", "de"])
def test_only_adopted_occurrence_points_to_current_record(work, language):  # noqa: F811
    client, state = work
    text = "When <exactly>?"
    set_questions(state, [text, text])
    before = page(client, WORK + "?lang=" + language)
    assert "/workspace/import-legacy" in occurrence(before, 1)
    response = client.post(
        WORK + "/import-legacy",
        data={
            "csrf_token": state["owner_session"].csrf_token,
            "if_match": _etag(client, state),
            "idempotency_key": f"legacy-ui-{uuid4().hex}",
            "field": "open_questions",
            "index": "1",
            "text": text,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    item = page(client, WORK)
    rid = re.search(r"/workspace/record/([a-f0-9-]+)", occurrence(item, 1))[1]
    detail = page(client, RECORD + rid)
    assert 'name="status"' in detail and "?event_kind=import_legacy#events" in detail
    changed = client.post(
        RECORD + rid,
        data={
            "csrf_token": state["owner_session"].csrf_token,
            "record_etag": client.get(RECORD + rid).headers["etag"],
            "idempotency_key": f"legacy-status-{uuid4().hex}",
            "action": "patch",
            "status": "done",
        },
        follow_redirects=False,
    )
    assert changed.status_code == 303
    current = page(client, WORK)
    assert "/workspace/import-legacy" in occurrence(current, 0)
    assert ("Done" if language == "en" else "Erledigt") in occurrence(page(client, HOME), 1)
    assert ("position 2" if language == "en" else "Position 2") in detail
    for view in (page(client, HOME), current):
        first, second = occurrence(view, 0), occurrence(view, 1)
        assert text in first and text in second
        assert (
            "Project list is authoritative" if language == "en" else "Projektliste ist maßgeblich"
        ) in first
        assert RECORD + rid not in first and RECORD + rid in second
        assert "/workspace/import-legacy" not in second and "<form" not in second
        assert (
            "Imported record is authoritative"
            if language == "en"
            else "Importiertes Element ist maßgeblich"
        ) in second
    with state["session_factory"]() as session:
        assert json.loads(session.get(CatalogObject, "work").data_json)["open_questions"] == [
            text,
            text,
        ]
    set_questions(state, [text, text, "Another question"])
    for view in (page(client, HOME), page(client, WORK)):
        for index in (0, 1):
            ambiguous = occurrence(view, index)
            assert 'role="status"' in ambiguous and "<form" not in ambiguous
            assert RECORD + rid not in ambiguous


def test_access_checked_again_for_return_and_record_links(work):  # noqa: F811
    client, state = work
    item = make(client, state, "Scoped", related_objects=["host:existing-object"])
    with state["session_factory"]() as session, session.begin():
        grant_id = create_object_grant(
            session,
            principal_id=state["human_admin_id"],
            object_id="work",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        ).id
    _login(client, state["admin_session"])
    record = RECORD + item["id"]
    detail = page(client, record)
    assert HOST not in detail and 'name="status"' not in detail
    assert "/workspace/import-legacy" not in page(client, WORK)
    with state["session_factory"]() as session, session.begin():
        create_object_grant(
            session,
            principal_id=state["human_admin_id"],
            object_id="existing-object",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    host = HOST + "?from_project=work&from_record=" + item["id"]
    assert f'href="{record}"' in follow(client, page(client, record), host)
    with state["session_factory"]() as session, session.begin():
        assert revoke_object_grant(session, grant_id=grant_id)
        create_object_grant(
            session,
            principal_id=state["human_admin_id"],
            object_id="work",
            role=Role.DISCOVERER,
            scope=GrantScope.SELF,
        )
    assert f'href="{record}"' not in page(client, host)
    assert "Scoped" not in page(client, HOME)
    assert WORK not in page(client, "/objects/work")
    assert client.get(record).status_code == 404


def test_github_led_item_keeps_local_value_but_directs_status_to_issue(work):  # noqa: F811
    client, state = work
    repo = _save(
        client,
        state,
        {"kind": "repository", "title": "Code", "owner": "example", "name": "project"},
    ).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    item = make(
        client,
        state,
        "External status",
        github_references=[ref],
        status_authority="github",
        leading_reference=ref,
    )
    view = page(client, RECORD + item["id"])
    assert "https://github.com/example/project/issues/7" in view
    # The local value remains separately editable, as required by the PM contract.
    for editor in (view, page(client, WORK + "?edit_id=" + item["id"])):
        assert "Change the status on the leading GitHub issue" in editor
        assert re.search(r'<label>Local stored status\s*<select name="status">', editor)
    assert "project.records.option.unknown" not in page(client, HOME)
    assert 'name="action" value="sync_github"' in view


def test_summary_edit_preserves_work_list_occurrences_and_authority(work):  # noqa: F811
    from test_project_management_ui import BrowserForm

    class HomeForm(BrowserForm):
        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag == "form":
                self.selected = dict(attrs).get("action") == HOME + "/work"

    client, state = work
    lists = {
        "open_questions": ["When?", "When?"],
        "blockers": ["One", "Two", "One"],
        "next_actions": ["Check", "Check", "Report"],
    }
    with state["session_factory"]() as session, session.begin():
        row = session.get(CatalogObject, "work")
        row.data_json = json.dumps({**json.loads(row.data_json), **lists})
    imported = client.post(
        WORK + "/import-legacy",
        data={
            "csrf_token": state["owner_session"].csrf_token,
            "if_match": _etag(client, state),
            "idempotency_key": f"legacy-ui-{uuid4().hex}",
            "field": "open_questions",
            "index": "1",
            "text": "When?",
        },
        follow_redirects=False,
    )
    assert imported.status_code == 303
    link = re.search(r"/workspace/record/([a-f0-9-]+)", occurrence(page(client, WORK), 1))[0]
    draft = HomeForm(client.get(HOME + "?edit=true").text).data()
    for name, entries in lists.items():
        assert draft[name].splitlines() == entries
    draft["current_summary"] = "Updated summary"
    saved = client.post(HOME + "/work", data=draft, follow_redirects=False)
    assert saved.status_code == 303
    with state["session_factory"]() as session:
        data = json.loads(session.get(CatalogObject, "work").data_json)
        assert data["current_summary"] == "Updated summary"
        for name, entries in lists.items():
            assert data[name] == entries
    workspace = page(client, WORK)
    assert "/workspace/import-legacy" in occurrence(workspace, 0)
    assert link not in occurrence(workspace, 0)
    assert link in occurrence(workspace, 1)
    assert link in occurrence(page(client, HOME), 1)


MULTILINE_LISTS = {
    "open_questions": ["When?", "When?", "Which site?\nConfirm with operations"],
    "blockers": ["Delay", "Delay", "Pending\r\nreview"],
    "next_actions": ["Check", "Check", "Call\rthe team"],
}


@pytest.fixture(params=["home", "catalog"])
def work_list_editor(work, request):  # noqa: F811
    from test_project_management_ui import BrowserForm

    client, state = work
    with state["session_factory"]() as session, session.begin():
        row = session.get(CatalogObject, "work")
        row.data_json = json.dumps({**json.loads(row.data_json), **MULTILINE_LISTS})
    home = request.param == "home"
    action = HOME + "/work" if home else "/objects/work"
    editor = HOME + "?edit=true" if home else "/objects/work?edit=project"

    class EditorForm(BrowserForm):
        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag == "form":
                self.selected = dict(attrs).get("action", "").partition("?")[0] == action

        def data(self):
            values = super().data()
            for field in MULTILINE_LISTS:
                # A browser submits textarea line breaks as CRLF.
                values[field] = "\r\n".join(values[field].splitlines())
            return values

    return client, state, editor, action, EditorForm


def work_occurrence(html, field, index):
    return html.split(f'id="legacy-{field}-{index}"', 1)[1].split("</article>", 1)[0]


@pytest.mark.parametrize("mode", ["full", "partial", "retry"])
def test_summary_preserves_multiline_work_lists_and_authority(work_list_editor, mode):
    client, state, editor, action, form = work_list_editor
    for field, entries in MULTILINE_LISTS.items():
        imported = client.post(
            WORK + "/import-legacy",
            data={
                "csrf_token": state["owner_session"].csrf_token,
                "if_match": _etag(client, state),
                "idempotency_key": f"legacy-ui-{uuid4().hex}",
                "field": field,
                "index": "1",
                "text": entries[1],
            },
            follow_redirects=False,
        )
        assert imported.status_code == 303
    before = page(client, WORK)
    links = {
        field: re.search(r"/workspace/record/[a-f0-9-]+", work_occurrence(before, field, 1))[0]
        for field in MULTILINE_LISTS
    }
    draft = form(client.get(editor).text).data()
    draft["current_summary"] = "Updated without editing the lists"
    if mode != "full":
        for field in MULTILINE_LISTS:
            del draft[field]
    if mode == "retry":
        draft["review_after"] = "invalid"
        rejected = client.post(action, data=draft, follow_redirects=False)
        assert rejected.status_code == (400 if action == HOME + "/work" else 422)
        draft = form(rejected.text).data()
        assert draft["review_after"] == "invalid"
        draft["review_after"] = "2027-01-01T00:00:00Z"
    saved = client.post(action, data=draft, follow_redirects=False)
    assert saved.status_code == 303
    with state["session_factory"]() as session:
        data = json.loads(session.get(CatalogObject, "work").data_json)
        assert data["current_summary"] == "Updated without editing the lists"
        assert {field: data.get(field) for field in MULTILINE_LISTS} == MULTILINE_LISTS
    for view in (page(client, WORK), page(client, HOME)):
        for field, link in links.items():
            first = work_occurrence(view, field, 0)
            second = work_occurrence(view, field, 1)
            assert link not in first and link in second
            assert "Project list is authoritative" in first
            assert "Imported record is authoritative" in second


def test_rejected_work_list_edits_keep_explicit_blank_and_new_lines(work_list_editor):
    client, state, editor, action, form = work_list_editor
    draft = form(client.get(editor).text).data()
    del draft["next_actions"]
    draft.update(open_questions="", blockers="New\r\nNew\r\nOther", review_after="invalid")
    rejected = client.post(action, data=draft, follow_redirects=False)
    assert rejected.status_code == (400 if action == HOME + "/work" else 422)
    retry = form(rejected.text).data()
    assert retry["open_questions"] == ""
    assert retry["blockers"] == draft["blockers"]
    retry["review_after"] = ""
    saved = client.post(action, data=retry, follow_redirects=False)
    assert saved.status_code == 303
    with state["session_factory"]() as session:
        data = json.loads(session.get(CatalogObject, "work").data_json)
        assert "open_questions" not in data
        assert data["blockers"] == ["New", "New", "Other"]
        assert data["next_actions"] == MULTILINE_LISTS["next_actions"]
