"""Сценарии этапа 8: ошибки распознавания, дубликаты, частичные оплаты, доп. соглашения, лимиты, нерезиденты,
несколько юрлиц и разграничение прав."""
from conftest import Api, login, next_inn

SVC = "Консультационные услуги по вопросам бухгалтерского учёта"


def contract(api, cp_inn, number="1/2026", **kw):
    body = {"counterparty_inn": cp_inn, "counterparty_name": "ООО «Поставщик»", "number": number, "date": "2026-01-10",
            "subject": SVC, "subject_type": "services", "amount": 100_000_000, "amount_type": "fixed", "vat_rate": 12,
            "valid_to": "2026-12-31", "payment_days": 10, "required_documents": ["act_services", "invoice"]}
    body.update(kw)
    return api.post("/contracts", body)["id"]


def esf(api, seller_inn, number, total, date="2026-03-31", contract_number="1/2026", buyer_inn=None, name=SVC, vat_rate=12, **kw):
    base = round(total / (1 + vat_rate / 100), 2)
    vat = round(total - base, 2)
    body = {"seller_inn": seller_inn, "seller_name": "ООО «Поставщик»", "buyer_inn": buyer_inn, "number": number, "date": date,
            "contract_number": contract_number, "contract_date": "2026-01-10", "esf_status": "signed",
            "items": [{"name": name, "quantity": 1, "price": base, "amount": base, "vat_rate": vat_rate, "vat_amount": vat, "total": total}]}
    body.update(kw)
    return api.post("/invoices", body)["id"]


def act(api, cp_inn, contract_id, number, total, date="2026-03-31"):
    base = round(total / 1.12, 2)
    return api.post("/primary-documents", {"counterparty_inn": cp_inn, "contract_id": contract_id, "doc_type": "act_services",
                                           "number": number, "date": date, "amount_without_vat": base,
                                           "vat_amount": round(total - base, 2), "total_amount": total})["id"]


def verify(api, inv_id):
    api.post(f"/invoices/{inv_id}/verify", {"use_ai": False})
    run = api.get(f"/invoices/{inv_id}")["latest_run"]
    return run, {f["code"]: f for f in run["findings"]}


# ---------------------------------------------------------------- ошибки распознавания и идентификация


def test_bad_inn_and_wrong_buyer(org):
    api, o = org
    api.post("/counterparties", {"inn": "12345", "name": "Ошибка"}, expect=400)
    seller = next_inn()
    inv = esf(api, seller, "W-1", 11_200_000, buyer_inn=next_inn(), contract_number=None)
    run, f = verify(api, inv)
    assert "wrong_buyer" in f and run["overall_status"] == "red"
    assert "contract_not_found" in f
    assert "не найден" in f["contract_not_found"]["description"]


def test_scan_proposal_requires_confirmation(org):
    api, o = org
    text = ("СЧЕТ-ФАКТУРА № 77 от 15.03.2026\nПоставщик: ООО «Гамма» ИНН 302222222\nПокупатель: ИНН " + o["inn"] +
            "\nК договору № 5 от 01.02.2026\nИтого к оплате: 5 600 000,00 в т.ч. НДС 600 000,00\n").encode()
    r = api.post("/invoices/upload", files={"file": ("sf.txt", text, "text/plain")})
    assert r["mode"] == "proposal" and r["fields"]["number"] == "77"
    assert api.get("/invoices")["total"] == 0 if isinstance(api.get("/invoices"), dict) else api.get("/invoices") == []


# ---------------------------------------------------------------- дубликаты


def test_duplicates(org):
    api, o = org
    s = next_inn()
    contract(api, s)
    esf(api, s, "D-1", 11_200_000)
    api.post("/invoices", {"seller_inn": s, "number": "D-1", "date": "2026-03-31", "total_amount": 11_200_000}, expect=409)
    i2 = esf(api, s, "D-1/2", 11_200_000)  # другая ЭСФ на ту же сумму и дату
    _, f = verify(api, i2)
    assert "possible_duplicate" in f or "duplicate" in f


# ---------------------------------------------------------------- лимит, доп. соглашение, срок


def test_limit_and_supplement(org):
    api, o = org
    s = next_inn()
    c = contract(api, s, amount=20_000_000)
    act(api, s, c, "A1", 15_000_000, "2026-02-28")
    i1 = esf(api, s, "L-1", 15_000_000, date="2026-02-28")
    run, f = verify(api, i1)
    assert "limit_exceeded" not in f
    act(api, s, c, "A2", 10_000_000, "2026-03-31")
    i2 = esf(api, s, "L-2", 10_000_000)
    run, f = verify(api, i2)
    assert f["limit_exceeded"]["severity"] == "red"

    # доп. соглашение увеличивает сумму с 01.03.2026 — при повторной проверке используется новая сумма
    api.post("/supplements", {"contract_id": c, "number": "1", "date": "2026-03-01", "effective_from": "2026-03-01",
                               "new_amount": 50_000_000})
    run, f = verify(api, i2)
    assert "limit_exceeded" not in f, f.keys()
    detail = api.get(f"/contracts/{c}")
    assert detail["effective_terms"]["terms"]["amount"]["value"] == 50_000_000
    assert "Доп. соглашение № 1" in detail["effective_terms"]["terms"]["amount"]["source"]
    assert detail["term_changes"], "история изменений условий"
    # первоначальная ЭСФ (до вступления ДС в силу) проверяется по первоначальной сумме
    run, f = verify(api, i1)
    assert "limit_exceeded" not in f


def test_expired_contract_and_prolongation_by_supplement(org):
    api, o = org
    s = next_inn()
    c = contract(api, s, valid_to="2026-02-28")
    i = esf(api, s, "E-1", 5_600_000)
    run, f = verify(api, i)
    assert f["contract_not_valid"]["severity"] == "red"
    api.post("/supplements", {"contract_id": c, "number": "2", "date": "2026-02-20", "new_valid_to": "2026-12-31"})
    run, f = verify(api, i)
    assert "contract_not_valid" not in f


def test_no_amount_contract_is_not_violation(org):
    api, o = org
    s = next_inn()
    contract(api, s, amount=None, amount_type="by_fact")
    i = esf(api, s, "N-1", 999_000_000)
    run, f = verify(api, i)
    assert "limit_exceeded" not in f and f["no_limit"]["severity"] == "info"


def test_subject_mismatch(org):
    api, o = org
    s = next_inn()
    contract(api, s)
    i = esf(api, s, "S-1", 5_600_000, name="Цемент М400 навалом")
    run, f = verify(api, i)
    assert "subject_mismatch" in f or "subject_partial" in f


def test_arithmetic_and_vat_rate(org):
    api, o = org
    s = next_inn()
    contract(api, s)
    i = api.post("/invoices", {"seller_inn": s, "number": "AR-1", "date": "2026-03-31", "contract_number": "1/2026",
                               "esf_status": "signed", "total_amount": 12_000_000, "amount_without_vat": 10_000_000, "vat_amount": 1_200_000,
                               "items": [{"name": SVC, "quantity": 2, "price": 5_000_000, "amount": 10_000_000, "vat_rate": 12,
                                          "vat_amount": 1_200_000, "total": 11_200_000}]})["id"]
    run, f = verify(api, i)
    assert f["arithmetic"]["severity"] == "red"
    i2 = esf(api, s, "AR-2", 11_500_000, vat_rate=15)
    run, f = verify(api, i2)
    assert "vat_rate_unusual" in f


# ---------------------------------------------------------------- оплаты


def test_partial_and_one_payment_many_invoices(org):
    api, o = org
    s = next_inn()
    c = contract(api, s)
    act(api, s, c, "P1", 11_200_000, "2026-02-28")
    act(api, s, c, "P2", 22_400_000, "2026-03-31")
    i1 = esf(api, s, "P-1", 11_200_000, date="2026-02-28")
    i2 = esf(api, s, "P-2", 22_400_000)
    pay = api.post("/payments", {"counterparty_inn": s, "date": "2026-04-05", "amount": 20_000_000, "purpose": "Оплата по дог. 1/2026"})["id"]
    api.post("/allocations", {"payment_id": pay, "invoice_id": i1, "amount": 11_200_000})
    api.post("/allocations", {"payment_id": pay, "invoice_id": i2, "amount": 8_800_000})
    api.post("/allocations", {"payment_id": pay, "invoice_id": i2, "amount": 9_000_000}, expect=400)  # больше остатка
    run, f = verify(api, i1)
    assert not {"no_payment", "partially_paid", "overpaid"} & set(f)
    run, f = verify(api, i2)
    assert "partially_paid" in f and "13 600 000" in f["partially_paid"]["description"]
    bal = api.get(f"/counterparties/{api.get(f'/invoices/{i1}')['invoice']['counterparty_id']}")["balance"]
    assert round(bal["supplier"]["debt"]) == 13_600_000, bal
    # архивный платёж в расчётах не участвует
    api.post(f"/payments/{pay}/archive", {"reason": "ошибочная выписка"})
    run, f = verify(api, i1)
    assert "no_payment" in f


# ---------------------------------------------------------------- нерезидент


def test_nonresident_services(org):
    api, o = org
    cp = api.post("/counterparties", {"name": "Foreign Consulting GmbH", "inn": None, "is_resident": False, "country": "DE"},
                  expect=None) if False else None
    s = next_inn()
    cid = api.post("/counterparties", {"name": "Foreign Consulting GmbH", "inn": s, "is_resident": False, "country": "DE"})["id"]
    contract(api, s, currency="EUR", amount=10_000, vat_rate=None)
    i = api.post("/invoices", {"seller_inn": s, "number": "INV-2026-7", "date": "2026-03-31", "contract_number": "1/2026",
                               "currency": "EUR", "is_foreign": True, "counterparty_id": cid,
                               "items": [{"name": "Consulting services", "quantity": 1, "price": 5000, "amount": 5000, "total": 5000}]})["id"]
    run, f = verify(api, i)
    assert "nonres_vat" in f and "nonres_wht" in f
    assert any(r["verification_status"] != "verified" for r in f["nonres_wht"]["legal_refs"])


# ---------------------------------------------------------------- изоляция юрлиц и права


def test_org_isolation_and_roles(admin, org):
    api, o = org
    s = next_inn()
    c = contract(api, s)
    other = admin.post("/organizations", {"name": "ООО «Другая»", "inn": next_inn()})
    api_other = Api(admin.c, admin.token, other["id"])
    api_other.get(f"/contracts/{c}", expect=404)
    assert api_other.get("/counterparties") == [] or api_other.get("/counterparties").get("items") == []

    u = admin.post("/users", {"email": f"acc{s}@firm.uz", "full_name": "Бухгалтер", "password": "Passw0rd!x"})
    api.post("/members", {"user_id": u["id"], "role": "accountant"})
    acc = Api(admin.c, login(admin.c, f"acc{s}@firm.uz", "Passw0rd!x"), o["id"])
    acc.get(f"/contracts/{c}")
    Api(admin.c, acc.token, other["id"]).get("/contracts", expect=403)  # нет доступа к чужому юрлицу
    acc.post(f"/contracts/{c}/archive", {"reason": "не нужен"}, expect=403)  # архивирует только главный бухгалтер

    i = esf(acc, s, "R-1", 5_600_000)
    run, f = verify(acc, i)
    assert run["overall_status"] in ("orange", "red")  # нет акта
    acc.post(f"/invoices/{i}/decision", {"decision": "accept", "comment": "Принять без акта, акт будет позже"}, expect=403)

    v = admin.post("/users", {"email": f"view{s}@firm.uz", "full_name": "Наблюдатель", "password": "Passw0rd!x"})
    api.post("/members", {"user_id": v["id"], "role": "viewer"})
    viewer = Api(admin.c, login(admin.c, f"view{s}@firm.uz", "Passw0rd!x"), o["id"])
    viewer.get("/dashboard")
    viewer.post("/counterparties", {"inn": next_inn(), "name": "X"}, expect=403)


def test_archive_not_delete_and_audit(org):
    api, o = org
    s = next_inn()
    c = contract(api, s)
    api.post(f"/contracts/{c}/archive", {"reason": "x"}, expect=400)  # причина обязательна
    api.post(f"/contracts/{c}/archive", {"reason": "заключён новый договор"})
    assert api.get(f"/contracts/{c}")["contract"]["archived_at"]
    api.post(f"/contracts/{c}/restore")
    log = api.get("/audit", params={"entity_type": "contract", "entity_id": c})
    items = log if isinstance(log, list) else log["items"]
    assert {"create", "archive", "restore"} <= {x["action"] for x in items}
