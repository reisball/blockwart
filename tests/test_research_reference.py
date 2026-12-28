"""Use the rendered version reference and confirm a citation or a separate promotion."""

# ruff: noqa: F811 -- imported pytest fixtures
import html
import re

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from test_citation_review import _change, _grant_human
from test_project_records import _auth, _browser, _etag
from test_project_research import UI, body, page, study  # noqa: F401
from test_research_links import links
from test_research_links_ui import LinkForms, _destination

from blockwart.domain.auth import Role
from blockwart.services.access import revoke_object_grant


def _reference(c, url):
    screen = c.get(url)
    assert screen.status_code == 200
    control = re.search(r'id="research-reference"[^>]*value="([^"]+)"', screen.text)
    assert control, "No copyable version reference"
    return html.unescape(control[1])


def _form(c, workspace, home, ref, *, task=False):
    screen = c.get(workspace if task else workspace + "/record/" + home)
    form = LinkForms(screen, workspace + "/research-links").choose(task=task)
    assert form["source_reference"] == "" and form["action"] == "preview"
    form["source_reference"] = ref
    if task:
        form["new_task_title"] = "Review the idea"
    return form


def _post(c, path, form):
    return c.post(path, data=form, follow_redirects=False)


def _task_count(c, s):
    response = c.get("/api/v1/projects/pilot/workspace/item", headers=_auth(s["owner_token"]))
    return response.json()["total"]


def test_paste_inspect_cancel_confirm_and_retry_historical_source(study):
    c, s = study
    idea = page(c, s, "Initial idea", body("idea"))
    workspace, home = _destination(c, s, "pilot", "page")
    path = workspace + "/research-links"
    detail = UI + "/record/" + idea["id"]
    etag = _etag(c, s, "pilot")
    _browser(c, s)
    ref = _reference(c, detail)
    assert ref == detail + "?version=1"
    c.cookies.clear()
    _change(c, s, idea, "Updated idea")
    _browser(c, s)
    assert _reference(c, ref) == ref
    assert _reference(c, detail) == detail + "?version=2"
    form = _form(c, workspace, home, ref)
    for invalid in (
        {"source_reference": "https://example.invalid" + ref},
        {"source_reference": ref + "&version=2"},
        {"source_reference": ref[:-1] + "0"},
        {"source_project_id": "pilot"},
    ):
        assert _post(c, path, {**form, **invalid}).status_code == 422
    preview = _post(c, path, form)
    assert f'href="{ref}">Linked version 1 · Initial idea' in preview.text
    assert f'href="{detail}">Current version 2 · Updated idea' in preview.text
    assert "permanent" in preview.text and "does not create a task" in preview.text
    assert "Create task and save link" not in preview.text
    cancel = re.search(r'id="research-cancel" href="([^"]+)"', preview.text)[1]
    assert c.get(cancel).is_success
    c.cookies.clear()
    assert _etag(c, s, "pilot") == etag and not links(c, s, idea).json()["items"]
    assert _task_count(c, s) == 0
    _browser(c, s)
    preview = _post(c, path, _form(c, workspace, home, ref))
    apply = LinkForms(preview, path).choose()
    assert _post(c, path, apply).status_code == _post(c, path, apply).status_code == 303
    c.cookies.clear()
    assert _task_count(c, s) == 0
    (saved,) = links(c, s, idea).json()["items"]
    assert saved["source"]["version"] == 1 and saved["source"]["current_version"] == 2
    assert saved["home"]["record_id"] == home and saved["home"]["version"] == 1
    assert saved["relation"] == "cite" and not saved["created_task"]


@pytest.mark.parametrize("task", [False, True])
def test_pasted_reference_rechecks_source_version_before_writing(study, task):
    c, s = study
    idea = page(c, s, "Original idea", body("idea"))
    workspace, home = _destination(c, s, "pilot", "page")
    path = workspace + "/research-links"
    detail = UI + "/record/" + idea["id"]
    _browser(c, s)
    ref = _reference(c, detail)
    for title in ("Second edition", "Third edition"):
        form = _form(c, workspace, home, ref, task=task)
        preview = _post(c, path, form)
        apply = LinkForms(preview, path).choose(task=task)
        c.cookies.clear()
        _change(c, s, idea, title)
        _browser(c, s)
        stale = _post(c, path, apply)
        assert stale.status_code == 412 and "preview" in stale.text.lower()
        c.cookies.clear()
        assert _task_count(c, s) == 0 and not links(c, s, idea).json()["items"]
        _browser(c, s)
    assert c.get(detail + "?lang=de").is_success
    form = _form(c, workspace, home, ref, task=task)
    preview = _post(c, path, form)
    apply = LinkForms(preview, path).choose(task=task)
    assert "dauerhaft" in preview.text
    assert ("Aufgabe erstellen und Verweis speichern" in preview.text) is task
    assert _post(c, path, apply).status_code == _post(c, path, apply).status_code == 303
    c.cookies.clear()
    assert _task_count(c, s) == int(task)
    (saved,) = links(c, s, idea).json()["items"]
    assert saved["created_task"] is task and saved["source"]["version"] == 1


def test_pasted_reference_never_retains_permission_after_preview(study):
    c, s = study
    source = page(c, s, "Restricted manual", body("idea"))
    workspace, home = _destination(c, s, "pilot", "page")
    path = workspace + "/research-links"
    _grant_human(s, "pilot", Role.EDITOR)
    read_grant = _grant_human(s, "work", Role.VIEWER)
    _browser(c, {"owner_session": s["admin_session"]})
    ref = _reference(c, UI + "/record/" + source["id"])
    form = _form(c, workspace, home, ref)
    apply = LinkForms(_post(c, path, form), path).choose()
    with s["session_factory"]() as db, db.begin():
        assert revoke_object_grant(db, grant_id=read_grant)
    for payload in (form, apply):
        denied = _post(c, path, payload)
        assert denied.status_code == 404 and "Restricted manual" not in denied.text
    assert c.get(ref).status_code == 404
    c.cookies.clear()
    assert not links(c, s, source).json()["items"]
