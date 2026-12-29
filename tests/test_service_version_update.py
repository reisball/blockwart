"""Issue #750: version-only reads/commands over the real v1 and MCP boundary."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from blockwart.api.deps import get_session
from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.monitoring import MonitoringObservation
from blockwart.domain.update_preview import PREVIEW_DIFF_VALUE_MAX_LENGTH
from blockwart.main import create_app
from blockwart.mcp.server import (
    TOOL_DEFINITIONS,
    ToolInputError,
    call_tool,
    describe_schema_payload,
)
from blockwart.models import (
    AuditEvent,
    CatalogObject,
    ObjectGrant,
    Relationship,
    SecurityEvent,
    ServiceObservation,
    ServiceReleaseObservation,
    ServiceToken,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_service_account, issue_service_token
from blockwart.services.monitoring import MonitoringSettings, record_service_observation

BASE = "/api/v1/objects/"
PATH = "/data/service_information/running_version"
TOOL = "blockwart.service_version"
VERSION = {"running_version": "v2.0.0"}
HISTORY = "unrelated deployment history " * 2000


def _service(object_id: str) -> CatalogObjectIn:
    return CatalogObjectIn(
        id=object_id,
        kind="service",
        label="Example API",
        summary="Other metadata",
        lifecycle="active",
        health="degraded",
        provenance={
            "source_type": "import",
            "source_ref": "fixture",
            "verified_at": "2026-01-01T00:00:00Z",
        },
        data={
            "schema_version": 1,
            "custom": {"deployment_history": HISTORY if object_id == "large" else ""},
            "service_information": {"running_version": "v1.0.0", "custom": [False, 0, []]},
            "endpoints": [
                {
                    "id": "web", "type": "Web", "url": "https://web.example.test",
                    "health_url": "https://web.example.test/health",
                },
                {"id": "api", "type": "REST API", "url": "https://api.example.test"},
            ],
            "access_methods": [{
                "type": "admin_api",
                "endpoint_id": "api",
                "credential_references": ["credential_reference:private"],
            }],
            "monitoring": {"enabled": True},
            "release_monitoring": {
                "enabled": True,
                "provider": "github_releases",
                "github": {"owner": "example-org", "repo": "example-service"},
            },
        },
    )


@pytest.fixture
def client(alembic_session_factory):
    with alembic_session_factory.begin() as session:
        principal = create_service_account(
            session, login="version.editor", display_name="Version editor",
        )
        upsert_object(session, CatalogObjectIn(
            id="private", kind="credential_reference", label="Private",
            data={"schema_version": 1, "provider": "infisical", "reference": {"path": "/hidden"}},
        ))
        for object_id, kind, role in (
            ("host", "host", Role.EDITOR),
            ("viewer", "service", Role.VIEWER),
            ("discover", "service", Role.DISCOVERER),
            ("hidden", "service", None),
            ("empty", "service", Role.EDITOR),
            ("small", "service", Role.EDITOR),
            ("large", "service", Role.EDITOR),
        ):
            upsert_object(
                session,
                _service(object_id) if object_id in {"large", "small"} else CatalogObjectIn(
                    id=object_id, kind=kind, label=object_id, data={"schema_version": 1},
                ),
            )
            if role:
                create_object_grant(
                    session, principal_id=principal.id, object_id=object_id, role=role,
                    scope=GrantScope.SELF,
                )
        for object_id in ("small", "large"):
            create_relationship(
                session, from_ref="host:host", relation_type="hosts", to_ref=f"service:{object_id}",
            )
            row = session.get(CatalogObject, object_id)
            now = datetime.now(UTC)
            assert record_service_observation(
                session, object_id=row.id, object_instance_id=row.instance_id,
                observation=MonitoringObservation(
                    provider="builtin_http", state="healthy", checked_at=now, http_status=204,
                ),
                now=now, settings=MonitoringSettings(poller_enabled=True, jitter_seconds=0),
            ) is not None
        token = issue_service_token(session, principal_id=principal.id, name="version-test")
    app = create_app()

    def sessions():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    with TestClient(app, headers={"Authorization": f"Bearer {token.value}"}) as client:
        yield client


def _snapshot(factory):
    with factory() as session:
        return {
            model: session.execute(select(model.__table__).order_by(model.id)).all()
            for model in (
                CatalogObject, ObjectGrant, Relationship, ServiceObservation,
                ServiceReleaseObservation, AuditEvent,
            )
        }


def test_preview_matches_full_and_traffic_is_independent_of_history(
    client, alembic_session_factory,
):
    sizes = {}
    for object_id in ("small", "large"):
        root = BASE + object_id
        path = root + "/service-version"
        before = _snapshot(alembic_session_factory)
        read = client.get(path)
        assert read.status_code == 200, read.text
        current = read.json()
        assert current["running_version"] == {"state": "value", "type": "string", "text": "v1.0.0"}
        assert current["object_id"] == object_id and current["can_write"]
        tag = current["etag"]
        assert read.headers["etag"] == tag
        headers = {"If-Match": tag}
        full_read = client.get(root)
        assert full_read.headers["etag"] == tag
        full = _service(object_id).model_dump()
        full["data"]["service_information"].update(VERSION)
        reference = client.post(root + "/update-preview", headers=headers, json=full)
        preview = client.post(path + "-preview", headers=headers, json=VERSION)
        assert preview.status_code == reference.status_code == 200, preview.text
        assert preview.content == reference.content
        assert preview.headers["etag"] == tag
        assert {entry["path"] for entry in preview.json()["diff"]} == {
            PATH, "/provenance/manual_override", "/provenance/verified_at",
        }
        assert _snapshot(alembic_session_factory) == before

        write = client.post(path, headers=headers, json=VERSION)
        assert write.status_code == 200, write.text
        result = write.json()
        assert result.pop("changed")
        assert result["revision"] == current["revision"] + 1
        assert write.headers["etag"] == result["etag"] == preview.json()["expected_result_etag"]
        assert result["running_version"]["text"] == VERSION["running_version"]
        assert client.get(path).json() == result
        for response in (read, preview, write):
            for marker in ("deployment_history", "credential_reference", "hidden", "example.test"):
                assert marker not in response.text
        sizes[object_id] = (
            len(full_read.content), len(reference.request.content), len(read.content),
            len(preview.request.content), len(preview.content), len(write.request.content),
            len(write.content),
        )
        with alembic_session_factory() as session:
            row = session.get(CatalogObject, object_id)
            assert row.health == "degraded"
            assert json.loads(row.data_json) == full["data"]
            assert json.loads(row.provenance_json) == {
                **full["provenance"], "verified_at": None, "manual_override": True,
            }
            event = session.scalars(select(AuditEvent).where(
                AuditEvent.object_id == object_id, AuditEvent.action == "update",
            )).one()
            details = json.loads(event.details_json)
            assert details["old_revision"] == current["revision"]
            assert details["new_revision"] == result["revision"]
            assert details["channel"] == "api"
        after = _snapshot(alembic_session_factory)
        for model in (ObjectGrant, Relationship, ServiceObservation, ServiceReleaseObservation):
            assert after[model] == before[model]
        assert [r for r in after[CatalogObject] if r.id != object_id] == [
            r for r in before[CatalogObject] if r.id != object_id
        ]

        headers = {"If-Match": result["etag"]}
        noop = client.post(path + "-preview", headers=headers, json=VERSION).json()
        assert not noop["changed"] and noop["diff"] == []
        assert client.post(path, headers=headers, json=VERSION).json() == {
            **result, "changed": False,
        }
        assert _snapshot(alembic_session_factory) == after
    assert sizes["large"][2:] == sizes["small"][2:]
    assert max(sizes["large"][2:]) < 2048
    for i in (0, 1):
        assert sizes["large"][i] - sizes["small"][i] == len(HISTORY)


@pytest.mark.parametrize(
    ("object_id", "header", "same_value"),
    [
        ("empty", {"source_type": "unknown", "manual_override": False}, None),
        ("large", {"source_type": "import", "source_ref": "fixture", "manual_override": False},
         "v1.0.0"),
    ],
)
def test_migration_provenance_preserves_noop_and_allows_version_change(
    client, alembic_session_factory, object_id, header, same_value,
):
    # Migration 0006 did not persist the optional null provenance fields.
    with alembic_session_factory.begin() as session:
        row = session.get(CatalogObject, object_id)
        row.provenance_json = json.dumps(header, sort_keys=True, separators=(",", ":"))
        original = json.loads(row.data_json)

    path = BASE + object_id + "/service-version"
    before = _snapshot(alembic_session_factory)
    current = client.get(path).json()
    headers = {"If-Match": current["etag"]}
    noop = {"running_version": same_value}
    preview = client.post(path + "-preview", headers=headers, json=noop)
    assert preview.status_code == 200, preview.text
    assert not preview.json()["changed"] and preview.json()["diff"] == []
    assert preview.json()["expected_result_etag"] == current["etag"]
    assert client.post(path, headers=headers, json=noop).json() == {**current, "changed": False}
    assert _snapshot(alembic_session_factory) == before

    preview = client.post(path + "-preview", headers=headers, json=VERSION)
    assert preview.status_code == 200, preview.text
    assert preview.json()["changed"]
    assert {PATH, "/provenance/manual_override"} <= {d["path"] for d in preview.json()["diff"]}
    assert _snapshot(alembic_session_factory) == before
    result = client.post(path, headers=headers, json=VERSION).json()
    assert result.pop("changed")
    assert result["revision"] == current["revision"] + 1
    assert result["etag"] == preview.json()["expected_result_etag"]
    assert client.get(path).json() == result
    with alembic_session_factory() as session:
        row = session.get(CatalogObject, object_id)
        original.setdefault("service_information", {}).update(VERSION)
        assert json.loads(row.data_json) == original
        provenance = json.loads(row.provenance_json)
        assert {k: v for k, v in provenance.items() if v is not None} == {
            **header, "manual_override": True,
        }
        session.scalars(select(AuditEvent).where(
            AuditEvent.object_id == object_id, AuditEvent.action == "update",
        )).one()


def test_version_update_does_not_discard_unrecognized_provenance(client, alembic_session_factory):
    with alembic_session_factory.begin() as session:
        row = session.get(CatalogObject, "empty")
        row.provenance_json = json.dumps({"source_type": "unknown", "extra": "keep"})
    before = _snapshot(alembic_session_factory)
    path = BASE + "empty/service-version"
    headers = {"If-Match": client.get(path).headers["etag"]}
    for suffix in ("-preview", ""):
        assert client.post(path + suffix, headers=headers, json=VERSION).status_code == 409
    assert _snapshot(alembic_session_factory) == before


def test_version_tool_publishes_flat_arguments():
    schema = TOOL_DEFINITIONS[TOOL]["inputSchema"]
    assert set(schema) == {"type", "properties", "required", "additionalProperties"}
    assert set(schema["properties"]) == {"object_id", "action", "if_match", "running_version"}
    assert set(schema["required"]) == {"object_id", "action"}
    assert schema["additionalProperties"] is False


def test_access_concealment_and_kind(client, alembic_session_factory):
    before = _snapshot(alembic_session_factory)
    for object_id, status in (
        ("viewer", 403), ("discover", 403), ("hidden", 404), ("missing", 404), ("host", 409),
    ):
        path = BASE + object_id + "/service-version"
        read = client.get(path)
        if object_id == "viewer":
            assert read.status_code == 200 and not read.json()["can_write"]
        else:
            assert read.status_code == status
        tag = client.get(BASE + object_id).headers["etag"] if object_id == "host" else '"rev-1"'
        for suffix in ("-preview", ""):
            response = client.post(path + suffix, json=VERSION, headers={"If-Match": tag})
            assert response.status_code == status
            assert "running_version" not in response.text
    assert _snapshot(alembic_session_factory) == before


def test_preconditions_and_concurrent_unrelated_edit(client, alembic_session_factory):
    root = BASE + "large"
    path = root + "/service-version"
    tag = client.get(path).headers["etag"]
    old = {"If-Match": tag}
    assert client.post(path + "-preview", headers=old, json=VERSION).status_code == 200
    concurrent = _service("large").model_dump()
    concurrent["summary"] = "Changed by another writer"
    assert client.put(root, headers=old, json=concurrent).status_code == 200
    before = _snapshot(alembic_session_factory)
    for suffix in ("-preview", ""):
        for headers, status in (({}, 428), ({"If-Match": "W/" + tag}, 412), (old, 412)):
            response = client.post(path + suffix, headers=headers, json=VERSION)
            assert response.status_code == status
    assert _snapshot(alembic_session_factory) == before
    assert client.get(path).json()["running_version"]["text"] == "v1.0.0"


def test_rejects_non_version_commands_and_invalid_values(client, alembic_session_factory):
    path = BASE + "large/service-version"
    tag = client.get(path).headers["etag"]
    before = _snapshot(alembic_session_factory)
    marker = "Bearer abcdefghijklmnopqrstuvwxyz0123456789"
    for body in (
        {}, {"running_version": 1}, {"running_version": False}, {"running_version": {}},
        {"running_version": ""}, {"running_version": "  "}, {"running_version": "x" * 65},
        {"running_version": "host:host"}, {"running_version": marker},
        {**VERSION, "path": "data.access_methods"}, {**VERSION, "health": "down"},
        {**VERSION, "reference": {}}, {**VERSION, "grants": []}, {**VERSION, "relationships": []},
    ):
        for suffix in ("-preview", ""):
            response = client.post(path + suffix, headers={"If-Match": tag}, json=body)
            assert response.status_code == 422, response.text
            assert marker not in response.text
    assert _snapshot(alembic_session_factory) == before


def test_mcp_read_preview_apply_and_clear(client, alembic_session_factory):
    path = BASE + "empty/service-version"

    def fetch(url, params):
        assert url == path and params == {}
        return client.get(url).json()

    def request(method, url, body, headers):
        assert url in {path, path + "-preview"} and method == "POST"
        assert set(body) == {"running_version"}
        assert headers["X-Blockwart-Channel"] == "mcp"
        response = client.post(url, json=body, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    def tool(action, **arguments):
        result = call_tool(
            TOOL, {"object_id": "empty", "action": action, **arguments},
            fetcher=fetch, requester=request,
        )
        return json.loads(result["content"][0]["text"])

    current = tool("read")
    assert current["running_version"] == {"state": "absent", "type": "absent", "text": None}
    noop = tool("apply", if_match=current["etag"], running_version=None)
    assert not noop["changed"] and noop["etag"] == current["etag"]
    with alembic_session_factory() as session:
        data = json.loads(session.get(CatalogObject, "empty").data_json)
        assert "service_information" not in data
    for value, operation in (("  v1.2.3  ", "added"), (None, "removed")):
        args = {"if_match": current["etag"], "running_version": value}
        preview = tool("preview", **args)
        assert preview["base_etag"] == current["etag"]
        assert [(d["path"], d["operation"]) for d in preview["diff"]] == [(PATH, operation)]
        assert tool("read") == current
        write = tool("apply", **args)
        assert write.pop("changed")
        assert write["etag"] == preview["expected_result_etag"]
        current = tool("read")
        assert current == write
        assert current["running_version"]["text"] == value
    assert current["running_version"]["state"] == "absent"
    with alembic_session_factory() as session:
        data = json.loads(session.get(CatalogObject, "empty").data_json)
        assert data["service_information"] == {}
        events = session.scalars(select(AuditEvent).where(
            AuditEvent.object_id == "empty", AuditEvent.action == "update",
        )).all()
        assert len(events) == 2
        assert all(json.loads(e.details_json)["channel"] == "mcp" for e in events)


def test_openapi_and_mcp_publish_only_an_explicit_version_command():
    contracts = describe_schema_payload("service", sections=["object_fields"])["kinds"]
    contract = contracts[0]["service_version_update"]
    assert contract["tool"] == TOOL and contract["path"] == PATH[1:].replace("/", ".")
    assert "service_version_update" not in describe_schema_payload("host")["kinds"][0]
    paths = create_app().openapi()["paths"]
    path = BASE + "{object_id}/service-version"
    assert set(paths[path]) == {"get", "post"} and set(paths[path + "-preview"]) == {"post"}
    for route in (path, path + "-preview"):
        headers = [p for p in paths[route]["post"]["parameters"] if p["in"] == "header"]
        assert [(h["name"], h["required"]) for h in headers] == [("If-Match", True)]
    for arguments in (
        {}, {"action": "write"}, {"action": "read", "running_version": None},
        {"action": "read", "if_match": '"rev-1"'}, {"action": "preview", **VERSION},
        {"action": "apply", "if_match": '"rev-1"'},
        {"action": "apply", "if_match": "invalid", **VERSION},
        {"action": "apply", "if_match": '"rev-1"', "path": "/label", **VERSION},
    ):
        with pytest.raises(ToolInputError):
            call_tool(TOOL, {"object_id": "sample", **arguments})


def test_legacy_and_protected_values_are_bounded_and_not_silently_removed(
    client, alembic_session_factory,
):
    root = BASE + "empty"
    path = root + "/service-version"

    def replace(information):
        response = client.put(
            root,
            headers={"If-Match": client.get(root).headers["etag"]},
            json={
                "id": "empty", "kind": "service", "label": "empty",
                "data": {"schema_version": 1, "service_information": information},
            },
        )
        assert response.status_code == 200, response.text
        return {"If-Match": response.headers["etag"]}

    replace({"running_version": "x" * 1000})
    read = client.get(path).json()
    assert read["running_version"]["state"] == "truncated"
    assert read["running_version"]["text"] == "x" * PREVIEW_DIFF_VALUE_MAX_LENGTH
    for information in ("not an object", {"running_version": {"unrelated": True}}):
        headers = replace(information)
        for suffix in ("-preview", ""):
            response = client.post(path + suffix, headers=headers, json=VERSION)
            assert response.status_code == 409
    # A historical full write could store a typed identity; the editor has
    # no permission on the target. Neither reveal nor sever the reference.
    with alembic_session_factory.begin() as session:
        row = session.get(CatalogObject, "empty")
        data = json.loads(row.data_json)
        data["service_information"] = {"running_version": "credential_reference:private"}
        row.data_json = json.dumps(data, sort_keys=True)
    read = client.get(path)
    assert "private" not in read.text and read.json()["running_version"]["state"] == "redacted"
    headers = {"If-Match": read.headers["etag"]}
    for suffix in ("-preview", ""):
        response = client.post(path + suffix, headers=headers, json={"running_version": None})
        assert response.status_code == 409 and "private" not in response.text


def test_no_auth_side_effects_of_read_and_preview(client, alembic_session_factory):
    def auth_state():
        with alembic_session_factory() as session:
            return [
                session.execute(select(model.__table__).order_by(model.id)).all()
                for model in (ServiceToken, SecurityEvent)
            ]

    before = auth_state()
    for object_id, status in (("large", 200), ("viewer", 403)):
        path = BASE + object_id + "/service-version"
        tag = client.get(path).headers["etag"]
        preview = client.post(path + "-preview", headers={"If-Match": tag}, json=VERSION)
        assert preview.status_code == status
    assert auth_state() == before
