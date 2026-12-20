"""Opt-in browser regressions. See docs/ui-browser-tests.md for prerequisites."""

import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from test_ui_shell_redesign import shell_client  # noqa: F401

from blockwart.db.session import transaction
from blockwart.models import AuditEvent, CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object

RUNNER = Path(__file__).with_name("ui_browser.cjs")


@pytest.fixture(scope="module")
def browser_command() -> list[str]:
    if os.getenv("BLOCKWART_UI_BROWSER") != "1":
        pytest.skip("set BLOCKWART_UI_BROWSER=1 to run Chrome tests")
    node = shutil.which("node")
    chrome = shutil.which(os.getenv("CHROME_BIN", "google-chrome"))
    if not node or not chrome:
        pytest.skip("Chrome tests require Node.js and google-chrome (or CHROME_BIN)")
    probe = subprocess.run(
        [node, "-e", "require.resolve('playwright-core')"],
        cwd=RUNNER.parent,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if probe.returncode and "Cannot find module 'playwright-core'" in probe.stderr:
        pytest.skip("Chrome tests require playwright-core (check NODE_PATH)")
    probe.check_returncode()
    return [node, str(RUNNER), chrome]


def test_catalog_and_detail_in_chrome(
    browser_command,
    shell_client,  # noqa: F811
    alembic_session_factory,
):
    with alembic_session_factory() as session, transaction(session):
        for kind, name, health, parent in (
            ("host", "billing-host", "down", None),
            ("service", "billing-api", "healthy", "billing-host"),
            ("service", "ledger-api", "down", "billing-host"),
            ("host", "reports-host", "down", None),
            ("service", "reports-api", "healthy", "reports-host"),
        ):
            upsert_object(
                session,
                CatalogObjectIn(
                    id=name,
                    kind=kind,
                    label=name,
                    lifecycle="active",
                    health=health,
                    data={"schema_version": 1},
                ),
            )
            if parent:
                create_relationship(
                    session,
                    from_ref=f"host:{parent}",
                    relation_type="hosts",
                    to_ref=f"service:{name}",
                )

        # The newer healthy service belongs to the first host in tree order.
        # Down hosts straddle the down service in reverse tree order.
        dates = ("reports-api", "billing-api", "reports-host", "ledger-api", "billing-host")
        for day, name in enumerate(dates, start=1):
            session.get(CatalogObject, name).updated_at = datetime(2026, 3, day, 12, tzinfo=UTC)

        # German day numbers above 12 cannot be parsed as US months by Chrome.
        events = session.scalars(select(AuditEvent).order_by(AuditEvent.id))
        for day, event in enumerate(events, start=16):
            event.created_at = datetime(2026, 3, day, 12, tzinfo=UTC)

    detail = shell_client.get("/objects/billing-api?lang=en")
    detail.raise_for_status()
    error = shell_client.post(
        "/objects/billing-api/monitoring?lang=en",
        data={
            "if_match": detail.headers["etag"],
            "monitoring_enabled": "true",
            "monitoring_provider": "builtin_http",
            "monitoring_interval_overridden": "true",
            "monitoring_interval_seconds": "-1",
        },
        follow_redirects=False,
    )
    assert error.status_code == 422
    catalog = shell_client.get("/?lang=en")
    catalog.raise_for_status()
    activity = shell_client.get("/activity?lang=de").raise_for_status()
    german_catalog = shell_client.get("/?lang=de").raise_for_status()
    pages = [catalog, detail, error, activity, german_catalog]
    assets = {
        path for page in pages for path in re.findall(r'(?:href|src)="(/static/[^"]+)"', page.text)
    }
    for path in sorted(assets):
        pages.append(shell_client.get(path).raise_for_status())

    responses = {
        response.url.raw_path.decode(): {
            "body": response.text,
            "status": response.status_code,
            "contentType": response.headers["content-type"],
        }
        for response in pages
    }
    subprocess.run(browser_command, input=json.dumps(responses), text=True, timeout=90, check=True)
