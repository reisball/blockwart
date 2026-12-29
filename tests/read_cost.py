"""Deterministic SQL and ORM counters scoped to one fresh read session."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import event
from sqlalchemy.orm import Session


@dataclass
class ReadCost:
    selects: int = 0
    rows: int = 0
    loads: Counter[str] = field(default_factory=Counter)

    def check(self, *, selects: int, **loads: int) -> None:
        assert self.selects <= selects, f"Observed {self}, expected at most {selects} SELECTs"
        for model, maximum in loads.items():
            assert self.loads[model] <= maximum, (
                f"Observed {self}, expected at most {maximum} {model} loads"
            )


@contextmanager
def measure_reads(session: Session) -> Iterator[ReadCost]:
    cost = ReadCost()
    connection = session.connection()

    def after_execute(conn, cursor, statement, params, context, many):
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            cost.selects += 1
            cost.rows += max(0, cursor.rowcount)

    def loaded(session, instance):
        cost.loads[type(instance).__name__] += 1

    event.listen(connection, "after_cursor_execute", after_execute)
    event.listen(session, "loaded_as_persistent", loaded)
    try:
        yield cost
    finally:
        event.remove(session, "loaded_as_persistent", loaded)
        event.remove(connection, "after_cursor_execute", after_execute)
