"""Document selectors belong to URL queries, not catalog field names."""

import pytest
from pydantic import ValidationError

from blockwart.domain.object_schema import is_safe_external_http_url
from blockwart.domain.project_research import Source
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.schemas.project_workspace import ProjectItemIn


@pytest.mark.parametrize("query", ["raw=true", "value=guide", "raw=true&value=latest"])
def test_document_selectors_in_catalog_workspace_and_research_sources(query):
    url = f"https://git.example/README.md?{query}"
    source = {"source_type": "original", "title": "Readme", "url": url}
    for kind, field, fields in (
        ("decision", "docs", {"decision_status": "proposed"}),
        ("runbook", "sources", {"runbook_status": "draft", "approval_required": False}),
        ("project", "sources", {"project_status": "planned", "category": "research"}),
    ):
        entry = source if kind == "decision" else {"id": "guide", **source}
        record = CatalogObjectIn(
            id="docs",
            kind=kind,
            label="Docs",
            data={"schema_version": 1, **fields, field: [entry]},
        )
        assert record.data[field][0]["url"] == url
    item = ProjectItemIn(
        kind="item", title="Docs", item_type="requirement", requirement={"source_url": url}
    )
    assert item.requirement.source_url == url
    assert Source(type="source", retrieved_at="2026-08-24T12:00:00Z", url=url).url == url


@pytest.mark.parametrize("query", ["raw=true", "value=guide"])
def test_document_selectors_do_not_change_health_url_validation(query):
    with pytest.raises(ValidationError, match="health_url"):
        CatalogObjectIn(
            id="app",
            kind="service",
            label="App",
            data={
                "schema_version": 1,
                "endpoints": [
                    {
                        "type": "Web",
                        "url": "https://app.example",
                        "health_url": f"https://app.example/health?{query}",
                    }
                ],
            },
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://git.example/README.md?raw=true&To%6ben=x",
        "https://git.example/README.md?value=guide&password=",
        "https://git.example/README.md?raw_value=x",
        "https://git.example/README.md?credentials=x",
        "https://someone@git.example/README.md?raw=true",
        "https://git.example:bad/README.md?value=guide",
        "https:///README.md?raw=true",
    ],
)
def test_document_selectors_do_not_relax_other_url_checks(url):
    assert not is_safe_external_http_url(url)
    with pytest.raises(ValidationError):
        ProjectItemIn(kind="item", title="Docs", issue_url=url)
    with pytest.raises(ValidationError):
        Source(type="source", retrieved_at="2026-08-24T12:00:00Z", url=url)
