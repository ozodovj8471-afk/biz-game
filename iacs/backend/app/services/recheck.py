"""Отметка «нужна повторная проверка» у ЭСФ контрагента, когда меняются документы, на которых построено заключение:
договор, доп. соглашение, спецификация, первичный документ, платёж. Ловится на уровне сессии, поэтому работает и для форм,
и для импорта (архив Didox, выписка банка). Сама проверка не запускается: её запускает бухгалтер («Проверить новые»)."""
from sqlalchemy import event, update

from app.core.db import SessionLocal
from app.models import Contract, Invoice, Payment, PrimaryDocument, Specification, SpecificationItem, Supplement

# название и окончание причастия («добавлен договор», «добавлено доп. соглашение», «добавлена спецификация»)
TITLES = {Contract: ("договор", ""), Supplement: ("доп. соглашение", "о"), Specification: ("спецификация", "а"),
          PrimaryDocument: ("первичный документ", ""), Payment: ("платёж", "")}
VERBS = {"new": ("добавлен", "добавлено", "добавлена"), "dirty": ("изменён", "изменено", "изменена"),
         "deleted": ("удалён", "удалено", "удалена")}


def _target(session, obj):
    """(organization_id, counterparty_id, класс документа, « № N») для изменённого документа или None."""
    if isinstance(obj, SpecificationItem):
        obj = obj.specification if getattr(obj, "specification", None) is not None else (
            session.get(Specification, obj.specification_id) if obj.specification_id else None)
        if obj is None:
            return None
    if type(obj) not in TITLES:
        return None
    if isinstance(obj, (Supplement, Specification)):
        c = obj.contract if getattr(obj, "contract", None) is not None else session.get(Contract, obj.contract_id)
        cp = c.counterparty_id if c else None
    else:
        cp = obj.counterparty_id
    num = getattr(obj, "number", None)
    return (obj.organization_id, cp, type(obj)) + ((f" № {num}" if num else ""),) if cp else None


@event.listens_for(SessionLocal, "before_flush")
def _collect(session, flush_context, instances):
    if session.info.get("recheck_suspended"):
        return
    found = session.info.setdefault("recheck", {})
    created = session.info.setdefault("recheck_created", set())  # документы, созданные в этой транзакции
    for kind, objs in (("new", session.new), ("dirty", session.dirty), ("deleted", session.deleted)):
        for obj in objs:
            if kind == "dirty" and not session.is_modified(obj, include_collections=False):
                continue
            if kind == "new":
                created.add(id(obj))
            # документ, созданный в этой же транзакции и дописываемый (пункты, анализ), — по-прежнему «добавлен»
            verb_kind = "new" if id(obj) in created and kind == "dirty" else kind
            t = _target(session, obj)
            if t:
                org_id, cp_id, cls, num = t
                title, end = TITLES[cls]
                verb = VERBS[verb_kind][{"": 0, "о": 1, "а": 2}[end]]
                found.setdefault((org_id, cp_id), f"После проверки {verb} {title}{num}")


@event.listens_for(SessionLocal, "after_flush")
def _mark(session, flush_context):
    found = session.info.pop("recheck", None)
    for (org_id, cp_id), reason in (found or {}).items():
        session.execute(update(Invoice).where(Invoice.organization_id == org_id, Invoice.counterparty_id == cp_id,
                                              Invoice.archived_at.is_(None), Invoice.verification_status != "pending")
                        .values(needs_recheck=True, recheck_reason=reason[:300]).execution_options(synchronize_session=False))


@event.listens_for(SessionLocal, "after_commit")
@event.listens_for(SessionLocal, "after_rollback")
def _reset(session):
    session.info.pop("recheck_created", None)
    session.info.pop("recheck", None)
