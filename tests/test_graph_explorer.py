"""One real authorized snapshot per neighborhood; the client never merges results."""

# ruff: noqa: F811
import json
import re
import subprocess
from html import unescape
from uuid import uuid4

import pytest
from catalog_root_support import _grants_for, _login, root_client, root_state  # noqa: F401
from sqlalchemy import event, text
from test_graph_transactions import _asset
from test_impact_ui import api, chain  # noqa: F401
from test_mcp_agent_workflows import agent, anyio_backend  # noqa: F401

from blockwart.models import Relationship
from blockwart.services.access import revoke_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.graph_query import graph_relations
from blockwart.services.graph_walk import Walk
from blockwart.ui import graph_explorer
from blockwart.ui.i18n import load_catalog, supported_locales
from blockwart.ui.paths import STATIC_DIR

ROUTE = "/objects/graph/explore"


def _page(client, start="service:provider", **params):
    response = client.get(ROUTE, params={"start_ref": start, **params})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert {"Authorization", "Cookie"} <= set(response.headers["vary"].split(", "))
    return response.text


def _results(page):
    return re.findall('<h2 class="section-title">([^<]+)</h2>', page)


def _href(page, label):
    return unescape(re.search(r'href="([^"]+)" aria-label="' + re.escape(label) + '"', page)[1])


@pytest.mark.anyio
async def test_entry_expand_direction_and_api_parity(chain, root_client, root_state, agent):
    client = root_client
    for url, ref in [("/objects/h", "host:h"), ("/projects/p", "project:p")]:
        assert f'href="{ROUTE}?start_ref={ref}"' in client.get(url).text
    page = _page(client, "host:h")
    assert _results(page) == ["system:sys"] and "Incomplete result" in page
    assert 'data-relation="catalog.hosts"' in page and "Placement: hosts" in page
    assert "Expand to 2 hops" in page and 'href="/objects/h"' in page
    page = _page(client, direction="incoming", depth=2, layout="list")
    params = dict(
        start_ref="service:provider", direction="incoming", depth=2, max_nodes=13, max_paths=20
    )
    answer = api(client, root_state, **params)
    assert await agent("query_graph", **params) == answer
    assert _results(page) == [n["ref"] for n in answer["nodes"]]
    assert "Followed: service:provider" in page and "to service:consumer" in page
    assert "Recorded edge: service:consumer" in page and "(Reverse)" in page
    assert "Documented by: service:consumer" in page
    assert "Catalog reference to" in page and 'class="lane"' not in page
    assert _results(_page(client, relation="catalog.depends_on")) == ["service:consumer"]
    assert _results(_page(client, direction="outgoing")) == []
    assert "service:hidden" not in page
    assert "Keine sichtbaren Pfade" in _page(client, direction="outgoing", lang="de")
    for lang in supported_locales():
        assert all("graph." + relation in load_catalog(lang) for relation in graph_relations())


def test_revoked_selection_focus_and_revisit(chain, root_client, root_state):
    client = root_client
    initial = _page(client, depth=2)
    focus = _href(initial, "Start here: service:consumer")
    explain = _href(initial, "Explain paths: service:consumer")
    assert "depth=1" in focus and "depth=2" in explain
    assert 'id="selected"' in client.get(explain).text
    assert "<h1>service:consumer</h1>" in client.get(focus).text
    with root_state["session_factory"]() as session, session.begin():
        for grant in chain:
            assert revoke_object_grant(session, grant_id=grant)
    revisited = client.get(explain)
    assert revisited.status_code == 200
    assert revisited.text == _page(client, depth=2)
    assert 'id="selected"' not in revisited.text
    assert "consumer" not in revisited.text and "project:p" not in revisited.text
    assert "service:hidden" not in revisited.text and "Incomplete result" not in revisited.text
    for url in (focus, ROUTE + "?start_ref=service:hidden", ROUTE + "?start_ref=service:missing"):
        denied = client.get(url)
        assert denied.status_code == 404 and denied.json() == {"detail": "Catalog object not found"}
        assert denied.headers["cache-control"] == "private, no-store"


def test_cycle_and_equal_paths_explained_in_both_layouts(root_state, root_client):
    _login(root_client, root_state["owner_session"])
    with root_state["session_factory"]() as session, session.begin():
        for key in ("first", "left", "right", "end"):
            upsert_object(session, _asset(key), write_audit=False)
        session.flush()
        for source, target in [
            ("first", "left"),
            ("first", "right"),
            ("left", "end"),
            ("right", "end"),
            ("end", "first"),
        ]:
            session.add(
                Relationship(
                    from_ref="service:" + source,
                    relation_type="depends_on",
                    to_ref="service:" + target,
                )
            )
    for layout in ("map", "list"):
        page = _page(root_client, "service:first", direction="outgoing", depth=3, layout=layout)
        assert _results(page) == ["service:left", "service:right", "service:end"]
        assert "Incomplete result" not in page
        selected = root_client.get(_href(page, "Explain paths: service:end")).text
        highlight = selected.split('id="selected"', 1)[1]
        assert "Shortest paths: 2 · Hops: 2" in highlight
        assert "Path 2 in traversal order" in highlight
        assert "Recorded edge: service:left" in highlight
        assert "Recorded edge: service:right" in highlight
        assert 'href="/objects/end"' in highlight


def test_isolated_and_dense_render_request_budget(root_state, root_client):
    client = root_client
    assert client.get(ROUTE, follow_redirects=False).status_code == 303
    _login(client, root_state["owner_session"])
    isolated = _page(client, "host:existing-object")
    assert "No visible paths" in isolated and "Incomplete result" not in isolated
    assert len(isolated.encode()) < 12000
    with root_state["session_factory"]() as session, session.begin():
        upsert_object(session, _asset("hub"), write_audit=False)
        session.flush()
        session.execute(
            text("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, lifecycle, health, data_json)
            SELECT 'n'||i, md5(i::text), 'service', 'N', 'active', 'active', 'healthy', '{}'
            FROM generate_series(0,999) i
        """)
        )
        session.execute(
            text("""
            INSERT INTO relationships (from_ref, relation_type, to_ref)
            SELECT 'service:n'||i, 'depends_on','service:hub' FROM generate_series(0,999) i
        """)
        )
        engine = session.get_bind()
    statements = []

    def count(conn, cursor, statement, params, context, many):
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", count)
    try:
        page = _page(client, "service:hub")
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert not any(s == "SELECT catalog_objects.id FROM catalog_objects" for s in statements)
    assert (
        sum("/* graph-query */" in s and "LEFT JOIN project_records" in s for s in statements) == 1
    )
    assert _results(page) == sorted(f"service:n{i}" for i in range(1000))[:12]
    assert "Node limit reached" in page and page.count('class="lane"') == 12
    assert len(page.encode()) < 45000
    assert "service:n999" not in page
    assert 'src="https:' not in page
    assert _results(_page(client, "service:hub", layout="list")) == _results(page)
    for param in ("depth=4", "direction=invalid", "relation=unknown", "layout=invalid"):
        assert client.get(ROUTE + "?start_ref=service:hub&" + param).status_code == 422


def test_project_record_citation_pin_and_reused_project_id(chain, root_state, root_client):
    client = root_client
    _login(client, root_state["owner_session"])
    source, target = str(uuid4()), str(uuid4())
    with root_state["session_factory"]() as session, session.begin():
        for key, data in [
            (target, {}),
            (
                source,
                {
                    "relations": [
                        {"relation": "informed_by", "target_id": target, "target_version": 1}
                    ]
                },
            ),
        ]:
            session.execute(
                text("""
                INSERT INTO project_records
                  (id,project_instance_id,kind,data_json,version,created_at,updated_at)
                SELECT :key,instance_id,'item',:raw,1,now(),now() FROM catalog_objects WHERE id='p'
            """),
                {"key": key, "raw": json.dumps(data)},
            )
    page = _page(client, "project:p", relation="project.contains")
    assert source in page and target in page
    assert f"/projects/p/workspace/record/{source}" in page
    record = _page(client, "project:p", record_id=source, direction="outgoing", layout="list")
    steps = record.split('class="steps"')[1]
    assert "Informed by" in steps and "Linked version: 1" in steps
    assert "Operational dependency" not in steps and target in steps
    focus = _href(_page(client, "service:consumer"), "Start here: project:p")
    assert client.get(focus).status_code == 200
    with root_state["session_factory"]() as session, session.begin():
        for grant in _grants_for(session, "p"):
            assert revoke_object_grant(session, grant_id=grant.id)
        session.execute(text("DELETE FROM catalog_objects WHERE id='p'"))
        session.execute(
            text("""
            INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json)
            VALUES ('p','p2','project','Replacement','active','{}')
        """)
        )
    assert client.get(focus).status_code == 404
    assert "No visible paths" in _page(client, "project:p")


@pytest.mark.parametrize("reason", ["paths", "time", "work", "depth"])
def test_partial_is_never_an_empty_claim(chain, root_client, monkeypatch, reason):
    def partial(*args, **kwargs):
        assert kwargs["max_paths"] == 20 and kwargs["max_nodes"] == 13
        assert kwargs["depth"] == 3 and kwargs["timeout_ms"] == 2000
        return Walk((), (), (reason,))

    monkeypatch.setattr(graph_explorer, "query_graph", partial)
    page = _page(root_client, depth=3)
    assert "Incomplete result" in page and "No visible paths" not in page
    assert "Expand to" not in page and "impact.limit_" not in page


def test_navigation_discards_results_before_history_or_tab_restore():
    # The script needs no result cache, fetch, storage API or client-side path builder.
    script = """
        const vm = require("node:vm");
        const assert = require("node:assert/strict");
        const events = {};
        const watch = (name, fn) => {events[name] = fn};
        const calls = [];
        const main = {replaceChildren(){calls.push("clear")}};
        const back = {hidden:true, addEventListener:watch};
        const document = {
          referrer:"https://catalog.invalid/objects/graph/explore",
          querySelector: sel => sel === "main" ? main : back, addEventListener: watch,
        };
        vm.runInNewContext(require("node:fs").readFileSync(process.argv[1],"utf8"), {
          document, URL, window:{addEventListener:watch},
          history:{length:2, back(){calls.push("back")}},
          location:{origin:"https://catalog.invalid", reload(){calls.push("read")}},
        });
        events.pageshow();
        assert.equal(back.hidden,false);
        events.click();
        events.pagehide();
        events.pageshow();
        document.hidden=true;
        events.visibilitychange();
        document.hidden=false;
        events.visibilitychange();
        assert.deepEqual(calls,["back","clear","read","clear","read"]);
    """
    subprocess.run(["node", "-e", script, STATIC_DIR / "graph.js"], check=True, timeout=10)
