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


def test_every_screen_uses_an_interaction_surface():
    # A common masthead alone still permits unrelated experiences underneath.
    surfaces = {
        "_collection": "index activity attention release_updates workspace_search principals",
        "index": "inventory",  # A filtered slice of the existing catalog collection.
        "_workspace_list": "projects runbooks",
        "_document": (
            "settings change_password schema_settings principal_detail object_comments "
            "project_records project_record_detail project_citation project_context "
            "research_links workspace_chronology_entry"
        ),
        "_workspace": "project_workspace runbook_workspace",
        "_layout": (
            "graph_explorer auth credential_safe_result form_error placement_preview "
            "principal_grant_preview research_link_preview token_rotation"
        ),
    }
    expected = {page + ".html": base for base, pages in surfaces.items() for page in pages.split()}
    documents = set()
    for name in templates.env.list_templates(extensions=("html",)):
        source = Path(templates.env.get_template(name).filename).read_text(encoding="utf-8")
        if name.startswith("_") or "{% extends " not in source:
            continue
        documents.add(name)
        assert name in expected, name
        assert '{% extends "' + expected[name] + '.html" %}' in source, name
        isolated = expected[name] == "_layout" and name != "graph_explorer.html"
        assert ("{% set standalone = true %}" in source) == isolated, name
    assert documents == set(expected)


def test_workspace_destinations_are_typed_and_encoded_once():
    assert workspace_url("project", "a/b") == "/projects/a%2Fb"
    assert workspace_url("runbook", "a#b") == "/runbooks/a%23b"
    assert workspace_url("host", "a") is None


def test_collection_controls_have_one_owner():
    """Pages supply controls and rows, never a parallel strip, table or inspector."""
    from jinja2 import nodes

    env = templates.env
    for name in env.list_templates(extensions=("html",)):
        source = Path(env.get_template(name).filename).read_text(encoding="utf-8")
        blocks = {block.name for block in env.parse(source).find_all(nodes.Block)}
        if name not in {"_collection.html", "index.html"}:
            assert "filters" not in blocks, name
        if name != "_collection.html":
            for marker in ('class="filter-rail"', 'class="asset-table"', 'class="query-bar"'):
                assert marker not in source, (name, marker)
        if name not in {"_collection.html", "_topology.html", "graph_explorer.html"}:
            assert 'include "_inspector.html"' not in source, name
        if name != "index.html":
            assert 'class="catalog-filters"' not in source, name
            assert 'class="filter-menu' not in source, name
