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
                                        "Отклонен"]])
    assert r["stats"]["created"] == 2, r
    # файл без распознаваемой шапки — понятная ошибка, ничего не создаётся
    api.post("/imports/didox_registry", files={"file": ("bad.xlsx", xlsx([["x"]]), "application/vnd.ms-excel")}, expect=400)
    q = api.post("/invoices/verify-pending")
    assert q["checked"] == 2
    inv = [i for i in api.get("/invoices")["items"] if i["number"] == "F-102"][0] if isinstance(api.get("/invoices"), dict) else \
        [i for i in api.get("/invoices") if i["number"] == "F-102"][0]
    assert inv["verification_status"] == "red"  # ЭСФ отклонена в системе — зачёт НДС невозможен
    d = api.get("/dashboard")
    assert d["invoices_in"] == 2 and d["invoices_without_contract"] == 1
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
