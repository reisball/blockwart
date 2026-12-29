import json

from test_principal_admin_api import _auth, _object
from test_principal_admin_api import principal_admin_api_client as principal_admin_api_client
from test_principal_admin_api import principal_admin_api_state as principal_admin_api_state

from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.mcp.server import call_tool
from blockwart.models import Principal
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services import principal_management
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_service_account, issue_service_token


def _lookup(client, state, principal_id):
    headers = _auth(state["tokens"]["admin"])

    def fetch(path, params):
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200
        assert response.headers["etag"] == response.json()["principal"]["etag"]
        return response.json()

    def read(**params):
        result = call_tool(
            "blockwart.get_admin_principal",
            {
                "principal_id": principal_id,
                **params,
            },
            fetcher=fetch,
        )
        assert not result["isError"]
        return json.loads(result["content"][0]["text"])

    return read


def test_exact_metadata_is_independent_of_grant_count(
    principal_admin_api_client, principal_admin_api_state, monkeypatch
):
    client = principal_admin_api_client
    state = principal_admin_api_state
    with state["session_factory"].begin() as session:
        session.get(Principal, state["api_admin_id"]).catalog_role = CatalogRole.CATALOG_OWNER
        target = create_service_account(session, login="large.account", display_name="Large")
        target_id = target.id
        principal = session.get(Principal, target_id)
        principal.catalog_role = CatalogRole.CATALOG_VIEWER
        principal.project_creator = True
        issue_service_token(session, principal_id=target_id, name="not-part-of-metadata")
    read = _lookup(client, state, target_id)
    before = read(projection="metadata")
    empty = read()
    assert not empty["direct_grants"] and empty["service_tokens"]
    assert before == {
        "principal": empty["principal"],
        "global_authorities": empty["global_authorities"],
        "assignments": "not_requested",
    }
    assert len(before["global_authorities"]) == 2
    with state["session_factory"].begin() as session:
        for i in range(201):
            key = f"large-{i}"
            upsert_object(session, _object(key))
            create_object_grant(
                session,
                object_id=key,
                principal_id=target_id,
                role=Role.OWNER,
                scope=GrantScope.SUBTREE,
            )
        upsert_object(
            session,
            CatalogObjectIn(
                id="child",
                kind="system",
                label="Child",
                data={"schema_version": 1},
                lifecycle="active",
                health="healthy",
            ),
        )
        create_relationship(
            session, from_ref="host:large-0", relation_type="hosts", to_ref="system:child"
        )
        create_object_grant(
            session,
            object_id="child",
            principal_id=target_id,
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    full = read()
    assert len(json.dumps(full)) > 64_000 and len(full["direct_grants"]) == 202
    child = next(a for a in full["effective_access"] if a["object_id"] == "child")
    assert len(child["sources"]) == 2
    assert full["principal"] == before["principal"]
    assert full["global_authorities"] == before["global_authorities"]

    def unexpected(*args, **kwargs):
        raise AssertionError("expanded inventory")

    for name in ("policy_for_principal", "_token_view", "DirectPrincipalGrantView"):
        monkeypatch.setattr(principal_management, name, unexpected)
    assert read(projection="metadata") == before


def test_metadata_does_not_change_visibility_or_authority(
    principal_admin_api_client, principal_admin_api_state
):
    client = principal_admin_api_client
    state = principal_admin_api_state
    target_id = state["target_id"]
    path = "/api/v1/admin/principals/" + target_id
    headers = _auth(state["tokens"]["admin"])
    for endpoint in (path, "/api/v1/admin/principals/absent"):
        assert (
            client.get(
                endpoint,
                params={"projection": "metadata"},
                headers=_auth(state["tokens"]["non_admin"]),
            ).status_code
            == 403
        )
    assert (
        client.get(
            "/api/v1/admin/principals/absent", params={"projection": "metadata"}, headers=headers
        ).status_code
        == 404
    )
    read = _lookup(client, state, target_id)
    full = read()
    assert [row["object_id"] for row in full["direct_grants"]] == ["api-visible"]
    assert read(projection="full") == full
    with state["session_factory"].begin() as session:
        target = session.get(Principal, target_id)
        target.active = False
        target.project_creator = True
    assert not read(projection="metadata")["principal"]["active"]
    assert read(projection="metadata")["global_authorities"] == read()["global_authorities"] == []


def test_compare_own_direct_grants_only_for_same_identity_and_scope(
    principal_admin_api_client,
    principal_admin_api_state,
):
    client, state = principal_admin_api_client, principal_admin_api_state
    me = state["api_admin_id"]
    with state["session_factory"].begin() as session:
        session.get(Principal, me).catalog_role = CatalogRole.CATALOG_OWNER
        create_object_grant(
            session,
            object_id="api-visible",
            principal_id=me,
            role=Role.OWNER,
            scope=GrantScope.SELF,
        )
    headers = _auth(state["tokens"]["admin"])
    path = "/api/v1/admin/principals/" + me
    details = client.get(path, headers=headers).json()
    metadata = client.get(path, headers=headers, params={"projection": "metadata"}).json()
    assert metadata["global_authorities"] == details["global_authorities"]
    assert metadata["global_authorities"][0]["source"] == "catalog_owner"

    def all_pages(url, key, **params):
        rows = []
        while True:
            page = client.get(url, headers=headers, params={**params, "limit": 1}).json()
            rows.extend(page[key])
            if not page["next_cursor"]:
                return rows
            params["cursor"] = page["next_cursor"]

    direct = all_pages(path + "/assignments", "direct_grants", assignment_type="direct")
    effective = all_pages(path + "/assignments", "effective_access", assignment_type="effective")
    assert direct == details["direct_grants"]
    assert len([r for r in effective if r["object_id"] == "api-visible"]) == 2
    own = all_pages("/api/v1/auth/me/direct-grants", "items", role="owner")
    assert (
        {(r["target_id"], r["scope"]) for r in own}
        == {(r["object_id"], r["scope"]) for r in direct if r["role"] == "owner"}
        == {("api-visible", "self")}
    )
