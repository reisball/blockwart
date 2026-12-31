"""Inventory paths to readable knowledge must not widen discover-only access."""

import json

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object


@pytest.mark.parametrize(
    ("kind", "data", "label"),
    [
        ("project", {"category": "implementation", "project_status": "planned"}, "Geplant"),
        ("runbook", {"approval_required": False, "runbook_status": "draft"}, "Entwurf"),
    ],
)
@pytest.mark.parametrize("role", [Role.DISCOVERER, Role.VIEWER])
def test_inventory_knowledge_paths(
    root_client, root_state, kind, data, label, role,  # noqa: F811
):
    with root_state["session_factory"].begin() as session:
        upsert_object(
            session,
            CatalogObjectIn(
                id="entry",
                label="Entry",
                kind=kind,
                summary="Summary for readers",
                data={"schema_version": 1, **data},
            ),
        )
        create_object_grant(
            session,
            principal_id=root_state["human_admin_id"],
            object_id="entry",
            role=role,
            scope=GrantScope.SELF,
        )
    _login(root_client, root_state["admin_session"])
    listing = root_client.get(f"/?kind={kind}&lang=de")
    preview = root_client.get("/objects/entry?inspector=1&lang=de")
    assert listing.status_code == preview.status_code == 200
    assert f'data-asset-ref="{kind}:entry"' in listing.text
    assert f'data-inspected="{kind}:entry"' in preview.text
    assert "data-edit-href" not in preview.text
    # The shell also translates the unrelated asset lifecycle "planned".
    # Check the displayed workflow status and the raw data sent to the browser.
    payload = listing.text.split("window.BLOCKWART_EXPLORER_ASSETS = ", 1)[1]
    assets, _ = json.JSONDecoder().raw_decode(payload)
    asset = assets[f"{kind}:entry"]
    if role == Role.DISCOVERER:
        assert "workspace_url" not in asset
        assert "data-workspace=" not in preview.text
        assert f"{kind}_status" not in asset
        assert "summary" not in asset
        assert "project_category" not in asset
    else:
        assert asset[f"{kind}_status"] == data[f"{kind}_status"]
        assert asset["workspace_url"] == f"/{kind}s/entry"
        assert f'data-workspace="/{kind}s/entry"' in preview.text
    for page in [listing, preview]:
        for fragment in [f'href="/{kind}s/entry"', "Summary for readers", f">{label}<"]:
            assert (fragment in page.text) == (role == Role.VIEWER)
    assert ('class="row-detail quick-preview"' in listing.text) == (role == Role.VIEWER)
