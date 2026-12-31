"""Issue #765: the focused project home uses the same authorities as the full editors."""

import json
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from test_project_context import work  # noqa: F401
from test_project_management import make
from test_project_management_ui import BrowserForm
from test_project_records import _save
from test_project_workspace import _create_project

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject
from blockwart.services.access import create_object_grant

HOME = "/projects/work"
SAVE = HOME + "/work"


def _grant(state, object_id, role):
    with state["session_factory"]() as session, session.begin():
        create_object_grant(
            session,
            principal_id=state["human_admin_id"],
            object_id=object_id,
            role=role,
            scope=GrantScope.SELF,
        )


def _data(state):
    with state["session_factory"]() as session:
        return json.loads(session.get(CatalogObject, "work").data_json)


@pytest.mark.parametrize("field", ["objective", "current_summary"])
def test_section_save_round_trips_every_other_field_and_hidden_links(work, field):  # noqa: F811
    client, state = work
    _create_project(client, state["owner_token"], "unrelated")
    data = {
        **_data(state),
        "objective": "Initial objective",
        "agent_instructions": "Read only.\nUse mock data.",
        "in_scope": ["Important", "One\ntwo"],
        "out_of_scope": ["Excluded"],
        "open_questions": ["Duplicate", "Duplicate", "Multi\r\nline"],
        "related_projects": ["project:unrelated"],
        "related_assets": ["host:existing-object"],
        "sources": [{
            "id": "ref",
            "source_type": "reference",
            "title": "Original",
            "url": "https://example.invalid/guide",
        }],
        "custom_flag": {"key": "opaque"},
    }
    with state["session_factory"]() as session, session.begin():
        session.get(CatalogObject, "work").data_json = json.dumps(data)
    _grant(state, "work", Role.EDITOR)
    _grant(state, "existing-object", Role.VIEWER)
    _login(client, state["admin_session"])
    editor = client.get(f"{HOME}?edit_section={field}")
    assert editor.status_code == 200 and "unrelated" not in editor.text
    form = BrowserForm(editor.text, action=SAVE).data()
    assert set(form) == {"csrf_token", "if_match", "if_links_match", "edit_section", field}
    assert form["edit_section"] == field and form[field] == data[field]
    assert client.post(SAVE, data={**form, "csrf_token": "invalid"}).status_code == 403
    absent = {key: value for key, value in form.items() if key != field}
    assert client.post(SAVE, data=absent).status_code == 400
    assert _data(state) == data

    form.update({
        field: "Reviewed\r\nstate",
        "agent_instructions": "",
        "related_assets": "",
        "open_questions": "Ignore",
        "source_title": "Replacement",
        "objective" if field == "current_summary" else "current_summary": "Ignore",
    })
    saved = client.post(SAVE, data=form, follow_redirects=False)
    assert saved.status_code == 303 and saved.headers["location"] == HOME
    assert _data(state) == {**data, field: "Reviewed\nstate"}
    latest = client.get(f"{HOME}?edit_section={field}")
    clear = BrowserForm(latest.text, action=SAVE).data()
    clear[field] = ""
    assert client.post(SAVE, data=clear, follow_redirects=False).status_code == 303
    assert _data(state) == {key: value for key, value in data.items() if key != field}


def test_section_validation_and_conflict_keep_draft_and_original_precondition(work):  # noqa: F811
    client, state = work
    page = client.get(HOME + "?edit_section=objective&lang=de")
    assert "Ziel bearbeiten" in page.text and "Aktuellen Stand bearbeiten" in page.text
    form = BrowserForm(page.text, action=SAVE).data()
    for rejected in ("x" * 4001, "-----BEGIN PRIVATE KEY-----"):
        invalid = client.post(SAVE, data={**form, "objective": rejected})
        assert invalid.status_code == 400 and "data-project-error" in invalid.text
        assert (rejected in invalid.text) is (len(rejected) == 4001)
    assert client.post(SAVE, data={**form, "objective": "New"}).status_code == 200
    draft = {**form, "objective": "My <draft>"}
    conflict = client.post(SAVE, data=draft)
    assert conflict.status_code == 400 and "My &lt;draft&gt;" in conflict.text
    retry = BrowserForm(conflict.text, action=SAVE).data()
    assert retry == draft and retry["if_match"] != conflict.headers["etag"]
    assert client.post(SAVE, data=retry).status_code == 400
    assert _data(state)["objective"] == "New"


def test_project_switcher_and_preview_only_include_readable_projects(work):  # noqa: F811
    client, state = work
    for name in ("other", "discovered", "hidden"):
        _create_project(client, state["owner_token"], name, summary=f"Marker: {name}")
    _grant(state, "work", Role.VIEWER)
    _grant(state, "other", Role.VIEWER)
    _grant(state, "discovered", Role.DISCOVERER)
    _login(client, state["admin_session"])
    overview = client.get("/projects").text
    assert overview.count('href="/projects/work"') == 1
    page = client.get(HOME + "?edit_section=current_summary").text
    assert "data-project-search" in page and "data-project-count>2" in page
    assert 'href="/projects/other" data-project-link' in page
    assert "data-project-editor" not in page and 'method="post"' not in page
    assert page.count("data-project-preview") == 2
    assert "data-project-open" in page
    assert overview.count('class="row-detail quick-preview"') == 2
    assert "data-inspector-details" in overview
    for html in (overview, page):
        assert "Marker: other" in html
        assert "Marker: discovered" not in html and "Marker: hidden" not in html
    stub = client.get("/projects/discovered?section=tasks").text
    assert "Marker:" not in stub and "/workspace" not in stub.split("<main", 1)[1]
    assert client.get("/projects/hidden").status_code == 404
    denied = client.post(SAVE, data={
        "csrf_token": state["admin_session"].csrf_token,
        "edit_section": "objective", "objective": "Denied", "if_match": '"1"',
    })
    assert denied.status_code == 403 and not _data(state).get("objective")


def test_list_search_precedes_paging_and_preserves_visibility(work, monkeypatch):  # noqa: F811
    from blockwart.ui import routes

    client, state = work
    for name in ("alpha", "beta", "unlisted", "invisible"):
        _create_project(client, state["owner_token"], name, summary="Special & shared")
    for name in ("alpha", "beta", "work"):
        _grant(state, name, Role.VIEWER)
    _grant(state, "unlisted", Role.DISCOVERER)
    _login(client, state["admin_session"])

    query = routes.query_project_overview_page

    def small_page(*args, **kwargs):
        return query(*args, **{**kwargs, "limit": 1})

    monkeypatch.setattr(routes, "query_project_overview_page", small_page)
    first = client.get("/projects/filters/normalize", params={
        "q": " SPECIAL & shared ", "project_status": "planned", "project_category": "",
    })
    assert first.status_code == 200 and str(first.url).endswith(
        "/projects?project_status=planned&q=SPECIAL+%26+shared"
    )
    footer = first.text.split('<footer class="table-footer">', 1)[1].split("</footer>", 1)[0]
    assert "Projects on this page: 1" in footer
    target = unescape(footer.split('href="', 1)[1].split('"', 1)[0])
    assert target.startswith("/projects?project_status=planned&q=SPECIAL+%26+shared&cursor=")
    second = client.get(target)
    assert second.status_code == 200
    tail = second.text.split('<footer class="table-footer">', 1)[1].split("</footer>", 1)[0]
    assert "cursor=" not in tail
    assert "Projects on this page: 1" in tail
    rows = first.text + second.text
    for name in ("alpha", "beta"):
        assert rows.count(f'data-asset-ref="project:{name}"') == 1
    for name in ("work", "unlisted", "invisible"):
        assert f'data-asset-ref="project:{name}"' not in rows
    assert client.get(target.replace("SPECIAL", "Other")).status_code == 400
    empty = client.get("/projects?q=invisible")
    assert 'class="empty-row"' in empty.text and "Special &amp; shared" not in empty.text


def test_work_sections_link_to_the_right_records_and_advanced_tools(work):  # noqa: F811
    client, state = work
    task = make(client, state, "Do this", item_type="task")
    decision = make(client, state, "Approved choice", item_type="decision")
    doc = _save(client, state, {"kind": "page", "title": "Guide"}).json()["record"]
    overview = client.get(HOME).text
    assert 'href="/projects/work?edit=true"' in overview
    assert doc["id"] in overview and 'id="work-lists"' in overview
    for section, record, query in [
        ("tasks", task, "kind=item&item_type=task"),
        ("decisions", decision, "kind=item&item_type=decision"),
        ("documentation", doc, "kind=page"),
    ]:
        path = f"{HOME}?section={section}"
        assert f'href="{path}"' in overview
        page = unescape(client.get(path).text)
        assert f'href="{HOME}/workspace/record/{record["id"]}"' in page
        assert all(other["id"] not in page for other in (task, decision, doc) if other != record)
        assert f'href="{HOME}/workspace?{query}#editor"' in page
        for kind in ("access", "repository", "item", "page"):
            assert f'href="{HOME}/workspace?kind={kind}"' in page
    editor = client.get(HOME + "/workspace?kind=item&item_type=decision#editor")
    assert BrowserForm(editor.text).data()["item_type"] == "decision"
    assert client.get(HOME + "?section=tasks&section_cursor=broken").status_code == 400


def test_chronology_appends_and_retains_rejected_text_without_rewriting_history(work):  # noqa: F811
    client, _ = work
    path = HOME + "/chronology"
    form = BrowserForm(client.get(HOME + "?section=chronology").text, action=path).data()
    form.update(chronology_kind="invalid", body="Keep <draft>")
    invalid = client.post(path, data=form)
    assert invalid.status_code == 400 and "Keep &lt;draft&gt;" in invalid.text
    retry = BrowserForm(invalid.text, action=path).data()
    retry["chronology_kind"] = "note"
    saved = client.post(path, data=retry, follow_redirects=False)
    assert saved.status_code == 303 and saved.headers["location"] == HOME + "#chronology"
    page = client.get(HOME + "?section=chronology").text
    assert page.count("Keep &lt;draft&gt;") == 1 and 'id="chronology"' in page
