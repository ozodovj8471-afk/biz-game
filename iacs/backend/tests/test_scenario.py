"""Главный сценарий ТЗ: договор консалтинговых услуг → ЭСФ на 50 млн сум → акт → платёж → заключение."""
import json

from conftest import FIXTURES, Api

SELLER_INN, BUYER_INN = "301234567", "305555555"


def _setup_org(admin):
    o = admin.post("/organizations", {"name": "ООО «Бета Трейд»", "inn": BUYER_INN, "vat_payer": True, "tax_regime": "general"})
    return Api(admin.c, admin.token, o["id"])


def _upload_contract(api):
    text = (FIXTURES / "contract_consulting.txt").read_bytes()
    r = api.post("/files/analyze", files={"file": ("dogovor_15K.txt", text, "text/plain")})
    assert r["doc_type"] == "contract"
    f = r["fields"]
    assert f["number"] == "15/К-2026" and f["counterparty_inn"] == SELLER_INN and f["amount"] == 120_000_000
    assert r["counterparty"] is None and "не найден в базе" in r["warning"]
    body = {k: f.get(k) for k in ("number", "date", "subject", "subject_type", "amount", "currency", "amount_type", "vat_included",
                                  "vat_rate", "valid_to", "auto_prolongation", "payment_terms", "payment_days", "delivery_terms",
                                  "acceptance_terms", "liability_terms", "termination_terms", "required_documents", "direction")}
    body = {k: v for k, v in body.items() if v is not None}
    body.update(counterparty_inn=SELLER_INN, counterparty_name="ООО «Альфа Консалт»", file_id=r["file"]["id"])
    return api.post("/contracts", body)["id"], r["file"]["id"]


def test_full_operation(admin):
    api = _setup_org(admin)
    contract_id, _ = _upload_contract(api)

    contract = api.get(f"/contracts/{contract_id}")
    assert len(contract["clauses"]) >= 8
    codes = {f["code"] for f in contract["contract"]["analysis"]["findings"]}
    assert "unequal_liability" in codes, codes  # неустойка только для Заказчика

    # 1) ЭСФ из JSON без акта и без платежа
    esf = (FIXTURES / "esf_consulting.json").read_bytes()
    r = api.post("/invoices/upload", files={"file": ("esf.json", esf, "application/json")})
    assert r["mode"] == "created"
    assert not r["errors"], r["errors"]
    inv_id = r["invoice_ids"][0]
    run = api.post(f"/invoices/{inv_id}/verify", {"use_ai": False})
    inv = api.get(f"/invoices/{inv_id}")
    assert inv["invoice"]["contract_id"] == contract_id, "договор найден по номеру из ЭСФ"
    assert inv["invoice"]["counterparty_id"]
    findings = {f["code"]: f for f in inv["latest_run"]["findings"]}
    assert "missing_act_services" in findings, list(findings)
    assert "не найден в базе" in findings["missing_act_services"]["description"]
    assert inv["latest_run"]["overall_status"] in ("orange", "red")

    # повторная загрузка того же файла — дубликат
    api.post("/invoices/upload", files={"file": ("esf.json", esf, "application/json")}, expect=409)

    # 2) акт выполненных услуг и платёж
    api.post("/primary-documents", {"counterparty_inn": SELLER_INN, "contract_id": contract_id, "doc_type": "act_services",
                                    "number": "12", "date": "2026-04-30", "period_from": "2026-04-01", "period_to": "2026-04-30",
                                    "amount_without_vat": 44642857.14, "vat_amount": 5357142.86, "total_amount": 50000000,
                                    "items": [{"name": "Консультационные услуги по налогообложению и бухучёту, апрель 2026", "quantity": 1,
                                               "price": 44642857.14, "amount": 44642857.14, "vat_rate": 12, "vat_amount": 5357142.86,
                                               "total": 50000000}]})
    pay = api.post("/payments", {"counterparty_inn": SELLER_INN, "direction": "outgoing", "number": "77", "date": "2026-05-08",
                                 "amount": 50000000, "purpose": "Оплата за консультационные услуги по сч/ф АК-0412 от 30.04.2026, дог. 15/К-2026"})
    auto = api.post("/allocations/auto", {})
    assert auto["proposed"] == 1 and auto["allocations"][0]["invoice_id"] == inv_id, auto
    # автоматическое разнесение — предложение; бухгалтер подтверждает
    api.post(f"/allocations/{auto['allocations'][0]['id']}/confirm")

    api.post(f"/invoices/{inv_id}/verify", {"use_ai": False})
    inv = api.get(f"/invoices/{inv_id}")
    run = inv["latest_run"]
    codes = {f["code"]: f["severity"] for f in run["findings"]}
    assert "missing_act_services" not in codes
    assert not [c for c, s in codes.items() if s == "red"], codes
    assert run["overall_status"] in ("green", "yellow"), codes
    assert run["conclusion"] and "Договор" in json.dumps(run["context"], ensure_ascii=False) or run["context"]
    stage5 = [f for f in run["findings"] if f["stage"] == 5]
    assert all(f["code"] != "no_payment" for f in stage5)

    # PDF-заключение
    pdf = api.get(f"/verification-runs/{run['id']}/pdf")
    assert pdf.content[:4] == b"%PDF"

    # решение бухгалтера фиксируется
    api.post(f"/invoices/{inv_id}/decision", {"decision": "accept", "comment": "Принято к учёту"})
    assert api.get(f"/invoices/{inv_id}")["invoice"]["decision_status"] == "accept"

    # главная панель, поиск, отчёты
    d = api.get("/dashboard")
    assert d["invoices_in"] == 1 and d["invoices_checked"] == 1 and d["contracts_active"] == 1
    s = api.get("/search", params={"q": "АК-0412"})
    assert s["invoices"] and s["invoices"][0]["id"] == inv_id
    s = api.get("/search", params={"q": "50 000 000"})
    assert any(i["id"] == inv_id for i in s["invoices"]) and s["payments"]
    for rep in api.get("/reports"):
        api.get(f"/reports/{rep['key']}")
    assert api.get("/reports/active_contracts", params={"format": "xlsx"}).content[:2] == b"PK"
    assert api.get("/reports/active_contracts", params={"format": "pdf"}).content[:4] == b"%PDF"

    card = api.get(f"/counterparties/{inv['invoice']['counterparty_id']}")
    assert card["contracts"] and card["invoices"] and card["payments"] and card["history"]
