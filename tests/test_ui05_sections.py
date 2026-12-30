"""Responsive list labels and in-page navigation use the same authorized view as the page."""

import re
from html import unescape
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from blockwart.ui.i18n import load_catalog, translation_context
from blockwart.ui.rendering import templates


def _render(template, locale="en", **context):
    request = Request({
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "query_string": f"lang={locale}".encode(),
    })
    return templates.get_template(template).render(
        request=request, **translation_context(request), **context
    )


@pytest.mark.parametrize("locale", ["en", "de"])
def test_project_list_preserves_localized_column_meaning_when_stacked(locale):
    catalog = load_catalog(locale)
    project = {"id": "p", "label": "<p>", "ref": "project:p", "next_action": "→"}
    page = _render("projects.html", locale, projects=[project], can_create_root=False)

    table = page.split("<table", 1)[1].split("</table>", 1)[0]
    headings = re.findall(r'<th scope="col">([^<]+)</th>', table)
    labels = re.findall(r'data-label="([^"]+)"', table)
    assert labels == headings[1:]  # The first cell is the project title and ref.
    assert catalog["project.workspace.next_action"] in map(unescape, labels)
    assert 'href="/projects/p#work-lists"' in table and "&lt;p&gt;" in table
    assert 'href="/workspace/search"' in page
    assert "create_root=1" not in page


def test_project_jump_targets_follow_disclosure_and_write_permissions():
    context = {
        "object": {"id": "p", "label": "p"},
        "project": {"managed_by_label": "<team>", "review_after": "2030-01-01"},
        "item_summary": {"items": [], "legacy": [], "open": 0, "overdue": 0},
        "can_write": False,
    }
    reader = _render("project_workspace.html", is_stub=False, **context)
    stub = _render("project_workspace.html", is_stub=True, **context)

    assert 'href="#project-instructions-title"' in reader
    assert 'id="project-instructions-title"' in reader
    assert "&lt;team&gt;" in reader and "2030-01-01" in reader
    assert 'href="/projects/p/workspace?kind=item&amp;overdue=true"' in reader
    assert 'method="post"' not in reader and "?edit=true" not in reader
    for private in ("&lt;team&gt;", "2030-01-01", "project-instructions-title", "/projects/p/"):
        assert private not in stub


@pytest.mark.parametrize(
    ("principal_type", "shown", "hidden"),
    [("human", "password", "service-tokens"), ("service_account", "service-tokens", "password")],
)
def test_account_shortcuts_only_target_available_sections(principal_type, shown, hidden):
    detail = {
        "principal": {"id": "p", "principal_type": {"value": principal_type}},
        "direct_grants": [],
        "effective_access": [],
        "service_tokens": [],
    }
    page = _render("principal_detail.html", detail=detail)
    for target in ("account", "assignments", "effective-access", shown):
        assert f'href="#{target}"' in page
        assert page.count(f'id="{target}"') == 1
    assert f'href="#{hidden}"' not in page
    assert f'id="{hidden}"' not in page


@pytest.mark.parametrize("can_write", [False, True])
def test_collection_shortcuts_have_matching_targets(can_write):
    page = _render(
        "project_records.html",
        object={"id": "p", "label": "p"},
        kind="page",
        can_write=can_write,
        values={},
        page=SimpleNamespace(items=[], total=0),
        choices={"relation": []},
        overview={
            "requirements": [],
            "legacy": [],
            "coverage": {"accepted": 0, "denominator": 0, "exceptions": 0},
        },
    )
    assert 'href="#overview"' in page and 'id="overview"' in page
    assert ('href="#editor"' in page) is can_write
    assert ('id="editor"' in page) is can_write
    assert ('action="/projects/p/workspace"' in page) is can_write
