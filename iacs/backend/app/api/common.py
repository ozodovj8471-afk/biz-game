from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import inspect as sa_inspect

from app.core import audit
from app.core.db import utcnow


def to_dict(obj, exclude: set[str] = frozenset(), extra: dict | None = None) -> dict:
    d = {}
    for col in sa_inspect(obj).mapper.column_attrs:
        k = col.key
        if k in exclude:
            continue
        v = getattr(obj, k)
        d[k] = v
    if extra:
        d.update(extra)
    return d


def clean(data: dict) -> dict:
    """Пустые строки из форм → None."""
    return {k: (None if v == "" else v) for k, v in data.items()}


def archive(ctx, obj, entity: str, label: str, reason: str | None):
    ctx.require("archive")
    if obj.archived_at:
        raise HTTPException(400, "Документ уже в архиве")
    if not reason or len(reason.strip()) < 3:
        raise HTTPException(400, "Укажите причину архивирования")
    obj.archived_at, obj.archived_by, obj.archive_reason = utcnow(), ctx.user.id, reason.strip()
    audit.log(ctx, "archive", entity, obj.id, label, {"archived_at": [None, obj.archived_at.isoformat()]}, details=reason)
    ctx.db.commit()
    return {"ok": True}


def restore(ctx, obj, entity: str, label: str):
    ctx.require("archive")
    if not obj.archived_at:
        raise HTTPException(400, "Документ не в архиве")
    old = obj.archived_at.isoformat()
    obj.archived_at, obj.archived_by, obj.archive_reason = None, None, None
    audit.log(ctx, "restore", entity, obj.id, label, {"archived_at": [old, None]})
    ctx.db.commit()
    return {"ok": True}


def iso(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v
