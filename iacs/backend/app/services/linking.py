"""Поиск и связывание документов хозяйственной операции.

Связи, установленные автоматически, помечаются method="auto" и могут быть изменены пользователем.
"""
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.core import audit
from app.models import (Contract, Counterparty, Invoice, InvoicePrimaryLink, PrimaryDocument, Specification)
from app.services.normalize import norm_docnum, norm_inn
from app.services.terms import effective_terms, is_valid_on


def find_counterparty(ctx, inn: str | None) -> Counterparty | None:
    inn = norm_inn(inn)
    if not inn:
        return None
    cp = ctx.db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.org_id, Counterparty.inn == inn))
    if cp is None and len(inn) == 14:
        cp = ctx.db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.org_id, Counterparty.pinfl == inn))
    return cp


def remember_pinfl(ctx, cp: Counterparty | None, tin: str | None, why: str) -> None:
    """Документ найден по ID в роуминге, но в нём указан 14-значный ПИНФЛ, а у контрагента — 9-значный ИНН:
    это одно лицо (ИП/физлицо). ПИНФЛ сохраняется в карточке (с записью в журнале), чтобы следующие документы находили её."""
    tin = norm_inn(tin)
    if not cp or not tin or len(tin) != 14 or tin == cp.inn or cp.pinfl or len(cp.inn or "") != 9:
        return
    if find_counterparty(ctx, tin):
        return  # ПИНФЛ уже принадлежит другой карточке — не объединяем автоматически
    audit.log(ctx, "update", "counterparty", cp.id, cp.name, {"pinfl": [None, tin]}, details=why)
    cp.pinfl = tin


PLACEHOLDER = "Контрагент ИНН "


def get_or_create_counterparty(ctx, inn: str | None, name: str | None, **extra) -> tuple[Counterparty | None, bool]:
    """Определяет контрагента по ИНН; при отсутствии — создаёт карточку со статусом «new». Без ИНН — None."""
    cp = find_counterparty(ctx, inn)
    if cp:
        if name and cp.name.startswith(PLACEHOLDER) and not name.startswith(PLACEHOLDER):
            # карточка создана без наименования — подставляем найденное; настоящее наименование не перезаписывается
            audit.log(ctx, "update", "counterparty", cp.id, name[:500], {"name": [cp.name, name[:500]]},
                      details="Наименование определено по загруженному документу")
            cp.name = name[:500]
        return cp, False
    inn = norm_inn(inn)
    if not inn:
        return None, False
    cp = Counterparty(organization_id=ctx.org_id, inn=inn, name=(name or f"{PLACEHOLDER}{inn}")[:500],
                      status="new", created_by=ctx.user.id,
                      **{k: v for k, v in extra.items() if v not in (None, "") and hasattr(Counterparty, k)})
    ctx.db.add(cp)
    ctx.db.flush()
    audit.log(ctx, "create", "counterparty", cp.id, cp.name, audit.snapshot(cp, ["inn", "name", "status"]),
              details="Создан автоматически при загрузке документа")
    return cp, True


def contracts_query(ctx):
    return (select(Contract).where(Contract.organization_id == ctx.org_id, Contract.archived_at.is_(None))
            .options(selectinload(Contract.supplements), selectinload(Contract.clauses)))


def find_contract_for_invoice(ctx, inv: Invoice) -> dict:
    """Возвращает {"contract", "method", "candidates", "reason"}."""
    if inv.contract_id and inv.contract_link_method == "manual":
        c = ctx.db.scalar(contracts_query(ctx).where(Contract.id == inv.contract_id))
        return {"contract": c, "method": "manual", "candidates": [], "reason": "договор выбран пользователем"}
    direction = "purchase" if inv.direction == "in" else "sale"
    cands = list(ctx.db.scalars(contracts_query(ctx).where(Contract.counterparty_id == inv.counterparty_id))) \
        if inv.counterparty_id else []
    if inv.contract_number:
        key = norm_docnum(inv.contract_number)
        by_num = [c for c in cands if norm_docnum(c.number) == key]
        if not by_num:
            # номер договора есть в ЭСФ, но у контрагента такого нет — ищем по всей организации (возможна ошибка в ИНН)
            by_num_all = [c for c in ctx.db.scalars(contracts_query(ctx)) if norm_docnum(c.number) == key]
            if by_num_all:
                return {"contract": None, "method": None, "candidates": by_num_all,
                        "reason": f"договор № {inv.contract_number} найден, но у другого контрагента"}
        if len(by_num) > 1 and inv.contract_date:
            by_num = [c for c in by_num if c.date == inv.contract_date] or by_num
        if len(by_num) == 1:
            c = by_num[0]
            reason = f"найден по номеру договора из ЭСФ (№ {inv.contract_number})"
            if inv.contract_date and c.date and c.date != inv.contract_date:
                reason += f"; дата в ЭСФ {inv.contract_date:%d.%m.%Y} ≠ дата договора {c.date:%d.%m.%Y}"
            return {"contract": c, "method": "auto", "candidates": [], "reason": reason, "date_mismatch":
                    bool(inv.contract_date and c.date and c.date != inv.contract_date)}
        if len(by_num) > 1:
            return {"contract": None, "method": None, "candidates": by_num, "reason": "несколько договоров с таким номером"}
    same_dir = [c for c in cands if c.direction == direction]
    active = [c for c in same_dir if inv.date and is_valid_on(effective_terms(c, inv.date), c, inv.date)[0]]
    if len(active) == 1:
        return {"contract": active[0], "method": "auto", "candidates": [],
                "reason": "номер договора в ЭСФ " + ("не указан" if not inv.contract_number else
                                                    f"(№ {inv.contract_number}) не найден") +
                          "; выбран единственный действующий договор с контрагентом", "weak": True}
    if len(active) > 1:
        return {"contract": None, "method": None, "candidates": active, "reason": "несколько действующих договоров с контрагентом"}
    if same_dir:
        return {"contract": None, "method": None, "candidates": same_dir, "reason": "договоры с контрагентом есть, но ни один не действует на дату ЭСФ"}
    return {"contract": None, "method": None, "candidates": [], "reason": "договоры с контрагентом в базе не найдены"}


def linked_primary_docs(ctx, inv: Invoice) -> list[PrimaryDocument]:
    ids = [lk.primary_document_id for lk in ctx.db.scalars(select(InvoicePrimaryLink).where(InvoicePrimaryLink.invoice_id == inv.id))]
    if not ids:
        return []
    return list(ctx.db.scalars(select(PrimaryDocument).options(selectinload(PrimaryDocument.items))
                               .where(PrimaryDocument.id.in_(ids), PrimaryDocument.archived_at.is_(None))
                               .order_by(PrimaryDocument.date)))


def candidate_primary_docs(ctx, inv: Invoice, contract: Contract | None) -> list[PrimaryDocument]:
    """Первичные документы контрагента вокруг даты ЭСФ, ещё не связанные с другими ЭСФ."""
    if not inv.counterparty_id or not inv.date:
        return []
    q = (select(PrimaryDocument).options(selectinload(PrimaryDocument.items))
         .where(PrimaryDocument.organization_id == ctx.org_id, PrimaryDocument.archived_at.is_(None),
                PrimaryDocument.counterparty_id == inv.counterparty_id,
                PrimaryDocument.direction == inv.direction,
                PrimaryDocument.date >= inv.date - timedelta(days=62), PrimaryDocument.date <= inv.date + timedelta(days=31)))
    if contract:
        q = q.where(or_(PrimaryDocument.contract_id == contract.id, PrimaryDocument.contract_id.is_(None)))
    taken = set(ctx.db.scalars(select(InvoicePrimaryLink.primary_document_id).where(InvoicePrimaryLink.invoice_id != inv.id)))
    return [d for d in ctx.db.scalars(q) if d.id not in taken]


def primary_amount_basis(docs, inv: Invoice, tol: float) -> str | None:
    """С какой суммой ЭСФ совпадают документы: «с НДС» (итог) или «без НДС» — для документов без выделенного НДС
    (ТТН из роуминга НДС не содержит). None — не совпадают."""
    if not docs:
        return None
    if abs(sum(d.total_amount or 0 for d in docs) - (inv.total_amount or 0)) <= tol:
        return "с НДС"
    if (all(d.vat_amount is None and d.amount_without_vat is not None for d in docs) and inv.amount_without_vat is not None
            and abs(sum(d.amount_without_vat for d in docs) - inv.amount_without_vat) <= tol):
        return "без НДС"
    return None


def auto_link_primary(ctx, inv: Invoice, contract: Contract | None, tol: float) -> tuple[list[PrimaryDocument], str | None]:
    """Если связей нет — ищет акт(ы), сумма которых совпадает с ЭСФ. Возвращает (документы, пояснение)."""
    cands = candidate_primary_docs(ctx, inv, contract)
    if not cands:
        return [], None
    exact = [d for d in cands if primary_amount_basis([d], inv, tol)]
    if exact:
        # приоритет — тот же договор, ближайшая дата
        exact.sort(key=lambda d: (0 if contract and d.contract_id == contract.id else 1, abs((d.date - inv.date).days)))
        chosen = [exact[0]]
        why = ("сумма совпадает с ЭСФ" if primary_amount_basis(chosen, inv, tol) == "с НДС"
               else "сумма без НДС совпадает с ЭСФ (НДС в документе не выделен)")
    else:
        same_month = [d for d in cands if d.date.year == inv.date.year and d.date.month == inv.date.month]
        if same_month and primary_amount_basis(same_month, inv, tol):
            chosen, why = same_month, "сумма актов за месяц совпадает с ЭСФ"
        else:
            return [], None
    for d in chosen:
        ctx.db.add(InvoicePrimaryLink(invoice_id=inv.id, primary_document_id=d.id, method="auto", created_by=ctx.user.id))
        audit.log(ctx, "link", "invoice", inv.id, f"ЭСФ № {inv.number}",
                  {"primary_document_id": [None, d.id]}, details=f"Автосвязь с документом № {d.number}: {why}")
    ctx.db.flush()
    return chosen, why


def contract_specifications(ctx, contract: Contract | None) -> list[Specification]:
    if not contract:
        return []
    return list(ctx.db.scalars(select(Specification).options(selectinload(Specification.items))
                               .where(Specification.contract_id == contract.id, Specification.archived_at.is_(None))
                               .order_by(Specification.date)))
