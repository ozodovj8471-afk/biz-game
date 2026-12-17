"""Акт сверки взаиморасчётов с контрагентом за период по данным системы."""
from conftest import Api, next_inn
from test_findings_quality import _esf, _upload


def test_reconciliation_act(org, admin):
    api, o = org
    cp_inn = next_inn()
    _upload(api, [
        _esf(o, cp_inn, "A-10", "2026-10-10", [("Бумага", 10, 100000)]),            # 1 120 000
        _esf(o, cp_inn, "A-11", "2026-11-12", [("Картридж", 1, 500000)]),           # 560 000
        _esf(o, cp_inn, "A-11U", "2026-11-25", [("Тонер", 1, 100000)], status="Ожидает подписи"),
        _esf(o, cp_inn, "A-12", "2026-12-05", [("Папки", 1, 50000)]),               # после периода
    ])
    cp = next(c for c in api.get("/counterparties") if c["inn"] == cp_inn)
    url = f"/counterparties/{cp['id']}/reconciliation-act"

    # без выписки — предупреждение, что оплат в акте нет
    a = api.get(url, params={"date_from": "2026-11-01", "date_to": "2026-11-30"})
    assert any("выписки в систему не загружены" in w for w in a["warnings"])

    api.post("/payments", {"counterparty_id": cp["id"], "direction": "outgoing", "number": "77", "date": "2026-10-20", "amount": 1000000})
    api.post("/payments", {"counterparty_id": cp["id"], "direction": "outgoing", "number": "81", "date": "2026-11-15", "amount": 300000})

    a = api.get(url, params={"date_from": "2026-11-01", "date_to": "2026-11-30"})
    assert a["opening"] == 1000000 - 1120000                       # наш долг 120 000 на начало ноября
    assert [r["document"][:6] for r in a["rows"]] == ["Приход", "Оплата"]
    assert a["turnover_credit"] == 560000 and a["turnover_debit"] == 300000
    assert a["closing"] == -120000 - 560000 + 300000               # наш долг 380 000
    assert "перед" in a["result"] and "380 000.00" in a["result"] and a["result"].startswith(f"Задолженность {o['name']}")
    assert any("ожидающие подписи" in w and "A-11U" in w for w in a["warnings"])
    assert not any("выписки" in w for w in a["warnings"])
    assert "A-12" not in str(a["rows"])

    x = api.get(url, params={"date_from": "2026-11-01", "date_to": "2026-11-30", "format": "xlsx"})
    assert x.content[:2] == b"PK" and cp_inn in x.headers["content-disposition"]
    assert api.get(url, params={"format": "pdf"}).content[:4] == b"%PDF"
    api.get(url, params={"date_from": "2026-11-30", "date_to": "2026-11-01"}, expect=400)

    # другая организация акт по чужому контрагенту не получит
    other = admin.post("/organizations", {"name": "ООО «Гамма»", "inn": next_inn(), "vat_payer": True})
    Api(admin.c, admin.token, other["id"]).get(url, expect=404)
