"""Проверка договора: полнота реквизитов, существенные условия, срок, противоречия, риски для нашей компании.

Каждое замечание содержит пункт договора, на котором основан вывод (или указание, что условие не найдено).
"""
import difflib
import re
from datetime import date

from app.services.normalize import to_date, to_number
from app.services.parsing import DATE_RX, NUM, amount_words_mismatches, find_accounts, fmt_num, find_inns, split_clauses


def _f(severity, code, title, description, clause=None, risk=None, action=None, norms=()):
    return {"severity": severity, "code": code, "title": title, "description": description, "clause": clause,
            "risk": risk, "action": action, "norms": list(norms)}


def _clauses_text(clauses, cat):
    return " ".join(c["text"] for c in clauses if c["category"] == cat).lower()


def analyze_contract(contract, own_org, counterparty, today: date | None = None, book=None) -> dict:
    today = today or date.today()
    text = contract.text or ""
    clauses = split_clauses(text) if text else []
    low = text.lower()
    out: list[dict] = []
    has_text = bool(text.strip())

    # --- реквизиты
    if not contract.number:
        out.append(_f("red", "no_number", "Не указан номер договора", "Номер договора не заполнен.",
                      action="Указать номер договора."))
    if not contract.date:
        out.append(_f("red", "no_date", "Не указана дата договора", "Дата заключения не заполнена.",
                      action="Указать дату заключения."))
    if has_text:
        inns = [x["inn"] for x in find_inns(text)]
        if own_org.inn not in inns:
            out.append(_f("orange", "own_inn_missing", "ИНН нашей организации не найден в тексте",
                          f"В тексте договора не найден ИНН {own_org.inn} ({own_org.name}).", clause="реквизиты сторон",
                          risk="Договор может быть заключён с другим лицом или содержать ошибку в реквизитах.",
                          action="Сверить реквизиты сторон в договоре."))
        if counterparty and counterparty.inn and counterparty.inn not in inns:
            out.append(_f("orange", "cp_inn_mismatch", "ИНН контрагента в договоре не совпадает с карточкой",
                          f"В тексте договора не найден ИНН {counterparty.inn} ({counterparty.name}). "
                          f"Найдены ИНН: {', '.join(inns) or 'нет'}.", clause="преамбула / реквизиты сторон",
                          risk="Документы могут быть оформлены на разные юридические лица.",
                          action="Проверить ИНН контрагента в договоре и в карточке."))
        if not find_accounts(text):
            out.append(_f("yellow", "no_bank_account", "Не найдены банковские реквизиты",
                          "В тексте не найдено ни одного расчётного счёта (20 цифр).", clause="реквизиты сторон",
                          risk="Затруднена идентификация получателя платежа.", action="Дополнить реквизиты."))

    # --- сумма цифрами и прописью
    for w in amount_words_mismatches(clauses):
        out.append(_f("orange", "amount_words_mismatch", "Сумма цифрами не совпадает с суммой прописью",
                      f"В п. {w['clause']} сумма цифрами — {fmt_num(w['number'])}, прописью — «{w['words']}» "
                      f"({fmt_num(w['words_value'])}).", clause=f"п. {w['clause']}",
                      risk="Неопределённость размера обязательства; спор о цене; расхождение с суммами в ЭСФ и актах.",
                      action="Уточнить сумму у контрагента и оформить исправление (дополнительное соглашение)."))

    # --- существенные условия
    if not (contract.subject or "").strip():
        out.append(_f("red", "no_subject", "Не определён предмет договора",
                      "Предмет договора не найден/не заполнен.", clause="раздел «Предмет договора»",
                      risk="Договор может быть признан незаключённым; расходы сложно подтвердить.",
                      action="Определить предмет договора.", norms=("CIVIL_CODE_CONTRACT",)))
    if contract.amount_type in ("fixed", "ceiling") and not contract.amount:
        out.append(_f("orange", "no_amount", "Не указана сумма договора",
                      "Тип суммы — фиксированная/предельная, но сумма не указана.", clause="раздел «Цена»",
                      action="Указать сумму или изменить тип суммы на «по факту»/«бессуммовой»."))
    if contract.amount_type in ("no_amount", "by_fact") and has_text:
        if not re.search(r"спецификац|прейскурант|тариф|расц[её]нк|заявк|сч[её]т[ау]? на оплату|стоимость\s+(?:единицы|часа)|цена\s+единиц"
                         r"|арендн\w*\s+плат|абонентск\w*\s+плат|ежемесячн\w*\s+(?:плат|стоимост)|за\s+1\s+кв\.?\s*м|приложени\w*\s+к\s+договору", low):
            out.append(_f("orange", "no_price_mechanism", "Отсутствует порядок определения стоимости",
                          "Договор без фиксированной суммы, но порядок определения цены (спецификации, тарифы, "
                          "прейскурант, заявки) не найден.", clause="раздел «Цена и порядок расчётов»",
                          risk="Неопределённые финансовые обязательства; спор о цене; сложность подтверждения расходов.",
                          action="Дополнить договор порядком определения стоимости."))
    if not (contract.payment_terms or "").strip() and contract.payment_days is None:
        out.append(_f("yellow", "no_payment_terms", "Не найдены условия оплаты",
                      "Порядок и сроки оплаты не определены.", clause="раздел «Порядок расчётов»",
                      risk="Неясен момент возникновения задолженности; риск споров о просрочке.",
                      action="Уточнить порядок и срок оплаты."))
    if contract.subject_type in ("services", "works") and not (contract.acceptance_terms or "").strip():
        if not (has_text and re.search(r"акт\w*|при[её]мк", low)):
            out.append(_f("orange", "no_acceptance", "Отсутствует порядок приёмки услуг/работ",
                          "В договоре не найден порядок сдачи-приёмки (акт оказанных услуг/выполненных работ).",
                          clause="раздел «Порядок сдачи-приёмки»",
                          risk="Нет основания для оформления первичного документа; риск непризнания расходов.",
                          action="Дополнить договор порядком приёмки и формой акта.",
                          norms=("LAW_ACCOUNTING_PRIMARY", "NK_EXPENSE_RECOGNITION")))
    if contract.subject_type == "goods" and not (contract.delivery_terms or "").strip():
        out.append(_f("yellow", "no_delivery", "Не определён порядок поставки",
                      "Не найдены условия поставки (срок, место, переход права собственности).",
                      clause="раздел «Порядок поставки»", action="Уточнить условия поставки."))

    # --- срок
    if not contract.valid_to:
        out.append(_f("yellow", "no_term", "Не указан срок действия договора",
                      "Срок окончания действия не найден.", clause="раздел «Срок действия»",
                      action="Указать срок действия или условие о действии до исполнения обязательств."))
    elif contract.valid_to < today:
        out.append(_f("yellow" if contract.auto_prolongation else "orange", "expired",
                      "Срок действия договора истёк",
                      f"Договор действовал до {contract.valid_to:%d.%m.%Y}"
                      + (" (предусмотрена автопролонгация)." if contract.auto_prolongation else "."),
                      clause=((contract.extracted or {}).get("evidence", {}).get("valid_to") or {}).get("clause"),
                      risk="Операции после окончания срока не подтверждены договором.",
                      action="Продлить договор доп. соглашением или заключить новый."))

    if has_text:
        # --- ответственность
        liab = _clauses_text(clauses, "liability")
        if re.search(r"в полном объ[её]ме|без ограничени|неограниченн|все убытки|любые убытки", liab):
            out.append(_f("orange", "unlimited_liability", "Неограниченная ответственность",
                          "Условия ответственности предусматривают возмещение убытков в полном объёме/без ограничения.",
                          clause=_clause_no(clauses, r"в полном объ[её]ме|без ограничени|неограниченн|все убытки|любые убытки"),
                          risk="Неограниченные финансовые последствия для нашей компании.",
                          action="Согласовать предел ответственности (например, не более суммы договора).",
                          norms=("LAW_CONTRACT_BASE",)))
        our_role, their_role = _roles(contract)
        our_pen = _penalties(clauses, our_role)
        their_pen = _penalties(clauses, their_role)
        if our_pen and not their_pen:
            out.append(_f("orange", "unequal_liability", "Неравные условия ответственности сторон",
                          f"Неустойка предусмотрена только для нашей стороны ({our_role}): "
                          + "; ".join(f"п. {n}: {p}%" for n, p in our_pen) + f". Для стороны «{their_role}» неустойка не установлена.",
                          clause=", ".join(n for n, _ in our_pen),
                          risk="Односторонняя ответственность; нет инструмента воздействия на контрагента.",
                          action="Предусмотреть встречную ответственность контрагента.", norms=("LAW_CONTRACT_BASE",)))
        elif our_pen and their_pen and max(p for _, p in our_pen) > 2 * max(p for _, p in their_pen):
            out.append(_f("yellow", "unequal_liability", "Неравные размеры неустойки",
                          f"Неустойка для нас — до {max(p for _, p in our_pen)}%, для контрагента — до {max(p for _, p in their_pen)}%.",
                          clause=", ".join(n for n, _ in our_pen + their_pen),
                          action="Выровнять размеры неустойки.", norms=("LAW_CONTRACT_BASE",)))
        # --- неопределённые финансовые обязательства
        m_cl = _clause_no(clauses, r"иные расходы|дополнительные расходы|возмещает\w* все|в одностороннем порядке\s+(?:изменить|изменять|повысить|увеличить)\s+(?:цен|стоимост)")
        if m_cl:
            out.append(_f("orange", "open_financial", "Неопределённые финансовые обязательства",
                          "Договор содержит обязанность возмещать иные/дополнительные расходы или право контрагента "
                          "в одностороннем порядке изменять цену.", clause=m_cl,
                          risk="Сумма обязательств не ограничена договором.",
                          action="Ограничить перечень и размер возмещаемых расходов; исключить одностороннее изменение цены."))
        # --- одностороннее расторжение
        term_txt = _clauses_text(clauses, "termination")
        if re.search(r"односторонн", term_txt) and not re.search(r"уведомлени", term_txt):
            out.append(_f("yellow", "unilateral_termination", "Одностороннее расторжение без уведомления",
                          "Допускается одностороннее расторжение без срока уведомления.",
                          clause=_clause_no(clauses, r"односторонн"), action="Предусмотреть срок уведомления."))
        # --- противоречия
        out += _contradictions(clauses, contract)
        # --- валюта
        if contract.currency and contract.currency != "UZS" and counterparty is not None and counterparty.is_resident:
            out.append(_f("orange", "fx_resident", "Цена в иностранной валюте в договоре между резидентами",
                          f"Валюта договора {contract.currency}, контрагент — резидент.",
                          clause=((contract.extracted or {}).get("evidence", {}).get("amount") or {}).get("clause"),
                          risk="Возможное нарушение валютного законодательства; курсовые разницы.",
                          action="Проверить допустимость расчётов/выражения цены в валюте.", norms=("LAW_CURRENCY",)))
    else:
        out.append(_f("info", "no_text", "Текст договора не загружен",
                      "Анализ выполнен только по реквизитам карточки. Загрузите файл договора для проверки пунктов."))

    if book is not None:
        for f in out:
            f["legal_refs"] = book.refs(*f.pop("norms"))
    order = {"red": 0, "orange": 1, "yellow": 2, "info": 3}
    out.sort(key=lambda f: order.get(f["severity"], 9))
    worst = out[0]["severity"] if out and out[0]["severity"] != "info" else "green"
    return {"status": worst, "findings": out, "analyzed_at": today.isoformat(), "clauses_count": len(clauses)}


def _clause_no(clauses, pattern):
    rx = re.compile(pattern, re.I)
    nums = [c["number"] or "преамбула" for c in clauses if rx.search(c["text"])]
    return ", ".join(nums[:5]) if nums else None


def _roles(contract):
    st = contract.subject_type
    seller = {"services": "Исполнитель", "works": "Подрядчик", "goods": "Поставщик"}.get(st, "Исполнитель")
    buyer = {"goods": "Покупатель"}.get(st, "Заказчик")
    return (buyer, seller) if contract.direction == "purchase" else (seller, buyer)


def _penalties(clauses, role: str):
    out = []
    stem = role.lower()[:6]
    for c in clauses:
        if c["category"] != "liability":
            continue
        t = c["text"].lower()
        for m in re.finditer(r"(\w+)[^.]{0,60}?(?:уплачивает|выплачивает|уплатить|несет|несёт)[^.]{0,60}?(?:пен[иеюя]\w*|неустойк\w*|штраф\w*)[^.%]{0,40}?(\d+(?:[.,]\d+)?)\s*%", t):
            subj = t[max(0, m.start() - 5): m.end()]
            if stem in subj:
                out.append((c["number"] or "?", float(m.group(2).replace(",", "."))))
    return out


def _contradictions(clauses, contract) -> list[dict]:
    out = []
    amounts = []
    for c in clauses:
        for m in re.finditer(r"(?:общая\s+)?(?:сумма|стоимость)\s+(?:настоящего\s+)?договора[^.]{0,40}?(?:составляет|составит)\s*" + NUM, c["text"], re.I):
            v = to_number(m.group(1))
            if v:
                amounts.append((c["number"] or "?", v))
    if len({round(v) for _, v in amounts}) > 1:
        out.append(_f("red", "contradiction_amount", "Противоречие: разные суммы договора",
                      "В разных пунктах указаны разные суммы: " + "; ".join(f"п. {n}: {v:,.2f}".replace(",", " ") for n, v in amounts),
                      clause=", ".join(n for n, _ in amounts), risk="Неясен размер обязательств.",
                      action="Устранить противоречие доп. соглашением."))
    ends = []
    for c in clauses:
        if c["category"] in ("term", "other"):
            for m in re.finditer(r"(?:действует|срок действия)[^.]{0,80}?(?:до|по)\s+" + DATE_RX, c["text"], re.I):
                d = to_date(m.group(1))
                if d:
                    ends.append((c["number"] or "?", d))
    if len({d for _, d in ends}) > 1:
        out.append(_f("red", "contradiction_term", "Противоречие: разные сроки действия",
                      "Указаны разные даты окончания: " + "; ".join(f"п. {n}: {d:%d.%m.%Y}" for n, d in ends),
                      clause=", ".join(n for n, _ in ends), action="Устранить противоречие."))
    days = []
    for c in clauses:
        if c["category"] == "payment":
            for m in re.finditer(r"оплат\w*[^.]{0,60}?в\s+течени[еи]\s+(\d{1,3})", c["text"], re.I):
                days.append((c["number"] or "?", int(m.group(1))))
    if len({d for _, d in days}) > 1:
        out.append(_f("yellow", "contradiction_payment", "Разные сроки оплаты в разных пунктах",
                      "; ".join(f"п. {n}: {d} дн." for n, d in days), clause=", ".join(n for n, _ in days),
                      action="Уточнить, какой срок оплаты применяется."))
    return out


def diff_texts(old_text: str, new_text: str) -> dict:
    """Сравнение двух редакций по пунктам: изменённые, добавленные, удалённые пункты."""
    a = {c["number"] or f"_{i}": c for i, c in enumerate(split_clauses(old_text))}
    b = {c["number"] or f"_{i}": c for i, c in enumerate(split_clauses(new_text))}
    changed, added, removed = [], [], []
    for k, c in b.items():
        if k not in a:
            added.append({"clause": k, "new": c["text"], "category": c["category"]})
        elif _norm(a[k]["text"]) != _norm(c["text"]):
            changed.append({"clause": k, "old": a[k]["text"], "new": c["text"], "category": c["category"],
                            "diff": _inline_diff(a[k]["text"], c["text"])})
    for k, c in a.items():
        if k not in b:
            removed.append({"clause": k, "old": c["text"], "category": c["category"]})
    key = lambda x: [int(p) if p.isdigit() else 0 for p in str(x["clause"]).strip("_").split(".")]
    return {"changed": sorted(changed, key=key), "added": sorted(added, key=key), "removed": sorted(removed, key=key),
            "significant": [x["clause"] for x in changed + added + removed
                            if x["category"] in ("price", "payment", "subject", "term", "liability", "acceptance", "delivery")]}


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _inline_diff(a: str, b: str) -> list[dict]:
    aw, bw = a.split(), b.split()
    res = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, aw, bw).get_opcodes():
        if op == "equal":
            res.append({"op": "eq", "text": " ".join(aw[i1:i2])})
        else:
            if i2 > i1:
                res.append({"op": "del", "text": " ".join(aw[i1:i2])})
            if j2 > j1:
                res.append({"op": "ins", "text": " ".join(bw[j1:j2])})
    return res
