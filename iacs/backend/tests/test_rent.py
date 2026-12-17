"""Сверка ЭСФ по аренде с договором: плата в месяц (с учётом ДС), неполный месяц, повтор и пропуск месяцев, срок оплаты."""
from conftest import next_inn
from test_imports import upload

from app.services.parsing import parse_contract, parse_supplement

HEAD = ["Вх/Исх", "Статус", "Документ (тип)", "Договор (№ от)", "Наименование контрагента", "ИНН контрагента", "Номер документа",
        "Дата документа", "Сумма без НДС", "Сумма НДС", "Сумма с НДС", "ID у роуминга"]


def esf_row(cp, number, d, total):
    without = round(total / 1.12, 2)
    return ["Вх.", "Подписан", "Счет-фактура", "А-1 от 01.08.2026", "ООО «Арендодатель»", cp, number, d, without,
            round(total - without, 2), total, f"{number:0>24}"]


def findings(api, inv_id):
    api.post(f"/invoices/{inv_id}/verify", {"use_ai": False})
    return {f["code"]: f for f in api.get(f"/invoices/{inv_id}")["latest_run"]["findings"]}


def test_rent_invoices_against_contract(org):
    api, o = org
    cp = next_inn()
    cid = api.post("/contracts", {"counterparty_inn": cp, "counterparty_name": "ООО «Арендодатель»", "direction": "purchase",
                                  "number": "А-1", "date": "2026-08-01", "valid_from": "2026-08-15", "valid_to": "2026-12-31",
                                  "subject": "Аренда нежилого помещения", "subject_type": "services", "amount_type": "by_fact",
                                  "vat_included": True, "monthly_amount": 10_000_000, "payment_day": 5,
                                  "payment_day_month": "current"})["id"]
    api.post("/supplements", {"contract_id": cid, "number": "1", "date": "2026-10-20", "effective_from": "2026-11-01",
                              "new_monthly_amount": 11_000_000})
    upload(api, "didox_registry", [HEAD,
                                   esf_row(cp, "8", "2026-08-31", 5_483_870.97),  # 17 из 31 дня
                                   esf_row(cp, "9", "2026-09-30", 10_000_000),
                                   esf_row(cp, "11", "2026-11-30", 10_000_000),  # после ДС плата 11 000 000; за октябрь ЭСФ нет
                                   esf_row(cp, "12", "2026-12-10", 11_000_000),
                                   esf_row(cp, "13", "2026-12-31", 11_000_000)])
    inv = {i["number"]: i["id"] for i in api.get("/invoices")}

    f = findings(api, inv["8"])
    assert "rent_amount_mismatch" not in f and "rent_months_missing" not in f, f.keys()
    f = findings(api, inv["9"])
    assert "rent_amount_mismatch" not in f
    assert "05.09.2026" in f["payment_overdue"]["description"]  # аванс до 5 числа текущего месяца
    f = findings(api, inv["11"])
    mm = f["rent_amount_mismatch"]
    assert mm["severity"] == "orange" and "11 000 000" in mm["description"] and "Доп. соглашение № 1" in mm["description"]
    assert "октябрь 2026" in f["rent_months_missing"]["description"]
    f = findings(api, inv["13"])
    assert "rent_amount_mismatch" not in f and f["rent_month_repeat"]["severity"] == "yellow"

    months = api.get(f"/contracts/{cid}/monthly")["months"]
    st = {m["period"]: m["status"] for m in months}
    assert st == {"август 2026": "ok", "сентябрь 2026": "ok", "октябрь 2026": "no_invoice", "ноябрь 2026": "mismatch",
                  "декабрь 2026": "mismatch"}, st  # декабрь: две ЭСФ на 22 000 000
    nov = next(m for m in months if m["period"] == "ноябрь 2026")
    assert nov["expected"] == 11_000_000 and nov["difference"] == -1_000_000 and nov["overdue"]


def test_rent_terms_parsing():
    text = """ДОГОВОР АРЕНДЫ № 5 от 01.08.2026
1. ПРЕДМЕТ ДОГОВОРА
1.1. Арендодатель предоставляет Арендатору в аренду нежилое помещение площадью 50 кв.м.
3. АРЕНДНАЯ ПЛАТА
3.1. Стоимость аренды помещения составляет 7 500 000 (семь миллионов пятьсот тысяч) сум в месяц, включая НДС.
3.2. Оплата производится ежемесячно не позднее 10 (десятого) числа месяца, следующего за расчетным.
"""
    p = parse_contract(text)
    assert p["monthly_amount"] == 7_500_000 and p["payment_day"] == 10 and p["payment_day_month"] == "next"
    s = parse_supplement("""ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № 2 к договору № 5 от 01.08.2026
1. Арендная плата с 01.11.2026 составляет 8 000 000 (восемь миллионов) сум в месяц, включая НДС.
""")
    assert s["new_monthly_amount"] == 8_000_000 and "new_amount" not in s
