from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sysconfig
import tempfile
import time
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart import __version__
from blockwart.config import Settings
from blockwart.db.session import build_engine, transaction
from blockwart.domain.attention import (
    ATTENTION_CATEGORY_VALUES,
    ATTENTION_REASON_VALUES,
    ATTENTION_SEVERITY_VALUES,
)
from blockwart.domain.auth import CatalogRole, GrantScope, PlatformRole, Role
from blockwart.mcp.server import TOOLS
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import (
    create_human_principal,
    create_service_account,
    issue_browser_session,
    issue_service_token,
)
from blockwart.ui.security import AUTH_SESSION_COOKIE_NAME

BASE_URL = "http://127.0.0.1:8000"
LEGACY_OWNERLESS_ID = "package-smoke-legacy-ownerless"


def fetch_json(path: str, *, token: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = Request(f"{BASE_URL}{path}", headers=headers)
    with urlopen(request, timeout=7) as response:
        return json.load(response)


def post_json(
    path: str,
    body: dict,
    *,
    token: str,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    """POST one JSON body and return the status with the parsed envelope."""
    request = Request(
        f"{BASE_URL}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            **(headers or {}),
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=7) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def wait_until_ready() -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            payload = fetch_json("/api/health/ready")
        except URLError:
            time.sleep(0.25)
            continue
        if payload.get("ok") is True:
            return payload
        time.sleep(0.25)
    raise RuntimeError("installed package did not become ready")


def prepare_authorized_readers() -> tuple[str, str, str, str]:
    engine = build_engine(os.environ["BLOCKWART_DATABASE_URL"])
    try:
        with Session(engine) as session:
            with transaction(session):
                service_principal = create_service_account(
                    session,
                    login="package-smoke.service",
                    display_name="Package Smoke Service",
                    platform_role=PlatformRole.ADMIN,
                    catalog_role=CatalogRole.CATALOG_OWNER,
                )
                browser_principal = create_human_principal(
                    session,
                    login="package-smoke.browser",
                    display_name="Package Smoke Browser",
                    password="package-smoke-browser-password",
                )
                grant_candidate = create_service_account(
                    session,
                    login="package-smoke.candidate",
                    display_name="Package Smoke Grant Candidate",
                )
                project_creator = create_service_account(
                    session,
                    login="package-smoke.project-creator",
                    display_name="Package Smoke Project Creator",
                    catalog_role=CatalogRole.PROJECT_CREATOR,
                )
                for object_id in session.scalars(
                    select(CatalogObject.id).order_by(CatalogObject.id)
                ):
                    create_object_grant(
                        session,
                        principal_id=service_principal.id,
                        object_id=object_id,
                        role=Role.OWNER,
                        scope=GrantScope.SELF,
                    )
                    create_object_grant(
                        session,
                        principal_id=browser_principal.id,
                        object_id=object_id,
                        role=Role.VIEWER,
                        scope=GrantScope.SELF,
                    )
                # A legacy object written without the creation commands, like
                # an old import: no active Owner grant reaches it. The installed
                # MCP adoption tool must be able to recover it.
                upsert_object(
                    session,
                    CatalogObjectIn(
                        id=LEGACY_OWNERLESS_ID,
                        kind="host",
                        label="Package Smoke Legacy Ownerless",
                        data={"schema_version": 1},
                    ),
                )
                service_token = issue_service_token(
                    session,
                    principal_id=service_principal.id,
                    name="package-smoke",
                    audience="mcp",
                )
                browser_session = issue_browser_session(
                    session,
                    principal_id=browser_principal.id,
                    ttl_seconds=3600,
                )
                creator_token = issue_service_token(
                    session,
                    principal_id=project_creator.id,
                    name="package-smoke-project-creator",
                    audience="api",
                )
        return (
            service_token.value,
            browser_session.value,
            grant_candidate.id,
            creator_token.value,
        )
    finally:
        engine.dispose()


def check_root_project_creator(token: str) -> None:
    """Prove the installed package delegates root Projects and nothing else.

    The principal holds only ``catalog_role = project_creator``: it creates one
    root Project, receives Owner/self on it, and is refused every other root
    kind and every catalog-wide read.
    """
    created_status, created = post_json(
        "/api/v1/roots",
        {
            "id": "package-smoke-delegated-project",
            "kind": "project",
            "label": "Package Smoke Delegated Project",
            "data": {
                "schema_version": 1,
                "category": "implementation",
                "project_status": "planned",
            },
        },
        token=token,
        headers={"Idempotency-Key": "package-smoke-delegated-0001"},
    )
    assert created_status == 201, created
    assert created["catalog_object"]["kind"] == "project"
    assert created["catalog_object"]["parent_path"] == []
    assert sorted(created["catalog_object"]["capabilities"]) == [
        "create_child",
        "create_credential_reference",
        "delete",
        "discover",
        "manage_access",
        "read",
        "read_reference_content",
        "rename",
        "write",
        "write_reference_content",
    ]

    denied_status, denied = post_json(
        "/api/v1/roots",
        {
            "id": "package-smoke-delegated-host",
            "kind": "host",
            "label": "Package Smoke Delegated Host",
            "data": {"schema_version": 1},
        },
        token=token,
        headers={"Idempotency-Key": "package-smoke-delegated-0002"},
    )
    assert denied_status == 403, denied
    assert denied["error"]["code"] == "forbidden"

    # The role grants no catalog-wide read: only the created root is visible.
    visible = fetch_json("/api/v1/objects", token=token)
    assert [item["id"] for item in visible["items"]] == ["package-smoke-delegated-project"]


def mcp_environment(token: str, base_url: str = BASE_URL) -> dict[str, str]:
    # Do not inherit a developer's endpoint, token file, proxy or source tree.
    return {"BLOCKWART_API_BASE_URL": base_url, "BLOCKWART_API_TOKEN": token}


def mcp_parameters(token: str, base_url: str = BASE_URL) -> StdioServerParameters:
    entrypoint = Path(sysconfig.get_path("scripts")) / "blockwart-mcp"
    return StdioServerParameters(command=str(entrypoint), env=mcp_environment(token, base_url))


async def check_mcp(
    object_id: str,
    *,
    token: str,
    grant_candidate_id: str,
    expected_graph: dict,
) -> str:
    async with stdio_client(mcp_parameters(token)) as (read_stream, write_stream):
        async with ClientSession(
            read_stream,
            write_stream,
            read_timeout_seconds=timedelta(seconds=10),
        ) as session:
            initialized = await session.initialize()
            assert initialized.serverInfo.version == __version__
            await session.send_ping()
            listed = await session.list_tools()
            tools = {tool.name: tool for tool in listed.tools}
            assert set(tools) == {
                "blockwart.credential_safe",
                "blockwart.describe_schema",
                "blockwart.search",
                "blockwart.get_object_context",
                "blockwart.get_object_contexts",
                "blockwart.list_projects",
                "blockwart.list_project_chronology",
                "blockwart.append_project_chronology",
                "blockwart.list_comments",
                "blockwart.list_audit_events",
                "blockwart.add_comment",
                "blockwart.get_context",
                "blockwart.get_source_coverage",
                "blockwart.get_attention",
                "blockwart.get_activity",
                "blockwart.create_child",
                "blockwart.create_root",
                "blockwart.update_object",
                "blockwart.relationship_batch",
                "blockwart.service_version",
                "blockwart.preview_object_update",
                "blockwart.rename_object",
                "blockwart.preview_object_rename",
                "blockwart.delete_object",
                "blockwart.create_relationship",
                "blockwart.delete_relationship",
                "blockwart.create_attached_device",
                "blockwart.create_service_credential_reference",
                "blockwart.query_graph",
                "blockwart.get_device_graph",
                "blockwart.get_network_topology",
                "blockwart.get_inventory",
                "blockwart.get_network_path",
                "blockwart.get_object_access",
                "blockwart.search_principals",
                "blockwart.list_admin_principals",
                "blockwart.get_admin_principal",
                "blockwart.list_own_direct_grants",
                "blockwart.list_admin_principal_assignments",
                "blockwart.preview_grant_scope",
                "blockwart.create_grant",
                "blockwart.update_grant",
                "blockwart.revoke_grant",
                "blockwart.adopt_ownerless_object",
                "blockwart.list_project_records",
                "blockwart.save_project_record",
                "blockwart.list_project_record_history",
                "blockwart.search_workspaces",
                "blockwart.search_project_workspace",
                "blockwart.get_project_record",
                "blockwart.get_project_overview",
                "blockwart.list_project_record_events",
                "blockwart.act_on_project_record",
                "blockwart.import_project_legacy",
            }
            assert all(
                tool.annotations
                and (
                    tool.annotations.readOnlyHint
                    if name
                    in {
                        "blockwart.describe_schema",
                        "blockwart.search",
                        "blockwart.get_object_context",
                        "blockwart.get_object_contexts",
                        "blockwart.list_projects",
                        "blockwart.list_project_records",
                        "blockwart.list_project_record_history",
                        "blockwart.search_workspaces",
                        "blockwart.search_project_workspace",
                        "blockwart.get_project_record",
                        "blockwart.get_project_overview",
                        "blockwart.list_project_record_events",
                        "blockwart.list_project_chronology",
                        "blockwart.list_comments",
                        "blockwart.list_audit_events",
                        "blockwart.get_context",
                        "blockwart.get_source_coverage",
                        "blockwart.get_attention",
                        "blockwart.get_activity",
                        "blockwart.get_object_access",
                        "blockwart.search_principals",
                        "blockwart.list_admin_principals",
                        "blockwart.get_admin_principal",
                        "blockwart.list_own_direct_grants",
                        "blockwart.list_admin_principal_assignments",
                        "blockwart.preview_grant_scope",
                        "blockwart.query_graph",
                        "blockwart.get_device_graph",
                        "blockwart.get_network_topology",
                        "blockwart.get_inventory",
                        "blockwart.get_network_path",
                        "blockwart.preview_object_update",
                        "blockwart.preview_object_rename",
                    }
                    else not tool.annotations.readOnlyHint
                )
                for name, tool in tools.items()
            )
            graph = await session.call_tool(
                "blockwart.query_graph", {"start_ref": "service:n8n-web-ui", "direction": "impact"}
            )
            assert _tool_payload(graph) == expected_graph
            schema_contract = _tool_payload(
                await session.call_tool("blockwart.describe_schema", {})
            )
            schema_kinds = {kind["kind"]: kind for kind in schema_contract["kinds"]}
            assert set(schema_kinds) == {
                "host",
                "system",
                "network",
                "device",
                "service",
                "credential_reference",
                "runbook",
                "project",
            }
            project_contract = schema_kinds["project"]["project"]
            assert project_contract["category"]["values"] == [
                "implementation",
                "migration",
                "research",
                "experiment",
                "incident_review",
                "other",
            ]
            assert project_contract["project_status"]["values"] == [
                "planned",
                "active",
                "paused",
                "completed",
                "cancelled",
                "archived",
            ]
            assert project_contract["external_sources"]["live_fetch"] is False
            assert project_contract["evidence"]["contradictory_findings_allowed"] is True
            search_properties = tools["blockwart.search"].inputSchema["properties"]
            assert {
                "match",
                "operational_only",
                "project_category",
                "project_status",
                "related_object",
            } <= set(search_properties)
            assert search_properties["match"]["enum"] == [
                "normal",
                "exact_ref",
                "exact_label",
            ]
            assert search_properties["sort"]["enum"] == [
                "id",
                "label",
                "kind",
                "relevance",
                "updated_at",
            ]
            assert tools["blockwart.search"].inputSchema["properties"]["limit"] == {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 10,
            }
            device_category = next(
                field
                for field in schema_kinds["device"]["data"]["fields"]
                if field["path"] == "device.category"
            )
            assert device_category["requirement"] == "required"
            assert device_category["enum"] == [
                "adapter",
                "antenna",
                "controller",
                "other",
                "sensor",
                "ups",
            ]
            assert {intent["tool"] for intent in schema_contract["write_intents"]} == {
                "blockwart.create_child",
                "blockwart.create_root",
                "blockwart.update_object",
                "blockwart.create_attached_device",
                "blockwart.create_service_credential_reference",
            }
            relationships = schema_contract["relationships"]
            relationship_types = {entry["relation_type"]: entry for entry in relationships["types"]}
            assert relationships["relation_types"] == [
                "hosts",
                "operations_runbook_for",
                "depends_on",
                "supports",
                "feeds",
                "exposes",
                "documents",
                "uses",
                "related_to",
                "attached_to",
                "member_of",
                "routes_via",
                "uplinks_to",
            ]
            assert set(relationship_types) == set(relationships["relation_types"])
            assert relationship_types["depends_on"]["metadata"]["fields"] == []
            assert [
                field["name"] for field in relationship_types["uplinks_to"]["metadata"]["fields"]
            ] == [
                "source_interface",
                "target_interface_or_port",
                "link_kind",
                "primary",
                "note",
                "mode",
            ]
            assert "mode" not in {
                field["name"] for field in relationship_types["attached_to"]["metadata"]["fields"]
            }
            rejected_relationship = await session.call_tool(
                "blockwart.create_relationship",
                {
                    "object_id": "n8n-web-ui",
                    "if_match": '"rev-1"',
                    "from_ref": "service:n8n-web-ui",
                    "relation_type": "depends_on",
                    "to_ref": "service:other",
                    "metadata": {"link_kind": "ethernet"},
                },
            )
            assert rejected_relationship.isError
            rejection = json.loads(rejected_relationship.content[0].text)["error"]
            assert rejection["code"] == "invalid_arguments"
            assert [detail["path"] for detail in rejection["details"]] == ["metadata.link_kind"]
            admin_first_page = await session.call_tool(
                "blockwart.list_admin_principals",
                {"query": "package-smoke", "limit": 1},
            )
            admin_first_payload = _tool_payload(admin_first_page)
            admin_cursor = admin_first_payload["next_cursor"]
            assert isinstance(admin_cursor, str) and admin_cursor
            admin_second_page = await session.call_tool(
                "blockwart.list_admin_principals",
                {
                    "query": "package-smoke",
                    "limit": 1,
                    "cursor": admin_cursor,
                },
            )
            admin_second_payload = _tool_payload(admin_second_page)
            assert {item["id"] for item in admin_first_payload["items"]}.isdisjoint(
                item["id"] for item in admin_second_payload["items"]
            )
            read_results = [
                await session.call_tool("blockwart.search", {"limit": 1}),
                await session.call_tool(
                    "blockwart.get_object_context",
                    {"object_id": object_id},
                ),
                await session.call_tool(
                    "blockwart.get_object_contexts",
                    {"object_ids": [object_id]},
                ),
                await session.call_tool("blockwart.get_context", {"limit": 1}),
                await session.call_tool("blockwart.get_source_coverage", {"limit": 1}),
                await session.call_tool(
                    "blockwart.get_attention",
                    {"limit": 1, "include_total": True},
                ),
                admin_first_page,
                admin_second_page,
                await session.call_tool(
                    "blockwart.get_admin_principal",
                    {"principal_id": grant_candidate_id},
                ),
                await session.call_tool("blockwart.get_activity", {"limit": 1}),
                await session.call_tool(
                    "blockwart.list_admin_principal_assignments",
                    {"principal_id": grant_candidate_id, "limit": 1},
                ),
            ]
            assert all(not result.isError for result in read_results)
            assignment_page = _tool_payload(read_results[-1])
            assert assignment_page["assignment_type"] == "effective"
            assert len(assignment_page["effective_access"]) <= 1
            # The installed wrapper must project the same closed attention
            # vocabulary the application resolver owns, not a wrapper-local copy.
            attention_payload = _tool_payload(read_results[5])
            assert attention_payload["sort"] == "priority"
            assert set(attention_payload["summary"]["signals"]) == set(ATTENTION_CATEGORY_VALUES)
            assert set(attention_payload["summary"]["by_reason"]) == set(ATTENTION_REASON_VALUES)
            assert set(attention_payload["summary"]["by_severity"]) == set(
                ATTENTION_SEVERITY_VALUES
            )
            assert attention_payload["summary"]["coverage_snapshot_state"] == ("not_collected")
            batch_payload = _tool_payload(read_results[2])
            assert batch_payload["count"] == 1
            assert batch_payload["objects"][0]["id"] == object_id
            activity_payload = _tool_payload(read_results[9])
            assert activity_payload["sort"] == "occurred_at"
            assert set(activity_payload["items"][0]) >= {
                "event_id",
                "event_type",
                "occurred_at",
                "object",
                "summary",
                "detail_path",
            }
            standalone_project = await session.call_tool(
                "blockwart.create_root",
                {
                    "idempotency_key": "package-smoke-project-0001",
                    "object": {
                        "id": "package-smoke-project",
                        "kind": "project",
                        "label": "Package Smoke Project",
                        "data": {
                            "schema_version": 1,
                            "category": "implementation",
                            "project_status": "planned",
                            "objective": "Prove the installed standalone Project path.",
                            "next_actions": ["Explicit installed legacy adoption"],
                        },
                    },
                },
            )
            standalone_payload = _tool_payload(standalone_project)
            assert standalone_payload["catalog_object"]["parent_path"] == []
            project_entry = await session.call_tool(
                "blockwart.append_project_chronology",
                {
                    "object_id": "package-smoke-project",
                    "kind": "intent",
                    "body": "Record the installed-package proof intent.",
                    "idempotency_key": "package-smoke-project-entry-0001",
                },
            )
            assert _tool_payload(project_entry)["entry"]["kind"] == "intent"
            project_chronology = await session.call_tool(
                "blockwart.list_project_chronology",
                {"object_id": "package-smoke-project", "include_total": True},
            )
            assert _tool_payload(project_chronology)["total"] == 1
            project_overview = await session.call_tool(
                "blockwart.list_projects",
                {"project_status": "planned", "include_total": True},
            )
            assert any(
                item["id"] == "package-smoke-project"
                for item in _tool_payload(project_overview)["items"]
            )
            project_record = _tool_payload(
                await session.call_tool(
                    "blockwart.save_project_record",
                    {
                        "object_id": "package-smoke-project",
                        "record": {
                            "kind": "page",
                            "title": "Installed knowledge",
                            "body": "PackageWorkspaceEvidence",
                        },
                        "if_match": _tool_payload(project_entry)["etag"],
                        "idempotency_key": "package-smoke-project-record-0001",
                    },
                )
            )
            project_records = _tool_payload(
                await session.call_tool(
                    "blockwart.list_project_records",
                    {"object_id": "package-smoke-project", "kind": "page"},
                )
            )
            assert project_records["total"] == 1
            project_history = _tool_payload(
                await session.call_tool(
                    "blockwart.list_project_record_history",
                    {
                        "object_id": "package-smoke-project",
                        "record_id": project_record["record"]["id"],
                    },
                )
            )
            assert project_history["items"][0]["origin"] == "mcp"
            project_search = _tool_payload(
                await session.call_tool(
                    "blockwart.search_project_workspace",
                    {"object_id": "package-smoke-project", "q": "PackageWorkspaceEvidence"},
                )
            )
            assert project_search["total"] == 1
            workspace_search = _tool_payload(
                await session.call_tool(
                    "blockwart.search_workspaces",
                    {"q": "PackageWorkspaceEvidence", "kind": "page", "limit": 1},
                )
            )
            assert workspace_search["total"] == 1
            assert workspace_search["items"][0]["project_id"] == "package-smoke-project"
            assert workspace_search["items"][0]["id"] == project_record["record"]["id"]
            pm_task = _tool_payload(
                await session.call_tool(
                    "blockwart.save_project_record",
                    {
                        "object_id": "package-smoke-project",
                        "record": {
                            "kind": "item",
                            "title": "Installed targeted task",
                            "description": "Preserve this description",
                        },
                        "if_match": project_record["etag"],
                        "idempotency_key": "package-pm-task-create-0001",
                    },
                )
            )
            pm_record = _tool_payload(
                await session.call_tool(
                    "blockwart.get_project_record",
                    {
                        "object_id": "package-smoke-project",
                        "record_id": pm_task["record"]["short_code"],
                    },
                )
            )
            assert pm_record["id"] == pm_task["record"]["id"]
            pm_comment = _tool_payload(
                await session.call_tool(
                    "blockwart.act_on_project_record",
                    {
                        "object_id": "package-smoke-project",
                        "record_id": pm_record["id"],
                        "action": {"action": "comment", "body": "Installed task discussion"},
                        "if_match": pm_record["record_etag"],
                        "idempotency_key": "package-pm-comment-0001",
                    },
                )
            )
            assert pm_comment["record"]["data"]["description"] == "Preserve this description"
            pm_events = _tool_payload(
                await session.call_tool(
                    "blockwart.list_project_record_events",
                    {
                        "object_id": "package-smoke-project",
                        "record_id": pm_record["id"],
                        "kind": "comment",
                    },
                )
            )
            assert pm_events["total"] == 1 and pm_events["items"][0]["origin"] == "mcp"
            adoption_args = {
                "object_id": "package-smoke-project",
                "field": "next_actions",
                "index": 0,
                "text": "Explicit installed legacy adoption",
                "if_match": pm_comment["etag"],
                "idempotency_key": "package-pm-adoption-0001",
            }
            pm_import = _tool_payload(
                await session.call_tool("blockwart.import_project_legacy", adoption_args)
            )
            pm_replay = _tool_payload(
                await session.call_tool("blockwart.import_project_legacy", adoption_args)
            )
            assert pm_replay["replayed"] and pm_replay["record"]["id"] == pm_import["record"]["id"]
            pm_overview = _tool_payload(
                await session.call_tool(
                    "blockwart.get_project_overview", {"object_id": "package-smoke-project"}
                )
            )
            assert pm_overview["legacy"][0]["record_id"] == pm_import["record"]["id"]
            assert pm_overview["coverage"]["denominator"] == 0
            comment_created = await session.call_tool(
                "blockwart.add_comment",
                {
                    "object_id": object_id,
                    "body": "**Package smoke** comment",
                    "idempotency_key": "package-smoke-comment-0001",
                },
            )
            comment_payload = _tool_payload(comment_created)
            assert comment_payload["comment"]["format"] == "markdown"
            assert comment_payload["comment"]["origin"] == "mcp"
            comments = await session.call_tool(
                "blockwart.list_comments",
                {"object_id": object_id, "limit": 5},
            )
            assert _tool_payload(comments)["items"] == [comment_payload["comment"]]
            audits = await session.call_tool(
                "blockwart.list_audit_events",
                {"object_id": object_id, "limit": 5, "include_total": True},
            )
            audit_payload = _tool_payload(audits)
            assert audit_payload["direction"] == "desc"
            assert audit_payload["total"] >= 1
            assert comment_payload["comment"]["body"] not in json.dumps(audit_payload)
            access = await session.call_tool(
                "blockwart.get_object_access",
                {"object_id": object_id},
            )
            access_payload = _tool_payload(access)
            principal_search = await session.call_tool(
                "blockwart.search_principals",
                {
                    "object_id": object_id,
                    "query": "package-smoke.candidate",
                    "limit": 3,
                },
            )
            principal_search_payload = _tool_payload(principal_search)
            assert {principal["id"] for principal in principal_search_payload["items"]} == {
                grant_candidate_id
            }
            preview = await session.call_tool(
                "blockwart.preview_grant_scope",
                {"object_id": object_id, "scope": "self"},
            )
            preview_payload = _tool_payload(preview)
            assert [item["id"] for item in preview_payload["affected_objects"]] == [object_id]
            grant_created = await session.call_tool(
                "blockwart.create_grant",
                {
                    "object_id": object_id,
                    "principal_id": grant_candidate_id,
                    "role": "viewer",
                    "scope": "self",
                    "if_match": access_payload["etag"],
                },
            )
            grant_created_payload = _tool_payload(grant_created)
            grant_updated = await session.call_tool(
                "blockwart.update_grant",
                {
                    "object_id": object_id,
                    "grant_id": grant_created_payload["grant"]["id"],
                    "role": "editor",
                    "scope": "self",
                    "if_match": grant_created_payload["etag"],
                },
            )
            grant_updated_payload = _tool_payload(grant_updated)
            grant_revoked = await session.call_tool(
                "blockwart.revoke_grant",
                {
                    "object_id": object_id,
                    "grant_id": grant_created_payload["grant"]["id"],
                    "if_match": grant_updated_payload["etag"],
                },
            )
            assert not grant_revoked.isError
            legacy_access = _tool_payload(
                await session.call_tool(
                    "blockwart.get_object_access",
                    {"object_id": LEGACY_OWNERLESS_ID},
                )
            )
            assert legacy_access["owner_coverage"]["state"] == "ownerless"
            assert legacy_access["owner_coverage"]["adoption_available"] is True
            adopted = _tool_payload(
                await session.call_tool(
                    "blockwart.adopt_ownerless_object",
                    {
                        "object_id": LEGACY_OWNERLESS_ID,
                        "principal_id": grant_candidate_id,
                        "if_match": legacy_access["etag"],
                    },
                )
            )
            assert adopted["previous_owner_count"] == 0
            assert adopted["grant"]["role"] == "owner"
            assert adopted["grant"]["scope"] == "self"
            adopted_access = _tool_payload(
                await session.call_tool(
                    "blockwart.get_object_access",
                    {"object_id": LEGACY_OWNERLESS_ID},
                )
            )
            assert adopted_access["owner_coverage"]["state"] == "owned"
            assert adopted_access["owner_coverage"]["direct_active_owner_grants"] == 1
            assert adopted_access["etag"] == adopted["etag"]
            child_create_args = {
                "parent_id": "fabrik",
                "idempotency_key": "package-smoke-create-0001",
                "object": {
                    "id": "package-smoke-child",
                    "kind": "service",
                    "label": "Package Smoke Child",
                    "status": "active",
                    "data": {"schema_version": 1},
                },
            }
            created = await session.call_tool("blockwart.create_child", child_create_args)
            created_payload = _tool_payload(created)
            assert created_payload["parent_ref"] == "system:fabrik"
            assert created_payload["relationship"] == {
                "from_ref": "system:fabrik",
                "relation_type": "hosts",
                "to_ref": "service:package-smoke-child",
                "metadata": {},
            }
            assert created_payload["owner_assignment"] == {
                "principal": "authenticated_caller",
                "role": "owner",
                "scope": "self",
            }
            assert created_payload["revision"] == (created_payload["catalog_object"]["revision"])
            assert created_payload["etag"] == f'"rev-{created_payload["revision"]}"'
            assert created_payload["changed"] is True
            assert created_payload["replayed"] is False
            created_replay = await session.call_tool(
                "blockwart.create_child",
                child_create_args,
            )
            assert _tool_payload(created_replay) == {
                **created_payload,
                "replayed": True,
            }
            created_etag = str(created_payload["etag"])
            relationship_args = {
                "object_id": "package-smoke-child",
                "if_match": created_etag,
                "from_ref": "service:package-smoke-child",
                "relation_type": "depends_on",
                "to_ref": "service:n8n-web-ui",
            }
            relationship_created = await session.call_tool(
                "blockwart.create_relationship",
                relationship_args,
            )
            relationship_payload = _tool_payload(relationship_created)
            relationship_args["if_match"] = str(relationship_payload["etag"])
            relationship_deleted = await session.call_tool(
                "blockwart.delete_relationship",
                relationship_args,
            )
            relationship_deleted_payload = _tool_payload(relationship_deleted)
            update_args = {
                "object_id": "package-smoke-child",
                "if_match": str(relationship_deleted_payload["etag"]),
                "object": {
                    "id": "package-smoke-child",
                    "kind": "service",
                    "label": "Package Smoke Child Updated",
                    "status": "active",
                    "data": {"schema_version": 1},
                },
            }
            previewed = await session.call_tool(
                "blockwart.preview_object_update",
                update_args,
            )
            previewed_payload = _tool_payload(previewed)
            assert previewed_payload["changed"] is True
            assert previewed_payload["base_etag"] == update_args["if_match"]
            assert previewed_payload["diff"]
            assert previewed_payload["preview_digest"].startswith("sha256:")
            updated = await session.call_tool("blockwart.update_object", update_args)
            updated_payload = _tool_payload(updated)
            assert updated_payload["etag"] == previewed_payload["expected_result_etag"]
            placement_deleted = await session.call_tool(
                "blockwart.delete_relationship",
                {
                    "object_id": "package-smoke-child",
                    "if_match": str(updated_payload["etag"]),
                    "from_ref": "system:fabrik",
                    "relation_type": "hosts",
                    "to_ref": "service:package-smoke-child",
                },
            )
            placement_deleted_payload = _tool_payload(placement_deleted)
            deleted = await session.call_tool(
                "blockwart.delete_object",
                {
                    "object_id": "package-smoke-child",
                    "if_match": str(placement_deleted_payload["etag"]),
                },
            )
            assert not deleted.isError
            attached_device_args = {
                "parent_id": "fabrik",
                "idempotency_key": "package-smoke-device-0001",
                "device": {
                    "id": "package-smoke-device",
                    "kind": "device",
                    "label": "Package Smoke Device",
                    "status": "active",
                    "data": {
                        "schema_version": 1,
                        "device": {"category": "sensor"},
                    },
                },
                "metadata": {"link_kind": "zigbee", "primary": True},
            }
            attached_device = await session.call_tool(
                "blockwart.create_attached_device",
                attached_device_args,
            )
            attached_device_payload = _tool_payload(attached_device)
            assert attached_device_payload["parent_ref"] == "system:fabrik"
            assert attached_device_payload["relationship"] == {
                "from_ref": "device:package-smoke-device",
                "relation_type": "attached_to",
                "to_ref": "system:fabrik",
                "metadata": {"link_kind": "zigbee", "primary": True},
            }
            assert attached_device_payload["owner_assignment"] == {
                "principal": "authenticated_caller",
                "role": "owner",
                "scope": "self",
            }
            assert (
                attached_device_payload["revision"]
                == (attached_device_payload["catalog_object"]["revision"])
            )
            assert attached_device_payload["etag"] == (
                f'"rev-{attached_device_payload["revision"]}"'
            )
            assert attached_device_payload["changed"] is True
            assert attached_device_payload["replayed"] is False
            attached_device_replay = await session.call_tool(
                "blockwart.create_attached_device",
                attached_device_args,
            )
            assert _tool_payload(attached_device_replay) == {
                **attached_device_payload,
                "replayed": True,
            }
            device_graph = await session.call_tool(
                "blockwart.get_device_graph",
                {"object_id": "package-smoke-device"},
            )
            device_graph_payload = _tool_payload(device_graph)
            assert device_graph_payload["object_ref"] == "device:package-smoke-device"
            assert device_graph_payload["edges"] == [
                {
                    "from_ref": "device:package-smoke-device",
                    "relation_type": "attached_to",
                    "to_ref": "system:fabrik",
                    "metadata": {"link_kind": "zigbee", "primary": True},
                }
            ]
            network_topology = await session.call_tool(
                "blockwart.get_network_topology",
                {"object_id": "package-smoke-device"},
            )
            network_topology_payload = _tool_payload(network_topology)
            assert network_topology_payload["object_ref"] == ("device:package-smoke-device")
            assert network_topology_payload["status"] == "unconnected"
            assert network_topology_payload["paths"] == []
            path = await session.call_tool(
                "blockwart.get_network_path",
                {"object_id": "package-smoke-device", "destination": "192.0.2.42"},
            )
            assert _tool_payload(path) == {
                "object_ref": "device:package-smoke-device",
                "destination": "192.0.2.42",
                "status": "no_match",
                "memberships": [],
                "routes": [],
            }
            device_detached = await session.call_tool(
                "blockwart.delete_relationship",
                {
                    "object_id": "package-smoke-device",
                    "if_match": str(attached_device_payload["etag"]),
                    "from_ref": "device:package-smoke-device",
                    "relation_type": "attached_to",
                    "to_ref": "system:fabrik",
                },
            )
            device_detached_payload = _tool_payload(device_detached)
            device_deleted = await session.call_tool(
                "blockwart.delete_object",
                {
                    "object_id": "package-smoke-device",
                    "if_match": str(device_detached_payload["etag"]),
                },
            )
            assert not device_deleted.isError
            return str(initialized.protocolVersion)


def _tool_payload(result) -> dict:
    assert not result.isError
    content = result.content[0]
    return json.loads(content.text)


def prove_contract_drift_fail_fast(mcp_entrypoint: Path, api_token: str) -> None:
    """Fail CI on the 2026-08-13 production drift shape through installed CLIs.

    A deliberately reduced materialized tool catalog (mirroring the 2026-08-13
    drift of 26 API tools vs 21 wrapper tools) must be diagnosed as
    incompatible before normal agent work, both by the local verifier and by
    the doctor path against this live same-commit API.

    This installed integration test proves that a reduced catalog is rejected
    when the installed wrapper and live API are from the same build. A
    genuinely stale wrapper against a newer API is covered by the unit tests
    in ``tests/test_mcp_manifest_contract.py``, not by this smoke. Tool count
    alone never decides compatibility.
    """
    with tempfile.TemporaryDirectory(prefix="blockwart-mcp-drift-") as drift_dir:
        catalog_path = Path(drift_dir) / "materialized-tools.json"
        # Deliberately fewer materialized tools than the API contract publishes.
        catalog_path.write_text(json.dumps({"tools": TOOLS[:-9]}), encoding="utf-8")
        validate_payload = json.loads(
            subprocess.check_output(
                [str(mcp_entrypoint), "--validate-runtime-catalog", str(catalog_path)],
                text=True,
            )
        )
        doctor_payload = json.loads(
            subprocess.check_output(
                [str(mcp_entrypoint), "--doctor", "--runtime-catalog", str(catalog_path)],
                env=mcp_environment(api_token),
                text=True,
            )
        )
    assert validate_payload["status"] == "incompatible"
    assert validate_payload["classification"] == "stale_runtime_catalog"
    assert doctor_payload["status"] == "incompatible"
    assert doctor_payload["classification"] == "stale_runtime_catalog"
    assert doctor_payload["api_status"] == "compatible"


def main() -> None:
    from blockwart.main import create_app

    assert version("blockwart") == __version__
    readiness = wait_until_ready()
    assert readiness["version"] == __version__
    assert fetch_json("/api/health/live")["version"] == __version__
    (
        api_token,
        browser_session,
        grant_candidate_id,
        project_creator_token,
    ) = prepare_authorized_readers()
    index_request = Request(
        f"{BASE_URL}/",
        headers={
            "Cookie": f"{AUTH_SESSION_COOKIE_NAME}={browser_session}",
        },
    )
    with urlopen(index_request, timeout=7) as response:
        index = response.read().decode()
    with urlopen(f"{BASE_URL}/static/app.css", timeout=7) as response:
        static_content_type = response.headers.get_content_type()
    with urlopen(f"{BASE_URL}/static/credential-safe.js", timeout=7) as response:
        assert "data-safe-preset" in response.read().decode()
    openapi = create_app(settings=Settings()).openapi()
    assert openapi["info"]["version"] == __version__
    mcp_entrypoint = Path(sysconfig.get_path("scripts")) / "blockwart-mcp"
    wrapper_metadata = json.loads(
        subprocess.check_output([str(mcp_entrypoint), "--metadata"], text=True)
    )
    api_contract_metadata = fetch_json("/api/v1/mcp-contract", token=api_token)
    search = fetch_json("/api/agent/search?limit=1", token=api_token)
    service = fetch_json(
        "/api/agent/objects/n8n-web-ui",
        token=api_token,
    )["objects"][0]

    graph = fetch_json(
        "/api/agent/graph?start_ref=service:n8n-web-ui&direction=impact", token=api_token
    )
    assert graph["start_ref"] == "service:n8n-web-ui"
    assert graph["direction"] == "impact"
    assert graph["observed"] is False
    assert not graph["truncated"]

    assert readiness["revision"] == "20261223_0034"
    assert "Blockwart" in index
    assert static_content_type == "text/css"
    assert not any(
        path.startswith(("/admin", "/objects", "/settings")) for path in openapi["paths"]
    )
    assert search["count"] == 1
    assert service["endpoints"]
    assert wrapper_metadata == api_contract_metadata
    prove_contract_drift_fail_fast(mcp_entrypoint, api_token)
    assert {
        "id",
        "type",
        "protocol",
        "transport",
        "exposure",
    }.issubset(service["endpoints"][0])
    check_root_project_creator(project_creator_token)
    protocol = asyncio.run(
        check_mcp(
            search["results"][0]["id"],
            token=api_token,
            grant_candidate_id=grant_candidate_id,
            expected_graph=graph,
        )
    )
    print(
        "installed_package=ok "
        f"cwd={Path.cwd()} revision={readiness['revision']} "
        f"openapi_paths={len(openapi['paths'])} mcp_protocol={protocol} mcp_calls=50 "
        "mcp_contract=compatible mcp_contract_drift=fail_fast"
    )


if __name__ == "__main__":
    main()
