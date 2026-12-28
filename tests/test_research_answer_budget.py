"""Synthetic browser submissions, including correction without running any scripts."""

# ruff: noqa: F811 -- authenticated fixtures
import html
import json
import re
import subprocess

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from test_project_experiments import answer_fields, source
from test_project_management import act, read
from test_project_management_ui import BrowserForm
from test_project_records import _browser, _create_project, _etag, _save
from test_project_research import UI, body, citations, mcp, page, study  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.project_research import PREFIX
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.ui.paths import STATIC_DIR

NOTES = ("scope", "conclusion", "rationale", "uncertainties", "follow_up")


def counter(editor, *forms):
    """Run the packaged hint with the rendered dataset and successful controls."""
    assert "/static/research-answer.js" in editor.text
    output = re.search(r'<output id="answer-budget"([^>]+)>', editor.text)[1]
    attributes = re.findall(r"""data-(\w+)=(['"])(.*?)\2""", output)
    dataset = {k: html.unescape(v) for k, _, v in attributes}
    script = """
        const fs = require("node:fs");
        const {dataset, forms} = JSON.parse(fs.readFileSync(0, "utf8"));
        const events = {};
        const form = {addEventListener(key, fn) {events[key] = fn;}};
        const output = {dataset, form};
        let values = forms.shift();
        class FormData {
          get(key) { return values[key] ?? null; }
          getAll(key) { return [].concat(values[key] ?? []); }
        }
        const document = {querySelector() {return output;}};
        const code = fs.readFileSync(process.argv[1], "utf8");
        require("node:vm").runInNewContext(code, {document, FormData});
        console.log(output.textContent);
        forms.forEach((value, i) => {
          values = value;
          events[i % 2 ? "change" : "input"]();
          console.log(output.textContent);
        });
    """
    result = subprocess.run(
        ["node", "-e", script, STATIC_DIR / "research-answer.js"],
        input=json.dumps({"dataset": dataset, "forms": forms}),
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )
    return result.stdout.splitlines()


def serialized(notes, support, **options):
    payload = {
        "type": "answer",
        **{key: text.replace("\r\n", "\n").strip() for key, text in notes.items()},
        "roles": {support["id"]: "supported_by"},
        "review": "initial",
        "reviewed_versions": {},
        **options,
    }
    return PREFIX + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


@pytest.mark.parametrize(
    ("lang", "error", "over"),
    [
        ("en", "Answer not saved", "Over by: 1"),
        ("de", "Antwort nicht gespeichert", "Überschreitung: 1"),
    ],
)
def test_answer_aggregate_limit_without_scripts(study, lang, error, over):
    c, s = study
    report = page(c, s, "Lab notes", "Question\nProvisional answer")
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    _browser(c, s)
    editor = c.get(UI + f"?kind=page&research_type=answer&lang={lang}&adopt={report['id']}")
    form = BrowserForm(editor.text).data()
    notes = {name: "ü" * 900 for name in NOTES}
    form.update(title="Scoped <answer>", origin_line="2", review_after="2030-01-01T00:00:00Z")
    form.update({f"research_{key}": text for key, text in notes.items()})
    form["relation_target"][1:3] = [claim["id"], support["id"]]
    form["relation_version"][1:3] = ["1", "1"]
    form["research_role"][2] = "supported_by"
    origin = {"page_id": report["id"], "line": 2}
    submitted = c.post(UI, data=form)
    assert submitted.status_code == 422
    assert error in submitted.text and "4000" in submitted.text
    assert str(len(serialized(notes, support, origin=origin)) - 4000) in submitted.text
    assert "no-store" in submitted.headers["cache-control"]
    draft = BrowserForm(submitted.text).data()
    for key in form.keys() - {"idempotency_key"}:
        assert draft[key] == form[key], key
    assert _etag(c, s) == form["if_match"]

    notes["rationale"] = 'a "quote" \\ 🧪\r\nä </textarea>'
    padding = 4001 - len(serialized(notes, support, origin=origin))
    assert 0 < padding < 900
    draft["research_rationale"] = notes["rationale"] + "x" * padding
    rejected = c.post(UI, data=draft)
    assert rejected.status_code == 422 and over in rejected.text
    assert _etag(c, s) == form["if_match"]
    corrected = BrowserForm(rejected.text).data()
    assert corrected["research_rationale"] == draft["research_rationale"]
    corrected["research_rationale"] = corrected["research_rationale"][:-1]
    result = c.post(UI, data=corrected, follow_redirects=False)
    assert result.status_code == 303, result.text
    c.cookies.clear()
    record_id = result.headers["location"].split("/")[-1]
    record = read(c, s, {"id": record_id})
    assert record["version"] == 1 and len(record["data"]["body"]) == 4000
    assert record["data"]["relations"] == citations(report, claim, support)
    assert record["data"]["body"] == mcp(c, s, "get_project_record", record_id=record_id)[
        "data"
    ]["body"]
    saved = json.loads(record["data"]["body"][len(PREFIX) :])
    assert saved["rationale"] == corrected["research_rationale"].replace("\r\n", "\n")
    assert saved["origin"] == origin


def test_over_budget_reassessment_keeps_review_choices_and_pins(study):
    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    answer = page(
        c, s, "Trial answer", body("answer", **answer_fields(support, scope="a" * 900)),
        claim, support,
    )
    assert act(c, s, support, changes={"title": "Trial log corrected"}).is_success
    assert act(c, s, claim, changes={"title": "Hypothesis renamed"}).is_success
    _browser(c, s)
    form = BrowserForm(c.get(UI + "?kind=page&edit_id=" + answer["id"]).text).data()
    form.update(
        research_review="revised",
        reviewed_version=support["id"] + ":2",
        **{f"research_{key}": "x" * 900 for key in NOTES[1:]},
    )
    form["research_role"][1] = "qualified_by"
    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422
    draft = BrowserForm(rejected.text).data()
    assert draft.get("reviewed_version") == form["reviewed_version"]
    assert "Trial log corrected" in rejected.text and "Hypothesis renamed" in rejected.text
    assert draft["research_review"] == "revised" and draft["research_role"] == form["research_role"]
    assert draft["relation_version"][:2] == ["1", "1"]
    assert read(c, s, answer)["version"] == 1
    draft["research_rationale"] = "One correction inspected"
    result = c.post(UI, data=draft, follow_redirects=False)
    assert result.status_code == 303, result.text
    c.cookies.clear()
    saved = read(c, s, answer)
    assert saved["version"] == 2 and saved["data"]["relations"] == citations(claim, support)
    review = saved["context"]["research"]
    assert review["reviewed_versions"] == {support["id"]: 2}
    assert [v["current"]["id"] for v in review["changes"]] == [claim["id"]]


def test_hint_matches_serialized_body_and_preserved_api_format(study):
    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    fields = answer_fields(support, rationale="Zoom 🧪\nü")
    stored = body("answer", **fields)
    answer = page(c, s, "Answer", stored, claim, support)
    assert act(c, s, support, changes={"title": "Trial log revised"}).is_success
    _browser(c, s)
    editor = c.get(UI + "?kind=page&edit_id=" + answer["id"])
    initial = BrowserForm(editor.text).data()
    changed = {
        **initial,
        "reviewed_version": support["id"] + ":2",
        "research_review": "revised",
        "research_role": ["", "qualified_by", *([""] * 6)],
    }
    notes = {name: fields[name] for name in NOTES}
    notes.update(rationale=' \u00a0 "quoted" \\ 😅\r\nä\t' + "z" * 950)
    for name in ("conclusion", "uncertainties", "follow_up"):
        notes[name] = "y" * 900
    expected = serialized(
        notes, support, review="revised", roles={support["id"]: "qualified_by"},
        reviewed_versions={support["id"]: 2},
    )
    exact = "e" * (4000 - len(expected))
    assert 0 < len(exact) <= 100
    notes["conclusion"] += exact
    changed.update({f"research_{key}": text for key, text in notes.items()})
    over = {**changed, "research_rationale": notes["rationale"] + "!"}
    assert counter(editor, initial, changed, over) == [
        f"Characters remaining: {4000 - len(stored)}",
        "Characters remaining: 0",
        "Over by: 1",
    ]
    german = c.get(UI + "?kind=page&lang=de&edit_id=" + answer["id"])
    assert counter(german, changed, over) == ["Verbleibende Zeichen: 0", "Überschreitung: 1"]
    assert "Überschreitung: 1" in c.post(UI, data=over).text
    saved = c.post(UI, data=changed, follow_redirects=False)
    assert saved.status_code == 303, saved.text
    assert len(read(c, s, answer)["data"]["body"]) == 4000


def test_rejected_draft_does_not_refresh_stale_project_etag(study):
    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    _browser(c, s)
    form = BrowserForm(c.get(UI + "?kind=page&research_type=answer").text).data()
    form.update(title="Draft", **{f"research_{key}": "x" * 900 for key in NOTES})
    form["relation_target"][:2] = [claim["id"], support["id"]]
    form["research_role"][1] = "supported_by"
    assert act(c, s, support, changes={"title": "New version"}).is_success
    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422
    draft = BrowserForm(rejected.text).data()
    assert draft["if_match"] == form["if_match"] != _etag(c, s)
    draft["research_rationale"] = "Shorter"
    assert c.post(UI, data=draft).status_code == 412


@pytest.mark.parametrize(
    ("lang", "message", "counter_label"),
    [
        ("en", "Select an evidence role", "Over by: "),
        ("de", "Wähle eine Belegrolle", "Überschreitung: "),
    ],
)
def test_over_budget_missing_role_without_scripts(study, lang, message, counter_label):
    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    _browser(c, s)
    editor = c.get(UI + f"?kind=page&research_type=answer&lang={lang}")
    form = BrowserForm(editor.text).data()
    notes = dict.fromkeys(NOTES, "ü" * 900)
    if lang == "de":
        notes["follow_up"] = 'ü"\\\r\n🧪' + "z" * 894
    form.update(title="Untitled", **{f"research_{k}": v for k, v in notes.items()})
    form["relation_target"][:2] = [claim["id"], support["id"]]
    form["relation_version"][:2] = ["1", "1"]
    over = counter_label + str(len(serialized(notes, support, roles={})) - 4000)
    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422
    assert over in rejected.text and message in rejected.text
    draft = BrowserForm(rejected.text).data()
    for key in form.keys() - {"idempotency_key"}:
        assert draft[key] == form[key], key
    assert _etag(c, s) == form["if_match"]
    assert counter(rejected, draft) == [over]
    draft["research_rationale"] = "Shorter"
    draft["research_role"][1] = "qualified_by"
    result = c.post(UI, data=draft, follow_redirects=False)
    assert result.status_code == 303, result.text
    saved = read(c, s, {"id": result.headers["location"].split("/")[-1]})
    assert saved["version"] == 1 and saved["data"]["relations"] == citations(claim, support)
    assert saved["context"]["research"]["roles"] == {support["id"]: "qualified_by"}


@pytest.mark.parametrize(
    ("lang", "message", "over"),
    [
        ("en", "Selected revision is no longer current", "Over by: 1"),
        ("de", "Die gewählte Version ist nicht mehr aktuell", "Überschreitung: 1"),
    ],
)
def test_over_budget_stale_acknowledgement(study, lang, message, over):
    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    answer = page(
        c, s, "Trial answer", body("answer", **answer_fields(support, scope="a" * 900)),
        claim, support,
    )
    assert act(c, s, support, changes={"title": "Second log"}).is_success
    _browser(c, s)
    editor = c.get(UI + f"?kind=page&lang={lang}&edit_id=" + answer["id"])
    form = BrowserForm(editor.text).data()
    identity = support["id"]
    notes = dict.fromkeys(NOTES, "a" * 900)
    notes["rationale"] = ""
    size = len(serialized(notes, support, review="revised", reviewed_versions={identity: 2}))
    notes["rationale"] = "b" * (4001 - size)
    form.update(
        research_review="revised", reviewed_version=f"{identity}:2",
        **{f"research_{k}": v for k, v in notes.items()},
    )
    assert counter(editor, form) == [over]
    assert act(c, s, read(c, s, support), changes={"title": "Third log"}).is_success
    current = _etag(c, s)
    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422 and over in rejected.text
    draft = BrowserForm(rejected.text).data()
    assert draft.get("reviewed_version") == f"{identity}:2"
    assert message in rejected.text and "Second log v2" in rejected.text
    assert f'{identity}?version=2"' in rejected.text
    assert f'value="{identity}:3"' in rejected.text and "Third log v3" in rejected.text
    assert counter(rejected, draft) == [over]
    assert draft["if_match"] == form["if_match"] != current
    draft["research_rationale"] = "Shorter"
    assert c.post(UI, data=draft).status_code == 412
    assert _etag(c, s) == current and read(c, s, answer)["version"] == 1


@pytest.mark.parametrize("replacement", ["Heading\nReplacement line", "Heading"])
def test_over_budget_pinned_adoption(study, replacement):
    c, s = study
    report = page(c, s, "First report", "Heading\nOriginal line")
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    _browser(c, s)
    editor = c.get(UI + "?kind=page&research_type=answer&adopt=" + report["id"])
    form = BrowserForm(editor.text).data()
    form.update(title="Draft", origin_line="2", **{f"research_{k}": "x" * 900 for k in NOTES})
    form["relation_target"][1:3] = [claim["id"], support["id"]]
    form["relation_version"][1:3] = ["1", "1"]
    form["research_role"][2] = "supported_by"
    assert act(c, s, report, changes={"title": "Second report", "body": replacement}).is_success
    current = _etag(c, s)
    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422
    draft = BrowserForm(rejected.text).data()
    assert draft["origin_line"] == "2" and draft["relation_version"][0] == "1"
    assert "First report v1" in rejected.text and "2 · Original line" in rejected.text
    assert "Replacement line" not in rejected.text and "Second report v2" not in rejected.text
    assert counter(rejected, draft) == counter(editor, form)
    assert draft["if_match"] == form["if_match"] != current
    draft["research_rationale"] = "Shorter"
    assert c.post(UI, data=draft).status_code == 412
    assert _etag(c, s) == current


def test_over_budget_recovery_requires_authorized_project_and_revisions(study):
    c, s = study
    report = page(c, s, "First report", "Local report text")
    _create_project(c, s["owner_token"], "other")
    foreign = _save(
        c, s, {"kind": "page", "title": "Elsewhere", "body": "Other report text"}, project="other"
    ).json()["record"]
    _browser(c, s)
    editor = c.get(UI + "?kind=page&research_type=answer&adopt=" + report["id"])
    form = BrowserForm(editor.text).data()
    form.update(title="Draft", origin_line="1", **{f"research_{k}": "x" * 900 for k in NOTES})

    def denied(status, **controls):
        result = c.post(UI, data={**form, **controls})
        assert result.status_code == status
        assert "Local report text" not in result.text and "Other report text" not in result.text
        assert "answer-budget" not in result.text

    denied(404, relation_version=["2", *form["relation_version"][1:]])
    denied(404, reviewed_version=foreign["id"] + ":1")
    denied(404, origin_page=foreign["id"], relation_target=[foreign["id"], *[""] * 7])
    assert _etag(c, s) == form["if_match"]

    with s["session_factory"]() as session:
        grant = create_object_grant(
            session, object_id="work", principal_id=s["human_admin_id"],
            role=Role.VIEWER, scope=GrantScope.SELF,
        )
        grant_id = grant.id
        session.commit()
    c.cookies.clear()
    _browser(c, {"owner_session": s["admin_session"]})
    denied(403, csrf_token=s["admin_session"].csrf_token)
    with s["session_factory"]() as session:
        assert revoke_object_grant(session, grant_id=grant_id)
        session.commit()
    denied(404, csrf_token=s["admin_session"].csrf_token)


def test_over_budget_adoption_with_blank_report_version(study):
    c, s = study
    report = page(c, s, "Initial report", "Heading")
    report = act(
        c, s, report, changes={"title": "Current report", "body": "Heading\nAdopt this line"}
    ).json()["record"]
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "Trial log")
    _browser(c, s)
    editor = c.get(UI + "?kind=page&research_type=answer&adopt=" + report["id"])
    form = BrowserForm(editor.text).data()
    form.update(title="Draft", origin_line="2", **{f"research_{k}": "x" * 900 for k in NOTES})
    form["relation_target"][1:3] = [claim["id"], support["id"]]
    form["relation_version"][:3] = ["", "1", "1"]
    form["research_role"][2] = "supported_by"

    for invalid in ("0", "3"):
        versions = [invalid, *form["relation_version"][1:]]
        denied = c.post(UI, data={**form, "relation_version": versions})
        assert denied.status_code == 404 and "Adopt this line" not in denied.text

    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422 and "Answer not saved" in rejected.text
    assert "Current report v2" in rejected.text and "2 · Adopt this line" in rejected.text
    draft = BrowserForm(rejected.text).data()
    for key in form.keys() - {"idempotency_key"}:
        assert draft[key] == form[key], key
    assert _etag(c, s) == form["if_match"]
    draft["research_rationale"] = "Shorter"
    result = c.post(UI, data=draft, follow_redirects=False)
    assert result.status_code == 303, result.text
    saved = read(c, s, {"id": result.headers["location"].split("/")[-1]})
    assert saved["version"] == 1 and saved["data"]["relations"] == citations(report, claim, support)
    assert saved["context"]["research"]["origin"] == {"page_id": report["id"], "line": 2}


@pytest.mark.parametrize("concurrent", ["acknowledge", "repin"])
def test_over_budget_after_concurrent_reassessment(study, concurrent):
    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "First log")
    identity = support["id"]
    fields = answer_fields(support, scope="a" * 900)
    answer = page(c, s, "Trial answer", body("answer", **fields), claim, support)
    second = act(c, s, support, changes={"title": "Second log"}).json()["record"]
    fields.update(review="revised", rationale="Checked second log", reviewed_versions={identity: 2})
    answer = act(c, s, answer, changes={"body": body("answer", **fields)}).json()["record"]
    _browser(c, s)
    editor = c.get(UI + "?kind=page&edit_id=" + answer["id"])
    form = BrowserForm(editor.text).data()
    assert form["reviewed_version"] == f"{identity}:2"  # Already checked when opened.
    form.update({f"research_{key}": "x" * 900 for key in NOTES[1:]})

    if concurrent == "acknowledge":
        assert act(c, s, second, changes={"title": "Third log"}).is_success
        fields.update(rationale="Checked third log", reviewed_versions={identity: 3})
        changes = {"body": body("answer", **fields)}
    else:
        fields.update(rationale="Cited second log", reviewed_versions={})
        changes = {"body": body("answer", **fields), "relations": citations(claim, second)}
    updated = act(c, s, answer, changes=changes).json()["record"]
    assert not read(c, s, updated)["context"]["research"]["changes"]
    current = _etag(c, s)

    rejected = c.post(UI, data=form)
    assert rejected.status_code == 422 and "Answer not saved" in rejected.text
    assert "Second log v2" in rejected.text and f'{identity}?version=2"' in rejected.text
    if concurrent == "acknowledge":
        assert "Selected revision is no longer current" in rejected.text
        assert f'value="{identity}:3"' in rejected.text
    else:
        assert "This selection is out of date" in rejected.text
        assert "Review the newer revision" not in rejected.text
    draft = BrowserForm(rejected.text).data()
    for key in form.keys() - {"idempotency_key"}:
        assert draft[key] == form[key], key
    assert draft["if_match"] != current and draft["idempotency_key"] != form["idempotency_key"]
    assert counter(rejected, draft) == counter(editor, form)
    draft["research_rationale"] = "Shorter"
    assert c.post(UI, data=draft).status_code == 412
    assert _etag(c, s) == current and read(c, s, answer)["version"] == updated["version"]


def test_over_budget_reassessment_only_reads_authorized_page_revisions(study):
    from sqlalchemy import event

    c, s = study
    claim = page(c, s, "Hypothesis", body("hypothesis", scope="Trial"))
    support = source(c, s, "First log")
    answer = page(c, s, "Draft", body("answer", **answer_fields(support)), claim, support)
    item = _save(c, s, {"kind": "item", "title": "Task"}).json()["record"]
    _create_project(c, s["owner_token"], "other")
    foreign = _save(
        c, s, {"kind": "page", "title": "Other title", "body": "Other text"}, project="other"
    ).json()["record"]
    _browser(c, s)
    form = BrowserForm(c.get(UI + "?kind=page&edit_id=" + answer["id"]).text).data()
    form.update({f"research_{key}": "x" * 900 for key in NOTES})
    engine = s["session_factory"].kw["bind"]
    reads = []

    def track(conn, cursor, statement, params, context, many):
        if "project_record_versions" in statement:
            reads.extend(params.values())

    event.listen(engine, "before_cursor_execute", track)
    try:
        for record, version in ((foreign, 1), (item, 1), (support, 2)):
            form["reviewed_version"] = f"{record['id']}:{version}"
            result = c.post(UI, data=form)
            assert result.status_code == 404 and "answer-budget" not in result.text
            assert "Other title" not in result.text and "Other text" not in result.text
    finally:
        event.remove(engine, "before_cursor_execute", track)
    assert support["id"] in reads  # The editor does load the answer's own pinned evidence.
    assert foreign["id"] not in reads and item["id"] not in reads
    assert _etag(c, s) == form["if_match"]
