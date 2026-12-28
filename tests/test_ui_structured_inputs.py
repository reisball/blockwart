"""Catalog input helpers use the original forms, command gates and wire types."""

import re
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import get_object, upsert_object

PATH = "/objects/book"
BASE = {"runbook_status": "draft", "approval_required": "false"}
OFFSET = "2028-03-01T00:15:12+05:45"


@pytest.fixture
def book(root_client, root_state):  # noqa: F811
    with root_state["session_factory"]() as session, transaction(session):
        for key, kind, role, data in [
            ("west", "host", Role.VIEWER, {}),
            ("east", "host", Role.VIEWER, {}),
            ("stub", "host", Role.DISCOVERER, {}),
            ("concealed", "host", None, {}),
            ("other", "decision", Role.VIEWER, {"decision_status": "proposed"}),
            (
                "book", "runbook", Role.EDITOR,
                {**BASE, "approval_required": False, "applies_to": ["host:west"]},
            ),
        ]:
            upsert_object(
                session,
                CatalogObjectIn(
                    id=key, kind=kind, label="Same label", data={"schema_version": 1, **data},
                ),
            )
            if role:
                create_object_grant(
                    session, principal_id=root_state["human_admin_id"], object_id=key, role=role,
                    scope=GrantScope.SELF,
                )
    user = root_state["admin_session"]
    _login(root_client, user)
    return root_client, root_state["session_factory"], {"csrf_token": user.csrf_token, **BASE}


def _preconditions(page):
    return {
        name: unescape(value)
        for name, value in re.findall(
            r'name="(if_match|if_links_match)" value="([^"]*)"', page.text
        )
    }


def test_permitted_choices_and_reference_round_trip(book):
    client, sessions, form = book
    page = client.get(PATH + "?edit=runbook")
    picker = page.text.split('data-reference-for="applies_to"', 1)[1].split("</select>", 1)[0]
    for key in ("west", "east"):
        assert f'value="host:{key}">Same label · host:{key}' in picker
    assert "host:stub" not in picker and "decision:other" not in picker
    assert "host:concealed" not in page.text

    forbidden = form | _preconditions(page) | {"applies_to": "host:stub"}
    assert client.post(PATH, data=forbidden, follow_redirects=False).status_code == 404
    data = form | _preconditions(page) | {"applies_to": "host:west\nhost:east"}
    assert client.post(PATH, data=data, follow_redirects=False).status_code == 303
    new_page = client.get(PATH + "?edit=runbook")
    assert "host:west\nhost:east" in new_page.text
    unrelated = form | _preconditions(new_page) | {"purpose": "Only edit the purpose"}
    assert client.post(PATH, data=unrelated, follow_redirects=False).status_code == 303
    with sessions() as session:
        assert get_object(session, "book").data["applies_to"] == ["host:west", "host:east"]

    confirmed = form | _preconditions(client.get(PATH + "?edit=runbook")) | {"applies_to": ""}
    assert client.post(PATH, data=confirmed, follow_redirects=False).status_code == 303
    with sessions() as session:
        assert "applies_to" not in get_object(session, "book").data


@pytest.mark.parametrize("language", ["en", "de"])
def test_timestamp_blank_invalid_offset_and_utc_round_trip(book, language):
    client, sessions, form = book
    path = PATH + "?edit=runbook&lang=" + language
    page = client.get(path)
    assert 'type="datetime-local"' in page.text
    assert "UTC offset" in page.text if language == "en" else "UTC-Versatz" in page.text
    with sessions() as session:
        initial_revision = get_object(session, "book").revision
    invalid = "2027-02-29T13:02:00-03:30"
    data = form | _preconditions(page) | {
        "applies_to": "host:west", "last_verified_at": OFFSET, "review_after": invalid,
    }
    rejected = client.post(path, data=data, follow_redirects=False)
    assert rejected.status_code == 422
    assert invalid in rejected.text and OFFSET in rejected.text
    message = (
        "Check the Runbook field: Review after." if language == "en"
        else "Runbook-Feld prüfen: Prüfen nach."
    )
    assert message in rejected.text
    with sessions() as session:
        assert get_object(session, "book").revision == initial_revision
    data["review_after"] = ""
    assert client.post(path, data=data, follow_redirects=False).status_code == 303
    canonical = "2028-02-29T18:30:12Z"
    assert canonical in client.get(path).text
    with sessions() as session:
        saved = get_object(session, "book")
        assert saved.data["last_verified_at"] == canonical
        assert "review_after" not in saved.data


@pytest.mark.parametrize("offset", ["+05:99", "-00:60"])
def test_text_fallback_rejects_offset_before_normalization(book, offset):
    client, sessions, form = book
    path = PATH + "?edit=runbook&lang=en"
    invalid = "2028-03-01T00:15:12" + offset
    page = client.get(path)
    data = form | _preconditions(page) | {"review_after": invalid}
    rejected = client.post(path, data=data, follow_redirects=False)
    assert rejected.status_code == 422
    assert "Check the Runbook field: Review after." in rejected.text and invalid in rejected.text
    assert rejected.headers["etag"] == page.headers["etag"]
    with sessions() as session:
        assert "review_after" not in get_object(session, "book").data


PROJECT = {"category": "research", "project_status": "planned"}


@pytest.mark.parametrize(("editor", "fields", "link"), [
    ("decision", {"decision_status": "proposed"}, "applies_to"),
    ("runbook", {"runbook_status": "draft", "approval_required": False}, "applies_to"),
    ("project", PROJECT, "related_assets"),
    ("workspace", PROJECT, "related_assets"),
])
def test_correcting_invalid_date_keeps_confirmed_link_removal(
    root_client, root_state, editor, fields, link,  # noqa: F811
):
    workspace = editor == "workspace"
    kind = "project" if workspace else editor
    data = {"schema_version": 1, **fields, link: ["host:scope"]}
    with root_state["session_factory"]() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(id="scope", kind="host", label="Host", data={"schema_version": 1}),
        )
        upsert_object(session, CatalogObjectIn(id="task", kind=kind, label="Task", data=data))
    user = root_state["owner_session"]
    _login(root_client, user)
    path = "/projects/task/work" if workspace else "/objects/task"
    page = root_client.get("/projects/task?edit=true" if workspace else path + "?edit=" + editor)
    conditions = _preconditions(page)
    assert "if_links_match" in conditions
    form = {"csrf_token": user.csrf_token, link: "", **fields}
    draft = form | conditions | {"review_after": "bad"}
    rejected = root_client.post(path, data=draft, follow_redirects=False)
    assert rejected.status_code == (400 if workspace else 422)
    retry = form | _preconditions(rejected) | {"review_after": OFFSET}
    saved = root_client.post(path, data=retry, follow_redirects=False)
    assert saved.status_code == 303
    assert _preconditions(rejected) == conditions
    with root_state["session_factory"]() as session:
        task = get_object(session, "task")
        assert link not in task.data and task.revision == 2
        assert task.data["review_after"] == "2028-02-29T18:30:12Z"


@pytest.mark.parametrize(("confirmation", "expected"), [
    (None, None), ("not-a-link-digest", None), ("0" * 64, "0" * 64),
], ids=["missing", "malformed", "stale"])
def test_retry_never_refreshes_link_confirmation(book, confirmation, expected):
    client, sessions, form = book
    page = client.get(PATH + "?edit=runbook")
    draft = form | {"if_match": page.headers["etag"], "applies_to": "", "review_after": "bad"}
    if confirmation:
        draft["if_links_match"] = confirmation
    rejected = client.post(PATH, data=draft, follow_redirects=False)
    assert rejected.status_code == 422 and "not-a-link-digest" not in rejected.text
    conditions = _preconditions(rejected)
    assert conditions.get("if_links_match") == expected
    retry = form | conditions | {"applies_to": "", "review_after": OFFSET}
    assert client.post(PATH, data=retry, follow_redirects=False).status_code == 412
    with sessions() as session:
        assert get_object(session, "book").data["applies_to"] == ["host:west"]


def test_existing_compact_offset_is_still_accepted(book):
    client, sessions, form = book
    path = PATH + "?edit=runbook&lang=en"
    data = form | _preconditions(client.get(path)) | {
        "last_verified_at": "2028-03-01T00:15:12+0545",
    }
    assert client.post(path, data=data, follow_redirects=False).status_code == 303
    with sessions() as session:
        assert get_object(session, "book").data["last_verified_at"] == "2028-02-29T18:30:12Z"
