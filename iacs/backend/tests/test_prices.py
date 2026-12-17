"""Цены из таблиц договора/спецификации и сверка цены ЭСФ (всегда без НДС) с ценой спецификации с НДС."""
import io
import json

from conftest import next_inn

from app.services.price_items import find_prices, from_tables, from_text


def test_price_tables_and_text_rows():
    goods = {"page": 1, "rows": [["№", "Наименование товара", "Ед. изм.", "Кол-во", "Цена за ед. с НДС (12%)", "Общая сумма с НДС"],
                                 ["1", "Этикетки самоклеющиеся", "шт", "6 000", "838,60", "5 031 600,00"],
                                 ["", "", "", "", "", ""], ["", "Итого с НДС:", "", "", "", "5 031 600,00"]]}
    tariffs = {"page": 8, "rows": [["№ п.п", "Наименование", "Стоимость"], ["1.", "Доступ к API", "250 000 сум/месяц*"],
                                   ["2.", "Webhook", "Уточните у менеджера"]]}
    two_row_header = {"page": 2, "rows": [["Наименование", "Кол-", "Цена без", "Сумма"], ["услуг", "во", "НДС", ""],
                                          ["Уборка помещений", "2", "1 500 000", "3 000 000"]]}
    g = from_tables([goods, tariffs, two_row_header])
    assert g[0]["prices_include_vat"] is True and g[0]["items"] == [
        {"name": "Этикетки самоклеющиеся", "unit": "шт", "quantity": 6000, "price": 838.6, "amount": 5031600, "vat_rate": None}]
    assert g[1]["items"] == [{"name": "Доступ к API", "unit": "месяц", "quantity": None, "price": 250000, "amount": None, "vat_rate": None}]
    assert g[2]["prices_include_vat"] is False and g[2]["items"][0]["price"] == 1_500_000
    # строка таблицы без линий: пробел — и разделитель тысяч, и колонок; принимается, только если кол-во × цена = сумма
    t = from_text("2.1. Наименование и цена товара:\n1 Этикетки самоклеющиеся шт 6 000 838,60 5 031 600,00\nИтого с НДС: 5 031 600,00\n"
                  "Срок поставки 10 15 20 дней\n")
    assert t[0]["items"] == [{"name": "Этикетки самоклеющиеся", "unit": "шт", "quantity": 6000, "price": 838.6, "amount": 5031600,
                              "vat_rate": None}]
    assert find_prices("Цена товара включает НДС.\n1 Бумага А4 пачка 10 50 000 500 000\n")["prices_include_vat"] is True


def _contract_pdf(inn_own, inn_cp) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    from app.services.reports import _pdf_fonts

    _pdf_fonts()
    st = ParagraphStyle("p", fontName="DejaVu", fontSize=10)
    b = io.BytesIO()
    rows = [["№", "Наименование товара", "Ед. изм.", "Кол-во", "Цена за ед. с НДС", "Сумма с НДС"],
            ["1", "Бумага офисная А4", "пачка", "100", "56 000,00", "5 600 000,00"]]
    tbl = Table(rows)
    tbl.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "DejaVu"), ("GRID", (0, 0), (-1, -1), 0.5, (0, 0, 0))]))
    text = ["ДОГОВОР ПОСТАВКИ № П-15 от 01.11.2026",
            "ООО «Поставщик», именуемое в дальнейшем «Поставщик», и ООО «Бета Трейд», именуемое в дальнейшем «Покупатель»,"
            " заключили настоящий договор.", "1. ПРЕДМЕТ ДОГОВОРА",
            "1.1. Поставщик обязуется поставить товар, указанный в п. 2.1, а Покупатель принять и оплатить его.",
            "2. ЦЕНА ТОВАРА", "2.1. Наименование и цена товара:"]
    tail = ["2.2. Цена товара включает НДС.", "3. РЕКВИЗИТЫ", f"Покупатель: ИНН {inn_own}", f"Поставщик: ИНН {inn_cp}"]
    SimpleDocTemplate(b, pagesize=A4).build([Paragraph(x, st) for x in text] + [tbl] + [Paragraph(x, st) for x in tail])
    return b.getvalue()


def _esf(o, cp, number, price):
    vat = round(price * 100 * 0.12, 2)
    return {"facturaid": f"{number:0>24}", "facturadoc": {"facturano": number, "facturadate": "2026-11-20"}, "sellertin": cp,
            "buyertin": o["inn"], "contractdoc": {"contractno": "П-15", "contractdate": "2026-11-01"},
            "productlist": {"products": [{"ordno": 1, "name": "Бумага офисная А4", "packagename": "пачка", "count": "100",
                                          "summa": str(price), "deliverysum": str(price * 100), "vatrate": "12", "vatsum": str(vat),
                                          "deliverysumwithvat": str(round(price * 100 + vat, 2)), "withoutvat": False}]}}


def test_contract_prices_to_specification_and_esf_check(org):
    api, o = org
    cp = next_inn()
    r = api.post("/files/analyze", files={"file": ("dogovor.pdf", _contract_pdf(o["inn"], cp), "application/pdf")}, data={"kind": "contract"})
    assert r["prices"]["items"][0]["price"] == 56000 and r["prices"]["prices_include_vat"] is True
    f = r["fields"]
    cid = api.post("/contracts", {"counterparty_inn": cp, "direction": "purchase", "number": f["number"], "date": f["date"],
                                  "subject_type": "goods", "amount_type": "by_fact", "file_id": r["file"]["id"]})["id"]
    c = api.get(f"/contracts/{cid}")["contract"]
    assert c["extracted"]["prices"]["items"][0]["name"] == "Бумага офисная А4"

    ok_price = 50000.0  # 50 000 без НДС = 56 000 с НДС 12%
    for d in (_esf(o, cp, "71", ok_price), _esf(o, cp, "72", 52000.0)):
        api.post("/imports/esf_json", files={"file": (f"e{d['facturadoc']['facturano']}.json", json.dumps(d).encode(), "application/json")})
    inv = {i["number"]: i["id"] for i in api.get("/invoices")}

    def codes(n):
        api.post(f"/invoices/{inv[n]}/verify", {"use_ai": False})
        return {x["code"]: x for x in api.get(f"/invoices/{inv[n]}")["latest_run"]["findings"]}

    assert "contract_prices_not_confirmed" in codes("71")
    p = c["extracted"]["prices"]
    api.post("/specifications", {"contract_id": cid, "number": "Цены договора", "date": c["date"], "file_id": c["file_id"],
                                 "prices_include_vat": p["prices_include_vat"], "items": p["items"]})
    f71 = codes("71")
    assert "spec_mismatch" not in f71 and "spec_item_not_found" not in f71 and "contract_prices_not_confirmed" not in f71, f71.keys()
    mm = codes("72")["spec_mismatch"]["description"]
    assert "52 000" in mm and "58 240" in mm and "56 000" in mm and "с НДС" in mm, mm
