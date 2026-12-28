"""Client-side selection on the *unchanged* discovered catalog (#448)."""

# ruff: noqa: F811 -- imported fixtures are injected by pytest
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest
import test_mcp_agent_workflows as workflows
from catalog_root_support import root_client, root_state  # noqa: F401
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_mcp_agent_workflows import agent, anyio_backend, catalog, work  # noqa: F401
from test_mcp_http import remote, rpc  # noqa: F401 -- remote is a pytest fixture

from blockwart.mcp.manifest import diagnose_contract, runtime_catalog_evidence
from blockwart.mcp.server import local_contract_metadata

ROOT = Path(__file__).resolve().parents[1]
GROUPS = json.loads((ROOT / "examples/mcp/client-selection.json").read_text(encoding="utf-8"))


def size(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def selection(tools, *groups):
    names = {name for group in groups for name in GROUPS[group]}
    result = [t for t in tools if t["name"] in names]
    assert len(result) == len(names)
    return result


async def stdio_discovery():
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "blockwart.mcp.server"], cwd=ROOT / "src"
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=10)) as client:
            await client.initialize()
            response = await client.list_tools()
            assert response.nextCursor is None
            return [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in response.tools
            ]


def test_discovery_precedes_selection_on_both_transports(remote):
    client, _, _, (viewer, _, _) = remote
    http = rpc(client, viewer.value).json()["result"]
    assert not http.get("nextCursor")
    tools = asyncio.run(stdio_discovery())
    assert tools == http["tools"]
    local = local_contract_metadata(build_revision="synthetic")

    def diagnosis(cached):
        return diagnose_contract(
            local, api=local, runtime_catalog=runtime_catalog_evidence(cached)
        )["classification"]

    assert diagnosis(tools) == "compatible"
    names = [name for group in GROUPS.values() for name in group]
    assert sorted(names) == sorted(t["name"] for t in tools)
    reads = selection(tools, "read")
    assert all(t["annotations"]["readOnlyHint"] for t in reads)
    assert "blockwart.credential_safe" not in GROUPS["read"] + GROUPS["edit"]
    assert "blockwart.rename_object" in GROUPS["edit"]
    # A client view is not a replacement for the complete discovery cache.
    assert diagnosis(reads) == "stale_runtime_catalog"
    old = [{**tools[0], "description": "Older help"}, *tools[1:]]
    assert diagnosis(old) == "stale_runtime_catalog"
    refreshed = rpc(client, viewer.value).json()["result"]["tools"]
    assert diagnosis(refreshed) == "compatible"
    assert selection(refreshed, "read") == reads
    for extra in [(), ("edit",), ("projects",), ("operations",)]:
        subset = selection(tools, "read", *extra)
        assert size({"tools": subset}) < size({"tools": tools})
        print("read", *extra, len(subset), size({"tools": subset}))
    print("full", len(tools), size({"tools": tools}), "name index", size(GROUPS))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("scenario", "fixture", "groups"),
    [
        (workflows.test_locate_preview_update_and_reject_stale_and_denied, "catalog", ("edit",)),
        (workflows.test_direct_service_impact_obeys_direction_and_visibility, "catalog", ()),
        (workflows.test_follow_access_method_to_metadata_without_reference_content, "catalog", ()),
        (workflows.test_find_active_read_only_runbook_for_exact_service, "catalog", ()),
        (workflows.test_resume_task_link_blocker_and_retry_scoped_evidence, "work", ("edit",)),
    ],
)
async def test_selected_tools_keep_workflow_postconditions(
    agent, request, scenario, fixture, groups
):
    """Reuse the actual #378 assertions; do not treat this replay as model choice."""
    allowed = set(GROUPS["read"])
    for group in groups:
        allowed.update(GROUPS[group])

    class Selected:
        calls = agent.calls
        schemas = {name: agent.schemas[name] for name in allowed}

        async def __call__(self, name, **kwargs):
            assert f"blockwart.{name}" in allowed
            return await agent(name, **kwargs)

    await scenario(Selected(), request.getfixturevalue(fixture))
    print(scenario.__name__, len(agent.calls), *agent.calls)
