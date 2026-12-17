from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import or_, select

from app.api.common import archive, clean, restore, to_dict
from app.core import audit
from app.core.deps import OrgContext, org_reader, org_writer
from app.models import (AuditLog, Contract, Counterparty, Invoice, Payment, PrimaryDocument, Specification, Supplement,
                        VerificationFinding, VerificationRun)
from app.services import reconciliation_act as recon
from app.services.normalize import norm_inn
from app.services.payments import counterparty_balance

router = APIRouter(prefix="/counterparties", tags=["counterparties"])


class CounterpartyIn(BaseModel):
    inn: str | None = None
    name: str
    address: str | None = None
    phone: str | None = None
    email: str | None = None
    contact_person: str | None = None
    bank_name: str | None = None
    bank_mfo: str | None = None
    bank_account: str | None = None
    vat_payer: bool | None = None
    vat_reg_code: str | None = None
    is_resident: bool = True
    country: str | None = "Узбекистан"
    status: str = "active"
    notes: str | None = None


STATUSES = ("active", "new", "suspicious", "liquidated", "blocked")


@router.get("")
def list_counterparties(q: str | None = None, archived: bool = False, ctx: OrgContext = Depends(org_reader)):
    s = select(Counterparty).where(Counterparty.organization_id == ctx.org_id)
    s = s.where(Counterparty.archived_at.isnot(None)) if archived else s.where(Counterparty.archived_at.is_(None))
    if q:
        s = s.where(or_(Counterparty.name.ilike(f"%{q}%"), Counterparty.inn.ilike(f"%{q}%")))
    return [to_dict(c) for c in ctx.db.scalars(s.order_by(Counterparty.name).limit(2000))]


def _validate(data: dict):
    if data.get("inn"):
        inn = norm_inn(data["inn"])
        if not inn and data.get("is_resident", True):
            raise HTTPException(400, "ИНН резидента должен содержать 9 цифр (юрлицо) или 14 цифр (ПИНФЛ)")
        data["inn"] = inn or data["inn"].strip()[:14]
    if data.get("status") not in STATUSES:
        raise HTTPException(400, "Неизвестный статус контрагента")
    return data


@router.post("")
def create_counterparty(data: CounterpartyIn, ctx: OrgContext = Depends(org_writer)):
    d = _validate(clean(data.model_dump()))
    if d.get("inn") and ctx.db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.org_id, Counterparty.inn == d["inn"])):
        raise HTTPException(409, "Контрагент с таким ИНН уже есть в базе организации")
    c = Counterparty(organization_id=ctx.org_id, created_by=ctx.user.id, **d)
    ctx.db.add(c)
    ctx.db.flush()
    audit.log(ctx, "create", "counterparty", c.id, c.name, audit.snapshot(c, list(d)))
    ctx.db.commit()
    return to_dict(c)


@router.put("/{cid}")
def update_counterparty(cid: int, data: CounterpartyIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Counterparty, cid)
    d = _validate(clean(data.model_dump()))
    if d.get("inn") and d["inn"] != c.inn and ctx.db.scalar(select(Counterparty).where(
            Counterparty.organization_id == ctx.org_id, Counterparty.inn == d["inn"])):
        raise HTTPException(409, "Контрагент с таким ИНН уже есть")
    ch = audit.apply_changes(c, d)
    if ch:
        audit.log(ctx, "update", "counterparty", c.id, c.name, ch)
    ctx.db.commit()
    return to_dict(c)


@router.get("/{cid}")
def card(cid: int, ctx: OrgContext = Depends(org_reader)):
    """Карточка контрагента: все документы, платежи, история, ошибки, результаты проверок."""
    c = ctx.get(Counterparty, cid)
    db = ctx.db
    contracts = list(db.scalars(select(Contract).where(Contract.counterparty_id == cid).order_by(Contract.date)))
    cids = [x.id for x in contracts] or [0]
    invoices = list(db.scalars(select(Invoice).where(Invoice.counterparty_id == cid).order_by(Invoice.date.desc())))
    runs = list(db.scalars(select(VerificationRun).where(VerificationRun.invoice_id.in_([i.id for i in invoices] or [0]))
                           .order_by(VerificationRun.id.desc())))
    latest = {}
    for r in runs:
        latest.setdefault(r.invoice_id, r)
    errors = []
    for r in latest.values():
        for f in db.scalars(select(VerificationFinding).where(VerificationFinding.run_id == r.id, VerificationFinding.severity.in_(["red", "orange", "yellow"]))):
            errors.append({"invoice_id": r.invoice_id, "run_id": r.id, "severity": f.severity, "title": f.title,
                           "resolution_status": f.resolution_status, "run_at": r.run_at})
    entity_ids = {("counterparty", cid)} | {("contract", x) for x in cids} | {("invoice", i.id) for i in invoices}
    from app.models import User

    users = {u.id: u.full_name for u in db.scalars(select(User))}
    hist = [{**to_dict(a), "user": users.get(a.user_id)} for a in db.scalars(select(AuditLog).where(AuditLog.organization_id == ctx.org_id,
                                                                    AuditLog.entity_type.in_(["counterparty", "contract", "invoice"]))
                                           .order_by(AuditLog.id.desc()).limit(3000))
            if (a.entity_type, a.entity_id) in entity_ids][:300]
    return {
        "counterparty": to_dict(c),
        "contracts": [to_dict(x, exclude={"text", "extracted", "analysis"}) for x in contracts],
        "supplements": [to_dict(x, exclude={"text", "extracted"}) for x in db.scalars(select(Supplement).where(Supplement.contract_id.in_(cids)))],
        "specifications": [to_dict(x) for x in db.scalars(select(Specification).where(Specification.contract_id.in_(cids)))],
        "primary_documents": [to_dict(x, exclude={"text"}) for x in db.scalars(select(PrimaryDocument).where(PrimaryDocument.counterparty_id == cid)
                                                                               .order_by(PrimaryDocument.date.desc()))],
        "invoices": [to_dict(x, exclude={"raw"}) for x in invoices],
        "payments": [to_dict(x) for x in db.scalars(select(Payment).where(Payment.counterparty_id == cid).order_by(Payment.date.desc()))],
        "balance": counterparty_balance(ctx, cid),
        "errors": errors,
        "verifications": [{"id": r.id, "invoice_id": r.invoice_id, "status": r.overall_status, "run_at": r.run_at} for r in runs[:100]],
        "history": hist,
    }


class ArchiveIn(BaseModel):
    reason: str


@router.post("/{cid}/archive")
def archive_cp(cid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Counterparty, cid)
    return archive(ctx, c, "counterparty", c.name, data.reason)


@router.post("/{cid}/restore")
def restore_cp(cid: int, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Counterparty, cid)
    return restore(ctx, c, "counterparty", c.name)


@router.get("/{cid}/reconciliation-act")
def reconciliation_act(cid: int, date_from: date | None = None, date_to: date | None = None, format: str = "json",
                       ctx: OrgContext = Depends(org_reader)):
    """Акт сверки взаиморасчётов за период по данным системы; выгрузка в Excel/PDF для отправки контрагенту."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "Начало периода позже окончания")
    c = ctx.get(Counterparty, cid)
    a = recon.build(ctx, c, date_from, date_to)
    if format in ("xlsx", "pdf"):
        name = f"akt_sverki_{c.inn or c.id}_{date_from or ''}_{date_to or ''}.{format}"
        audit.log(ctx, "export", "counterparty", c.id, c.name, None, details=f"Акт сверки {format.upper()}: {a['title']}")
        ctx.db.commit()
        body = recon.to_xlsx(a) if format == "xlsx" else recon.to_pdf(a)
        mt = "application/pdf" if format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(body, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return a
