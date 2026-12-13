"""Verification tests for the modernized Blockwart Web UI shell and tabs."""

import pytest
from fastapi.testclient import TestClient
from test_principal_admin_ui import (  # noqa: F401
    principal_admin_ui_client,
    principal_admin_ui_state,
)

from blockwart.api.deps import get_session
from blockwart.main import create_app
from blockwart.ui.i18n import validate_locale_catalogs
from blockwart.ui.security import AUTH_CSRF_COOKIE_NAME, AUTH_SESSION_COOKIE_NAME


@pytest.fixture
def shell_client(alembic_session_factory, install_unrestricted_read_access) -> TestClient:
    app = create_app()

    def override_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    install_unrestricted_read_access(app)
    with TestClient(app) as client:
        yield client


def test_locale_catalogs_stay_in_exact_parity() -> None:
    validate_locale_catalogs()


def test_static_shell_assets_are_served(shell_client: TestClient) -> None:
    css = shell_client.get("/static/shell.css")
    js = shell_client.get("/static/shell.js")

    assert css.status_code == 200
    assert "--bw-sidebar-w" in css.text
    assert 'html[data-page="detail"] .asset-inspector' in css.text
    assert js.status_code == 200
    assert "blockwart-sidebar-pinned" in js.text
    assert "data-bw-tabs-root" in js.text


def test_catalog_and_subpages_render_pinnable_shell_and_command_palette(
    shell_client: TestClient,
) -> None:
    for path in (
        "/",
        "/?view=topology",
        "/projects",
        "/workspace/search",
        "/attention",
        "/activity",
        "/release-updates",
        "/settings",
        "/settings/schema",
    ):
        response = shell_client.get(path)
        assert response.status_code == 200, path
        assert 'id="bw-sidebar"' in response.text, path
        assert "data-sidebar-pin" in response.text, path
        assert 'id="bw-cmd-overlay"' in response.text, path
        assert "/static/shell.css" in response.text, path
        assert "/static/shell.js" in response.text, path
        assert "/static/theme.js" in response.text, path


def test_admin_principals_and_detail_render_kpi_and_tabbed_workspace(
    principal_admin_ui_client: TestClient,  # noqa: F811
    principal_admin_ui_state: dict[str, object],  # noqa: F811
) -> None:
    admin_session = principal_admin_ui_state["admin_session"]
    principal_admin_ui_client.cookies.set(AUTH_SESSION_COOKIE_NAME, admin_session.value)
    principal_admin_ui_client.cookies.set(AUTH_CSRF_COOKIE_NAME, admin_session.csrf_token)

    list_page = principal_admin_ui_client.get("/admin/principals")
    assert list_page.status_code == 200
    assert 'id="bw-sidebar"' in list_page.text
    assert "bw-kpi-grid" in list_page.text
    assert "bw-stepup-badge" in list_page.text

    target_id = principal_admin_ui_state["target_id"]
    detail = principal_admin_ui_client.get(f"/admin/principals/{target_id}")
    assert detail.status_code == 200
    assert 'id="bw-sidebar"' in detail.text
    assert 'data-bw-tabs-root="true"' in detail.text
    assert 'data-bw-tab-section="account"' in detail.text
    assert 'data-bw-tab-section="tokens"' in detail.text
    assert 'data-bw-tab-section="grants"' in detail.text
