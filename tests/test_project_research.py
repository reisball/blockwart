"""Journey A: explicitly authored research, with no external acquisition or PM promotion."""

# ruff: noqa: F811 -- shared authenticated fixtures
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from instance_support import replace_instance
from test_project_management import act, make, overview, read
from test_project_management_ui import BrowserForm
from test_project_records import _auth, _browser, _create_project, _etag, _save

from blockwart.domain.auth import GrantScope, Role
from blockwart.mcp.server import call_tool
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.identity import issue_service_token

API = "/api/v1/projects/work/workspace"
UI = "/projects/work/workspace"
NOW = "2026-12-01T10:00:00Z"


@pytest.fixture
def study(root_client, root_state):
    _create_project(root_client, root_state["owner_token"], "work", category="research")
    return root_client, root_state


def body(kind, **values):
    return "blockwart-research/v1\n" + json.dumps({"type": kind, **values})


def citations(*records):
    return [
        {"relation": "informed_by", "target_id": r["id"], "target_version": r["version"]}
        for r in records
    ]


def page(c, s, title, content, *records):
    saved = _save(
        c,
        s,
        {
            "kind": "page",
            "title": title,
            "body": content,
            "relations": citations(*records),
        },
    )
    assert saved.status_code == 201, saved.text
    return saved.json()["record"]


def mcp(c, s, tool, **params):
    headers = {**_auth(s["owner_mcp_token"]), "X-Blockwart-Channel": "mcp"}

    def fetch(path, query):
        r = c.get(path, params={k: v for k, v in query.items() if v is not None}, headers=headers)
        assert r.is_success, r.text
        return r.json()

    def request(method, path, payload, extra):
        r = c.request(method, path, json=payload, headers={**headers, **extra})
        assert r.is_success, r.text
        return r.json()

    response = call_tool(
        f"blockwart.{tool}", {"object_id": "work", **params}, fetcher=fetch, requester=request
    )
    return json.loads(response["content"][0]["text"])


def test_journey_a_same_pinned_evidence_across_rest_ui_mcp(study):
    c, s = study
    idea = page(c, s, "Contribute everyday DGS videos by phone", body("idea"))
    criteria = ["Free sentence", "Independent review", "Implementation accessible"]
    matrix = page(c, s, "Collection platforms", body("comparison", criteria=criteria), idea)
    question = make(
        c, s, "Can we reuse a platform?", item_type="question", relations=citations(idea, matrix)
    )
    alpha = page(c, s, "Common A (synthetic)", body("subject", category="software"))
    beta = page(c, s, "Prompt B (synthetic)", body("subject", category="software"))
    doc = page(
        c,
        s,
        "Manual 1.0",
        body(
            "source",
            url="https://example.invalid/manual",
            section="Review",
            retrieved_at=NOW,
        ),
    )
    check = page(c, s, "Lab log", body("source", identifier="check-001", retrieved_at=NOW))

    def finding(title, index, result, grade, *links, verified=False):
        return page(
            c,
            s,
            title,
            body(
                "finding",
                criterion=criteria[index],
                result=result,
                grade=grade,
                observed_at=NOW,
                scope="Phone pilot",
                limitations="No deployment test",
                verified_at=NOW if verified else None,
            ),
            *links,
        )

    claim = finding("Manual describes review", 1, "yes", "source_backed", alpha, doc)
    failed = finding("Repository returned 404", 2, "no", "observed", alpha, check)
    counter = finding("Review missing in demo", 1, "no", "observed", alpha, check)
    verified = finding("Reviewer confirmed", 1, "yes", "observed", beta, check, verified=True)
    inference = finding("Prompted only", 0, "partial", "inferred", beta, verified)
    matrix = act(
        c,
        s,
        matrix,
        changes={
            "relations": citations(idea, alpha, beta, claim, counter, failed, verified, inference)
        },
    ).json()["record"]
    proposal = mcp(
        c,
        s,
        "save_project_record",
        if_match=_etag(c, s),
        idempotency_key="journey-a-proposal",
        record={
            "kind": "page",
            "title": "Clarify reuse first",
            "body": body(
                "recommendation",
                rationale="Review claims disagree",
                alternatives="Contribute upstream or build nothing",
                uncertainties="Partner demand",
            ),
            "relations": citations(matrix),
        },
    )["record"]
    follow_up = make(
        c, s, "Will a partner accept samples?", item_type="question", relations=citations(proposal)
    )
    # Neither a source edit nor a newer interpretation replaces historical evidence.
    assert act(c, s, doc, changes={"title": "Manual 2.0"}).is_success
    assert act(c, s, claim, changes={"title": "Revisited"}).is_success
    result = read(c, s, matrix)
    assert mcp(c, s, "get_project_record", record_id=matrix["short_code"]) == result
    research = result["context"]["research"]
    assert {r["id"] for r in research["backlinks"]} == {question["id"], proposal["id"]}
    a, b = [row["cells"] for row in research["rows"]]
    assert [cell["result"] for cell in a] == ["unknown", "mixed", "no"]
    assert [cell["result"] for cell in b] == ["partial", "yes", "unknown"]
    assert b[1]["verified_yes"] and not any(cell["verified_yes"] for cell in a)
    assert not any(all(cell["verified_yes"] for cell in row[:2]) for row in (a, b))
    old, conflict = a[1]["findings"]
    assert old["title"] == "Manual describes review" and conflict["result"] == "no"
    assert old["current_version"] == 2 and old["grade"] == "source_backed"
    source = old["citations"][1]
    assert source["title"] == "Manual 1.0" and source["version"] == 1
    assert source["current_version"] == 2 and old["limitations"] == "No deployment test"
    assert a[2]["findings"][0]["title"] == "Repository returned 404"
    assert b[0]["findings"][0]["grade"] == "inferred"
    assert read(c, s, proposal)["context"]["research"]["backlinks"][0]["id"] == follow_up["id"]
    hits = mcp(c, s, "search_project_workspace", q="research:finding", limit=2)
    assert hits["total"] == 5 and len(hits["items"]) == 2 and hits["next_cursor"]
    assert (
        hits
        == c.get(API + "/search?q=research:finding&limit=2", headers=_auth(s["owner_token"])).json()
    )
    # Reconstructing the pinned evidence from page lists also needs both old versions.
    pages = mcp(c, s, "list_project_records", kind="page")
    assert all("research" not in p["context"] for p in pages["items"])
    previous = [
        mcp(c, s, "list_project_record_history", record_id=record["id"]) for record in (claim, doc)
    ]

    def size(value):
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

    print(
        "Journey A — pages + 2 histories:",
        size(pages) + sum(map(size, previous)),
        "bytes; comparison detail:",
        size(result),
        "bytes",
    )
    assert overview(c, s)["coverage"]["denominator"] == 0
    work = mcp(c, s, "list_project_records", kind="item")
    assert [r["data"]["item_type"] for r in work["items"]] == ["question", "question"]
    assert all(r["data"]["status"] == "open" for r in work["items"])
    _browser(c, s)
    screen = c.get(UI + "/record/" + matrix["id"])
    for value in [
        "Manual 1.0",
        "Repository returned 404",
        "No deployment test",
        "Verified yes",
        "Mixed results",
        "Unknown",
        "Inferred",
        "Can we reuse a platform?",
    ]:
        assert value in screen.text
    filtered = c.get(
        UI + "/record/" + matrix["id"],
        params={"subject": alpha["id"], "criterion": criteria[1]},
    )
    table = filtered.text.split("<tbody>")[1].split("</tbody>")[0]
    assert "Common A" in table and "Manual describes review" in table
    assert "Prompt B" not in table and "Repository returned 404" not in table
    citation = UI + "/record/" + doc["id"] + "?version=1"
    assert citation in screen.text
    version = c.get(citation)
    assert "Manual 1.0" in version.text and "https://example.invalid/manual" in version.text
    assert "Manual 2.0" not in version.text
    assert "No approval" in c.get(UI + "/record/" + proposal["id"]).text
    assert "Mixed results" in c.get(UI + "/record/" + matrix["id"] + "?version=2").text
    assert "Mixed results" not in c.get(UI + "/record/" + matrix["id"] + "?version=1").text


def test_browser_selective_adoption_recovery_and_idea_history(study):
    c, s = study
    report = page(c, s, "Prior report", "Intro\nConsider phones\nConsider phones\nUntouched")
    _browser(c, s)
    editor = UI + "?kind=page&research_type=idea&adopt=" + report["id"]
    preview = c.get(editor)
    assert "3 · Consider phones" in preview.text and "Untouched" in preview.text
    form = BrowserForm(preview.text).data()
    form.update(title="Everyday phone clips", origin_line="3")
    invalid = c.post(UI, data={**form, "origin_line": "8"}, follow_redirects=False)
    assert invalid.status_code == 422, invalid.text
    assert read(c, s, report)["version"] == 1
    saved = c.post(UI, data=form, follow_redirects=False)
    assert saved.status_code == 303, saved.text
    location = saved.headers["location"]
    assert c.post(UI, data=form, follow_redirects=False).headers["location"] == location
    duplicate = BrowserForm(c.get(editor).text).data()
    duplicate.update(title="Retried with fresh key", origin_line="3")
    assert c.post(UI, data=duplicate, follow_redirects=False).status_code == 409
    duplicate.update(origin_line="2", idempotency_key=uuid4().hex)
    assert c.post(UI, data=duplicate, follow_redirects=False).status_code == 303
    item_id = location.split("/")[-1]
    detail = c.get(location)
    assert "Report line 3" in detail.text and "?version=1#line-3" in detail.text
    assert "Untouched" in c.get(UI + "/record/" + report["id"] + "?version=1").text
    for status, reason in [
        ("parked", "Wait for terms"),
        ("exploring", "Terms released"),
        ("evaluated", "Compared options"),
    ]:
        edit = c.get(UI + "?kind=page&edit_id=" + item_id)
        fields = BrowserForm(edit.text).data()
        fields.update(research_state=status, research_reason=reason)
        assert c.post(UI, data=fields, follow_redirects=False).status_code == 303
    revisions = mcp(c, s, "list_project_record_history", record_id=item_id)
    assert len(revisions["items"]) == 4
    assert all(v["origin"] == "ui" and v["author_label"] for v in revisions["items"])
    assert "evaluated" in revisions["items"][0]["data"]["body"]
    legacy = _save(c, s, {"kind": "page", "title": "Edited by legacy client"}, record_id=item_id)
    assert legacy.is_success, legacy.text
    assert legacy.json()["record"]["data"]["body"] == revisions["items"][0]["data"]["body"]
    assert legacy.json()["record"]["data"]["relations"] == citations(report)
    assert read(c, s, report)["data"] == report["data"]
    assert mcp(c, s, "list_project_records", kind="item")["total"] == 0
    assert "Edited by legacy client" in c.get(UI + "?q=research:idea").text


def test_browser_comparison_editor_round_trip(study):
    c, s = study
    _browser(c, s)

    def create(kind, title, *links, **fields):
        form = BrowserForm(c.get(UI + "?kind=page&research_type=" + kind).text).data()
        form.update(title=title, **{f"research_{k}": v for k, v in fields.items()})
        for i, record_id in enumerate(links):
            form["relation_target"][i] = record_id
        response = c.post(UI, data=form, follow_redirects=False)
        assert response.status_code == 303, response.text
        return response.headers["location"].split("/")[-1]

    subject = create("subject", "Example", category="Platform")
    source = create("source", "Terms", retrieved_at=NOW, identifier="Manual v1")
    finding = create(
        "finding",
        "No export",
        subject,
        source,
        result="no",
        grade="source_backed",
        observed_at=NOW,
        criterion="Export",
        scope="Trial",
        limitations="No independent test",
    )
    comparison = create("comparison", "Review", subject, finding, criteria="Export\nPrice")
    recommendation = create(
        "recommendation",
        "Wait for terms",
        comparison,
        rationale="No export",
        alternatives="Do nothing",
        uncertainties="Licensing",
    )
    assert "Vorläufige Empfehlung" in c.get(UI + "/record/" + recommendation + "?lang=de").text
    cells = read(c, s, {"id": comparison})["context"]["research"]["rows"][0]["cells"]
    assert [cell["result"] for cell in cells] == ["no", "unknown"]
    assert cells[0]["findings"][0]["citations"][1]["id"] == source


def test_research_visibility_rechecked_revocation_and_instance(study):
    c, s = study
    alpha = page(c, s, "Private candidate", body("subject"))
    matrix = page(c, s, "Private matrix", body("comparison", criteria=["Access"]), alpha)
    reader = _auth(s["scoped_token"])
    detail = API + "/record/" + matrix["id"]
    search = API + "/search?q=Private&limit=1"
    with s["session_factory"]() as session:
        create_object_grant(
            session,
            object_id="work",
            principal_id=s["scoped_id"],
            role=Role.DISCOVERER,
            scope=GrantScope.SELF,
        )
        session.commit()
    assert c.get(detail, headers=reader).status_code == 404
    assert c.get(search, headers=reader).status_code == 404
    with s["session_factory"]() as session:
        grant = create_object_grant(
            session,
            object_id="work",
            principal_id=s["scoped_id"],
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
        gid = grant.id
        human = create_object_grant(
            session,
            object_id="work",
            principal_id=s["human_admin_id"],
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
        human_id = human.id
        token = issue_service_token(
            session, principal_id=s["scoped_id"], name="research-reader", audience="mcp"
        ).value
        session.commit()
    expected = read(c, s, matrix)
    assert c.get(detail, headers=reader).json() == expected
    assert (
        mcp(c, {"owner_mcp_token": token}, "get_project_record", record_id=matrix["id"]) == expected
    )
    _browser(c, {"owner_session": s["admin_session"]})
    browser_path = UI + "/record/" + matrix["id"] + "?version=1"
    assert "Private candidate" in c.get(browser_path).text
    c.cookies.clear()
    cursor = c.get(search, headers=reader).json()["next_cursor"]
    assert cursor
    denied = _save(
        c, s, {"kind": "page", "title": "Denied", "body": body("idea")}, token=s["scoped_token"]
    )
    assert denied.status_code == 403
    with s["session_factory"]() as session:
        assert revoke_object_grant(session, grant_id=gid)
        assert revoke_object_grant(session, grant_id=human_id)
        session.commit()
    _browser(c, {"owner_session": s["admin_session"]})
    screen = c.get(browser_path)
    assert screen.status_code == 404 and "Private" not in screen.text
    c.cookies.clear()
    response = c.get(detail, headers={**_auth(token), "X-Blockwart-Channel": "mcp"})
    assert response.status_code == 404 and "Private" not in response.text
    for path in [detail, search + "&cursor=" + cursor, API + "/history/" + matrix["id"]]:
        response = c.get(path, headers=reader)
        assert response.status_code == 404 and "Private" not in response.text
    _create_project(c, s["owner_token"], "other", category="research")
    bad = _save(
        c,
        s,
        {
            "kind": "page",
            "title": "Cross-instance",
            "body": body("idea"),
            "relations": citations(alpha),
        },
        project="other",
    )
    assert bad.status_code == 404
    with s["session_factory"]() as session:
        assert replace_instance(session, "work")
        session.commit()
    assert c.get(detail, headers=_auth(s["owner_token"])).status_code == 404
    assert mcp(c, s, "search_project_workspace", q="Private")["total"] == 0
    _browser(c, s)
    assert c.get(UI + "/record/" + matrix["id"] + "?version=1").status_code == 404


def test_research_requires_scoped_citations_and_valid_dates(study):
    c, s = study
    candidate = page(c, s, "Software", body("subject"))
    source = page(c, s, "Manual", body("source", identifier="manual", retrieved_at=NOW))
    facts = dict(
        criterion="Export",
        grade="source_backed",
        result="yes",
        scope="Web",
        limitations="Not tested",
        observed_at=NOW,
    )
    finding = page(c, s, "Manual says yes", body("finding", **facts), candidate, source)
    wrong = page(c, s, "Other candidate", body("subject"))
    for content, links in [
        (body("source", url="javascript:invalid", retrieved_at=NOW), []),
        (body("source", identifier="a", retrieved_at="not a date"), []),
        (body("idea", state="parked"), []),
        (body("idea", state="adopted"), []),
        (body("comparison", criteria=["A", "A"]), []),
        (body("finding", **facts), [candidate]),
        (body("finding", **facts), [candidate, wrong, source]),
        (body("finding", **facts, verified_at=NOW), [candidate, source]),
        (body("finding", **{**facts, "grade": "inferred"}), [candidate]),
        (body("comparison", criteria=["Export"]), [wrong, finding]),
        (body("comparison", criteria=["Import"]), [candidate, finding]),
        (
            body("recommendation", rationale="Wait", alternatives="None", uncertainties="?"),
            [source],
        ),
    ]:
        invalid = _save(
            c,
            s,
            {"kind": "page", "title": "Rejected", "body": content, "relations": citations(*links)},
        )
        assert invalid.status_code == 422, invalid.text
    assert act(c, s, finding, changes={"body": "Accidental overwrite"}).status_code == 422
    assert act(c, s, finding, changes={"relations": citations(candidate)}).status_code == 422
    assert read(c, s, finding)["version"] == 1
    assert mcp(c, s, "list_project_records", kind="page")["total"] == 4


def test_concurrent_adoption_then_reopen_with_record_cas(study):
    c, s = study
    report = page(c, s, "Existing page", "Selected\nNot selected")
    etag = _etag(c, s)
    data = {
        "kind": "page",
        "title": "Research idea",
        "body": body("idea", origin={"page_id": report["id"], "line": 1}),
        "relations": citations(report),
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda key: _save(c, s, data, key=key, etag=etag),
                ["adoption-first-0001", "adoption-second-0002"],
            )
        )
    assert sorted(result.status_code for result in results) == [201, 412]
    created = next(result.json()["record"] for result in results if result.is_success)
    assert _save(c, s, data).status_code == 409
    assert (
        act(
            c, s, created, changes={"body": body("idea", state="parked", reason="Later")}
        ).status_code
        == 422
    )

    def transition(state):
        return {
            "body": body(
                "idea", state=state, reason="Review", origin={"page_id": report["id"], "line": 1}
            )
        }

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda status: act(c, s, created, changes=transition(status)),
                ["parked", "evaluated"],
            )
        )
    assert sorted(result.status_code for result in results) == [200, 412]
    assert read(c, s, created)["version"] == 2
    assert read(c, s, report)["version"] == 1


def test_ordinary_project_keeps_prose_and_workflows(root_client, root_state):
    c, s = root_client, root_state
    _create_project(c, s["owner_token"], "work")
    plain = page(c, s, "Ordinary report", '# Ideas\n{"type":"idea","state":"parked"}')
    assert "research" not in read(c, s, plain)["context"]
    assert act(c, s, plain, changes={"body": "New prose"}).is_success
    assert make(c, s, "Work", relations=citations(plain))["data"]["item_type"] == "task"
    _browser(c, s)
    screen = c.get(UI + "?kind=page")
    assert "New prose" in screen.text and "research_type" not in screen.text


def test_research_and_project_context_keep_the_same_pin_after_source_edit(study):
    c, s = study
    source = page(c, s, "Initial manual", body("source", identifier="print-01", retrieved_at=NOW))
    subject = page(c, s, "Local prototype", body("subject"))
    claim = page(
        c,
        s,
        "Manual mentions recording",
        body(
            "finding",
            criterion="Recording",
            result="yes",
            grade="source_backed",
            observed_at=NOW,
            scope="Manual",
            limitations="Not tested",
        ),
        subject,
        source,
    )
    changed = act(
        c,
        s,
        source,
        changes={
            "title": "Revised manual",
            "body": body("source", identifier="print-02", retrieved_at=NOW),
        },
    )
    assert changed.is_success, changed.text
    _browser(c, s)
    context = "/projects/work/context?record_id=" + claim["id"]
    source_path = UI + "/record/" + source["id"]
    finding = c.get(UI + "/record/" + claim["id"])
    assert context in finding.text and source_path + "?version=1" in finding.text
    graph = c.get(context)
    assert "Revised manual" in graph.text and "Referenced content has changed" in graph.text
    assert source_path + "?cited_version=1#history" in graph.text
    history = c.get(source_path + "?cited_version=1").text.split('id="history"')[1]
    pinned = c.get(source_path + "?version=1")
    assert pinned.status_code == 200 and "blockwart-research/v1" not in pinned.text
    for view in (history, pinned.text):
        assert "Initial manual" in view and "print-01" in view
        assert "Revised manual" not in view and "print-02" not in view
    assert "print-02" in c.get(source_path).text


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Gebärden", True),
        ('"Frage"', True),
        ("Straße im Alltag", True),
        ("research:finding", True),
        ("criterion", False),
        ("limitations", False),
    ],
)
def test_workspace_search_uses_the_same_research_prose_as_local_search(study, query, expected):
    c, s = study
    subject = page(c, s, "Example tool", body("subject"))
    content = body(
        "finding",
        criterion="Free speech",
        grade="observed",
        result="partial",
        observed_at=NOW,
        scope='Gebärden: "Frage" auf der Straße\nim Alltag',
        limitations="Prototype",
    )
    assert r"Geb\u00e4rden" in content
    finding = page(c, s, "Pilot evaluation", content, subject)
    local = mcp(c, s, "search_project_workspace", q=query)
    expected_ids = [finding["id"]] if expected else []
    assert [row["id"] for row in local["items"] if row["kind"] == "page"] == expected_ids

    params = {"q": query, "kind": "page"}
    url = "/api/v1/workspace/search"
    result = c.get(url, params=params, headers=_auth(s["owner_token"])).json()
    assert [row["id"] for row in result["items"]] == expected_ids
    assert result["total"] == len(expected_ids)

    def fetch(path, args):
        assert path == url
        response = c.get(
            path,
            params={k: v for k, v in args.items() if v is not None},
            headers={**_auth(s["owner_mcp_token"]), "X-Blockwart-Channel": "mcp"},
        )
        assert response.is_success
        return response.json()

    reply = call_tool("blockwart.search_workspaces", params, fetcher=fetch)
    assert json.loads(reply["content"][0]["text"]) == result
    _browser(c, s)
    screen = c.get("/workspace/search", params=params)
    assert screen.status_code == 200 and ("Pilot evaluation" in screen.text) == expected
    if expected:
        excerpt = result["items"][0]["excerpt"]
        assert "Gebärden" in excerpt and "Straße im Alltag" in excerpt
        for text in (excerpt, screen.text):
            assert "blockwart-research/v1" not in text and "limitations" not in text
    hidden = c.get(url, params=params, headers=_auth(s["scoped_token"])).json()
    assert hidden["total"] == 0 and not hidden["items"]
