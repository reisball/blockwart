"""Contract for the lifetime of the HTTP admission dependency."""

import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from test_mcp_http import remote  # noqa: F401


def test_http_dependency_teardown_requires_response_lifetime():
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    dependencies = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["dependencies"]
    spec = next(r.specifier for r in map(Requirement, dependencies) if r.name == "fastapi")
    # Earlier versions tear down yield dependencies before Response.__call__.
    assert "0.117.1" not in spec
    assert "0.115.12" not in spec


def test_http_admission_covers_response_processing_and_releases_slots(
    remote, monkeypatch,  # noqa: F811
):
    import asyncio

    import httpx
    from starlette.responses import Response

    from blockwart.mcp.http import _MCPResponse

    client, _, _, (viewer, _, _) = remote

    async def verify():
        entered = asyncio.Queue()
        release = asyncio.Event()

        async def hold_response(self, scope, receive, send):
            entered.put_nowait(None)
            await release.wait()
            await Response(status_code=204)(scope, receive, send)

        monkeypatch.setattr(_MCPResponse, "__call__", hold_response)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {viewer.value}"},
        ) as http:
            tasks = []
            try:
                # Sequential admission keeps database work out of the concurrency check.
                for _ in range(16):
                    tasks.append(asyncio.create_task(http.post("/mcp")))
                    await asyncio.wait_for(entered.get(), timeout=5)
                rejected = await asyncio.wait_for(http.post("/mcp"), timeout=5)
                assert rejected.status_code == 503
            finally:
                release.set()
                results = await asyncio.gather(*tasks)
            assert all(response.status_code == 204 for response in results)
            assert (await http.post("/mcp")).status_code == 204

    asyncio.run(verify())
