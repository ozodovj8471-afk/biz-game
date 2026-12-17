"""Комплексная проверка входящей ЭСФ и всей хозяйственной операции.

Этапы: 1 — идентификация; 2 — договор; 3 — финансовая проверка; 4 — первичные документы;
5 — оплата; 6 — итоговое заключение; 7 — налоговый контроль.

Статусы: green — проверка пройдена; yellow — замечания, не препятствующие принятию; orange — требуется
решение главного бухгалтера; red — существенные несоответствия.

Принцип формулировок: отсутствие документа в базе ≠ его фактическое отсутствие. Пишем «не найден в базе».
"""
import re
from datetime import date, timedelta

from rapidfuzz import fuzz
from sqlalchemy import func, select

from app.core import audit
from app.core.config import get_settings
from app.core.db import utcnow
from app.models import (ExchangeRate, Invoice, InvoiceSpecificationLink, Payment, PaymentAllocation,
                        VerificationFinding, VerificationRun)
from app.services import linking, rent
from app.services.norms import NormBook
from app.services.normalize import money, norm_docnum, tokens
from app.services.payments import PAYMENT_DIR
from app.services.terms import contract_label, effective_terms, is_valid_on, value

SEV_ORDER = {"info": 0, "green": 0, "yellow": 1, "orange": 2, "red": 3}
STATUS_TITLES = {"green": "ЗЕЛЁНЫЙ", "yellow": "ЖЁЛТЫЙ", "orange": "ОРАНЖЕВЫЙ", "red": "КРАСНЫЙ"}
STATUS_MEANING = {
    "green": "проверка пройдена, документ может быть принят к учёту",
    "yellow": "есть замечания, не препятствующие принятию документа",
    "orange": "требуется решение главного бухгалтера",
    "red": "выявлены существенные несоответствия: необходимо исправление или дополнительное документальное подтверждение",
}
STAGE_TITLES = {1: "Идентификация", 2: "Договор", 3: "Финансовая проверка", 4: "Первичные документы",
                5: "Оплата", 6: "Итог", 7: "Налоговый контроль"}
ACT_TYPES = {"act_services", "act_works", "acceptance_act"}
DOC_TITLES = {"act_services": "акт оказанных услуг", "act_works": "акт выполненных работ", "waybill": "накладная",
              "acceptance_act": "акт приёма-передачи", "other": "первичный документ",
              "primary_any": "первичный документ (акт или накладная)"}


def fmt(v) -> str:
    return f"{(v or 0):,.2f}".replace(",", " ")


def inv_label(inv: Invoice) -> str:
    return f"ЭСФ № {inv.number}" + (f" от {inv.date:%d.%m.%Y}" if inv.date else "")


def doc_label(d) -> str:
    return f"{DOC_TITLES.get(d.doc_type, 'документ').capitalize()} № {d.number}" + (f" от {d.date:%d.%m.%Y}" if d.date else "")


class Checker:
    def __init__(self, ctx, inv: Invoice, use_ai: bool = False, today: date | None = None):
        self.ctx, self.db, self.inv = ctx, ctx.db, inv
        self.use_ai = use_ai
        self.today = today or date.today()
        self.tol = get_settings().amount_tolerance
        self.book = NormBook(ctx.db)
        self.findings: list[dict] = []
        self.context: dict = {"invoice": {"id": inv.id, "label": inv_label(inv)}}
        self.contract = None
        self.terms = None
        self.primary_docs = []
        self.specs = []
        self.ai_used = False
        self.passed: dict[int, list[str]] = {i: [] for i in range(1, 8)}

    # ---------------------------------------------------------------- helpers
    def add(self, stage, severity, code, title, description, doc=None, clause=None, risk=None, action=None,
            norms=(), source="rule"):
        d_type, d_id, d_label = doc if doc else ("invoice", self.inv.id, inv_label(self.inv))
        self.findings.append(dict(stage=stage, severity=severity, code=code, title=title, description=description,
                                  document_type=d_type, document_id=d_id, document_label=d_label,
                                  contract_clause=clause, risk=risk, action=action,
                                  legal_refs=self.book.refs(*norms) if norms else None, source=source))

    def ok(self, stage, text):
        self.passed[stage].append(text)

    def extend_finding(self, codes, risk: str, norms=()) -> bool:
        """Налоговое последствие уже найденного замечания дописывается в него, а не выводится вторым замечанием."""
        f = next((x for x in self.findings if x["code"] in codes), None)
        if f is None:
            return False
        f["risk"] = f"{f['risk']} {risk}".strip() if f.get("risk") else risk
        refs = f.get("legal_refs") or []
        for r in self.book.refs(*norms) if norms else []:
            if r not in refs:
                refs.append(r)
        f["legal_refs"] = refs or None
        return True

    def cdoc(self):
        return ("contract", self.contract.id, contract_label(self.contract)) if self.contract else None

    def clause_no(self, field):
        """Номер пункта договора, из которого извлечено условие (если известен)."""
        c = self.contract
        return (((c.extracted or {}).get("evidence") or {}).get(field) or {}).get("clause") if c else None

    def term_src(self, f):
        """Источник действующего условия: пункт договора или доп. соглашение."""
        if not self.terms:
            return None
        return self.terms["terms"][f]["source"]  # уже содержит пункт договора или реквизиты доп. соглашения

    # ---------------------------------------------------------------- run
    def run(self) -> VerificationRun:
        self.stage1()
        self.stage2()
        self.stage3()
        self.stage4()
        self.stage5()
        self.stage7_tax()
        if self.use_ai:
            self.stage_ai()
        return self.stage6_conclusion()

    # ---------------------------------------------------------------- 1. Идентификация
    def stage1(self):
        inv, org = self.inv, self.ctx.org
        if inv.direction != "in":
            self.add(1, "info", "outgoing", "Исходящая ЭСФ",
                     "Проверка рассчитана на входящие ЭСФ; для исходящей выполнены применимые проверки.")
        if not inv.seller_inn:
            self.add(1, "red", "no_seller_inn", "ИНН поставщика не распознан",
                     "В ЭСФ не найден/не распознан ИНН продавца — контрагент не может быть определён автоматически.",
                     action="Проверить документ и выбрать контрагента вручную.")
        if inv.direction == "in":
            if inv.buyer_inn and inv.buyer_inn != org.inn:
                self.add(1, "red", "wrong_buyer", "ЭСФ выставлена на другое лицо",
                         f"ИНН покупателя в ЭСФ {inv.buyer_inn} не совпадает с ИНН организации {org.inn} ({org.name}).",
                         risk="Документ не относится к организации; НДС к зачёту и расходы не подтверждаются.",
                         action="Вернуть ЭСФ поставщику для исправления; не принимать к учёту.",
                         norms=("NK_266", "NK_ESF"))
            elif not inv.buyer_inn:
                self.add(1, "yellow", "no_buyer_inn", "ИНН покупателя не указан/не распознан",
                         "Невозможно подтвердить, что ЭСФ выставлена на нашу организацию.", action="Проверить реквизиты покупателя.")
            else:
                self.ok(1, f"ИНН покупателя совпадает с ИНН организации ({org.inn})")
            if inv.seller_inn and inv.seller_inn == org.inn:
                self.add(1, "red", "self_invoice", "Продавец совпадает с нашей организацией",
                         "ИНН продавца равен ИНН организации — вероятно, ЭСФ загружена как входящая ошибочно.",
                         action="Проверить направление документа.")
        cp = inv.counterparty
        if cp is None and inv.seller_inn:
            cp, created = linking.get_or_create_counterparty(self.ctx, inv.seller_inn, inv.seller_name)
            inv.counterparty_id = cp.id if cp else None
            inv.counterparty = cp
        if cp is None:
            self.add(1, "orange", "no_counterparty", "Контрагент не определён",
                     "Карточка контрагента не найдена и не может быть создана без ИНН.",
                     action="Выбрать контрагента вручную в карточке ЭСФ.")
            return
        self.context["counterparty"] = {"id": cp.id, "name": cp.name, "inn": cp.inn, "status": cp.status,
                                        "is_resident": cp.is_resident}
        if cp.inn and inv.seller_inn and cp.inn != inv.seller_inn:
            self.add(1, "red", "cp_inn_mismatch", "ИНН продавца не совпадает с карточкой контрагента",
                     f"В ЭСФ ИНН {inv.seller_inn}, в выбранной карточке — {cp.inn} ({cp.name}).",
                     action="Проверить выбор контрагента.")
        if cp.status in ("blocked", "liquidated", "suspicious"):
            titles = {"blocked": "заблокирован", "liquidated": "ликвидирован", "suspicious": "отмечен как сомнительный"}
            self.add(1, "red" if cp.status != "suspicious" else "orange", "cp_status", f"Контрагент {titles[cp.status]}",
                     f"В карточке контрагента «{cp.name}» установлен статус «{titles[cp.status]}».",
                     doc=("counterparty", cp.id, cp.name), risk="Риск непризнания расходов и вычета НДС по операции.",
                     action="Проверить благонадёжность контрагента и обоснованность операции.",
                     norms=("NK_EXPENSE_RECOGNITION", "NK_266"))
        prev = self.db.scalar(select(func.count(Invoice.id)).where(
            Invoice.organization_id == self.ctx.org_id, Invoice.counterparty_id == cp.id, Invoice.id != inv.id,
            Invoice.archived_at.is_(None), Invoice.date <= (inv.date or self.today)))
        self.context["previous_invoices"] = prev
        if prev == 0:
            self.add(1, "yellow" if cp.status != "new" else "yellow", "first_operation", "Первая операция с контрагентом",
                     f"Предыдущих ЭСФ от «{cp.name}» в базе не найдено.",
                     doc=("counterparty", cp.id, cp.name),
                     action="Проверить регистрацию и статус контрагента (my.soliq.uz), полноту реквизитов в карточке.")
        else:
            self.ok(1, f"Контрагент «{cp.name}» (ИНН {cp.inn}) найден; ранее загружено ЭСФ: {prev}")
        if cp.status == "new":
            self.add(1, "info", "cp_new", "Карточка контрагента создана автоматически",
                     f"Карточка «{cp.name}» создана по данным ЭСФ; реквизиты требуют проверки.",
                     doc=("counterparty", cp.id, cp.name), action="Заполнить и подтвердить карточку контрагента.")
        if not inv.date:
            self.add(1, "red", "no_date", "Не указана дата ЭСФ", "Дата документа не заполнена/не распознана.",
                     action="Указать дату ЭСФ.")
        elif inv.date > self.today:
            self.add(1, "red", "future_date", "Дата ЭСФ в будущем", f"Дата ЭСФ {inv.date:%d.%m.%Y} позже текущей даты.",
                     action="Проверить дату документа.")
        if inv.kind in ("corrective", "additional"):
            self.add(1, "yellow", "corrective", "Исправленная/дополнительная ЭСФ",
                     "Документ является исправленным или дополнительным: в учёте отражается как корректировка "
                     "исходного документа, а не как новая операция.", action="Найти и связать исходную ЭСФ.")

    # ---------------------------------------------------------------- 2. Договор
    def stage2(self):
        inv = self.inv
        if not inv.counterparty_id:
            return
        res = linking.find_contract_for_invoice(self.ctx, inv)
        c = res["contract"]
        cands = res["candidates"]
        if c is None:
            if cands:
                self.add(2, "orange", "contract_ambiguous", "Договор не определён однозначно",
                         f"{res['reason'].capitalize()}: " + "; ".join(contract_label(x) for x in cands[:5]) + ".",
                         action="Выбрать договор в карточке ЭСФ.")
            else:
                cn = f" (в ЭСФ указан договор № {inv.contract_number}" + (f" от {inv.contract_date:%d.%m.%Y}" if inv.contract_date else "") + ")" if inv.contract_number else ""
                self.add(2, "orange", "contract_not_found", "Договор не найден в базе",
                         f"Договор с контрагентом не найден в базе{cn}. Это не означает, что договора не существует.",
                         risk="Без договора не подтверждены условия, предмет и обоснованность операции.",
                         action="Загрузить договор в систему или подтвердить его наличие; при отсутствии — получить у поставщика.",
                         norms=("NK_EXPENSE_RECOGNITION",))
            self.context["contract"] = None
            return
        if res["method"] == "auto" and inv.contract_id != c.id:
            audit.log(self.ctx, "link", "invoice", inv.id, inv_label(inv), {"contract_id": [inv.contract_id, c.id]},
                      details=f"Автосвязь с договором: {res['reason']}")
            inv.contract_id = c.id
            inv.contract_link_method = "auto"
        self.contract = c
        on = inv.date or self.today
        self.terms = effective_terms(c, on)
        t = self.terms
        self.context["contract"] = {
            "id": c.id, "label": contract_label(c), "link": res["reason"], "subject_type": c.subject_type,
            "effective_terms": {k: {"value": v["value"], "source": v["source"]} for k, v in t["terms"].items()},
            "applied_supplements": t["applied_supplements"], "future_supplements": t["future_supplements"]}
        if c.status == "draft":
            self.add(2, "yellow", "contract_draft", "Договор в статусе «Проект»",
                     f"{contract_label(c)} не подтверждён бухгалтером (например, загружен из архива Didox автоматически). "
                     "Условия договора применены к проверке, но их нужно сверить с подписанным документом.",
                     doc=self.cdoc(), action="Открыть договор, проверить извлечённые поля и перевести в статус «Действует».")
        if res.get("weak"):
            self.add(2, "yellow", "contract_weak_link", "Договор определён по контрагенту",
                     res["reason"].capitalize() + ".", doc=self.cdoc(),
                     action="Подтвердить договор в карточке ЭСФ; попросить поставщика указывать номер договора в ЭСФ.")
        else:
            self.ok(2, f"{contract_label(c)} — {res['reason']}")
        if res.get("date_mismatch"):
            self.add(2, "yellow", "contract_date_mismatch", "Дата договора в ЭСФ не совпадает",
                     f"В ЭСФ указана дата договора {inv.contract_date:%d.%m.%Y}, в базе — {c.date:%d.%m.%Y}.",
                     doc=self.cdoc(), action="Проверить реквизиты договора в ЭСФ.")
        if t["applied_supplements"]:
            self.ok(2, "Учтены доп. соглашения: " + "; ".join(
                f"{s['label']} (изменено: {', '.join(s['fields']) or 'прочие условия'})" for s in t["applied_supplements"]))
        if t["future_supplements"]:
            self.add(2, "info", "future_supplements", "Есть доп. соглашения, вступающие в силу позже даты ЭСФ",
                     "; ".join(f"{s['label']} — с {s['effective_from']:%d.%m.%Y}" for s in t["future_supplements"])
                     + ". При проверке не применялись.", doc=self.cdoc())
        if c.direction != "purchase" and inv.direction == "in":
            self.add(2, "orange", "contract_direction", "Договор оформлен как договор продажи",
                     f"{contract_label(c)} отмечен как договор, по которому наша организация — продавец, а ЭСФ входящая.",
                     doc=self.cdoc(), action="Проверить направление договора или выбор договора.")
        # Действие на дату
        if inv.date:
            valid, why = is_valid_on(t, c, inv.date)
            if not valid:
                sev = "red"
                self.add(2, sev, "contract_not_valid", "Договор не действовал на дату ЭСФ",
                         f"{contract_label(c)}: {why}.", doc=self.cdoc(),
                         clause=self.term_src("valid_to"),
                         risk="Операция не подтверждена действующим договором; риск непризнания расходов и вычета НДС.",
                         action="Получить доп. соглашение о продлении срока или новый договор.",
                         norms=("CIVIL_CODE_CONTRACT", "NK_EXPENSE_RECOGNITION"))
            elif "автопролонгац" in why:
                self.add(2, "yellow", "contract_prolonged", "Срок договора продлён автопролонгацией", why + ".",
                         doc=self.cdoc(), clause=self.term_src("valid_to"),
                         action="Убедиться, что ни одна из сторон не заявила об отказе от продления.")
            else:
                self.ok(2, f"Договор действовал на дату ЭСФ ({why})")
            if c.date and inv.date < c.date:
                self.add(2, "red", "invoice_before_contract", "ЭСФ выставлена раньше даты договора",
                         f"Дата ЭСФ {inv.date:%d.%m.%Y} раньше даты договора {c.date:%d.%m.%Y}.", doc=self.cdoc(),
                         action="Проверить, не относится ли ЭСФ к другому договору.")
        # Предмет
        self._check_subject()
        # Спецификация
        self.specs = linking.contract_specifications(self.ctx, c)
        req = set(c.required_documents or [])
        if "specification" in req and not self.specs:
            self.add(2, "orange", "spec_not_found", "Спецификация не найдена в базе",
                     "Договор предусматривает оформление спецификаций, но ни одна спецификация к договору в базе не найдена.",
                     doc=self.cdoc(), action="Загрузить спецификацию или подтвердить её наличие.")
        elif self.specs:
            self.ok(2, f"Спецификаций к договору: {len(self.specs)}")

    @property
    def no_lines(self) -> bool:
        """ЭСФ из реестра Didox (Excel): товарных строк в выгрузке нет, есть только итоги."""
        return self.inv.source == "didox_excel"

    def _check_subject(self):
        c, inv = self.contract, self.inv
        if self.no_lines:
            self.add(2, "info", "lines_not_loaded", "Предмет и позиции ЭСФ не проверены",
                     "ЭСФ загружена из реестра Didox (Excel), в котором нет товарных строк. Соответствие предмету договора, "
                     "ценам спецификации и строкам актов не проверялось; суммы, договор, лимит, акты и оплата проверены.",
                     action="Для полной проверки загрузите JSON этой ЭСФ из Didox (раздел «Входящие ЭСФ») — "
                            "запись дополнится строками без дублирования.")
            return
        subject = value(self.terms, "subject") or ""
        corpus = subject + " " + " ".join(cl.text for cl in c.clauses if cl.category == "subject")
        # предмет со ссылкой на раздел/пункт договора («продукцию, указанную в статье 2») — учитываем текст этого раздела
        for ref in re.findall(r"указанн\w*\s+в\s+(?:стать\w*|раздел\w*|пункт\w*|п\.)\s*(\d{1,2}(?:\.\d{1,2})?)", subject, re.I):
            corpus += " " + " ".join(cl.text for cl in c.clauses if cl.number and (cl.number == ref or cl.number.startswith(ref + ".")))
        corpus += " " + " ".join(i.name for s in linking.contract_specifications(self.ctx, c) for i in s.items)
        if not corpus.strip():
            self.add(2, "yellow", "no_subject", "Предмет договора не заполнен",
                     "Сопоставить предмет ЭСФ с договором невозможно: предмет договора в карточке не заполнен.",
                     doc=self.cdoc(), action="Заполнить предмет договора (или загрузить текст договора).")
            return
        bad, weak = [], []
        ctoks = tokens(corpus)
        for it in inv.items:
            itoks = tokens(it.name)
            overlap = len(itoks & ctoks) / len(itoks) if itoks else 0
            score = max(fuzz.token_set_ratio(it.name.lower(), corpus.lower()), overlap * 100)
            if score < 45:
                bad.append(it.name)
            elif score < 70:
                weak.append(it.name)
        # тип предмета: услуги в договоре поставки и наоборот
        names = " ".join(i.name.lower() for i in inv.items)
        looks_service = any(w in names for w in ("услуг", "консульт", "обслуживан", "xizmat", "аренд", "работ"))
        type_conflict = (c.subject_type == "goods" and looks_service and not any(w in corpus.lower() for w in ("услуг", "работ")))
        src = self.term_src("subject")
        if bad or type_conflict:
            self.add(2, "orange", "subject_mismatch", "Предмет ЭСФ не соответствует предмету договора",
                     ("Позиции ЭСФ, не найденные в предмете договора/спецификациях: " + "; ".join(bad[:10]) + ". " if bad else "")
                     + ("Договор — на поставку товаров, а в ЭСФ — услуги/работы. " if type_conflict else "")
                     + f"Предмет договора: «{subject[:300]}».",
                     doc=self.cdoc(), clause=src, risk="Операция может не подтверждаться договором; риск непризнания расходов.",
                     action="Проверить, предусмотрены ли эти товары/услуги договором; при необходимости — оформить доп. соглашение.",
                     norms=("NK_EXPENSE_RECOGNITION",))
        elif weak:
            self.add(2, "yellow", "subject_partial", "Соответствие предмету требует подтверждения",
                     "Наименования частично совпадают с предметом договора: " + "; ".join(weak[:10]) + ".",
                     doc=self.cdoc(), clause=src, action="Подтвердить соответствие предмету договора.")
        elif inv.items:
            self.ok(2, f"Наименования ЭСФ соответствуют предмету договора ({src})")

    # ---------------------------------------------------------------- 3. Финансы
    def stage3(self):
        inv = self.inv
        tol = self.tol
        # Арифметика строк
        errs = []
        for it in inv.items:
            if it.quantity is not None and it.price is not None and it.amount is not None:
                calc = money(it.quantity * it.price)
                if abs(calc - it.amount) > max(tol, abs(it.quantity) * 0.01):
                    errs.append(f"строка {it.position} «{it.name[:60]}»: {it.quantity} × {fmt(it.price)} = {fmt(calc)}, указано {fmt(it.amount)}")
            if it.vat_rate and it.amount is not None and it.vat_amount is not None:
                calc = money(it.amount * it.vat_rate / 100)
                if abs(calc - it.vat_amount) > tol:
                    errs.append(f"строка {it.position}: НДС {it.vat_rate:g}% от {fmt(it.amount)} = {fmt(calc)}, указано {fmt(it.vat_amount)}")
            if it.amount is not None and it.total is not None:
                if abs(money(it.amount + (it.vat_amount or 0)) - it.total) > tol:
                    errs.append(f"строка {it.position}: стоимость + НДС ≠ сумма с НДС ({fmt(it.total)})")
        if inv.items:
            s_amt = money(sum(i.amount or 0 for i in inv.items))
            s_vat = money(sum(i.vat_amount or 0 for i in inv.items))
            s_tot = money(sum(i.total or 0 for i in inv.items))
            for name, a, b in (("стоимость без НДС", s_amt, inv.amount_without_vat), ("НДС", s_vat, inv.vat_amount),
                               ("итог", s_tot, inv.total_amount)):
                if abs(a - (b or 0)) > tol:
                    errs.append(f"итоговая {name} {fmt(b)} ≠ сумме строк {fmt(a)}")
        if abs(money((inv.amount_without_vat or 0) + (inv.vat_amount or 0)) - (inv.total_amount or 0)) > tol:
            errs.append(f"стоимость {fmt(inv.amount_without_vat)} + НДС {fmt(inv.vat_amount)} ≠ итог {fmt(inv.total_amount)}")
        if errs:
            self.add(3, "red", "arithmetic", "Арифметические ошибки в ЭСФ", "; ".join(errs) + ".",
                     risk="Неверная сумма расходов и НДС к зачёту.", action="Запросить у поставщика исправленную ЭСФ.")
        else:
            self.ok(3, "Арифметика ЭСФ (количество × цена, НДС, итоги) верна")
        if (inv.total_amount or 0) <= 0 and inv.kind == "standard":
            self.add(3, "orange", "non_positive", "Нулевая или отрицательная сумма ЭСФ",
                     f"Итог ЭСФ {fmt(inv.total_amount)}.", action="Проверить тип документа (корректировка/возврат).")
        # Ставка НДС
        std = self.book.rate("vat_standard", inv.date)
        simp = self.book.rate("vat_simplified", inv.date)
        rates = {it.vat_rate for it in inv.items}
        for r in rates:
            if r is None or r == 0:
                continue
            if std and abs(r - std.value) < 0.01:
                continue
            if simp and abs(r - simp.value) < 0.01:
                continue  # отражается в налоговом этапе
            self.add(3, "red", "vat_rate_unusual", f"Нестандартная ставка НДС {r:g}%",
                     f"Ставка НДС {r:g}% не соответствует ставкам законодательной базы на дату ЭСФ "
                     f"({std.value:g}%" + (f", {simp.value:g}% упрощённый" if simp else "") + ")." if std else "",
                     action="Проверить ставку; запросить исправленную ЭСФ.", norms=("NK_VAT_RATE",))
        # Дубли
        self._check_duplicates()
        c = self.contract
        if not c:
            return
        t = self.terms
        cur = value(t, "currency") or "UZS"
        if cur != inv.currency:
            rate = self.db.scalar(select(ExchangeRate).where(ExchangeRate.currency == cur, ExchangeRate.rate_date <= (inv.date or self.today))
                                  .order_by(ExchangeRate.rate_date.desc()).limit(1))
            self.add(3, "yellow", "currency_diff", f"Договор в валюте {cur}, ЭСФ в {inv.currency}",
                     f"Сумма договора выражена в {cur}. " + (f"Курс {cur} на {rate.rate_date:%d.%m.%Y}: {rate.rate:g}. " if rate else
                                                           "Курс ЦБ на дату ЭСФ в базе не найден. ")
                     + "Проверьте пересчёт по курсу, установленному договором.", doc=self.cdoc(), clause=self.term_src("currency"),
                     action="Сверить сумму ЭСФ с суммой договора по курсу на дату.", norms=("LAW_CURRENCY",))
        # Лимит
        amount_type = value(t, "amount_type")
        limit = value(t, "amount")
        used_rows = list(self.db.execute(select(Invoice.id, Invoice.number, Invoice.date, Invoice.total_amount, Invoice.amount_without_vat)
                                         .where(Invoice.contract_id == c.id, Invoice.direction == inv.direction,
                                                Invoice.archived_at.is_(None), Invoice.id != inv.id,
                                                Invoice.esf_status.notin_(["rejected", "cancelled"]))))
        # лимит расходуется в хронологическом порядке: учитываются ЭСФ, выставленные не позднее проверяемой
        if inv.date:
            later = [r for r in used_rows if r.date and (r.date > inv.date or (r.date == inv.date and r.id > inv.id))]
            if later:
                lim_info_later = money(sum((r.total_amount if c.vat_included else r.amount_without_vat) or 0 for r in later))
                self.context["limit_later_invoices"] = {"count": len(later), "amount": lim_info_later}
            used_rows = [r for r in used_rows if r not in later]
        field = (lambda r: r.total_amount) if c.vat_included else (lambda r: r.amount_without_vat)
        used_before = money(sum(field(r) or 0 for r in used_rows))
        this_amt = money(inv.total_amount if c.vat_included else inv.amount_without_vat)
        lim_info = {"amount_type": amount_type, "limit": limit, "used_other": used_before, "this": this_amt,
                    "vat_included": c.vat_included, "other_invoices": len(used_rows)}
        if amount_type in ("no_amount", "by_fact") or not limit:
            self.add(3, "info", "no_limit", "Лимит договора не применяется",
                     "Договор бессуммовой / с оплатой по факту — отсутствие фиксированной суммы не является нарушением; "
                     "сумма операции подтверждается первичными документами" + (" и спецификациями." if self.specs else "."),
                     doc=self.cdoc(), clause=self.term_src("amount"))
        elif cur != inv.currency:
            lim_info["skipped"] = "валюта договора отличается"
        else:
            total_used = money(used_before + this_amt)
            remaining = money(limit - total_used)
            lim_info.update(total_used=total_used, remaining=remaining)
            base_txt = "с НДС" if c.vat_included else "без НДС"
            if total_used > limit + self.tol:
                self.add(3, "red", "limit_exceeded", "Превышена сумма договора",
                         f"Сумма договора ({self.term_src('amount')}): {fmt(limit)} {cur} {base_txt}. Ранее выставлено по договору: "
                         f"{fmt(used_before)} ({len(used_rows)} ЭСФ), текущая ЭСФ: {fmt(this_amt)}. Итого {fmt(total_used)}, "
                         f"превышение {fmt(-remaining)}.", doc=self.cdoc(), clause=self.term_src("amount"),
                         risk="Превышение не подтверждено договором; требуется доп. соглашение об увеличении суммы.",
                         action="Получить доп. соглашение об увеличении суммы договора или уточнить отнесение ЭСФ.")
            else:
                pct = total_used / limit * 100 if limit else 0
                if abs(remaining) <= self.tol:
                    self.add(3, "info", "limit_used_fully", "Сумма договора выбрана полностью",
                             f"Выставлено {fmt(total_used)} из {fmt(limit)}: договор исполнен на всю сумму. Следующие ЭСФ по этому "
                             "договору потребуют доп. соглашения об увеличении суммы.", doc=self.cdoc(), clause=self.term_src("amount"))
                elif pct >= 90:
                    self.add(3, "yellow", "limit_near", "Сумма договора почти исчерпана",
                             f"Использовано {fmt(total_used)} из {fmt(limit)} ({pct:.0f}%), остаток {fmt(remaining)}.",
                             doc=self.cdoc(), clause=self.term_src("amount"), action="Запланировать доп. соглашение.")
                else:
                    self.ok(3, f"Лимит договора соблюдён: использовано {fmt(total_used)} из {fmt(limit)}, остаток {fmt(remaining)}")
        self.context["limit"] = lim_info
        self._check_spec_prices()
        self._check_rent()

    def _check_rent(self):
        """Периодическая плата (аренда, абонентская плата): сумма ЭСФ против платы в месяц, повтор месяца, пропущенные месяцы."""
        c, inv = self.contract, self.inv
        if not inv.date or inv.kind != "standard" or not value(self.terms, "monthly_amount"):
            return
        if (value(self.terms, "currency") or "UZS") != inv.currency:
            return
        y, m = inv.date.year, inv.date.month
        exp = rent.expected_for_month(c, y, m)
        period = rent.month_title(y, m)
        base, note = rent.invoice_rent_base(c, inv)
        vat_txt = "с НДС" if c.vat_included else "без НДС"
        self.context["rent"] = {"period": period, "base": base, "expected": exp, "note": note}
        if exp is None:
            self.add(3, "info", "rent_out_of_term", "ЭСФ за месяц вне срока договора",
                     f"ЭСФ от {inv.date:%d.%m.%Y} относится к месяцу «{period}», в котором договор не действовал.",
                     doc=self.cdoc(), action="Проверить период в ЭСФ и срок действия договора.")
            return
        monthly, src = exp["monthly"], exp["source"]
        tail = f" ({note})" if note else ""
        if any(abs(base - o) <= self.tol for o in [round(monthly, 2)] + exp["options"]):
            if exp["partial"] and abs(base - monthly) > self.tol:
                self.ok(3, f"Плата за неполный месяц «{period}» ({exp['days']} из {exp['days_in_month']} дн.): {fmt(base)} {vat_txt} — "
                           f"пропорционально {fmt(monthly)} в месяц ({src}){tail}")
            else:
                self.ok(3, f"Сумма ЭСФ за «{period}» {fmt(base)} {vat_txt} соответствует плате в месяц ({src}){tail}")
        else:
            k = round(base / monthly) if monthly else 0
            if k >= 2 and abs(base - k * monthly) <= self.tol * k:
                self.add(3, "info", "rent_several_months", f"ЭСФ на плату за {k} мес.",
                         f"Сумма {fmt(base)} {vat_txt} = {k} × {fmt(monthly)} ({src}){tail}.", doc=self.cdoc(), clause=src,
                         action="Проверить, за какие месяцы выставлена ЭСФ, и отсутствие отдельных ЭСФ за эти месяцы.")
            else:
                diff = money(base - monthly)
                part = (f" Договор действовал {exp['days']} из {exp['days_in_month']} дн. месяца, пропорциональная сумма — "
                        + " или ".join(fmt(o) for o in exp["options"]) + ".") if exp["partial"] else ""
                self.add(3, "orange", "rent_amount_mismatch", "Сумма ЭСФ не совпадает с платой в месяц по договору",
                         f"ЭСФ за «{period}»: {fmt(base)} {vat_txt}; по договору ({src}) — {fmt(monthly)} в месяц; "
                         f"разница {'+' if diff > 0 else ''}{fmt(diff)} ({diff / monthly * 100:+.1f}%).{part}{tail}",
                         doc=self.cdoc(), clause=src,
                         risk="Расходы и НДС к зачёту не подтверждены условиями договора на разницу.",
                         action="Проверить, есть ли доп. соглашение об изменении платы (изменение письмом или уведомлением "
                                "действует, только если это предусмотрено договором — проверить пункт договора); загрузить ДС "
                                "в систему или запросить у арендодателя исправленную ЭСФ.")
        # тот же месяц уже выставлен
        first, last = rent.month_bounds(y, m)
        others = rent.contract_invoices(self.db, c, inv.direction, exclude_id=inv.id)
        same = [x for x in others if first <= x.date <= last]
        if same:
            together = money(base + sum(rent.invoice_rent_base(c, x)[0] for x in same))
            lst = "; ".join(f"{inv_label(x)} на {fmt(x.total_amount)}" for x in same[:5])
            if any(abs(together - o) <= self.tol for o in exp["options"]):
                self.add(3, "info", "rent_month_split", f"Плата за «{period}» выставлена несколькими ЭСФ",
                         f"Вместе с {lst} — {fmt(together)}, что соответствует плате за месяц.", doc=self.cdoc())
            else:
                self.add(3, "yellow", "rent_month_repeat", f"За «{period}» по договору уже есть ЭСФ",
                         f"По договору за этот месяц также выставлено: {lst}. Вместе {fmt(together)} {vat_txt} при плате "
                         f"{fmt(monthly)} в месяц.", doc=self.cdoc(), risk="Возможно двойное начисление платы за один месяц.",
                         action="Проверить период каждой ЭСФ; при повторе — отказать или запросить корректировку.")
        # пропущенные месяцы с начала договора (не ранее 12 месяцев до ЭСФ)
        start = c.valid_from or c.date
        if start:
            fy, fm = rent.add_month(y, m, -12)
            frm = max(start, date(fy, fm, 1))
            prev_last = first.replace(day=1)
            billed = {(x.date.year, x.date.month) for x in others}
            missing = [(yy, mm) for yy, mm in rent.months_between(frm, prev_last)[:-1]
                       if (yy, mm) not in billed and rent.expected_for_month(c, yy, mm)]
            if missing:
                self.add(3, "info", "rent_months_missing", "Нет ЭСФ за предыдущие месяцы договора",
                         "Не найдены ЭСФ за: " + ", ".join(rent.month_title(yy, mm) for yy, mm in missing) + ".",
                         doc=self.cdoc(), action="Проверить, выставлены ли ЭСФ за эти месяцы (возможно, не загружены в систему).")

    def _check_duplicates(self):
        inv = self.inv
        base = select(Invoice).where(Invoice.organization_id == self.ctx.org_id, Invoice.id != inv.id,
                                     Invoice.archived_at.is_(None), Invoice.direction == inv.direction)
        if inv.external_id:
            d = self.db.scalar(base.where(Invoice.external_id == inv.external_id).limit(1))
            if d:
                self.add(3, "red", "duplicate_id", "Дубль: ЭСФ с тем же идентификатором уже загружена",
                         f"ID {inv.external_id} совпадает с {inv_label(d)} (запись #{d.id}).", doc=("invoice", d.id, inv_label(d)),
                         risk="Двойное отражение расходов и НДС.", action="Архивировать дубль.")
                return
        same = [d for d in self.db.scalars(base.where(Invoice.seller_inn == inv.seller_inn))
                if norm_docnum(d.number) == norm_docnum(inv.number)]
        exact = [d for d in same if d.date == inv.date]
        if exact:
            d = exact[0]
            self.add(3, "red", "duplicate", "Дубль ЭСФ",
                     f"ЭСФ с тем же номером {inv.number}, датой и ИНН поставщика уже есть в базе: {inv_label(d)} (запись #{d.id}).",
                     doc=("invoice", d.id, inv_label(d)), risk="Двойное отражение расходов и НДС.",
                     action="Проверить и архивировать дубль, если это тот же документ.")
            return
        if same:
            d = same[0]
            self.add(3, "orange", "duplicate_number", "Номер ЭСФ уже встречался у этого поставщика",
                     f"{inv_label(d)} имеет тот же номер, но другую дату.", doc=("invoice", d.id, inv_label(d)),
                     action="Проверить, не является ли документ повторным выставлением.")
        if inv.date and inv.total_amount:
            near = [d for d in self.db.scalars(base.where(Invoice.seller_inn == inv.seller_inn,
                                                         Invoice.date >= inv.date - timedelta(days=31),
                                                         Invoice.date <= inv.date + timedelta(days=31)))
                    if abs((d.total_amount or 0) - inv.total_amount) <= self.tol and d not in same]

            # ежемесячная плата (аренда, подписка, обслуживание): ЭСФ за разные периоды — не дубль
            regular = [d for d in near if d.date and not rent.same_period_charge(inv, d)]
            if regular:
                self.ok(3, "Та же сумма у этого поставщика за другой период — регулярное начисление, не дубль")
            near = [d for d in near if d not in regular]
            for d in near[:3]:
                self.add(3, "yellow", "possible_duplicate", "Возможный дубль операции",
                         f"{inv_label(d)} от того же поставщика на ту же сумму {fmt(d.total_amount)} в пределах 31 дня.",
                         doc=("invoice", d.id, inv_label(d)),
                         action="Убедиться, что это разные операции (разные периоды/акты).")
        if not same:
            self.ok(3, "Дублей по номеру/дате/ИНН не найдено")

    def _check_spec_prices(self):
        if not self.specs:
            prices = ((self.contract.extracted or {}).get("prices") or {}) if self.contract else {}
            if prices.get("items"):
                names = "; ".join(f"{i['name'][:50]} — {fmt(i['price'])}" for i in prices["items"][:5] if i.get("price"))
                self.add(3, "info", "contract_prices_not_confirmed", "Цены из договора не оформлены спецификацией",
                         f"В файле договора найдена таблица цен ({len(prices['items'])} поз.): {names or 'без цены за единицу'}. "
                         "Цены ЭСФ с ней не сравнивались: спецификация в системе не создана.", doc=self.cdoc(),
                         action="Открыть договор → «Спецификации» → проверить найденные цены и создать спецификацию.")
            return
        if self.no_lines:
            return
        inv = self.inv
        linked = set(self.db.scalars(select(InvoiceSpecificationLink.specification_id).where(InvoiceSpecificationLink.invoice_id == inv.id)))
        specs = [s for s in self.specs if s.id in linked] or self.specs
        spec_items = [(s, i) for s in specs for i in s.items]
        problems, not_found = [], []
        for it in inv.items:
            best, score = None, 0
            for s, si in spec_items:
                sc = fuzz.token_set_ratio(it.name.lower(), si.name.lower())
                if sc > score:
                    best, score = (s, si), sc
            if not best or score < 75:
                not_found.append(it.name)
                continue
            s, si = best
            if si.price and it.price:
                # цена в ЭСФ — без НДС; в спецификации может быть указана с НДС
                with_vat = round(it.price * (1 + (it.vat_rate or 0) / 100), 2)
                cands = {True: [with_vat], False: [it.price]}.get(s.prices_include_vat, [it.price, with_vat])
                if not any(abs(si.price - x) <= max(self.tol, si.price * 0.005) for x in cands):
                    spec_vat = {True: " с НДС", False: " без НДС"}.get(s.prices_include_vat, "")
                    problems.append(f"«{it.name[:60]}»: цена в ЭСФ {fmt(it.price)} без НДС"
                                    + (f" ({fmt(with_vat)} с НДС {it.vat_rate:g}%)" if it.vat_rate else "")
                                    + f", в спецификации № {s.number} — {fmt(si.price)}{spec_vat}")
            if si.quantity is not None and it.quantity is not None:
                # накопленное количество по всем ЭСФ договора с тем же наименованием
                prev_qty = 0.0
                for other in self.db.scalars(select(Invoice).where(Invoice.contract_id == self.contract.id, Invoice.id != inv.id,
                                                                    Invoice.archived_at.is_(None),
                                                                    Invoice.esf_status.notin_(["rejected", "cancelled"]))):
                    for oi in other.items:
                        if fuzz.token_set_ratio(oi.name.lower(), si.name.lower()) >= 90:
                            prev_qty += oi.quantity or 0
                if prev_qty + it.quantity > si.quantity + 1e-6:
                    problems.append(f"«{it.name[:60]}»: количество по ЭСФ с учётом ранее выставленных {prev_qty + it.quantity:g} "
                                    f"превышает спецификацию № {s.number} ({si.quantity:g})")
        if problems:
            self.add(3, "orange", "spec_mismatch", "Расхождение со спецификацией", "; ".join(problems) + ".",
                     doc=("specification", specs[0].id, f"Спецификация № {specs[0].number}"),
                     action="Получить доп. соглашение/новую спецификацию или исправленную ЭСФ.")
        if not_found:
            self.add(3, "yellow", "spec_item_not_found", "Позиции ЭСФ не найдены в спецификациях",
                     "; ".join(n[:80] for n in not_found[:10]) + ".",
                     doc=("specification", specs[0].id, f"Спецификация № {specs[0].number}"),
                     action="Проверить, предусмотрена ли поставка этих позиций.")
        if not problems and not not_found:
            self.ok(3, "Цены и количество соответствуют спецификации")

    # ---------------------------------------------------------------- 4. Первичка
    def stage4(self):
        inv, c = self.inv, self.contract
        docs = linking.linked_primary_docs(self.ctx, inv)
        auto_why = None
        if not docs:
            docs, auto_why = linking.auto_link_primary(self.ctx, inv, c, self.tol)
        self.primary_docs = docs
        self.context["primary_documents"] = [{"id": d.id, "label": doc_label(d), "total": d.total_amount, "signed": d.signed}
                                             for d in docs]
        # Какие документы требуются
        st = c.subject_type if c else None
        required = set(c.required_documents or []) - {"specification", "invoice", "other"} if c else set()
        if not required:
            required = {"services": {"act_services"}, "works": {"act_works"}, "goods": {"waybill"}}.get(st, set())
            if not required:
                if self.no_lines:
                    # ЭСФ из реестра без строк: характер операции (товары/услуги) не известен — подходит любой первичный документ
                    required = {"primary_any"}
                else:
                    # без договора характер операции определяется по единицам и наименованиям строк ЭСФ;
                    # если признаков нет — подходит любой первичный документ
                    words = " ".join(f"{i.unit or ''} {i.name}".lower() for i in inv.items)
                    if any(w in words for w in ("услуг", "консульт", "xizmat", "работ")):
                        required = {"act_services"}
                    elif any(f" {w}" in f" {(i.unit or '').lower()}" for i in inv.items for w in ("шт", "dona", "кг", "kg", "литр", "litr", "метр", "tonna", "тонн", "упак")):
                        required = {"waybill"}
                    else:
                        required = {"primary_any"}
        have = {d.doc_type for d in docs}
        for r in sorted(required):
            ok = r in have or (r in ACT_TYPES and have & ACT_TYPES) or (r == "primary_any" and bool(have))
            if not ok:
                cands = linking.candidate_primary_docs(self.ctx, inv, c)
                hint = (" Найдены документы контрагента за период с другими суммами: " +
                        "; ".join(f"{doc_label(d)} на {fmt(d.total_amount)}" for d in cands[:5]) + ".") if cands else ""
                self.add(4, "orange", f"missing_{r}", f"{DOC_TITLES[r].capitalize()} не найден(а) в базе",
                         f"Документ «{DOC_TITLES[r]}», предусмотренный " + ("договором" if c and c.required_documents else "характером операции")
                         + ", не найден в базе и не связан с ЭСФ. Это не означает, что документ не оформлялся." + hint,
                         doc=self.cdoc() if c else None,
                         clause=(f"п. {self.clause_no('acceptance_terms')}" if self.clause_no("acceptance_terms") else None) if c else None,
                         risk="Без первичного документа операция не может быть отражена в учёте; риск непризнания расходов.",
                         action=f"Загрузить {DOC_TITLES[r]} и связать с ЭСФ, либо запросить у поставщика.",
                         norms=("LAW_ACCOUNTING_PRIMARY", "NK_EXPENSE_RECOGNITION"))
        if not docs:
            return
        if auto_why:
            self.add(4, "info", "auto_linked", "Первичные документы связаны автоматически",
                     f"{', '.join(doc_label(d) for d in docs)} — {auto_why}. Связь можно изменить в карточке ЭСФ.")
        total = money(sum(d.total_amount or 0 for d in docs))
        basis = linking.primary_amount_basis(docs, inv, self.tol)
        if basis == "без НДС":
            self.ok(4, f"Сумма первичных документов без НДС совпадает с ЭСФ ({fmt(inv.amount_without_vat)}); НДС в документах не выделен")
        elif basis is None:
            self.add(4, "red", "primary_amount_mismatch", "Сумма первичных документов не совпадает с ЭСФ",
                     f"Сумма связанных документов {fmt(total)} ({', '.join(doc_label(d) for d in docs)}) ≠ сумме ЭСФ {fmt(inv.total_amount)}; "
                     f"разница {fmt(abs(total - (inv.total_amount or 0)))}.",
                     doc=("primary_document", docs[0].id, doc_label(docs[0])),
                     risk="Расходы и НДС могут быть отражены в неверной сумме.",
                     action="Сверить документы; запросить исправленный акт или ЭСФ.")
        else:
            self.ok(4, f"Сумма первичных документов совпадает с ЭСФ ({fmt(total)})")
        for d in docs:
            dl = ("primary_document", d.id, doc_label(d))
            if d.counterparty_id and inv.counterparty_id and d.counterparty_id != inv.counterparty_id:
                self.add(4, "red", "primary_other_cp", "Первичный документ оформлен другим контрагентом",
                         f"{doc_label(d)} относится к другому контрагенту.", doc=dl, action="Проверить связь документов.")
            if c and d.contract_id and d.contract_id != c.id:
                self.add(4, "orange", "primary_other_contract", "Первичный документ относится к другому договору",
                         f"{doc_label(d)} связан с другим договором.", doc=dl, action="Проверить отнесение документа.")
            if not d.signed:
                self.add(4, "orange", "primary_unsigned", "Первичный документ не подписан",
                         f"{doc_label(d)} отмечен как неподписанный.", doc=dl,
                         risk="Неподписанный документ не подтверждает факт оказания услуг/поставки.",
                         action="Получить подписанный экземпляр.", norms=("LAW_ACCOUNTING_PRIMARY", "LAW_EDO"))
            if d.date and inv.date:
                if (d.date.year, d.date.month) != (inv.date.year, inv.date.month):
                    self.add(4, "yellow", "primary_other_period", "Документы оформлены в разных месяцах",
                             f"{doc_label(d)} и {inv_label(inv)} относятся к разным отчётным периодам.", doc=dl,
                             risk="Риск отражения расходов и НДС не в том периоде.",
                             action="Проверить период оказания услуг/поставки и дату ЭСФ.")
                elif inv.date < d.date:
                    self.add(4, "yellow", "invoice_before_act", "ЭСФ выставлена раньше первичного документа",
                             f"{inv_label(inv)} датирована раньше, чем {doc_label(d)}.", doc=dl,
                             action="Проверить, не является ли ЭСФ авансовой/ошибочной.")
        self._compare_items(docs)

    def _compare_items(self, docs):
        doc_items = [(d, i) for d in docs for i in d.items]
        if not doc_items or not self.inv.items or self.no_lines:
            return
        problems = []
        for it in self.inv.items:
            best, score = None, 0
            for d, di in doc_items:
                sc = fuzz.token_set_ratio(it.name.lower(), di.name.lower())
                if sc > score:
                    best, score = (d, di), sc
            if not best or score < 70:
                problems.append(f"позиция ЭСФ «{it.name[:60]}» не найдена в первичных документах")
                continue
            d, di = best
            if it.quantity is not None and di.quantity is not None and abs(it.quantity - di.quantity) > 1e-6:
                problems.append(f"«{it.name[:60]}»: количество в ЭСФ {it.quantity:g}, в {doc_label(d)} — {di.quantity:g}")
            if it.price and di.price and abs(it.price - di.price) > self.tol:
                problems.append(f"«{it.name[:60]}»: цена в ЭСФ {fmt(it.price)}, в {doc_label(d)} — {fmt(di.price)}")
        if problems:
            self.add(4, "orange", "primary_items_mismatch", "Расхождения наименований/количества с первичными документами",
                     "; ".join(problems[:10]) + ".", doc=("primary_document", docs[0].id, doc_label(docs[0])),
                     action="Сверить ЭСФ с актом/накладной; запросить исправление.")
        else:
            self.ok(4, "Наименования, количество и цены совпадают с первичными документами")

    # ---------------------------------------------------------------- 5. Оплата
    def stage5(self):
        inv = self.inv
        if not inv.counterparty_id:
            return
        allocs = list(self.db.scalars(select(PaymentAllocation).join(Payment, Payment.id == PaymentAllocation.payment_id)
                                      .where(PaymentAllocation.invoice_id == inv.id, Payment.archived_at.is_(None))))
        paid_conf = money(sum(a.amount for a in allocs if a.confirmed))
        paid_prop = money(sum(a.amount for a in allocs if not a.confirmed))
        paid = money(paid_conf + paid_prop)
        remaining = money((inv.total_amount or 0) - paid)
        pays = {p.id: p for p in self.db.scalars(select(Payment).where(Payment.id.in_([a.payment_id for a in allocs] or [0])))}
        self.context["payment"] = {"paid_confirmed": paid_conf, "paid_proposed": paid_prop, "remaining": remaining,
                                   "allocations": [{"payment_id": a.payment_id, "amount": a.amount, "confirmed": a.confirmed,
                                                    "payment": f"№ {pays[a.payment_id].number or '-'} от {pays[a.payment_id].date:%d.%m.%Y}"}
                                                   for a in allocs if a.payment_id in pays]}
        pdir = PAYMENT_DIR.get(inv.direction, "outgoing")
        unalloc = []
        for p in self.db.scalars(select(Payment).where(Payment.organization_id == self.ctx.org_id, Payment.counterparty_id == inv.counterparty_id,
                                                       Payment.direction == pdir, Payment.archived_at.is_(None))):
            used = money(self.db.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount), 0)).where(PaymentAllocation.payment_id == p.id)))
            if p.amount - used > self.tol:
                unalloc.append((p, money(p.amount - used)))
        if paid > (inv.total_amount or 0) + self.tol:
            self.add(5, "yellow", "overpaid", "Переплата по ЭСФ",
                     f"Разнесено платежей {fmt(paid)} при сумме ЭСФ {fmt(inv.total_amount)}; переплата {fmt(-remaining)}.",
                     action="Проверить разнесение; переплату зачесть или вернуть.")
        elif paid > 0 and remaining > self.tol:
            self.add(5, "info", "partially_paid", "Частичная оплата",
                     f"Оплачено {fmt(paid)} из {fmt(inv.total_amount)}, остаток задолженности {fmt(remaining)}.")
        elif paid > 0:
            self.ok(5, f"ЭСФ оплачена полностью ({fmt(paid)})")
        if paid_prop > 0:
            self.add(5, "info", "allocation_unconfirmed", "Разнесение платежей не подтверждено",
                     f"Сумма {fmt(paid_prop)} разнесена автоматически и требует подтверждения бухгалтером.",
                     action="Подтвердить разнесение в разделе «Платежи».")
        for p, left in unalloc:
            if p.date <= (inv.date or self.today):
                self.add(5, "info", "advance_available", "Есть нераспределённый платёж (аванс)",
                         f"Платёж № {p.number or '-'} от {p.date:%d.%m.%Y} на {fmt(p.amount)}: не распределено {fmt(left)}. "
                         "Возможно, это аванс по данной операции.", doc=("payment", p.id, f"Платёж № {p.number or p.id}"),
                         action="Разнести платёж на ЭСФ (кнопка «Подобрать оплату»).")
        if paid == 0 and not unalloc:
            self.add(5, "info", "no_payment", "Оплата не найдена в базе",
                     "Платежи по ЭСФ в базе не найдены (банковская выписка могла быть не загружена).")
        # Срок оплаты
        rent_due = rent.due_date(self.contract, inv.date.year, inv.date.month) \
            if self.contract and inv.date and value(self.terms, "monthly_amount") else None
        if rent_due and remaining > self.tol:
            when = "текущего" if self.contract.payment_day_month == "current" else "следующего"
            self.context["payment"]["due_date"] = rent_due.isoformat()
            if self.today > rent_due:
                ev = ((self.contract.extracted or {}).get("evidence") or {}).get("payment_day") or {}
                src = contract_label(self.contract) + (f", п. {ev['clause']}" if ev.get("clause") else "")
                self._overdue(f"Плата за «{rent.month_title(inv.date.year, inv.date.month)}» вносится не позднее "
                              f"{self.contract.payment_day} числа {when} месяца ({src}) — до {rent_due:%d.%m.%Y}; "
                              f"неоплаченный остаток {fmt(remaining)}.", src)
        elif self.contract and remaining > self.tol and (self.contract.prepayment_percent or 0) >= 100:
            c = self.contract
            ev = ((c.extracted or {}).get("evidence") or {})
            ev = ev.get("prepayment_days") or ev.get("prepayment_percent") or {}
            src = contract_label(c) + (f", п. {ev['clause']}" if ev.get("clause") else "")
            if c.prepayment_days is not None and c.date:
                due = c.date + timedelta(days=int(c.prepayment_days))
                self.context["payment"]["due_date"] = due.isoformat()
                if self.today > due:
                    self._overdue(f"Договором предусмотрена предоплата 100% в течение {c.prepayment_days} дн. с даты договора "
                                  f"({src}) — до {due:%d.%m.%Y}; неоплаченный остаток {fmt(remaining)}.", src)
            else:
                self.add(5, "info", "prepayment_term_unknown", "Предоплата 100%: срок не распознан",
                         f"Договором предусмотрена предоплата 100% ({src}), срок предоплаты в карточке договора не указан.",
                         doc=self.cdoc(), action="Указать срок предоплаты в карточке договора.")
        elif self.contract and remaining > self.tol:
            days = value(self.terms, "payment_days")
            if days is not None:
                base_date = max([d.date for d in self.primary_docs if d.date] + ([inv.date] if inv.date else []), default=None)
                if base_date:
                    due = base_date + timedelta(days=int(days) + (int(days) // 5) * 2)  # банковские дни ≈ с выходными
                    self.context["payment"]["due_date"] = due.isoformat()
                    if self.today > due:
                        self._overdue(f"Срок оплаты по договору — {days} дн. ({self.term_src('payment_days')}); ориентировочная "
                                      f"дата оплаты {due:%d.%m.%Y}; неоплаченный остаток {fmt(remaining)}.", self.term_src("payment_days"))

    def _overdue(self, text: str, clause):
        """Просрочка оплаты. Если в организации нет ни одного платежа (выписка банка не загружена), это не вывод, а напоминание."""
        no_bank = not self.db.scalar(select(func.count(Payment.id)).where(Payment.organization_id == self.ctx.org_id,
                                                                          Payment.archived_at.is_(None)))
        if no_bank:
            self.add(5, "info", "payment_overdue", "Срок оплаты прошёл — оплата не проверена",
                     text + " Банковская выписка в базу не загружена, поэтому оплата не проверялась.",
                     doc=self.cdoc(), clause=clause, action="Загрузить банковскую выписку и повторить проверку.")
            return
        self.add(5, "yellow", "payment_overdue", "Просрочена оплата", text, doc=self.cdoc(), clause=clause,
                 risk="Риск неустойки за просрочку оплаты.", action="Запланировать оплату.", norms=("LAW_CONTRACT_BASE",))

    # ---------------------------------------------------------------- 7. Налоги
    def stage7_tax(self):
        inv, org = self.inv, self.ctx.org
        cp = inv.counterparty
        tax = {"vat_credit": 0.0, "vat_credit_allowed": False, "notes": []}
        self.context["tax"] = tax
        if inv.direction != "in":
            return
        if cp is not None and not cp.is_resident:
            self._nonresident(cp, tax)
            return
        regime_ok = org.vat_payer and org.tax_regime == "general"
        if not regime_ok:
            self.add(7, "info", "org_no_vat_credit", "Организация не применяет зачёт входящего НДС",
                     f"Режим налогообложения организации — «{org.tax_regime}»; НДС по ЭСФ включается в стоимость приобретения.",
                     norms=("NK_266",))
        vat = inv.vat_amount or 0
        rates = {it.vat_rate for it in inv.items if it.vat_rate}
        simp = self.book.rate("vat_simplified", inv.date)
        blockers = []
        if inv.esf_status in ("rejected", "cancelled"):
            self.add(7, "red", "esf_rejected", "ЭСФ отклонена/отозвана",
                     "Документ отклонён или отозван в системе ЭСФ — не может быть основанием для учёта и зачёта НДС.",
                     action="Не отражать; если отражён — сторнировать.", norms=("NK_ESF",))
            blockers.append("ЭСФ отклонена")
        elif inv.esf_status == "unsigned":
            # входящая ЭСФ «ожидает подписи» — решение за бухгалтером (подписать или отклонить), это не нарушение
            self.add(7, "orange", "esf_unsigned", "ЭСФ ожидает подписи покупателя — НДС пока не к зачёту",
                     "Входящая ЭСФ не подписана (не подтверждена) в системе электронных счетов-фактур. "
                     "Пока ЭСФ не подписана, НДС по ней к зачёту не принимается.",
                     risk="Зачёт НДС по неподписанной ЭСФ — риск доначисления НДС.",
                     action="Сверить ЭСФ с договором и первичными документами по этому заключению и подписать "
                            "или отклонить в Didox/my.soliq.uz. Система сама ЭСФ не подписывает и не отклоняет.",
                     norms=("NK_266", "NK_ESF"))
            blockers.append("ЭСФ не подписана")
        elif inv.esf_status == "unknown":
            self.add(7, "yellow", "esf_status_unknown", "Статус подписания ЭСФ не известен",
                     "Статус ЭСФ в системе не подтверждён (документ загружен не из Didox/soliq).",
                     action="Проверить статус ЭСФ в Didox/my.soliq.uz.", norms=("NK_ESF",))
        if simp and any(abs(r - simp.value) < 0.01 for r in rates):
            self.add(7, "orange", "vat_simplified", f"НДС {simp.value:g}% — упрощённый НДС у поставщика",
                     f"В ЭСФ применена ставка {simp.value:g}%, соответствующая упрощённому НДС. По данным законодательной базы "
                     "такой НДС к зачёту у покупателя не принимается; норма требует подтверждения.",
                     risk="Необоснованный зачёт НДС.", action="Не принимать НДС к зачёту до подтверждения порядка главным бухгалтером.",
                     norms=("UP100_SIMPLIFIED_VAT", "NK_267"))
            blockers.append("упрощённый НДС у поставщика")
        if cp is not None and cp.vat_payer is False and vat > 0:
            self.add(7, "orange", "supplier_not_vat_payer", "НДС выставлен поставщиком, не являющимся плательщиком НДС",
                     f"В карточке «{cp.name}» указано, что контрагент не является плательщиком НДС, а в ЭСФ выделен НДС {fmt(vat)}.",
                     doc=("counterparty", cp.id, cp.name), action="Проверить статус плательщика НДС на my.soliq.uz.",
                     norms=("NK_266",))
            blockers.append("поставщик не плательщик НДС")
        if vat == 0:
            tax["notes"].append("ЭСФ без НДС — НДС к зачёту отсутствует")
        tax_primary_risk = "Налог: риск непризнания расходов при налогообложении прибыли и отказа в зачёте НДС."
        if not self.primary_docs and self.extend_finding({"missing_act_services", "missing_act_works", "missing_waybill",
                                                          "missing_acceptance_act"}, tax_primary_risk,
                                                         ("NK_EXPENSE_RECOGNITION", "LAW_ACCOUNTING_PRIMARY")):
            blockers.append("нет первичного документа в базе")
        elif not self.primary_docs:
            self.add(7, "orange", "tax_no_primary", "Расходы документально не подтверждены в базе",
                     "Первичный документ (акт/накладная) по операции не найден в базе.",
                     risk="Риск непризнания расходов при налогообложении прибыли и отказа в зачёте НДС.",
                     action="Загрузить первичный документ.", norms=("NK_EXPENSE_RECOGNITION", "LAW_ACCOUNTING_PRIMARY"))
            blockers.append("нет первичного документа в базе")
        if not self.contract and self.extend_finding({"contract_not_found", "contract_ambiguous"},
                                                     "Налог: риск оспаривания обоснованности расходов.", ("NK_EXPENSE_RECOGNITION",)):
            pass
        elif not self.contract:
            self.add(7, "yellow", "tax_no_contract", "Обоснованность расходов не подтверждена договором",
                     "Договор по операции не найден в базе.", risk="Риск оспаривания обоснованности расходов.",
                     action="Загрузить договор.", norms=("NK_EXPENSE_RECOGNITION",))
        if regime_ok and vat > 0 and not blockers:
            tax["vat_credit"] = money(vat)
            tax["vat_credit_allowed"] = True
            self.ok(7, f"НДС {fmt(vat)} может быть принят к зачёту при использовании в облагаемой деятельности")
        tax["blockers"] = blockers

    def _nonresident(self, cp, tax):
        inv = self.inv
        std = self.book.rate("vat_standard", inv.date)
        wht = self.book.rate("nonres_wht_services", inv.date)
        base = money(inv.amount_without_vat or inv.total_amount)
        vat_r = std.value if std else None
        wht_r = wht.value if wht else None
        tax["nonresident"] = {"base": base, "vat_rate": vat_r, "vat_reverse_charge": money(base * vat_r / 100) if vat_r else None,
                              "wht_rate": wht_r, "wht_amount": money(base * wht_r / 100) if wht_r else None}
        st = self.contract.subject_type if self.contract else None
        is_services = st in ("services", "works") or any(w in " ".join(i.name.lower() for i in inv.items) for w in ("услуг", "service", "консульт"))
        cpdoc = ("counterparty", cp.id, cp.name)
        if is_services:
            self.add(7, "orange", "nonres_vat", "НДС по услугам нерезидента (налоговый агент)",
                     f"Контрагент «{cp.name}» — нерезидент. Если местом реализации услуг признаётся Узбекистан, организация "
                     f"исчисляет НДС как налоговый агент: {fmt(base)} × {vat_r:g}% = {fmt(base * vat_r / 100)}." if vat_r else
                     "Требуется исчислить НДС за нерезидента — ставка в базе не найдена.", doc=cpdoc,
                     risk="Неисчисление НДС налоговым агентом — доначисление и пени.",
                     action="Определить место реализации услуг; при реализации в РУз — исчислить и уплатить НДС, отразить в декларации.",
                     norms=("NK_241", "NK_VAT_NONRES"))
        self.add(7, "orange", "nonres_wht", "Налог у источника выплаты нерезиденту",
                 (f"При выплате дохода нерезиденту организация как налоговый агент удерживает налог: {fmt(base)} × {wht_r:g}% = "
                  f"{fmt(base * wht_r / 100)} (если СИДН не предусматривает иное и резидентство подтверждено)." if wht_r else
                  "Ставка налога у источника в базе не найдена — требуется дополнительная проверка.")
                 + (" Если контрагент — физлицо-нерезидент, применяется НДФЛ." if cp.inn and len(cp.inn) == 14 else ""),
                 doc=cpdoc, risk="Неудержание налога — ответственность налогового агента.",
                 action="Проверить наличие сертификата резидентства и СИДН; удержать налог при выплате; сдать расчёт.",
                 norms=("NK_351", "NK_NONRES_RATE", "NK_382"))
        cur = value(self.terms, "currency") if self.terms else inv.currency
        if cur and cur != "UZS":
            self.add(7, "info", "nonres_currency", "Валютная операция",
                     f"Договор в {cur}: расходы и НДС за нерезидента исчисляются в сумах по курсу ЦБ на дату признания; "
                     "возникают курсовые разницы.", doc=self.cdoc(), norms=("LAW_CURRENCY",))
        # Оплата в полной сумме без удержания
        paid = self.context.get("payment", {}).get("paid_confirmed", 0) + self.context.get("payment", {}).get("paid_proposed", 0)
        if wht_r and paid >= (inv.total_amount or 0) - self.tol and paid > 0:
            self.add(7, "orange", "nonres_paid_gross", "Выплата нерезиденту в полной сумме",
                     f"Разнесено платежей {fmt(paid)} — равно сумме инвойса; удержание налога у источника в платежах не просматривается.",
                     doc=cpdoc, action="Проверить, удержан и перечислен ли налог у источника.", norms=("NK_351",))

    # ---------------------------------------------------------------- AI
    def stage_ai(self):
        from app.services.ai import AiService, AiUnavailable

        svc = AiService(self.db, self.ctx.org_id)
        if not svc.available:
            self.add(2, "info", "ai_unavailable", "AI-анализ не выполнен",
                     "AI не подключён — проверка выполнена по правилам. Подключить: «Настройки → API-ключи».")
            return
        c = self.contract
        payload = {
            "invoice": {"label": inv_label(self.inv), "items": [{"name": i.name, "qty": i.quantity, "unit": i.unit} for i in self.inv.items]},
            "contract": None if not c else {
                "label": contract_label(c),
                "effective_subject": value(self.terms, "subject"),
                "clauses": [{"number": cl.number, "text": cl.text[:1500]} for cl in c.clauses if cl.category in ("subject", "acceptance", "price", "delivery")],
                "supplements": [{"label": s["label"], "fields": s["fields"]} for s in self.terms["applied_supplements"]],
                "specifications": [{"label": f"Спецификация № {s.number}", "items": [i.name for i in s.items]} for s in self.specs]},
            "primary_documents": [{"label": doc_label(d), "description": d.description, "text": (d.text or "")[:3000],
                                   "items": [i.name for i in d.items]} for d in self.primary_docs],
        }
        try:
            res = svc.analyze_operation(payload)
        except AiUnavailable as e:
            self.add(2, "info", "ai_error", "AI-анализ не выполнен", str(e))
            return
        self.ai_used = True
        refs = "; ".join(f"{r['document']}, п. {r['clause']}: «{r['quote'][:200]}»" for r in res.get("subject_refs", []))
        verdict = res.get("subject_verdict")
        sev = {"match": None, "partial": "yellow", "mismatch": "orange", "unclear": "yellow"}.get(verdict)
        if sev and refs:
            self.add(2, sev, "ai_subject", "AI: соответствие предмету договора — " +
                     {"partial": "частичное", "mismatch": "не соответствует", "unclear": "не определено"}[verdict],
                     res.get("subject_explanation", "") + (f" Основание: {refs}." if refs else ""), doc=self.cdoc(),
                     action="Проверить вывод AI и подтвердить или отклонить замечание.", source="ai")
        elif verdict == "match" and refs:
            self.ok(2, "AI: предмет ЭСФ соответствует договору (" + refs[:300] + ")")
        for x in res.get("contradictions", []):
            self.add(2, x["severity"], "ai_contradiction", "AI: " + x["title"],
                     f"{x['description']} {x['document_a']}: «{x['quote_a'][:200]}» ↔ {x['document_b']}: «{x['quote_b'][:200]}».",
                     action=x.get("action"), source="ai")
        if res.get("summary"):
            self.context["ai_summary"] = res["summary"]

    # ---------------------------------------------------------------- 6. Заключение
    def stage6_conclusion(self) -> VerificationRun:
        inv = self.inv
        worst = "green"
        for f in self.findings:
            if SEV_ORDER[f["severity"]] > SEV_ORDER[worst]:
                worst = f["severity"]
        counts = {s: sum(1 for f in self.findings if f["severity"] == s) for s in ("red", "orange", "yellow", "info")}
        lines = [f"Итоговый статус: {STATUS_TITLES[worst]} — {STATUS_MEANING[worst]}.",
                 f"Документ: {inv_label(inv)}, поставщик {inv.seller_name or inv.seller_inn or '—'}, сумма {fmt(inv.total_amount)} "
                 f"(в т.ч. НДС {fmt(inv.vat_amount)})."]
        if self.contract:
            lines.append(f"Основание: {contract_label(self.contract)}"
                         + (f" с учётом {', '.join(s['label'] for s in self.terms['applied_supplements'])}" if self.terms["applied_supplements"] else "") + ".")
        lines.append(f"Замечаний: критических {counts['red']}, требующих решения {counts['orange']}, "
                     f"несущественных {counts['yellow']}, информационных {counts['info']}.")
        key = [f for f in self.findings if f["severity"] in ("red", "orange")]
        if key:
            lines.append("Основные проблемы: " + "; ".join(f["title"] for f in key[:8]) + ".")
        # Бухгалтерский учёт
        if self.primary_docs and not any(f["severity"] == "red" for f in self.findings if f["stage"] in (1, 3, 4)):
            acc = (f"Основание для отражения в учёте имеется: {', '.join(doc_label(d) for d in self.primary_docs)}. "
                   "Типовая корреспонденция: Дт счёт затрат/активов (по назначению) — Кт 6010 «Счета к оплате поставщикам» на "
                   f"стоимость без НДС {fmt(inv.amount_without_vat)}; входящий НДС {fmt(inv.vat_amount)} — Дт 4410 (НДС к зачёту) — Кт 6010 "
                   "(счета по НСБУ № 21 требуют сверки с рабочим планом счетов организации).")
        elif not self.primary_docs:
            acc = "Основание для отражения в учёте не подтверждено: первичный документ в базе не найден. До его загрузки операцию не принимать."
        else:
            acc = "Отражение в учёте возможно только после устранения критических замечаний."
        tax = self.context.get("tax", {})
        if tax.get("nonresident"):
            n = tax["nonresident"]
            taxc = (f"Операция с нерезидентом: требуется определить место реализации услуг (НДС налогового агента ≈ {fmt(n['vat_reverse_charge'])}) "
                    f"и удержать налог у источника ≈ {fmt(n['wht_amount'])}. Нормы требуют проверки по законодательной базе.")
        elif tax.get("vat_credit_allowed"):
            taxc = (f"НДС {fmt(tax['vat_credit'])} может быть принят к зачёту (при использовании приобретения в облагаемой деятельности). "
                    f"Основание: {self.book.ref('NK_266')['text']}.")
        else:
            taxc = "НДС к зачёту не принимается" + (": " + "; ".join(tax.get("blockers", [])) if tax.get("blockers") else "") + "."
            if not tax.get("blockers") and (inv.vat_amount or 0) == 0:
                taxc = "ЭСФ без НДС — зачёт не применяется."
        self.context["passed"] = {STAGE_TITLES[k]: v for k, v in self.passed.items() if v}
        run = VerificationRun(organization_id=self.ctx.org_id, invoice_id=inv.id, run_by=self.ctx.user.id,
                              overall_status=worst, conclusion="\n".join(lines), accounting_conclusion=acc,
                              tax_conclusion=taxc, context=_jsonable(self.context), ai_used=self.ai_used, run_at=utcnow())
        self.db.add(run)
        self.db.flush()
        for f in self.findings:
            self.db.add(VerificationFinding(run_id=run.id, **f))
        old = inv.verification_status
        inv.verification_status = worst
        inv.decision_status = None  # новая проверка требует нового решения
        audit.log(self.ctx, "verify", "invoice", inv.id, inv_label(inv), {"verification_status": [old, worst]},
                  details=f"Проверка #{run.id}: {STATUS_TITLES[worst]}; замечаний {len(self.findings)}")
        self.db.flush()
        return run


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, date):
        return o.isoformat()
    return o


def verify_invoice(ctx, inv: Invoice, use_ai: bool = False, today: date | None = None) -> VerificationRun:
    # сама проверка (автосвязи, анализ) не должна снова помечать ЭСФ контрагента к перепроверке
    ctx.db.info["recheck_suspended"] = True
    try:
        run = Checker(ctx, inv, use_ai=use_ai, today=today).run()
        inv.needs_recheck, inv.recheck_reason = False, None
        ctx.db.flush()
    finally:
        ctx.db.info.pop("recheck_suspended", None)
    return run
