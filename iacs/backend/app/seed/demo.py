"""Демонстрационные данные: python -m app.seed.demo

Создаёт организацию ООО «Бета Трейд» (ИНН 305555555), пользователей с разными ролями и набор операций,
на которых видны основные проверки. Данные загружаются через API приложения — так же, как из интерфейса.
Повторный запуск ничего не дублирует (организация уже есть — скрипт завершается).
"""
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

FILES = Path(__file__).parent / "demo_files"
ORG_INN, SELLER = "305555555", "301234567"


def main():
    s = get_settings()
    with TestClient(app) as c:
        tok = c.post("/api/auth/login", json={"email": s.bootstrap_admin_email, "password": s.bootstrap_admin_password})
        if tok.status_code != 200:
            sys.exit("Не удалось войти администратором (пароль уже изменён?). Демо-данные загружаются только в новую базу.")
        h = {"Authorization": "Bearer " + tok.json()["access_token"]}

        def call(method, url, expect=200, **kw):
            r = c.request(method, "/api" + url, headers=h, **kw)
            if r.status_code != expect:
                sys.exit(f"{method} {url}: {r.status_code} {r.text[:500]}")
            return r.json()

        orgs = call("GET", "/organizations")
        if any(o["inn"] == ORG_INN for o in orgs):
            print("Демо-организация уже существует — ничего не делаю.")
            return
        org = call("POST", "/organizations", json={"name": "ООО «Бета Трейд»", "inn": ORG_INN, "vat_payer": True, "tax_regime": "general",
                                                   "address": "г. Ташкент", "chief_accountant": "Каримова Н."})
        h["X-Org-Id"] = str(org["id"])
        for email, name, role in (("chief@demo.uz", "Каримова Нигора (главный бухгалтер)", "chief_accountant"),
                                  ("accountant@demo.uz", "Алиев Тимур (бухгалтер)", "accountant"),
                                  ("auditor@demo.uz", "Ли Ольга (аудитор)", "auditor")):
            u = call("POST", "/users", json={"email": email, "full_name": name, "password": "demo12345"})
            call("POST", "/members", json={"user_id": u["id"], "role": role})

        # 1. Договор консалтинга из файла (распознавание + анализ рисков)
        f = call("POST", "/files/analyze", files={"file": ("Договор 15-К-2026.txt", (FILES / "contract_consulting.txt").read_bytes(), "text/plain")})
        fl = f["fields"]
        body = {k: fl.get(k) for k in ("number", "date", "subject", "subject_type", "amount", "currency", "amount_type", "vat_included", "vat_rate",
                                       "valid_to", "payment_terms", "payment_days", "acceptance_terms", "liability_terms", "termination_terms",
                                       "required_documents", "direction") if fl.get(k) is not None}
        cid = call("POST", "/contracts", json={**body, "counterparty_inn": SELLER, "counterparty_name": "ООО «Альфа Консалт»",
                                               "file_id": f["file"]["id"], "extracted": fl})["id"]
        # 2. ЭСФ за апрель (JSON Didox) + акт + платёж — полностью подтверждённая операция
        r = call("POST", "/invoices/upload", files={"file": ("esf_AK-0412.json", (FILES / "esf_consulting.json").read_bytes(), "application/json")})
        inv1 = r["invoice_ids"][0]
        call("POST", "/primary-documents", json={"counterparty_inn": SELLER, "contract_id": cid, "doc_type": "act_services", "number": "12",
                                                 "date": "2026-04-30", "period_from": "2026-04-01", "period_to": "2026-04-30",
                                                 "amount_without_vat": 44642857.14, "vat_amount": 5357142.86, "total_amount": 50000000})
        call("POST", "/payments", json={"counterparty_inn": SELLER, "number": "77", "date": "2026-05-08", "amount": 50000000,
                                        "purpose": "Оплата за консультационные услуги по сч/ф АК-0412 от 30.04.2026 по договору 15/К-2026"})
        # 3. ЭСФ за май — акта нет, оплачена частично, сумма с превышением лимита договора
        inv2 = call("POST", "/invoices", json={"seller_inn": SELLER, "seller_name": "ООО «Альфа Консалт»", "number": "АК-0531", "date": "2026-05-31",
                                               "contract_number": "15/К-2026", "contract_date": "2026-01-10", "esf_status": "signed",
                                               "items": [{"name": "Консультационные услуги по налогообложению за май 2026", "quantity": 1,
                                                          "price": 71428571.43, "amount": 71428571.43, "vat_rate": 12, "vat_amount": 8571428.57,
                                                          "total": 80000000}]})["id"]
        call("POST", "/payments", json={"counterparty_inn": SELLER, "number": "95", "date": "2026-06-10", "amount": 30000000,
                                        "purpose": "Частичная оплата по сч/ф АК-0531 по дог. 15/К-2026"})
        auto = call("POST", "/allocations/auto", json={})
        for a in auto["allocations"]:
            if a["invoice_id"] == inv1:
                call("POST", f"/allocations/{a['id']}/confirm")
        # 4. ЭСФ от неизвестного поставщика без договора, с ошибкой в арифметике
        inv3 = call("POST", "/invoices", json={"seller_inn": "309876543", "seller_name": "ООО «Строймаркет»", "number": "СМ-118", "date": "2026-06-15",
                                               "esf_status": "signed", "total_amount": 11500000, "amount_without_vat": 10000000, "vat_amount": 1200000,
                                               "items": [{"name": "Цемент М400, мешок 50 кг", "unit": "шт", "quantity": 200, "price": 50000,
                                                          "amount": 10000000, "vat_rate": 12, "vat_amount": 1200000, "total": 11200000}]})["id"]
        # 5. Услуги нерезидента
        nr = call("POST", "/counterparties", json={"name": "Global Audit Services GmbH", "inn": "209000111", "is_resident": False, "country": "Германия"})
        call("POST", "/contracts", json={"counterparty_id": nr["id"], "number": "GA-2026/3", "date": "2026-02-01", "subject": "Услуги по аудиту МСФО",
                                         "subject_type": "services", "amount": 20000, "currency": "EUR", "vat_rate": None, "vat_included": False,
                                         "valid_to": "2026-12-31", "required_documents": ["act_services"]})
        inv4 = call("POST", "/invoices", json={"seller_inn": "209000111", "seller_name": "Global Audit Services GmbH", "number": "INV-2026-031",
                                               "date": "2026-06-30", "contract_number": "GA-2026/3", "currency": "EUR", "is_foreign": True,
                                               "counterparty_id": nr["id"],
                                               "items": [{"name": "IFRS audit services, H1 2026", "quantity": 1, "price": 8000, "amount": 8000, "total": 8000}]})["id"]
        for i in (inv1, inv2, inv3, inv4):
            call("POST", f"/invoices/{i}/verify", json={"use_ai": False})
        print("Демо-данные загружены. Вход: chief@demo.uz / accountant@demo.uz / auditor@demo.uz, пароль demo12345 "
              f"(администратор: {s.bootstrap_admin_email}).")


if __name__ == "__main__":
    main()
