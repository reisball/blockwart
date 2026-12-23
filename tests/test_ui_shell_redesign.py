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
        "/runbooks",
        "/decisions",
        "/credentials",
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
        assert 'href="/runbooks"' in response.text, path
        assert 'href="/decisions"' in response.text, path
        assert 'href="/credentials"' in response.text, path
        assert "/static/shell.css" in response.text, path
        assert "/static/shell.js" in response.text, path
        assert "/static/theme.js" in response.text, path


def test_dedicated_overviews_are_principal_scoped_and_never_leak_credential_content(
    shell_client: TestClient,
    alembic_session_factory,
) -> None:
    import json
    from datetime import UTC, datetime, timedelta

    from blockwart.domain.release_monitoring import read_github_release_target
    from blockwart.models import (
        CatalogObject,
        ServiceObservation,
        ServiceReleaseObservation,
    )
    from blockwart.services.monitoring import (
        current_monitoring_settings,
        monitoring_target_fingerprint,
    )

    secret_marker = "SUPER-SECRET-LOCATOR-SHOULD-NEVER-APPEAR-ON-OVERVIEW"
    now = datetime.now(UTC).replace(tzinfo=None)
    svc_data = {
        "primary_name": "Traefik Edge",
        "service_information": {"running_version": "3.1.4"},
        "labels": ["prod", "edge"],
        "monitoring": {
            "enabled": True,
            "provider": "builtin_http",
            "interval_seconds": 60,
        },
        "endpoints": [
            {"type": "https", "url": "https://edge.internal/health"},
        ],
        "release_monitoring": {
            "enabled": True,
            "provider": "github_releases",
            "github": {"owner": "traefik", "repo": "traefik"},
        },
    }
    rel_target = read_github_release_target(svc_data).target
    assert rel_target is not None
    fp = monitoring_target_fingerprint(
        svc_data,
        object_id="svc-edge",
        provider="builtin_http",
        settings=current_monitoring_settings(),
    )

    with alembic_session_factory() as session:
        session.add_all(
            [
                CatalogObject(
                    id="rb-cert",
                    kind="runbook",
                    label="TLS Cert Renew",
                    summary="Verify and renew TLS certificates",
                    status="active",
                    data_json=json.dumps(
                        {
                            "primary_name": "TLS Cert Renew",
                            "runbook_status": "active",
                            "risk_level": "disruptive",
                            "approval_required": True,
                        }
                    ),
                ),
                CatalogObject(
                    id="adr-tls",
                    kind="decision",
                    label="ADR-014 DNS-01 TLS",
                    summary="Use DNS-01 across internal services",
                    status="active",
                    data_json=json.dumps(
                        {
                            "primary_name": "ADR-014 DNS-01 TLS",
                            "decision_status": "accepted",
                        }
                    ),
                ),
                CatalogObject(
                    id="cred-acme",
                    kind="credential_reference",
                    label="Cloudflare DNS-01 Token",
                    summary="Scoped DNS-01 token metadata",
                    status="active",
                    data_json=json.dumps(
                        {
                            "primary_name": "Cloudflare DNS-01 Token",
                            "provider": "safe",
                            "reference": secret_marker,
                        }
                    ),
                ),
                CatalogObject(
                    id="svc-edge",
                    instance_id="inst-svc-edge",
                    kind="service",
                    label="Traefik Edge",
                    summary="Reverse proxy",
                    status="active",
                    lifecycle="active",
                    health="degraded",
                    data_json=json.dumps(svc_data),
                ),
            ]
        )
        session.flush()
        session.add(
            ServiceObservation(
                object_id="svc-edge",
                object_instance_id="inst-svc-edge",
                provider="builtin_http",
                target_fingerprint=fp,
                state="down",
                last_checked_at=now,
                last_success_at=now - timedelta(minutes=42),
            )
        )
        session.add(
            ServiceReleaseObservation(
                object_id="svc-edge",
                object_instance_id="inst-svc-edge",
                provider="github_releases",
                target_key=rel_target.cache_key,
                latest_version="3.2.1",
                latest_tag="v3.2.1",
                last_checked_at=now,
                last_success_at=now,
            )
        )
        session.commit()

    runbooks = shell_client.get("/runbooks")
    assert runbooks.status_code == 200
    assert runbooks.headers.get("cache-control") == "private, no-store"
    assert "TLS Cert Renew" in runbooks.text
    assert 'href="/objects/rb-cert?edit=runbook"' in runbooks.text
    assert "data-sortable-table" in runbooks.text

    decisions = shell_client.get("/decisions")
    assert decisions.status_code == 200
    assert decisions.headers.get("cache-control") == "private, no-store"
    assert "ADR-014 DNS-01 TLS" in decisions.text
    assert 'href="/objects/adr-tls?edit=decision"' in decisions.text
    assert "data-sortable-table" in decisions.text

    credentials = shell_client.get("/credentials")
    assert credentials.status_code == 200
    assert credentials.headers.get("cache-control") == "private, no-store"
    assert "Cloudflare DNS-01 Token" in credentials.text
    assert 'href="/objects/cred-acme?edit=overview"' in credentials.text
    assert "data-sortable-table" in credentials.text
    # Fail-closed: secret reference content MUST NEVER leak in overview HTML!
    assert secret_marker not in credentials.text

    catalog = shell_client.get("/")
    assert catalog.status_code == 200
    assert "data-col-picker" in catalog.text
    assert 'data-col-toggle="updated"' in catalog.text
    assert 'data-col-toggle="labels"' in catalog.text
    assert 'data-col-toggle="lifecycle"' in catalog.text
    assert "data-sortable-table" in catalog.text
    assert "bw-status-since" in catalog.text
    assert "state-update" in catalog.text
    assert "3.2.1" in catalog.text
    assert "bw-sb-count" in catalog.text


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
