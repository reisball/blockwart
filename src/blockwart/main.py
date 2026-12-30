import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker

from blockwart import __version__
from blockwart.api.errors import (
    install_api_error_contract,
    install_batch_request_bound,
    install_request_context,
)
from blockwart.api.routes import admin, agent, auth, catalog, credential_safe, health, v1
from blockwart.config import Settings, get_settings
from blockwart.db.session import build_engine
from blockwart.domain.schema_projection import object_schema_projection
from blockwart.services.login_protection import LoginProtector
from blockwart.services.monitoring import monitoring_settings, run_monitoring_poller
from blockwart.services.release_monitoring import (
    release_monitoring_settings,
    run_release_monitoring_poller,
)
from blockwart.ui.admin import router as admin_ui_router
from blockwart.ui.auth import router as auth_router
from blockwart.ui.credential_safe import router as safe_ui_router
from blockwart.ui.graph_explorer import router as graph_explorer_ui_router
from blockwart.ui.i18n import persist_locale_cookie, validate_locale_catalogs
from blockwart.ui.paths import STATIC_DIR
from blockwart.ui.project_workspace import router as project_records_ui_router
from blockwart.ui.routes import router as ui_router
from blockwart.ui.workspace_search import router as workspace_search_ui_router


def create_app(settings: Settings | None = None) -> FastAPI:
    validate_locale_catalogs()
    resolved_settings = settings or get_settings()
    app = FastAPI(
        title="Blockwart",
        version=__version__,
        lifespan=_app_lifespan(resolved_settings),
        # Security hardening (T-0363): keep the OpenAPI/Swagger surface off the
        # wire. Machine consumers read the schema through app.openapi() and the
        # authenticated /api/v1/mcp-contract endpoint; the UI does not link the
        # docs routes.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = resolved_settings
    app.state.engine = build_engine(resolved_settings.database_url)
    # Each session inherits this application's immutable monitoring snapshots.
    app.state.session_factory = sessionmaker(
        bind=app.state.engine,
        autoflush=False,
        info={
            "blockwart.monitoring": monitoring_settings(resolved_settings),
            "blockwart.release_monitoring": release_monitoring_settings(resolved_settings),
        },
    )
    app.state.login_protector = LoginProtector(
        window_seconds=resolved_settings.auth_login_rate_window_seconds,
        source_attempt_limit=resolved_settings.auth_login_source_attempt_limit,
        account_attempt_limit=resolved_settings.auth_login_account_attempt_limit,
        global_attempt_limit=resolved_settings.auth_login_global_attempt_limit,
        source_challenge_limit=resolved_settings.auth_login_source_challenge_limit,
        global_challenge_limit=resolved_settings.auth_login_global_challenge_limit,
        max_password_concurrency=resolved_settings.auth_password_max_concurrency,
    )
    install_batch_request_bound(app)
    install_api_error_contract(app)
    app.middleware("http")(persist_locale_cookie)
    app.middleware("http")(principal_scoped_cache_control)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(credential_safe.router, prefix="/api")
    app.include_router(safe_ui_router)
    app.include_router(health.router, prefix="/api")
    app.include_router(catalog.router, prefix="/api")
    app.include_router(agent.router, prefix="/api")
    app.include_router(v1.router, prefix="/api")
    app.include_router(admin.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(auth_router)
    app.include_router(admin_ui_router)
    app.include_router(ui_router)
    app.include_router(graph_explorer_ui_router)
    app.include_router(project_records_ui_router)
    app.include_router(workspace_search_ui_router)
    if resolved_settings.mcp_http_host:
        from blockwart.mcp.http import install_mcp_http

        install_mcp_http(app, resolved_settings.mcp_http_host)
    install_request_context(app)
    default_openapi = app.openapi

    def canonical_openapi():
        schema = default_openapi()
        _publish_required_write_headers(schema)
        schema["x-blockwart-object-schema"] = object_schema_projection()
        return schema

    app.openapi = canonical_openapi
    return app


def _publish_required_write_headers(schema: dict) -> None:
    """Keep nullable handler defaults for the established 400/403/428 errors.

    FastAPI derives optional, nullable parameters from those defaults. Only
    promote unconditional write headers; If-Links-Match remains conditional.
    """
    required = {"if-match", "idempotency-key", "x-csrf-token"}
    token_writes = {
        "/api/v1/admin/principals/{principal_id}/tokens",
        "/api/v1/admin/principals/{principal_id}/tokens/rotate",
    }
    for path, methods in schema["paths"].items():
        if not path.startswith("/api/v1/"):
            continue
        for method, operation in methods.items():
            if method not in {"post", "put", "patch", "delete"}:
                continue
            for param in operation.get("parameters", []):
                if param["in"] != "header" or param["name"].lower() not in required:
                    continue
                if (
                    method == "post"
                    and path in token_writes
                    and param["name"].lower() == "if-match"
                ):
                    param["description"] = (
                        "Required for a new operation, not for replay of a completed receipt."
                    )
                    continue
                param["required"] = True
                field = param["schema"]
                if "anyOf" in field:
                    # Preserve constraints such as the CSRF token length.
                    (string,) = (item for item in field.pop("anyOf") if item["type"] != "null")
                    field.update(string)


def _app_lifespan(
    settings: Settings,
) -> Callable[[FastAPI], AsyncIterator[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        tasks: list[asyncio.Task[None]] = []
        if settings.monitoring_poller_enabled:
            tasks.append(asyncio.create_task(run_monitoring_poller(settings, stop_event)))
        if settings.release_monitoring_poller_enabled:
            tasks.append(asyncio.create_task(run_release_monitoring_poller(settings, stop_event)))
        try:
            yield
        finally:
            try:
                stop_event.set()
                await asyncio.gather(*tasks)
            finally:
                await asyncio.to_thread(app.state.engine.dispose)

    return lifespan


async def principal_scoped_cache_control(request: Request, call_next):
    response = await call_next(request)
    if _is_principal_scoped_path(request.url.path):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Pragma"] = "no-cache"
        vary = {
            value.strip() for value in response.headers.get("Vary", "").split(",") if value.strip()
        }
        vary.update({"Authorization", "Cookie"})
        response.headers["Vary"] = ", ".join(sorted(vary))
    return response


def _is_principal_scoped_path(path: str) -> bool:
    return (
        path in {"/", "/mcp"}
        or path in {"/activity", "/attention", "/projects", "/runbooks", "/settings"}
        or path.startswith(("/activity/", "/attention/", "/projects/", "/runbooks/"))
        or path.startswith("/objects")
        or path.startswith("/admin/")
        or path.startswith("/settings/")
        or path.startswith("/api/objects")
        or path.startswith("/api/agent")
        or path.startswith("/api/v1")
    )


def __getattr__(name: str):
    """Defer the ASGI entrypoint until requested, not when importing factory tools."""
    if name == "app":
        globals()["app"] = app = create_app()
        return app
    raise AttributeError(name)
