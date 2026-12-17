"""Главная панель, поиск, отчёты, импорт, законодательная база и налоговый контроль."""
import re
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.api.common import clean, to_dict
from app.core import audit
from app.core.db import utcnow
from app.core.deps import OrgContext, get_current_user, org_reader, org_writer, require_superadmin
from app.models import (NORM_STATUSES, Contract, Counterparty, ImportBatch, Invoice, LegalNorm, Payment, TaxRate, User,
                        VerificationFinding, VerificationRun)
from app.services import importers, month_close, reports, storage, vat_summary
from app.services.extraction import extract, read_table
from app.services.normalize import to_number
from app.services.terms import effective_terms

router = APIRouter(tags=["control"])


@router.get("/meta")
def meta(user: User = Depends(get_current_user)):
    """Справочники для интерфейса (единый источник названий типов и статусов)."""
    from app.models import documents as d
    from app.models.core import ROLE_TITLES

    return {k.lower(): getattr(d, k) for k in ("CONTRACT_AMOUNT_TYPES", "SUBJECT_TYPES", "REQUIRED_DOC_TYPES", "PRIMARY_DOC_TYPES",
                                                "ESF_STATUSES", "INVOICE_SOURCES", "VERIFICATION_STATUSES", "DECISIONS", "NORM_STATUSES")} | {
        "roles": ROLE_TITLES, "import_kinds": IMPORT_KINDS, "reports": reports.REPORTS}


@router.get("/dashboard")
def dashboard(ctx: OrgContext = Depends(org_reader)):
    db, oid, today = ctx.db, ctx.org_id, date.today()
    cps = db.scalar(select(func.count(Counterparty.id)).where(Counterparty.organization_id == oid, Counterparty.archived_at.is_(None)))
    active = expired = 0
    for c in db.scalars(select(Contract).options(selectinload(Contract.supplements))
                        .where(Contract.organization_id == oid, Contract.archived_at.is_(None))):
        vt = effective_terms(c, today)["terms"]["valid_to"]["value"]
        if (vt and vt < today and not c.auto_prolongation) or c.status == "terminated":
            expired += 1
        else:
            active += 1
    base = select(func.count(Invoice.id)).where(Invoice.organization_id == oid, Invoice.archived_at.is_(None), Invoice.direction == "in")
    by_status = dict(db.execute(select(Invoice.verification_status, func.count(Invoice.id)).where(
        Invoice.organization_id == oid, Invoice.archived_at.is_(None), Invoice.direction == "in").group_by(Invoice.verification_status)).all())
    total_in = db.scalar(base)
    latest_runs = select(func.max(VerificationRun.id)).where(VerificationRun.organization_id == oid).group_by(VerificationRun.invoice_id)
    tax_risks = db.scalar(select(func.count(VerificationFinding.id)).where(
        VerificationFinding.run_id.in_(latest_runs), VerificationFinding.stage == 7,
        VerificationFinding.severity.in_(["red", "orange"]), VerificationFinding.resolution_status == "open"))
    awaiting_decision = db.scalar(base.where(Invoice.decision_status.is_(None), Invoice.verification_status != "pending"))
    recent = [{"id": i.id, "number": i.number, "date": i.date, "seller_name": i.seller_name, "total_amount": i.total_amount,
               "verification_status": i.verification_status}
              for i in db.scalars(select(Invoice).where(Invoice.organization_id == oid, Invoice.archived_at.is_(None),
                                                        Invoice.direction == "in", Invoice.verification_status.in_(["red", "orange"]))
                                  .order_by(Invoice.date.desc()).limit(10))]
    return {
        "counterparties": cps, "contracts_active": active, "contracts_expired": expired,
        "invoices_in": total_in, "invoices_checked": total_in - by_status.get("pending", 0),
        "invoices_without_contract": db.scalar(base.where(Invoice.contract_id.is_(None))),
        "invoices_with_discrepancies": sum(by_status.get(s, 0) for s in ("yellow", "orange", "red")),
        "invoices_pending": by_status.get("pending", 0), "awaiting_decision": awaiting_decision,
        "tax_risks": tax_risks, "by_status": by_status, "recent_problems": recent,
    }


@router.get("/month-close")
def month_close_view(month: str | None = None, ctx: OrgContext = Depends(org_reader)):
    """Чек-лист закрытия месяца (YYYY-MM; по умолчанию — прошлый месяц)."""
    if month is None:
        t = date.today().replace(day=1)
        month = f"{t.year - (t.month == 1)}-{(t.month - 2) % 12 + 1:02d}"
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(400, "Месяц в формате ГГГГ-ММ")
    return month_close.build(ctx, month)


@router.get("/search")
def search(q: str, ctx: OrgContext = Depends(org_reader)):
    """Поиск по ИНН, наименованию, номеру договора, номеру ЭСФ и сумме."""
    q = q.strip()
    if len(q) < 2:
        return {"counterparties": [], "contracts": [], "invoices": [], "payments": []}
    db, oid = ctx.db, ctx.org_id
    amount = to_number(q) if any(ch.isdigit() for ch in q) else None
    cps = db.scalars(select(Counterparty).where(Counterparty.organization_id == oid,
                                                or_(Counterparty.name.ilike(f"%{q}%"), Counterparty.inn.ilike(f"%{q}%"))).limit(20))
    contracts = db.scalars(select(Contract).options(selectinload(Contract.counterparty)).where(
        Contract.organization_id == oid, or_(Contract.number.ilike(f"%{q}%"), Contract.subject.ilike(f"%{q}%"),
                                             *( [func.abs(Contract.amount - amount) <= 1] if amount else []))).limit(20))
    inv_conds = [Invoice.number.ilike(f"%{q}%"), Invoice.seller_inn.ilike(f"%{q}%"), Invoice.seller_name.ilike(f"%{q}%"),
                 Invoice.contract_number.ilike(f"%{q}%")]
    if amount:
        inv_conds.append(func.abs(Invoice.total_amount - amount) <= 1)
    invoices = db.scalars(select(Invoice).where(Invoice.organization_id == oid, or_(*inv_conds)).order_by(Invoice.date.desc()).limit(30))
    pay_conds = [Payment.number.ilike(f"%{q}%"), Payment.purpose.ilike(f"%{q}%"), Payment.counterparty_inn.ilike(f"%{q}%")]
    if amount:
        pay_conds.append(func.abs(Payment.amount - amount) <= 1)
    payments = db.scalars(select(Payment).where(Payment.organization_id == oid, or_(*pay_conds)).order_by(Payment.date.desc()).limit(20))
    return {
        "counterparties": [{"id": c.id, "name": c.name, "inn": c.inn, "archived": bool(c.archived_at)} for c in cps],
        "contracts": [{"id": c.id, "number": c.number, "date": c.date, "counterparty": c.counterparty.name if c.counterparty else None,
                       "amount": c.amount} for c in contracts],
        "invoices": [{"id": i.id, "number": i.number, "date": i.date, "seller_name": i.seller_name, "total_amount": i.total_amount,
                      "verification_status": i.verification_status} for i in invoices],
        "payments": [{"id": p.id, "number": p.number, "date": p.date, "amount": p.amount, "purpose": p.purpose} for p in payments],
    }


# ------------------------------------------------------------------ отчёты


@router.get("/reports")
def report_list(ctx: OrgContext = Depends(org_reader)):
    return [{"key": k, "title": v, "period": k in reports.PERIOD_REPORTS} for k, v in reports.REPORTS.items()]


def _period(date_from: date | None, date_to: date | None):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "Начало периода позже окончания")
    return date_from, date_to


@router.get("/reports/{key}")
def report(key: str, format: str = "json", date_from: date | None = None, date_to: date | None = None,
           ctx: OrgContext = Depends(org_reader)):
    if key not in reports.REPORTS:
        raise HTTPException(404, "Неизвестный отчёт")
    _period(date_from, date_to)
    rep = reports.build(ctx, key, date_from=date_from, date_to=date_to)
    fname = key + (f"_{date_from or ''}_{date_to or ''}" if key in reports.PERIOD_REPORTS and (date_from or date_to) else "")
    if format == "xlsx":
        return Response(reports.to_xlsx(rep, ctx.org.name),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'})
    if format == "pdf":
        return Response(reports.to_pdf(rep, ctx.org.name), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.pdf"'})
    return rep


# ------------------------------------------------------------------ импорт

IMPORT_KINDS = {
    "didox_registry": "Реестр ЭСФ из Didox (Excel/CSV)",
    "esf_json": "ЭСФ, акты, ТТН: JSON или архив документов Didox (ZIP)",
    "bank_statement": "Банковская выписка (Excel/CSV)",
    "counterparties": "Справочник контрагентов из 1С (Excel/CSV)",
    "contracts": "Справочник договоров из 1С (Excel/CSV)",
    "osv": "ОСВ по счёту 6010 из 1С (Excel)",
}


@router.get("/imports")
def import_list(ctx: OrgContext = Depends(org_reader)):
    users = {u.id: u.full_name for u in ctx.db.scalars(select(User))}
    return {"kinds": [{"key": k, "title": v} for k, v in IMPORT_KINDS.items()],
            "batches": [{**to_dict(b), "user": users.get(b.created_by)} for b in ctx.db.scalars(
                select(ImportBatch).where(ImportBatch.organization_id == ctx.org_id).order_by(ImportBatch.id.desc()).limit(100))]}


@router.post("/imports/{kind}")
async def run_import(kind: str, file: UploadFile = File(...), period: str | None = Form(None), ctx: OrgContext = Depends(org_writer)):
    if kind not in IMPORT_KINDS:
        raise HTTPException(404, "Неизвестный тип импорта")
    try:
        f, data = await storage.save_upload(ctx, file)
    except storage.DuplicateFile as e:
        raise HTTPException(409, f"Этот файл уже загружался {e.existing.uploaded_at:%d.%m.%Y %H:%M}")
    try:
        if kind == "esf_json":
            if (f.original_name or "").lower().endswith(".zip"):
                docs = importers.json_docs_from_zip(data)
                f.extraction_method = "zip"
                out = importers.import_esf_json(ctx, docs, f.id)
            else:
                res = extract(data, f.original_name)
                if res.method != "json":
                    raise ValueError("Ожидается файл .json или .zip с файлами .json")
                f.extracted_text, f.extraction_method = res.text, "json"
                out = importers.import_esf_json(ctx, res.data, f.id)
        else:
            rows = read_table(data, f.original_name)
            if kind == "didox_registry":
                out = importers.import_didox_registry(ctx, rows, f.id)
            elif kind == "bank_statement":
                out = importers.import_bank_statement(ctx, rows, f.id)
            elif kind == "counterparties":
                out = importers.import_counterparties(ctx, rows, f.id)
            elif kind == "contracts":
                out = importers.import_contracts(ctx, rows, f.id)
            else:
                if not period or len(period) != 7:
                    raise ValueError("Укажите период ОСВ в формате ГГГГ-ММ")
                out = importers.import_osv(ctx, rows, f.id, period)
    except ValueError as e:
        ctx.db.rollback()
        raise HTTPException(400, str(e))
    ctx.db.commit()
    return out


# ------------------------------------------------------------------ законодательная база


class NormIn(BaseModel):
    code: str
    act_name: str
    article: str | None = None
    part: str | None = None
    title: str
    summary: str | None = None
    source_url: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    verification_status: str = "needs_verification"
    verification_note: str | None = None


class SysCtx:
    def __init__(self, db, user):
        self.db, self.user, self.ip = db, user, None


@router.get("/norms")
def list_norms(user: User = Depends(get_current_user), ctx: OrgContext = Depends(org_reader)):
    users = {u.id: u.full_name for u in ctx.db.scalars(select(User))}
    return {"statuses": NORM_STATUSES,
            "norms": [{**to_dict(n), "verified_by_name": users.get(n.verified_by)} for n in ctx.db.scalars(select(LegalNorm).order_by(LegalNorm.code))],
            "rates": [to_dict(r) for r in ctx.db.scalars(select(TaxRate).order_by(TaxRate.key, TaxRate.effective_from))]}


@router.post("/norms")
def upsert_norm(data: NormIn, user: User = Depends(require_superadmin), ctx: OrgContext = Depends(org_reader)):
    """Создание/обновление нормы. Статус «verified» фиксирует, кто и когда проверил норму по официальному тексту."""
    if data.verification_status not in NORM_STATUSES:
        raise HTTPException(400, "Неизвестный статус проверки")
    n = ctx.db.scalar(select(LegalNorm).where(LegalNorm.code == data.code))
    d = clean(data.model_dump())
    if n:
        ch = audit.apply_changes(n, d)
    else:
        n = LegalNorm(**d)
        ctx.db.add(n)
        ctx.db.flush()
        ch = audit.snapshot(n, list(d))
    if data.verification_status == "verified" and ("verification_status" in ch or not n.verified_at):
        n.verified_by, n.verified_at = user.id, utcnow()
    audit.log(SysCtx(ctx.db, user), "update", "legal_norm", n.id, n.code, ch, org_id=None)
    ctx.db.commit()
    return to_dict(n)


class RateIn(BaseModel):
    key: str
    title: str
    value: float
    effective_from: date
    effective_to: date | None = None
    norm_id: int | None = None
    verification_status: str = "needs_verification"
    note: str | None = None


@router.post("/tax-rates")
def upsert_rate(data: RateIn, user: User = Depends(require_superadmin), ctx: OrgContext = Depends(org_reader)):
    r = ctx.db.scalar(select(TaxRate).where(TaxRate.key == data.key, TaxRate.effective_from == data.effective_from))
    d = clean(data.model_dump())
    if r:
        ch = audit.apply_changes(r, d)
    else:
        r = TaxRate(**d)
        ctx.db.add(r)
        ctx.db.flush()
        ch = audit.snapshot(r, list(d))
    audit.log(SysCtx(ctx.db, user), "update", "tax_rate", r.id, r.key, ch, org_id=None)
    ctx.db.commit()
    return to_dict(r)


@router.post("/norms/import")
async def import_norms(file: UploadFile = File(...), user: User = Depends(require_superadmin), ctx: OrgContext = Depends(org_reader)):
    """Обновление законодательной базы из JSON: {"norms": [...], "rates": [...]} (поля как в API)."""
    import json

    try:
        payload = json.loads((await file.read()).decode("utf-8-sig"))
    except ValueError:
        raise HTTPException(400, "Ожидается JSON-файл")
    n_cnt = r_cnt = 0
    for n in payload.get("norms", []):
        upsert_norm(NormIn(**n), user, ctx)
        n_cnt += 1
    for r in payload.get("rates", []):
        if r.get("norm_code"):
            norm = ctx.db.scalar(select(LegalNorm).where(LegalNorm.code == r.pop("norm_code")))
            r["norm_id"] = norm.id if norm else None
        upsert_rate(RateIn(**r), user, ctx)
        r_cnt += 1
    return {"norms": n_cnt, "rates": r_cnt}


@router.get("/tax/overview")
def tax_overview(date_from: date | None = None, date_to: date | None = None, ctx: OrgContext = Depends(org_reader)):
    """Налоговый контроль за период (по дате ЭСФ): НДС к зачёту, что мешает зачёту, замечания 7-го этапа."""
    _period(date_from, date_to)
    s = vat_summary.build(ctx, date_from, date_to)
    invs = {i.id: i for i in ctx.db.scalars(vat_summary.period_invoices(ctx, date_from, date_to, direction=None))}
    runs = vat_summary.latest_runs(ctx, list(invs))
    findings = []
    for r in runs.values():
        inv = invs[r.invoice_id]
        for f in r.findings:
            if f.stage == 7:
                findings.append({**to_dict(f), "invoice_id": inv.id, "invoice_number": inv.number, "invoice_date": inv.date,
                                 "seller_name": inv.seller_name, "needs_recheck": bool(inv.needs_recheck)})
    order = {"red": 0, "orange": 1, "yellow": 2, "info": 3}
    findings.sort(key=lambda f: order.get(f["severity"], 9))
    t = s["totals"]
    return {**s, "vat_credit_allowed": t["allowed"], "vat_not_confirmed": t["blocked"], "vat_not_checked": t["not_checked"],
            "findings": findings}


# что в заключении говорит о самой операции (стоит ли её подтверждать подписью), а что — только о налоговых последствиях
# или о нашей оплате: упрощённый НДС, неподписанность самой ЭСФ, сроки оплаты подписание не блокируют
SIGN_STAGES = (1, 2, 3, 4)
SIGN_EXTRA = {"supplier_not_vat_payer", "tax_no_primary"}
SIGN_READINESS = {
    "check_first": "Сначала проверить: заключения нет или документы изменились после проверки",
    "critical": "Критические расхождения: решите, отклонить ЭСФ или запросить исправленную",
    "issues": "Перед подписанием разобраться с замечаниями",
    "ready": "Расхождений, мешающих подписанию, проверка не нашла",
}


@router.get("/verification/awaiting-signature")
def awaiting_signature(ctx: OrgContext = Depends(org_reader)):
    """Входящие ЭСФ, ожидающие подписи покупателя в Didox, и готовность к подписанию по заключению.
    Система ничего не подписывает и не отклоняет — она показывает, что проверено и что мешает."""
    invs = list(ctx.db.scalars(select(Invoice).options(selectinload(Invoice.counterparty), selectinload(Invoice.contract)).where(
        Invoice.organization_id == ctx.org_id, Invoice.archived_at.is_(None), Invoice.direction == "in",
        Invoice.esf_status == "unsigned")))
    runs = vat_summary.latest_runs(ctx, [i.id for i in invs])
    today = date.today()
    rows = []
    for i in invs:
        run = runs.get(i.id)
        issues, notes = [], []
        for f in (run.findings if run else []):
            if f.stage in SIGN_STAGES or f.code in SIGN_EXTRA:
                item = {"severity": f.severity, "title": f.title, "action": f.action}
                if f.severity in ("red", "orange"):
                    issues.append(item)
                elif f.severity == "yellow":
                    notes.append(item)
        if not run or i.verification_status == "pending" or i.needs_recheck:
            readiness = "check_first"
        elif any(x["severity"] == "red" for x in issues):
            readiness = "critical"
        elif issues:
            readiness = "issues"
        else:
            readiness = "ready"
        issues.sort(key=lambda x: x["severity"] != "red")
        rows.append({"id": i.id, "number": i.number, "date": i.date, "seller_name": i.counterparty.name if i.counterparty else i.seller_name,
                     "seller_inn": i.seller_inn, "total_amount": i.total_amount, "vat_amount": i.vat_amount,
                     "days_waiting": (today - i.date).days if i.date else None,
                     "contract_label": (f"№ {i.contract.number}" + (f" от {i.contract.date:%d.%m.%Y}" if i.contract.date else "")) if i.contract else None,
                     "verification_status": i.verification_status, "needs_recheck": i.needs_recheck, "recheck_reason": i.recheck_reason,
                     "readiness": readiness, "readiness_text": SIGN_READINESS[readiness], "issues": issues, "notes": notes})
    order = {"check_first": 0, "critical": 1, "issues": 2, "ready": 3}
    rows.sort(key=lambda r: (order[r["readiness"]], -(r["days_waiting"] or 0)))
    return {"rows": rows, "vat_total": round(sum(r["vat_amount"] or 0 for r in rows), 2),
            "counts": {k: sum(1 for r in rows if r["readiness"] == k) for k in order}}


@router.get("/verification/queue")
def queue(ctx: OrgContext = Depends(org_reader)):
    """Очередь: ЭСФ без проверки и ЭСФ, ожидающие решения."""
    q = select(Invoice).options(selectinload(Invoice.counterparty)).where(
        Invoice.organization_id == ctx.org_id, Invoice.archived_at.is_(None), Invoice.direction == "in", Invoice.decision_status.is_(None))
    order = {"red": 0, "orange": 1, "yellow": 2, "green": 3, "pending": 4}
    rows = [{"id": i.id, "number": i.number, "date": i.date, "seller_name": i.counterparty.name if i.counterparty else i.seller_name,
             "seller_inn": i.seller_inn, "total_amount": i.total_amount, "verification_status": i.verification_status,
             "needs_recheck": i.needs_recheck, "recheck_reason": i.recheck_reason}
            for i in ctx.db.scalars(q)]
    rows.sort(key=lambda r: (order.get(r["verification_status"], 9), str(r["date"])))
    return rows
