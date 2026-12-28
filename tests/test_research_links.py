"""One comparison, two citing projects. All fixtures are local and synthetic."""

# ruff: noqa: F811 -- imported pytest fixtures
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from instance_support import replace_instance
from sqlalchemy import text
from test_project_records import _auth, _browser, _create_project, _etag, _save
from test_project_research import API, body, mcp, page, study  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.services import research_links
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.commands import CommandConflict
from blockwart.services.identity import issue_service_token


def path(project="work"):
    return f"/api/v1/projects/{project}/workspace/research-links"


def command(source, home=None, **extra):
    target = {"home_record_id": home["id"]} if home else {}
    return {
        "kind": "research_link",
        "source_project_id": "work",
        "source_record_id": source["id"],
        "source_version": source["version"],
        "relation": "cite",
        "preview": False,
        **target,
        **extra,
    }


def send(c, s, project, payload, *, key=None, etag=None, token=None):
    token = token or s["owner_token"]
    return c.post(
        path(project),
        json=payload,
        headers={
            **_auth(token),
            "If-Match": etag or _etag(c, s, project, token),
            "Idempotency-Key": key or uuid4().hex,
        },
    )


def links(c, s, record, *, project="work", direction="incoming", token=None, **params):
    return c.get(
        f"{path(project)}/{record['id']}",
        params={"direction": direction, **params},
        headers=_auth(token or s["owner_token"]),
    )


def grant(s, project, role=Role.VIEWER):
    with s["session_factory"]() as session:
        g = create_object_grant(
            session,
            object_id=project,
            principal_id=s["scoped_id"],
            role=role,
            scope=GrantScope.SELF,
        )
        key = g.id
        session.commit()
        return key


def revoke(s, key):
    with s["session_factory"]() as session:
        assert revoke_object_grant(session, grant_id=key)
        session.commit()


@pytest.fixture
def shared(study):
    c, s = study
    subject = page(c, s, "Prototype A", body("subject"))
    matrix = page(
        c,
        s,
        "Confidential capture matrix",
        body("comparison", criteria=["Free sentence", "Independent review"]),
        subject,
    )
    clients = {}
    for project in ("portal", "evaluation"):
        _create_project(c, s["owner_token"], project)
        clients[project] = _save(
            c,
            s,
            {"kind": "page", "title": f"{project} choice", "body": "Local rationale only."},
            project=project,
        ).json()["record"]
    return c, s, matrix, clients


def cite_both(c, s, matrix, clients):
    for project, row in clients.items():
        made = send(c, s, project, command(matrix, row))
        assert made.status_code == 200, made.text
        assert made.json()["home"]["version"] == 1


def test_two_projects_one_canonical_comparison_and_immutable_version(shared):
    c, s, matrix, clients = shared
    before = _etag(c, s)
    cite_both(*shared)
    assert _etag(c, s) == before
    one = links(c, s, matrix, limit=1)
    assert "no-store" in one.headers["cache-control"]
    cursor = one.json()["next_cursor"]
    assert cursor
    two = links(c, s, matrix, limit=1, cursor=cursor).json()
    assert two["next_cursor"] is None
    assert {i["home"]["project_id"] for i in one.json()["items"] + two["items"]} == set(clients)
    assert links(c, s, matrix, version=1, cursor=cursor).status_code == 400
    assert links(c, s, matrix, direction="outgoing", cursor=cursor).status_code == 400
    assert links(c, s, matrix, limit=51).status_code == 422
    assert not any(i["needs_review"] for i in links(c, s, matrix).json()["items"])
    updated = _save(
        c,
        s,
        {**matrix["data"], "title": "New assessment", "lifecycle": "superseded"},
        record_id=matrix["id"],
    )
    assert updated.is_success, updated.text
    result = links(c, s, matrix, version=1).json()
    assert len(result["items"]) == 2 and not links(c, s, matrix, version=2).json()["items"]
    for item in result["items"]:
        project = item["home"]["project_id"]
        row = clients[project]
        assert item["needs_review"] and item["source"] == {
            "project_id": "work",
            "record_id": matrix["id"],
            "title": matrix["data"]["title"],
            "version": 1,
            "current_version": 2,
            "current_title": "New assessment",
            "current_lifecycle": "superseded",
        }
        assert links(c, s, row, project=project, direction="outgoing").json()["items"] == [item]
        # An unrelated old-client edit neither receives nor removes the edge.
        response = _save(
            c,
            s,
            {"kind": "page", "title": "Edited", "body": "Same purpose"},
            project=project,
            record_id=row["id"],
        )
        assert response.is_success and matrix["id"] not in response.text
        home = links(c, s, row, project=project, direction="outgoing").json()["items"][0]["home"]
        assert home["version"] == 1 and home["current_version"] == 2
        assert home["title"] == row["data"]["title"] and home["current_title"] == "Edited"


def test_hidden_peer_does_not_affect_window_search_history_or_replay(shared):
    c, s, matrix, clients = shared
    reader = s["scoped_token"]
    grant(s, "portal", Role.EDITOR)
    key, etag = uuid4().hex, _etag(c, s, "portal", reader)
    payload = command(matrix, clients["portal"])

    def issue(data):
        return send(c, s, "portal", data, token=reader, key=key, etag=etag)

    # Compare complete envelopes with the same caller-supplied correlation id.
    c.headers["X-Correlation-ID"] = str(uuid4())
    hidden = issue({**payload, "preview": True})
    absent = issue({**payload, "preview": True, "source_project_id": "missing"})
    del c.headers["X-Correlation-ID"]
    assert hidden.status_code == absent.status_code == 404 and hidden.json() == absent.json()
    read_grant = grant(s, "work")
    assert issue({**payload, "preview": True}).is_success
    assert issue(payload).is_success and issue(payload).json()["replayed"]
    visible = links(c, s, matrix, token=reader, limit=1).json()
    assert len(visible["items"]) == 1 and visible["next_cursor"] is None
    assert send(c, s, "evaluation", command(matrix, clients["evaluation"])).is_success
    assert links(c, s, matrix, token=reader, limit=1).json() == visible
    assert links(c, s, clients["evaluation"], project="evaluation", token=reader).status_code == 404
    other = grant(s, "evaluation")
    cursor = links(c, s, matrix, token=reader, limit=1).json()["next_cursor"]
    assert cursor
    revoke(s, other)
    assert links(c, s, matrix, token=reader, cursor=cursor).status_code == 400
    assert links(c, s, matrix, token=reader).json() == visible
    revoke(s, read_grant)
    assert issue(payload).status_code == 404
    assert links(c, s, matrix, token=reader).status_code == 404
    outgoing = links(c, s, clients["portal"], project="portal", direction="outgoing", token=reader)
    assert outgoing.json() == {"items": [], "next_cursor": None}
    for url in (
        "/api/v1/workspace/search?q=Confidential",
        "/api/v1/projects/portal/workspace/search?q=Confidential",
        "/api/v1/projects/portal/workspace/history/" + clients["portal"]["id"],
        "/api/v1/objects/portal/audit-events?include_total=true",
    ):
        response = c.get(url, headers=_auth(reader))
        assert response.is_success, response.text
        assert "Confidential capture" not in response.text and matrix["id"] not in response.text
        assert "project_research_link" not in response.text and "project:work" not in response.text
    assert issue({**payload, "preview": True}).status_code == 404


@pytest.mark.parametrize("project", ["work", "portal"])
def test_public_id_reuse_never_rebinds(project, shared):
    c, s, matrix, clients = shared
    cite_both(*shared)
    with s["session_factory"]() as session:
        replace_instance(session, project)
        session.commit()
    outgoing = links(c, s, clients["portal"], project="portal", direction="outgoing")
    incoming = links(c, s, matrix)
    if project == "work":
        assert incoming.status_code == 404 and outgoing.json()["items"] == []
    else:
        assert outgoing.status_code == 404
        assert [i["home"]["project_id"] for i in incoming.json()["items"]] == ["evaluation"]
    assert send(c, s, "portal", command(matrix, clients["portal"])).status_code == 404


def test_idea_preview_explicit_target_retry_and_no_automatic_assignment(shared):
    c, s, matrix, clients = shared
    idea = page(c, s, "Independent contribution", body("idea"))
    data = command(idea, relation="promote", new_task_title="Check feasibility")
    preview = {k: v for k, v in data.items() if k != "preview"}
    key, etag = uuid4().hex, _etag(c, s, "portal")
    assert (
        send(
            c, s, "portal", command(matrix, relation="promote", new_task_title="Wrong")
        ).status_code
        == 422
    )
    assert (
        send(c, s, "portal", command(idea, clients["portal"], relation="promote")).status_code
        == 422
    )
    result = send(c, s, "portal", preview, etag=etag, key=key)
    assert result.is_success, result.text
    assert result.json()["preview"] and result.json()["home"] is None
    assert result.json()["source"]["record_id"] == idea["id"]
    assert _etag(c, s, "portal") == etag and not links(c, s, idea).json()["items"]

    def apply(_):
        return send(c, s, "portal", data, etag=etag, key=key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(apply, range(2)))
    assert a.is_success and b.is_success, (a.text, b.text)
    assert a.json()["home"] == b.json()["home"] and a.json()["replayed"] != b.json()["replayed"]
    task = a.json()["home"]["record_id"]
    assert send(c, s, "portal", data).status_code == 409
    assert (
        send(c, s, "portal", {**data, "new_task_title": "Other"}, key=key, etag=etag).status_code
        == 409
    )
    assert links(c, s, idea).json()["items"][0]["created_task"]
    tasks = c.get("/api/v1/projects/portal/workspace/item", headers=_auth(s["owner_token"])).json()
    assert tasks["total"] == 1 and tasks["items"][0]["id"] == task
    assert tasks["items"][0]["data"]["title"] == "Check feasibility"
    assert not tasks["items"][0]["data"]["assignee"]
    assert (
        c.get(API + "/record/" + idea["id"], headers=_auth(s["owner_token"])).json()["version"] == 1
    )
    existing = _save(
        c,
        s,
        {"kind": "item", "title": "Do not build", "item_type": "decision"},
        project="evaluation",
    ).json()["record"]
    linked = send(c, s, "evaluation", command(idea, existing, relation="promote"))
    assert linked.is_success and linked.json()["home"]["record_id"] == existing["id"]
    assert len(links(c, s, idea).json()["items"]) == 2


def test_late_failure_rolls_back_both_receipts_task_audit_and_edge(shared, monkeypatch):
    c, s, _, _ = shared
    idea = page(c, s, "Synthetic", body("idea"))
    payload = command(idea, relation="promote", new_task_title="Intentional")
    key, etag = uuid4().hex, _etag(c, s, "portal")

    def counts():
        with s["session_factory"]() as db:
            return tuple(
                db.scalar(text(f"SELECT count(*) FROM {table}"))
                for table in (
                    "project_records",
                    "project_record_versions",
                    "project_research_links",
                    "audit_events",
                    "idempotency_records",
                )
            )

    def fail(*args, **kwargs):
        raise CommandConflict("Synthetic interruption after insert")

    before = counts()
    with monkeypatch.context() as patch:
        patch.setattr(research_links, "add_audit_event", fail)
        result = send(c, s, "portal", payload, key=key, etag=etag)
        assert result.status_code == 409 and "Synthetic interruption" in result.text
    assert counts() == before and _etag(c, s, "portal") == etag
    assert send(c, s, "portal", payload, key=key, etag=etag).is_success
    assert send(c, s, "portal", payload, key=key, etag=etag).json()["replayed"]


def test_authority_record_kinds_and_stale_preview(shared):
    c, s, matrix, clients = shared
    reader = s["scoped_token"]
    grant(s, "portal")
    grant(s, "work")
    payload = command(matrix, clients["portal"])
    assert send(c, s, "portal", payload, token=reader).status_code == 403
    assert send(c, s, "portal", {**payload, "preview": True}, token=reader).status_code == 403
    assert send(c, s, "portal", {**payload, "source_version": 99}).status_code == 404
    assert send(c, s, "portal", {**payload, "source_record_id": "PAGE-1"}).status_code == 422
    assert send(c, s, "work", command(matrix, matrix)).status_code == 422
    etag = _etag(c, s, "portal")
    assert send(c, s, "portal", {**payload, "preview": True}, etag=etag).is_success
    _save(c, s, {"kind": "item", "title": "Unrelated"}, project="portal").raise_for_status()
    assert send(c, s, "portal", payload, etag=etag).status_code == 412
    assert links(c, s, matrix).json()["items"] == []


def test_changed_external_basis_surfaces_affected_answer_without_rewriting_it(study):
    from test_project_experiments import answer_fields, source
    from test_project_management import act, read

    c, s = study
    _create_project(c, s["owner_token"], "evidence", category="research")
    claim = page(c, s, "Frontal alone", body("hypothesis", scope="Two passages"))
    premise = source(c, s, "Paired evaluation")
    answer = page(
        c, s, "Narrow conclusion", body("answer", **answer_fields(premise)), claim, premise
    )
    before = read(c, s, answer)
    external = _save(
        c,
        s,
        {"kind": "page", "title": "External protocol", "body": premise["data"]["body"]},
        project="evidence",
    ).json()["record"]
    payload = command(external, answer, source_project_id="evidence")
    assert send(c, s, "work", payload).is_success
    assert _save(
        c,
        s,
        {**external["data"], "title": "Corrected protocol"},
        record_id=external["id"],
        project="evidence",
    ).is_success
    backlinks = links(c, s, external, project="evidence", version=1).json()
    (affected,) = backlinks["items"]
    assert affected["needs_review"] and affected["home"]["record_id"] == answer["id"]
    assert affected["source"]["current_title"] == "Corrected protocol"
    assert read(c, s, answer) == before
    assert act(c, s, answer, changes={"title": "Scope clarified"}).is_success
    historical = links(c, s, answer, direction="outgoing", version=1).json()["items"][0]
    assert historical["home"]["title"] == "Narrow conclusion"
    assert historical["home"]["current_title"] == "Scope clarified"
    assert links(c, s, answer, direction="outgoing", version=2).json()["items"] == []


def test_original_graph_keeps_old_clients_and_declines_extension_until_upgrade(shared):
    c, s, matrix, clients = shared
    with s["session_factory"]() as session:
        session.execute(text("DROP TABLE project_research_links"))
        session.execute(text("DROP FUNCTION graph_check_research_instances()"))
        session.commit()
    assert c.get(API + "/record/" + matrix["id"], headers=_auth(s["owner_token"])).is_success
    etag = _etag(c, s, "portal")
    for result in (
        links(c, s, matrix),
        send(c, s, "portal", command(matrix, clients["portal"], preview=True)),
        send(c, s, "portal", command(matrix, clients["portal"])),
    ):
        assert result.status_code == 409 and "upgrade" in result.text
    assert _etag(c, s, "portal") == etag
    _browser(c, s)
    page_url = "/projects/work/workspace/research-links/" + matrix["id"]
    result = c.get(page_url + "?lang=de")
    assert result.status_code == 409 and "Datenbank-Upgrade" in result.text


def test_same_mcp_reader_loses_peer_after_revocation(shared):
    c, s, matrix, clients = shared
    cite_both(*shared)
    grant(s, "portal")
    approval = grant(s, "work")
    with s["session_factory"]() as session, session.begin():
        token = issue_service_token(
            session, principal_id=s["scoped_id"], name="link-reader", audience="mcp"
        ).value

    def outgoing():
        return mcp(
            c,
            {"owner_mcp_token": token},
            "get_project_record",
            object_id="portal",
            record_id=clients["portal"]["id"],
            link_direction="outgoing",
        )

    (link,) = outgoing()["items"]
    assert link["source"]["title"] == matrix["data"]["title"]
    incoming = mcp(
        c,
        {"owner_mcp_token": token},
        "get_project_record",
        record_id=matrix["id"],
        link_direction="incoming",
        limit=1,
    )
    assert incoming == {"items": [link], "next_cursor": None}
    revoke(s, approval)
    assert outgoing() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize(("channel", "root"), [("rest", "body"), ("mcp", "record")])
def test_link_diagnostics_distinguish_fields_without_reflecting_input(study, channel, root):
    import asyncio
    import json

    from blockwart.mcp.server import handle_call_tool

    c, s = study
    fields = {
        "source_project_id",
        "source_record_id",
        "source_version",
        "home_record_id",
        "new_task_title",
        "preview",
    }
    marker = "private-link-value"
    unknown = "unpublished_link_key"
    payload = {
        "kind": "research_link",
        "relation": "cite",
        **{field: [marker] for field in fields},
        unknown: marker,
    }
    if channel == "rest":
        response = send(c, s, "work", payload)
        assert response.status_code == 422
        raw = response.text
    else:
        args = {
            "object_id": "work",
            "if_match": _etag(c, s),
            "idempotency_key": uuid4().hex,
            "record": payload,
        }
        result = asyncio.run(handle_call_tool("blockwart.save_project_record", args))
        assert result.isError
        raw = result.content[0].text
    assert marker not in raw and unknown not in raw
    details = json.loads(raw)["error"]["details"]
    assert {d["location"] for d in details} == {root} | {f"{root}.{field}" for field in fields}
