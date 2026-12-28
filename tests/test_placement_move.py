"""Two-phase recorded placement changes on a synthetic, migrated catalog."""

# ruff: noqa: F811
import json
import re

import pytest
from catalog_root_support import _asset, _login, root_client, root_state  # noqa: F401
from sqlalchemy import event, select, text
from test_relationship_ui import _actor, _forms

from blockwart.domain.auth import GrantScope, Permission, Role
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Principal, Relationship
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.commands import WriteContext, preview_placement_move
from blockwart.services.identity import create_service_account, principal_context
from blockwart.services.policy import policy_for_principal
from blockwart.ui import routes

PATH = "/objects/vm/relationships/move"


@pytest.fixture
def placed(root_client, root_state):
    with root_state["session_factory"]() as session, session.begin():
        for key, kind in (
            ("old", "host"), ("new", "host"), ("vm", "system"),
            ("child", "service"), ("guide", "runbook"),
        ):
            upsert_object(session, _asset(key, kind=kind, data=minimal_object_data(kind)))
        for source, relation, target in (
            ("host:old", "hosts", "system:vm"),
            ("system:vm", "hosts", "service:child"),
            ("runbook:guide", "operations_runbook_for", "service:child"),
            ("service:child", "uses", "host:existing-object"),
        ):
            create_relationship(session, from_ref=source, relation_type=relation, to_ref=target)
        for key in ("old", "new"):
            principal = create_service_account(session, login=key + ".team", display_name=key)
            root_state[key] = principal.id
            create_object_grant(
                session, principal_id=principal.id, object_id=key, role=Role.OWNER,
                scope=GrantScope.RESPONSIBILITY,
            )
    _login(root_client, root_state["owner_session"])
    return root_client


def _snapshot(state):
    with state["session_factory"]() as session:
        return (
            dict(session.execute(select(CatalogObject.id, CatalogObject.revision)).all()),
            set(session.execute(select(
                Relationship.from_ref, Relationship.relation_type, Relationship.to_ref,
                Relationship.metadata_json,
            ))),
            list(session.scalars(select(AuditEvent.id).order_by(AuditEvent.id))),
            list(session.scalars(select(ObjectGrant.id).order_by(ObjectGrant.id))),
        )


def _preview(client, *, lang="en"):
    page = client.get("/objects/vm?view=topology&lang=" + lang)
    [(action, data, form)] = _forms(page, PATH + "/preview")
    assert 'value="host:new"' in form and 'value="host:old"' not in form
    assert 'value="service:child"' not in form
    return client.post(action, data=data | {"parent_ref": "host:new"})


def _confirm(client):
    [(action, data, _)] = _forms(_preview(client), PATH)
    return action, data


def _check_reach(state, receiving, losing):
    with state["session_factory"]() as session:
        gained = policy_for_principal(session, state[receiving])
        lost = policy_for_principal(session, state[losing])
        for key in ("vm", "child", "guide"):
            assert gained.can(Permission.MANAGE_ACCESS, key)
            assert not lost.can(Permission.DISCOVER, key)


def test_preview_then_atomic_move(placed, root_state):
    before, edges, audits, grants = _snapshot(root_state)
    _check_reach(root_state, "old", "new")
    for lang, words in (("en", "Inherited grants"), ("de", "Geerbte Zuweisungen")):
        preview = _preview(placed, lang=lang)
        [(action, data, form)] = _forms(preview, PATH)
        assert words in preview.text and "view=topology" in action
        assert preview.text.count("1 × Owner") == 2
        assert "host:old" in preview.text and "host:new" in preview.text
        assert "system:vm" in preview.text and "preview_digest" in data
        assert "old.team" not in preview.text and "new.team" not in preview.text
        assert placed.get(re.search('href="(/objects/vm[^"]+)"', form)[1]).status_code == 200
        assert _snapshot(root_state) == (before, edges, audits, grants)
    moved = placed.post(action, data=data, follow_redirects=False)
    assert moved.status_code == 303
    assert "/objects/vm?" in moved.headers["location"]
    assert "view=topology" in moved.headers["location"]
    after, current, events, remaining = _snapshot(root_state)
    assert after == before | {key: before[key] + 1 for key in ("vm", "old", "new")}
    assert current == (
        edges - {("host:old", "hosts", "system:vm", "{}")}
    ) | {("host:new", "hosts", "system:vm", "{}")}
    assert grants == remaining and events[:-1] == audits
    assert placed.post(action, data=data).status_code == 412
    _check_reach(root_state, "new", "old")
    with root_state["session_factory"]() as session:
        event = session.get(AuditEvent, events[-1])
        details = json.loads(event.details_json)
        assert event.action == "placement_move" and event.object_id == "vm"
        assert event.actor == root_state["human_owner_id"]
        assert details["before"]["from_ref"] == "host:old"
        assert details["after"]["from_ref"] == "host:new"
        assert details["affected_revisions"] == {key: after[key] for key in ("old", "new")}
        assert details["request_id"] and details["channel"] == "ui"


def test_reject_incompatible_self_descendant_and_stale_or_altered_forms(placed, root_state):
    [(preview, fields, _)] = _forms(placed.get("/objects/vm"), PATH + "/preview")
    before = _snapshot(root_state)
    for proposal in ("host:old", "system:vm", "service:child", "runbook:guide"):
        result = placed.post(preview, data=fields | {"parent_ref": proposal})
        assert result.status_code == 409
    payload = fields | {"parent_ref": "host:new"}
    assert placed.post(preview, data=payload | {"csrf_token": "bad"}).status_code == 403
    assert placed.post(preview, data=payload | {"if_match": ""}).status_code == 428
    assert placed.post(preview, data=payload | {"if_match": "*"}).status_code == 412
    # Give the alternate target equivalent Owner coverage so a substituted
    # destination is otherwise valid and only the preview binding rejects it.
    assert _snapshot(root_state) == before
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session, object_id="existing-object", principal_id=root_state["scoped_id"],
            role=Role.OWNER, scope=GrantScope.RESPONSIBILITY,
        )
    before = _snapshot(root_state)
    action, data = _confirm(placed)
    assert placed.post(action, data=data | {"csrf_token": "bad"}).status_code == 403
    assert placed.post(action, data=payload).status_code == 422
    for tampered in (
        {"preview_digest": "wrong"}, {"if_match": '"rev-999"'},
        {"parent_ref": "host:existing-object"},
    ):
        assert placed.post(action, data=data | tampered).status_code == 412
    assert _snapshot(root_state) == before
    for key in ("old", "new", "vm"):
        action, data = _confirm(placed)
        with root_state["session_factory"]() as session, session.begin():
            session.get(CatalogObject, key).label = "Revised " + key
        current = _snapshot(root_state)
        assert placed.post(action, data=data).status_code == 412
        assert _snapshot(root_state) == current


def test_reject_loss_of_last_runbook_owner_even_for_catalog_owner(placed, root_state):
    with root_state["session_factory"]() as session, session.begin():
        # Destination covers the VM and its services, but not the linked runbook.
        session.scalar(select(ObjectGrant).filter_by(object_id="new")).scope = GrantScope.SUBTREE
    before = _snapshot(root_state)
    response = _preview(placed)
    assert response.status_code == 409
    assert "guide" not in response.text
    assert _snapshot(root_state) == before


def test_change_to_inheritance_beyond_endpoint_revisions_invalidates_preview(placed, root_state):
    action, data = _confirm(placed)
    original = _snapshot(root_state)
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session, object_id="child", principal_id=root_state["scoped_id"],
            role=Role.VIEWER, scope=GrantScope.SELF,
        )
    before = _snapshot(root_state)
    for key in ("old", "new", "vm"):
        assert original[0][key] == before[0][key]
    assert placed.post(action, data=data).status_code == 412
    assert _snapshot(root_state) == before


def test_transaction_rolls_back_after_deletion_before_replacement(placed, root_state):
    action, data = _confirm(placed)
    before = _snapshot(root_state)

    reached_gap = []

    def fail_insert(mapper, connection, target):
        assert target.from_ref == "host:new"
        assert not connection.scalar(select(Relationship.id).filter_by(
            relation_type="hosts", to_ref="system:vm",
        ))
        reached_gap.append(target.to_ref)
        raise RuntimeError("simulated failure between placement edges")

    event.listen(Relationship, "before_insert", fail_insert)
    try:
        response = placed.post(action, data=data)
        # Request middleware conceals internal exceptions behind a generic 500.
        assert reached_gap == ["system:vm"]
        assert response.status_code == 500 and "simulated failure" not in response.text
    finally:
        event.remove(Relationship, "before_insert", fail_insert)
    assert _snapshot(root_state) == before
    _check_reach(root_state, "old", "new")


def test_scoped_owner_preview_and_history_hide_unmanaged_or_unreadable_data(placed, root_state):
    actor = _actor(root_state, {"vm": Role.OWNER, "old": Role.EDITOR, "new": Role.CREATOR})
    _login(placed, actor)
    preview = _preview(placed)
    [(action, data, _)] = _forms(preview, PATH)
    assert preview.text.count("No visible changes") == 2
    for hidden in ("service:child", "runbook:guide", "old.team", "new.team", "× Owner"):
        assert hidden not in preview.text
    moved = placed.post(action, data=data)
    assert moved.status_code == 200 and "The recorded placement was changed." in moved.text
    assert "Changed the recorded placement of system:vm from host:old to host:new" in moved.text
    assert "service:child" not in moved.text
    with root_state["session_factory"]() as session, session.begin():
        grant = session.scalar(select(ObjectGrant).filter_by(role=Role.EDITOR, object_id="old"))
        revoke_object_grant(session, grant_id=grant.id)
    page = placed.get("/objects/vm")
    assert page.status_code == 200
    assert "host:old" not in page.text and "Changed the recorded placement" not in page.text


def test_revocation_after_authentication_is_rechecked_under_lock(placed, root_state, monkeypatch):
    actor = _actor(root_state, {"vm": Role.OWNER, "old": Role.EDITOR, "new": Role.CREATOR})
    _login(placed, actor)
    action, data = _confirm(placed)
    original = routes.move_placement
    revoked = []

    def interleaved(session, context, **kwargs):
        assert context.policy.can(Permission.CREATE_CHILD, "new")
        with root_state["session_factory"]() as other, other.begin():
            grant = other.scalar(select(ObjectGrant).filter_by(
                role=Role.CREATOR, object_id="new",
            ))
            revoke_object_grant(other, grant_id=grant.id)
        revoked.append(_snapshot(root_state))
        return original(session, context, **kwargs)

    monkeypatch.setattr(routes, "move_placement", interleaved)
    result = placed.post(action, data=data)
    assert result.status_code == 404 and "host:new" not in result.text
    assert revoked == [_snapshot(root_state)]
    _check_reach(root_state, "old", "new")


@pytest.mark.parametrize(("roles", "status"), [
    ({"vm": Role.OWNER, "new": Role.CREATOR}, 404),
    ({"vm": Role.OWNER, "old": Role.EDITOR}, 404),
    ({"vm": Role.OWNER, "old": Role.VIEWER, "new": Role.CREATOR}, 403),
    ({"vm": Role.OWNER, "old": Role.EDITOR, "new": Role.EDITOR}, 403),
    ({"vm": Role.EDITOR, "old": Role.EDITOR, "new": Role.CREATOR}, 403),
    ({"vm": Role.VIEWER, "old": Role.EDITOR, "new": Role.CREATOR}, 403),
])
def test_both_placement_permissions_required_on_old_graph(placed, root_state, roles, status):
    action, data = _confirm(placed)
    actor = _actor(root_state, roles)
    _login(placed, actor)
    page = placed.get("/objects/vm")
    assert not list(_forms(page, PATH + "/preview"))
    before = _snapshot(root_state)
    if "old" not in roles:
        assert "host:old" not in page.text
    if "new" not in roles:
        assert "host:new" not in page.text
    data.update(csrf_token=actor.csrf_token, if_match=page.headers["etag"])
    for url in (PATH + "/preview", action):
        result = placed.post(url, data=data)
        assert result.status_code == status
        assert "host:old" not in result.text and "host:new" not in result.text
    assert _snapshot(root_state) == before


def test_database_read_only_preview(placed, root_state):
    with root_state["session_factory"]() as session, session.begin():
        session.execute(text("SET TRANSACTION READ ONLY"))
        principal = session.get(Principal, root_state["human_owner_id"])
        context = WriteContext(
            principal=principal_context(principal), channel="ui",
            policy=policy_for_principal(session, principal.id),
        )
        preview = preview_placement_move(
            session, context, object_id="vm", parent_ref="host:new",
            expected_revision=session.get(CatalogObject, "vm").revision,
        )
        assert preview.removed == preview.added == {("owner", "responsibility"): 1}
        assert not session.new and not session.dirty and not session.deleted


def test_service_move_keeps_shared_ancestor_out_of_delta(placed, root_state):
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session, object_id="vm", principal_id=root_state["scoped_id"],
            role=Role.VIEWER, scope=GrantScope.SUBTREE,
        )
    path = "/objects/child/relationships/move"
    [(start, fields, _)] = _forms(placed.get("/objects/child?lang=en"), path + "/preview")
    preview = placed.post(start, data=fields | {"parent_ref": "host:old"})
    [(action, data, _)] = _forms(preview, path)
    assert "1 × Viewer" in preview.text and "× Owner" not in preview.text
    assert placed.post(action, data=data, follow_redirects=False).status_code == 303
    with root_state["session_factory"]() as session:
        assert not policy_for_principal(session, root_state["scoped_id"]).can(
            Permission.READ, "child",
        )
    _check_reach(root_state, "old", "new")


def test_inherited_owner_losing_child_access_returns_to_readable_parent(placed, root_state):
    actor = _actor(root_state, {"new": Role.CREATOR})
    with root_state["session_factory"]() as session, session.begin():
        creator = session.scalar(select(ObjectGrant).filter_by(object_id="new", role=Role.CREATOR))
        create_object_grant(
            session, object_id="old", principal_id=creator.principal_id,
            role=Role.OWNER, scope=GrantScope.SUBTREE,
        )
    _login(placed, actor)
    action, data = _confirm(placed)
    moved = placed.post(action, data=data, follow_redirects=False)
    assert moved.status_code == 303 and moved.headers["location"].startswith("/objects/old?")
    assert placed.get("/objects/vm").status_code == 404
    assert placed.get("/objects/child").status_code == 404
    assert "system:vm" not in placed.get(moved.headers["location"]).text
