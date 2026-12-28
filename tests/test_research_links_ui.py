"""Two-step browser commands and authorized navigation on real workspace records."""

import html
import re
import subprocess
from uuid import uuid4

from catalog_root_support import root_client, root_state  # noqa: F401
from test_project_experiments import answer_fields, source
from test_project_management import act, make, read
from test_project_management_ui import BrowserForm
from test_project_records import _auth, _browser, _create_project, _etag, _save
from test_project_research import API, UI, body, page, study  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.ui.paths import STATIC_DIR

LINKS = UI + "/research-links"


class LinkForms(BrowserForm):
    """Use the actual controls, including the clicked confirmation button."""

    def __init__(self, response, path):
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        self.path = path
        self.forms = []
        super().__init__(response.text)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form":
            self.selected = values.get("action") == self.path and values.get("method") == "post"
            self.values = {}
        elif self.selected and tag == "button" and "name" in values:
            self.add(values["name"], values["value"])
        else:
            super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "form" and self.selected:
            self.forms.append(self.data())
        super().handle_endtag(tag)

    def choose(self, task=False):
        (selected,) = [data for data in self.forms if ("new_task_title" in data) == task]
        return selected


def _destination(c, s, project, kind="item"):
    _create_project(c, s["owner_token"], project)
    response = _save(c, s, {"kind": kind, "title": f"Plan for {project}"}, project=project)
    assert response.status_code == 201, response.text
    return f"/projects/{project}/workspace", response.json()["record"]["id"]


def _preview(c, workspace, home, origin, relation="cite"):
    path = workspace + "/research-links"
    detail = c.get(workspace + "/record/" + home)
    assert path + "/" + home + "?direction=outgoing" in detail.text
    form = LinkForms(detail, path).choose()
    assert form["home_record_id"] == home and form["action"] == "preview"
    form.update(
        source_project_id="work",
        source_record_id=origin["id"],
        source_version=str(origin["version"]),
        relation=relation,
    )
    response = c.post(path, data=form)
    data = LinkForms(response, path).choose()
    assert data == {**form, "action": "apply"}
    assert origin["data"]["title"] in response.text
    assert "blockwart-research/v1" not in response.text
    assert "/static/research-links.js" in response.text and 'id="research-cancel"' in response.text
    return data


def test_record_entry_points_and_task_form_are_explicit(study):  # noqa: F811
    c, s = study
    idea = page(c, s, "Everyday clips", body("idea"))
    decision = make(c, s, "Check reuse", item_type="decision")
    _browser(c, s)
    detail = UI + "/record/" + idea["id"]
    response = c.get(detail + "?lang=de")
    assert "Forschungsverweise" in response.text and "Verwendet von" in response.text
    links = LINKS + "/" + idea["id"]
    assert links in response.text
    for invalid in [{"limit": 51}, {"cursor": "x" * 2049}, {"version": 0}]:
        assert c.get(links, params=invalid).status_code == 422
    assert LINKS + "/" + idea["id"] + "?version=1" in c.get(detail + "?version=1").text
    forms = LinkForms(response, LINKS)
    assert forms.choose()["relation"] == "cite"
    task = forms.choose(task=True)
    assert task["action"] == "preview" and task["new_task_title"] == ""
    assert task["source_record_id"] == idea["id"] and task["source_version"] == "1"
    assert task["relation"] == "promote" and task["source_project_id"] == "work"
    assert task["if_match"] == _etag(c, s)
    assert task["idempotency_key"] != forms.choose()["idempotency_key"]
    assert c.post(LINKS, data={**task, "csrf_token": "invalid"}).status_code == 403
    target = c.get(UI + "/record/" + decision["short_code"])
    assert '<option value="promote">' in target.text
    assert LinkForms(target, LINKS).choose()["home_record_id"] == decision["id"]
    blank = LinkForms(c.get(UI), LINKS).choose(task=True)
    assert blank["source_project_id"] == blank["source_record_id"] == blank["source_version"] == ""


def test_browser_pinned_backlinks_cursor_and_affected_answers(study):  # noqa: F811
    c, s = study
    material = source(c, s, "Original DGS material")
    hypothesis = page(c, s, "Viewpoint", body("hypothesis", scope="Two passages"))
    answer = page(
        c, s, "Scoped answer", body("answer", **answer_fields(material)), hypothesis, material
    )
    destinations = [_destination(c, s, "pilot"), _destination(c, s, "portal", "page")]
    _browser(c, s)
    for workspace, home in destinations:
        apply = _preview(c, workspace, home, material)
        path = workspace + "/research-links"
        out = path + "/" + home + "?direction=outgoing"
        assert "No visible links" in c.get(out).text
        saved = c.post(path, data=apply, follow_redirects=False)
        assert saved.status_code == 303 and saved.headers["location"] == out
        screen = c.get(out).text
        assert "The cited page version is unchanged." in screen
        assert "No review needed" not in screen
    changed = act(c, s, material, changes={"title": "Revised DGS", "lifecycle": "superseded"})
    assert changed.is_success, changed.text
    refs = LINKS + "/" + material["id"]
    first = c.get(refs + "?limit=1&version=1")
    assert first.status_code == 200 and "no-store" in first.headers["cache-control"]
    assert "/static/research-links.js" in first.text
    more = html.unescape(re.search(r'rel="next" href="([^"]+)"', first.text)[1])
    assert "version=1" in more and "direction=incoming" in more
    second = c.get(refs + more)
    assert second.status_code == 200 and 'rel="next"' not in second.text
    for workspace, home in destinations:
        pinned = workspace + "/record/" + home + "?cited_version=1#history"
        assert (pinned in first.text) != (pinned in second.text)
        assert c.get(pinned).status_code == 200
    assert "No visible links" in c.get(refs + "?version=2").text
    assert "Review needed" in first.text and "Superseded" in first.text
    assert "Original DGS material" in first.text and "Revised DGS" in first.text
    source_path = UI + "/record/" + material["id"]
    assert source_path + "?version=1" in first.text
    assert "Revised DGS" not in c.get(source_path + "?version=1").text
    assert "Revised DGS" in c.get(source_path).text
    affected = UI + "?kind=page&q=research%3Achanges%3A" + material["id"]
    assert affected in html.unescape(first.text)
    assert UI + "/record/" + answer["id"] in c.get(affected).text
    german = c.get(refs + "?lang=de")
    assert "Prüfung nötig" in german.text and "Ersetzt" in german.text


def test_browser_promotion_preserves_origin_and_retries_once(study):  # noqa: F811
    c, s = study
    idea = page(c, s, "Everyday clips", body("idea"))
    _browser(c, s)
    detail = UI + "/record/" + idea["id"]

    def task_preview():
        form = LinkForms(c.get(detail), LINKS).choose(task=True)
        form["new_task_title"] = "Review terms & consent"
        response = c.post(LINKS, data=form)
        apply = LinkForms(response, LINKS).choose(task=True)
        assert "Create task and save link" in response.text
        assert apply == {**form, "action": "apply"}
        return apply

    def items():
        return c.get(API + "/item", headers=_auth(s["owner_token"])).json()

    stale = task_preview()
    assert items()["total"] == 0
    assert c.post(LINKS, data={**stale, "action": ""}).status_code == 422
    assert c.post(LINKS, data={**stale, "csrf_token": "invalid"}).status_code == 403
    decision = make(c, s, "Reuse decision", item_type="decision")
    assert c.post(LINKS, data=stale).status_code == 412
    existing = _preview(c, UI, decision["id"], idea, "promote")
    assert c.post(LINKS, data=existing, follow_redirects=False).status_code == 303
    assert items()["total"] == 1
    apply = task_preview()
    created = c.post(LINKS, data=apply, follow_redirects=False)
    assert created.status_code == 303, created.text
    retry = c.post(LINKS, data=apply, follow_redirects=False)
    assert retry.status_code == 303 and retry.headers["location"] == created.headers["location"]
    assert items()["total"] == 2
    assert "Review terms &amp; consent" in c.get(created.headers["location"]).text
    assert read(c, s, idea)["version"] == 1


def test_browser_rechecks_both_projects_before_apply_and_after_revocation(study):  # noqa: F811
    c, s = study
    origin = source(c, s, "Restricted manual")
    workspace, home = _destination(c, s, "pilot")
    with s["session_factory"]() as session:
        viewer, _ = [
            create_object_grant(
                session,
                object_id=project,
                principal_id=s["human_admin_id"],
                role=role,
                scope=GrantScope.SELF,
            ).id
            for project, role in [("work", Role.VIEWER), ("pilot", Role.EDITOR)]
        ]
        session.commit()
    _browser(c, {"owner_session": s["admin_session"]})
    detail = c.get(UI + "/record/" + origin["id"])
    assert not LinkForms(detail, LINKS).forms
    path = workspace + "/research-links"
    apply = _preview(c, workspace, home, origin)
    saved = c.post(path, data=apply, follow_redirects=False)
    assert saved.status_code == 303, saved.text
    assert "Restricted manual" in c.get(saved.headers["location"]).text
    with s["session_factory"]() as session:
        assert revoke_object_grant(session, grant_id=viewer)
        session.commit()
    result = c.get(saved.headers["location"])
    assert "No visible links" in result.text and "no-store" in result.headers["cache-control"]
    assert "Restricted manual" not in result.text and origin["id"] not in result.text
    assert c.get(LINKS + "/" + origin["id"]).status_code == 404
    for mode in ["preview", "apply"]:
        for identity in [origin["id"], str(uuid4())]:
            request = {**apply, "action": mode, "source_record_id": identity}
            response = c.post(path, data=request, follow_redirects=False)
            assert response.status_code == 404
            assert "Restricted manual" not in response.text


def test_history_discards_data_and_never_resubmits_preview():
    script = """
        const assert = require("node:assert/strict");
        const code = require("node:fs").readFileSync(process.argv[1], "utf8");
        for (const cancel of [null, {href:"/projects/pilot/workspace"}]) {
          const events = {};
          const watch = (event, fn) => {events[event] = fn};
          const calls = [];
          const main = {replaceChildren(){calls.push("clear")}};
          const document = {
            querySelector: sel => sel === "main" ? main : cancel, addEventListener: watch,
          };
          require("node:vm").runInNewContext(code, {
            document, window:{addEventListener:watch},
            location:{reload(){calls.push("reload")}, replace(url){calls.push(url)}},
          });
          events.pageshow();
          events.pagehide();
          events.pageshow();
          document.hidden = true;
          events.visibilitychange();
          document.hidden = false;
          events.visibilitychange();
          const expected = cancel ? cancel.href : "reload";
          assert.deepEqual(calls, ["clear",expected,"clear",expected]);
        }
    """
    subprocess.run(["node", "-e", script, STATIC_DIR / "research-links.js"], check=True, timeout=10)


def test_link_version_is_not_an_evidence_check(study):  # noqa: F811
    from test_project_experiments import observation_fields, run_fields, search
    from test_project_research import mcp
    from test_research_links import command, links, send

    c, s = study
    hypothesis = page(c, s, "Viewpoint", body("hypothesis", scope="Two passages"))
    protocol, material = source(c, s, "Protocol"), source(c, s, "Material")
    run = page(
        c, s, "Run", body("run", **run_fields(protocol, material)), hypothesis, protocol, material
    )
    observation = page(c, s, "Measurement", body("observation", **observation_fields()), run)
    answer = page(
        c, s, "Original answer", body("answer", **answer_fields(observation)),
        hypothesis, observation,
    )
    workspace, home = _destination(c, s, "pilot")
    assert send(c, s, "pilot", command(answer, {"id": home})).is_success
    assert act(
        c,
        s,
        observation,
        changes={"body": body("observation", **observation_fields(measurement=1))},
    ).is_success

    def compare_versions(version):
        c.cookies.clear()
        incoming = links(c, s, answer).json()
        assert incoming == mcp(
            c, s, "get_project_record", record_id=answer["id"], link_direction="incoming"
        )
        (link,) = incoming["items"]
        assert link["source"]["version"] == 1 and link["source"]["current_version"] == version
        assert link["needs_review"] is (version != 1)
        record = read(c, s, answer)
        assert record == mcp(c, s, "get_project_record", record_id=answer["id"])
        assert record["version"] == version and record["context"]["research"]["needs_review"]
        assert record["data"]["body"] == answer["data"]["body"]
        assert [hit["id"] for hit in search(c, s)["items"]] == [answer["id"]]

    compare_versions(1)
    target = workspace + "/research-links/" + home + "?direction=outgoing"
    current = UI + "/record/" + answer["id"]
    check = UI + "?kind=page&q=research%3Achanges"
    _browser(c, s)
    for lang, status, scope, action in [
        (
            "en",
            "The cited page version is unchanged.",
            "This comparison does not check the evidence behind an answer.",
            "Check evidence for answers",
        ),
        (
            "de",
            "Die Version der zitierten Seite ist unverändert.",
            "Dieser Vergleich prüft nicht die Belege einer Antwort.",
            "Belege für Antworten prüfen",
        ),
    ]:
        screen = html.unescape(c.get(target + "&lang=" + lang).text)
        assert status in screen and scope in screen
        assert f'href="{check}">{action}</a>' in screen
        assert current in c.get(check).text
    c.cookies.clear()
    assert act(c, s, answer, changes={"title": "Renamed answer"}).is_success
    compare_versions(2)
    _browser(c, s)
    for lang, linked, latest in [
        ("en", "Linked version", "Current version"),
        ("de", "Verknüpfte Version", "Aktuelle Version"),
    ]:
        screen = c.get(target + "&lang=" + lang).text
        assert f'href="{current}?version=1">{linked} 1 · Original answer' in screen
        assert f'href="{current}">{latest} 2 · Renamed answer' in screen
    assert "Original answer" in c.get(current + "?version=1").text
    assert "Renamed answer" in c.get(current).text
    assert read(c, s, answer)["version"] == 2
