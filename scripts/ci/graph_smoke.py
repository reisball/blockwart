"""Exercise the installed graph API and stdio wrapper on a disposable PostgreSQL DB."""

import asyncio
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

import httpx
import uvicorn
from installed_package_smoke import _tool_payload, mcp_parameters
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session

from blockwart.config import Settings
from blockwart.db.graph_storage import install_graph_storage
from blockwart.db.migrations import upgrade_database
from blockwart.domain.auth import GrantScope, Role
from blockwart.main import create_app
from blockwart.models import Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_service_account, issue_service_token

HOST = "host:machine"
SYSTEM = "system:guest"
PROVIDER = "service:provider"
CONSUMER = "service:consumer"


@contextmanager
def disposable_database() -> Iterator[str]:
    """Only use an explicit local test server; never upgrade the supplied database."""
    url = make_url(os.environ["BLOCKWART_TEST_PG_URL"])
    host = url.query.get("host", url.host)
    if (
        url.get_backend_name() != "postgresql"
        or not url.username
        or not url.database
        or not isinstance(host, str)
        or "," in host
        or (host not in ("localhost", "127.0.0.1", "::1") and not host.startswith("/"))
        or set(url.query) - {"host", "port"}
        or (url.host and "host" in url.query)
    ):
        raise ValueError("An explicit local disposable PostgreSQL fixture is required")
    name = "bw_graph_smoke_" + uuid4().hex
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
            try:
                yield url.set(database=name).render_as_string(hide_password=False)
            finally:
                conn.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        admin.dispose()


def seed_graph(engine: Engine) -> tuple[str, str]:
    with engine.begin() as conn:
        install_graph_storage(conn)
    with Session(engine) as session, session.begin():
        principal = create_service_account(session, login="graph.smoke", display_name="Smoke")
        for ref in (HOST, SYSTEM, PROVIDER, CONSUMER):
            kind, key = ref.split(":")
            upsert_object(
                session,
                CatalogObjectIn(id=key, kind=kind, label=key, data={"schema_version": 1}),
            )
            create_object_grant(
                session,
                principal_id=principal.id,
                object_id=key,
                role=Role.OWNER,
                scope=GrantScope.SELF,
            )
        for source, relation, target in (
            (HOST, "hosts", SYSTEM),
            (SYSTEM, "hosts", PROVIDER),
            (CONSUMER, "depends_on", PROVIDER),
        ):
            session.add(Relationship(from_ref=source, relation_type=relation, to_ref=target))
        api, mcp = (
            issue_service_token(
                session, principal_id=principal.id, name=audience, audience=audience
            )
            for audience in ("api", "mcp")
        )
        return api.value, mcp.value


async def check_impact(base_url: str, api: str, mcp: str) -> None:
    query = {
        "start_ref": HOST,
        "direction": "impact",
        "relations": ["catalog.hosts", "catalog.depends_on"],
        "depth": 3,
    }
    async with httpx.AsyncClient(base_url=base_url, trust_env=False) as client:
        response = await client.get(
            "/api/v1/graph", params=query, headers={"Authorization": f"Bearer {api}"}
        )
        response.raise_for_status()
        result = response.json()

    async with stdio_client(mcp_parameters(mcp, base_url)) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=10)) as session:
            await session.initialize()
            assert _tool_payload(await session.call_tool("blockwart.query_graph", query)) == result

    # The dependency is traversed backwards but retains its canonical source and origin.
    # Each object was created at revision 1 and advanced once by its Owner grant.
    host, system, provider, consumer = (
        {"ref": ref, "revision": 2} for ref in (HOST, SYSTEM, PROVIDER, CONSUMER)
    )
    steps = [
        {
            "source": source,
            "target": target,
            "origin": source,
            "relation": relation,
            "incoming": incoming,
        }
        for source, relation, target, incoming in (
            (host, "catalog.hosts", system, False),
            (system, "catalog.hosts", provider, False),
            (consumer, "catalog.depends_on", provider, True),
        )
    ]
    assert result == {
        "start_ref": HOST,
        "direction": "impact",
        "nodes": [system, provider, consumer],
        "paths": [steps[:1], steps[:2], steps],
        "truncated": [],
        "observed": False,
    }


async def smoke(database_url: str) -> None:
    upgrade_database(database_url)
    app = create_app(Settings(database_url=database_url))
    try:
        api, mcp = seed_graph(app.state.engine)
        # Keep the existing SQLite smoke on :8000. Bind a private ephemeral port
        # before starting this server, so the wrapper cannot hit another process.
        config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
        server = uvicorn.Server(config)
        with config.bind_socket() as sock:
            port = sock.getsockname()[1]
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(30):
                    while not server.started and not task.done():
                        await asyncio.sleep(0.05)
                    assert server.started
                    await check_impact(f"http://127.0.0.1:{port}", api, mcp)
            finally:
                server.should_exit = True
                await task
    finally:
        app.state.engine.dispose()


if __name__ == "__main__":
    with disposable_database() as database_url:
        asyncio.run(smoke(database_url))
    print("installed_graph=passed backend=postgresql direction=impact transport=rest+stdio")
