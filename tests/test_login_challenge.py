from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

from sqlalchemy import event

from blockwart.models import LoginChallenge
from blockwart.services.identity import consume_login_challenge, issue_login_challenge, utc_now


def test_only_one_transaction_consumes_login_challenge(alembic_session_factory) -> None:
    now = utc_now()
    with alembic_session_factory.begin() as session:
        challenge = issue_login_challenge(session, ttl_seconds=60, now=now)

    # Synchronize at the write, so neither transaction can finish before
    # the other has made any preliminary reads.
    writers = Barrier(2, timeout=10)

    def before_write(_conn, _cursor, _statement, _parameters, context, _many):
        if context.isupdate:
            writers.wait()

    def consume(timestamp: datetime) -> bool:
        with alembic_session_factory.begin() as session:
            event.listen(session.connection(), "before_cursor_execute", before_write)
            return consume_login_challenge(
                session,
                cookie_value=challenge.value,
                form_value=challenge.value,
                now=timestamp,
            )

    timestamps = [now + timedelta(seconds=1), now + timedelta(seconds=2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(consume, timestamps))

    assert results.count(True) == 1
    with alembic_session_factory() as session:
        row = session.get(LoginChallenge, challenge.challenge_id)
        assert row is not None
        assert row.used_at == timestamps[results.index(True)]


def test_login_challenge_requires_matching_hash_and_respects_rollback(
    alembic_session_factory,
) -> None:
    now = utc_now()
    with alembic_session_factory.begin() as session:
        challenge = issue_login_challenge(session, ttl_seconds=60, now=now)

    other_value = challenge.value + "x"
    with alembic_session_factory.begin() as session:
        assert not consume_login_challenge(
            session, cookie_value=other_value, form_value=other_value, now=now
        )

    with alembic_session_factory() as session:
        assert consume_login_challenge(
            session, cookie_value=challenge.value, form_value=challenge.value, now=now
        )
        session.rollback()

    with alembic_session_factory.begin() as session:
        assert consume_login_challenge(
            session, cookie_value=challenge.value, form_value=challenge.value, now=now
        )
