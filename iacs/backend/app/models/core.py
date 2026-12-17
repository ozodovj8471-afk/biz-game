from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, utcnow
from app.models.base import ArchiveMixin, Money, OrgMixin, TimestampMixin

JsonB = JSON().with_variant(JSONB(), "postgresql")

ROLES = ("chief_accountant", "accountant", "auditor", "viewer")
ROLE_TITLES = {
    "chief_accountant": "Главный бухгалтер",
    "accountant": "Бухгалтер",
    "auditor": "Аудитор (только чтение + замечания)",
    "viewer": "Наблюдатель",
}


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(500))
    inn: Mapped[str] = mapped_column(String(14), unique=True)
    address: Mapped[str | None] = mapped_column(Text)
    vat_payer: Mapped[bool] = mapped_column(Boolean, default=True)
    # general — общий режим (НДС + налог на прибыль); simplified_vat — упрощённый НДС; turnover — налог с оборота
    tax_regime: Mapped[str] = mapped_column(String(30), default="general")
    bank_name: Mapped[str | None] = mapped_column(String(300))
    bank_mfo: Mapped[str | None] = mapped_column(String(10))
    bank_account: Mapped[str | None] = mapped_column(String(30))
    director: Mapped[str | None] = mapped_column(String(300))
    chief_accountant: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(nullable=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    full_name: Mapped[str] = mapped_column(String(300))
    password_hash: Mapped[str] = mapped_column(String(200))
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    memberships: Mapped[list["Membership"]] = relationship(back_populates="user", foreign_keys="Membership.user_id")


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "organization_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    role: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    user: Mapped[User] = relationship(back_populates="memberships", foreign_keys=[user_id])
    organization: Mapped[Organization] = relationship()


class ApiCredential(Base):
    __tablename__ = "api_credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"), nullable=True)
    provider: Mapped[str] = mapped_column(String(50))  # anthropic, didox, ...
    label: Mapped[str | None] = mapped_column(String(200))
    encrypted_secret: Mapped[str] = mapped_column(Text)
    masked: Mapped[str] = mapped_column(String(30))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class AuditLog(Base):
    """Журнал действий. Только добавление: UPDATE/DELETE запрещены триггером БД."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    action: Mapped[str] = mapped_column(String(50))  # create, update, archive, restore, upload, verify, decide, login, import
    entity_type: Mapped[str] = mapped_column(String(60), index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, index=True)
    entity_label: Mapped[str | None] = mapped_column(String(500))
    changes: Mapped[dict | None] = mapped_column(JsonB)
    details: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))


class StoredFile(Base, OrgMixin):
    __tablename__ = "stored_files"
    __table_args__ = (UniqueConstraint("organization_id", "sha256"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    original_name: Mapped[str] = mapped_column(String(500))
    mime: Mapped[str | None] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_path: Mapped[str] = mapped_column(String(1000))
    extracted_text: Mapped[str | None] = mapped_column(Text)
    extraction_method: Mapped[str | None] = mapped_column(String(30))  # text, ocr, docx, xlsx, json, none
    extraction_error: Mapped[str | None] = mapped_column(Text)
    doc_type_guess: Mapped[str | None] = mapped_column(String(40))
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(default=utcnow)


class Counterparty(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "counterparties"
    __table_args__ = (UniqueConstraint("organization_id", "inn"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    inn: Mapped[str | None] = mapped_column(String(14), index=True)
    pinfl: Mapped[str | None] = mapped_column(String(14), index=True)  # ПИНФЛ ИП/физлица, если в карточке 9-значный ИНН
    name: Mapped[str] = mapped_column(String(500), index=True)
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(200))
    contact_person: Mapped[str | None] = mapped_column(String(300))
    bank_name: Mapped[str | None] = mapped_column(String(300))
    bank_mfo: Mapped[str | None] = mapped_column(String(10))
    bank_account: Mapped[str | None] = mapped_column(String(30))
    vat_payer: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None = не известно
    vat_reg_code: Mapped[str | None] = mapped_column(String(30))
    is_resident: Mapped[bool] = mapped_column(Boolean, default=True)
    country: Mapped[str | None] = mapped_column(String(100), default="Узбекистан")
    status: Mapped[str] = mapped_column(String(30), default="active")  # active, new, suspicious, liquidated, blocked
    notes: Mapped[str | None] = mapped_column(Text)


class ImportBatch(Base, OrgMixin):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    status: Mapped[str] = mapped_column(String(20), default="done")
    stats: Mapped[dict | None] = mapped_column(JsonB)
    errors: Mapped[list | None] = mapped_column(JsonB)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"
    __table_args__ = (UniqueConstraint("currency", "rate_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(3))
    rate_date: Mapped[date] = mapped_column()
    rate: Mapped[float] = mapped_column(Numeric(18, 6, asdecimal=False))
    source: Mapped[str | None] = mapped_column(String(50))


class OsvBalance(Base, OrgMixin):
    """Строки ОСВ из 1С — для сверки задолженности с данными системы."""

    __tablename__ = "osv_balances"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"))
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    account: Mapped[str] = mapped_column(String(10))
    counterparty_inn: Mapped[str | None] = mapped_column(String(14))
    counterparty_name: Mapped[str | None] = mapped_column(String(500))
    opening_debit: Mapped[float] = mapped_column(Money, default=0)
    opening_credit: Mapped[float] = mapped_column(Money, default=0)
    turnover_debit: Mapped[float] = mapped_column(Money, default=0)
    turnover_credit: Mapped[float] = mapped_column(Money, default=0)
    closing_debit: Mapped[float] = mapped_column(Money, default=0)
    closing_credit: Mapped[float] = mapped_column(Money, default=0)

