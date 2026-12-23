"""Shared stylesheet URLs must follow the packaged bytes on every UI surface."""

import re
from hashlib import sha256
from pathlib import Path

from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.ui.rendering import _build_templates


def test_shared_stylesheet_matches_served_content_across_pages(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
) -> None:
    pages = [root_client.get("/auth", follow_redirects=False)]
    _login(root_client, root_state["owner_session"])
    for path in ("/", "/objects/existing-object", "/projects", "/workspace/search"):
        pages.append(root_client.get(path, follow_redirects=False))
    _login(root_client, root_state["admin_session"])
    pages.append(root_client.get("/admin/principals", follow_redirects=False))

    links = {}
    for page in pages:
        assert page.status_code == 200, page.url
        links[page.url.path] = re.findall(r'href="(/static/app\.css[^"]*)"', page.text)

    asset = root_client.get("/static/app.css")
    assert asset.status_code == 200
    version = sha256(asset.content).hexdigest()[:16]
    assert links == {path: [f"/static/app.css?v={version}"] for path in links}


def test_stylesheet_link_changes_only_with_packaged_bytes(tmp_path: Path) -> None:
    def render_link(css: bytes) -> str:
        (tmp_path / "app.css").write_bytes(css)
        return _build_templates(tmp_path).get_template("_app_stylesheet.html").render()

    original = render_link(b"body { color: red; }")
    assert render_link(b"body { color: red; }") == original
    assert render_link(b"body { color: tan; }") != original
