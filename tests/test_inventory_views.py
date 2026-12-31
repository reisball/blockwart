"""Cross-channel inventory and equipment write checks with synthetic assets."""

import html
import json
import re

import pytest
from test_lab_inventory import _add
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
