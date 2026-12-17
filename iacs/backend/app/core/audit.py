"""Журнал аудита: кто, когда, что изменил, старое и новое значение."""
from datetime import date, datetime
from typing import Any

from app.models import AuditLog


def _plain(v: Any):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, float):
        return round(v, 4)
    return v


def log(ctx, action: str, entity_type: str, entity_id: int | None = None, label: str | None = None,
        changes: dict | None = None, details: str | None = None, org_id: int | None = -1) -> None:
    """Добавляет запись в журнал в рамках текущей транзакции (фиксируется вместе с изменением)."""
    oid = (ctx.org.id if hasattr(ctx, "org") else None) if org_id == -1 else org_id
    user = ctx.user if hasattr(ctx, "user") else ctx
    ctx_db = ctx.db
    ctx_db.add(AuditLog(user_id=user.id if user else None, organization_id=oid, action=action,
                        entity_type=entity_type, entity_id=entity_id, entity_label=(label or "")[:500] or None,
                        changes=changes, details=details, ip=getattr(ctx, "ip", None)))


def apply_changes(obj, data: dict, exclude: set[str] = frozenset()) -> dict:
    """Применяет изменения к объекту и возвращает {поле: [старое, новое]} только для реально изменённых полей."""
    changes = {}
    for k, v in data.items():
        if k in exclude or not hasattr(obj, k):
            continue
        old = getattr(obj, k)
        if isinstance(old, float) and isinstance(v, (int, float)) and abs(old - v) < 1e-9:
            continue
        if old != v:
            changes[k] = [_plain(old), _plain(v)]
            setattr(obj, k, v)
    return changes


def snapshot(obj, fields: list[str]) -> dict:
    return {f: [None, _plain(getattr(obj, f))] for f in fields if getattr(obj, f, None) not in (None, "", [])}
