import datetime as dt
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, utcnow
from app.models.base import ArchiveMixin, Money, OrgMixin, Qty, TimestampMixin
from app.models.core import Counterparty, JsonB

# ---------------------------------------------------------------- Договоры

CONTRACT_AMOUNT_TYPES = {
    "fixed": "Фиксированная сумма",
    "ceiling": "Предельная сумма (лимит)",
    "no_amount": "Бессуммовой (рамочный)",
    "by_fact": "Оплата по факту оказания/поставки",
}
SUBJECT_TYPES = {"services": "Услуги", "goods": "Товары", "works": "Работы", "mixed": "Смешанный", "other": "Иное"}
REQUIRED_DOC_TYPES = {
    "act_services": "Акт оказанных услуг",
    "act_works": "Акт выполненных работ",
    "waybill": "Накладная",
    "acceptance_act": "Акт приёма-передачи",
    "specification": "Спецификация",
    "invoice": "Счёт-фактура (ЭСФ)",
    "other": "Иной документ",
}


class Contract(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"), index=True)
    direction: Mapped[str] = mapped_column(String(10), default="purchase")  # purchase — мы покупатель; sale — мы продавец
    number: Mapped[str] = mapped_column(String(100), index=True)
    date: Mapped[dt.date | None] = mapped_column()
    subject: Mapped[str | None] = mapped_column(Text)
    subject_type: Mapped[str] = mapped_column(String(20), default="services")
    amount: Mapped[float | None] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="UZS")
    amount_type: Mapped[str] = mapped_column(String(20), default="fixed")
    vat_included: Mapped[bool] = mapped_column(Boolean, default=True)
    vat_rate: Mapped[float | None] = mapped_column(Money)
    valid_from: Mapped[dt.date | None] = mapped_column()
    valid_to: Mapped[dt.date | None] = mapped_column()
    auto_prolongation: Mapped[bool] = mapped_column(Boolean, default=False)
    payment_terms: Mapped[str | None] = mapped_column(Text)
    payment_days: Mapped[int | None] = mapped_column(Integer)
    # периодическая плата (аренда, абонентская плата): сумма в месяц и день оплаты — числа текущего или следующего месяца
    monthly_amount: Mapped[float | None] = mapped_column(Money)
    payment_day: Mapped[int | None] = mapped_column(Integer)
    payment_day_month: Mapped[str | None] = mapped_column(String(10))  # current | next
    prepayment_percent: Mapped[float | None] = mapped_column(Money)
    prepayment_days: Mapped[int | None] = mapped_column()  # срок предоплаты, дн. от даты договора
    delivery_terms: Mapped[str | None] = mapped_column(Text)
    acceptance_terms: Mapped[str | None] = mapped_column(Text)
    liability_terms: Mapped[str | None] = mapped_column(Text)
    special_terms: Mapped[str | None] = mapped_column(Text)
    termination_terms: Mapped[str | None] = mapped_column(Text)
    required_documents: Mapped[list | None] = mapped_column(JsonB)
    status: Mapped[str] = mapped_column(String(20), default="active")  # draft, active, terminated
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    text: Mapped[str | None] = mapped_column(Text)
    extracted: Mapped[dict | None] = mapped_column(JsonB)
    analysis: Mapped[dict | None] = mapped_column(JsonB)
    counterparty: Mapped[Counterparty | None] = relationship()
    clauses: Mapped[list["ContractClause"]] = relationship(back_populates="contract", order_by="ContractClause.position")
    supplements: Mapped[list["Supplement"]] = relationship(back_populates="contract", order_by="Supplement.effective_from")


class ContractClause(Base):
    __tablename__ = "contract_clauses"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    number: Mapped[str | None] = mapped_column(String(20))
    title: Mapped[str | None] = mapped_column(String(500))
    text: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), default="other")
    contract: Mapped[Contract] = relationship(back_populates="clauses")


class ContractRedaction(Base, OrgMixin):
    __tablename__ = "contract_redactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    label: Mapped[str] = mapped_column(String(200))
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    text: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Supplement(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "supplements"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    number: Mapped[str] = mapped_column(String(100))
    date: Mapped[dt.date | None] = mapped_column()
    effective_from: Mapped[dt.date | None] = mapped_column()
    new_amount: Mapped[float | None] = mapped_column(Money)
    new_amount_type: Mapped[str | None] = mapped_column(String(20))
    new_valid_to: Mapped[dt.date | None] = mapped_column()
    new_subject: Mapped[str | None] = mapped_column(Text)
    new_payment_terms: Mapped[str | None] = mapped_column(Text)
    new_payment_days: Mapped[int | None] = mapped_column(Integer)
    new_monthly_amount: Mapped[float | None] = mapped_column(Money)
    new_currency: Mapped[str | None] = mapped_column(String(3))
    new_requisites: Mapped[str | None] = mapped_column(Text)
    other_changes: Mapped[list | None] = mapped_column(JsonB)  # [{"clause": "5.1", "description": "..."}]
    status: Mapped[str] = mapped_column(String(20), default="active")  # active, cancelled
    text: Mapped[str | None] = mapped_column(Text)
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    extracted: Mapped[dict | None] = mapped_column(JsonB)
    contract: Mapped[Contract] = relationship(back_populates="supplements")


class ContractTermChange(Base):
    __tablename__ = "contract_term_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    supplement_id: Mapped[int | None] = mapped_column(ForeignKey("supplements.id"))
    field: Mapped[str] = mapped_column(String(50))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    effective_from: Mapped[dt.date | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Specification(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "specifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    number: Mapped[str] = mapped_column(String(100))
    date: Mapped[dt.date | None] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3), default="UZS")
    total_amount: Mapped[float | None] = mapped_column(Money)
    delivery_date: Mapped[dt.date | None] = mapped_column()
    prices_include_vat: Mapped[bool | None] = mapped_column(Boolean)  # None — не указано
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    items: Mapped[list["SpecificationItem"]] = relationship(back_populates="specification", cascade="all, delete-orphan")


class SpecificationItem(Base):
    __tablename__ = "specification_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    specification_id: Mapped[int] = mapped_column(ForeignKey("specifications.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(50))
    quantity: Mapped[float | None] = mapped_column(Qty)
    price: Mapped[float | None] = mapped_column(Money)
    amount: Mapped[float | None] = mapped_column(Money)
    vat_rate: Mapped[float | None] = mapped_column(Money)
    specification: Mapped[Specification] = relationship(back_populates="items")


# ---------------------------------------------------------------- Первичные документы

PRIMARY_DOC_TYPES = {
    "act_services": "Акт оказанных услуг",
    "act_works": "Акт выполненных работ",
    "waybill": "Накладная",
    "acceptance_act": "Акт приёма-передачи",
    "other": "Иной первичный документ",
}


class PrimaryDocument(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "primary_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"), index=True)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(30))
    direction: Mapped[str] = mapped_column(String(10), default="in")
    number: Mapped[str] = mapped_column(String(100))
    date: Mapped[dt.date | None] = mapped_column()
    period_from: Mapped[dt.date | None] = mapped_column()
    period_to: Mapped[dt.date | None] = mapped_column()
    amount_without_vat: Mapped[float | None] = mapped_column(Money)
    vat_amount: Mapped[float | None] = mapped_column(Money)
    total_amount: Mapped[float | None] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="UZS")
    signed: Mapped[bool] = mapped_column(Boolean, default=True)
    external_id: Mapped[str | None] = mapped_column(String(64), index=True)  # ID документа в роуминге (Didox)
    description: Mapped[str | None] = mapped_column(Text)
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    text: Mapped[str | None] = mapped_column(Text)
    items: Mapped[list["PrimaryDocumentItem"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    counterparty: Mapped[Counterparty | None] = relationship()


class PrimaryDocumentItem(Base):
    __tablename__ = "primary_document_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("primary_documents.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(50))
    quantity: Mapped[float | None] = mapped_column(Qty)
    price: Mapped[float | None] = mapped_column(Money)
    amount: Mapped[float | None] = mapped_column(Money)
    vat_rate: Mapped[float | None] = mapped_column(Money)
    vat_amount: Mapped[float | None] = mapped_column(Money)
    total: Mapped[float | None] = mapped_column(Money)
    document: Mapped[PrimaryDocument] = relationship(back_populates="items")


# ---------------------------------------------------------------- ЭСФ

INVOICE_SOURCES = {"manual": "Введена вручную", "pdf": "Загружена из файла (PDF/скан)", "esf_json": "JSON ЭСФ (Didox / роуминг)",
                   "didox_excel": "Реестр Didox (Excel)"}
ESF_STATUSES = {"signed": "Подписан", "unsigned": "Не подписан", "rejected": "Отклонён",
                "cancelled": "Отозван/аннулирован", "unknown": "Неизвестно"}
VERIFICATION_STATUSES = {"pending": "Ожидает проверки", "green": "ЗЕЛЁНЫЙ", "yellow": "ЖЁЛТЫЙ",
                         "orange": "ОРАНЖЕВЫЙ", "red": "КРАСНЫЙ"}
DECISIONS = {"accept": "Принять к учёту", "accept_with_risk": "Принять с принятием риска",
             "reject": "Не принимать", "request_documents": "Запросить документы/исправление"}


class Invoice(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    direction: Mapped[str] = mapped_column(String(5), default="in")
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"), index=True)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id"), index=True)
    contract_link_method: Mapped[str | None] = mapped_column(String(10))  # auto, manual
    seller_inn: Mapped[str | None] = mapped_column(String(14), index=True)
    seller_name: Mapped[str | None] = mapped_column(String(500))
    buyer_inn: Mapped[str | None] = mapped_column(String(14), index=True)
    buyer_name: Mapped[str | None] = mapped_column(String(500))
    number: Mapped[str] = mapped_column(String(100), index=True)
    date: Mapped[dt.date | None] = mapped_column(index=True)
    contract_number: Mapped[str | None] = mapped_column(String(100))
    contract_date: Mapped[dt.date | None] = mapped_column()
    external_id: Mapped[str | None] = mapped_column(String(100), index=True)
    esf_status: Mapped[str] = mapped_column(String(20), default="unknown")
    kind: Mapped[str] = mapped_column(String(20), default="standard")  # standard, corrective, additional
    amount_without_vat: Mapped[float] = mapped_column(Money, default=0)
    vat_amount: Mapped[float] = mapped_column(Money, default=0)
    total_amount: Mapped[float] = mapped_column(Money, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="UZS")
    is_foreign: Mapped[bool] = mapped_column(Boolean, default=False)  # инвойс нерезидента (не ЭСФ)
    verification_status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # документы изменились после проверки
    recheck_reason: Mapped[str | None] = mapped_column(String(300))
    decision_status: Mapped[str | None] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual, esf_json, didox_excel, pdf
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    raw: Mapped[dict | None] = mapped_column(JsonB)
    items: Mapped[list["InvoiceItem"]] = relationship(back_populates="invoice", cascade="all, delete-orphan",
                                                      order_by="InvoiceItem.position")
    counterparty: Mapped[Counterparty | None] = relationship()
    contract: Mapped[Contract | None] = relationship()


class InvoiceItem(Base):
    __tablename__ = "invoice_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=1)
    catalog_code: Mapped[str | None] = mapped_column(String(30))  # ИКПУ
    name: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(50))
    quantity: Mapped[float | None] = mapped_column(Qty)
    price: Mapped[float | None] = mapped_column(Money)
    amount: Mapped[float | None] = mapped_column(Money)  # стоимость без НДС
    vat_rate: Mapped[float | None] = mapped_column(Money)  # %; None = без НДС
    vat_amount: Mapped[float | None] = mapped_column(Money)
    total: Mapped[float | None] = mapped_column(Money)
    invoice: Mapped[Invoice] = relationship(back_populates="items")


class InvoicePrimaryLink(Base):
    __tablename__ = "invoice_primary_links"
    __table_args__ = (UniqueConstraint("invoice_id", "primary_document_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    primary_document_id: Mapped[int] = mapped_column(ForeignKey("primary_documents.id"), index=True)
    method: Mapped[str] = mapped_column(String(10), default="manual")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class InvoiceSpecificationLink(Base):
    __tablename__ = "invoice_specification_links"
    __table_args__ = (UniqueConstraint("invoice_id", "specification_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    specification_id: Mapped[int] = mapped_column(ForeignKey("specifications.id"), index=True)
    method: Mapped[str] = mapped_column(String(10), default="manual")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# ---------------------------------------------------------------- Платежи


class Payment(Base, OrgMixin, TimestampMixin, ArchiveMixin):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"), index=True)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id"), index=True)
    direction: Mapped[str] = mapped_column(String(10), default="outgoing")  # outgoing — мы платим; incoming — нам
    number: Mapped[str | None] = mapped_column(String(100))
    date: Mapped[dt.date] = mapped_column(index=True)
    amount: Mapped[float] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="UZS")
    purpose: Mapped[str | None] = mapped_column(Text)
    counterparty_inn: Mapped[str | None] = mapped_column(String(14))
    counterparty_name: Mapped[str | None] = mapped_column(String(500))
    counterparty_account: Mapped[str | None] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(20), default="manual")
    counterparty: Mapped[Counterparty | None] = relationship()
    allocations: Mapped[list["PaymentAllocation"]] = relationship(back_populates="payment")


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    __table_args__ = (UniqueConstraint("payment_id", "invoice_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    amount: Mapped[float] = mapped_column(Money)
    method: Mapped[str] = mapped_column(String(10), default="manual")  # auto, manual
    confirmed: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    payment: Mapped[Payment] = relationship(back_populates="allocations")


# ---------------------------------------------------------------- Проверки


class VerificationRun(Base, OrgMixin):
    __tablename__ = "verification_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    run_at: Mapped[datetime] = mapped_column(default=utcnow)
    run_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    overall_status: Mapped[str] = mapped_column(String(10))
    conclusion: Mapped[str] = mapped_column(Text)
    accounting_conclusion: Mapped[str | None] = mapped_column(Text)
    tax_conclusion: Mapped[str | None] = mapped_column(Text)
    context: Mapped[dict | None] = mapped_column(JsonB)
    ai_used: Mapped[bool] = mapped_column(Boolean, default=False)
    findings: Mapped[list["VerificationFinding"]] = relationship(back_populates="run", order_by="VerificationFinding.id")


class VerificationFinding(Base):
    __tablename__ = "verification_findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("verification_runs.id"), index=True)
    stage: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(60), index=True)
    severity: Mapped[str] = mapped_column(String(10))  # info, green, yellow, orange, red
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str] = mapped_column(Text)
    document_type: Mapped[str | None] = mapped_column(String(30))
    document_id: Mapped[int | None] = mapped_column(Integer)
    document_label: Mapped[str | None] = mapped_column(String(500))
    contract_clause: Mapped[str | None] = mapped_column(Text)
    risk: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(Text)
    legal_refs: Mapped[list | None] = mapped_column(JsonB)  # [{"norm_id":..,"code":..,"text":..,"verification_status":..}]
    source: Mapped[str] = mapped_column(String(10), default="rule")
    resolution_status: Mapped[str] = mapped_column(String(15), default="open")  # open, resolved, accepted
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    resolution_comment: Mapped[str | None] = mapped_column(Text)
    run: Mapped[VerificationRun] = relationship(back_populates="findings")


class VerificationDecision(Base, OrgMixin):
    __tablename__ = "verification_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("verification_runs.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    decision: Mapped[str] = mapped_column(String(30))
    comment: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(30))
    decided_at: Mapped[datetime] = mapped_column(default=utcnow)


# ---------------------------------------------------------------- Законодательная база

NORM_STATUSES = {
    "verified": "Проверена по официальному тексту",
    "secondary_source": "Подтверждена вторичным источником — требует сверки с lex.uz",
    "needs_verification": "Требует проверки",
}


class LegalNorm(Base):
    __tablename__ = "legal_norms"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(80), unique=True)
    act_name: Mapped[str] = mapped_column(String(500))
    article: Mapped[str | None] = mapped_column(String(50))
    part: Mapped[str | None] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(String(500))
    effective_from: Mapped[dt.date | None] = mapped_column()
    effective_to: Mapped[dt.date | None] = mapped_column()
    verification_status: Mapped[str] = mapped_column(String(30), default="needs_verification")
    verification_note: Mapped[str | None] = mapped_column(Text)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class TaxRate(Base):
    __tablename__ = "tax_rates"
    __table_args__ = (UniqueConstraint("key", "effective_from"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(60), index=True)
    title: Mapped[str] = mapped_column(String(300))
    value: Mapped[float] = mapped_column(Money)
    effective_from: Mapped[dt.date] = mapped_column()
    effective_to: Mapped[dt.date | None] = mapped_column()
    norm_id: Mapped[int | None] = mapped_column(ForeignKey("legal_norms.id"))
    verification_status: Mapped[str] = mapped_column(String(30), default="needs_verification")
    note: Mapped[str | None] = mapped_column(Text)
