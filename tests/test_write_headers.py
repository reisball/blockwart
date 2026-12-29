"""One matrix for generated v1 headers and the corresponding HTTP omissions."""

from fastapi.testclient import TestClient

from blockwart.config import Settings
from blockwart.domain.auth import CatalogRole, GrantScope, PlatformRole, Role
from blockwart.main import create_app
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import (
    create_human_principal,
    create_service_account,
    issue_browser_session,
    issue_service_token,
)
from blockwart.ui.security import AUTH_CSRF_COOKIE_NAME, AUTH_SESSION_COOKIE_NAME

WEB_PASSWORD = "temporary-test-value"
MATCH = {"if-match": 428}
KEY = {"idempotency-key": 400}
BOTH = MATCH | KEY
BROWSER = MATCH | {"x-csrf-token": 403}
ADMIN = "/admin/principals/{principal_id}"
OBJ = "/objects/{object_id}"
PROJECT = "/projects/{object_id}"
WORK = PROJECT + "/workspace"
ITEM = {"kind": "item", "title": "Check result"}
LEGACY = {"field": "next_actions", "index": 0, "text": "Verify"}
HOST = {"kind": "host", "id": "host", "label": "Host", "data": {"schema_version": 1}}
RENAME = {"new_label": "New host"}
EDGE = {"from_ref": "host:host", "relation_type": "related_to", "to_ref": "service:service"}
GRANT = {"role": "editor", "scope": "self"}
ADMIN_GRANT = {**GRANT, "object_id": "host"}


def _operations(target="target"):
    device = {
        "id": "adapter",
        "kind": "device",
        "label": "Adapter",
        "data": {"schema_version": 1, "device": {"category": "adapter"}},
    }
    reference = {
        "id": "reference",
        "kind": "credential_reference",
        "label": "Reference",
        "data": {"schema_version": 1},
    }
    link = {
        "kind": "research_link",
        "relation": "promote",
        "source_project_id": "source",
        "source_record_id": "01234567-89ab-cdef-0123-456789abcdef",
        "source_version": 1,
        "new_task_title": "Check result",
    }
    principal = {"display_name": "Updated", "active": True, "platform_role": None}
    return [
        ("put", ADMIN, MATCH, principal),
        ("post", ADMIN + "/catalog-role", BROWSER, {"catalog_role": "catalog_viewer"}),
        ("post", ADMIN + "/project-creator", BROWSER, {"project_creator": True}),
        ("post", ADMIN + "/grants", MATCH, ADMIN_GRANT),
        ("put", ADMIN + "/grants/{grant_id}", MATCH, ADMIN_GRANT),
        ("delete", ADMIN + "/grants/{grant_id}", MATCH, None),
        ("post", ADMIN + "/password", MATCH, {"new_password": "temporary-test-value"}),
        ("post", ADMIN + "/tokens", BOTH, {"name": "new"}),
        ("post", ADMIN + "/tokens/rotate", BOTH, {"name": "existing"}),
        ("delete", ADMIN + "/tokens/{token_name}", MATCH, None),
        ("post", "/roots", KEY, {**HOST, "id": "root"}),
        ("post", "/objects/{parent_id}/attached-devices", KEY, {"device": device}),
        ("post", "/objects/{parent_id}/children", KEY, {**HOST, "id": "child", "kind": "system"}),
        (
            "post",
            "/objects/{service_id}/credential-references",
            BOTH,
            {"access_method_index": 0, "credential_reference": reference},
        ),
        ("delete", OBJ, MATCH, None),
        ("put", OBJ, MATCH, HOST),
        ("post", OBJ + "/service-version", MATCH, {"running_version": "2.0"}),
        ("post", OBJ + "/service-version-preview", MATCH, {"running_version": "2.0"}),
        ("post", OBJ + "/update-preview", MATCH, HOST),
        ("post", OBJ + "/rename", MATCH, RENAME),
        ("post", OBJ + "/rename-preview", MATCH, RENAME),
        ("post", OBJ + "/access/adoption", MATCH, {"principal_id": target}),
        ("post", OBJ + "/access/grants", MATCH, {**GRANT, "principal_id": target}),
        ("put", OBJ + "/access/grants/{grant_id}", MATCH, GRANT),
        ("delete", OBJ + "/access/grants/{grant_id}", MATCH, None),
        ("post", OBJ + "/comments", KEY, {"body": "Test"}),
        ("post", OBJ + "/relationships", MATCH, EDGE),
        ("delete", OBJ + "/relationships", MATCH, EDGE),
        ("post", PROJECT + "/chronology", KEY, {"kind": "note", "body": "Test"}),
        ("post", WORK + "/actions/{record_id}", BOTH, {"action": "comment", "body": "Test"}),
        ("post", WORK + "/research-links", BOTH, link),
        ("post", WORK + "/import-legacy", BOTH, LEGACY),
        ("post", WORK + "/{kind}", BOTH, ITEM),
        ("put", WORK + "/{kind}/{record_id}", BOTH, ITEM),
    ]


def test_openapi_declares_non_null_mandatory_write_headers():
    paths = create_app(Settings()).openapi()["paths"]
    expected = {
        (method, "/api/v1" + path, name)
        for method, path, required, _ in _operations()
        for name in required
    }
    # The omission matrix exercises new writes. Completed token operations
    # additionally allow a receipt lookup without the original revision.
    replay_optional = {
        ("post", "/api/v1" + ADMIN + suffix, "if-match")
        for suffix in ("/tokens", "/tokens/rotate")
    }
    expected -= replay_optional
    optional = replay_optional | {
        ("put", "/api/v1" + OBJ, "if-links-match"),
        ("post", "/api/v1" + OBJ + "/update-preview", "if-links-match"),
    }
    headers = {
        (method, path, param["name"].lower()): param
        for path, methods in paths.items()
        for method, operation in methods.items()
        if method in {"post", "put", "delete", "patch"}
        for param in operation.get("parameters", [])
        if param["in"] == "header"
    }
    assert set(headers) == expected | optional
    assert {key for key, param in headers.items() if param["required"]} == expected
    for key in expected:
        schema = headers[key]["schema"]
        assert schema["type"] == "string" and "anyOf" not in schema
        if key[-1] == "x-csrf-token":
            assert schema["maxLength"] == 256


def test_missing_write_headers_keep_operation_specific_errors(alembic_database):
    db = alembic_database
    roles = {"platform_role": PlatformRole.ADMIN, "catalog_role": CatalogRole.CATALOG_OWNER}
    with db.sessions.begin() as s:
        admin = create_service_account(s, login="admin.api", display_name="API", **roles)
        human = create_human_principal(
            s, login="admin.web", display_name="Web", password=WEB_PASSWORD, **roles
        )
        reset_target = create_human_principal(
            s, login="ordinary.web", display_name="User", password="old-temporary-test-value"
        )
        target = create_service_account(s, login="target", display_name="Target")
        token = issue_service_token(s, principal_id=admin.id, name="admin")
        issued = issue_browser_session(s, principal_id=human.id, ttl_seconds=3600)
        issue_service_token(s, principal_id=target.id, name="existing")
        upsert_object(s, CatalogObjectIn(**HOST))
        upsert_object(s, CatalogObjectIn(**{**HOST, "kind": "service", "id": "service"}))
        for project in ("home", "source"):
            upsert_object(
                s,
                CatalogObjectIn(
                    id=project,
                    label=project,
                    kind="project",
                    data={
                        "schema_version": 1,
                        "project_status": "planned",
                        "category": "implementation",
                        "next_actions": ["Verify"],
                    },
                ),
            )
        grant = create_object_grant(
            s, object_id="host", principal_id=target.id, role=Role.VIEWER, scope=GrantScope.SELF
        )
        target_id, human_id, grant_id = target.id, reset_target.id, grant.id

    with TestClient(create_app(Settings(database_url=db.database_url))) as client:
        auth = {"Authorization": f"Bearer {token.value}"}
        seed = client.post(
            "/api/v1/projects/home/workspace/item",
            json=ITEM,
            headers={**auth, "If-Match": '"rev-1"', "Idempotency-Key": "seed-task-000001"},
        )
        assert seed.status_code == 201
        record = seed.json()["record"]
        client.cookies.set(AUTH_SESSION_COOKIE_NAME, issued.value)
        client.cookies.set(AUTH_CSRF_COOKIE_NAME, issued.csrf_token)
        failures = []
        for method, template, required, body in _operations(target_id):
            if "x-csrf-token" in required:
                body = {**body, "current_admin_password": WEB_PASSWORD}
            path = "/api/v1" + template.format(
                principal_id=human_id if template.endswith("/password") else target_id,
                grant_id=grant_id,
                token_name="existing",
                parent_id="host",
                service_id="service",
                object_id="home" if template.startswith(PROJECT) else "host",
                kind="item",
                record_id=record["id"],
            )
            if method == "delete" and template.startswith(ADMIN + "/grants"):
                path += "?object_id=host"
            etag = seed.headers["etag"] if template.startswith(PROJECT) else '"rev-1"'
            if "/actions/" in template:
                etag = record["record_etag"]
            values = {
                "if-match": etag,
                "idempotency-key": "header-check-0001",
                "x-csrf-token": issued.csrf_token,
            }
            for missing, status in required.items():
                headers = {} if "x-csrf-token" in required else auth.copy()
                headers.update({k: values[k] for k in required if k != missing})
                response = client.request(method, path, json=body, headers=headers)
                if response.status_code != status:
                    failures.append((method, template, missing, status, response.status_code))
        assert not failures


def test_token_write_requires_match_only_until_completion(alembic_database):
    db = alembic_database
    with db.sessions.begin() as s:
        admin = create_service_account(
            s, login="admin.api", display_name="API", platform_role=PlatformRole.ADMIN
        )
        target = create_service_account(s, login="target", display_name="Target")
        target_id = target.id
        token = issue_service_token(s, principal_id=admin.id, name="admin")
        auth = {"Authorization": f"Bearer {token.value}"}

    with TestClient(create_app(Settings(database_url=db.database_url))) as client:
        for revision, suffix in enumerate(("/tokens", "/tokens/rotate"), start=1):
            path = f"/api/v1/admin/principals/{target_id}{suffix}"
            headers = {**auth, "Idempotency-Key": f"token-header-check-{revision}"}
            body = {"name": "synthetic"}
            assert client.post(path, headers=headers, json=body).status_code == 428
            first = client.post(
                path, headers={**headers, "If-Match": f'"rev-{revision}"'}, json=body
            )
            assert first.status_code == 200
            replay = client.post(path, headers=headers, json=body)
            assert replay.status_code == 200
            assert replay.json()["disclosure"] == "none"
            assert replay.json()["token"] is None
