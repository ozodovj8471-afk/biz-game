"""ЭСФ, ожидающие подписи покупателя: очередь с готовностью к подписанию, обновление статуса по повторной выгрузке Didox
и перепроверка заключения. Система ЭСФ не подписывает и не отклоняет."""
from conftest import next_inn
from test_findings_quality import _esf, _upload


def _inv(api, number):
    iid = next(i["id"] for i in api.get("/invoices") if i["number"] == number)
    return api.get(f"/invoices/{iid}")


def test_unsigned_esf_queue_and_status_update(org):
    api, o = org
    cp = next_inn()
    waiting = [_esf(o, cp, "U-1", "2026-11-20", [("Услуги по уборке", 1, 500000)], status="Ожидает подписи"),
               _esf(o, cp, "U-2", "2026-11-21", [("Услуги по охране", 1, 300000)], status="Ожидает подписи")]
    _upload(api, waiting)

    q = api.get("/verification/awaiting-signature")
    assert {r["number"] for r in q["rows"]} == {"U-1", "U-2"} and q["vat_total"] == 60000 + 36000
    assert all(r["readiness"] == "check_first" for r in q["rows"])  # заключения ещё нет

    api.post("/invoices/verify-pending")
    q = api.get("/verification/awaiting-signature")
    r = next(x for x in q["rows"] if x["number"] == "U-1")
    # договора и акта в базе нет — подписывать рано; сама неподписанность ЭСФ в «мешает подписанию» не попадает
    assert r["readiness"] == "issues"
    titles = " ".join(x["title"] for x in r["issues"])
    assert "Договор" in titles or "договор" in titles
    assert "ожидает подписи" not in titles
    assert "esf_unsigned" in {f["code"] for f in _inv(api, "U-1")["latest_run"]["findings"]}

    # бухгалтер подписал U-1 в Didox и загрузил свежий архив
    signed = [_esf(o, cp, "U-1", "2026-11-20", [("Услуги по уборке", 1, 500000)], status="Подписан"), waiting[1]]
    res = _upload(api, signed)
    assert res["stats"]["status_updated"] == 1
    d = _inv(api, "U-1")["invoice"]
    assert d["esf_status"] == "signed" and d["needs_recheck"]
    assert "«Не подписан» → «Подписан»" in d["recheck_reason"]
    assert [x["number"] for x in api.get("/verification/awaiting-signature")["rows"]] == ["U-2"]

    api.post("/invoices/verify-pending")
    card = _inv(api, "U-1")
    assert not card["invoice"]["needs_recheck"]
    assert "esf_unsigned" not in {f["code"] for f in card["latest_run"]["findings"]}

    # более старая выгрузка (где U-1 ещё не подписана) статус назад не откатывает
    res = _upload(api, waiting[:1])  # другой файл: только U-1 в состоянии «ожидает подписи»
    assert res["stats"].get("status_older") == 1 and "status_updated" not in res["stats"]
    assert _inv(api, "U-1")["invoice"]["esf_status"] == "signed"

    # данные другой организации в очередь не попадают
    assert all(x["seller_inn"] == cp for x in api.get("/verification/awaiting-signature")["rows"])
