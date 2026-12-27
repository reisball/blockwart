"""Graph baseline (#426): shared catalog revisions and instance-bound project records."""

# ruff: noqa: F811 -- imported pytest fixtures are injected by name.
import json

from catalog_root_support import root_client, root_state  # noqa: F401
from sqlalchemy import select
from test_project_management import act, make, read
from test_project_records import (  # noqa: F401
    _auth,
    _etag,
    _save,
    alembic_session_factory,
    migrated_pg_engine,
    pg_database_name,
    project,
)

from blockwart.models import AuditEvent, CatalogObject, ProjectRecord


def test_catalog_and_workspace_writes_share_one_revision(project, root_client, root_state):
    client, state = root_client, root_state
    auth = _auth(state["owner_token"])
    with state["session_factory"]() as session:
        base = session.get(CatalogObject, project).revision

    initial = _etag(client, state)
    data = {"kind": "item", "title": "Plan", "related_objects": ["host:existing-object"]}
    saved = _save(client, state, data, etag=initial, key="graph-create-task")
    assert saved.status_code == 201, saved.text
    task = saved.json()["record"]
    after_save = saved.json()["etag"]
    assert after_save != initial and after_save == _etag(client, state)

    def rename(etag, label):
        return client.post(
            f"/api/v1/objects/{project}/rename",
            headers={**auth, "If-Match": etag},
            json={"new_label": label},
        )

    assert rename(initial, "Stale").status_code == 412
    renamed = rename(after_save, "Rollout")
    assert renamed.status_code == 200, renamed.text
    current = renamed.json()["etag"]
    assert current != after_save and current == _etag(client, state)
    stale = _save(client, state, {**data, "title": "Lost"}, record_id=task["id"], etag=after_save)
    assert stale.status_code == 412
    replay = _save(client, state, data, etag=initial, key="graph-create-task")
    assert replay.status_code == 200 and replay.json()["replayed"]
    assert replay.json()["record"]["id"] == task["id"]
    assert _etag(client, state) == current
    assert read(client, state, task) == task

    with state["session_factory"]() as session:
        row = session.get(CatalogObject, project)
        assert (row.revision, row.label) == (base + 2, "Rollout")
        events = session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.object_id == project,
                AuditEvent.action.in_(("project_record_save", "object_renamed")),
            )
            .order_by(AuditEvent.id)
        ).all()
        assert [event.action for event in events] == ["project_record_save", "object_renamed"]
        save, rename_event = [json.loads(event.details_json) for event in events]
        assert save["record_id"] == task["id"]
        assert rename_event["object_ref"] == f"project:{project}"
        assert [(d["old_revision"], d["new_revision"]) for d in (save, rename_event)] == [
            (base, base + 1),
            (base + 1, base + 2),
        ]

    # A catalog rename does not invalidate the independent record ETag.
    changed = act(client, state, task, changes={"title": "Deploy"})
    assert changed.status_code == 200, changed.text
    assert act(client, state, task, changes={"title": "Lost"}).status_code == 412
    latest = read(client, state, task)
    assert latest["version"] == 2 and latest["data"]["title"] == "Deploy"
    assert latest["data"]["related_objects"] == data["related_objects"]


def test_reused_project_id_does_not_rebind_task_history(project, root_client, root_state):
    client, state = root_client, root_state
    token = state["owner_token"]
    old = make(client, state, "Former task", related_objects=["host:existing-object"])
    with state["session_factory"]() as session:
        old_instance = session.get(CatalogObject, project).instance_id
    deleted = client.delete(
        f"/api/v1/objects/{project}", headers={**_auth(token), "If-Match": _etag(client, state)}
    )
    assert deleted.status_code == 200, deleted.text
    recreated = client.post(
        "/api/v1/roots",
        headers=_auth(token, key="graph-recreate-project"),
        json={
            "id": project,
            "kind": "project",
            "label": "Replacement",
            "data": {
                "schema_version": 1,
                "category": "implementation",
                "project_status": "planned",
            },
        },
    )
    assert recreated.status_code == 201, recreated.text
    new = make(client, state, "Replacement task")
    assert new["id"] != old["id"]
    with state["session_factory"]() as session:
        new_instance = session.get(CatalogObject, project).instance_id
        assert new_instance != old_instance
        assert session.get(ProjectRecord, old["id"]).project_instance_id == old_instance
        assert session.get(ProjectRecord, new["id"]).project_instance_id == new_instance

    workspace = f"/api/v1/projects/{project}/workspace"
    for endpoint in ("record", "history"):
        response = client.get(f"{workspace}/{endpoint}/{old['id']}", headers=_auth(token))
        assert response.status_code == 404
    items = client.get(f"{workspace}/item", headers=_auth(token)).json()["items"]
    assert [item["id"] for item in items] == [new["id"]]
    assert items[0]["data"]["related_objects"] == []
