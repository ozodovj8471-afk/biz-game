"""Сводка входящего НДС за период (для закрытия месяца).

Отбор — по дате ЭСФ. Цифры берутся из последней проверки каждой ЭСФ, сами ничего не пересчитывают и не решают:
«может быть принят к зачёту» — это вывод проверки при условии использования в облагаемой деятельности,
окончательное решение за бухгалтером.
"""
from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.models import Invoice, VerificationRun
from app.services.normalize import money

NOT_CHECKED = "ЭСФ не проверена"
NO_CREDIT_REGIME = "организация не применяет зачёт НДС"
CANCELLED = "ЭСФ отклонена/отозвана"
OTHER = "причина не указана в проверке — откройте заключение"


def period_invoices(ctx, date_from: date | None, date_to: date | None, direction: str | None = "in"):
    q = (select(Invoice).options(selectinload(Invoice.counterparty))
         .where(Invoice.organization_id == ctx.org_id, Invoice.archived_at.is_(None)))
    if direction:
        q = q.where(Invoice.direction == direction)
    if date_from:
        q = q.where(Invoice.date >= date_from)
    if date_to:
        q = q.where(Invoice.date <= date_to)
    return q


def latest_runs(ctx, invoice_ids) -> dict:
    if not invoice_ids:
        return {}
    ids = select(func.max(VerificationRun.id)).where(VerificationRun.organization_id == ctx.org_id,
                                                     VerificationRun.invoice_id.in_(invoice_ids)).group_by(VerificationRun.invoice_id)
    return {r.invoice_id: r for r in ctx.db.scalars(select(VerificationRun).where(VerificationRun.id.in_(ids)))}


def classify(inv, run, org) -> tuple[str, list[str]]:
    """('allowed'|'blocked'|'not_checked'|'no_vat', причины)."""
    vat = inv.vat_amount or 0
    if inv.esf_status in ("rejected", "cancelled"):
        return "blocked", [CANCELLED]
    if run is None or inv.verification_status == "pending":
        return ("no_vat", []) if vat <= 0 else ("not_checked", [NOT_CHECKED])
    tax = (run.context or {}).get("tax", {})
    if tax.get("vat_credit_allowed"):
        return "allowed", []
    if vat <= 0:
        return "no_vat", []
    if not (org.vat_payer and org.tax_regime == "general"):
        return "blocked", [NO_CREDIT_REGIME]
    return "blocked", list(tax.get("blockers") or []) or [OTHER]


def _month(d: date | None) -> str:
    return f"{d:%Y-%m}" if d else "без даты"


def build(ctx, date_from: date | None = None, date_to: date | None = None) -> dict:
    invs = list(ctx.db.scalars(period_invoices(ctx, date_from, date_to).order_by(Invoice.date)))
    runs = latest_runs(ctx, [i.id for i in invs])
    zero = lambda: {"count": 0, "total": 0.0, "vat": 0.0, "allowed": 0.0, "blocked": 0.0, "not_checked": 0.0,  # noqa: E731
                    "recheck": 0, "reasons": defaultdict(lambda: {"count": 0, "vat": 0.0})}
    months: dict = defaultdict(zero)
    tot = zero()
    blocked_list = []
    for inv in invs:
        kind, reasons = classify(inv, runs.get(inv.id), ctx.org)
        vat = inv.vat_amount or 0
        for agg in (months[_month(inv.date)], tot):
            agg["count"] += 1
            agg["total"] += inv.total_amount or 0
            agg["vat"] += vat
            agg["recheck"] += 1 if inv.needs_recheck else 0
            if kind in ("allowed", "blocked", "not_checked"):
                agg[kind] += vat
            for r in reasons:  # одна ЭСФ может иметь несколько причин — НДС учитывается в каждой
                agg["reasons"][r]["count"] += 1
                agg["reasons"][r]["vat"] += vat
        if kind in ("blocked", "not_checked"):
            blocked_list.append({"invoice_id": inv.id, "number": inv.number, "date": inv.date,
                                 "seller_name": inv.counterparty.name if inv.counterparty else inv.seller_name,
                                 "seller_inn": inv.seller_inn, "vat": money(vat), "reasons": reasons,
                                 "needs_recheck": bool(inv.needs_recheck)})

    def out(agg):
        reasons = sorted(({"reason": k, "count": v["count"], "vat": money(v["vat"])} for k, v in agg["reasons"].items()),
                         key=lambda r: -r["vat"])
        return {"count": agg["count"], "total": money(agg["total"]), "vat": money(agg["vat"]), "allowed": money(agg["allowed"]),
                "blocked": money(agg["blocked"]), "not_checked": money(agg["not_checked"]), "recheck": agg["recheck"],
                "reasons": reasons}

    blocked_list.sort(key=lambda r: -r["vat"])
    return {"date_from": date_from, "date_to": date_to, "totals": out(tot),
            "months": [{"month": m, **out(a)} for m, a in sorted(months.items())], "invoices": blocked_list,
            "regime": ctx.org.tax_regime, "vat_payer": ctx.org.vat_payer}


def period_label(date_from: date | None, date_to: date | None) -> str:
    if date_from and date_to:
        return f" за период {date_from:%d.%m.%Y} — {date_to:%d.%m.%Y}"
    if date_from:
        return f" с {date_from:%d.%m.%Y}"
    if date_to:
        return f" по {date_to:%d.%m.%Y}"
    return ""
