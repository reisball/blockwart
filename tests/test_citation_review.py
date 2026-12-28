"""An explicit choice supersedes one exact use, never a project or a source."""

# ruff: noqa: F811 -- imported pytest fixtures
import html
import re

from catalog_root_support import root_client, root_state  # noqa: F401
from test_project_management import act, read
from test_project_records import _auth, _browser, _create_project, _etag, _save
from test_project_research import body, mcp, page, study  # noqa: F401
from test_research_links import (
    cite_both,
    command,
    links,
    send,
    shared,  # noqa: F401
)
from test_research_links_ui import LinkForms

from blockwart.domain.auth import GrantScope, Role
from blockwart.services import research_links
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.commands import CommandConflict

WORKSPACE = "/projects/portal/workspace"
QUEUE = WORKSPACE + "/research-links"


def _change(c, s, source, title):
    response = act(c, s, read(c, s, source), changes={"title": title})
    assert response.is_success, response.text


def _review_forms(c, url=QUEUE):
    return LinkForms(c.get(url), QUEUE).forms


def _confirm(c, form):
    return c.post(QUEUE, data=form, follow_redirects=False)


def test_one_exact_use_and_existing_replacement_do_not_review_other_citations(shared):
    c, s, source, clients = shared
    cite_both(*shared)
    home = clients["portal"]
    # A second use on another revision of this very same destination record.
    _save(
        c, s, {**home["data"], "title": "New choice"}, project="portal", record_id=home["id"]
    ).raise_for_status()
    send(c, s, "portal", command(source, home)).raise_for_status()
    _change(c, s, source, "Second edition")
    # Even explicitly citing the newer version as an independent link is not a review.
    send(c, s, "portal", command(source, home, source_version=2)).raise_for_status()
    _browser(c, s)
    assert f'href="{QUEUE}"' in c.get(WORKSPACE).text
    first = c.get(QUEUE + "?limit=1")
    assert first.is_success and home["id"] in first.text and "Second edition" in first.text
    more = html.unescape(re.search(r'rel="next" href="([^"]+)"', first.text)[1])
    (first_form,) = LinkForms(first, QUEUE).forms
    (second_form,) = _review_forms(c, QUEUE + more)
    assert first_form["supersedes_home_version"] == "1"
    assert second_form["supersedes_home_version"] == "2"
    assert first_form["supersedes_source_version"] == "1"
    preview = _confirm(c, first_form)
    apply = LinkForms(preview, QUEUE).choose()
    assert "Confirm replacement" in preview.text
    assert f"/record/{source['id']}?version=1" in preview.text
    assert f"/record/{source['id']}?version=2" in preview.text
    assert len(_review_forms(c)) == 2
    assert _confirm(c, apply).status_code == _confirm(c, apply).status_code == 303
    assert len(_review_forms(c)) == 1
    details = QUEUE + "/" + home["id"] + "?direction=outgoing"
    assert "Historical citation" in c.get(details + "&lang=en").text
    assert "Historisches Zitat" in c.get(details + "&lang=de").text
    c.cookies.clear()
    rows = links(c, s, source, version=1).json()
    assert rows == mcp(
        c, s, "get_project_record", record_id=source["id"], link_direction="incoming", version=1
    )
    uses = {(i["home"]["project_id"], i["home"]["version"]): i for i in rows["items"]}
    assert len(uses) == 3
    assert uses["evaluation", 1]["needs_review"] and uses["portal", 2]["needs_review"]
    old = uses["portal", 1]
    assert old["source"]["title"] == source["data"]["title"] and not old["needs_review"]
    assert old["superseded_by"] == {"home_version": 2, "source_version": 2}
    assert len(links(c, s, source, version=2).json()["items"]) == 1
    _change(c, s, source, "Third edition")
    _browser(c, s)
    assert {f["supersedes_source_version"] for f in _review_forms(c)} == {"1", "2"}


def test_review_creates_new_pin_only_on_confirmation_and_rejects_stale_or_wrong_use(shared):
    c, s, source, clients = shared
    cite_both(*shared)
    other = page(c, s, "Unrelated", body("idea"))
    _change(c, s, source, "Second edition")
    _browser(c, s)
    (form,) = _review_forms(c)
    for change in (
        {"source_record_id": other["id"], "source_version": "1"},
        {"home_record_id": clients["evaluation"]["id"]},
        {"supersedes_home_version": "99"},
        {"supersedes_source_version": "2"},
        {"relation": "promote"},
    ):
        assert _confirm(c, {**form, **change}).status_code in {404, 422}
    stale = LinkForms(_confirm(c, form), QUEUE).choose()
    c.cookies.clear()
    _change(c, s, source, "Third edition")
    _browser(c, s)
    assert _confirm(c, stale).status_code == 412
    (form,) = _review_forms(c)
    apply = LinkForms(_confirm(c, form), QUEUE).choose()
    assert _confirm(c, apply).status_code == 303
    assert not _review_forms(c)
    assert "Third edition" in c.get(QUEUE.replace("portal", "evaluation")).text
    c.cookies.clear()
    assert not links(c, s, source, version=2).json()["items"]
    (new,) = links(c, s, source, version=3).json()["items"]
    assert not new["needs_review"] and new["home"]["project_id"] == "portal"
    assert (
        send(c, s, "portal", command(source, clients["portal"], source_version=3)).status_code
        == 409
    )


def _grant_human(s, project, role):
    with s["session_factory"]() as db, db.begin():
        return create_object_grant(
            db,
            object_id=project,
            principal_id=s["human_admin_id"],
            role=role,
            scope=GrantScope.SELF,
        ).id


def test_private_review_history_and_pending_window_after_revocation(shared):
    c, s, source, clients = shared
    home = clients["portal"]
    cite_both(*shared)
    other = page(c, s, "Another private source", body("idea"))
    send(c, s, "portal", command(other, home)).raise_for_status()
    for entry in (source, other):
        _change(c, s, entry, "Private revision " + entry["id"])
    # The reader initially has no access to this second project.
    _create_project(c, s["owner_token"], "public-study", category="research")
    visible = _save(
        c,
        s,
        {"kind": "page", "title": "Public", "body": body("idea")},
        project="public-study",
    ).json()["record"]
    send(
        c, s, "portal", command(visible, home, source_project_id="public-study")
    ).raise_for_status()
    _save(
        c,
        s,
        {**visible["data"], "title": "Public revision"},
        project="public-study",
        record_id=visible["id"],
    ).raise_for_status()
    _grant_human(s, "portal", Role.EDITOR)
    read_grant = _grant_human(s, "work", Role.VIEWER)
    _browser(c, {"owner_session": s["admin_session"]})
    first = c.get(QUEUE + "?limit=1")
    cursor = html.unescape(re.search(r'rel="next" href="([^"]+)"', first.text)[1])
    assert c.get(QUEUE + "?limit=51").status_code == 422
    apply = LinkForms(_confirm(c, _review_forms(c)[0]), QUEUE).choose()
    assert _confirm(c, apply).status_code == 303
    (still_open,) = _review_forms(c)
    assert "Public revision" not in c.get(QUEUE + "?limit=1").text
    pending = LinkForms(_confirm(c, still_open), QUEUE).choose()
    with s["session_factory"]() as db, db.begin():
        assert revoke_object_grant(db, grant_id=read_grant)
    assert c.get(QUEUE + cursor).status_code == 400
    assert _confirm(c, pending).status_code == _confirm(c, apply).status_code == 404
    hidden = c.get(QUEUE + "?limit=1")
    assert hidden.is_success and 'rel="next"' not in hidden.text
    assert "Private revision" not in hidden.text and not LinkForms(hidden, QUEUE).forms
    _grant_human(s, "public-study", Role.VIEWER)
    mixed = c.get(QUEUE + "?limit=1")
    assert "Public revision" in mixed.text and 'rel="next"' not in mixed.text
    assert "Private revision" not in mixed.text
    assert len(LinkForms(mixed, QUEUE).forms) == 1
    for url in (
        WORKSPACE + "/record/" + home["id"],
        QUEUE + "/" + home["id"] + "?direction=outgoing",
    ):
        result = c.get(url)
        assert result.is_success and "citation_review" not in result.text
        assert source["id"] not in result.text and other["id"] not in result.text
    c.cookies.clear()
    events = c.get(
        "/api/v1/projects/portal/workspace/events/" + home["id"], headers=_auth(s["owner_token"])
    )
    assert events.json() == {"items": [], "total": 0, "next_cursor": None}


def test_review_and_new_citation_rollback_and_retry_together(shared, monkeypatch):
    c, s, source, _ = shared
    cite_both(*shared)
    _change(c, s, source, "Second edition")
    before = _etag(c, s, "portal")
    _browser(c, s)
    (form,) = _review_forms(c)
    apply = LinkForms(_confirm(c, form), QUEUE).choose()

    def interrupt(*args, **kwargs):
        raise CommandConflict("Synthetic interruption")

    with monkeypatch.context() as patch:
        patch.setattr(research_links, "add_audit_event", interrupt)
        assert _confirm(c, apply).status_code == 409
    assert len(_review_forms(c)) == 1
    c.cookies.clear()
    assert _etag(c, s, "portal") == before
    assert not links(c, s, source, version=2).json()["items"]
    _browser(c, s)
    assert _confirm(c, apply).status_code == _confirm(c, apply).status_code == 303
    assert not _review_forms(c)


def test_inline_review_only_shows_authorized_versions_of_both_records(shared):
    c, s, source, clients = shared
    cite_both(*shared)
    home = clients["portal"]
    _save(
        c, s, {**home["data"], "body": "A <different> decision"},
        project="portal", record_id=home["id"],
    ).raise_for_status()
    _save(
        c, s,
        {
            **source["data"],
            "body": body("comparison", criteria=["Revised criterion"]),
            "related_objects": ["project:evaluation", "project:portal"],
        },
        record_id=source["id"],
    ).raise_for_status()
    _grant_human(s, "portal", Role.EDITOR)
    read_grant = _grant_human(s, "work", Role.VIEWER)
    _browser(c, {"owner_session": s["admin_session"]})
    (form,) = _review_forms(c, QUEUE + "?lang=de")
    preview = _confirm(c, form)
    apply = LinkForms(preview, QUEUE).choose()
    versions = re.findall(r"<details[^>]*>(.*?)</details>", preview.text, re.S)
    assert len(versions) == 4 and preview.text.count("Hier prüfen") == 4
    assert "Local rationale only." in versions[0]
    assert "A &lt;different&gt; decision" in versions[1]
    assert "Free sentence" in versions[2] and "Revised criterion" not in versions[2]
    assert "Revised criterion" in versions[3] and "project:portal" in versions[3]
    assert "project:evaluation" not in preview.text and "blockwart-research/v1" not in preview.text
    with s["session_factory"]() as db, db.begin():
        assert revoke_object_grant(db, grant_id=read_grant)
    for data in (form, apply):
        denied = _confirm(c, data)
        assert denied.status_code == 404
        assert "Free sentence" not in denied.text and "Revised criterion" not in denied.text
