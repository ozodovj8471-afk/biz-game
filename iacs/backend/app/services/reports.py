"""Отчёты и реестры. Каждый отчёт — {title, columns, rows}; экспорт в XLSX и PDF общий."""
import io
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.models import (Contract, Counterparty, Invoice, InvoicePrimaryLink, OsvBalance, VerificationFinding, VerificationRun,
                        VERIFICATION_STATUSES)
from app.services.normalize import money
from app.services import vat_summary
from app.services.payments import counterparty_balance
from app.services.terms import effective_terms, value

REPORTS = {
    "active_contracts": "Реестр действующих договоров",
    "expired_contracts": "Реестр договоров с истёкшим сроком",
    "invoices_without_contract": "ЭСФ без найденных договоров",
    "invoices_with_discrepancies": "ЭСФ с расхождениями",
    "contracts_over_limit": "Договоры с превышением лимита",
    "missing_primary": "Отсутствующие (не найденные в базе) первичные документы",
    "documents_to_request": "Документы для запроса у контрагентов",
    "unconfirmed_operations": "Неподтверждённые операции",
    "supplier_debt": "Задолженность поставщикам",
    "tax_results": "Результаты налогового контроля",
    "vat_by_month": "НДС по входящим ЭСФ по месяцам",
    "osv_reconciliation": "Сверка задолженности с ОСВ 1С (счёт 6010)",
}

# отчёты по ЭСФ — к ним применяется период (по дате ЭСФ); договоры, задолженность и ОСВ строятся на текущую дату
PERIOD_REPORTS = {"invoices_without_contract", "invoices_with_discrepancies", "missing_primary", "documents_to_request",
                  "unconfirmed_operations", "tax_results", "vat_by_month"}

C = lambda key, title, t="text": {"key": key, "title": title, "type": t}  # noqa: E731


def _contracts(ctx):
    return list(ctx.db.scalars(select(Contract).options(selectinload(Contract.supplements), selectinload(Contract.counterparty))
                               .where(Contract.organization_id == ctx.org_id, Contract.archived_at.is_(None)).order_by(Contract.date)))


def _used(ctx, c: Contract) -> float:
    col = Invoice.total_amount if c.vat_included else Invoice.amount_without_vat
    return money(ctx.db.scalar(select(func.coalesce(func.sum(col), 0)).where(
        Invoice.contract_id == c.id, Invoice.archived_at.is_(None), Invoice.esf_status.notin_(["rejected", "cancelled"]))))


def _contract_row(ctx, c, today):
    t = effective_terms(c, today)
    amount, vt = value(t, "amount"), value(t, "valid_to")
    used = _used(ctx, c)
    return {"number": c.number, "date": c.date, "counterparty": c.counterparty.name if c.counterparty else "",
            "inn": c.counterparty.inn if c.counterparty else "", "subject": (value(t, "subject") or "")[:200],
            "amount": amount, "currency": value(t, "currency"), "amount_type": value(t, "amount_type"),
            "valid_to": vt, "supplements": len(t["applied_supplements"]), "used": used,
            "remaining": money(amount - used) if amount and value(t, "amount_type") in ("fixed", "ceiling") else None,
            "id": c.id}


CONTRACT_COLS = [C("number", "№ договора"), C("date", "Дата", "date"), C("counterparty", "Контрагент"), C("inn", "ИНН"),
                 C("subject", "Предмет"), C("amount", "Сумма (действующая)", "money"), C("currency", "Валюта"),
                 C("valid_to", "Действует до", "date"), C("supplements", "Доп. соглашений", "int"),
                 C("used", "Выставлено ЭСФ", "money"), C("remaining", "Остаток лимита", "money")]


def build(ctx, key: str, today: date | None = None, date_from: date | None = None, date_to: date | None = None) -> dict:
    if key in PERIOD_REPORTS and (date_from or date_to):
        rep = _build(ctx, key, today, date_from, date_to)
        rep["title"] += vat_summary.period_label(date_from, date_to)
        return rep
    return _build(ctx, key, today, None, None)


def _build(ctx, key, today, date_from, date_to) -> dict:
    today = today or date.today()
    db = ctx.db
    if key in ("active_contracts", "expired_contracts", "contracts_over_limit"):
        rows = []
        for c in _contracts(ctx):
            r = _contract_row(ctx, c, today)
            expired = r["valid_to"] is not None and r["valid_to"] < today and not c.auto_prolongation or c.status == "terminated"
            if key == "active_contracts" and not expired:
                rows.append(r)
            elif key == "expired_contracts" and expired:
                rows.append(r)
            elif key == "contracts_over_limit" and r["remaining"] is not None and r["remaining"] < -0.01:
                rows.append(r)
        return {"title": REPORTS[key], "columns": CONTRACT_COLS, "rows": rows}

    inv_q = vat_summary.period_invoices(ctx, date_from, date_to).order_by(Invoice.date.desc())
    inv_cols = [C("number", "№ ЭСФ"), C("date", "Дата", "date"), C("counterparty", "Поставщик"), C("inn", "ИНН"),
                C("total", "Сумма с НДС", "money"), C("vat", "НДС", "money"), C("status", "Статус проверки"), C("note", "Примечание")]

    def inv_row(i, note=""):
        return {"id": i.id, "number": i.number, "date": i.date, "counterparty": i.counterparty.name if i.counterparty else i.seller_name,
                "inn": i.seller_inn, "total": i.total_amount, "vat": i.vat_amount,
                "status": VERIFICATION_STATUSES.get(i.verification_status, i.verification_status), "note": note}

    if key == "invoices_without_contract":
        rows = [inv_row(i, f"в ЭСФ: № {i.contract_number}" if i.contract_number else "номер договора в ЭСФ не указан")
                for i in db.scalars(inv_q.where(Invoice.contract_id.is_(None)))]
        return {"title": REPORTS[key], "columns": inv_cols, "rows": rows}
    if key == "invoices_with_discrepancies":
        rows = []
        for i in db.scalars(inv_q.where(Invoice.verification_status.in_(["yellow", "orange", "red"]))):
            run = db.scalar(select(VerificationRun).where(VerificationRun.invoice_id == i.id).order_by(VerificationRun.id.desc()).limit(1))
            titles = [f.title for f in run.findings if f.severity in ("red", "orange", "yellow")] if run else []
            rows.append(inv_row(i, "; ".join(titles[:5])))
        return {"title": REPORTS[key], "columns": inv_cols, "rows": rows}
    if key == "missing_primary":
        linked = set(db.scalars(select(InvoicePrimaryLink.invoice_id)))
        rows = [inv_row(i, "первичный документ не найден в базе") for i in db.scalars(inv_q) if i.id not in linked]
        return {"title": REPORTS[key], "columns": inv_cols, "rows": rows}
    if key == "unconfirmed_operations":
        rows = [inv_row(i, "не проверена" if i.verification_status == "pending" else "решение не принято")
                for i in db.scalars(inv_q.where(Invoice.decision_status.is_(None)))]
        return {"title": REPORTS[key], "columns": inv_cols, "rows": rows}
    if key == "supplier_debt":
        rows = []
        for cp in db.scalars(select(Counterparty).where(Counterparty.organization_id == ctx.org_id, Counterparty.archived_at.is_(None))
                             .order_by(Counterparty.name)):
            b = counterparty_balance(ctx, cp.id)["supplier"]
            if b["invoices_count"] or b["payments_count"]:
                rows.append({"id": cp.id, "counterparty": cp.name, "inn": cp.inn, "invoices": b["invoices_total"],
                             "payments": b["payments_total"], "debt": b["debt"], "overpayment": b["overpayment"],
                             "unallocated": b["unallocated_payments"]})
        rows.sort(key=lambda r: -r["debt"])
        return {"title": REPORTS[key], "rows": rows, "columns": [
            C("counterparty", "Поставщик"), C("inn", "ИНН"), C("invoices", "Получено по ЭСФ", "money"),
            C("payments", "Оплачено", "money"), C("debt", "Задолженность", "money"), C("overpayment", "Переплата (аванс)", "money"),
            C("unallocated", "Нераспределённые платежи", "money")]}
    if key == "tax_results":
        rows = []
        for i in db.scalars(inv_q):
            run = db.scalar(select(VerificationRun).where(VerificationRun.invoice_id == i.id).order_by(VerificationRun.id.desc()).limit(1))
            if not run:
                continue
            tax = (run.context or {}).get("tax", {})
            for f in db.scalars(select(VerificationFinding).where(VerificationFinding.run_id == run.id, VerificationFinding.stage == 7)):
                rows.append({"id": i.id, "number": i.number, "date": i.date, "counterparty": i.counterparty.name if i.counterparty else "",
                             "severity": {"red": "КРАСНЫЙ", "orange": "ОРАНЖЕВЫЙ", "yellow": "ЖЁЛТЫЙ", "info": "инфо"}.get(f.severity, f.severity),
                             "title": f.title, "norm": "; ".join(r["text"] for r in (f.legal_refs or [])),
                             "vat_credit": tax.get("vat_credit")})
        return {"title": REPORTS[key], "rows": rows, "columns": [
            C("number", "№ ЭСФ"), C("date", "Дата", "date"), C("counterparty", "Поставщик"), C("severity", "Уровень"),
            C("title", "Замечание"), C("norm", "Нормативное основание"), C("vat_credit", "НДС к зачёту по ЭСФ", "money")]}
    if key == "osv_reconciliation":
        last = db.scalar(select(func.max(OsvBalance.period)).where(OsvBalance.organization_id == ctx.org_id, OsvBalance.account == "6010"))
        rows = []
        if last:
            for o in db.scalars(select(OsvBalance).where(OsvBalance.organization_id == ctx.org_id, OsvBalance.period == last,
                                                         OsvBalance.account == "6010")):
                cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.org_id, Counterparty.inn == o.counterparty_inn)) \
                    if o.counterparty_inn else None
                sys_debt = None
                if cp:
                    b = counterparty_balance(ctx, cp.id)["supplier"]
                    sys_debt = money(b["debt"] - b["overpayment"])
                osv_debt = money(o.closing_credit - o.closing_debit)
                rows.append({"counterparty": o.counterparty_name, "inn": o.counterparty_inn, "osv": osv_debt, "system": sys_debt,
                             "diff": money(osv_debt - sys_debt) if sys_debt is not None else None,
                             "note": "контрагент не найден в системе" if not cp else ("расхождение" if abs(osv_debt - sys_debt) > 1 else "совпадает")})
        return {"title": REPORTS[key] + (f" за {last}" if last else " — ОСВ не загружена"), "rows": rows, "columns": [
            C("counterparty", "Контрагент (1С)"), C("inn", "ИНН"), C("osv", "Сальдо 6010 по 1С (Кт−Дт)", "money"),
            C("system", "Задолженность по системе", "money"), C("diff", "Разница", "money"), C("note", "Результат")]}
    if key == "documents_to_request":
        return _documents_to_request(ctx, inv_q)
    if key == "vat_by_month":
        return _vat_by_month(ctx, date_from, date_to)
    raise KeyError(key)


MISSING_DOCS = {"missing_act_services": "Акт оказанных услуг", "missing_act_works": "Акт выполненных работ",
                "missing_waybill": "Накладная", "missing_acceptance_act": "Акт приёма-передачи",
                "missing_other": "Первичный документ", "missing_primary_any": "Первичный документ (акт или накладная)"}


def _documents_to_request(ctx, inv_q) -> dict:
    """Что запросить у каждого контрагента, по последней проверке каждой ЭСФ: договоры (номер из ЭСФ) и первичные документы.
    Источник — замечания проверки, поэтому список учитывает, какой документ нужен по характеру операции."""
    db = ctx.db
    groups: dict = {}

    def put(i, doc, why):
        cp = i.counterparty.name if i.counterparty else (i.seller_name or "")
        g = groups.setdefault((cp, i.seller_inn, doc), {"counterparty": cp, "inn": i.seller_inn, "document": doc, "why": why,
                                                        "invoices": [], "total": 0.0, "count": 0})
        g["invoices"].append(f"№ {i.number}" + (f" от {i.date:%d.%m.%Y}" if i.date else ""))
        g["total"] = money(g["total"] + (i.total_amount or 0))
        g["count"] += 1

    for i in db.scalars(inv_q.where(Invoice.esf_status.notin_(["rejected", "cancelled"]))):
        run = db.scalar(select(VerificationRun).where(VerificationRun.invoice_id == i.id).order_by(VerificationRun.id.desc()).limit(1))
        if not run:
            continue
        for f in run.findings:
            if f.code == "contract_not_found":
                doc = ("Договор № " + i.contract_number + (f" от {i.contract_date:%d.%m.%Y}" if i.contract_date else "")
                       if i.contract_number else "Договор (номер в ЭСФ не указан)")
                put(i, doc, "договор не найден в базе")
            elif f.code == "contract_ambiguous" and "не действует на дату" in (f.description or ""):
                put(i, "Договор или доп. соглашение, действовавшие на дату ЭСФ", "договор в базе есть, но не действует на дату ЭСФ")
            elif f.code in MISSING_DOCS:
                put(i, f"{MISSING_DOCS[f.code]} к ЭСФ № {i.number}" + (f" от {i.date:%d.%m.%Y}" if i.date else ""),
                    "первичный документ не найден в базе")
    rows = sorted(groups.values(), key=lambda r: (r["counterparty"].lower(), not r["document"].startswith("Договор"), r["document"]))
    for r in rows:
        r["invoices"] = ", ".join(r["invoices"][:20]) + (f" и ещё {len(r['invoices']) - 20}" if len(r["invoices"]) > 20 else "")
    return {"title": REPORTS["documents_to_request"], "rows": rows, "columns": [
        C("counterparty", "Контрагент"), C("inn", "ИНН"), C("document", "Что запросить"), C("why", "Причина"),
        C("invoices", "ЭСФ"), C("count", "Кол-во ЭСФ", "int"), C("total", "Сумма ЭСФ с НДС", "money")]}


def _vat_by_month(ctx, date_from, date_to) -> dict:
    s = vat_summary.build(ctx, date_from, date_to)

    def row(label, m):
        return {"month": label, "count": m["count"], "total": m["total"], "vat": m["vat"], "allowed": m["allowed"],
                "blocked": m["blocked"], "not_checked": m["not_checked"], "recheck": m["recheck"],
                "reasons": "; ".join(f"{r['reason']} — {r['count']} ЭСФ, НДС {r['vat']:,.2f}".replace(",", " ")
                                     for r in m["reasons"])}
    rows = [row(m["month"], m) for m in s["months"]]
    if len(rows) > 1:
        rows.append(row("Итого", s["totals"]))
    return {"title": REPORTS["vat_by_month"], "rows": rows, "columns": [
        C("month", "Месяц (по дате ЭСФ)"), C("count", "ЭСФ", "int"), C("total", "Сумма с НДС", "money"), C("vat", "НДС по ЭСФ", "money"),
        C("allowed", "НДС может быть принят к зачёту", "money"), C("blocked", "НДС не к зачёту по проверке", "money"),
        C("not_checked", "НДС по непроверенным ЭСФ", "money"), C("recheck", "Требуют перепроверки", "int"),
        C("reasons", "Что мешает зачёту")]}


def _fmt(v, t):
    if v is None:
        return ""
    if t == "date":
        return v.strftime("%d.%m.%Y") if hasattr(v, "strftime") else str(v)
    if t == "money":
        return f"{v:,.2f}".replace(",", " ")
    return str(v)


def to_xlsx(rep: dict, org_name: str) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Отчёт"
    ws.append([rep["title"]])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Организация: {org_name}; сформирован {date.today():%d.%m.%Y}"])
    ws.append([])
    ws.append([c["title"] for c in rep["columns"]])
    for cell in ws[4]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDE7F3")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for r in rep["rows"]:
        ws.append([r.get(c["key"]) for c in rep["columns"]])
    for j, c in enumerate(rep["columns"], 1):
        letter = openpyxl.utils.get_column_letter(j)
        ws.column_dimensions[letter].width = {"money": 18, "date": 12, "int": 10}.get(c["type"], 30)
        for row in ws.iter_rows(min_row=5, min_col=j, max_col=j):
            for cell in row:
                if c["type"] == "money":
                    cell.number_format = "# ##0.00"
                elif c["type"] == "date":
                    cell.number_format = "DD.MM.YYYY"
                else:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A5"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pdf_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "DejaVu" not in pdfmetrics.getRegisteredFontNames():
        import os

        for base in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", os.path.join(os.path.dirname(__file__), "fonts")):
            if os.path.exists(os.path.join(base, "DejaVuSans.ttf")):
                pdfmetrics.registerFont(TTFont("DejaVu", os.path.join(base, "DejaVuSans.ttf")))
                pdfmetrics.registerFont(TTFont("DejaVu-Bold", os.path.join(base, "DejaVuSans-Bold.ttf")))
                break
        else:
            raise RuntimeError("Не найден шрифт DejaVuSans для PDF (установите пакет fonts-dejavu-core)")


def to_pdf(rep: dict, org_name: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    _pdf_fonts()
    st = ParagraphStyle("n", fontName="DejaVu", fontSize=7.5, leading=9)
    hst = ParagraphStyle("h", fontName="DejaVu-Bold", fontSize=13, leading=16)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=10 * mm)
    data = [[Paragraph(f"<b>{c['title']}</b>", st) for c in rep["columns"]]]
    for r in rep["rows"]:
        data.append([Paragraph(_fmt(r.get(c["key"]), c["type"]).replace("&", "&amp;").replace("<", "&lt;"), st) for c in rep["columns"]])
    weights = [{"money": 1.1, "date": 0.8, "int": 0.6}.get(c["type"], 1.6) for c in rep["columns"]]
    total_w = landscape(A4)[0] - 20 * mm
    tbl = Table(data, colWidths=[total_w * w / sum(weights) for w in weights], repeatRows=1)
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DDE7F3")),
                             ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story = [Paragraph(rep["title"], hst), Paragraph(f"Организация: {org_name}. Сформирован {date.today():%d.%m.%Y}. Строк: {len(rep['rows'])}", st),
             Spacer(1, 4 * mm), tbl]
    doc.build(story)
    return buf.getvalue()


def verification_pdf(run, inv, org_name: str) -> bytes:
    """Печатная форма заключения по проверке ЭСФ."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    _pdf_fonts()
    esc = lambda s: str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br/>")  # noqa: E731
    st = ParagraphStyle("n", fontName="DejaVu", fontSize=8.5, leading=11)
    b = ParagraphStyle("b", fontName="DejaVu-Bold", fontSize=9, leading=12)
    h = ParagraphStyle("h", fontName="DejaVu-Bold", fontSize=14, leading=18)
    colors_map = {"red": "#E5484D", "orange": "#F76B15", "yellow": "#FFC53D", "green": "#30A46C", "info": "#8B8D98"}
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm)
    story = [Paragraph("Заключение по проверке входящей ЭСФ", h),
             Paragraph(esc(f"Организация: {org_name}. Проверка #{run.id} от {run.run_at:%d.%m.%Y %H:%M}."), st), Spacer(1, 3 * mm),
             Paragraph(esc(run.conclusion), st), Spacer(1, 2 * mm),
             Paragraph("Бухгалтерский учёт", b), Paragraph(esc(run.accounting_conclusion), st), Spacer(1, 2 * mm),
             Paragraph("Налоговые последствия", b), Paragraph(esc(run.tax_conclusion), st), Spacer(1, 4 * mm),
             Paragraph("Замечания", b)]
    rows = [[Paragraph(x, b) for x in ("Уровень", "Что обнаружено", "Документ / пункт", "Риск и действие", "Основание")]]
    sev_t = {"red": "КРАСНЫЙ", "orange": "ОРАНЖЕВЫЙ", "yellow": "ЖЁЛТЫЙ", "info": "инфо"}
    styles = [("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2F7"))]
    for k, f in enumerate(run.findings, start=1):
        rows.append([Paragraph(sev_t.get(f.severity, f.severity) + (" (AI)" if f.source == "ai" else ""), st),
                     Paragraph(esc(f"{f.title}. {f.description}"), st),
                     Paragraph(esc((f.document_label or "") + (f"; {f.contract_clause}" if f.contract_clause else "")), st),
                     Paragraph(esc(((f"Риск: {f.risk} " if f.risk else "") + (f"Действие: {f.action}" if f.action else ""))), st),
                     Paragraph(esc("; ".join(r["text"] for r in (f.legal_refs or [])) or "—"), st)])
        styles.append(("BACKGROUND", (0, k), (0, k), colors.HexColor(colors_map.get(f.severity, "#FFFFFF"))))
    t = Table(rows, colWidths=[22 * mm, 55 * mm, 35 * mm, 45 * mm, 25 * mm], repeatRows=1)
    t.setStyle(TableStyle(styles))
    story.append(t)
    story += [Spacer(1, 6 * mm), Paragraph("Заключение сформировано системой автоматически и требует подтверждения бухгалтером. "
                                           "Нормы со статусом «требует проверки» подлежат сверке с официальным текстом (lex.uz).", st)]
    doc.build(story)
    return buf.getvalue()
