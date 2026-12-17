"""Отчёты за период (по дате ЭСФ) и сводка НДС для закрытия месяца."""
from conftest import next_inn
from test_findings_quality import _esf, _upload


def test_vat_summary_by_period(org):
    api, o = org
    cp = next_inn()
    _upload(api, [
        _esf(o, cp, "P-10", "2026-10-15", [("Бумага офисная", 10, 50000)]),
        _esf(o, cp, "P-11", "2026-11-05", [("Картридж", 2, 300000)]),
        _esf(o, cp, "P-11U", "2026-11-20", [("Тонер", 1, 100000)], status="Ожидает подписи"),
    ])
    nov = {"date_from": "2026-11-01", "date_to": "2026-11-30"}

    # до проверки весь НДС ноября — «не проверено», итог помечен как неполный
    s = api.get("/tax/overview", params=nov)
    assert s["totals"]["count"] == 2
    assert s["vat_not_checked"] == 72000 + 12000 and s["vat_credit_allowed"] == 0

    api.post("/invoices/verify-pending")
    s = api.get("/tax/overview", params=nov)
    t = s["totals"]
    assert t["count"] == 2 and t["vat"] == 84000 and t["not_checked"] == 0
    assert t["allowed"] + t["blocked"] == 84000
    reasons = {r["reason"]: r for r in t["reasons"]}
    assert reasons["ЭСФ не подписана"]["vat"] == 12000  # неподписанная ЭСФ не к зачёту — с причиной
    assert "нет первичного документа в базе" in reasons  # акта в базе нет
    assert all(r["date"].startswith("2026-11") for r in s["invoices"])
    assert all(f["invoice_date"].startswith("2026-11") for f in s["findings"])
    assert [m["month"] for m in s["months"]] == ["2026-11"]

    # без периода — все ЭСФ, по месяцам
    s_all = api.get("/tax/overview")
    assert [m["month"] for m in s_all["months"]] == ["2026-10", "2026-11"] and s_all["totals"]["vat"] == 60000 + 84000

    rep = api.get("/reports/vat_by_month", params={"date_from": "2026-10-01", "date_to": "2026-11-30"})
    assert "за период 01.10.2026 — 30.11.2026" in rep["title"]
    assert [r["month"] for r in rep["rows"]] == ["2026-10", "2026-11", "Итого"]
    assert rep["rows"][-1]["vat"] == 144000 and "ЭСФ не подписана" in rep["rows"][1]["reasons"]

    # период применяется к отчётам по ЭСФ, но не к реестрам договоров
    oct_only = api.get("/reports/invoices_without_contract", params={"date_from": "2026-10-01", "date_to": "2026-10-31"})
    assert [r["number"] for r in oct_only["rows"]] == ["P-10"]
    assert len(api.get("/reports/invoices_without_contract")["rows"]) == 3
    contracts = api.get("/reports/active_contracts", params=nov)
    assert "за период" not in contracts["title"]
    meta = {r["key"]: r["period"] for r in api.get("/reports")}
    assert meta["vat_by_month"] and not meta["active_contracts"]

    x = api.get("/reports/vat_by_month", params={**nov, "format": "xlsx"})
    assert x.content[:2] == b"PK" and "2026-11-01" in x.headers["content-disposition"]
    assert api.get("/reports/tax_results", params={**nov, "format": "pdf"}).content[:4] == b"%PDF"
    api.get("/tax/overview", params={"date_from": "2026-11-30", "date_to": "2026-11-01"}, expect=400)
