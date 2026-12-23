"""Contract for the lifetime of the HTTP admission dependency."""

import tomllib
from pathlib import Path

import pytest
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

    from blockwart.mcp.http import _MCPResponse

    client, _, _, (viewer, _, _) = remote

    async def verify():
        entered = asyncio.Queue()

        async def hold_response(self, scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"part", "more_body": True})
            release = asyncio.get_running_loop().create_future()
            entered.put_nowait(release)
            await release
            await send({"type": "http.response.body", "body": b"end"})

        monkeypatch.setattr(_MCPResponse, "__call__", hold_response)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {viewer.value}"},
        ) as http:
            tasks = []

            async def admit():
                task = asyncio.create_task(http.post("/mcp"))
                tasks.append(task)
                release = await asyncio.wait_for(entered.get(), timeout=5)
                return task, release

            async def assert_busy():
                rejected = await asyncio.wait_for(http.post("/mcp"), timeout=5)
                assert rejected.status_code == 503
                assert rejected.json()["detail"] == "MCP busy"

            try:
                # Sequential admission keeps database work out of the concurrency check.
                held = [await admit() for _ in range(16)]
                await assert_busy()

                # Keep the other 15 streams open: a leaked slot prevents the
                # replacement, and an extra release lets the busy probe through.
                completed, release = held.pop()
                release.set_result(None)
                assert (await completed).content == b"partend"
                held.append(await admit())
                await assert_busy()

                cancelled, _ = held.pop()
                cancelled.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await cancelled
                held.append(await admit())
                await assert_busy()

                failed, release = held.pop()
                release.set_exception(RuntimeError("stream failed"))
                with pytest.raises(RuntimeError, match="stream failed"):
                    await failed
                held.append(await admit())
                await assert_busy()

                for _, release in held:
                    release.set_result(None)
                results = await asyncio.gather(*(task for task, _ in held))
                assert all(r.status_code == 200 and r.content == b"partend" for r in results)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(asyncio.wait_for(verify(), timeout=30))
