"""The runbook workspace follows the existing personalized HTML policy."""

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from test_personalized_html_cache import _assert_private
from test_ui06_runbooks import BOOK, STEP, _form, books  # noqa: F401

from blockwart.main import _is_principal_scoped_path


def test_private_runbook_pages_and_rejected_step(books):  # noqa: F811
    client, state = books
    _login(client, state["owner_session"])
    responses = [
        client.get("/runbooks"),
        client.get(BOOK),
        client.get(BOOK + "?edit_step=2"),
        client.get("/runbooks/missing"),
        client.post(STEP, data={**_form(client), "step_expected_effect": "  "}),
    ]
    assert [r.status_code for r in responses] == [200, 200, 200, 404, 400]
    for response in responses:
        _assert_private(response)


def test_runbook_redirect_policy_is_segment_bounded(root_client):  # noqa: F811
    assert not _is_principal_scoped_path("/runbooks-public")
    for path in ["/runbooks", BOOK]:
        response = root_client.get(path, follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/auth"
        _assert_private(response)


@pytest.mark.parametrize("kind", ["project", "runbook"])
def test_workflow_tables_dont_offer_inapplicable_health_filters(books, kind):  # noqa: F811
    client, state = books
    _login(client, state["owner_session"])
    # The unfiltered inventory also contains a host with a health state.
    assert "data-filter-health" in client.get("/").text
    page = client.get("/?kind=" + kind)
    assert page.status_code == 200
    assert "data-status-select" not in page.text
    assert "data-filter-health" not in page.text
    assert 'class="connection-count"' in page.text
