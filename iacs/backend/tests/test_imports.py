"""Импорт: реестр ЭСФ Didox (Excel), банковская выписка, справочники 1С, ОСВ; сравнение редакций договора."""
import io

from openpyxl import Workbook

from conftest import FIXTURES, next_inn


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def upload(api, kind, rows, name="f.xlsx", **form):
    return api.post(f"/imports/{kind}", files={"file": (name, xlsx(rows), "application/vnd.ms-excel")}, data=form)


def test_1c_counterparties_contracts_and_didox(org):
    api, o = org
    s1, s2 = next_inn(), next_inn()
    r = upload(api, "counterparties", [["Выгрузка из 1С"], ["Наименование", "ИНН", "Расчетный счет", "МФО"],
                                       ["ООО «Первый»", s1, "20208000100000000001", "00450"], ["ООО «Второй»", s2, "", ""],
                                       ["Без ИНН", "12", "", ""]])
    assert r["stats"]["created"] == 2 and len(r["errors"]) == 1
    r = upload(api, "contracts", [["Номер договора", "Дата", "ИНН контрагента", "Контрагент", "Сумма", "Валюта", "Срок действия", "Предмет"],
                                  ["7/2026", "15.01.2026", s1, "ООО «Первый»", "56 000 000", "UZS", "31.12.2026", "Поставка канцтоваров"]])
    assert r["stats"]["created"] == 1, r
    r = upload(api, "didox_registry", [["Реестр входящих документов"],
                                       ["№", "Номер документа", "Дата документа", "ИНН продавца", "Продавец", "ИНН покупателя",
                                        "Договор", "Стоимость поставки", "Сумма НДС", "Стоимость поставки с учетом НДС", "Статус"],
                                       [1, "F-101", "20.02.2026", s1, "ООО «Первый»", o["inn"], "№ 7/2026 от 15.01.2026",
                                        "10 000 000", "1 200 000", "11 200 000", "Подписан"],
                                       [2, "F-102", "21.02.2026", s2, "ООО «Второй»", o["inn"], "", "5 000 000", "600 000", "5 600 000",
                                        "Ожидает вашей подписи"],
                                       [3, "F-103", "22.02.2026", s2, "ООО «Второй»", o["inn"], "", "1 000 000", "120 000", "1 120 000",
                                        "Отклонен"]])
    assert r["stats"]["created"] == 2 and r["stats"]["status_skipped"] == 1, r  # новая отклонённая ЭСФ не загружается
    # файл без распознаваемой шапки — понятная ошибка, ничего не создаётся
    api.post("/imports/didox_registry", files={"file": ("bad.xlsx", xlsx([["x"]]), "application/vnd.ms-excel")}, expect=400)
    q = api.post("/invoices/verify-pending")
    assert q["checked"] == 2
    d = api.get("/dashboard")
    assert d["invoices_in"] == 2 and d["invoices_without_contract"] == 1
    # повторный реестр: F-101 отклонена в Didox — статус у уже загруженной ЭСФ обновляется, проверка даёт КРАСНЫЙ
    r = upload(api, "didox_registry", [["Номер документа", "Дата документа", "ИНН продавца", "ИНН покупателя", "Сумма с НДС", "Статус"],
                                       ["F-101", "20.02.2026", s1, o["inn"], "11 200 000", "Отклонен"]])
    assert r["stats"]["existing"] == 1, r
    lst = api.get("/invoices")
    lst = lst["items"] if isinstance(lst, dict) else lst
    inv = [i for i in lst if i["number"] == "F-101"][0]
    assert inv["esf_status"] == "rejected"
    api.post(f"/invoices/{inv['id']}/verify", {})
    inv = api.get(f"/invoices/{inv['id']}")
    assert inv["invoice"]["verification_status"] == "red"
    rep = api.get("/reports/invoices_without_contract")
    assert len(rep["rows"]) == 1


def test_bank_statement_and_osv(org):
    api, o = org
    s = next_inn()
    api.post("/counterparties", {"inn": s, "name": "ООО «Поставщик»"})
    r = upload(api, "bank_statement", [["Выписка по счёту"], ["Дата", "№ документа", "ИНН", "Наименование", "Дебет", "Кредит", "Назначение платежа"],
                                       ["05.03.2026", "15", s, "ООО «Поставщик»", "11 200 000", "", "Оплата по сч/ф F-1 по дог. 1"],
                                       ["06.03.2026", "16", "", "Банк", "50 000", "", "Комиссия банка"],
                                       ["07.03.2026", "3", s, "ООО «Поставщик»", "", "1 000 000", "Возврат"]])
    assert r["stats"]["created"] == 3, r
    pays = api.get("/payments")
    items = pays if isinstance(pays, list) else pays["items"]
    dirs = sorted(p["direction"] for p in items)
    assert dirs == ["incoming", "outgoing", "outgoing"]
    r = upload(api, "osv", [["Оборотно-сальдовая ведомость по счёту 6010"],
                            ["Контрагент", "Сальдо на начало Дт", "Кт", "Обороты Дт", "Кт", "Сальдо на конец Дт", "Кт"],
                            ["ООО «Поставщик»", 0, 0, 11_200_000, 11_200_000, 0, 0], ["Итого", 0, 0, 1, 1, 0, 0]], period="2026-03")
    assert r["stats"]["created"] == 1, r
    api.get("/reports/osv_reconciliation")


def test_contract_redactions_compare(org):
    api, o = org
    text = (FIXTURES / "contract_consulting.txt").read_text()
    f1 = api.post("/files/analyze", files={"file": ("v1.txt", text.encode(), "text/plain")})
    cid = api.post("/contracts", {"counterparty_inn": "301234567", "number": "15/К-2026", "date": "2026-01-10",
                                  "file_id": f1["file"]["id"], "amount": 120_000_000})["id"]
    v2 = text.replace("10 (десяти) банковских дней", "30 (тридцати) банковских дней")
    f2 = api.post("/files/analyze", files={"file": ("v2.txt", v2.encode(), "text/plain")})
    api.post(f"/contracts/{cid}/redactions", {"file_id": f2["file"]["id"], "label": "Редакция поставщика"})
    reds = api.get(f"/contracts/{cid}")["redactions"]
    assert len(reds) == 2
    cmp = api.get(f"/contracts/{cid}/compare", params={"a": reds[0]["id"], "b": reds[1]["id"]})
    assert any("2.2" in str(x) for x in cmp["changed"]), cmp


def test_didox_registry_then_json_adds_lines(org):
    """Реестр Excel без строк: нет ложного «несоответствия предмету»; JSON той же ЭСФ дополняет строки без дубля."""
    import json as _json
    api, o = org
    s = next_inn()
    api.post("/contracts", {"counterparty_inn": s, "number": "9/2026", "date": "2026-01-10", "subject": "Поставка цемента",
                            "subject_type": "goods", "amount": 50_000_000, "valid_to": "2026-12-31"})
    upload(api, "didox_registry", [["Номер документа", "Дата документа", "ИНН продавца", "Продавец", "ИНН покупателя", "Договор",
                                    "Стоимость поставки", "Сумма НДС", "Стоимость поставки с учетом НДС", "Статус"],
                                   ["Z-1", "20.02.2026", s, "ООО «Цемент»", o["inn"], "№ 9/2026 от 10.01.2026",
                                    "10 000 000", "1 200 000", "11 200 000", "Подписан"]])
    inv = [i for i in api.get("/invoices") if i["number"] == "Z-1"][0]
    api.post(f"/invoices/{inv['id']}/verify", {"use_ai": False})
    codes = {f["code"] for f in api.get(f"/invoices/{inv['id']}")["latest_run"]["findings"]}
    assert "lines_not_loaded" in codes and "subject_mismatch" not in codes, codes
    doc = {"FacturaDoc": {"FacturaNo": "Z-1", "FacturaDate": "2026-02-20"}, "SellerTin": s, "BuyerTin": o["inn"],
           "ProductList": {"Products": [{"OrdNo": 1, "Name": "Цемент М400", "Count": 200, "Summa": 50000, "DeliverySum": 10000000,
                                         "VatRate": 12, "VatSum": 1200000, "DeliverySumWithVat": 11200000}]}}
    r = api.post("/invoices/upload", files={"file": ("z1.json", _json.dumps(doc).encode(), "application/json")})
    assert r["stats"].get("lines_added") == 1 and r["invoice_ids"] == [inv["id"]], r
    d = api.get(f"/invoices/{inv['id']}")
    assert len(d["items"]) == 1 and d["items"][0]["name"] == "Цемент М400" and d["invoice"]["esf_status"] == "signed"
    api.post(f"/invoices/{inv['id']}/verify", {"use_ai": False})
    codes = {f["code"] for f in api.get(f"/invoices/{inv['id']}")["latest_run"]["findings"]}
    assert "lines_not_loaded" not in codes and "subject_mismatch" not in codes, codes


def test_didox_registry_inout_format(org):
    """Формат «Реестр электронных документов» Didox: Вх/Исх + ИНН контрагента, двухстрочная шапка, разные типы документов."""
    api, o = org
    a, b = next_inn(), next_inn()
    api.post("/counterparties", {"inn": a, "name": "OOO ALFA"})
    head = ["№", "Вх/Исх", "Статус", "Документ (тип)", "Договор (№ от)", "Наименование контрагента", "ИНН контрагента",
            "Номер документа", "Дата документа", "Сумма без НДС", "Сумма НДС", "Сумма с НДС", "ID у роуминга", "Дов. лицо", "Перечень товаров"]
    sub = [None] * 14 + ["Наименование товаров, услуг", "Ед. изм.", "Кол-во"]
    rows = [head, sub,
            [1, "Вх.", "Подписан", "Счет-фактура без акта", "18-2026 от 27.02.2026", "OOO ALFA", a, "18-2026/6 ", "2026-11-23",
             1000000.0, 120000.0, 1120000.0, "abc123"],
            [2, "Вх.", "Подписан", "Акт", "18-2026 от 27.02.2026", "OOO ALFA", a, "18-2026/6", "2026-11-23", 1000000.0, 120000.0, 1120000.0, None],
            [3, "Вх.", "Подписан", "Счет-фактура без акта", "Публичная оферта от 25.02.2025", "OOO BETA", b, "77", "2026-11-20",
             500000.0, "без НДС", 500000.0, "def456"],
            [4, "Вх.", "Подписан", "ТТН (новый)", "910 от 11.07.2025", "OOO BETA", b, "4455", "2025-07-14", 300000.0, "без НДС", None, "ttn1"],
            [5, "Вх.", "Ожидает вашей подписи", "Произвольный документ", None, "OOO BETA", b, "362", "2026-12-12", None, "без НДС", None, None],
            [6, "Вх.", "Удален", "Счет-фактура без акта", None, "OOO BETA", b, "78", "2026-11-03", 10.0, "без НДС", 10.0, None],
            [7, "Исх.", "Подписан", "Счет-фактура без акта", "5 от 01.01.2026", "OOO GAMMA", next_inn(), "1", "2026-11-01",
             100.0, 12.0, 112.0, "out1"],
            # удалённая копия ЭСФ № 77 с другим ID в роуминге — действующую ЭСФ не меняет
            [8, "Вх.", "Удален", "Счет-фактура без акта", None, "OOO BETA", b, "77", "2026-11-20", 500000.0, "без НДС", 500000.0, "zzz999"],
            # длинное название договора-оферты
            [9, "Вх.", "Подписан", "Счет-фактура без акта", "Договор-оферта " + "о предоставлении права " * 8 + "от 02.01.2026",
             "OOO BETA", b, "POS-1", "2026-11-30", 200000.0, "без НДС", 200000.0, "pos1"]]
    content = xlsx(rows)
    r = api.post("/imports/didox_registry", files={"file": ("f.xlsx", content, "application/vnd.ms-excel")})
    st = r["stats"]
    assert st["created"] == 4 and st["primary_created"] == 2 and st["other_skipped"] == 1 and st["status_skipped"] == 2, r
    assert not r["errors"], r
    lst = api.get("/invoices")
    lst = lst["items"] if isinstance(lst, dict) else lst
    by = {i["number"]: i for i in lst}
    assert by["18-2026/6"]["external_id"] == "abc123" and by["18-2026/6"]["direction"] == "in"
    assert by["18-2026/6"]["contract_number"] == "18-2026"
    assert by["77"]["contract_number"] == "Публичная оферта" and float(by["77"]["vat_amount"]) == 0 and by["77"]["esf_status"] == "signed"
    assert len(by["POS-1"]["contract_number"]) == 100 and by["POS-1"]["contract_date"] == "2026-01-02"
    out = api.get("/invoices?direction=out")
    out = out["items"] if isinstance(out, dict) else out
    assert len(out) == 1 and out[0]["seller_inn"] == o["inn"] and out[0]["buyer_inn"] != o["inn"]
    prim = {p["number"]: p for p in api.get("/primary-documents")}
    assert prim["18-2026/6"]["doc_type"] == "act_services" and prim["4455"]["doc_type"] == "waybill"
    assert float(prim["4455"]["total_amount"]) == 300000.0
    # повторный импорт (новая выгрузка за тот же период) — без дублей; тот же файл повторно не принимается (409)
    api.post("/imports/didox_registry", files={"file": ("f.xlsx", content, "application/vnd.ms-excel")}, expect=409)
    r = upload(api, "didox_registry", rows + [["Итого"]])
    assert r["stats"]["created"] == 0 and r["stats"]["existing"] == 4 and r["stats"]["primary_existing"] == 2, r
    # проверка: акт связывается с ЭСФ по сумме; по ЭСФ из реестра нет ложного «предмет не совпадает»
    api.post("/invoices/verify-pending")
    inv = api.get(f"/invoices/{by['18-2026/6']['id']}")
    codes = {f["code"] for f in inv["latest_run"]["findings"]}
    assert "subject_mismatch" not in codes and not any(c.startswith("missing_") for c in codes), codes
    assert [lk["document"]["number"] for lk in inv["primary_links"]] == ["18-2026/6"]  # акт из реестра связан с ЭСФ
    # ЭСФ без договора и без акта — требуется «первичный документ (акт или накладная)», а не именно накладная
    inv77 = api.get(f"/invoices/{by['77']['id']}")
    assert "missing_primary_any" in {f["code"] for f in inv77["latest_run"]["findings"]}


def test_esf_json_zip_after_registry(org):
    """ZIP с несколькими JSON ЭСФ: ЭСФ из реестра дополняются строками (по ID в роуминге), новые создаются, битый файл — ошибка строки."""
    import json as _json
    import zipfile

    api, o = org
    s = next_inn()
    upload(api, "didox_registry", [["Вх/Исх", "Статус", "Документ (тип)", "Наименование контрагента", "ИНН контрагента", "Номер документа",
                                    "Дата документа", "Сумма без НДС", "Сумма НДС", "Сумма с НДС", "ID у роуминга"],
                                   ["Вх.", "Подписан", "Счет-фактура без акта", "OOO DELTA", s, "D-1", "2026-11-10",
                                    1000.0, 120.0, 1120.0, "aaaabbbbccccddddeeeeffff"]])

    def esf(no, fid):
        return {"FacturaId": fid, "FacturaDoc": {"FacturaNo": no, "FacturaDate": "2026-11-10"}, "SellerTin": s, "BuyerTin": o["inn"],
                "ProductList": {"Products": [{"OrdNo": 1, "Name": "Услуги хостинга", "Count": 1, "Summa": 1000, "DeliverySum": 1000,
                                              "VatRate": 12, "VatSum": 120, "DeliverySumWithVat": 1120}]}}

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a/D-1.json", _json.dumps(esf("D-1 ", "aaaabbbbccccddddeeeeffff")))
        z.writestr("D-2.json", _json.dumps([esf("D-2", "111122223333444455556666")]))
        z.writestr("broken.json", "{not json")
        z.writestr("readme.txt", "ignored")
    r = api.post("/imports/esf_json", files={"file": ("esf.zip", buf.getvalue(), "application/zip")})
    assert r["stats"] == {"created": 1, "existing": 1, "lines_added": 1}, r
    assert len(r["errors"]) == 1 and "broken.json" in r["errors"][0]["error"], r
    d1 = [i for i in api.get("/invoices") if i["number"] == "D-1"][0]
    assert len(api.get(f"/invoices/{d1['id']}")["items"]) == 1 and d1["verification_status"] == "pending"
    # не ZIP и не JSON — понятная ошибка
    api.post("/imports/esf_json", files={"file": ("x.zip", b"garbage", "application/zip")}, expect=400)


def test_didox_document_archive(org):
    """Архив документов Didox: ZIP из ZIP-ов (JSON + PDF + .p7s). ЭСФ и акты из реестра дополняются строками,
    акт ИП находится по ID в роуминге, хотя в JSON указан ПИНФЛ (в реестре — ИНН); ПИНФЛ запоминается в карточке."""
    import json as _json
    import zipfile

    api, o = org
    inn, pinfl = next_inn(), "3" + str(next_inn()) + "0001"
    reg = [["Вх/Исх", "Статус", "Документ (тип)", "Договор (№ от)", "Наименование контрагента", "ИНН контрагента", "Номер документа",
            "Дата документа", "Сумма без НДС", "Сумма НДС", "Сумма с НДС", "ID у роуминга"],
           ["Вх.", "Подписан", "Счет-фактура без акта", "1 от 01.01.2026", "IP TEST", inn, "8", "2026-11-23", 1000.0, "без НДС", 1000.0, "f" * 24],
           ["Вх.", "Подписан", "Акт", "1 от 01.01.2026", "IP TEST", inn, "8", "2026-11-23", 1000.0, "без НДС", 1000.0, "a" * 24]]
    assert upload(api, "didox_registry", reg)["stats"]["primary_created"] == 1
    esf = {"facturaid": "f" * 24, "facturadoc": {"facturano": "8", "facturadate": "2026-11-23"}, "sellertin": pinfl, "buyertin": o["inn"],
           "contractdoc": {"contractno": "1", "contractdate": "2026-01-01"},
           "productlist": {"products": [{"ordno": 1, "name": "Услуги по разработке сайта", "packagename": "услуга (сум)", "count": "1",
                                         "summa": "1000", "deliverysum": "1000", "vatrate": "0", "vatsum": "0",
                                         "deliverysumwithvat": "1000", "withoutvat": True}]}}
    act = {"actid": "a" * 24, "actdoc": {"actno": "8", "actdate": "2026-11-23", "acttext": "Работы выполнены полностью"},
           "contractdoc": {"contractno": "1", "contractdate": "2026-01-01"}, "sellertin": pinfl, "buyertin": o["inn"],
           "sellername": "IP TEST", "productlist": {"products": [{"ordno": 1, "name": "Услуги по разработке сайта", "count": "1",
                                                                  "summa": "1000", "totalsum": "1000"}]}}
    other = {"documentid": "x" * 24, "document": {"documentno": "9"}, "sellertin": inn, "buyertin": o["inn"]}

    def inner(name, doc):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr(f"{name}.json", _json.dumps(doc))
            z.writestr(f"{name}.pdf", b"%PDF-1.4 stub")
            z.writestr(f"{name}-1.p7s", b"sig")
            z.writestr("readme.txt", "Didox")
        return b.getvalue()

    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as z:
        z.writestr("esf-8.zip", inner("E", esf))
        z.writestr("act-8.zip", inner("A", act))
        z.writestr("other-9.zip", inner("O", other))
    r = api.post("/imports/esf_json", files={"file": ("archive.zip", outer.getvalue(), "application/zip")})
    assert r["stats"] == {"created": 0, "existing": 1, "lines_added": 1, "primary_lines_added": 1, "other_skipped": 1}, r
    assert not r["errors"], r
    cps = api.get("/counterparties")
    cps = cps["items"] if isinstance(cps, dict) else cps
    assert len(cps) == 1 and cps[0]["inn"] == inn and cps[0]["pinfl"] == pinfl  # без дубля контрагента
    prim = api.get("/primary-documents")
    assert len(prim) == 1 and len(prim[0]["items"]) == 1 and prim[0]["external_id"] == "a" * 24
    inv = api.get("/invoices")[0]
    api.post(f"/invoices/{inv['id']}/verify", {"use_ai": False})
    d = api.get(f"/invoices/{inv['id']}")
    codes = {f["code"] for f in d["latest_run"]["findings"]}
    assert d["primary_links"] and not any(c.startswith("missing_") for c in codes) and "primary_items_mismatch" not in codes, codes


def _pdf(pages: list[list[str]]) -> bytes:
    from reportlab.pdfgen import canvas

    from app.services.reports import _pdf_fonts

    _pdf_fonts()
    b = io.BytesIO()
    c = canvas.Canvas(b)
    for lines in pages:
        c.setFont("DejaVu", 10)
        for k, line in enumerate(lines):
            c.drawString(40, 800 - 14 * k, line)
        c.showPage()
    c.save()
    return b.getvalue()


def test_didox_archive_contracts(org):
    """Произвольные документы архива Didox: договор создаётся проектом (с файлом и проверкой), отказанная версия договора и
    счёт на оплату не загружаются; ЭСФ по договору находит его и получает предупреждение до подтверждения бухгалтером."""
    import json as _json
    import zipfile

    api, o = org
    cp = next_inn()
    contract = ["ДОГОВОР № 77/1 оказания услуг", "г. Ташкент 01.11.2026",
                "ООО «Бета Трейд», именуемое в дальнейшем «Заказчик», и ООО «Гамма Сервис», именуемое в дальнейшем",
                "«Исполнитель», заключили настоящий договор о нижеследующем:",
                "1. ПРЕДМЕТ ДОГОВОРА",
                "1.1. Исполнитель обязуется оказать услуги по уборке помещений, а Заказчик обязуется их оплатить.",
                "2. СТОИМОСТЬ И ПОРЯДОК РАСЧЕТОВ",
                "2.1. Стоимость услуг составляет 12 000 000 (двенадцать миллионов) сум, включая НДС.",
                "2.2. Оплата производится в течение 10 банковских дней после подписания акта оказанных услуг.",
                "3. СРОК ДЕЙСТВИЯ",
                "3.1. Договор действует до 31.12.2026.",
                "4. РЕКВИЗИТЫ СТОРОН", f"Заказчик: ИНН {o['inn']}", f"Исполнитель: ИНН {cp}"]

    def stamp(event2: str):
        return ["Документ подписан: Документ " + event2 + ":", "1дата:2026.11.01 10:00:00 2дата:2026.11.02 11:00:00",
                "серийный номер: 1111 серийный номер: 2222", f"ИНН: {cp} ИНН: {o['inn']}", "фио: A B фио: C D",
                "Номер и дата документа № 77/1 от 01.11.2026", "По договору № 77/1 от 01.11.2026"]

    def inner(name, doc, original, stamped):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr(f"{name}.json", _json.dumps(doc))
            z.writestr(f"{name}.pdf", stamped)
            z.writestr(f"{name}_original.pdf", original)
            z.writestr(f"{name}-1.p7s", b"sig")
        return b.getvalue()

    meta = {"document": {"documentno": "77/1", "documentdate": "2026-11-01", "documentname": "Договор"},
            "sellertin": cp, "seller": {"name": "ООО «Гамма Сервис»"}, "buyertin": o["inn"], "buyer": {"name": "ООО «Бета Трейд»"}}
    bill = ["Счет на оплату № 5 от 03.11.2026", "Договор № 77/1 от 01.11.2026", "Исполнитель: ООО «Гамма Сервис»",
            "Услуги по уборке помещений за ноябрь 2026 года, сумма к оплате 1 000 000 сум"]
    parts = {"c1.zip": inner("C1", {**meta, "documentid": "c1"}, _pdf([contract]), _pdf([stamp("подписан"), contract])),
             "c2.zip": inner("C2", {**meta, "documentid": "c2"}, _pdf([contract]), _pdf([stamp("отказан"), contract])),
             "b1.zip": inner("B1", {**meta, "documentid": "b1", "document": {"documentno": "5"}}, _pdf([bill]),
                             _pdf([stamp("подписан"), bill]))}

    def outer(names):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n in names:
                z.writestr(n, parts[n])
        return b.getvalue()

    r = api.post("/imports/esf_json", files={"file": ("archive.zip", outer(["c1.zip", "c2.zip", "b1.zip"]), "application/zip")})
    assert r["stats"] == {"created": 0, "existing": 0, "contracts_created": 1, "status_skipped": 1, "other_skipped": 1}, r
    reasons = " | ".join(s["reason"] for s in r["skipped"])
    assert "отказан" in reasons and "счёт на оплату" in reasons, reasons
    cid = r["contract_ids"][0]
    d = api.get(f"/contracts/{cid}")
    c = d["contract"]
    assert c["status"] == "draft" and c["number"] == "77/1" and c["date"] == "2026-11-01" and c["direction"] == "purchase"
    assert c["file_id"] and d["clauses"] and d["counterparty"]["inn"] == cp and c["valid_to"] == "2026-12-31"
    assert any("архива Didox" in w for w in c["extracted"]["warnings"]) and c["analysis"]
    # повторный импорт того же архива — без дублей
    r2 = api.post("/imports/esf_json", files={"file": ("archive2.zip", outer(["b1.zip", "c1.zip"]), "application/zip")})
    assert r2["stats"].get("contracts_existing") == 1 and "contracts_created" not in r2["stats"], r2

    esf = [["Вх/Исх", "Статус", "Документ (тип)", "Договор (№ от)", "Наименование контрагента", "ИНН контрагента", "Номер документа",
            "Дата документа", "Сумма без НДС", "Сумма НДС", "Сумма с НДС", "ID у роуминга"],
           ["Вх.", "Подписан", "Счет-фактура", "77/1 от 01.11.2026", "ООО «Гамма Сервис»", cp, "31", "2026-11-30", 1000000.0, 120000.0,
            1120000.0, "e" * 24]]
    upload(api, "didox_registry", esf)
    inv = api.get("/invoices")[0]
    api.post(f"/invoices/{inv['id']}/verify", {"use_ai": False})
    codes = {f["code"] for f in api.get(f"/invoices/{inv['id']}")["latest_run"]["findings"]}
    assert "contract_draft" in codes and "contract_not_found" not in codes, codes
    assert api.post(f"/contracts/{cid}/confirm", {})["status"] == "active"
    api.post(f"/invoices/{inv['id']}/verify", {"use_ai": False})
    codes = {f["code"] for f in api.get(f"/invoices/{inv['id']}")["latest_run"]["findings"]}
    assert "contract_draft" not in codes, codes
