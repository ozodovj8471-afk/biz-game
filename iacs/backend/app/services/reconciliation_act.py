"""Акт сверки взаиморасчётов с контрагентом за период — по данным системы (ЭСФ и платежи).

Сторона «по данным организации» заполняется из базы, сторона контрагента остаётся пустой для заполнения им.
Дебет — то, что увеличивает долг контрагента перед нами (наши отгрузки по исходящим ЭСФ, наши платежи ему),
кредит — то, что увеличивает наш долг перед ним (его отгрузки по входящим ЭСФ, его платежи нам).
ЭСФ отклонённые/отозванные не включаются; ожидающие подписи — не включаются и перечисляются отдельно.
Это документ по данным системы, а не по бухгалтерскому учёту 1С: расхождения с 1С возможны, если не все
документы загружены.
"""
import io
from datetime import date

from sqlalchemy import select

from app.models import Invoice, Payment
from app.services.normalize import money


def _fmt(v) -> str:
    return f"{v:,.2f}".replace(",", " ") if v else ""


def _d(x) -> str:
    return f"{x:%d.%m.%Y}" if x else ""


def build(ctx, cp, date_from: date | None, date_to: date | None) -> dict:
    db = ctx.db
    invs = list(db.scalars(select(Invoice).where(
        Invoice.organization_id == ctx.org_id, Invoice.counterparty_id == cp.id, Invoice.archived_at.is_(None),
        Invoice.esf_status.notin_(["rejected", "cancelled"])).order_by(Invoice.date, Invoice.id)))
    pays = list(db.scalars(select(Payment).where(
        Payment.organization_id == ctx.org_id, Payment.counterparty_id == cp.id, Payment.archived_at.is_(None))
        .order_by(Payment.date, Payment.id)))
    warnings, unsigned, foreign = [], [], []
    items = []
    for i in invs:
        if i.date is None or (date_to and i.date > date_to):
            continue
        if i.esf_status == "unsigned":
            if not date_from or i.date >= date_from:
                unsigned.append(f"№ {i.number} от {_d(i.date)} на {_fmt(i.total_amount)}")
            continue
        if (i.currency or "UZS") != "UZS":
            foreign.append(f"ЭСФ № {i.number}")
            continue
        amt = money(i.total_amount or 0)
        if i.direction == "in":
            items.append((i.date, f"Приход ({'поставка' if amt >= 0 else 'корректировка'}), ЭСФ № {i.number} от {_d(i.date)}", 0.0, amt))
        else:
            items.append((i.date, f"Реализация, ЭСФ № {i.number} от {_d(i.date)}", amt, 0.0))
    for p in pays:
        if date_to and p.date > date_to:
            continue
        if (p.currency or "UZS") != "UZS":
            foreign.append(f"платёж № {p.number or '—'}")
            continue
        num = f" № {p.number}" if p.number else ""
        if p.direction == "outgoing":
            items.append((p.date, f"Оплата (платёжное поручение{num} от {_d(p.date)})", money(p.amount), 0.0))
        else:
            items.append((p.date, f"Поступление оплаты{num} от {_d(p.date)}", 0.0, money(p.amount)))
    items.sort(key=lambda x: x[0])
    opening = money(sum(d - c for dt, _, d, c in items if date_from and dt < date_from))
    rows = [{"date": dt, "document": doc, "debit": d, "credit": c} for dt, doc, d, c in items if not date_from or dt >= date_from]
    turn_d, turn_c = money(sum(r["debit"] for r in rows)), money(sum(r["credit"] for r in rows))
    closing = money(opening + turn_d - turn_c)

    if not db.scalar(select(Payment.id).where(Payment.organization_id == ctx.org_id).limit(1)):
        warnings.append("Банковские выписки в систему не загружены — оплаты в акте отсутствуют, сальдо показывает только "
                        "стоимость поставок по ЭСФ. Загрузите выписку перед отправкой акта контрагенту.")
    if unsigned:
        warnings.append("Не включены ЭСФ, ожидающие подписи в Didox: " + "; ".join(unsigned) + ".")
    if foreign:
        warnings.append("Не включены документы в иностранной валюте (акт составляется в сумах): " + ", ".join(foreign) + ".")
    org = ctx.org
    if closing > 0.009:
        result = f"Задолженность {cp.name} перед {org.name} на {_d(date_to or date.today())} составляет {_fmt(closing)} сум."
    elif closing < -0.009:
        result = f"Задолженность {org.name} перед {cp.name} на {_d(date_to or date.today())} составляет {_fmt(-closing)} сум."
    else:
        result = f"Задолженность между сторонами на {_d(date_to or date.today())} отсутствует."
    period = (f"за период с {_d(date_from)} по {_d(date_to)}" if date_from and date_to else
              f"с {_d(date_from)}" if date_from else f"по {_d(date_to)}" if date_to else "за весь период")
    return {"title": f"Акт сверки взаимных расчётов {period}", "org": {"name": org.name, "inn": org.inn,
            "director": org.director, "chief_accountant": org.chief_accountant},
            "counterparty": {"id": cp.id, "name": cp.name, "inn": cp.inn}, "date_from": date_from, "date_to": date_to,
            "opening": opening, "rows": rows, "turnover_debit": turn_d, "turnover_credit": turn_c, "closing": closing,
            "result": result, "warnings": warnings,
            "basis": "Составлен по данным системы: ЭСФ (кроме отклонённых, отозванных и ожидающих подписи) и банковские платежи, "
                     "загруженные в систему. Перед отправкой сверьте с учётом в 1С."}


def _split(v):
    return (v, 0.0) if v > 0 else (0.0, -v)


def to_xlsx(a: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "Акт сверки"
    org, cp = a["org"], a["counterparty"]
    thin = Side(style="thin", color="999999")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.append([a["title"]])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"между {org['name']} (ИНН {org['inn']}) и {cp['name']} (ИНН {cp['inn']})"])
    ws.append(["Мы, нижеподписавшиеся, составили настоящий акт о том, что состояние взаимных расчётов по данным учёта следующее:"])
    ws.append([])
    ws.append([f"По данным {org['name']}, сум", None, None, None, f"По данным {cp['name']}, сум", None, None])
    ws.merge_cells(start_row=5, start_column=1, end_row=5, end_column=4)
    ws.merge_cells(start_row=5, start_column=5, end_row=5, end_column=7)
    ws.append(["Дата", "Документ", "Дебет", "Кредит", "Документ", "Дебет", "Кредит"])
    od, oc = _split(a["opening"])
    ws.append([None, "Сальдо начальное", od or None, oc or None, "Сальдо начальное", None, None])
    for r in a["rows"]:
        ws.append([r["date"], r["document"], r["debit"] or None, r["credit"] or None, None, None, None])
    ws.append([None, "Обороты за период", a["turnover_debit"], a["turnover_credit"], "Обороты за период", None, None])
    cd, cc = _split(a["closing"])
    ws.append([None, "Сальдо конечное", cd or None, cc or None, "Сальдо конечное", None, None])
    last = ws.max_row
    for row in ws.iter_rows(min_row=5, max_row=last, max_col=7):
        for c in row:
            c.border = box
            if c.column in (3, 4, 6, 7):
                c.number_format = "# ##0.00"
            if c.column == 1 and c.row > 6:
                c.number_format = "DD.MM.YYYY"
            if c.row in (5, 6) or (c.column in (2, 5) and isinstance(c.value, str) and c.value.startswith(("Сальдо", "Обороты"))):
                c.font = Font(bold=True)
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.append([])
    ws.append([a["result"]])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    for w in a["warnings"]:
        ws.append(["Примечание: " + w])
    ws.append([a["basis"]])
    ws.append([])
    ws.append([f"От {org['name']}", None, None, None, f"От {cp['name']}"])
    ws.append([f"Руководитель ____________ {org['director'] or ''}", None, None, None, "Руководитель ____________"])
    ws.append([f"Главный бухгалтер ____________ {org['chief_accountant'] or ''}", None, None, None, "Главный бухгалтер ____________"])
    ws.append(["М.П.", None, None, None, "М.П."])
    for col, w in zip("ABCDEFG", (12, 48, 16, 16, 40, 16, 16)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(a: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services.reports import _pdf_fonts

    _pdf_fonts()
    esc = lambda t: (t or "").replace("&", "&amp;").replace("<", "&lt;")  # noqa: E731
    st = ParagraphStyle("n", fontName="DejaVu", fontSize=8, leading=10)
    bst = ParagraphStyle("b", fontName="DejaVu-Bold", fontSize=8, leading=10)
    hst = ParagraphStyle("h", fontName="DejaVu-Bold", fontSize=12, leading=15)
    org, cp = a["org"], a["counterparty"]
    P = lambda t, s=st: Paragraph(esc(t), s)  # noqa: E731
    od, oc = _split(a["opening"])
    cd, cc = _split(a["closing"])
    data = [[P(f"По данным {org['name']}, сум", bst), "", "", "", P(f"По данным {cp['name']}, сум", bst), "", ""],
            [P(h, bst) for h in ("Дата", "Документ", "Дебет", "Кредит", "Документ", "Дебет", "Кредит")],
            ["", P("Сальдо начальное", bst), P(_fmt(od)), P(_fmt(oc)), P("Сальдо начальное", bst), "", ""]]
    for r in a["rows"]:
        data.append([P(_d(r["date"])), P(r["document"]), P(_fmt(r["debit"])), P(_fmt(r["credit"])), "", "", ""])
    data.append(["", P("Обороты за период", bst), P(_fmt(a["turnover_debit"])), P(_fmt(a["turnover_credit"])), P("Обороты за период", bst), "", ""])
    data.append(["", P("Сальдо конечное", bst), P(_fmt(cd)), P(_fmt(cc)), P("Сальдо конечное", bst), "", ""])
    w = landscape(A4)[0] - 20 * mm
    tbl = Table(data, colWidths=[w * k for k in (0.08, 0.30, 0.10, 0.10, 0.22, 0.10, 0.10)], repeatRows=2)
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("SPAN", (0, 0), (3, 0)), ("SPAN", (4, 0), (6, 0)),
                             ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#DDE7F3")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                             ("ALIGN", (2, 2), (3, -1), "RIGHT")]))
    sign = Table([[P(f"От {org['name']}", bst), P(f"От {cp['name']}", bst)],
                  [P(f"Руководитель ____________ {org['director'] or ''}"), P("Руководитель ____________")],
                  [P(f"Главный бухгалтер ____________ {org['chief_accountant'] or ''}"), P("Главный бухгалтер ____________")],
                  [P("М.П."), P("М.П.")]], colWidths=[w / 2, w / 2])
    story = [P(a["title"], hst), P(f"между {org['name']} (ИНН {org['inn']}) и {cp['name']} (ИНН {cp['inn']})"),
             P("Мы, нижеподписавшиеся, составили настоящий акт о том, что состояние взаимных расчётов по данным учёта следующее:"),
             Spacer(1, 3 * mm), tbl, Spacer(1, 3 * mm), P(a["result"], bst)]
    story += [P("Примечание: " + x) for x in a["warnings"]] + [P(a["basis"])]
    story += [Spacer(1, 8 * mm), sign]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm,
                      bottomMargin=10 * mm).build(story)
    return buf.getvalue()
