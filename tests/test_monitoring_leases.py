"""Release scheduling and two-session lease races. Refs #583–#588."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from instance_support import replace_instance
from sqlalchemy import event, select
from test_release_monitoring import NOW, _access, _observed, _service

from blockwart.domain.release_monitoring import ReleaseObservation, scheduled_release_due
from blockwart.models import (
    CatalogObject,
    ServiceCheckLease,
    ServiceReleaseCheckLease,
    ServiceReleaseObservation,
)
from blockwart.services import monitoring as health
from blockwart.services import release_monitoring as releases
from blockwart.services.catalog import upsert_object
from blockwart.services.queries import query_catalog_detail

SETTINGS = releases.ReleaseMonitoringSettings(enabled=True, poller_enabled=True, jitter_seconds=0)
HEALTH = health.MonitoringSettings(poller_enabled=True, jitter_seconds=0)
DAY = timedelta(days=1)


def configure(session, *, enabled=True, interval=86400, repo="example-service"):
    item = _service("checked", enabled=enabled)
    item.data["release_monitoring"]["interval_seconds"] = interval
    item.data["release_monitoring"]["github"]["repo"] = repo
    item.data["monitoring"] = {"enabled": enabled}
    upsert_object(session, item)
    session.commit()


def check(session, now, *, settings=SETTINGS, manual=False, owner="worker"):
    return releases.check_service_release(
        session, object_id="checked", settings=settings, manual=manual, now=now, owner=owner
    )


def rate_limit(now):
    return ReleaseObservation(
        provider="github_releases",
        outcome="error",
        checked_at=now,
        error_code="rate_limited",
        http_status=429,
        retry_after_seconds=200_000,
    )


def overview(session, now):
    return (
        releases.query_release_overview(session, _access("checked"), now=now)
        .items[0]
        .release_monitoring
    )


def assert_due(session, now, due):
    session.expire_all()
    lease = session.scalars(select(ServiceReleaseCheckLease)).one()
    assert lease.due_at == due.replace(tzinfo=None)
    assert lease.lease_owner is lease.lease_expires_at is None
    assert datetime.fromisoformat(overview(session, now)["next_due_at"]) == due


@pytest.mark.parametrize(
    ("before", "after", "jitter"), [(86400, 3600, 0), (3600, 86400, 0), (86400, 3600, 3600)]
)
def test_success_deadline_tracks_interval(
    alembic_session_factory, monkeypatch, before, after, jitter
):
    settings = replace(SETTINGS, jitter_seconds=jitter)
    monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: _observed())
    with alembic_session_factory() as session:
        session.info["blockwart.release_monitoring"] = settings
        configure(session, interval=before)
        assert check(session, NOW, manual=True, settings=settings).outcome == "observed"
        configure(session, interval=after)
        due = scheduled_release_due(
            NOW,
            object_id="checked",
            object_instance_id=session.get(CatalogObject, "checked").instance_id,
            provider="github_releases",
            interval_seconds=after,
            jitter_seconds=jitter,
        )
        assert datetime.fromisoformat(overview(session, NOW)["next_due_at"]) == due
        for offset in (10, 20, 30):
            now = NOW + timedelta(seconds=offset)
            created = releases.synchronize_release_schedule(session, now=now, settings=settings)
            session.commit()
            assert created == (offset == 20)
            assert_due(session, now, due)
            if offset == 10:
                session.delete(session.scalar(select(ServiceReleaseCheckLease)))
                session.commit()
        calls = []
        monkeypatch.setattr(releases, "_utcnow", lambda: due)
        monkeypatch.setattr(
            releases,
            "fetch_latest_github_release",
            lambda request: calls.append(request) or _observed(checked_at=due),
        )
        assert releases.run_due_release_checks(session, now=due, settings=settings).completed == 1
        assert len(calls) == 1


def test_interval_change_preserves_retry_but_not_freshness(alembic_session_factory, monkeypatch):
    retry_at = NOW + DAY + timedelta(seconds=200_000)
    responses = iter([_observed(), rate_limit(NOW + DAY)])
    monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: next(responses))
    with alembic_session_factory() as session:
        session.info["blockwart.release_monitoring"] = SETTINGS
        configure(session)
        assert check(session, NOW, manual=True).outcome == "observed"
        assert check(session, NOW + DAY).outcome == "error"
        configure(session, interval=3600)
        early = retry_at - timedelta(seconds=1)
        monkeypatch.setattr(releases, "_utcnow", lambda: early)
        monkeypatch.setattr(
            releases, "fetch_latest_github_release", lambda _: pytest.fail("early retry")
        )
        for missing in (False, True):
            if missing:
                session.delete(session.scalar(select(ServiceReleaseCheckLease)))
                session.commit()
            result = releases.run_due_release_checks(session, now=early, settings=SETTINGS)
            assert result.completed == 0
            assert_due(session, early, retry_at)
            assert overview(session, early)["freshness"] == "stale"


@pytest.mark.parametrize("limited", [True, False])
def test_newer_schedule_wins_between_reads(alembic_session_factory, monkeypatch, limited):
    factory = alembic_session_factory
    now = NOW + DAY
    next_due = now + (timedelta(seconds=200_000) if limited else DAY)
    monkeypatch.setattr(releases, "_utcnow", lambda: now)
    monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: _observed())
    with factory() as seed:
        configure(seed)
        assert check(seed, NOW, manual=True).outcome == "observed"
    calls = []
    competing = []

    def acquire(request):
        calls.append(now)
        if now == next_due and len(calls) == 2:
            with factory() as contender:
                competing.append(
                    releases.run_due_release_checks(contender, settings=SETTINGS, now=now)
                )
        if limited and len(calls) == 1:
            return rate_limit(now)
        return _observed(checked_at=now)

    monkeypatch.setattr(releases, "fetch_latest_github_release", acquire)
    reads = []

    def interleave(conn, cursor, statement, params, context, many):
        if not statement.startswith("SELECT"):
            return
        for table in (ServiceReleaseObservation, ServiceReleaseCheckLease):
            if "FROM " + table.__tablename__ in statement:
                reads.append(table)
                if len(reads) == 1:
                    # The first snapshot is fixed. Commit the other worker's
                    # check before this pass can read the other table.
                    with factory() as fast:
                        assert check(fast, now, owner="other").skipped_reason is None

    with factory(expire_on_commit=False) as slow:
        slow.info["blockwart.release_monitoring"] = SETTINGS
        event.listen(slow.connection(), "after_cursor_execute", interleave)
        result = releases.run_due_release_checks(slow, settings=SETTINGS, now=now)
        assert set(reads[:2]) == {ServiceReleaseObservation, ServiceReleaseCheckLease}
        assert calls == [now]
        assert result.completed == 0
        assert_due(slow, now, next_due)
    now = next_due
    with factory() as worker:
        result = releases.run_due_release_checks(worker, settings=SETTINGS, now=now)
    assert result.completed == 1
    assert [loser.completed for loser in competing] == [0]
    assert calls == [NOW + DAY, next_due]


def test_retry_committed_after_both_schedule_reads(alembic_session_factory, monkeypatch):
    factory = alembic_session_factory
    now = NOW + timedelta(hours=1)
    with factory() as seed:
        configure(seed)
        monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: _observed())
        assert check(seed, NOW, manual=True).outcome == "observed"
        configure(seed, interval=3600)

    results = []
    monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: rate_limit(now))

    def compete(conn, cursor, statement, params, context, many):
        if not results and statement.startswith("UPDATE " + ServiceReleaseCheckLease.__tablename__):
            with factory() as fast:
                results.append(check(fast, now, manual=True).outcome)

    with factory() as slow:
        slow.info["blockwart.release_monitoring"] = SETTINGS
        event.listen(slow.connection(), "before_cursor_execute", compete)
        releases.synchronize_release_schedule(slow, settings=SETTINGS, now=now)
        slow.commit()
        assert results == ["error"]
        assert_due(slow, now, now + timedelta(seconds=200_000))


def test_scheduled_claim_rechecks_retry_after_missing_lease(alembic_session_factory, monkeypatch):
    with alembic_session_factory() as session:
        session.info["blockwart.release_monitoring"] = SETTINGS
        configure(session)
        monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: rate_limit(NOW))
        assert check(session, NOW, manual=True).outcome == "error"
        # A due candidate can lose its lease to cleanup before the worker
        # claims it. Recreating it as initially due must not bypass a retry.
        session.delete(session.scalar(select(ServiceReleaseCheckLease)))
        session.commit()
        monkeypatch.setattr(
            releases, "fetch_latest_github_release", lambda _: pytest.fail("early retry")
        )
        result = check(session, NOW + DAY)
        assert result.skipped_reason == "already_claimed_or_not_due"
        assert_due(session, NOW + DAY, NOW + timedelta(seconds=200_000))


@pytest.mark.parametrize("release", [False, True], ids=["health", "release"])
def test_cleanup_rechecks_expiry_at_delete(alembic_session_factory, release):
    factory = alembic_session_factory
    model = ServiceReleaseCheckLease if release else ServiceCheckLease

    def sync(session):
        if release:
            releases.synchronize_release_schedule(session, now=NOW, settings=SETTINGS)
        else:
            health.synchronize_check_schedule(session, now=NOW, settings=HEALTH)
        session.commit()

    def claim(session, owner):
        if release:
            lease = releases._claim_service(
                session,
                row=session.get(CatalogObject, "checked"),
                owner=owner,
                now=NOW,
                settings=SETTINGS,
                force=False,
            )
            session.commit()
            return lease is not None
        return bool(health.claim_due_checks(session, owner=owner, now=NOW, settings=HEALTH))

    with factory() as seed:
        configure(seed)
        sync(seed)
        lease_id = seed.scalars(select(model)).one().id
        configure(seed, enabled=False)
    winners = []

    def reenable(conn, cursor, statement, params, context, many):
        if not winners and statement.startswith("DELETE FROM " + model.__tablename__):
            with factory() as fast:
                configure(fast)
                assert claim(fast, "winner")
                winners.append(fast.get(model, lease_id).lease_expires_at)

    with factory() as slow:
        event.listen(slow.connection(), "before_cursor_execute", reenable)
        sync(slow)
    with factory() as third:
        assert len(winners) == 1
        lease = third.get(model, lease_id)
        assert lease is not None
        assert lease.lease_owner == "winner"
        assert lease.lease_expires_at == winners[0] > NOW.replace(tzinfo=None)
        assert not claim(third, "duplicate")
        configure(third, enabled=False)
        lease.lease_expires_at = NOW.replace(tzinfo=None)
        third.commit()
        sync(third)
        assert third.scalar(select(model)) is None
        configure(third)
        sync(third)
        assert third.scalar(select(model)) is not None
        configure(third, enabled=False)
        sync(third)
        assert third.scalar(select(model)) is None


@pytest.mark.parametrize("edit", ["disable", "retarget", "replace", "unchanged"])
def test_reload_after_claim(alembic_session_factory, monkeypatch, edit):
    factory = alembic_session_factory
    with factory() as seed:
        configure(seed)
        monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: _observed())
        assert check(seed, NOW, manual=True).outcome == "observed"

    def edit_after_claim(session):
        with factory() as editor:
            lease = editor.scalars(select(ServiceReleaseCheckLease)).one()
            assert lease.lease_owner == "worker"
            if edit == "disable":
                configure(editor, enabled=False)
            elif edit == "retarget":
                configure(editor, repo="new-repo")
            elif edit == "replace":
                replace_instance(editor, "checked")
                editor.commit()

    seen = []
    with factory(expire_on_commit=False) as worker:

        def acquire(request):
            seen.append((request.target.repo, request.etag, worker.in_transaction()))
            return _observed(checked_at=NOW + DAY)

        monkeypatch.setattr(releases, "fetch_latest_github_release", acquire)
        event.listen(worker, "after_commit", edit_after_claim, once=True)
        result = check(worker, NOW + DAY)
        if edit == "unchanged":
            assert result.outcome == "observed"
            assert seen == [("example-service", '"release-etag"', False)]
            return
        assert seen == []
        assert result.skipped_reason == "changed"
        worker.expire_all()
        assert worker.scalar(select(ServiceReleaseCheckLease.lease_owner)) is None
        if edit == "retarget":
            assert check(worker, NOW + DAY).outcome == "observed"
            assert seen == [("new-repo", None, False)]


@pytest.mark.parametrize("phase", ["before", "during", "uncontested"])
@pytest.mark.parametrize("existing", [False, True])
def test_acquisition_requires_live_claim(alembic_session_factory, monkeypatch, phase, existing):
    factory = alembic_session_factory
    now = NOW + DAY
    monkeypatch.setattr(releases, "_utcnow", lambda: now)
    with factory() as seed:
        configure(seed)
        if existing:
            monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: _observed())
            assert check(seed, NOW, manual=True).outcome == "observed"

    winners = []
    calls = []

    def takeover():
        # Advance B's clock beyond A's expiry, without publishing B's result.
        with factory() as fast:
            lease = fast.scalars(select(ServiceReleaseCheckLease)).one()
            assert lease.lease_owner == "slow-0"
            later = lease.lease_expires_at.replace(tzinfo=UTC) + timedelta(seconds=1)
            winner = releases._claim_service(
                fast,
                row=fast.get(CatalogObject, "checked"),
                owner="fast",
                now=later,
                settings=SETTINGS,
                force=False,
            )
            assert winner is not None
            winners.append((winner.id, winner.lease_owner, winner.lease_expires_at, winner.due_at))
            fast.commit()

    with factory(expire_on_commit=False) as slow:

        def after_commit(session):
            # The pass commits schedule synchronization, then the claim.
            with factory() as reader:
                if reader.scalar(select(ServiceReleaseCheckLease.lease_owner)) == "slow-0":
                    takeover()

        def acquire(request):
            calls.append(slow.in_transaction())
            if phase == "during":
                takeover()
            return _observed("v2.0.0", checked_at=now)

        if phase == "before":
            event.listen(slow, "after_commit", after_commit)
        monkeypatch.setattr(releases, "fetch_latest_github_release", acquire)
        result = releases.run_due_release_checks(slow, settings=SETTINGS, now=now, owner="slow")
    with factory() as reader:
        reader.info["blockwart.release_monitoring"] = SETTINGS
        assert calls == ([] if phase == "before" else [False])
        assert result.completed == int(phase == "uncontested")
        row = reader.scalar(select(ServiceReleaseObservation))
        if phase == "uncontested":
            assert row.latest_version == "2.0.0"
            assert_due(reader, now, now + DAY)
            return
        lease = reader.scalars(select(ServiceReleaseCheckLease)).one()
        assert winners == [(lease.id, lease.lease_owner, lease.lease_expires_at, lease.due_at)]
        if existing:
            assert row.latest_version == "1.2.0"
            assert row.last_checked_at == NOW.replace(tzinfo=None)
        else:
            assert row is None


@pytest.mark.parametrize("phase", ["before", "during", "publication"])
def test_elapsed_lease_without_takeover(alembic_session_factory, monkeypatch, phase):
    elapsed = 0

    def expire(*args):
        nonlocal elapsed
        elapsed += SETTINGS.lease_seconds

    calls = []

    def acquire(request):
        calls.append(request)
        if phase == "during":
            expire()
        return _observed()

    monkeypatch.setattr(releases, "monotonic", lambda: elapsed)
    monkeypatch.setattr(releases, "fetch_latest_github_release", acquire)
    with alembic_session_factory() as worker:
        configure(worker)
        if phase == "before":
            event.listen(worker, "after_commit", expire, once=True)
        elif phase == "publication":
            event.listen(worker, "after_flush", expire, once=True)
        result = check(worker, NOW)
        assert len(calls) == int(phase != "before")
        assert result.outcome == "skipped"
        assert worker.scalar(select(ServiceReleaseObservation)) is None


@pytest.mark.parametrize("newest_first", [False, True])
def test_reused_id_in_detail_and_overview(alembic_session_factory, monkeypatch, newest_first):
    now = datetime.now(UTC)
    settings = replace(SETTINGS, poller_enabled=False)
    responses = iter([_observed(), _observed("v2.0.0", checked_at=now)])
    monkeypatch.setattr(releases, "fetch_latest_github_release", lambda _: next(responses))

    def order_observations(state):
        if state.is_select and state.statement.column_descriptions[0].get("entity") is (
            ServiceReleaseObservation
        ):
            key = ServiceReleaseObservation.id
            state.statement = state.statement.order_by(key.desc() if newest_first else key.asc())

    with alembic_session_factory() as session:
        session.info["blockwart.release_monitoring"] = settings
        configure(session)
        assert check(session, NOW, manual=True, settings=settings).outcome == "observed"
        replace_instance(session, "checked")
        session.commit()
        event.listen(session, "do_orm_execute", order_observations)

        def verify(version, freshness):
            detail = query_catalog_detail(session, "checked", _access("checked"))
            for view in (detail.release_monitoring, overview(session, now)):
                assert view["latest_version"] == version
                assert view["freshness"] == freshness

        verify(None, "pending")
        assert check(session, now, manual=True, settings=settings).outcome == "observed"
        assert len(session.scalars(select(ServiceReleaseObservation)).all()) == 2
        verify("2.0.0", "fresh")
        releases.synchronize_release_schedule(session, now=now, settings=settings)
        session.commit()
        assert len(session.scalars(select(ServiceReleaseObservation)).all()) == 1
        verify("2.0.0", "fresh")
