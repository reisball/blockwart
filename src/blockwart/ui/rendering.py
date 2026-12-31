"""Shared Jinja environment for the packaged browser UI."""

from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

from fastapi.templating import Jinja2Templates

from blockwart.ui.object_icons import object_icon_key
from blockwart.ui.paths import STATIC_DIR, TEMPLATE_DIR


def workspace_url(kind: str, object_id: str) -> str | None:
    """Primary page for a readable workspace object, not its catalog editor."""
    if kind not in ("project", "runbook"):
        return None
    return f"/{kind}s/{quote(object_id, safe='')}"


def _navigation_assets(assets: dict) -> dict:
    """Expose the same immediate destination to keyboard and pointer selections."""
    result = {}
    for ref, asset in assets.items():
        url = workspace_url(asset["kind"], asset["id"]) if asset["visibility"] == "detail" else None
        result[ref] = {**asset, "workspace_url": url} if url else asset
    return result


def _build_templates(static_dir: Path) -> Jinja2Templates:
    renderer = Jinja2Templates(directory=TEMPLATE_DIR)
    renderer.env.filters["navigation_assets"] = _navigation_assets
    renderer.env.globals["workspace_url"] = workspace_url
    renderer.env.globals["object_icon_key"] = object_icon_key
    # Packaged assets change on upgrade, not per request.
    version = sha256((static_dir / "app.css").read_bytes()).hexdigest()[:16]
    renderer.env.globals["app_css_url"] = f"/static/app.css?v={version}"
    renderer.env.globals["asset_urls"] = {
        asset.name: f"/static/{asset.name}?v={sha256(asset.read_bytes()).hexdigest()[:16]}"
        for asset in static_dir.iterdir()
        if asset.suffix in {".css", ".js"}
    }
    return renderer


templates = _build_templates(STATIC_DIR)
