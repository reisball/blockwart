"""Cross-area contracts for the server-rendered application shell."""

from pathlib import Path

from blockwart.ui.rendering import templates, workspace_url


def test_one_document_and_navigation_owner():
    env = templates.env
    for name in env.list_templates(extensions=("html",)):
        source = Path(env.get_template(name).filename).read_text(encoding="utf-8")
        if name != "_layout.html":
            assert "<html " not in source.lower(), name
            assert 'include "_navigation.html"' not in source, name
        if name != "_navigation.html":
            assert 'class="explorer-topbar"' not in source, name


def test_workspace_destinations_are_typed_and_encoded_once():
    assert workspace_url("project", "a/b") == "/projects/a%2Fb"
    assert workspace_url("runbook", "a#b") == "/runbooks/a%23b"
    assert workspace_url("host", "a") is None
