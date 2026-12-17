"""Чек-лист закрытия месяца по данным системы."""
from conftest import next_inn
from test_findings_quality import _esf, _upload


def test_month_close_checklist(org):
    api, o = org
    cp = next_inn()
    _upload(api, [_esf(o, cp, "M-1", "2026-11-10", [("Бумага", 10, 100000)]),
                  _esf(o, cp, "M-2", "2026-11-20", [("Тонер", 1, 100000)], status="Ожидает подписи"),
                  _esf(o, cp, "M-OCT", "2026-10-10", [("Папки", 1, 50000)])])
    c = api.get("/month-close", params={"month": "2026-11"})
    st = {x["key"]: x for x in c["items"]}
    assert st["esf_import"]["state"] == "done" and "входящих 2" in st["esf_import"]["value"]  # выгрузка позже конца месяца
    assert st["verified"]["state"] == "todo" and "2 из 2" in st["verified"]["value"]
    assert st["unsigned"]["state"] == "todo" and "ожидают подписи: 1" in st["unsigned"]["value"]
    assert st["bank"]["state"] == "todo" and st["osv"]["state"] == "todo"
    assert st["vat"]["state"] == "info"
    assert c["total"] == len(c["items"]) - 2  # «сведения» не считаются (НДС и разнесение без выписки)

    cp_id = next(x["id"] for x in api.get("/counterparties") if x["inn"] == cp)
    api.post("/payments", {"counterparty_id": cp_id, "direction": "outgoing", "number": "5", "date": "2026-11-25", "amount": 2000000})
    api.post("/invoices/verify-pending")
    st = {x["key"]: x for x in api.get("/month-close", params={"month": "2026-11"})["items"]}
    assert st["verified"]["state"] == "done"
    assert st["bank"]["state"] == "done" and "платежей: 1" in st["bank"]["value"]
    assert st["allocation"]["state"] == "warn"  # платёж ещё не разнесён по ЭСФ
    assert st["contracts"]["state"] == "warn" and st["decisions"]["state"] == "todo"

    # октябрь отдельно: одна ЭСФ, ноябрьские не попадают
    st = {x["key"]: x for x in api.get("/month-close", params={"month": "2026-10"})["items"]}
    assert "входящих 1" in st["esf_import"]["value"] and st["bank"]["state"] == "todo"
    # пустой месяц не выглядит закрытым
    st = {x["key"]: x for x in api.get("/month-close", params={"month": "2026-09"})["items"]}
    assert st["esf_import"]["state"] == "warn" and st["verified"]["state"] == "info" and st["unsigned"]["state"] == "info"
    api.get("/month-close", params={"month": "2026-13"}, expect=400)
    assert api.get("/month-close")["month"]  # по умолчанию — прошлый месяц
