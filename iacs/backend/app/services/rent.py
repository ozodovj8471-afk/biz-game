"""Периодическая плата по договору (аренда, абонентская плата): ожидаемая сумма за месяц и срок оплаты.

Сумма в месяц берётся из действующих условий на первое число месяца (с учётом доп. соглашений). Неполный месяц
(начало или окончание договора внутри месяца) считается пропорционально дням — по календарным дням месяца или по
30-дневному месяцу: способ расчёта договор может не указывать, поэтому подходящим считается любой из двух.
"""
import calendar
import re
from datetime import date

from app.services.terms import effective_terms, value

MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
RENT_LINE = re.compile(r"аренд|ijara|абонент|пользовани", re.I)


def month_title(y: int, m: int) -> str:
    return f"{MONTHS[m - 1]} {y}"


def month_bounds(y: int, m: int) -> tuple[date, date]:
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def add_month(y: int, m: int, k: int = 1) -> tuple[int, int]:
    n = y * 12 + (m - 1) + k
    return n // 12, n % 12 + 1


def expected_for_month(c, y: int, m: int) -> dict | None:
    """{"monthly", "source", "days", "days_in_month", "options": [допустимые суммы]} или None, если договор в этом месяце
    не действовал или плата в месяц не установлена."""
    first, last = month_bounds(y, m)
    t = effective_terms(c, first)
    monthly = value(t, "monthly_amount")
    if not monthly:
        return None
    start = c.valid_from or c.date
    end = value(t, "valid_to")
    if c.auto_prolongation:
        end = None  # договор продлевается автоматически
    occ_from = max(first, start) if start else first
    occ_to = min(last, end) if end else last
    if occ_from > occ_to:
        return None
    days, dim = (occ_to - occ_from).days + 1, last.day
    options = [round(monthly, 2)] if days == dim else sorted({round(monthly * days / dim, 2), round(monthly * min(days, 30) / 30, 2)})
    return {"monthly": monthly, "source": t["terms"]["monthly_amount"]["source"], "days": days, "days_in_month": dim,
            "options": options, "partial": days != dim}


def invoice_rent_base(c, inv) -> tuple[float, str | None]:
    """Сумма ЭСФ для сравнения с платой в месяц (с НДС или без — как в договоре). Если в ЭСФ есть строки аренды и прочие
    строки (коммунальные услуги и т. п.), сравниваются только строки аренды."""
    rent = [i for i in inv.items if RENT_LINE.search(i.name or "")]
    other = [i for i in inv.items if i not in rent and not (i.name or "").startswith("Итого по реестру")]
    if rent and other:
        base = sum((i.total if c.vat_included else i.amount) or 0 for i in rent)
        names = ", ".join(sorted({(i.name or "")[:60] for i in other}))[:300]
        return round(base, 2), f"сравниваются только строки аренды ({len(rent)}); прочие строки — отдельные начисления: {names}"
    return round((inv.total_amount if c.vat_included else inv.amount_without_vat) or 0, 2), None


def due_date(c, y: int, m: int) -> date | None:
    """Срок оплаты за месяц: N-е число текущего или следующего месяца (если число больше длины месяца — последний день)."""
    if not c.payment_day or c.payment_day_month not in ("current", "next"):
        return None
    yy, mm = (y, m) if c.payment_day_month == "current" else add_month(y, m)
    return date(yy, mm, min(c.payment_day, calendar.monthrange(yy, mm)[1]))


def months_between(a: date, b: date) -> list[tuple[int, int]]:
    out, (y, m) = [], (a.year, a.month)
    while (y, m) <= (b.year, b.month) and len(out) < 240:
        out.append((y, m))
        y, m = add_month(y, m)
    return out


def contract_invoices(db, c, direction: str | None = None, exclude_id: int | None = None) -> list:
    """ЭСФ договора: привязанные к нему и ещё не привязанные ЭСФ того же контрагента с тем же номером договора
    (ЭСФ, загруженные пакетом, связываются с договором при проверке). Отказанные и аннулированные не учитываются."""
    from sqlalchemy import or_, select

    from app.models import Invoice
    from app.services.normalize import norm_docnum

    q = select(Invoice).where(Invoice.organization_id == c.organization_id, Invoice.archived_at.is_(None),
                              Invoice.kind == "standard", Invoice.esf_status.notin_(["rejected", "cancelled"]),
                              or_(Invoice.contract_id == c.id,
                                  (Invoice.contract_id.is_(None)) & (Invoice.counterparty_id == c.counterparty_id)))
    if direction:
        q = q.where(Invoice.direction == direction)
    num = norm_docnum(c.number)
    return [i for i in db.scalars(q.order_by(Invoice.date))
            if i.id != exclude_id and i.date and (i.contract_id == c.id or norm_docnum(i.contract_number) == num)]


MONTH_STEMS = [("январ", "yanvar"), ("феврал", "fevral"), ("март", "mart"), ("апрел", "aprel"), ("мая", "май", "may"),
               ("июн", "iyun"), ("июл", "iyul"), ("август", "avgust"), ("сентябр", "sentyabr"), ("октябр", "oktyabr"),
               ("ноябр", "noyabr"), ("декабр", "dekabr")]


def item_periods(names) -> tuple[set, set]:
    """Периоды, названные в строках ЭСФ («за октябрь 2026», «01.10.2026–31.10.2026»), и названия строк без периода."""
    periods, bases = set(), set()
    for n in names:
        t = (n or "").lower()
        for i, stems in enumerate(MONTH_STEMS, 1):
            if any(re.search(r"(?<![а-яa-z])" + st, t) for st in stems):
                periods.add(i)
        for m in re.finditer(r"\b\d{1,2}[./](\d{1,2})[./]\d{2,4}\b", t):
            if 1 <= int(m.group(1)) <= 12:
                periods.add(int(m.group(1)))
        b = re.sub(r"\d+([./-]\d+)*", " ", t)
        for stems in MONTH_STEMS:
            for st in stems:
                b = re.sub(r"(?<![а-яa-z])" + st + r"[а-яa-z]*", " ", b)
        b = re.sub(r"\W+", " ", b).strip()
        if b:
            bases.add(b)
    return periods, bases


def same_period_charge(a, b) -> bool:
    """Может ли ЭСФ b с той же суммой быть повторным выставлением a (дублем), а не платой за другой период."""
    pa, ba = item_periods(it.name for it in a.items)
    pb, bb = item_periods(it.name for it in b.items)
    if ba and bb and ba != bb:
        return False  # разные услуги/товары
    if pa and pb:
        return bool(pa & pb)  # один и тот же месяц в строках — похоже на повторное выставление
    if not a.date or not b.date or (a.date.year, a.date.month) == (b.date.year, b.date.month):
        return True
    return abs((a.date - b.date).days) < 20
