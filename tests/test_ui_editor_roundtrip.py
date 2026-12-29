"""Round-trip rendered detail and workspace editors, including rejected drafts."""

import re

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from test_access_method_removal import access_editor  # noqa: F401
from test_project_management_ui import BrowserForm
from test_ui_form_retries import OBJECT, _save, _stored, editor  # noqa: F401

PROJECT = {"category": "implementation", "project_status": "planned"}
RUNBOOK = {"runbook_status": "draft", "approval_required": False}
WORK = "/projects/sample/work"


class EditorForm(BrowserForm):
    def __init__(self, response, action=OBJECT):
        # Controls in a template are inert until a row is added.
        super().__init__(
            re.sub(r"<template\b.*?</template>", "", response.text, flags=re.S), action=action
        )
        assert self.values["if_match"] and self.values["csrf_token"]

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        # A selected disabled option displays a value but submits no control.
        if self.selected and tag == "option" and {"selected", "disabled"} <= dict(attrs).keys():
            self.control = None
        if tag == "form":
            self.selected = dict(attrs).get("action", "").partition("?")[0] == self.action

    def add(self, name, value):
        if name:
            super().add(name, value)

    def handle_endtag(self, tag):
        if self.selected and tag == "textarea" and self.control:
            # HTML parsing normalizes line breaks and consumes one leading LF.
            # Form encoding then sends CRLF, including a final line break.
            values = self.values[self.control[1]]
            text = values[-1].replace("\r\n", "\n").replace("\r", "\n")
            values[-1] = text.removeprefix("\n").replace("\n", "\r\n")
        super().handle_endtag(tag)

    def submit(self, client, status=303, **changes):
        data = self.data()
        assert changes.keys() <= data.keys()
        response = client.post(self.action, data={**data, **changes}, follow_redirects=False)
        assert response.status_code == status
        return response


def test_overview_clear_vs_omit(editor):  # noqa: F811
    client, state, _ = editor
    _save(state, "system", {"platform": "VM"})
    path = OBJECT + "?edit=overview"
    EditorForm(client.get(path)).submit(client, summary="Old summary")
    partial = EditorForm(client.get(path))
    assert partial.values.pop("platform") == ["VM"]
    assert partial.values.pop("summary") == ["Old summary"]
    partial.submit(client, primary_name="Changed")
    saved = _stored(state)
    assert saved.summary == "Old summary" and saved.data["platform"] == "VM"
    EditorForm(client.get(path)).submit(client, summary="", platform="")
    saved = _stored(state)
    assert (saved.summary, "platform" in saved.data) == (None, False)


def test_overview_preserves_unlisted_platform(editor):  # noqa: F811
    client, state, _ = editor
    _save(state, "system", {"platform": "KVM"})
    path = OBJECT + "?edit=overview"
    form = EditorForm(client.get(path))
    form.submit(client, summary="Changed")
    saved = _stored(state)
    assert saved.summary == "Changed" and saved.data.get("platform") == "KVM"
    assert "platform" not in form.values
    replacement = EditorForm(client.get(path))
    replacement.values["platform"] = ["VM"]
    replacement.submit(client)
    assert _stored(state).data["platform"] == "VM"


@pytest.mark.parametrize(
    ("kind", "section", "key", "fields", "first", "last"),
    [
        (
            "host",
            "hardware",
            "hardware",
            {"model": "Old", "memory": "8 GB"},
            "hardware_model",
            "hardware_memory",
        ),
        (
            "service",
            "service-information",
            "service_information",
            {"sources": ["https://service.example"], "running_version": "1"},
            "service_sources",
            "service_running_version",
        ),
    ],
)
def test_section_clear_vs_omit(editor, kind, section, key, fields, first, last):  # noqa: F811
    client, state, _ = editor
    _save(state, kind, {key: fields})
    EditorForm(client.get(OBJECT + "?edit=overview")).submit(client, summary="Unrelated")
    assert _stored(state).data[key] == fields
    path = OBJECT + "?edit=" + section
    partial = EditorForm(client.get(path))
    partial.values.pop(first)
    partial.submit(client, **{last: "2"})
    assert _stored(state).data[key] == {**fields, last.split("_", 1)[1]: "2"}
    EditorForm(client.get(path)).submit(client, **{first: "", last: "3"})
    assert _stored(state).data[key] == {last.split("_", 1)[1]: "3"}
    EditorForm(client.get(path)).submit(client, **{last: ""})
    assert key not in _stored(state).data


def test_research_starter_and_added_findings(editor):  # noqa: F811
    client, state, _ = editor
    _save(state, "project", {**PROJECT, "category": "research"})
    path = OBJECT + "?edit=project"
    EditorForm(client.get(path)).submit(client, current_summary="Updated")
    saved = _stored(state)
    assert saved.data["current_summary"] == "Updated" and "findings" not in saved.data

    page = client.get(path)
    # Insert exactly the row that the Add button clones.
    template = re.search(
        r'<template data-row-template="project-findings">(.*?)</template>', page.text, re.S
    )[1]
    form = EditorForm(page)
    form.feed("<form action='" + OBJECT + "'>" + template + "</form>")
    assert form.values["finding_evidence_grade"] == ["", ""]
    form.submit(client, current_summary="Still empty")
    saved = _stored(state)
    assert saved.data["current_summary"] == "Still empty" and "findings" not in saved.data

    for finding_id, grade in (("", "inferred"), ("f1", "source_backed")):
        EditorForm(client.get(path)).submit(
            client,
            422,
            finding_statement="Incomplete",
            finding_id=finding_id,
            finding_evidence_grade=grade,
        )
        assert _stored(state) == saved


@pytest.mark.parametrize("section", ["project", "workspace", "runbook"])
def test_removed_last_row_survives_validation_retry(editor, section):  # noqa: F811
    client, state, _ = editor
    if section == "runbook":
        table, prefix, rows = "steps", "step_", "runbook-steps-edit"
        step = {"id": "only", "title": "Check", "expected_effect": "Ready"}
        _save(state, "runbook", {**RUNBOOK, table: [step]})
    else:
        table, prefix, rows = "sources", "source_", section + "-sources"
        source = {
            "id": "only",
            "title": "Docs",
            "source_type": "original",
            "url": "https://docs.example",
        }
        _save(state, "project", {**PROJECT, table: [source]})
    workspace = section == "workspace"
    path = "/projects/sample?edit=true" if workspace else OBJECT + "?edit=" + section
    action = WORK if workspace else OBJECT
    form = EditorForm(client.get(path), action)
    assert form.values[prefix + "id"] == ["only"]
    form.values = {k: v for k, v in form.values.items() if not k.startswith(prefix)}
    rejected = form.submit(client, 400 if workspace else 422, review_after="invalid")
    assert EditorForm(client.get(path), action).values[prefix + "id"] == ["only"]
    retry = EditorForm(rejected, action)
    assert prefix + "id" not in retry.values
    assert f'data-add-row="{rows}"' in rejected.text
    assert f'data-row-template="{rows}"' in rejected.text
    retry.submit(client, review_after="")
    assert table not in _stored(state).data
    assert EditorForm(client.get(path), action).values[prefix + "id"] == [""]


@pytest.mark.parametrize("concurrent", [False, True])
def test_access_retry_retains_both_removals_on_original_revision(access_editor, concurrent):  # noqa: F811
    client, state, _, draft, data = access_editor
    action = OBJECT + "/access"
    draft["method_remove"] = ["", "1", "2"]
    before = _stored(state)
    rejected = client.post(action, data=draft, follow_redirects=False)
    assert rejected.status_code == 422 and _stored(state) == before
    retry = EditorForm(rejected, action)
    assert retry.values["method_index"] == ["0", "1", "2", "3"]
    assert retry.values["method_remove"] == ["", "1", "2"]
    assert retry.values["if_match"] == [draft["if_match"]]
    retry.values["method_remove"][2] = ""
    first, middle, last = data["access_methods"]
    if concurrent:
        _save(state, "service", {**data, "access_methods": [middle, first, last]})
        changed = _stored(state)
        retry.submit(client, 412)
        assert _stored(state) == changed
    else:
        retry.submit(client)
        assert _stored(state).data == {**data, "access_methods": [first, last]}


def test_runbook_commands_survive_native_textarea_roundtrip(editor):  # noqa: F811
    client, state, _ = editor
    commands = ["\n  first\r\nsecond\n", "  other\nline  "]
    rows = [
        {"id": f"c{i}", "title": "Note", "expected_effect": "None", "command": command}
        for i, command in enumerate(commands)
    ]
    tables = {"steps": rows, "rollback": rows[::-1], "recovery": rows}
    _save(state, "runbook", {**RUNBOOK, **tables})
    path = OBJECT + "?edit=runbook"
    EditorForm(client.get(path)).submit(client, purpose="New purpose")
    saved = _stored(state).data
    assert saved["purpose"] == "New purpose"
    assert tables.items() <= saved.items()
    form = EditorForm(client.get(path))
    changed = "\r\n  deliberate edit  \r\n"
    form.values["rollback_command"][1] = changed
    form.submit(client)
    tables["rollback"][1] = {**rows[0], "command": changed}
    assert tables.items() <= _stored(state).data.items()


@pytest.mark.parametrize(
    ("table", "prefix"), [("steps", "step"), ("rollback", "rollback"), ("recovery", "recovery")]
)
def test_renamed_command_row_survives_retry(editor, table, prefix):  # noqa: F811
    client, state, _ = editor
    row = {
        "id": "step-02",
        "title": "Check",
        "expected_effect": "None",
        "command": "\n  first\r\nsecond\n",
    }
    _save(state, "runbook", {**RUNBOOK, table: [row]})
    form = EditorForm(client.get(OBJECT + "?edit=runbook"))
    form.values[prefix + "_id"] = ["step-01"]
    retry = EditorForm(form.submit(client, 422, purpose="Draft", review_after="invalid"))
    assert retry.values[prefix + "_id"] == ["step-01"]
    assert retry.values[prefix + "_command"] == ["\r\n  first\r\nsecond\r\n"]
    assert retry.values["purpose"] == ["Draft"]
    assert _stored(state).data[table] == [row]
    retry.submit(client, review_after="")
    assert _stored(state).data[table] == [{**row, "id": "step-01"}]


@pytest.mark.parametrize(
    ("section", "kind", "initial", "field", "other"),
    [
        ("project", "project", PROJECT, "in_scope", "current_summary"),
        ("workspace", "project", PROJECT, "out_of_scope", "current_summary"),
        ("runbook", "runbook", RUNBOOK, "in_scope", "purpose"),
        ("decision", "decision", {"decision_status": "proposed"}, "alternatives", "context"),
    ],
)
@pytest.mark.parametrize("items", [["One\nentry"], ["A", "B\r\nC", "A", "D\rE"]])
def test_unchanged_text_lists_keep_boundaries(editor, section, kind, initial, field, other, items):  # noqa: F811
    client, state, _ = editor
    _save(state, kind, {**initial, field: items})
    workspace = section == "workspace"
    path = "/projects/sample?edit=true" if workspace else OBJECT + "?edit=" + section
    action = WORK if workspace else OBJECT
    form = EditorForm(client.get(path), action)
    assert "\r\n" in form.data()[field]
    form.submit(client, **{other: "Changed"})
    saved = _stored(state).data
    assert saved[other] == "Changed" and saved[field] == items
    EditorForm(client.get(path), action).submit(client, **{field: "New\r\nSecond\r\nNew"})
    assert _stored(state).data[field] == (
        ["New", "Second"] if workspace else ["New", "Second", "New"]
    )
    EditorForm(client.get(path), action).submit(client, **{field: ""})
    assert field not in _stored(state).data
