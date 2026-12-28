"""The catalog and linked pages share a single, localized navigation shell."""

import re
from html import unescape

from catalog_root_support import _login, _ui_root_form, root_client, root_state  # noqa: F401


def test_navigation_on_direct_links(root_client, root_state):  # noqa: F811
    _login(root_client, root_state["owner_session"])
    for path, current in [
        ("/attention?kind=host&category=lifecycle", "/attention"),
        ("/activity?event_type=audit", "/activity"),
        ("/projects?project_status=planned", "/projects"),
        ("/workspace/search?q=a%26b", "/workspace/search"),
        ("/release-updates", "/release-updates"),
        ("/objects/existing-object?edit=overview", "/?view=catalog"),
        ("/objects/existing-object/comments", "/?view=catalog"),
        ("/?view=topology", "/?view=topology"),
        ("/", "/?view=catalog"),
        ("/settings", "/settings"),
    ]:
        page = root_client.get(path)
        assert page.status_code == 200, path
        html = unescape(page.text)
        assert html.count('class="explorer-topbar"') == 1, path
        assert html.count('class="language-switcher"') == 1, path
        assert html.count('id="main-content"') == 1, path
        assert 'href="#main-content"' in html, path
        assert 'href="/settings"' in html, path
        header = html.split('<header class="explorer-topbar">')[1].split("</header>")[0]
        active = re.findall(r'<a [^>]*aria-current="page"[^>]*>', header)
        assert len(active) == 1 and f'href="{current}' in active[0], path
        assert html.count('/static/theme.js') == 1, path
        assert html.index('/static/theme.js') < html.index('/static/app.css'), path
        separator = "&" if "?" in path else "?"
        assert f'href="{path}{separator}lang=de"' in html, path


def test_navigation_returns_to_normalized_explorer_state(root_client, root_state):  # noqa: F811
    _login(root_client, root_state["owner_session"])
    page = root_client.get(
        "/objects/existing-object?view=topology&kind=host&topology_mode=network"
        "&services=1&return_state=StateToken_1234&next=https%3A%2F%2Fexample.invalid"
    )
    header = unescape(page.text).split("</header>")[0]
    assert (
        'href="/?view=topology&q=&kind=host&topology_mode=network&services=1'
        '&restore=StateToken_1234"' in header
    )
    assert 'href="https:' not in header


def test_rejected_post_keeps_dialog_without_get_links_to_write_path(
    root_client, root_state,  # noqa: F811
):
    _login(root_client, root_state["owner_session"])
    page = root_client.post(
        "/roots", data=_ui_root_form(root_state, object_id="Invalid Root ID!"),
        follow_redirects=False,
    )
    assert page.status_code == 422
    header, body = page.text.split("</header>", 1)
    assert 'href="/settings"' in header
    assert 'href="/roots' not in header
    assert "data-page-back" not in header
    dialog = body.split('role="dialog"', 1)[1].split("</section>", 1)[0]
    assert 'role="alert"' in dialog
    assert 'value="Invalid Root ID!"' in dialog
