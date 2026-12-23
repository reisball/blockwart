"""Logical network membership and documented routes. Refs #419."""

import sqlalchemy as sa
from alembic import op

revision = "20261223_0034"
down_revision = "20261111_0033"
branch_labels = None
depends_on = None

_CHECK = "ck_relationships_known_type"
_EXISTING_TYPES = (
    "'hosts','depends_on','supports','feeds','exposes','documents','uses','related_to',"
    "'attached_to','uplinks_to','operations_runbook_for'"
)
_NETWORK_TYPES = "'member_of','routes_via'"


def _replace_check(types: str) -> None:
    # Alembic rebuilds on SQLite and emits ALTER TABLE in place on PostgreSQL.
    with op.batch_alter_table("relationships") as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.create_check_constraint(_CHECK, f"relation_type IN ({types})")


def upgrade() -> None:
    _replace_check(f"{_EXISTING_TYPES},{_NETWORK_TYPES}")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("LOCK TABLE relationships IN ACCESS EXCLUSIVE MODE"))
    has_links = sa.text(
        f"SELECT EXISTS (SELECT 1 FROM relationships WHERE relation_type IN ({_NETWORK_TYPES}))"
    )
    if bind.scalar(has_links):
        raise RuntimeError(
            "Remove member_of and routes_via relationships explicitly before downgrade"
        )
    _replace_check(_EXISTING_TYPES)
