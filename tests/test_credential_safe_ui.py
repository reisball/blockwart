"""Explicit browser value actions use current rights, CSRF and no-store."""
import json

import pytest
from fastapi import HTTPException
from safe_ui_support import fake_safe, seed_safe
from test_reference_content_ui_315 import (  # noqa: F401
    REFERENCE_ID,
    reference_browser,
    root_client,
    root_state,
)

from blockwart.db.session import transaction
from blockwart.domain.auth import Role
from blockwart.models import AuditEvent
from blockwart.services.credential_safe import Bao

SYNTHETIC = "synthetic-ui-safe-value-335"


@pytest.mark.parametrize("role,read_status,write_status", [
    (Role.VIEWER, 403, 403),
    (Role.EDITOR, 403, 403),
    (Role.REFERENCE_CONTENT_READER, 200, 403),
    (Role.REFERENCE_CONTENT_EDITOR, 403, 200),
    (Role.OWNER, 200, 200),
])
def test_no_prefetch_explicit_reveal_and_blind_write(
    reference_browser, monkeypatch, role, read_status, write_status,  # noqa: F811
):
    client, browser, factory = reference_browser(role)
    with factory() as session, transaction(session):
        seed_safe(session, REFERENCE_ID)
    calls = []
    monkeypatch.setattr(Bao, "__init__", lambda *args: None)

    def backend(self, method, path, body=None):
        calls.append((method, path, body))
        if method == "POST":
            return {"data": {"version": 1}}
        return {"data": {"data": {"fields": {"password": SYNTHETIC}, "deleted": False},
                         "metadata": {"version": 1}}}

    monkeypatch.setattr(Bao, "request", backend)
    state = client.app.state
    monkeypatch.setattr(
        state, "settings", state.settings.model_copy(
            update={"safe_url": "https://example.invalid", "safe_auth_file": "/synthetic-489"}
        ),
    )
    page = client.get(f"/objects/{REFERENCE_ID}?lang=en")
    assert page.status_code == 200 and SYNTHETIC not in page.text
    assert ('value="read"' in page.text) is (read_status == 200)
    assert ("data-safe-editor" in page.text) is (write_status == 200)
    assert ('value="restore"' in page.text) is (write_status == 200)
    assert 'value="undelete"' not in page.text
    assert "data-safe-copy" not in page.text
    assert not calls
    url = f"/objects/{REFERENCE_ID}/safe"
    assert client.post(url, data={"action": "read", "csrf_token": "invalid"}).status_code == 403
    assert not calls
    reveal = client.post(url, data={"action": "read", "csrf_token": browser.csrf_token})
    assert reveal.status_code == read_status
    assert (SYNTHETIC in reveal.text) is (read_status == 200)
    assert ("data-safe-copy" in reveal.text) is (read_status == 200)
    assert "no-store" in reveal.headers["Cache-Control"]
    write = client.post(url, data={"action": "write", "cas": "0",
                                  "fields_json": json.dumps({"password": SYNTHETIC}),
                                  "csrf_token": browser.csrf_token})
    assert write.status_code == write_status and SYNTHETIC not in write.text
    assert "data-safe-copy" not in write.text


@pytest.mark.parametrize("role", [
    Role.VIEWER, Role.REFERENCE_CONTENT_READER, Role.REFERENCE_CONTENT_EDITOR, Role.OWNER,
])
def test_safe_recovery_and_version_checks(
    reference_browser, monkeypatch, role,  # noqa: F811
):
    client, browser, factory = reference_browser(role)
    with factory() as session, transaction(session):
        seed_safe(session, REFERENCE_ID)
    versions = [
        {"deleted": False, "fields": {"key": SYNTHETIC + "\n"}, "preset": "key"},
        {"deleted": False, "fields": {"token": SYNTHETIC}, "preset": "token"},
    ]
    calls = fake_safe(monkeypatch, versions)

    def send(action, status, **values):
        response = client.post(f"/objects/{REFERENCE_ID}/safe?lang=en", data={
            "csrf_token": browser.csrf_token, "action": action, **values,
        })
        assert response.status_code == status
        assert SYNTHETIC not in response.text and "data-safe-copy" not in response.text
        assert "no-store" in response.headers["Cache-Control"]
        return response.text

    if role in {Role.VIEWER, Role.REFERENCE_CONTENT_READER}:
        for action in ("restore", "undelete"):
            send(action, 403, cas=2, version=1)
        assert not calls
        return

    send("restore", 428, version=1)
    send("restore", 422, cas=2)
    assert not calls
    assert "Version 3" in send("restore", 200, cas=2, version=1)
    assert versions[2]["fields"] == versions[0]["fields"]
    send("delete", 200, cas=3)
    assert versions[3]["deleted"] is True
    assert "Version 5" in send("undelete", 200, cas=4, version=1)
    assert versions[4]["fields"] == versions[0]["fields"]
    assert versions[1]["preset"] == "token" and versions[3]["deleted"] is True

    calls.clear()
    assert "deleted" in send("restore", 409, cas=5, version=4)
    assert [method for method, _ in calls] == ["GET"]
    assert "conflict" in send("restore", 409, cas=3, version=2)
    assert [method for method, _ in calls] == ["GET", "GET", "POST"]
    assert len(versions) == 5
    if role == Role.REFERENCE_CONTENT_EDITOR:
        calls.clear()
        send("read", 403, version=5)
        send("history", 403)
        assert not calls
    else:
        send("history", 200)
    with factory() as session:
        events = session.query(AuditEvent).all()
        assert all(SYNTHETIC not in (event.details_json or "") for event in events)
        for action in ("restore", "undelete"):
            assert any(event.action == "credential_safe_" + action
                       and json.loads(event.details_json)["state"] == "succeeded"
                       for event in events)


def test_safe_invalid_fields_do_not_echo_input(
    reference_browser, monkeypatch,  # noqa: F811
):
    client, browser, factory = reference_browser(Role.REFERENCE_CONTENT_EDITOR)
    with factory() as session, transaction(session):
        seed_safe(session, REFERENCE_ID)
    calls = fake_safe(monkeypatch, [])
    for fields, preset in [
        ({"": SYNTHETIC}, "other"), ({"k": SYNTHETIC}, SYNTHETIC),
        ({"token": [SYNTHETIC]}, "token"), ({"k": SYNTHETIC * 3000}, "key"),
    ]:
        response = client.post(f"/objects/{REFERENCE_ID}/safe?lang=de", data={
            "csrf_token": browser.csrf_token, "action": "write", "cas": 0,
            "fields_json": json.dumps(fields), "preset": preset,
        })
        assert response.status_code == 422 and SYNTHETIC not in response.text
        assert "Feld" in response.text
    assert not calls


def test_safe_recovery_lost_response_never_replays_or_reveals(
    reference_browser, monkeypatch,  # noqa: F811
):
    client, browser, factory = reference_browser(Role.REFERENCE_CONTENT_EDITOR)
    with factory() as session, transaction(session):
        seed_safe(session, REFERENCE_ID)
    versions = [{"deleted": False, "fields": {"key": SYNTHETIC}}, {"deleted": True}]
    calls = fake_safe(monkeypatch, versions)
    request = Bao.request

    def lost(self, method, path, body=None):
        response = request(self, method, path, body)
        if method == "POST":
            raise HTTPException(503, SYNTHETIC)
        return response

    monkeypatch.setattr(Bao, "request", lost)
    data = {"action": "restore", "cas": 2, "version": 1, "csrf_token": browser.csrf_token}
    url = f"/objects/{REFERENCE_ID}/safe?lang=en"
    failed = client.post(url, data=data)
    assert failed.status_code == 503 and "may have completed" in failed.text
    assert SYNTHETIC not in failed.text and "<form" not in failed.text
    assert [method for method, _ in calls] == ["GET", "POST"]
    # Even an explicit resubmission reconciles the prior dispatch, not a second write.
    receipt = client.post(url, data=data)
    assert receipt.status_code == 200 and "Version 3" in receipt.text
    assert SYNTHETIC not in receipt.text and "data-safe-copy" not in receipt.text
    assert [method for method, _ in calls] == ["GET", "POST", "GET"]
    assert calls[-1][1].endswith("?version=3") and len(versions) == 3
