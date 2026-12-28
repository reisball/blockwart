"""One catalog entry point over the existing browser write commands."""

import json
import re

import pytest
from catalog_root_support import (
    _asset,
    _grants_for,
    _login,
    _ui_root_form,
)
from catalog_root_support import (
    root_client as root_client,
)
from catalog_root_support import (
    root_state as root_state,
)
from sqlalchemy import delete, func, select

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import (
    AuditEvent,
    CatalogObject,
    IdempotencyRecord,
    ObjectGrant,
    Principal,
    Relationship,
    SecurityEvent,
)
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import delete_object, upsert_object
from blockwart.ui import routes


def _creator(state, *, project=False, parents=()):
    with state["session_factory"].begin() as session:
        principal = session.get(Principal, state["human_admin_id"])
        principal.project_creator = project
        for parent in parents:
            upsert_object(session, _asset(parent, kind="system"))
            create_object_grant(
                session,
                principal_id=principal.id,
                object_id=parent,
                role=Role.CREATOR,
                scope=GrantScope.SELF,
            )


def _facts(state):
    with state["session_factory"]() as session:
        return (
            list(
                session.execute(
                    select(CatalogObject.id, CatalogObject.revision).order_by(CatalogObject.id)
                )
            ),
            *(
                session.scalar(select(func.count()).select_from(table))
                for table in (Relationship, ObjectGrant, IdempotencyRecord, AuditEvent)
            ),
        )


def _choices(html, name):
    return html.split(f'<select name="{name}"', 1)[1].split("</select>", 1)[0]


@pytest.mark.parametrize(
    ("project", "parents", "kinds"),
    [
        (False, (), set()),
        (True, (), {"project"}),
        (False, ("runtime",), {"device", "service"}),
        (True, ("runtime",), {"device", "service", "project"}),
    ],
)
def test_guided_permissions_and_read_only_preview(root_client, root_state, project, parents, kinds):
    _creator(root_state, project=project, parents=parents)
    _login(root_client, root_state["admin_session"])
    before = _facts(root_state)
    catalog = root_client.get("/")
    response = root_client.get("/?add=1&kind=service")
    assert catalog.status_code == response.status_code == 200
    assert _facts(root_state) == before
    assert catalog.text.count("data-add-object") == int(bool(kinds))
    if not kinds:
        assert "data-add-dialog" not in response.text
        return
    assert "data-add-dialog" in response.text
    choices = _choices(response.text, "kind")
    assert set(re.findall(r'<option value="([^"]+)"', choices)) == kinds
    placements = _choices(response.text, "relation_target_ref")
    assert ('value="root" data-child-kinds="project"' in placements) == project
    assert ('value="system:runtime"' in placements) == bool(parents)
    assert "host:existing-object" not in placements


@pytest.mark.parametrize("root", [True, False])
def test_guided_conflict_retry_and_audit(root_client, root_state, root):
    _login(root_client, root_state["owner_session"])
    url = ("/roots" if root else "/objects") + "?add=1&view=topology&q=Edge&kind=host"
    target = "root" if root else "host:existing-object"
    data = _ui_root_form(
        root_state,
        kind="service",
        object_id="existing-object",
        relation_target_ref=target,
        relation_type="hosts",
        primary_name="Edge proxy",
        summary="Keep this draft",
    )
    before = _facts(root_state)
    conflict = root_client.post(url, data=data)
    assert conflict.status_code == 409
    assert "This object ID already exists." in conflict.text
    assert "data-add-dialog" in conflict.text
    assert 'value="service" selected' in _choices(conflict.text, "kind")
    assert re.search(
        rf'value="{target}"[^>]* selected', _choices(conflict.text, "relation_target_ref")
    )
    assert 'value="existing-object"' in conflict.text
    assert 'value="Edge proxy"' in conflict.text
    assert "Keep this draft" in conflict.text
    assert 'value="ui-root-key-000001"' in conflict.text
    assert 'href="/?view=topology&amp;q=Edge&amp;kind=host"' in conflict.text
    assert _facts(root_state) == before
    data["object_id"] = "custom-id"
    for _ in range(2):
        response = root_client.post(url, data=data, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/objects/custom-id?view=topology&q=Edge&kind=host"
    with root_state["session_factory"]() as session:
        assert session.get(CatalogObject, "custom-id").revision == 1
        parent_revision = dict(before[0])["existing-object"]
        assert session.get(CatalogObject, "existing-object").revision == parent_revision + int(
            not root
        )
        (grant,) = _grants_for(session, "custom-id")
        assert grant.principal_id == root_state["human_owner_id"]
        assert grant.role == Role.OWNER and grant.scope == GrantScope.SELF
        edges = list(session.scalars(select(Relationship)))
        assert len(edges) == (0 if root else 1)
        if not root:
            assert edges[0].from_ref == target and edges[0].to_ref == "service:custom-id"
            assert edges[0].relation_type == "hosts"
        (event,) = session.scalars(select(AuditEvent).where(AuditEvent.object_id == "custom-id"))
        assert event.action == ("create_root" if root else "create")
        assert '"channel":"ui"' in event.details_json


@pytest.mark.parametrize("remaining", [(), ("other",)])
def test_revoked_parent_is_not_replaced_on_error(root_client, root_state, remaining):
    _creator(root_state, parents=("runtime", *remaining))
    issued = root_state["admin_session"]
    _login(root_client, issued)
    assert 'value="system:runtime"' in root_client.get("/?add=1&kind=service").text
    with root_state["session_factory"].begin() as session:
        session.execute(delete(ObjectGrant).where(ObjectGrant.object_id == "runtime"))
    response = root_client.post(
        "/objects?add=1",
        data=_ui_root_form(
            root_state,
            csrf_token=issued.csrf_token,
            object_id="not-created",
            kind="service",
            relation_target_ref="system:runtime",
            primary_name="Draft name",
        ),
    )
    # No creation grants: deny the operation. With another grant, an undiscoverable
    # parent is concealed by the existing per-object authorization check.
    assert response.status_code == (404 if remaining else 403)
    assert 'value="Draft name"' in response.text
    options = _choices(response.text, "relation_target_ref")
    assert "system:runtime" not in options
    assert not re.search(r'value="[^"]+"[^>]* selected', options)
    assert ("system:other" in options) == bool(remaining)
    if remaining:
        assert "Choose a placement again" in response.text
    else:
        assert "Your draft has not been saved" in response.text
    with root_state["session_factory"]() as session:
        assert session.get(CatalogObject, "not-created") is None


def test_mixed_creator_uses_only_the_permitted_path_for_each_kind(root_client, root_state):
    _creator(root_state, project=True, parents=("runtime",))
    issued = root_state["admin_session"]
    _login(root_client, issued)
    service = _ui_root_form(
        root_state,
        csrf_token=issued.csrf_token,
        kind="service",
        object_id="app",
        relation_target_ref="system:runtime",
    )
    assert root_client.post("/roots?add=1", data=service).status_code == 403
    assert (
        root_client.post("/objects?add=1", data=service, follow_redirects=False).status_code == 303
    )
    project = {
        **service,
        "idempotency_key": "project-key-00001",
        "object_id": "rollout",
        "kind": "project",
        "category": "implementation",
        "project_status": "planned",
        "relation_target_ref": "root",
        "objective": "Keep the objective",
    }
    bad = root_client.post("/roots?add=1", data={**project, "object_id": "bad id"})
    assert bad.status_code == 422
    assert 'value="project" selected' in _choices(bad.text, "kind")
    assert "Keep the objective" in bad.text
    assert root_client.post("/roots?add=1", data=project, follow_redirects=False).status_code == 303
    with root_state["session_factory"]() as session:
        for key in ("rollout", "app"):
            (grant,) = _grants_for(session, key)
            assert grant.principal_id == root_state["human_admin_id"]
            assert grant.role == Role.OWNER and grant.scope == GrantScope.SELF
        (placement,) = session.scalars(select(Relationship))
        assert placement.from_ref == "system:runtime" and placement.to_ref == "service:app"


def test_guided_network_requires_and_preserves_its_category(root_client, root_state):
    _login(root_client, root_state["owner_session"])
    data = _ui_root_form(root_state, kind="network", new_network_category="segment")
    missing = root_client.post("/roots?add=1", data={**data, "new_network_category": ""})
    assert missing.status_code == 422
    bad = root_client.post("/roots?add=1", data={**data, "object_id": "bad id"})
    assert bad.status_code == 422
    assert 'value="segment" selected' in _choices(bad.text, "new_network_category")
    created = root_client.post("/roots?add=1", data=data, follow_redirects=False)
    assert created.status_code == 303
    with root_state["session_factory"]() as session:
        network = session.get(CatalogObject, "ui-root")
        assert network.kind == "network"
        assert json.loads(network.data_json)["network"]["category"] == "segment"


def test_direct_forms_disable_inactive_controls_before_script(root_client, root_state):
    _login(root_client, root_state["owner_session"])
    for mode, kind in (("create_root", "host"), ("create", "system"), ("create_root", "device")):
        page = root_client.get(f"/?{mode}=1&kind={kind}")
        assert page.status_code == 200
        device = _choices(page.text, "device_category").split(">", 1)[0].split()
        assert "required" in device
        assert ("disabled" in device) == (kind != "device")
        platform = _choices(page.text, "platform").split(">", 1)[0].split()
        assert ("disabled" in platform) == (kind != "system")
        if mode == "create_root":
            network = _choices(page.text, "new_network_category").split(">", 1)[0].split()
            assert "disabled" in network


def test_direct_network_category_is_required_and_retained(root_client, root_state):
    _login(root_client, root_state["owner_session"])
    page = root_client.get("/?create_root=1&kind=network")
    options = _choices(page.text, "new_network_category")
    assert 'value="segment"' in options
    data = _ui_root_form(root_state, kind="network", new_network_category="segment")
    missing = root_client.post("/roots", data={**data, "new_network_category": ""})
    assert missing.status_code == 422
    invalid = root_client.post("/roots", data={**data, "object_id": "bad id"})
    assert invalid.status_code == 422
    assert 'value="segment" selected' in _choices(invalid.text, "new_network_category")
    assert root_client.post("/roots", data=data, follow_redirects=False).status_code == 303
    with root_state["session_factory"]() as session:
        network = session.get(CatalogObject, "ui-root")
        assert json.loads(network.data_json)["network"]["category"] == "segment"


def _parent_instance(state):
    with state["session_factory"]() as session:
        return session.get(CatalogObject, "runtime").instance_id


@pytest.mark.parametrize(
    ("kind", "relation", "command"),
    [
        ("service", "hosts", "create_child_object"),
        ("device", "attached_to", "create_attached_device"),
    ],
)
def test_guided_replacement_requires_explicit_reselection(
    root_client, root_state, monkeypatch, kind, relation, command
):
    _login(root_client, root_state["owner_session"])
    with root_state["session_factory"].begin() as session:
        upsert_object(session, _asset("runtime", kind="system"))
    shown = root_client.get(f"/?add=1&kind={kind}")
    original = _parent_instance(root_state)
    draft = _ui_root_form(
        root_state,
        kind=kind,
        relation_type=relation,
        relation_target_ref="system:runtime",
        parent_instance_id=original,
        primary_name="Keep this name",
        device_category="sensor",
    )
    create = getattr(routes, command)
    before = None

    def replace_before_command(*args, **kwargs):
        # Replace even the row already read by the route, not just the one seen on GET.
        nonlocal before
        with root_state["session_factory"].begin() as session:
            assert delete_object(session, "runtime")
            upsert_object(session, _asset("runtime", kind="system", label="New runtime"))
        before = _facts(root_state)
        return create(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(routes, command, replace_before_command)
        failed = root_client.post("/objects?add=1", data=draft, follow_redirects=False)
    assert failed.status_code == 412
    assert _facts(root_state) == before
    replacement = _parent_instance(root_state)
    assert replacement != original
    assert f'data-parent-instance-id="{original}"' in _choices(shown.text, "relation_target_ref")
    assert 'value="Keep this name"' in failed.text
    assert "Choose a placement again" in failed.text
    options = _choices(failed.text, "relation_target_ref")
    assert f'data-parent-instance-id="{replacement}"' in options
    assert original not in options and " selected" not in options
    # A different validation error must not silently adopt the replacement either.
    invalid = root_client.post("/objects?add=1", data={**draft, "object_id": "bad id"})
    assert invalid.status_code == 422
    assert " selected" not in _choices(invalid.text, "relation_target_ref")
    draft["parent_instance_id"] = replacement
    for _ in range(2):
        retry = root_client.post("/objects?add=1", data=draft, follow_redirects=False)
        assert retry.status_code == 303
    with root_state["session_factory"]() as session:
        # The per-ID revision clock survives deletion. Only the successful
        # creation, not the precondition failure or replay, may advance it.
        assert session.get(CatalogObject, "runtime").revision == dict(before[0])["runtime"] + 1
        (edge,) = session.scalars(select(Relationship))
        assert edge.relation_type == relation


def test_direct_root_denial_keeps_json_response(root_client, root_state):
    issued = root_state["admin_session"]
    _login(root_client, issued)
    failed = root_client.post(
        "/roots", data=_ui_root_form(root_state, csrf_token=issued.csrf_token)
    )
    assert failed.status_code == 403
    assert failed.json() == {"detail": "Object permission denied"}


@pytest.mark.parametrize("remaining", [(), ("other",)])
def test_guided_root_revoked_between_get_and_post_keeps_safe_draft(
    root_client, root_state, remaining
):
    _creator(root_state, project=True, parents=remaining)
    issued = root_state["admin_session"]
    _login(root_client, issued)
    shown = root_client.get("/?add=1&kind=project")
    assert 'value="project" selected' in _choices(shown.text, "kind")
    assert 'value="root"' in _choices(shown.text, "relation_target_ref")
    draft = _ui_root_form(
        root_state,
        csrf_token=issued.csrf_token,
        kind="project",
        relation_target_ref="root",
        primary_name="Draft project",
        category="implementation",
        project_status="planned",
        objective="Keep this objective",
        summary="redis://cache.example.invalid/draft" if remaining else "Keep this summary",
    )
    with root_state["session_factory"].begin() as session:
        session.get(Principal, root_state["human_admin_id"]).project_creator = False
    before = _facts(root_state)
    failed = root_client.post("/roots?add=1&kind=project", data=draft, follow_redirects=False)
    assert failed.status_code == 403
    assert _facts(root_state) == before
    with root_state["session_factory"]() as session:
        (event,) = session.scalars(
            select(SecurityEvent).where(
                SecurityEvent.event_type == "object_command_authorization",
                SecurityEvent.principal_id == root_state["human_admin_id"],
            )
        )
        assert event.outcome == "denied" and event.channel == "ui"
        assert json.loads(event.details_json)["object_id"] == "<catalog-root>"
    assert "data-add-dialog" in failed.text
    assert 'value="Draft project"' in failed.text and "Keep this objective" in failed.text
    assert 'value="project"' not in _choices(failed.text, "kind")
    placements = _choices(failed.text, "relation_target_ref")
    assert 'value="root"' not in placements and " selected" not in placements
    assert ("system:other" in placements) == bool(remaining)
    if remaining:
        assert "Choose a placement again" in failed.text
        assert draft["summary"] not in failed.text
    else:
        assert "Your draft has not been saved" in failed.text
        assert draft["summary"] in failed.text


@pytest.mark.parametrize("root", [False, True])
def test_guided_rejection_refreshes_principal_and_policy(
    root_client, root_state, monkeypatch, root
):
    _creator(root_state, project=True, parents=("runtime", "other"))
    issued = root_state["admin_session"]
    _login(root_client, issued)
    command = "create_catalog_root" if root else "create_child_object"
    create = getattr(routes, command)

    def revoke_before_command(*args, **kwargs):
        with root_state["session_factory"].begin() as session:
            session.execute(delete(ObjectGrant).where(ObjectGrant.object_id == "runtime"))
            session.get(Principal, root_state["human_admin_id"]).project_creator = False
        return create(*args, **kwargs)

    monkeypatch.setattr(routes, command, revoke_before_command)
    draft = _ui_root_form(
        root_state,
        csrf_token=issued.csrf_token,
        kind="project" if root else "service",
        category="implementation",
        project_status="planned",
        relation_target_ref="root" if root else "system:runtime",
        parent_instance_id=_parent_instance(root_state),
        primary_name="Retry draft",
    )
    failed = root_client.post("/roots?add=1" if root else "/objects?add=1", data=draft)
    assert failed.status_code == (403 if root else 404)
    assert 'value="Retry draft"' in failed.text
    options = _choices(failed.text, "relation_target_ref")
    assert "system:other" in options
    assert "system:runtime" not in options and 'value="root"' not in options
    assert " selected" not in options
    assert 'value="project"' not in _choices(failed.text, "kind")
    assert "Choose a placement again" in failed.text
    with root_state["session_factory"]() as session:
        assert session.get(CatalogObject, "ui-root") is None


@pytest.mark.parametrize(
    ("kind", "prefix", "field"),
    [("runbook", "runbook_source", "sources"), ("decision", "doc", "docs")],
)
def test_guided_optional_sources_keep_partial_and_complete_rows(
    root_client, root_state, kind, prefix, field
):
    _login(root_client, root_state["owner_session"])
    draft = _ui_root_form(
        root_state, kind=kind, runbook_status="draft", decision_status="proposed", labels=""
    )
    draft.update(
        {
            f"{prefix}_source_type": ["original", "documentation"],
            f"{prefix}_title": ["  ", "User manual"],
            f"{prefix}_url": ["", ""],
        }
    )
    if kind == "runbook":
        draft["runbook_source_id"] = ["", "manual"]
    failed = root_client.post("/roots?add=1", data=draft, follow_redirects=False)
    assert failed.status_code == 422
    assert 'value="User manual"' in failed.text
    draft[f"{prefix}_url"][1] = "https://example.invalid/manual"
    saved = root_client.post("/roots?add=1", data=draft, follow_redirects=False)
    assert saved.status_code == 303
    with root_state["session_factory"]() as session:
        (source,) = json.loads(session.get(CatalogObject, "ui-root").data_json)[field]
        assert source["source_type"] == "documentation"
        assert source["title"] == "User manual"


@pytest.mark.parametrize("root", [False, True])
@pytest.mark.parametrize("denied", [False, True])
def test_guided_failed_create_masks_draft(root_client, root_state, root, denied):
    issued = root_state["admin_session" if denied else "owner_session"]
    _login(root_client, issued)
    draft = _ui_root_form(
        root_state,
        csrf_token=issued.csrf_token,
        kind="service",
        relation_target_ref="root" if root else "host:existing-object",
        relation_type="hosts",
        primary_name="Keep this name",
        summary="redis://cache.example.invalid/draft",
    )
    before = _facts(root_state)
    failed = root_client.post("/roots?add=1" if root else "/objects?add=1", data=draft)
    assert failed.status_code == (403 if denied else 422)
    assert _facts(root_state) == before
    assert 'value="Keep this name"' in failed.text
    assert draft["summary"] not in failed.text


@pytest.mark.parametrize("root", [False, True])
def test_guided_conflict_keeps_references_in_catalog_only(root_client, root_state, root):
    _login(root_client, root_state["owner_session"])
    with root_state["session_factory"].begin() as session:
        upsert_object(
            session,
            _asset(
                "test-pointer",
                kind="credential_reference",
                data={
                    "schema_version": 1,
                    "provider": "safe",
                    "scope": {"access_type": "api"},
                    "reference": {},
                },
            ),
        )
    draft = _ui_root_form(
        root_state,
        kind="service",
        object_id="existing-object",
        relation_target_ref="root" if root else "host:existing-object",
        relation_type="hosts",
    )
    path = "/roots" if root else "/objects"
    before = _facts(root_state)
    for view in ("catalog", "topology"):
        query = f"?add=1&view={view}&q=test-pointer"
        original = root_client.get("/" + query)
        conflict = root_client.post(path + query, data=draft)
        assert original.status_code == 200 and conflict.status_code == 409
        for response in (original, conflict):
            assert response.context["total_objects"] == (2 if view == "catalog" else 1)
            assert ("credential_reference:test-pointer" in response.text) == (view == "catalog")
    assert _facts(root_state) == before
