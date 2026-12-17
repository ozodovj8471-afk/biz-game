"""Действующие условия договора на дату с учётом доп. соглашений.

Правило: берутся условия договора, затем по порядку вступления в силу применяются все действующие
(не отменённые, не архивные) доп. соглашения с датой вступления в силу ≤ даты операции.
Первоначальные условия, изменённые доп. соглашением, при проверке не используются.
"""
from datetime import date

from app.models import Contract, ContractTermChange, Supplement

TERM_FIELDS = {
    "amount": "new_amount",
    "amount_type": "new_amount_type",
    "valid_to": "new_valid_to",
    "subject": "new_subject",
    "payment_terms": "new_payment_terms",
    "payment_days": "new_payment_days",
    "currency": "new_currency",
    "monthly_amount": "new_monthly_amount",
}
FIELD_TITLES = {"amount": "Сумма договора", "amount_type": "Тип суммы", "valid_to": "Срок действия",
                "subject": "Предмет", "payment_terms": "Условия оплаты", "payment_days": "Срок оплаты (дн.)",
                "currency": "Валюта", "requisites": "Реквизиты", "monthly_amount": "Плата в месяц"}


def contract_label(c: Contract) -> str:
    return f"Договор № {c.number}" + (f" от {c.date:%d.%m.%Y}" if c.date else "")


def supplement_label(s: Supplement) -> str:
    return f"Доп. соглашение № {s.number}" + (f" от {s.date:%d.%m.%Y}" if s.date else "")


def supplement_effective_date(s: Supplement) -> date | None:
    return s.effective_from or s.date


def active_supplements(c: Contract, exclude_id: int | None = None) -> list[Supplement]:
    sups = [s for s in c.supplements if s.status == "active" and s.archived_at is None and s.id != exclude_id]
    return sorted(sups, key=lambda s: (supplement_effective_date(s) or date.min, s.id))


def effective_terms(c: Contract, on_date: date | None, exclude_id: int | None = None) -> dict:
    ev = (c.extracted or {}).get("evidence", {}) if c.extracted else {}
    terms = {}
    for f in TERM_FIELDS:
        clause = (ev.get(f) or {}).get("clause")
        terms[f] = {"value": getattr(c, f), "source": contract_label(c) + (f", п. {clause}" if clause else ""),
                    "supplement_id": None}
    applied, future = [], []
    for s in active_supplements(c, exclude_id):
        eff = supplement_effective_date(s)
        if on_date is not None and eff is not None and eff > on_date:
            future.append({"id": s.id, "label": supplement_label(s), "effective_from": eff})
            continue
        changed = []
        for f, sf in TERM_FIELDS.items():
            v = getattr(s, sf)
            if v not in (None, ""):
                terms[f] = {"value": v, "source": supplement_label(s), "supplement_id": s.id}
                changed.append(f)
        applied.append({"id": s.id, "label": supplement_label(s), "effective_from": eff, "fields": changed})
    return {"terms": terms, "applied_supplements": applied, "future_supplements": future}


def value(terms: dict, f: str):
    return terms["terms"][f]["value"]


def record_supplement_changes(db, c: Contract, s: Supplement) -> list[ContractTermChange]:
    """Фиксирует в истории договора, какие условия изменило доп. соглашение (старое → новое)."""
    eff = supplement_effective_date(s)
    # условия непосредственно до вступления этого ДС в силу (без него самого)
    before = effective_terms(c, eff, exclude_id=s.id)
    out = []
    for f, sf in TERM_FIELDS.items():
        v = getattr(s, sf)
        if v in (None, ""):
            continue
        old = before["terms"][f]["value"]
        if str(old) != str(v):
            ch = ContractTermChange(contract_id=c.id, supplement_id=s.id, field=f,
                                    old_value=None if old is None else str(old), new_value=str(v), effective_from=eff)
            db.add(ch)
            out.append(ch)
    if s.new_requisites:
        ch = ContractTermChange(contract_id=c.id, supplement_id=s.id, field="requisites", old_value=None,
                                new_value=s.new_requisites[:2000], effective_from=eff)
        db.add(ch)
        out.append(ch)
    for oc in s.other_changes or []:
        ch = ContractTermChange(contract_id=c.id, supplement_id=s.id, field=f"п. {oc.get('clause') or '?'}",
                                old_value=None, new_value=str(oc.get("description") or oc.get("text") or "")[:2000],
                                effective_from=eff)
        db.add(ch)
        out.append(ch)
    return out


def is_valid_on(terms: dict, c: Contract, d: date) -> tuple[bool, str]:
    start = c.valid_from or c.date
    end = value(terms, "valid_to")
    if start and d < start:
        return False, f"дата {d:%d.%m.%Y} раньше начала действия договора ({start:%d.%m.%Y})"
    if end and d > end:
        if c.auto_prolongation:
            return True, f"срок истёк {end:%d.%m.%Y}, но договор предусматривает автопролонгацию"
        return False, f"срок действия истёк {end:%d.%m.%Y} ({terms['terms']['valid_to']['source']})"
    if c.status == "terminated":
        return False, "договор отмечен как расторгнутый"
    return True, "действует" + (f" до {end:%d.%m.%Y}" if end else " (срок окончания не указан)")
