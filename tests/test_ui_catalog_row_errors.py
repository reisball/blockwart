"""Catalog editors must localize errors and retain only safe draft values."""

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.services.catalog import get_object

SENSITIVE = "ghp_" + "x" * 24


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize(
    ("section", "fields", "retained", "de", "en"),
    [
        (
            "installed-software",
            {"software_name": "Draft package"},
            "Draft package",
            "Ein Pflichtfeld fehlt.",
            "A required field is missing.",
        ),
        (
            "installed-software",
            {"software_version": "Draft version"},
            "Draft version",
            "Ein Pflichtfeld fehlt.",
            "A required field is missing.",
        ),
        (
            "installed-software",
            {
                "software_name": "Draft package",
                "software_version": "1.0",
                "software_url": f"https://example.org/{SENSITIVE}",
            },
            "Draft package",
            "Entferne den unzulässigen Schlüssel oder den vertraulichen Wert.",
            "Remove the forbidden secret-shaped key or sensitive value.",
        ),
        (
            "network",
            {"address_interface": "draft0", "address_scope": SENSITIVE},
            "draft0",
            "Adresszeile 1: Die IP ist erforderlich.",
            "Address row 1: IP is required.",
        ),
    ],
)
def test_catalog_row_validation(
    root_client, root_state, lang, section, fields, retained, de, en  # noqa: F811
):
    browser = root_state["owner_session"]
    _login(root_client, browser)
    path = "/objects/existing-object"
    etag = root_client.get(path).headers["etag"]
    with root_state["session_factory"]() as session:
        before = get_object(session, "existing-object")
    response = root_client.post(
        f"{path}/{section}?lang={lang}",
        data={"csrf_token": browser.csrf_token, "if_match": etag, **fields},
        follow_redirects=False,
    )
    assert response.status_code == 422
    message = de if lang == "de" else en
    assert f'role="alert">{message}</div>' in response.text
    assert f'value="{retained}"' in response.text
    assert SENSITIVE not in response.text
    with root_state["session_factory"]() as session:
        after = get_object(session, "existing-object")
        assert after.revision == before.revision
        assert after.data == before.data
