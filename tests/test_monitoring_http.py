"""Provider framing tests exercise the real parsers, not pre-split status/body mocks."""

import json
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address

import pytest
from sqlalchemy import select
from test_gatus_pull import NOW, OBSERVED, _gatus_service, _request, _rfc3339, _settings, _statuses
from test_release_monitoring import _service
from test_service_monitoring import _ResponseSocket

from blockwart.domain.release_monitoring import GithubReleaseTarget
from blockwart.models import ServiceObservation, ServiceReleaseObservation
from blockwart.services import monitoring_gatus, monitoring_probe, release_github
from blockwart.services.catalog import upsert_object
from blockwart.services.monitoring import run_due_service_checks
from blockwart.services.release_github import GithubReleaseRequest, fetch_latest_github_release
from blockwart.services.release_monitoring import ReleaseMonitoringSettings, check_service_release

_HINTS = b'HTTP/1.1 103 Early Hints\r\nETag: "interim"\r\n\r\n'
_RELEASE = GithubReleaseRequest(
    target=GithubReleaseTarget("example-org", "example-service"),
    etag='"cached"',
    connect_timeout_ms=1000,
    total_timeout_ms=2000,
    max_response_bytes=65536,
)


@pytest.fixture
def serve(monkeypatch):
    class Context:
        def wrap_socket(self, sock, *, server_hostname):
            return sock

    def resolve(*args, **kwargs):
        return [ip_address("203.0.113.9")]

    # Bind both simulated sources to the same documentation network.
    monkeypatch.setattr(release_github, "_PUBLIC_HTTPS_POLICY", _settings().policy)
    monkeypatch.setattr(release_github, "_resolve", resolve)
    monkeypatch.setattr(monitoring_probe, "_resolve", resolve)
    monkeypatch.setattr(monitoring_probe.ssl, "create_default_context", Context)

    def respond(response):
        sock = _ResponseSocket(response)
        monkeypatch.setattr(monitoring_probe.socket, "create_connection", lambda *a, **kw: sock)
        return sock

    return respond


def _release(tag):
    return json.dumps(
        {
            "tag_name": tag,
            "draft": False,
            "prerelease": False,
            "published_at": "2026-08-23T12:00:00Z",
        }
    ).encode()


def _fixed(payload, *, truncate=False):
    body = payload + b"\n"
    headers = f'HTTP/1.1 200 OK\r\nETag: "final"\r\nContent-Length: {len(body)}\r\n\r\n'
    return headers.encode() + (payload if truncate else body)


def _chunked(payload):
    return (
        b'HTTP/1.1 200 OK\r\nETag: "old"\r\nTransfer-Encoding: chunked\r\n\r\n'
        + f"{len(payload):x}\r\n".encode() + payload + b"\r\n0\r\n\r\n"
    )


def test_gatus_parses_only_the_final_body_after_early_hints(serve, monkeypatch):
    monkeypatch.setattr(monitoring_gatus, "_utcnow", lambda: NOW)
    serve(_HINTS + _fixed(_statuses()))
    measurement = monitoring_gatus.probe_gatus_endpoint(_request())
    assert (measurement.state, measurement.checked_at) == ("healthy", OBSERVED)


def test_release_uses_only_the_final_headers_and_body_after_early_hints(serve):
    serve(_HINTS + _fixed(_release("v1.1.0")))
    release = fetch_latest_github_release(_RELEASE)
    assert (release.outcome, release.latest_tag, release.etag) == ("observed", "v1.1.0", '"final"')


def test_interim_only_eof_is_not_gatus_evidence(serve):
    serve(_HINTS)
    measurement = monitoring_gatus.probe_gatus_endpoint(_request())
    assert (measurement.state, measurement.error_code) == ("check_error", "probe_failed")


def test_interim_only_eof_is_not_release_evidence(serve):
    serve(_HINTS)
    release = fetch_latest_github_release(_RELEASE)
    assert (release.outcome, release.error_code) == ("error", "provider_failed")


def test_bodyless_release_confirmation_does_not_read_representation_length(serve):
    sock = serve(b"HTTP/1.1 304 Not Modified\r\nContent-Length: 100\r\n\r\nunread")
    release = fetch_latest_github_release(_RELEASE)
    assert (release.outcome, release.etag) == ("not_modified", '"cached"')
    assert sock.response.read() == b"unread"


def test_short_gatus_body_preserves_measurement_until_complete(
    alembic_session_factory, monkeypatch, serve
):
    with alembic_session_factory() as session:
        upsert_object(session, _gatus_service())
        session.commit()

    def collect(at, response):
        monkeypatch.setattr(monitoring_gatus, "_utcnow", lambda: at)
        serve(response)
        with alembic_session_factory() as session:
            run = run_due_service_checks(session, settings=_settings(), now=at)
            assert run.completed == 1
        with alembic_session_factory() as session:
            row = session.scalars(select(ServiceObservation)).one()
            assert row.last_received_at == at.replace(tzinfo=None)
            assert row.state == "healthy"
            assert row.last_checked_at == row.last_success_at
            return row.error_code, row.last_success_at

    previous = OBSERVED.replace(tzinfo=None)
    assert collect(NOW, _chunked(_statuses())) == (None, previous)
    newer = _statuses(results=[{"success": True, "timestamp": _rfc3339(NOW)}])
    failed = collect(NOW + timedelta(hours=1), _fixed(newer, truncate=True))
    assert failed == ("probe_failed", previous)
    recovered = collect(NOW + timedelta(hours=2), _fixed(newer))
    assert recovered == (None, NOW.replace(tzinfo=None))


def test_short_release_body_preserves_cached_release_until_complete(
    alembic_session_factory, monkeypatch, serve
):
    with alembic_session_factory() as session:
        upsert_object(session, _service("svc"))
        session.commit()

    def collect(at, response):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=UTC):
                return at.astimezone(tz)

        monkeypatch.setattr(release_github, "datetime", Clock)
        serve(response)
        with alembic_session_factory() as session:
            check_service_release(
                session,
                object_id="svc",
                settings=ReleaseMonitoringSettings(enabled=True, jitter_seconds=0),
                manual=True,
                now=at,
            )
        with alembic_session_factory() as session:
            row = session.scalars(select(ServiceReleaseObservation)).one()
            assert row.last_checked_at == at.replace(tzinfo=None)
            return row.error_code, row.latest_tag, row.release_etag, row.last_success_at

    previous = ("v1.0.0", '"old"', NOW.replace(tzinfo=None))
    assert collect(NOW, _chunked(_release("v1.0.0"))) == (None, *previous)
    newer = _release("v1.1.0")
    failed = collect(NOW + timedelta(hours=1), _fixed(newer, truncate=True))
    assert failed == ("provider_failed", *previous)
    later = NOW + timedelta(hours=2)
    assert collect(later, _fixed(newer)) == (None, "v1.1.0", '"final"', later.replace(tzinfo=None))
