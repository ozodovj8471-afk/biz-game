"""Пакетная загрузка файлов договоров и первичных документов (PDF/DOCX/сканы).

Тип каждого файла определяется по заголовку (или задаётся), контрагент — по ИНН в тексте.
Договор создаётся в статусе «Проект» и требует подтверждения бухгалтером; акт/накладная — привязывается к договору
по номеру из текста. Доп. соглашения в пакете не применяются: они меняют условия договора — их проверяют в форме ДС."""
from sqlalchemy import select

from app.core import audit
from app.models import Contract, PrimaryDocument, StoredFile
from app.services import linking, parsing, storage
from app.services.extraction import extract
from app.services.normalize import money, norm_docnum

PRIMARY = ("act_services", "act_works", "waybill", "acceptance_act")
MAX_FILES = 100


def _file(ctx, data: bytes, name: str, mime: str | None) -> tuple[StoredFile, bool]:
    try:
        return storage.save_bytes(ctx, data, name, mime), False
    except storage.DuplicateFile as e:
        return e.existing, True


def process(ctx, data: bytes, name: str, mime: str | None = None, kind: str | None = None) -> dict:
    """Один файл → {"file", "status": created|existing|skipped|error, "doc_type", "object", "message", "warnings"}."""
    out = {"file": name, "status": "skipped", "doc_type": None, "object": None, "message": "", "warnings": []}
    f, dup = _file(ctx, data, name, mime)
    if not f.extraction_method:
        res = extract(data, name)
        f.extracted_text, f.extraction_method, f.extraction_error = res.text, res.method, res.error
    text = f.extracted_text or ""
    if not text.strip():
        out["message"] = "Текст не извлечён" + (f": {f.extraction_error}" if f.extraction_error else "") + " — загрузите через форму"
        return out
    stamp_txt, body = parsing.split_didox_stamp(text)
    stamp = parsing.didox_stamp(text) if stamp_txt else None
    guess = parsing.classify(body, name)
    kind = kind or guess
    f.doc_type_guess = kind
    out["doc_type"] = parsing.DOC_KIND_TITLES.get(kind, kind)
    if kind != guess and guess != "unknown":
        out["warnings"].append(f"По заголовку документ похож на «{parsing.DOC_KIND_TITLES.get(guess, guess)}».")
    if stamp and (stamp["refused"] or stamp["cancelled"]):
        out["message"] = "По штампу Didox документ " + ("отказан" if stamp["refused"] else "отменён") + " — не загружен"
        return out
    if kind == "contract":
        return _contract(ctx, f, body, stamp, out)
    if kind in PRIMARY:
        return _primary(ctx, f, body, kind, stamp, out)
    if kind == "supplement":
        out["message"] = "Доп. соглашение меняет условия договора — загрузите его в разделе «Доп. соглашения» и проверьте изменения"
    else:
        out["message"] = f"Тип «{out['doc_type']}» пакетно не загружается" + (" (файл уже был загружен)" if dup else "")
    return out


def _counterparty(ctx, inn, name=None):
    cp, _ = linking.get_or_create_counterparty(ctx, inn, name) if inn else (None, False)
    return cp


def _contract(ctx, f, body, stamp, out) -> dict:
    from app.services.contract_store import CONTRACT_FIELDS, create_contract
    from app.services.importers import _jsonable

    p = parsing.parse_contract(body, ctx.org.inn, ctx.org.name)
    cp = _counterparty(ctx, p.get("counterparty_inn"), p.get("counterparty_name"))
    if not cp:
        out["message"] = "ИНН контрагента в тексте не найден — загрузите договор через форму и выберите контрагента"
        return out
    if not p.get("number") or not p.get("date"):
        out["message"] = "Номер или дата договора не распознаны — загрузите договор через форму"
        return out
    same = [c for c in ctx.db.scalars(select(Contract).where(Contract.organization_id == ctx.org_id, Contract.counterparty_id == cp.id,
                                                             Contract.archived_at.is_(None)))
            if norm_docnum(c.number) == norm_docnum(p["number"])]
    if same:
        out.update(status="existing", object={"type": "contract", "id": same[0].id},
                   message=f"Договор № {same[0].number} с этим контрагентом уже есть в базе")
        return out
    warnings = ["Договор загружен пакетно — проверьте поля и подтвердите договор (статус «Действует»)."] + list(p.get("warnings") or [])
    if stamp is not None and ctx.org.inn not in stamp["signer_inns"]:
        warnings.append("По штампу Didox организация договор не подписывала.")
    if not p.get("direction"):
        warnings.append("Роль организации (заказчик/исполнитель) не определена — укажите направление договора.")
    fields = {k: p[k] for k in CONTRACT_FIELDS if p.get(k) is not None}
    fields.update(number=str(p["number"])[:100], date=p["date"], status="draft", file_id=f.id, counterparty_id=cp.id)
    fields.setdefault("direction", "purchase")
    extracted = {k: v for k, v in p.items() if k not in ("clauses",)}
    extracted.update(warnings=warnings, didox={"stamp": stamp} if stamp else None)
    fields["extracted"] = _jsonable(extracted)
    c = create_contract(ctx, fields, audit_details=f"Пакетная загрузка: {f.original_name}")
    out.update(status="created", object={"type": "contract", "id": c.id}, warnings=out["warnings"] + warnings[1:],
               message=f"Договор № {c.number} от {c.date:%d.%m.%Y} — {cp.name} (проект, требует подтверждения)")
    return out


def _primary(ctx, f, body, kind, stamp, out) -> dict:
    p = parsing.parse_primary(body, kind)
    inn = next((x["inn"] for x in p.get("inns", []) if x["inn"] != ctx.org.inn), None)
    cp = _counterparty(ctx, inn)
    if not cp:
        out["message"] = "ИНН контрагента в тексте не найден — загрузите документ через форму"
        return out
    if not p.get("number") or not p.get("date"):
        out["message"] = "Номер или дата документа не распознаны — загрузите документ через форму"
        return out
    from app.services.importers import _existing_primary

    ex = _existing_primary(ctx, None, cp.id, kind, p["number"], p["date"])
    if ex:
        out.update(status="existing", object={"type": "primary_document", "id": ex.id},
                   message=f"Документ № {ex.number} от {ex.date:%d.%m.%Y} уже есть в базе")
        return out
    contract = None
    if p.get("contract_number"):
        cands = [c for c in ctx.db.scalars(linking.contracts_query(ctx).where(Contract.counterparty_id == cp.id))
                 if parsing.same_number(c.number, p["contract_number"])]
        contract = cands[0] if len(cands) == 1 else None
        if not contract:
            out["warnings"].append(f"Договор № {p['contract_number']} из документа в базе " +
                                   ("не найден" if not cands else "найден несколько раз") + " — свяжите вручную.")
    own_is_seller = any(x["inn"] == ctx.org.inn and x.get("role") == "seller" for x in p.get("inns", []))
    total, vat = p.get("total_amount"), p.get("vat_amount")
    if stamp is not None:
        signed, sign_note = ctx.org.inn in stamp["signer_inns"], "статус подписи — по штампу Didox"
    else:
        signed, sign_note = True, "подпись по файлу системой не проверялась"
        out["warnings"].append("Подпись документа системой не проверялась — отметьте, если документ не подписан.")
    if total is None:
        out["warnings"].append("Сумма документа не распознана — укажите её в карточке документа.")
    d = PrimaryDocument(organization_id=ctx.org_id, counterparty_id=cp.id, contract_id=contract.id if contract else None,
                        doc_type=kind, direction="out" if own_is_seller else "in", number=str(p["number"])[:100], date=p["date"],
                        amount_without_vat=money(total - (vat or 0)) if total is not None else None,
                        vat_amount=money(vat) if vat is not None else None, total_amount=money(total) if total is not None else None,
                        signed=signed, description=f"Пакетная загрузка: {f.original_name}; {sign_note}", text=body,
                        file_id=f.id, created_by=ctx.user.id)
    ctx.db.add(d)
    ctx.db.flush()
    audit.log(ctx, "create", "primary_document", d.id, f"Документ № {d.number}",
              audit.snapshot(d, ["doc_type", "number", "date", "total_amount", "signed"]), details=f"Пакетная загрузка: {f.original_name}")
    out.update(status="created", object={"type": "primary_document", "id": d.id},
               message=f"{parsing.DOC_KIND_TITLES.get(kind, kind).capitalize()} № {d.number} от {d.date:%d.%m.%Y} — {cp.name}"
                       + (f", договор № {contract.number}" if contract else ""))
    return out
