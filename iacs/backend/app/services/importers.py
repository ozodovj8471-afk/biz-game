"""Импорт из файлов: реестр ЭСФ Didox (Excel), ЭСФ JSON (soliq/Didox), банковская выписка (Excel/CSV),
справочники 1С (контрагенты, договоры — Excel/CSV), ОСВ 1С (Excel).

Колонки определяются по заголовкам (русский/узбекский интерфейс), поэтому порядок колонок не важен.
Каждый импорт сохраняется как ImportBatch со статистикой и списком ошибок по строкам.
"""
import re

from sqlalchemy import select

from app.core import audit
from app.models import Contract, Counterparty, ImportBatch, Invoice, InvoiceItem, OsvBalance, Payment
from app.services import linking
from app.services.normalize import digits, money, norm_docnum, norm_inn, to_date, to_number
from app.services.parsing import parse_esf_json


def low(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


def find_header(rows: list[list], roles: list[tuple[str, list[str]]], required: set[str], scan: int = 40):
    best = None
    for i, r in enumerate(rows[:scan]):
        labels = [low(c) for c in r]
        got: dict[str, int] = {}
        for role, words in roles:
            for w in words:
                j = next((j for j, t in enumerate(labels) if t and j not in got.values() and len(t) <= 100
                          and (t == w or (len(w) > 3 and w in t))), None)
                if j is not None:
                    got[role] = j
                    break
        score = len(got)
        if required <= set(got) and (best is None or score > best[0]):
            best = (score, i, got)
    if not best:
        raise ValueError("Не найдена строка заголовков. Ожидаемые колонки: " + ", ".join(sorted(required)))
    return best[1], best[2]


def cell(row, roles, key):
    j = roles.get(key)
    return row[j] if j is not None and j < len(row) else None


ESF_ROLES = [
    ("seller_inn", ["инн продавца", "инн/пинфл продавца", "инн поставщика", "sotuvchi stir", "stir sotuvchi"]),
    ("buyer_inn", ["инн покупателя", "инн/пинфл покупателя", "xaridor stir", "stir xaridor"]),
    ("seller", ["продавец", "поставщик", "sotuvchi"]),
    ("buyer", ["покупатель", "xaridor"]),
    ("cp_inn", ["инн контрагента", "инн/пинфл", "инн", "stir"]),
    ("cp", ["контрагент", "наименование организации", "kontragent", "организация"]),
    ("contract_num", ["номер договора", "№ договора", "shartnoma raqami"]),
    ("contract_date", ["дата договора", "shartnoma sanasi"]),
    ("contract", ["договор", "shartnoma"]),
    ("doc_type", ["тип документа", "вид документа", "hujjat turi"]),
    ("num", ["номер документа", "номер счет", "№ эсф", "номер эсф", "номер", "hujjat raqami", "raqam", "№"]),
    ("date", ["дата документа", "дата счет", "дата эсф", "дата", "sana"]),
    ("vat_rate", ["ставка ндс", "ндс %", "ндс, %", "qqs stavka"]),
    ("total", ["сумма с ндс", "стоимость поставки с учетом ндс", "стоимость с ндс", "итого", "всего", "jami", "общая сумма"]),
    ("vat", ["сумма ндс", "ндс сумма", "qqs summa", "ндс"]),
    ("base", ["стоимость поставки", "сумма без ндс", "без ндс", "yetkazib berish qiymati", "сумма"]),
    ("status", ["статус", "holat", "состояние"]),
    ("id", ["id документа", "id", "идентификатор"]),
]


def esf_status(s) -> str:
    t = low(s)
    if any(w in t for w in ("отклон", "rad et", "отозв", "аннулир", "bekor", "удален")):
        return "rejected" if "отклон" in t or "rad" in t else "cancelled"
    if any(w in t for w in ("ожида", "kutil", "на подпис", "черновик", "qoralama", "отправлен", "yuborilgan")):
        return "unsigned"
    if any(w in t for w in ("подписан", "imzolangan", "принят", "qabul", "подтвержд", "tasdiq")):
        return "signed"
    return "unknown"


def _batch(ctx, source, file_id, stats, errors) -> ImportBatch:
    b = ImportBatch(organization_id=ctx.org_id, source=source, file_id=file_id, stats=stats, errors=errors[:500],
                    status="done" if not errors else ("partial" if stats.get("created") or stats.get("updated") else "failed"),
                    created_by=ctx.user.id)
    ctx.db.add(b)
    ctx.db.flush()
    audit.log(ctx, "import", "import_batch", b.id, source, None, details=str(stats))
    return b


def _existing_invoice(ctx, seller_inn, number, date_, external_id):
    if external_id:
        inv = ctx.db.scalar(select(Invoice).where(Invoice.organization_id == ctx.org_id, Invoice.external_id == str(external_id),
                                                  Invoice.archived_at.is_(None)))
        if inv:
            return inv
    for inv in ctx.db.scalars(select(Invoice).where(Invoice.organization_id == ctx.org_id, Invoice.seller_inn == seller_inn,
                                                    Invoice.date == date_, Invoice.archived_at.is_(None))):
        if norm_docnum(inv.number) == norm_docnum(number):
            return inv
    return None


def create_invoice_from_parsed(ctx, data: dict, source: str, file_id: int | None) -> tuple[Invoice, bool]:
    """Создаёт ЭСФ из разобранных данных; если такая ЭСФ уже есть — возвращает существующую (created=False)."""
    own = ctx.org.inn
    direction = "out" if data.get("seller_inn") == own else "in"
    existing = _existing_invoice(ctx, data.get("seller_inn"), data.get("number"), data.get("date"), data.get("external_id"))
    if existing:
        if existing.source == "didox_excel" and source != "didox_excel" and data.get("items"):
            _add_lines(ctx, existing, data, source, file_id)
        return existing, False
    cp_inn, cp_name = (data.get("seller_inn"), data.get("seller_name")) if direction == "in" else (data.get("buyer_inn"), data.get("buyer_name"))
    extra = {}
    if direction == "in":
        extra = {"bank_account": data.get("seller_account"), "bank_mfo": data.get("seller_bank_mfo"),
                 "address": data.get("seller_address"), "vat_reg_code": data.get("seller_vat_reg_code")}
    cp, _ = linking.get_or_create_counterparty(ctx, cp_inn, cp_name, **extra)
    inv = Invoice(organization_id=ctx.org_id, direction=direction, counterparty_id=cp.id if cp else None,
                  seller_inn=data.get("seller_inn"), seller_name=data.get("seller_name"), buyer_inn=data.get("buyer_inn"),
                  buyer_name=data.get("buyer_name"), number=str(data.get("number") or "б/н")[:100], date=data.get("date"),
                  contract_number=data.get("contract_number"), contract_date=data.get("contract_date"),
                  external_id=str(data["external_id"]) if data.get("external_id") else None,
                  esf_status=data.get("esf_status") or "unknown", kind=data.get("kind") or "standard",
                  amount_without_vat=money(data.get("amount_without_vat")), vat_amount=money(data.get("vat_amount")),
                  total_amount=money(data.get("total_amount")), currency=data.get("currency") or "UZS",
                  source=source, file_id=file_id, raw=data.get("raw"), created_by=ctx.user.id)
    for it in data.get("items") or []:
        inv.items.append(InvoiceItem(**{k: it.get(k) for k in ("position", "catalog_code", "name", "unit", "quantity", "price",
                                                                "amount", "vat_rate", "vat_amount", "total")}))
    ctx.db.add(inv)
    ctx.db.flush()
    audit.log(ctx, "create", "invoice", inv.id, f"ЭСФ № {inv.number}",
              audit.snapshot(inv, ["number", "date", "seller_inn", "buyer_inn", "total_amount", "vat_amount", "esf_status"]),
              details=f"Источник: {source}")
    return inv, True


def _add_lines(ctx, inv: Invoice, data: dict, source: str, file_id: int | None) -> None:
    """ЭСФ, ранее загруженная из реестра Didox (только итоги), дополняется строками из JSON того же документа.
    Суммы берутся из JSON (полный документ); изменения фиксируются в журнале, проверку нужно выполнить заново."""
    vals = {k: data.get(k) for k in ("amount_without_vat", "vat_amount", "total_amount") if data.get(k) is not None}
    vals.update(source=source, file_id=file_id or inv.file_id, verification_status="pending", decision_status=None)
    for k in ("external_id", "contract_number", "contract_date", "seller_name", "buyer_name"):
        if data.get(k) and not getattr(inv, k):
            vals[k] = str(data[k]) if k == "external_id" else data[k]
    if data.get("raw"):
        inv.raw = data["raw"]
    ch = audit.apply_changes(inv, vals)
    inv.items.clear()
    ctx.db.flush()
    for it in data["items"]:
        inv.items.append(InvoiceItem(**{k: it.get(k) for k in ("position", "catalog_code", "name", "unit", "quantity", "price",
                                                                "amount", "vat_rate", "vat_amount", "total")}))
    ctx.db.flush()
    audit.log(ctx, "update", "invoice", inv.id, f"ЭСФ № {inv.number}", {**ch, "items": [None, len(data["items"])]},
              details="Строки ЭСФ добавлены из JSON (ранее загружена из реестра Didox)")
    inv._lines_added = True


def import_esf_json(ctx, obj, file_id) -> dict:
    docs = obj if isinstance(obj, list) else [obj]
    stats, errors, ids = {"created": 0, "existing": 0}, [], []
    for i, d in enumerate(docs, 1):
        try:
            with ctx.db.begin_nested():  # ошибка в строке откатывает только эту строку
                data = parse_esf_json(d)
                if not data["number"] or not data["date"]:
                    errors.append({"row": i, "error": "в JSON не найдены номер/дата ЭСФ (FacturaDoc.FacturaNo / FacturaDate)"})
                    continue
                st = d.get("status") or d.get("Status") if isinstance(d, dict) else None
                data["esf_status"] = esf_status(st) if st else "unknown"
                data["raw"] = d if isinstance(d, dict) else None
                inv, created = create_invoice_from_parsed(ctx, data, "esf_json", file_id)
                if getattr(inv, "_lines_added", False):
                    stats["lines_added"] = stats.get("lines_added", 0) + 1
                stats["created" if created else "existing"] += 1
                ids.append(inv.id)
        except Exception as e:  # строка с ошибкой не прерывает импорт
            errors.append({"row": i, "error": str(e)})
    b = _batch(ctx, "esf_json", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors, "invoice_ids": ids}


def import_didox_registry(ctx, rows, file_id) -> dict:
    hr, roles = find_header(rows, ESF_ROLES, {"num", "date"})
    stats, errors, ids = {"created": 0, "existing": 0, "skipped": 0}, [], []
    own = ctx.org.inn
    for idx in range(hr + 1, len(rows)):
        r = rows[idx]
        num, d = cell(r, roles, "num"), to_date(cell(r, roles, "date"))
        if not num or not d:
            continue
        try:
            with ctx.db.begin_nested():  # ошибка в строке откатывает только эту строку
                s_inn, b_inn = norm_inn(cell(r, roles, "seller_inn")), norm_inn(cell(r, roles, "buyer_inn"))
                cp_inn = norm_inn(cell(r, roles, "cp_inn"))
                if not s_inn and not b_inn and cp_inn:
                    s_inn, b_inn = cp_inn, own  # реестр входящих: ИНН контрагента — продавец
                base, vat, total = (to_number(cell(r, roles, k)) for k in ("base", "vat", "total"))
                if base is None and total is not None:
                    base = (total or 0) - (vat or 0)
                if total is None:
                    total = (base or 0) + (vat or 0)
                cnum = cell(r, roles, "contract_num")
                cdate = to_date(cell(r, roles, "contract_date"))
                if not cnum and cell(r, roles, "contract"):
                    m = re.match(r"\s*№?\s*([\w\-/.]+)(?:\s+от\s+(.+))?", str(cell(r, roles, "contract")))
                    if m:
                        cnum, cdate = m.group(1), to_date(m.group(2)) if m.group(2) else cdate
                rate_raw = low(cell(r, roles, "vat_rate"))
                rate = None if ("без" in rate_raw or "не обл" in rate_raw) else (to_number(re.sub(r"[^\d.,]", "", rate_raw)) if rate_raw else
                                                                                  (round((vat or 0) / base * 100, 2) if base else None))
                name_seller = cell(r, roles, "seller") or (cell(r, roles, "cp") if s_inn != own else None)
                name_buyer = cell(r, roles, "buyer") or (cell(r, roles, "cp") if b_inn != own else None)
                dtype = low(cell(r, roles, "doc_type"))
                data = {"number": str(num).strip(), "date": d, "seller_inn": s_inn, "buyer_inn": b_inn,
                        "seller_name": name_seller, "buyer_name": name_buyer, "contract_number": cnum, "contract_date": cdate,
                        "external_id": cell(r, roles, "id"), "esf_status": esf_status(cell(r, roles, "status")),
                        "kind": "corrective" if any(w in dtype for w in ("исправ", "tuzat", "корректир")) else
                                ("additional" if "дополн" in dtype else "standard"),
                        "amount_without_vat": base, "vat_amount": vat, "total_amount": total,
                        # в реестре нет строк: создаём одну обобщённую строку для арифметических проверок
                        "items": [{"position": 1, "name": "Итого по реестру Didox (товарные строки не выгружены)", "quantity": None,
                                   "price": None, "amount": base, "vat_rate": rate, "vat_amount": vat, "total": total}]}
                inv, created = create_invoice_from_parsed(ctx, data, "didox_excel", file_id)
                if not created and inv.esf_status != data["esf_status"] and data["esf_status"] != "unknown":
                    audit.log(ctx, "update", "invoice", inv.id, f"ЭСФ № {inv.number}", {"esf_status": [inv.esf_status, data["esf_status"]]},
                              details="Статус обновлён по реестру Didox")
                    inv.esf_status = data["esf_status"]
                stats["created" if created else "existing"] += 1
                ids.append(inv.id)
        except Exception as e:
            errors.append({"row": idx + 1, "error": str(e)})
    b = _batch(ctx, "didox_excel", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors, "invoice_ids": ids}


BANK_ROLES = [
    ("date", ["дата документа", "дата операции", "дата проводки", "дата", "sana"]),
    ("num", ["номер документа", "№ документа", "номер п/п", "№ п/п", "номер", "hujjat raqami", "№"]),
    ("inn", ["инн получателя", "инн плательщика", "инн контрагента", "инн корреспондента", "инн", "stir"]),
    ("name", ["наименование получателя", "наименование плательщика", "получатель", "плательщик", "контрагент", "корреспондент", "наименование"]),
    ("account", ["счет получателя", "счёт получателя", "счет корреспондента", "счёт корреспондента", "расчетный счет", "счет"]),
    ("debit", ["дебет", "расход", "списание", "debet", "chiqim"]),
    ("credit", ["кредит", "приход", "поступление", "kredit", "kirim"]),
    ("amount", ["сумма", "summa"]),
    ("purpose", ["назначение платежа", "назначение", "to'lov maqsadi", "детали платежа"]),
]


def import_bank_statement(ctx, rows, file_id) -> dict:
    hr, roles = find_header(rows, BANK_ROLES, {"date", "purpose"})
    if not ({"debit", "credit"} & set(roles)) and "amount" not in roles:
        raise ValueError("В выписке не найдены колонки сумм (Дебет/Кредит или Сумма)")
    stats, errors = {"created": 0, "existing": 0, "skipped": 0}, []
    for idx in range(hr + 1, len(rows)):
        r = rows[idx]
        d = to_date(cell(r, roles, "date"))
        if not d:
            continue
        try:
            with ctx.db.begin_nested():  # ошибка в строке откатывает только эту строку
                debit, credit = to_number(cell(r, roles, "debit")) or 0, to_number(cell(r, roles, "credit")) or 0
                if not debit and not credit:
                    amt = to_number(cell(r, roles, "amount")) or 0
                    debit, credit = (abs(amt), 0) if amt < 0 else (0, amt)
                if not debit and not credit:
                    stats["skipped"] += 1
                    continue
                direction = "outgoing" if debit else "incoming"
                amount = money(debit or credit)
                inn = norm_inn(cell(r, roles, "inn"))
                purpose = str(cell(r, roles, "purpose") or "")
                if not inn:
                    m = re.search(r"инн\s*[:№]?\s*(\d{9})", purpose, re.I)
                    inn = m.group(1) if m else None
                num = str(cell(r, roles, "num") or "").strip() or None
                dup = ctx.db.scalar(select(Payment).where(Payment.organization_id == ctx.org_id, Payment.date == d, Payment.amount == amount,
                                                          Payment.number == num, Payment.direction == direction,
                                                          Payment.archived_at.is_(None)))
                if dup:
                    stats["existing"] += 1
                    continue
                cp, _ = linking.get_or_create_counterparty(ctx, inn, cell(r, roles, "name"),
                                                           bank_account=digits(cell(r, roles, "account"))[:20] or None)
                p = Payment(organization_id=ctx.org_id, counterparty_id=cp.id if cp else None, direction=direction, number=num,
                            date=d, amount=amount, purpose=purpose[:4000], counterparty_inn=inn,
                            counterparty_name=str(cell(r, roles, "name") or "")[:500] or None,
                            counterparty_account=digits(cell(r, roles, "account"))[:30] or None, source="bank_statement",
                            created_by=ctx.user.id)
                # договор по номеру в назначении
                if cp:
                    for c in ctx.db.scalars(select(Contract).where(Contract.organization_id == ctx.org_id, Contract.counterparty_id == cp.id,
                                                                   Contract.archived_at.is_(None))):
                        from app.services.parsing import mentions

                        if mentions(purpose, c.number):
                            p.contract_id = c.id
                            break
                ctx.db.add(p)
                ctx.db.flush()
                audit.log(ctx, "create", "payment", p.id, f"Платёж № {num or p.id}", audit.snapshot(p, ["date", "amount", "direction", "counterparty_inn"]),
                          details="Импорт банковской выписки")
                stats["created"] += 1
        except Exception as e:
            errors.append({"row": idx + 1, "error": str(e)})
    b = _batch(ctx, "bank_statement", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors}


CP_ROLES = [
    ("inn", ["инн", "stir", "инн/пинфл"]),
    ("name", ["полное наименование", "наименование", "контрагент", "nomi"]),
    ("address", ["юридический адрес", "адрес", "manzil"]),
    ("phone", ["телефон", "tel"]),
    ("email", ["email", "e-mail", "почта"]),
    ("bank_account", ["расчетный счет", "расчётный счёт", "р/с", "счет"]),
    ("bank_mfo", ["мфо", "mfo"]),
    ("bank_name", ["банк", "bank"]),
    ("vat_reg_code", ["рег. код ндс", "код плательщика ндс", "регистрационный код"]),
]


def import_counterparties(ctx, rows, file_id) -> dict:
    hr, roles = find_header(rows, CP_ROLES, {"inn", "name"})
    stats, errors = {"created": 0, "updated": 0, "skipped": 0}, []
    for idx in range(hr + 1, len(rows)):
        r = rows[idx]
        inn, name = norm_inn(cell(r, roles, "inn")), cell(r, roles, "name")
        if not name:
            continue
        if not inn:
            errors.append({"row": idx + 1, "error": f"ИНН не распознан для «{name}»"})
            continue
        vals = {k: (digits(cell(r, roles, k)) if k in ("bank_account", "bank_mfo") else str(cell(r, roles, k)).strip())
                for k in ("address", "phone", "email", "bank_account", "bank_mfo", "bank_name", "vat_reg_code") if cell(r, roles, k)}
        cp = linking.find_counterparty(ctx, inn)
        if cp:
            ch = audit.apply_changes(cp, {k: v for k, v in vals.items() if not getattr(cp, k)})
            if cp.status == "new":
                ch.update(audit.apply_changes(cp, {"status": "active", "name": str(name).strip()[:500]}))
            if ch:
                audit.log(ctx, "update", "counterparty", cp.id, cp.name, ch, details="Импорт справочника 1С")
                stats["updated"] += 1
            else:
                stats["skipped"] += 1
        else:
            cp = Counterparty(organization_id=ctx.org_id, inn=inn, name=str(name).strip()[:500], status="active",
                              created_by=ctx.user.id, **vals)
            ctx.db.add(cp)
            ctx.db.flush()
            audit.log(ctx, "create", "counterparty", cp.id, cp.name, audit.snapshot(cp, ["inn", "name"]), details="Импорт справочника 1С")
            stats["created"] += 1
    b = _batch(ctx, "1c_counterparties", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors}


CONTRACT_ROLES = [
    ("number", ["номер договора", "номер", "№"]),
    ("date", ["дата договора", "дата"]),
    ("inn", ["инн контрагента", "инн"]),
    ("cp", ["контрагент", "владелец"]),
    ("kind", ["вид договора", "вид"]),
    ("amount", ["сумма договора", "сумма"]),
    ("currency", ["валюта"]),
    ("valid_to", ["срок действия", "действует до", "дата окончания"]),
    ("subject", ["предмет", "наименование"]),
]


def import_contracts(ctx, rows, file_id) -> dict:
    hr, roles = find_header(rows, CONTRACT_ROLES, {"number", "inn"})
    stats, errors = {"created": 0, "existing": 0}, []
    for idx in range(hr + 1, len(rows)):
        r = rows[idx]
        num = cell(r, roles, "number")
        inn = norm_inn(cell(r, roles, "inn"))
        if not num:
            continue
        if not inn:
            errors.append({"row": idx + 1, "error": f"Договор {num}: ИНН контрагента не распознан"})
            continue
        cp, _ = linking.get_or_create_counterparty(ctx, inn, cell(r, roles, "cp"))
        exists = [c for c in ctx.db.scalars(select(Contract).where(Contract.organization_id == ctx.org_id, Contract.counterparty_id == cp.id))
                  if norm_docnum(c.number) == norm_docnum(num)]
        if exists:
            stats["existing"] += 1
            continue
        kind = low(cell(r, roles, "kind"))
        amount = to_number(cell(r, roles, "amount"))
        cur = str(cell(r, roles, "currency") or "UZS").upper()[:3]
        cur = {"СУМ": "UZS", "UZS": "UZS", "USD": "USD", "ДОЛ": "USD", "EUR": "EUR", "ЕВР": "EUR", "RUB": "RUB", "РУБ": "RUB"}.get(cur, "UZS")
        c = Contract(organization_id=ctx.org_id, counterparty_id=cp.id, number=str(num).strip()[:100],
                     date=to_date(cell(r, roles, "date")), direction="sale" if "покупател" in kind else "purchase",
                     amount=amount, amount_type="fixed" if amount else "by_fact", currency=cur,
                     valid_to=to_date(cell(r, roles, "valid_to")), subject=cell(r, roles, "subject"),
                     created_by=ctx.user.id)
        ctx.db.add(c)
        ctx.db.flush()
        audit.log(ctx, "create", "contract", c.id, f"Договор № {c.number}", audit.snapshot(c, ["number", "date", "amount"]),
                  details="Импорт договоров из 1С (требует проверки условий и загрузки текста)")
        stats["created"] += 1
    b = _batch(ctx, "1c_contracts", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors}


def import_osv(ctx, rows, file_id, period: str, account: str = "6010") -> dict:
    """ОСВ по счёту (в разрезе контрагентов): Контрагент | Сальдо нач. Дт/Кт | Обороты Дт/Кт | Сальдо кон. Дт/Кт."""
    hdr = None
    for i, r in enumerate(rows[:30]):
        t = " ".join(low(c) for c in r)
        if "сальдо" in t or "оборот" in t:
            hdr = i
            break
    if hdr is None:
        raise ValueError("Не найден заголовок ОСВ (колонки «Сальдо», «Обороты»)")
    # Последние 6 числовых колонок строки — нач.Дт, нач.Кт, об.Дт, об.Кт, кон.Дт, кон.Кт
    stats, errors = {"created": 0}, []
    batch = _batch(ctx, "1c_osv", file_id, stats, errors)
    for idx in range(hdr + 1, len(rows)):
        r = rows[idx]
        name = next((str(c).strip() for c in r if isinstance(c, str) and c.strip()), None)
        if not name or low(name).startswith(("итого", "всего", "счет", "счёт")):
            continue
        nums = [to_number(c) for c in r if not isinstance(c, str) or re.fullmatch(r"[\d\s.,\-]+", str(c).strip() or "x")]
        nums = [n or 0.0 for n in nums][-6:]
        if len(nums) < 6:
            continue
        inn = None
        m = re.search(r"\b(\d{9}|\d{14})\b", name)
        if m:
            inn = m.group(1)
        else:
            cp = next((c for c in ctx.db.scalars(select(Counterparty).where(Counterparty.organization_id == ctx.org_id))
                       if low(c.name) == low(name)), None)
            inn = cp.inn if cp else None
        ctx.db.add(OsvBalance(organization_id=ctx.org_id, batch_id=batch.id, period=period, account=account,
                              counterparty_inn=inn, counterparty_name=name[:500], opening_debit=nums[0], opening_credit=nums[1],
                              turnover_debit=nums[2], turnover_credit=nums[3], closing_debit=nums[4], closing_credit=nums[5]))
        stats["created"] += 1
    batch.stats = dict(stats)
    ctx.db.flush()
    return {"batch_id": batch.id, "stats": stats, "errors": errors}
