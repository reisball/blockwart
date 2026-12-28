"""All six questions of #377 on a shared synthetic workspace, read as viewers."""

from collections import Counter
from uuid import uuid4

from catalog_root_support import root_client, root_state  # noqa: F401
from test_project_experiments import (
    answer_fields,
    observation_fields,
    run_fields,
    search,
    source,
)
from test_project_management import act, make, read
from test_project_records import _auth, _browser, _create_project, _etag, _save
from test_project_research import API, NOW, UI, body, citations, mcp, page, study  # noqa: F401
from test_research_links import command, links

from blockwart.domain.auth import GrantScope, Role
from blockwart.services.access import create_object_grant
from blockwart.services.identity import issue_service_token


def _platforms(c, s):
    report = page(c, s, "Prior report", "Data gap\nConsider everyday phone messages")
    idea = page(
        c,
        s,
        "Contribute everyday DGS videos by phone",
        body("idea", origin={"page_id": report["id"], "line": 2}),
        report,
    )
    criteria = ["Free DGS sentence", "Independent review", "Implementation accessible"]
    matrix = page(c, s, "Collection platforms", body("comparison", criteria=criteria), idea)
    make(c, s, "Can we reuse a platform?", item_type="question", relations=citations(idea, matrix))
    alpha = page(c, s, "Common A", body("subject", category="software"))
    beta = page(c, s, "Prompt B", body("subject", category="software"))
    manual = source(c, s, "Manual 1.0")
    log = source(c, s, "Lab log")

    def finding(title, subject, basis, index, result, grade, **extra):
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
                **extra,
            ),
            subject,
            basis,
        )

    claim = finding("Manual describes review", alpha, manual, 1, "yes", "source_backed")
    selected = citations(
        idea,
        alpha,
        beta,
        claim,
        finding("Review missing in demo", alpha, log, 1, "no", "observed"),
        finding("Repository returned 404", alpha, log, 2, "no", "observed"),
        finding("Prompted only", beta, log, 0, "partial", "inferred"),
        finding("Reviewer confirmed", beta, log, 1, "yes", "observed", verified_at=NOW),
    )
    matrix = act(c, s, matrix, changes={"relations": selected}).json()["record"]
    proposal = page(
        c,
        s,
        "Clarify reuse first",
        body(
            "recommendation",
            rationale="Review claims disagree; no verified free capture",
            alternatives="Contribute upstream or build nothing",
            uncertainties="Reconsider if partner demand is confirmed and reuse fails",
        ),
        matrix,
    )
    make(
        c, s, "Will a partner accept samples?", item_type="question", relations=citations(proposal)
    )
    assert act(c, s, manual, changes={"title": "Manual 2.0"}).is_success
    return matrix, claim


def _camera(c, s):
    claim = page(c, s, "Frontal alone restores meaning", body("hypothesis", scope="Paired views"))
    make(c, s, "Is angle sufficient?", item_type="question", relations=citations(claim))
    method = source(c, s, "Local semantic evaluation")
    files = source(c, s, "Synthetic paired originals")
    black = source(c, s, "Black frames")
    technical = page(c, s, "Pipeline runs", body("hypothesis", scope="Checkpoint only"))

    def trial(title, result, *, hypothesis=claim, protocol=method, material=files, obs=None, **kw):
        run = page(
            c,
            s,
            title,
            body("run", **(run_fields(protocol, material) | kw)),
            hypothesis,
            protocol,
            material,
        )
        return page(c, s, result, body("observation", **observation_fields(**(obs or {}))), run)

    passed = trial(
        "Technical check",
        "Technical pass",
        hypothesis=technical,
        protocol=source(c, s, "Preprocessing check"),
        material=source(c, s, "Checkpoint"),
        expected="Checkpoint loads",
        criterion="Preprocessing completes",
        grouping="One smoke test",
        sample_unit="Check",
        split="Not applicable",
        obs=dict(
            measurement=1,
            denominator=1,
            unit="checks",
            limitations="Not semantic",
            interpretation="supported",
        ),
    )
    page(
        c,
        s,
        "Checkpoint still usable",
        body(
            "answer",
            **answer_fields(
                passed,
                scope="Technical only",
                conclusion="Preprocessing works",
                rationale="Smoke test passed",
                uncertainties="Semantic quality unknown",
                follow_up="Check meaning?",
            ),
        ),
        technical,
        passed,
    )
    a = trial("Originals A", "A misses all originals")
    b = trial(
        "Originals B", "B misses all originals", configuration="Local model B@1; no messenger"
    )
    variants = trial(
        "Variants A",
        "Additional preprocessing misses",
        sample_unit="Variant",
        grouping="Same two passages; not independent",
        obs=dict(denominator=12, unit="variants preserving meaning"),
    )
    control = trial(
        "Negative control",
        "Text on black frames",
        material=black,
        grouping="One control",
        split="Separate negative control",
        sample_unit="Control",
        expected="Silence",
        criterion="No generated text",
        obs=dict(
            measurement=1,
            denominator=1,
            unit="outputs",
            interpretation="inconclusive",
            limitations="Ungrounded output; not proof of cause",
        ),
    )
    roles = {r["id"]: "supported_by" for r in (a, b, variants)}
    roles[control["id"]] = "qualified_by"
    fields = answer_fields(a, roles=roles)
    answer = page(c, s, "Angle remedy", body("answer", **fields), claim, a, b, variants, control)
    make(c, s, fields["follow_up"], item_type="question", relations=citations(answer))
    changes = {
        "title": "Corrected manifest",
        "body": body("source", identifier="Paired originals", edition="B", retrieved_at=NOW),
    }
    assert act(c, s, files, changes=changes).is_success


def _viewers(s):
    # Reuse the read helpers' credential slots, not the setup owner's privileges.
    with s["session_factory"]() as session:
        for principal in (s["scoped_id"], s["human_admin_id"]):
            create_object_grant(
                session,
                object_id="work",
                principal_id=principal,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
        token = issue_service_token(
            session, principal_id=s["scoped_id"], name="journeys", audience="mcp"
        ).value
        session.commit()
    return dict(
        owner_token=s["scoped_token"], owner_mcp_token=token, owner_session=s["admin_session"]
    )


def _screen(c, s, path=UI, **params):
    _browser(c, s)
    try:
        response = c.get(path, params=params)
        assert response.status_code == 200
        return response.text
    finally:
        c.cookies.clear()


def _find(c, s, query, *titles):
    hits = search(c, s, query, limit=2)
    assert not hits["next_cursor"] and hits["total"] == len(titles)
    assert {hit["title"] for hit in hits["items"]} == set(titles)
    # Ordinary workspace lists below the search also link to these pages.
    results = _screen(c, s, kind="page", q=query).split('name="q"')[1].split("</section>")[0]
    assert results.count(f'href="{UI}/record/') == len(titles)
    for hit in hits["items"]:
        assert f'href="{UI}/record/{hit["id"]}">{hit["title"]}</a>' in results
        assert hit["text"] in results
    return {hit["title"]: hit for hit in hits["items"]}


def _pin(link):
    return f"{UI}/record/{link['id']}?version={link['version']}"


def _detail(c, s, link):
    document = read(c, s, link)
    assert document == mcp(c, s, "get_project_record", record_id=link["id"])
    research = document["context"]["research"]
    screen = _screen(c, s, UI + "/record/" + link["id"])
    assert link["title"] == document["data"]["title"] and link["title"] in screen
    panel = screen.split('id="research">')[1].split("</section>")[0]
    for ref in research["citations"]:
        assert _pin(ref) in panel and ref["title"] in panel
    for ref in research["backlinks"]:
        assert f'href="{UI}/record/{ref["id"]}"' in panel and ref["title"] in panel
    return research, panel


def _check_platforms(c, s):
    ideas = _find(c, s, "research:idea", "Contribute everyday DGS videos by phone")
    (hit,) = ideas.values()
    idea, screen = _detail(c, s, hit)
    assert idea["state"] == "captured" and "Captured" in screen
    (report,) = idea["citations"]
    assert report["title"] == "Prior report" and report["version"] == 1
    assert idea["origin"] == {"page_id": report["id"], "line": 2}
    assert _pin(report) + "#line-2" in screen
    matrix = next(r for r in idea["backlinks"] if r["type"] == "comparison")
    comparison, screen = _detail(c, s, matrix)
    a, b = comparison["rows"]
    assert [a["subject"]["title"], b["subject"]["title"]] == ["Common A", "Prompt B"]
    assert comparison["criteria"][:2] == ["Free DGS sentence", "Independent review"]
    assert all(f">{criterion}</th>" in screen for criterion in comparison["criteria"])
    table = screen.split("<tbody>")[1].split("</tbody>")[0]
    for row, html, expected in zip(
        (a, b),
        table.split("<tr>")[1:],
        [("unknown", "mixed", "no"), ("partial", "yes", "unknown")],
        strict=True,
    ):
        assert _pin(row["subject"]) in html
        assert tuple(cell["result"] for cell in row["cells"]) == expected
        assert not all(cell["verified_yes"] for cell in row["cells"][:2])
        for cell, td in zip(row["cells"], html.split("<td>")[1:], strict=True):
            label = "Mixed results" if cell["result"] == "mixed" else cell["result"].capitalize()
            assert td.startswith(label)
            assert ("Verified yes" in td) == cell["verified_yes"]
            if cell["result"] == "unknown":
                assert not cell["findings"]
            for finding in cell["findings"]:
                assert _pin(finding) in td and finding["title"] in td
                assert finding["grade"].replace("_", "-").capitalize() in td
                assert finding["scope"] == "Phone pilot" and "Phone pilot" in td
                assert finding["limitations"] == "No deployment test" and "No deployment test" in td
                assert all(_pin(r) in td for r in finding["citations"])
    claim, counter = a["cells"][1]["findings"]
    assert claim["grade"] == "source_backed" and counter["result"] == "no"
    manual = claim["citations"][1]
    assert (manual["title"], manual["version"], manual["current_version"]) == ("Manual 1.0", 1, 2)
    assert a["cells"][2]["findings"][0]["title"] == "Repository returned 404"
    assert b["cells"][0]["findings"][0]["grade"] == "inferred" and b["cells"][1]["verified_yes"]
    assert "Manual 1.0" in table and "Current version 2" in table

    proposal = next(r for r in comparison["backlinks"] if r["type"] == "recommendation")
    recommendation, screen = _detail(c, s, proposal)
    (basis,) = recommendation["citations"]
    assert basis["id"] == matrix["id"] and basis["version"] == matrix["version"] == 2
    assert "No approval" in screen and "Reconsider if partner demand" in screen
    for field in ("rationale", "alternatives", "uncertainties"):
        assert recommendation[field] in screen
    (follow,) = recommendation["backlinks"]
    assert follow["title"] == "Will a partner accept samples?" and follow["status"] == "open"


def _check_camera(c, s, question):
    inquiry, _ = _detail(c, s, question)
    (hypothesis,) = inquiry["citations"]
    assert hypothesis["role"] == "investigates"
    claim, _ = _detail(c, s, hypothesis)
    answers = _find(c, s, "research:answers", "Angle remedy", "Checkpoint still usable")
    assert [r["id"] for r in claim["backlinks"] if r["role"] == "answered_by"] == [
        answers["Angle remedy"]["id"]
    ]
    semantic, screen = _detail(c, s, answers["Angle remedy"])
    technical, tech_screen = _detail(c, s, answers["Checkpoint still usable"])
    for answer, panel in [(semantic, screen), (technical, tech_screen)]:
        assert "not a positive result, decision or requirement acceptance" in panel
        assert "Reassess answer" not in panel
        for field in ("scope", "conclusion", "rationale", "uncertainties", "follow_up"):
            assert answer[field] in panel
        details = panel.split("<details>")[1:]
        for trial, section in zip(answer["experiments"], details, strict=True):
            html = section.split("</details>")[0]
            obs, run = trial["observation"], trial["run"]
            assert obs["role"].replace("_", " ").capitalize() in html
            assert run["execution"] == "completed" and "Completed" in html
            assert _pin(run) in html and _pin(obs) in html
            assert f"{obs['measurement']} / {obs['denominator']} {obs['unit']}" in html
            assert obs["interpretation"].capitalize() in html and obs["limitations"] in html
            for field in ("configuration", "sample_unit", "grouping", "split", "criterion"):
                assert run[field] in html
            assert {ref["role"] for ref in trial["inputs"]} == {"protocol", "material", "tests"}
            for ref in trial["inputs"]:
                assert _pin(ref) in html and ref["title"] in html

    a, b, variants, control = semantic["experiments"]
    assert semantic["conclusion"] == "Frontal alone insufficient here"
    assert semantic["backlinks"][0]["title"] == semantic["follow_up"]
    assert "No population estimate or clean angle effect" in screen
    for trial, model in [(a, "A@1"), (b, "B@1")]:
        assert model in trial["run"]["configuration"]
        assert "two distinct passages, one signer" in trial["run"]["grouping"]
        assert "no unseen signer" in trial["run"]["split"]
    assert "Same two passages; not independent" in variants["run"]["grouping"]
    for trial, denominator in [(a, 4), (b, 4), (variants, 12)]:
        obs = trial["observation"]
        assert (obs["measurement"], obs["denominator"], obs["interpretation"]) == (
            0,
            denominator,
            "contradicted",
        )
        assert "not an independent back-translation" in obs["limitations"]
    assert control["observation"]["role"] == "qualified_by"
    assert control["observation"]["interpretation"] == "inconclusive"
    assert "Text on black frames" in screen and "not proof of cause" in screen
    (passed,) = technical["experiments"]
    check = passed["observation"]
    assert (check["measurement"], check["denominator"], check["interpretation"]) == (
        1,
        1,
        "supported",
    )
    assert "Preprocessing works" in tech_screen and "Not semantic" in tech_screen

    pending = _find(c, s, "research:changes", "Angle remedy")
    assert pending["Angle remedy"]["id"] == answers["Angle remedy"]["id"]
    assert "v1 → v2" in pending["Angle remedy"]["text"]
    assert semantic["needs_review"] and not technical["needs_review"]
    assert (
        "Answers needing reassessment" in screen
        and "Answers needing reassessment" not in tech_screen
    )
    by_run = {trial["run"]["id"]: trial for trial in (a, b, variants)}
    assert len(semantic["changes"]) == 3
    for change in semantic["changes"]:
        obs, run, old = change["path"]
        trial = by_run.pop(run["id"])
        assert obs["id"] == trial["observation"]["id"]
        inputs = {ref["role"]: ref for ref in trial["inputs"]}
        assert inputs["protocol"]["title"] == "Local semantic evaluation"
        assert old["role"] == "material" and _pin(old) == _pin(inputs["material"])
        assert (old["title"], old["version"], old["edition"]) == (
            "Synthetic paired originals",
            1,
            "A",
        )
        current = change["current"]
        assert (current["id"], current["version"], current["edition"]) == (old["id"], 2, "B")
        assert _pin(old) in screen and _pin(current) in screen and "Corrected manifest" in screen


def _reuse(c, owner, matrix, claim):
    for project, version in (("portal", 1), ("evaluation", 2)):
        _create_project(c, owner["owner_token"], project)
        row = _save(
            c,
            owner,
            {
                "kind": "page",
                "title": f"{project} proposal",
                "body": "Consider reuse; no approval.",
            },
            project=project,
        ).json()["record"]
        with owner["session_factory"]() as db:
            for principal in (owner["scoped_id"], owner["human_admin_id"]):
                create_object_grant(
                    db,
                    object_id=project,
                    principal_id=principal,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )
            db.commit()
        for source_record in (matrix, claim):
            if source_record is claim and project != "portal":
                continue
            request = command(source_record, row, source_version=version)
            options = dict(
                object_id=project, if_match=_etag(c, owner, project), idempotency_key=uuid4().hex
            )
            proposal = mcp(
                c, owner, "save_project_record", **options, record={**request, "preview": True}
            )
            assert proposal["preview"] and proposal["home"]["record_id"] == row["id"]
            receipt = mcp(c, owner, "save_project_record", **options, record=request)
            assert receipt["source"]["version"] == version and not receipt["preview"]
            assert mcp(c, owner, "save_project_record", **options, record=request)["replayed"]
    assert act(c, owner, claim, changes={"title": "Manual review claim narrowed"}).is_success


def _check_reuse(c, s, matrix, claim):
    for source_record, expected in (
        (matrix, {"portal": (1, True), "evaluation": (2, False)}),
        (claim, {"portal": (1, True)}),
    ):
        result = links(c, s, source_record, limit=2).json()
        assert result == mcp(
            c,
            s,
            "get_project_record",
            record_id=source_record["id"],
            link_direction="incoming",
            limit=2,
        )
        assert not result["next_cursor"]
        screen = _screen(
            c, s, UI + "/research-links/" + source_record["id"], direction="incoming", limit=2
        )
        assert {
            item["home"]["project_id"]: (item["source"]["version"], item["needs_review"])
            for item in result["items"]
        } == expected
        for item in result["items"]:
            origin, home = item["source"], item["home"]
            assert origin["current_version"] == 2
            assert origin["title"] in screen and origin["current_title"] in screen
            assert f"{UI}/record/{origin['record_id']}?version={origin['version']}" in screen
            assert home["title"] in screen
            assert f"/projects/{home['project_id']}/workspace/record/{home['record_id']}" in screen
        if source_record is claim:
            assert "evaluation proposal" not in screen


def test_research_questions_across_viewer_channels(study, monkeypatch):  # noqa: F811
    c, owner = study
    matrix, claim = _platforms(c, owner)
    _camera(c, owner)
    _reuse(c, owner, matrix, claim)
    s = _viewers(owner)
    calls, sizes = Counter(), Counter()

    def count(response):
        request = response.request
        assert request.method == "GET"
        channel = (
            "UI"
            if request.url.path.startswith(UI)
            else request.headers.get("X-Blockwart-Channel", "REST")
        )
        calls[channel] += 1
        sizes[channel] += len(response.read())

    monkeypatch.setitem(c.event_hooks, "response", [*c.event_hooks["response"], count])
    _check_platforms(c, s)
    work = mcp(c, s, "list_project_records", kind="item", limit=4)
    assert work == c.get(API + "/item?limit=4", headers=_auth(s["owner_token"])).json()
    assert not work["next_cursor"] and work["total"] == 4
    screen = _screen(c, s, kind="item")
    questions = {}
    for item in work["items"]:
        data = item["data"]
        assert data["item_type"] == "question" and data["status"] == "open"
        assert f"{UI}/record/{item['id']}" in screen and data["title"] in screen
        questions[data["title"]] = {"id": item["id"], "title": data["title"]}
    _check_camera(c, s, questions["Is angle sufficient?"])
    assert calls == {"UI": 11, "REST": 11, "mcp": 11}
    _check_reuse(c, s, matrix, claim)
    print("Journey GETs:", dict(calls), "HTTP body bytes:", dict(sizes))
    assert calls == {"UI": 13, "REST": 13, "mcp": 13}
