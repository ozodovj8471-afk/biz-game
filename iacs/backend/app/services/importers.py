"""Импорт из файлов: реестр ЭСФ Didox (Excel), ЭСФ JSON (soliq/Didox), банковская выписка (Excel/CSV),
справочники 1С (контрагенты, договоры — Excel/CSV), ОСВ 1С (Excel).

Колонки определяются по заголовкам (русский/узбекский интерфейс), поэтому порядок колонок не важен.
Каждый импорт сохраняется как ImportBatch со статистикой и списком ошибок по строкам.
"""
import re

from sqlalchemy import select

from app.core import audit
from app.models import ESF_STATUSES, Contract, Counterparty, ImportBatch, Invoice, InvoiceItem, OsvBalance, Payment, PrimaryDocument, PrimaryDocumentItem
from app.services import linking
from app.services.normalize import digits, money, norm_docnum, norm_inn, to_date, to_number
from app.services.parsing import didox_json_kind, parse_act_json, parse_esf_json, parse_waybill_json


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
    ("doc_type", ["тип документа", "вид документа", "документ (тип)", "hujjat turi"]),
    ("io", ["вх/исх", "вх./исх.", "направление", "kiruvchi/chiquvchi"]),
    ("num", ["номер документа", "номер счет", "№ эсф", "номер эсф", "номер", "hujjat raqami", "raqam", "№"]),
    ("date", ["дата документа", "дата счет", "дата эсф", "дата", "sana"]),
    ("vat_rate", ["ставка ндс", "ндс %", "ндс, %", "qqs stavka"]),
    ("total", ["сумма с ндс", "стоимость поставки с учетом ндс", "стоимость с ндс", "итого", "всего", "jami", "общая сумма"]),
    ("vat", ["сумма ндс", "ндс сумма", "qqs summa", "ндс"]),
    ("base", ["стоимость поставки", "сумма без ндс", "без ндс", "yetkazib berish qiymati", "сумма"]),
    ("status", ["статус", "holat", "состояние"]),
    ("id", ["id документа", "id у роуминга", "id в роуминге", "id", "идентификатор"]),
]


def update_esf_status(ctx, inv, st: str, source: str, stats: dict) -> None:
    """Статус уже загруженной ЭСФ по свежей выгрузке Didox. Если ЭСФ уже проверялась, заключение помечается
    «перепроверить»: от статуса зависит вывод о зачёте НДС. Подписанную/отклонённую ЭСФ более ранняя выгрузка
    (где она ещё «ожидает подписи») назад не откатывает."""
    old = inv.esf_status
    if st == "unknown" or st == old:
        return
    if old in ("signed", "rejected", "cancelled") and st == "unsigned":
        stats["status_older"] = stats.get("status_older", 0) + 1
        return
    audit.log(ctx, "update", "invoice", inv.id, f"ЭСФ № {inv.number}", {"esf_status": [old, st]},
              details=f"Статус обновлён по выгрузке Didox ({source})")
    inv.esf_status = st
    if inv.verification_status != "pending":
        inv.needs_recheck = True
        inv.recheck_reason = f"Статус ЭСФ в Didox изменился: «{ESF_STATUSES.get(old, old)}» → «{ESF_STATUSES.get(st, st)}»"
    stats["status_updated"] = stats.get("status_updated", 0) + 1


def esf_status(s) -> str:
    t = low(s)
    if any(w in t for w in ("отклон", "отказ", "rad et", "отозв", "аннулир", "bekor", "удален", "o'chiril")):
        return "rejected" if any(w in t for w in ("отклон", "отказ", "rad")) else "cancelled"
    if any(w in t for w in ("ожида", "kutil", "на подпис", "черновик", "qoralama", "отправлен", "yuborilgan")):
        return "unsigned"
    if any(w in t for w in ("подписан", "imzolangan", "принят", "qabul", "подтвержд", "tasdiq")):
        return "signed"
    return "unknown"


def _batch(ctx, source, file_id, stats, errors) -> ImportBatch:
    b = ImportBatch(organization_id=ctx.org_id, source=source, file_id=file_id, stats=stats, errors=errors[:500],
                    status="done" if not errors else ("partial" if stats.get("created") or stats.get("updated") or stats.get("primary_created") else "failed"),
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
        other_tin = data.get("seller_inn") if existing.direction == "in" else data.get("buyer_inn")
        if existing.counterparty_id:
            linking.remember_pinfl(ctx, ctx.db.get(Counterparty, existing.counterparty_id), other_tin,
                                   f"ПИНФЛ из ЭСФ № {existing.number} (найдена по ID в роуминге)")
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


ZIP_MAX_FILES, ZIP_MAX_BYTES, ZIP_MAX_DEPTH = 5000, 300 * 1024 * 1024, 3


def json_docs_from_zip(data: bytes) -> list:
    """Архив с JSON документов: отдельные *.json или архив документов Didox (ZIP из ZIP-ов: JSON + PDF + подписи .p7s).
    Читаются только *.json (PDF и подписи не разбираются); глубина вложенности и объём распаковки ограничены."""
    import io
    import json
    import zipfile

    docs: list = []
    budget = {"files": 0, "bytes": 0}

    def walk(blob: bytes, prefix: str, depth: int):
        try:
            zf = zipfile.ZipFile(io.BytesIO(blob))
        except zipfile.BadZipFile:
            if depth == 0:
                raise ValueError("Файл не является ZIP-архивом")
            docs.append({"_zip_error": f"{prefix}: повреждённый вложенный архив"})
            return
        for i in zf.infolist():
            if i.is_dir():
                continue
            name = i.filename.lower()
            if not (name.endswith(".json") or name.endswith(".zip")):
                continue
            budget["files"] += 1
            budget["bytes"] += i.file_size
            if budget["files"] > ZIP_MAX_FILES or budget["bytes"] > ZIP_MAX_BYTES:
                raise ValueError(f"Архив слишком большой (не более {ZIP_MAX_FILES} файлов и 300 МБ в распакованном виде)")
            path = f"{prefix}/{i.filename}" if prefix else i.filename
            if name.endswith(".zip"):
                if depth + 1 < ZIP_MAX_DEPTH:
                    walk(zf.read(i), path, depth + 1)
                continue
            try:
                obj = json.loads(zf.read(i).decode("utf-8-sig"))
            except Exception as e:
                docs.append({"_zip_error": f"{path}: не удалось прочитать JSON ({e})"})
                continue
            for o in (obj if isinstance(obj, list) else [obj]):
                if isinstance(o, dict):
                    o = {**o, "_source_name": path}
                    if didox_json_kind(o) == "other":
                        o.update(_didox_pdfs(zf, i.filename))
                docs.append(o)

    def _didox_pdfs(zf, json_name: str) -> dict:
        """PDF произвольного документа рядом с его JSON: «<ID>_original.pdf» — файл как загружен отправителем,
        «<ID>.pdf» — печатная форма Didox со штампом подписей первой страницей."""
        stem = json_name[:-5]
        names = {x.filename: x for x in zf.infolist()}
        out = {}
        for key, name in (("_pdf_original", stem + "_original.pdf"), ("_pdf_stamped", stem + ".pdf")):
            info = names.get(name)
            if info is None:
                continue
            budget["bytes"] += info.file_size
            if budget["bytes"] > ZIP_MAX_BYTES:
                raise ValueError(f"Архив слишком большой (не более {ZIP_MAX_FILES} файлов и 300 МБ в распакованном виде)")
            out[key] = zf.read(info)
        return out

    walk(data, "", 0)
    if not docs:
        raise ValueError("В архиве нет файлов .json")
    return docs


def upsert_primary_from_json(ctx, data: dict, file_id, stats: dict) -> PrimaryDocument | None:
    """Акт/ТТН из JSON роуминга: если документ уже загружен (реестр Didox) — дополняется строками; иначе создаётся."""
    own = ctx.org.inn
    if not data["number"] or not data["date"]:
        raise ValueError("в JSON не найдены номер/дата документа")
    if own not in (data["seller_inn"], data["buyer_inn"]):
        raise ValueError(f"ИНН организации {own} не является ни продавцом, ни покупателем — документ другой организации")
    direction = "out" if data["seller_inn"] == own else "in"
    cp_inn, cp_name = (data["buyer_inn"], data["buyer_name"]) if direction == "out" else (data["seller_inn"], data["seller_name"])
    existing = _existing_primary(ctx, data.get("external_id"), None, data["doc_type"], data["number"], data["date"])
    if existing:
        cp = ctx.db.get(Counterparty, existing.counterparty_id) if existing.counterparty_id else None
        linking.remember_pinfl(ctx, cp, cp_inn, f"ПИНФЛ из документа № {data['number']} (найден по ID в роуминге)")
    else:
        cp, _ = linking.get_or_create_counterparty(ctx, cp_inn, cp_name)
        existing = _existing_primary(ctx, None, cp.id if cp else None, data["doc_type"], data["number"], data["date"])
    cp_id = cp.id if cp else None
    fields = ("name", "unit", "quantity", "price", "amount", "vat_rate", "vat_amount", "total")
    if existing:
        if existing.items:
            stats["primary_existing"] = stats.get("primary_existing", 0) + 1
            return existing
        vals = {k: money(data[k]) for k in ("amount_without_vat", "vat_amount", "total_amount") if data.get(k) is not None}
        if data["doc_type"] == "waybill" and data.get("vat_amount") is None and not existing.vat_amount:
            vals["vat_amount"] = None  # НДС в ТТН не выделен
        if data.get("text") and not existing.text:
            vals["text"] = data["text"]
        if data.get("external_id") and not existing.external_id:
            vals["external_id"] = str(data["external_id"])
        if not existing.contract_id:
            c = _registry_contract(ctx, cp_id, data["contract_number"], data["contract_date"])
            if c:
                vals["contract_id"] = c.id
        ch = audit.apply_changes(existing, vals)
        for it in data["items"]:
            existing.items.append(PrimaryDocumentItem(**{k: it.get(k) for k in fields}))
        ctx.db.flush()
        audit.log(ctx, "update", "primary_document", existing.id, f"Документ № {existing.number}", {**ch, "items": [0, len(data["items"])]},
                  details="Строки добавлены из JSON (документ ранее загружен из реестра Didox)")
        stats["primary_lines_added"] = stats.get("primary_lines_added", 0) + 1
        return existing
    contract = _registry_contract(ctx, cp_id, data["contract_number"], data["contract_date"])
    desc = ["Загружен из JSON (роуминг Didox)"]
    if data["contract_number"] and not contract:
        desc.append(f"договор в документе: № {data['contract_number']}"
                    + (f" от {data['contract_date']:%d.%m.%Y}" if data["contract_date"] else "") + " — в базе не найден, свяжите вручную")
    if data.get("external_id"):
        desc.append(f"ID в роуминге: {data['external_id']}")
    p = PrimaryDocument(organization_id=ctx.org_id, counterparty_id=cp_id, contract_id=contract.id if contract else None,
                        doc_type=data["doc_type"], direction=direction, number=data["number"][:100], date=data["date"],
                        amount_without_vat=money(data["amount_without_vat"]),
                        vat_amount=money(data["vat_amount"]) if data["vat_amount"] is not None else None,
                        total_amount=money(data["total_amount"]), signed=True, description="; ".join(desc), text=data.get("text"),
                        external_id=str(data["external_id"]) if data.get("external_id") else None, file_id=file_id, created_by=ctx.user.id)
    # статус подписи в JSON не передаётся: считается подписанным, как документ, выгруженный из архива подписанных; статус уточняется реестром
    for it in data["items"]:
        p.items.append(PrimaryDocumentItem(**{k: it.get(k) for k in fields}))
    ctx.db.add(p)
    ctx.db.flush()
    audit.log(ctx, "create", "primary_document", p.id, f"Документ № {p.number}",
              audit.snapshot(p, ["doc_type", "number", "date", "total_amount"]), details="Источник: JSON (роуминг Didox)")
    stats["primary_created"] = stats.get("primary_created", 0) + 1
    return p


def import_esf_json(ctx, obj, file_id) -> dict:
    docs = obj if isinstance(obj, list) else [obj]
    stats, errors, ids = {"created": 0, "existing": 0}, [], []
    skipped: list = []
    ids_contracts: list = []
    own = ctx.org.inn
    for i, d in enumerate(docs, 1):
        src = d.pop("_source_name", None) if isinstance(d, dict) else None
        where = src or f"документ {i}"
        try:
            if isinstance(d, dict) and "_zip_error" in d:
                errors.append({"row": i, "error": d["_zip_error"]})
                continue
            kind = didox_json_kind(d)
            if kind in ("act", "waybill"):
                with ctx.db.begin_nested():
                    upsert_primary_from_json(ctx, parse_act_json(d) if kind == "act" else parse_waybill_json(d), file_id, stats)
                continue
            if kind == "other" and src:
                pdf = d.pop("_pdf_original", None) or d.get("_pdf_stamped")
                stamped = d.pop("_pdf_stamped", None)
                if not pdf:
                    stats["other_skipped"] = stats.get("other_skipped", 0) + 1
                    skipped.append({"row": i, "reason": f"{where}: произвольный документ без PDF — не загружен"})
                    continue
                with ctx.db.begin_nested():
                    import_didox_other(ctx, d, pdf, stamped, where, i, stats, skipped, ids_contracts)
                continue
            with ctx.db.begin_nested():  # ошибка в документе откатывает только этот документ
                data = parse_esf_json(d)
                if not data["number"] or not data["date"]:
                    errors.append({"row": i, "error": f"{where}: в JSON не найдены номер/дата ЭСФ (FacturaDoc.FacturaNo / FacturaDate)"})
                    continue
                if own not in (data.get("seller_inn"), data.get("buyer_inn")):
                    errors.append({"row": i, "error": f"{where}: ИНН организации {own} не является ни продавцом, ни покупателем — "
                                                      "ЭСФ другой организации, не загружена"})
                    continue
                st = d.get("status") or d.get("Status") if isinstance(d, dict) else None
                data["esf_status"] = esf_status(st) if st else "unknown"
                data["raw"] = d if isinstance(d, dict) else None
                inv, created = create_invoice_from_parsed(ctx, data, "esf_json", file_id)
                if not created:
                    update_esf_status(ctx, inv, data["esf_status"], "JSON", stats)
                if getattr(inv, "_lines_added", False):
                    stats["lines_added"] = stats.get("lines_added", 0) + 1
                stats["created" if created else "existing"] += 1
                ids.append(inv.id)
        except Exception as e:  # документ с ошибкой не прерывает импорт
            errors.append({"row": i, "error": f"{where}: {e}"})
    b = _batch(ctx, "esf_json", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors, "skipped": skipped, "invoice_ids": ids,
            "contract_ids": ids_contracts}


def registry_doc_kind(dtype: str) -> str:
    """Вид документа из колонки «Документ (тип)» реестра Didox: invoice | act | waybill | other.
    Пустой тип — реестр ЭСФ старого формата (только счета-фактуры)."""
    t = low(dtype)
    if not t or "фактур" in t or "faktura" in t:
        return "invoice"
    if "произвол" in t or "ixtiyoriy" in t:
        return "other"
    if "ттн" in t or "накладн" in t or "yuk xati" in t:
        return "waybill"
    if t.startswith("акт") or " акт" in t or "dalolatnoma" in t:
        return "act"
    return "other"


def parse_contract_ref(text) -> tuple[str | None, object]:
    """«18-2026 от 27.02.2026», «№ 13 B от 26.05.2025», «Публичная оферта от 25.02.2025» → (номер, дата)."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return None, None
    m = re.match(r"^№?\s*(.*?)\s*\bот\s+(\d{1,2}[./]\d{1,2}[./]\d{2,4})\s*$", s, flags=re.I)
    if m:
        return (m.group(1).strip() or None), to_date(m.group(2))
    return s.lstrip("№ ").strip() or None, None


def _registry_contract(ctx, cp_id, cnum, cdate):
    if not cp_id or not cnum:
        return None
    key = norm_docnum(cnum)
    found = [c for c in ctx.db.scalars(select(Contract).where(Contract.organization_id == ctx.org_id, Contract.counterparty_id == cp_id,
                                                              Contract.archived_at.is_(None))) if norm_docnum(c.number) == key]
    if len(found) > 1 and cdate:
        found = [c for c in found if c.date == cdate] or found
    return found[0] if len(found) == 1 else None


def _existing_primary(ctx, external_id, cp_id, doc_type, number, date_) -> PrimaryDocument | None:
    if external_id:
        p = ctx.db.scalar(select(PrimaryDocument).where(PrimaryDocument.organization_id == ctx.org_id, PrimaryDocument.archived_at.is_(None),
                                                       PrimaryDocument.external_id == str(external_id)))
        if p:
            return p
    if not cp_id:
        return None
    return next((p for p in ctx.db.scalars(select(PrimaryDocument).where(
        PrimaryDocument.organization_id == ctx.org_id, PrimaryDocument.counterparty_id == cp_id, PrimaryDocument.doc_type == doc_type,
        PrimaryDocument.date == date_, PrimaryDocument.archived_at.is_(None)))
        if norm_docnum(p.number) == norm_docnum(number)), None)


def _registry_primary(ctx, kind, data, direction, cp, file_id, stats) -> PrimaryDocument | None:
    """Акт / ТТН из реестра Didox → первичный документ (без строк: реестр их не содержит)."""
    doc_type = "act_services" if kind == "act" else "waybill"
    cp_id = cp.id if cp else None
    existing = _existing_primary(ctx, data.get("external_id"), cp_id, doc_type, data["number"], data["date"])
    signed = data["esf_status"] == "signed"
    if existing:
        if existing.signed != signed and data["esf_status"] != "unknown":
            audit.log(ctx, "update", "primary_document", existing.id, f"Документ № {existing.number}",
                      {"signed": [existing.signed, signed]}, details="Статус подписи обновлён по реестру Didox")
            existing.signed = signed
        stats["primary_existing"] += 1
        return existing
    contract = _registry_contract(ctx, cp_id, data["contract_number"], data["contract_date"])
    desc = [f"Загружен из реестра Didox: {data['doc_type_raw']}", f"статус в Didox: {data['status_raw'] or 'не указан'}"]
    if data["contract_number"] and not contract:
        desc.append(f"договор в Didox: № {data['contract_number']}"
                    + (f" от {data['contract_date']:%d.%m.%Y}" if data["contract_date"] else "") + " — в базе не найден, свяжите вручную")
    if data.get("external_id"):
        desc.append(f"ID в роуминге: {data['external_id']}")
    # ТТН в роуминге НДС не содержит: нулевой НДС в реестре означает «не выделен», а не «без НДС»
    vat = None if doc_type == "waybill" and not data["vat_amount"] else money(data["vat_amount"])
    p = PrimaryDocument(organization_id=ctx.org_id, counterparty_id=cp_id, contract_id=contract.id if contract else None,
                        doc_type=doc_type, direction=direction, number=data["number"][:100], date=data["date"],
                        amount_without_vat=money(data["amount_without_vat"]), vat_amount=vat,
                        total_amount=money(data["total_amount"]), signed=signed, description="; ".join(desc),
                        external_id=(data.get("external_id") or None), file_id=file_id, created_by=ctx.user.id)
    ctx.db.add(p)
    ctx.db.flush()
    audit.log(ctx, "create", "primary_document", p.id, f"Документ № {p.number}",
              audit.snapshot(p, ["doc_type", "number", "date", "total_amount", "signed"]), details="Источник: реестр Didox (Excel)")
    stats["primary_created"] += 1
    return p


def import_didox_registry(ctx, rows, file_id) -> dict:
    """Реестр электронных документов Didox (Excel).

    Поддерживаются оба вида выгрузки: с колонками «ИНН продавца/покупателя» и с колонками «Вх/Исх» + «ИНН контрагента».
    Счета-фактуры → ЭСФ (только итоги: строки товаров реестр не содержит), «Акт» → акт оказанных услуг,
    «ТТН» → накладная. Произвольные документы не загружаются (в отчёте — «не обработано»).
    Новые документы со статусом «Удален»/«Отказано» не загружаются; у уже загруженных статус обновляется."""
    hr, roles = find_header(rows, ESF_ROLES, {"num", "date"})
    stats = {"created": 0, "existing": 0, "primary_created": 0, "primary_existing": 0, "other_skipped": 0,
             "status_skipped": 0, "skipped": 0}
    errors, ids, skipped = [], [], []
    own = ctx.org.inn
    for idx in range(hr + 1, len(rows)):
        r = rows[idx]
        num, d = cell(r, roles, "num"), to_date(cell(r, roles, "date"))
        if num is None or str(num).strip() == "" or not d:
            if any(v not in (None, "") for v in r) and idx > hr + 1:
                stats["skipped"] += 1
            continue
        num = re.sub(r"\s+", " ", str(num)).strip()
        dtype_raw = str(cell(r, roles, "doc_type") or "").strip()
        kind = registry_doc_kind(dtype_raw)
        status_raw = str(cell(r, roles, "status") or "").strip()
        st = esf_status(status_raw) if status_raw else "unknown"
        try:
            with ctx.db.begin_nested():  # ошибка в строке откатывает только эту строку
                if kind == "other":
                    stats["other_skipped"] += 1
                    skipped.append({"row": idx + 1, "number": num, "type": dtype_raw, "reason": "произвольный документ — не загружается"})
                    continue
                s_inn, b_inn = norm_inn(cell(r, roles, "seller_inn")), norm_inn(cell(r, roles, "buyer_inn"))
                cp_inn = norm_inn(cell(r, roles, "cp_inn"))
                io = low(cell(r, roles, "io"))
                outgoing = io.startswith("исх") or io.startswith("chiq") or io.startswith("out")
                if not s_inn and not b_inn and cp_inn:
                    s_inn, b_inn = (own, cp_inn) if outgoing else (cp_inn, own)
                if not s_inn and not b_inn:
                    raise ValueError("не указан ИНН контрагента / продавца / покупателя")
                vat_raw = cell(r, roles, "vat")
                no_vat = "без" in low(vat_raw) or "не обл" in low(vat_raw) or "qqssiz" in low(vat_raw)
                base, vat, total = to_number(cell(r, roles, "base")), (0.0 if no_vat else to_number(vat_raw)), to_number(cell(r, roles, "total"))
                if base is None and total is not None:
                    base = total - (vat or 0)
                if total is None and base is not None:
                    total = base + (vat or 0)
                if vat is None and base is not None and total is not None:
                    vat = round(total - base, 2)
                cnum = cell(r, roles, "contract_num")
                cdate = to_date(cell(r, roles, "contract_date"))
                if not cnum and cell(r, roles, "contract"):
                    cnum, cd2 = parse_contract_ref(cell(r, roles, "contract"))
                    cdate = cdate or cd2
                cnum = str(cnum).strip()[:100] if cnum not in (None, "") else None
                rate_raw = low(cell(r, roles, "vat_rate"))
                if no_vat or "без" in rate_raw or "не обл" in rate_raw:
                    rate = None
                elif rate_raw:
                    rate = to_number(re.sub(r"[^\d.,]", "", rate_raw))
                else:
                    rate = round((vat or 0) / base * 100, 2) if base else None
                cp_name = cell(r, roles, "cp")
                name_seller = cell(r, roles, "seller") or (cp_name if s_inn != own else None)
                name_buyer = cell(r, roles, "buyer") or (cp_name if b_inn != own else None)
                ext = cell(r, roles, "id")
                data = {"number": num, "date": d, "seller_inn": s_inn, "buyer_inn": b_inn,
                        "seller_name": name_seller, "buyer_name": name_buyer, "contract_number": cnum, "contract_date": cdate,
                        "external_id": str(ext).strip() if ext not in (None, "") else None, "esf_status": st,
                        "doc_type_raw": dtype_raw, "status_raw": status_raw,
                        "amount_without_vat": base, "vat_amount": vat, "total_amount": total}
                if kind in ("act", "waybill"):
                    direction = "out" if s_inn == own else "in"
                    if st in ("rejected", "cancelled"):
                        stats["status_skipped"] += 1
                        skipped.append({"row": idx + 1, "number": num, "type": dtype_raw, "reason": f"статус «{status_raw}» — не загружается"})
                        continue
                    other = (b_inn, name_buyer) if direction == "out" else (s_inn, name_seller)
                    cp, _ = linking.get_or_create_counterparty(ctx, other[0], other[1])
                    _registry_primary(ctx, kind, data, direction, cp, file_id, stats)
                    continue
                dtype = low(dtype_raw)
                data["kind"] = ("corrective" if any(w in dtype for w in ("исправ", "tuzat", "корректир")) else
                                ("additional" if "дополн" in dtype else "standard"))
                # в реестре нет строк: одна обобщённая строка с итогами (сверка арифметики), предмет не проверяется
                data["items"] = [{"position": 1, "name": "Итого по реестру Didox (товарные строки не выгружены)", "quantity": None,
                                  "price": None, "amount": base, "vat_rate": rate, "vat_amount": vat, "total": total}]
                existing = _existing_invoice(ctx, s_inn, num, d, data["external_id"])
                if (existing and st in ("rejected", "cancelled") and existing.external_id and data["external_id"]
                        and existing.external_id != data["external_id"]):
                    # другой документ в роуминге с тем же номером (удалённая/отказанная копия) — действующую ЭСФ не трогаем
                    stats["status_skipped"] += 1
                    skipped.append({"row": idx + 1, "number": num, "type": dtype_raw or "ЭСФ",
                                    "reason": f"статус «{status_raw}», другой ID в роуминге; ЭСФ с тем же номером уже загружена — не изменена"})
                    continue
                if not existing and st in ("rejected", "cancelled"):
                    stats["status_skipped"] += 1
                    skipped.append({"row": idx + 1, "number": num, "type": dtype_raw or "ЭСФ", "reason": f"статус «{status_raw}» — не загружается"})
                    continue
                inv, created = create_invoice_from_parsed(ctx, data, "didox_excel", file_id)
                if not created:
                    update_esf_status(ctx, inv, st, "реестр Excel", stats)
                stats["created" if created else "existing"] += 1
                ids.append(inv.id)
        except Exception as e:
            errors.append({"row": idx + 1, "error": str(e)})
    stats = {k: v for k, v in stats.items() if v or k in ("created", "existing")}
    b = _batch(ctx, "didox_excel", file_id, stats, errors)
    return {"batch_id": b.id, "stats": stats, "errors": errors, "invoice_ids": ids, "skipped": skipped[:500]}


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


def _didox_parties(d: dict) -> list[tuple[str, str | None]]:
    """Стороны произвольного документа Didox: (ИНН/ПИНФЛ, наименование). seller/buyer здесь — отправитель и получатель,
    а не роли по договору."""
    out = []
    for tin_key, obj_key in (("sellertin", "seller"), ("buyertin", "buyer")):
        if d.get(tin_key):
            out.append((str(d[tin_key]), (d.get(obj_key) or {}).get("name")))
    if isinstance(d.get("owner"), dict) and d["owner"].get("tin"):
        out.append((str(d["owner"]["tin"]), d["owner"].get("name")))
    for c in d.get("clients") or []:
        if isinstance(c, dict) and c.get("tin"):
            out.append((str(c["tin"]), c.get("name")))
    return out


def import_didox_other(ctx, d: dict, pdf: bytes, stamped: bytes | None, where: str, row: int, stats: dict, skipped: list,
                       contract_ids: list):
    """Произвольный документ архива Didox. Договор создаётся в статусе «Проект» — бухгалтер проверяет поля и подтверждает его;
    остальные документы (счета на оплату, письма, акты сверки) не загружаются и перечисляются в отчёте импорта."""
    from app.services import parsing, storage
    from app.services.contract_store import CONTRACT_FIELDS, create_contract
    from app.services.extraction import extract, pdf_first_page_text

    def skip(reason: str, stat: str = "other_skipped"):
        stats[stat] = stats.get(stat, 0) + 1
        skipped.append({"row": row, "reason": f"{where}: {reason}"})

    doc = d.get("document") or {}
    title = " ".join(x for x in (doc.get("documentname"), f"№ {doc['documentno']}" if doc.get("documentno") else None,
                                 f"от {doc['documentdate']}" if doc.get("documentdate") else None) if x) or "без номера"
    own = ctx.org.inn
    parties = _didox_parties(d)
    if own not in {norm_inn(t) or t for t, _ in parties}:
        skip(f"документ «{title}»: ИНН организации {own} не является стороной — не загружен")
        return
    body = extract(pdf, "document.pdf")
    stamp_text = pdf_first_page_text(stamped) if stamped and stamped is not pdf else body.text
    stamp = parsing.didox_stamp(stamp_text)
    kind = parsing.classify(body.text)
    if kind != "contract":
        skip(f"{parsing.DOC_KIND_TITLES.get(kind, kind)} «{title}» — не договор, не загружен")
        return
    if stamp and (stamp["refused"] or stamp["cancelled"]):
        what = "отказан" if stamp["refused"] else "отменён"
        skip(f"договор «{title}» в Didox {what} (по штампу печатной формы) — не загружен", "status_skipped")
        return
    cp_tin, cp_name = next(((t, n) for t, n in parties if (norm_inn(t) or t) != own), (None, None))
    didox_own_name = next((n for t, n in parties if (norm_inn(t) or t) == own and n), None)
    p = parsing.parse_contract(body.text, own, ctx.org.name, own_aliases=[didox_own_name] if didox_own_name else None,
                               counterparty_name=cp_name)
    number = p.get("number") or str(doc.get("documentno") or "").strip()
    date_ = p.get("date") or to_date(doc.get("documentdate"))
    if not number:
        skip(f"договор «{title}»: номер не найден ни в JSON, ни в тексте — загрузите его вручную")
        return
    cp_tin = cp_tin or p.get("counterparty_inn")
    cp = None
    if cp_tin and len(digits(cp_tin)) == 14 and not linking.find_counterparty(ctx, cp_tin):
        # ИП: в Didox — ПИНФЛ, в тексте договора — 9-значный ИНН. Единственный «чужой» ИНН из текста — ИНН контрагента
        text_inns = {x["inn"] for x in p.get("inns") or [] if x["inn"] != own and len(x["inn"]) == 9}
        if len(text_inns) == 1:
            cp, _ = linking.get_or_create_counterparty(ctx, text_inns.pop(), cp_name)
            linking.remember_pinfl(ctx, cp, cp_tin, f"договор Didox {title}: ПИНФЛ в Didox, ИНН в тексте договора")
    if cp is None:
        cp, _ = linking.get_or_create_counterparty(ctx, cp_tin, cp_name) if cp_tin else (None, False)
        if cp and len(digits(cp_tin)) == 14:
            linking.remember_pinfl(ctx, cp, cp_tin, f"договор Didox {title}")
    exists = next((c for c in ctx.db.scalars(select(Contract).where(Contract.organization_id == ctx.org_id,
                                                                     Contract.archived_at.is_(None),
                                                                     Contract.counterparty_id == (cp.id if cp else None)))
                   if norm_docnum(c.number) == norm_docnum(number)), None)
    if exists:
        stats["contracts_existing"] = stats.get("contracts_existing", 0) + 1
        return
    f = storage.save_bytes(ctx, pdf, f"Договор {number}.pdf"[:200], "application/pdf", allow_existing=True)
    if not f.extraction_method:
        f.extracted_text, f.extraction_method, f.extraction_error = body.text, body.method, body.error
        f.doc_type_guess = "contract"
    warnings = list(p.get("warnings") or [])
    warnings.insert(0, "Договор загружен из архива Didox автоматически — проверьте поля и переведите в статус «Действует».")
    if stamp is None:
        warnings.append("В архиве нет печатной формы со штампом подписей Didox — статус подписания не определён.")
    elif own not in stamp["signer_inns"]:
        warnings.append("По штампу Didox организация договор не подписывала (подписи только контрагента).")
    elif len(stamp["signer_inns"]) < 2:
        warnings.append("По штампу Didox договор подписан только одной стороной.")
    if p.get("number") and doc.get("documentno") and norm_docnum(p["number"]) != norm_docnum(str(doc["documentno"])):
        warnings.append(f"Номер в тексте договора ({p['number']}) отличается от номера в карточке Didox ({doc['documentno']}).")
    fields = {k: p[k] for k in CONTRACT_FIELDS if p.get(k) is not None}
    fields.update(number=str(number)[:100], date=date_, status="draft", file_id=f.id, counterparty_id=cp.id if cp else None)
    fields.setdefault("direction", "purchase")  # если роль не определена, в предупреждениях есть просьба указать вручную
    extracted = {k: v for k, v in p.items() if k not in ("clauses", "evidence")}
    extracted.update(warnings=warnings, didox={"document_id": d.get("documentid"), "stamp": stamp})
    fields["extracted"] = _jsonable(extracted)
    c = create_contract(ctx, fields, audit_details=f"Импорт из архива Didox: {title}")
    stats["contracts_created"] = stats.get("contracts_created", 0) + 1
    contract_ids.append(c.id)


def _jsonable(v):
    import datetime as _dt

    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v.isoformat()
    return v
