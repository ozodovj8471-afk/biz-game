"""Закрытие месяца: чек-лист по данным системы за календарный месяц (по дате документа).

Каждый пункт — состояние done / todo / warn / info, цифры и ссылка на раздел, где это исправляется.
Сроки сдачи отчётности сюда не включены: в законодательной базе системы их нет, а придумывать даты нельзя.
"""
import calendar
from datetime import date, datetime

from sqlalchemy import func, select

from app.models import ImportBatch, Invoice, InvoicePrimaryLink, OsvBalance, Payment
from app.services import vat_summary
from app.services.normalize import money
from app.services.payments import allocated_for_payment


def _fmt(v) -> str:
    return f"{v:,.2f}".replace(",", " ")


def month_bounds(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def build(ctx, month: str) -> dict:
    db, oid = ctx.db, ctx.org_id
    d1, d2 = month_bounds(month)
    items = []

    def add(key, title, state, value, detail="", link=None):
        items.append({"key": key, "title": title, "state": state, "value": value, "detail": detail, "link": link})

    live = (Invoice.organization_id == oid, Invoice.archived_at.is_(None), Invoice.date >= d1, Invoice.date <= d2)
    inc = list(db.scalars(select(Invoice).where(*live, Invoice.direction == "in")))
    out_n = db.scalar(select(func.count(Invoice.id)).where(*live, Invoice.direction == "out"))
    valid = [i for i in inc if i.esf_status not in ("rejected", "cancelled")]

    # 1. загрузка ЭСФ из Didox
    last = db.scalar(select(func.max(ImportBatch.created_at)).where(ImportBatch.organization_id == oid,
                                                                    ImportBatch.source.in_(["didox_excel", "esf_json"])))
    last_day = last.astimezone().date() if isinstance(last, datetime) and last.tzinfo else (last.date() if last else None)
    if last is None:
        add("esf_import", "ЭСФ месяца загружены из Didox", "todo", "выгрузок Didox нет",
            "Загрузите реестр (Excel) и архив документов (JSON) из Didox за месяц.", "/imports")
    else:
        add("esf_import", "ЭСФ месяца загружены из Didox", "done" if last_day > d2 else "warn",
            f"входящих {len(inc)}, исходящих {out_n}; последняя выгрузка {last_day:%d.%m.%Y}",
            "" if last_day > d2 else "Последняя выгрузка сделана до конца месяца — ЭСФ, выписанные позже, в систему не попали. "
                                        "Загрузите свежий реестр Didox.", "/imports")

    if not valid:  # ЭСФ за месяц нет — пункты по ЭСФ не «готово», а «сведения», чтобы пустой месяц не выглядел закрытым
        for key, title in (("verified", "Все входящие ЭСФ месяца проверены"), ("unsigned", "Входящие ЭСФ подписаны в Didox"),
                           ("contracts", "Договоры по всем ЭСФ найдены"), ("primary", "Акты и накладные по ЭСФ в базе"),
                           ("decisions", "Решения по проверенным ЭСФ приняты")):
            add(key, title, "info", "входящих ЭСФ за месяц в системе нет")
        if items[0]["state"] == "done":
            items[0].update(state="warn", detail="За месяц нет ни одной входящей ЭСФ. Если они были — загрузите выгрузку Didox за этот месяц.")
    else:
        _invoice_items(db, valid, add)
    _rest(ctx, db, oid, d1, d2, month, add)
    counted = [x for x in items if x["state"] != "info"]
    return {"month": month, "date_from": d1, "date_to": d2, "items": items,
            "done": sum(1 for x in counted if x["state"] == "done"), "total": len(counted)}


def _invoice_items(db, valid, add):
    # 2. проверка
    unchecked = [i for i in valid if i.verification_status == "pending" or i.needs_recheck]
    add("verified", "Все входящие ЭСФ месяца проверены", "done" if not unchecked else "todo",
        f"не проверено или устарело: {len(unchecked)} из {len(valid)}",
        "Нажмите «Проверить новые и изменённые» в разделе «Проверка документов»." if unchecked else "", "/verification")

    # 3. подписание
    unsigned = [i for i in valid if i.esf_status == "unsigned"]
    add("unsigned", "Входящие ЭСФ подписаны в Didox", "done" if not unsigned else "todo",
        f"ожидают подписи: {len(unsigned)}, НДС {_fmt(sum(i.vat_amount or 0 for i in unsigned))}",
        "Подпишите или отклоните в Didox по заключениям, затем загрузите свежую выгрузку." if unsigned else "",
        "/verification?tab=sign")

    # 4–5. договоры и первичные документы
    no_contract = [i for i in valid if i.contract_id is None]
    add("contracts", "Договоры по всем ЭСФ найдены", "done" if not no_contract else "warn",
        f"без договора в базе: {len(no_contract)} ЭСФ на {_fmt(sum(i.total_amount or 0 for i in no_contract))}",
        "Список того, что запросить у контрагентов, — отчёт «Документы для запроса у контрагентов»." if no_contract else "",
        "/reports?r=documents_to_request")
    linked = set(db.scalars(select(InvoicePrimaryLink.invoice_id).where(InvoicePrimaryLink.invoice_id.in_([i.id for i in valid] or [0]))))
    no_primary = [i for i in valid if i.id not in linked]
    add("primary", "Акты и накладные по ЭСФ в базе", "done" if not no_primary else "warn",
        f"без первичного документа: {len(no_primary)} ЭСФ",
        "Загрузите акты/накладные (архив Didox или пакетная загрузка) или запросите у контрагентов." if no_primary else "",
        "/reports?r=documents_to_request")

    # 6. решения бухгалтера
    no_decision = [i for i in valid if i.verification_status != "pending" and i.decision_status is None]
    add("decisions", "Решения по проверенным ЭСФ приняты", "done" if not no_decision else "todo",
        f"без решения бухгалтера: {len(no_decision)}",
        "Откройте ЭСФ из очереди, изучите заключение и зафиксируйте решение." if no_decision else "", "/verification")


def _rest(ctx, db, oid, d1, d2, month, add):

    # 7–8. банк
    pays = list(db.scalars(select(Payment).where(Payment.organization_id == oid, Payment.archived_at.is_(None),
                                                 Payment.date >= d1, Payment.date <= d2)))
    if not pays:
        add("bank", "Банковская выписка за месяц загружена", "todo", "платежей за месяц нет",
            "Без выписки не проверяются оплаты, сроки оплаты и акты сверки показывают только поставки.", "/imports")
        add("allocation", "Оплаты разнесены по ЭСФ", "info", "нечего разносить — выписки нет", "", "/payments")
    else:
        add("bank", "Банковская выписка за месяц загружена", "done",
            f"платежей: {len(pays)}, последний {max(p.date for p in pays):%d.%m.%Y}",
            "Убедитесь, что выписка загружена по последний рабочий день месяца.", "/payments")
        left = [p for p in pays if p.counterparty_id and money(p.amount - allocated_for_payment(db, p.id)) > 0.01]
        add("allocation", "Оплаты разнесены по ЭСФ", "done" if not left else "warn",
            f"с нераспределённым остатком: {len(left)} на {_fmt(sum(p.amount - allocated_for_payment(db, p.id) for p in left))}",
            "Это может быть аванс; подтвердите или разнесите в разделе «Платежи»." if left else "", "/payments")

    # 9. ОСВ 1С
    osv = db.scalar(select(func.count(OsvBalance.id)).where(OsvBalance.organization_id == oid, OsvBalance.period == month))
    add("osv", "Сверка с ОСВ 1С (счёт 6010)", "done" if osv else "todo",
        f"строк ОСВ за месяц: {osv}" if osv else "ОСВ за месяц не загружена",
        "Расхождения — в отчёте «Сверка задолженности с ОСВ 1С»." if osv else "Выгрузите ОСВ по счёту 6010 из 1С и загрузите в разделе «Импорт».",
        "/reports?r=osv_reconciliation" if osv else "/imports")

    # 10. НДС
    v = vat_summary.build(ctx, d1, d2)["totals"]
    add("vat", "НДС по входящим ЭСФ", "info",
        f"может быть принят к зачёту {_fmt(v['allowed'])}; не к зачёту {_fmt(v['blocked'])}; не проверено {_fmt(v['not_checked'])}",
        "Причины и список ЭСФ — в разделе «Налоговый контроль» за этот месяц. Решение о зачёте принимает бухгалтер.", "/tax")

