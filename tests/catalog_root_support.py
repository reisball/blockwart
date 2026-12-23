"""Catalog root fixtures and helpers shared by API, MCP and UI tests."""

from __future__ import annotations

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.db.session import transaction
from blockwart.domain.auth import CatalogRole, GrantScope, PlatformRole, Role
from blockwart.main import create_app
from blockwart.models import ObjectGrant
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


def _asset(
    object_id: str,
    *,
    kind: str = "host",
    label: str | None = None,
    summary: str | None = None,
    data: dict | None = None,
) -> CatalogObjectIn:
    return CatalogObjectIn(
        id=object_id,
        kind=kind,
        label=label or object_id,
        summary=summary,
        data={"schema_version": 1} if data is None else data,
    )


@pytest.fixture
def root_state(alembic_session_factory):
    with alembic_session_factory() as session:
        with transaction(session):
            upsert_object(session, _asset("existing-object"))
            owner = create_service_account(
                session,
                login="catalog.owner",
                display_name="Catalog Owner",
                catalog_role=CatalogRole.CATALOG_OWNER,
            )
            owner_token = issue_service_token(
                session,
                principal_id=owner.id,
                name="api-writes",
            )
            owner_mcp_token = issue_service_token(
                session,
                principal_id=owner.id,
                name="mcp-writes",
                audience="mcp",
            )
            admin = create_service_account(
                session,
                login="platform.admin",
                display_name="Platform Admin",
                platform_role=PlatformRole.ADMIN,
            )
            admin_token = issue_service_token(
                session,
                principal_id=admin.id,
                name="api-writes",
            )
            scoped = create_service_account(
                session,
                login="scoped.owner",
                display_name="Scoped Owner",
            )
            create_object_grant(
                session,
                principal_id=scoped.id,
                object_id="existing-object",
                role=Role.OWNER,
                scope=GrantScope.SELF,
            )
            scoped_token = issue_service_token(
                session,
                principal_id=scoped.id,
                name="api-writes",
            )
            human_owner = create_human_principal(
                session,
                login="human.owner",
                display_name="Human Owner",
                password="root-owner-password-1",
                catalog_role=CatalogRole.CATALOG_OWNER,
            )
            owner_session = issue_browser_session(
                session,
                principal_id=human_owner.id,
                ttl_seconds=3600,
            )
            human_admin = create_human_principal(
                session,
                login="human.admin",
                display_name="Human Admin",
                password="root-admin-password-1",
                platform_role=PlatformRole.ADMIN,
            )
            admin_session = issue_browser_session(
                session,
                principal_id=human_admin.id,
                ttl_seconds=3600,
            )
    return {
        "session_factory": alembic_session_factory,
        "owner_id": owner.id,
        "owner_token": owner_token.value,
        "owner_mcp_token": owner_mcp_token.value,
        "admin_id": admin.id,
        "admin_token": admin_token.value,
        "scoped_id": scoped.id,
        "scoped_token": scoped_token.value,
        "human_owner_id": human_owner.id,
        "owner_session": owner_session,
        "human_admin_id": human_admin.id,
        "admin_session": admin_session,
    }


@pytest.fixture
def root_client(root_state) -> Generator[TestClient, None, None]:
    session_factory = root_state["session_factory"]
    app = create_app()

    def override_get_session() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        yield client


def _authorization(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, issued) -> None:
    client.cookies.set(AUTH_SESSION_COOKIE_NAME, issued.value)
    client.cookies.set(AUTH_CSRF_COOKIE_NAME, issued.csrf_token)


def _ui_root_form(root_state, **overrides) -> dict[str, str]:
    form = {
        "csrf_token": root_state["owner_session"].csrf_token,
        "idempotency_key": "ui-root-key-000001",
        "object_id": "ui-root",
        "kind": "host",
        "label": "",
        "primary_name": "UI Root",
        "labels": "edge, core",
        "platform": "VM",
        "status": "active",
        "summary": "browser created root",
    }
    form.update(overrides)
    return form


def _grants_for(session: Session, object_id: str) -> list[ObjectGrant]:
    return list(
        session.scalars(
            select(ObjectGrant).where(ObjectGrant.object_id == object_id)
        )
    )
