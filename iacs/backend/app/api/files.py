"""Загрузка файла и предварительный анализ: тип документа, извлечённые поля, найденный контрагент.

Результат — предложение для формы. Документ создаётся только после подтверждения пользователем.
"""
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.api.common import to_dict
from app.core import audit
from app.core.deps import OrgContext, org_reader, org_writer
from app.models import StoredFile
from app.services import linking, parsing, storage
from app.services.extraction import extract

router = APIRouter(prefix="/files", tags=["files"])


def analyze_text(ctx, text: str, filename: str, kind: str | None, data=None) -> dict:
    guess = parsing.classify(text, filename)
    kind = kind or guess
    own = ctx.org.inn
    out: dict = {"doc_type": kind, "doc_type_title": parsing.DOC_KIND_TITLES.get(kind, kind)}
    if guess != kind and guess != "unknown":
        out["type_warning"] = (f"По заголовку документ похож на «{parsing.DOC_KIND_TITLES.get(guess, guess)}», "
                               f"а не на «{parsing.DOC_KIND_TITLES.get(kind, kind)}». Проверьте, тот ли файл загружен.")
    stamp = parsing.didox_stamp(text)
    if stamp:
        out["didox_stamp"] = stamp
        if stamp["refused"] or stamp["cancelled"]:
            out["type_warning"] = ((out.get("type_warning") or "") + " По штампу Didox документ "
                                   + ("отказан" if stamp["refused"] else "отменён") + " — проверьте, действует ли он.").strip()
    if kind == "contract":
        p = parsing.parse_contract(text, own, ctx.org.name)
        p.pop("clauses", None)
        out["fields"] = p
        inn = p.get("counterparty_inn")
    elif kind == "supplement":
        p = parsing.parse_supplement(text)
        p.pop("clauses", None)
        out["fields"] = p
        inn = next((x["inn"] for x in parsing.find_inns(text) if x["inn"] != own), None)
        if p.get("contract_number"):
            cands = [c for c in ctx.db.scalars(linking.contracts_query(ctx))
                     if parsing.same_number(c.number, p["contract_number"])]
            out["contract_candidates"] = [{"id": c.id, "number": c.number, "date": c.date} for c in cands]
    elif kind == "invoice":
        p = parsing.parse_esf_json(data) if isinstance(data, dict) else parsing.parse_esf_text(text)
        out["fields"] = p
        inn = p.get("seller_inn") if p.get("seller_inn") != own else p.get("buyer_inn")
    elif kind in ("act_services", "act_works", "waybill", "acceptance_act", "specification"):
        p = parsing.parse_primary(text, kind)
        out["fields"] = p
        inn = next((x["inn"] for x in p.get("inns", []) if x["inn"] != own), None)
        if p.get("contract_number"):
            cands = [c for c in ctx.db.scalars(linking.contracts_query(ctx)) if parsing.same_number(c.number, p["contract_number"])]
            out["contract_candidates"] = [{"id": c.id, "number": c.number, "date": c.date} for c in cands]
    else:
        out["fields"] = {"inns": parsing.find_inns(text)}
        inn = next((x["inn"] for x in parsing.find_inns(text) if x["inn"] != own), None)
    cp = linking.find_counterparty(ctx, inn) if inn else None
    out["counterparty_inn"] = inn
    out["counterparty"] = {"id": cp.id, "name": cp.name, "inn": cp.inn} if cp else None
    if not inn:
        out["warning"] = "ИНН контрагента не распознан — выберите контрагента вручную"
    elif not cp:
        out["warning"] = f"Контрагент с ИНН {inn} не найден в базе — будет создана новая карточка"
    return out


@router.post("/analyze")
async def upload_and_analyze(file: UploadFile = File(...), kind: str | None = Form(None), use_ai: bool = Form(False),
                             ctx: OrgContext = Depends(org_writer)):
    try:
        f, data = await storage.save_upload(ctx, file)
        duplicate = None
    except storage.DuplicateFile as e:
        f, data = e.existing, storage.read_bytes(e.existing)
        duplicate = {"file_id": f.id, "uploaded_at": f.uploaded_at, "name": f.original_name}
    if not f.extraction_method:
        res = extract(data, f.original_name)
        f.extracted_text, f.extraction_method, f.extraction_error = res.text, res.method, res.error
        parsed_data = res.data
    else:
        parsed_data = json.loads(f.extracted_text) if f.extraction_method == "json" else None
    out = analyze_text(ctx, f.extracted_text or "", f.original_name, kind, parsed_data)
    if out["doc_type"] in ("specification", "contract", "supplement"):
        # таблица цен (спецификация, приложение, п. «Наименование и цена товара») — предложение для формы спецификации
        from app.services.extraction import extract_tables
        from app.services.price_items import find_prices

        out["prices"] = find_prices(f.extracted_text or "", extract_tables(data, f.original_name))
    f.doc_type_guess = out["doc_type"]
    if not duplicate:
        audit.log(ctx, "upload", "file", f.id, f.original_name, {"sha256": [None, f.sha256]},
                  details=f"Тип: {out['doc_type']}; извлечение: {f.extraction_method}")
    if use_ai:
        from app.services.ai import AiService, AiUnavailable

        try:
            out["ai"] = AiService(ctx.db, ctx.org_id).extract_document(f.extracted_text or "", out["doc_type"])
        except AiUnavailable as e:
            out["ai_error"] = str(e)
    ctx.db.commit()
    return {"file": to_dict(f, exclude={"extracted_text", "storage_path"}), "duplicate": duplicate,
            "text_preview": (f.extracted_text or "")[:5000], "extraction_error": f.extraction_error, **out}


@router.get("/{file_id}")
def download(file_id: int, ctx: OrgContext = Depends(org_reader)):
    f = ctx.get(StoredFile, file_id)
    try:
        data = storage.read_bytes(f)
    except FileNotFoundError:
        raise HTTPException(410, "Файл отсутствует в хранилище — восстановите из резервной копии")
    from urllib.parse import quote

    return Response(data, media_type=f.mime or "application/octet-stream",
                    headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(f.original_name)}"})


@router.get("/{file_id}/text")
def file_text(file_id: int, ctx: OrgContext = Depends(org_reader)):
    f = ctx.get(StoredFile, file_id)
    return {"id": f.id, "name": f.original_name, "method": f.extraction_method, "error": f.extraction_error, "text": f.extracted_text}


@router.post("/batch")
def batch_upload(files: list[UploadFile] = File(...), kind: str | None = Form(None), ctx: OrgContext = Depends(org_writer)):
    """Пакетная загрузка договоров и актов/накладных. Каждый файл обрабатывается отдельно: ошибка одного не мешает остальным.
    Обработчик синхронный — FastAPI выполняет его в пуле потоков, OCR сканов не блокирует остальные запросы."""
    from app.services import batch_upload as bu

    if len(files) > bu.MAX_FILES:
        raise HTTPException(400, f"За один раз — не больше {bu.MAX_FILES} файлов")
    if kind and kind not in ("contract",) + bu.PRIMARY:
        raise HTTPException(400, "Пакетно загружаются договоры, акты и накладные")
    results = []
    for up in files:
        data = up.file.read()
        name = up.filename or "file"
        try:
            with ctx.db.begin_nested():
                results.append(bu.process(ctx, data, name, up.content_type, kind))
        except HTTPException as e:
            results.append({"file": name, "status": "error", "message": str(e.detail), "warnings": []})
        except Exception as e:  # noqa: BLE001 — файл не должен ронять весь пакет
            results.append({"file": name, "status": "error", "message": f"Ошибка обработки: {e}", "warnings": []})
    audit.log(ctx, "import", "file", None, f"Пакетная загрузка: {len(files)} файл(ов)", None,
              details="; ".join(f"{r['file']}: {r['status']}" for r in results)[:2000])
    ctx.db.commit()
    stats: dict = {}
    for r in results:
        stats[r["status"]] = stats.get(r["status"], 0) + 1
    return {"stats": stats, "results": results}
