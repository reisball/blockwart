"""Network category conflicts must not identify a concealed path endpoint."""

import pytest
from test_object_update_preview import (
    _auth,
    _object,
    preview_client,  # noqa: F401
    preview_state,  # noqa: F401
)

from blockwart.db.session import transaction
from blockwart.services.catalog import create_relationship, upsert_object


@pytest.mark.parametrize(
    ("category", "relation", "metadata"),
    [
        ("segment", "member_of", {"memberships": [{"kind": "overlay", "interface": "vpn0"}]}),
        ("router", "routes_via", {"routes": [{"destination": "192.0.2.0/24"}]}),
    ],
)
@pytest.mark.parametrize(("method", "suffix"), [("POST", "/update-preview"), ("PUT", "")])
def test_category_conflict_hides_path_endpoints(
    preview_client, preview_state, category, relation, metadata, method, suffix  # noqa: F811
):
    target = _object(
        "preview-network",
        kind="network",
        data={"schema_version": 1, "network": {"category": category}},
    )
    with preview_state["session_factory"]() as session, transaction(session):
        upsert_object(session, target)
        create_relationship(
            session,
            from_ref="service:preview-concealed",
            relation_type=relation,
            to_ref=f"network:{target.id}",
            metadata=metadata,
        )

    auth = _auth(preview_state)
    assert preview_client.get("/api/v1/objects/preview-concealed", headers=auth).status_code == 404
    path = f"/api/v1/objects/{target.id}"
    before = preview_client.get(path, headers=auth)
    assert before.status_code == 200
    payload = target.model_dump(mode="json")
    payload["data"]["network"]["category"] = "switch"
    response = preview_client.request(
        method, path + suffix, headers={**auth, "If-Match": before.headers["etag"]}, json=payload
    )

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "conflict"
    assert "preview-concealed" not in response.text
    assert target.id not in response.text
    after = preview_client.get(path, headers=auth)
    assert after.headers["etag"] == before.headers["etag"]
    assert after.json()["data"]["network"]["category"] == category
