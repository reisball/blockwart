from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from blockwart.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class ObjectGrant(Base):
    __tablename__ = "object_grants"
    __table_args__ = (
        CheckConstraint(
            "role IN "
            "('discoverer','viewer','renamer','editor','creator',"
            "'credential_reference_creator','reference_content_reader',"
            "'reference_content_editor','access_manager','owner')",
            name="ck_object_grants_role",
        ),
        CheckConstraint(
            "scope IN ('self','subtree','responsibility')",
            name="ck_object_grants_scope",
        ),
        CheckConstraint(
            "scope <> 'responsibility' OR role = 'owner'",
            name="ck_object_grants_responsibility_owner",
        ),
        UniqueConstraint(
            "principal_id",
            "object_id",
            "role",
            "scope",
            name="uq_object_grants_assignment",
        ),
        Index(
            "ix_object_grants_principal_role_scope",
            "principal_id",
            "role",
            "scope",
        ),
        Index(
            "ix_object_grants_object_principal",
            "object_id",
            "principal_id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    principal_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("principals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    object_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("catalog_objects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(16))
    created_by_principal_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("principals.id", ondelete="SET NULL"),
        nullable=True,
    )
    # The columns store naive UTC, not the PostgreSQL session's wall clock.
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utc_now, server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda context: context.get_current_parameters()["created_at"],
        server_default=func.now(),
        onupdate=_utc_now,
    )
