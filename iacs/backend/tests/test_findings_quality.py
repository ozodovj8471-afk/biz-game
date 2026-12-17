"""Качество заключения на типичном архиве Didox: регулярная плата — не дубль, ТТН без НДС связывается с ЭСФ,
одна причина — одно замечание (налоговое последствие дописывается в него), неподписанная ЭСФ — задача, а не нарушение."""
import io
import json
import zipfile

from conftest import next_inn


def _esf(o, cp, number, date, lines, status="Подписан"):
    prods = []
    for k, (name, qty, price) in enumerate(lines, 1):
        base = round(qty * price, 2)
        vat = round(base * 0.12, 2)
        prods.append({"ordno": k, "name": name, "packagename": "шт", "count": str(qty), "summa": str(price), "deliverysum": str(base),
                      "vatrate": "12", "vatsum": str(vat), "deliverysumwithvat": str(round(base + vat, 2)), "withoutvat": False})
    return {"facturaid": f"F{number}".ljust(24, "0"), "facturadoc": {"facturano": number, "facturadate": date}, "sellertin": cp,
            "buyertin": o["inn"], "status": status, "productlist": {"products": prods}}


def _waybill(o, cp, number, date, name, qty, price):
    return {"WaybillLocalId": f"W{number}".ljust(24, "0"), "WaybillDoc": {"WaybillNo": number, "WaybillDate": date},
            "Consignor": {"TinOrPinfl": cp, "Name": "ООО «Поставщик»"}, "Consignee": {"TinOrPinfl": o["inn"], "Name": "ООО «Бета»"},
            "Roadway": {"ProductGroups": [{"ProductInfo": {"Products": [
                {"ProductName": name, "PackageName": "шт", "Amount": str(qty), "Price": str(price), "DeliverySum": str(qty * price)}]}}]}}


def _upload(api, docs):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, d in enumerate(docs):
            z.writestr(f"d{k}.json", json.dumps(d, ensure_ascii=False))
    return api.post("/imports/esf_json", files={"file": ("a.zip", b.getvalue(), "application/zip")})


def _findings(api, number):
    iid = next(i["id"] for i in api.get("/invoices") if i["number"] == number)
    api.post(f"/invoices/{iid}/verify", {"use_ai": False})
    return {f["code"]: f for f in api.get(f"/invoices/{iid}")["latest_run"]["findings"]}


def test_regular_monthly_charges_are_not_duplicates(org):
    api, o = org
    cp = next_inn()
    _upload(api, [
        _esf(o, cp, "R-10", "2026-10-31", [("Абонентская плата за обслуживание кассы за октябрь 2026", 1, 100000)]),
        _esf(o, cp, "R-11", "2026-11-30", [("Абонентская плата за обслуживание кассы за ноябрь 2026", 1, 100000)]),
        # тот же период выставлен повторно в следующем месяце — возможный дубль
        _esf(o, cp, "R-11B", "2026-11-03", [("Абонентская плата за обслуживание кассы за октябрь 2026", 1, 100000)]),
    ])
    assert "possible_duplicate" not in _findings(api, "R-11")
    assert "possible_duplicate" in _findings(api, "R-11B")


def test_waybill_without_vat_links_and_findings_are_not_repeated(org):
    api, o = org
    cp = next_inn()
    r = _upload(api, [_esf(o, cp, "T-1", "2026-11-09", [("Этикетки", 6000, 748.75)]),
                      _waybill(o, cp, "T-1", "2026-11-09", "Этикетки", 6000, 748.75),
                      _esf(o, cp, "S-1", "2026-11-20", [("Услуги по уборке", 1, 500000)], status="Ожидает подписи")])
    assert r["stats"]["primary_created"] == 1, r
    f = _findings(api, "T-1")
    assert "missing_waybill" not in f and "primary_amount_mismatch" not in f, f.keys()
    assert "без НДС" in f["auto_linked"]["description"]

    s = _findings(api, "S-1")
    # нет акта и нет договора: по одному замечанию, налоговое последствие — в тексте риска
    assert "tax_no_primary" not in s and "tax_no_contract" not in s, s.keys()
    assert "Налог:" in s["missing_act_services"]["risk"] and "Налог:" in s["contract_not_found"]["risk"]
    assert s["esf_unsigned"]["severity"] == "orange" and "не подписывает" in s["esf_unsigned"]["action"]


PREPAY_TEXT = """ДОГОВОР № 77 от 06.11.2026
ООО «Поставщик», именуемое в дальнейшем «Поставщик», и ООО «Бета», именуемое в дальнейшем «Покупатель», заключили договор.
1. ПРЕДМЕТ ДОГОВОРА
1.1. Поставщик обязуется изготовить и поставить печатную продукцию, а Покупатель принять и оплатить её.
2. ЦЕНА И ПОРЯДОК ОПЛАТЫ
2.1. Общая сумма Договора составляет 1 120 000 (один миллион сто двадцать тысяч) сум, в том числе НДС 12%.
2.2. Покупатель в течении 10 (десяти) календарных дней с момента подписания настоящего Договора производит предварительную оплату в размере 100% от общей суммы Договора.
2.3. При частичной предоплате оставшуюся часть Покупатель оплачивает в течение 5 (пяти) банковских дней со дня поставки продукции.
"""


def test_prepayment_term_and_payment_check_without_bank_statement(org):
    from app.services.parsing import parse_contract

    p = parse_contract(PREPAY_TEXT, "300000017", "Бета")
    assert (p["prepayment_percent"], p["prepayment_days"], p["payment_days"]) == (100, 10, 5)
    assert p["evidence"]["prepayment_days"]["clause"] == "2.2" and p["evidence"]["payment_days"]["clause"] == "2.3"

    api, o = org
    cp = next_inn()
    api.post("/contracts", {"counterparty_inn": cp, "direction": "purchase", "number": "77", "date": "2026-11-06",
                            "subject_type": "goods", "amount_type": "fixed", "amount": 1120000, "vat_included": True,
                            "prepayment_percent": 100, "prepayment_days": 10, "payment_days": 5, "status": "active"})
    d = _esf(o, cp, "P-1", "2026-11-09", [("Печатная продукция", 1, 1000000)])
    d["contractdoc"] = {"contractno": "77", "contractdate": "2026-11-06"}
    _upload(api, [d])
    f = _findings(api, "P-1")
    od = f["payment_overdue"]
    # выписки банка в базе нет — не «просрочено», а напоминание проверить оплату
    assert od["severity"] == "info" and "16.11.2026" in od["description"] and "предоплата 100%" in od["description"], od
    assert "не загружена" in od["description"]
    assert f["limit_used_fully"]["severity"] == "info" and "limit_near" not in f


def test_documents_to_request_report(org):
    api, o = org
    cp = next_inn()
    docs = []
    for n, d in (("Q-1", "2026-10-31"), ("Q-2", "2026-11-30")):
        e = _esf(o, cp, n, d, [(f"Услуги охраны за {'октябрь' if n == 'Q-1' else 'ноябрь'} 2026", 1, 300000)])
        e["contractdoc"] = {"contractno": "ОХ-5", "contractdate": "2026-01-10"}
        docs.append(e)
    _upload(api, docs)
    api.post("/invoices/verify-pending")
    rep = api.get("/reports/documents_to_request")
    rows = [r for r in rep["rows"] if r["inn"] == cp]
    assert rows[0]["document"] == "Договор № ОХ-5 от 10.01.2026" and rows[0]["count"] == 2 and rows[0]["total"] == 672000
    acts = [r["document"] for r in rows[1:]]
    assert acts == ["Акт оказанных услуг к ЭСФ № Q-1 от 31.10.2026", "Акт оказанных услуг к ЭСФ № Q-2 от 30.11.2026"], acts
    assert api.get("/reports/documents_to_request?format=xlsx").content[:2] == b"PK"
    assert api.get("/reports/documents_to_request?format=pdf").content[:4] == b"%PDF"


def test_recheck_after_contract_upload(org):
    api, o = org
    cp, other = next_inn(), next_inn()
    e = _esf(o, cp, "K-1", "2026-11-30", [("Охрана объекта за ноябрь 2026", 1, 300000)])
    e["contractdoc"] = {"contractno": "ОХ-9", "contractdate": "2026-01-10"}
    _upload(api, [e, _esf(o, other, "K-2", "2026-11-30", [("Уборка за ноябрь 2026", 1, 100000)])])
    api.post("/invoices/verify-pending")
    assert "contract_not_found" in _findings(api, "K-1")
    inv = {i["number"]: i for i in api.get("/invoices")}
    assert not inv["K-1"]["needs_recheck"]

    api.post("/contracts", {"counterparty_inn": cp, "direction": "purchase", "number": "ОХ-9", "date": "2026-01-10",
                            "subject_type": "services", "amount_type": "by_fact", "status": "active"})
    inv = {i["number"]: i for i in api.get("/invoices")}
    assert inv["K-1"]["needs_recheck"] and inv["K-1"]["recheck_reason"] == "После проверки добавлен договор № ОХ-9"
    assert not inv["K-2"]["needs_recheck"]  # другой контрагент не затронут
    q = {r["number"]: r for r in api.get("/verification/queue")}
    assert q["K-1"]["needs_recheck"]

    r = api.post("/invoices/verify-pending")
    assert r["checked"] == 1
    inv = {i["number"]: i for i in api.get("/invoices")}
    assert not inv["K-1"]["needs_recheck"] and inv["K-1"]["contract_label"] == "№ ОХ-9 от 10.01.2026"
