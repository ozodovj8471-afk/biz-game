from datetime import date, datetime

from sqlalchemy import ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.core.db import utcnow

# Деньги: точное хранение в БД (NUMERIC), в Python — float с округлением до копеек при расчётах.
Money = Numeric(18, 2, asdecimal=False)
Qty = Numeric(18, 4, asdecimal=False)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    @declared_attr
    def created_by(cls) -> Mapped[int | None]:
        return mapped_column(ForeignKey("users.id"), nullable=True)


class OrgMixin:
    @declared_attr
    def organization_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey("organizations.id"), index=True)


class ArchiveMixin:
    """Документы не удаляются физически: только архивирование с причиной."""

    archived_at: Mapped[datetime | None] = mapped_column(nullable=True)
    archive_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    @declared_attr
    def archived_by(cls) -> Mapped[int | None]:
        return mapped_column(ForeignKey("users.id"), nullable=True)


__all__ = ["Money", "Qty", "TimestampMixin", "OrgMixin", "ArchiveMixin", "date", "datetime", "Integer", "String", "Text"]
