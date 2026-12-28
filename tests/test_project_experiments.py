"""Journey B: local illustrative metadata only; no external acquisition or PM evidence."""

# ruff: noqa: F811 -- shared authenticated fixtures
import json

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from instance_support import replace_instance
from test_project_management import act, make, overview, read, requirement
from test_project_management_ui import BrowserForm
from test_project_records import _auth, _browser, _etag, _save
from test_project_research import API, NOW, UI, body, citations, mcp, page, study  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.identity import issue_service_token


def source(c, s, title):
    return page(c, s, title, body("source", identifier=title, retrieved_at=NOW, edition="A"))


def run_fields(protocol, material):
    return {
        "execution": "completed",
        "expected": "Core meaning restored",
        "criterion": "Both frontal passages retain core meaning",
        "configuration": "Local model A@1; no messenger",
        "sample_unit": "File",
        "grouping": "Four originals, two distinct passages, one signer, frontal and 30° left",
        "split": "Paired views; no unseen signer",
        "reproducibility": "Unchanged models on the same inputs",
        "roles": {protocol["id"]: "protocol", material["id"]: "material"},
    }


def observation_fields(**extra):
    return {
        "measurement": 0,
        "denominator": 4,
        "unit": "files preserving meaning",
        "observed_at": NOW,
        "interpretation": "contradicted",
        "limitations": "Capture gaps; source narrative not an independent back-translation",
    } | extra


def answer_fields(support, **extra):
    return {
        "scope": "Two passages only",
        "conclusion": "Frontal alone insufficient here",
        "rationale": "Neither unchanged model recovered meaning",
        "uncertainties": "No population estimate or clean angle effect",
        "follow_up": "Compare permitted in-domain and held-out everyday samples?",
        "review": "initial",
        "roles": {support["id"]: "supported_by"},
    } | extra


def view(c, s, record):
    return read(c, s, record)["context"]["research"]


def search(c, s, q="research:changes", **options):
    result = c.get(API + "/search", params={"q": q, **options}, headers=_auth(s["owner_token"]))
    assert result.status_code == 200
    assert result.json() == mcp(c, s, "search_project_workspace", q=q, **options)
    return result.json()


def test_camera_journey_execution_interpretation_and_change_paths(study):
    c, s = study
    claim = page(c, s, "Frontal alone restores meaning", body("hypothesis", scope="Paired views"))
    question = make(c, s, "Is angle sufficient?", item_type="question", relations=citations(claim))
    method = source(c, s, "Local semantic evaluation")
    files = source(c, s, "Synthetic paired originals")
    black = source(c, s, "Black frames")
    technical = page(c, s, "Pipeline runs", body("hypothesis", scope="Checkpoint only"))
    checkpoint = source(c, s, "Checkpoint")
    smoke = source(c, s, "Preprocessing check")

    def experiment(title, hypothesis, protocol, material, fields, result, **observed):
        run = page(
            c,
            s,
            title,
            body("run", **(run_fields(protocol, material) | fields)),
            hypothesis,
            protocol,
            material,
        )
        return page(c, s, result, body("observation", **observation_fields(**observed)), run)

    passed = experiment(
        "Technical check",
        technical,
        smoke,
        checkpoint,
        {
            "expected": "Checkpoint loads",
            "criterion": "Preprocessing completes",
            "sample_unit": "Check",
            "grouping": "One smoke test",
            "split": "Not applicable",
        },
        "Technical pass",
        measurement=1,
        denominator=1,
        unit="checks",
        limitations="Not semantic",
        interpretation="supported",
    )
    tech_answer = page(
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
    a = experiment("Originals A", claim, method, files, {}, "A misses all originals")
    b = experiment(
        "Originals B",
        claim,
        method,
        files,
        {
            "configuration": "Local model B@1; no messenger",
        },
        "B misses all originals",
    )
    variants = experiment(
        "Variants A",
        claim,
        method,
        files,
        {
            "sample_unit": "Variant",
            "grouping": "Same two passages; not independent",
        },
        "Additional preprocessing misses",
        denominator=12,
        unit="variants preserving meaning",
    )
    control = experiment(
        "Negative control",
        claim,
        method,
        black,
        {
            "sample_unit": "Control",
            "grouping": "One control",
            "split": "Separate negative control",
            "expected": "Silence",
            "criterion": "No generated text",
        },
        "Text on black frames",
        measurement=1,
        denominator=1,
        unit="outputs",
        limitations="Ungrounded output; not proof of cause",
        interpretation="inconclusive",
    )
    counter = source(c, s, "Contrary report in another domain")
    fields = answer_fields(
        a,
        roles={
            a["id"]: "supported_by",
            b["id"]: "supported_by",
            variants["id"]: "supported_by",
            control["id"]: "qualified_by",
            counter["id"]: "challenged_by",
        },
    )
    answer = page(
        c, s, "Angle remedy", body("answer", **fields), claim, a, b, variants, control, counter
    )
    follow = make(c, s, fields["follow_up"], item_type="question", relations=citations(answer))
    assert view(c, s, question)["citations"][0]["role"] == "investigates"
    assert {r["role"] for r in view(c, s, claim)["backlinks"]} == {
        "investigated_by",
        "tested_by",
        "answered_by",
    }
    for target, label in [(a, "supports"), (counter, "challenges"), (control, "qualifies")]:
        assert view(c, s, target)["backlinks"][0]["role"] == label
    assert view(c, s, a)["citations"][0]["role"] == "observed_in"
    before = view(c, s, answer)
    assert before["backlinks"][0]["id"] == follow["id"]
    assert not before["needs_review"] and search(c, s)["total"] == 0
    assert search(c, s, "research:answers")["total"] == 2
    assert view(c, s, tech_answer)["experiments"][0]["observation"]["interpretation"] == "supported"
    assert all(r["run"]["execution"] == "completed" for r in before["experiments"])
    observed = {r["observation"]["id"]: r for r in before["experiments"]}
    for item, denominator in [(a, 4), (b, 4), (variants, 12)]:
        obs = observed[item["id"]]["observation"]
        assert (obs["measurement"], obs["denominator"], obs["interpretation"]) == (
            0,
            denominator,
            "contradicted",
        )
    assert observed[control["id"]]["observation"]["interpretation"] == "inconclusive"
    assert {ref["role"] for ref in observed[a["id"]]["inputs"]} == {"protocol", "material", "tests"}
    assert "two distinct passages" in observed[b["id"]]["run"]["grouping"]
    changed = act(
        c,
        s,
        files,
        changes={
            "body": body("source", identifier="Paired originals", edition="B", retrieved_at=NOW),
            "title": "Corrected manifest",
        },
    ).json()["record"]
    assert [r["id"] for r in search(c, s)["items"]] == [answer["id"]]
    assert search(c, s, "research:changes:" + black["id"])["total"] == 0
    assert search(c, s, "research:changes:" + files["id"])["total"] == 1
    assert not view(c, s, tech_answer)["needs_review"]
    result = read(c, s, answer)
    assert mcp(c, s, "get_project_record", record_id=answer["short_code"]) == result
    after = result["context"]["research"]
    assert after["needs_review"] and after["conclusion"] == before["conclusion"]
    assert len(after["changes"]) == 3
    for change in after["changes"]:
        assert [ref["role"] for ref in change["path"]] == [
            "supported_by",
            "observed_in",
            "material",
        ]
        assert change["path"][-1]["edition"] == "A" and change["current"]["edition"] == "B"

    # One reviewed detail vs. reconstructing the evidence from all current pages + history.
    def size(value):
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

    pages = mcp(c, s, "list_project_records", kind="page")
    previous = mcp(c, s, "list_project_record_history", record_id=files["id"])
    print("Journey B — pages + history:", size(pages) + size(previous), "detail:", size(result))
    assert overview(c, s)["coverage"]["denominator"] == 0
    assert [
        r["data"]["status"] for r in mcp(c, s, "list_project_records", kind="item")["items"]
    ] == ["open", "open"]
    _browser(c, s)
    screen = c.get(UI + "/record/" + answer["id"]).text
    for value in [
        "Corrected manifest",
        "Synthetic paired originals",
        "Text on black frames",
        "two distinct passages",
        "Challenged by",
        "Inconclusive",
        "Completed",
        "No population estimate",
        "Answers needing reassessment",
        "?version=1",
    ]:
        assert value in screen
    assert "Technical pass" in c.get(UI + "/record/" + tech_answer["id"]).text
    assert "Answers needing reassessment" not in c.get(UI + "/record/" + tech_answer["id"]).text
    queue = c.get(UI + "?kind=page&q=research:changes").text
    assert "Angle remedy" in queue and "Checkpoint still usable" not in queue
    assert changed["version"] == 2
    c.cookies.clear()
    changes = {
        "body": body(
            "answer",
            **(
                fields
                | {
                    "review": "reaffirmed",
                    "rationale": "Manifest correction leaves captured files unchanged",
                    "reviewed_versions": {files["id"]: 2},
                }
            ),
        )
    }
    command = dict(
        record_id=answer["id"],
        if_match=result["record_etag"],
        idempotency_key="camera-repeat-001",
        action={"action": "patch", "changes": changes},
    )
    saved = mcp(c, s, "act_on_project_record", **command)
    assert mcp(c, s, "act_on_project_record", **command)["replayed"]
    assert search(c, s)["total"] == 0
    assert act(c, s, answer, changes=changes).status_code == 412
    history = mcp(c, s, "list_project_record_history", record_id=answer["id"])["items"]
    assert len(history) == 2 and fields["rationale"] in history[1]["data"]["body"]
    assert history[0]["author_label"] and history[0]["origin"] == "mcp"
    assert saved["record"]["data"]["relations"] == answer["data"]["relations"]
    assert act(c, s, changed, changes={"title": "Another revision"}).is_success
    assert view(c, s, answer)["changes"][0]["reviewed_version"] == 2
    assert search(c, s)["total"] == 1
    _browser(c, s)
    old = c.get(UI + "/record/" + answer["id"] + "?version=1").text
    assert fields["rationale"] in old and "Manifest correction" not in old


def test_browser_author_review_replay_and_due_dates(study):
    c, s = study
    method = source(c, s, "Method")
    material = source(c, s, "Material")
    _browser(c, s)

    def create(kind, title, fields, *refs):
        form = BrowserForm(c.get(UI + "?kind=page&research_type=" + kind).text).data()
        form.update(
            title=title, **{"research_" + k: str(v) for k, v in fields.items() if k != "roles"}
        )
        for i, rec in enumerate(refs):
            form["relation_target"][i] = rec["id"]
            if fields.get("roles"):
                form["research_role"][i] = fields["roles"].get(rec["id"], "")
        result = c.post(UI, data=form, follow_redirects=False)
        assert result.status_code == 303, result.text
        return {"id": result.headers["location"].split("/")[-1]}

    hypothesis = create("hypothesis", "Try a frontal view", {"scope": "Paired views"})
    run = create("run", "Test model", run_fields(method, material), hypothesis, method, material)
    observation = create("observation", "Meaning missed", observation_fields(), run)
    answer = create("answer", "Camera result", answer_fields(observation), hypothesis, observation)
    assert "Geprüfte Antwort" in c.get(UI + "/record/" + answer["id"] + "?lang=de").text
    c.cookies.clear()
    assert act(c, s, material, changes={"title": "Material v2"}).is_success
    assert act(
        c, s, read(c, s, observation), changes={"review_after": "2001-01-01T00:00:00Z"}
    ).is_success
    assert [r["id"] for r in search(c, s, "research:due")["items"]] == [observation["id"]]
    _browser(c, s)
    listing = c.get(UI + "?kind=page&q=research:changes").text
    assert "Frontal alone insufficient here" in listing
    editor = c.get(UI + "?kind=page&edit_id=" + answer["id"])
    assert "Material v2" in editor.text
    data = BrowserForm(editor.text).data()
    assert "reviewed_version" not in data
    data.update(
        research_review="reaffirmed",
        reviewed_version=[material["id"] + ":2", observation["id"] + ":2"],
    )
    assert c.post(UI, data=data, follow_redirects=False).status_code == 422
    data["research_rationale"] = "Only labels and due dates changed"
    for _ in range(2):
        result = c.post(UI, data=data, follow_redirects=False)
        assert result.status_code == 303, result.text
    assert "Frontal alone insufficient here" not in c.get(UI + "?q=research:changes").text
    assert "Only labels and due dates changed" in c.get(result.headers["location"]).text
    c.cookies.clear()
    assert read(c, s, answer)["version"] == 2 and search(c, s)["total"] == 0


@pytest.mark.parametrize(
    ("field", "action", "expected"),
    [
        ("rationale", "unchanged", 422),
        ("scope", "reaffirm", 303),
        ("conclusion", "reaffirm", 303),
        ("all", "rename", 303),
    ],
)
def test_browser_line_breaks_do_not_change_mcp_answer(study, field, action, expected):
    c, s = study
    claim = page(c, s, "Question", body("hypothesis", scope="Fixed scope"))
    source_page = source(c, s, "Manifest")
    fields = answer_fields(source_page)
    for name in ("scope", "conclusion", "rationale"):
        if field in (name, "all"):
            fields[name] += "\nSecond line"
    answer = mcp(
        c,
        s,
        "save_project_record",
        if_match=_etag(c, s),
        idempotency_key="multiline-answer",
        record={
            "kind": "page",
            "title": "Original",
            "body": body("answer", **fields),
            "relations": citations(claim, source_page),
        },
    )["record"]
    assert act(c, s, source_page, changes={"title": "Manifest 2"}).is_success
    _browser(c, s)
    form = BrowserForm(c.get(UI + "?kind=page&edit_id=" + answer["id"]).text).data()
    for name in ("scope", "conclusion", "rationale"):
        key = "research_" + name
        assert form[key] == fields[name]
        form[key] = form[key].replace("\n", "\r\n")
    if action == "rename":
        form["title"] = "Renamed"
    else:
        form.update(research_review="reaffirmed", reviewed_version=[source_page["id"] + ":2"])
        if action == "reaffirm":
            form["research_rationale"] = "New label only.\r\nSame evidence."
    result = c.post(UI, data=form, follow_redirects=False)
    assert result.status_code == expected, result.text
    c.cookies.clear()
    saved = read(c, s, answer)
    assert saved["version"] == (1 if action == "unchanged" else 2)
    assert search(c, s)["total"] == (0 if action == "reaffirm" else 1)
    if action == "rename":
        assert saved["data"]["title"] == "Renamed"
        assert saved["data"]["body"] == answer["data"]["body"]
    elif action == "reaffirm":
        updated = json.loads(saved["data"]["body"].split("\n", 1)[1])
        assert updated["rationale"] == "New label only.\nSame evidence."
        assert updated["scope"] == fields["scope"]
        assert updated["conclusion"] == fields["conclusion"]


def test_reassessment_cannot_use_line_endings_as_new_rationale(study):
    c, s = study
    claim = page(c, s, "Question", body("hypothesis", scope="Fixed scope"))
    material = source(c, s, "Manifest")
    fields = answer_fields(material, rationale="First line\r\nSecond line")
    answer = page(c, s, "Original", body("answer", **fields), claim, material)
    assert act(c, s, material, changes={"title": "Manifest 2"}).is_success
    fields.update(
        rationale="First line\nSecond line",
        review="reaffirmed",
        reviewed_versions={material["id"]: 2},
    )
    result = act(c, s, answer, changes={"body": body("answer", **fields)})
    assert result.status_code == 422, result.text
    assert read(c, s, answer)["version"] == 1 and search(c, s)["total"] == 1


def test_reassessment_is_explicit_scoped_and_version_checked(study):
    c, s = study
    claim = page(c, s, "Stable hypothesis", body("hypothesis", scope="Domain A"))
    method = source(c, s, "Protocol A")
    material = source(c, s, "Originals A")
    subject = page(c, s, "Unrelated", body("subject"))
    fields = answer_fields(material)
    for content, refs in [
        (body("run", **run_fields(method, material)), [claim, method, subject]),
        (
            body("run", **(run_fields(method, material) | {"artifact_url": "javascript:invalid"})),
            [claim, method, material],
        ),
        (body("observation", **observation_fields()), [subject]),
        (body("observation", **observation_fields(denominator=0)), [claim]),
        (body("answer", **fields), [claim, subject]),
        (body("answer", **fields), [material]),
        (body("answer", **(fields | {"review": "reaffirmed"})), [claim, material]),
        (body("answer", **(fields | {"roles": {material["id"]: "accepted"}})), [claim, material]),
    ]:
        invalid = _save(
            c,
            s,
            {"kind": "page", "title": "Invalid", "body": content, "relations": citations(*refs)},
        )
        assert invalid.status_code == 422
    answer = page(c, s, "Domain A", body("answer", **fields), claim, material)
    newer = act(c, s, material, changes={"title": "Revision 2"}).json()["record"]
    updated = _save(c, s, {"kind": "page", "title": "Renamed"}, record_id=answer["id"]).json()[
        "record"
    ]
    assert updated["data"]["body"] == answer["data"]["body"] and search(c, s)["total"] == 1
    assert act(c, s, updated, changes={"relations": citations(claim, newer)}).status_code == 422
    revision = fields | {"review": "revised", "rationale": "New manifest narrows scope of evidence"}
    assert (
        act(
            c,
            s,
            updated,
            changes={"body": body("answer", **(revision | {"scope": "Unrelated domain"}))},
        ).status_code
        == 422
    )
    assert (
        act(
            c,
            s,
            updated,
            changes={
                "body": body("answer", **(revision | {"reviewed_versions": {material["id"]: 3}}))
            },
        ).status_code
        == 412
    )
    changes = {
        "body": body("answer", **(revision | {"conclusion": "Inconclusive"})),
        "relations": citations(claim, newer),
    }
    for _ in range(2):
        saved = act(c, s, updated, changes=changes, key="explicit-revision-001")
        assert saved.status_code == 200, saved.text
    revised = saved.json()["record"]
    assert search(c, s)["total"] == 0 and revised["version"] == 3
    assert act(c, s, newer, changes={"title": "Revision 3"}).is_success
    assert search(c, s)["total"] == 1
    assert act(c, s, revised, changes={"lifecycle": "superseded"}).status_code == 422
    assert act(
        c,
        s,
        revised,
        changes={
            "lifecycle": "superseded",
            "body": body(
                "answer",
                **(
                    fields
                    | {
                        "conclusion": "Inconclusive",
                        "review": "superseded",
                        "rationale": "Retire old protocol",
                    }
                ),
            ),
        },
    ).is_success
    assert search(c, s)["total"] == search(c, s, "research:answers")["total"] == 0
    assert view(c, s, answer)["review"] == "superseded"


def test_scoped_queue_permissions_cursor_and_instance(study):
    c, s = study
    source_a = source(c, s, "Private material")
    hypothesis = page(c, s, "Private hypothesis", body("hypothesis", scope="Domain A"))
    answer = page(
        c, s, "Private answer", body("answer", **answer_fields(source_a)), hypothesis, source_a
    )
    subject = page(c, s, "Candidate", body("subject"))
    finding = page(
        c,
        s,
        "Material access",
        body(
            "finding",
            scope="Terms",
            criterion="Access",
            grade="source_backed",
            result="unknown",
            observed_at=NOW,
            limitations="Unknown",
        ),
        subject,
        source_a,
    )
    second = page(
        c,
        s,
        "Other assessment",
        body("answer", **answer_fields(finding, scope="Terms")),
        hypothesis,
        finding,
    )
    page(c, s, "False positive", "research:changes")
    assert act(c, s, source_a, changes={"title": "New private material"}).is_success
    query = "research:changes:" + source_a["id"]
    first = search(c, s, query, limit=1)
    assert first["next_cursor"] and first["total"] == 2
    tail = search(c, s, query, limit=1, cursor=first["next_cursor"])
    assert {first["items"][0]["id"], tail["items"][0]["id"]} == {answer["id"], second["id"]}
    assert search(c, s)["total"] == 2
    url = API + "/search?q=" + query + "&limit=1"
    scoped = _auth(s["scoped_token"])
    with s["session_factory"]() as session:
        create_object_grant(
            session,
            object_id="work",
            principal_id=s["scoped_id"],
            role=Role.DISCOVERER,
            scope=GrantScope.SELF,
        )
        session.commit()
    assert c.get(url, headers=scoped).status_code == 404
    with s["session_factory"]() as session:
        grants = [
            create_object_grant(
                session,
                object_id="work",
                principal_id=s[key],
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            ).id
            for key in ["scoped_id", "human_admin_id"]
        ]
        token = issue_service_token(
            session, principal_id=s["scoped_id"], name="review-reader", audience="mcp"
        ).value
        session.commit()
    response = c.get(url, headers=scoped).json()
    assert response["total"] == 2
    assert mcp(c, {"owner_mcp_token": token}, "search_project_workspace", q=query)["total"] == 2
    denied = _save(
        c,
        s,
        {"kind": "page", "title": "Other title"},
        record_id=answer["id"],
        token=s["scoped_token"],
    )
    assert denied.status_code == 403
    _browser(c, {"owner_session": s["admin_session"]})
    path = UI + "/record/" + answer["id"]
    assert "Private material" in c.get(path).text and "Reassess answer" not in c.get(path).text
    with s["session_factory"]() as session:
        for gid in grants:
            assert revoke_object_grant(session, grant_id=gid)
        session.commit()
    for location in [UI + "?q=" + query, path + "?version=1"]:
        screen = c.get(location)
        assert screen.status_code == 404 and "Private" not in screen.text
    c.cookies.clear()
    for headers in [scoped, {**_auth(token), "X-Blockwart-Channel": "mcp"}]:
        for endpoint in [
            url,
            url + "&cursor=" + response["next_cursor"],
            API + "/record/" + answer["id"],
        ]:
            hidden = c.get(endpoint, headers=headers)
            assert hidden.status_code == 404 and "Private" not in hidden.text
    with s["session_factory"]() as session:
        assert replace_instance(session, "work")
        session.commit()
    assert search(c, s, query)["total"] == 0
    assert (
        c.get(url + "&cursor=" + first["next_cursor"], headers=_auth(s["owner_token"])).status_code
        == 400
    )


def test_old_run_path_survives_replacement_and_is_not_pm_evidence(study):
    c, s = study
    original = source(c, s, "Material before correction")
    replacement = source(c, s, "Different domain")
    method = source(c, s, "Method")
    hypothesis = page(c, s, "Original meaning", body("hypothesis", scope="Domain A"))
    run = page(
        c, s, "Execution", body("run", **run_fields(method, original)), hypothesis, method, original
    )
    observation = page(c, s, "Unsuccessful", body("observation", **observation_fields()), run)
    answer = page(
        c, s, "Answer A", body("answer", **answer_fields(observation)), hypothesis, observation
    )
    assert act(
        c,
        s,
        run,
        changes={
            "body": body("run", **run_fields(method, replacement)),
            "relations": citations(hypothesis, method, replacement),
        },
    ).is_success
    assert act(c, s, original, changes={"title": "Changed original"}).is_success
    assert act(c, s, replacement, changes={"title": "Changed replacement"}).is_success
    assert search(c, s, "research:changes:" + replacement["id"])["total"] == 0
    assert search(c, s, "research:changes:" + original["id"])["total"] == 1
    assert {change["current"]["id"] for change in view(c, s, answer)["changes"]} == {
        run["id"],
        original["id"],
    }
    req = requirement(c, s, relations=citations(answer))
    decision = make(
        c, s, "Do not continue", item_type="decision", status="done", relations=citations(answer)
    )
    assert view(c, s, decision)["citations"][0]["role"] == "informed_by"
    assert overview(c, s)["coverage"] == {"denominator": 1, "accepted": 0, "exceptions": 0}
    assert not act(
        c,
        s,
        req,
        action="assess",
        result="accepted",
        reason="Only a citation",
        evidence_ids=[answer["id"]],
    ).is_success
    assert overview(c, s)["coverage"]["accepted"] == 0
    _browser(c, s)
    assert "research%3Achanges%3A" + original["id"] in c.get(UI + "/record/" + original["id"]).text
