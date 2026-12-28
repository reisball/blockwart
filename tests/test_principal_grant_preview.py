"""Follow the browser's grant forms through preview, confirmation and effective access."""
from __future__ import annotations

import re

import pytest
from test_principal_admin_ui import (
    _login,
    _visible_rows,
    principal_admin_ui_client,  # noqa: F401
    principal_admin_ui_state,  # noqa: F401
)
from test_project_management_ui import BrowserForm
from test_responsibility_policy_320 import _context, _object, _seed

from blockwart.db.session import transaction
from blockwart.domain.auth import CatalogRole, Permission, Role, permissions_for_role
from blockwart.models import CatalogObject, ObjectGrant, Principal
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.catalog import create_relationship
from blockwart.services.commands import create_child_object, revision_etag
from blockwart.services.grant_management import lock_grant_command_state, preview_grant_scope
from blockwart.services.policy import policy_for_principal
from blockwart.services.read_access import read_access_for_principal


@pytest.fixture
def admin(principal_admin_ui_client, principal_admin_ui_state):  # noqa: F811
    state = principal_admin_ui_state
    _login(principal_admin_ui_client, state["admin_session"])
    return principal_admin_ui_client, state, f"/admin/principals/{state['target_id']}"



class _GrantForms(BrowserForm):
    def __init__(self, response):
        assert response.status_code == 200
        self.forms = []
        super().__init__(response.text)

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            form = dict(attrs)
            self.action = form.get("action", "")
            self.selected = form.get("method") == "post" and "/grants" in self.action
            self.values = {}
        else:
            super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "form" and self.selected:
            self.forms.append((self.action, self.data()))
        super().handle_endtag(tag)

    def choose(self, operation=None):
        (form,) = [item for item in self.forms if item[1].get("operation") == operation]
        return form


@pytest.mark.parametrize(
    "language, role, scope, permission, direct",
    [("en", "Viewer", "This asset", "Read", "Direct"),
     ("de", "Betrachter", "Dieses Objekt", "Lesen", "Direkt")],
)
def test_review_direct_assignment(admin, language, role, scope, permission, direct):
    client, state, url = admin
    page = client.get(url, params={"lang": language})
    action, data = _GrantForms(page).choose("create")
    assert action == f"{url}/grants/preview"
    assert re.search(fr'<option value="viewer"[^>]*>{role}</option>', page.text)
    preview = client.post(action, data=data | {"role": "viewer", "scope": "self"})
    confirm, assignment = _GrantForms(preview).choose()
    assert confirm == f"{url}/grants"
    assert (assignment["role"], assignment["scope"]) == ("viewer", "self")
    assert assignment["if_match"] == '"rev-3"'
    assert f"{role} · {scope}" in preview.text
    assert permission in preview.text
    assert any("host:ui-admin-root" in row and direct in row for row in _visible_rows(preview))
    assert _GrantForms(client.get(url)).forms == [(action, data)]
    saved = client.post(confirm, data=assignment)
    assert saved.status_code == 200
    assert any(
        all(value in row for value in ("host:ui-admin-root", permission, direct, role, scope))
        for row in _visible_rows(saved)
    )


def _grant(session, state, object_id, role, scope="self"):
    return create_object_grant(
        session, principal_id=state["admin_id"], object_id=object_id, role=role, scope=scope,
    )


def _assert_sources(state, expected):
    with state["session_factory"]() as session:
        policy = policy_for_principal(session, state["target_id"])
        assert policy.authorized_ids(Permission.DISCOVER) == set(expected)
        for key, role in expected.items():
            source, = policy.grants_for(key)
            assert source.anchor_object_id == "lxc" and source.role == role
            assert policy.permissions_for(key) == permissions_for_role(role)


@pytest.mark.parametrize(
    "authority, child_visible",
    [("catalog_owner", True), ("subtree", True), ("self", False)],
)
def test_create_preview_binds_visibility_to_anchor(admin, monkeypatch, authority, child_visible):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        session.add(_object("lxc", "system"))
        session.flush()
        create_object_grant(
            session, principal_id=state["ordinary_id"], object_id="lxc", role="owner", scope="self",
        )
        if authority == "catalog_owner":
            session.get(Principal, state["admin_id"]).catalog_role = CatalogRole.CATALOG_OWNER
        else:
            _grant(session, state, "lxc", "owner", authority)

    action, data = _GrantForms(client.get(url)).choose("create")
    data.update(object_id="lxc", role="owner", scope="subtree")

    def create_after_policy(session, principal, **kwargs):
        access = read_access_for_principal(session, principal, **kwargs)
        assert not access.policy.can(Permission.MANAGE_ACCESS, "added")
        # Commit a real child creation before the handler captures the parent revision.
        with state["session_factory"]() as other, transaction(other):
            create_child_object(
                other, _context(other, state["ordinary_id"]), parent_id="lxc",
                payload=CatalogObjectIn(id="added", kind="service", label="New service"),
                idempotency_key="preview-concurrent-child", idempotency_ttl_seconds=3600,
            )
        return access

    with monkeypatch.context() as patch:
        patch.setattr("blockwart.ui.security.read_access_for_principal", create_after_policy)
        preview = client.post(action, data=data)
    confirm, assignment = _GrantForms(preview).choose()
    with state["session_factory"]() as session:
        assert assignment["if_match"] == revision_etag(session.get(CatalogObject, "lxc").revision)
    rows = _visible_rows(preview)
    assert len(rows) == (3 if child_visible else 2)  # header, anchor and permitted child only
    assert any("system:lxc Direct Owner" in row for row in rows)
    if child_visible:
        assert any("service:added Inherited Owner" in row for row in rows)
    else:
        assert "service:added" not in preview.text and "New service" not in preview.text
    assert client.post(confirm, data=assignment, follow_redirects=False).status_code == 303
    _assert_sources(state, {"lxc": Role.OWNER, "added": Role.OWNER})


def test_create_preview_rechecks_anchor_access(admin, monkeypatch):
    client, state, url = admin
    action, data = _GrantForms(client.get(url)).choose("create")

    def revoke_after_policy(session, principal, **kwargs):
        access = read_access_for_principal(session, principal, **kwargs)
        grant, = access.policy.grants_for("ui-admin-root")
        with state["session_factory"]() as other, transaction(other):
            assert revoke_object_grant(other, grant_id=grant.grant_id)
        return access

    with monkeypatch.context() as patch:
        patch.setattr("blockwart.ui.security.read_access_for_principal", revoke_after_policy)
        denied = client.post(action, data=data | {"role": "viewer", "scope": "self"})
    assert denied.status_code == 404
    assert "ui-admin-root" not in denied.text and "UI Admin Root" not in denied.text
    _assert_sources(state, {})


def test_create_preview_rejects_placement_change_during_reach(admin, monkeypatch):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        session.add_all([_object("lxc", "system"), _object("service", "service")])
        session.flush()
        _grant(session, state, "lxc", "owner")
        _grant(session, state, "service", "owner")

    action, data = _GrantForms(client.get(url)).choose("create")
    data.update(object_id="lxc", role="owner", scope="subtree")
    first = client.post(action, data=data)
    confirm, stale = _GrantForms(first).choose()
    assert "service:service" not in first.text

    def place_after_reach(session, context, **kwargs):
        preview = preview_grant_scope(session, context, **kwargs)
        assert {item.id for item in preview.affected_objects} == {"lxc"}
        with state["session_factory"]() as other, transaction(other):
            create_relationship(
                other, from_ref="system:lxc", relation_type="hosts", to_ref="service:service",
            )
        return preview

    with monkeypatch.context() as patch:
        patch.setattr("blockwart.ui.admin.preview_grant_scope", place_after_reach)
        raced = client.post(action, data=data)
    assert raced.status_code == 412
    assert f'action="{confirm}"' not in raced.text
    assert client.post(confirm, data=stale, follow_redirects=False).status_code == 412
    _assert_sources(state, {})

    fresh = client.post(action, data=data)
    confirm, assignment = _GrantForms(fresh).choose()
    assert assignment["if_match"] != stale["if_match"]
    assert "service:service" in fresh.text
    assert client.post(confirm, data=assignment, follow_redirects=False).status_code == 303
    _assert_sources(state, {"lxc": Role.OWNER, "service": Role.OWNER})

    # A confirmed subtree still follows future placements.
    with state["session_factory"]() as session, transaction(session):
        session.add(_object("later", "service"))
        session.flush()
        create_relationship(
            session, from_ref="system:lxc", relation_type="hosts", to_ref="service:later",
        )
    _assert_sources(state, {"lxc": Role.OWNER, "service": Role.OWNER, "later": Role.OWNER})


@pytest.mark.parametrize(
    "preset, role, scope",
    [("read_tree", "viewer", "subtree"), ("rename", "renamer", "self")],
)
def test_presets_then_update_to_responsibility_and_revoke(admin, preset, role, scope):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        _seed(session)
        _grant(session, state, "lxc", "owner", "responsibility")
        _grant(session, state, "ref", "access_manager")
        _grant(session, state, "descriptive", "access_manager")
    page = client.get(url)
    action, data = _GrantForms(page).choose("create")
    assert f'name="preset" value="{preset}"' in page.text
    # The button selects the advertised pair, not the unrelated custom controls.
    preview = client.post(action, data=data | {
        "object_id": "lxc", "preset": preset, "role": "owner", "scope": "responsibility",
    })
    confirm, assignment = _GrantForms(preview).choose()
    assert (assignment["object_id"], assignment["role"], assignment["scope"]) == (
        "lxc", role, scope,
    )
    assert "preset" not in assignment
    assert "Manage access" not in preview.text
    assert ("Rename" in preview.text) == (preset == "rename")
    assert "runbook:operations" not in preview.text
    assert "credential_reference:ref" not in preview.text
    assert ("service:service" in preview.text) == (scope == "subtree")
    assert "system:lxc" in preview.text
    _assert_sources(state, {})
    saved = client.post(confirm, data=assignment)
    expected = {"lxc": role}
    if scope == "subtree":
        expected["service"] = role
    _assert_sources(state, expected)
    assert client.post(confirm, data=assignment).status_code == 412

    update, data = _GrantForms(saved).choose("update")
    assert data["role"] == role and data["scope"] == scope
    preview = client.post(update, data=data | {"role": "owner", "scope": "responsibility"})
    confirm, assignment = _GrantForms(preview).choose()
    assert confirm == f"{url}/grants/{data['grant_id']}"
    assert "Owner · Full operational responsibility" in preview.text
    assert "runbook:descriptive" not in preview.text
    assert "metadata only" in preview.text
    _assert_sources(state, expected)
    saved = client.post(confirm, data=assignment)
    assert client.post(update, data=data).status_code == 412
    _assert_sources(state, {
        "lxc": Role.OWNER, "service": Role.OWNER, "operations": Role.OWNER, "ref": Role.VIEWER,
    })
    for ref, origin, label in [
        ("system:lxc", "Direct", "Owner"), ("service:service", "Inherited", "Owner"),
        ("runbook:operations", "Inherited", "Owner"),
        ("credential_reference:ref", "Inherited", "Viewer"),
    ]:
        for response in (preview, saved):
            rows = _visible_rows(response)
            assert any(all(v in row for v in (ref, origin, label)) for row in rows)

    revoke, data = _GrantForms(saved).choose("revoke")
    preview = client.post(revoke, data=data)
    confirm, assignment = _GrantForms(preview).choose()
    assert confirm == f"{url}/grants/{data['grant_id']}/revoke"
    assert "runbook:operations" in preview.text and "Assignment removed" in preview.text
    assert not {"role", "scope"}.intersection(assignment)
    assert client.post(confirm, data=assignment).status_code == 200
    _assert_sources(state, {})


@pytest.mark.parametrize("language", ["en", "de"])
def test_preview_never_includes_unmanageable_descendants_or_counts(admin, language):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        _seed(session)
        grant_id = _grant(session, state, "lxc", "access_manager").id
        _grant(session, state, "service", "viewer")
        session.get(CatalogObject, "service").label = "Unmanageable child"
    page = client.get(url, params={"lang": language})
    action, data = _GrantForms(page).choose("create")
    data.update(object_id="lxc", role="viewer", scope="subtree")
    preview = client.post(action, data=data)
    confirm, assignment = _GrantForms(preview).choose()
    assert len(_visible_rows(preview)) == 2  # header and manageable anchor only
    assert "system:lxc" in preview.text
    assert ("darüber hinausgehen" if language == "de" else "beyond this list") in preview.text
    assert "Unmanageable child" not in preview.text and "service:service" not in preview.text
    for changes, status in (
        ({"object_id": "service"}, 404),
        ({"object_id": "operations"}, 404),
        ({"role": "owner"}, 403),
        ({"scope": "responsibility"}, 422),
        ({"role": "reference_content_reader"}, 422),
        ({"preset": "unknown"}, 422),
        ({"csrf_token": "invalid"}, 403),
    ):
        response = client.post(action, data=data | changes)
        assert response.status_code == status
        assert "Unmanageable child" not in response.text and "service:service" not in response.text

    # A previous preview is not authority once the actor's access has been revoked.
    with state["session_factory"]() as session, transaction(session):
        assert revoke_object_grant(session, grant_id=grant_id)
    assert client.post(action, data=data).status_code == 404
    assert client.post(confirm, data=assignment).status_code == 404
    _assert_sources(state, {})


def test_preview_requires_admin_and_binds_existing_grant_to_account(admin):
    client, state, url = admin
    action, data = _GrantForms(client.get(url)).choose("create")
    wrong = data | {
        "operation": "revoke", "if_match": '"rev-3"', "grant_id": state["ordinary_grant_id"],
    }
    assert client.post(action, data=wrong).status_code == 404
    _login(client, state["ordinary_session"])
    data["csrf_token"] = state["ordinary_session"].csrf_token
    assert client.post(action, data=data).status_code == 403


@pytest.mark.parametrize(
    "language, legacy, hint",
    [("en", "Project creator (legacy)", "even when this independent capability is disabled"),
     ("de", "Projekt-Ersteller (Altbestand)", "auch bei deaktiviertem Einzelrecht")],
)
def test_independent_project_creation_and_legacy_role(admin, language, legacy, hint):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        target = session.get(Principal, state["target_id"])
        target.catalog_role = CatalogRole.CATALOG_VIEWER
        target.project_creator = True
    page = client.get(url, params={"lang": language})
    assert 'value="project_creator" disabled hidden' in page.text
    assert 'value="catalog_viewer" selected' in page.text
    assert 'value="1" selected' in page.text
    assert hint not in page.text
    assert any("Global: Global Catalog Reader" in row for row in _visible_rows(page))

    with state["session_factory"]() as session, transaction(session):
        target = session.get(Principal, state["target_id"])
        target.catalog_role = CatalogRole.PROJECT_CREATOR
        target.project_creator = False
    page = client.get(url)
    assert f'value="project_creator" selected>{legacy}' in page.text
    assert 'value="0" selected' in page.text and hint in page.text
    assert "Global: Global Catalog Reader" not in " ".join(_visible_rows(page))


def test_responsibility_preview_and_revocation_preserve_global_read(admin):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        _seed(session)
        _grant(session, state, "lxc", "owner")
        session.get(Principal, state["target_id"]).catalog_role = CatalogRole.CATALOG_VIEWER

    action, data = _GrantForms(client.get(url)).choose("create")
    preview = client.post(action, data=data | {
        "object_id": "lxc", "role": "owner", "scope": "responsibility",
    })
    confirm, assignment = _GrantForms(preview).choose()
    saved = client.post(confirm, data=assignment)
    revoke, data = _GrantForms(saved).choose("revoke")
    removal = client.post(revoke, data=data)
    confirm, assignment = _GrantForms(removal).choose()
    revoked = client.post(confirm, data=assignment)
    for response in (preview, saved, removal, revoked):
        assert response.status_code == 200
        assert "Global Catalog Reader" in response.text
        assert "service:service" not in response.text
        assert "runbook:operations" not in response.text
        assert "credential_reference:ref" not in response.text
    for response in (preview, removal):
        assert len(_visible_rows(response)) == 2  # header and manageable anchor only
    assert any("system:lxc" in row and "Delete" in row for row in _visible_rows(saved))
    assert any("system:lxc" in row and "Read" in row for row in _visible_rows(revoked))
    assert not any("Delete" in row for row in _visible_rows(revoked))
    with state["session_factory"]() as session:
        policy = policy_for_principal(session, state["target_id"])
        for identity in ("lxc", "service", "operations", "ref"):
            assert not policy.grants_for(identity)
            assert policy.permissions_for(identity) == permissions_for_role(Role.VIEWER)


def _set_active(admin, active):
    client, state, url = admin
    response = client.post(url, data={
        "csrf_token": state["admin_session"].csrf_token,
        "display_name": "Browser Target", "platform_role": "",
        "active": "active" if active else "inactive",
        "if_match": client.get(url).headers["etag"],
    }, follow_redirects=False)
    assert response.status_code == 303


@pytest.mark.parametrize(
    "language, viewer, warning",
    [("en", "Viewer", "This account is inactive."),
     ("de", "Betrachter", "Dieses Konto ist inaktiv.")],
)
def test_inactive_assignment_compares_stored_reach_even_on_revocation(
    admin, language, viewer, warning,
):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        _seed(session)
        _grant(session, state, "lxc", "owner", "subtree")
        create_object_grant(
            session, principal_id=state["target_id"], object_id="lxc", role="viewer",
            scope="subtree",
        )
    _set_active(admin, False)
    page = client.get(url, params={"lang": language})
    forms = _GrantForms(page)
    for operation, scope, anchor_after, child_after in [
        ("update", "subtree", viewer, viewer),
        ("update", "self", viewer, "—"),
        ("revoke", "", "—", "—"),
    ]:
        action, data = forms.choose(operation)
        preview = client.post(action, data=data | {"scope": scope})
        assert preview.status_code == 200 and warning in preview.text
        rows = _visible_rows(preview)
        for ref, after in (("system:lxc", anchor_after), ("service:service", child_after)):
            row, = [row for row in rows if ref in row]
            assert row.endswith(f"{viewer} {after}")
    _assert_sources(state, {})


def test_inactive_responsibility_preserves_metadata_only_and_visibility(admin):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        _seed(session)
        _grant(session, state, "lxc", "owner")
        _grant(session, state, "operations", "access_manager")
        _grant(session, state, "ref", "access_manager")
        create_object_grant(
            session, principal_id=state["target_id"], object_id="lxc", role="owner",
            scope="responsibility",
        )
    _set_active(admin, False)
    action, data = _GrantForms(client.get(url)).choose("revoke")
    preview = client.post(action, data=data)
    rows = _visible_rows(preview)
    assert len(rows) == 4  # header, anchor, Operations Runbook and reference metadata
    assert "service:service" not in preview.text
    for ref, role in (("system:lxc", "Owner"), ("runbook:operations", "Owner"),
                      ("credential_reference:ref", "Viewer")):
        assert any(ref in row and row.endswith(f"{role} —") for row in rows)
    confirm, assignment = _GrantForms(preview).choose()
    assert client.post(confirm, data=assignment, follow_redirects=False).status_code == 303
    assert not _GrantForms(client.get(url)).forms
    _assert_sources(state, {})


@pytest.mark.parametrize("operation", ["create", "update", "revoke"])
def test_stale_principal_confirmation_requires_new_preview(admin, operation):
    client, state, url = admin
    if operation != "create":
        with state["session_factory"]() as session, transaction(session):
            create_object_grant(
                session, principal_id=state["target_id"], object_id="ui-admin-root",
                role="viewer", scope="self",
            )
    if operation == "update":
        _set_active(admin, False)
    lang = "de" if operation == "revoke" else "en"
    page = client.get(url, params={"lang": lang})
    action, data = _GrantForms(page).choose(operation)
    if operation != "revoke":
        data.update(role="owner", scope="responsibility")
    preview = client.post(action, data=data)
    confirm, assignment = _GrantForms(preview).choose()
    _set_active(admin, operation == "update")
    stale = client.post(confirm, data=assignment, follow_redirects=False)
    assert stale.status_code == 412
    assert assignment["principal_state"] == ("inactive" if operation == "update" else "active")
    hint = "Prüfe die Zuweisung erneut" if lang == "de" else "Preview the assignment again"
    assert hint in stale.text
    with state["session_factory"]() as session:
        root = session.get(CatalogObject, "ui-admin-root")
        assert assignment["if_match"] == f'"rev-{root.revision}"'
        if operation != "create":
            grant = session.get(ObjectGrant, int(data["grant_id"]))
            assert (grant.role, grant.scope) == ("viewer", "self")
    if operation == "update":
        fresh = client.post(action, data=data)
        assert "This account is inactive." not in fresh.text
        confirm, assignment = _GrantForms(fresh).choose()
        incomplete = assignment.copy()
        del incomplete["principal_state"]
        assert client.post(confirm, data=incomplete).status_code == 412
        assert client.post(confirm, data=assignment, follow_redirects=False).status_code == 303
        with state["session_factory"]() as session:
            grant = session.get(ObjectGrant, int(data["grant_id"]))
            assert (grant.role, grant.scope) == ("owner", "responsibility")


@pytest.mark.parametrize("initially_active", [False, True])
def test_confirmation_compares_refreshed_locked_target(admin, monkeypatch, initially_active):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        grant_id = create_object_grant(
            session, principal_id=state["target_id"], object_id="ui-admin-root",
            role="viewer", scope="self",
        ).id
    if not initially_active:
        _set_active(admin, False)
    action, data = _GrantForms(client.get(url)).choose("update")
    preview = client.post(action, data=data | {"role": "owner", "scope": "responsibility"})
    confirm, assignment = _GrantForms(preview).choose()

    def toggle_before_lock(session, **kwargs):
        # Keep a stale identity-map entry while a second transaction commits.
        target = session.get(Principal, state["target_id"])
        assert target.active is initially_active
        with state["session_factory"]() as other, transaction(other):
            row = other.get(Principal, target.id)
            row.active = not initially_active
            # Also exercise a status-only change without a revision bump.
            if row.active:
                row.revision += 1
        return lock_grant_command_state(session, **kwargs)

    monkeypatch.setattr(
        "blockwart.services.grant_management.lock_grant_command_state", toggle_before_lock,
    )
    assert client.post(confirm, data=assignment, follow_redirects=False).status_code == 412
    with state["session_factory"]() as session:
        assert session.get(Principal, state["target_id"]).active is not initially_active
        assert session.get(ObjectGrant, grant_id).role == Role.VIEWER


def test_malformed_stored_assignment_still_has_no_reach_and_can_be_removed(admin):
    client, state, url = admin
    with state["session_factory"]() as session, transaction(session):
        # A legacy content role on a host is not an authority.
        session.add(ObjectGrant(
            principal_id=state["target_id"], object_id="ui-admin-root",
            role="reference_content_reader", scope="self",
        ))
    action, data = _GrantForms(client.get(url)).choose("revoke")
    preview = client.post(action, data=data)
    confirm, assignment = _GrantForms(preview).choose()
    assert _visible_rows(preview)[1].endswith("— —")
    assert client.post(confirm, data=assignment, follow_redirects=False).status_code == 303
    with state["session_factory"]() as session:
        assert session.get(ObjectGrant, int(data["grant_id"])) is None
