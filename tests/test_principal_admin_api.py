from __future__ import annotations

import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from queue import Queue
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.cli import auth as auth_cli
from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, PlatformRole, Role
from blockwart.main import create_app
from blockwart.models import (
    BrowserSession,
    ObjectGrant,
    PasswordCredential,
    Principal,
    SecurityEvent,
    ServiceToken,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services import identity, principal_management
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import (
    create_human_principal,
    create_service_account,
    issue_service_token,
)

PASSWORD = "api-platform-admin-password"


def _object(object_id: str) -> CatalogObjectIn:
    return CatalogObjectIn(
        id=object_id,
        kind="host",
        label=object_id,
        lifecycle="active",
        health="healthy",
        data={"schema_version": 1},
    )


@pytest.fixture
def principal_admin_api_state(alembic_session_factory):
    with alembic_session_factory() as session:
        with transaction(session):
            visible = upsert_object(session, _object("api-visible"))
            hidden = upsert_object(session, _object("api-hidden"))
            owner = create_human_principal(
                session,
                login="api.human.admin",
                display_name="API Human Admin",
                password=PASSWORD,
                platform_role=PlatformRole.ADMIN,
            )
            api_admin = create_service_account(
                session,
                login="api.platform.admin",
                display_name="API Platform Admin",
                platform_role=PlatformRole.ADMIN,
            )
            non_admin = create_service_account(
                session,
                login="api.non.admin",
                display_name="API Non Admin",
            )
            target = create_service_account(
                session,
                login="api.target",
                display_name="API Target",
            )
            for object_id in (visible.id, hidden.id):
                create_object_grant(
                    session,
                    principal_id=owner.id,
                    object_id=object_id,
                    role=Role.OWNER,
                    scope=GrantScope.SELF,
                )
            api_admin_grant = create_object_grant(
                session,
                principal_id=api_admin.id,
                object_id=visible.id,
                role=Role.ACCESS_MANAGER,
                scope=GrantScope.SELF,
            )
            target_visible_grant = create_object_grant(
                session,
                principal_id=target.id,
                object_id=visible.id,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
            create_object_grant(
                session,
                principal_id=target.id,
                object_id=hidden.id,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
            tokens = {
                "admin": issue_service_token(
                    session, principal_id=api_admin.id, name="admin-api"
                ).value,
                "non_admin": issue_service_token(
                    session, principal_id=non_admin.id, name="ordinary-api"
                ).value,
            }
            api_admin_grant_id = api_admin_grant.id
            target_visible_grant_id = target_visible_grant.id
    return {
        "session_factory": alembic_session_factory,
        "database_url": alembic_session_factory.kw["bind"].url,
        "api_admin_id": api_admin.id,
        "api_admin_grant_id": api_admin_grant_id,
        "human_admin_id": owner.id,
        "target_id": target.id,
        "target_visible_grant_id": target_visible_grant_id,
        "tokens": tokens,
    }


@pytest.fixture
def principal_admin_api_client(principal_admin_api_state) -> Generator[TestClient, None, None]:
    app = create_app()
    sessions = principal_admin_api_state["session_factory"]

    def override_get_session() -> Generator[Session, None, None]:
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        yield client


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _api_principal_snapshot(state, principal_id: str) -> tuple[object, ...]:
    with state["session_factory"]() as session:
        principal = session.get(Principal, principal_id)
        assert principal is not None
        passwords = tuple(
            (row.password_hash, row.updated_at)
            for row in session.scalars(
                select(PasswordCredential).where(
                    PasswordCredential.principal_id == principal_id
                )
            )
        )
        browser_sessions = tuple(
            (row.id, row.revoked_at, row.last_seen_at)
            for row in session.scalars(
                select(BrowserSession).where(BrowserSession.principal_id == principal_id)
            )
        )
        service_tokens = tuple(
            (row.id, row.revoked_at, row.rotated_at, row.last_used_at)
            for row in session.scalars(
                select(ServiceToken).where(ServiceToken.principal_id == principal_id)
            )
        )
        security_events = tuple(
            (row.id, row.event_type, row.outcome, row.details_json)
            for row in session.scalars(
                select(SecurityEvent).where(SecurityEvent.principal_id == principal_id)
            )
        )
        return (
            principal.display_name,
            principal.active,
            principal.platform_role,
            principal.revision,
            passwords,
            browser_sessions,
            service_tokens,
            security_events,
        )


def test_admin_api_is_admin_only_and_reverse_view_does_not_leak_hidden_objects(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    tokens = principal_admin_api_state["tokens"]
    target_id = principal_admin_api_state["target_id"]

    denied = principal_admin_api_client.get(
        "/api/v1/admin/principals",
        headers=_auth(tokens["non_admin"]),
    )
    listed = principal_admin_api_client.get(
        "/api/v1/admin/principals",
        headers=_auth(tokens["admin"]),
    )
    detail = principal_admin_api_client.get(
        f"/api/v1/admin/principals/{target_id}",
        headers=_auth(tokens["admin"]),
    )

    assert denied.status_code == 403
    assert listed.status_code == 200
    assert all("password" not in str(item).casefold() for item in listed.json()["items"])
    assert detail.status_code == 200
    assert [item["object_id"] for item in detail.json()["direct_grants"]] == [
        "api-visible"
    ]
    assert "api-hidden" not in detail.text
    assert detail.headers["etag"] == '"rev-1"'


@pytest.mark.parametrize("query", ["Groß", "UNRELATED.LOGIN", "%_"])
def test_admin_and_grant_search_match_literal_names_and_logins(
    principal_admin_api_client, principal_admin_api_state, query,
):
    state = principal_admin_api_state
    with state["session_factory"]() as session, transaction(session):
        target = session.get(Principal, state["target_id"])
        target.display_name = "Groß" if query != "%_" else "Budget %_"
        target.login = "unrelated.login"
        inactive = create_service_account(
            session, login="unrelated.login.disabled", display_name=target.display_name,
        )
        session.get(Principal, inactive.id).active = False
        create_service_account(session, login="other.budget", display_name="Budget 10")

    headers = _auth(state["tokens"]["admin"])
    for path in ("/api/v1/admin/principals", "/api/v1/objects/api-visible/access/principals"):
        params = {"q": query, "limit": 1}
        first = principal_admin_api_client.get(path, params=params, headers=headers)
        assert first.status_code == 200
        assert [item["id"] for item in first.json()["items"]] == [state["target_id"]]
        if path.startswith("/api/v1/admin/"):
            second = principal_admin_api_client.get(
                path, params={**params, "cursor": first.json()["next_cursor"]}, headers=headers,
            )
            assert second.status_code == 200
            assert [item["id"] for item in second.json()["items"]] == [inactive.id]
            assert second.json()["next_cursor"] is None
            if query == "Groß":
                mismatched = principal_admin_api_client.get(
                    path, params={"q": "Gross", "cursor": first.json()["next_cursor"], "limit": 1},
                    headers=headers,
                )
                assert mismatched.status_code == 400
        else:
            all_matches = principal_admin_api_client.get(path, params={"q": query}, headers=headers)
            assert all_matches.json()["items"] == first.json()["items"]


def test_admin_api_creates_principal_without_implicit_catalog_access(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    token = principal_admin_api_state["tokens"]["admin"]
    response = principal_admin_api_client.post(
        "/api/v1/admin/principals",
        headers=_auth(token),
        json={
            "principal_type": "service_account",
            "login": "created.agent",
            "display_name": "Created Agent",
            "platform_role": None,
        },
    )
    assert response.status_code == 201
    principal_id = response.json()["principal"]["id"]

    detail = principal_admin_api_client.get(
        f"/api/v1/admin/principals/{principal_id}",
        headers=_auth(token),
    )
    assert detail.status_code == 200
    assert detail.json()["direct_grants"] == []
    assert detail.json()["effective_access"] == []


@pytest.mark.parametrize("kind", ["human", "service_account"])
def test_concurrent_duplicate_login_matches_sequential_conflict(
    principal_admin_api_client, principal_admin_api_state, monkeypatch, kind,
) -> None:
    state = principal_admin_api_state
    lookup = identity._principal_by_login
    ready = Barrier(2, timeout=10)
    backends = []

    def synchronized_lookup(session, login):
        result = lookup(session, login)
        if login == "duplicate.login":
            assert result is None
            session.execute(text("SET LOCAL lock_timeout = '10s'"))
            backends.append(session.scalar(text("SELECT pg_backend_pid()")))
            ready.wait()
        return result

    def create(login):
        return principal_admin_api_client.post(
            "/api/v1/admin/principals",
            headers={**_auth(state["tokens"]["admin"]), "X-Correlation-ID": "duplicate-test"},
            json={
                "principal_type": kind,
                "login": login,
                "display_name": "Duplicate Login",
                "platform_role": None,
                **({"password": PASSWORD} if kind == "human" else {}),
            },
        )

    with monkeypatch.context() as patch:
        patch.setattr(identity, "_principal_by_login", synchronized_lookup)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(create, ["Duplicate.Login", "duplicate.login"]))
    assert len(set(backends)) == 2
    assert sorted(response.status_code for response in responses) == [201, 409]
    sequential = create("DUPLICATE.LOGIN")
    assert sequential.status_code == 409
    assert next(r for r in responses if r.status_code == 409).json() == sequential.json()
    with state["session_factory"]() as session:
        winner = session.scalars(
            select(Principal).where(Principal.login == "duplicate.login")
        ).one()
        assert winner.principal_type == kind
        assert session.scalars(select(SecurityEvent).where(
            SecurityEvent.event_type == "principal_created"
        )).one().principal_id == winner.id


def test_unrelated_principal_unique_violation_remains_database_error(
    principal_admin_api_client, principal_admin_api_state, monkeypatch,
) -> None:
    state = principal_admin_api_state
    # Collide on the primary key, not the normalized login constraint.
    monkeypatch.setattr(identity, "uuid4", lambda: state["target_id"])
    response = principal_admin_api_client.post(
        "/api/v1/admin/principals",
        headers=_auth(state["tokens"]["admin"]),
        json={
            "principal_type": "service_account",
            "login": "fresh.login",
            "display_name": "Fresh Login",
            "platform_role": None,
        },
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "db_unavailable"
    with state["session_factory"]() as session:
        assert session.scalar(select(Principal).where(Principal.login == "fresh.login")) is None


def test_overlapping_token_revocations_require_current_revision_even_for_noop(
    principal_admin_api_client, principal_admin_api_state, monkeypatch,
) -> None:
    state = principal_admin_api_state
    target = state["target_id"]
    sessions = state["session_factory"]
    with sessions() as session, transaction(session):
        issue_service_token(session, principal_id=target, name="concurrent")
    path = f"/api/v1/admin/principals/{target}/tokens/concurrent"
    headers = _auth(state["tokens"]["admin"])

    def revoke(etag, request_id):
        return principal_admin_api_client.delete(
            path, headers={**headers, "If-Match": etag, "X-Correlation-ID": request_id}
        )

    # Pause the first request after its revision check, before reading the token.
    checked = Queue()
    release = Event()
    revoke_token = principal_management.revoke_service_token

    def pause_first(session, **kwargs):
        if kwargs["request_id"] == "first":
            checked.put(session.scalar(text("SELECT pg_backend_pid()")))
            assert release.wait(timeout=15)
        return revoke_token(session, **kwargs)

    monkeypatch.setattr(principal_management, "revoke_service_token", pause_first)
    with ThreadPoolExecutor(max_workers=2) as pool, sessions() as observer:
        first = pool.submit(revoke, '"rev-1"', "first")
        try:
            pid = checked.get(timeout=10)
            second = pool.submit(revoke, '"rev-1"', "second")
            # Let the contender commit, or prove that PostgreSQL serialized it.
            blocked = text(
                "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE datname = current_database() "
                "AND :pid = ANY(pg_blocking_pids(pid)))"
            )
            deadline = time.monotonic() + 10
            while not second.done() and not observer.scalar(blocked, {"pid": pid}):
                assert time.monotonic() < deadline, "competing revocation did not reach the lock"
                observer.rollback()
                time.sleep(0.01)
        finally:
            release.set()
        winner, stale = first.result(timeout=10), second.result(timeout=10)
    assert [winner.status_code, stale.status_code] == [200, 412]
    assert winner.json()["changed"]
    assert winner.headers["etag"] == '"rev-2"'
    assert stale.json()["error"]["code"] == "precondition_failed"
    repeated = revoke(winner.headers["etag"], "repeat")
    assert repeated.status_code == 200 and not repeated.json()["changed"]
    assert repeated.headers["etag"] == winner.headers["etag"]
    with sessions() as session:
        assert session.get(Principal, target).revision == 2
        assert session.scalars(select(SecurityEvent).where(
            SecurityEvent.event_type == "service_token_revoked",
            SecurityEvent.principal_id == target,
        )).one().outcome == "success"


@pytest.mark.parametrize("used_at", [None, datetime(2026, 1, 2, 3, 4, 5)])
def test_admin_token_responses_match_stored_principal_last_use(
    principal_admin_api_client, principal_admin_api_state, used_at,
):
    state = principal_admin_api_state
    target = state["target_id"]
    with state["session_factory"]() as session, transaction(session):
        earlier = issue_service_token(session, principal_id=target, name="earlier")
        session.get(ServiceToken, earlier.token_id).last_used_at = used_at

    client = principal_admin_api_client
    path = f"/api/v1/admin/principals/{target}"
    auth = _auth(state["tokens"]["admin"])
    headers = {**auth, "If-Match": '"rev-1"', "Idempotency-Key": "admin-api-usage-0001"}

    def check(response):
        assert response.status_code == 200
        detail = client.get(path, headers=auth)
        assert detail.status_code == 200
        expected = detail.json()["principal"]["last_used_at"]
        assert expected == ("2026-01-02T03:04:05.000000Z" if used_at else None)
        assert response.json()["principal"]["last_used_at"] == expected

    for changed in (True, False):
        issued = client.post(f"{path}/tokens", headers=headers, json={"name": "second"})
        check(issued)
        assert issued.json()["changed"] is changed
    etag = issued.headers["etag"]
    for changed in (True, False):
        revoked = client.delete(
            f"{path}/tokens/second", headers={**auth, "If-Match": etag},
        )
        check(revoked)
        assert revoked.json()["changed"] is changed
        etag = revoked.headers["etag"]
    with state["session_factory"]() as session:
        assert session.get(ServiceToken, earlier.token_id).last_used_at == used_at


def test_service_token_secret_is_returned_once_with_no_store(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    sessions = principal_admin_api_state["session_factory"]
    admin_token = principal_admin_api_state["tokens"]["admin"]
    target_id = principal_admin_api_state["target_id"]
    headers = {
        **_auth(admin_token),
        "If-Match": '"rev-1"',
        "Idempotency-Key": "admin-api-token-issue-0001",
    }
    payload = {"name": "one-time", "expires_in_seconds": 3600}

    first = principal_admin_api_client.post(
        f"/api/v1/admin/principals/{target_id}/tokens",
        headers=headers,
        json=payload,
    )
    replay = principal_admin_api_client.post(
        f"/api/v1/admin/principals/{target_id}/tokens",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 200
    assert first.json()["disclosure"] == "one_time"
    assert first.json()["token"].startswith("bwst_")
    assert first.headers["cache-control"] == "private, no-store"
    assert replay.status_code == 200
    assert replay.json()["token"] is None
    assert replay.json()["disclosure"] == "none"
    with sessions() as session:
        assert len(
            session.scalars(
                select(ServiceToken).where(
                    ServiceToken.principal_id == target_id,
                    ServiceToken.name == "one-time",
                )
            ).all()
        ) == 1
        serialized_events = " ".join(
            event.details_json for event in session.scalars(select(SecurityEvent)).all()
        )
        assert first.json()["token"] not in serialized_events


def test_admin_rotate_mcp_token_without_audience_preserves_audience(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    sessions = principal_admin_api_state["session_factory"]
    admin_token = principal_admin_api_state["tokens"]["admin"]
    target_id = principal_admin_api_state["target_id"]
    issued = principal_admin_api_client.post(
        f"/api/v1/admin/principals/{target_id}/tokens",
        headers={
            **_auth(admin_token),
            "If-Match": '"rev-1"',
            "Idempotency-Key": "admin-api-mcp-token-issue-0001",
        },
        json={"name": "mcp-runtime", "audience": "mcp"},
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["token_audience"] == "mcp"

    rotated = principal_admin_api_client.post(
        f"/api/v1/admin/principals/{target_id}/tokens/rotate",
        headers={
            **_auth(admin_token),
            "If-Match": '"rev-2"',
            "Idempotency-Key": "admin-api-mcp-token-rotate-0001",
        },
        json={"name": "mcp-runtime"},
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["token_audience"] == "mcp"
    with sessions() as session:
        token = session.scalar(
            select(ServiceToken).where(
                ServiceToken.principal_id == target_id,
                ServiceToken.name == "mcp-runtime",
            )
        )
        assert token is not None
        assert token.audience == "mcp"


def test_principal_update_requires_current_etag(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    admin_token = principal_admin_api_state["tokens"]["admin"]
    target_id = principal_admin_api_state["target_id"]
    payload = {
        "display_name": "Renamed Target",
        "active": True,
        "platform_role": None,
    }
    missing = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{target_id}",
        headers=_auth(admin_token),
        json=payload,
    )
    current = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{target_id}",
        headers={**_auth(admin_token), "If-Match": '"rev-1"'},
        json=payload,
    )
    stale = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{target_id}",
        headers={**_auth(admin_token), "If-Match": '"rev-1"'},
        json={**payload, "display_name": "Stale"},
    )

    assert missing.status_code == 428
    assert current.status_code == 200
    assert current.headers["etag"] == '"rev-2"'
    assert stale.status_code == 412


def test_admin_api_maps_last_owner_deactivation_to_conflict(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    state = principal_admin_api_state
    target_id = state["target_id"]
    with state["session_factory"]() as session:
        with transaction(session):
            protected = upsert_object(session, _object("api-target-owner"))
            create_object_grant(
                session,
                principal_id=target_id,
                object_id=protected.id,
                role=Role.OWNER,
                scope=GrantScope.SELF,
            )
    before = _api_principal_snapshot(state, target_id)

    response = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{target_id}",
        headers={**_auth(state["tokens"]["admin"]), "If-Match": '"rev-1"'},
        json={
            "display_name": "API Target",
            "active": False,
            "platform_role": None,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["message"] == (
        "deactivating the principal would orphan object access"
    )
    assert _api_principal_snapshot(state, target_id) == before
    with state["session_factory"]() as session:
        assert session.get(Principal, target_id).active is True
        assert session.scalar(
            select(ObjectGrant).where(
                ObjectGrant.principal_id == target_id,
                ObjectGrant.object_id == "api-target-owner",
                ObjectGrant.role == Role.OWNER,
            )
        ) is not None


def test_principal_update_requires_explicit_nullable_platform_role(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    principal_id = principal_admin_api_state["human_admin_id"]
    before = _api_principal_snapshot(principal_admin_api_state, principal_id)

    response = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{principal_id}",
        headers={
            **_auth(principal_admin_api_state["tokens"]["admin"]),
            "If-Match": '"rev-1"',
        },
        json={"display_name": "API Human Admin", "active": True},
    )

    assert response.status_code == 422
    assert _api_principal_snapshot(principal_admin_api_state, principal_id) == before


@pytest.mark.parametrize(
    ("method", "path_suffix", "payload"),
    (
        (
            "put",
            "",
            {
                "display_name": "   ",
                "active": True,
                "platform_role": None,
            },
        ),
        (
            "post",
            "/password",
            {
                "new_password": "🧪" * 300,
                "current_admin_password": None,
            },
        ),
    ),
)
def test_admin_api_maps_identity_validation_failures_to_safe_client_errors(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
    method: str,
    path_suffix: str,
    payload: dict[str, object],
) -> None:
    token = principal_admin_api_state["tokens"]["admin"]
    principal_id = (
        principal_admin_api_state["human_admin_id"]
        if path_suffix
        else principal_admin_api_state["target_id"]
    )

    response = principal_admin_api_client.request(
        method,
        f"/api/v1/admin/principals/{principal_id}{path_suffix}",
        headers={**_auth(token), "If-Match": '"rev-1"'},
        json=payload,
    )

    assert response.status_code == 422
    assert response.json()["error"]["message"] == "Invalid identity data"
    assert "🧪" not in response.text


def test_parallel_last_admin_demotions_have_exactly_one_winner(
    alembic_session_factory,
) -> None:
    with alembic_session_factory() as session:
        with transaction(session):
            admins = [
                create_service_account(
                    session,
                    login=f"parallel.admin.{index}",
                    display_name=f"Parallel Admin {index}",
                    platform_role=PlatformRole.ADMIN,
                )
                for index in range(2)
            ]
            tokens = [
                issue_service_token(
                    session,
                    principal_id=admin.id,
                    name=f"parallel-admin-{index}",
                ).value
                for index, admin in enumerate(admins)
            ]

    app = create_app()

    def override_get_session() -> Generator[Session, None, None]:
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        def demote(index: int) -> int:
            return client.put(
                f"/api/v1/admin/principals/{admins[index].id}",
                headers={**_auth(tokens[index]), "If-Match": '"rev-1"'},
                json={
                    "display_name": f"Parallel Admin {index}",
                    "active": True,
                    "platform_role": None,
                },
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(demote, range(2)))

    assert sorted(statuses) == [200, 409]
    with alembic_session_factory() as session:
        assert sum(
            session.get(Principal, admin.id).platform_role == PlatformRole.ADMIN
            for admin in admins
        ) == 1


@pytest.mark.parametrize("operation", ("password", "token", "deactivate"))
def test_protected_cli_mutations_invalidate_stale_admin_api_etags(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
    operation: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    admin_token = principal_admin_api_state["tokens"]["admin"]
    principal_id = (
        principal_admin_api_state["human_admin_id"]
        if operation == "password"
        else principal_admin_api_state["target_id"]
    )
    detail = principal_admin_api_client.get(
        f"/api/v1/admin/principals/{principal_id}",
        headers=_auth(admin_token),
    )
    stale_etag = detail.headers["etag"]
    login = detail.json()["principal"]["login"]
    database_args = [
        "--database-url",
        principal_admin_api_state["database_url"].render_as_string(hide_password=False),
    ]
    if operation == "password":
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO("new-cli-password-value\n"))
        cli_args = [*database_args, "set-password", "--login", login, "--password-stdin"]
    elif operation == "token":
        cli_args = [
            *database_args,
            "issue-token",
            "--login",
            login,
            "--name",
            "cli-issued",
            "--output-file",
            str(tmp_path / "cli-issued.token"),
        ]
    else:
        cli_args = [*database_args, "deactivate-principal", "--login", login]

    # Keep the connection string out of pytest's assertion diagnostics.
    exit_code = auth_cli.main(cli_args)
    assert exit_code == 0
    capsys.readouterr()
    stale = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{principal_id}",
        headers={**_auth(admin_token), "If-Match": stale_etag},
        json={
            "display_name": "Stale Cross-Channel Mutation",
            "active": operation != "deactivate",
            "platform_role": "admin" if operation == "password" else None,
        },
    )

    assert stale.status_code == 412


def test_admin_principal_list_uses_filter_bound_opaque_cursor_pagination(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    headers = _auth(principal_admin_api_state["tokens"]["admin"])
    first = principal_admin_api_client.get(
        "/api/v1/admin/principals?limit=2",
        headers=headers,
    )

    assert first.status_code == 200
    first_payload = first.json()
    assert len(first_payload["items"]) == 2
    assert first_payload["next_cursor"]
    assert "total" not in first_payload

    second = principal_admin_api_client.get(
        "/api/v1/admin/principals",
        headers=headers,
        params={"limit": 2, "cursor": first_payload["next_cursor"]},
    )
    assert second.status_code == 200
    all_ids = [item["id"] for item in first_payload["items"] + second.json()["items"]]
    assert len(all_ids) == len(set(all_ids)) == 4

    mismatched = principal_admin_api_client.get(
        "/api/v1/admin/principals",
        headers=headers,
        params={"limit": 2, "q": "different", "cursor": first_payload["next_cursor"]},
    )
    assert mismatched.status_code == 400


def test_principal_targeted_grant_aliases_match_object_command_policy_and_cas(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    headers = _auth(principal_admin_api_state["tokens"]["admin"])
    target_id = principal_admin_api_state["target_id"]
    detail = principal_admin_api_client.get(
        f"/api/v1/admin/principals/{target_id}",
        headers=headers,
    )
    object_etag = detail.json()["direct_grants"][0]["object_etag"]

    created = principal_admin_api_client.post(
        f"/api/v1/admin/principals/{target_id}/grants",
        headers={**headers, "If-Match": object_etag},
        json={"object_id": "api-visible", "role": "editor", "scope": "self"},
    )
    assert created.status_code == 201
    assert created.json()["grant"]["principal"]["id"] == target_id

    grant_id = created.json()["grant"]["id"]
    updated = principal_admin_api_client.put(
        f"/api/v1/admin/principals/{target_id}/grants/{grant_id}",
        headers={**headers, "If-Match": created.headers["etag"]},
        json={"object_id": "api-visible", "role": "viewer", "scope": "subtree"},
    )
    assert updated.status_code == 200
    assert updated.json()["grant"]["scope"] == "subtree"

    revoked = principal_admin_api_client.delete(
        f"/api/v1/admin/principals/{target_id}/grants/{grant_id}",
        headers={**headers, "If-Match": updated.headers["etag"]},
        params={"object_id": "api-visible"},
    )
    assert revoked.status_code == 200
    assert revoked.json()["revoked_grant_id"] == grant_id


def test_principal_targeted_grant_alias_rejects_cross_principal_grant_id(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    headers = _auth(principal_admin_api_state["tokens"]["admin"])
    target_id = principal_admin_api_state["target_id"]
    detail = principal_admin_api_client.get(
        f"/api/v1/admin/principals/{target_id}",
        headers=headers,
    )
    object_etag = detail.json()["direct_grants"][0]["object_etag"]

    response = principal_admin_api_client.put(
        (
            f"/api/v1/admin/principals/{target_id}/grants/"
            f"{principal_admin_api_state['api_admin_grant_id']}"
        ),
        headers={**headers, "If-Match": object_etag},
        json={"object_id": "api-visible", "role": "viewer", "scope": "self"},
    )

    assert response.status_code == 404


@pytest.mark.parametrize("method", ("put", "delete"))
def test_principal_grant_alias_does_not_leak_binding_before_object_authorization(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
    method: str,
) -> None:
    headers = {
        **_auth(principal_admin_api_state["tokens"]["admin"]),
        "If-Match": '"rev-4"',
        "X-Correlation-ID": "principal-grant-alias-no-leak",
    }
    sessions = principal_admin_api_state["session_factory"]
    with sessions() as session:
        with transaction(session):
            actor_grant = session.get(
                ObjectGrant,
                principal_admin_api_state["api_admin_grant_id"],
            )
            assert actor_grant is not None
            actor_grant.role = Role.VIEWER

    responses = []
    for grant_id in (
        principal_admin_api_state["target_visible_grant_id"],
        principal_admin_api_state["api_admin_grant_id"],
        999_999,
    ):
        path = (
            f"/api/v1/admin/principals/{principal_admin_api_state['target_id']}"
            f"/grants/{grant_id}"
        )
        if method == "put":
            response = principal_admin_api_client.put(
                path,
                headers=headers,
                json={
                    "object_id": "api-visible",
                    "role": "viewer",
                    "scope": "self",
                },
            )
        else:
            response = principal_admin_api_client.delete(
                path,
                headers=headers,
                params={"object_id": "api-visible"},
            )
        responses.append(response)

    assert {response.status_code for response in responses} == {403}
    assert len({response.text for response in responses}) == 1


def test_admin_assignment_pages_are_complete_scoped_and_query_bound(
    principal_admin_api_client: TestClient,
    principal_admin_api_state,
) -> None:
    state = principal_admin_api_state
    target_id = state["target_id"]
    with state["session_factory"]() as session:
        with transaction(session):
            for object_id in ("api-page-a", "api-page-b", "api-page-c"):
                obj = upsert_object(session, _object(object_id))
                create_object_grant(
                    session,
                    principal_id=state["api_admin_id"],
                    object_id=obj.id,
                    role=Role.ACCESS_MANAGER,
                    scope=GrantScope.SELF,
                )
                create_object_grant(
                    session,
                    principal_id=target_id,
                    object_id=obj.id,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )
            second_admin = create_service_account(
                session,
                login="api.second.platform.admin",
                display_name="Second API Platform Admin",
                platform_role=PlatformRole.ADMIN,
            )
            for object_id in ("api-visible", "api-page-a", "api-page-b", "api-page-c"):
                create_object_grant(
                    session,
                    principal_id=second_admin.id,
                    object_id=object_id,
                    role=Role.ACCESS_MANAGER,
                    scope=GrantScope.SELF,
                )
            second_admin_token = issue_service_token(
                session, principal_id=second_admin.id, name="second-admin-api"
            ).value

    path = f"/api/v1/admin/principals/{target_id}/assignments"
    headers = _auth(state["tokens"]["admin"])
    detail = principal_admin_api_client.get(
        f"/api/v1/admin/principals/{target_id}", headers=headers
    )
    assert detail.status_code == 200
    assert "api-hidden" not in detail.text

    for assignment_type, field in (
        ("direct", "direct_grants"),
        ("effective", "effective_access"),
    ):
        cursor = None
        seen: list[str] = []
        first_cursor = None
        while True:
            params = {"assignment_type": assignment_type, "limit": 1}
            if cursor is not None:
                params["cursor"] = cursor
            response = principal_admin_api_client.get(path, params=params, headers=headers)
            assert response.status_code == 200
            body = response.json()
            assert body["assignment_type"] == assignment_type
            assert len(body[field]) <= 1
            other_field = "direct_grants" if field == "effective_access" else "effective_access"
            assert body[other_field] == []
            seen.extend(item["object_id"] for item in body[field])
            cursor = body["next_cursor"]
            if first_cursor is None:
                first_cursor = cursor
            if cursor is None:
                break
        expected = [item["object_id"] for item in detail.json()[field]]
        assert seen == expected
        assert len(seen) == len(set(seen)) == 4
        assert first_cursor is not None
        assert principal_admin_api_client.get(
            path,
            params={"assignment_type": assignment_type, "cursor": first_cursor},
            headers=_auth(second_admin_token),
        ).status_code == 400
        wrong_type = "effective" if assignment_type == "direct" else "direct"
        assert principal_admin_api_client.get(
            path,
            params={"assignment_type": wrong_type, "limit": 1, "cursor": first_cursor},
            headers=headers,
        ).status_code == 400
        assert principal_admin_api_client.get(
            f"/api/v1/admin/principals/{state['api_admin_id']}/assignments",
            params={"assignment_type": assignment_type, "cursor": first_cursor},
            headers=headers,
        ).status_code == 400

    assert principal_admin_api_client.get(
        path, headers=_auth(state["tokens"]["non_admin"])
    ).status_code == 403
    assert principal_admin_api_client.get(
        path, params={"limit": 51}, headers=headers
    ).status_code == 422
    assert principal_admin_api_client.get(
        path, params={"cursor": "not-a-cursor"}, headers=headers
    ).status_code == 400
