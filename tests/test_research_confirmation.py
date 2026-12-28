"""A pending browser confirmation belongs to one destination project instance."""

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from instance_support import replace_instance
from test_project_records import _browser, _create_project, _etag
from test_project_research import UI, body, page, study  # noqa: F401
from test_research_links import links
from test_research_links_ui import LinkForms
from test_research_reference import _form, _post, _reference, _task_count

from blockwart.models import CatalogObject


@pytest.mark.parametrize("refresh_etag", [False, True])
def test_first_task_confirmation_cannot_follow_reused_destination_id(
    study, refresh_etag  # noqa: F811
):
    c, s = study
    idea = page(c, s, "Private proposal", body("idea"))
    _create_project(c, s["owner_token"], "pilot")
    workspace = "/projects/pilot/workspace"
    path = workspace + "/research-links"
    _browser(c, s)
    ref = _reference(c, UI + "/record/" + idea["id"])
    preview = _post(c, path, _form(c, workspace, None, ref, task=True))
    apply = LinkForms(preview, path).choose(task=True)
    c.cookies.clear()

    with s["session_factory"]() as db, db.begin():
        original = db.get(CatalogObject, "pilot").instance_id
        replace_instance(db, "pilot")
        replacement = db.get(CatalogObject, "pilot").instance_id
    assert original != replacement and original not in preview.text
    current = _etag(c, s, "pilot")
    # The revision clock normally rejects the untouched form. Also isolate the
    # instance check: refreshing only If-Match must not retarget a pending task.
    assert current != apply["if_match"]
    if refresh_etag:
        apply["if_match"] = current

    _browser(c, s)
    stale = _post(c, path, apply)
    c.cookies.clear()
    assert (stale.status_code, _task_count(c, s), len(links(c, s, idea).json()["items"])) == (
        412, 0, 0
    )
    assert "preview" in stale.text.lower() and replacement not in stale.text
    assert "Private proposal" not in stale.text and apply["new_task_title"] not in stale.text
    assert _etag(c, s, "pilot") == current

    # An unbound confirmation cannot fall back to the currently resolved project.
    _browser(c, s)
    fresh = _post(c, path, _form(c, workspace, None, ref, task=True))
    confirmed = LinkForms(fresh, path).choose(task=True)
    unbound = {key: value for key, value in confirmed.items() if key != "destination_tag"}
    assert _post(c, path, unbound).status_code == 412
    assert _post(c, path, confirmed).status_code == 303
    c.cookies.clear()
    assert _task_count(c, s) == 1 and len(links(c, s, idea).json()["items"]) == 1
