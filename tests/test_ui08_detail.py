"""The full-detail outline and editor targets follow the authorized, localized view."""

import re
from html import unescape

import pytest
from starlette.requests import Request

from blockwart.ui.i18n import load_catalog, translation_context
from blockwart.ui.object_detail import _detail_navigation_context
from blockwart.ui.rendering import templates


def _render(*, lang="en", view="catalog", edit="", writable=False, stub=False):
    request = Request({
        "type": "http",
        "method": "GET",
        "path": "/objects/test",
        "headers": [],
        "query_string": f"lang={lang}&view={view}".encode(),
    })
    return templates.get_template("_object_detail_content.html").render(
        request=request,
        **translation_context(request),
        **_detail_navigation_context(request, "test"),
        object={
            "id": "test",
            "label": "Host <test>",
            "kind": "host",
            "status": "active",
            "visibility": "stub" if stub else "detail",
            "provenance": {"source_type": "manual"},
            "record_state": "valid",
        },
        can_write=writable,
        edit_section=edit,
        ui_schema={"primary_name_label": "Host"},
        primary_name_value="host.example",
        supports_hardware=True,
        supports_installed_software=True,
        hardware_fields=[{"key": "cpu", "label": "CPU", "value": "4 cores"}],
        network={},
        can_edit_network=True,
        can_edit_network_addresses=True,
        access_add_row={},
        csrf_token="csrf-form",
        object_etag="current",
        editor_etag="submitted",
        error="Check <value>" if edit else None,
    )


@pytest.mark.parametrize(("lang", "view"), [("en", "catalog"), ("de", "topology")])
def test_overview_contains_section_navigation_before_read_only_panels(lang, view):
    page = _render(lang=lang, view=view)
    catalog = load_catalog(lang)
    overview = page.split('id="overview"', 1)[1].split("</section>", 1)[0]
    assert "host.example" in overview and "data-section-links" in overview
    assert "Host &lt;test&gt;" in page
    assert "edit=hardware" not in page
    assert "object-permissions-title" not in page
    headings = re.findall(r'<h2 [^>]*id="([^"]+)"[^>]*>([^<]+)</h2>', page)
    assert headings[0] == ("overview", catalog["detail.overview"])
    indices = []
    for anchor, key in [
        ("hardware-title", "detail.hardware"),
        ("installed-software-title", "software.title"),
        ("network-title", "panel.network"),
        ("access-title", "panel.access"),
        ("relationships", "panel.relationships"),
    ]:
        indices.append(headings.index((anchor, catalog[key])))
        assert page.count(f'id="{anchor}"') == 1
    assert indices == sorted(indices)


@pytest.mark.parametrize(("section", "target", "version"), [
    ("hardware", "hardware-title", "current"),
    ("installed-software", "installed-software-title", "submitted"),
    ("network", "network-title", "submitted"),
    ("access", "access-title", "current"),
])
def test_detail_editor_focus_and_version_survive_validation(section, target, version):
    page = _render(edit=section, writable=True)
    assert page.count("data-detail-heading") == 1
    panel = page.split(f'id="{target}"', 1)[1].split("</section>", 1)[0]
    assert 'tabindex="-1" data-detail-heading' in panel.split(">", 1)[0]
    assert "Check &lt;value&gt;" in panel
    assert 'name="csrf_token" value="csrf-form"' in panel
    assert f'name="if_match" value="{version}"' in panel


def test_connections_editor_starts_after_current_links():
    page = _render(edit="relationship-add", writable=True)
    assert page.count("data-detail-heading") == 1
    assert page.index('id="relationships"') < page.index('id="relationship-editor"')
    editor = page.split('id="relationship-editor"', 1)[1]
    assert "data-detail-heading" in editor.split(">", 1)[0]
    assert load_catalog("en")["relationship.create"] in unescape(editor)


def test_discovery_only_detail_does_not_render_outline_or_private_sections():
    page = _render(stub=True)
    assert "restricted-object-panel" in page
    for private in ("data-section-links", "hardware-title", "4 cores", "host.example"):
        assert private not in page
