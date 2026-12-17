"""Платежи: разнесение по ЭСФ (частичная оплата, одна платёжка → несколько ЭСФ), авансы, задолженность."""
from sqlalchemy import func, select

from app.core import audit
from app.models import Contract, Invoice, Payment, PaymentAllocation
from app.services.normalize import money
from app.services.parsing import mentions

PAYMENT_DIR = {"in": "outgoing", "out": "incoming"}  # входящая ЭСФ оплачивается исходящим платежом


def allocated_for_payment(db, payment_id: int) -> float:
    return money(db.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount), 0))
                           .where(PaymentAllocation.payment_id == payment_id)))


def allocated_for_invoice(db, invoice_id: int, confirmed_only: bool = False) -> float:
    q = (select(func.coalesce(func.sum(PaymentAllocation.amount), 0)).join(Payment, Payment.id == PaymentAllocation.payment_id)
         .where(PaymentAllocation.invoice_id == invoice_id, Payment.archived_at.is_(None)))
    if confirmed_only:
        q = q.where(PaymentAllocation.confirmed.is_(True))
    return money(db.scalar(q))


def _live_invoices(ctx, counterparty_id: int, direction: str):
    return list(ctx.db.scalars(select(Invoice).where(
        Invoice.organization_id == ctx.org_id, Invoice.counterparty_id == counterparty_id, Invoice.direction == direction,
        Invoice.archived_at.is_(None), Invoice.esf_status.notin_(["rejected", "cancelled"])).order_by(Invoice.date, Invoice.id)))


def _live_payments(ctx, counterparty_id: int, direction: str):
    return list(ctx.db.scalars(select(Payment).where(
        Payment.organization_id == ctx.org_id, Payment.counterparty_id == counterparty_id, Payment.direction == direction,
        Payment.archived_at.is_(None)).order_by(Payment.date, Payment.id)))


def auto_allocate(ctx, counterparty_id: int, invoice_direction: str = "in") -> list[PaymentAllocation]:
    """Предлагает разнесение нераспределённых платежей по неоплаченным ЭСФ контрагента.

    Порядок: 1) платёж, в назначении которого указан номер ЭСФ; 2) платёж по тому же договору (по связи
    или номеру договора в назначении) — по ЭСФ договора в порядке дат; 3) остальные — FIFO.
    Создаваемые разнесения имеют method="auto", confirmed=False и требуют подтверждения бухгалтером.
    """
    invoices = _live_invoices(ctx, counterparty_id, invoice_direction)
    payments = _live_payments(ctx, counterparty_id, PAYMENT_DIR[invoice_direction])
    inv_left = {i.id: money((i.total_amount or 0) - allocated_for_invoice(ctx.db, i.id)) for i in invoices}
    pay_left = {p.id: money(p.amount - allocated_for_payment(ctx.db, p.id)) for p in payments}
    existing = {(a.payment_id, a.invoice_id): a for a in ctx.db.scalars(
        select(PaymentAllocation).where(PaymentAllocation.payment_id.in_([p.id for p in payments] or [0])))}
    contracts = {c.id: c for c in ctx.db.scalars(select(Contract).where(Contract.id.in_(
        {i.contract_id for i in invoices if i.contract_id} | {p.contract_id for p in payments if p.contract_id} or {0})))}
    created: list[PaymentAllocation] = []

    def alloc(p: Payment, inv: Invoice, why: str):
        amt = money(min(pay_left[p.id], inv_left[inv.id]))
        if amt <= 0.009:
            return
        a = existing.get((p.id, inv.id))
        if a:
            a.amount = money(a.amount + amt)
        else:
            a = PaymentAllocation(payment_id=p.id, invoice_id=inv.id, amount=amt, method="auto", confirmed=False,
                                  created_by=ctx.user.id)
            ctx.db.add(a)
            existing[(p.id, inv.id)] = a
        pay_left[p.id] = money(pay_left[p.id] - amt)
        inv_left[inv.id] = money(inv_left[inv.id] - amt)
        created.append(a)
        audit.log(ctx, "allocate", "payment", p.id, f"Платёж № {p.number or p.id}",
                  {"invoice_id": [None, inv.id], "amount": [None, amt]}, details=f"Автоподбор: {why}")

    def contract_of_payment(p: Payment):
        if p.contract_id:
            return p.contract_id
        for c in contracts.values():
            if mentions(p.purpose, c.number):
                return c.id
        return None

    # 1. Номер ЭСФ в назначении
    for p in payments:
        for inv in invoices:
            if pay_left[p.id] > 0 and inv_left[inv.id] > 0 and mentions(p.purpose, inv.number):
                alloc(p, inv, f"в назначении платежа указан номер ЭСФ {inv.number}")
    # 2. По договору
    for p in payments:
        cid = contract_of_payment(p)
        if not cid:
            continue
        for inv in invoices:
            if pay_left[p.id] > 0 and inv_left[inv.id] > 0 and inv.contract_id == cid:
                alloc(p, inv, "платёж и ЭСФ относятся к одному договору")
    # 3. FIFO — только платежи без указания другого договора
    for p in payments:
        if contract_of_payment(p):
            continue
        for inv in invoices:
            if pay_left[p.id] > 0 and inv_left[inv.id] > 0:
                alloc(p, inv, "очерёдность по датам (FIFO)")
    ctx.db.flush()
    return created


def counterparty_balance(ctx, counterparty_id: int) -> dict:
    """Сальдо расчётов с контрагентом по данным системы (входящие ЭСФ vs исходящие платежи и наоборот)."""
    res = {}
    for inv_dir, label in (("in", "supplier"), ("out", "customer")):
        invoices = _live_invoices(ctx, counterparty_id, inv_dir)
        payments = _live_payments(ctx, counterparty_id, PAYMENT_DIR[inv_dir])
        inv_total = money(sum(i.total_amount or 0 for i in invoices))
        pay_total = money(sum(p.amount for p in payments))
        unallocated = money(sum(max(0, p.amount - allocated_for_payment(ctx.db, p.id)) for p in payments))
        res[label] = {"invoices_total": inv_total, "payments_total": pay_total,
                      "debt": money(max(0, inv_total - pay_total)), "overpayment": money(max(0, pay_total - inv_total)),
                      "unallocated_payments": unallocated, "invoices_count": len(invoices), "payments_count": len(payments)}
    return res
