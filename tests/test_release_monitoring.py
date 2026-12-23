from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select, update

import blockwart.services.release_github as github_provider
import blockwart.services.release_monitoring as release_service
from blockwart.api.deps import get_session
from blockwart.config import RELEASE_MONITORING_MAX_RESPONSE_BYTES, Settings
from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Permission, PrincipalContext, PrincipalType, Role
from blockwart.domain.release_monitoring import (
    GithubReleaseTarget,
    ReleaseObservation,
    compare_versions,
    read_release_monitoring_config,
    release_monitoring_view,
)
from blockwart.main import create_app
from blockwart.models import (
    AuditEvent,
    CatalogObject,
    ServiceReleaseCheckLease,
    ServiceReleaseObservation,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_service_account, issue_service_token
from blockwart.services.policy import PolicySnapshot
from blockwart.services.read_access import ReadAccess
from blockwart.services.release_github import GithubReleaseRequest
from blockwart.services.release_monitoring import (
    ReleaseMonitoringSettings,
    check_service_release,
    query_release_overview,
    run_due_release_checks,
    synchronize_release_schedule,
)

NOW = datetime(2026, 8, 25, 12, 0, tzinfo=UTC)


def _service(
    object_id: str,
    *,
    running_version: str = "1.0.0",
    enabled: bool = True,
    installed_software: list[dict] | None = None,
) -> CatalogObjectIn:
    data: dict = {
        "schema_version": 1,
        "service_information": {"running_version": running_version},
        "release_monitoring": {
            "enabled": enabled,
            "provider": "github_releases",
            "github": {"owner": "example-org", "repo": "example-service"},
        },
    }
    if installed_software is not None:
        data["installed_software"] = installed_software
    return CatalogObjectIn(
        id=object_id,
        kind="service",
        label=object_id,
        lifecycle="active",
        health="healthy",
        data=data,
    )


def _access(*readable: str, discoverable: tuple[str, ...] = ()) -> ReadAccess:
    permissions = {
        object_id: frozenset({Permission.DISCOVER, Permission.READ}) for object_id in readable
    }
    permissions.update({object_id: frozenset({Permission.DISCOVER}) for object_id in discoverable})
    return ReadAccess(
        principal=PrincipalContext(
            id="release-reader",
            principal_type=PrincipalType.HUMAN,
            login="release-reader",
            display_name="Release Reader",
        ),
        policy=PolicySnapshot(
            principal_id="release-reader",
            _permissions=permissions,
            _grants={},
        ),
    )


def _observed(tag: str = "v1.2.0", *, checked_at: datetime = NOW) -> ReleaseObservation:
    return ReleaseObservation(
        provider="github_releases",
        outcome="observed",
        checked_at=checked_at,
        latest_tag=tag,
        latest_version=tag.removeprefix("v"),
        released_at=checked_at - timedelta(days=1),
        etag='"release-etag"',
        http_status=200,
    )


def test_configuration_is_closed_opt_in_and_service_only() -> None:
    absent = read_release_monitoring_config({"schema_version": 1})
    assert absent.enabled is False
    assert absent.interval_seconds == 86400
    disabled = CatalogObjectIn(
        id="explicitly-disabled",
        kind="service",
        label="Disabled",
        data={
            "schema_version": 1,
            "service_information": {"running_version": "1.0.0"},
            "release_monitoring": {"enabled": False, "provider": "github_releases"},
        },
    )
    assert disabled.data["release_monitoring"] == {
        "enabled": False,
        "provider": "github_releases",
    }
    assert _service("configured").data["release_monitoring"]["github"] == {
        "owner": "example-org",
        "repo": "example-service",
    }
    with pytest.raises(ValidationError):
        CatalogObjectIn(
            id="host-monitor",
            kind="host",
            label="Host monitor",
            lifecycle="active",
            health="healthy",
            data=_service("source").data,
        )
    with pytest.raises(ValidationError):
        CatalogObjectIn(
            **_service("invalid-owner").model_dump()
            | {
                "data": {
                    **_service("invalid-owner").data,
                    "release_monitoring": {
                        "enabled": True,
                        "provider": "github_releases",
                        "github": {
                            "owner": "https://github.com/example-org",
                            "repo": "service",
                        },
                    },
                }
            }
        )
    with pytest.raises(ValidationError):
        _service(
            "installed-is-not-a-source",
            installed_software=[{"name": "example", "version": "9.9.9"}],
        )


@pytest.mark.parametrize(
    ("running", "latest", "expected"),
    [
        ("1.2.3", "v1.2.3", "current"),
        ("1.2.3", "1.2.4", "update_available"),
        ("2.0", "1.9.9", "current"),
        ("2.0.0-rc1", "2.0.0", "unknown"),
        ("2026.08", "2026.09", "update_available"),
        ("2026-Q3", "2026-Q4", "unknown"),
        ("release-a", "release-b", "unknown"),
    ],
)
def test_version_comparison_is_conservative(running, latest, expected) -> None:
    assert compare_versions(running, latest) == expected


def test_projection_ignores_free_sources_and_any_installed_software_shape() -> None:
    data = _service("projection").data
    data["sources"] = ["https://attacker.invalid/releases"]
    # This is deliberately injected after schema validation: even a legacy or
    # hand-edited row must never become a second release source.
    data["installed_software"] = [{"name": "example", "version": "99.0.0"}]
    view = release_monitoring_view(
        data=data,
        object_id="projection",
        record=None,
        now=NOW,
    )
    assert view["running_version"] == "1.0.0"
    assert view["latest_version"] is None
    assert view["target"]["api_url"] == (
        "https://api.github.com/repos/example-org/example-service/releases/latest"
    )
    data["service_information"]["running_version"] = "9" * 65
    bounded = release_monitoring_view(
        data=data,
        object_id="projection",
        record=None,
        now=NOW,
    )
    assert bounded["running_version"] is None
    assert bounded["status"] == "unknown"


def test_provider_accepts_only_bounded_stable_latest_release(monkeypatch) -> None:
    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )
    payload = json.dumps(
        {
            "tag_name": "v1.2.0",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-08-24T12:00:00Z",
            "body": "never persisted or projected",
            "html_url": "https://attacker.invalid/not-used",
        }
    ).encode()
    monkeypatch.setattr(
        github_provider,
        "_request",
        lambda **_kwargs: (200, [("ETag", '"safe"')], payload),
    )
    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag=None,
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=65536,
        )
    )
    assert result.outcome == "observed"
    assert result.latest_version == "1.2.0"
    assert result.etag == '"safe"'
    assert not hasattr(result, "body")


def test_provider_wire_is_pinned_tls_conditional_and_credential_free(monkeypatch) -> None:
    body = b'{}'

    class FakeSocket:
        def __init__(self) -> None:
            self.sent = bytearray()
            self.response = bytearray(
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n" + body
            )

        def settimeout(self, _timeout: float) -> None:
            pass

        def send(self, payload) -> int:
            self.sent.extend(payload)
            return len(payload)

        def recv(self, size: int) -> bytes:
            result = bytes(self.response[:size])
            del self.response[:size]
            return result

        def close(self) -> None:
            pass

    sock = FakeSocket()
    connected: dict[str, object] = {}
    tls: dict[str, object] = {}

    def fake_connect(address, *, timeout):
        connected.update(address=address, timeout=timeout)
        return sock

    class FakeContext:
        check_hostname = False
        verify_mode = None

        def wrap_socket(self, wrapped, *, server_hostname):
            tls.update(socket=wrapped, server_hostname=server_hostname)
            return wrapped

    context = FakeContext()
    monkeypatch.setattr(github_provider.socket, "create_connection", fake_connect)
    monkeypatch.setattr(github_provider.ssl, "create_default_context", lambda: context)
    status, _headers, result_body = github_provider._request(
        pinned="140.82.121.6",
        path="/repos/example-org/example-service/releases/latest",
        etag='"cached"',
        connect_timeout=1,
        total_timeout=2,
        max_response_bytes=1024,
    )
    request = bytes(sock.sent).decode("ascii")
    assert (status, result_body) == (200, body)
    assert connected["address"] == ("140.82.121.6", 443)
    assert tls == {"socket": sock, "server_hostname": "api.github.com"}
    assert context.check_hostname is True
    assert context.verify_mode == github_provider.ssl.CERT_REQUIRED
    assert request.startswith(
        "GET /repos/example-org/example-service/releases/latest HTTP/1.1\r\n"
    )
    assert "Host: api.github.com\r\n" in request
    assert "User-Agent: Blockwart-ReleaseMonitor/1\r\n" in request
    assert "If-None-Match: \"cached\"\r\n" in request
    assert "Authorization:" not in request
    assert "Cookie:" not in request
    assert "Proxy-Authorization:" not in request


def test_provider_accepts_large_release_response_under_default_limit(monkeypatch) -> None:
    payload = json.dumps(
        {
            "tag_name": "v1.2.0",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-08-24T12:00:00Z",
            "body": "x" * (256 * 1024),
        }
    ).encode()
    assert 256 * 1024 < len(payload) <= RELEASE_MONITORING_MAX_RESPONSE_BYTES

    class FakeSocket:
        def __init__(self) -> None:
            self.response = bytearray(
                b"HTTP/1.1 200 OK\r\nContent-Length: "
                + str(len(payload)).encode()
                + b"\r\n\r\n"
                + payload
            )

        def settimeout(self, _timeout: float) -> None:
            pass

        def send(self, data: bytes) -> int:
            return len(data)

        def recv(self, size: int) -> bytes:
            result = bytes(self.response[:size])
            del self.response[:size]
            return result

        def close(self) -> None:
            pass

    class FakeContext:
        check_hostname = False
        verify_mode = None

        def wrap_socket(self, wrapped, *, server_hostname):
            assert server_hostname == "api.github.com"
            return wrapped

    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )
    monkeypatch.setattr(
        github_provider.socket,
        "create_connection",
        lambda *_args, **_kwargs: FakeSocket(),
    )
    monkeypatch.setattr(github_provider.ssl, "create_default_context", FakeContext)

    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag=None,
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=ReleaseMonitoringSettings().max_response_bytes,
        )
    )

    assert result.outcome == "observed"
    assert result.latest_version == "1.2.0"


def test_provider_rejects_declared_response_above_default_limit(monkeypatch) -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.recv_sizes: list[int] = []
            self.response = bytearray(
                b"HTTP/1.1 200 OK\r\nContent-Length: "
                + str(RELEASE_MONITORING_MAX_RESPONSE_BYTES + 1).encode()
                + b"\r\n\r\nnot-read"
            )

        def settimeout(self, _timeout: float) -> None:
            pass

        def send(self, data: bytes) -> int:
            return len(data)

        def recv(self, size: int) -> bytes:
            self.recv_sizes.append(size)
            result = bytes(self.response[:size])
            del self.response[:size]
            return result

        def close(self) -> None:
            pass

    class FakeContext:
        check_hostname = False
        verify_mode = None

        def wrap_socket(self, wrapped, *, server_hostname):
            assert server_hostname == "api.github.com"
            return wrapped

    sock = FakeSocket()
    monkeypatch.setattr(
        github_provider.socket,
        "create_connection",
        lambda *_args, **_kwargs: sock,
    )
    monkeypatch.setattr(
        github_provider.ssl,
        "create_default_context",
        FakeContext,
    )
    with pytest.raises(github_provider._GithubFailure) as failure:
        github_provider._request(
            pinned="140.82.121.6",
            path="/repos/example-org/example-service/releases/latest",
            etag=None,
            connect_timeout=1,
            total_timeout=2,
            max_response_bytes=RELEASE_MONITORING_MAX_RESPONSE_BYTES,
        )

    assert failure.value.code == "response_too_large"
    assert set(sock.recv_sizes) == {1}


def test_provider_rejects_streamed_response_above_default_limit(monkeypatch) -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.response = bytearray(
                b"HTTP/1.1 200 OK\r\n\r\n"
                + b"x" * (RELEASE_MONITORING_MAX_RESPONSE_BYTES + 1)
            )

        def settimeout(self, _timeout: float) -> None:
            pass

        def send(self, data: bytes) -> int:
            return len(data)

        def recv(self, size: int) -> bytes:
            result = bytes(self.response[:size])
            del self.response[:size]
            return result

        def close(self) -> None:
            pass

    class FakeContext:
        check_hostname = False
        verify_mode = None

        def wrap_socket(self, wrapped, *, server_hostname):
            assert server_hostname == "api.github.com"
            return wrapped

    sock = FakeSocket()
    monkeypatch.setattr(
        github_provider.socket,
        "create_connection",
        lambda *_args, **_kwargs: sock,
    )
    monkeypatch.setattr(
        github_provider.ssl,
        "create_default_context",
        FakeContext,
    )
    with pytest.raises(github_provider._GithubFailure) as failure:
        github_provider._request(
            pinned="140.82.121.6",
            path="/repos/example-org/example-service/releases/latest",
            etag=None,
            connect_timeout=1,
            total_timeout=2,
            max_response_bytes=RELEASE_MONITORING_MAX_RESPONSE_BYTES,
        )

    assert failure.value.code == "response_too_large"


@pytest.mark.parametrize(
    "framing",
    ("invalid-delimiter", "incomplete-terminal", "incomplete-trailer"),
)
def test_malformed_chunked_provider_response_never_persists_release_evidence(
    alembic_session_factory,
    monkeypatch,
    framing,
) -> None:
    payload = json.dumps(
        {
            "tag_name": "v9.9.9",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-08-24T12:00:00Z",
        }
    ).encode()
    chunk = f"{len(payload):x}\r\n".encode() + payload
    if framing == "invalid-delimiter":
        body = chunk + b"XX0\r\n\r\n"
    elif framing == "incomplete-terminal":
        body = chunk + b"\r\n0\r\n"
    else:
        body = chunk + b"\r\n0\r\nX-Check: incomplete\r\n"

    class FakeSocket:
        def __init__(self) -> None:
            self.response = bytearray(
                b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + body
            )

        def settimeout(self, _timeout: float) -> None:
            pass

        def send(self, data: bytes) -> int:
            return len(data)

        def recv(self, size: int) -> bytes:
            result = bytes(self.response[:size])
            del self.response[:size]
            return result

        def close(self) -> None:
            pass

    class FakeContext:
        check_hostname = False
        verify_mode = None

        def wrap_socket(self, wrapped, *, server_hostname):
            assert server_hostname == "api.github.com"
            return wrapped

    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )
    monkeypatch.setattr(
        github_provider.socket,
        "create_connection",
        lambda *_args, **_kwargs: FakeSocket(),
    )
    monkeypatch.setattr(
        github_provider.ssl,
        "create_default_context",
        FakeContext,
    )
    object_id = f"chunked-{framing}"
    with alembic_session_factory() as session:
        upsert_object(session, _service(object_id))
        session.commit()
        result = check_service_release(
            session,
            object_id=object_id,
            settings=ReleaseMonitoringSettings(enabled=True, jitter_seconds=0),
            manual=True,
            now=NOW,
        )
        observation = session.scalar(select(ServiceReleaseObservation))

    assert result.outcome == "error"
    assert result.projection is not None
    assert result.projection["status"] == "error"
    assert result.projection["error_code"] == "provider_failed"
    assert observation is not None
    assert observation.error_code == "provider_failed"
    assert observation.latest_tag is None
    assert observation.latest_version is None
    assert observation.released_at is None
    assert observation.last_success_at is None


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        (304, [("ETag", '"same"')], "not_modified"),
        (302, [("Location", "https://internal.invalid")], "redirect_not_supported"),
        (404, [], "not_found"),
        (403, [("X-RateLimit-Remaining", "0"), ("Retry-After", "600")], "rate_limited"),
        (403, [("Retry-After", "600")], "rate_limited"),
        (429, [("Retry-After", "600")], "rate_limited"),
        (500, [], "http_server_error"),
    ],
)
def test_provider_http_failures_are_stable(monkeypatch, status, headers, expected) -> None:
    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )
    monkeypatch.setattr(
        github_provider,
        "_request",
        lambda **_kwargs: (status, headers, b""),
    )
    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag='"cached"',
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=65536,
        )
    )
    assert result.outcome == ("not_modified" if status == 304 else "error")
    assert result.error_code == (None if status == 304 else expected)
    if expected == "rate_limited":
        assert result.retry_after_seconds == 600


@pytest.mark.parametrize(
    ("upstream_status", "headers", "payload", "expected_error"),
    [
        (404, [], {"message": "Not Found"}, "not_found"),
        (
            200,
            [],
            {
                "tag_name": "v9.0.0",
                "draft": False,
                "prerelease": True,
                "published_at": "2026-08-24T12:00:00Z",
            },
            "not_a_stable_release",
        ),
        (
            301,
            [("Location", "https://api.github.com/repos/canonical-org/service/releases/latest")],
            {},
            "redirect_not_supported",
        ),
    ],
    ids=["prerelease-only-404", "prerelease-flag-on-stable-looking-tag", "renamed-repository"],
)
def test_stable_only_failures_record_attempt_backoff_and_recover(
    alembic_session_factory,
    monkeypatch,
    upstream_status,
    headers,
    payload,
    expected_error,
) -> None:
    clock = [NOW]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)

    monkeypatch.setattr(github_provider, "datetime", Clock)
    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )
    paths = []
    stable = {
        "tag_name": "v1.2.0",
        "draft": False,
        "prerelease": False,
        "published_at": "2026-08-24T12:00:00Z",
    }

    def acquire(**kwargs):
        paths.append(kwargs["path"])
        if len(paths) == 1:
            return upstream_status, headers, json.dumps(payload).encode()
        # A prerelease-only repository can expose stable-looking tags on its
        # listing endpoint. Never select one as a fallback for latest's 404.
        if kwargs["path"] != "/repos/example-org/example-service/releases/latest":
            pytest.fail("no release-list, repository lookup, or redirect fallback is permitted")
        return 200, [], json.dumps(stable).encode()

    monkeypatch.setattr(github_provider, "_request", acquire)
    settings = ReleaseMonitoringSettings(enabled=True, jitter_seconds=0)
    with alembic_session_factory() as session:
        upsert_object(session, _service("stable-only"))
        session.commit()
        row = session.get(CatalogObject, "stable-only")
        original = (row.revision, row.updated_at, row.data_json, row.health)
        audit_count = session.scalar(select(func.count(AuditEvent.id)))
        synchronize_release_schedule(session, now=NOW, settings=settings)
        session.commit()
        first = check_service_release(
            session, object_id="stable-only", settings=settings, manual=False, now=NOW
        )
        assert paths == ["/repos/example-org/example-service/releases/latest"]
        assert first.outcome == "error"
        assert first.projection["status"] == "error"
        assert first.projection["error_code"] == expected_error
        assert first.projection["http_status"] == upstream_status
        assert first.projection["last_checked_at"] == "2026-08-25T12:00:00.000000Z"
        assert first.projection["last_success_at"] is None
        assert first.projection["latest_tag"] is None
        assert first.projection["freshness"] == "pending"
        observation = session.scalar(select(ServiceReleaseObservation))
        assert observation.consecutive_failures == 1
        assert observation.last_checked_at == NOW.replace(tzinfo=None)
        assert observation.last_success_at is None
        due = NOW + timedelta(days=2)
        assert _lease_due(session) == due
        assert observation.next_due_at == due.replace(tzinfo=None)
        # Reconciliation must preserve failure backoff; no tight retry loop.
        synchronize_release_schedule(session, now=NOW + timedelta(seconds=30), settings=settings)
        skipped = check_service_release(
            session,
            object_id="stable-only",
            settings=settings,
            manual=False,
            now=due - timedelta(seconds=1),
        )
        assert skipped.skipped_reason == "already_claimed_or_not_due"
        assert len(paths) == 1
        assert _lease_due(session) == due
        clock[0] = due
        recovered = check_service_release(
            session, object_id="stable-only", settings=settings, manual=False, now=due
        )
        assert paths == ["/repos/example-org/example-service/releases/latest"] * 2
        assert recovered.outcome == "observed"
        assert recovered.projection["status"] == "update_available"
        assert recovered.projection["error_code"] is None
        assert recovered.projection["consecutive_failures"] == 0
        assert recovered.projection["latest_tag"] == "v1.2.0"
        assert recovered.projection["freshness"] == "fresh"
        assert _lease_due(session) == due + timedelta(days=1)
        session.expire_all()
        row = session.get(CatalogObject, "stable-only")
        assert (row.revision, row.updated_at, row.data_json, row.health) == original
        assert session.scalar(select(func.count(AuditEvent.id))) == audit_count


def test_provider_rejects_private_dns_before_socket(monkeypatch) -> None:
    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("127.0.0.1")],
    )
    monkeypatch.setattr(
        github_provider,
        "_request",
        lambda **_kwargs: pytest.fail("socket request must not run"),
    )
    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag=None,
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=65536,
        )
    )
    assert result.error_code == "policy_denied"


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(OSError("resolver detail"), "dns_failed"), (TimeoutError(), "timeout")],
)
def test_provider_dns_failures_are_redacted(monkeypatch, failure, expected) -> None:
    def fail(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(github_provider, "_resolve", fail)
    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag=None,
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=65536,
        )
    )
    assert result.error_code == expected


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (github_provider._GithubFailure("timeout"), "timeout"),
        (github_provider._GithubFailure("connect_failed"), "connect_failed"),
        (github_provider._GithubFailure("tls_failed"), "tls_failed"),
        (github_provider._GithubFailure("response_too_large"), "response_too_large"),
    ],
)
def test_provider_transport_failures_are_redacted(monkeypatch, failure, expected) -> None:
    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )

    def fail(**_kwargs):
        raise failure

    monkeypatch.setattr(github_provider, "_request", fail)
    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag=None,
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=65536,
        )
    )
    assert result.outcome == "error"
    assert result.error_code == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"not-json", "unreadable_release"),
        (b'{"tag_name": "v1.2.0"', "unreadable_release"),
        (b"[]", "unreadable_release"),
        (
            json.dumps(
                {
                    "tag_name": "v1.2.0",
                    "draft": False,
                    "prerelease": True,
                    "published_at": "2026-08-24T12:00:00Z",
                }
            ).encode(),
            "not_a_stable_release",
        ),
    ],
)
def test_provider_rejects_malformed_or_non_stable_payload(monkeypatch, payload, expected) -> None:
    monkeypatch.setattr(
        github_provider,
        "_resolve",
        lambda *_args, **_kwargs: [ip_address("140.82.121.6")],
    )
    monkeypatch.setattr(
        github_provider,
        "_request",
        lambda **_kwargs: (200, [], payload),
    )
    result = github_provider.fetch_latest_github_release(
        GithubReleaseRequest(
            target=GithubReleaseTarget("example-org", "example-service"),
            etag=None,
            connect_timeout_ms=1000,
            total_timeout_ms=2000,
            max_response_bytes=65536,
        )
    )
    assert result.error_code == expected


def test_release_response_limit_defaults_to_512_kib_and_rejects_larger_configuration() -> None:
    settings = Settings()
    assert settings.release_monitoring_max_response_bytes == RELEASE_MONITORING_MAX_RESPONSE_BYTES
    assert (
        release_service.release_monitoring_settings(settings).max_response_bytes
        == RELEASE_MONITORING_MAX_RESPONSE_BYTES
    )
    assert (
        Settings(
            release_monitoring_max_response_bytes=RELEASE_MONITORING_MAX_RESPONSE_BYTES
        ).release_monitoring_max_response_bytes
        == RELEASE_MONITORING_MAX_RESPONSE_BYTES
    )
    with pytest.raises(ValidationError):
        Settings(release_monitoring_max_response_bytes=RELEASE_MONITORING_MAX_RESPONSE_BYTES + 1)


def test_manual_and_scheduled_checks_share_idempotent_storage(
    alembic_session_factory,
    monkeypatch,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("checked"))
        session.commit()
        row = session.get(CatalogObject, "checked")
        assert row is not None
        revision = row.revision
        updated_at = row.updated_at
        audit_count = session.scalar(select(func.count(AuditEvent.id)))
    monkeypatch.setattr(
        release_service, "fetch_latest_github_release", lambda _request: _observed()
    )
    settings = ReleaseMonitoringSettings(
        enabled=True,
        poller_enabled=True,
        jitter_seconds=0,
    )
    with alembic_session_factory() as session:
        first = check_service_release(
            session,
            object_id="checked",
            settings=settings,
            manual=True,
            now=NOW,
        )
        assert first.outcome == "observed"
        assert first.projection is not None
        assert first.projection["status"] == "update_available"
        second = check_service_release(
            session,
            object_id="checked",
            settings=settings,
            manual=True,
            now=NOW + timedelta(seconds=1),
        )
        assert second.skipped_reason == "cooldown"
        row = session.get(CatalogObject, "checked")
        assert row is not None
        assert row.revision == revision
        assert row.updated_at == updated_at
        assert session.scalar(select(func.count(ServiceReleaseObservation.id))) == 1
        assert session.scalar(select(func.count(AuditEvent.id))) == audit_count
        observation = session.scalar(select(ServiceReleaseObservation))
        assert observation is not None
        assert observation.latest_version == "1.2.0"
        assert observation.release_etag == '"release-etag"'


def test_conditional_304_refreshes_success_without_replacing_cached_release(
    alembic_session_factory,
    monkeypatch,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("conditional"))
        session.commit()
    seen_etags: list[str | None] = []
    results = [
        _observed(checked_at=NOW),
        ReleaseObservation(
            provider="github_releases",
            outcome="not_modified",
            checked_at=NOW + timedelta(seconds=301),
            etag='"release-etag"',
            http_status=304,
        ),
    ]

    def acquire(request):
        seen_etags.append(request.etag)
        return results.pop(0)

    monkeypatch.setattr(release_service, "fetch_latest_github_release", acquire)
    settings = ReleaseMonitoringSettings(enabled=True, jitter_seconds=0)
    with alembic_session_factory() as session:
        first = check_service_release(
            session, object_id="conditional", settings=settings, manual=True, now=NOW
        )
        second = check_service_release(
            session,
            object_id="conditional",
            settings=settings,
            manual=True,
            now=NOW + timedelta(seconds=301),
        )
        assert first.outcome == "observed"
        assert second.outcome == "not_modified"
        assert second.projection is not None
        assert second.projection["latest_version"] == "1.2.0"
        assert second.projection["last_success_at"] == "2026-08-25T12:05:01.000000Z"
        assert seen_etags == [None, '"release-etag"']
        assert session.scalar(select(func.count(ServiceReleaseObservation.id))) == 1


def test_repository_change_invalidates_cached_release_and_etag(
    alembic_session_factory,
    monkeypatch,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("retargeted"))
        session.commit()
    observations = [_observed(checked_at=NOW), _observed("v2.0.0", checked_at=NOW)]
    seen_etags: list[str | None] = []

    def acquire(request):
        seen_etags.append(request.etag)
        return observations.pop(0)

    monkeypatch.setattr(release_service, "fetch_latest_github_release", acquire)
    settings = ReleaseMonitoringSettings(enabled=True, jitter_seconds=0)
    with alembic_session_factory() as session:
        assert check_service_release(
            session, object_id="retargeted", settings=settings, manual=True, now=NOW
        ).outcome == "observed"
        changed = _service("retargeted")
        changed.data["release_monitoring"]["github"]["repo"] = "other-service"
        upsert_object(session, changed)
        session.commit()
        result = check_service_release(
            session,
            object_id="retargeted",
            settings=settings,
            manual=True,
            now=NOW + timedelta(seconds=1),
        )
        assert result.outcome == "observed"
        assert result.projection is not None
        assert result.projection["target"]["slug"] == "example-org/other-service"
        assert result.projection["latest_version"] == "2.0.0"
        assert seen_etags == [None, None]


def test_rate_limit_delay_and_failure_backoff_are_bounded(
    alembic_session_factory,
    monkeypatch,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("backoff"))
        session.commit()
    monkeypatch.setattr(
        release_service,
        "fetch_latest_github_release",
        lambda _request: ReleaseObservation(
            provider="github_releases",
            outcome="error",
            checked_at=NOW,
            error_code="rate_limited",
            http_status=429,
            retry_after_seconds=200_000,
        ),
    )
    with alembic_session_factory() as session:
        result = check_service_release(
            session,
            object_id="backoff",
            settings=ReleaseMonitoringSettings(enabled=True, jitter_seconds=0),
            manual=True,
            now=NOW,
        )
        assert result.outcome == "error"
        row = session.scalar(select(ServiceReleaseObservation))
        assert row is not None
        assert row.consecutive_failures == 1
        assert row.next_due_at == (NOW + timedelta(seconds=200_000)).replace(tzinfo=None)


def test_active_lease_prevents_parallel_manual_request(
    alembic_session_factory,
    monkeypatch,
) -> None:
    settings = ReleaseMonitoringSettings(enabled=True, jitter_seconds=0)
    with alembic_session_factory() as session:
        upsert_object(session, _service("leased"))
        session.commit()
        synchronize_release_schedule(session, now=NOW, settings=settings)
        lease = session.scalar(select(ServiceReleaseCheckLease))
        assert lease is not None
        lease.lease_owner = "other-process"
        lease.lease_expires_at = (NOW + timedelta(seconds=60)).replace(tzinfo=None)
        session.commit()
    monkeypatch.setattr(
        release_service,
        "fetch_latest_github_release",
        lambda _request: pytest.fail("active lease must prevent a second request"),
    )
    with alembic_session_factory() as session:
        result = check_service_release(
            session,
            object_id="leased",
            settings=settings,
            manual=True,
            now=NOW,
        )
        assert result.outcome == "skipped"
        assert result.skipped_reason == "already_claimed_or_not_due"


def test_schedule_is_bounded_leased_and_recovers_expiry(
    alembic_session_factory,
    monkeypatch,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("scheduled-a"))
        upsert_object(session, _service("scheduled-b"))
        session.commit()
        settings = ReleaseMonitoringSettings(
            enabled=True,
            poller_enabled=True,
            max_checks_per_run=1,
            jitter_seconds=0,
        )
        assert synchronize_release_schedule(session, now=NOW, settings=settings) == 2
        session.commit()
        lease = session.scalar(
            select(ServiceReleaseCheckLease).where(
                ServiceReleaseCheckLease.object_id == "scheduled-a"
            )
        )
        assert lease is not None
        lease.lease_owner = "dead-worker"
        lease.lease_expires_at = (NOW - timedelta(seconds=1)).replace(tzinfo=None)
        session.commit()
    calls: list[str] = []

    def acquire(request):
        calls.append(request.target.slug)
        return _observed()

    monkeypatch.setattr(release_service, "fetch_latest_github_release", acquire)
    monkeypatch.setattr(release_service, "_utcnow", lambda: NOW)
    with alembic_session_factory() as session:
        result = run_due_release_checks(session, settings=settings, now=NOW)
        assert result.released == 1
        assert result.completed == 1
        assert len(calls) == 1


def test_serial_pass_uses_a_fresh_lease_deadline_for_each_claim(
    alembic_session_factory,
    monkeypatch,
) -> None:
    first = _service("scheduled-a")
    first.data["release_monitoring"]["github"]["repo"] = "scheduled-a"
    second = _service("scheduled-b")
    second.data["release_monitoring"]["github"]["repo"] = "scheduled-b"
    settings = ReleaseMonitoringSettings(
        enabled=True,
        poller_enabled=True,
        max_checks_per_run=2,
        lease_seconds=60,
        jitter_seconds=0,
    )
    with alembic_session_factory() as session:
        upsert_object(session, first)
        upsert_object(session, second)
        session.commit()

    claim_times = iter((NOW, NOW + timedelta(seconds=55)))
    monkeypatch.setattr(release_service, "_utcnow", lambda: next(claim_times))
    calls: list[str] = []
    competing_results = []

    def acquire(request):
        calls.append(request.target.slug)
        if len(calls) == 2:
            later_object_id = request.target.repo
            with alembic_session_factory() as competing_session:
                competing_results.append(
                    check_service_release(
                        competing_session,
                        object_id=later_object_id,
                        settings=settings,
                        manual=False,
                        now=NOW + timedelta(seconds=70),
                        owner="competing-worker",
                    )
                )
        return _observed(checked_at=NOW + timedelta(seconds=55 * (len(calls) - 1)))

    monkeypatch.setattr(release_service, "fetch_latest_github_release", acquire)
    with alembic_session_factory() as session:
        result = run_due_release_checks(
            session,
            settings=settings,
            now=NOW,
            owner="serial-worker",
        )

    assert result.completed == 2
    assert calls == ["example-org/scheduled-a", "example-org/scheduled-b"]
    assert len(competing_results) == 1
    assert competing_results[0].outcome == "skipped"
    assert competing_results[0].skipped_reason == "already_claimed_or_not_due"


def _pin_jittered_instance(session, object_id: str, jitter_seconds: int) -> int:
    """Give the service a fixed instance id whose initial jitter exceeds many polls."""

    for number in range(10_000):
        candidate = f"{number:032x}"
        offset = int(
            (
                release_service._initial_due(NOW, object_id, candidate, jitter_seconds) - NOW
            ).total_seconds()
        )
        if 600 <= offset <= 2000:
            session.execute(
                update(CatalogObject)
                .where(CatalogObject.id == object_id)
                .values(instance_id=candidate)
            )
            session.commit()
            return offset
    raise AssertionError("no deterministic jitter candidate")


def _lease_due(session) -> datetime:
    session.expire_all()
    lease = session.scalar(select(ServiceReleaseCheckLease))
    assert lease is not None
    assert lease.lease_owner is None
    return lease.due_at.replace(tzinfo=UTC)


@pytest.mark.parametrize("outcome", ["observed", "error"])
def test_unobserved_initial_due_survives_repeated_polls_until_checked(
    alembic_session_factory,
    monkeypatch,
    outcome,
) -> None:
    settings = ReleaseMonitoringSettings(
        enabled=True,
        poller_enabled=True,
        jitter_seconds=3600,
        poll_interval_seconds=30,
    )
    with alembic_session_factory() as session:
        upsert_object(session, _service("slow-start"))
        session.commit()
        offset = _pin_jittered_instance(session, "slow-start", settings.jitter_seconds)
    assert offset > 10 * settings.poll_interval_seconds
    clock = [NOW]
    calls: list[datetime] = []

    def acquire(_request):
        calls.append(clock[0])
        if outcome == "error":
            return ReleaseObservation(
                provider="github_releases",
                outcome="error",
                checked_at=clock[0],
                error_code="http_server_error",
                http_status=503,
            )
        return _observed(checked_at=clock[0])

    monkeypatch.setattr(release_service, "_utcnow", lambda: clock[0])
    monkeypatch.setattr(release_service, "fetch_latest_github_release", acquire)
    original_due = NOW + timedelta(seconds=offset)

    with alembic_session_factory() as session:
        step = 0
        while clock[0] < original_due:
            clock[0] = NOW + timedelta(seconds=settings.poll_interval_seconds * step)
            if clock[0] >= original_due:
                break
            result = run_due_release_checks(session, settings=settings, now=clock[0])
            assert result.completed == 0
            assert calls == []
            assert _lease_due(session) == original_due
            step += 1
        assert step > 10
        result = run_due_release_checks(session, settings=settings, now=clock[0])
        assert result.completed == 1
        assert calls == [clock[0]]
        checked_at = clock[0]

        observation = session.scalar(select(ServiceReleaseObservation))
        assert observation is not None
        failures = 1 if outcome == "error" else 0
        expected_next = release_service.scheduled_release_due(
            checked_at,
            object_id="slow-start",
            object_instance_id=observation.object_instance_id,
            provider="github_releases",
            interval_seconds=86400,
            jitter_seconds=settings.jitter_seconds,
            consecutive_failures=failures,
        )
        assert observation.consecutive_failures == failures
        assert observation.error_code == ("http_server_error" if outcome == "error" else None)
        assert observation.next_due_at == expected_next.replace(tzinfo=None)
        assert expected_next >= checked_at + timedelta(seconds=86400 * 2**failures)
        assert _lease_due(session) == expected_next

        for _ in range(5):
            clock[0] += timedelta(seconds=settings.poll_interval_seconds)
            assert run_due_release_checks(session, settings=settings, now=clock[0]).completed == 0
        assert len(calls) == 1
        assert _lease_due(session) == expected_next

        clock[0] = expected_next
        assert run_due_release_checks(session, settings=settings, now=clock[0]).completed == 1
        assert len(calls) == 2


def test_target_change_reschedules_once_then_keeps_the_new_initial_due(
    alembic_session_factory,
    monkeypatch,
) -> None:
    settings = ReleaseMonitoringSettings(
        enabled=True,
        poller_enabled=True,
        jitter_seconds=3600,
        poll_interval_seconds=30,
    )
    with alembic_session_factory() as session:
        upsert_object(session, _service("retarget-slow"))
        session.commit()
        offset = _pin_jittered_instance(session, "retarget-slow", settings.jitter_seconds)
    clock = [NOW]
    seen: list[tuple[str, str | None]] = []

    def acquire(request):
        seen.append((request.target.slug, request.etag))
        return _observed(checked_at=clock[0])

    monkeypatch.setattr(release_service, "_utcnow", lambda: clock[0])
    monkeypatch.setattr(release_service, "fetch_latest_github_release", acquire)
    with alembic_session_factory() as session:
        assert run_due_release_checks(session, settings=settings, now=NOW).completed == 0
        clock[0] = NOW + timedelta(seconds=offset)
        assert run_due_release_checks(session, settings=settings, now=clock[0]).completed == 1
        previous_due = _lease_due(session)
        assert previous_due >= clock[0] + timedelta(seconds=86400)

        changed = _service("retarget-slow")
        changed.data["release_monitoring"]["github"]["repo"] = "other-service"
        upsert_object(session, changed)
        session.commit()

        clock[0] += timedelta(seconds=60)
        run_due_release_checks(session, settings=settings, now=clock[0])
        rescheduled = _lease_due(session)
        assert rescheduled < previous_due
        assert clock[0] <= rescheduled <= clock[0] + timedelta(seconds=3600)

        while clock[0] + timedelta(seconds=30) < rescheduled:
            clock[0] += timedelta(seconds=30)
            assert run_due_release_checks(session, settings=settings, now=clock[0]).completed == 0
            assert _lease_due(session) == rescheduled
        clock[0] = rescheduled
        assert run_due_release_checks(session, settings=settings, now=clock[0]).completed == 1
        assert seen[-1] == ("example-org/other-service", None)
        assert len(seen) == 2


def test_schedule_sync_preserves_active_lease_and_drops_disabled_unleased_service(
    alembic_session_factory,
) -> None:
    settings = ReleaseMonitoringSettings(enabled=True, poller_enabled=True, jitter_seconds=3600)
    with alembic_session_factory() as session:
        upsert_object(session, _service("busy"))
        upsert_object(session, _service("retired"))
        session.commit()
        assert synchronize_release_schedule(session, now=NOW, settings=settings) == 2
        busy = session.scalar(
            select(ServiceReleaseCheckLease).where(ServiceReleaseCheckLease.object_id == "busy")
        )
        assert busy is not None
        busy_due = busy.due_at
        busy.lease_owner = "other-process"
        busy.lease_expires_at = (NOW + timedelta(seconds=60)).replace(tzinfo=None)
        session.commit()
        upsert_object(session, _service("retired", enabled=False))
        session.commit()

        synchronize_release_schedule(session, now=NOW + timedelta(seconds=30), settings=settings)
        session.commit()
        leases = {
            row.object_id: row for row in session.scalars(select(ServiceReleaseCheckLease)).all()
        }
        assert set(leases) == {"busy"}
        assert leases["busy"].due_at == busy_due
        assert leases["busy"].lease_owner == "other-process"


def test_overview_filters_after_authorization_without_hidden_counts(
    alembic_session_factory,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("visible"))
        upsert_object(session, _service("stub"))
        upsert_object(session, _service("concealed"))
        session.commit()
        page = query_release_overview(
            session,
            _access("visible", discoverable=("stub",)),
            include_total=True,
            now=NOW,
        )
        assert [item.object_id for item in page.items] == ["visible"]
        assert page.total == 1
        assert sum(page.status_counts.values()) == 1
        assert "stub" not in (page.next_cursor or "")
        assert "concealed" not in (page.next_cursor or "")


def test_v1_release_updates_serializes_authenticated_bounded_projection(
    alembic_session_factory,
) -> None:
    upstream_marker = "untrusted upstream release notes and secret metadata"
    with alembic_session_factory() as session:
        with transaction(session):
            upsert_object(
                session,
                _service("release-api").model_copy(update={"summary": upstream_marker}),
            )
            principal = create_service_account(
                session,
                login="release.api.reader",
                display_name="Release API Reader",
            )
            create_object_grant(
                session,
                principal_id=principal.id,
                object_id="release-api",
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
            token = issue_service_token(
                session,
                principal_id=principal.id,
                name="release-api",
            )

    app = create_app(Settings())

    def override_get_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/release-updates",
            headers={"Authorization": f"Bearer {token.value}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] is None
    assert body["direction"] == "asc"
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == {"object_id", "ref", "label", "release_monitoring"}
    assert item["object_id"] == "release-api"
    assert item["ref"] == "service:release-api"
    assert item["label"] == "release-api"
    monitoring = item["release_monitoring"]
    assert set(monitoring) == {
        "enabled",
        "provider",
        "interval_seconds",
        "interval_overridden",
        "target",
        "diagnostic",
        "status",
        "observed_status",
        "freshness",
        "running_version",
        "latest_version",
        "latest_tag",
        "release_url",
        "released_at",
        "http_status",
        "error_code",
        "consecutive_failures",
        "last_checked_at",
        "last_success_at",
        "next_due_at",
    }
    assert monitoring["enabled"] is True
    assert monitoring["provider"] == "github_releases"
    assert monitoring["status"] == "unknown"
    assert monitoring["target"] == {
        "owner": "example-org",
        "repo": "example-service",
        "slug": "example-org/example-service",
        "repository_url": "https://github.com/example-org/example-service",
        "api_url": "https://api.github.com/repos/example-org/example-service/releases/latest",
    }
    assert upstream_marker not in response.text
    assert "secret" not in response.text.casefold()


@pytest.mark.parametrize(
    ("language", "message", "running_version_label"),
    [
        ("en", "Release monitoring is not configured.", "Running version"),
        ("de", "Release-Monitoring ist nicht konfiguriert.", "Laufende Version"),
    ],
)
def test_unconfigured_release_monitoring_detail_is_localized_and_neutral(
    alembic_session_factory,
    install_unrestricted_read_access,
    language,
    message,
    running_version_label,
) -> None:
    object_id = f"unconfigured-release-{language}"
    with alembic_session_factory() as session:
        upsert_object(
            session,
            CatalogObjectIn(
                id=object_id,
                kind="service",
                label="Unconfigured release monitoring",
                lifecycle="active",
                health="healthy",
                data={
                    "schema_version": 1,
                    "service_information": {"running_version": "4.5.6"},
                },
            ),
        )
        session.commit()
    app = create_app(Settings())
    install_unrestricted_read_access(app)

    def override_get_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        detail = client.get(f"/objects/{object_id}?lang={language}")
        editor = client.get(
            f"/objects/{object_id}?lang={language}&edit=release-monitoring"
        )
        rest = client.get("/api/v1/objects", params={"q": object_id})

    assert detail.status_code == 200
    release_panel = detail.text.split(
        'aria-labelledby="release-monitoring-title"', maxsplit=1
    )[1].split("</section>", maxsplit=1)[0]
    assert message in release_panel
    assert running_version_label in release_panel
    assert "<code>4.5.6</code>" in release_panel
    assert "release_monitoring." not in detail.text
    assert editor.status_code == 200
    assert 'name="release_monitoring_enabled"' in editor.text
    assert rest.status_code == 200
    assert rest.json()["items"][0]["release_monitoring"] is None


def test_ui_and_rest_publish_the_same_release_projection_in_english_and_german(
    alembic_session_factory,
    install_unrestricted_read_access,
    monkeypatch,
) -> None:
    with alembic_session_factory() as session:
        upsert_object(session, _service("ui-release"))
        session.commit()
    monkeypatch.setattr(
        release_service,
        "fetch_latest_github_release",
        # The HTTP routes evaluate freshness against the real clock, so the
        # observation must be fresh at run time; a fixed past timestamp would
        # go stale after one release interval and flip the projection to
        # ``unknown`` (time-bomb regression, 2026-08-26).
        lambda _request: _observed(checked_at=datetime.now(UTC)),
    )
    app = create_app(
        Settings(
            release_monitoring_enabled=True,
            release_monitoring_poller_enabled=False,
        )
    )
    install_unrestricted_read_access(app)

    def override_get_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        detail = client.get("/objects/ui-release?lang=en")
        assert detail.status_code == 200
        assert "GitHub release monitoring" in detail.text
        checked = client.post(
            "/objects/ui-release/release-check",
            follow_redirects=False,
        )
        assert checked.status_code == 303
        rest = client.get("/api/v1/objects", params={"q": "ui-release"})
        assert rest.status_code == 200
        projected = rest.json()["items"][0]["release_monitoring"]
        assert projected["status"] == "update_available"
        overview = client.get("/release-updates?lang=en")
        assert "Update available" in overview.text
        german = client.get("/objects/ui-release?lang=de")
        assert "GitHub-Release-Monitoring" in german.text
        assert "Update verfügbar" in german.text


def test_release_summary_counts_filtered_results_across_pages(
    alembic_session_factory, install_unrestricted_read_access, monkeypatch
) -> None:
    monkeypatch.setattr(
        release_service,
        "fetch_latest_github_release",
        lambda _request: ReleaseObservation(
            provider="github_releases",
            outcome="error",
            checked_at=datetime.now(UTC),
            error_code="http_server_error",
            http_status=503,
        ),
    )
    with alembic_session_factory() as session:
        for index in range(101):
            upsert_object(session, _service(f"monitor-{index:03d}"))
        session.commit()
        result = check_service_release(
            session,
            object_id="monitor-100",
            settings=ReleaseMonitoringSettings(enabled=True),
            manual=False,
        )
        assert result.outcome == "error"

    app = create_app(Settings(release_monitoring_poller_enabled=False))
    install_unrestricted_read_access(app)

    def override_get_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        first = client.get("/release-updates")
        assert first.status_code == 200
        assert 'href="/objects/monitor-100"' not in first.text
        assert 'class="bw-kpi-value is-danger">1</strong>' in first.text
        assert 'class="bw-kpi-value">101</strong>' in first.text
        second = client.get(first.context["next_url"])
        assert 'href="/objects/monitor-100"' in second.text
        assert 'class="bw-kpi-value">101</strong>' in second.text
        errors = client.get("/release-updates?status=error")
        assert 'class="bw-kpi-value">1</strong>' in errors.text
        assert 'class="bw-kpi-value is-danger">1</strong>' in errors.text
