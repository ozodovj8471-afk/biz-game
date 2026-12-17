"""Первичные документы, ЭСФ, платежи, проверка и решения."""
import json
import datetime as dt
from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.api.common import archive, clean, restore, to_dict
from app.core import audit
from app.core.db import utcnow
from app.core.deps import OrgContext, org_reader, org_writer
from app.models import (DECISIONS, Contract, Counterparty, Invoice, InvoicePrimaryLink, InvoiceSpecificationLink,
                        Payment, PaymentAllocation, PrimaryDocument, PrimaryDocumentItem, Specification, StoredFile,
                        VerificationDecision, VerificationFinding, VerificationRun)
from app.services import linking, storage
from app.services.extraction import extract
from app.services.importers import create_invoice_from_parsed, import_esf_json
from app.services.normalize import money, norm_inn
from app.services.parsing import parse_esf_text
from app.services.payments import allocated_for_invoice, allocated_for_payment, auto_allocate
from app.services.reports import verification_pdf
from app.services.verification import STATUS_TITLES, doc_label, inv_label, verify_invoice

router = APIRouter(tags=["operations"])


class ArchiveIn(BaseModel):
    reason: str


class ItemIn(BaseModel):
    name: str
    catalog_code: str | None = None
    unit: str | None = None
    quantity: float | None = None
    price: float | None = None
    amount: float | None = None
    vat_rate: float | None = None
    vat_amount: float | None = None
    total: float | None = None


def _norm_item(it: ItemIn, pos: int | None = None) -> dict:
    d = it.model_dump()
    if d["amount"] is None and d["quantity"] is not None and d["price"] is not None:
        d["amount"] = money(d["quantity"] * d["price"])
    if d["vat_amount"] is None and d["vat_rate"] and d["amount"] is not None:
        d["vat_amount"] = money(d["amount"] * d["vat_rate"] / 100)
    if d["total"] is None and d["amount"] is not None:
        d["total"] = money(d["amount"] + (d["vat_amount"] or 0))
    if pos is not None:
        d["position"] = pos
    return d


def _cp_id(ctx, cp_id, inn, name):
    if cp_id:
        return ctx.get(Counterparty, cp_id).id
    if inn:
        cp, _ = linking.get_or_create_counterparty(ctx, inn, name)
        if cp:
            return cp.id
        raise HTTPException(400, "ИНН контрагента указан неверно")
    return None


# ------------------------------------------------------------------ первичные документы


class PrimaryIn(BaseModel):
    counterparty_id: int | None = None
    counterparty_inn: str | None = None
    counterparty_name: str | None = None
    contract_id: int | None = None
    doc_type: str
    direction: str = "in"
    number: str
    date: dt.date | None = None
    period_from: dt.date | None = None
    period_to: dt.date | None = None
    amount_without_vat: float | None = None
    vat_amount: float | None = None
    total_amount: float | None = None
    currency: str = "UZS"
    signed: bool = True
    description: str | None = None
    file_id: int | None = None
    items: list[ItemIn] = []


def _primary_save(ctx, p: PrimaryDocument, data: PrimaryIn) -> dict:
    d = clean(data.model_dump(exclude={"items", "counterparty_inn", "counterparty_name"}))
    if d["doc_type"] not in ("act_services", "act_works", "waybill", "acceptance_act", "other"):
        raise HTTPException(400, "Неизвестный тип первичного документа")
    d["counterparty_id"] = _cp_id(ctx, d.get("counterparty_id"), data.counterparty_inn, data.counterparty_name)
    if d.get("contract_id"):
        c = ctx.get(Contract, d["contract_id"])
        if d["counterparty_id"] and c.counterparty_id and c.counterparty_id != d["counterparty_id"]:
            raise HTTPException(400, "Договор относится к другому контрагенту")
        d["counterparty_id"] = d["counterparty_id"] or c.counterparty_id
    items = [_norm_item(i) for i in data.items]
    if items:
        if d.get("amount_without_vat") is None:
            d["amount_without_vat"] = money(sum(i["amount"] or 0 for i in items))
        if d.get("vat_amount") is None:
            d["vat_amount"] = money(sum(i["vat_amount"] or 0 for i in items))
        if d.get("total_amount") is None:
            d["total_amount"] = money(sum(i["total"] or 0 for i in items))
    if d.get("total_amount") is None and d.get("amount_without_vat") is not None:
        d["total_amount"] = money(d["amount_without_vat"] + (d.get("vat_amount") or 0))
    if d.get("file_id"):
        p.text = ctx.get(StoredFile, d["file_id"]).extracted_text
    ch = audit.apply_changes(p, d)
    old_items = [f"{i.name}: {i.quantity}×{i.price}" for i in p.items]
    p.items.clear()
    for i in items:
        p.items.append(PrimaryDocumentItem(**{k: v for k, v in i.items() if k not in ("catalog_code",)}))
    new_items = [f"{i['name']}: {i['quantity']}×{i['price']}" for i in items]
    if old_items != new_items:
        ch["items"] = [old_items, new_items]
    return ch


@router.get("/primary-documents")
def list_primary(q: str | None = None, counterparty_id: int | None = None, contract_id: int | None = None, archived: bool = False,
                 ctx: OrgContext = Depends(org_reader)):
    s = select(PrimaryDocument).options(selectinload(PrimaryDocument.counterparty), selectinload(PrimaryDocument.items)).where(
        PrimaryDocument.organization_id == ctx.org_id)
    s = s.where(PrimaryDocument.archived_at.isnot(None)) if archived else s.where(PrimaryDocument.archived_at.is_(None))
    if counterparty_id:
        s = s.where(PrimaryDocument.counterparty_id == counterparty_id)
    if contract_id:
        s = s.where(PrimaryDocument.contract_id == contract_id)
    if q:
        s = s.outerjoin(Counterparty, Counterparty.id == PrimaryDocument.counterparty_id).where(
            or_(PrimaryDocument.number.ilike(f"%{q}%"), Counterparty.name.ilike(f"%{q}%"), Counterparty.inn.ilike(f"%{q}%")))
    links = {}
    for lk in ctx.db.scalars(select(InvoicePrimaryLink).join(Invoice, Invoice.id == InvoicePrimaryLink.invoice_id)
                             .where(Invoice.organization_id == ctx.org_id)):
        links.setdefault(lk.primary_document_id, []).append(lk.invoice_id)
    return [{**to_dict(p, exclude={"text"}), "items": [to_dict(i) for i in p.items],
             "counterparty_name": p.counterparty.name if p.counterparty else None, "invoice_ids": links.get(p.id, [])}
            for p in ctx.db.scalars(s.order_by(PrimaryDocument.date.desc().nulls_last()))]


@router.post("/primary-documents")
def create_primary(data: PrimaryIn, ctx: OrgContext = Depends(org_writer)):
    p = PrimaryDocument(organization_id=ctx.org_id, created_by=ctx.user.id, doc_type=data.doc_type, number=data.number)
    ctx.db.add(p)
    ch = _primary_save(ctx, p, data)
    ctx.db.flush()
    audit.log(ctx, "create", "primary_document", p.id, doc_label(p), ch)
    ctx.db.commit()
    return {"id": p.id}


@router.put("/primary-documents/{pid}")
def update_primary(pid: int, data: PrimaryIn, ctx: OrgContext = Depends(org_writer)):
    p = ctx.get(PrimaryDocument, pid)
    ch = _primary_save(ctx, p, data)
    if ch:
        audit.log(ctx, "update", "primary_document", p.id, doc_label(p), ch)
    ctx.db.commit()
    return {"id": p.id, "changes": ch}


@router.post("/primary-documents/{pid}/archive")
def archive_primary(pid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    p = ctx.get(PrimaryDocument, pid)
    return archive(ctx, p, "primary_document", doc_label(p), data.reason)


# ------------------------------------------------------------------ ЭСФ


class InvoiceIn(BaseModel):
    direction: str = "in"
    counterparty_id: int | None = None
    contract_id: int | None = None
    seller_inn: str | None = None
    seller_name: str | None = None
    buyer_inn: str | None = None
    buyer_name: str | None = None
    number: str
    date: dt.date | None = None
    contract_number: str | None = None
    contract_date: dt.date | None = None
    external_id: str | None = None
    esf_status: str = "unknown"
    kind: str = "standard"
    amount_without_vat: float | None = None
    vat_amount: float | None = None
    total_amount: float | None = None
    currency: str = "UZS"
    is_foreign: bool = False
    file_id: int | None = None
    items: list[ItemIn] = []


def _inv_payload(ctx, i: Invoice) -> dict:
    return {**to_dict(i, exclude={"raw"}), "counterparty_name": i.counterparty.name if i.counterparty else None,
            "contract_label": (f"№ {i.contract.number}" + (f" от {i.contract.date:%d.%m.%Y}" if i.contract.date else "")) if i.contract else None,
            "paid": allocated_for_invoice(ctx.db, i.id)}


@router.get("/invoices")
def list_invoices(q: str | None = None, status: str | None = None, direction: str | None = "in", counterparty_id: int | None = None,
                  contract_id: int | None = None, no_contract: bool = False, date_from: date | None = None, date_to: date | None = None,
                  amount: float | None = None, archived: bool = False, limit: int = Query(500, le=5000), ctx: OrgContext = Depends(org_reader)):
    s = select(Invoice).options(selectinload(Invoice.counterparty), selectinload(Invoice.contract)).where(Invoice.organization_id == ctx.org_id)
    s = s.where(Invoice.archived_at.isnot(None)) if archived else s.where(Invoice.archived_at.is_(None))
    if direction:
        s = s.where(Invoice.direction == direction)
    if status:
        s = s.where(Invoice.verification_status.in_(status.split(",")))
    if counterparty_id:
        s = s.where(Invoice.counterparty_id == counterparty_id)
    if contract_id:
        s = s.where(Invoice.contract_id == contract_id)
    if no_contract:
        s = s.where(Invoice.contract_id.is_(None))
    if date_from:
        s = s.where(Invoice.date >= date_from)
    if date_to:
        s = s.where(Invoice.date <= date_to)
    if amount is not None:
        s = s.where(func.abs(Invoice.total_amount - amount) <= 1)
    if q:
        s = s.where(or_(Invoice.number.ilike(f"%{q}%"), Invoice.seller_name.ilike(f"%{q}%"), Invoice.seller_inn.ilike(f"%{q}%"),
                        Invoice.contract_number.ilike(f"%{q}%"), Invoice.buyer_inn.ilike(f"%{q}%")))
    return [_inv_payload(ctx, i) for i in ctx.db.scalars(s.order_by(Invoice.date.desc().nulls_last(), Invoice.id.desc()).limit(limit))]


@router.post("/invoices/upload")
async def upload_invoice(file: UploadFile = File(...), ctx: OrgContext = Depends(org_writer)):
    """JSON ЭСФ (soliq/Didox) создаётся сразу (структурированный официальный формат).
    PDF/скан — возвращается распознанное предложение для проверки и подтверждения в форме."""
    try:
        f, data = await storage.save_upload(ctx, file)
    except storage.DuplicateFile as e:
        f = e.existing
        existing = ctx.db.scalar(select(Invoice).where(Invoice.file_id == f.id, Invoice.organization_id == ctx.org_id))
        raise HTTPException(409, f"Этот файл уже загружался {f.uploaded_at:%d.%m.%Y %H:%M}"
                            + (f" — ЭСФ № {existing.number} (запись #{existing.id})" if existing else ""))
    res = extract(data, f.original_name)
    f.extracted_text, f.extraction_method, f.extraction_error = res.text, res.method, res.error
    f.doc_type_guess = "invoice"
    audit.log(ctx, "upload", "file", f.id, f.original_name, {"sha256": [None, f.sha256]})
    if res.method == "json":
        out = import_esf_json(ctx, res.data, f.id)
        ctx.db.commit()
        return {"mode": "created", **out}
    proposal = parse_esf_text(res.text)
    ctx.db.commit()
    return {"mode": "proposal", "file_id": f.id, "fields": proposal, "text_preview": (res.text or "")[:5000],
            "extraction_method": res.method, "extraction_error": res.error,
            "warning": "Данные распознаны из печатной формы — обязательно проверьте реквизиты, суммы и строки перед сохранением."}


@router.post("/invoices")
def create_invoice(data: InvoiceIn, ctx: OrgContext = Depends(org_writer)):
    d = data.model_dump()
    items = [_norm_item(it, n) for n, it in enumerate(data.items, 1)]
    d["items"] = items
    d["seller_inn"], d["buyer_inn"] = norm_inn(d["seller_inn"]), norm_inn(d["buyer_inn"])
    if data.direction == "in" and not d["buyer_inn"]:
        d["buyer_inn"] = ctx.org.inn
    for k, src in (("amount_without_vat", "amount"), ("vat_amount", "vat_amount"), ("total_amount", "total")):
        if d[k] is None:
            d[k] = money(sum(i[src] or 0 for i in items))
    inv, created = create_invoice_from_parsed(ctx, d, "manual" if not data.file_id else "pdf", data.file_id)
    if not created:
        raise HTTPException(409, f"Такая ЭСФ уже есть в базе: {inv_label(inv)} (запись #{inv.id})")
    if data.counterparty_id:
        inv.counterparty_id = ctx.get(Counterparty, data.counterparty_id).id
    if data.contract_id:
        inv.contract_id, inv.contract_link_method = ctx.get(Contract, data.contract_id).id, "manual"
    inv.is_foreign = data.is_foreign
    ctx.db.commit()
    return {"id": inv.id}


@router.get("/invoices/{iid}")
def get_invoice(iid: int, ctx: OrgContext = Depends(org_reader)):
    i = ctx.get(Invoice, iid)
    db = ctx.db
    links = list(db.scalars(select(InvoicePrimaryLink).where(InvoicePrimaryLink.invoice_id == iid)))
    docs = {d.id: d for d in db.scalars(select(PrimaryDocument).where(PrimaryDocument.id.in_([lk.primary_document_id for lk in links] or [0])))}
    spec_links = list(db.scalars(select(InvoiceSpecificationLink).where(InvoiceSpecificationLink.invoice_id == iid)))
    allocs = list(db.scalars(select(PaymentAllocation).where(PaymentAllocation.invoice_id == iid)))
    pays = {p.id: p for p in db.scalars(select(Payment).where(Payment.id.in_([a.payment_id for a in allocs] or [0])))}
    runs = list(db.scalars(select(VerificationRun).where(VerificationRun.invoice_id == iid).order_by(VerificationRun.id.desc())))
    decisions = list(db.scalars(select(VerificationDecision).where(VerificationDecision.invoice_id == iid).order_by(VerificationDecision.id.desc())))
    from app.models import User

    users = {u.id: u.full_name for u in db.scalars(select(User))}
    contract_candidates = []
    if i.counterparty_id:
        contract_candidates = [{"id": c.id, "label": f"№ {c.number}" + (f" от {c.date:%d.%m.%Y}" if c.date else ""), "direction": c.direction}
                               for c in db.scalars(select(Contract).where(Contract.counterparty_id == i.counterparty_id, Contract.archived_at.is_(None)))]
    return {
        "invoice": _inv_payload(ctx, i),
        "items": [to_dict(x) for x in i.items],
        "primary_links": [{"id": lk.id, "method": lk.method, "document": {**to_dict(docs[lk.primary_document_id], exclude={"text"}),
                                                                           "label": doc_label(docs[lk.primary_document_id])}}
                          for lk in links if lk.primary_document_id in docs],
        "specification_links": [{"id": lk.id, "specification_id": lk.specification_id} for lk in spec_links],
        "allocations": [{**to_dict(a), "payment": to_dict(pays[a.payment_id])} for a in allocs if a.payment_id in pays],
        "runs": [{"id": r.id, "run_at": r.run_at, "overall_status": r.overall_status, "run_by": users.get(r.run_by), "ai_used": r.ai_used}
                 for r in runs],
        "latest_run": run_payload(db, runs[0], users) if runs else None,
        "decisions": [{**to_dict(d), "decided_by_name": users.get(d.decided_by), "decision_title": DECISIONS.get(d.decision),
                       "run_status": next((r.overall_status for r in runs if r.id == d.run_id), None)} for d in decisions],
        "contract_candidates": contract_candidates,
    }


def run_payload(db, r: VerificationRun, users: dict | None = None) -> dict:
    if users is None:
        from app.models import User

        users = {u.id: u.full_name for u in db.scalars(select(User))}
    return {**to_dict(r), "status_title": STATUS_TITLES.get(r.overall_status), "run_by_name": users.get(r.run_by),
            "findings": [{**to_dict(f), "resolved_by_name": users.get(f.resolved_by)} for f in r.findings]}


class InvoiceLinkIn(BaseModel):
    contract_id: int | None = None
    counterparty_id: int | None = None


@router.put("/invoices/{iid}/links")
def set_invoice_links(iid: int, data: InvoiceLinkIn, ctx: OrgContext = Depends(org_writer)):
    """Ручной выбор контрагента/договора для ЭСФ (решение пользователя имеет приоритет над автосвязью)."""
    i = ctx.get(Invoice, iid)
    ch = {}
    if data.counterparty_id is not None:
        ch.update(audit.apply_changes(i, {"counterparty_id": ctx.get(Counterparty, data.counterparty_id).id}))
    if data.contract_id is not None:
        if data.contract_id == 0:
            ch.update(audit.apply_changes(i, {"contract_id": None, "contract_link_method": None}))
        else:
            c = ctx.get(Contract, data.contract_id)
            ch.update(audit.apply_changes(i, {"contract_id": c.id, "contract_link_method": "manual"}))
    if ch:
        audit.log(ctx, "link", "invoice", i.id, inv_label(i), ch, details="Связь установлена пользователем")
    ctx.db.commit()
    return {"ok": True, "changes": ch}


class PrimaryLinkIn(BaseModel):
    primary_document_id: int


@router.post("/invoices/{iid}/primary-links")
def link_primary(iid: int, data: PrimaryLinkIn, ctx: OrgContext = Depends(org_writer)):
    i = ctx.get(Invoice, iid)
    p = ctx.get(PrimaryDocument, data.primary_document_id)
    if ctx.db.scalar(select(InvoicePrimaryLink).where(InvoicePrimaryLink.invoice_id == iid, InvoicePrimaryLink.primary_document_id == p.id)):
        raise HTTPException(409, "Документ уже связан")
    ctx.db.add(InvoicePrimaryLink(invoice_id=i.id, primary_document_id=p.id, method="manual", created_by=ctx.user.id))
    audit.log(ctx, "link", "invoice", i.id, inv_label(i), {"primary_document_id": [None, p.id]}, details=doc_label(p))
    ctx.db.commit()
    return {"ok": True}


@router.delete("/invoices/{iid}/primary-links/{lid}")
def unlink_primary(iid: int, lid: int, ctx: OrgContext = Depends(org_writer)):
    i = ctx.get(Invoice, iid)
    lk = ctx.db.get(InvoicePrimaryLink, lid)
    if not lk or lk.invoice_id != i.id:
        raise HTTPException(404, "Связь не найдена")
    audit.log(ctx, "unlink", "invoice", i.id, inv_label(i), {"primary_document_id": [lk.primary_document_id, None]})
    ctx.db.delete(lk)
    ctx.db.commit()
    return {"ok": True}


class SpecLinkIn(BaseModel):
    specification_id: int


@router.post("/invoices/{iid}/specification-links")
def link_spec(iid: int, data: SpecLinkIn, ctx: OrgContext = Depends(org_writer)):
    i = ctx.get(Invoice, iid)
    s = ctx.get(Specification, data.specification_id)
    ctx.db.add(InvoiceSpecificationLink(invoice_id=i.id, specification_id=s.id, method="manual"))
    audit.log(ctx, "link", "invoice", i.id, inv_label(i), {"specification_id": [None, s.id]})
    ctx.db.commit()
    return {"ok": True}


class VerifyIn(BaseModel):
    use_ai: bool = False


@router.post("/invoices/{iid}/verify")
def verify(iid: int, data: VerifyIn, ctx: OrgContext = Depends(org_writer)):
    ctx.require("verify")
    i = ctx.db.scalar(select(Invoice).options(selectinload(Invoice.items), selectinload(Invoice.counterparty))
                      .where(Invoice.id == iid, Invoice.organization_id == ctx.org_id))
    if not i:
        raise HTTPException(404, "ЭСФ не найдена")
    if i.archived_at:
        raise HTTPException(400, "ЭСФ в архиве")
    run = verify_invoice(ctx, i, use_ai=data.use_ai)
    ctx.db.commit()
    ctx.db.refresh(run)
    return run_payload(ctx.db, run)


@router.post("/invoices/verify-pending")
def verify_pending(ctx: OrgContext = Depends(org_writer)):
    ctx.require("verify")
    ids = list(ctx.db.scalars(select(Invoice.id).where(Invoice.organization_id == ctx.org_id, Invoice.archived_at.is_(None),
                                                       or_(Invoice.verification_status == "pending", Invoice.needs_recheck.is_(True)),
                                                       Invoice.direction == "in")))
    res = {}
    for iid in ids:
        i = ctx.db.get(Invoice, iid)
        run = verify_invoice(ctx, i)
        res[run.overall_status] = res.get(run.overall_status, 0) + 1
        ctx.db.commit()
    return {"checked": len(ids), "by_status": res}


@router.get("/verification-runs/{rid}")
def get_run(rid: int, ctx: OrgContext = Depends(org_reader)):
    return run_payload(ctx.db, ctx.get(VerificationRun, rid))


@router.get("/verification-runs/{rid}/pdf")
def run_pdf(rid: int, ctx: OrgContext = Depends(org_reader)):
    r = ctx.get(VerificationRun, rid)
    inv = ctx.db.get(Invoice, r.invoice_id)
    data = verification_pdf(r, inv, ctx.org.name)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="zaklyuchenie_{r.id}.pdf"'})


class ResolveIn(BaseModel):
    resolution_status: str  # open, resolved, accepted
    comment: str | None = None


@router.post("/findings/{fid}/resolve")
def resolve_finding(fid: int, data: ResolveIn, ctx: OrgContext = Depends(org_reader)):
    ctx.require("comment")
    f = ctx.db.get(VerificationFinding, fid)
    if not f or f.run.organization_id != ctx.org_id:
        raise HTTPException(404, "Замечание не найдено")
    if data.resolution_status not in ("open", "resolved", "accepted"):
        raise HTTPException(400, "Статус: open, resolved, accepted")
    if data.resolution_status == "accepted" and f.severity in ("red", "orange") and not ctx.can("decide_critical"):
        raise HTTPException(403, "Принять риск по ОРАНЖЕВОМУ/КРАСНОМУ замечанию может только главный бухгалтер")
    ch = audit.apply_changes(f, {"resolution_status": data.resolution_status, "resolution_comment": data.comment})
    f.resolved_by, f.resolved_at = ctx.user.id, utcnow()
    audit.log(ctx, "resolve", "finding", f.id, f.title, ch, details=data.comment)
    ctx.db.commit()
    return {"ok": True}


class DecisionIn(BaseModel):
    decision: str
    comment: str | None = None


@router.post("/invoices/{iid}/decision")
def decide(iid: int, data: DecisionIn, ctx: OrgContext = Depends(org_writer)):
    """Решение о принятии ЭСФ к учёту. Система только рекомендует; решение принимает человек."""
    i = ctx.get(Invoice, iid)
    if data.decision not in DECISIONS:
        raise HTTPException(400, "Неизвестное решение")
    run = ctx.db.scalar(select(VerificationRun).where(VerificationRun.invoice_id == iid).order_by(VerificationRun.id.desc()).limit(1))
    if not run:
        raise HTTPException(400, "Сначала выполните проверку ЭСФ")
    critical = run.overall_status in ("orange", "red")
    if data.decision in ("accept", "accept_with_risk"):
        if critical and not ctx.can("decide_critical"):
            raise HTTPException(403, f"Статус проверки {STATUS_TITLES[run.overall_status]}: принять документ может только главный бухгалтер")
        if run.overall_status == "red" and data.decision == "accept":
            raise HTTPException(400, "При КРАСНОМ статусе возможно только «Принять с принятием риска» с обоснованием")
        if critical and not (data.comment and len(data.comment.strip()) >= 10):
            raise HTTPException(400, "Укажите обоснование решения (не менее 10 символов)")
    else:
        ctx.require("decide")
    d = VerificationDecision(organization_id=ctx.org_id, run_id=run.id, invoice_id=i.id, decision=data.decision, comment=data.comment,
                             decided_by=ctx.user.id, role=ctx.role)
    ctx.db.add(d)
    old = i.decision_status
    i.decision_status = data.decision
    audit.log(ctx, "decide", "invoice", i.id, inv_label(i), {"decision_status": [old, data.decision]},
              details=f"Проверка #{run.id} ({STATUS_TITLES[run.overall_status]}). {data.comment or ''}")
    ctx.db.commit()
    return {"ok": True}


@router.post("/invoices/{iid}/archive")
def archive_invoice(iid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    i = ctx.get(Invoice, iid)
    return archive(ctx, i, "invoice", inv_label(i), data.reason)


@router.post("/invoices/{iid}/restore")
def restore_invoice(iid: int, ctx: OrgContext = Depends(org_writer)):
    i = ctx.get(Invoice, iid)
    return restore(ctx, i, "invoice", inv_label(i))


# ------------------------------------------------------------------ платежи


class PaymentIn(BaseModel):
    counterparty_id: int | None = None
    counterparty_inn: str | None = None
    counterparty_name: str | None = None
    contract_id: int | None = None
    direction: str = "outgoing"
    number: str | None = None
    date: dt.date
    amount: float
    currency: str = "UZS"
    purpose: str | None = None


@router.get("/payments")
def list_payments(q: str | None = None, counterparty_id: int | None = None, unallocated: bool = False, archived: bool = False,
                  ctx: OrgContext = Depends(org_reader)):
    s = select(Payment).options(selectinload(Payment.counterparty)).where(Payment.organization_id == ctx.org_id)
    s = s.where(Payment.archived_at.isnot(None)) if archived else s.where(Payment.archived_at.is_(None))
    if counterparty_id:
        s = s.where(Payment.counterparty_id == counterparty_id)
    if q:
        s = s.where(or_(Payment.purpose.ilike(f"%{q}%"), Payment.number.ilike(f"%{q}%"), Payment.counterparty_inn.ilike(f"%{q}%"),
                        Payment.counterparty_name.ilike(f"%{q}%")))
    out = []
    for p in ctx.db.scalars(s.order_by(Payment.date.desc()).limit(3000)):
        alloc = allocated_for_payment(ctx.db, p.id)
        if unallocated and p.amount - alloc <= 0.009:
            continue
        out.append({**to_dict(p), "counterparty_title": p.counterparty.name if p.counterparty else p.counterparty_name,
                    "allocated": alloc, "unallocated": money(p.amount - alloc)})
    return out


@router.post("/payments")
def create_payment(data: PaymentIn, ctx: OrgContext = Depends(org_writer)):
    d = clean(data.model_dump(exclude={"counterparty_name"}))
    if d["amount"] <= 0:
        raise HTTPException(400, "Сумма платежа должна быть положительной")
    if d["direction"] not in ("outgoing", "incoming"):
        raise HTTPException(400, "Направление: outgoing или incoming")
    d["counterparty_id"] = _cp_id(ctx, d.get("counterparty_id"), data.counterparty_inn, data.counterparty_name)
    if d.get("contract_id"):
        ctx.get(Contract, d["contract_id"])
    p = Payment(organization_id=ctx.org_id, created_by=ctx.user.id, **d)
    ctx.db.add(p)
    ctx.db.flush()
    audit.log(ctx, "create", "payment", p.id, f"Платёж № {p.number or p.id}", audit.snapshot(p, ["date", "amount", "direction", "counterparty_id"]))
    ctx.db.commit()
    return {"id": p.id}


@router.get("/payments/{pid}")
def get_payment(pid: int, ctx: OrgContext = Depends(org_reader)):
    p = ctx.get(Payment, pid)
    allocs = list(ctx.db.scalars(select(PaymentAllocation).where(PaymentAllocation.payment_id == pid)))
    invs = {i.id: i for i in ctx.db.scalars(select(Invoice).where(Invoice.id.in_([a.invoice_id for a in allocs] or [0])))}
    return {"payment": to_dict(p), "allocated": allocated_for_payment(ctx.db, pid),
            "allocations": [{**to_dict(a), "invoice_label": inv_label(invs[a.invoice_id])} for a in allocs if a.invoice_id in invs]}


class AllocIn(BaseModel):
    payment_id: int
    invoice_id: int
    amount: float


@router.post("/allocations")
def allocate(data: AllocIn, ctx: OrgContext = Depends(org_writer)):
    """Ручное разнесение: частичная оплата и одна платёжка на несколько ЭСФ."""
    p, i = ctx.get(Payment, data.payment_id), ctx.get(Invoice, data.invoice_id)
    if data.amount <= 0:
        raise HTTPException(400, "Сумма разнесения должна быть положительной")
    if p.counterparty_id and i.counterparty_id and p.counterparty_id != i.counterparty_id:
        raise HTTPException(400, "Платёж и ЭСФ относятся к разным контрагентам")
    free = money(p.amount - allocated_for_payment(ctx.db, p.id))
    existing = ctx.db.scalar(select(PaymentAllocation).where(PaymentAllocation.payment_id == p.id, PaymentAllocation.invoice_id == i.id))
    if existing:
        free = money(free + existing.amount)
    if data.amount > free + 0.009:
        raise HTTPException(400, f"Сумма превышает нераспределённый остаток платежа ({free:,.2f})".replace(",", " "))
    if existing:
        ch = audit.apply_changes(existing, {"amount": money(data.amount), "method": "manual", "confirmed": True})
    else:
        existing = PaymentAllocation(payment_id=p.id, invoice_id=i.id, amount=money(data.amount), method="manual", confirmed=True,
                                     created_by=ctx.user.id)
        ctx.db.add(existing)
        ch = {"invoice_id": [None, i.id], "amount": [None, money(data.amount)]}
    audit.log(ctx, "allocate", "payment", p.id, f"Платёж № {p.number or p.id}", ch, details=inv_label(i))
    ctx.db.commit()
    return {"ok": True}


@router.post("/allocations/{aid}/confirm")
def confirm_allocation(aid: int, ctx: OrgContext = Depends(org_writer)):
    a = ctx.db.get(PaymentAllocation, aid)
    if not a or a.payment.organization_id != ctx.org_id:
        raise HTTPException(404, "Не найдено")
    a.confirmed = True
    audit.log(ctx, "confirm", "payment", a.payment_id, f"Разнесение #{a.id}", {"confirmed": [False, True]})
    ctx.db.commit()
    return {"ok": True}


@router.delete("/allocations/{aid}")
def delete_allocation(aid: int, ctx: OrgContext = Depends(org_writer)):
    a = ctx.db.get(PaymentAllocation, aid)
    if not a or a.payment.organization_id != ctx.org_id:
        raise HTTPException(404, "Не найдено")
    audit.log(ctx, "unallocate", "payment", a.payment_id, f"Разнесение #{a.id}",
              {"invoice_id": [a.invoice_id, None], "amount": [a.amount, None]})
    ctx.db.delete(a)
    ctx.db.commit()
    return {"ok": True}


class AutoAllocIn(BaseModel):
    counterparty_id: int | None = None


@router.post("/allocations/auto")
def auto_alloc(data: AutoAllocIn, ctx: OrgContext = Depends(org_writer)):
    if data.counterparty_id:
        cps = [ctx.get(Counterparty, data.counterparty_id).id]
    else:
        cps = list(ctx.db.scalars(select(Payment.counterparty_id).where(Payment.organization_id == ctx.org_id,
                                                                         Payment.counterparty_id.isnot(None)).distinct()))
    created = []
    for cp in cps:
        created += auto_allocate(ctx, cp, "in")
        created += auto_allocate(ctx, cp, "out")
    ctx.db.commit()
    return {"proposed": len(created), "amount": money(sum(a.amount for a in created)),
            "allocations": [{"id": a.id, "payment_id": a.payment_id, "invoice_id": a.invoice_id, "amount": a.amount, "method": a.method}
                            for a in created]}


@router.post("/payments/{pid}/archive")
def archive_payment(pid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    p = ctx.get(Payment, pid)
    return archive(ctx, p, "payment", f"Платёж № {p.number or p.id}", data.reason)


__all__ = ["router", "json"]
