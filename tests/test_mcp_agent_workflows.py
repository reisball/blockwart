"""Deterministic MCP-only workflows (#378), not a test of model tool selection."""

# ruff: noqa: F811 -- pytest injects the imported catalog fixtures by name.
import json
from datetime import timedelta
from io import BytesIO
from urllib.error import HTTPError
from urllib.response import addinfourl

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from test_catalog_root_creation import _asset, root_client, root_state  # noqa: F401
from test_project_management import make, requirement
from test_project_workspace import _create_project
from test_runbook_objects import _active_runbook, _runbook
from test_service_credential_references import (
    EXISTING_REFERENCE_ID,
    SERVICE_ID,
    _service_data,
)

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.mcp import server
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import issue_service_token

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class _LocalAPI:
    """Replace only the network hop; keep request encoding, auth and error translation."""

    def __init__(self, client):
        self.client = client

    def open(self, request, *, timeout):
        response = self.client.request(
            request.get_method(),
            request.selector,
            headers=dict(request.header_items()),
            content=request.data,
            follow_redirects=False,
        )
        body = BytesIO(response.content)
        if not response.is_success:
            raise HTTPError(
                request.full_url,
                response.status_code,
                response.reason_phrase,
                response.headers,
                body,
            )
        return addinfourl(body, response.headers, request.full_url, response.status_code)


class _Agent:
    def __init__(self, session, tools):
        self.session = session
        self.schemas = {tool.name: tool.inputSchema for tool in tools}
        self.calls = []

    async def __call__(self, name, *, error=None, **args):
        tool = f"blockwart.{name}"
        assert tool in self.schemas
        self.calls.append(tool)
        result = await self.session.call_tool(tool, args)
        payload = json.loads(result.content[0].text)
        assert result.isError is (error is not None), payload.get("error")
        if error is not None:
            assert payload["error"]["code"] == error
        return payload


@pytest.fixture
async def agent(root_client, root_state, monkeypatch):
    with root_state["session_factory"]() as session, transaction(session):
        token = issue_service_token(
            session, principal_id=root_state["scoped_id"], name="workflow", audience="mcp"
        )
    monkeypatch.delenv(server.API_TOKEN_FILE_ENV, raising=False)
    monkeypatch.setenv(server.API_TOKEN_ENV, token.value)
    monkeypatch.setenv("BLOCKWART_API_BASE_URL", "https://testserver")
    monkeypatch.setattr(server, "build_opener", lambda *_: _LocalAPI(root_client))
    async with create_connected_server_and_client_session(
        server.server, read_timeout_seconds=timedelta(seconds=10)
    ) as client:
        yield _Agent(client, (await client.list_tools()).tools)


def _grant(session, state, object_id, role):
    create_object_grant(
        session,
        principal_id=state["scoped_id"],
        object_id=object_id,
        role=role,
        scope=GrantScope.SELF,
    )


@pytest.fixture
def catalog(root_state):
    target = f"service:{SERVICE_ID}"
    with root_state["session_factory"]() as session, transaction(session):
        for obj in (
            _asset(
                EXISTING_REFERENCE_ID,
                kind="credential_reference",
                data={
                    "schema_version": 1,
                    "provider": "infisical",
                    "reference": {"path": "/apps/billing", "key": "API_KEY"},
                },
            ),
            _asset(SERVICE_ID, kind="service", summary="Before", data=_service_data()),
            _asset("billing-api-test", kind="service", summary="Sandbox"),
            _asset("ledger", kind="service"),
            _asset("reports", kind="service"),
            _asset("storage", kind="service"),
            _active_runbook("billing-health", applies_to=[target]),
            _active_runbook(
                "billing-change",
                applies_to=[target],
                risk_level="safe-change",
                change_fallback="no_rollback",
                change_fallback_rationale="Rebuild the read model from its source.",
            ),
            _runbook("billing-draft", applies_to=[target], risk_level="read-only"),
            _active_runbook("billing-sandbox", applies_to=["service:billing-api-test"]),
        ):
            upsert_object(session, obj)
            role = Role.EDITOR if obj.id == SERVICE_ID else Role.VIEWER
            _grant(session, root_state, obj.id, role)
        upsert_object(session, _asset("concealed", kind="service"))
        for source, destination in (
            (target, "service:ledger"),
            ("service:reports", "service:ledger"),
            ("service:concealed", "service:ledger"),
            ("service:ledger", "service:storage"),
        ):
            create_relationship(
                session, from_ref=source, relation_type="depends_on", to_ref=destination
            )


async def test_locate_preview_update_and_reject_stale_and_denied(agent, catalog):
    found = await agent("get_context", kind="service", q="billing-api")
    by_id = {obj["id"]: obj for obj in found["objects"]}
    assert by_id.keys() == {"billing-api", "billing-api-test"}
    target, peer = by_id["billing-api"], by_id["billing-api-test"]
    assert "write" in target["capabilities"] and "write" not in peer["capabilities"]
    contract = await agent(
        "describe_schema",
        kind=target["kind"],
        write_intent="blockwart.update_object",
        sections=["object_fields"],
    )
    assert contract["kinds"][0]["kind"] == target["kind"]
    fields = agent.schemas["blockwart.update_object"]["properties"]["object"]["properties"]

    def update(obj, summary):
        document = {key: obj[key] for key in fields}
        # Freshness is computed on read, not part of the stored provenance.
        document["provenance"] = {k: v for k, v in obj["provenance"].items() if k != "is_stale"}
        return {
            "object_id": obj["id"],
            "if_match": obj["etag"],
            "object": {**document, "summary": summary},
        }

    change = update(target, "Scheduled for review")
    preview = await agent("preview_object_update", **change)
    assert [entry["path"] for entry in preview["diff"]] == ["/summary"]
    await agent("update_object", **change)
    await agent("update_object", error="precondition_failed", **update(target, "Stale"))
    await agent("update_object", error="forbidden", **update(peer, "Denied"))
    ids = [target["id"], peer["id"]]
    saved, untouched = (await agent("get_object_contexts", object_ids=ids))["objects"]
    assert saved["etag"] == preview["expected_result_etag"]
    assert saved["summary"] == "Scheduled for review"
    for key in (*fields, "relationships"):
        if key != "summary":
            assert saved[key] == target[key]
        assert untouched[key] == peer[key]
    assert untouched["etag"] == peer["etag"]
    assert len(agent.calls) == 7


async def test_direct_service_impact_obeys_direction_and_visibility(agent, catalog):
    result = await agent("get_object_context", object_id="ledger")
    (ledger,) = result["objects"]
    affected = {
        edge["from_ref"]
        for edge in ledger["relationships"]
        if edge["relation_type"] == "depends_on" and edge["to_ref"] == ledger["ref"]
    }
    assert affected == {"service:billing-api", "service:reports"}
    assert ledger["dependencies"]["upstream"] == ["service:storage"]
    assert "concealed" not in json.dumps(result)
    assert len(agent.calls) == 1


async def test_follow_access_method_to_metadata_without_reference_content(agent, catalog):
    service = await agent("get_object_context", object_id="billing-api")
    methods = service["objects"][0]["data"]["access_methods"]
    ssh = next(method for method in methods if method["type"] == "ssh")
    (ref,) = ssh["credential_references"]
    detail = await agent("get_object_context", object_id=ref.split(":")[1])
    (credential,) = detail["objects"]
    assert credential["ref"] == ref == "credential_reference:billing-ssh-key"
    assert credential["data"]["provider"] == "infisical"
    assert "read_reference_content" not in credential["capabilities"]
    assert "reference" not in credential["data"]
    for marker in ("/apps/billing", "API_KEY"):
        assert marker not in json.dumps([service, detail])
    assert len(agent.calls) == 2


async def test_find_active_read_only_runbook_for_exact_service(agent, catalog):
    result = await agent(
        "get_context",
        kind="runbook",
        related_object="service:billing-api",
        runbook_status="active",
        runbook_risk="read-only",
    )
    (book,) = result["objects"]
    assert book["id"] == "billing-health"
    assert book["data"]["steps"][0]["id"] == "inspect"
    assert book["data"]["verification"][0]["id"] == "healthy"
    assert len(agent.calls) == 1


@pytest.fixture
def work(root_client, root_state):
    _create_project(root_client, root_state["owner_token"], "work", status="active")
    req = requirement(root_client, root_state)
    make(
        root_client,
        root_state,
        "Check deployment",
        assignee="QA",
        relations=[{"relation": "implements", "target_id": req["id"]}],
    )
    with root_state["session_factory"]() as session, transaction(session):
        _grant(session, root_state, "work", Role.EDITOR)


async def test_resume_task_link_blocker_and_retry_scoped_evidence(agent, work):
    (project,) = (await agent("get_context", kind="project", q="work", match="exact_ref"))[
        "objects"
    ]
    project_id = project["id"]
    existing = await agent("list_project_records", object_id=project_id, kind="item")
    (task,) = [r for r in existing["items"] if r["data"]["item_type"] == "task"]
    (req,) = [r for r in existing["items"] if r["id"] == task["data"]["relations"][0]["target_id"]]
    started = await agent(
        "act_on_project_record",
        object_id=project_id,
        record_id=task["short_code"],
        if_match=task["record_etag"],
        idempotency_key="resume-existing-task",
        action={"action": "patch", "changes": {"status": "in_progress"}},
    )
    assert started["record"]["id"] == task["id"]
    assert started["record"]["data"] == {**task["data"], "status": "in_progress"}

    async def create_once(etag, key, record):
        args = {
            "object_id": project_id,
            "if_match": etag,
            "idempotency_key": key,
            "record": record,
        }
        created = await agent("save_project_record", **args)
        retry = await agent("save_project_record", **args)
        assert not created["replayed"] and retry["replayed"]
        assert retry["record"]["id"] == created["record"]["id"]
        assert retry["etag"] == created["etag"]
        return created

    blocker_result = await create_once(
        started["etag"],
        "missing-test-environment",
        {"kind": "item", "title": "Await staging", "item_type": "blocker"},
    )
    blocker = blocker_result["record"]
    links = [*task["data"]["relations"], {"relation": "blocked_by", "target_id": blocker["id"]}]
    proof_result = await create_once(
        blocker_result["etag"],
        "component-test-run-7",
        {
            "kind": "item",
            "title": "Component test",
            "item_type": "evidence",
            "evidence": {
                "requirement_id": req["id"],
                "requirement_revision": req["requirement_revision"],
                "criteria": ["component"],
                "outcome": "pass",
                "subject": "Build 42",
                "scope": "Component only",
                "source_url": "https://example.test/runs/7",
                "observed_at": "2026-10-23T10:00:00Z",
            },
        },
    )
    proof = proof_result["record"]
    links.append({"relation": "informed_by", "target_id": proof["id"]})
    linked = await agent(
        "act_on_project_record",
        object_id=project_id,
        record_id=task["id"],
        if_match=started["record"]["record_etag"],
        idempotency_key="link-new-blocker",
        action={"action": "patch", "changes": {"relations": links}},
    )
    assert linked["record"]["id"] == task["id"]
    final = await agent("list_project_records", object_id=project_id, kind="item")
    records = {r["id"]: r for r in final["items"]}
    assert final["total"] == 4
    assert records.keys() == {task["id"], req["id"], blocker["id"], proof["id"]}
    saved = records[task["id"]]
    assert saved["data"]["assignee"] == "QA"
    assert saved["version"] == task["version"] + 2
    assert saved["context"]["blockers"]
    assert {(r["relation"], r["target_id"]) for r in saved["data"]["relations"]} == {
        ("implements", req["id"]),
        ("blocked_by", blocker["id"]),
        ("informed_by", proof["id"]),
    }
    proof_link = next(r for r in saved["data"]["relations"] if r["relation"] == "informed_by")
    assert proof_link["target_version"] == proof["version"]
    fulfillment = records[req["id"]]["context"]["fulfillment"]
    assert fulfillment["evidence_ids"] == [proof["id"]]
    assert fulfillment["passed"] == 1 and fulfillment["denominator"] == 2
    assert records[req["id"]]["context"]["assessment"] is None
    assert len(agent.calls) == 9
