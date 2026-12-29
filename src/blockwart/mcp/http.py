"""Opt-in stateless Streamable HTTP. No listener or shared client credentials."""

import asyncio
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import Receive, Scope, Send

from blockwart.api.security import require_api_read_only_access
from blockwart.mcp import server
from blockwart.mcp.tool_support import JSON, UpstreamError
from blockwart.services.read_access import ReadAccess


class _LocalAPI:
    """Bridge the synchronous tool callbacks to the same application's v1 routes."""

    def __init__(self, request: Request, name: str):
        self.loop = asyncio.get_running_loop()
        self.transport = httpx.ASGITransport(
            app=request.app,
            client=request.client or ("unknown", 0),
            raise_app_exceptions=False,
        )
        self.headers = {
            "Authorization": request.headers["authorization"],
            "X-Blockwart-Channel": "mcp",
            "X-Correlation-ID": request.state.correlation_id,
        }
        forwarded = request.headers.getlist("x-forwarded-for")
        if forwarded:
            self.headers["X-Forwarded-For"] = ", ".join(forwarded)
        self.safe = name == "blockwart.credential_safe"

    def fetch(self, path: str, params: JSON) -> JSON:
        query = server.encode_query(params)
        return self.request("GET", f"{path}?{query}" if query else path, None, {})

    def request(self, method: str, path: str, body: JSON | None, headers: dict[str, str]) -> JSON:
        # execute_tool runs this callback in a worker. ASGI stays on the owning loop.
        return asyncio.run_coroutine_threadsafe(
            self._dispatch(method, path, body, headers), self.loop
        ).result()

    async def _dispatch(
        self, method: str, path: str, body: JSON | None, headers: dict[str, str]
    ) -> JSON:
        # No sockets, redirects, process token, ambient cookies or shared cookie jar.
        req = httpx.Request(
            method,
            "https://blockwart.invalid" + path,
            headers={**headers, **self.headers},
            json=body,
        )
        if not req.url.path.startswith("/api/v1/"):
            raise ValueError("Invalid tool route")
        response = await self.transport.handle_async_request(req)
        try:
            raw = await response.aread()
            if not response.is_success:
                error = server.translate_api_error(raw)
                error.correlation_id = self.headers["X-Correlation-ID"]
                raise error
            if self.safe and len(raw) > 1048576:
                raise ValueError("response bound")
            return response.json()
        except ValueError as exc:
            raise UpstreamError(
                "upstream_invalid_response", "Blockwart Agent API returned an invalid response."
            ) from exc
        finally:
            await response.aclose()


class _MCPResponse(Response):
    def __init__(self, request: Request, security: TransportSecuritySettings):
        super().__init__()
        self.request = request
        self.security = security

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Per-request server and task group: no session, tool callback or bearer survives.
        protocol = Server(server.SERVER_NAME, version=server.SERVER_VERSION)
        protocol.list_tools()(server.list_tools)

        @protocol.call_tool(validate_input=False)
        async def invoke(name: str, arguments: JSON):
            api = _LocalAPI(self.request, name)
            return await server.execute_tool(
                name,
                arguments,
                fetcher=api.fetch,
                requester=api.request,
                correlation_id=self.request.state.correlation_id,
            )

        manager = StreamableHTTPSessionManager(
            protocol,
            json_response=True,
            stateless=True,
            security_settings=self.security,
            max_request_body_size=1024 * 1024,
        )
        async with manager.run():
            await manager.handle_request(scope, receive, send)


def install_mcp_http(app: FastAPI, host: str) -> None:
    server._install_safe_sdk_logging()
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=[host], allowed_origins=[]
    )
    slots = asyncio.Semaphore(16)

    async def admission(request: Request):
        if slots.locked():
            raise HTTPException(503, "MCP busy")
        async with slots:
            if "mcp-session-id" in request.headers:
                raise HTTPException(404, "Stateless transport")
            if len(request.headers.getlist("authorization")) > 1:
                raise HTTPException(400, "Ambiguous authorization")
            if len(request.headers.getlist("host")) != 1:
                raise HTTPException(400, "Invalid host")
            if "origin" in request.headers and (
                len(request.headers.getlist("origin")) != 1 or not request.headers["origin"]
            ):
                raise HTTPException(403, "Invalid origin")
            yield

    # Admission must not mark a token used before the SDK has even identified
    # the tool. The dispatched v1 endpoint owns normal usage accounting.
    @app.post("/mcp", include_in_schema=False, dependencies=[Depends(admission)])
    async def streamable_http(
        request: Request, access: Annotated[ReadAccess, Depends(require_api_read_only_access)]
    ) -> Response:
        if access.principal.service_token_audience != "mcp":
            raise HTTPException(403, "MCP token required")
        return _MCPResponse(request, security)
