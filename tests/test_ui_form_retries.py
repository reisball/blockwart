"""Rejected drafts must not acquire a newer revision or reflect sensitive input."""

import re
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import get_object, upsert_object

SECRET = "ghp_" + "x" * 24
OBJECT = "/objects/sample"
KNOWLEDGE = [
    ("project", {"category": "research", "project_status": "planned"}, "objective", "source"),
    (
        "runbook",
        {"runbook_status": "draft", "approval_required": False},
        "purpose",
        "runbook_source",
    ),
    ("decision", {"decision_status": "proposed"}, "context", "doc"),
]


def _save(state, kind, fields):
    with state["session_factory"]() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="sample", kind=kind, label="Example", data={"schema_version": 1, **fields}
            ),
        )


def _stored(state):
    with state["session_factory"]() as session:
        return get_object(session, "sample")


@pytest.fixture
def editor(root_client, root_state):  # noqa: F811
    browser = root_state["owner_session"]
    _login(root_client, browser)
    return root_client, root_state, {"csrf_token": browser.csrf_token}


def _revision(editor_html):
    match = re.search(r'name="if_match" value="([^"]*)"', editor_html.split("</form>", 1)[0])
    assert match
    return unescape(match[1])


@pytest.mark.parametrize("concurrent", [False, True])
@pytest.mark.parametrize(
    ("section", "original", "extra", "draft", "correction", "expected"),
    [
        (
            "network",
            {"ip": "192.0.2.1"},
            {"ip": "192.0.2.2"},
            {"address_ip": "invalid-ip", "address_interface": "draft0"},
            {"address_ip": "192.0.2.3"},
            {"ip": "192.0.2.3", "interface": "draft0"},
        ),
        (
            "installed-software",
            {"name": "First", "version": "1"},
            {"name": "Second", "version": "2"},
            {"software_name": "Draft", "software_version": "   "},
            {"software_version": "3"},
            {"name": "Draft", "version": "3"},
        ),
    ],
)
def test_row_validation_retry_keeps_original_revision(
    editor, section, original, extra, draft, correction, expected, concurrent
):
    client, state, form = editor
    path = f"{OBJECT}/{section}"

    def data(rows):
        if section == "network":
            return {"network": {"addresses": rows}}
        return {"installed_software": rows}

    _save(state, "host", data([original]))
    etag = client.get(f"{OBJECT}?edit={section}").headers["etag"]
    if concurrent:
        _save(state, "host", data([original, extra]))
    before = _stored(state)
    failed = client.post(
        path, data={**form, "if_match": etag, **draft}, follow_redirects=False
    )
    assert failed.status_code == 422
    assert _stored(state) == before
    assert failed.headers["etag"] == client.get(OBJECT).headers["etag"]

    # Submit the returned row and hidden controls, not the empty add-row template.
    panel = failed.text.split(f'action="{path}', 1)[1].split("<template", 1)[0]
    fields = {
        key: unescape(value)
        for key, value in re.findall(r'<input[^>]* name="([^"]+)" value="([^"]*)"', panel)
    }
    assert draft.items() <= fields.items()
    retry = client.post(path, data={**fields, **correction}, follow_redirects=False)
    assert retry.status_code == (412 if concurrent else 303)
    assert fields["if_match"] == etag
    stored = _stored(state)
    assert stored.revision == 2
    assert data([original, extra] if concurrent else [expected]).items() <= stored.data.items()


@pytest.mark.parametrize(("kind", "saved", "field", "prefix"), KNOWLEDGE)
@pytest.mark.parametrize("invalid", [False, True])
def test_knowledge_retry_does_not_overwrite_concurrent_edit(
    editor, kind, saved, field, prefix, invalid
):
    client, state, form = editor
    _save(state, kind, {**saved, field: "Initial"})
    etag = client.get(f"{OBJECT}?edit={kind}").headers["etag"]
    _save(state, kind, {**saved, field: "Concurrent"})
    draft = {**form, **saved, "if_match": etag, field: "Draft"}
    failed = client.post(
        OBJECT, data={**draft, "review_after": "bad" if invalid else ""}, follow_redirects=False
    )
    assert failed.status_code == (422 if invalid else 412)
    panel = failed.text.split(f'id="{kind}-editor-title"', 1)[1]
    assert "Draft" in panel
    assert failed.headers["etag"] != etag
    assert _revision(panel) == etag
    retry = client.post(
        OBJECT, data={**draft, "if_match": _revision(panel)}, follow_redirects=False
    )
    assert retry.status_code == 412
    assert _stored(state).data[field] == "Concurrent"
    assert _stored(state).revision == 2


def test_project_workspace_retry_does_not_overwrite_concurrent_edit(editor):
    client, state, form = editor
    saved = {"category": "research", "project_status": "planned"}
    _save(state, "project", saved)
    path = "/projects/sample"
    etag = client.get(path + "?edit=true").headers["etag"]
    _save(state, "project", {**saved, "objective": "Concurrent"})
    draft = {**form, "if_match": etag, "objective": "Draft"}
    failed = client.post(path + "/work", data=draft, follow_redirects=False)
    assert failed.status_code == 400
    panel = failed.text.split('action="/projects/sample/work"', 1)[1]
    retry = client.post(
        path + "/work", data={**draft, "if_match": _revision(panel)}, follow_redirects=False
    )
    assert _revision(panel) == etag
    assert retry.status_code == 400
    assert _stored(state).data["objective"] == "Concurrent"


@pytest.fixture
def access(editor):
    client, state, form = editor
    methods = [
        {"type": "ssh", "endpoint": "ssh://one.example"},
        {"type": "ssh", "endpoint": "ssh://two.example", "notes": "Preserve"},
    ]
    _save(state, "service", {"access_methods": methods})
    form.update(
        if_match=client.get(OBJECT + "?edit=access").headers["etag"],
        method_ref=["service:sample"] * 2,
        method_index=["0", "1"],
        method_type=["ssh", "ssh"],
        method_endpoint=["ssh://draft.example", ""],
        method_auth_mode=["key", "key"],
    )
    return client, state, form, methods


def test_access_validation_and_retry_cannot_rebind_indexes(access):
    client, state, form, methods = access
    path = OBJECT + "/access"
    failed = client.post(path, data=form, follow_redirects=False)
    assert failed.status_code == 422
    panel = failed.text.split('action="/objects/sample/access', 1)[1]
    assert _revision(panel) == form["if_match"]
    _save(state, "service", {"access_methods": methods[1:]})
    stale = client.post(path, data=form, follow_redirects=False)
    assert stale.status_code == 412
    assert "ssh://draft.example" not in stale.text
    form["method_endpoint"][1] = "ssh://two.example"
    retry = client.post(path, data={**form, "if_match": _revision(panel)}, follow_redirects=False)
    assert retry.status_code == 412
    assert _stored(state).data["access_methods"] == methods[1:]
    assert _stored(state).revision == 2


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize(("kind", "saved", "field", "prefix"), KNOWLEDGE)
def test_knowledge_error_redacts_source_url(editor, kind, saved, field, prefix, lang):
    client, state, form = editor
    _save(state, kind, saved)
    failed = client.post(
        f"{OBJECT}?lang={lang}",
        data={
            **form,
            **saved,
            "if_match": client.get(OBJECT).headers["etag"],
            field: "Keep draft",
            f"{prefix}_url": f"https://example.org/{SECRET}",
            f"{prefix}_title": "Public title",
            f"{prefix}_source_type": "original",
        },
        follow_redirects=False,
    )
    assert failed.status_code == 422
    assert f'<html lang="{lang}"' in failed.text
    assert "Keep draft" in failed.text and "Public title" in failed.text
    assert SECRET not in failed.text
    assert _stored(state).revision == 1


@pytest.mark.parametrize("lang", ["de", "en"])
def test_access_error_redacts_all_fields_before_rendering(access, lang):
    client, state, form, _ = access
    form["method_type"][0] = SECRET
    form["method_endpoint"][0] = f"https://example.org/{SECRET}"
    form["method_auth_mode"][0] = SECRET
    form["method_auth_mode"][1] = "keep-draft"
    failed = client.post(f"{OBJECT}/access?lang={lang}", data=form, follow_redirects=False)
    assert failed.status_code == 422
    assert f'<html lang="{lang}"' in failed.text
    assert "keep-draft" in failed.text
    assert SECRET not in failed.text
    assert _stored(state).revision == 1


@pytest.mark.parametrize("submitted", ['"rev-1"', SECRET])
def test_project_correction_requires_a_valid_original_revision(editor, submitted):
    client, state, form = editor
    saved = {"category": "research", "project_status": "planned"}
    _save(state, "project", saved)
    draft = {**form, **saved, "if_match": submitted, "objective": "Corrected"}
    failed = client.post(OBJECT, data={**draft, "review_after": "bad"}, follow_redirects=False)
    assert failed.status_code == 422
    assert SECRET not in failed.text
    panel = failed.text.split('id="project-editor-title"', 1)[1]
    retry = client.post(
        OBJECT, data={**draft, "if_match": _revision(panel)}, follow_redirects=False
    )
    if submitted == SECRET:
        assert retry.status_code == 428
        assert _stored(state).revision == 1
    else:
        assert retry.status_code == 303
        assert _stored(state).data["objective"] == "Corrected"


@pytest.mark.parametrize("grade", ["observed", "source_backed"])
def test_project_retry_keeps_finding_citations_when_removing_link(editor, grade):
    client, state, form = editor
    saved = {
        "category": "research",
        "project_status": "active",
        "started_at": "2026-02-01T00:00:00Z",
    }
    sources = [
        {"id": name, "source_type": "original", "title": name, "url": f"https://example.org/{name}"}
        for name in ("alpha", "beta")
    ]
    finding = {
        "id": "result",
        "statement": "Measured twice.",
        "evidence_grade": grade,
        "source_ids": ["alpha", "beta"],
    }
    _save(
        state,
        "project",
        {
            **saved,
            "related_assets": ["host:existing-object"],
            "sources": sources,
            "findings": [finding],
        },
    )

    def controls(page):
        panel = page.text.split('id="project-editor-title"', 1)[1].split("</form>", 1)[0]
        links = re.search(r'name="if_links_match" value="([^"]+)"', panel)
        citations = re.search(
            r'<textarea name="finding_source_ids"[^>]*>(.*?)</textarea>', panel, re.S
        )
        assert links and citations
        return {
            "if_match": _revision(panel),
            "if_links_match": unescape(links[1]),
            "finding_source_ids": unescape(citations[1]),
        }

    initial = controls(client.get(f"{OBJECT}?edit=project"))
    assert initial["finding_source_ids"] == "alpha\nbeta"
    draft = {
        **form,
        **saved,
        "related_assets": "",
        "source_id": ["alpha", "beta"],
        "source_source_type": ["original", "original"],
        "source_title": ["alpha", "beta"],
        "source_url": [source["url"] for source in sources],
        "finding_id": finding["id"],
        "finding_statement": finding["statement"],
        "finding_evidence_grade": grade,
    }
    failed = client.post(
        OBJECT,
        data={**draft, **initial, "review_after": "2026-01-01T00:00:00Z"},
        follow_redirects=False,
    )
    assert failed.status_code == 422
    assert _stored(state).revision == 1
    retry = client.post(
        OBJECT,
        data={**draft, **controls(failed), "review_after": "2026-03-01T00:00:00Z"},
        follow_redirects=False,
    )
    assert retry.status_code == 303
    stored = _stored(state)
    assert stored.revision == 2
    assert not stored.data.get("related_assets")
    assert stored.data["findings"][0]["source_ids"] == ["alpha", "beta"]
