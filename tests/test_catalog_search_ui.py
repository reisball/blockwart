"""Cross-surface catalog search with equivalent browser, API and MCP permissions."""

# ruff: noqa: F811
import pytest
from catalog_root_support import (
    _asset,
    _authorization,
    _login,
    root_client,  # noqa: F401
    root_state,  # noqa: F401
)
from test_mcp_agent_workflows import agent, anyio_backend  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_human_principal, issue_browser_session


@pytest.fixture
def catalog_reader(root_client, root_state, request):
    role = request.param
    with root_state["session_factory"]() as session, session.begin():
        viewer = create_human_principal(
            session, login="catalog.reader", display_name="Reader", password="sample-read-only-1"
        )
        browser = issue_browser_session(session, principal_id=viewer.id, ttl_seconds=3600)
        for key, label, location in (
            ("edge-7", "East wing", "Büro Lindenhalle"),
            ("edge-8", "West wing", "Lager"),
            ("concealed", "Invisible", "Büro Lindenhalle"),
        ):
            upsert_object(
                session,
                _asset(
                    key,
                    label=label,
                    summary="Regional archive",
                    data={
                        "schema_version": 1,
                        "network": {"location": location, "manufacturer": "Fabrikant"},
                        "purpose": "Bildspeicher",
                        "labels": ["Frühdienst"],
                        "sources": ["DoNotIndex"],
                    },
                ),
                write_audit=False,
            )
            if key != "concealed":
                for principal in (viewer.id, root_state["scoped_id"]):
                    create_object_grant(
                        session,
                        principal_id=principal,
                        object_id=key,
                        role=role,
                        scope=GrantScope.SELF,
                    )
        create_object_grant(
            session,
            principal_id=viewer.id,
            object_id="existing-object",
            role=Role.OWNER,
            scope=GrantScope.SELF,
        )
    _login(root_client, browser)
    return role


async def _compare(client, state, agent, q, expected, *, kind="host"):
    params = {"q": q, "kind": kind}
    web = client.get("/", params=params)
    assert web.status_code == 200
    # Ancestors for tree context are not matches.
    ui = [obj.id for obj in web.context["objects"]]
    headers = _authorization(state["scoped_token"])
    params.update(include_total=True, sort="relevance", limit=1)
    for surface in ("rest", "mcp"):
        ids = []
        cursor = None
        for _ in range(len(expected) + 1):
            page = {**params, **({"cursor": cursor} if cursor else {})}
            if surface == "rest":
                response = client.get("/api/v1/objects", params=page, headers=headers)
                assert response.status_code == 200
                result = response.json()
                items = result["items"]
            else:
                result = await agent("search", **page)
                items = result["results"]
            assert result["total"] == len(expected), (surface, q, result)
            for item in items:
                assert "DoNotIndex" not in (item.get("search_snippet") or "")
                ids.append(item["id"])
            cursor = result["next_cursor"]
            if not cursor:
                break
        assert not cursor and ids == expected, (surface, q, ids)
    assert sorted(ui) == sorted(expected), (q, ui)
    if q.strip():
        assert f"{len(expected)} matching assets" in web.text


@pytest.mark.anyio
@pytest.mark.parametrize("catalog_reader", [Role.VIEWER, Role.DISCOVERER], indirect=True)
async def test_catalog_search_across_surfaces(catalog_reader, root_client, root_state, agent):
    readable = catalog_reader == Role.VIEWER
    both = ["edge-7", "edge-8"]
    for q, expected in (
        ("Büro", ["edge-7"]),
        ("Lindenhalle", ["edge-7"]),
        ("Nordpol", []),
        ("BÜRO", ["edge-7"]),
        ("  BU\u0308RO   lindenhalle ", ["edge-7"]),
        ("Büro archive", []),
        ("Regional archive", both),
        ("Fabrikant", both),
        ("Bildspeicher", both),
        ("Frühdienst", both),
        ("DoNotIndex", []),
        ("schema_version", []),
    ):
        await _compare(root_client, root_state, agent, q, expected if readable else [])
    for q, expected in (
        ("East wing", ["edge-7"]),
        ("host:edge-7", ["edge-7"]),
        ("edge-", both),
        ("edge-8", ["edge-8"]),
        # Unranked pages sort by label: East wing, existing-object, West wing.
        ("", ["edge-7", "existing-object", "edge-8"]),
    ):
        await _compare(root_client, root_state, agent, q, expected)
    await _compare(root_client, root_state, agent, "Büro", [], kind="system")
