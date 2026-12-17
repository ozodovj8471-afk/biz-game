"""Договоры, доп. соглашения, спецификации, редакции договора."""
import datetime as dt
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.common import archive, clean, restore, to_dict
from app.core import audit
from app.core.deps import OrgContext, org_reader, org_writer
from app.models import (CONTRACT_AMOUNT_TYPES, Contract, ContractRedaction, ContractTermChange, Counterparty,
                        Invoice, Payment, PrimaryDocument, Specification, SpecificationItem, StoredFile, Supplement)
from app.services import contract_store, linking
from app.services.contract_analysis import analyze_contract, diff_texts
from app.services.norms import NormBook
from app.services.terms import FIELD_TITLES, contract_label, effective_terms, record_supplement_changes

router = APIRouter(tags=["contracts"])


class ContractIn(BaseModel):
    counterparty_id: int | None = None
    counterparty_inn: str | None = None  # если карточки ещё нет
    counterparty_name: str | None = None
    direction: str = "purchase"
    number: str
    date: dt.date | None = None
    subject: str | None = None
    subject_type: str = "services"
    amount: float | None = None
    currency: str = "UZS"
    amount_type: str = "fixed"
    vat_included: bool = True
    vat_rate: float | None = None
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    auto_prolongation: bool = False
    payment_terms: str | None = None
    payment_days: int | None = None
    monthly_amount: float | None = None
    payment_day: int | None = None
    payment_day_month: str | None = None
    prepayment_percent: float | None = None
    prepayment_days: int | None = None
    delivery_terms: str | None = None
    acceptance_terms: str | None = None
    liability_terms: str | None = None
    special_terms: str | None = None
    termination_terms: str | None = None
    required_documents: list[str] | None = None
    status: str = "active"
    file_id: int | None = None
    extracted: dict | None = None


def _counterparty(ctx, d: dict) -> int | None:
    if d.get("counterparty_id"):
        return ctx.get(Counterparty, d["counterparty_id"]).id
    if d.get("counterparty_inn"):
        cp, _ = linking.get_or_create_counterparty(ctx, d["counterparty_inn"], d.get("counterparty_name"))
        if not cp:
            raise HTTPException(400, "ИНН контрагента указан неверно")
        return cp.id
    return None


def _check(d: dict):
    if d["amount_type"] not in CONTRACT_AMOUNT_TYPES:
        raise HTTPException(400, "Неизвестный тип суммы договора")
    if d["direction"] not in ("purchase", "sale"):
        raise HTTPException(400, "Направление договора: purchase или sale")
    if d.get("payment_day") is not None and not 1 <= d["payment_day"] <= 31:
        raise HTTPException(400, "День оплаты — число от 1 до 31")
    if d.get("payment_day_month") not in (None, "current", "next"):
        raise HTTPException(400, "Месяц оплаты: current (текущий) или next (следующий)")
    if d.get("payment_day") and not d.get("payment_day_month"):
        raise HTTPException(400, "Укажите, к какому месяцу относится день оплаты: текущему или следующему")
    if d.get("valid_to") and d.get("date") and d["valid_to"] < d["date"]:
        raise HTTPException(400, "Срок действия не может заканчиваться раньше даты договора")


_load_text = contract_store.load_text


@router.get("/contracts")
def list_contracts(q: str | None = None, counterparty_id: int | None = None, archived: bool = False, ctx: OrgContext = Depends(org_reader)):
    s = (select(Contract).options(selectinload(Contract.counterparty), selectinload(Contract.supplements))
         .where(Contract.organization_id == ctx.org_id))
    s = s.where(Contract.archived_at.isnot(None)) if archived else s.where(Contract.archived_at.is_(None))
    if counterparty_id:
        s = s.where(Contract.counterparty_id == counterparty_id)
    if q:
        s = s.outerjoin(Counterparty, Counterparty.id == Contract.counterparty_id).where(
            or_(Contract.number.ilike(f"%{q}%"), Contract.subject.ilike(f"%{q}%"), Counterparty.name.ilike(f"%{q}%"), Counterparty.inn.ilike(f"%{q}%")))
    today = date.today()
    out = []
    for c in ctx.db.scalars(s.order_by(Contract.date.desc().nulls_last())):
        t = effective_terms(c, today)
        vt = t["terms"]["valid_to"]["value"]
        out.append({**to_dict(c, exclude={"text", "extracted", "analysis"}),
                    "counterparty_name": c.counterparty.name if c.counterparty else None,
                    "counterparty_inn": c.counterparty.inn if c.counterparty else None,
                    "effective_amount": t["terms"]["amount"]["value"], "effective_valid_to": vt,
                    "supplements_count": len(t["applied_supplements"]),
                    "is_expired": bool(vt and vt < today and not c.auto_prolongation) or c.status == "terminated",
                    "analysis_status": (c.analysis or {}).get("status")})
    return out


@router.post("/contracts")
def create_contract(data: ContractIn, ctx: OrgContext = Depends(org_writer)):
    d = clean(data.model_dump())
    _check(d)
    cp_id = _counterparty(ctx, d)
    for k in ("counterparty_inn", "counterparty_name"):
        d.pop(k)
    d["counterparty_id"] = cp_id
    if d.get("file_id"):
        ctx.get(StoredFile, d["file_id"])
    c = contract_store.create_contract(ctx, d)
    ctx.db.commit()
    return {"id": c.id}


@router.get("/contracts/{cid}/monthly")
def monthly_schedule(cid: int, ctx: OrgContext = Depends(org_reader)):
    """Помесячная сверка периодической платы: ожидаемая сумма (с учётом ДС и неполных месяцев), ЭСФ месяца, срок и оплата."""
    from sqlalchemy import func

    from app.models import PaymentAllocation
    from app.services import rent
    from app.services.normalize import money
    from app.core.config import get_settings

    c = ctx.get(Contract, cid)
    start = c.valid_from or c.date
    if not start or not any(effective_terms(c, d)["terms"]["monthly_amount"]["value"] for d in [start, date.today()]):
        return {"months": [], "reason": "В договоре не указаны плата в месяц или дата начала действия"}
    tol = get_settings().amount_tolerance
    today = date.today()
    end = effective_terms(c, today)["terms"]["valid_to"]["value"]
    last = today if c.auto_prolongation or not end or end > today else end
    invs = rent.contract_invoices(ctx.db, c, "in" if c.direction == "purchase" else "out")
    paid = dict(ctx.db.execute(select(PaymentAllocation.invoice_id, func.coalesce(func.sum(PaymentAllocation.amount), 0))
                               .where(PaymentAllocation.invoice_id.in_([i.id for i in invs] or [0]))
                               .group_by(PaymentAllocation.invoice_id)).all())
    months = []
    for y, m in rent.months_between(start, last):
        exp = rent.expected_for_month(c, y, m)
        if exp is None:
            continue
        mi = [i for i in invs if (i.date.year, i.date.month) == (y, m)]
        billed = money(sum(rent.invoice_rent_base(c, i)[0] for i in mi))
        due = rent.due_date(c, y, m)
        total = money(sum(i.total_amount or 0 for i in mi))
        pay = money(sum(paid.get(i.id, 0) for i in mi))
        if not mi:
            status = "no_invoice"
        elif any(abs(billed - o) <= tol for o in exp["options"]):
            status = "ok"
        else:
            status = "mismatch"
        months.append({"period": rent.month_title(y, m), "year": y, "month": m, "expected": exp["options"][-1] if exp["partial"] else exp["monthly"],
                       "expected_options": exp["options"], "partial": exp["partial"], "days": exp["days"], "source": exp["source"],
                       "invoices": [{"id": i.id, "number": i.number, "date": i.date, "total_amount": i.total_amount} for i in mi],
                       "billed": billed, "difference": money(billed - exp["monthly"]) if mi and not exp["partial"] else None,
                       "status": status, "due_date": due, "paid": pay,
                       "overdue": bool(due and today > due and mi and pay < total - tol)})
    return {"months": months, "vat_included": c.vat_included}


@router.post("/contracts/{cid}/prices/scan")
def scan_contract_prices(cid: int, ctx: OrgContext = Depends(org_writer)):
    """Повторный поиск таблиц цен в файле договора. Спецификацию по найденным ценам создаёт бухгалтер."""
    c = ctx.get(Contract, cid)
    found = contract_store.scan_prices(ctx, c)
    ctx.db.commit()
    return {"prices": found}


@router.post("/contracts/{cid}/confirm")
def confirm_contract(cid: int, ctx: OrgContext = Depends(org_writer)):
    """Бухгалтер проверил поля договора-проекта (например, импортированного из Didox) и подтверждает его."""
    c = ctx.get(Contract, cid)
    if c.status != "draft":
        raise HTTPException(400, "Подтвердить можно только договор в статусе «Проект»")
    _check({"amount_type": c.amount_type, "direction": c.direction, "valid_to": c.valid_to, "date": c.date})
    ch = audit.apply_changes(c, {"status": "active"})
    audit.log(ctx, "update", "contract", c.id, contract_label(c), ch, details="Договор подтверждён бухгалтером")
    ctx.db.commit()
    return {"id": c.id, "status": c.status}


@router.put("/contracts/{cid}")
def update_contract(cid: int, data: ContractIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, cid)
    d = clean(data.model_dump())
    _check(d)
    d["counterparty_id"] = _counterparty(ctx, d) or c.counterparty_id
    for k in ("counterparty_inn", "counterparty_name", "extracted"):
        d.pop(k)
    file_changed = d.get("file_id") and d["file_id"] != c.file_id
    ch = audit.apply_changes(c, d)
    if file_changed:
        _load_text(ctx, c)
        contract_store.scan_prices(ctx, c)
    if ch:
        audit.log(ctx, "update", "contract", c.id, contract_label(c), ch)
    ctx.db.commit()
    return {"id": c.id, "changes": ch}


@router.get("/contracts/{cid}")
def get_contract(cid: int, on_date: date | None = None, ctx: OrgContext = Depends(org_reader)):
    c = ctx.get(Contract, cid)
    db = ctx.db
    t = effective_terms(c, on_date or date.today())
    sups = sorted(c.supplements, key=lambda s: (s.effective_from or s.date or date.min))
    invoices = list(db.scalars(select(Invoice).where(Invoice.contract_id == cid).order_by(Invoice.date)))
    return {
        "contract": to_dict(c),
        "counterparty": to_dict(c.counterparty) if c.counterparty else None,
        "clauses": [to_dict(x) for x in c.clauses],
        "effective_terms": t, "field_titles": FIELD_TITLES,
        "supplements": [to_dict(s, exclude={"text"}) for s in sups],
        "term_changes": [to_dict(x) for x in db.scalars(select(ContractTermChange).where(ContractTermChange.contract_id == cid)
                                                        .order_by(ContractTermChange.effective_from, ContractTermChange.id))],
        "specifications": [{**to_dict(s), "items": [to_dict(i) for i in s.items]}
                           for s in db.scalars(select(Specification).where(Specification.contract_id == cid))],
        "redactions": [to_dict(r, exclude={"text"}) for r in db.scalars(select(ContractRedaction).where(ContractRedaction.contract_id == cid)
                                                                        .order_by(ContractRedaction.id))],
        "invoices": [to_dict(i, exclude={"raw"}) for i in invoices],
        "primary_documents": [to_dict(p, exclude={"text"}) for p in db.scalars(select(PrimaryDocument).where(PrimaryDocument.contract_id == cid))],
        "payments": [to_dict(p) for p in db.scalars(select(Payment).where(Payment.contract_id == cid))],
        "used_amount": sum((i.total_amount if c.vat_included else i.amount_without_vat) or 0 for i in invoices
                           if not i.archived_at and i.esf_status not in ("rejected", "cancelled")),
    }


class AnalyzeIn(BaseModel):
    use_ai: bool = False


@router.post("/contracts/{cid}/analyze")
def analyze(cid: int, data: AnalyzeIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, cid)
    res = analyze_contract(c, ctx.org, c.counterparty, book=NormBook(ctx.db))
    if data.use_ai and c.text:
        from app.services.ai import AiService, AiUnavailable

        try:
            ai = AiService(ctx.db, ctx.org_id).extract_document(c.text, "contract")
            for r in ai.get("risks", []):
                res["findings"].append({"severity": r["severity"], "code": "ai_risk", "title": "AI: " + r["title"],
                                        "description": f"{r['description']} Цитата: «{r['quote'][:300]}»", "clause": r["clause"],
                                        "risk": None, "action": r["action"], "legal_refs": [], "source": "ai"})
            res["ai_used"] = True
        except AiUnavailable as e:
            res["ai_error"] = str(e)
    c.analysis = res
    audit.log(ctx, "analyze", "contract", c.id, contract_label(c), None, details=f"Статус анализа: {res['status']}")
    ctx.db.commit()
    return res


class RedactionIn(BaseModel):
    label: str
    file_id: int | None = None
    text: str | None = None


@router.post("/contracts/{cid}/redactions")
def add_redaction(cid: int, data: RedactionIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, cid)
    text = data.text
    if data.file_id:
        text = ctx.get(StoredFile, data.file_id).extracted_text
    if not text:
        raise HTTPException(400, "Текст редакции пуст (файл не распознан?)")
    r = ContractRedaction(organization_id=ctx.org_id, contract_id=c.id, label=data.label, file_id=data.file_id, text=text,
                          created_by=ctx.user.id)
    ctx.db.add(r)
    ctx.db.flush()
    audit.log(ctx, "create", "contract_redaction", r.id, f"{contract_label(c)}: {data.label}")
    ctx.db.commit()
    return {"id": r.id}


@router.get("/contracts/{cid}/compare")
def compare(cid: int, a: int, b: int, ctx: OrgContext = Depends(org_reader)):
    """Сравнение двух редакций договора по пунктам."""
    ctx.get(Contract, cid)
    ra, rb = ctx.get(ContractRedaction, a), ctx.get(ContractRedaction, b)
    if ra.contract_id != cid or rb.contract_id != cid:
        raise HTTPException(400, "Редакции относятся к другому договору")
    return {"a": {"id": ra.id, "label": ra.label}, "b": {"id": rb.id, "label": rb.label}, **diff_texts(ra.text, rb.text)}


class ArchiveIn(BaseModel):
    reason: str


@router.post("/contracts/{cid}/archive")
def archive_contract(cid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, cid)
    return archive(ctx, c, "contract", contract_label(c), data.reason)


@router.post("/contracts/{cid}/restore")
def restore_contract(cid: int, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, cid)
    return restore(ctx, c, "contract", contract_label(c))


# ------------------------------------------------------------------ доп. соглашения


class SupplementIn(BaseModel):
    contract_id: int
    number: str
    date: dt.date | None = None
    effective_from: dt.date | None = None
    new_amount: float | None = None
    new_amount_type: str | None = None
    new_valid_to: dt.date | None = None
    new_subject: str | None = None
    new_payment_terms: str | None = None
    new_payment_days: int | None = None
    new_monthly_amount: float | None = None
    new_currency: str | None = None
    new_requisites: str | None = None
    other_changes: list[dict] | None = None
    status: str = "active"
    file_id: int | None = None
    extracted: dict | None = None


@router.get("/supplements")
def list_supplements(contract_id: int | None = None, ctx: OrgContext = Depends(org_reader)):
    s = select(Supplement).options(selectinload(Supplement.contract).selectinload(Contract.counterparty)).where(
        Supplement.organization_id == ctx.org_id, Supplement.archived_at.is_(None))
    if contract_id:
        s = s.where(Supplement.contract_id == contract_id)
    return [{**to_dict(x, exclude={"text"}), "contract_label": contract_label(x.contract),
             "counterparty_name": x.contract.counterparty.name if x.contract.counterparty else None}
            for x in ctx.db.scalars(s.order_by(Supplement.date.desc().nulls_last()))]


def _apply_supplement(ctx, s: Supplement, c: Contract):
    for old in ctx.db.scalars(select(ContractTermChange).where(ContractTermChange.supplement_id == s.id)):
        ctx.db.delete(old)
    ctx.db.flush()
    ctx.db.refresh(c)
    if s.status == "active" and not s.archived_at:
        record_supplement_changes(ctx.db, c, s)


@router.post("/supplements")
def create_supplement(data: SupplementIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, data.contract_id)
    d = clean(data.model_dump())
    if d.get("new_amount_type") and d["new_amount_type"] not in CONTRACT_AMOUNT_TYPES:
        raise HTTPException(400, "Неизвестный тип суммы")
    if d.get("date") and c.date and d["date"] < c.date:
        raise HTTPException(400, "Дата доп. соглашения раньше даты договора")
    text = ctx.get(StoredFile, d["file_id"]).extracted_text if d.get("file_id") else None
    s = Supplement(organization_id=ctx.org_id, created_by=ctx.user.id, text=text, **d)
    ctx.db.add(s)
    ctx.db.flush()
    _apply_supplement(ctx, s, c)
    audit.log(ctx, "create", "supplement", s.id, f"ДС № {s.number} к {contract_label(c)}",
              audit.snapshot(s, ["number", "date", "effective_from", "new_amount", "new_valid_to", "new_payment_days", "new_subject"]))
    ctx.db.commit()
    return {"id": s.id}


@router.put("/supplements/{sid}")
def update_supplement(sid: int, data: SupplementIn, ctx: OrgContext = Depends(org_writer)):
    s = ctx.get(Supplement, sid)
    c = ctx.get(Contract, s.contract_id)
    d = clean(data.model_dump())
    d.pop("contract_id")
    d.pop("extracted")
    ch = audit.apply_changes(s, d)
    _apply_supplement(ctx, s, c)
    if ch:
        audit.log(ctx, "update", "supplement", s.id, f"ДС № {s.number} к {contract_label(c)}", ch)
    ctx.db.commit()
    return {"id": s.id, "changes": ch}


@router.post("/supplements/{sid}/archive")
def archive_supplement(sid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    s = ctx.get(Supplement, sid)
    res = archive(ctx, s, "supplement", f"ДС № {s.number}", data.reason)
    _apply_supplement(ctx, s, ctx.get(Contract, s.contract_id))
    ctx.db.commit()
    return res


# ------------------------------------------------------------------ спецификации


class SpecItemIn(BaseModel):
    name: str
    unit: str | None = None
    quantity: float | None = None
    price: float | None = None
    amount: float | None = None
    vat_rate: float | None = None


class SpecIn(BaseModel):
    contract_id: int
    number: str
    date: dt.date | None = None
    currency: str = "UZS"
    total_amount: float | None = None
    delivery_date: dt.date | None = None
    prices_include_vat: bool | None = None
    file_id: int | None = None
    items: list[SpecItemIn] = []


def _spec_items(s: Specification, items: list[SpecItemIn]):
    s.items.clear()
    for it in items:
        d = it.model_dump()
        if d["amount"] is None and d["quantity"] is not None and d["price"] is not None:
            d["amount"] = round(d["quantity"] * d["price"], 2)
        s.items.append(SpecificationItem(**d))


def _spec_check(s: Specification) -> list[str]:
    warns = []
    for it in s.items:
        if it.quantity is not None and it.price is not None and it.amount is not None and abs(it.quantity * it.price - it.amount) > 1:
            warns.append(f"«{it.name}»: {it.quantity:g} × {it.price:,.2f} ≠ {it.amount:,.2f}")
    if s.total_amount is not None and s.items:
        tot = sum(i.amount or 0 for i in s.items)
        if abs(tot - s.total_amount) > 1:
            warns.append(f"Итог спецификации {s.total_amount:,.2f} ≠ сумме строк {tot:,.2f}")
    return warns


@router.get("/specifications")
def list_specs(contract_id: int | None = None, ctx: OrgContext = Depends(org_reader)):
    s = select(Specification).options(selectinload(Specification.items)).where(Specification.organization_id == ctx.org_id,
                                                                                Specification.archived_at.is_(None))
    if contract_id:
        s = s.where(Specification.contract_id == contract_id)
    out = []
    for x in ctx.db.scalars(s.order_by(Specification.date.desc().nulls_last())):
        c = ctx.db.get(Contract, x.contract_id)
        out.append({**to_dict(x), "items": [to_dict(i) for i in x.items], "contract_label": contract_label(c), "counterparty_name": c.counterparty.name if c.counterparty else None,
                    "contract_currency": c.currency, "warnings": _spec_check(x) + (
                        [f"Валюта спецификации {x.currency} ≠ валюте договора {c.currency}"] if x.currency != c.currency else [])})
    return out


@router.post("/specifications")
def create_spec(data: SpecIn, ctx: OrgContext = Depends(org_writer)):
    c = ctx.get(Contract, data.contract_id)
    d = clean(data.model_dump(exclude={"items"}))
    s = Specification(organization_id=ctx.org_id, created_by=ctx.user.id, **d)
    _spec_items(s, data.items)
    ctx.db.add(s)
    ctx.db.flush()
    audit.log(ctx, "create", "specification", s.id, f"Спецификация № {s.number} к {contract_label(c)}",
              {"items": [None, len(s.items)], "total_amount": [None, s.total_amount]})
    ctx.db.commit()
    return {"id": s.id, "warnings": _spec_check(s)}


@router.put("/specifications/{sid}")
def update_spec(sid: int, data: SpecIn, ctx: OrgContext = Depends(org_writer)):
    s = ctx.get(Specification, sid)
    d = clean(data.model_dump(exclude={"items", "contract_id"}))
    old_items = [f"{i.name}: {i.quantity}×{i.price}" for i in s.items]
    ch = audit.apply_changes(s, d)
    _spec_items(s, data.items)
    new_items = [f"{i.name}: {i.quantity}×{i.price}" for i in s.items]
    if old_items != new_items:
        ch["items"] = [old_items, new_items]
    if ch:
        audit.log(ctx, "update", "specification", s.id, f"Спецификация № {s.number}", ch)
    ctx.db.commit()
    return {"id": s.id, "warnings": _spec_check(s)}


@router.post("/specifications/{sid}/archive")
def archive_spec(sid: int, data: ArchiveIn, ctx: OrgContext = Depends(org_writer)):
    s = ctx.get(Specification, sid)
    return archive(ctx, s, "specification", f"Спецификация № {s.number}", data.reason)
