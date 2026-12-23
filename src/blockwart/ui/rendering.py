"""Shared Jinja environment for the packaged browser UI."""

from hashlib import sha256
from pathlib import Path

from fastapi.templating import Jinja2Templates

from blockwart.ui.paths import STATIC_DIR, TEMPLATE_DIR


def _build_templates(static_dir: Path) -> Jinja2Templates:
    renderer = Jinja2Templates(directory=TEMPLATE_DIR)
    # Packaged assets change on upgrade, not per request.
    version = sha256((static_dir / "app.css").read_bytes()).hexdigest()[:16]
    renderer.env.globals["app_css_url"] = f"/static/app.css?v={version}"
    return renderer


templates = _build_templates(STATIC_DIR)
