"""Replacement writes must round-trip the authorized knowledge projection."""

import json

import pytest
from fastapi import Request
from test_object_update_preview import (
    KIND_DATA,
    _auth,
    _object,
    _preview,
    preview_client,  # noqa: F401
    preview_state,  # noqa: F401
)

from blockwart.db.session import transaction
from blockwart.domain.provenance import CatalogProvenance, dump_provenance
from blockwart.mcp.server import call_tool
from blockwart.models import CatalogObject, Principal
from blockwart.services.catalog import get_object, upsert_object
from blockwart.services.identity import principal_context
from blockwart.services.policy import policy_for_principal
from blockwart.services.read_access import ReadAccess
from blockwart.ui.security import require_browser_read_access, require_browser_write_csrf


@pytest.fixture
def alembic_session_factory(request):
    # Malformed JSON and non-object documents are only storable before cutover.
    return request.getfixturevalue(getattr(request, "param", "alembic_database")).sessions


def _seed(state, kind):
    object_id = f"preview-{kind}"
    field = "related_assets" if kind == "project" else "applies_to"
    data = {
        **KIND_DATA[kind],
        field: ["service:preview-concealed", "service:preview-read-only"],
    }
    with state["session_factory"]() as session, transaction(session):
        if kind != "project":
            upsert_object(session, _object("hidden-successor", kind=kind))
            data["superseded_by"] = f"{kind}:hidden-successor"
        upsert_object(session, _object(object_id, kind=kind, data=data))
    return object_id, field, data


@pytest.mark.parametrize("kind", ["project", "decision", "runbook"])
@pytest.mark.parametrize("channel", ["rest", "mcp"])
def test_filtered_replacement(preview_client, preview_state, kind, channel):  # noqa: F811
    client, state = preview_client, preview_state
    object_id, field, stored = _seed(state, kind)
    path = f"/api/v1/objects/{object_id}"
    read = client.get(path, headers=_auth(state))
    visible = read.json()["data"]
    assert visible[field] == ["service:preview-read-only"]
    assert "superseded_by" not in visible
    proposal = _object(object_id, kind=kind, data=visible).model_dump(mode="json")

    def requester(method, path, body, headers):
        response = client.request(method, path, json=body, headers={**headers, **_auth(state)})
        response.raise_for_status()
        return response.json()

    def submit(preview):
        args = {"object_id": object_id, "if_match": read.headers["etag"], "object": proposal}
        if channel == "mcp":
            tool = "blockwart.preview_object_update" if preview else "blockwart.update_object"
            result = call_tool(tool, args, requester=requester)
            body = json.loads(result["content"][0]["text"])
        else:
            body = requester(
                "POST" if preview else "PUT",
                path + ("/update-preview" if preview else ""),
                proposal,
                {"If-Match": args["if_match"]},
            )
        assert "preview-concealed" not in json.dumps(body)
        assert "hidden-successor" not in json.dumps(body)
        return body

    assert not submit(True)["changed"]
    assert not submit(False)["changed"]
    proposal["summary"] = "New summary"
    assert [entry["path"] for entry in submit(True)["diff"]] == ["/summary"]
    result = submit(False)
    assert result["catalog_object"]["data"] == visible
    audit = client.get(path + "/audit-events", headers=_auth(state)).json()["items"][0]
    assert audit["action"] == "update"
    assert "preview-concealed" not in json.dumps(audit)
    assert "hidden-successor" not in json.dumps(audit)
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.data == stored
        assert saved.summary == "New summary"
        assert saved.revision == read.json()["revision"] + 1


@pytest.mark.parametrize("edit", ["mixed", "explicit", "kind", "successor"])
def test_ambiguous_replacement_is_denied(preview_client, preview_state, edit):  # noqa: F811
    client, state = preview_client, preview_state
    object_id, field, stored = _seed(state, "decision")
    path = f"/api/v1/objects/{object_id}"
    read = client.get(path, headers=_auth(state))
    data = read.json()["data"]
    if edit == "mixed":
        data.pop(field)
    elif edit == "explicit":
        data[field] = stored[field]
    elif edit == "successor":
        data["superseded_by"] = "decision:preview-decision"
    kind = "system" if edit == "kind" else "decision"
    proposal = _object(object_id, kind=kind, data=None if edit == "kind" else data)
    payload = proposal.model_dump(mode="json")
    etag = read.headers["etag"]
    for response in (
        _preview(client, state, object_id, payload, if_match=etag),
        client.put(path, headers={**_auth(state), "If-Match": etag}, json=payload),
    ):
        assert response.status_code == 404
        assert "preview-concealed" not in response.text
        assert "hidden-successor" not in response.text
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.data == stored and saved.revision == read.json()["revision"]


@pytest.mark.parametrize("kind", ["project", "decision", "runbook", "workspace"])
def test_ui_filtered_edit(preview_client, preview_state, kind):  # noqa: F811
    client, state = preview_client, preview_state
    workspace = kind == "workspace"
    kind = "project" if workspace else kind
    object_id, field, stored = _seed(state, kind)
    with state["session_factory"]() as session:
        principal = session.get(Principal, state["principal_id"])
        access = ReadAccess(
            principal=principal_context(principal),
            policy=policy_for_principal(session, principal.id),
        )

    def browser_access(request: Request):
        request.state.read_access = access
        return access

    client.app.dependency_overrides[require_browser_read_access] = browser_access
    client.app.dependency_overrides[require_browser_write_csrf] = lambda: None
    read = client.get(f"/api/v1/objects/{object_id}", headers=_auth(state))
    response = client.post(
        f"/projects/{object_id}/work" if workspace else f"/objects/{object_id}",
        data={
            "if_match": read.headers["etag"],
            **{key: str(value).lower() for key, value in KIND_DATA[kind].items()},
            field: "service:preview-read-only",
            "current_summary" if workspace else "summary": "Updated",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text[:300]
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.revision == read.json()["revision"] + 1
        assert saved.data[field] == stored[field]
        assert saved.data.get("superseded_by") == stored.get("superseded_by")
        assert (saved.data["current_summary"] if workspace else saved.summary) == "Updated"

@pytest.mark.parametrize("target_exists", [True, False])
def test_omitted_list_requires_intact_targets(
    preview_client, preview_state, target_exists,  # noqa: F811
):
    client, state = preview_client, preview_state
    object_id = "preview-project"
    path = f"/api/v1/objects/{object_id}"
    target = "preview-concealed" if target_exists else "missing-target"
    stored = {**KIND_DATA["project"], "related_assets": [f"service:{target}"]}
    with state["session_factory"]() as session, transaction(session):
        row = session.get(CatalogObject, object_id)
        row.data_json = json.dumps(stored, sort_keys=True)
    read = client.get(path, headers=_auth(state))
    proposal = _object(object_id, kind="project", summary="Updated").model_dump(mode="json")
    etag = read.headers["etag"]
    for response in (
        _preview(client, state, object_id, proposal, if_match=etag),
        client.put(path, headers={**_auth(state), "If-Match": etag}, json=proposal),
    ):
        assert response.status_code == (200 if target_exists else 404)
        assert target not in response.text
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.data == stored
        assert saved.revision == read.json()["revision"] + int(target_exists)


@pytest.mark.parametrize("target", ["preview-read-only", "preview-concealed"])
def test_legacy_scalar_decision_scope_replacement(
    preview_client, preview_state, target,  # noqa: F811
):
    client, state = preview_client, preview_state
    object_id = "preview-decision"
    path = f"/api/v1/objects/{object_id}"
    stored = {**KIND_DATA["decision"], "applies_to": f"service:{target}"}
    with state["session_factory"]() as session, transaction(session):
        row = session.get(CatalogObject, object_id)
        row.data_json = json.dumps(stored, sort_keys=True)

    read = client.get(path, headers=_auth(state))
    etag = read.headers["etag"]
    corrected = {**stored, "applies_to": ["service:preview-read-only"]}
    proposal = _object(object_id, kind="decision", data=corrected).model_dump(mode="json")
    allowed = target == "preview-read-only"
    for response in (
        _preview(client, state, object_id, proposal, if_match=etag),
        client.put(path, headers={**_auth(state), "If-Match": etag}, json=proposal),
    ):
        assert response.status_code == (200 if allowed else 404), response.text
        assert "preview-concealed" not in response.text
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.data == (corrected if allowed else stored)
        assert saved.revision == read.json()["revision"] + int(allowed)


@pytest.mark.parametrize(
    "alembic_session_factory,readable",
    [("alembic_database", True), ("legacy_database", False)],
    indirect=["alembic_session_factory"],
)
def test_extension_is_not_a_decode_status(
    preview_client, preview_state, readable, alembic_session_factory,  # noqa: F811
):
    client, state = preview_client, preview_state
    object_id = "preview-decision"
    path = f"/api/v1/objects/{object_id}"
    data = {**KIND_DATA["decision"], "record_state": "corrupt"}
    raw = json.dumps(data) if readable else "{"
    with state["session_factory"]() as session, transaction(session):
        row = session.get(CatalogObject, object_id)
        row.data_json = raw
    proposal = _object(object_id, kind="decision", data=KIND_DATA["decision"]).model_dump(
        mode="json"
    )
    read = client.get(path, headers=_auth(state))
    etag = read.headers["etag"]
    revision = read.json()["revision"]
    for response in (
        _preview(client, state, object_id, proposal, if_match=etag),
        client.put(path, headers={**_auth(state), "If-Match": etag}, json=proposal),
    ):
        assert response.status_code == (200 if readable else 404)
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert saved.revision == revision + int(readable)
        if readable:
            assert json.loads(saved.data_json) == KIND_DATA["decision"]
        else:
            assert saved.data_json == raw


def test_grant_between_preview_and_save(preview_client, preview_state):  # noqa: F811
    from blockwart.domain.auth import GrantScope, Role
    from blockwart.services.access import create_object_grant

    client, state = preview_client, preview_state
    object_id, _, stored = _seed(state, "project")
    path = f"/api/v1/objects/{object_id}"
    read = client.get(path, headers=_auth(state))
    etag = read.headers["etag"]
    proposal = _object(
        object_id, kind="project", summary="Updated", data=read.json()["data"]
    ).model_dump(mode="json")
    assert _preview(client, state, object_id, proposal, if_match=etag).status_code == 200
    with state["session_factory"]() as session, transaction(session):
        create_object_grant(
            session, principal_id=state["principal_id"], object_id="preview-concealed",
            role=Role.DISCOVERER, scope=GrantScope.SELF,
        )
    fresh = client.get(path, headers=_auth(state)).json()
    assert fresh["etag"] == etag and fresh["links_tag"] != read.json()["links_tag"]
    stale = {**_auth(state), "If-Match": etag, "If-Links-Match": read.json()["links_tag"]}
    for response in (
        _preview(client, state, object_id, proposal, if_match=etag),
        client.put(path, headers={**_auth(state), "If-Match": etag}, json=proposal),
        client.post(path + "/update-preview", headers=stale, json=proposal),
        client.put(path, headers=stale, json=proposal),
    ):
        assert response.status_code == 412
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.data == stored and saved.revision == read.json()["revision"]


@pytest.mark.parametrize("target", ["preview-read-only", "preview-concealed"])
def test_malformed_nested_links(preview_client, preview_state, target):  # noqa: F811
    client, state = preview_client, preview_state
    object_id = "preview-decision"
    path = f"/api/v1/objects/{object_id}"
    stored = {**KIND_DATA["decision"], "applies_to": [{"old": [f"service:{target}"]}]}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = json.dumps(stored)
    read = client.get(path, headers=_auth(state))
    etag = read.headers["etag"]
    proposal = _object(object_id, kind="decision").model_dump(mode="json")
    allowed = target == "preview-read-only"
    headers = {**_auth(state), "If-Match": etag}
    if allowed:
        headers["If-Links-Match"] = read.json()["links_tag"]
    for response in (
        client.post(path + "/update-preview", headers=headers, json=proposal),
        client.put(path, headers=headers, json=proposal),
    ):
        assert response.status_code == (200 if allowed else 404)
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert json.loads(saved.data_json) == (KIND_DATA["decision"] if allowed else stored)
        assert saved.revision == read.json()["revision"] + int(allowed)


def test_mcp_explicit_link_removal(preview_client, preview_state):  # noqa: F811
    client, state = preview_client, preview_state
    object_id = "preview-project"
    path = f"/api/v1/objects/{object_id}"
    data = {**KIND_DATA["project"], "related_assets": ["service:preview-read-only"]}
    with state["session_factory"]() as session, transaction(session):
        upsert_object(session, _object(object_id, kind="project", data=data))
    read = client.get(path, headers=_auth(state)).json()
    args = {
        "object_id": object_id, "if_match": read["etag"],
        "if_links_match": read["links_tag"],
        "object": _object(object_id, kind="project").model_dump(mode="json"),
    }

    def requester(method, path, body, headers):
        assert headers["If-Links-Match"] == read["links_tag"]
        response = client.request(method, path, json=body, headers={**headers, **_auth(state)})
        response.raise_for_status()
        return response.json()

    for tool in ("blockwart.preview_object_update", "blockwart.update_object"):
        result = call_tool(tool, args, requester=requester)
        assert json.loads(result["content"][0]["text"])["changed"]
    after = client.get(path, headers=_auth(state)).json()
    assert after["links_tag"] != read["links_tag"]
    assert "related_assets" not in after["data"]


def test_workspace_round_trips_repeated_visible_links():
    from blockwart.ui.project_forms import ProjectForm, apply_project_workspace_form_data

    value = "service:preview-read-only"
    data = {**KIND_DATA["project"], "related_assets": [value, value]}
    form = ProjectForm(related_assets=f"{value}\n{value}")
    apply_project_workspace_form_data(data, form, submitted_controls=frozenset({"related_assets"}))
    assert data["related_assets"] == [value, value]


@pytest.mark.parametrize(("kind", "field", "shape"), [
    ("project", "related_assets", "list"),
    ("decision", "applies_to", "list"),
    ("runbook", "applies_to", "list"),
    ("decision", "applies_to", "scalar"),
    ("runbook", "superseded_by", "mapping"),
])
def test_legacy_link_visibility_change_requires_fresh_confirmation(
    preview_client, preview_state, kind, field, shape,  # noqa: F811
):
    from blockwart.domain.auth import GrantScope, Role
    from blockwart.services.access import create_object_grant

    client, state = preview_client, preview_state
    object_id = f"preview-{kind}"
    path = f"/api/v1/objects/{object_id}"
    target = "service:preview-concealed"
    item = {"old": [target]}
    stored = {**KIND_DATA[kind], field: {"list": [item], "scalar": target, "mapping": item}[shape]}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = json.dumps(stored)
    read = client.get(path, headers=_auth(state)).json()
    assert target not in json.dumps(read)
    proposal = _object(object_id, kind=kind).model_dump(mode="json")
    with state["session_factory"]() as session, transaction(session):
        create_object_grant(
            session, principal_id=state["principal_id"], object_id="preview-concealed",
            role=Role.DISCOVERER, scope=GrantScope.SELF,
        )
    fresh = client.get(path, headers=_auth(state)).json()
    assert fresh["etag"] == read["etag"]
    assert fresh["links_tag"] != read["links_tag"]
    headers = {**_auth(state), "If-Match": read["etag"]}
    for condition in ({}, {"If-Links-Match": read["links_tag"]}):
        for method, suffix in (("POST", "/update-preview"), ("PUT", "")):
            response = client.request(
                method, path + suffix, headers={**headers, **condition}, json=proposal
            )
            assert response.status_code == 412, response.text
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert json.loads(saved.data_json) == stored and saved.revision == read["revision"]
    headers["If-Links-Match"] = fresh["links_tag"]
    assert client.put(path, headers=headers, json=proposal).status_code == 200


@pytest.mark.parametrize("workspace", [True, False])
@pytest.mark.parametrize("shape", ["nested", "scalar", "canonical"])
def test_rendered_confirmation_only_covers_editable_links(
    preview_client, preview_state, workspace, shape,  # noqa: F811
):
    import re
    from html import unescape

    client, state = preview_client, preview_state
    target = "service:preview-read-only"
    stored = {
        **KIND_DATA["project"],
        "related_assets": {
            "nested": [{"legacy": [target]}], "scalar": target, "canonical": [target],
        }[shape],
        "related_decisions": ["decision:hidden-decision"],
    }
    with state["session_factory"]() as session, transaction(session):
        upsert_object(session, _object("hidden-decision", kind="decision"))
        row = session.get(CatalogObject, "preview-project")
        row.data_json = json.dumps(stored)
    with state["session_factory"]() as session:
        revision = session.get(CatalogObject, "preview-project").revision
        principal = session.get(Principal, state["principal_id"])
        access = ReadAccess(
            principal=principal_context(principal),
            policy=policy_for_principal(session, principal.id),
        )

    def browser_access(request: Request):
        request.state.read_access = access
        return access

    client.app.dependency_overrides[require_browser_read_access] = browser_access
    client.app.dependency_overrides[require_browser_write_csrf] = lambda: None
    path = "/projects/preview-project" if workspace else "/objects/preview-project"
    page = client.get(path + ("?edit=true" if workspace else "?edit=project"))
    assert page.status_code == 200 and "hidden-decision" not in page.text
    controls = {
        key: unescape(value)
        for key, value in re.findall(r'name="(if_match|if_links_match)" value="([^"]*)"', page.text)
    }
    assert "if_match" in controls
    rendered = re.search(r'<textarea[^>]*name="related_assets"[^>]*>(.*?)</textarea>', page.text)
    assert rendered and (target in rendered[1]) == (shape == "canonical")
    response = client.post(
        path + ("/work" if workspace else ""),
        data={
            **{key: str(value).lower() for key, value in KIND_DATA["project"].items()},
            **controls, "related_assets": "",
            "current_summary" if workspace else "summary": "Updated",
        },
        follow_redirects=False,
    )
    allowed = shape == "canonical"
    assert response.status_code == (303 if allowed else 400)
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, "preview-project")
        assert saved.revision == revision + int(allowed)
        after = json.loads(saved.data_json)
        assert after["related_decisions"] == stored["related_decisions"]
        if allowed:
            assert not after.get("related_assets")
        else:
            assert after == stored


def test_free_form_project_scope_remains_repairable(preview_client, preview_state):  # noqa: F811
    client, state = preview_client, preview_state
    path = "/api/v1/objects/preview-project"
    stored = {**KIND_DATA["project"], "related_assets": "entire fleet"}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, "preview-project").data_json = json.dumps(stored)
    read = client.get(path, headers=_auth(state)).json()
    assert read["data"] == stored
    corrected = {**stored, "related_assets": ["service:preview-read-only"]}
    body = _object("preview-project", kind="project", data=corrected).model_dump(mode="json")
    headers = {**_auth(state), "If-Match": read["etag"], "If-Links-Match": read["links_tag"]}
    assert client.post(path + "/update-preview", headers=headers, json=body).status_code == 200
    assert client.put(path, headers=headers, json=body).status_code == 200
    assert client.get(path, headers=_auth(state)).json()["data"] == corrected


@pytest.mark.parametrize("kind", ["project", "decision", "runbook"])
@pytest.mark.parametrize("concealed", [False, True])
def test_legacy_list_text_repair(
    preview_client, preview_state, kind, concealed,  # noqa: F811
):
    client, state = preview_client, preview_state
    object_id = f"preview-{kind}"
    field = "related_assets" if kind == "project" else "applies_to"
    path = f"/api/v1/objects/{object_id}"
    items = ["entire fleet"]
    if concealed:
        items.append("service:preview-concealed")
    stored = {**KIND_DATA[kind], field: items}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = json.dumps(stored)
    read = client.get(path, headers=_auth(state)).json()
    assert read["data"][field] == []
    corrected = {**stored, field: ["service:preview-read-only"]}
    body = _object(object_id, kind=kind, data=corrected).model_dump(mode="json")
    headers = {**_auth(state), "If-Match": read["etag"]}
    unconfirmed = client.put(path, headers=headers, json=body)
    assert unconfirmed.status_code == (404 if concealed else 412)
    headers["If-Links-Match"] = read["links_tag"]
    for response in (
        client.post(path + "/update-preview", headers=headers, json=body),
        client.put(path, headers=headers, json=body),
    ):
        assert response.status_code == (404 if concealed else 200), response.text
        assert "preview-concealed" not in response.text
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert json.loads(saved.data_json) == (stored if concealed else corrected)
        assert saved.revision == read["revision"] + int(not concealed)


@pytest.mark.parametrize("kind", ["project", "decision", "runbook"])
@pytest.mark.parametrize("mixed", [False, True])
def test_confirmed_legacy_text_only_removal(
    preview_client, preview_state, kind, mixed,  # noqa: F811
):
    client, state = preview_client, preview_state
    object_id = f"preview-{kind}"
    field = "related_assets" if kind == "project" else "applies_to"
    path = f"/api/v1/objects/{object_id}"
    visible = ["service:preview-read-only"] if mixed else []
    stored = {**KIND_DATA[kind], field: ["entire fleet", *visible]}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = json.dumps(stored)
    read = client.get(path, headers=_auth(state)).json()
    assert read["data"][field] == visible
    body = _object(object_id, kind=kind, data=read["data"]).model_dump(mode="json")
    headers = {**_auth(state), "If-Match": read["etag"]}
    for method, suffix in (("POST", "/update-preview"), ("PUT", "")):
        unconfirmed = client.request(method, path + suffix, headers=headers, json=body)
        assert unconfirmed.status_code == 412
        stale = client.request(
            method, path + suffix, headers={**headers, "If-Links-Match": "0" * 64}, json=body
        )
        assert stale.status_code == 412
    headers["If-Links-Match"] = read["links_tag"]
    result = client.post(path + "/update-preview", headers=headers, json=body)
    assert result.status_code == 200, result.text
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert json.loads(saved.data_json) == stored and saved.revision == read["revision"]
    result = client.put(path, headers=headers, json=body)
    assert result.status_code == 200, result.text
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert json.loads(saved.data_json) == read["data"]
        assert saved.revision == read["revision"] + 1


def test_legacy_repair_requires_explicit_api_list(preview_client, preview_state):  # noqa: F811
    client, state = preview_client, preview_state
    stored = {**KIND_DATA["project"], "related_assets": ["entire fleet"]}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, "preview-project").data_json = json.dumps(stored)
    path = "/api/v1/objects/preview-project"
    read = client.get(path, headers=_auth(state)).json()
    headers = {**_auth(state), "If-Match": read["etag"], "If-Links-Match": read["links_tag"]}
    body = _object("preview-project", kind="project").model_dump(mode="json")
    assert "related_assets" not in body["data"]
    assert client.put(path, headers=headers, json=body).status_code == 404

    with state["session_factory"]() as session:
        principal = session.get(Principal, state["principal_id"])
        access = ReadAccess(
            principal=principal_context(principal),
            policy=policy_for_principal(session, principal.id),
        )

    def browser_access(request: Request):
        request.state.read_access = access
        return access

    client.app.dependency_overrides[require_browser_read_access] = browser_access
    client.app.dependency_overrides[require_browser_write_csrf] = lambda: None
    response = client.post(
        "/projects/preview-project/work",
        data={
            **{key: str(value).lower() for key, value in KIND_DATA["project"].items()},
            "if_match": read["etag"], "if_links_match": read["links_tag"],
            "related_assets": "service:preview-read-only", "current_summary": "Updated",
        },
        follow_redirects=False,
    )
    # The workspace renders a rejected edit as a form error, unlike the API above.
    assert response.status_code == 400
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, "preview-project")
        assert json.loads(saved.data_json) == stored and saved.revision == read["revision"]


@pytest.mark.parametrize("kind", ["project", "decision", "runbook"])
@pytest.mark.parametrize("summary", ["before", "after"])
def test_legacy_repair_evidence(preview_client, preview_state, kind, summary):  # noqa: F811
    from sqlalchemy import select

    from blockwart.models.catalog import AuditEvent

    client, state = preview_client, preview_state
    object_id = f"preview-{kind}"
    field = "related_assets" if kind == "project" else "applies_to"
    path = f"/api/v1/objects/{object_id}"
    stored = {**KIND_DATA[kind], field: ["entire fleet", "service:preview-read-only"]}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = json.dumps(stored)
    read = client.get(path, headers=_auth(state)).json()
    body = _object(object_id, kind=kind, data=read["data"], summary=summary).model_dump(mode="json")
    headers = {**_auth(state), "If-Match": read["etag"]}
    response = client.post(path + "/update-preview", headers=headers, json=body)
    assert response.status_code == 412
    headers["If-Links-Match"] = read["links_tag"]
    preview = client.post(path + "/update-preview", headers=headers, json=body)
    assert preview.status_code == 200 and "entire fleet" not in preview.text
    diff = {item["path"]: item for item in preview.json()["diff"]}
    assert diff[f"/data/{field}"]["before"]["state"] == "redacted"
    assert ("/summary" in diff) == (summary != "before")
    assert "invalid text" in response.text and "entire fleet" not in response.text
    assert client.put(path, headers=headers, json=body).status_code == 200
    with state["session_factory"]() as session:
        event = session.scalar(select(AuditEvent).where(
            AuditEvent.object_id == object_id, AuditEvent.action == "update"
        ).order_by(AuditEvent.id.desc()))
        assert "entire fleet" not in event.details_json
        changes = {item["field"]: item for item in json.loads(event.details_json)["changes"]}
        assert changes[field]["before"] == "[invalid link text]"


@pytest.mark.parametrize("kind", ["decision", "runbook"])
def test_explicit_legacy_successor_repair(preview_client, preview_state, kind):  # noqa: F811
    from blockwart.domain.auth import GrantScope, Role
    from blockwart.services.access import create_object_grant

    client, state = preview_client, preview_state
    object_id = f"preview-{kind}"
    path = f"/api/v1/objects/{object_id}"
    stored = {**KIND_DATA[kind], "superseded_by": "legacy text"}
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = json.dumps(stored)
        upsert_object(session, _object("successor", kind=kind))
        create_object_grant(
            session, principal_id=state["principal_id"], object_id="successor",
            role=Role.VIEWER, scope=GrantScope.SELF,
        )
    read = client.get(path, headers=_auth(state)).json()
    assert "superseded_by" not in read["data"]
    body = _object(object_id, kind=kind, data=read["data"]).model_dump(mode="json")
    headers = {**_auth(state), "If-Match": read["etag"]}
    confirmed = {**headers, "If-Links-Match": read["links_tag"]}
    assert client.put(path, headers=confirmed, json=body).status_code == 404
    body["data"]["superseded_by"] = f"{kind}:successor"
    assert client.put(path, headers=headers, json=body).status_code == 412
    preview = client.post(path + "/update-preview", headers=confirmed, json=body)
    assert preview.status_code == 200 and "legacy text" not in preview.text
    assert client.put(path, headers=confirmed, json=body).status_code == 200
    assert client.get(path, headers=_auth(state)).json()["data"] == body["data"]


@pytest.mark.parametrize("kind", ["project", "decision", "runbook"])
@pytest.mark.parametrize(
    "alembic_session_factory,raw",
    [("legacy_database", "{"), ("legacy_database", "null"), ("alembic_database", None)],
    indirect=["alembic_session_factory"],
)
def test_confirmed_same_kind_repair(
    preview_client, preview_state, kind, raw, alembic_session_factory,  # noqa: F811
):
    if raw is None:
        from test_catalog_repair import decoder_limit_json

        raw = decoder_limit_json()
    client, state = preview_client, preview_state
    object_id = f"preview-{kind}"
    path = f"/api/v1/objects/{object_id}"
    with state["session_factory"]() as session, transaction(session):
        session.get(CatalogObject, object_id).data_json = raw
    read = client.get(path, headers=_auth(state)).json()
    body = _object(object_id, kind=kind, data=KIND_DATA[kind]).model_dump(mode="json")
    headers = {**_auth(state), "If-Match": read["etag"], "If-Links-Match": read["links_tag"]}
    stale = {**headers, "If-Links-Match": "stale"}
    assert client.put(path, headers=stale, json=body).status_code == 412
    missing = {**_auth(state), "If-Match": read["etag"]}
    assert client.put(path, headers=missing, json=body).status_code == 404
    preview = client.post(path + "/update-preview", headers=headers, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["changed"]
    with state["session_factory"]() as session:
        assert session.get(CatalogObject, object_id).data_json == raw
    applied = client.put(path, headers=headers, json=body)
    assert applied.status_code == 200, applied.text
    with state["session_factory"]() as session:
        saved = session.get(CatalogObject, object_id)
        assert saved.revision == read["revision"] + 1
        assert json.loads(saved.data_json) == body["data"]
        from sqlalchemy import select

        from blockwart.models import AuditEvent

        event = session.scalars(
            select(AuditEvent).filter_by(object_id=object_id, action="update")
        ).one()
        details = json.loads(event.details_json)
        assert details["repaired_corrupt_data"] is True
        assert details["before"]["data"] == {"record_state": "corrupt"}

@pytest.mark.parametrize("kind", ["project", "decision", "runbook"])
@pytest.mark.parametrize("channel", ["ui", "rest"])
def test_filtered_spelling_correction_keeps_source(
    preview_client, preview_state, kind, channel,  # noqa: F811
):
    """Restoring omitted links must not turn an omitted header into a reset."""
    client, state = preview_client, preview_state
    object_id, field, stored = _seed(state, kind)
    source = {
        "source_type": "import",
        "source_ref": "inventory:entry",
        "managed_by": "Example Operators",
        "observed_at": "2026-01-02T03:04:05Z",
        "verified_at": "2026-01-03T03:04:05Z",
        "stale_after": "2099-01-03T03:04:05Z",
        "manual_override": True,
    }
    with state["session_factory"]() as session, transaction(session):
        row = session.get(CatalogObject, object_id)
        row.provenance_json = dump_provenance(CatalogProvenance(**source))
        principal = session.get(Principal, state["principal_id"])
        access = ReadAccess(
            principal=principal_context(principal),
            policy=policy_for_principal(session, principal.id),
        )
        old = get_object(session, object_id).provenance
        assert old.source_ref == source["source_ref"]
    path = f"/api/v1/objects/{object_id}"
    read = client.get(path, headers=_auth(state))
    visible = read.json()["data"]
    assert visible[field] == ["service:preview-read-only"]
    etag = read.headers["etag"]
    if channel == "rest":
        proposal = _object(object_id, kind=kind, data=visible).model_dump(mode="json")
        proposal.pop("provenance", None)
        proposal["label"] = "Corrected"
        preview = _preview(client, state, object_id, proposal, if_match=etag)
        assert preview.status_code == 200 and "preview-concealed" not in preview.text
        assert [x["path"] for x in preview.json()["diff"]] == ["/label"]
        result = client.put(path, headers={**_auth(state), "If-Match": etag}, json=proposal)
        assert result.status_code == 200
    else:
        def browser_access(request: Request):
            request.state.read_access = access
            return access

        client.app.dependency_overrides[require_browser_read_access] = browser_access
        client.app.dependency_overrides[require_browser_write_csrf] = lambda: None
        result = client.post(
            f"/objects/{object_id}",
            data={
                "if_match": etag,
                **{key: str(value).lower() for key, value in KIND_DATA[kind].items()},
                field: "service:preview-read-only",
                "primary_name": "Corrected",
            },
            follow_redirects=False,
        )
        assert result.status_code == 303
    with state["session_factory"]() as session:
        saved = get_object(session, object_id)
        assert saved.label == "Corrected" and saved.data == stored
        assert saved.provenance == old
