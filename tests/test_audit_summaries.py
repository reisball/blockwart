"""English audit summaries are also the compact activity descriptions."""

from typing import get_args

from catalog_root_support import _asset, root_client, root_state  # noqa: F401
from test_project_records import _save
from test_project_workspace import _auth, _create_project

from blockwart.db.session import transaction
from blockwart.domain.activity import (
    COMMENT_CREATE_AUDIT_ACTIONS,
    OBJECT_REVISION_AUDIT_ACTIONS,
    RELATIONSHIP_MUTATION_AUDIT_ACTIONS,
)
from blockwart.models import CatalogObject
from blockwart.services.audit import render_audit_summary_english
from blockwart.services.catalog import upsert_object
from blockwart.services.credential_safe import SafeAction
from blockwart.services.runbook_migration import (
    apply_runbook_migration_plan,
    build_runbook_migration_plan,
    runbook_data_sha256,
)


def test_all_emitted_actions_have_a_safe_summary():
    # Include the technical writers outside the classified activity actions,
    # including imports with no object anchor and per-operation safe events.
    actions = (
        OBJECT_REVISION_AUDIT_ACTIONS
        | RELATIONSHIP_MUTATION_AUDIT_ACTIONS
        | COMMENT_CREATE_AUDIT_ACTIONS
        | {
            "create_root",
            "create_attached_device",
            "object_renamed",
            "create_service_credential_reference",
            "credential_reference_link",
            "grant_create",
            "grant_update",
            "grant_revoke",
            "owner_adopt",
            "legacy_owner_adoption",
            "seed_relationship_create",
            "seed_skip_manual_override",
            "placement_assign",
            "placement_state_normalize",
            "interface_normalize",
            "decision_normalize",
            "project_normalize",
            "runbook_normalize",
            "project_credential_reference_create",
            "project_record_save",
            "project_research_link",
            "markdown_relationship_delete",
            "knowledge_apply",
            "knowledge_rollback",
        }
        | {
            f"credential_safe_{operation}"
            for operation in get_args(SafeAction.model_fields["action"].annotation)
        }
    )
    private = "private-payload"
    details = {
        "object_ref": "host:sample",
        "parent_ref": "host:parent",
        "metadata": {"note": private},
        "before": {"data": private},
        "after": {"data": private},
        "record_id": private,
        "plan_digest": private,
        "operation_id": private,
        "body": private,
        "state": private,
    }
    fallback = render_audit_summary_english("unrecognized", details, legacy_summary=private)
    assert fallback == "Recorded audit event"
    summaries = {
        action: render_audit_summary_english(action, details, legacy_summary=private)
        for action in actions
    }
    assert not {
        action: summary
        for action, summary in summaries.items()
        if not summary or summary in {action, fallback} or private in summary
    }
    assert (
        render_audit_summary_english(
            "unknown", {"event": "legacy", "body": private}, legacy_summary="Old entry"
        )
        == "Old entry"
    )


def test_unknown_detail_action_uses_the_stored_name_not_the_payload():
    from blockwart.ui.object_detail import _localized_audit_lines

    details = {"event": "unrecognized_payload", "body": "private-payload"}
    event = {
        "action": "future_action",
        "details": details,
        "summary": render_audit_summary_english(
            "future_action", details, legacy_summary="unstructured text",
        ),
    }
    assert _localized_audit_lines(event, str) == ["future_action"]


def _assert_summaries(client, headers, object_id, expected):
    audit = client.get(f"/api/v1/objects/{object_id}/audit-events", headers=headers)
    feed = client.get("/api/v1/activity", params={"object_id": object_id}, headers=headers)
    assert audit.status_code == feed.status_code == 200
    activity = {row["event_id"]: row["summary"] for row in feed.json()["items"]}
    rows = [row for row in audit.json()["items"] if row["action"] in expected]
    assert {row["action"]: row["summary"] for row in rows} == expected
    for row in rows:
        assert activity[f"audit:{row['id']:020d}"] == row["summary"]


def test_project_create_and_save_summaries(root_client, root_state):  # noqa: F811
    token = root_state["owner_token"]
    _create_project(root_client, token, "work")
    result = _save(root_client, root_state, {"kind": "item", "title": "Private record title"})
    assert result.status_code == 201, result.text
    _assert_summaries(
        root_client,
        _auth(token),
        "work",
        {
            "create_root": "Created project:work as a disconnected catalog root",
            "project_record_save": "Saved project record",
        },
    )


def test_relationship_summaries_exclude_metadata(root_client, root_state):  # noqa: F811
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(
            session,
            _asset(
                "switch",
                kind="network",
                data={"schema_version": 1, "network": {"category": "switch"}},
            ),
        )
    headers = _auth(root_state["owner_token"])
    path = "/api/v1/objects/existing-object"
    etag = root_client.get(path, headers=headers).headers["etag"]
    edge = {
        "from_ref": "host:existing-object",
        "relation_type": "attached_to",
        "to_ref": "network:switch",
    }
    for method, note in (("POST", "First note"), ("POST", "Revised note"), ("DELETE", None)):
        response = root_client.request(
            method,
            path + "/relationships",
            headers={**headers, "If-Match": etag},
            json={**edge, "metadata": {"note": note}} if note else edge,
        )
        assert response.status_code == 200, response.text
        etag = response.headers["etag"]
    triplet = "host:existing-object attached_to network:switch"
    _assert_summaries(
        root_client,
        headers,
        "existing-object",
        {
            "relationship_create": f"Created relationship {triplet}",
            "relationship_metadata_replace": f"Updated relationship metadata for {triplet}",
            "relationship_delete": f"Removed relationship {triplet}",
        },
    )


def test_runbook_normalization_summary(root_client, root_state):  # noqa: F811
    with root_state["session_factory"]() as session:
        with transaction(session):
            session.add(
                CatalogObject(
                    id="guide",
                    kind="runbook",
                    label="Guide",
                    status="active",
                    data_json='{"schema_version": 1}',
                )
            )
        plan = build_runbook_migration_plan(
            session,
            {
                "guide": {
                    "expected_data_sha256": runbook_data_sha256({"schema_version": 1}),
                    "data_patch": {"runbook_status": "draft", "approval_required": False},
                }
            },
        )
        with transaction(session):
            assert apply_runbook_migration_plan(session, plan) == 1
    _assert_summaries(
        root_client,
        _auth(root_state["owner_token"]),
        "guide",
        {
            "runbook_normalize": "Normalized Runbook contract for runbook:guide",
        },
    )
