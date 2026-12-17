"""Доступ к законодательной базе: ссылки на нормы и ставки на дату."""
from datetime import date

from sqlalchemy import select

from app.models import NORM_STATUSES, LegalNorm, TaxRate


class NormBook:
    """Кэш норм на время одной проверки."""

    def __init__(self, db):
        self.db = db
        self._norms = {n.code: n for n in db.scalars(select(LegalNorm))}
        self._rates = list(db.scalars(select(TaxRate)))

    def ref(self, code: str) -> dict:
        n = self._norms.get(code)
        if not n:
            return {"code": code, "text": f"Норма «{code}» отсутствует в законодательной базе — требуется дополнительная проверка",
                    "verification_status": "needs_verification"}
        art = f", ст. {n.article}" if n.article else " (номер статьи требует уточнения)"
        text = f"{n.act_name}{art}" + (f", {n.part}" if n.part else "") + f" — {n.title}"
        if n.verification_status != "verified":
            text += f". Статус нормы: {NORM_STATUSES.get(n.verification_status, n.verification_status)}"
        return {"norm_id": n.id, "code": n.code, "text": text, "verification_status": n.verification_status,
                "source_url": n.source_url}

    def refs(self, *codes: str) -> list[dict]:
        return [self.ref(c) for c in codes]

    def rate(self, key: str, on: date | None) -> TaxRate | None:
        on = on or date.today()
        cands = [r for r in self._rates if r.key == key and r.effective_from <= on and (r.effective_to is None or r.effective_to >= on)]
        return max(cands, key=lambda r: r.effective_from) if cands else None
