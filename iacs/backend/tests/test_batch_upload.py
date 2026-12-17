"""Пакетная загрузка договоров и актов: договор — «Проект», акт привязан к договору по номеру, ДС не применяется."""
from conftest import next_inn
from test_imports import _pdf
from test_prices import _contract_pdf


def test_batch_upload_contracts_and_acts(org):
    api, o = org
    cp = next_inn()
    contract = _contract_pdf(o["inn"], cp)  # «ДОГОВОР ПОСТАВКИ № П-15 от 01.11.2026», поставщик — cp
    act = _pdf([["АКТ № 41 от 30.11.2026", "оказанных услуг по договору № П-15 от 01.11.2026",
                 "Исполнитель: ООО «Поставщик», ИНН " + cp, "Заказчик: ООО «Бета Трейд», ИНН " + o["inn"],
                 "Доставка товара выполнена в полном объёме.", "Итого с НДС: 112 000,00", "в том числе НДС 12%: 12 000,00"]])
    supp = _pdf([["ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ № 1", "к договору № П-15 от 01.11.2026",
                  "1. Изложить п. 2.1 в новой редакции.", f"ИНН {cp}", f"ИНН {o['inn']}"]])
    files = [("files", ("dogovor.pdf", contract, "application/pdf")), ("files", ("akt.pdf", act, "application/pdf")),
             ("files", ("ds.pdf", supp, "application/pdf")), ("files", ("empty.pdf", b"", "application/pdf"))]
    r = api.post("/files/batch", files=files)
    res = {x["file"]: x for x in r["results"]}
    assert res["dogovor.pdf"]["status"] == "created" and "проект" in res["dogovor.pdf"]["message"], res["dogovor.pdf"]
    assert res["akt.pdf"]["status"] == "created" and "договор № П-15" in res["akt.pdf"]["message"], res["akt.pdf"]
    assert res["ds.pdf"]["status"] == "skipped" and "Доп. соглашение" in res["ds.pdf"]["message"]
    assert res["empty.pdf"]["status"] == "error"
    assert r["stats"] == {"created": 2, "skipped": 1, "error": 1}

    c = api.get(f"/contracts/{res['dogovor.pdf']['object']['id']}")["contract"]
    assert c["status"] == "draft" and c["number"] == "П-15" and c["file_id"]
    assert api.get(f"/counterparties/{c['counterparty_id']}")["counterparty"]["name"] == "ООО «Поставщик»"
    assert c["payment_terms"] is None  # «принять и оплатить» в предмете договора — не условие оплаты
    p = next(x for x in api.get("/primary-documents") if x["id"] == res["akt.pdf"]["object"]["id"])
    assert p["contract_id"] == c["id"] and p["total_amount"] == 112000 and p["vat_amount"] == 12000 and p["direction"] == "in"

    # повтор того же пакета: ничего не дублируется
    r2 = api.post("/files/batch", files=files[:2])
    assert [x["status"] for x in r2["results"]] == ["existing", "existing"], r2


def test_spaced_contract_title_number():
    from app.services.parsing import parse_contract

    p = parse_contract("Д О Г О В О Р № 4\nг. Ташкент. «12» сентября 2025 г.\n1 2 3 4 5\n"
                       "Исполнитель ИНН 300000025 и Заказчик ИНН 300000017 заключили договор.", "300000017", "Бета")
    assert (p["number"], str(p["date"])) == ("4", "2025-09-12")


def test_party_names_and_wrapped_clause_reference():
    from app.services.parsing import party_names, split_clauses

    assert party_names("ЧП «Мастер Л.Ш.» именуемое в дальнейшем «Исполнитель» в лице предпринимателя, и ООО «Бета» в лице "
                       "директора, именуемый в дальнейшем «Заказчик»") == {"seller": "ЧП «Мастер Л.Ш.»", "buyer": "ООО «Бета»"}
    assert party_names("ДОГОВОР № 1\nЗаказчик ИП ООО «Икс Тех», в лице директора\nИсполнитель ООО «Альфа», в лице") == \
        {"buyer": "ИП ООО «Икс Тех»", "seller": "ООО «Альфа»"}
    cl = split_clauses("1. ПРЕДМЕТ\n1.1. Банк оказывает услуги.\n2. СТОИМОСТЬ\n2.1. За услуги, оказанные в соответствии с пунктом\n"
                       "1.1 настоящего Договора, Пользователь выплачивает Банку 0,8 %.\n2.2. Оплата удержанием.")
    assert [c["number"] for c in cl] == ["1", "1.1", "2", "2.1", "2.2"]
    assert "0,8 %" in cl[3]["text"]
