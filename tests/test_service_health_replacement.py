"""Full-read replacements must not turn a monitoring result into manual health."""

# ruff: noqa: F811 -- pytest injects imported fixtures by name.
from datetime import UTC, datetime

import pytest
from catalog_root_support import _authorization, root_client, root_state  # noqa: F401
from test_mcp_agent_workflows import _grant, agent, anyio_backend  # noqa: F401
from test_service_monitoring import _endpoint, _service

from blockwart.db.session import transaction
from blockwart.domain.auth import Role
from blockwart.domain.monitoring import MonitoringObservation
from blockwart.models import CatalogObject
from blockwart.services.catalog import upsert_object
from blockwart.services.monitoring import record_service_observation

SERVICE = "monitored-api"


def _observe(session_factory, state):
    with session_factory() as session, transaction(session):
        row = session.get(CatalogObject, SERVICE)
        now = datetime.now(UTC)
        record_service_observation(
            session,
            object_id=row.id,
            object_instance_id=row.instance_id,
            observation=MonitoringObservation(
                provider="builtin_http",
                state=state,
                checked_at=now,
                http_status=503 if state == "down" else 200,
            ),
            now=now,
        )


@pytest.mark.anyio
@pytest.mark.parametrize("channel", ["rest", "mcp"])
async def test_service_replacement_preserves_manual_health(channel, root_client, root_state, agent):
    sessions = root_state["session_factory"]
    with sessions() as session, transaction(session):
        upsert_object(
            session,
            _service(
                SERVICE,
                monitoring={"enabled": True},
                endpoints=[_endpoint()],
                health="healthy",
            ),
        )
        _grant(session, root_state, SERVICE, Role.EDITOR)

    path = f"/api/v1/objects/{SERVICE}"
    auth = _authorization(root_state["scoped_token"])

    async def read():
        if channel == "mcp":
            return (await agent("get_object_context", object_id=SERVICE))["objects"][0]
        response = root_client.get(path, headers=auth)
        response.raise_for_status()
        assert response.headers["etag"] == response.json()["etag"]
        return response.json()

    async def replace(full, expected_paths, **edits):
        fields = ("id", "kind", "label", "status", "summary", "data", "provenance", "lifecycle")
        document = {key: full[key] for key in fields}
        document["provenance"].pop("is_stale", None)
        document["health"] = full["manual_health"]
        document.update(edits)
        if channel == "mcp":
            args = {"object_id": SERVICE, "if_match": full["etag"], "object": document}
            preview = await agent("preview_object_update", **args)
        else:
            headers = {**auth, "If-Match": full["etag"]}
            response = root_client.post(f"{path}/update-preview", headers=headers, json=document)
            response.raise_for_status()
            preview = response.json()
        assert [entry["path"] for entry in preview["diff"]] == expected_paths
        if channel == "mcp":
            await agent("update_object", **args)
        else:
            root_client.put(path, headers=headers, json=document).raise_for_status()

    _observe(sessions, "down")
    full = await read()
    assert (full["status"], full["health"]) == ("active", "down")
    assert full["manual_health"] == "healthy"
    await replace(full, ["/summary"], summary="Reviewed operational summary.")
    with sessions() as session:
        stored = session.get(CatalogObject, SERVICE)
        assert stored.summary == "Reviewed operational summary."
        assert (stored.health, stored.status) == ("healthy", "active")

    _observe(sessions, "healthy")
    filters = {"kind": "service", "operational_only": True, "health": "healthy"}
    if channel == "mcp":
        (result,) = (await agent("search", **filters))["results"]
    else:
        response = root_client.get("/api/v1/objects", headers=auth, params=filters)
        response.raise_for_status()
        (result,) = response.json()["items"]
    assert (result["id"], result["status"], result["health"]) == (SERVICE, "active", "healthy")

    await replace(await read(), ["/health", "/status"], health="maintenance")
    maintained = await read()
    assert maintained["manual_health"] == "maintenance"
    assert maintained["monitoring"]["observed_state"] == "healthy"
    assert (maintained["status"], maintained["health"]) == ("inactive", "maintenance")
