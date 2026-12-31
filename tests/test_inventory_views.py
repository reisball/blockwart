"""Cross-channel inventory and equipment write checks with synthetic assets."""

import html
import json
import re

import pytest
from test_lab_inventory import _add, _link
from test_ui import client, session_factory  # noqa: F401

from blockwart.mcp.server import call_tool
from blockwart.services.catalog import get_object


@pytest.fixture
def inventory(client, session_factory):  # noqa: F811
    with session_factory.begin() as s:
        _add(s, "tv-2", "host", labels=["manual", "role:tv", "room:Studio"])
        _add(s, "lab-app", endpoints=[
            {"type": "web", "url": "https://demo.example.test/public", "exposure": "public"},
            {"type": "api", "url": "http://app.example.test:8081/secret", "exposure": "lan"},
        ])
    return client


def test_exact_filters_browser_and_mcp(inventory):
    params = {"inventory": "endpoints", "exposure": "public", "q": "lab-app"}
    for proto, count in (("http", 0), ("https", 1)):
        params["protocol"] = proto
        doc = inventory.get("/", params=params)
        assert doc.status_code == 200
        tbody = doc.text.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
        assert tbody.count('data-asset-ref="service:lab-app"') == count
        assert ("demo.example.test/public" in tbody) is bool(count)
        assert "app.example.test" not in tbody

        def fetch(path, query):
            assert path == "/api/v1/inventory"
            assert query == params
            response = inventory.get(path, params=query)
            assert response.status_code == 200, response.text
            return response.json()

        result = call_tool("blockwart.get_inventory", params, fetcher=fetch)
        assert result["isError"] is False
        page = inventory.get("/api/agent/inventory", params=params).json()
        assert json.loads(result["content"][0]["text"]) == page
        assert page["count"] == page["total"] == count
        if count:
            assert page["results"][0]["ref"] == "service:lab-app"
            assert page["results"][0]["port"] == 443
    assert inventory.get("/api/v1/inventory?limit=51").status_code == 422
    assert inventory.get("/api/v1/inventory?exposur=public").status_code == 422


def test_page_and_return_query(inventory):
    path = "/api/v1/inventory?inventory=endpoints&q=lab-app&limit=1"
    first = inventory.get(path).json()
    assert first["next_offset"] == 1
    second = inventory.get(path + "&offset=1").json()
    assert second["next_offset"] is None
    assert second["results"][0]["id"] != first["results"][0]["id"]
    for room, hits in (("Studio", 1), ("Office", 0)):
        doc = inventory.get(f"/?inventory=assets&role=tv&room={room}")
        assert doc.text.count('data-asset-ref="host:tv-2"') == hits
    detail = inventory.get("/objects/tv-2?inventory=assets&role=tv&room=Studio")
    assert "inventory=assets&role=tv&room=Studio" in html.unescape(detail.text)


def test_edit_and_clear_without_overwriting_other_labels(inventory, session_factory):  # noqa: F811
    path = "/objects/tv-2"
    doc = inventory.get(path + "?edit=overview")
    assert 'name="equipment_role"' in doc.text
    etag = html.unescape(re.search(r'name="if_match" value="([^"]+)"', doc.text)[1])
    resp = inventory.post(path, data={"equipment_role": "speaker"}, follow_redirects=False)
    assert resp.status_code == 303, resp.text[:200]
    with session_factory() as s:
        assert get_object(s, "tv-2").data["labels"] == [
            "manual", "room:Studio", "role:speaker"
        ]
    resp = inventory.post(path, data={"if_match": etag, "equipment_room": "Other"})
    assert resp.status_code in {409, 412}
    resp = inventory.post(path, data={"equipment_role": ""}, follow_redirects=False)
    assert resp.status_code == 303
    with session_factory() as s:
        assert get_object(s, "tv-2").data["labels"] == ["manual", "room:Studio"]


def test_outside_keeps_backend_on_the_rule_not_as_a_public_row(
    inventory, session_factory,  # noqa: F811
):
    with session_factory.begin() as s:
        _add(s, "mapped", endpoints=[
            {"type": "web", "id": "public", "url": "https://cdn.example.test/",
             "exposure": "public"},
            {"type": "web", "id": "private", "url": "http://origin.example.test:8082/data",
             "exposure": "lan"},
        ], publications=[{
            "public_endpoint_id": "public", "backend_endpoint_id": "private",
            "match_path": "/photos", "rewrite_path": "/data", "tls": "terminate",
        }])
        for proxy in ("front-1", "front-2"):
            _add(s, proxy)
            _link(s, "service:" + proxy, "exposes", "service:mapped")
    query = "?inventory=endpoints&exposure=public&q=mapped"
    payload = inventory.get("/api/v1/inventory" + query).json()
    assert payload["total"] == 1
    row, = payload["results"]
    assert row["proxy_candidates"] == ["service:front-1", "service:front-2"]
    mapping, = row["publications"]
    assert mapping["backend"]["host"] == "origin.example.test"
    assert mapping["backend"]["exposure"] == "lan"
    assert mapping["backend"]["port"] == 8082
    doc = inventory.get("/" + query).text.split("<tbody>")[1].split("</tbody>")[0]
    assert doc.count("data-endpoint-id=") == 1
    for bit in ("/photos", "origin.example.test:8082/data", "terminate", "front-1", "front-2"):
        assert bit in doc
    assert inventory.get("/api/v1/inventory" + query + "&port=8082").json()["total"] == 0


def test_device_kind_change_keeps_role_and_room(inventory, session_factory):  # noqa: F811
    with session_factory.begin() as s:
        _add(s, "convert", "device", device={"category": "other"}, labels=["role:speaker"])
    response = inventory.post("/objects/convert", data={
        "kind": "host", "equipment_role": "tv", "equipment_room": "Studio",
    }, follow_redirects=False)
    assert response.status_code == 303
    with session_factory() as s:
        stored = get_object(s, "convert")
        assert stored.kind == "host"
        assert stored.data["labels"] == ["role:tv", "room:Studio"]


def test_stale_equipment_draft_stays_on_submitted_revision(inventory):
    path = "/objects/tv-2"
    doc = inventory.get(path + "?edit=overview")
    tag = html.unescape(re.search(r'name="if_match" value="([^"]+)"', doc.text)[1])
    response = inventory.post(path, data={"equipment_role": "speaker"}, follow_redirects=False)
    assert response.status_code == 303
    rejected = inventory.post(path, data={
        "if_match": tag, "equipment_role": "desktop", "equipment_room": "Test & Lab",
    })
    assert rejected.status_code in {409, 412}
    form = rejected.text.split('name="equipment_role"', 1)
    assert 'value="desktop"' in form[1] and 'value="Test &amp; Lab"' in form[1]
    assert html.unescape(form[0].rsplit('name="if_match" value="', 1)[1].split('"')[0]) == tag


@pytest.mark.parametrize("language, title, outside", [
    ("en", "Exposure", "Public"), ("de", "Erreichbarkeit", "Öffentlich"),
])
def test_documented_exposure_in_detail(inventory, language, title, outside):
    response = inventory.get("/objects/lab-app", params={"lang": language})
    assert response.status_code == 200
    table = response.text.split('id="endpoints-title"', 1)[1].split("</table>", 1)[0]
    assert f"<th>{title}</th>" in table
    assert f"<td>{outside}</td>" in table and "<td>LAN</td>" in table
